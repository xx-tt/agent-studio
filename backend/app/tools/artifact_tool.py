"""create_artifact：把结构化内容直接生成为 docx / xlsx / pptx / pdf / 图片，写入工作区并可内嵌预览。"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core import session_state
from app.core.artifacts import (
    artifact_out,
    generate_docx,
    generate_image,
    generate_pdf,
    generate_pptx,
    generate_xlsx,
    preview_html,
    register_artifact,
)
from app.core.context import current_ctx
from app.core.workspace import (
    WorkspaceError,
    add_change,
    audit,
    backup_target,
    load_roots,
    rel_display,
    resolve_in_roots,
)
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

DEFAULT_EXT = {"pptx": ".pptx", "docx": ".docx", "xlsx": ".xlsx", "pdf": ".pdf", "image": ".png"}
ALLOWED_EXT = {
    "pptx": {".pptx"},
    "docx": {".docx"},
    "xlsx": {".xlsx"},
    "pdf": {".pdf"},
    "image": {".png", ".jpg", ".jpeg"},
}


class CreateArtifactArgs(BaseModel):
    kind: Literal["pptx", "docx", "xlsx", "pdf", "image"] = Field(
        description="交付物类型：pptx 演示文稿 / docx Word 文档 / xlsx 表格 / pdf 文档 / image 图片（图表或文字卡片）"
    )
    path: str = Field(description="保存路径，相对工作区根目录，例如 reports/销售区域汇总.pptx；没有扩展名会自动补上")
    title: str = Field(default="", description="标题（也可以写在 spec.title 里）")
    spec: dict[str, Any] = Field(default_factory=dict, description="结构化内容，字段见工具说明")


def _prepare_spec(kind: str, title: str, spec: dict[str, Any]) -> dict[str, Any]:
    spec = dict(spec or {})
    if title and not spec.get("title"):
        spec["title"] = title
    if not spec.get("title"):
        spec["title"] = {"pptx": "演示文稿", "docx": "文档", "xlsx": "工作表", "pdf": "文档", "image": "图片"}[kind]
    if kind == "image" and not spec.get("title") and title:
        spec["title"] = title
    return spec


def _count_desc(kind: str, spec: dict[str, Any]) -> str:
    if kind == "pptx":
        slides = [s for s in (spec.get("slides") or []) if isinstance(s, dict)]
        return f"{1 + len(slides)} 页"
    if kind == "docx" or kind == "pdf":
        secs = [s for s in (spec.get("sections") or []) if isinstance(s, dict)]
        return f"{len(secs)} 个章节" if secs else "单节"
    if kind == "xlsx":
        return f"{len([s for s in (spec.get('sheets') or []) if isinstance(s, dict)])} 个工作表"
    return "1 张图"


async def create_artifact_run(args: CreateArtifactArgs) -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    kind = args.kind
    try:
        root, roots = await load_roots()
        target = resolve_in_roots(args.path, roots)
    except WorkspaceError as exc:
        await audit(session_id, "create_artifact", "generate", args.path, ok=False, summary=str(exc))
        return fail(str(exc), code="path_denied")
    if target.is_dir():
        return fail(f"{args.path} 是一个目录，请给出文件名", code="is_dir")
    if target.suffix.lower() not in ALLOWED_EXT[kind]:
        target = target.with_name(target.name + DEFAULT_EXT[kind])
    rel = rel_display(target, root)
    spec = _prepare_spec(kind, args.title.strip(), args.spec)

    existed = target.exists()
    permission = "生成文件"
    method = f"create_artifact(kind={kind}, path={rel}, title={str(spec.get('title') or args.title or '')!r})"
    if existed:
        if ctx is None:
            return fail("目标文件已存在，需要用户确认覆盖", code="approval_required")
        before = target.stat().st_size
        dec = await ctx.ask(
            kind="file_write",
            title=f"覆盖生成 {rel}",
            summary=f"将用新生成的 {kind.upper()} 覆盖已有文件 {rel}（{before} 字节，旧文件会先备份，可撤销）",
            payload={
                "path": rel,
                "abs_path": str(target),
                "mode": "overwrite",
                "size_before": before,
                "diff": f"（二进制/文档文件，用新生成的 {kind.upper()} 整体覆盖；旧文件会备份，可撤销）",
                "detail": f"目标已存在：{rel}（{before} 字节）",
            },
            permission=permission,
            method=method,
            next_step=f"生成新的 {kind.upper()} 并覆盖 {rel}（旧文件先备份，可撤销）",
            how=f"{rel}（覆盖已有文件）",
            risk="high",
        )
        if dec.get("decision") != "approve":
            reason = dec.get("reason") or "用户拒绝覆盖"
            await audit(session_id, "create_artifact", "generate", rel, ok=False, summary=f"未执行：{reason}")
            return fail(f"生成未执行：{reason}", code="approval_denied")
    else:
        if ctx is None:
            return fail("生成文件前需要用户确认", code="approval_required")
        dec = await ctx.ask(
            kind="file_write",
            title=f"生成 {kind.upper()} 到 {rel}",
            summary=f"将在工作区生成 {kind.upper()} 交付物 {rel}（{_count_desc(kind, spec)}）",
            payload={
                "path": rel,
                "abs_path": str(target),
                "mode": "create",
                "size_before": 0,
                "detail": f"新文件 {rel}（{_count_desc(kind, spec)}）；生成后可撤销、可在界面预览",
            },
            permission=permission,
            method=method,
            next_step=f"生成 {kind.upper()} 文件 {rel} 并登记为可预览产物",
            how=rel,
            risk="low",
            remember_key="create_artifact:create",
        )
        if dec.get("decision") != "approve":
            reason = dec.get("reason") or "用户拒绝生成"
            await audit(session_id, "create_artifact", "generate", rel, ok=False, summary=f"未执行：{reason}")
            return fail(f"生成未执行：{reason}", code="approval_denied")

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.stem}.__tmp_{uuid.uuid4().hex[:8]}{target.suffix}")
    generators = {
        "pptx": generate_pptx,
        "docx": generate_docx,
        "xlsx": generate_xlsx,
        "pdf": generate_pdf,
        "image": generate_image,
    }
    try:
        await asyncio.to_thread(generators[kind], tmp, spec)
        if not tmp.exists() or tmp.stat().st_size == 0:
            raise RuntimeError("生成器没有产出文件")
        backup_path = ""
        if existed:
            backup_path, _ = await asyncio.to_thread(backup_target, target)
        await asyncio.to_thread(os.replace, str(tmp), str(target))
    except Exception as exc:  # noqa: BLE001
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        msg = f"生成 {kind.upper()} 失败：{type(exc).__name__}: {str(exc)[:300]}"
        await audit(session_id, "create_artifact", "generate", rel, ok=False, summary=msg)
        return fail(msg, code="generate_failed")

    size = target.stat().st_size
    preview = ""
    if kind in ("pptx", "docx", "xlsx"):
        try:
            preview = preview_html(kind, spec.get("title", ""), spec)
        except Exception:  # noqa: BLE001
            preview = ""
    art_row = await register_artifact(session_id, target, kind, title=str(spec.get("title", "")), spec=spec, preview=preview)
    change_id = await add_change(
        session_id,
        "create_artifact",
        path=target,
        kind="write" if existed else "create",
        existed=existed,
        backup_path=backup_path,
        note=f"create {kind}",
    )
    await session_state.record_artifact(session_id, rel, kind=kind, title=str(spec.get("title", "")))
    mtime = datetime.fromtimestamp(target.stat().st_mtime, tz=timezone.utc).isoformat()
    summary = f"已生成 {kind.upper()} {rel}（{size} 字节，{_count_desc(kind, spec)}）" + ("，已覆盖旧文件" if existed else "")
    await audit(
        session_id, "create_artifact", "generate", rel, summary=summary,
        detail={"kind": kind, "size": size, "change_id": change_id, "artifact_id": art_row["id"]},
    )
    data = {
        "path": rel,
        "abs_path": str(target),
        "size": size,
        "mtime": mtime,
        "kind": kind,
        "title": str(spec.get("title", "")),
        "change_id": change_id,
        "artifact_id": art_row["id"],
        "preview": {
            "id": art_row["id"],
            "kind": kind,
            "title": art_row["title"],
            "path": rel,
            "size": size,
        },
        "note": "用户可在界面内嵌预览；需要修改内容时重新调用 create_artifact 覆盖生成即可。",
    }
    return ok(summary + "，可在界面预览", data)


_DESC = (
    "把结构化内容直接生成为交付物文件并写到工作区（不用让用户复制代码）。kind 与 spec 字段：\n"
    "· pptx：spec={\"title\",\"subtitle\",\"footer\",\"slides\":[{\"title\",\"bullets\":[\"...\"],"
    "\"table\":{\"headers\":[...],\"rows\":[[...]]},\"chart\":{\"type\":\"bar|line|pie|doughnut\",\"title\",\"categories\":[...],\"series\":[{\"name\",\"values\":[...]}]},"
    "\"kpis\":[{\"label\",\"value\"}]}]}（每个 slide 可同时有 bullets / table / chart / kpis）\n"
    "· docx / pdf：spec={\"title\",\"subtitle\",\"sections\":[{\"heading\",\"paragraphs\":[...],\"bullets\":[...],\"table\":{\"headers\",\"rows\"}}]}\n"
    "· xlsx：spec={\"sheets\":[{\"name\",\"headers\":[...],\"rows\":[[...]]}]}\n"
    "· image：spec={\"chart\":{...同上...}} 生成图表 PNG，或 {\"title\",\"subtitle\",\"text\"} 生成文字卡片\n"
    "文件保存在工作区内（存在则自动补扩展名；覆盖已有文件会先请用户确认）。返回 path、size、artifact_id 和预览信息，"
    "前端会显示「预览」按钮。内容必须来自真实数据，不要编造数字。"
)

register(
    ToolSpec(
        name="create_artifact",
        display_name="生成交付物",
        description=_DESC,
        category="files",
        args_model=CreateArtifactArgs,
        handler=create_artifact_run,
        danger=True,
    )
)
