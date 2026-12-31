from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.db.base import Base

settings.ensure_dirs()

engine = create_async_engine(
    f"sqlite+aiosqlite:///{settings.db_path.as_posix()}",
    echo=False,
    future=True,
    connect_args={"timeout": 15},
)


@event.listens_for(engine.sync_engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record):  # noqa: ANN001
    try:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=15000")
        cur.close()
    except Exception:  # noqa: BLE001
        pass


SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def init_db() -> None:
    from app.db import models  # noqa: F401  确保模型已注册

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _migrate(conn)


async def _migrate(conn) -> None:
    """create_all 不会给已存在的表加列，这里对旧库做轻量迁移。"""
    from sqlalchemy import text

    stmts = [
        # v0.6.0：知识库 chunk 向量列（混合检索）
        "ALTER TABLE kb_chunks ADD COLUMN embedding BLOB",
    ]
    for stmt in stmts:
        try:
            await conn.execute(text(stmt))
        except Exception:  # noqa: BLE001 —— 列已存在等情形
            pass
