from __future__ import annotations

import json
import mimetypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.sessions import session_out
from app.core import artifacts as artifacts_core
from app.core import kb as kb_core
from app.core import session_state
from app.core.context import resolve_approval
from app.core.config import settings as app_settings
from app.core.workspace import (
    WorkspaceError,
    add_change,
    audit,
    audit_out,
    backup_target,
    change_out,
    get_shell_config,
    is_within,
    list_dir,
    load_roots,
    load_workspace_config,
    rel_display,
    resolve_in_roots,
    rollback_change,
    rollback_session,
    save_shell_config,
    save_workspace_config,
)
from app.db.models import Artifact, AuditLog, ChatSummary as ChatSummaryModel, FileChange, WorkflowRun
from app.db.session import get_db

router = APIRouter(tags=["workspace"])


# ---------------------------------------------------------------------------
# 工作区目录
# ---------------------------------------------------------------------------


class WorkspaceConfigIn(BaseModel):
    root: str | None = None
    extra_roots: list[str] | None = None


@router.get("/workspace/config")
async def workspace_config() -> dict:
    cfg = await load_workspace_config()
    shell = await get_shell_config()
    return {
        "root": str(cfg["root"]),
        "extra_roots": [str(p) for p in cfg["extra_roots"]],
        "shell": shell,
    }


@router.put("/workspace/config")
async def update_workspace_config(body: WorkspaceConfigIn) -> dict:
    try:
        cfg = await save_workspace_config(body.root, body.extra_roots)
    except WorkspaceError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "root": str(cfg["root"]),
        "extra_roots": [str(p) for p in cfg["extra_roots"]],
    }


@router.get("/workspace/list")
async def workspace_list(path: str = ".", depth: int = Query(1, ge=1, le=4), show_hidden: bool = False) -> dict:
    try:
        root, roots = await load_roots()
        target = resolve_in_roots(path, roots, must_exist=True)
        if not target.is_dir():
            raise HTTPException(400, "不是目录")
        entries, truncated = list_dir(root, target, depth=depth, show_hidden=show_hidden, max_entries=500)
    except WorkspaceError as exc:
        raise HTTPException(403, str(exc)) from exc
    return {"root": str(root), "path": rel_display(target, root), "entries": entries, "truncated": truncated}


@router.get("/workspace/file")
async def workspace_file(path: str) -> FileResponse:
    try:
        _root, roots = await load_roots()
        target = resolve_in_roots(path, roots, must_exist=True)
    except WorkspaceError as exc:
        raise HTTPException(403, str(exc)) from exc
    if not target.is_file():
        raise HTTPException(400, "不是文件")
    media = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(
        str(target),
        media_type=media,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(target.name)}"},
    )


MAX_WORKSPACE_UPLOAD = 20 * 1024 * 1024


@router.post("/workspace/upload", status_code=201)
async def workspace_upload(file: UploadFile = File(...), path: str = Form("")) -> dict:
    """把用户选择的文件写入工作区（受白名单约束，写前备份，记审计，可撤销）。"""
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "文件为空")
    if len(raw) > MAX_WORKSPACE_UPLOAD:
        raise HTTPException(400, "文件超过 20MB 限制")
    name = (file.filename or "未命名文件").strip().replace("\\", "/").split("/")[-1] or "未命名文件"
    rel = (path or "").strip() or name
    try:
        root, roots = await load_roots()
        target = resolve_in_roots(rel, roots, must_exist=False)
    except WorkspaceError as exc:
        raise HTTPException(403, str(exc)) from exc
    if target.is_dir():
        raise HTTPException(400, "目标是目录，不能写入")
    target.parent.mkdir(parents=True, exist_ok=True)
    backup_path, existed_kind = backup_target(target)
    existed = bool(existed_kind)
    target.write_bytes(raw)
    change_id = await add_change(
        "",
        "workspace_upload",
        path=target,
        kind="write",
        existed=existed,
        backup_path=backup_path,
        note=f"上传 {len(raw)} 字节",
    )
    await audit(
        "",
        "workspace_upload",
        "write",
        rel_display(target, root),
        ok=True,
        summary=f"上传 {name}（{len(raw)} 字节）",
        detail={"size": len(raw), "overwrote": existed, "change_id": change_id},
    )
    return {
        "ok": True,
        "path": rel_display(target, root),
        "size": len(raw),
        "overwrote": existed,
        "change_id": change_id,
    }


# ---------------------------------------------------------------------------
# 审计日志与文件改动
# ---------------------------------------------------------------------------


@router.get("/audit")
async def list_audit(
    limit: int = Query(100, ge=1, le=300),
    session_id: str = "",
    tool: str = "",
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if session_id:
        stmt = stmt.where(AuditLog.session_id == session_id)
    if tool:
        stmt = stmt.where(AuditLog.tool == tool)
    rows = (await db.execute(stmt)).scalars().all()
    return [audit_out(r) for r in rows]


@router.get("/changes")
async def list_changes(
    session_id: str = "",
    active: bool = False,
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    stmt = select(FileChange).order_by(FileChange.id.desc()).limit(200)
    if session_id:
        stmt = stmt.where(FileChange.session_id == session_id)
    if active:
        stmt = stmt.where(FileChange.rolled_back.is_(False))
    rows = (await db.execute(stmt)).scalars().all()
    try:
        root, _ = await load_roots()
    except Exception:  # noqa: BLE001
        root = None
    return [change_out(r, root) for r in rows]


@router.post("/changes/{change_id}/rollback")
async def undo_change(change_id: int) -> dict:
    res = await rollback_change(change_id)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "撤销失败")
    return res


@router.post("/sessions/{session_id}/rollback")
async def undo_session(session_id: str) -> dict:
    return await rollback_session(session_id)


# ---------------------------------------------------------------------------
# 会话记忆 / 计划 / 产物
# ---------------------------------------------------------------------------


@router.get("/sessions/{session_id}/memory")
async def session_memory(session_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    mem = await session_state.get_memory(session_id)
    plan = await session_state.get_active_plan(session_id)
    changes_rows = (
        await db.execute(
            select(FileChange)
            .where(FileChange.session_id == session_id)
            .order_by(FileChange.id.desc())
            .limit(60)
        )
    ).scalars().all()
    art_rows = (
        await db.execute(
            select(Artifact).where(Artifact.session_id == session_id).order_by(Artifact.id.desc()).limit(60)
        )
    ).scalars().all()
    run = (
        await db.execute(
            select(WorkflowRun)
            .where(WorkflowRun.session_id == session_id)
            .order_by(WorkflowRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    summary_row = await db.get(ChatSummaryModel, session_id)
    try:
        root, _ = await load_roots()
    except Exception:  # noqa: BLE001
        root = None
    artifacts = []
    seen: set[str] = set()
    for a in art_rows:
        if a.path in seen:
            continue
        seen.add(a.path)
        artifacts.append(artifacts_core.artifact_out(a, root))
    return {
        "goal": mem.get("goal", ""),
        "steps": mem.get("steps", []),
        "artifacts": mem.get("artifacts", []),
        "plan": plan,
        "artifacts_list": artifacts,
        "changes": [change_out(c, root) for c in changes_rows],
        "workflow_run": _run_out(run) if run else None,
        "summary": summary_row.text if summary_row else "",
        "summary_upto": summary_row.upto_id if summary_row else 0,
    }


def _run_out(run: WorkflowRun) -> dict:
    try:
        prompts = json.loads(run.prompts or "[]")
    except Exception:  # noqa: BLE001
        prompts = []
    return {
        "id": run.id,
        "workflow_id": run.workflow_id,
        "session_id": run.session_id,
        "prompts": prompts,
        "step_index": run.step_index,
        "total": len(prompts),
        "status": run.status,
    }


# ---------------------------------------------------------------------------
# 长期记忆
# ---------------------------------------------------------------------------


class MemoryIn(BaseModel):
    content: str = Field(min_length=1, max_length=500)
    kind: Literal["preference", "fact", "note"] = "preference"


@router.get("/memories")
async def list_memories() -> list[dict]:
    return await session_state.list_memories()


@router.post("/memories", status_code=201)
async def add_memory(body: MemoryIn) -> dict:
    row = await session_state.remember(body.content, body.kind)
    return session_state.memory_out(row)


@router.delete("/memories/{memory_id}", status_code=204)
async def remove_memory(memory_id: int) -> None:
    ok = await session_state.delete_memory(memory_id)
    if not ok:
        raise HTTPException(404, "记忆不存在")


# ---------------------------------------------------------------------------
# 审批
# ---------------------------------------------------------------------------


class ApprovalIn(BaseModel):
    decision: Literal["approve", "approve_remember", "reject"] = "reject"
    edited: dict[str, Any] | None = None


@router.post("/approvals/{approval_id}")
async def decide_approval(approval_id: str, body: ApprovalIn) -> dict:
    ok = resolve_approval(approval_id, body.decision, body.edited)
    if not ok:
        raise HTTPException(404, "确认已失效（可能已超时、已被处理或任务已停止）")
    return {"ok": True, "decision": body.decision}


# ---------------------------------------------------------------------------
# 产物与预览
# ---------------------------------------------------------------------------


@router.get("/artifacts")
async def list_artifacts(session_id: str = "", db: AsyncSession = Depends(get_db)) -> list[dict]:
    stmt = select(Artifact).order_by(Artifact.id.desc()).limit(80)
    if session_id:
        stmt = stmt.where(Artifact.session_id == session_id)
    rows = (await db.execute(stmt)).scalars().all()
    try:
        root, _ = await load_roots()
    except Exception:  # noqa: BLE001
        root = None
    out = []
    seen: set[str] = set()
    for r in rows:
        if r.path in seen:
            continue
        seen.add(r.path)
        out.append(artifacts_core.artifact_out(r, root))
    return out


async def _artifact_path_allowed(path: Path) -> bool:
    """产物文件只能位于当前授权目录或应用数据目录内，防止历史记录被指向任意路径。"""
    try:
        _root, roots = await load_roots()
    except Exception:  # noqa: BLE001
        roots = []
    return any(is_within(path, r) for r in [*roots, app_settings.data_dir])


@router.delete("/artifacts/{artifact_id}")
async def delete_artifact(artifact_id: str, delete_file: bool = True, db: AsyncSession = Depends(get_db)) -> dict:
    """删除产物记录；默认同时删除磁盘文件（可撤销的备份记录仍保留在审计中）。"""
    row = await db.get(Artifact, artifact_id)
    if row is None:
        raise HTTPException(404, "产物不存在")
    path = Path(row.path)
    file_removed = False
    if delete_file and path.is_file() and await _artifact_path_allowed(path):
        try:
            path.unlink()
            file_removed = True
        except OSError:
            file_removed = False
    title = row.title or path.name
    await db.delete(row)
    await db.commit()
    await audit("", "artifact", "delete", str(path), ok=True, summary=f"删除产物：{title}")
    return {"ok": True, "id": artifact_id, "file_removed": file_removed}


@router.get("/artifacts/{artifact_id}/preview")
async def artifact_preview(artifact_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    row = await db.get(Artifact, artifact_id)
    if row is None:
        raise HTTPException(404, "产物不存在")
    path = Path(row.path)
    if not await _artifact_path_allowed(path):
        raise HTTPException(403, "产物文件不在当前授权目录内，无法访问")
    exists = path.exists()
    base = {
        "id": row.id,
        "kind": row.kind,
        "title": row.title,
        "name": path.name,
        "size": row.size,
        "exists": exists,
        "abs_path": str(path),
        "file_url": f"/api/artifacts/{row.id}/file",
    }
    try:
        root, _ = await load_roots()
        base["path"] = rel_display(path, root)
    except Exception:  # noqa: BLE001
        base["path"] = row.path
    if row.kind == "image":
        return {**base, "mode": "image"}
    if row.kind == "pdf":
        return {**base, "mode": "pdf"}
    html = row.preview_html
    if not html:
        try:
            spec = json.loads(row.spec or "{}")
        except Exception:  # noqa: BLE001
            spec = {}
        html = artifacts_core.preview_html(row.kind, row.title, spec)
    return {**base, "mode": "html", "html": html}


@router.get("/artifacts/{artifact_id}/file")
async def artifact_file(artifact_id: str, db: AsyncSession = Depends(get_db)) -> FileResponse:
    row = await db.get(Artifact, artifact_id)
    if row is None:
        raise HTTPException(404, "产物不存在")
    path = Path(row.path)
    if not await _artifact_path_allowed(path):
        raise HTTPException(403, "产物文件不在当前授权目录内，无法访问")
    if not path.is_file():
        raise HTTPException(404, "文件已被移动或删除，无法预览")
    media = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(
        str(path),
        media_type=media,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(path.name)}"},
    )


# ---------------------------------------------------------------------------
# 命令执行配置
# ---------------------------------------------------------------------------


class ShellConfigIn(BaseModel):
    enabled: bool = False
    allowlist: list[str] = Field(default_factory=list)


@router.get("/shell-config")
async def read_shell_config() -> dict:
    return await get_shell_config()


@router.put("/shell-config")
async def write_shell_config(body: ShellConfigIn) -> dict:
    try:
        return await save_shell_config(body.enabled, body.allowlist)
    except WorkspaceError as exc:
        raise HTTPException(400, str(exc)) from exc


# 供其它路由复用的帮助函数
async def _kb_exists() -> bool:
    return await kb_core.count_documents() > 0


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


_ = session_out
