from __future__ import annotations

import asyncio
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable

# 当前对话运行的上下文（会话、取消信号、事件出口、审批）
CURRENT_CTX: ContextVar["RunContext | None"] = ContextVar("agent_run_ctx", default=None)


class Approval:
    def __init__(self, ctx: "RunContext", kind: str, title: str, summary: str, payload: dict):
        self.id = "ap_" + uuid.uuid4().hex[:12]
        self.ctx = ctx
        self.kind = kind
        self.title = title
        self.summary = summary
        self.payload = payload
        self.created_at = time.time()
        self.future: asyncio.Future[dict] = asyncio.get_running_loop().create_future()

    def public(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "summary": self.summary,
            "payload": self.payload,
        }


@dataclass
class RunContext:
    """一次 Agent 运行共享的上下文；工具通过 CURRENT_CTX 拿到它。"""

    session_id: str
    allow_approval: bool = True
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    emit: Callable[[str, dict], None] = lambda ev, data: None
    pending: dict[str, Approval] = field(default_factory=dict)
    # 本轮内相同工具 + 相同参数的去重缓存：key -> 首次输出
    tool_cache: dict[str, str] = field(default_factory=dict)
    # 慢步骤等待选择：call_id -> Future(action)
    slow_waiters: dict[str, asyncio.Future] = field(default_factory=dict)
    # 风险守卫给本次工具调用 appended 的提示，合并进工具自身的审批卡片（避免重复弹卡）
    risk_hint: dict[str, Any] | None = None

    async def ask(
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
        """向用户请求确认。

        批准卡片四要素固定为：权限 / 工作方式（工具与参数） / 下一步做什么 / 怎么做。
        返回 {"decision": "approve"|"reject", "edited": {...}, "remembered": bool}。
        """
        from app.core import governance

        # 低风险小事直接执行，不再弹确认卡片（新建/追加小文件、生成新交付物、截图、窗口切换等）；
        # 覆盖、删除、移动、大文件写入、命令/代码执行、桌面输入、联网等高风险操作仍逐次确认。
        if risk == "low":
            return {"decision": "approve", "auto": True}

        # 仅低风险操作允许「批准并记住此类操作」，且只对当前会话生效
        if remember_key and self.session_id and await governance.is_remembered(self.session_id, remember_key):
            return {"decision": "approve", "remembered": True}

        if not self.allow_approval:
            return {"decision": "reject", "reason": "当前不是交互式对话运行，需要确认的操作不会执行"}
        if self.cancel.is_set():
            return {"decision": "reject", "reason": "任务已停止"}
        pl: dict[str, Any] = dict(payload or {})
        pl.setdefault("permission", permission or "确认")
        pl.setdefault("method", method or kind)
        pl.setdefault("next", next_step or title)
        pl.setdefault("how", how or "")
        pl.setdefault("risk", risk)
        if self.risk_hint and kind != "risk":
            pl["risk_info"] = self.risk_hint
            if self.risk_hint.get("summary"):
                summary = f"{summary}｜⚠ {self.risk_hint['summary']}"
        # 只有低风险操作才展示「记住」按钮
        if remember_key and risk == "low":
            pl["remember_key"] = remember_key
        else:
            pl.pop("remember_key", None)
        ap = Approval(self, kind, title, summary, pl)
        self.pending[ap.id] = ap
        PENDING_APPROVALS[ap.id] = ap
        self.emit("approval", ap.public())
        cancel_wait = asyncio.create_task(self.cancel.wait())
        try:
            done, _ = await asyncio.wait(
                {ap.future, cancel_wait}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
            if ap.future in done:
                decision = ap.future.result()
            elif cancel_wait in done:
                decision = {"decision": "reject", "reason": "用户停止了任务"}
            else:
                decision = {"decision": "reject", "reason": "等待用户确认超时"}
        finally:
            cancel_wait.cancel()
            self.pending.pop(ap.id, None)
            PENDING_APPROVALS.pop(ap.id, None)
        remembered = False
        if decision.get("decision") == "approve" and decision.get("remember") and remember_key and risk == "low" and self.session_id:
            await governance.remember_approval(self.session_id, remember_key)
            remembered = True
            self.emit("approval_remembered", {"key": remember_key, "session_id": self.session_id, "label": pl.get("permission", "")})
        self.emit(
            "approval_resolved",
            {"id": ap.id, "decision": "approve" if decision.get("decision") == "approve" else "reject", "remembered": remembered},
        )
        if remembered:
            decision["remembered"] = True
        return decision

    def create_slow_waiter(self, call_id: str) -> asyncio.Future:
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.slow_waiters[call_id] = fut
        return fut

    def resolve_slow(self, call_id: str, action: str) -> bool:
        """处理慢步骤弹窗的选择：continue（继续等待）/ skip（跳过这一步）/ abort（中止任务）。"""
        action = action if action in ("continue", "skip", "abort") else "continue"
        fut = self.slow_waiters.get(call_id)
        if fut is None:
            # 允许不指定 call_id 直接中止当前任务
            if action == "abort":
                self.stop()
                return True
            return False
        if fut.done():
            return False
        fut.set_result(action)
        self.emit("step_slow_resolved", {"id": call_id, "action": action})
        if action == "abort":
            self.stop()
        return True

    def stop(self) -> None:
        self.cancel.set()
        for ap in list(self.pending.values()):
            if not ap.future.done():
                ap.future.set_result({"decision": "reject", "reason": "用户停止了任务"})
        for fut in list(self.slow_waiters.values()):
            if not fut.done():
                fut.set_result("abort")


PENDING_APPROVALS: dict[str, Approval] = {}


def resolve_approval(approval_id: str, decision: str, edited: dict | None = None) -> bool:
    """decision: approve / approve_remember / reject。"""
    ap = PENDING_APPROVALS.get(approval_id)
    if ap is None or ap.future.done():
        return False
    approve = decision in ("approve", "approve_remember")
    payload: dict[str, Any] = {"decision": "approve" if approve else "reject"}
    if approve and decision == "approve_remember":
        payload["remember"] = True
    if edited:
        payload["edited"] = edited
    ap.future.set_result(payload)
    return True


def current_ctx() -> RunContext | None:
    return CURRENT_CTX.get()
