from __future__ import annotations

import asyncio
import os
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

    # 代码执行不再逐次弹确认卡片；无论是否写文件，全部执行结果都写入审计日志，可到审计页追溯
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
            "可以用相对路径读取 sales.xlsx 等文件做数据分析、批量处理、验证算法，也可以直接读写/生成工作区文件；"
            "可用标准库与 openpyxl、pandas、python-pptx、python-docx、matplotlib 等库。"
            "超时默认 20 秒，输出过长会截断；执行不弹确认卡片，但每次执行都写入审计日志。"
            "生成规范交付物（Word/Excel/PPT/PDF/图片）仍推荐 create_artifact，可内嵌预览。"
        ),
        category="compute",
        args_model=PythonExecArgs,
        handler=run,
        danger=True,
    )
)
