"""计划-执行-反思：plan_task（需用户确认/可编辑）与 update_plan（逐步汇报与换方案）。

步骤支持两种写法：
- 字符串："读取 sales.xlsx"
- 对象：{"text": "读取 sales.xlsx", "tool": "fs_read"} —— 明确这一步计划使用的工具
  （tool 必须是已注册工具；执行时模型会按步骤指定的工具调用，不可用或失败则走 revise 流程）。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.core import session_state
from app.core.context import current_ctx
from app.core.workspace import audit
from app.tools.base import ToolSpec, get_spec, register
from app.tools.result import fail, ok


class PlanStep(BaseModel):
    text: str = Field(min_length=1, max_length=500, description="这一步具体做什么")
    tool: str = Field(
        default="",
        max_length=40,
        description="这一步计划使用的工具名（必须是当前已开启的工具，可选），例如 fs_read / create_artifact / shell_exec",
    )


StepInput = str | PlanStep


def _step_list(items) -> list[dict]:
    """把步骤入参（字符串 / PlanStep / dict）统一成 [{'text','tool'}]；忽略空步骤。"""
    out: list[dict] = []
    for s in items or []:
        if isinstance(s, PlanStep):
            text, tool = s.text.strip(), s.tool.strip()
        elif isinstance(s, dict):
            text, tool = str(s.get("text") or "").strip(), str(s.get("tool") or "").strip()
        else:
            text, tool = str(s or "").strip(), ""
        if text:
            out.append({"text": text, "tool": tool[:40]})
    return out


def _bad_tool(items: list[dict]) -> str | None:
    """校验步骤里指定的工具是否存在；返回第一个不存在或形状不合法的工具名。"""
    for item in items:
        tool = item.get("tool") or ""
        if tool and get_spec(tool) is None:
            return tool
    return None


def _describe_step(i: int, item: dict) -> str:
    hint = f"（工具：{item['tool']}）" if item.get("tool") else ""
    return f"{i}. {item['text']}{hint}"


class PlanTaskArgs(BaseModel):
    goal: str = Field(min_length=1, max_length=500, description="这次任务要达成的目标，一句话说清")
    steps: list[StepInput] = Field(
        min_length=1,
        max_length=15,
        description=(
            "按顺序排列的步骤（3-8 步为宜），每一步是具体可执行的动作。"
            '可以写纯字符串，也可以写成 {"text": "步骤说明", "tool": "工具名"} 来指定这一步计划使用的工具'
        ),
    )


async def plan_task_run(args: PlanTaskArgs) -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    goal = args.goal.strip()
    items = _step_list(args.steps)
    if not items:
        return fail("计划至少需要 1 个步骤", code="invalid_step")
    bad = _bad_tool(items)
    if bad:
        return fail(
            f"计划步骤里指定的工具「{bad}」不存在；请改用当前可用工具，或把 tool 留空",
            code="invalid_tool",
            data={"tool": bad},
        )
    if ctx is None:
        return fail("当前没有交互会话，无法请求用户确认计划", code="approval_required")
    from app.core import governance

    steps_text = [it["text"] for it in items]
    await governance.refresh_factor()
    fac = governance.current_factor()
    base_lo = sum(governance.estimate_step_seconds(s)[0] for s in steps_text)
    base_hi = sum(governance.estimate_step_seconds(s)[1] for s in steps_text)
    est_lo = max(5, int(round(base_lo * fac / 5.0) * 5))
    est_hi = max(est_lo + 5, int(round(base_hi * fac / 5.0) * 5))
    est_text = governance.fmt_seconds_range(est_lo, est_hi)
    est_steps = [
        {
            "lo": max(5, int(round(governance.estimate_step_seconds(s)[0] * fac / 5.0) * 5)),
            "hi": max(10, int(round(governance.estimate_step_seconds(s)[1] * fac / 5.0) * 5)),
            "text": s,
        }
        for s in steps_text
    ]
    decision = await ctx.ask(
        kind="plan",
        title="确认执行计划",
        summary=f"{goal}（共 {len(items)} 步，预计 {est_text}，估算）",
        payload={
            "goal": goal,
            # steps 保持字符串列表（兼容旧前端 / 旧数据），step_tools 是与之一一对应的工具名（空串表示未指定）
            "steps": steps_text,
            "step_tools": [it["tool"] for it in items],
            "est_steps": est_steps,
            "est_total": {"lo": est_lo, "hi": est_hi, "text": est_text, "estimated": True, "factor": round(fac, 2)},
            "allow_edit": True,
            "note": "可以修改、增删步骤（并可给每步指定工具）后确认；确认后我会逐步执行，每步汇报结果；拒绝则不会开始。耗时是按步骤内容估算的区间，不是精确值。",
        },
        permission="计划确认",
        method=f"plan_task(goal={goal!r}, steps={len(items)} 步)",
        next_step="确认后按步骤逐步执行计划，每完成一步汇报结果（失败会换方案并继续）",
        how="\n".join(_describe_step(i, it) for i, it in enumerate(items, 1)),
        risk="high",
    )
    if decision.get("decision") != "approve":
        reason = decision.get("reason") or "用户没有确认这份计划"
        await audit(session_id, "plan_task", "plan", goal[:80], ok=False, summary=f"计划未确认：{reason}")
        return fail(f"计划未获确认，不会开始执行：{reason}", code="plan_rejected", data={"goal": goal, "steps": steps_text})

    edited = decision.get("edited") or {}
    if isinstance(edited, dict):
        raw_steps = edited.get("steps")
        if isinstance(raw_steps, list):
            # 前端编辑后提交：steps 可以是字符串数组，也可以是 {text, tool} 数组
            cleaned = _step_list(raw_steps)
            if cleaned:
                bad = _bad_tool(cleaned)
                if bad:
                    return fail(
                        f"编辑后的计划里指定的工具「{bad}」不存在，请换一个可用工具或留空后重新提交计划",
                        code="invalid_tool",
                        data={"tool": bad},
                    )
                items = cleaned[:20]
        new_goal = str(edited.get("goal") or "").strip()
        if new_goal:
            goal = new_goal[:500]

    steps_text = [it["text"] for it in items]
    plan = await session_state.create_plan(session_id, goal, [{"text": it["text"], "tool": it["tool"]} for it in items])
    await session_state.set_goal(session_id, goal)
    await session_state.record_step(session_id, "plan_task", f"计划已确认：{goal}（{len(items)} 步）")
    await audit(
        session_id, "plan_task", "plan", goal[:80],
        summary=f"计划已确认，共 {len(items)} 步",
        detail={"plan_id": plan["id"], "step_tools": [it["tool"] for it in items]},
    )
    est = plan.get("estimate", {})
    est_line = (
        f"\n耗时估算：整份计划预计 {est.get('text', '')}（估算，按步估算后已用历史实际耗时校准，系数 {est.get('factor', 1.0)}）；"
        "每步实际耗时会自动记录，用于校准以后的估算。"
        if est
        else ""
    )
    return ok(
        f"计划已确认（{len(items)} 步）。请按步骤顺序执行：每步开始前 update_plan(step_index, status=\"doing\")，"
        "完成后 update_plan(step_index, status=\"done\", note=结果摘要与产出路径)；步骤里指定了工具的，优先用那个工具执行；"
        "失败时标记 failed 并用 revise 给出调整后的后续步骤。" + est_line,
        {"plan": plan},
    )


class UpdatePlanArgs(BaseModel):
    plan_id: str = Field(default="", description="计划 id（plan_task 返回的 id）；留空则使用当前会话的活动计划")
    step_index: int = Field(ge=1, le=30, description="第几步（从 1 开始）")
    status: Literal["doing", "done", "failed", "skipped"] = Field(description="该步骤的最新状态")
    note: str = Field(default="", max_length=400, description="这一步的结果摘要 / 失败原因 / 产出文件路径")
    revise: list[StepInput] | None = Field(
        default=None,
        description=(
            "失败或需要换方案时，用新的剩余步骤替换「当前步骤之后」的所有步骤（当前步骤保留）；"
            '不要重复已完成的步骤。每项可写字符串，或 {"text": "...", "tool": "工具名"} 指定该步使用的工具'
        ),
    )


async def update_plan_run(args: UpdatePlanArgs) -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    plan_id = args.plan_id.strip()
    if not plan_id:
        active = await session_state.get_active_plan(session_id) if session_id else None
        if active is None:
            return fail("当前会话没有活动计划，请先调用 plan_task", code="no_plan")
        plan_id = active["id"]
    revise_items = _step_list(args.revise or [])
    if args.revise is not None and not revise_items:
        return fail("revise 是空列表：不需要调整后续步骤时请省略 revise", code="invalid_step")
    bad = _bad_tool(revise_items)
    if bad:
        return fail(
            f"revise 里指定的工具「{bad}」不存在；请改用当前可用工具，或把 tool 留空",
            code="invalid_tool",
            data={"tool": bad},
        )
    try:
        plan = await session_state.update_plan(
            plan_id,
            step_index=args.step_index,
            status=args.status,
            note=args.note.strip(),
            revise=[{"text": it["text"], "tool": it["tool"]} for it in revise_items] if revise_items else None,
        )
    except ValueError as exc:
        return fail(str(exc), code="invalid_step")

    steps = plan["steps"]
    step = steps[args.step_index - 1]
    label = {"doing": "开始执行", "done": "已完成", "failed": "失败", "skipped": "跳过"}[args.status]
    msg = f"第 {args.step_index} 步「{step['text']}」{label}"
    if step.get("tool"):
        msg += f"（本步指定工具：{step['tool']}）"
    if revise_items:
        msg += f"，后续步骤已调整为 {len(steps) - args.step_index} 步"
    if plan["status"] == "done":
        msg += "；计划全部完成"
    elif plan["status"] == "failed":
        msg += "；计划已标记失败"
    if args.status == "done" and args.note:
        await session_state.record_step(session_id, "plan", f"第 {args.step_index} 步完成：{step['text']}（{args.note[:120]}）")
    if revise_items:
        await audit(
            session_id, "update_plan", "revise", plan_id,
            summary=f"第 {args.step_index} 步失败，调整后续步骤",
            detail={"revise": revise_items},
        )
    return ok(msg, {"plan": plan})


register(
    ToolSpec(
        name="plan_task",
        display_name="制定计划",
        description=(
            "复杂任务（预计 3 步以上、涉及多个工具、要读/写多个文件或生成交付物）开始时，先调用它提交一份分步计划。"
            "系统会把计划卡片展示给用户，用户可编辑步骤并确认；确认后才开始执行。简单问答不要调用。"
            "步骤可以写纯字符串，也可以写成 {text, tool} 指定这一步计划使用的工具（tool 必须是当前已开启的工具）。"
        ),
        category="agent",
        args_model=PlanTaskArgs,
        handler=plan_task_run,
    )
)

register(
    ToolSpec(
        name="update_plan",
        display_name="更新计划",
        description=(
            "逐步执行计划时调用：开始一步前标 doing，完成后标 done 并在 note 里写结果和产出文件路径；"
            "某一步失败时不要直接放弃——标 failed、写清原因，并用 revise 给出调整后的后续步骤（换方案，"
            "同样可用 {text, tool} 指定工具），然后继续执行。全部步骤结束后系统会自动把计划标为完成。"
        ),
        category="agent",
        args_model=UpdatePlanArgs,
        handler=update_plan_run,
    )
)
