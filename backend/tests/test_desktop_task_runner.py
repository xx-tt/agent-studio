"""闭环编排 desktop_task_runner 离线单测（独立脚本，不联网、不碰桌面，全部用注入依赖）。

运行：backend\\.venv\\Scripts\\python.exe backend\\tests\\test_desktop_task_runner.py
退出码：0 全部通过 / 1 有失败项。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

_TMP = tempfile.mkdtemp(prefix="agent_runner_test_")
os.environ["AGENT_DATA_DIR"] = _TMP

import app.tools  # noqa: E402,F401 —— 注册内置工具（参数生成需要 get_spec）
from app.core.context import current_ctx  # noqa: E402
from app.core.desktop_task_runner import RunReport, RunStepTrace, run_task  # noqa: E402
from app.core.task_planner import PlannedStep, StepVerify, TaskPlan  # noqa: E402
from app.tools.result import fail, ok  # noqa: E402

PASSED = 0
FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"PASS {name}")
    else:
        FAILED += 1
        print(f"FAIL {name} :: {detail[:500]}")


def step(text: str, tool: str = "app_launch", *, args: dict | None = None, kind: str = "window_title_contains", value: str = "Notepad") -> PlannedStep:
    return PlannedStep(
        text=text,
        tool=tool,
        verify=StepVerify(kind=kind, value=value),
        args=args if args is not None else ({"target": "notepad"} if tool == "app_launch" else {}),
    )


def plan_of(*steps: PlannedStep) -> TaskPlan:
    return TaskPlan(goal="测试任务", steps=list(steps), source="llm")


def make_plan_fn(plans):
    """plans: TaskPlan 或 list[TaskPlan]（按调用次序返回）"""
    seq = list(plans) if isinstance(plans, (list, tuple)) else [plans]
    calls = {"n": 0}

    async def _plan(goal, available_tools, *, target=None, max_steps=10):
        p = seq[min(calls["n"], len(seq) - 1)]
        calls["n"] += 1
        return p

    return _plan, calls


def make_perceive(vlm: bool = False):
    calls = []

    async def _perceive(question, *, step_text=""):
        calls.append(question)
        return SimpleNamespace(channel="os", degraded=False, vlm_called=vlm, elapsed_ms=12)

    return _perceive, calls


def make_verify(results):
    """results: 依次返回的 bool 或 (bool, reason)；用完后重复最后一个。"""
    seq = list(results)
    calls = []

    async def _verify(kind, value, **kw):
        idx = min(len(calls), len(seq) - 1)
        item = seq[idx]
        calls.append((kind, value, kw.get("window", "")))
        if isinstance(item, tuple):
            good, reason = item
        else:
            good, reason = bool(item), ("验证通过" if item else "未通过")
        return SimpleNamespace(verified=good, reason=reason, kind=kind)

    return _verify, calls


def make_tool(handler):
    calls = []

    async def _runner(tool, args):
        calls.append((tool, dict(args or {})))
        out = handler(tool, args)
        if asyncio.iscoroutine(out):
            out = await out
        return out

    return _runner, calls


def _dumps(r: RunReport) -> str:
    try:
        return r.model_dump_json()[:600]
    except Exception:  # noqa: BLE001
        return str(r)[:600]


async def main() -> int:
    tools = ["app_launch", "desktop_input", "task_verify"]

    # ---------------- 1. 2 步全部通过 ----------------
    p1 = plan_of(
        step("打开记事本", args={"target": "notepad"}, value="Notepad"),
        step("确认标题", tool="task_verify", args={"kind": "window_title_contains"}, value="Notepad"),
    )
    plan_fn, _ = make_plan_fn(p1)
    perceive_fn, perceive_calls = make_perceive(False)
    verify_fn, verify_calls = make_verify([True, True])
    tool_runner, tool_calls = make_tool(lambda tool, args: ok(f"{tool} 成功", {"x": 1}))
    r1 = await run_task(
        "打开记事本并确认",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=perceive_fn,
        verify_fn=verify_fn,
        tool_runner=tool_runner,
    )
    check(
        "1 两步全部通过",
        r1.success is True
        and r1.steps_planned == 2
        and r1.steps_executed == 2
        and len(r1.steps_trace) == 2
        and r1.total_retries == 0
        and r1.replans == 0
        and all(t.action_ok and t.verified is True and t.retries == 0 for t in r1.steps_trace)
        and [t.index for t in r1.steps_trace] == [0, 1]
        and [c[0] for c in tool_calls] == ["app_launch", "task_verify"]
        and len(perceive_calls) == 2
        and r1.vlm_calls == 0
        and r1.approvals == 0
        and r1.final_reason == "全部步骤完成",
        _dumps(r1),
    )

    # ---------------- 2. 第 2 步首次验证失败、重试后通过 ----------------
    p2 = plan_of(
        step("打开记事本", args={"target": "notepad"}),
        step("确认标题", tool="task_verify", args={"kind": "window_title_contains"}, value="Notepad"),
    )
    plan_fn, _ = make_plan_fn(p2)
    perceive_fn, _ = make_perceive(False)
    verify_fn, verify_calls = make_verify([True, (False, "窗口未出现"), True])
    tool_runner, tool_calls = make_tool(lambda tool, args: ok("ok"))
    r2 = await run_task(
        "打开记事本",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=perceive_fn,
        verify_fn=verify_fn,
        tool_runner=tool_runner,
        max_retries_per_step=2,
    )
    t2 = r2.steps_trace[1] if len(r2.steps_trace) > 1 else RunStepTrace(index=-1, text="")
    check(
        "2 第 2 步首次验证失败重试后通过",
        r2.success is True
        and r2.total_retries == 1
        and t2.retries == 1
        and t2.verified is True
        and t2.action_ok is True
        and t2.verify_reason == "验证通过"
        and len(verify_calls) == 3
        and len(tool_calls) == 3,
        _dumps(r2),
    )

    # ---------------- 3. 重试耗尽 → revise → 新计划第 2 步通过 ----------------
    s1 = step("打开记事本", args={"target": "notepad"})
    s2_bad = step("确认标题", tool="task_verify", args={"kind": "window_title_contains"}, value="坏的")
    s2_good = step("换判据确认标题", tool="task_verify", args={"kind": "window_title_contains"}, value="好的")
    p3 = plan_of(s1, s2_bad)
    revised3 = plan_of(s1, s2_good)
    plan_fn, _ = make_plan_fn(p3)
    perceive_fn, _ = make_perceive(False)
    verify_fn, _ = make_verify([True, False, False, True])
    tool_runner, _ = make_tool(lambda tool, args: ok("ok"))
    revise_calls = []

    async def revise_fn(goal, steps, failed_index, observation, available_tools, *, target=None, max_steps=10):
        revise_calls.append({"goal": goal, "failed_index": failed_index, "observation": observation, "n_steps": len(steps)})
        return revised3

    r3 = await run_task(
        "打开记事本并确认",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=perceive_fn,
        verify_fn=verify_fn,
        tool_runner=tool_runner,
        revise_fn=revise_fn,
        max_retries_per_step=1,
        max_replans=2,
    )
    revised_traces = [t for t in r3.steps_trace if t.revised]
    check(
        "3 重试耗尽后重规划成功",
        r3.success is True
        and r3.replans == 1
        and len(revise_calls) == 1
        and revise_calls[0]["failed_index"] == 2
        and "验证未通过" in revise_calls[0]["observation"]
        and len(revised_traces) == 1
        and revised_traces[0].index == 1
        and revised_traces[0].verified is False
        and r3.steps_trace[-1].index == 1
        and r3.steps_trace[-1].revised is False
        and r3.steps_trace[-1].verified is True
        and r3.total_retries >= 1,
        _dumps(r3) + f" revise={revise_calls}",
    )

    # ---------------- 4. 重规划后仍失败、耗尽 max_replans → 终止 ----------------
    p4 = plan_of(s1, s2_bad)
    plan_fn, _ = make_plan_fn(p4)
    perceive_fn, _ = make_perceive(False)
    verify_fn, _ = make_verify([True, False])
    tool_runner, _ = make_tool(lambda tool, args: ok("ok"))
    replan_calls = {"n": 0}

    async def revise_always_bad(goal, steps, failed_index, observation, available_tools, *, target=None, max_steps=10):
        replan_calls["n"] += 1
        return plan_of(steps[0], s2_bad)

    r4 = await run_task(
        "打开记事本并确认",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=perceive_fn,
        verify_fn=verify_fn,
        tool_runner=tool_runner,
        revise_fn=revise_always_bad,
        max_retries_per_step=0,
        max_replans=2,
    )
    check(
        "4 重规划仍失败耗尽 max_replans 终止",
        r4.success is False
        and r4.error == ""
        and r4.replans == 2
        and replan_calls["n"] == 2
        and "第 2 步失败" in r4.final_reason
        and len([t for t in r4.steps_trace if t.revised]) == 2
        and r4.steps_trace[-1].verified is False,
        _dumps(r4),
    )

    # ---------------- 4b. revise 抛异常 → 记 revised 并终止 ----------------
    async def revise_raises(goal, steps, failed_index, observation, available_tools, *, target=None, max_steps=10):
        raise RuntimeError("revise boom")

    plan_fn, _ = make_plan_fn(plan_of(s1, s2_bad))
    r4b = await run_task(
        "打开记事本并确认",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True, False])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
        revise_fn=revise_raises,
        max_retries_per_step=0,
        max_replans=2,
    )
    check(
        "4b revise 抛异常按未生效终止、不外抛",
        r4b.success is False
        and r4b.error == ""
        and r4b.replans == 0
        and len(r4b.steps_trace) == 2
        and r4b.steps_trace[-1].revised is True
        and "第 2 步失败" in r4b.final_reason,
        _dumps(r4b),
    )

    # ---------------- 5. 工具返回 ok=false → action_code 取信封 code 并走重试 ----------------
    p5 = plan_of(step("打开应用", args={"target": "notepad"}, value="Notepad"))
    plan_fn, _ = make_plan_fn(p5)
    perceive_fn, _ = make_perceive(False)
    verify_fn, verify_calls5 = make_verify([True])
    tool_runner, tool_calls5 = make_tool(lambda tool, args: fail("窗口超时", code="window_timeout"))
    r5 = await run_task(
        "打开应用",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=perceive_fn,
        verify_fn=verify_fn,
        tool_runner=tool_runner,
        max_retries_per_step=1,
        enable_replan=False,
    )
    t5 = r5.steps_trace[0] if r5.steps_trace else RunStepTrace(index=-1, text="")
    check(
        "5 ok=false 取信封 code 并重试耗尽",
        r5.success is False
        and t5.action_ok is False
        and t5.action_code == "window_timeout"
        and t5.retries == 1
        and r5.total_retries == 1
        and len(tool_calls5) == 2
        and "window_timeout" in r5.final_reason
        and "第 1 步失败" in r5.final_reason
        and t5.verified is True,  # 工具失败了仍做了验证（真动手了才验）
        _dumps(r5),
    )

    # ---------------- 5b. 步骤没指定工具 → no_tool ----------------
    p5b = plan_of(PlannedStep(text="随便做点什么", tool="", verify=StepVerify(kind="none")))
    plan_fn, _ = make_plan_fn(p5b)
    r5b = await run_task(
        "没有工具",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
        max_retries_per_step=0,
        enable_replan=False,
    )
    check(
        "5b 步骤无工具 → action_code=no_tool",
        r5b.success is False
        and r5b.steps_trace[0].action_ok is False
        and r5b.steps_trace[0].action_code == "no_tool"
        and "no_tool" in r5b.final_reason,
        _dumps(r5b),
    )

    # ---------------- 6. 参数非法：生成非 JSON / 输出非信封 → args_invalid ----------------
    p6a = plan_of(
        PlannedStep(text="打开记事本", tool="app_launch", verify=StepVerify(kind="none"), args={})
    )
    plan_fn, _ = make_plan_fn(p6a)
    r6a = await run_task(
        "打开记事本",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
        arg_gen_fn=lambda system, user: "这不是 JSON，只是一段文字",
        max_retries_per_step=0,
        enable_replan=False,
    )
    t6a = r6a.steps_trace[0] if r6a.steps_trace else RunStepTrace(index=-1, text="")
    check(
        "6a 参数生成为非 JSON → args_invalid",
        r6a.success is False
        and t6a.action_ok is False
        and t6a.action_code == "args_invalid"
        and "args_invalid" in r6a.final_reason,
        _dumps(r6a),
    )

    # 6b 生成函数返回对象不是该工具参数的合法值（类型错误，校验失败）
    p6b = plan_of(
        PlannedStep(text="打开记事本", tool="app_launch", verify=StepVerify(kind="none"), args={})
    )
    plan_fn, _ = make_plan_fn(p6b)
    r6b = await run_task(
        "打开记事本",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
        arg_gen_fn=lambda system, user: '{"wait_seconds": "很久很久"}',
        max_retries_per_step=0,
        enable_replan=False,
    )
    t6b = r6b.steps_trace[0] if r6b.steps_trace else RunStepTrace(index=-1, text="")
    check(
        "6b 参数生成未过 schema 校验 → args_invalid",
        r6b.success is False and t6b.action_code == "args_invalid",
        _dumps(r6b),
    )

    # 6c tool_runner 返回非 JSON 文本 → args_invalid
    p6c = plan_of(step("打开记事本", args={"target": "notepad"}, value="Notepad"))
    plan_fn, _ = make_plan_fn(p6c)
    r6c = await run_task(
        "打开记事本",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=make_tool(lambda tool, args: "plain text output")[0],
        max_retries_per_step=0,
        enable_replan=False,
    )
    t6c = r6c.steps_trace[0] if r6c.steps_trace else RunStepTrace(index=-1, text="")
    check(
        "6c tool_runner 返回非信封文本 → args_invalid",
        r6c.success is False and t6c.action_ok is False and t6c.action_code == "args_invalid",
        _dumps(r6c),
    )

    # 6d 生成函数成功给出合法参数 → 正常执行
    p6d = plan_of(
        PlannedStep(text="打开记事本", tool="app_launch", verify=StepVerify(kind="none"), args={})
    )
    plan_fn, _ = make_plan_fn(p6d)
    tool_runner, tool_calls6d = make_tool(lambda tool, args: ok("打开了"))
    r6d = await run_task(
        "打开记事本",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=tool_runner,
        arg_gen_fn=lambda system, user: '```json\n{"target": "notepad", "wait_seconds": 5}\n```',
        max_retries_per_step=0,
        enable_replan=False,
    )
    check(
        "6d 参数生成合法（围栏 JSON）→ 正常执行并记录 action_args",
        r6d.success is True
        and r6d.steps_trace[0].action_args == {"target": "notepad", "wait_seconds": 5}
        and tool_calls6d[0][1] == {"target": "notepad", "wait_seconds": 5},
        _dumps(r6d),
    )

    # ---------------- 7. 注入函数抛异常 → success=False、error 非空、不外抛 ----------------
    async def plan_raises(goal, available_tools, *, target=None, max_steps=10):
        raise RuntimeError("plan boom")

    r7 = await run_task(
        "会崩的任务",
        available_tools=tools,
        plan_fn=plan_raises,
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
    )
    check(
        "7a plan_fn 抛异常被兜住",
        r7.success is False and "RuntimeError" in r7.error and "plan boom" in r7.error and r7.error != "",
        _dumps(r7),
    )

    async def tool_raises(tool, args):
        raise ValueError("tool boom")

    plan_fn, _ = make_plan_fn(plan_of(step("打开记事本", value="Notepad")))
    r7b = await run_task(
        "工具崩",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=tool_raises,
    )
    check(
        "7b tool_runner 抛异常被兜住",
        r7b.success is False and "ValueError" in r7b.error and "tool boom" in r7b.error,
        _dumps(r7b),
    )

    # ---------------- 8. 审批计数与放行策略 ----------------
    def ask_tool(kind: str, risk: str):
        async def runner(tool, args):
            ctx = current_ctx()
            dec = await ctx.ask(kind, "标题", "摘要", {"permission": "p"}, risk=risk)
            if dec.get("decision") == "approve":
                return ok(f"{kind} 已放行", {"decision": dec})
            return fail(f"被拒绝：{dec.get('reason')}", code="approval_denied")

        return runner

    async def run_one(step_tool: str, runner, *, allow_write: bool, approver=None, kind: str = "none"):
        pl = plan_of(PlannedStep(text="动作", tool=step_tool, verify=StepVerify(kind="none"), args={"x": "1"}))
        pf, _ = make_plan_fn(pl)
        return await run_task(
            "审批测试",
            available_tools=[step_tool],
            plan_fn=pf,
            perceive_fn=make_perceive(False)[0],
            verify_fn=make_verify([True])[0],
            tool_runner=runner,
            arg_gen_fn=lambda s, u: "{}",
            approver=approver,
            allow_write=allow_write,
            max_retries_per_step=0,
            enable_replan=False,
        )

    r8_low = await run_one("desktop_screenshot", ask_tool("desktop_screenshot", "low"), allow_write=False)
    r8_high_reject = await run_one("desktop_input", ask_tool("desktop_input", "high"), allow_write=False)
    r8_high_allow = await run_one("desktop_input", ask_tool("desktop_input", "high"), allow_write=True)
    r8_shell = await run_one("shell_exec", ask_tool("shell_exec", "high"), allow_write=True)

    class CountingApprover:
        def __init__(self):
            self.calls = 0

        async def decide(self, *, kind, risk, allow_write, payload):
            self.calls += 1
            return {"decision": "approve", "auto": True}

    cnt = CountingApprover()
    r8_custom = await run_one("shell_exec", ask_tool("shell_exec", "high"), allow_write=False, approver=cnt, kind="high")
    check(
        "8a AutoApprover：low 放行、approvals=1",
        r8_low.success is True and r8_low.approvals == 1 and r8_low.steps_trace[0].action_ok is True,
        _dumps(r8_low),
    )
    check(
        "8b AutoApprover：high + allow_write=False 被拒、action_code=approval_denied",
        r8_high_reject.success is False
        and r8_high_reject.approvals == 1
        and r8_high_reject.steps_trace[0].action_ok is False
        and r8_high_reject.steps_trace[0].action_code == "approval_denied",
        _dumps(r8_high_reject),
    )
    check(
        "8c AutoApprover：high + allow_write=True + desktop_input 放行",
        r8_high_allow.success is True
        and r8_high_allow.approvals == 1
        and r8_high_allow.steps_trace[0].action_ok is True,
        _dumps(r8_high_allow),
    )
    check(
        "8d AutoApprover：shell_exec 即使 allow_write=True 也被拒",
        r8_shell.success is False
        and r8_shell.approvals == 1
        and r8_shell.steps_trace[0].action_code == "approval_denied",
        _dumps(r8_shell),
    )
    check(
        "8e 注入 approver：approvals 等于 ctx.ask 次数、按其决定放行",
        r8_custom.success is True and r8_custom.approvals == 1 and cnt.calls == 1,
        _dumps(r8_custom) + f" cnt={cnt.calls}",
    )

    # ---------------- 9. 消融开关 ----------------
    # 9a enable_verify=False → 不调 verify_fn、verified=None、success=True
    p9 = plan_of(step("打开记事本", args={"target": "notepad"}, value="Notepad"))
    plan_fn, _ = make_plan_fn(p9)
    verify_fn, verify_calls9 = make_verify([False])
    r9a = await run_task(
        "关验证",
        available_tools=tools,
        plan_fn=plan_fn,
        perceive_fn=make_perceive(False)[0],
        verify_fn=verify_fn,
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
        enable_verify=False,
    )
    check(
        "9a enable_verify=False：不调 verify_fn、verified=None、success=True",
        r9a.success is True
        and len(verify_calls9) == 0
        and r9a.steps_trace[0].verified is None
        and r9a.steps_trace[0].verify_kind == "",
        _dumps(r9a),
    )

    # 9b enable_router=False → 不调 perceive_fn、vlm_calls=0、perceive={}
    perceive_fn, perceive_calls9 = make_perceive(True)
    r9b = await run_task(
        "关感知",
        available_tools=tools,
        plan_fn=make_plan_fn(p9)[0],
        perceive_fn=perceive_fn,
        verify_fn=make_verify([True])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
        enable_router=False,
    )
    check(
        "9b enable_router=False：不调 perceive_fn、vlm_calls=0、perceive={}",
        r9b.success is True
        and len(perceive_calls9) == 0
        and r9b.vlm_calls == 0
        and r9b.steps_trace[0].perceive == {},
        _dumps(r9b),
    )

    # 9c enable_router=True 且感知 vlm_called=True → vlm_calls 递增
    r9c = await run_task(
        "开感知走VLM",
        available_tools=tools,
        plan_fn=make_plan_fn(p9)[0],
        perceive_fn=make_perceive(True)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
        enable_router=True,
    )
    check(
        "9c 感知 vlm_called=True → vlm_calls=1 且 perceive 字段齐全",
        r9c.success is True
        and r9c.vlm_calls == 1
        and r9c.steps_trace[0].perceive.get("channel") == "os"
        and r9c.steps_trace[0].perceive.get("vlm_called") is True
        and r9c.steps_trace[0].perceive.get("elapsed_ms") == 12,
        _dumps(r9c),
    )

    # 9d enable_replan=False → 重试耗尽直接失败、replans=0、revise 不调用
    revise_called = {"n": 0}

    async def revise_should_not_call(*a, **k):
        revise_called["n"] += 1
        return plan_of(s1, s2_good)

    p9d = plan_of(s1, step("会失败", tool="task_verify", args={"kind": "window_title_contains"}, value="x"))
    r9d = await run_task(
        "关重规划",
        available_tools=tools,
        plan_fn=make_plan_fn(p9d)[0],
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True, False])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
        revise_fn=revise_should_not_call,
        max_retries_per_step=1,
        enable_replan=False,
    )
    check(
        "9d enable_replan=False：重试耗尽直接失败、replans=0",
        r9d.success is False
        and r9d.replans == 0
        and revise_called["n"] == 0
        and r9d.steps_trace[-1].revised is False
        and "第 2 步失败" in r9d.final_reason,
        _dumps(r9d) + f" revise={revise_called}",
    )

    # 9e 判据为 none → 不调 verify_fn、verified=None
    p9e = plan_of(PlannedStep(text="无需验证", tool="app_launch", verify=StepVerify(kind="none"), args={"target": "notepad"}))
    verify_fn, verify_calls9e = make_verify([False])
    r9e = await run_task(
        "判据none",
        available_tools=tools,
        plan_fn=make_plan_fn(p9e)[0],
        perceive_fn=make_perceive(False)[0],
        verify_fn=verify_fn,
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
    )
    check(
        "9e 判据 none：不调 verify_fn、verified=None、success=True",
        r9e.success is True
        and len(verify_calls9e) == 0
        and r9e.steps_trace[0].verified is None
        and r9e.steps_trace[0].verify_kind == "none",
        _dumps(r9e),
    )

    # ---------------- 10. 报告可序列化并读回 ----------------
    raw = r1.model_dump_json()
    back = RunReport.model_validate_json(raw)
    check(
        "10 RunReport model_dump_json / model_validate_json 往返一致",
        back.success is True
        and back.steps_planned == 2
        and len(back.steps_trace) == 2
        and back.steps_trace[0].action_args == {"target": "notepad"}
        and back.steps_trace[0].perceive.get("channel") == "os"
        and "WindowsPath" not in raw and "PosixPath" not in raw,  # 无非 JSON 类型残留
        raw[:400],
    )

    # ---------------- 11. 感知异常只记录、不阻断执行 ----------------
    async def perceive_raises(question, *, step_text=""):
        raise RuntimeError("perceive boom")

    r11 = await run_task(
        "感知崩",
        available_tools=tools,
        plan_fn=make_plan_fn(p9)[0],
        perceive_fn=perceive_raises,
        verify_fn=make_verify([True])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
    )
    check(
        "11 感知抛异常只记 error、不影响执行",
        r11.success is True
        and r11.steps_trace[0].action_ok is True
        and "perceive boom" in str(r11.steps_trace[0].perceive.get("error", "")),
        _dumps(r11),
    )

    # ---------------- 12. 防呆：Plan 为空 → final_reason=计划为空 ----------------
    async def empty_plan(goal, available_tools, *, target=None, max_steps=10):
        return SimpleNamespace(steps=[], source="fallback")

    r12 = await run_task(
        "空计划",
        available_tools=tools,
        plan_fn=empty_plan,
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
    )
    check(
        "12 计划为空 → success=False、final_reason=计划为空",
        r12.success is False and r12.final_reason == "计划为空" and r12.steps_trace == [],
        _dumps(r12),
    )

    # ---------------- 13. step.verify.window 透传给 verify_fn ----------------
    p13 = plan_of(
        step("打开记事本", args={"target": "notepad"}, value="Notepad"),
        PlannedStep(
            text="在编辑区输入 hello agent",
            tool="desktop_input",
            args={"action": "type", "text": "hello agent", "x": 500, "y": 500},
            verify=StepVerify(kind="ui_contains", value="hello agent", window="Notepad"),
        ),
    )
    verify_fn, verify_calls13 = make_verify([True, True])
    r13 = await run_task(
        "记事本输入",
        available_tools=tools,
        plan_fn=make_plan_fn(p13)[0],
        perceive_fn=make_perceive(False)[0],
        verify_fn=verify_fn,
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
    )
    check(
        "13 step.verify.window 透传给 verify_fn(kind, value, window=...)",
        r13.success is True
        and len(verify_calls13) == 2
        and verify_calls13[0][2] == ""
        and verify_calls13[1] == ("ui_contains", "hello agent", "Notepad"),
        _dumps(r13) + f" calls={verify_calls13}",
    )

    # ---------------- 14. args 生成含未知字段 → args_invalid（不静默忽略） ----------------
    p14 = plan_of(
        PlannedStep(text="列出窗口", tool="desktop_window", verify=StepVerify(kind="none"), args={})
    )
    r14 = await run_task(
        "列出窗口",
        available_tools=["desktop_window"],
        plan_fn=make_plan_fn(p14)[0],
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=make_tool(lambda tool, args: ok("ok"))[0],
        arg_gen_fn=lambda system, user: '{"action": "list", "window": "Notepad"}',
        max_retries_per_step=0,
        enable_replan=False,
    )
    t14 = r14.steps_trace[0] if r14.steps_trace else RunStepTrace(index=-1, text="")
    check(
        "14 参数生成含未知字段 → args_invalid 且提示可用字段",
        r14.success is False
        and t14.action_code == "args_invalid"
        and "未知字段" in t14.action_summary
        and "app" in t14.action_summary,
        _dumps(r14),
    )

    # 14b 默认执行器遇到未知字段也拒绝（信封 args_invalid，不静默忽略）
    from app.core.desktop_task_runner import _default_tool_runner  # noqa: E402

    raw14b = await _default_tool_runner("desktop_window", {"action": "list", "window": "Notepad"})
    env14b = json.loads(raw14b)
    check(
        "14b 默认执行器未知字段 → args_invalid",
        env14b.get("ok") is False
        and env14b.get("code") == "args_invalid"
        and "未知字段" in str(env14b.get("summary") or env14b.get("error") or ""),
        raw14b[:300],
    )

    # ---------------- 15. 计划给的 args 不合法 → 重试改用参数生成器 ----------------
    # 模拟工具对这份 args 返回 invalid_args（例如 ref/tree_id 失效），重试应由参数生成器重新生成
    p15 = plan_of(
        PlannedStep(
            text="在记事本编辑区输入 hello agent",
            tool="desktop_input",
            args={"action": "type", "text": "hello agent", "ref": "n6"},  # 缺 tree_id 等关键参数
            verify=StepVerify(kind="none"),
        )
    )
    seen15 = []

    async def tool15(tool, args):
        seen15.append(dict(args))
        if "x" not in args and "tree_id" not in args:
            return fail("ref 定位失败：tree_id 缺失，请重新调用 desktop_ui_tree", code="invalid_args")
        return ok("已输入")

    r15 = await run_task(
        "输入文本",
        available_tools=["desktop_input"],
        plan_fn=make_plan_fn(p15)[0],
        perceive_fn=make_perceive(False)[0],
        verify_fn=make_verify([True])[0],
        tool_runner=tool15,
        arg_gen_fn=lambda system, user: '{"action": "type", "text": "hello agent", "x": 500, "y": 500}',
        max_retries_per_step=1,
        enable_replan=False,
    )
    check(
        "15 计划 args 触发 invalid_args 后重试改由参数生成器生成",
        r15.success is True
        and r15.total_retries == 1
        and len(seen15) == 2
        and "x" not in seen15[0]
        and seen15[1].get("x") == 500
        and r15.steps_trace[0].action_args.get("y") == 500,
        _dumps(r15) + f" seen={seen15}",
    )

    # ---------------- 16. desktop_input：type / key 无位置 → 在当前焦点输入；click 缺位置仍拒绝 ----------------
    from app.tools import desktop_tool  # noqa: E402
    from app.tools.desktop_tool import InputArgs, _tool_desktop_input  # noqa: E402

    calls16: list[tuple] = []

    class _FakeGui:
        FAILSAFE = False
        PAUSE = 0.0
        KEYBOARD_KEYS = ["enter", "tab", "esc", "ctrl", "v", "c"]

        def click(self, *a):
            calls16.append(("click", a))

        def hotkey(self, *a):
            calls16.append(("hotkey", a))

        def press(self, *a):
            calls16.append(("press", a))

        def moveTo(self, *a):
            calls16.append(("moveTo", a))

        def doubleClick(self, *a):
            calls16.append(("dblclick", a))

        def rightClick(self, *a):
            calls16.append(("rightclick", a))

        def scroll(self, *a):
            calls16.append(("scroll", a))

    class _FakeClip:
        def copy(self, s):
            calls16.append(("copy", s))

        def paste(self):
            return ""

    class _FakeCtx16:
        session_id = "t16"

        async def ask(self, *a, **k):
            return {"decision": "approve"}

    async def _noop_audit(*a, **k):
        return None

    _keep = (
        desktop_tool._require_deps,
        desktop_tool._ensure_failsafe,
        desktop_tool.current_ctx,
        desktop_tool.audit,
        desktop_tool.time.sleep,
    )
    desktop_tool._require_deps = lambda: (_FakeGui(), None, _FakeClip())
    desktop_tool._ensure_failsafe = lambda: None
    desktop_tool.current_ctx = lambda: _FakeCtx16()
    desktop_tool.audit = _noop_audit
    desktop_tool.time.sleep = lambda s: None
    try:
        out16 = json.loads(await _tool_desktop_input(InputArgs(action="type", text="hello")))
        out16b = json.loads(await _tool_desktop_input(InputArgs(action="key", key="enter")))
        out16c = json.loads(await _tool_desktop_input(InputArgs(action="click")))
    finally:
        (
            desktop_tool._require_deps,
            desktop_tool._ensure_failsafe,
            desktop_tool.current_ctx,
            desktop_tool.audit,
            desktop_tool.time.sleep,
        ) = _keep
    check(
        "16 type/key 不带位置在当前焦点执行，click 缺位置仍 invalid_args",
        out16.get("ok") is True
        and (out16.get("data") or {}).get("pixel") is None
        and (out16.get("data") or {}).get("target") == "当前焦点"
        and ("copy", "hello") in calls16
        and ("hotkey", ("ctrl", "v")) in calls16
        and not any(c[0] == "click" for c in calls16)
        and out16b.get("ok") is True
        and ("press", ("enter",)) in calls16
        and out16c.get("ok") is False
        and out16c.get("code") == "invalid_args",
        f" type={out16} key={out16b} click={out16c} calls={calls16}",
    )

    # ---------------- 17. 0 尺寸残影窗口不进 _pick_window 候选 ----------------
    class _Rect17:
        def __init__(self, w, h):
            self._w, self._h = w, h

        def width(self):
            return self._w

        def height(self):
            return self._h

    class _Win17:
        def __init__(self, w, h):
            self._r = _Rect17(w, h)

        def is_visible(self):
            return True

        def window_text(self):
            return "无标题 - Notepad"

        def process_id(self):
            return 123

        def rectangle(self):
            return self._r

    check(
        "17 0 尺寸窗口残影被 _visible_window 过滤",
        desktop_tool._visible_window(_Win17(0, 0)) is False
        and desktop_tool._visible_window(_Win17(100, 80)) is True,
        f" zero={desktop_tool._visible_window(_Win17(0, 0))} ok={desktop_tool._visible_window(_Win17(100, 80))}",
    )

    print()
    print("-" * 48)
    print(f"通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
