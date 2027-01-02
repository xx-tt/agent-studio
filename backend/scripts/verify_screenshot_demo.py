"""M3 截图判据实测脚本（真机验收用，会打开记事本并自动批准桌面输入审批）。

流程：打开记事本 → 最大化/激活 → desktop_screenshot 取基线 → desktop_input 输入多行文本
      → task_verify(screenshot_changed, baseline) 正例 → 再取新基线、不改变画面 → 对照（应未通过）
      → 清理记事本进程。

数据目录隔离在临时目录（AGENT_DATA_DIR 覆盖），不触碰真实 data/ 与工作区。
运行：backend\\.venv\\Scripts\\python.exe backend\\scripts\\verify_screenshot_demo.py
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# 隔离数据目录：必须在 import app 之前设置（pydantic-settings 读 AGENT_DATA_DIR）
_TMP = tempfile.mkdtemp(prefix="agent_verify_demo_")
os.environ["AGENT_DATA_DIR"] = _TMP

from app.core.context import CURRENT_CTX, RunContext, resolve_approval  # noqa: E402
from app.tools import verify_tool  # noqa: E402,F401  （导入即注册 task_verify）
from app.tools.base import get_spec  # noqa: E402


async def _call(name: str, **kwargs) -> dict:
    spec = get_spec(name)
    if spec is None:
        return {"ok": False, "code": "unknown_tool", "summary": f"not registered: {name}"}
    out = await spec.handler(spec.args_model(**kwargs))
    try:
        return json.loads(out)
    except Exception:  # noqa: BLE001
        return {"ok": False, "summary": str(out)[:300]}


async def main() -> int:
    approvals: list[dict] = []

    def emit(ev: str, payload: dict) -> None:
        if ev == "approval":
            approvals.append(payload)
            resolve_approval(str(payload.get("id") or ""), "approve")

    ctx = RunContext(session_id="verify-demo", emit=emit)
    CURRENT_CTX.set(ctx)

    launch_pid = None
    try:
        r = await _call("app_launch", target="notepad", wait_seconds=10)
        launch_pid = (r.get("data") or {}).get("pid")
        print("[app_launch]", r.get("summary"))
        if not r.get("ok"):
            return 1
        await _call("desktop_window", action="maximize", app="Notepad")
        await _call("desktop_window", action="activate", app="Notepad")
        await asyncio.sleep(0.8)

        # 1) 基线截图
        shot = await _call("desktop_screenshot", note="M3 截图判据基线")
        base_path = (shot.get("data") or {}).get("path", "")
        print("[desktop_screenshot] path=", base_path)
        if not base_path:
            print(json.dumps(shot, ensure_ascii=False)[:400])
            return 1

        # 2) 在记事本里输入多行文本（desktop_input type，走审批卡——本脚本自动批准）
        lines = [f"第{i}行 verify screenshot change " + "ABCD1234 " * 4 for i in range(1, 16)]
        typed = await _call("desktop_input", action="type", x=500, y=500, text="\n".join(lines))
        print("[desktop_input]", typed.get("summary"))
        await asyncio.sleep(0.6)

        # 3) 正例：相对基线应判为变化
        pos = await _call("task_verify", kind="screenshot_changed", baseline=base_path, timeout=1.5)
        pos_data = pos.get("data") or {}
        print("[task_verify 正例]", pos.get("ok"), "code=", pos.get("code"))
        print("  ", json.dumps({k: pos_data.get(k) for k in ("verified", "reason", "observed", "channel", "elapsed_ms")}, ensure_ascii=False))

        # 4) 对照：再取一张新基线，不改变画面，应判为未变化
        shot2 = await _call("desktop_screenshot", note="M3 截图判据对照基线")
        base2 = (shot2.get("data") or {}).get("path", "")
        print("[desktop_screenshot 对照] path=", base2)
        await asyncio.sleep(0.4)
        neg = await _call("task_verify", kind="screenshot_changed", baseline=base2, timeout=1.5)
        neg_data = neg.get("data") or {}
        print("[task_verify 对照]", neg.get("ok"), "code=", neg.get("code"))
        print("  ", json.dumps({k: neg_data.get(k) for k in ("verified", "reason", "observed", "channel", "elapsed_ms")}, ensure_ascii=False))

        print("[approvals]", [(a.get("kind"), (a.get("payload") or {}).get("method")) for a in approvals])
        pos_ok = bool(pos_data.get("verified")) and float((pos_data.get("observed") or {}).get("changed_ratio", 0)) >= 0.01
        neg_ok = (neg_data.get("verified") is False) and neg.get("code") == "verify_failed"
        print("[result]", "PASS" if (pos_ok and neg_ok) else "FAIL", f"pos_ok={pos_ok} neg_ok={neg_ok}")
        return 0 if (pos_ok and neg_ok) else 1
    finally:
        for pid in (launch_pid,):
            if pid:
                try:
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
                except Exception:  # noqa: BLE001
                    pass
        time.sleep(0.5)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
