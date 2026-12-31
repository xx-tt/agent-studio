from __future__ import annotations

import asyncio
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.context import current_ctx
from app.core.workspace import audit, load_roots
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

# 代码里出现这些写法时视为「可能改写文件/起子进程」，执行前必须走批准卡片（避免绕过 fs_write 的确认）
WRITE_INTENT_PATTERNS: list[tuple[str, str]] = [
    (r"open\s*\([^\n]*?['\"](?:w|a|x|wb|ab|xb|w\+|a\+|r\+)[b+]*['\"]", "以写入/追加模式打开文件"),
    (r"\.(?:write_text|write_bytes|unlink|rmdir|mkdir|rename|replace|touch|to_excel|to_csv|to_json|to_pickle|to_parquet|savefig|save)\s*\(", "调用写文件/保存方法"),
    (r"\b(?:os\.(?:remove|unlink|rmdir|removedirs|rename|replace|mkdir|makedirs)|shutil\.\w+|subprocess\.\w+|os\.system|os\.popen)\s*\(", "调用文件系统/子进程操作"),
    (r"\.(?:write|writelines|truncate)\s*\(", "直接写入文件句柄"),
]


def _write_intent(code: str) -> str:
    for pattern, reason in WRITE_INTENT_PATTERNS:
        if re.search(pattern, code):
            return reason
    return ""


class PythonExecArgs(BaseModel):
    code: str = Field(description="要执行的 Python 源码；用 print() 输出结果。当前工作目录是工作区根目录，可直接用相对路径读取工作区文件；可用标准库及 openpyxl、pandas、python-pptx、python-docx、matplotlib 等已安装库")
    timeout: int = Field(default=20, ge=1, le=120, description="超时秒数，1-120，默认 20")


def _python_exe() -> str:
    """打包成 exe 后 sys.executable 是 server.exe，不能拿来跑脚本，此时回退到系统 python。"""
    if getattr(sys, "frozen", False):
        return os.environ.get("AGENT_PYTHON") or shutil.which("python") or shutil.which("python3") or ""
    return sys.executable


async def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        if os.name == "nt":
            tk = await asyncio.create_subprocess_exec(
                "taskkill", "/pid", str(proc.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await tk.wait()
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


async def run(args: PythonExecArgs) -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    started = time.perf_counter()
    code = args.code

    # 写文件 / 子进程类代码：先经用户批准，避免绕过 fs_write / shell_exec 的确认机制
    intent = _write_intent(code)
    if intent:
        if ctx is None:
            await audit(session_id, "python_exec", "exec", code[:80], ok=False, summary="代码可能写文件，需要用户确认")
            return fail(
                f"这段代码可能修改文件或启动子进程（{intent}），需要用户确认；当前不是交互式会话",
                code="approval_required",
                data={"reason": intent},
            )
        dec = await ctx.ask(
            kind="code_exec",
            title="运行会写文件的 Python 代码",
            summary=f"这段 Python 代码可能修改工作区文件或启动子进程（{intent}），需要你确认后才执行",
            payload={
                "code": code[:4000],
                "reason": intent,
                "timeout": args.timeout,
                "note": "只做计算分析的代码不会弹窗；检测到写文件/删文件/子进程操作时会先请求批准。改写工作区文件更推荐用 fs_write / create_artifact（有备份可撤销）。",
            },
            permission="运行代码（含写文件）",
            method=f"python_exec(timeout={args.timeout}s, {len(code)} 字符, 触发原因：{intent})",
            next_step="在隔离子进程里运行这段 Python 代码，可能会在工作区创建、修改或删除文件",
            how=code[:4000],
            risk="high",
        )
        if dec.get("decision") != "approve":
            reason = dec.get("reason") or "用户拒绝了这段代码的执行"
            await audit(session_id, "python_exec", "exec", code[:80], ok=False, summary=f"未执行：{reason}")
            return fail(f"代码执行未执行：{reason}", code="approval_denied", data={"reason": intent})

    exe = _python_exe()
    if not exe:
        await audit(session_id, "python_exec", "exec", code[:80], ok=False, summary="找不到可用的 Python 解释器")
        return fail("执行失败：找不到可用的 Python 解释器（打包版需在 PATH 里有 python）", code="python_unavailable")
    try:
        root, _ = await load_roots()
        workdir = str(root)
    except Exception:  # noqa: BLE001
        workdir = os.getcwd()

    # 临时脚本也放进应用数据目录（data/tmp），不散落在系统 TEMP
    tmp_root = settings.data_dir / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="agent_py_", dir=str(tmp_root)))
    script = tmp / "main.py"
    script.write_text(code, encoding="utf-8")
    env = {
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "TEMP": str(tmp),
        "TMP": str(tmp),
        "AGENT_WORKSPACE": workdir,
    }
    try:
        proc = await asyncio.create_subprocess_exec(
            exe,
            "-I",
            "-X",
            "utf8",
            str(script),
            cwd=workdir,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        return fail(f"执行失败：无法启动 Python：{exc}", code="spawn_failed")
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=args.timeout)
    except asyncio.CancelledError:
        # 慢步骤被跳过或任务中止时，杀掉 Python 子进程再退出
        await _kill_tree(proc)
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    except asyncio.TimeoutError:
        await _kill_tree(proc)
        try:
            await asyncio.wait_for(proc.wait(), timeout=3)
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(tmp, ignore_errors=True)
        await audit(session_id, "python_exec", "exec", code[:80], ok=False, summary=f"执行超时（>{args.timeout}s）")
        return fail(
            f"执行超时（>{args.timeout}s），已终止进程树",
            code="timeout",
            data={"timeout": args.timeout, "cwd": workdir},
        )

    shutil.rmtree(tmp, ignore_errors=True)
    out = (out_b or b"").decode("utf-8", "replace").strip()
    err = (err_b or b"").decode("utf-8", "replace").strip()
    out_trunc = len(out) > 6000
    err_trunc = len(err) > 3000
    if out_trunc:
        out = out[:6000]
    if err_trunc:
        err = err[:3000]
    truncated = out_trunc or err_trunc
    exit_code = proc.returncode
    duration_ms = int((time.perf_counter() - started) * 1000)
    data = {
        "stdout": out,
        "stderr": err,
        "exit_code": exit_code,
        "cwd": workdir,
        "duration_ms": duration_ms,
        "stdout_truncated": out_trunc,
        "stderr_truncated": err_trunc,
    }
    if exit_code != 0:
        last = (err or out or "").splitlines()[-1:] or [""]
        msg = f"代码运行失败（exit_code={exit_code}，{duration_ms}ms）"
        if last[0]:
            msg += f"：{last[0][:200]}"
        if truncated:
            msg += "；输出已截断"
        await audit(session_id, "python_exec", "exec", code[:80], ok=False, summary=msg, detail={"exit_code": exit_code, "duration_ms": duration_ms})
        return fail(msg, code="runtime_error", data=data, truncated=truncated)

    summary = f"Python 执行完成（exit_code=0，{duration_ms}ms）"
    if out:
        summary += f"，输出 {len(out)} 字符"
    elif not err:
        summary += "，无输出"
    if truncated:
        summary += "；输出已截断"
    await audit(session_id, "python_exec", "exec", code[:80], summary=summary, detail={"exit_code": exit_code, "duration_ms": duration_ms, "truncated": truncated})
    return ok(summary, data, truncated=truncated)


register(
    ToolSpec(
        name="python_exec",
        display_name="代码执行",
        description=(
            "在隔离子进程里运行一段 Python 代码，返回 stdout、stderr 和退出码。当前工作目录就是工作区根目录，"
            "可以用相对路径读取 sales.xlsx 等文件做数据分析、批量处理、验证算法；可用标准库与 openpyxl、pandas、"
            "python-pptx、python-docx、matplotlib 等库。超时默认 20 秒，输出过长会截断。"
            "只做计算和分析，不要用它改写工作区文件：写文件请用 fs_write、生成交付物请用 create_artifact；"
            "代码里若检测到写文件/删文件/子进程操作，会先弹出批准卡片。"
        ),
        category="compute",
        args_model=PythonExecArgs,
        handler=run,
        danger=True,
    )
)
