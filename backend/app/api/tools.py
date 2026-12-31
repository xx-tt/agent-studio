from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.workspace import get_shell_config
from app.db.kv import kv_items, kv_set
from app.db.session import get_db
from app.tools import base as tool_base  # noqa: F401
from app.tools.base import all_specs, get_spec, spec_out
from app.tools.result import parse_result

router = APIRouter(prefix="/tools", tags=["tools"])

PREFIX = "tool.enabled."


class ToolToggle(BaseModel):
    enabled: bool


class ToolRunIn(BaseModel):
    args: dict[str, Any] = {}


def _toggle_state(spec, stored: dict[str, str]) -> bool:
    raw = stored.get(spec.name)
    return spec.default_enabled if raw is None else raw == "1"


async def blocked_reason(name: str, db: AsyncSession | None) -> str | None:
    """有些工具还需要额外的全局开关才能生效（例如 shell_exec 需要「命令执行」总开关）。"""
    if name == "shell_exec":
        cfg = await get_shell_config(db)
        if not cfg["enabled"]:
            return "尚未在「设置 → 命令执行」中开启"
    return None


async def enabled_tool_names(db: AsyncSession) -> list[str]:
    from app.core.mcp import sync_mcp_tools
    from app.core.skills import sync_skill_tools

    await sync_skill_tools(db)
    await sync_mcp_tools(db)
    stored = await kv_items(db, PREFIX)
    names: list[str] = []
    for spec in all_specs():
        if not _toggle_state(spec, stored):
            continue
        if await blocked_reason(spec.name, db):
            continue
        names.append(spec.name)
    return names


@router.get("")
async def list_tools(db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.core.mcp import sync_mcp_tools
    from app.core.skills import sync_skill_tools

    await sync_skill_tools(db)
    await sync_mcp_tools(db)
    stored = await kv_items(db, PREFIX)
    out: list[dict] = []
    for spec in all_specs():
        enabled = _toggle_state(spec, stored)
        blocked = await blocked_reason(spec.name, db) if enabled else None
        out.append(spec_out(spec, enabled, blocked_reason=blocked))
    return out


@router.patch("/{name}")
async def toggle_tool(name: str, body: ToolToggle, db: AsyncSession = Depends(get_db)) -> dict:
    spec = get_spec(name)
    if spec is None:
        raise HTTPException(404, "工具不存在")
    await kv_set(db, PREFIX + name, "1" if body.enabled else "0")
    blocked = await blocked_reason(name, db) if body.enabled else None
    return spec_out(spec, body.enabled, blocked_reason=blocked)


@router.post("/{name}/run")
async def run_tool(name: str, body: ToolRunIn, db: AsyncSession = Depends(get_db)) -> dict:
    """直接试跑一个工具（不经过大模型），用于排查和验证；不会执行需要用户确认的操作。"""
    from app.core.mcp import sync_mcp_tools
    from app.core.skills import sync_skill_tools

    await sync_skill_tools(db)
    await sync_mcp_tools(db)
    spec = get_spec(name)
    if spec is None:
        raise HTTPException(404, "工具不存在")
    stored = await kv_items(db, PREFIX)
    if not _toggle_state(spec, stored):
        raise HTTPException(400, "这个工具当前处于关闭状态，请先在「工具」页打开开关")
    blocked = await blocked_reason(name, db)
    if blocked:
        raise HTTPException(400, f"这个工具尚未生效：{blocked}")
    try:
        args = spec.args_model(**body.args)
    except ValidationError as exc:
        raise HTTPException(400, f"参数不合法：{exc.errors(include_url=False)}") from exc
    started = time.perf_counter()
    try:
        output = await spec.handler(args)
        env = parse_result(str(output))
        if env is not None:
            ok = bool(env.get("ok"))
        else:
            ok = not str(output).startswith(("搜索失败", "计算失败", "执行失败", "执行超时", "请求失败"))
        return {
            "ok": ok,
            "output": output,
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}"[:500],
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }
