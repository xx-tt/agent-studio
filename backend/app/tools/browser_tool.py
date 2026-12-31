"""无头浏览器工具（Playwright + 独立持久化 profile）。

- 只使用应用数据目录下的独立浏览器资料夹（browser_profile），绝不读取/修改用户真实浏览器的
  profile、Cookie 或账号数据；
- 支持 JS 渲染页面；同一份 profile 在多次调用间保留 Cookie/登录态；
- 默认关闭，需用户在「工具」页手动开启；只允许 http/https，禁止下载；截图写入工作区并记审计。
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.core.artifacts import register_artifact
from app.core.config import settings
from app.core.context import current_ctx
from app.core.workspace import (
    WorkspaceError,
    add_change,
    audit,
    backup_target,
    load_roots,
    rel_display,
    resolve_in_roots,
)
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

TEXT_LIMIT = 8000


class BrowserArgs(BaseModel):
    action: Literal["open", "extract", "click", "fill", "press", "screenshot", "wait", "back", "close"] = Field(
        description="动作：open 打开网址；extract 提取正文；click 点击元素；fill 填表；press 按键；screenshot 截图；wait 等待；back 后退；close 关闭浏览器"
    )
    url: str | None = Field(default=None, description="open 时必填，http/https 地址")
    selector: str | None = Field(default=None, description="CSS 选择器（click/fill/press/extract 可用）")
    text: str | None = Field(default=None, description="click 时可按可见文字定位（与 selector 二选一）；extract 时可作为正文中必须包含的过滤词")
    value: str | None = Field(default=None, description="fill 要填入的文本")
    key: str | None = Field(default=None, description="press 的按键名，如 Enter / Tab / Escape")
    path: str | None = Field(default=None, description="screenshot 保存路径（相对工作区）；默认 .agent/screenshots/shot-<时间>.png")
    timeout_ms: int = Field(default=15000, ge=1000, le=60000, description="单步超时毫秒，默认 15000")
    start_line: int = Field(default=1, ge=1, description="extract 时起始行（从 1 开始）")
    max_lines: int = Field(default=200, ge=1, le=1000, description="extract 时最多返回行数")
    max_chars: int = Field(default=8000, ge=200, le=20000, description="extract 时最多返回字符数")


class BrowserManager:
    def __init__(self) -> None:
        self._pw = None
        self._ctx = None
        self._page = None
        self._lock = asyncio.Lock()

    async def _ensure(self):
        if self._ctx is not None and self._page is not None:
            return self._page
        from playwright.async_api import async_playwright

        profile = settings.browser_profile_dir
        profile.mkdir(parents=True, exist_ok=True)
        last_err: Exception | None = None
        channels: list[str | None] = []
        env_channel = (getattr(settings, "browser_channel", "") or "").strip()
        if env_channel:
            channels.append(env_channel)
        channels.extend(["msedge", None])
        for channel in channels:
            try:
                self._pw = await async_playwright().start()
                kwargs: dict = {
                    "user_data_dir": str(profile),
                    "headless": True,
                    "viewport": {"width": 1366, "height": 900},
                    "locale": "zh-CN",
                    "accept_downloads": False,
                    "args": ["--no-first-run", "--no-default-browser-check", "--disable-notifications"],
                }
                if channel:
                    kwargs["channel"] = channel
                self._ctx = await self._pw.chromium.launch_persistent_context(**kwargs)
                self._ctx.set_default_timeout(15000)
                pages = self._ctx.pages
                self._page = pages[0] if pages else await self._ctx.new_page()
                return self._page
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                try:
                    if self._pw is not None:
                        await self._pw.stop()
                except Exception:  # noqa: BLE001
                    pass
                self._pw = None
                self._ctx = None
                self._page = None
        raise RuntimeError(
            "无法启动无头浏览器（已尝试系统 Edge 和 Playwright Chromium）。"
            f"请确认本机装有 Microsoft Edge，或在后端环境执行 `playwright install chromium`。原因：{str(last_err)[:200]}"
        )

    async def close(self) -> None:
        try:
            if self._ctx is not None:
                await self._ctx.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._pw is not None:
                await self._pw.stop()
        except Exception:  # noqa: BLE001
            pass
        self._ctx = None
        self._pw = None
        self._page = None


manager = BrowserManager()


async def shutdown_browser() -> None:
    await manager.close()


def _short(text: str, limit: int = 500) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


async def _snapshot(page, limit: int = TEXT_LIMIT) -> tuple[dict, bool]:
    title = ""
    try:
        title = await page.title()
    except Exception:  # noqa: BLE001
        pass
    text = ""
    try:
        text = await page.inner_text("body")
    except Exception:  # noqa: BLE001
        pass
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    truncated = len(text) > limit
    return {"url": page.url, "title": title, "text": text[:limit]}, truncated


async def browser_run(args: BrowserArgs, tool: str = "browser") -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    action = args.action
    started = time.perf_counter()

    if action == "close":
        await manager.close()
        await audit(session_id, tool, "close", "", summary="关闭无头浏览器")
        return ok("已关闭无头浏览器（profile 保留在应用数据目录，下次可继续使用登录态）", {"closed": True})

    async with manager._lock:
        if ctx is not None and ctx.cancel.is_set():
            return fail("操作已中断：用户停止了任务", code="interrupted")
        try:
            page = await asyncio.wait_for(manager._ensure(), timeout=30)
        except Exception as exc:  # noqa: BLE001
            return fail(str(exc) if isinstance(exc, RuntimeError) else f"启动浏览器失败：{exc}", code="browser_unavailable")

        try:
            if action == "open":
                url = (args.url or "").strip()
                if not re.match(r"^https?://", url, flags=re.IGNORECASE):
                    return fail("open 需要 http:// 或 https:// 开头的 url", code="invalid_url")
                # 访问新域名前先请求批准（同一会话内同一域名只问一次）
                from urllib.parse import urlparse

                from app.core import governance

                host = (urlparse(url).hostname or "").lower()
                if host and not await governance.host_approved(session_id, host):
                    if ctx is None:
                        return fail(
                            f"访问新域名 {host} 需要用户确认；当前不是交互式会话，无法请求批准",
                            code="approval_required",
                            data={"url": url, "host": host},
                        )
                    dec = await ctx.ask(
                        kind="network",
                        title=f"访问新网站 {host}",
                        summary=f"将用独立无头浏览器访问 {url}（需要联网）",
                        payload={
                            "url": url,
                            "host": host,
                            "note": "应用会用独立的浏览器会话访问该网站，不会读取或改动你日常浏览器的账号数据；同一会话内同一域名再次访问不再询问。",
                        },
                        permission="联网",
                        method=f"{tool}(url={url})",
                        next_step=f"打开 {host} 并读取页面正文",
                        how=url,
                        risk="high",
                    )
                    if dec.get("decision") != "approve":
                        await audit(session_id, tool, "open", url, ok=False, summary="未执行：用户拒绝访问新域名")
                        return fail("访问未执行：用户拒绝联网访问该网站", code="approval_denied")
                    await governance.approve_host(session_id, host)
                resp = await page.goto(url, wait_until="domcontentloaded", timeout=args.timeout_ms)
                try:
                    await page.wait_for_load_state("networkidle", timeout=min(3500, args.timeout_ms))
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(0.4)
                info, truncated = await _snapshot(page, 1500)
                status = resp.status if resp is not None else None
                summary = f"已打开 {info['title'] or info['url']}（HTTP {status}）"
                await audit(session_id, tool, "open", url, summary=summary)
                return ok(
                    summary + f"；正文预览：{_short(info['text'], 300)}",
                    {"url": info["url"], "title": info["title"], "status": status, "text": info["text"]},
                    truncated=truncated,
                )

            if action == "extract":
                if args.selector:
                    loc = page.locator(args.selector).first
                    if await loc.count() == 0:
                        return fail(f"提取失败：没有找到元素 {args.selector}", code="not_found")
                    text = await loc.inner_text(timeout=args.timeout_ms)
                    text = re.sub(r"\n{3,}", "\n\n", text).strip()
                    info = {"url": page.url, "title": await page.title(), "text": text}
                else:
                    info, _ = await _snapshot(page, 50_000)
                full_text = info["text"] or ""
                if args.text and args.text.lower() not in full_text.lower():
                    return ok(
                        f"已提取页面文字，但其中没有出现「{args.text}」（可能页面还没渲染出该内容）",
                        {
                            "url": info["url"],
                            "title": info["title"],
                            "text": full_text[: args.max_chars],
                            "contains": False,
                        },
                        truncated=len(full_text) > args.max_chars,
                    )
                lines = full_text.splitlines()
                total_lines = len(lines)
                start = args.start_line
                if total_lines and start > total_lines:
                    return fail(f"起始行 {start} 超出页面正文总行数 {total_lines}", code="out_of_range")
                chunk = lines[start - 1 : start - 1 + args.max_lines]
                joined = "\n".join(chunk)
                char_cut = len(joined) > args.max_chars
                if char_cut:
                    joined = joined[: args.max_chars]
                end_line = start + len(chunk) - 1 if chunk else start - 1
                more_lines = start - 1 + len(chunk) < total_lines
                truncated = char_cut or more_lines
                data = {
                    "url": info["url"],
                    "title": info["title"],
                    "text": joined,
                    "contains": True,
                    "total_lines": total_lines,
                    "start_line": start,
                    "end_line": end_line,
                }
                next_start: int | None = None
                if char_cut:
                    next_start = max(start, end_line)
                elif more_lines:
                    next_start = start - 1 + len(chunk) + 1
                if next_start is not None:
                    data["next_start_line"] = next_start
                summary = (
                    f"提取正文 {len(joined)} 字（第 {start}-{end_line} 行 / 共 {total_lines} 行）："
                    f"{info['title'] or info['url']}"
                )
                if truncated:
                    summary += "（已截断）"
                    if next_start is not None:
                        summary += f"，下一页从 start_line={next_start} 继续"
                await audit(session_id, tool, "extract", info["url"], summary=summary)
                return ok(summary, data, truncated=truncated)

            if action == "click":
                if not args.selector and not args.text:
                    return fail("click 需要 selector（CSS 选择器）或 text（可见文字）", code="invalid_args")
                if args.selector:
                    loc = page.locator(args.selector).first
                    if await loc.count() == 0:
                        return fail(f"点击失败：没有找到元素 {args.selector}", code="not_found")
                    await loc.click(timeout=args.timeout_ms)
                else:
                    loc = page.get_by_text(args.text or "", exact=False).first
                    if await loc.count() == 0:
                        return fail(f"点击失败：页面上没有文字「{args.text}」", code="not_found")
                    await loc.click(timeout=args.timeout_ms)
                try:
                    await page.wait_for_load_state("networkidle", timeout=2500)
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(0.4)
                info, _ = await _snapshot(page, 800)
                summary = f"已点击 {args.selector or ('文字「' + (args.text or '') + '」')} → {info['title'] or info['url']}"
                await audit(session_id, tool, "click", args.selector or args.text or "", summary=summary)
                return ok(
                    summary + f"；页面预览：{_short(info['text'], 200)}",
                    {"url": info["url"], "title": info["title"], "text": info["text"]},
                )

            if action == "fill":
                if not args.selector or args.value is None:
                    return fail("fill 需要 selector 和 value", code="invalid_args")
                loc = page.locator(args.selector).first
                if await loc.count() == 0:
                    return fail(f"填表失败：没有找到输入框 {args.selector}", code="not_found")
                await loc.fill(args.value, timeout=args.timeout_ms)
                summary = f"已在 {args.selector} 填入 {len(args.value)} 个字符"
                await audit(session_id, tool, "fill", args.selector, summary=summary)
                return ok(summary, {"selector": args.selector, "length": len(args.value), "url": page.url})

            if action == "press":
                key = (args.key or "").strip()
                if not key:
                    return fail("press 需要 key，例如 Enter", code="invalid_args")
                if args.selector:
                    loc = page.locator(args.selector).first
                    if await loc.count() == 0:
                        return fail(f"按键失败：没有找到元素 {args.selector}", code="not_found")
                    await loc.press(key, timeout=args.timeout_ms)
                else:
                    await page.keyboard.press(key)
                try:
                    await page.wait_for_load_state("networkidle", timeout=2500)
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(0.3)
                info, _ = await _snapshot(page, 500)
                summary = f"已按下 {key} → {info['title'] or info['url']}"
                await audit(session_id, tool, "press", key, summary=summary)
                return ok(summary, {"url": info["url"], "title": info["title"], "text": info["text"]})

            if action == "screenshot":
                root, roots = await load_roots()
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                raw_path = (args.path or f".agent/screenshots/shot-{stamp}.png").strip()
                target = resolve_in_roots(raw_path, roots)
                if target.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                    return fail("截图路径需以 .png / .jpg 结尾", code="invalid_args")
                if target.is_dir():
                    return fail("截图路径是一个目录", code="is_dir")
                existed = target.exists()
                rel0 = rel_display(target, root)
                if ctx is None:
                    return fail("截图会写入工作区文件，需要用户确认；当前不是交互式会话", code="approval_required")
                dec = await ctx.ask(
                    kind="file_write",
                    title=(f"覆盖截图 {rel0}" if existed else f"保存截图 {rel0}"),
                    summary=("截图目标文件已存在，需要确认覆盖" if existed else f"将把当前页面截图保存到 {rel0}"),
                    payload={
                        "path": rel0,
                        "abs_path": str(target),
                        "mode": "overwrite" if existed else "create",
                        "size_before": target.stat().st_size if existed else 0,
                        "detail": (
                            "覆盖已有截图文件（旧文件会先备份，可撤销）"
                            if existed
                            else f"新截图文件 {rel0}（保存后可预览、可撤销）"
                        ),
                    },
                    permission="写入截图",
                    method=f"{tool}(path={rel0})",
                    next_step=f"保存当前页面截图到 {rel0} 并登记为可预览图片",
                    how=rel0,
                    risk="high" if existed else "low",
                    remember_key=None if existed else "browser_screenshot:create",
                )
                if dec.get("decision") != "approve":
                    reason = dec.get("reason") or "用户拒绝保存截图"
                    await audit(session_id, tool, "screenshot", rel0, ok=False, summary=f"未执行：{reason}")
                    return fail(f"截图未执行：{reason}", code="approval_denied")
                target.parent.mkdir(parents=True, exist_ok=True)
                backup_path = ""
                if existed:
                    backup_path, _ = backup_target(target)
                await page.screenshot(path=str(target), full_page=True, type="png" if not target.suffix.lower().endswith((".jpg", ".jpeg")) else "jpeg")
                size = target.stat().st_size
                rel = rel_display(target, root)
                change_id = await add_change(
                    session_id, tool, path=target, kind="write" if existed else "create",
                    existed=existed, backup_path=backup_path, note="screenshot",
                )
                art = await register_artifact(session_id, target, "image", title=Path(rel).name)
                info, _ = await _snapshot(page, 200)
                summary = f"已截图 {rel}（{size} 字节）：{info['title'] or info['url']}"
                await audit(session_id, tool, "screenshot", rel, summary=summary, detail={"size": size, "change_id": change_id})
                return ok(
                    summary,
                    {
                        "path": rel,
                        "size": size,
                        "mtime": datetime.fromtimestamp(target.stat().st_mtime).astimezone().isoformat(),
                        "change_id": change_id,
                        "url": info["url"],
                        "title": info["title"],
                        "artifact_id": art["id"],
                        "preview": art,
                    },
                )

            if action == "wait":
                ms = min(args.timeout_ms, 10000)
                await page.wait_for_timeout(ms)
                info, _ = await _snapshot(page, 500)
                return ok(f"已等待 {ms} ms", {"url": info["url"], "title": info["title"], "text": info["text"]})

            if action == "back":
                await page.go_back(wait_until="domcontentloaded")
                info, _ = await _snapshot(page, 500)
                await audit(session_id, tool, "back", info["url"], summary=f"后退到 {info['url']}")
                return ok(f"已后退到 {info['title'] or info['url']}", {"url": info["url"], "title": info["title"], "text": info["text"]})

            return fail(f"不支持的动作：{action}", code="invalid_action")
        except Exception as exc:  # noqa: BLE001
            msg = f"{action} 失败：{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
            await audit(session_id, tool, action, args.url or args.selector or "", ok=False, summary=msg)
            return fail(msg, code="browser_error")
        finally:
            _ = time.perf_counter() - started


# ---------------------------------------------------------------------------
# 对模型暴露的五个独立工具（默认全部关闭，用户在「工具」页按需开启）
# 共用同一份独立 profile（browser_profile），同一会话内可以连续 open → click/type → extract → screenshot
# ---------------------------------------------------------------------------


class BrowserOpenArgs(BaseModel):
    url: str = Field(description="要打开的完整地址，必须以 http:// 或 https:// 开头")
    timeout_ms: int = Field(default=20000, ge=1000, le=60000, description="页面加载超时毫秒，默认 20000")


class BrowserClickArgs(BaseModel):
    selector: str | None = Field(default=None, description="要点击元素的 CSS 选择器（与 text 二选一）")
    text: str | None = Field(default=None, description="按页面上可见的文字定位并点击（与 selector 二选一，模糊匹配第一个）")
    timeout_ms: int = Field(default=15000, ge=1000, le=60000, description="动作超时毫秒，默认 15000")


class BrowserTypeArgs(BaseModel):
    selector: str = Field(description="输入框 / 文本域的 CSS 选择器")
    value: str = Field(description="要填入的文字")
    timeout_ms: int = Field(default=15000, ge=1000, le=60000, description="动作超时毫秒，默认 15000")


class BrowserScreenshotArgs(BaseModel):
    path: str | None = Field(
        default=None, description="保存路径（相对工作区，.png 或 .jpg）；留空默认 .agent/screenshots/shot-<时间>.png"
    )
    timeout_ms: int = Field(default=15000, ge=1000, le=60000, description="动作超时毫秒，默认 15000")


class BrowserExtractArgs(BaseModel):
    selector: str | None = Field(default=None, description="只提取该 CSS 选择器元素内的文字；留空提取整页正文")
    text: str | None = Field(default=None, description="可选检查词：正文不含该词时返回 contains=false，提示页面可能还没渲染出来")
    start_line: int = Field(default=1, ge=1, description="起始行（从 1 开始），用于分页读长页面")
    max_lines: int = Field(default=200, ge=1, le=1000, description="最多返回多少行")
    max_chars: int = Field(default=8000, ge=200, le=20000, description="最多返回多少字符")


async def browser_open_run(args: BrowserOpenArgs) -> str:
    return await browser_run(BrowserArgs(action="open", url=args.url, timeout_ms=args.timeout_ms), tool="browser_open")


async def browser_click_run(args: BrowserClickArgs) -> str:
    return await browser_run(
        BrowserArgs(action="click", selector=args.selector, text=args.text, timeout_ms=args.timeout_ms), tool="browser_click"
    )


async def browser_type_run(args: BrowserTypeArgs) -> str:
    return await browser_run(
        BrowserArgs(action="fill", selector=args.selector, value=args.value, timeout_ms=args.timeout_ms), tool="browser_type"
    )


async def browser_screenshot_run(args: BrowserScreenshotArgs) -> str:
    return await browser_run(
        BrowserArgs(action="screenshot", path=args.path, timeout_ms=args.timeout_ms), tool="browser_screenshot"
    )


async def browser_extract_run(args: BrowserExtractArgs) -> str:
    return await browser_run(
        BrowserArgs(
            action="extract",
            selector=args.selector,
            text=args.text,
            start_line=args.start_line,
            max_lines=args.max_lines,
            max_chars=args.max_chars,
        ),
        tool="browser_extract",
    )


register(
    ToolSpec(
        name="browser_open",
        display_name="浏览器 · 打开网页",
        description=(
            "用应用自带的独立无头浏览器打开一个网页（能执行 JS、保留登录态，不碰用户日常浏览器），"
            "返回页面标题、最终 URL、HTTP 状态码和正文预览。需要 JS 渲染、登录态或后续点击/填表的页面用它；"
            "只读静态接口或简单网页用 http_request 更省事。访问新域名会先弹出批准卡片（同一会话内同一域名只问一次）。"
            "后续的点击 / 填表 / 提取 / 截图都作用在这个已打开的页面上。"
        ),
        category="net",
        args_model=BrowserOpenArgs,
        handler=browser_open_run,
        default_enabled=False,
        danger=True,
    )
)

register(
    ToolSpec(
        name="browser_click",
        display_name="浏览器 · 点击元素",
        description=(
            "点击当前已打开页面上的元素（CSS selector 或可见文字二选一），返回点击后页面的标题与正文预览。"
            "必须先用 browser_open 打开页面；元素找不到时返回 code=not_found，先 browser_extract 看页面结构，不要盲目重试同一 selector。"
        ),
        category="net",
        args_model=BrowserClickArgs,
        handler=browser_click_run,
        default_enabled=False,
        danger=True,
    )
)

register(
    ToolSpec(
        name="browser_type",
        display_name="浏览器 · 填写输入框",
        description=(
            "往当前已打开页面的输入框 / 文本域（CSS selector）里填入文字，返回是否填写成功。"
            "必须先用 browser_open 打开页面；找不到元素时返回 code=not_found。需要提交时可接着用 browser_click 点提交按钮。"
        ),
        category="net",
        args_model=BrowserTypeArgs,
        handler=browser_type_run,
        default_enabled=False,
        danger=True,
    )
)

register(
    ToolSpec(
        name="browser_screenshot",
        display_name="浏览器 · 截图",
        description=(
            "把当前已打开页面整页截图并保存为工作区里的 .png / .jpg 文件（需先 browser_open）。"
            "截图会写入工作区，因此保存前一定先弹批准卡片（新建低风险、可在当前会话记住；覆盖已有文件每次必问）；"
            "保存后可内嵌预览、可撤销，返回 path、size、artifact_id。"
        ),
        category="net",
        args_model=BrowserScreenshotArgs,
        handler=browser_screenshot_run,
        default_enabled=False,
        danger=True,
    )
)

register(
    ToolSpec(
        name="browser_extract",
        display_name="浏览器 · 提取正文",
        description=(
            "提取当前已打开页面的正文（或用 selector 指定元素内的文字），按行分页返回，比 browser_open 的正文预览更完整。"
            "必须先用 browser_open 打开页面；用 start_line / max_lines / max_chars 分页，truncated=true 时 data.next_start_line 是下一页起点。"
        ),
        category="net",
        args_model=BrowserExtractArgs,
        handler=browser_extract_run,
        default_enabled=False,
        danger=True,
    )
)
