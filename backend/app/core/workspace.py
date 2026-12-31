"""工作区白名单、路径校验、审计日志、文件改动快照与回滚。"""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.db.kv import kv_get, kv_set, loads
from app.db.models import AuditLog, FileChange
from app.db.session import SessionLocal

KEY_ROOT = "workspace.root"
KEY_EXTRA = "workspace.extra_dirs"

DEFAULT_SHELL_ALLOWLIST = ["git", "python", "python3", "npm", "node"]
SHELL_KEY_ENABLED = "shell.enabled"
SHELL_KEY_ALLOWLIST = "shell.allowlist"


class WorkspaceError(ValueError):
    pass


# ---------------------------------------------------------------------------
# 工作区配置
# ---------------------------------------------------------------------------


async def load_workspace_config() -> dict[str, Any]:
    async with SessionLocal() as db:
        root_raw = await kv_get(db, KEY_ROOT, "")
        extra_raw = await kv_get(db, KEY_EXTRA, "[]")
    root = Path(root_raw).expanduser() if root_raw else settings.workspace_dir
    root = root.resolve()
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WorkspaceError(f"无法创建工作区目录 {root}：{exc}") from exc
    extra = [Path(p).expanduser().resolve() for p in loads(extra_raw, []) if isinstance(p, str)]
    return {"root": root, "extra_roots": [p for p in extra if p.exists() and p.is_dir()]}


async def save_workspace_config(root: str | None, extra_roots: list[str] | None) -> dict[str, Any]:
    async with SessionLocal() as db:
        if root is not None and root.strip():
            rp = Path(root.strip()).expanduser().resolve()
            if rp.exists() and not rp.is_dir():
                raise WorkspaceError("工作区路径必须是一个目录")
            rp.mkdir(parents=True, exist_ok=True)
            await kv_set(db, KEY_ROOT, str(rp))
        if extra_roots is not None:
            cleaned: list[str] = []
            for item in extra_roots:
                if not isinstance(item, str) or not item.strip():
                    continue
                p = Path(item.strip()).expanduser().resolve()
                if not p.exists() or not p.is_dir():
                    raise WorkspaceError(f"目录不存在：{p}")
                cleaned.append(str(p))
            await kv_set(db, KEY_EXTRA, json.dumps(cleaned, ensure_ascii=False))
    return await load_workspace_config()


async def load_roots() -> tuple[Path, list[Path]]:
    cfg = await load_workspace_config()
    root: Path = cfg["root"]
    return root, [root, *cfg["extra_roots"]]


def _norm(p: Path) -> str:
    return os.path.normcase(str(p))


def is_within(path: Path, root: Path) -> bool:
    try:
        return _norm(path.resolve()) == _norm(root) or _norm(path.resolve()).startswith(
            _norm(root) + os.sep
        )
    except OSError:
        return False


def resolve_in_roots(raw: str, roots: list[Path], *, must_exist: bool = False) -> Path:
    """把用户/模型给的路径解析到白名单目录内；相对路径以工作区根目录为基准。"""
    if not isinstance(raw, str) or not raw.strip():
        raise WorkspaceError("路径不能为空")
    p = Path(raw.strip()).expanduser()
    if not p.is_absolute():
        p = roots[0] / p
    try:
        resolved = p.resolve()
    except OSError as exc:
        raise WorkspaceError(f"路径无法解析：{raw}") from exc
    if not any(is_within(resolved, r) for r in roots):
        raise WorkspaceError(
            f"路径不在授权的目录白名单内：{raw}（当前只允许工作区 {roots[0]} 及其它已授权目录）"
        )
    if must_exist and not resolved.exists():
        raise WorkspaceError(f"路径不存在：{raw}")
    return resolved


def rel_display(path: Path, root: Path) -> str:
    path = path.resolve()
    if is_within(path, root):
        rel = path.relative_to(root)
        return "." if str(rel) == "." else rel.as_posix()
    return str(path)


def file_meta(path: Path, root: Path) -> dict[str, Any]:
    st = path.stat()
    mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)
    return {
        "path": rel_display(path, root),
        "abs_path": str(path),
        "name": path.name,
        "type": "dir" if path.is_dir() else "file",
        "size": st.st_size if path.is_file() else None,
        "mtime": mtime.isoformat(),
        "exists": True,
    }


def _mtime_iso(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()


def list_dir(
    root: Path,
    target: Path,
    *,
    depth: int = 1,
    show_hidden: bool = False,
    max_entries: int = 400,
) -> tuple[list[dict[str, Any]], bool]:
    entries: list[dict[str, Any]] = []
    truncated = False
    skip_dirs = {"node_modules", ".venv", "__pycache__"} if not show_hidden else set()

    def walk(d: Path, level: int) -> None:
        nonlocal truncated
        try:
            children = sorted(
                d.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())
            )
        except OSError:
            return
        for c in children:
            if len(entries) >= max_entries:
                truncated = True
                return
            if not show_hidden and c.name.startswith("."):
                continue
            if not show_hidden and c.is_dir() and c.name in skip_dirs:
                continue
            try:
                st = c.stat()
            except OSError:
                continue
            is_dir = c.is_dir()
            entries.append(
                {
                    "name": c.name,
                    "path": rel_display(c, root),
                    "type": "dir" if is_dir else "file",
                    "size": None if is_dir else st.st_size,
                    "mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                    "ext": "" if is_dir else c.suffix.lower().lstrip("."),
                    "depth": level,
                }
            )
            if is_dir and level < depth and not c.is_symlink():
                walk(c, level + 1)
                if truncated:
                    return

    walk(target, 1)
    return entries, truncated


# ---------------------------------------------------------------------------
# 审计日志
# ---------------------------------------------------------------------------


async def audit(
    session_id: str,
    tool: str,
    action: str,
    target: str = "",
    *,
    ok: bool = True,
    summary: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    try:
        async with SessionLocal() as db:
            db.add(
                AuditLog(
                    session_id=session_id or "",
                    tool=tool,
                    action=action,
                    target=str(target)[:1000],
                    ok=bool(ok),
                    summary=str(summary)[:1000],
                    detail=json.dumps(detail or {}, ensure_ascii=False, default=str)[:8000],
                )
            )
            await db.commit()
    except Exception:  # noqa: BLE001 审计失败不应中断工具
        pass


def audit_out(row: AuditLog) -> dict[str, Any]:
    try:
        detail = json.loads(row.detail or "{}")
    except Exception:  # noqa: BLE001
        detail = {}
    return {
        "id": row.id,
        "session_id": row.session_id,
        "tool": row.tool,
        "action": row.action,
        "target": row.target,
        "ok": row.ok,
        "summary": row.summary,
        "detail": detail,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


# ---------------------------------------------------------------------------
# 文件改动快照与回滚
# ---------------------------------------------------------------------------


def _backup_dir() -> Path:
    settings.backups_dir.mkdir(parents=True, exist_ok=True)
    return settings.backups_dir


def backup_target(path: Path) -> tuple[str, str]:
    """修改前备份。返回 (backup_path, existed_kind)；不存在则 ("", "")。"""
    if not path.exists():
        return "", ""
    tag = uuid.uuid4().hex
    if path.is_dir():
        dest = _backup_dir() / f"{tag}.zip"
        shutil.make_archive(str(dest.with_suffix("")), "zip", root_dir=str(path))
        return str(dest), "dir"
    dest = _backup_dir() / f"{tag}.bak"
    shutil.copy2(path, dest)
    return str(dest), "file"


async def add_change(
    session_id: str,
    tool: str,
    *,
    path: Path,
    kind: str,
    existed: bool = False,
    backup_path: str = "",
    new_path: str = "",
    note: str = "",
) -> int:
    async with SessionLocal() as db:
        row = FileChange(
            session_id=session_id or "",
            tool=tool,
            path=str(path),
            new_path=str(new_path) if new_path else "",
            kind=kind,
            backup_path=backup_path,
            existed=existed,
            note=note[:500],
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return row.id


def change_out(row: FileChange, root: Path | None = None) -> dict[str, Any]:
    return {
        "id": row.id,
        "session_id": row.session_id,
        "tool": row.tool,
        "path": rel_display(Path(row.path), root) if root else row.path,
        "new_path": (rel_display(Path(row.new_path), root) if (root and row.new_path) else row.new_path),
        "kind": row.kind,
        "existed": row.existed,
        "backup": bool(row.backup_path),
        "note": row.note,
        "rolled_back": row.rolled_back,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "rolled_back_at": row.rolled_back_at.isoformat() if row.rolled_back_at else None,
    }


def _restore_backup(backup: str, path: Path, kind: str) -> None:
    if kind == "delete_dir" and backup.endswith(".zip"):
        path.mkdir(parents=True, exist_ok=True)
        shutil.unpack_archive(backup, str(path))
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backup, path)


def _undo_change_sync(ch: FileChange) -> None:
    path = Path(ch.path)
    if ch.rolled_back:
        raise WorkspaceError("这次改动已经撤销过了")
    if ch.kind == "move":
        new_path = Path(ch.new_path)
        if not new_path.exists():
            raise WorkspaceError("被移动的文件已不存在，无法撤销")
        if path.exists():
            raise WorkspaceError("原路径已存在同名文件，无法移回")
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(new_path), str(path))
        return
    if ch.backup_path and Path(ch.backup_path).exists():
        _restore_backup(ch.backup_path, path, ch.kind)
        return
    # 原本不存在：删除 Agent 新建的文件/目录
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


async def rollback_change(change_id: int) -> dict[str, Any]:
    async with SessionLocal() as db:
        ch = await db.get(FileChange, change_id)
        if ch is None:
            return {"ok": False, "error": "改动记录不存在"}
        session_id = ch.session_id
        tool = ch.tool
        path_str = ch.path
        if ch.rolled_back:
            return {"ok": False, "error": "这次改动已经撤销过了"}
        try:
            _undo_change_sync(ch)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"撤销失败：{exc}"}
        ch.rolled_back = True
        ch.rolled_back_at = datetime.now(timezone.utc)
        await db.commit()
    await audit(session_id, tool, "rollback", path_str, ok=True, summary=f"撤销改动 #{change_id}")
    return {"ok": True, "change_id": change_id}


async def rollback_session(session_id: str) -> dict[str, Any]:
    async with SessionLocal() as db:
        from sqlalchemy import select

        rows = (
            await db.execute(
                select(FileChange)
                .where(FileChange.session_id == session_id, FileChange.rolled_back.is_(False))
                .order_by(FileChange.id.desc())
            )
        ).scalars().all()
        ids = [r.id for r in rows]
    results = []
    for cid in ids:
        res = await rollback_change(cid)
        results.append({"change_id": cid, **res})
    ok_count = sum(1 for r in results if r.get("ok"))
    return {"ok": all(r.get("ok") for r in results) if results else True, "count": ok_count, "results": results}


# ---------------------------------------------------------------------------
# 命令执行配置
# ---------------------------------------------------------------------------


async def get_shell_config(db=None) -> dict[str, Any]:
    async def _read(session) -> tuple[str, str]:
        return (
            await kv_get(session, SHELL_KEY_ENABLED, "0") or "0",
            await kv_get(session, SHELL_KEY_ALLOWLIST, json.dumps(DEFAULT_SHELL_ALLOWLIST)) or "[]",
        )

    if db is not None:
        enabled_raw, allow_raw = await _read(db)
    else:
        async with SessionLocal() as s:
            enabled_raw, allow_raw = await _read(s)
    allow = loads(allow_raw, DEFAULT_SHELL_ALLOWLIST)
    if not isinstance(allow, list):
        allow = DEFAULT_SHELL_ALLOWLIST
    cleaned: list[str] = []
    for item in allow:
        if isinstance(item, str) and item.strip() and item.strip().lower() not in cleaned:
            cleaned.append(item.strip().lower())
    return {"enabled": enabled_raw == "1", "allowlist": cleaned}


async def save_shell_config(enabled: bool, allowlist: list[str]) -> dict[str, Any]:
    cleaned: list[str] = []
    for item in allowlist:
        if isinstance(item, str) and item.strip():
            name = item.strip().lower()
            if not re.fullmatch(r"[a-z0-9][a-z0-9_.\-]{0,63}", name):
                raise WorkspaceError(f"命令白名单只能填可执行文件名（不能带路径、空格或参数）：{item.strip()!r}")
            if name not in cleaned:
                cleaned.append(name)
    if len(cleaned) > 50:
        raise WorkspaceError("命令白名单最多 50 项")
    async with SessionLocal() as db:
        await kv_set(db, SHELL_KEY_ENABLED, "1" if enabled else "0")
        await kv_set(db, SHELL_KEY_ALLOWLIST, json.dumps(cleaned, ensure_ascii=False))
    return {"enabled": enabled, "allowlist": cleaned}
