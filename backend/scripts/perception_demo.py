"""M4 分层感知路由演示脚本：输入一个问题，打印 RouteDecision JSON 与最近决策日志。

用法：
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\perception_demo.py "问题" [--window KW] [--no-vlm]

真机运行（读 D:\\AgentTest\\data 里的视觉模型配置）：
    set AGENT_DATA_DIR=D:\\AgentTest\\data
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


async def main() -> int:
    ap = argparse.ArgumentParser(description="分层感知路由演示（接口优先、视觉兜底）")
    ap.add_argument("question", nargs="+", help="要感知的问题")
    ap.add_argument("--window", default="", help="限定窗口（标题或进程名关键字）")
    ap.add_argument("--no-vlm", action="store_true", help="不允许调用视觉大模型")
    ns = ap.parse_args()
    question = " ".join(ns.question).strip()
    if not question:
        print('用法：python scripts\\perception_demo.py "问题" [--window KW] [--no-vlm]')
        return 2

    from app.core.perception_router import get_log, perceive

    dec = await perceive(question, window=ns.window or "", allow_vlm=not ns.no_vlm)
    print(json.dumps(dec.model_dump(), ensure_ascii=False, indent=2))
    print("---- get_log(5) ----")
    print(json.dumps(get_log(5), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
