from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph

from app.agent.prompts import build_system_prompt, detect_vendor
from app.core import governance, risk_guard
from app.core.context import current_ctx
from app.llm.gateway import ChatTarget, build_chat_model
from app.tools.base import get_spec
from app.tools.langchain_bridge import build_lc_tools
from app.tools.result import fail, ok, parse_result, summarize_output

# 单轮工具调用保护：接近上限前提醒模型收尾，超过硬上限则拦截工具调用、强制用已有结果回答
SOFT_TOOL_TURNS = 14
HARD_TOOL_TURNS = 22
# 连续重复调用同一种代码执行的保护：改已有 Word 用 docx_edit，不允许用 python_exec 反复探测
PY_STREAK_SOFT = 3
PY_STREAK_HARD = 5
# 这些工具执行中必定自带审批卡片：风险守卫只合并提示，不重复弹第二张卡
OWN_APPROVAL_TOOLS = {
    "fs_write", "fs_delete", "fs_move", "create_artifact", "shell_exec",
    "desktop_input", "desktop_window", "plan_task", "browser_open", "http_request",
}


def system_prompt(
    tool_names: list[str],
    *,
    model: str = "",
    base_url: str = "",
    workspace_root: str = "",
    has_kb: bool = False,
    kb_injected: bool = False,
    selection_block: str = "",
) -> str:
    """系统提示词入口：把当前模型、供应方信息与运行环境交给 prompts 模块拼装。"""
    return build_system_prompt(
        tool_names,
        model=model,
        vendor=detect_vendor(base_url, model),
        workspace_root=workspace_root,
        has_kb=has_kb,
        kb_injected=kb_injected,
        selection_block=selection_block,
    )


def _to_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return str(value)


async def _cap_output(ctx, name: str, text: str) -> str:
    """省 token：过长输出自动截断成摘要，并把原文存档以便按需展开。"""
    try:
        cfg = await governance.get_gov_config()
    except Exception:  # noqa: BLE001
        cfg = {}
    cap = 6000 if cfg.get("saver_mode") else 12000
    if len(text) <= cap:
        return text
    env = parse_result(text)
    summary = summarize_output(text, limit=220)
    archive_id = ""
    if ctx is not None:
        try:
            art = await governance.archive_tool_output(
                ctx.session_id, tool=name, label=f"{name} 的完整输出（已截断，可展开）", content=text
            )
            archive_id = (art or {}).get("id", "")
        except Exception:  # noqa: BLE001
            archive_id = ""
    data: dict[str, Any] = {"truncated": True, "archive_id": archive_id, "chars": len(text)}
    if isinstance(env, dict) and isinstance(env.get("data"), dict) and env["data"].get("preview"):
        data["preview"] = env["data"]["preview"]
    if env is not None and env.get("ok") is False:
        return fail(
            summary + "（输出较长已自动截断，原文已存档）",
            code=str(env.get("code") or "error"),
            data=data,
            truncated=True,
        )
    return ok(summary + "（输出较长已自动截断，原文已存档）", data, truncated=True)


async def _wait_with_slow_prompt(ctx, call_id: str, name: str, task: asyncio.Task):
    """等待某个工具调用完成；超过「单步超时」时暂停并询问：继续等待 / 跳过 / 中止。"""
    cfg = await governance.get_gov_config()
    step_timeout = float(cfg.get("step_timeout") or 60)
    loop = asyncio.get_running_loop()
    started = loop.time()
    cancel_task = asyncio.create_task(ctx.cancel.wait())
    waiter: asyncio.Future | None = None
    try:
        while True:
            if task.done():
                return task.result()
            if ctx.cancel.is_set():
                raise asyncio.CancelledError()
            done, _ = await asyncio.wait(
                {task, cancel_task}, timeout=max(0.1, step_timeout), return_when=asyncio.FIRST_COMPLETED
            )
            if task in done:
                return task.result()
            if cancel_task in done:
                raise asyncio.CancelledError()

            # 超时：发出慢步骤事件，等待用户选择
            waiter = ctx.create_slow_waiter(call_id)
            ctx.emit(
                "step_slow",
                {
                    "id": call_id,
                    "name": name,
                    "elapsed_ms": int((loop.time() - started) * 1000),
                    "timeout": int(step_timeout),
                    "summary": f"这一步比预期慢（已超过 {int(step_timeout)}s）：{name}。是否继续等待、跳过这一步或中止任务？",
                },
            )
            while True:
                done2, _ = await asyncio.wait(
                    {task, waiter, cancel_task}, return_when=asyncio.FIRST_COMPLETED
                )
                if task in done2:
                    return task.result()
                if cancel_task in done2:
                    raise asyncio.CancelledError()
                if waiter in done2:
                    action = waiter.result()
                    break
            ctx.slow_waiters.pop(call_id, None)
            waiter = None
            if action == "skip":
                task.cancel()
                try:
                    await task
                except BaseException:  # noqa: BLE001
                    pass
                return fail(
                    f"用户选择跳过这一步（{name} 比预期慢，已停止等待）。请基于已有信息继续，或换一种做法完成目标。",
                    code="step_skipped",
                    data={"tool": name, "skipped": True, "timeout_s": int(step_timeout)},
                )
            if action == "abort":
                task.cancel()
                ctx.stop()
                try:
                    await task
                except BaseException:  # noqa: BLE001
                    pass
                return fail("用户选择中止任务，这一步已停止。", code="aborted", data={"tool": name, "aborted": True})
            # action == continue：再等一个周期，之后还会再次询问
            ctx.emit("step_slow_resolved", {"id": call_id, "action": "continue"})
    finally:
        cancel_task.cancel()
        if waiter is not None and not waiter.done():
            waiter.cancel()
        ctx.slow_waiters.pop(call_id, None)


def _mask_tool_output(name: str, text: str) -> str:
    """联网工具输出回传模型前脱敏个人信息；本地文件读取不处理，避免影响改简历。"""
    if name not in risk_guard.OUTBOUND_OUTPUT_TOOLS or not text:
        return text
    env = parse_result(text)
    if isinstance(env, dict) and "ok" in env:
        findings: list[dict] = []
        data = env.get("data")
        if isinstance(data, dict):
            for k in ("content", "text", "html", "body", "preview"):
                v = data.get(k)
                if isinstance(v, str) and v:
                    masked, hits = risk_guard.scan_pii(v)
                    if hits:
                        data[k] = masked
                        findings.extend(hits)
        s = env.get("summary")
        if isinstance(s, str) and s:
            masked, hits = risk_guard.scan_pii(s)
            if hits:
                env["summary"] = masked
                findings.extend(hits)
        if findings:
            env["data"] = data
            if isinstance(data, dict):
                data["pii_masked"] = True
                data["pii_findings"] = findings
            return json.dumps(env, ensure_ascii=False)
        return text
    masked, findings = risk_guard.scan_pii(text)
    if findings:
        return masked + "\n（回传内容中的个人信息已自动脱敏）"
    return text


async def _run_tool(ctx, call_id: str, name: str, args: dict, tool) -> str:
    task = asyncio.create_task(tool.ainvoke(args))
    try:
        if ctx is None:
            raw = await task
        else:
            raw = await _wait_with_slow_prompt(ctx, call_id, name, task)
    except asyncio.CancelledError:
        if not task.done():
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001
                pass
        raise
    except Exception as exc:  # noqa: BLE001
        return fail(f"工具执行失败：{type(exc).__name__}: {str(exc)[:300]}", code="tool_error")
    return await _cap_output(ctx, name, _mask_tool_output(name, _to_text(raw)))


# 单轮 ReAct 循环里的工具结果字符预算：放不进预算的旧结果只发摘要，避免一轮工具调用就撑爆上下文
TURN_TOOL_CHARS = 12_000
TURN_TOOL_CHARS_SAVER = 6_000
PRUNE_SUMMARY_CHARS = 220


def _prune_turn_messages(messages: list[BaseMessage], cap_chars: int) -> list[BaseMessage]:
    """构造「模型视角」的本轮消息：只处理最后一条 HumanMessage 之后的 ToolMessage。

    从新到旧累加字符数：放得进预算的保留原文，放不进的旧结果替换为摘要信封（data.pruned=true）；
    最新一条即使超预算也保留原文（单条输出已由 _cap_output 截断）。不修改 state 本身，
    因此落库与界面仍能看到完整工具输出。
    """
    start = 0
    for i in range(len(messages) - 1, -1, -1):
        if isinstance(messages[i], HumanMessage):
            start = i + 1
            break
    idxs = [i for i in range(start, len(messages)) if isinstance(messages[i], ToolMessage)]
    if not idxs:
        return messages
    used = 0
    replace: dict[int, str] = {}
    for i in reversed(idxs):
        content = _to_text(messages[i].content)
        if used == 0 or used + len(content) <= cap_chars:
            used += len(content)
            continue
        name = getattr(messages[i], "name", "") or "工具"
        summary = summarize_output(content, limit=PRUNE_SUMMARY_CHARS)
        replace[i] = ok(
            f"较早的工具结果已省略以节省上下文：{name}（原 {len(content)} 字符）。摘要：{summary}",
            {"pruned": True, "tool": name, "chars": len(content)},
        )
    if not replace:
        return messages
    out: list[BaseMessage] = []
    for i, m in enumerate(messages):
        if i in replace:
            out.append(
                ToolMessage(
                    content=replace[i],
                    name=getattr(m, "name", "") or "",
                    tool_call_id=getattr(m, "tool_call_id", "") or "",
                )
            )
        else:
            out.append(m)
    return out


def _trailing_same_tool(messages: list[BaseMessage], tool_name: str) -> int:
    """统计末尾连续调用同一个工具多少次（用于识别反复探测/试错循环）。"""
    names = [getattr(m, "name", "") for m in messages if isinstance(m, ToolMessage)]
    n = 0
    for name in reversed(names):
        if name == tool_name:
            n += 1
        else:
            break
    return n


def _route_after_agent(state: MessagesState) -> str:
    """agent 节点后的路由：有工具调用就进 tools 节点，否则结束。

    自实现路由（内联原 langgraph.prebuilt.tools_condition 的逻辑），
    摆脱对 prebuilt 弃用接口的依赖，行为与之前完全一致。
    """
    last = state["messages"][-1] if state["messages"] else None
    return "tools" if getattr(last, "tool_calls", None) else END


def build_agent_graph(target: ChatTarget, tool_names: list[str]):
    """agent ↔ tools 的 ReAct 图：模型决定调用工具 → 执行工具 → 回模型继续。

    工具执行节点自己实现，以便加入：慢步骤超时询问（继续/跳过/中止）、
    同轮重复调用去重、过长输出自动截断+存档、单轮工具结果总量裁剪（模型视角）。
    """
    model = build_chat_model(target)
    lc_tools = build_lc_tools(tool_names)
    tools_by_name = {t.name: t for t in lc_tools}
    llm = model.bind_tools(lc_tools) if lc_tools else model
    cfg_cache: dict[str, Any] = {}

    async def _gov_cfg() -> dict[str, Any]:
        if "cfg" not in cfg_cache:
            try:
                cfg_cache["cfg"] = await governance.get_gov_config()
            except Exception:  # noqa: BLE001
                cfg_cache["cfg"] = {}
        return cfg_cache["cfg"]

    async def call_model(state: MessagesState):
        cfg = await _gov_cfg()
        cap = TURN_TOOL_CHARS_SAVER if cfg.get("saver_mode") else TURN_TOOL_CHARS
        msgs = _prune_turn_messages(state["messages"], cap)
        tool_turns = sum(1 for m in msgs if isinstance(m, ToolMessage))
        py_streak = _trailing_same_tool(msgs, "python_exec")
        if py_streak >= PY_STREAK_SOFT:
            msgs = [
                SystemMessage(
                    content=(
                        f"【避免重复试错】你已经连续 {py_streak} 次调用 python_exec。"
                        "请立即停止用代码反复探测文档结构：改已有 Word 用 docx_edit 一次完成所有修改，"
                        "生成新文档用 create_artifact；否则请直接基于已有结果回答用户，不要继续写代码试探。"
                    )
                ),
                *msgs,
            ]
        if tool_turns >= SOFT_TOOL_TURNS:
            reminder = (
                f"【本轮步数提醒】你已经连续执行了 {tool_turns} 轮工具调用。"
                "请停止继续调用工具，直接基于已经拿到的结果给用户一个清晰、完整的回答；"
                "若还有未完成的部分，如实说明下一步建议，不要把任务无限拆下去。"
            )
            msgs = [SystemMessage(content=reminder), *msgs]
        response = await llm.ainvoke(msgs)
        return {"messages": [response]}

    async def call_tools(state: MessagesState):
        ctx = current_ctx()
        last = state["messages"][-1]
        tool_turns = sum(1 for m in state["messages"] if isinstance(m, ToolMessage))
        py_streak = _trailing_same_tool(state["messages"], "python_exec")
        if py_streak >= PY_STREAK_HARD:
            return {"messages": [
                ToolMessage(
                    content=ok(
                        "已连续多次执行 Python 代码，为避免无效试错本次不再执行；"
                        "请改用 docx_edit 一次性编辑已有 Word、create_artifact 生成新文档，或直接基于已有结果回答用户。",
                        {"loop_guard": True},
                    ),
                    name=tc.get("name", ""),
                    tool_call_id=tc.get("id") or f"call_{i + 1}",
                )
                for i, tc in enumerate(getattr(last, "tool_calls", None) or [])
            ]}
        if tool_turns >= HARD_TOOL_TURNS:
            return {"messages": [
                ToolMessage(
                    content=ok("本轮工具调用已达上限，不再继续执行；请基于已经获得的结果直接回答用户。", {"tool_turn_limit": True}),
                    name=tc.get("name", ""),
                    tool_call_id=tc.get("id") or f"call_{i + 1}",
                )
                for i, tc in enumerate(getattr(last, "tool_calls", None) or [])
            ]}
        out: list[BaseMessage] = []
        for tc in getattr(last, "tool_calls", None) or []:
            name = tc.get("name", "")
            args = tc.get("args") or {}
            cid = tc.get("id") or f"call_{len(out) + 1}"
            tool = tools_by_name.get(name)
            if tool is None:
                out.append(
                    ToolMessage(
                        content=fail(f"工具 {name} 当前未开启或不存在", code="unknown_tool"),
                        name=name,
                        tool_call_id=cid,
                        status="error",
                    )
                )
                continue
            try:
                key = name + "|" + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
            except Exception:  # noqa: BLE001
                key = ""
            if ctx is not None and key and key in ctx.tool_cache:
                summary = summarize_output(ctx.tool_cache[key], limit=140)
                out.append(
                    ToolMessage(
                        content=ok(
                            f"重复调用已省略：本轮已经用相同参数调用过 {name}，没有重复执行；结果与上一次相同（{summary}）。",
                            {"dedup": True, "tool": name, "same_as_previous": True},
                        ),
                        name=name,
                        tool_call_id=cid,
                    )
                )
                continue
            # 风险守卫：越界/内网/危险命令系统级硬拒绝；其余命中统一弹确认卡片
            assessment = await risk_guard.assess(name, args)
            if assessment.hard_block:
                if ctx is not None:
                    ctx.emit("risk_alert", {**assessment.public(), "blocked": True})
                out.append(
                    ToolMessage(
                        content=fail(assessment.block_reason, code="risk_blocked", data=assessment.public()),
                        name=name,
                        tool_call_id=cid,
                    )
                )
                continue
            if assessment.needs_confirm:
                hint = assessment.public()
                merge_into_own = False
                if ctx is not None:
                    spec = get_spec(name)
                    if name in OWN_APPROVAL_TOOLS - {"http_request", "browser_open"}:
                        merge_into_own = True
                    elif name in ("http_request", "browser_open"):
                        host = (urlparse(str(args.get("url") or "")).hostname or "").lower()
                        try:
                            # 新域名会弹工具自身的域名审批卡，风险提示合并进去；已批准域名则由守卫弹卡
                            merge_into_own = bool(host) and not await governance.host_approved(ctx.session_id, host)
                        except Exception:  # noqa: BLE001
                            merge_into_own = False
                    elif spec is not None and spec.confirm:
                        merge_into_own = True
                if merge_into_own:
                    # 工具自身已有审批卡片：合并风险提示，不重复弹卡
                    ctx.risk_hint = hint
                    ctx.emit("risk_alert", {**hint, "blocked": False, "merged": True})
                elif ctx is not None and ctx.allow_approval:
                    dec = await ctx.ask(
                        kind="risk",
                        title=assessment.title,
                        summary=assessment.summary,
                        payload=hint,
                        permission="风险确认",
                        method=f"{name}(...)",
                        next_step="按确认结果执行该操作",
                        how="",
                        risk="high",
                    )
                    approved = dec.get("decision") == "approve"
                    ctx.emit("risk_alert", {**hint, "blocked": not approved})
                    if not approved:
                        out.append(
                            ToolMessage(
                                content=fail("已拒绝：存在风险预警，未执行该操作", code="risk_declined", data=hint),
                                name=name,
                                tool_call_id=cid,
                            )
                        )
                        continue
                else:
                    if ctx is not None:
                        ctx.emit("risk_alert", {**hint, "blocked": True})
                    out.append(
                        ToolMessage(
                            content=fail(
                                f"存在风险预警且当前无法请求确认，未执行：{assessment.summary}",
                                code="risk_declined",
                                data=hint,
                            ),
                            name=name,
                            tool_call_id=cid,
                        )
                    )
                    continue
            try:
                content = await _run_tool(ctx, cid, name, args, tool)
            finally:
                if ctx is not None:
                    ctx.risk_hint = None
            if ctx is not None and key:
                ctx.tool_cache[key] = content
            out.append(ToolMessage(content=content, name=name, tool_call_id=cid))
        return {"messages": out}

    graph = StateGraph(MessagesState)
    graph.add_node("agent", call_model)
    graph.add_node("tools", call_tools)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", _route_after_agent)
    graph.add_edge("tools", "agent")
    return graph.compile()


@dataclass
class AgentRun:
    """一次流式运行的产物，用于落库。"""

    text_parts: list[str] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    usage: dict | None = None
    stopped: bool = False
    sources: list[dict] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(self.text_parts)


__all__ = ["AgentRun", "AIMessage", "BaseMessage", "SystemMessage", "build_agent_graph", "END"]
