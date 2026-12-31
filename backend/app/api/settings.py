from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decrypt_secret, encrypt_secret, mask_secret
from app.db.models import ModelConfig
from app.db.session import get_db
from app.llm.gateway import ChatTarget, build_chat_model

router = APIRouter(prefix="/model-configs", tags=["settings"])


class ModelConfigIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(default="https://api.deepseek.com/v1", max_length=300)
    api_key: str = ""
    model: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="chat", pattern="^(chat|embedding|vision)$")
    is_default: bool = True


class ModelConfigUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    base_url: str | None = Field(default=None, max_length=300)
    api_key: str | None = Field(default=None, max_length=500)  # 留空表示不改
    model: str | None = Field(default=None, min_length=1, max_length=120)
    is_default: bool | None = None


def _out(cfg: ModelConfig) -> dict:
    plain = decrypt_secret(cfg.api_key_enc) if cfg.api_key_enc else ""
    return {
        "id": cfg.id,
        "name": cfg.name,
        "base_url": cfg.base_url,
        "model": cfg.model,
        "kind": cfg.kind,
        "is_default": cfg.is_default,
        "has_key": bool(plain),
        "api_key_masked": mask_secret(plain),
    }


async def _clear_default(db: AsyncSession, kind: str) -> None:
    await db.execute(
        update(ModelConfig).where(ModelConfig.kind == kind).values(is_default=False)
    )


@router.get("")
async def list_configs(db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (
        await db.execute(select(ModelConfig).order_by(ModelConfig.id.asc()))
    ).scalars().all()
    return [_out(c) for c in rows]


@router.post("", status_code=201)
async def create_config(body: ModelConfigIn, db: AsyncSession = Depends(get_db)) -> dict:
    if body.is_default:
        await _clear_default(db, body.kind)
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
    return _out(cfg)


@router.put("/{config_id}")
async def update_config(
    config_id: int, body: ModelConfigUpdate, db: AsyncSession = Depends(get_db)
) -> dict:
    cfg = await db.get(ModelConfig, config_id)
    if cfg is None:
        raise HTTPException(404, "配置不存在")
    if body.name is not None:
        cfg.name = body.name.strip() or cfg.name
    if body.base_url is not None:
        cfg.base_url = body.base_url.strip() or cfg.base_url
    if body.model is not None:
        cfg.model = body.model.strip() or cfg.model
    if body.api_key is not None and body.api_key.strip():
        cfg.api_key_enc = encrypt_secret(body.api_key.strip())
    if body.is_default is not None:
        if body.is_default:
            await _clear_default(db, cfg.kind)
        cfg.is_default = body.is_default
    await db.commit()
    await db.refresh(cfg)
    return _out(cfg)


@router.delete("/{config_id}", status_code=204)
async def delete_config(config_id: int, db: AsyncSession = Depends(get_db)) -> None:
    cfg = await db.get(ModelConfig, config_id)
    if cfg is None:
        raise HTTPException(404, "配置不存在")
    was_default = bool(cfg.is_default)
    kind = cfg.kind
    await db.delete(cfg)
    await db.commit()
    if was_default:
        # 删掉默认配置后自动把同类型里最早的一条提升为默认，避免界面出现「没有默认」的悬空状态
        fallback = (
            await db.execute(
                select(ModelConfig).where(ModelConfig.kind == kind).order_by(ModelConfig.id.asc()).limit(1)
            )
        ).scalar_one_or_none()
        if fallback is not None:
            fallback.is_default = True
            await db.commit()


def _friendly_error(exc: Exception, secret: str = "") -> str:
    """把底层异常转成不泄露 Key / 堆栈的简短提示。"""
    name = type(exc).__name__
    raw = str(exc) or ""
    if secret:
        raw = raw.replace(secret, "***")
    raw = re.sub(r"sk-[A-Za-z0-9_\-]{6,}", "sk-***", raw)
    status = getattr(exc, "status_code", None)
    text_all = f"{name} {raw}"
    if status in (401, 403) or "Authentication" in text_all or "Unauthorized" in text_all or "401" in text_all:
        return "鉴权失败（401/403）：请检查 API Key 是否正确、是否有该模型的权限"
    if status == 404 or "NotFound" in text_all or "404" in text_all:
        return "接口不存在（404）：请检查 Base URL 与模型名是否正确"
    if status == 429 or "RateLimit" in text_all or "429" in text_all:
        return "请求被限流（429）：稍后重试，或检查账户额度"
    if "Timeout" in name or "timed out" in raw.lower() or "Timeout" in text_all:
        return "连接超时：请检查 Base URL 与网络连通性"
    if "Connect" in name or "Connection" in text_all or "Name or service not known" in raw or "getaddrinfo" in raw:
        return "无法连接到 Base URL：请检查地址和网络"
    msg = re.sub(r"\s+", " ", raw).strip()
    return f"{name}: {msg[:200]}" if msg else name


@router.post("/{config_id}/test")
async def test_config(config_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    cfg = await db.get(ModelConfig, config_id)
    if cfg is None:
        raise HTTPException(404, "配置不存在")
    api_key = decrypt_secret(cfg.api_key_enc)
    target = ChatTarget(
        base_url=cfg.base_url,
        api_key=api_key,
        model=cfg.model,
    )
    try:
        model = build_chat_model(target, temperature=0)
        from langchain_core.messages import HumanMessage

        res = await model.ainvoke([HumanMessage(content="ping，回复 pong 即可")])
        return {"ok": True, "reply": str(getattr(res, "content", ""))[:200]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": _friendly_error(exc, api_key)}
