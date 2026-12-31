"""上下文/成本治理接口：配置、会话预算、压缩原文存档、批准记忆。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import governance
from app.db.models import ChatSession
from app.db.session import get_db

router = APIRouter(tags=["governance"])


class GovConfigIn(BaseModel):
    context_window: int | None = Field(default=None, ge=0, le=10_000_000)
    auto_compact_pct: int | None = Field(default=None, ge=50, le=95)
    step_timeout: int | None = Field(default=None, ge=5, le=600)
    saver_mode: bool | None = None
    show_context: bool | None = None
    show_cost: bool | None = None
    show_complexity: bool | None = None


class BudgetIn(BaseModel):
    limit: int = Field(default=0, ge=0, le=100_000_000)


@router.get("/governance/config")
async def get_gov_config(db: AsyncSession = Depends(get_db)) -> dict:
    cfg = await governance.get_gov_config(db)
    return {
        "config": cfg,
        "defaults": governance.DEFAULT_GOV,
        "thresholds": {"warn": governance.WARN_PCT, "danger": governance.DANGER_PCT},
        "default_window": governance.DEFAULT_WINDOW,
        "duration": {
            "factor": round(governance.current_factor(), 2),
            "samples": await governance.duration_samples(10),
        },
        "notes": {
            "window": "上下文窗口为 0 时按模型名自动匹配常见值（估算），可手动填写真实上限",
            "estimated": "所有 token 与耗时数字都是估算，除非标注为模型返回的用量",
        },
    }


@router.put("/governance/config")
async def put_gov_config(body: GovConfigIn, db: AsyncSession = Depends(get_db)) -> dict:
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    cfg = await governance.save_gov_config(db, patch)
    return {"config": cfg, "defaults": governance.DEFAULT_GOV}


@router.get("/sessions/{session_id}/budget")
async def get_session_budget(session_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    session = await db.get(ChatSession, session_id)
    if session is None:
        raise HTTPException(404, "会话不存在")
    limit = await governance.get_budget(session_id)
    usage = await governance.session_usage(db, session_id)
    return {**governance.budget_out(limit, int(usage.get("total_tokens") or 0)), "usage": usage}


@router.put("/sessions/{session_id}/budget")
async def put_session_budget(session_id: str, body: BudgetIn, db: AsyncSession = Depends(get_db)) -> dict:
    session = await db.get(ChatSession, session_id)
    if session is None:
        raise HTTPException(404, "会话不存在")
    limit = await governance.set_budget(session_id, body.limit)
    usage = await governance.session_usage(db, session_id)
    return {**governance.budget_out(limit, int(usage.get("total_tokens") or 0)), "usage": usage}


@router.get("/archives/{archive_id}")
async def get_archive(archive_id: str) -> dict:
    row = await governance.get_archive(archive_id)
    if row is None:
        raise HTTPException(404, "原文存档不存在")
    return row


@router.delete("/sessions/{session_id}/approval-memory")
async def clear_approval_memory(session_id: str) -> dict:
    await governance.clear_remembered(session_id)
    return {"ok": True, "remembered": []}
