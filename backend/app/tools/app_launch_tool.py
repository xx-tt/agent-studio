"""应用启动工具 app_launch：按别名/可执行文件路径启动 Windows 应用，并等待目标窗口就绪。

定位：桌面任务最小闭环（M1）第一步。只负责「把程序启动起来并确认窗口出现」，
启动后的界面感知交给 desktop_ui_tree / desktop_screenshot，点击输入交给 desktop_input。
复用 desktop_tool 的依赖检查、窗口列表与 UIA 能力，不调用视觉模型。
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from app.core.context import current_ctx
from app.core.workspace import audit
from app.tools.base import ToolSpec, register
from app.tools.desktop_tool import _force_foreground, _list_windows, _require_deps
from app.tools.result import fail, ok

_DEPS_INSTALL = "pip install pywinauto pyautogui pyperclip"
_POLL_INTERVAL = 0.25
_MAX_ARGS = 30
# 桌面外壳/覆盖层窗口不参与应用窗口匹配，避免 explorer 别名命中任务栏或 Program Manager
_SKIP_TITLES = {"", "任务栏", "program manager", "nvidia geforce overlay"}
_BROWSER_EXES = {"msedge.exe", "chrome.exe", "firefox.exe"}

# 命令行宿主黑名单：这些程序能间接执行任意命令，不允许经 app_launch 绕过 shell_exec 的独立审批
_SHELL_HOSTS = frozenset(
    {
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
        "wscript.exe",
        "cscript.exe",
        "mshta.exe",
        "regsvr32.exe",
        "rundll32.exe",
        "bash.exe",
        "sh.exe",
        "wsl.exe",
        "python.exe",
        "pythonw.exe",
        "node.exe",
    }
)

# 常用应用别名表：which 走 PATH；rel 为常见安装位置（相对 ProgramFiles / SystemRoot / LOCALAPPDATA 等）
_ALIASES: dict[str, dict[str, Any]] = {
    "notepad": {
        "name": "记事本",
        "which": ("notepad.exe",),
        "rel": (r"System32\notepad.exe",),
        "keywords": ("记事本", "notepad"),
        "process": ("notepad.exe",),
    },
    "calc": {
        "name": "计算器",
        "which": ("calc.exe",),
        "rel": (r"System32\calc.exe",),
        "keywords": ("计算器", "calculator"),
        "process": ("calc.exe", "calculatorapp.exe"),
    },
    "explorer": {
        "name": "文件资源管理器",
        "which": ("explorer.exe",),
        "rel": ("explorer.exe",),
        "keywords": ("文件资源管理器", "file explorer", "explorer"),
        "process": ("explorer.exe",),
    },
    "msedge": {
        "name": "Microsoft Edge",
        "which": ("msedge.exe",),
        "rel": (r"Microsoft\Edge\Application\msedge.exe",),
        "keywords": ("microsoft edge", "edge"),
        "process": ("msedge.exe",),
        "browser": True,
    },
    "chrome": {
        "name": "Google Chrome",
        "which": ("chrome.exe",),
        "rel": (r"Google\Chrome\Application\chrome.exe",),
        "keywords": ("google chrome", "chrome"),
        "process": ("chrome.exe",),
        "browser": True,
    },
    "firefox": {
        "name": "Firefox",
        "which": ("firefox.exe",),
        "rel": (r"Mozilla Firefox\firefox.exe",),
        "keywords": ("mozilla firefox", "firefox"),
        "process": ("firefox.exe",),
        "browser": True,
    },
    "mspaint": {
        "name": "画图",
        "which": ("mspaint.exe",),
        "rel": (r"System32\mspaint.exe",),
        "keywords": ("画图", "paint"),
        "process": ("mspaint.exe",),
    },
}
_SYNONYMS = {
    "edge": "msedge",
    "记事本": "notepad",
    "计算器": "calc",
    "画图": "mspaint",
    "文件资源管理器": "explorer",
}


def _candidate_paths(alias: dict[str, Any]):
    """依次给出别名对应的可执行文件候选路径（PATH、WindowsApps 应用执行别名与常见安装目录）。"""
    for name in alias.get("which", ()):
        found = shutil.which(name)
        if found:
            yield Path(found)
        # Win11 的「画图」等商店应用没有真实 System32 可执行文件，只有 WindowsApps 下的应用执行别名；
        # 某些进程 PATH 不含用户 WindowsApps 目录，这里直接按 LOCALAPPDATA 再找一次
        la = os.environ.get("LOCALAPPDATA")
        if la:
            alias_exe = Path(la) / "Microsoft" / "WindowsApps" / name
            try:
                if alias_exe.is_file():
                    yield alias_exe
            except OSError:
                pass
    rels = alias.get("rel", ())
    if not rels:
        return
    bases: list[Path] = []
    for env_key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA", "SystemRoot"):
        val = os.environ.get(env_key)
        if val:
            bases.append(Path(val))
    for base in bases:
        for rel in rels:
            yield base / rel


def _resolve_target(target: str) -> tuple[Path | None, dict[str, Any] | None]:
    """把 target 解析为可执行文件路径；返回 (exe, alias_info)。alias_info 为 None 表示按路径解析。"""
    raw = (target or "").strip().strip('"').strip("'")
    if not raw:
        return None, None
    key = raw.lower()
    key = _SYNONYMS.get(raw, _SYNONYMS.get(key, key))
    alias = _ALIASES.get(key)
    if alias:
        for cand in _candidate_paths(alias):
            if cand.is_file():
                return cand, alias
        return None, alias
    p = Path(raw).expanduser()
    if p.is_absolute():
        return (p if p.is_file() else None), None
    found = shutil.which(raw)
    return (Path(found), None) if found else (None, None)


def _url_keyword(host: str | None) -> str:
    """从 URL 主机名取一个适合在窗口标题里等待的关键词，如 github.com → github。"""
    host = (host or "").strip().lower().strip(".")
    parts = [x for x in host.split(".") if x]
    if len(parts) > 2 and parts[0] in ("www", "m"):
        parts = parts[1:]
    if len(parts) >= 2:
        return parts[0]
    return host


def _match_window_how(
    pywinauto,
    keywords: tuple[str, ...],
    processes: tuple[str, ...],
    *,
    new_window_exe: str = "",
    exclude_pids: set[int] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """在可见顶层窗口里找匹配窗口，返回 (窗口, 命中方式 "title"|"process"|"")。

    标题/进程关键词匹配优先（行为与原实现一致）；仅在给了 new_window_exe 且标题没命中时，
    再找「启动后新出现（PID 不在启动前快照里）且进程名与启动 exe 同名」的窗口。
    浏览器带 url 冷启动时页面标题可能长时间停在「无标题 - …」，靠这一路按进程确认新窗口。
    """
    kws = [k.lower() for k in keywords if k]
    procs = [p.lower() for p in processes if p]
    wins = _list_windows(pywinauto, with_process=True)
    if kws or procs:
        for w in wins:
            if not w.get("visible"):
                continue
            title = (w.get("title") or "").strip()
            if title.lower() in _SKIP_TITLES:
                continue
            low_title = title.lower()
            proc = (w.get("process") or "").lower()
            if any(k in low_title for k in kws) or any(p in proc for p in procs):
                return w, "title"
    if new_window_exe:
        exe_low = new_window_exe.lower()
        excl = set(exclude_pids or ())
        for w in wins:
            if not w.get("visible"):
                continue
            title = (w.get("title") or "").strip()
            if title.lower() in _SKIP_TITLES:
                continue
            proc = (w.get("process") or "").lower()
            pid = w.get("pid")
            if proc == exe_low and (not pid or int(pid) not in excl):
                return w, "process"
    return None, ""


def _match_window(pywinauto, keywords: tuple[str, ...], processes: tuple[str, ...]) -> dict[str, Any] | None:
    """在可见顶层窗口里找第一个标题或进程名匹配的窗口（兼容旧签名）。"""
    win, _how = _match_window_how(pywinauto, keywords, processes)
    return win


def _focus_window(pywinauto, title: str, pid: int | None) -> bool:
    """把匹配到的顶层窗口带到前台（set_focus）。

    桌面常有其它置顶/在前台的窗口（实测：启动记事本后前台是抖音），不聚焦的话后续
    desktop_input 的点击与「在当前焦点输入」都落不到新启动的窗口上。失败只返回 False，不影响启动结果。
    """
    try:
        desk = pywinauto.Desktop(backend="uia")
        target = None
        for w in desk.windows():
            try:
                if pid and w.process_id() != pid:
                    continue
                if title and (w.window_text() or "") != title:
                    continue
                r = w.rectangle()
                if r.width() <= 0 or r.height() <= 0 or not w.is_visible():
                    continue
                target = w
                break
            except Exception:  # noqa: BLE001
                continue
        if target is None:
            return False
        if _force_foreground(target):
            return True
        try:
            target.set_focus()
        except Exception:  # noqa: BLE001
            pass
        return False
    except Exception:  # noqa: BLE001
        return False


class AppLaunchArgs(BaseModel):
    target: str = Field(
        max_length=260,
        description="应用别名（notepad / calc / explorer / msedge / chrome / firefox / mspaint）或可执行文件绝对路径",
    )
    args: list[str] | None = Field(
        default=None,
        max_length=_MAX_ARGS,
        description="传给程序的额外命令行参数（可选，最多 30 个）",
    )
    url: str | None = Field(
        default=None,
        max_length=2048,
        description="仅浏览器用：要打开的 http/https 地址（会作为命令行参数传给浏览器）",
    )
    window_keyword: str | None = Field(
        default=None,
        max_length=120,
        description="等待的窗口标题/进程关键字；不给则自动用别名对应的关键字（浏览器带 url 时用域名关键词）",
    )
    wait_seconds: float = Field(
        default=15.0,
        ge=1.0,
        le=30.0,
        description="等待窗口就绪的最长时间（秒，1–30，默认 15）",
    )


async def _tool_app_launch(args: AppLaunchArgs) -> str:
    deps = _require_deps()
    if deps is None:
        return fail(
            "应用启动工具依赖不可用（仅支持 Windows，且需安装 pywinauto/pyautogui/pyperclip）",
            code="deps_missing",
            data={"install": _DEPS_INSTALL},
        )
    _pyautogui, pywinauto, _pyperclip = deps
    ctx = current_ctx()
    if ctx is None:
        return fail("当前不是对话运行环境，应用启动仅在对话中可用", code="no_session")

    target = (args.target or "").strip()
    if not target:
        return fail("target 不能为空：请填应用别名（notepad / msedge / …）或可执行文件绝对路径", code="invalid_args")
    raw_args = [str(x) for x in (args.args or [])]
    if any(len(x) > 2000 for x in raw_args):
        return fail("args 单个参数过长（上限 2000 字符）", code="invalid_args")

    url = (args.url or "").strip()
    url_kw = ""
    if url:
        parsed = urlparse(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            return fail("url 仅支持 http/https 地址（例如 https://github.com）", code="invalid_args")
        url_kw = _url_keyword(parsed.hostname)

    exe, alias = _resolve_target(target)
    if exe is None:
        if alias:
            msg = f"找不到应用「{target}」（{alias['name']}）：已检查 PATH 与常见安装目录，未发现可执行文件"
        else:
            msg = f"找不到应用「{target}」：不在别名表里，也不是存在的可执行文件绝对路径"
        await audit(ctx.session_id, "app_launch", "launch", target[:100], ok=False, summary=msg[:200])
        return fail(
            msg + "。可用别名：notepad / calc / explorer / msedge / chrome / firefox / mspaint；也可以传可执行文件绝对路径。",
            code="app_not_found",
            data={"target": target},
        )

    if exe.name.lower() in _SHELL_HOSTS:
        msg = (
            f"「{exe.name.lower()}」是命令行宿主，禁止通过 app_launch 启动；"
            "请改用 shell_exec（有独立审批）"
        )
        await audit(ctx.session_id, "app_launch", "launch", target[:100], ok=False, summary=msg[:200])
        return fail(
            msg,
            code="invalid_args",
            data={"target": target, "resolved_path": str(exe), "shell_host": True},
        )

    is_browser = bool(alias and alias.get("browser")) or exe.name.lower() in _BROWSER_EXES
    if url and not is_browser:
        return fail(f"url 参数只用于浏览器；「{target}」不是浏览器别名或浏览器可执行文件", code="invalid_args")

    cmd = [str(exe), *raw_args, *([url] if url else [])]
    display = (alias or {}).get("name") or exe.stem
    preview = " ".join(f'"{c}"' if " " in c else c for c in cmd)

    # 安全分级：别名表命中且未带 args → 低风险自动放行；绝对路径/which 名/带 args → 高风险逐次确认（不记住）
    risk = "low" if (alias is not None and not raw_args) else "high"
    dec = await ctx.ask(
        "app_launch",
        "启动应用",
        f"Agent 想启动 {display}" + (f" 并打开 {url}" if url else ""),
        payload={
            "permission": f"在桌面上启动程序：{display}",
            "method": f"app_launch(target={target!r})" + (f" args={raw_args}" if raw_args else ""),
            "how": f"运行命令：{preview[:300]}",
            "next": "启动后轮询窗口列表，确认目标窗口出现并返回窗口标题",
            "risk": risk,
        },
        risk=risk,
        remember_key="app_launch" if risk == "low" else None,
    )
    if dec.get("decision") != "approve":
        await audit(ctx.session_id, "app_launch", "launch", target[:100], ok=False, summary="未执行：用户拒绝启动应用")
        return fail("用户未批准启动应用。", code="approval_denied")

    t0 = time.monotonic()
    # 浏览器带 url 启动时：启动前快照当前可见窗口 PID，供「新出现的同进程窗口」兜底匹配
    pre_window_pids: set[int] = set()
    new_window_exe = ""
    if url and is_browser and exe.name.lower() in _BROWSER_EXES:
        new_window_exe = exe.name
        try:
            pre_window_pids = {
                int(w["pid"])
                for w in await asyncio.to_thread(lambda: _list_windows(pywinauto, with_process=True))
                if w.get("pid")
            }
        except Exception:  # noqa: BLE001
            pre_window_pids = set()
    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if sys.platform == "win32" else 0
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
    except Exception as exc:  # noqa: BLE001
        msg = f"启动 {display} 失败：{type(exc).__name__}: {str(exc)[:200]}"
        await audit(ctx.session_id, "app_launch", "launch", target[:100], ok=False, summary=msg[:200])
        return fail(msg, code="launch_failed", data={"target": target, "resolved_path": str(exe)})

    if args.window_keyword and args.window_keyword.strip():
        kw = args.window_keyword.strip()
        keywords, processes = (kw,), (kw,)
    elif url and url_kw:
        # 带 URL 时等到页面标题里出现域名关键词，避免新标签页刚出现就误判就绪
        keywords, processes = (url_kw,), ()
    elif alias:
        keywords, processes = tuple(alias.get("keywords") or ()), tuple(alias.get("process") or ())
    else:
        keywords, processes = (exe.stem,), (exe.name,)

    deadline = t0 + float(args.wait_seconds)
    matched = None
    matched_by = ""
    while True:
        matched, matched_by = await asyncio.to_thread(
            _match_window_how,
            pywinauto,
            keywords,
            processes,
            new_window_exe=new_window_exe,
            exclude_pids=pre_window_pids,
        )
        if matched is not None or time.monotonic() >= deadline:
            break
        await asyncio.sleep(_POLL_INTERVAL)
    elapsed_ms = int((time.monotonic() - t0) * 1000)

    if matched is None:
        kw_text = " / ".join(keywords) or "目标窗口"
        msg = (
            f"已启动 {display}（pid {proc.pid}），但在 {args.wait_seconds:g} 秒内未等到匹配窗口「{kw_text}」"
        )
        await audit(ctx.session_id, "app_launch", "launch", target[:100], ok=False, summary=msg[:200])
        return fail(
            msg + "。应用可能仍在加载，或窗口标题/进程名与预期不同；可用 desktop_window(action=list) 查看当前窗口，或指定 window_keyword 重试。",
            code="window_timeout",
            data={
                "target": target,
                "resolved_path": str(exe),
                "pid": proc.pid,
                "window_title": "",
                "window_found": False,
                "elapsed_ms": elapsed_ms,
                "url": url,
            },
        )

    title = (matched.get("title") or "").strip()
    focused = await asyncio.to_thread(
        _focus_window, pywinauto, title, matched.get("pid") or proc.pid
    )
    data: dict[str, Any] = {
        "target": target,
        "resolved_path": str(exe),
        "pid": proc.pid,
        "window_title": title,
        "window_found": True,
        "matched_by": matched_by or "title",
        "focused": bool(focused),
        "elapsed_ms": elapsed_ms,
    }
    if matched.get("pid") and matched.get("pid") != proc.pid:
        data["window_pid"] = matched["pid"]
    if matched.get("process"):
        data["process"] = matched["process"]
    if url:
        data["url"] = url
    summary = f"已启动 {display}，窗口「{title[:60]}」已就绪"
    if url:
        summary = f"已启动 {display} 并打开 {url}，窗口「{title[:60]}」已就绪"
    if not focused:
        summary += "（未能切到前台；键鼠操作前可先 desktop_window activate）"
    await audit(
        ctx.session_id,
        "app_launch",
        "launch",
        target[:100],
        summary=f"{summary[:160]}（pid {proc.pid}，{elapsed_ms}ms）",
        detail={"url": url, "resolved_path": str(exe), "window_title": title},
    )
    return ok(summary, data)


register(
    ToolSpec(
        name="app_launch",
        display_name="启动应用",
        description=(
            "启动 Windows 桌面应用并等待目标窗口就绪：target 填别名（notepad / calc / explorer / msedge / chrome / firefox / mspaint）"
            "或可执行文件绝对路径；浏览器可用 url 直接打开 http/https 网址（如 msedge + https://github.com）。"
            "白名单别名（不带 args）直接启动；其他路径或带命令行参数启动会先请用户逐次确认；"
            "cmd / powershell / python 等命令行宿主会被直接拒绝（改用 shell_exec）。"
            "启动后轮询窗口列表，窗口就绪后把它带到前台（data.focused），返回 pid、窗口标题与 window_found。只负责启动、等窗口与聚焦，不做点击输入，也不关闭程序；"
            "后续用 desktop_ui_tree / desktop_screenshot 感知界面。失败 code=app_not_found / launch_failed / window_timeout / invalid_args / approval_denied / deps_missing。"
        ),
        category="desktop",
        args_model=AppLaunchArgs,
        handler=_tool_app_launch,
        default_enabled=False,
        danger=True,
    )
)
