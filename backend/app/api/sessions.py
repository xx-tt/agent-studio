from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    AppSetting,
    Artifact,
    ChatSession,
    ChatSummary,
    Compaction,
    FileChange,
    Message,
    SessionMem,
    TaskPlan,
    ToolArchive,
    WorkflowRun,
)
from app.db.session import get_db

router = APIRouter(prefix="/sessions", tags=["sessions"])


class SessionCreate(BaseModel):
    title: str | None = Field(default=None, max_length=80)


class SessionUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=80)


def session_out(s: ChatSession) -> dict:
    return {
        "id": s.id,
        "title": s.title,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


def message_out(m: Message) -> dict:
    tool_calls: list[dict] = []
    duration_ms: int | None = None
    usage: dict | None = None
    stopped = False
    sources: list[dict] = []
    compressed: dict | None = None
    complexity: dict | None = None
    cum_tokens: int | None = None
    context_info: dict | None = None
    attachments: list[dict] = []
    picks: dict = {}
    try:
        meta = json.loads(m.meta or "{}")
        if isinstance(meta, dict):
            tool_calls = meta.get("tool_calls") or []
            duration_ms = meta.get("duration_ms")
            usage = meta.get("usage")
            stopped = bool(meta.get("stopped"))
            sources = meta.get("sources") or []
            compressed = meta.get("compressed")
            complexity = meta.get("complexity")
            cum_tokens = meta.get("cum_tokens")
            context_info = meta.get("context")
            attachments = meta.get("attachments") or []
            picks = meta.get("picks") or {}
    except Exception:  # noqa: BLE001
        pass
    return {
        "id": m.id,
        "role": m.role,
        "content": m.content,
        "tool_calls": tool_calls,
        "duration_ms": duration_ms,
        "usage": usage,
        "stopped": stopped,
        "sources": sources,
        "compressed": compressed,
        "complexity": complexity,
        "cum_tokens": cum_tokens,
        "context": context_info,
        "attachments": attachments,
        "picks": picks,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


@router.get("")
async def list_sessions(db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.db.kv import kv_get

    hidden_id = await kv_get(db, "assistant.session_id")
    rows = (
        await db.execute(select(ChatSession).order_by(desc(ChatSession.updated_at)))
    ).scalars().all()
    return [session_out(s) for s in rows if s.id != hidden_id]


@router.post("", status_code=201)
async def create_session(body: SessionCreate, db: AsyncSession = Depends(get_db)) -> dict:
    s = ChatSession(title=(body.title or "新对话").strip()[:80] or "新对话")
    db.add(s)
    await db.commit()
    await db.refresh(s)
    return session_out(s)


@router.patch("/{session_id}")
async def rename_session(
    session_id: str, body: SessionUpdate, db: AsyncSession = Depends(get_db)
) -> dict:
    s = await db.get(ChatSession, session_id)
    if s is None:
        raise HTTPException(404, "会话不存在")
    s.title = body.title.strip()[:80] or "新对话"
    s.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(s)
    return session_out(s)


@router.delete("/{session_id}", status_code=204)
async def delete_session(session_id: str, db: AsyncSession = Depends(get_db)) -> None:
    s = await db.get(ChatSession, session_id)
    if s is None:
        raise HTTPException(404, "会话不存在")
    # 会话相关的全部数据一并清理（含已删除对话里的工具原文存档、压缩记录与预算/批准记忆 KV）
    for model in (
        Message,
        ChatSummary,
        SessionMem,
        TaskPlan,
        WorkflowRun,
        Artifact,
        FileChange,
        ToolArchive,
        Compaction,
    ):
        await db.execute(delete(model).where(model.session_id == session_id))
    for prefix in (f"gov.budget.{session_id}", f"gov.approvals.{session_id}", f"gov.net_hosts.{session_id}"):
        await db.execute(delete(AppSetting).where(AppSetting.key.like(f"{prefix}%")))
    await db.delete(s)
    await db.commit()


@router.get("/{session_id}/messages")
async def list_messages(
    session_id: str,
    limit: int = Query(0, ge=0, le=500),
    before: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """返回会话消息（时间正序）。

    - 不传 limit：返回全部（兼容旧调用）；
    - 传 limit + before：返回 before 之前最近 limit 条（用于长会话分段加载，最新一页 before=0）。
    """
    s = await db.get(ChatSession, session_id)
    if s is None:
        raise HTTPException(404, "会话不存在")
    if limit > 0:
        stmt = select(Message).where(Message.session_id == session_id)
        if before > 0:
            stmt = stmt.where(Message.id < before)
        stmt = stmt.order_by(Message.id.desc()).limit(limit)
        rows = list(reversed((await db.execute(stmt)).scalars().all()))
    else:
        rows = (
            await db.execute(
                select(Message)
                .where(Message.session_id == session_id)
                .order_by(Message.id.asc())
            )
        ).scalars().all()
    return [message_out(m) for m in rows]
