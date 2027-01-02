"""闭环编排 desktop_task_runner（M6）：把「规划 → 感知 → 执行 → 验证 → 重试 / 重规划」串成一个循环。

定位：无人值守的任务执行库（不接 ReAct / chat.py），供评测脚本与后续集成直接调用；
每次运行产出可序列化的 RunReport（步骤轨迹、重试/重规划/VLM/审批计数、耗时、最终结论）。

约定：
- 所有依赖（plan / revise / perceive / verify / tool_runner / approver / args 生成）都可注入，
  离线单测完全不联网、不碰桌面；不注入时用真实实现（task_planner / perception_router / verifier / 工具注册表）。
- 审批：通过子类化 RunContext 覆盖 ask，默认 AutoApprover 只自动放行 low 与（allow_write 时的）
  desktop_input / desktop_window；其余 high 一律拒绝（reason=runner_policy），不绕过审批闸门。
- 最外层 try/except 兜住所有异常，run_task 永不外抛。
"""

from __future__ import annotations

import inspect
import json
import time
from typing import Any, Callable

from pydantic import BaseModel, Field

from app.core.context import CURRENT_CTX, RunContext
from app.tools.result import fail

# 允许在 allow_write=True 时自动放行的 high 风险 kind（键鼠输入 / 窗口操作）
_WRITE_ALLOWED_KINDS = frozenset({"desktop_input", "desktop_window"})
_MAX_REASON = 300
_OBS_DATA_MAX = 4000  # 上一步结果数据带入下一步观测的最大字符数（要能装下 ui_tree 的整棵树）

ARGS_SYSTEM = (
    "你是桌面智能体的工具参数生成器。根据步骤描述、工具参数 JSON Schema 与上一步观测，"
    "只输出该工具参数的一个 JSON 对象：第一个字符是 {，最后一个是 }；不要解释、不要 markdown 代码围栏。"
    "不确定的字段按 Schema 默认值或最保守的取值给出。字段名必须用 Schema 里的真实字段名，不要编造。"
)

# 单步参数生成的工具级小提示（只补充字段用法，不改 Schema）
_ARGS_HINTS: dict[str, str] = {
    "desktop_input": (
        "提示：click / double_click / right_click / scroll 需要点击位置——优先用上一步 desktop_ui_tree "
        "结果里的元素 ref（同时给同一个 tree_id；编辑区通常是 type=Document/Edit 的元素），"
        "没有树时用 x、y（0–1000 归一化屏幕坐标，屏幕中心是 500,500）。"
        "type 可带 ref+tree_id 或 x、y 先点击输入区再输入，也可不给位置（在当前焦点输入）；"
        "key（如 enter / tab）不需要 ref、x、y。"
    ),
    "desktop_window": "提示：目标窗口字段名是 app（标题或进程关键字，如 notepad / Notepad），不是 window/target。",
    "desktop_ui_tree": "提示：目标窗口字段名是 app（如 notepad / Notepad），不是 window。",
}


class RunStepTrace(BaseModel):
    """一步的执行轨迹（含失败重试与重规划）。"""

    index: int
    text: str
    tool: str = ""
    perceive: dict = Field(default_factory=dict)  # {"channel","degraded","vlm_called","elapsed_ms"}；没跑感知就是 {}
    action_ok: bool = True
    action_code: str = ""
    verify_kind: str = ""
    verified: bool | None = None  # None = 没验证（判据为 none 或关掉验证）
    verify_reason: str = ""
    retries: int = 0
    revised: bool = False
    elapsed_ms: int = 0
    action_summary: str = ""
    action_args: dict = Field(default_factory=dict)


class RunReport(BaseModel):
    """一次闭环运行的完整报告（可 model_dump_json 序列化）。"""

    task_id: str = ""
    goal: str = ""
    success: bool = False  # 全部步骤走完，且最后一步 verified is not False
    steps_planned: int = 0
    steps_executed: int = 0
    steps_trace: list[RunStepTrace] = Field(default_factory=list)
    replans: int = 0
    total_retries: int = 0
    vlm_calls: int = 0
    approvals: int = 0
    elapsed_ms: int = 0
    final_reason: str = ""
    error: str = ""


class AutoApprover:
    """无人值守默认审批策略（不使用 remember、不弹卡）。"""

    async def decide(
        self, *, kind: str, risk: str, allow_write: bool, payload: dict[str, Any]
    ) -> dict[str, Any]:
        if risk == "low":
            return {"decision": "approve", "auto": True}
        if risk == "high" and allow_write and kind in _WRITE_ALLOWED_KINDS:
            return {"decision": "approve", "auto": True, "policy": "allow_write"}
        return {"decision": "reject", "reason": "runner_policy"}


class _RunnerCtx(RunContext):
    """把 ctx.ask 接到审批策略上，并统计每次 ask 的次数。"""

    def __init__(self, *, session_id: str, allow_write: bool, approver: Any) -> None:
        super().__init__(session_id=session_id, allow_approval=True, emit=lambda ev, data: None)
        self.allow_write = allow_write
        self.approver = approver
        self.ask_count = 0

    async def ask(  # type: ignore[override]
        self,
        kind: str,
        title: str,
        summary: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 600.0,
        permission: str = "",
        method: str = "",
        next_step: str = "",
        how: str = "",
        risk: str = "high",
        remember_key: str | None = None,
    ) -> dict:
        self.ask_count += 1
        ap = self.approver
        fn = getattr(ap, "decide", None) or ap
        res = fn(kind=kind, risk=risk, allow_write=self.allow_write, payload=dict(payload or {}))
        if inspect.isawaitable(res):
            res = await res
        if not isinstance(res, dict):
            res = {"decision": "reject", "reason": "runner_policy"}
        return res


# ---------------------------------------------------------------------------
# 内部工具函数
# ---------------------------------------------------------------------------


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _failure_text(trace: RunStepTrace) -> str:
    """把本步失败原因拼成一句（给重试提示 / 重规划观察 / final_reason 用）。"""
    parts: list[str] = []
    if not trace.action_ok:
        code = trace.action_code or "error"
        if trace.action_summary:
            parts.append(f"{code}：{trace.action_summary[:160]}")
        else:
            parts.append(code)
    if trace.verified is False:
        parts.append(f"验证未通过（{trace.verify_kind or 'verify'}）：{trace.verify_reason[:160]}")
    return "；".join(parts) or "执行未通过"


def _parse_envelope(out: Any) -> dict[str, Any]:
    """把工具输出解析为统一信封；非 JSON / 非信封抛 ValueError。"""
    if isinstance(out, dict):
        env = out
    elif isinstance(out, str):
        try:
            env = json.loads(out)
        except ValueError as exc:
            raise ValueError(f"工具输出不是合法 JSON：{str(exc)[:80]}") from exc
    else:
        raise ValueError(f"工具输出类型不支持：{type(out).__name__}")
    if not isinstance(env, dict) or "ok" not in env or not isinstance(env.get("ok"), bool):
        raise ValueError("工具输出不是标准信封（缺少布尔 ok）")
    return env


async def _invoke_tool_runner(fn: Callable, tool: str, args: dict[str, Any]) -> Any:
    """兼容两种注入签名：fn(tool, args) 或 fn({"tool": ..., "args": ...})。"""
    n_pos = 2
    has_var = False
    try:
        sig = inspect.signature(fn)
        params = [
            p
            for p in sig.parameters.values()
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL)
        ]
        has_var = any(p.kind == p.VAR_POSITIONAL for p in sig.parameters.values())
        n_pos = len(params)
    except (TypeError, ValueError):
        pass
    if has_var or n_pos >= 2:
        out = fn(tool, args)
    else:
        out = fn({"tool": tool, "args": args})
    if inspect.isawaitable(out):
        out = await out
    return out


async def _default_tool_runner(tool: str, args: dict[str, Any]) -> str:
    """默认执行器：直接调 ToolSpec.handler（不走 ReAct 图）；任何问题都收成 fail 信封，不抛。"""
    from app.tools.base import get_spec

    spec = get_spec(tool)
    if spec is None:
        try:
            import app.tools  # noqa: F401 —— 确保内置工具已注册
        except Exception:  # noqa: BLE001
            pass
        spec = get_spec(tool)
    if spec is None:
        return fail(f"未知工具：{tool}", code="args_invalid")
    fields = set(spec.args_model.model_fields)
    unknown = sorted(k for k in dict(args or {}) if k not in fields)
    if unknown:
        return fail(
            f"参数包含未知字段 {unknown}；{tool} 可用字段：{sorted(fields)}",
            code="args_invalid",
        )
    try:
        parsed = spec.args_model(**dict(args or {}))
    except Exception as exc:  # noqa: BLE001
        return fail(f"参数校验失败（{tool}）：{type(exc).__name__}: {str(exc)[:160]}", code="args_invalid")
    try:
        out = spec.handler(parsed)
        if inspect.isawaitable(out):
            out = await out
    except Exception as exc:  # noqa: BLE001
        return fail(f"工具执行异常（{tool}）：{type(exc).__name__}: {str(exc)[:160]}", code="tool_error")
    if isinstance(out, str):
        return out
    try:
        return json.dumps(out, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return fail(f"工具返回无法序列化（{tool}）", code="tool_error")


async def _generate_args(
    step_text: str,
    tool: str,
    *,
    target: Any,
    observation: str = "",
    arg_gen_fn: Callable[[str, str], Any] | None = None,
) -> dict[str, Any]:
    """受约束的单步参数生成：只让模型输出该工具参数的 JSON（temperature=0.2）。"""
    from app.tools.base import get_spec

    spec = get_spec(tool)
    if spec is None:
        try:
            import app.tools  # noqa: F401
        except Exception:  # noqa: BLE001
            pass
        spec = get_spec(tool)
    if spec is None:
        raise ValueError(f"未知工具：{tool}")
    schema_text = json.dumps(spec.args_model.model_json_schema(), ensure_ascii=False)
    hint = _ARGS_HINTS.get(tool, "")
    user = (
        f"步骤：{step_text}\n"
        f"工具：{tool}\n"
        f"上一步观测：{observation or '（无）'}\n\n"
        f"工具参数 JSON Schema：\n{schema_text}\n\n"
        + (f"{hint}\n\n" if hint else "")
        + "请只输出该工具参数的一个 JSON 对象。"
    )
    if arg_gen_fn is not None:
        out = arg_gen_fn(ARGS_SYSTEM, user)
        if inspect.isawaitable(out):
            out = await out
        text = "" if out is None else str(out)
    else:
        from app.core.task_planner import _invoke_model

        text = await _invoke_model(None, target, 0.2, ARGS_SYSTEM, user)
    from app.core.task_planner import _extract_json

    obj = _extract_json(text)
    if not isinstance(obj, dict):
        raise ValueError(f"参数输出不是 JSON 对象：{str(obj)[:60]}")
    fields = set(spec.args_model.model_fields)
    unknown = sorted(k for k in obj if k not in fields)
    if unknown:
        raise ValueError(f"包含未知字段 {unknown}；{tool} 可用字段：{sorted(fields)}")
    spec.args_model(**obj)  # 提前做一次参数校验，失败即 args_invalid
    return obj


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------


async def run_task(
    goal: str,
    *,
    available_tools: list[str],
    target=None,  # ChatTarget | None（与 plan_task 同义）
    task_id: str = "",
    max_steps: int = 10,
    max_retries_per_step: int = 2,
    max_replans: int = 2,
    approver=None,  # 可注入自定义审批策略；None 用 AutoApprover
    allow_write: bool = False,  # 是否放行 high 风险的键鼠/窗口类操作
    # 可注入依赖（离线单测用；None 用真实实现）
    plan_fn=None,
    revise_fn=None,
    perceive_fn=None,
    verify_fn=None,
    tool_runner=None,
    arg_gen_fn=None,  # 可选：单步参数生成（system, user）-> 文本；None 用模型
    # 消融开关（默认全 True；只影响本函数）
    enable_verify: bool = True,
    enable_router: bool = True,
    enable_replan: bool = True,
) -> RunReport:
    """执行一条桌面任务闭环，返回 RunReport；任何异常都收进报告，不外抛。"""
    report = RunReport(task_id=str(task_id or ""), goal=str(goal or ""))
    t_start = time.monotonic()
    run_ctx = _RunnerCtx(
        session_id=f"runner:{task_id or 'adhoc'}",
        allow_write=bool(allow_write),
        approver=approver if approver is not None else AutoApprover(),
    )
    token = CURRENT_CTX.set(run_ctx)
    try:
        if plan_fn is None or revise_fn is None:
            from app.core import task_planner

            plan_fn = plan_fn or task_planner.plan_task
            revise_fn = revise_fn or task_planner.revise_plan
        if perceive_fn is None:
            from app.core import perception_router

            perceive_fn = perception_router.perceive
        if verify_fn is None:
            from app.core import verifier

            verify_fn = verifier.verify_condition
        tools_list = [str(t) for t in (available_tools or [])]
        max_retries = max(0, int(max_retries_per_step))
        max_replan_n = max(0, int(max_replans))

        # 1. 规划
        plan = await plan_fn(goal, tools_list, target=target, max_steps=max_steps)
        steps: list[Any] = list(_get(plan, "steps", []) or [])
        report.steps_planned = len(steps)
        if not steps:
            report.final_reason = "计划为空"
            return report

        # 2. 逐步执行
        i = 0
        prev_obs = ""
        while i < len(steps):
            step = steps[i]
            step_text = str(_get(step, "text", "") or "")
            step_tool = str(_get(step, "tool", "") or "")
            v_obj = _get(step, "verify", None)
            v_kind = str(_get(v_obj, "kind", "none") or "none")
            v_value = str(_get(v_obj, "value", "") or "")
            v_window = str(_get(v_obj, "window", "") or "")
            trace = RunStepTrace(index=i, text=step_text, tool=step_tool)
            t_step = time.monotonic()

            # a. 感知（只记录、不阻断）
            if enable_router:
                try:
                    dec = await perceive_fn(step_text, step_text=step_text)
                    trace.perceive = {
                        "channel": str(_get(dec, "channel", "") or ""),
                        "degraded": bool(_get(dec, "degraded", False)),
                        "vlm_called": bool(_get(dec, "vlm_called", False)),
                        "elapsed_ms": int(_get(dec, "elapsed_ms", 0) or 0),
                    }
                    if trace.perceive["vlm_called"]:
                        report.vlm_calls += 1
                except Exception as exc:  # noqa: BLE001 —— 感知异常只记录
                    trace.perceive = {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}

            # b. 内层重试
            attempt = 0
            passed = False
            failure_reason = ""
            obs = prev_obs
            regen_args = False  # 计划里给的参数不合法时，重试改由参数生成器重新生成
            while attempt <= max_retries:
                trace.action_ok = False
                trace.action_code = ""
                trace.verify_kind = ""
                trace.verified = None
                trace.verify_reason = ""
                trace.action_summary = ""
                trace.action_args = {}
                failure_reason = ""
                action_attempted = False
                last_data_text = ""

                if not step_tool:
                    trace.action_code = "no_tool"
                    failure_reason = "no_tool：步骤未指定工具"
                else:
                    plan_args = dict(_get(step, "args", None) or {})
                    args = {} if regen_args else plan_args
                    gen_err = ""
                    if not args:
                        try:
                            args = await _generate_args(
                                step_text,
                                step_tool,
                                target=target,
                                observation=obs,
                                arg_gen_fn=arg_gen_fn,
                            )
                        except Exception as exc:  # noqa: BLE001
                            gen_err = f"args_invalid：{type(exc).__name__}: {str(exc)[:120]}"
                    if gen_err:
                        trace.action_ok = False
                        trace.action_code = "args_invalid"
                        trace.action_summary = gen_err[:200]
                        failure_reason = gen_err
                    else:
                        trace.action_args = args
                        action_attempted = True
                        # 注入的 tool_runner 自身抛异常 → 冒泡到最外层（error 非空、不外抛）
                        raw_out = await _invoke_tool_runner(
                            tool_runner or _default_tool_runner, step_tool, args
                        )
                        try:
                            env = _parse_envelope(raw_out)
                        except Exception as exc:  # noqa: BLE001 —— 输出不是合法信封
                            trace.action_ok = False
                            trace.action_code = "args_invalid"
                            trace.action_summary = f"args_invalid：{type(exc).__name__}: {str(exc)[:120]}"
                            failure_reason = trace.action_summary
                        else:
                            trace.action_ok = bool(env.get("ok"))
                            trace.action_summary = str(env.get("summary") or env.get("error") or "")[:200]
                            trace.action_code = "" if trace.action_ok else str(env.get("code") or "error")[:60]
                            if trace.action_ok:
                                # 把上一步的结果数据（截断）作为下一步参数生成的观测，例如 ui 树的元素与 tree_id
                                try:
                                    last_data_text = json.dumps(
                                        env.get("data"), ensure_ascii=False, default=str
                                    )[:_OBS_DATA_MAX]
                                except Exception:  # noqa: BLE001
                                    last_data_text = ""

                # 验证（enable_verify 且判据非 none 即调 verify_fn，与动作是否成功无关）
                if enable_verify:
                    trace.verify_kind = v_kind
                    if v_kind != "none":
                        try:
                            if v_window:
                                vres = await verify_fn(v_kind, v_value, window=v_window)
                            else:
                                vres = await verify_fn(v_kind, v_value)
                            trace.verified = bool(_get(vres, "verified", False))
                            trace.verify_reason = str(_get(vres, "reason", "") or "")[:200]
                        except Exception as exc:  # noqa: BLE001
                            trace.verified = False
                            trace.verify_reason = f"verify_error: {type(exc).__name__}: {str(exc)[:100]}"

                # 判定
                if trace.action_ok and trace.verified is not False:
                    passed = True
                    break
                if trace.action_code in ("args_invalid", "invalid_args"):
                    regen_args = True
                if not failure_reason:
                    failure_reason = _failure_text(trace)
                obs = failure_reason
                if attempt < max_retries:
                    trace.retries += 1
                    report.total_retries += 1
                    attempt += 1
                    if prev_obs:
                        # 重试的参数生成既要看失败原因，也要能继续参考上一步观测（如 ui_tree 的 ref）
                        obs = f"{failure_reason}\n背景（上一步观测）：{prev_obs}"
                    continue
                break

            if passed:
                trace.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                report.steps_trace.append(trace)
                report.steps_executed += 1
                prev_obs = f"上一步（{step_tool}）成功" + (
                    f"：{trace.action_summary[:160]}" if trace.action_summary else ""
                )
                if last_data_text:
                    prev_obs += f"；上一步结果数据：{last_data_text}"
                i += 1
                continue

            # c. 重试耗尽 → 重规划或终止
            if enable_replan and report.replans < max_replan_n:
                trace.revised = True
                new_steps: list[Any] = []
                try:
                    new_plan = await revise_fn(
                        goal,
                        steps,
                        i + 1,
                        failure_reason,
                        tools_list,
                        target=target,
                        max_steps=max_steps,
                    )
                    new_steps = list(_get(new_plan, "steps", []) or [])
                except Exception:  # noqa: BLE001 —— revise 抛异常按「重规划未生效」终止
                    new_steps = []
                trace.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                report.steps_trace.append(trace)
                report.steps_executed += 1
                if not new_steps or len(new_steps) <= i:
                    report.success = False
                    report.final_reason = f"第 {i+1} 步失败：{failure_reason}"[:_MAX_REASON]
                    return report
                steps = new_steps
                report.replans += 1
                prev_obs = f"重规划（第 {i+1} 步原做法失败）：{failure_reason[:160]}"
                # 同一索引 i 继续，不复位 i 之前的步骤
                continue

            trace.elapsed_ms = int((time.monotonic() - t_step) * 1000)
            report.steps_trace.append(trace)
            report.steps_executed += 1
            report.success = False
            report.final_reason = f"第 {i+1} 步失败：{failure_reason}"[:_MAX_REASON]
            return report

        report.success = True
        report.final_reason = "全部步骤完成"
        return report
    except Exception as exc:  # noqa: BLE001 —— 最外层兜底，永不外抛
        report.success = False
        report.error = f"{type(exc).__name__}: {str(exc)[:200]}"
        if not report.final_reason:
            report.final_reason = f"运行异常：{report.error}"[:_MAX_REASON]
        return report
    finally:
        report.approvals = int(getattr(run_ctx, "ask_count", 0))
        report.elapsed_ms = int((time.monotonic() - t_start) * 1000)
        CURRENT_CTX.reset(token)
