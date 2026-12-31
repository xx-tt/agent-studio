"""Embedding 客户端：复用「设置」里的 OpenAI 兼容 embedding 模型配置（kind=embedding）。

- 未配置时返回 available=False，知识库自动退化为纯 BM25；
- 调用失败不抛异常，把错误信息带回给调用方决定降级策略。
"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy import select

from app.db.models import ModelConfig
from app.db.session import SessionLocal

EMBED_BATCH = 32  # 单次请求的文本条数上限
EMBED_TIMEOUT = 60.0


async def get_embedding_config() -> dict[str, Any] | None:
    """取一个可用的 embedding 配置（默认优先，其次最早创建）。"""
    from sqlalchemy import asc

    async with SessionLocal() as db:
        row = (
            await db.execute(
                select(ModelConfig)
                .where(ModelConfig.kind == "embedding")
                .order_by(ModelConfig.is_default.desc(), ModelConfig.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
    if row is None:
        return None
    try:
        from app.core.security import decrypt_secret as _dec

        api_key = _dec(row.api_key_enc) if row.api_key_enc else ""
    except Exception:  # noqa: BLE001
        api_key = ""
    return {"id": row.id, "name": row.name, "base_url": row.base_url, "api_key": api_key, "model": row.model}


async def embed_texts(texts: list[str]) -> tuple[list[list[float]] | None, dict[str, Any]]:
    """批量向量化。返回 (vectors, meta)：成功时 vectors 与 texts 一一对应；
    失败时 vectors=None，meta.error 说明原因；未配置时 meta.available=False。"""
    meta: dict[str, Any] = {"available": True, "model": "", "error": ""}
    if not texts:
        return [], meta
    cfg = await get_embedding_config()
    if cfg is None:
        meta["available"] = False
        meta["error"] = "尚未配置 embedding 模型：请在「设置 → 添加模型」里添加类型为「向量模型」的配置"
        return None, meta
    meta["model"] = cfg["model"]

    def _call(batch: list[str]) -> list[list[float]]:
        from langchain_openai import OpenAIEmbeddings

        client = OpenAIEmbeddings(
            model=cfg["model"],
            base_url=cfg["base_url"] or None,
            api_key=cfg["api_key"] or "not-needed",
            timeout=EMBED_TIMEOUT,
            max_retries=1,
        )
        return [list(map(float, v)) for v in client.embed_documents(batch)]

    out: list[list[float]] = []
    try:
        for i in range(0, len(texts), EMBED_BATCH):
            batch = texts[i : i + EMBED_BATCH]
            out.extend(await asyncio.to_thread(_call, batch))
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        meta["error"] = f"embedding 调用失败（{name}: {str(exc)[:180]})"
        return None, meta
    if len(out) != len(texts):
        meta["error"] = f"embedding 返回数量不匹配（要 {len(texts)}，得 {len(out)}）"
        return None, meta
    return out, meta


async def embed_query(text: str) -> tuple[list[float] | None, dict[str, Any]]:
    vecs, meta = await embed_texts([text])
    if vecs is None:
        return None, meta
    return vecs[0], meta
