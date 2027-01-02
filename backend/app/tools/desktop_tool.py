"""桌面操作工具（Computer Use）：截屏、UIA 无障碍树、鼠标键盘输入、窗口管理。

设计原则（与调研结论一致）：
- 感知优先：desktop_ui_tree 读 Windows UIA 无障碍树（结构化、窗口移动不失效），
  Electron 应用树懒加载——先触发一次截屏刷新再读树；
- 元素操作优先、坐标兜底：desktop_input 支持 ref（ui_tree 返回的元素编号）与
  0-1000 归一化坐标两种定位；UIA 覆盖不到的自绘界面再用坐标；
- 动作后验证：desktop_input 执行后自动回读目标元素状态（位置/可用性/焦点），
  并建议模型用 desktop_screenshot / desktop_ui_tree 复核画面；
- 全部输入与窗口类动作先弹批准卡片（risk=high，不提供"记住"），截屏写入工作区
  属新建文件低风险、可会话内记住；一切动作写审计日志；
- 依赖 pywinauto / pyautogui / pyperclip，未安装时返回 deps_missing 并附安装命令。
"""

from __future__ import annotations

import asyncio
import base64
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.artifacts import register_artifact
from app.core.config import settings
from app.core.context import current_ctx
from app.core.workspace import audit
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

SCREENSHOT_DIR = ".agent/screenshots"
NORM = 1000.0  # 坐标归一化上限：模型一律输出 0-1000，后端换算成真实像素

# ui_tree 结果缓存：tree_id -> {"window": 标题, "elements": {ref: {...}}}
_TREE_CACHE: dict[str, dict[str, Any]] = {}
_TREE_CACHE_MAX = 5

_DEPS_INSTALL = "pip install pywinauto pyautogui pyperclip"


def _require_deps() -> tuple[type[Any], type[Any], Any] | None:
    """延迟导入桌面依赖；未安装返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        import pyautogui  # noqa: F401
        import pyperclip
        import pywinauto  # noqa: F401

        return pyautogui, pywinauto, pyperclip
    except Exception:  # noqa: BLE001
        return None


def _ensure_failsafe() -> None:
    """PyAutoGUI 的紧急制动：鼠标甩到屏幕左上角立即中止，防失控。"""
    import pyautogui

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.08


# ---------------------------------------------------------------------------
# 视觉模型（kind=vision 的模型配置；OpenAI 兼容多模态接口）
# ---------------------------------------------------------------------------

_VISION_PROMPT = (
    "你在为一个桌面自动化 Agent 描述屏幕截图。请用中文简要输出："
    "1) 当前屏幕上最前面的 1-3 个窗口/应用及其大致状态；"
    "2) 可见的可交互元素（按钮/输入框/链接/菜单），逐条给出名称与所在区域（如右上、中部列表第三行）；"
    "3) 弹窗、对话框、报错或需要特别注意的状态。"
    "只描述确实看到的内容，不要臆测。总长不超过 300 字。"
)


async def _describe_screenshot(png_path: Path) -> dict[str, Any]:
    """调用视觉模型描述截图；未配置或失败时返回降级说明。"""
    try:
        from sqlalchemy import select

        from app.core.security import decrypt_secret
        from app.db.models import ModelConfig
        from app.db.session import SessionLocal
        from app.llm.gateway import ChatTarget, build_chat_model

        async with SessionLocal() as db:
            row = (
                await db.execute(
                    select(ModelConfig)
                    .where(ModelConfig.kind == "vision")
                    .order_by(ModelConfig.is_default.desc(), ModelConfig.id.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        if row is None:
            return {"available": False, "reason": "尚未配置视觉模型：请在「设置 → 模型配置」添加类型为「视觉模型」的配置（OpenAI 兼容多模态模型）"}
        api_key = decrypt_secret(row.api_key_enc) if row.api_key_enc else ""
        model = build_chat_model(ChatTarget(base_url=row.base_url, api_key=api_key, model=row.model), temperature=0.1)
        b64 = base64.b64encode(png_path.read_bytes()).decode("ascii")
        from langchain_core.messages import HumanMessage

        msg = HumanMessage(
            content=[
                {"type": "text", "text": _VISION_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            ]
        )
        res = await model.ainvoke([msg])
        text = str(getattr(res, "content", "") or "").strip()
        if not text:
            return {"available": False, "reason": f"视觉模型 {row.model} 返回了空描述"}
        return {"available": True, "model": row.model, "description": text[:1200]}
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        raw = str(exc)[:200]
        return {"available": False, "reason": f"视觉模型调用失败（{name}: {raw}）；可用 desktop_ui_tree 以文本方式感知屏幕"}


# ---------------------------------------------------------------------------
# UIA 树
# ---------------------------------------------------------------------------


def _process_name(pid: int) -> str:
    """按 pid 取进程可执行文件名（如 notepad.exe）；失败返回空串。"""
    if sys.platform != "win32" or not pid:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name
            return ""
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return ""


def _list_windows(pywinauto, *, with_process: bool = False) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for w in pywinauto.Desktop(backend="uia").windows():
        try:
            rect = w.rectangle()
            item: dict[str, Any] = {
                "title": (w.window_text() or "")[:80],
                "pid": w.process_id(),
                "rect": [rect.left, rect.top, rect.right, rect.bottom],
                "visible": bool(w.is_visible()),
            }
            if with_process:
                item["process"] = _process_name(w.process_id())
            out.append(item)
        except Exception:  # noqa: BLE001
            continue
    return out


def _pick_window(pywinauto, app: str):
    desktop = pywinauto.Desktop(backend="uia")
    wins = [w for w in desktop.windows() if _visible_window(w)]
    if not wins:
        return None, "当前没有可见的顶层窗口"
    if app:
        key = app.strip().lower()
        for w in wins:
            title = (w.window_text() or "").lower()
            if key in title:
                return w, ""
        for w in wins:
            proc = ""
            try:
                proc = w.process_name() or ""
            except Exception:  # noqa: BLE001
                proc = ""
            if not proc:
                try:
                    proc = _process_name(w.process_id())
                except Exception:  # noqa: BLE001
                    proc = ""
            if key in proc.lower():
                return w, ""
        titles = [w.window_text() or "(无标题)" for w in wins[:10]]
        return None, f"没找到标题或进程包含「{app}」的窗口；当前可见窗口：{'；'.join(titles)}"
    return wins[0], ""


def _visible_window(w) -> bool:
    try:
        if not w.is_visible():
            return False
        try:
            rect = w.rectangle()
            if rect.width() <= 0 or rect.height() <= 0:
                # Win11 记事本等内容变更时会瞬时重建窗口，旧 wrapper 变成 0 尺寸残影；跳过
                return False
        except Exception:  # noqa: BLE001
            return False
        return bool((w.window_text() or "").strip() or w.process_id())
    except Exception:  # noqa: BLE001
        return False


def _force_foreground(win) -> bool:
    """把顶层窗口切到前台并用 GetForegroundWindow 确认成功。

    pywinauto 的 set_focus 走 UIA SetFocus，跨进程时常常只改焦点元素、不把窗口提到前台；
    这里直接用 Win32 SetForegroundWindow，失败时 AttachThreadInput 挂接前台线程输入队列再试。
    """
    try:
        import ctypes

        info = getattr(win, "element_info", None)
        hwnd = int(getattr(info, "handle", 0) or 0)
        if not hwnd:
            return False
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        try:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        except Exception:  # noqa: BLE001
            pass
        if user32.GetForegroundWindow() == hwnd:
            return True
        user32.SetForegroundWindow(hwnd)
        if user32.GetForegroundWindow() == hwnd:
            return True
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            return user32.GetForegroundWindow() == hwnd
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:  # noqa: BLE001
        return False


def _node_value(elem, info) -> str:
    """取 UIA 元素的 Value（输入框 / 文档里的文本），取不到返回空串。

    优先 element_info.value（legacy 后端可能抛异常），失败再试 ValuePattern 的 get_value()；
    记事本等 XAML 应用的编辑区是 Document 控件、没有 get_value，退回 window_text() 读全文
    （M3.1 实测：Document 的 window_text 给出整篇正文，含换行）。普通控件截 200 字，Document 截 2000 字。
    """
    val = ""
    try:
        raw = getattr(info, "value", "")
        if raw is not None:
            val = str(raw)
    except Exception:  # noqa: BLE001
        val = ""
    try:
        ctype = str(getattr(info, "control_type", "") or "")
    except Exception:  # noqa: BLE001
        ctype = ""
    if not val:
        try:
            raw = elem.get_value()
            if raw is not None:
                val = str(raw)
        except Exception:  # noqa: BLE001
            val = ""
    if not val and ctype in ("Document", "Edit"):
        try:
            raw = elem.window_text()
            if raw:
                val = str(raw)
        except Exception:  # noqa: BLE001
            val = ""
    limit = 2000 if ctype == "Document" else 200
    return val[:limit]


def _collect_tree(win, max_depth: int, max_nodes: int, *, with_values: bool = False) -> list[dict[str, Any]]:
    """广度优先收集 UIA 元素，避免 descendants() 在深层卡死。

    with_values=True 时每个节点额外带 "value"（元素 Value / 输入框文本，≤200 字）；
    默认 False 保持原有输出结构不变（desktop_ui_tree 工具不暴露 value）。
    """
    from collections import deque

    out: list[dict[str, Any]] = []
    dq: deque[tuple[Any, int]] = deque([(win, 0)])
    while dq and len(out) < max_nodes:
        elem, depth = dq.popleft()
        if depth > max_depth:
            continue
        try:
            info = elem.element_info
            rect = info.rectangle
            name = (info.name or "")[:40]
            ctype = str(info.control_type or "")
            if rect.width() <= 0 or rect.height() <= 0:
                continue
            node: dict[str, Any] = {
                "ref": f"n{len(out) + 1}",
                "type": ctype,
                "name": name,
                "rect": [rect.left, rect.top, rect.right, rect.bottom],
                "enabled": bool(info.enabled) if info.enabled is not None else True,
                "depth": depth,
            }
            if with_values:
                node["value"] = _node_value(elem, info)
            out.append(node)
        except Exception:  # noqa: BLE001
            continue
        try:
            for child in elem.children():
                dq.append((child, depth + 1))
        except Exception:  # noqa: BLE001
            continue
    return out


# ---------------------------------------------------------------------------
# 工具参数模型
# ---------------------------------------------------------------------------


class ScreenshotArgs(BaseModel):
    note: str | None = Field(default=None, description="可选：这次截图的目的，会记入审计与产物标题，便于回看")


class UiTreeArgs(BaseModel):
    app: str | None = Field(default=None, description="目标窗口标题或进程名的关键字（不区分大小写）；留空则返回当前可见窗口清单让你选择")
    max_depth: int = Field(default=6, ge=1, le=10, description="遍历深度上限")
    max_nodes: int = Field(default=120, ge=10, le=300, description="最多返回的元素数量")


class InputArgs(BaseModel):
    action: Literal["click", "double_click", "right_click", "type", "key", "scroll"] = Field(
        description="动作：click 单击；double_click 双击；right_click 右击；type 输入文本（不给 ref/x/y 时在当前焦点输入）；key 按键（无需位置）；scroll 滚动"
    )
    ref: str | None = Field(default=None, description="desktop_ui_tree 返回的元素编号（如 n7）；click 类动作与 type 优先用它定位")
    tree_id: str | None = Field(default=None, description="ref 对应的树编号（desktop_ui_tree 返回的 tree_id）")
    x: float | None = Field(default=None, ge=0, le=1000, description="0-1000 归一化横坐标（主屏），ref 覆盖不到时兜底")
    y: float | None = Field(default=None, ge=0, le=1000, description="0-1000 归一化纵坐标（主屏）")
    text: str | None = Field(default=None, max_length=2000, description="type 要输入的文本（支持中文，经剪贴板粘贴）")
    key: str | None = Field(default=None, max_length=30, description="key 要按的键名，如 enter / tab / esc / ctrl+c")
    direction: Literal["up", "down"] | None = Field(default=None, description="scroll 方向")
    amount: int = Field(default=3, ge=1, le=30, description="scroll 滚动格数")


class WindowArgs(BaseModel):
    action: Literal["list", "activate", "minimize", "maximize", "close"] = Field(
        description="动作：list 列出可见窗口；activate 激活到前台；minimize 最小化；maximize 最大化；close 关闭窗口"
    )
    app: str | None = Field(default=None, description="目标窗口标题或进程名关键字；list 时可留空")


# ---------------------------------------------------------------------------
# 辅助：把 ref / 归一化坐标换算成真实像素
# ---------------------------------------------------------------------------


def _resolve_target(args: InputArgs) -> tuple[tuple[int, int], str, dict[str, Any] | None]:
    """返回 (像素坐标, 人类可读的目标描述, 树中元素信息或 None)。"""
    if args.ref:
        tree = _TREE_CACHE.get(args.tree_id or "")
        if tree is None:
            raise ValueError(f"ref 定位失败：tree_id {args.tree_id!r} 已过期或不存在，请重新调用 desktop_ui_tree")
        el = tree["elements"].get(args.ref)
        if el is None:
            raise ValueError(f"ref {args.ref!r} 不在树 {args.tree_id!r} 中，请重新调用 desktop_ui_tree")
        l, t, r, b = el["rect"]
        return (int((l + r) / 2), int((t + b) / 2)), f"元素 {args.ref}「{el['name'] or el['type']}」中心", el
    if args.x is None or args.y is None:
        raise ValueError("click 类动作需要 ref（元素编号）或 x/y（0-1000 归一化坐标）二者之一")
    import pyautogui

    w, h = pyautogui.size()
    return (int(args.x / NORM * w), int(args.y / NORM * h)), f"归一化坐标 ({int(args.x)}, {int(args.y)}) → 像素 ({int(args.x / NORM * w)}, {int(args.y / NORM * h)})", None


def _norm_from_px(px: tuple[int, int]) -> tuple[int, int]:
    import pyautogui

    w, h = pyautogui.size()
    return (int(px[0] / w * NORM), int(px[1] / h * NORM))


def _after_state(el: dict[str, Any] | None, before: dict[str, Any] | None) -> dict[str, Any]:
    """动作后轻量回读：对比目标元素的位置/可用性变化。"""
    if el is None or before is None:
        return {"checked": False}
    return {
        "checked": True,
        "moved": el["rect"] != before["rect"],
        "enabled": el.get("enabled", True),
    }


def _snapshot_element(pywinauto, el: dict[str, Any]) -> dict[str, Any] | None:
    """动作前记录元素状态，动作后对比。"""
    try:
        l, t, r, b = el["rect"]
        center = ((l + r) // 2, (t + b) // 2)
        win = pywinauto.Desktop(backend="uia").element_from_point(center[0], center[1])
        info = win.element_info
        rect = info.rectangle
        return {"rect": [rect.left, rect.top, rect.right, rect.bottom], "enabled": bool(info.enabled)}
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# 四个工具
# ---------------------------------------------------------------------------


async def _tool_desktop_screenshot(args: ScreenshotArgs) -> str:
    deps = _require_deps()
    if deps is None:
        return fail("桌面工具依赖不可用（仅支持 Windows，且需安装 pyautogui/pywinauto/pyperclip）", code="deps_missing", data={"install": _DEPS_INSTALL})
    pyautogui, _pywinauto, _pyperclip = deps
    ctx = current_ctx()
    if ctx is None:
        return fail("当前不是对话运行环境，桌面截屏仅在对话中可用", code="no_session")
    try:
        _ensure_failsafe()
        rel_dir = f"{SCREENSHOT_DIR}"
        root = settings.workspace_dir
        (root / rel_dir).mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        rel = f"{rel_dir}/desktop-{stamp}.png"
        target = root / rel
        img = await asyncio.to_thread(pyautogui.screenshot)
        await asyncio.to_thread(img.save, str(target))
    except Exception as exc:  # noqa: BLE001
        return fail(f"截屏失败：{type(exc).__name__}: {str(exc)[:200]}", code="screen_unavailable")

    # 写入工作区前按现有闸门请求批准（新建文件低风险，可在会话内记住）
    dec = {"decision": "approve"}
    if ctx is not None:
        dec = await ctx.ask(
            "desktop_screenshot",
            "保存桌面截图",
            f"Agent 想截取当前屏幕并保存到工作区 {rel}" + (f"（{args.note}）" if args.note else ""),
            payload={"permission": "截取并保存屏幕画面到工作区", "method": "desktop_screenshot", "how": f"保存到 {rel}", "risk": "low"},
            risk="low",
            remember_key="desktop_screenshot",
        )
        if dec.get("decision") != "approve":
            try:
                target.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
            await audit(ctx.session_id, "desktop_screenshot", "screenshot", rel, ok=False, summary="未执行：用户拒绝保存截图")
            return fail("用户未批准保存截图。截图本身不落盘，本次无法分析屏幕内容。", code="approval_denied")

    art = None
    try:
        art = await register_artifact(ctx.session_id, rel, "image", title=target.name)
    except Exception:  # noqa: BLE001
        art = None
    vision = await _describe_screenshot(target)
    summary_bits = ["已截取当前屏幕", f"保存为 {rel}"]
    if vision.get("available"):
        summary_bits.append(f"视觉模型描述：{vision['description'][:150]}")
    else:
        summary_bits.append(vision.get("reason") or "无视觉描述")
    await audit(ctx.session_id, "desktop_screenshot", "screenshot", rel, summary=f"截取屏幕 → {rel}")
    return ok(
        "；".join(summary_bits),
        {
            "path": rel,
            "artifact_id": (art or {}).get("id", ""),
            "vision": vision,
            "next_hint": "需要结构化元素定位时调用 desktop_ui_tree（可按 ref 精准点击）；输入类动作会先弹批准卡片。",
        },
    )


async def _tool_desktop_ui_tree(args: UiTreeArgs) -> str:
    deps = _require_deps()
    if deps is None:
        return fail("桌面工具依赖不可用（仅支持 Windows，且需安装 pywinauto/pyautogui/pyperclip）", code="deps_missing", data={"install": _DEPS_INSTALL})
    _pyautogui, pywinauto, _pyperclip = deps
    ctx = current_ctx()
    if ctx is None:
        return fail("当前不是对话运行环境，桌面工具仅在对话中可用", code="no_session")

    win, err = await asyncio.to_thread(_pick_window, pywinauto, args.app or "")
    if win is None:
        if args.app:
            return fail(err, code="window_not_found", data={"windows": await asyncio.to_thread(_list_windows, pywinauto)})
        return ok("当前可见的顶层窗口如下；请选定目标后带 app 参数重新调用。", {"windows": await asyncio.to_thread(_list_windows, pywinauto), "tree_id": "", "elements": []})

    # Electron 等应用的无障碍树懒加载：先截屏触发渲染，再读树
    try:
        _ensure_failsafe()
        await asyncio.to_thread(_pyautogui.screenshot)
        await asyncio.sleep(0.3)
    except Exception:  # noqa: BLE001
        pass

    title = ""
    try:
        title = win.window_text() or ""
    except Exception:  # noqa: BLE001
        pass
    elements = await asyncio.to_thread(_collect_tree, win, args.max_depth, args.max_nodes)
    if not elements:
        return fail(f"窗口「{title[:60]}」读不到可用元素：可能是自绘界面（游戏/远程桌面等），改用 desktop_screenshot + 归一化坐标操作。", code="tree_empty")

    tree_id = "t" + datetime.now().strftime("%H%M%S%f")[-8:]
    _TREE_CACHE[tree_id] = {"window": title, "elements": {e["ref"]: e for e in elements}}
    while len(_TREE_CACHE) > _TREE_CACHE_MAX:
        _TREE_CACHE.pop(next(iter(_TREE_CACHE)), None)

    lines = [f"窗口「{title[:60]}」的元素树（共 {len(elements)} 项，按 ref 编号）："]
    for e in elements:
        flag = "" if e["enabled"] else " [禁用]"
        lines.append(f"{e['ref']} {e['type']}{flag}「{e['name']}」 rect={e['rect']}")
    await audit(ctx.session_id, "desktop_ui_tree", "read_tree", title[:60], summary=f"读取窗口树：{title[:40]}（{len(elements)} 元素）")
    return ok(
        f"已读取窗口「{title[:40]}」的 {len(elements)} 个元素；点击类动作优先用 ref 定位（窗口移动不影响）。",
        {"tree_id": tree_id, "window": title, "count": len(elements), "elements": elements, "text": "\n".join(lines)[:12000]},
        truncated=len("\n".join(lines)) > 12000,
    )


async def _tool_desktop_input(args: InputArgs) -> str:
    deps = _require_deps()
    if deps is None:
        return fail("桌面工具依赖不可用（仅支持 Windows，且需安装 pywinauto/pyautogui/pyperclip）", code="deps_missing", data={"install": _DEPS_INSTALL})
    pyautogui, pywinauto, pyperclip = deps
    ctx = current_ctx()
    if ctx is None:
        return fail("当前不是对话运行环境，桌面工具仅在对话中可用", code="no_session")

    try:
        (px, target_desc, el) = _resolve_target(args)
    except ValueError as exc:
        # type / key 不强制要求位置：未给 ref/x/y 时在当前焦点输入（key 本来就不需要位置）
        if args.action in ("type", "key") and not args.ref and args.x is None and args.y is None:
            px, target_desc, el = None, "当前焦点", None
        else:
            return fail(str(exc), code="invalid_args")

    if args.action == "type":
        if not args.text:
            return fail("type 动作需要 text 参数", code="invalid_args")
        prefix = f"在 {target_desc} 后" if px is not None else "在当前焦点"
        action_desc = f"{prefix}输入文本：{args.text[:80]}{'…' if len(args.text) > 80 else ''}"
        how = "经剪贴板粘贴（Ctrl+V），输入完成后恢复原剪贴板内容"
    elif args.action == "key":
        key = (args.key or "").strip().lower().replace("esc", "esc")
        if not key or key not in pyautogui.KEYBOARD_KEYS:
            return fail(f"不支持的按键名 {args.key!r}；可用键名见 pyautogui 键列表（enter/tab/esc/f1…/组合用 + 连接如 ctrl+c）", code="invalid_args")
        action_desc = f"按下按键 {key}"
        how = "pyautogui.press"
    elif args.action == "scroll":
        if args.direction not in ("up", "down"):
            return fail("scroll 动作需要 direction=up/down", code="invalid_args")
        action_desc = f"在 {target_desc} 处向上滚动 {args.amount} 格" if args.direction == "up" else f"在 {target_desc} 处向下滚动 {args.amount} 格"
        how = "pyautogui.scroll"
    else:
        label = {"click": "单击", "double_click": "双击", "right_click": "右击"}[args.action]
        action_desc = f"{label} {target_desc}"
        how = f"移动鼠标到 {px} 并{label}"

    dec = await ctx.ask(
        "desktop_input",
        "桌面操作确认",
        f"Agent 想在你的桌面上执行：{action_desc}",
        payload={
            "permission": "控制本机鼠标键盘执行上述动作",
            "method": f"desktop_input({args.action})",
            "next": "动作完成后 Agent 会回读结果并继续任务",
            "how": how,
            "risk": "high",
        },
        risk="high",
    )
    if dec.get("decision") != "approve":
        await audit(ctx.session_id, "desktop_input", args.action, action_desc[:80], ok=False, summary="未执行：用户拒绝")
        return fail("用户拒绝执行这次桌面操作。请说明你原本想做什么，等待用户进一步指示，不要换方式绕过。", code="approval_denied")

    before = await asyncio.to_thread(_snapshot_element, pywinauto, el) if el is not None else None
    try:
        _ensure_failsafe()
        if args.action == "type":
            old_clip = ""
            try:
                old_clip = pyperclip.paste() or ""
            except Exception:  # noqa: BLE001
                pass
            pyperclip.copy(args.text)
            if px is not None:
                pyautogui.click(*px)
                time.sleep(0.15)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.1)
            try:
                pyperclip.copy(old_clip)
            except Exception:  # noqa: BLE001
                pass
        elif args.action == "key":
            parts = [p.strip() for p in args.key.split("+") if p.strip()]
            if len(parts) > 1:
                pyautogui.hotkey(*parts)
            else:
                pyautogui.press(args.key)
        elif args.action == "scroll":
            pyautogui.moveTo(*px)
            pyautogui.scroll(args.amount if args.direction == "up" else -args.amount)
        else:
            fn = {"click": pyautogui.click, "double_click": pyautogui.doubleClick, "right_click": pyautogui.rightClick}[args.action]
            pyautogui.moveTo(*px)
            time.sleep(0.12)
            fn(*px)
    except Exception as exc:  # noqa: BLE001
        await audit(ctx.session_id, "desktop_input", args.action, action_desc[:80], ok=False, summary=f"执行失败：{type(exc).__name__}")
        return fail(f"桌面动作执行失败：{type(exc).__name__}: {str(exc)[:200]}（若鼠标被甩到屏幕左上角，属 PyAutoGUI 紧急制动，属正常保护）", code="action_failed")

    time.sleep(0.4)
    after = await asyncio.to_thread(_snapshot_element, pywinauto, el) if el is not None else None
    verification = _after_state(after, before)
    await audit(ctx.session_id, "desktop_input", args.action, action_desc[:80], summary=f"已执行：{action_desc[:60]}")
    return ok(
        f"已执行：{action_desc}。" + ("元素位置在动作后发生了变化，说明动作可能已生效。" if verification.get("moved") else "建议调用 desktop_screenshot 或 desktop_ui_tree 复核画面后再进行下一步。"),
        {"action": args.action, "target": target_desc, "pixel": (list(px) if px is not None else None), "verification": verification},
    )


async def _tool_desktop_window(args: WindowArgs) -> str:
    deps = _require_deps()
    if deps is None:
        return fail("桌面工具依赖不可用（仅支持 Windows，且需安装 pywinauto/pyautogui/pyperclip）", code="deps_missing", data={"install": _DEPS_INSTALL})
    _pyautogui, pywinauto, _pyperclip = deps
    ctx = current_ctx()
    if ctx is None:
        return fail("当前不是对话运行环境，桌面工具仅在对话中可用", code="no_session")

    if args.action == "list":
        wins = await asyncio.to_thread(_list_windows, pywinauto)
        await audit(ctx.session_id, "desktop_window", "list", "", summary=f"列出 {len(wins)} 个可见窗口")
        return ok(f"当前有 {len(wins)} 个可见窗口", {"windows": wins})

    win, err = await asyncio.to_thread(_pick_window, pywinauto, args.app or "")
    if win is None:
        return fail(err, code="window_not_found")
    title = ""
    try:
        title = win.window_text() or "(无标题)"
    except Exception:  # noqa: BLE001
        pass

    label = {"activate": "激活到前台", "minimize": "最小化", "maximize": "最大化", "close": "关闭"}[args.action]
    dec = await ctx.ask(
        "desktop_window",
        f"{label}窗口",
        f"Agent 想把窗口「{title[:60]}」{label}",
        payload={"permission": f"对用户桌面窗口执行「{label}」", "method": f"desktop_window({args.action})", "how": f"目标窗口：{title[:60]}", "risk": "high" if args.action == "close" else "low"},
        risk="high" if args.action == "close" else "low",
        remember_key=None if args.action == "close" else f"desktop_window_{args.action}",
    )
    if dec.get("decision") != "approve":
        await audit(ctx.session_id, "desktop_window", args.action, title[:60], ok=False, summary="未执行：用户拒绝")
        return fail("用户拒绝了这个窗口操作。", code="approval_denied")

    fg_ok: bool | None = None
    try:
        if args.action == "activate":
            fg_ok = await asyncio.to_thread(_force_foreground, win)
            if not fg_ok:
                # 兜底再试一次 pywinauto 的 UIA SetFocus（少数窗口 SetForegroundWindow 被拒时仍可能生效）
                await asyncio.to_thread(lambda: (win.set_focus(), None)[1])
        elif args.action == "minimize":
            await asyncio.to_thread(win.minimize)
        elif args.action == "maximize":
            await asyncio.to_thread(win.maximize)
        else:
            await asyncio.to_thread(win.close)
    except Exception as exc:  # noqa: BLE001
        return fail(f"窗口操作失败：{type(exc).__name__}: {str(exc)[:200]}", code="window_failed")
    await audit(ctx.session_id, "desktop_window", args.action, title[:60], summary=f"已{label}窗口「{title[:40]}」")
    data: dict[str, Any] = {"window": title, "action": args.action}
    if fg_ok is not None:
        data["foreground"] = bool(fg_ok)
    summary = f"已把窗口「{title[:40]}」{label}"
    if args.action == "activate" and fg_ok is False:
        summary += "（未能确认切到前台：可能有置顶/全屏窗口遮挡，可稍后重试）"
    return ok(summary, data)


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------

register(
    ToolSpec(
        name="desktop_screenshot",
        display_name="桌面截屏",
        description="截取当前屏幕并保存到工作区（.agent/screenshots/），自动调用视觉模型生成画面描述返回给你。用于：看懂桌面当前状态、确认动作效果。只读感知，不控制鼠标键盘。",
        category="desktop",
        args_model=ScreenshotArgs,
        handler=_tool_desktop_screenshot,
        default_enabled=False,
        danger=False,
    )
)
register(
    ToolSpec(
        name="desktop_ui_tree",
        display_name="窗口元素树",
        description="读取 Windows 无障碍树（UIA），返回目标窗口的结构化元素清单（ref 编号、类型、名称、位置）。用于精准定位按钮/输入框，click 类动作优先按 ref 操作，窗口移动也不会失效。只读感知。",
        category="desktop",
        args_model=UiTreeArgs,
        handler=_tool_desktop_ui_tree,
        default_enabled=False,
        danger=False,
    )
)
register(
    ToolSpec(
        name="desktop_input",
        display_name="鼠标键盘控制",
        description="在用户桌面上执行鼠标键盘动作：单击/双击/右击（优先 ref 元素定位，可退化到 0-1000 归一化坐标）、输入文本（支持中文）、按键、滚动。每次执行前都会弹批准卡片，用户可拒绝。",
        category="desktop",
        args_model=InputArgs,
        handler=_tool_desktop_input,
        default_enabled=False,
        danger=True,
        confirm=True,
    )
)
register(
    ToolSpec(
        name="desktop_window",
        display_name="窗口管理",
        description=(
            "管理 Windows 窗口：action=list 列出可见窗口（只读免审批）；activate / minimize / maximize 切换窗口状态（低风险确认卡，可会话内记住）；"
            "close 关闭窗口（高风险确认卡）。app 填窗口标题或进程名关键字，不填时 list 返回全部窗口清单。"
            "配合 desktop_screenshot / desktop_ui_tree 使用：先定位窗口，再读元素或截屏。仅 Windows，失败 code=window_not_found / window_failed / deps_missing。"
        ),
        category="desktop",
        args_model=WindowArgs,
        handler=_tool_desktop_window,
        default_enabled=False,
        danger=True,
    )
)
