"""执行验证器（M3）：把任务规划器里 StepVerify 的判据变成可执行的验证。

定位：执行完一步后判定「到底生效没有」，返回 VerifyResult{verified, reason, observed, channel, elapsed_ms}；
这是「执行后验证 + 失败重试 / 重规划」的判定来源，也是评测脚本统计成功率的依据。

设计要点：
- 纯逻辑 + 采集器可注入（sources），离线可测；
- 采集一律复用现有实现（desktop_tool 的窗口列表 / UIA 树、browser_tool 的无头页面），不另写一套；
- 任何异常都不外抛，统一收成 verified=false + 可读 reason；
- 依赖不可用（非 Windows / 缺 pywinauto、pyautogui）→ verified=false 且 observed["deps_missing"]=true；
- 只读：不写文件、不动键鼠、不弹审批卡。
"""

from __future__ import annotations

import asyncio
import inspect
import time
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, Field

VALID_KINDS = ("window_title_contains", "url_contains", "ui_contains", "screenshot_changed", "none")
_CHANNELS = {
    "window_title_contains": "os",
    "ui_contains": "uia",
    "url_contains": "browser",
    "screenshot_changed": "screenshot",
}
_POLL_STEP = 0.4  # 轮询步长（秒）
_DEFAULT_TIMEOUT = 1.5
_MAX_TIMEOUT = 10.0
_DIFF_SIZE = (64, 36)  # 截图比较的缩略尺寸（灰度）
_CHANGE_THRESHOLD = 0.01  # 差异像素占比 ≥ 1% 判为画面变化
_ADDRESS_BAR_NAMES = ("地址", "address", "搜索或输入网址")
_MAX_REASON = 400


class VerifyResult(BaseModel):
    """一次验证的结果（人读 reason + 可核对的 observed）。"""

    verified: bool
    kind: str = ""
    reason: str = ""
    observed: dict[str, Any] = Field(default_factory=dict)
    channel: str = ""  # os | uia | browser | screenshot | ""
    elapsed_ms: int = 0


class _DepsMissing(RuntimeError):
    """桌面/截图依赖不可用。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _norm(s: Any) -> str:
    """匹配一律忽略大小写、去首尾空白。"""
    return str(s or "").strip().lower()


def _source(sources: Any, key: str) -> Callable[..., Any] | None:
    """取注入的采集函数；未提供或不可调用返回 None（退回真实采集）。"""
    if isinstance(sources, dict):
        fn = sources.get(key)
        if callable(fn):
            return fn
    return None


def _require_desktop():
    """延迟导入桌面依赖；不可用时抛 _DepsMissing。返回 (pyautogui, pywinauto)。"""
    from app.tools import desktop_tool

    deps = desktop_tool._require_deps()
    if deps is None:
        raise _DepsMissing("桌面依赖不可用（仅支持 Windows，需安装 pywinauto / pyautogui）")
    pyautogui, pywinauto, _pyperclip = deps
    return pyautogui, pywinauto


# ---------------------------------------------------------------------------
# window_title_contains
# ---------------------------------------------------------------------------


def _norm_title_items(raw: Any) -> list[dict[str, Any]]:
    """把 _list_windows 或注入的标题列表归一成 [{title, process, visible}]。"""
    if isinstance(raw, dict):
        raw = raw.get("windows") or raw.get("titles") or []
    out: list[dict[str, Any]] = []
    if not isinstance(raw, (list, tuple)):
        return out
    for item in raw:
        if isinstance(item, str):
            out.append({"title": item, "process": "", "visible": True})
        elif isinstance(item, dict):
            out.append(
                {
                    "title": str(item.get("title") or ""),
                    "process": str(item.get("process") or ""),
                    "visible": bool(item.get("visible", True)),
                }
            )
    return out


def _collect_titles(sources: Any) -> list[dict[str, Any]]:
    fn = _source(sources, "titles")
    if fn is not None:
        return _norm_title_items(fn())
    _pyautogui, pywinauto = _require_desktop()
    from app.tools import desktop_tool

    return _norm_title_items(desktop_tool._list_windows(pywinauto, with_process=True))


async def _verify_title(value: str, window: str, wait: float, sources: Any, done) -> VerifyResult:
    nv = _norm(value)
    nw = _norm(window)
    deadline = time.monotonic() + wait
    while True:
        items = await asyncio.to_thread(_collect_titles, sources)
        visible = [it for it in items if it.get("visible", True)]
        if nw:
            scoped = [
                it
                for it in visible
                if nw in _norm(it.get("title")) or nw in _norm(it.get("process"))
            ]
        else:
            scoped = visible
        titles = [(it.get("title") or "").strip() for it in scoped]
        titles = [t for t in titles if t][:5]
        matched = ""
        for it in scoped:
            t = (it.get("title") or "").strip()
            if t and nv in _norm(t):
                matched = t
                break
        observed: dict[str, Any] = {"titles": titles, "matched_title": matched}
        if window:
            observed["window"] = window
        if matched:
            return done(True, f"可见窗口标题「{matched[:60]}」包含「{value}」", observed)
        scope = f"标题或进程名含「{window}」的窗口" if window else "可见窗口"
        sample = "；".join(titles[:3]) or "无"
        last = done(
            False,
            f"{scope}里没有标题包含「{value}」的窗口（候选 {len(scoped)} 个：{sample}）",
            observed,
        )
        if time.monotonic() >= deadline:
            return last
        await asyncio.sleep(min(_POLL_STEP, max(0.0, deadline - time.monotonic())))


# ---------------------------------------------------------------------------
# ui_contains
# ---------------------------------------------------------------------------


def _norm_nodes(nodes: Any) -> list[dict[str, str]]:
    """把注入或采集到的节点归一成 [{"name": str, "value": str}]（缺 value 键按空串处理）。"""
    out: list[dict[str, str]] = []
    for n in nodes or []:
        if isinstance(n, str):
            out.append({"name": n, "value": ""})
        elif isinstance(n, dict):
            out.append({"name": str(n.get("name") or ""), "value": str(n.get("value") or "")})
    return out


def _collect_ui_nodes(sources: Any, window: str) -> dict[str, Any]:
    """返回 {"window": 窗口标题, "nodes": [{"name","value"}...], "error": ""}。"""
    fn = _source(sources, "ui_nodes")
    if fn is not None:
        raw = fn(window)
        if isinstance(raw, dict):
            if raw.get("error"):
                return {"window": str(raw.get("window") or ""), "nodes": [], "error": str(raw.get("error"))}
            nodes = raw.get("nodes")
            if nodes is None:
                nodes = raw.get("elements") or []
            return {"window": str(raw.get("window") or ""), "nodes": _norm_nodes(nodes), "error": ""}
        return {"window": "", "nodes": _norm_nodes(raw), "error": ""}

    pyautogui, pywinauto = _require_desktop()
    from app.tools import desktop_tool

    win, err = desktop_tool._pick_window(pywinauto, window or "")
    if win is None:
        return {"window": "", "nodes": [], "error": err or "当前没有可见的顶层窗口"}
    # 先截屏触发渲染，再读树（Electron 应用的无障碍树懒加载）
    try:
        pyautogui.screenshot()
    except Exception:  # noqa: BLE001
        pass
    title = ""
    try:
        title = win.window_text() or ""
    except Exception:  # noqa: BLE001
        pass
    try:
        nodes = desktop_tool._collect_tree(win, max_depth=6, max_nodes=300, with_values=True)
    except Exception as exc:  # noqa: BLE001
        return {"window": title, "nodes": [], "error": f"{type(exc).__name__}: {str(exc)[:80]}"}
    return {"window": title, "nodes": _norm_nodes(nodes), "error": ""}


async def _verify_ui(value: str, window: str, wait: float, sources: Any, done) -> VerifyResult:
    nv = _norm(value)
    deadline = time.monotonic() + wait
    while True:
        info = await asyncio.to_thread(_collect_ui_nodes, sources, window)
        if info["error"]:
            last = done(
                False,
                f"窗口未找到：{info['error'][:200]}",
                {"window": info["window"] or window, "node_count": 0, "matched": "", "matched_field": ""},
            )
        else:
            nodes = info["nodes"]
            matched = ""
            matched_field = ""
            # 先比元素名称，再比元素 Value（输入框文本）
            for n in nodes:
                if nv in _norm(n["name"]):
                    matched, matched_field = n["name"], "name"
                    break
            if not matched:
                for n in nodes:
                    if n["value"] and nv in _norm(n["value"]):
                        matched, matched_field = n["value"], "value"
                        break
            label = (info["window"] or window or "目标窗口")[:40]
            observed = {
                "window": info["window"] or window,
                "node_count": len(nodes),
                "matched": matched,
                "matched_field": matched_field,
            }
            if matched:
                return done(True, f"窗口「{label}」的元素中找到「{matched[:40]}」（{matched_field}）", observed)
            last = done(
                False,
                f"窗口「{label}」的 {len(nodes)} 个元素中没有名称或内容包含「{value}」的",
                observed,
            )
        if time.monotonic() >= deadline:
            return last
        await asyncio.sleep(min(_POLL_STEP, max(0.0, deadline - time.monotonic())))


# ---------------------------------------------------------------------------
# url_contains
# ---------------------------------------------------------------------------


def _url_from_elements(elements: Any) -> str:
    """从候选 UIA 元素里按「control_type=Edit 且 name 含地址栏关键词」找地址并取 Value。"""
    for el in elements or []:
        try:
            info = el.element_info
            ctype = str(info.control_type or "")
            name = str(info.name or "")
        except Exception:  # noqa: BLE001
            continue
        low = name.lower()
        if ctype == "Edit" and any(k in low for k in _ADDRESS_BAR_NAMES):
            try:
                val = str(el.get_value() or "").strip()
            except Exception:  # noqa: BLE001
                val = ""
            if val:
                return val
    return ""


def read_address_bar_url(window: str) -> tuple[str, str]:
    """从可见浏览器窗口的地址栏 UIA 读当前 URL；返回 (url, 失败说明)。

    先只取 control_type="Edit" 的候选控件（冷启动时全量遍历 UIA 树可达数十秒），
    拿不到再退回 Win.descendants() 全量遍历；两条路径都失败时错误文案保持不变。
    """
    pyautogui, pywinauto = _require_desktop()
    from app.tools import desktop_tool

    keys: list[str] = []
    for key in ([window] if window else []) + ["msedge", "chrome", "firefox"]:
        if key and key.lower() not in [k.lower() for k in keys]:
            keys.append(key)
    if not keys:
        keys = ["msedge"]
    reasons: list[str] = []
    for key in keys[:3]:
        win, err = desktop_tool._pick_window(pywinauto, key)
        if win is None:
            reasons.append(err or f"未找到窗口 {key}")
            continue
        try:
            pyautogui.screenshot()
        except Exception:  # noqa: BLE001
            pass
        # ① 窄过滤：只取 Edit 控件
        try:
            edits = win.descendants(control_type="Edit")
        except Exception:  # noqa: BLE001 —— 窄过滤不支持/失败时直接走全量
            edits = None
        if edits is not None:
            val = _url_from_elements(edits)
            if val:
                return val, ""
        # ② 退回全量遍历
        try:
            descendants = win.descendants()
        except Exception as exc:  # noqa: BLE001
            reasons.append(f"窗口「{key}」元素读取失败（{type(exc).__name__}）")
            continue
        val = _url_from_elements(descendants)
        if val:
            return val, ""
        reasons.append(f"窗口「{key}」未读到地址栏输入框的值")
    return "", "；".join(reasons[:3]) or "未找到可用的浏览器窗口"


# 兼容旧名（内部/旧调用点仍可用）
_real_address_bar_url = read_address_bar_url


async def _collect_url(sources: Any, window: str) -> dict[str, Any]:
    """返回 {"url": str, "source": "headless"|"address_bar"|"", "tried": [说明]}。"""
    tried: list[str] = []
    # ① 无头浏览器已开 → 直接用 page.url
    page = None
    try:
        from app.tools import browser_tool

        page = getattr(browser_tool.manager, "_page", None)
    except Exception:  # noqa: BLE001
        page = None
    if page is not None:
        try:
            u = getattr(page, "url", "")
            if inspect.isawaitable(u):
                u = await u
            url = str(u or "").strip()
            if url:
                return {"url": url, "source": "headless", "tried": tried}
            tried.append("无头浏览器页面地址为空")
        except Exception as exc:  # noqa: BLE001
            tried.append(f"无头浏览器读取失败（{type(exc).__name__}）")
    else:
        tried.append("无头浏览器未打开")

    # ② 地址栏 UIA
    fn = _source(sources, "current_url")
    if fn is not None:
        url = str(fn(window) or "").strip()
        if url:
            return {"url": url, "source": "address_bar", "tried": tried}
        tried.append("地址栏未读到 URL")
        return {"url": "", "source": "", "tried": tried}
    url, err = await asyncio.to_thread(read_address_bar_url, window)
    if url:
        return {"url": url, "source": "address_bar", "tried": tried}
    tried.append(f"地址栏：{err[:160]}")
    return {"url": "", "source": "", "tried": tried}


async def _verify_url(value: str, window: str, wait: float, sources: Any, done) -> VerifyResult:
    nv = _norm(value)
    deadline = time.monotonic() + wait
    while True:
        info = await _collect_url(sources, window)
        url = info["url"]
        if url:
            observed = {"url": url[:300], "source": info["source"]}
            if nv in _norm(url):
                return done(True, f"当前页面地址「{url[:120]}」包含「{value}」（来源：{info['source']}）", observed)
            last = done(False, f"当前页面地址「{url[:120]}」不包含「{value}」（来源：{info['source']}）", observed)
        else:
            tried = info["tried"]
            last = done(
                False,
                f"未能获取浏览器地址（已尝试：{'；'.join(tried[:4]) or '无头浏览器与地址栏均无结果'}）",
                {"url": "", "source": "", "tried": tried[:6]},
            )
        if time.monotonic() >= deadline:
            return last
        await asyncio.sleep(min(_POLL_STEP, max(0.0, deadline - time.monotonic())))


# ---------------------------------------------------------------------------
# screenshot_changed
# ---------------------------------------------------------------------------


def _resolve_baseline(raw: str) -> tuple[Path | None, str]:
    """解析基线截图路径：已存在的绝对 png 路径，或工作区内的相对路径。"""
    from app.core.config import settings
    from app.core.workspace import is_within

    p = Path(raw).expanduser()
    if p.is_absolute():
        if p.is_file():
            return p, ""
        return None, f"绝对路径文件不存在：{raw[:120]}"
    ws = settings.workspace_dir
    try:
        cand = (ws / p).resolve()
    except Exception as exc:  # noqa: BLE001
        return None, f"路径无效（{type(exc).__name__}）"
    if not is_within(cand, ws):
        return None, "相对路径越出了工作区"
    if not cand.is_file():
        return None, f"工作区中不存在文件：{raw[:120]}"
    return cand, ""


def _small_gray(img: Any):
    """缩到 64×36 灰度小图（PIL），用于快速像素级比较。"""
    from PIL import Image

    g = img.convert("L")
    if g.size != _DIFF_SIZE:
        g = g.resize(_DIFF_SIZE, Image.Resampling.BOX)
    return g


def _diff_ratio(a: Any, b: Any) -> float:
    """两张 64×36 灰度小图的差异像素占比（0–1）。"""
    from PIL import ImageChops

    diff = ImageChops.difference(a, b)
    hist = diff.histogram()
    total = _DIFF_SIZE[0] * _DIFF_SIZE[1]
    if total <= 0:
        return 0.0
    changed = total - int(hist[0]) if hist else 0
    return changed / total


def _grab(sources: Any):
    fn = _source(sources, "grab_screen")
    if fn is not None:
        img = fn()
    else:
        pyautogui, _pywinauto = _require_desktop()
        from app.tools import desktop_tool

        desktop_tool._ensure_failsafe()
        img = pyautogui.screenshot()
    if img is None:
        raise ValueError("截屏结果为空")
    return img


async def _verify_screenshot(wait: float, baseline: str, sources: Any, done) -> VerifyResult:
    base_small = None
    if baseline:
        path, err = _resolve_baseline(baseline)
        if path is None:
            return done(
                False,
                f"基线截图不可用：{err}",
                {"changed_ratio": 0.0, "samples": 0, "baseline_used": False},
            )
        try:
            from PIL import Image

            with Image.open(path) as im:
                base_small = _small_gray(im)
                base_small.load()
        except Exception as exc:  # noqa: BLE001
            return done(
                False,
                f"基线截图无法读取（{type(exc).__name__}: {str(exc)[:40]}）",
                {"changed_ratio": 0.0, "samples": 0, "baseline_used": False},
            )

    deadline = time.monotonic() + wait

    if base_small is not None:
        # 给了基线：当前屏 vs 基线，差异 ≥ 1% 判为变化
        samples = 0
        while True:
            cur = _small_gray(await asyncio.to_thread(_grab, sources))
            samples += 1
            ratio = _diff_ratio(base_small, cur)
            observed = {"changed_ratio": round(ratio, 4), "samples": samples, "baseline_used": True}
            if ratio >= _CHANGE_THRESHOLD:
                return done(True, f"屏幕相对基线变化 {ratio * 100:.2f}%（≥1%），判定已生效", observed)
            last = done(False, f"屏幕相对基线仅变化 {ratio * 100:.2f}%（<1%），未发现变化", observed)
            if time.monotonic() >= deadline:
                return last
            await asyncio.sleep(min(_POLL_STEP, max(0.0, deadline - time.monotonic())))

    # 没给基线：相邻两次采样差异 ≥ 1% 即通过（至少比较一次，timeout=0 也一样）
    prev_small = _small_gray(await asyncio.to_thread(_grab, sources))
    samples = 1
    compared = 0
    last = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 and compared > 0:
            return last
        await asyncio.sleep(_POLL_STEP if remaining <= 0 else min(_POLL_STEP, remaining))
        cur = _small_gray(await asyncio.to_thread(_grab, sources))
        samples += 1
        compared += 1
        ratio = _diff_ratio(prev_small, cur)
        observed = {"changed_ratio": round(ratio, 4), "samples": samples, "baseline_used": False}
        if ratio >= _CHANGE_THRESHOLD:
            return done(True, f"相邻两次采样画面变化 {ratio * 100:.2f}%（≥1%）", observed)
        last = done(
            False,
            f"未给基线且 {wait:g} 秒内画面无变化（{samples} 次采样，最大变化 {ratio * 100:.2f}%）",
            observed,
        )
        prev_small = cur


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------


async def verify_condition(
    kind: str,
    value: str = "",
    *,
    window: str = "",
    timeout: float = _DEFAULT_TIMEOUT,
    baseline: str = "",
    sources: dict | None = None,
) -> VerifyResult:
    """验证一条判据是否成立（任何异常都不外抛，统一收成 verified=false + reason）。"""
    t0 = time.monotonic()
    kind_s = str(kind or "").strip()
    channel = _CHANNELS.get(kind_s, "")
    raw_value = str(value or "").strip()
    raw_window = str(window or "").strip()

    def done(verified: bool, reason: str, observed: dict[str, Any] | None = None, ch: str | None = None) -> VerifyResult:
        return VerifyResult(
            verified=bool(verified),
            kind=kind_s,
            reason=str(reason or "")[:_MAX_REASON],
            observed=dict(observed or {}),
            channel=channel if ch is None else ch,
            elapsed_ms=int((time.monotonic() - t0) * 1000),
        )

    try:
        if kind_s == "none":
            return done(
                True,
                "该步未配置判据（kind=none），按执行成功处理",
                {"no_criterion": True},
                ch="",
            )
        if kind_s not in _CHANNELS:
            return done(False, f"不支持的判据 kind={kind_s or '(空)'}", {}, ch="")
        try:
            wait = float(timeout)
        except (TypeError, ValueError):
            wait = _DEFAULT_TIMEOUT
        wait = max(0.0, min(wait, _MAX_TIMEOUT))

        if kind_s in ("window_title_contains", "ui_contains", "url_contains") and not _norm(raw_value):
            return done(
                False,
                f"判据 {kind_s} 缺少 value（匹配串为空），无法判定是否生效",
                {"value_empty": True},
            )

        if kind_s == "window_title_contains":
            return await _verify_title(raw_value, raw_window, wait, sources, done)
        if kind_s == "ui_contains":
            return await _verify_ui(raw_value, raw_window, wait, sources, done)
        if kind_s == "url_contains":
            return await _verify_url(raw_value, raw_window, wait, sources, done)
        if kind_s == "screenshot_changed":
            return await _verify_screenshot(wait, str(baseline or "").strip(), sources, done)
        return done(False, f"不支持的判据 kind={kind_s}", {}, ch="")
    except _DepsMissing as exc:
        return done(False, f"依赖不可用：{str(exc)[:120]}", {"deps_missing": True})
    except Exception as exc:  # noqa: BLE001 —— 验证器绝不外抛
        return done(
            False,
            f"验证过程异常（{type(exc).__name__}: {str(exc)[:40]}）",
            {"error": type(exc).__name__},
        )
