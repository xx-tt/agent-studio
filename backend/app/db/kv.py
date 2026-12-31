from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AppSetting


async def kv_get(db: AsyncSession, key: str, default: str | None = None) -> str | None:
    row = await db.get(AppSetting, key)
    return row.value if row is not None else default


async def kv_set(db: AsyncSession, key: str, value: str) -> None:
    row = await db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value
    await db.commit()


async def kv_del(db: AsyncSession, key: str) -> None:
    row = await db.get(AppSetting, key)
    if row is not None:
        await db.delete(row)
        await db.commit()


async def kv_items(db: AsyncSession, prefix: str) -> dict[str, Any]:
    rows = (
        await db.execute(select(AppSetting).where(AppSetting.key.startswith(prefix)))
    ).scalars().all()
    return {r.key.removeprefix(prefix): r.value for r in rows}


def loads(text: str | None, default: Any) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        return default
