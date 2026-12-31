"""shell_exec：默认关闭的命令执行工具。

约束：
- 必须在「设置 → 命令执行」里手动开启，且命令的可执行程序在允许列表内；
- 每次执行前把完整命令展示给用户，用户可编辑后再批准；
- 危险命令（rm -rf、格式化、改注册表/启动项/系统服务等）直接拒绝，不给「确认后放行」；
- 强制超时、输出截断，工作目录限制在工作区（或其它已授权目录）内；
- 不经过 shell 解释（拒绝管道、重定向、&&、; 等），并全程记审计日志。
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from pydantic import BaseModel, Field

from app.core.context import current_ctx
from app.core.workspace import (
    WorkspaceError,
    audit,
    get_shell_config,
    load_roots,
    rel_display,
    resolve_in_roots,
)
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

OUTPUT_CAP = 24_000  # 每个输出流保留的最大字节数

DANGER_PATTERNS: list[tuple[str, str]] = [
    (r"\brm\s+(-[a-zA-Z]*[rf][a-zA-Z]*\s+)+", "递归或强制删除（rm -rf）"),
    (r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f\b|\brm\s+-[a-zA-Z]*f[a-zA-Z]*r\b", "递归或强制删除（rm -rf）"),
    (r"\bdel\s+/[a-z]*[sqf]", "del 强制/递归删除文件"),
    (r"\berase\s+/[a-z]*[sqf]", "erase 强制/递归删除文件"),
    (r"\b(rd|rmdir)\s+/s\b", "递归删除目录（rd /s）"),
    (r"\bformat\s+[a-z]:\\?", "格式化磁盘"),
    (r"\bformat\.com\b|\bmkfs(\.\w+)?\b", "格式化文件系统"),
    (r"\bdiskpart\b", "磁盘分区工具"),
    (r"\bwipe\b|\bcipher\s+/w\b|\bsdelete\b", "擦除磁盘数据"),
    (r"\breg\s+(add|delete|import|restore|load|unload|copy|save)\b", "修改系统注册表"),
    (r"\bbcdedit\b|\bbootrec\b", "修改系统启动配置"),
    (r"\bshutdown\b|\brestart-computer\b|\bstop-computer\b", "关机或重启系统"),
    (r"\bnetsh\b", "修改系统网络配置"),
    (r"\bsc(\.exe)?\s+(create|delete|config|stop|start)\b", "修改系统服务"),
    (r"\btakeown\b|\bicacls\b", "修改文件所有权或权限"),
    (r"\bchmod\s+(-[a-zA-Z]+\s+)*[0-7]{3,4}\b", "修改文件权限"),
    (r"\bremove-item\b[^\n]*-recurse|\bremove-item\b[^\n]*-force", "PowerShell 递归/强制删除"),
    (r"\binvoke-expression\b|\b(iex|iwr)\b", "动态执行脚本"),
    (r"\b(curl|wget)\b[^|]*\|\s*(sh|bash|zsh|iex|powershell|cmd)\b", "从网络下载并直接执行脚本"),
    (r":\(\)\s*\{.*\}\s*;\s*:", "fork 炸弹"),
    (r"c:\\windows\\|/system32/", "涉及 Windows 系统目录"),
]
# 需要看「未加引号部分」才判定的模式（避免把提交信息里的词误判）
META_CHARS = re.compile(r"[|&;<>`\n\r]")


class ShellExecArgs(BaseModel):
    command: str = Field(min_length=1, max_length=2000, description="完整命令行，例如 git status、python analyze.py、npm run build")
    cwd: str = Field(default=".", description="工作目录，必须位于工作区（或已授权目录）内，相对工作区根目录")
    timeout: int = Field(default=30, ge=1, le=120, description="超时秒数，1-120，默认 30")


class _Rejected(Exception):
    def __init__(self, msg: str):
        super().__init__(msg)
        self.msg = msg


def _strip_quoted(s: str) -> str:
    """把引号内的内容替换为空格，只留下 shell 层面的语法字符。"""
    out: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(s):
        c = s[i]
        if quote:
            if c == quote:
                quote = None
            elif c == "\\" and quote == '"' and i + 1 < len(s):
                i += 1
        else:
            if c in "\"'":
                quote = c
                out.append(" ")
            else:
                out.append(c)
        i += 1
    if quote:
        raise _Rejected("命令里的引号没有闭合")
    return "".join(out)


def _check_danger(command: str) -> None:
    text = " ".join(command.split())
    for pattern, reason in DANGER_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            raise _Rejected(f"危险命令已被拒绝：{reason}。这类操作不允许执行，也不会提供「确认后放行」")
    # 管道 / 重定向 / 串联字符只允许出现在引号内
    bare = _strip_quoted(command)
    m = META_CHARS.search(bare)
    if m:
        ch = m.group(0).strip() or "换行"
        raise _Rejected(f"命令包含 shell 元字符「{ch}」（管道/重定向/串联），本工具不经过 shell 解释，请拆成单条命令执行")
    if "$(" in bare:
        raise _Rejected("命令包含命令替换 $(...)，不被允许")


def _tokenize(command: str) -> list[str]:
    try:
        raw = shlex.split(command, posix=False)
    except ValueError as exc:
        raise _Rejected(f"命令无法解析：{exc}") from exc
    tokens: list[str] = []
    for t in raw:
        if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'":
            t = t[1:-1]
        tokens.append(t)
    if not tokens:
        raise _Rejected("命令为空")
    return tokens


def _resolve_executable(tokens: list[str], allowlist: list[str]) -> tuple[str, list[str], bool]:
    """返回 (实际可执行文件, 参数列表, 是否经过 cmd 包装)。"""
    exe_token = tokens[0]
    base = Path(exe_token).name.lower()
    for suffix in (".exe", ".cmd", ".bat", ".com"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    if base not in allowlist:
        raise _Rejected(
            f"可执行程序「{base}」不在允许列表内（当前允许：{', '.join(allowlist) or '空'}；"
            "可在 设置 → 命令执行 中调整）"
        )
    args = tokens[1:]
    # 应用自带的 Python：开发模式用后端 venv，保证 openpyxl / python-pptx 等可用
    if base in ("python", "python3", "py") and len(exe_token.split()) == 1 and os.sep not in exe_token:
        candidate = sys.executable if not getattr(sys, "frozen", False) else (
            os.environ.get("AGENT_PYTHON") or shutil.which("python")
        )
        if candidate:
            return candidate, args, False
    resolved = exe_token if os.path.isabs(exe_token) and os.path.exists(exe_token) else shutil.which(exe_token)
    if not resolved:
        raise _Rejected(f"找不到可执行程序：{exe_token}（请确认已安装并在 PATH 中）")
    low = resolved.lower()
    if low.endswith((".cmd", ".bat")):
        comspec = os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
        cmdline = subprocess.list2cmdline([resolved, *args])
        return comspec, ["/d", "/s", "/c", f'"{cmdline}"'], True
    return resolved, args, False


async def _read_stream(stream: asyncio.StreamReader) -> tuple[str, bool]:
    chunks: list[bytes] = []
    total = 0
    truncated = False
    while True:
        b = await stream.read(4096)
        if not b:
            break
        if total < OUTPUT_CAP:
            take = b[: OUTPUT_CAP - total]
            chunks.append(take)
            total += len(take)
            if len(take) < len(b):
                truncated = True
        else:
            truncated = True
    return b"".join(chunks).decode("utf-8", "replace"), truncated


async def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        if os.name == "nt":
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/pid", str(proc.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=4)
    except Exception:  # noqa: BLE001
        pass


async def shell_exec_run(args: ShellExecArgs) -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    command = args.command.strip()
    started = time.perf_counter()

    async def reject(msg: str, code: str = "rejected") -> str:
        await audit(session_id, "shell_exec", "exec", command, ok=False, summary=msg)
        return fail(msg, code=code, data={"command": command})

    # 1) 工具与开关检查
    cfg = await get_shell_config()
    if not cfg["enabled"]:
        return await reject("命令执行未开启：请先到「设置 → 命令执行」打开开关并配置允许的命令列表", "disabled")

    # 2) 语法 / 危险命令 / 允许列表校验
    try:
        _check_danger(command)
        tokens = _tokenize(command)
        exe, rest, via_cmd = _resolve_executable(tokens, cfg["allowlist"])
        root, roots = await load_roots()
        cwd = resolve_in_roots(args.cwd, roots, must_exist=True)
        if not cwd.is_dir():
            raise WorkspaceError("cwd 必须是目录")
    except _Rejected as exc:
        return await reject(exc.msg, "danger_rejected" if "危险命令" in exc.msg else "rejected")
    except WorkspaceError as exc:
        return await reject(str(exc), "path_denied")

    display_cmd = " ".join(shlex.quote(t) if " " in t else t for t in [tokens[0], *tokens[1:]])
    cwd_rel = rel_display(cwd, root)

    # 3) 执行前展示完整命令，用户可编辑后再批准
    if ctx is None:
        return await reject("当前没有交互会话，无法请求用户确认", "approval_required")
    decision = await ctx.ask(
        kind="shell",
        title="执行命令",
        summary=f"在 {cwd_rel} 下执行：{command}",
        payload={
            "command": command,
            "cwd": cwd_rel,
            "timeout": args.timeout,
            "allow_edit": True,
            "allowlist": cfg["allowlist"],
            "note": "确认前可编辑命令或工作目录；危险命令即使修改后也会被重新校验并拒绝",
        },
        permission="执行命令",
        method=f"shell_exec(command={command!r}, cwd={cwd_rel!r}, timeout={args.timeout}s)",
        next_step=f"在 {cwd_rel} 执行这条命令并读取输出（命令原文可在卡片里修改后再批准）",
        how=command,
        risk="high",
    )
    if decision.get("decision") != "approve":
        reason = decision.get("reason") or "用户拒绝了执行"
        return await reject(f"命令未执行：{reason}", "approval_denied")

    edited = decision.get("edited") or {}
    if isinstance(edited, dict):
        new_cmd = str(edited.get("command") or "").strip()
        new_cwd = str(edited.get("cwd") or "").strip()
        if new_cmd and new_cmd != command:
            command = new_cmd
            started = time.perf_counter()
            try:
                _check_danger(command)
                tokens = _tokenize(command)
                exe, rest, via_cmd = _resolve_executable(tokens, cfg["allowlist"])
            except _Rejected as exc:
                return await reject(f"修改后的命令被拒绝：{exc.msg}", "danger_rejected")
        if new_cwd and new_cwd != cwd_rel:
            try:
                cwd = resolve_in_roots(new_cwd, roots, must_exist=True)
                if not cwd.is_dir():
                    raise WorkspaceError("cwd 必须是目录")
                cwd_rel = rel_display(cwd, root)
            except WorkspaceError as exc:
                return await reject(f"修改后的工作目录不可用：{exc}", "path_denied")

    # 4) 执行（不经过 shell；stdout/stderr 流式读取并截断）
    env = os.environ.copy()
    env.update(
        {
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "PYTHONUNBUFFERED": "1",
            "AGENT_WORKSPACE": str(root),
        }
    )
    argv = [exe, *rest]
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **kwargs,
        )
    except OSError as exc:
        return await reject(f"启动进程失败：{exc}", "spawn_failed")

    out_task = asyncio.create_task(_read_stream(proc.stdout))  # type: ignore[arg-type]
    err_task = asyncio.create_task(_read_stream(proc.stderr))  # type: ignore[arg-type]
    wait_task = asyncio.create_task(proc.wait())
    timed_out = False
    interrupted = False
    deadline = time.perf_counter() + args.timeout
    try:
        while not wait_task.done():
            if ctx.cancel.is_set():
                interrupted = True
                await _kill_tree(proc)
                break
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                timed_out = True
                await _kill_tree(proc)
                break
            await asyncio.wait({wait_task}, timeout=min(0.2, remaining))
    except asyncio.CancelledError:
        # 慢步骤被跳过或任务中止时，确保子进程树一起清理
        await _kill_tree(proc)
        out_task.cancel()
        err_task.cancel()
        wait_task.cancel()
        raise

    try:
        stdout, out_trunc = await asyncio.wait_for(out_task, timeout=3)
        stderr, err_trunc = await asyncio.wait_for(err_task, timeout=3)
    except Exception:  # noqa: BLE001
        out_task.cancel()
        err_task.cancel()
        stdout, stderr, out_trunc, err_trunc = "", "", False, False

    duration_ms = int((time.perf_counter() - started) * 1000)
    exit_code = proc.returncode
    truncated = out_trunc or err_trunc
    data = {
        "command": command,
        "cwd": cwd_rel,
        "exit_code": exit_code,
        "stdout": stdout.rstrip("\n"),
        "stderr": stderr.rstrip("\n"),
        "duration_ms": duration_ms,
        "timed_out": timed_out,
        "interrupted": interrupted,
        "stdout_truncated": out_trunc,
        "stderr_truncated": err_trunc,
    }
    if interrupted:
        await audit(session_id, "shell_exec", "exec", command, ok=False, summary="命令被用户中断", detail={"duration_ms": duration_ms})
        return fail("命令执行被用户中断", code="interrupted", data=data, truncated=truncated)
    if timed_out:
        msg = f"命令执行超时（>{args.timeout}s），进程树已终止"
        await audit(session_id, "shell_exec", "exec", command, ok=False, summary=msg, detail={"duration_ms": duration_ms})
        return fail(msg, code="timeout", data=data, truncated=truncated)

    summary = f"`{command}` 退出码 {exit_code}（{duration_ms / 1000:.1f}s）"
    if truncated:
        summary += "；输出已截断"
    await audit(
        session_id, "shell_exec", "exec", command, ok=exit_code == 0, summary=summary,
        detail={"cwd": cwd_rel, "exit_code": exit_code, "duration_ms": duration_ms, "truncated": truncated},
    )
    if exit_code != 0:
        tail = (stderr or stdout or "").strip().splitlines()[-1:] or [""]
        return fail(
            f"{summary}；stderr: {tail[0][:200]}" if tail[0] else summary,
            code="nonzero_exit",
            data=data,
            truncated=truncated,
        )
    return ok(summary, data, truncated=truncated)


register(
    ToolSpec(
        name="shell_exec",
        display_name="命令执行",
        description=(
            "在授权的工作目录内执行单条命令（默认关闭，需用户在设置里开启并配置允许的程序列表，如 git/python/npm/node）。"
            "每次执行前都会把完整命令展示给用户确认（可编辑）；危险命令（rm -rf、格式化、改系统配置等）直接拒绝；"
            "不支持管道、重定向、&&、; 等 shell 语法；强制超时、输出过长会截断。返回 exit_code、stdout、stderr、耗时和截断标记。"
        ),
        category="dev",
        args_model=ShellExecArgs,
        handler=shell_exec_run,
        default_enabled=False,
        danger=True,
        confirm=True,
    )
)
