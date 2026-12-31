from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import skills as skills_core
from app.db.models import Skill
from app.db.session import get_db

router = APIRouter(prefix="/skills", tags=["skills"])


class SkillIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    description: str = Field(default="", max_length=400)
    kind: Literal["prompt", "code"] = "prompt"
    slug: str = Field(default="", max_length=32)
    prompt: str = Field(default="", max_length=4000)
    code: str = Field(default="", max_length=12000)
    params: list[Any] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    enabled: bool = True


class SkillRunIn(BaseModel):
    args: dict[str, Any] = Field(default_factory=dict)


@router.get("")
async def list_skills(db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = await skills_core.sync_skill_tools(db)
    return [skills_core.skill_out(r) for r in rows]


@router.post("", status_code=201)
async def create_skill(body: SkillIn, db: AsyncSession = Depends(get_db)) -> dict:
    try:
        row = await skills_core.create_skill_row(db, body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    await db.commit()
    await db.refresh(row)
    await skills_core.sync_skill_tools(db)
    return skills_core.skill_out(row)


@router.put("/{skill_id}")
async def update_skill(skill_id: str, body: SkillIn, db: AsyncSession = Depends(get_db)) -> dict:
    row = await db.get(Skill, skill_id)
    if row is None:
        raise HTTPException(404, "技能不存在")
    cleaned, errors = skills_core.clean_payload(body.model_dump(), allow_slug=row.slug)
    if errors:
        raise HTTPException(400, "；".join(errors))
    # slug 保持稳定，便于工作流里已有的引用继续生效
    cleaned["slug"] = row.slug
    for key, value in cleaned.items():
        setattr(row, key, value)
    await db.commit()
    await db.refresh(row)
    await skills_core.sync_skill_tools(db)
    return skills_core.skill_out(row)


@router.delete("/{skill_id}", status_code=204)
async def delete_skill(skill_id: str, db: AsyncSession = Depends(get_db)) -> None:
    row = await db.get(Skill, skill_id)
    if row is None:
        raise HTTPException(404, "技能不存在")
    await db.delete(row)
    await db.commit()
    await skills_core.sync_skill_tools(db)


@router.post("/{skill_id}/run")
async def run_skill(skill_id: str, body: SkillRunIn, db: AsyncSession = Depends(get_db)) -> dict:
    """试跑一个代码技能（不经过大模型），用于编辑后验证。"""
    row = await db.get(Skill, skill_id)
    if row is None:
        raise HTTPException(404, "技能不存在")
    if row.kind != "code":
        raise HTTPException(400, "只有代码技能可以试运行；提示词技能请在工作流里使用")
    args = dict(body.args or {})
    for p in skills_core.normalize_params(skills_core._loads(row.params, [])):
        if args.get(p["name"]) in (None, "") and p["default"]:
            args[p["name"]] = p["default"]
    res = await skills_core.run_skill_code(row.code, args)
    return {"ok": bool(res.get("ok")), "result": res.get("result"), "error": res.get("error", ""),
            "traceback": res.get("traceback", ""), "duration_ms": res.get("duration_ms", 0)}
