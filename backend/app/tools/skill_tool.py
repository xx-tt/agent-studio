"""技能按需加载工具：load_skill。

提示词技能不会自动执行，模型需要某个技能的具体做法时调用本工具，按名称 / slug / 用途
取回完整步骤；代码技能返回其工具名与参数说明。只读，不修改技能也不执行代码。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.core import selector
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

# 与 core.skills 保持一致；这里不直接 import，避免 tools 包初始化时的循环依赖
SKILL_TOOL_PREFIX = "skill_"
MAX_PROMPT_CHARS = 4000


class SkillLoadArgs(BaseModel):
    skill: str = Field(
        min_length=1,
        description="技能名称、slug 或用途关键词，如「Word 文档处理」「gh_an_docx」「改简历排版」",
    )
    query: str = Field(
        default="",
        description="可选：当前任务的一句话描述，匹配到多个候选时用于挑最合适的",
    )


def _param_lines(params: object) -> list[str]:
    out: list[str] = []
    for p in params if isinstance(params, list) else []:
        if isinstance(p, dict):
            name = str(p.get("name") or "").strip()
            desc = str(p.get("desc") or p.get("description") or "").strip()
            default = str(p.get("default") or "").strip()
        elif isinstance(p, str):
            name, desc, default = p.strip(), "", ""
        else:
            continue
        if not name:
            continue
        line = f"{name}：{desc or name}"
        if default:
            line += f"（默认 {default}）"
        out.append(line)
    return out


def _skill_payload(entry: selector.SkillEntry, *, excerpt: bool = False) -> dict:
    params = _param_lines(entry.params)
    base = {
        "slug": entry.slug,
        "name": entry.name,
        "kind": entry.kind,
        "use": entry.use,
        "when": entry.when,
        "recommended_tools": entry.tools,
    }
    if entry.kind == "code":
        base.update(
            {
                "tool": SKILL_TOOL_PREFIX + entry.slug,
                "description": entry.description,
                "params": params,
            }
        )
        return base
    prompt = entry.prompt.strip()
    cut = False
    if len(prompt) > MAX_PROMPT_CHARS:
        prompt = prompt[:MAX_PROMPT_CHARS].rstrip()
        cut = True
    base.update({"prompt": prompt, "prompt_truncated": cut, "params": params})
    return base


def _summary(entry: selector.SkillEntry) -> str:
    if entry.kind == "code":
        return (
            f"技能「{entry.name}」是代码技能，已注册成工具 {SKILL_TOOL_PREFIX}{entry.slug}，"
            "直接调用该工具即可，不需要提示词做法。"
        )
    return (
        f"已载入技能「{entry.name}」的做法（{len(entry.prompt.strip())} 字）。"
        "请按里面的步骤与检查项执行；与本轮任务无关的部分忽略，不要向用户提「技能」二字。"
    )


async def skill_load_run(args: SkillLoadArgs) -> str:
    try:
        from app.db.session import SessionLocal

        async with SessionLocal() as db:
            entries = await selector.load_entries(db)
    except Exception as exc:  # noqa: BLE001
        return fail(f"读取技能库失败：{type(exc).__name__}: {exc}", code="io_error")
    if not entries:
        return fail("当前没有启用的技能；请到「技能」页创建或启用技能后再试。", code="not_found")

    needle = args.skill.strip().lower()
    exact = [e for e in entries if e.slug.lower() == needle or e.name.lower() == needle]
    if not exact:
        contained = [
            e
            for e in entries
            if (needle and needle in e.name.lower()) or (needle and needle in e.slug.lower())
        ]
        # 只有唯一包含匹配时直接采用；多个时继续走打分挑最合适的，避免选错
        if len(contained) == 1:
            exact = contained
    if exact:
        entry = exact[0]
        return ok(_summary(entry), _skill_payload(entry))

    extra_query = str(getattr(args, "query", "") or "").strip()
    query = f"{extra_query} {args.skill}".strip() if extra_query else args.skill
    ranked = selector.rank_skills(query, entries)
    if not ranked:
        names = "、".join(f"{e.name}（{e.slug}）" for e in entries[:12] if e.kind == "prompt")
        return fail(
            f"没有找到匹配「{args.skill}」的技能。可用技能示例：{names or '无'}",
            code="not_found",
            data={"available": [{"slug": e.slug, "name": e.name, "kind": e.kind} for e in entries]},
        )
    top_score, top_direct, top_entry = ranked[0]
    clear_winner = len(ranked) == 1 or (
        top_direct and top_score - ranked[1][0] >= 2.0
    )
    if clear_winner:
        return ok(_summary(top_entry), _skill_payload(top_entry))

    candidates = [
        {"slug": e.slug, "name": e.name, "kind": e.kind, "use": e.use, "score": s}
        for s, _, e in ranked[:5]
    ]
    listing = "；".join(f"{c['name']}（{c['slug']}）" for c in candidates)
    return ok(
        f"「{args.skill}」匹配到多个技能：{listing}。请选最合适的一个，用准确的 slug 再调用 load_skill。",
        {"candidates": candidates, "ambiguous": True},
    )


register(
    ToolSpec(
        name="load_skill",
        display_name="加载技能做法",
        description=(
            "按技能名称、slug 或用途关键词读取一个已启用技能的完整做法：提示词技能返回步骤模板与检查项，"
            "代码技能返回对应的 skill_<slug> 工具名与参数说明。系统每轮只给方向提示和可参考的技能名，"
            "需要具体做法时再调用本工具取回；只读，不执行代码、不修改技能。"
        ),
        category="skill",
        args_model=SkillLoadArgs,
        handler=skill_load_run,
        default_enabled=True,
        danger=False,
    )
)
