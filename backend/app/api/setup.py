"""新手引导 / 场景一键配置 API。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import setup as setup_core
from app.core.security import encrypt_secret
from app.core.workspace import save_shell_config
from app.db.models import ModelConfig
from app.db.session import get_db

router = APIRouter(prefix="/setup", tags=["setup"])


class ScenarioApplyIn(BaseModel):
    options: dict[str, Any] = Field(default_factory=dict)


class QuickModelIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: str = Field(default="chat", pattern="^(chat|embedding|vision)$")
    base_url: str = Field(min_length=1, max_length=300)
    model: str = Field(min_length=1, max_length=120)
    api_key: str = ""
    test: bool = True
    is_default: bool = True


class ShellIn(BaseModel):
    enabled: bool = False
    allowlist: list[str] = Field(default_factory=lambda: ["git", "python", "python3", "npm", "node"])


@router.get("/status")
async def get_status(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await setup_core.full_status(db)


@router.get("/scenarios")
async def get_scenarios(db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    st = await setup_core.full_status(db)
    return st["scenarios"]


@router.post("/scenarios/{key}")
async def apply_scenario(key: str, body: ScenarioApplyIn, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await setup_core.apply_scenario(db, key, body.options)


@router.get("/mcp-templates")
async def mcp_templates() -> list[dict[str, Any]]:
    return setup_core.MCP_TEMPLATES


@router.get("/model-presets")
async def model_presets() -> dict[str, Any]:
    return setup_core.KIND_PRESETS


@router.post("/quick-model")
async def quick_model(body: QuickModelIn, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """引导页用：填好名称/Key 后一键创建并测试模型。"""
    ok, note = await setup_core.test_model(body.kind, body.base_url, body.api_key, body.model) if body.test else (True, "已保存")
    if body.test and not ok:
        return {"ok": False, "error": note, "created": False}
    if body.is_default:
        await db.execute(update(ModelConfig).where(ModelConfig.kind == body.kind).values(is_default=False))
    cfg = ModelConfig(
        name=body.name.strip(),
        base_url=body.base_url.strip(),
        api_key_enc=encrypt_secret(body.api_key.strip()),
        model=body.model.strip(),
        kind=body.kind,
        is_default=body.is_default,
    )
    db.add(cfg)
    await db.commit()
    await db.refresh(cfg)
    return {
        "ok": True,
        "created": True,
        "id": cfg.id,
        "name": cfg.name,
        "model": cfg.model,
        "kind": cfg.kind,
        "note": note,
        "status": await setup_core.full_status(db),
    }


@router.post("/shell")
async def enable_shell(body: ShellIn, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """命令执行总开关与工具开关合并为一处，不再需要去「工具」页二次开启。"""
    cfg = await save_shell_config(body.enabled, body.allowlist)
    await setup_core.set_tool_enabled(db, "shell_exec", body.enabled)
    return {"ok": True, "shell": cfg, "tool_enabled": body.enabled}
