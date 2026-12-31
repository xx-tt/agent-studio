"""工作流构建器：把一段已完成的对话，通过「明确任务 → 思考 → 调工具 → 检验 → 修正」的循环
沉淀为可复用工作流（含新建技能）。

循环由模型驱动的动作序列组成，每个动作只做一件事、返回可读的观察结果；
提交草稿后自动校验（参数、步骤、重复、技能与工具是否存在等），有错就把错误交回模型继续修，
最多 MAX_FIX_ROUNDS 轮。整个过程通过 SSE 流式推给前端。
"""

from __future__ import annotations

import asyncio
import difflib
import json
import re
from typing import Any, AsyncIterator

from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import skills as skills_core
from app.db.models import (
    Artifact,
    ChatSession,
    FileChange,
    Message,
    SessionMem,
    Skill,
    TaskPlan,
    ToolArchive,
)
from app.db.session import SessionLocal
from app.llm.gateway import build_chat_model

_PH = re.compile(r"\{([^\W\d]\w*)(?:=([^{}\n]*))?\}", re.UNICODE)

MAX_STEPS = 10
MAX_FIX_ROUNDS = 4
MAX_ACTIONS = 24
MAX_LLM_CALLS = 26
LLM_TIMEOUT = 90.0

ACTION_LABELS: dict[str, str] = {
    "search_messages": "回查对话",
    "read_messages": "查看对话片段",
    "list_artifacts": "查看产物与改动",
    "list_skills": "查看已有技能",
    "list_tools": "查看可用工具",
    "draft_skill": "起草新技能",
    "draft_workflow": "提交工作流草稿",
    "validate_workflow": "校验当前草稿",
    "finish": "完成构建",
}

_SYSTEM = """你是「工作流构建器」，负责把一段已经完成的对话沉淀为以后可以反复运行的工作流。
你通过「思考 → 调用一个工具 → 查看结果 → 再思考」的循环完成工作，直到调用 finish。

每次只输出一个 JSON 对象（不要 Markdown 代码块、不要解释文字）：
{"thought":"一句话说明你为什么做这一步","action":"动作名","args":{...}}

可用动作：
- search_messages {"query":"关键词 空格分隔","limit":6}：在当前对话里按关键词回查，返回命中的发言（带序号 i）。
- read_messages {"start":0,"count":6}：按序号 i 查看对话片段，用来核对细节。
- list_artifacts {}：查看本次对话的产出文件、改动过的文件、工具调用登记与工作计划。
- list_skills {}：查看已有技能。kind=prompt 的是步骤提示词模板（可被步骤用 skill 字段引用）；kind=code 的是可执行技能，以工具名 skill_<slug> 出现在可用工具里。
- list_tools {}：查看当前已开启的内置工具（名称 + 用途）。
- draft_skill {...}：新建一个技能（先暂存，用户保存工作流时一起入库）。字段：
  name、description、kind（"prompt" 或 "code"）、slug（可选，小写字母数字下划线）、
  prompt（kind=prompt：可复用的步骤提示词模板，可写 {参数}）、
  code（kind=code：Python 源码，必须定义 def run(args: dict) 并 return 结果（str 或可 JSON 序列化的值）；
        可用 json、math、re、openpyxl、pandas 等；禁止 subprocess、os.system、os.remove、shutil.rmtree、socket、ctypes 等）、
  params（[{"name":"参数名","desc":"说明","default":"默认值"}]）、tools（推荐的内置工具名）。
- draft_workflow {...}：提交工作流草稿，系统会自动校验。字段：
  name（动宾结构，说清产出，≤20 字）、description（一句话：输入 → 做法 → 产出）、
  params（[{"name","desc","default"}]，把每次会变化的文件/日期/对象/数量抽成参数；没有可变量给 []）、
  steps（[{"text":"..."}]，2-8 步，每步一句话、动词开头，写清做什么 + 用什么技能/工具 + 产出什么；
         引用参数写 {参数名}，需要默认值写 {参数名=默认值}；后一步直接使用前一步产出，不重复前一步；
         不写「根据用户要求」这类空话；需要某个技能时在步骤对象里加 "skill":"slug"，需要工具时加 "tools":["工具名"]）、
  tools（本流程用到的工具名列表，与步骤里标注的一致）。
- validate_workflow {}：重新校验当前草稿。
- finish {"summary":"一句话总结这份工作流怎么用"}：草稿通过校验后结束。

工作方法：
1. 先理解任务：用户要什么、结果是什么、哪些步骤是关键、哪些做法可以复用。
2. 需要事实就调工具，不要凭空编造工具名、文件名、参数值或技能名。
3. 优先复用已有技能和已开启工具；确实缺能力时用 draft_skill 新建——能用提示词模板解决的用 prompt，
   需要确定性计算/解析/格式转换的用 code（参数尽量给默认值，便于试运行校验）。
4. 提交 draft_workflow 后：若校验有 errors，按 errors 逐条修正（改步骤、补参数、换技能/工具、修技能代码）再提交；
   校验通过就调用 finish。最多 4 轮校验修正。
5. 全程中文；JSON 必须合法（双引号、无注释、无尾逗号）；每轮只调用一个动作。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _one_line(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _clip(value: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def _text_of(res: Any) -> str:
    content = getattr(res, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in content)
    return str(content or "")


def _parse_action(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    i, j = raw.find("{"), raw.rfind("}")
    if i < 0 or j <= i:
        return None
    data: Any = None
    try:
        data = json.loads(raw[i : j + 1])
    except Exception:  # noqa: BLE001
        try:
            data = json.loads(re.sub(r",\s*([}\]])", r"\1", raw[i : j + 1]))
        except Exception:  # noqa: BLE001
            data = None
    if not isinstance(data, dict):
        return None
    action = str(data.get("action") or "").strip()
    if action not in ACTION_LABELS:
        return None
    args = data.get("args")
    return {"thought": str(data.get("thought") or ""), "action": action, "args": args if isinstance(args, dict) else {}}


# ---------------------------------------------------------------------------
# 取证：把这次对话的档案整理出来
# ---------------------------------------------------------------------------


async def _gather(db: AsyncSession, session: ChatSession) -> dict[str, Any]:
    sid = session.id
    msgs = list(
        (await db.execute(select(Message).where(Message.session_id == sid).order_by(Message.id.asc()))).scalars().all()
    )
    msgs = [m for m in msgs if m.role in ("user", "assistant") and (m.content or "").strip()]
    arts = list(
        (await db.execute(select(Artifact).where(Artifact.session_id == sid).order_by(Artifact.created_at.asc()))).scalars().all()
    )
    changes = list(
        (await db.execute(select(FileChange).where(FileChange.session_id == sid).order_by(FileChange.id.asc()))).scalars().all()
    )
    archives = list(
        (
            await db.execute(
                select(ToolArchive).where(ToolArchive.session_id == sid).order_by(ToolArchive.created_at.asc()).limit(80)
            )
        ).scalars().all()
    )
    mem = await db.get(SessionMem, sid)
    plan = (
        await db.execute(select(TaskPlan).where(TaskPlan.session_id == sid).order_by(TaskPlan.created_at.desc()).limit(1))
    ).scalar_one_or_none()
    return {
        "session": session,
        "messages": [{"i": idx, "role": m.role, "content": m.content or ""} for idx, m in enumerate(msgs)],
        "artifacts": arts,
        "changes": changes,
        "archives": archives,
        "mem": mem,
        "plan": plan,
    }


def _evidence_text(ev: dict[str, Any]) -> str:
    session = ev["session"]
    msgs: list[dict[str, Any]] = ev["messages"]
    lines = [f"会话标题：{_clip(session.title, 80)}", f"对话消息数：{len(msgs)}"]
    users: list[str] = []
    for m in msgs:
        if m["role"] == "user":
            t = _clip(m["content"], 200)
            if t and t not in users:
                users.append(t)
    if users:
        lines.append("用户诉求（按先后）：")
        for t in users[:8]:
            lines.append(f"- {t}")
    assts = [m for m in msgs if m["role"] == "assistant"]
    if assts:
        lines.append("助手结论（最近几条）：")
        for m in assts[-3:]:
            lines.append(f"- {_clip(m['content'], 320)}")
    plan = ev.get("plan")
    if plan is not None:
        steps = _json_loads(plan.steps, [])
        if steps:
            lines.append(f"工作计划（{plan.status}）：{_clip(plan.goal, 80)}")
            for s in steps[:10]:
                if isinstance(s, dict):
                    lines.append(f"- [{s.get('status') or 'todo'}] {_clip(s.get('text'), 120)}")
                else:
                    lines.append(f"- {_clip(s, 120)}")
    mem = ev.get("mem")
    if mem is not None and (mem.goal or mem.steps not in ("", "[]")):
        lines.append(f"工作记忆目标：{_clip(mem.goal, 160)}")
        for s in _json_loads(mem.steps, [])[:8]:
            lines.append(f"- 已做：{_clip(s, 120)}")
    arts = ev.get("artifacts") or []
    if arts:
        lines.append("产出文件：")
        for a in arts[-12:]:
            lines.append(f"- [{a.kind}] {_clip(a.title, 60)}（{_clip(a.path, 120)}）")
    changes = ev.get("changes") or []
    if changes:
        seen: set[str] = set()
        lines.append("改动过的文件：")
        for c in changes[-15:]:
            p = _clip(c.path, 120)
            if p and p not in seen:
                seen.add(p)
                lines.append(f"- {c.kind or '写入'} {p}（{c.tool or ''}）")
    archives = ev.get("archives") or []
    if archives:
        lines.append("工具调用登记：")
        for a in archives[:20]:
            lines.append(f"- {a.tool}：{_clip(a.label or a.content, 90)}")
    text = "\n".join(lines)
    if len(text) > 4200:
        text = text[:4200] + "\n…（档案过长已截断，细节用 search_messages / read_messages 回查）"
    return text


def _json_loads(raw: Any, default: Any) -> Any:
    try:
        val = json.loads(raw or "null")
        return val if val is not None else default
    except Exception:  # noqa: BLE001
        return default


# ---------------------------------------------------------------------------
# 草稿规整与校验
# ---------------------------------------------------------------------------


def _normalize_draft(raw: Any, state: dict[str, Any]) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    name = _one_line(raw.get("name"), 60)
    desc = _one_line(raw.get("description"), 500)
    params = skills_core.normalize_params(raw.get("params"))
    steps: list[dict[str, Any]] = []
    raw_steps = raw.get("steps")
    if isinstance(raw_steps, list):
        for it in raw_steps[:14]:
            if isinstance(it, str):
                text, skill, tools = it, "", []
            elif isinstance(it, dict):
                text = _one_line(it.get("text") or it.get("step") or it.get("task") or it.get("title"), 600)
                skill = str(it.get("skill") or "").strip()
                if skill.startswith(skills_core.SKILL_TOOL_PREFIX):
                    skill = skill[len(skills_core.SKILL_TOOL_PREFIX) :]
                skill = skill[:48]
                tools = [str(t).strip() for t in (it.get("tools") or []) if str(t).strip()][:10]
            else:
                continue
            if not text:
                continue
            steps.append({"text": text, "skill": skill, "tools": tools})
    defaults = {p["name"]: p["default"] for p in params if p.get("default")}
    if defaults:

        def _repl(m: re.Match) -> str:
            key, dv = m.group(1), m.group(2)
            if dv is None and defaults.get(key):
                return "{" + key + "=" + defaults[key] + "}"
            return m.group(0)

        for st in steps:
            st["text"] = _PH.sub(_repl, st["text"])
    # 文本里出现但 params 没列的占位符自动补成参数；文本里带默认值的同步回 params
    by_name = {p["name"]: p for p in params}
    for st in steps:
        for m in _PH.finditer(st["text"]):
            key, dv = m.group(1), m.group(2)
            if key not in by_name:
                p = {"name": key, "desc": "", "default": dv or ""}
                params.append(p)
                by_name[key] = p
            elif dv and not by_name[key].get("default"):
                by_name[key]["default"] = dv
    used = {m.group(1) for st in steps for m in _PH.finditer(st["text"])}
    params = [p for p in params if p["name"] in used]
    tools: list[str] = []
    for t in list(raw.get("tools") or []) + [t for st in steps for t in st["tools"]]:
        t = str(t).strip()
        if t and t not in tools:
            tools.append(t)
    return {"name": name, "description": desc, "params": params, "steps": steps, "tools": tools}


def validate_draft(draft: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """静态校验：步骤数量与质量、参数一致性、重复步骤、技能/工具引用是否真实存在。"""
    errors: list[str] = []
    warnings: list[str] = []
    name = (draft.get("name") or "").strip()
    if not name:
        errors.append("缺少工作流名称 name")
    elif len(name) > 36:
        warnings.append("名称偏长（建议 20 字以内）")
    desc = (draft.get("description") or "").strip()
    if len(desc) < 6:
        warnings.append("description 太短，建议一句话说清「输入 → 做法 → 产出」")
    steps: list[dict[str, Any]] = draft.get("steps") or []
    if len(steps) < 2:
        errors.append("至少需要 2 个步骤（一步就能完成的小事不必存成工作流）")
    if len(steps) > MAX_STEPS:
        errors.append(f"步骤最多 {MAX_STEPS} 个，请合并")
    params = draft.get("params") or []
    pnames = {p["name"] for p in params}
    used_ph: set[str] = set()
    skill_by_slug = {s["slug"]: s for s in state["skills"]}
    staged_by_slug = {s["slug"]: s for s in state["staged"]}
    all_tools: set[str] = set(state["all_tools"])
    enabled = set(state["enabled_tools"])
    skill_tool_state: dict[str, bool] = {}
    for rec in list(skill_by_slug.values()) + list(staged_by_slug.values()):
        if rec.get("kind") == "code":
            tname = skills_core.skill_tool_name(rec["slug"])
            all_tools.add(tname)
            skill_tool_state[tname] = bool(rec.get("enabled", True))
    for idx, st in enumerate(steps, 1):
        text = st.get("text") or ""
        if "\n" in text:
            errors.append(f"第 {idx} 步包含换行，请写成一句话")
        if len(text) < 10:
            errors.append(f"第 {idx} 步太短，写清做什么、产出什么")
        elif len(text) > 600:
            errors.append(f"第 {idx} 步过长（{len(text)} 字），精简到 600 字内")
        for bad in ("根据用户要求", "按用户要求", "根据需求", "根据对话", "完成用户任务"):
            if bad in text:
                errors.append(f"第 {idx} 步有空话「{bad}」，改成具体动作")
        for m in _PH.finditer(text):
            used_ph.add(m.group(1))
        slug = st.get("skill") or ""
        if slug and slug not in skill_by_slug and slug not in staged_by_slug:
            available = list(skill_by_slug)[:6] + list(staged_by_slug)[:6]
            errors.append(
                f"第 {idx} 步引用了不存在的技能「{slug}」；"
                + (f"可用技能：{', '.join(available)}" if available else "目前还没有技能，请先用 draft_skill 新建")
            )
        rec = skill_by_slug.get(slug) or staged_by_slug.get(slug)
        if rec and rec.get("kind") == "code":
            tool = skills_core.skill_tool_name(slug)
            if tool not in (st.get("tools") or []):
                st["tools"] = list(st.get("tools") or []) + [tool]
                if tool not in draft["tools"]:
                    draft["tools"].append(tool)
            all_tools.add(tool)
        if rec and rec.get("kind") == "prompt":
            for key in {m.group(1) for m in _PH.finditer(rec.get("prompt") or "")}:
                if key not in pnames:
                    warnings.append(f"第 {idx} 步引用的技能「{rec['name']}」含占位符 {{{key}}}，工作流参数里没有它（运行时按原样保留）")
        for t in st.get("tools") or []:
            if t not in all_tools:
                errors.append(f"第 {idx} 步引用了不存在的工具「{t}」")
            elif t in skill_tool_state:
                if not skill_tool_state[t]:
                    warnings.append(f"第 {idx} 步的工具「{t}」对应的技能已关闭，运行前需要在「技能」页打开")
            elif t not in enabled:
                warnings.append(f"第 {idx} 步的工具「{t}」当前处于关闭状态，运行前需要在「工具」页打开")
    for ph in sorted(used_ph):
        if ph not in pnames:
            errors.append(f"步骤里用了 {{{ph}}} 但 params 里没有定义这个参数")
    for p in pnames:
        if p not in used_ph:
            warnings.append(f"参数「{p}」没有出现在任何步骤文本里，可以删除")
    for i in range(len(steps)):
        for j in range(i + 1, len(steps)):
            a, b = steps[i].get("text") or "", steps[j].get("text") or ""
            if difflib.SequenceMatcher(None, a, b).ratio() > 0.86:
                errors.append(f"第 {i + 1} 步与第 {j + 1} 步高度重复，请合并或改写")
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def _fallback_draft(state: dict[str, Any]) -> dict[str, Any]:
    users: list[str] = []
    for m in state["ev"]["messages"]:
        if m["role"] != "user":
            continue
        t = _one_line(m["content"], 300)
        if t and t not in users:
            users.append(t)
    steps = users[-5:] or ["按对话里的做法完成一次任务，并说明产出"]
    title = _one_line(state["ev"]["session"].title, 40)
    if not title or title in ("新对话", "工作流"):
        title = "我的工作流"
    return _normalize_draft({"name": title, "description": "", "steps": [{"text": s} for s in steps]}, state)


# ---------------------------------------------------------------------------
# 动作执行
# ---------------------------------------------------------------------------


async def _exec_action(
    state: dict[str, Any], action: str, args: dict[str, Any]
) -> tuple[dict[str, Any], bool, str]:
    """执行一个动作，返回 (给模型的观察对象, 是否成功, 给人看的摘要)。"""
    ev = state["ev"]
    if action == "search_messages":
        query = str(args.get("query") or "").strip()
        try:
            limit = min(max(int(args.get("limit") or 6), 1), 12)
        except Exception:  # noqa: BLE001
            limit = 6
        terms = [t for t in re.split(r"[\s,，、]+", query) if t]
        if not terms:
            return {"ok": False, "error": "query 不能为空，用关键词搜索"}, False, "关键词为空"
        scored: list[tuple[int, dict[str, Any]]] = []
        for m in ev["messages"]:
            score = sum((m["content"] or "").lower().count(t.lower()) for t in terms)
            if score:
                scored.append((score, m))
        scored.sort(key=lambda x: (-x[0], -x[1]["i"]))
        hits = [{"i": m["i"], "role": m["role"], "excerpt": _clip(m["content"], 260)} for _, m in scored[:limit]]
        if not hits:
            return {"ok": True, "hits": [], "note": "没有命中，换个关键词，或用 read_messages 按序号查看"}, True, f"「{_clip(query, 20)}」没有命中"
        return {"ok": True, "hits": hits}, True, f"「{_clip(query, 20)}」命中 {len(hits)} 条"

    if action == "read_messages":
        n = len(ev["messages"])
        try:
            start = int(args.get("start") or 0)
            count = min(max(int(args.get("count") or 6), 1), 12)
        except Exception:  # noqa: BLE001
            start, count = 0, 6
        start = max(0, min(start, max(0, n - 1)))
        rows = ev["messages"][start : start + count]
        payload = {
            "ok": True,
            "total": n,
            "range": [start, start + len(rows) - 1] if rows else [],
            "messages": [{"i": m["i"], "role": m["role"], "content": _clip(m["content"], 420)} for m in rows],
        }
        return payload, True, f"查看第 {start}–{start + max(0, len(rows) - 1)} 条（共 {n} 条）"

    if action == "list_artifacts":
        payload = {
            "ok": True,
            "artifacts": [{"kind": a.kind, "title": _clip(a.title, 60), "path": _clip(a.path, 140)} for a in ev["artifacts"][-15:]],
            "files_changed": [
                {"kind": c.kind, "path": _clip(c.path, 140), "tool": c.tool} for c in ev["changes"][-20:]
            ],
            "tool_calls": [{"tool": a.tool, "label": _clip(a.label or a.content, 80)} for a in ev["archives"][-20:]],
            "plan": _json_loads(ev["plan"].steps, [])[:10] if ev.get("plan") is not None else [],
        }
        return payload, True, f"{len(ev['artifacts'])} 个产物、{len(ev['changes'])} 次文件改动"

    if action == "list_skills":
        rows = [
            {
                "slug": s["slug"],
                "name": s["name"],
                "kind": s["kind"],
                "description": _clip(s["description"], 120),
                "params": [p["name"] for p in s.get("param_specs") or []],
                "tool": s.get("tool") or "",
                "prompt": _clip(s.get("prompt"), 400) if s["kind"] == "prompt" else "",
            }
            for s in state["skills"]
        ]
        return {
            "ok": True,
            "skills": rows,
            "note": "prompt 技能在步骤里用 skill 字段引用；code 技能以工具名 skill_<slug> 出现在可用工具里",
        }, True, f"已有 {len(rows)} 个技能"

    if action == "list_tools":
        from app.tools.base import all_specs, get_spec

        enabled_rows = []
        disabled_rows = []
        for name in state["all_tools"]:
            spec = get_spec(name)
            if spec is None:
                continue
            row = {"name": name, "use": _clip(spec.description, 80)}
            (enabled_rows if name in state["enabled_tools"] else disabled_rows).append(row)
        enabled_rows.sort(key=lambda r: r["name"])
        disabled_rows.sort(key=lambda r: r["name"])
        _ = all_specs
        return {"ok": True, "enabled": enabled_rows, "disabled": [r["name"] for r in disabled_rows]}, True, (
            f"已开启 {len(enabled_rows)} 个工具"
        )

    if action == "draft_skill":
        raw = dict(args or {})
        payload = {
            "name": raw.get("name"),
            "description": raw.get("description"),
            "kind": raw.get("kind") or "prompt",
            "prompt": raw.get("prompt") or "",
            "code": raw.get("code") or "",
            "params": raw.get("params"),
            "tools": raw.get("tools"),
            "slug": raw.get("slug") or "",
        }
        cleaned, errors = skills_core.clean_payload(payload)
        if errors:
            return {"ok": False, "errors": errors, "note": "按 errors 修正后重新 draft_skill"}, False, "技能不合法：" + errors[0]
        taken = {s["slug"] for s in state["skills"]} | {s["slug"] for s in state["staged"]}
        slug = cleaned["slug"]
        n = 2
        while slug in taken:
            slug = f"{slug[:24]}_{n}"
            n += 1
        cleaned["slug"] = slug
        smoke: Any = None
        if cleaned["kind"] == "code":
            params = skills_core.normalize_params(cleaned["params"])
            if all(p["default"] for p in params):
                demo = {p["name"]: p["default"] for p in params}
                res = await skills_core.run_skill_code(cleaned["code"], demo, timeout=10)
                if not res.get("ok"):
                    tb = [ln for ln in (res.get("traceback") or "").strip().splitlines() if ln.strip()]
                    detail = res.get("error") or ""
                    if tb:
                        detail += f"（{tb[-1][:160]}）"
                    return {
                        "ok": False,
                        "errors": [f"技能代码试运行失败（用默认参数 {demo}）：{detail}"],
                        "note": "修改代码或补上默认值后重新 draft_skill；所有参数都有默认值时系统会自动试跑",
                    }, False, "技能试运行失败：" + _clip(res.get("error"), 60)
                smoke = _clip(json.dumps(res.get("result"), ensure_ascii=False, default=str), 200)
            else:
                smoke = "（有参数没有默认值，跳过试运行）"
        state["staged"].append({
            **cleaned,
            "params": skills_core.normalize_params(cleaned["params"]),
            "tools": _json_loads(cleaned["tools"], []),
        })
        return {
            "ok": True,
            "slug": slug,
            "name": cleaned["name"],
            "kind": cleaned["kind"],
            "tool": skills_core.skill_tool_name(slug) if cleaned["kind"] == "code" else "",
            "smoke_result": smoke,
            "note": "技能已暂存（用户保存工作流时一起入库）；步骤里用 skill 字段引用这个 slug",
        }, True, f"「{cleaned['name']}」({cleaned['kind']}) slug={slug}"

    if action in ("draft_workflow", "validate_workflow"):
        if action == "draft_workflow" or state.get("draft") is None:
            state["draft"] = _normalize_draft(args, state)
        draft = state["draft"]
        val = validate_draft(draft, state)
        state["validation"] = val
        if not val["ok"]:
            state["fix_rounds"] += 1
            first = val["errors"][0] if val["errors"] else ""
            summary = f"未通过校验（第 {state['fix_rounds']}/{MAX_FIX_ROUNDS} 轮）：{len(val['errors'])} 个问题，如：{first}"
        else:
            summary = f"通过校验：{len(draft['steps'])} 步、{len(draft['params'])} 个参数"
        obs = {
            "ok": val["ok"],
            "errors": val["errors"],
            "warnings": val["warnings"],
            "round": state["fix_rounds"],
            "max_rounds": MAX_FIX_ROUNDS,
            "draft_steps": [s["text"] for s in draft["steps"]],
            "note": "校验通过，可以调用 finish 结束" if val["ok"] else "按 errors 逐条修正后重新提交 draft_workflow",
        }
        return obs, val["ok"], summary

    if action == "finish":
        if state.get("draft") is None:
            return {"ok": False, "error": "还没有提交工作流草稿，请先调用 draft_workflow"}, False, "尚未提交草稿"
        val = state.get("validation") or validate_draft(state["draft"], state)
        state["validation"] = val
        if not val.get("ok"):
            return {
                "ok": False,
                "error": "当前草稿未通过校验，修正后再 finish",
                "errors": val.get("errors", []),
            }, False, "草稿未通过校验，不能 finish"
        state["finished"] = True
        state["finish_summary"] = _one_line(args.get("summary"), 200)
        return {"ok": True, "note": "构建完成"}, True, state["finish_summary"] or "构建完成"

    return {"ok": False, "error": f"未知动作 {action}"}, False, "未知动作"


def _args_summary(action: str, args: dict[str, Any]) -> str:
    if action == "search_messages":
        return f"关键词「{_clip(args.get('query'), 24)}」"
    if action == "read_messages":
        return f"从第 {args.get('start', 0)} 条起看 {args.get('count', 6)} 条"
    if action == "draft_skill":
        return f"「{_clip(args.get('name'), 24)}」({args.get('kind') or 'prompt'})"
    if action == "draft_workflow":
        steps = args.get("steps") if isinstance(args.get("steps"), list) else []
        return f"「{_clip(args.get('name'), 24)}」{len(steps)} 步"
    if action == "finish":
        return _clip(args.get("summary"), 60)
    return ""


def _state_message(state: dict[str, Any], round_no: int) -> str:
    lines = [
        f"循环轮次 R{round_no}（已用 {state['actions']}/{MAX_ACTIONS} 次动作，校验修正 {state['fix_rounds']}/{MAX_FIX_ROUNDS} 轮）",
        "【任务档案】",
        state["evidence"],
        "【已有技能】",
    ]
    if state["skills"]:
        for s in state["skills"]:
            extra = f" 参数 {[p['name'] for p in s.get('param_specs') or []]}" if s.get("param_specs") else ""
            lines.append(f"- ({s['slug']}) {s['name']} [{s['kind']}]：{_clip(s['description'], 90)}{extra}")
    else:
        lines.append("- （暂无技能，可按需用 draft_skill 新建）")
    if state["staged"]:
        lines.append("【本次暂存的新技能】（保存工作流时一起入库）")
        for s in state["staged"]:
            lines.append(f"- ({s['slug']}) {s['name']} [{s['kind']}]：{_clip(s['description'], 80)}")
    lines.append("【可用工具（已开启）】")
    lines.append("、".join(state["enabled_tools"]) or "（无）")
    draft = state.get("draft")
    if draft:
        lines.append("【当前草稿】")
        lines.append(f"名称：{draft.get('name') or '（空）'}")
        lines.append(f"说明：{draft.get('description') or '（空）'}")
        if draft.get("params"):
            lines.append("参数：" + "；".join(f"{{{p['name']}}}" + (f" 默认={p['default']}" if p.get("default") else "") + (f"（{p['desc']}）" if p.get("desc") else "") for p in draft["params"]))
        for i, st in enumerate(draft.get("steps") or [], 1):
            extra = []
            if st.get("skill"):
                extra.append(f"skill={st['skill']}")
            if st.get("tools"):
                extra.append("tools=" + ",".join(st["tools"]))
            lines.append(f"{i}. {st['text']}" + (f" [{'; '.join(extra)}]" if extra else ""))
        if draft.get("tools"):
            lines.append("工具：" + "、".join(draft["tools"]))
    val = state.get("validation")
    if val:
        lines.append("【最近校验】" + ("通过" if val.get("ok") else "未通过"))
        for e in (val.get("errors") or [])[:10]:
            lines.append(f"- 错误：{e}")
        for w in (val.get("warnings") or [])[:6]:
            lines.append(f"- 提醒：{w}")
    if state["notes"]:
        lines.append("【最近动作记录】")
        lines.extend(state["notes"][-8:])
    lines.append("请输出下一步动作 JSON。")
    text = "\n".join(lines)
    if len(text) > 9000:
        text = text[:9000] + "\n…（状态过长已截断）"
    return text


# ---------------------------------------------------------------------------
# 主循环
# ---------------------------------------------------------------------------


async def build_workflow_stream(session_id: str) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """流式构建工作流：yield (event, data)。事件：phase/thought/tool_call/tool_result/check/staged_skill/done/error。"""
    async with SessionLocal() as db:
        session = await db.get(ChatSession, session_id)
        if session is None:
            yield ("error", {"message": "对话不存在"})
            yield ("done", {"ok": False})
            return
        yield ("phase", {"text": "读取这次对话的任务、要求、结果与关键步骤"})
        ev = await _gather(db, session)
        if not ev["messages"]:
            yield ("error", {"message": "这个对话还没有内容，先完成一次任务再存为工作流"})
            yield ("done", {"ok": False})
            return

        from app.api.chat import _resolve_target
        from app.api.tools import enabled_tool_names
        from app.tools.base import all_specs

        skill_rows = await skills_core.sync_skill_tools(db)
        state: dict[str, Any] = {
            "ev": ev,
            "evidence": _evidence_text(ev),
            "skills": [skills_core.skill_out(r) for r in skill_rows],
            "staged": [],
            "draft": None,
            "validation": None,
            "fix_rounds": 0,
            "actions": 0,
            "notes": [],
            "finished": False,
            "finish_summary": "",
            "enabled_tools": await enabled_tool_names(db),
            "all_tools": [s.name for s in all_specs()],
        }

        target = await _resolve_target(db)
        if target is None:
            draft = _fallback_draft(state)
            val = validate_draft(draft, state)
            yield ("phase", {"text": "模型暂未配置，已按对话内容整理出基础草稿"})
            yield ("done", {
                "ok": True,
                "draft": draft,
                "new_skills": [],
                "validation": val,
                "source": "rule",
                "rounds": 0,
                "actions": 0,
                "summary": "",
            })
            return

        try:
            model = build_chat_model(target, temperature=0.2)
        except Exception as exc:  # noqa: BLE001
            yield ("error", {"message": f"模型初始化失败：{_clip(exc, 120)}"})
            draft = _fallback_draft(state)
            yield ("done", {
                "ok": True,
                "draft": draft,
                "new_skills": [],
                "validation": validate_draft(draft, state),
                "source": "rule",
                "rounds": 0,
                "actions": 0,
                "summary": "",
            })
            return

        round_no = 1
        malformed = 0
        while round_no <= MAX_LLM_CALLS:
            if state["actions"] >= MAX_ACTIONS:
                yield ("phase", {"text": f"已达到最多 {MAX_ACTIONS} 次动作，结束循环"})
                break
            yield ("phase", {"text": f"第 {round_no} 轮：思考下一步"})
            message = _state_message(state, round_no)
            try:
                res = await asyncio.wait_for(
                    model.ainvoke([SystemMessage(content=_SYSTEM), HumanMessage(content=message)]),
                    timeout=LLM_TIMEOUT,
                )
                text = _text_of(res)
            except Exception as exc:  # noqa: BLE001
                yield ("error", {"message": f"模型调用失败：{_clip(exc, 160)}"})
                break
            act = _parse_action(text)
            if act is None:
                malformed += 1
                yield ("thought", {"text": _clip(text, 140)})
                yield ("tool_result", {"name": "解析", "label": "解析动作", "ok": False, "summary": "模型输出不是合法动作 JSON，已要求重试"})
                state["notes"].append(
                    f"第{round_no}轮：输出不是合法动作 JSON。请只输出一个 JSON："
                    '{"thought":"...","action":"动作名","args":{...}}'
                )
                round_no += 1
                if malformed >= 2:
                    break
                continue
            malformed = 0
            action = act["action"]
            args = act["args"]
            thought = _clip(act.get("thought"), 240)
            if thought:
                yield ("thought", {"text": thought})
            label = ACTION_LABELS.get(action, action)
            yield ("tool_call", {"name": action, "label": label, "summary": _args_summary(action, args)})
            obs, ok_flag, summary = await _exec_action(state, action, args)
            state["actions"] += 1
            yield ("tool_result", {"name": action, "label": label, "ok": ok_flag, "summary": summary})
            if action == "draft_skill" and ok_flag and state["staged"]:
                yield ("staged_skill", {"skill": state["staged"][-1]})
            if action in ("draft_workflow", "validate_workflow"):
                val = state.get("validation") or {}
                yield ("check", {
                    "ok": bool(val.get("ok")),
                    "errors": val.get("errors", []),
                    "warnings": val.get("warnings", []),
                    "round": state["fix_rounds"],
                    "max_rounds": MAX_FIX_ROUNDS,
                })
                if not val.get("ok") and state["fix_rounds"] >= MAX_FIX_ROUNDS:
                    yield ("phase", {"text": f"已完成 {MAX_FIX_ROUNDS} 轮校验修正，保留当前草稿"})
                    state["notes"].append("已达到最大校验修正轮数")
                    break
            state["notes"].append(f"第{round_no}轮 {action} → {summary}")
            round_no += 1
            if state["finished"]:
                break

        draft = state.get("draft")
        source = "model"
        if draft is None:
            draft = _fallback_draft(state)
            source = "rule"
        val = state.get("validation") or validate_draft(draft, state)
        yield ("done", {
            "ok": True,
            "draft": draft,
            "new_skills": state["staged"],
            "validation": val,
            "source": source,
            "rounds": state["fix_rounds"],
            "actions": state["actions"],
            "summary": state.get("finish_summary", ""),
        })
