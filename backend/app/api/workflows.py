from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import skills as skills_core
from app.db.models import ChatSession, Message, Skill, Workflow, WorkflowRun
from app.db.session import get_db

router = APIRouter(tags=["workflows"])

# 模板占位符：{参数名} 或 {参数名=默认值}
_PH = re.compile(r"\{([^\W\d]\w*)(?:=([^{}\n]*))?\}", re.UNICODE)

MAX_STEPS = 12


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def scan_params(steps: list[str]) -> dict[str, str | None]:
    """扫描步骤里的占位符，返回 {参数名: 默认值或 None}（同名多次出现以第一个带默认值的为准）。"""
    found: dict[str, str | None] = {}
    for step in steps:
        for m in _PH.finditer(str(step)):
            name, default = m.group(1), m.group(2)
            if name not in found:
                found[name] = default
            elif found[name] is None and default is not None:
                found[name] = default
    return found


def render_template(template: str, values: dict[str, Any]) -> str:
    def repl(m: re.Match) -> str:
        key, default = m.group(1), m.group(2)
        val = values.get(key)
        if val is not None and str(val).strip() != "":
            return str(val)
        if default is not None:
            return default
        return m.group(0)

    return _PH.sub(repl, template or "")


def _loads(raw: str, default):
    try:
        val = json.loads(raw or "null")
        return val if val is not None else default
    except Exception:  # noqa: BLE001
        return default


def wf_out(row: Workflow) -> dict[str, Any]:
    steps = _loads(row.steps, [])
    params = list(_loads(row.params, []))
    scanned = scan_params(steps)
    # 步骤里出现了但 params 漏写的占位符，一并补齐，保证前端参数表单不漏项
    for name in scanned:
        if name not in params:
            params.append(name)
    defaults = {k: v for k, v in scanned.items() if v is not None}
    graph = _loads(row.graph, {})
    if not isinstance(graph, dict):
        graph = {}
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "params": params,
        "param_defaults": defaults,
        "steps": steps,
        "tools": _loads(row.tools, []),
        "graph": graph,
        "skills": graph.get("skills", []) if isinstance(graph.get("skills"), list) else [],
        "steps_meta": graph.get("steps_meta", []) if isinstance(graph.get("steps_meta"), list) else [],
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def run_out(run: WorkflowRun, wf: Workflow | None = None) -> dict[str, Any]:
    prompts = _loads(run.prompts, [])
    return {
        "id": run.id,
        "workflow_id": run.workflow_id,
        "workflow_name": wf.name if wf else "",
        "session_id": run.session_id,
        "prompts": prompts,
        "step_index": run.step_index,
        "total": len(prompts),
        "status": run.status,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }


class WorkflowIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    params: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    graph: dict[str, Any] = Field(default_factory=dict)
    # 构建器产出的附加信息：每步引用的技能/工具、整体技能列表、要一并入库的新技能
    skills: list[str] = Field(default_factory=list)
    steps_meta: list[dict[str, Any]] = Field(default_factory=list)
    new_skills: list[dict[str, Any]] = Field(default_factory=list)


class WorkflowRunIn(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class AdvanceIn(BaseModel):
    step_index: int = Field(ge=0)


class WorkflowDraftIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)


class WorkflowBuildIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)


@router.post("/workflows/build")
async def build_workflow(body: WorkflowBuildIn):
    """流式构建工作流：循环「明确任务 → 思考 → 调工具 → 校验 → 修正」，事件逐个推给前端。"""
    from app.core import wf_builder

    async def gen():
        try:
            async for event, data in wf_builder.build_workflow_stream(body.session_id):
                yield _sse(event, data)
        except Exception as exc:  # noqa: BLE001 —— 任何异常都要以 SSE 事件收尾，避免前端一直转圈
            yield _sse("error", {"message": f"构建中断：{exc}"})
            yield _sse("done", {"ok": False})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


def _norm_slug(value: Any) -> str:
    slug = str(value or "").strip()
    if slug.startswith(skills_core.SKILL_TOOL_PREFIX):
        slug = slug[len(skills_core.SKILL_TOOL_PREFIX):]
    return slug[:48]


def _clean(wf: WorkflowIn) -> dict[str, Any]:
    steps = [str(s).strip() for s in wf.steps if str(s).strip()][:MAX_STEPS]
    params: list[str] = []
    for p in list(wf.params) + list(scan_params(steps)):
        p = str(p).strip().lstrip("{").rstrip("}")
        if "=" in p:
            p = p.split("=", 1)[0].strip()
        if p and p.isidentifier() and p not in params:
            params.append(p)

    # 每步元信息（引用的技能 / 工具），与 steps 一一对齐；写入 graph 里，不改旧表结构
    meta_in = wf.steps_meta or []
    steps_meta: list[dict[str, Any]] = []
    for i in range(len(steps)):
        raw = meta_in[i] if i < len(meta_in) and isinstance(meta_in[i], dict) else {}
        st_tools: list[str] = []
        for t in raw.get("tools") or []:
            t = str(t).strip()
            if t and t not in st_tools:
                st_tools.append(t)
        steps_meta.append({"skill": _norm_slug(raw.get("skill")), "tools": st_tools[:10]})
    graph = dict(wf.graph or {})
    if any(m["skill"] or m["tools"] for m in steps_meta):
        graph["steps_meta"] = steps_meta
    else:
        graph.pop("steps_meta", None)
    skills: list[str] = []
    for s in list(wf.skills or []) + [m["skill"] for m in steps_meta if m["skill"]]:
        slug = _norm_slug(s)
        if slug and slug not in skills:
            skills.append(slug)
    if skills:
        graph["skills"] = skills
    else:
        graph.pop("skills", None)

    tools: list[str] = []
    for t in list(wf.tools) + [t for m in steps_meta for t in m["tools"]]:
        t = str(t).strip()
        if t and t not in tools:
            tools.append(t)
    return {
        "name": wf.name.strip()[:120] or "未命名工作流",
        "description": wf.description.strip(),
        "params": json.dumps(params, ensure_ascii=False),
        "steps": json.dumps(steps, ensure_ascii=False),
        "tools": json.dumps(tools, ensure_ascii=False),
        "graph": json.dumps(graph, ensure_ascii=False),
    }


async def _attach_new_skills(
    db: AsyncSession, items: list[dict[str, Any]], session_id: str = ""
) -> tuple[list[dict], dict[str, str]]:
    """把构建器暂存的新技能入库（随工作流一起保存），返回 (已保存技能, 旧slug→新slug 映射)。"""
    saved: list[dict] = []
    mapping: dict[str, str] = {}
    for item in (items or [])[:6]:
        if not isinstance(item, dict):
            continue
        old_slug = _norm_slug(item.get("slug"))
        try:
            row = await skills_core.create_skill_row(db, item, source_session=session_id)
        except ValueError:
            continue
        saved.append(skills_core.skill_out(row))
        if old_slug and old_slug != row.slug:
            mapping[old_slug] = row.slug
    return saved, mapping


def _remap_graph_skills(cleaned: dict[str, Any], mapping: dict[str, str]) -> None:
    if not mapping:
        return
    graph = _loads(cleaned.get("graph"), {})
    if not isinstance(graph, dict):
        return
    for m in graph.get("steps_meta") or []:
        if isinstance(m, dict) and m.get("skill") in mapping:
            m["skill"] = mapping[m["skill"]]
    if isinstance(graph.get("skills"), list):
        graph["skills"] = [mapping.get(s, s) for s in graph["skills"]]
    cleaned["graph"] = json.dumps(graph, ensure_ascii=False)


@router.get("/workflows")
async def list_workflows(db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(Workflow).order_by(Workflow.updated_at.desc()))).scalars().all()
    return [wf_out(r) for r in rows]


@router.post("/workflows", status_code=201)
async def create_workflow(body: WorkflowIn, db: AsyncSession = Depends(get_db)) -> dict:
    cleaned = _clean(body)
    saved_skills, mapping = await _attach_new_skills(db, body.new_skills)
    _remap_graph_skills(cleaned, mapping)
    row = Workflow(**cleaned)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    if saved_skills:
        await skills_core.sync_skill_tools(db)
    return {**wf_out(row), "saved_skills": saved_skills}


@router.put("/workflows/{workflow_id}")
async def update_workflow(workflow_id: str, body: WorkflowIn, db: AsyncSession = Depends(get_db)) -> dict:
    row = await db.get(Workflow, workflow_id)
    if row is None:
        raise HTTPException(404, "工作流不存在")
    cleaned = _clean(body)
    saved_skills, mapping = await _attach_new_skills(db, body.new_skills)
    _remap_graph_skills(cleaned, mapping)
    for k, v in cleaned.items():
        setattr(row, k, v)
    row.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(row)
    if saved_skills:
        await skills_core.sync_skill_tools(db)
    return {**wf_out(row), "saved_skills": saved_skills}


@router.delete("/workflows/{workflow_id}", status_code=204)
async def delete_workflow(workflow_id: str, db: AsyncSession = Depends(get_db)) -> None:
    row = await db.get(Workflow, workflow_id)
    if row is None:
        raise HTTPException(404, "工作流不存在")
    await db.delete(row)
    await db.commit()


# ---------------------------------------------------------------------------
# 从对话归纳工作流草稿（模型 + 规则兜底）
# ---------------------------------------------------------------------------

_DRAFT_PROMPT_HEAD = (
    "你是工作流设计助手。下面是一段已经完成的对话，请把它提炼成一个以后可以反复运行的工作流。\n"
    "只输出一个 JSON 对象，不要 Markdown 代码块，不要任何解释：\n"
    '{"name":"...","description":"...","params":["..."],"steps":["..."]}\n'
    "要求：\n"
    "1. name：不超过 20 字，动宾结构，说清产出（例：销售数据区域汇总报告）。\n"
    "2. description：一句话说明输入、做法和产出。\n"
    "3. params：把每次运行会变化的信息（文件名、部门、时间范围、主题、数量等）抽成参数，2-6 个，"
    "用中文或英文标识符；确实没有可变量就给空数组。\n"
    "4. steps：3-6 步，按执行顺序；每步一句话（不要换行），动词开头，写清这一步做什么、产出什么、"
    "必要时用什么工具（读取文件 / 写脚本 / 生成 pptx 等）；引用参数写成 {参数名}，需要默认值时写成 {参数名=默认值}。\n"
    "5. 后一步可以直接使用前一步的产出，不要重复前一步的动作；不要写「根据用户要求」这类空话，要具体可执行。\n"
)


def _conversation_rows(rows: list[Message]) -> list[Message]:
    return [m for m in rows if (m.content or "").strip()]


async def _recent_messages(db: AsyncSession, session_id: str, limit: int = 40) -> list[Message]:
    stmt = select(Message).where(Message.session_id == session_id).order_by(Message.id.desc()).limit(limit)
    rows = list((await db.execute(stmt)).scalars().all())
    return list(reversed(rows))


def _transcript(rows: list[Message], max_chars: int = 6000) -> str:
    parts: list[str] = []
    for m in rows:
        text = re.sub(r"\s+", " ", (m.content or "")).strip()
        if not text:
            continue
        who = "用户" if m.role == "user" else "助手"
        parts.append(f"{who}：{text[:600]}")
    body = "\n".join(parts)
    if len(body) <= max_chars:
        return body
    # 太长时保留最早的一句与最近的上下文，避免丢失最初目标
    head = body[:800]
    tail = body[-max(1200, max_chars - 820):]
    return head + "\n…（中间省略）…\n" + tail


def _clean_one_line(s: Any, limit: int = 500) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:limit]


def _fallback_draft(rows: list[Message], title: str) -> dict[str, Any]:
    users: list[str] = []
    for m in rows:
        if m.role != "user":
            continue
        text = _clean_one_line(m.content, 300)
        if text and text not in users:
            users.append(text)
    steps = users[-6:] or ["按对话中的做法完成一次完整任务，并说明产出"]
    params = list(scan_params(steps).keys())
    name = (title or "").strip()
    if not name or name in ("新对话", "工作流"):
        name = "我的工作流"
    return {"name": name[:120], "description": "", "params": params, "steps": steps}


def _parse_draft(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    i, j = raw.find("{"), raw.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        data = json.loads(raw[i : j + 1])
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    name = _clean_one_line(data.get("name"), 120)
    desc = _clean_one_line(data.get("description"), 500)
    steps: list[str] = []
    raw_steps = data.get("steps")
    if isinstance(raw_steps, list):
        for s in raw_steps:
            t = _clean_one_line(s, 500)
            if t:
                steps.append(t)
    steps = steps[:MAX_STEPS]
    if not name or not steps:
        return None
    params: list[str] = []
    raw_params = data.get("params")
    if isinstance(raw_params, list):
        for p in raw_params:
            p = str(p).strip().lstrip("{").rstrip("}")
            if p.endswith("}"):
                p = p[:-1].strip()
            if "=" in p:
                p = p.split("=", 1)[0].strip()
            if p and p.isidentifier() and p not in params:
                params.append(p)
    for p in scan_params(steps):
        if p not in params:
            params.append(p)
    return {"name": name, "description": desc, "params": params, "steps": steps}


async def _model_draft(db: AsyncSession, transcript: str) -> dict[str, Any] | None:
    try:
        from langchain_core.messages import HumanMessage

        from app.api.chat import _resolve_target
        from app.llm.gateway import build_chat_model

        target = await _resolve_target(db)
        if target is None:
            return None
        model = build_chat_model(target, temperature=0.2)
        res = await model.ainvoke([HumanMessage(content=_DRAFT_PROMPT_HEAD + "对话记录：\n" + transcript)])
        content = getattr(res, "content", "")
        if isinstance(content, list):
            content = "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
        return _parse_draft(str(content))
    except Exception:  # noqa: BLE001 —— 模型不可用 / 超时 / 输出不合法都回退规则归纳
        return None


@router.post("/workflows/draft")
async def draft_workflow(body: WorkflowDraftIn, db: AsyncSession = Depends(get_db)) -> dict:
    session = await db.get(ChatSession, body.session_id)
    if session is None:
        raise HTTPException(404, "对话不存在")
    rows = _conversation_rows(await _recent_messages(db, body.session_id))
    if not rows:
        raise HTTPException(400, "这个对话还没有内容，先完成一次任务再存为工作流")
    draft = await _model_draft(db, _transcript(rows))
    source = "model"
    if draft is None:
        draft = _fallback_draft(rows, session.title)
        source = "rule"
    return {**draft, "source": source}


@router.post("/workflows/{workflow_id}/run")
async def run_workflow(workflow_id: str, body: WorkflowRunIn = WorkflowRunIn(), db: AsyncSession = Depends(get_db)) -> dict:
    wf = await db.get(Workflow, workflow_id)
    if wf is None:
        raise HTTPException(404, "工作流不存在")
    data = wf_out(wf)
    steps = data["steps"]
    if not steps:
        raise HTTPException(400, "这个工作流还没有步骤，请先编辑")
    defaults: dict[str, str] = data.get("param_defaults") or {}
    values: dict[str, Any] = dict(body.params or {})
    missing: list[str] = []
    for p in data["params"]:
        if values.get(p) is None or str(values.get(p)).strip() == "":
            if p in defaults:
                values[p] = defaults[p]
            else:
                missing.append(p)
    if missing:
        raise HTTPException(400, "还缺少这些参数：" + "、".join(f"「{p}」" for p in missing))
    raw_prompts = [render_template(step, values) for step in steps]
    # 步骤引用了提示词技能时，把技能的提示词作为「参考做法」拼在步骤后面（参数已替换）
    meta = data.get("steps_meta") or []
    prompt_skills: dict[str, Skill] = {}
    ref_slugs = {_norm_slug(m.get("skill")) for m in meta if isinstance(m, dict) and m.get("skill")}
    if ref_slugs:
        rows = (await db.execute(select(Skill).where(Skill.slug.in_(ref_slugs)))).scalars().all()
        prompt_skills = {r.slug: r for r in rows if r.kind == "prompt" and (r.prompt or "").strip() and r.enabled}
    expanded: list[str] = []
    for i, text in enumerate(raw_prompts):
        ref = _norm_slug(meta[i].get("skill")) if i < len(meta) and isinstance(meta[i], dict) else ""
        row = prompt_skills.get(ref)
        if row is not None:
            body_text = render_template(row.prompt, values)
            text = f"{text}\n参考技能「{row.name}」的做法：\n{body_text}"
        expanded.append(text)
    prompts = [_wrap_step(data["name"], data["description"], data["tools"], i, len(expanded), text) for i, text in enumerate(expanded)]
    session = ChatSession(title=f"工作流：{wf.name}"[:80])
    db.add(session)
    await db.flush()
    run = WorkflowRun(
        workflow_id=wf.id,
        session_id=session.id,
        prompts=json.dumps(prompts, ensure_ascii=False),
        step_index=0,
        status="active",
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return {"run": run_out(run, wf), "session_id": session.id}


def _wrap_step(name: str, description: str, tools: list[str], idx: int, total: int, text: str) -> str:
    """给每一步套上工作流上下文，让模型知道自己在哪一步、上一步留下了什么、本步产出给谁用。

    单步工作流保持原文，不额外加壳；多步才注入抬头与衔接要求。
    """
    if total <= 1:
        return text
    lines = [f"【工作流「{name}」· 第 {idx + 1}/{total} 步】"]
    if description:
        lines.append(f"整体目标：{description}")
    if tools:
        lines.append("本流程常用工具：" + "、".join(tools) + "（按需使用，不必全部用上）")
    lines.append(f"本步任务：{text}")
    if idx == 0:
        lines.append("执行要求：按本步要求直接动手完成，产出要能被下一步直接沿用；不要提前把后面的步骤做完。")
    else:
        lines.append("执行要求：先沿用上面已完成的产出，只做本步，不要重复前面的工作。")
    if idx == total - 1:
        lines.append("这是最后一步：完成后给出整体结论与交付物（文件路径、关键数字或结论），不要留下新的待办。")
    else:
        lines.append("完成后用 1–3 句说明本步产出（文件路径 / 关键数字 / 结论）供下一步直接使用；信息不足时按现有上下文合理假设并说明，不要反问我。")
    return "\n".join(lines)


@router.get("/sessions/{session_id}/workflow-run")
async def get_session_workflow_run(session_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    run = (
        await db.execute(
            select(WorkflowRun)
            .where(WorkflowRun.session_id == session_id)
            .order_by(WorkflowRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if run is None:
        return {"run": None}
    wf = await db.get(Workflow, run.workflow_id)
    return {"run": run_out(run, wf)}


@router.post("/workflow-runs/{run_id}/advance")
async def advance_run(run_id: str, body: AdvanceIn, db: AsyncSession = Depends(get_db)) -> dict:
    run = await db.get(WorkflowRun, run_id)
    if run is None:
        raise HTTPException(404, "运行记录不存在")
    prompts = _loads(run.prompts, [])
    run.step_index = min(max(0, int(body.step_index or 0)), len(prompts))
    if run.status != "cancelled":
        run.status = "done" if run.step_index >= len(prompts) else "active"
    run.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(run)
    wf = await db.get(Workflow, run.workflow_id)
    return {"run": run_out(run, wf)}


@router.post("/workflow-runs/{run_id}/cancel")
async def cancel_run(run_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    run = await db.get(WorkflowRun, run_id)
    if run is None:
        raise HTTPException(404, "运行记录不存在")
    if run.status == "active":
        run.status = "cancelled"
        run.updated_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(run)
    wf = await db.get(Workflow, run.workflow_id)
    return {"run": run_out(run, wf)}
