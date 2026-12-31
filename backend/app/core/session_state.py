"""会话工作记忆、长期记忆、任务计划的状态存取。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.core import governance
from app.db.models import Memory, SessionMem, TaskPlan
from app.db.session import SessionLocal

STEP_CAP = 40
ARTIFACT_CAP = 30


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 会话工作记忆
# ---------------------------------------------------------------------------


async def _get_or_create_mem(db, session_id: str) -> SessionMem:
    row = await db.get(SessionMem, session_id)
    if row is None:
        row = SessionMem(session_id=session_id, goal="", steps="[]", artifacts="[]")
        db.add(row)
        await db.flush()
    return row


def _loads_list(raw: str) -> list:
    try:
        val = json.loads(raw or "[]")
        return val if isinstance(val, list) else []
    except Exception:  # noqa: BLE001
        return []


async def record_step(session_id: str, tool: str, summary: str) -> None:
    if not session_id or not summary:
        return
    try:
        async with SessionLocal() as db:
            row = await _get_or_create_mem(db, session_id)
            steps = _loads_list(row.steps)
            steps.append({"t": _now_iso(), "tool": tool, "summary": summary[:300]})
            row.steps = json.dumps(steps[-STEP_CAP:], ensure_ascii=False)
            row.updated_at = datetime.now(timezone.utc)
            await db.commit()
    except Exception:  # noqa: BLE001
        pass


async def record_artifact(session_id: str, path: str, kind: str = "file", title: str = "") -> None:
    if not session_id or not path:
        return
    try:
        async with SessionLocal() as db:
            row = await _get_or_create_mem(db, session_id)
            arts = [a for a in _loads_list(row.artifacts) if isinstance(a, dict) and a.get("path") != path]
            arts.append({"path": path, "kind": kind, "title": title or path, "t": _now_iso()})
            row.artifacts = json.dumps(arts[-ARTIFACT_CAP:], ensure_ascii=False)
            row.updated_at = datetime.now(timezone.utc)
            await db.commit()
    except Exception:  # noqa: BLE001
        pass


async def set_goal(session_id: str, goal: str) -> None:
    if not session_id:
        return
    async with SessionLocal() as db:
        row = await _get_or_create_mem(db, session_id)
        row.goal = goal[:1000]
        row.updated_at = datetime.now(timezone.utc)
        await db.commit()


async def get_memory(session_id: str) -> dict[str, Any]:
    async with SessionLocal() as db:
        row = await db.get(SessionMem, session_id)
        if row is None:
            return {"goal": "", "steps": [], "artifacts": [], "updated_at": None}
        return {
            "goal": row.goal,
            "steps": _loads_list(row.steps),
            "artifacts": _loads_list(row.artifacts),
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }


def memory_block(mem: dict[str, Any], plan: dict[str, Any] | None = None) -> str:
    """把工作记忆整理成给模型看的提示词片段；为空时返回空串。"""
    parts: list[str] = []
    goal = (mem.get("goal") or "").strip()
    if goal:
        parts.append(f"当前任务目标：{goal}")
    if plan and plan.get("steps"):
        lines = []
        for i, st in enumerate(plan["steps"], 1):
            mark = {"done": "✓", "doing": "▶", "failed": "✗", "skipped": "–", "revised": "↻"}.get(st.get("status", "pending"), "○")
            note = f"（{st.get('note')}）" if st.get("note") else ""
            tool_hint = f"（步骤指定工具：{st.get('tool')}）" if st.get("tool") else ""
            lines.append(f"  {i}. [{mark}] {st.get('text', '')}{tool_hint}{note}")
        parts.append(f"任务计划「{plan.get('goal', '')}」（{plan.get('status', 'active')}）：\n" + "\n".join(lines))
    steps = [s for s in (mem.get("steps") or []) if isinstance(s, dict)]
    if steps:
        lines = [f"- [{s.get('tool', '')}] {s.get('summary', '')}" for s in steps[-10:]]
        parts.append("最近已完成的工具步骤：\n" + "\n".join(lines))
    arts = [a for a in (mem.get("artifacts") or []) if isinstance(a, dict)]
    if arts:
        lines = [f"- {a.get('path', '')}（{a.get('kind', 'file')}）" for a in arts[-10:]]
        parts.append("已产生的文件/产物（相对工作区）：\n" + "\n".join(lines))
    if not parts:
        return ""
    return "【会话工作记忆（跨轮保留，系统自动维护）】\n" + "\n".join(parts) + "\n不要重复已经完成的步骤；需要中间产物时先用它，不必重新生成。"


# ---------------------------------------------------------------------------
# 长期记忆
# ---------------------------------------------------------------------------


def memory_out(row: Memory) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "content": row.content,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def list_memories() -> list[dict[str, Any]]:
    async with SessionLocal() as db:
        rows = (await db.execute(select(Memory).order_by(Memory.id.asc()))).scalars().all()
        return [memory_out(r) for r in rows]


async def remember(content: str, kind: str = "preference") -> Memory:
    content = " ".join(content.split()).strip()
    async with SessionLocal() as db:
        rows = (await db.execute(select(Memory))).scalars().all()
        for r in rows:
            if r.content == content:
                r.kind = kind or r.kind
                r.updated_at = datetime.now(timezone.utc)
                await db.commit()
                await db.refresh(r)
                return r
        row = Memory(kind=kind or "preference", content=content)
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return row


async def delete_memory(memory_id: int) -> bool:
    async with SessionLocal() as db:
        row = await db.get(Memory, memory_id)
        if row is None:
            return False
        await db.delete(row)
        await db.commit()
        return True


async def memories_block() -> str:
    rows = await list_memories()
    if not rows:
        return ""
    lines = [f"- {r['content']}" for r in rows[-30:]]
    return "【长期记忆（用户偏好与稳定事实）】\n" + "\n".join(lines) + "\n如果与当前请求冲突，以用户当前说法为准。"


# ---------------------------------------------------------------------------
# 任务计划
# ---------------------------------------------------------------------------


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:  # noqa: BLE001
        return None


def plan_out(row: TaskPlan) -> dict[str, Any]:
    try:
        steps = json.loads(row.steps or "[]")
    except Exception:  # noqa: BLE001
        steps = []
    fac = governance.current_factor()
    est_lo = est_hi = 0
    base_lo = base_hi = 0
    cleaned: list[dict[str, Any]] = []
    for s in steps:
        if not isinstance(s, dict):
            continue
        b_lo, b_hi = governance.estimate_step_seconds(str(s.get("text", "")))
        base_lo += b_lo
        base_hi += b_hi
        lo = max(5, int(round(b_lo * fac / 5.0) * 5))
        hi = max(lo + 5, int(round(b_hi * fac / 5.0) * 5))
        est_lo += lo
        est_hi += hi
        item = dict(s)
        item["est_lo"] = lo
        item["est_hi"] = hi
        cleaned.append(item)
    now = datetime.now(timezone.utc)
    created = _parse_iso(row.created_at) or now
    updated = _parse_iso(row.updated_at) or created
    active_t0 = [t for t in (_parse_iso(s.get("t0")) for s in cleaned) if t is not None]
    if row.status in ("done", "failed"):
        elapsed = max(0, int((updated - created).total_seconds()))
    elif active_t0:
        elapsed = max(0, int((now - min(active_t0)).total_seconds()))
    else:
        elapsed = max(0, int((now - created).total_seconds()))
    return {
        "id": row.id,
        "session_id": row.session_id,
        "goal": row.goal,
        "steps": cleaned,
        "status": row.status,
        "estimate": {
            "lo": est_lo,
            "hi": est_hi,
            "text": governance.fmt_seconds_range(est_lo, est_hi),
            "estimated": True,
            "factor": round(fac, 2),
            "base_lo": base_lo,
            "base_hi": base_hi,
        },
        "elapsed_seconds": elapsed,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _normalize_steps(steps: list) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for s in steps:
        if isinstance(s, str) and s.strip():
            out.append({"text": s.strip(), "status": "pending", "note": ""})
        elif isinstance(s, dict) and str(s.get("text") or "").strip():
            item = {
                "text": str(s["text"]).strip(),
                "status": s.get("status", "pending") if s.get("status") in ("pending", "doing", "done", "failed", "skipped", "revised") else "pending",
                "note": str(s.get("note", "")),
            }
            tool = str(s.get("tool") or "").strip()
            if tool:
                item["tool"] = tool[:40]
            for key in ("t0", "t1"):
                if s.get(key):
                    item[key] = s[key]
            out.append(item)
    return out


async def create_plan(session_id: str, goal: str, steps: list) -> dict[str, Any]:
    await governance.refresh_factor()
    now = datetime.now(timezone.utc)
    async with SessionLocal() as db:
        old = (
            await db.execute(
                select(TaskPlan).where(TaskPlan.session_id == session_id, TaskPlan.status == "active")
            )
        ).scalars().all()
        for o in old:
            o.status = "abandoned"
        row = TaskPlan(
            session_id=session_id,
            goal=goal[:1000],
            steps=json.dumps(_normalize_steps(steps), ensure_ascii=False),
            status="active",
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return plan_out(row)


async def get_active_plan(session_id: str) -> dict[str, Any] | None:
    await governance.refresh_factor()
    async with SessionLocal() as db:
        rows = (
            await db.execute(
                select(TaskPlan)
                .where(TaskPlan.session_id == session_id)
                .order_by(TaskPlan.created_at.desc())
            )
        ).scalars().all()
        for r in rows:
            if r.status != "abandoned":
                return plan_out(r)
        return None


async def get_plan(plan_id: str) -> dict[str, Any] | None:
    async with SessionLocal() as db:
        row = await db.get(TaskPlan, plan_id)
        return plan_out(row) if row else None


async def update_plan(
    plan_id: str,
    *,
    step_index: int,
    status: str,
    note: str = "",
    revise: list | None = None,
    goal: str | None = None,
) -> dict[str, Any]:
    await governance.refresh_factor()
    now = datetime.now(timezone.utc)
    prev_status = ""
    async with SessionLocal() as db:
        row = await db.get(TaskPlan, plan_id)
        if row is None:
            raise ValueError("计划不存在")
        prev_status = row.status
        steps = _normalize_steps(json.loads(row.steps or "[]"))
        idx = step_index - 1
        if idx < 0 or idx >= len(steps):
            raise ValueError(f"步骤序号超出范围：{step_index}（共 {len(steps)} 步）")
        steps[idx]["status"] = status
        if status == "doing":
            if not steps[idx].get("t0"):
                steps[idx]["t0"] = now.isoformat()
            steps[idx].pop("t1", None)
        elif status in ("done", "failed", "skipped"):
            steps[idx].setdefault("t0", now.isoformat())
            steps[idx]["t1"] = now.isoformat()
        if note:
            steps[idx]["note"] = note[:300]
        if revise:
            # 失败后已给出新方案：原步骤标为「已换方案」，不再阻塞计划完成
            if status == "failed":
                steps[idx]["status"] = "revised"
            steps[idx].setdefault("t1", now.isoformat())
            kept = steps[: idx + 1]
            # revise 的每一项可以是字符串，也可以是 {"text": ..., "tool": ...}（指定该步使用的工具）
            for s in _normalize_steps(revise):
                item = {"text": s["text"], "status": "pending", "note": ""}
                if s.get("tool"):
                    item["tool"] = s["tool"]
                kept.append(item)
            steps = kept
        if goal:
            row.goal = goal[:1000]
        row.steps = json.dumps(steps, ensure_ascii=False)
        done = all(s["status"] in ("done", "skipped", "revised") for s in steps)
        failed_left = any(s["status"] == "failed" for s in steps)
        if done:
            row.status = "done"
        elif failed_left and not any(s["status"] in ("pending", "doing") for s in steps):
            row.status = "failed"
        else:
            row.status = "active"
        row.updated_at = now
        await db.commit()
        await db.refresh(row)
        out = plan_out(row)
    # 计划结束时回填实际耗时，用于校准后续估算
    if prev_status == "active" and out["status"] in ("done", "failed"):
        created = _parse_iso(row.created_at) or now
        actual = max(1.0, (now - created).total_seconds())
        try:
            await governance.record_plan_sample(
                out["estimate"].get("base_lo", 0), out["estimate"].get("base_hi", 0), actual
            )
        except Exception:  # noqa: BLE001
            pass
    return out


async def set_plan_status(plan_id: str, status: str) -> dict[str, Any] | None:
    async with SessionLocal() as db:
        row = await db.get(TaskPlan, plan_id)
        if row is None:
            return None
        row.status = status
        row.updated_at = datetime.now(timezone.utc)
        await db.commit()
        return plan_out(row)
