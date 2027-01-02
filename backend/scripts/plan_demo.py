"""任务规划器演示脚本：读 DB 里的默认对话模型，把一个自然语言任务规划成 TaskPlan 并打印 JSON。

用法（在 backend 目录下运行）：
    .venv\\Scripts\\python.exe scripts\\plan_demo.py "打开浏览器并进入 GitHub"
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # backend/
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


async def main() -> int:
    goal = " ".join(sys.argv[1:]).strip()
    if not goal:
        print('用法：python scripts\\plan_demo.py "任务描述"')
        return 2

    import app.tools  # noqa: F401  导入即注册内置工具
    from app.api.chat import _resolve_target
    from app.core.task_planner import plan_task
    from app.db.session import SessionLocal, init_db
    from app.tools.base import all_specs

    await init_db()
    # 可用工具直接取注册表里的实际注册结果（不手写清单）
    available: list[str] = []
    seen: set[str] = set()
    for spec in all_specs():
        if spec.name not in seen:
            seen.add(spec.name)
            available.append(spec.name)

    async with SessionLocal() as db:
        target = await _resolve_target(db)
    if target is None:
        print("未找到默认 chat 模型配置：请先在「设置 → 模型配置」里添加对话模型")
        return 1

    print(f"目标：{goal}")
    print(f"模型：{target.model} | 已注册工具 {len(available)} 个")
    t0 = time.perf_counter()
    plan = await plan_task(goal, available, target=target)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    print(plan.model_dump_json(indent=2))
    print(f"\n耗时 {elapsed_ms:.0f} ms | source={plan.source} | 步骤数={len(plan.steps)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
