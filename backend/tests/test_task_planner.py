"""任务规划器单测（独立脚本，不联网、不依赖 pytest）。

运行：backend\\.venv\\Scripts\\python.exe backend\\tests\\test_task_planner.py
退出码：0 全部通过 / 1 有失败项。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# 隔离数据目录，避免触碰真实 data/
_TMP = tempfile.mkdtemp(prefix="agent_planner_test_")
os.environ["AGENT_DATA_DIR"] = _TMP

from app.core.task_planner import (  # noqa: E402
    PlannedStep,
    StepVerify,
    fallback_plan,
    parse_plan,
    plan_task,
    revise_plan,
)

PASSED = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"PASS {name}")
    else:
        FAILED += 1
        print(f"FAIL {name} :: {detail[:400]}")


def fake_invoke(seq):
    """按调用顺序返回 seq 中的条目（超出则重复最后一个）；记录每次 (system, user)。可返回异常实例来模拟抛错。"""
    calls: list[tuple[str, str]] = []

    async def _invoke(system: str, user: str) -> str:
        calls.append((system, user))
        item = seq[min(len(calls) - 1, len(seq) - 1)]
        if isinstance(item, Exception):
            raise item
        return str(item)

    return _invoke, calls


def _plan_json(goal: str, steps: list[dict]) -> str:
    return json.dumps({"goal": goal, "steps": steps}, ensure_ascii=False)


GOOD3 = [
    {"text": "启动记事本", "tool": "app_launch", "verify": {"kind": "window_title_contains", "value": "记事本", "desc": "窗口标题出现"}},
    {"text": "在编辑区输入文字", "tool": "desktop_input", "verify": {"kind": "ui_contains", "value": "冒烟", "desc": "界面出现输入文字"}},
    {"text": "确认任务完成", "tool": "", "verify": {"kind": "none", "value": "", "desc": "收尾"}},
]


async def main() -> int:
    tools = ["app_launch", "desktop_input", "desktop_ui_tree", "desktop_screenshot"]

    # 1. 正常 JSON（3 步）→ 字段齐全、source="llm"
    plan = parse_plan(_plan_json("打开记事本并输入文字", GOOD3), tools, goal="打开记事本并输入文字")
    check(
        "1 正常 JSON 解析",
        plan.source == "llm"
        and len(plan.steps) == 3
        and plan.steps[0].tool == "app_launch"
        and plan.steps[0].verify.kind == "window_title_contains"
        and plan.steps[0].verify.value == "记事本"
        and plan.steps[2].tool == ""
        and plan.warnings == []
        and plan.revision is None,
        plan.model_dump_json()[:300],
    )

    # 2. ```json 围栏 + 前后夹废话 → 仍能解析（顶层数组也接受）
    fenced = (
        "好的，下面是规划方案：\n```json\n"
        + _plan_json("打开记事本", GOOD3[:1])
        + "\n```\n如需调整请告诉我。"
    )
    p2 = parse_plan(fenced, tools, goal="打开记事本")
    check(
        "2 围栏+前后说明文字仍可解析",
        len(p2.steps) == 1 and p2.steps[0].text == "启动记事本" and p2.steps[0].tool == "app_launch",
        p2.model_dump_json()[:300],
    )
    p2b = parse_plan('前面是说明 [注意] 后面跟 JSON：' + json.dumps([GOOD3[0]], ensure_ascii=False) + " 完毕", tools, goal="g")
    check("2b 顶层数组 + 文本里的方括号干扰仍可解析", len(p2b.steps) == 1 and p2b.steps[0].text == "启动记事本", p2b.model_dump_json()[:300])

    # 3. 两次都返回坏 JSON → 走 fallback_plan，source="fallback"，1 步，不抛异常
    inv3, calls3 = fake_invoke(["这不是 JSON，只是闲聊", "还是不是 JSON"])
    p3 = await plan_task("打开浏览器并进入 GitHub", tools, invoke=inv3)
    check(
        "3 两次坏 JSON → fallback（1 步，不外抛）",
        p3.source == "fallback"
        and len(p3.steps) == 1
        and p3.steps[0].tool == ""
        and p3.steps[0].verify.kind == "none"
        and "直接完成任务：打开浏览器并进入 GitHub" in p3.steps[0].text
        and len(calls3) == 2,
        p3.model_dump_json()[:300] + f" calls={len(calls3)}",
    )

    # 4. 第一次坏、第二次好 → 重试成功，source="llm"，且第二次 user 消息里带上了错误提示
    inv4, calls4 = fake_invoke(["not json at all", _plan_json("打开记事本", GOOD3[:1])])
    p4 = await plan_task("打开记事本", tools, invoke=inv4)
    check(
        "4 先坏后好 → 重试成功",
        p4.source == "llm" and len(p4.steps) == 1 and p4.steps[0].text == "启动记事本" and len(calls4) == 2,
        p4.model_dump_json()[:260] + f" calls={len(calls4)}",
    )
    check(
        "4b 第二次 user 消息带上解析错误提示",
        len(calls4) == 2 and "上一次输出无法解析" in calls4[1][1] and "打开记事本" in calls4[1][1],
        calls4[1][1][-260:] if len(calls4) == 2 else "",
    )

    # 5. tool="不存在的工具" → 被置空且 warnings 有记录
    bad_tool = [
        {"text": "启动记事本", "tool": "不存在的工具", "verify": {"kind": "window_title_contains", "value": "记事本"}},
    ]
    p5 = parse_plan(_plan_json("打开记事本", bad_tool), tools, goal="打开记事本")
    check(
        "5 未知工具被置空并记 warning",
        p5.steps[0].tool == "" and any("不存在的工具" in w and "已置空" in w for w in p5.warnings),
        p5.model_dump_json()[:300],
    )

    # 6. 给 12 步 + max_steps=10 → 截断为 10 步且 warnings 提示
    twelve = [
        {"text": f"第 {i} 步动作", "tool": "app_launch", "verify": {"kind": "screenshot_changed", "value": ""}}
        for i in range(1, 13)
    ]
    inv6, _calls6 = fake_invoke([_plan_json("十二步任务", twelve)])
    p6 = await plan_task("十二步任务", tools, invoke=inv6, max_steps=10)
    check(
        "6 超过 max_steps 截断并提示",
        len(p6.steps) == 10
        and p6.steps[-1].text == "第 10 步动作"
        and any("步骤超过 10 步" in w for w in p6.warnings),
        f"len={len(p6.steps)} warnings={p6.warnings}",
    )

    # 7. revise_plan 第 2 步失败 → 第 1 步不变、后面是新步骤、revision.failed_index == 2
    base_steps = [
        PlannedStep(text="启动浏览器", tool="app_launch", verify=StepVerify(kind="window_title_contains", value="Edge")),
        PlannedStep(text="输入网址", tool="desktop_input", verify=StepVerify(kind="url_contains", value="github")),
        PlannedStep(text="读取页面", tool="browser_extract", verify=StepVerify(kind="ui_contains", value="Repository")),
    ]
    inv7, calls7 = fake_invoke(
        [
            json.dumps(
                [
                    {"text": "改用浏览器地址栏输入", "tool": "desktop_input", "verify": {"kind": "url_contains", "value": "github.com", "desc": "地址栏正确"}},
                    {"text": "确认页面标题", "tool": "desktop_ui_tree", "verify": {"kind": "ui_contains", "value": "GitHub", "desc": "页面就绪"}},
                ],
                ensure_ascii=False,
            )
        ]
    )
    p7 = await revise_plan("打开浏览器进入 GitHub", base_steps, 2, "输入后地址栏仍是空白页", tools, invoke=inv7)
    check(
        "7 revise_plan 保留前缀并替换后续",
        len(p7.steps) == 3
        and p7.steps[0].text == base_steps[0].text
        and p7.steps[0].tool == "app_launch"
        and p7.steps[1].text == "改用浏览器地址栏输入"
        and p7.steps[2].text == "确认页面标题"
        and p7.revision is not None
        and p7.revision.get("failed_index") == 2
        and "空白页" in str(p7.revision.get("observation")),
        p7.model_dump_json()[:400],
    )
    check(
        "7b revise_plan user 提示含失败现象与序号",
        len(calls7) == 1 and "输入后地址栏仍是空白页" in calls7[0][1] and "第 2 步" in calls7[0][1],
        calls7[0][1][:300] if calls7 else "",
    )

    # 8. verify.kind 写成 "foo" → 归一为 none；verify 写成字符串 → 转成 desc
    weird = [
        {"text": "步骤甲", "tool": "", "verify": {"kind": "foo", "value": "bar"}},
        {"text": "步骤乙", "tool": "", "verify": "人工确认即可"},
    ]
    p8 = parse_plan(json.dumps(weird, ensure_ascii=False), tools, goal="怪 verify")
    check(
        "8 非法 verify.kind 归一为 none；字符串 verify 转 desc",
        len(p8.steps) == 2
        and p8.steps[0].verify.kind == "none"
        and p8.steps[1].verify.kind == "none"
        and p8.steps[1].verify.desc == "人工确认即可",
        p8.model_dump_json()[:300],
    )

    # 9. invoke 抛异常 → fallback，不外抛
    inv9, _calls9 = fake_invoke([RuntimeError("模拟网络超时")])
    p9 = await plan_task("打开记事本", tools, invoke=inv9)
    check(
        "9 invoke 抛异常 → fallback 不外抛",
        p9.source == "fallback" and len(p9.steps) == 1,
        p9.model_dump_json()[:260],
    )

    # 10. 空步骤 / 无法解析 → parse_plan 抛 ValueError；fallback_plan 单步
    thrown = False
    try:
        parse_plan('{"steps":[]}', tools, goal="空")
    except ValueError:
        thrown = True
    check("10 空 steps 抛 ValueError", thrown)
    thrown2 = False
    try:
        parse_plan("完全不是 JSON", tools, goal="坏")
    except ValueError:
        thrown2 = True
    check("10b 无法解析抛 ValueError", thrown2)
    fb = fallback_plan("打开画图")
    check(
        "10c fallback_plan 结构",
        fb.source == "fallback"
        and len(fb.steps) == 1
        and "打开画图" in fb.steps[0].text
        and fb.steps[0].verify.kind == "none"
        and "模型规划不可用" in fb.steps[0].verify.desc,
        fb.model_dump_json()[:260],
    )

    # 11. revise_plan 重规划失败 → 原步骤 + warning，不外抛
    inv11, _calls11 = fake_invoke(["还是坏 JSON"])
    p11 = await revise_plan("打开记事本", base_steps[:2], 2, "点击没反应", tools, invoke=inv11)
    check(
        "11 revise_plan 失败沿用原计划",
        len(p11.steps) == 2
        and p11.steps[0].text == base_steps[0].text
        and p11.steps[1].text == base_steps[1].text
        and any("重规划失败，沿用原计划" in w for w in p11.warnings),
        p11.model_dump_json()[:300],
    )

    print(f"\n{'-' * 48}\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    try:
        code = asyncio.run(main())
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    sys.exit(code)
