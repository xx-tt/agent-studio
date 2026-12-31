"""MCP server 管理 API（设置页使用）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mcp
from app.db.session import get_db

router = APIRouter(prefix="/mcp", tags=["mcp"])


class ServerIn(BaseModel):
    name: str = ""
    command: str = ""
    args: Any = None
    env: Any = None
    cwd: str = ""
    enabled: bool = True
    trusted: bool = False


class FlagsIn(BaseModel):
    enabled: bool | None = None
    trusted: bool | None = None


def _server_out(cfg: dict[str, Any], tools: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        **cfg,
        "status": mcp.connection_status(cfg["id"]),
        "tools": tools,
        "tool_count": len(tools),
    }


async def _tools_of(db: AsyncSession, server_id: str) -> list[dict[str, Any]]:
    from app.db.kv import kv_get, loads

    return loads(await kv_get(db, mcp.TOOLS_PREFIX + server_id), [])


@router.get("/servers")
async def list_servers(db: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    servers = await mcp.load_servers(db)
    out = []
    for cfg in servers:
        out.append(_server_out(cfg, await _tools_of(db, cfg["id"])))
    return out


@router.post("/servers")
async def create_server(body: ServerIn, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    try:
        cfg = await mcp.create_server(db, body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _server_out(cfg, await _tools_of(db, cfg["id"]))


@router.put("/servers/{server_id}")
async def update_server(server_id: str, body: ServerIn, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    try:
        cfg = await mcp.update_server(db, server_id, body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _server_out(cfg, await _tools_of(db, cfg["id"]))


@router.patch("/servers/{server_id}")
async def patch_server(server_id: str, body: FlagsIn, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    try:
        cfg = await mcp.set_server_flags(
            db, server_id, enabled=body.enabled, trusted=body.trusted
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _server_out(cfg, await _tools_of(db, cfg["id"]))


@router.delete("/servers/{server_id}")
async def delete_server(server_id: str, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    try:
        await mcp.delete_server(db, server_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.post("/servers/{server_id}/test")
async def test_saved_server(server_id: str, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    servers = await mcp.load_servers(db)
    cfg = next((s for s in servers if s["id"] == server_id), None)
    if cfg is None:
        raise HTTPException(404, "server 不存在")
    res = await mcp.test_server(db, cfg)
    if res["ok"]:
        await mcp.sync_mcp_tools(db)
    return res


@router.post("/servers/{server_id}/stop")
async def stop_saved_server(server_id: str) -> dict[str, Any]:
    await mcp.stop_connection(server_id)
    return {"ok": True, "status": mcp.connection_status(server_id)}
