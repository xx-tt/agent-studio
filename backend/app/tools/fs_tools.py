"""工作区文件工具：list / read / search / write / delete / move。

- 路径一律限制在授权目录白名单内（默认只有工作区根目录）；
- 覆盖、追加、删除、移动先经用户确认卡片；新建文件直接执行但可撤销；
- 所有操作写审计日志；写操作先备份，生成 change_id 供撤销；
- 返回统一 JSON 信封（路径、大小、修改时间、是否截断）。
"""

from __future__ import annotations

import asyncio
import difflib
import os
import shutil
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core import session_state
from app.core.context import current_ctx
from app.core.extract import DOC_EXTS, ExtractError, decode_text, extract_document, is_probably_binary
from app.core.workspace import (
    WorkspaceError,
    add_change,
    audit,
    backup_target,
    file_meta,
    list_dir,
    load_roots,
    rel_display,
    resolve_in_roots,
)
from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff"}
DIFF_LIMIT = 160


def _ids() -> tuple[str, Any]:
    ctx = current_ctx()
    return (ctx.session_id if ctx else ""), ctx


async def _confirm(
    title: str,
    summary: str,
    payload: dict,
    kind: str = "file_write",
    *,
    permission: str = "写文件",
    method: str = "",
    next_step: str = "",
    how: str = "",
    risk: str = "high",
    remember_key: str | None = None,
) -> dict:
    ctx = current_ctx()
    if ctx is None:
        return {"decision": "reject", "reason": "当前没有交互会话，无法请求用户确认"}
    return await ctx.ask(
        kind=kind,
        title=title,
        summary=summary,
        payload=payload,
        permission=permission,
        method=method,
        next_step=next_step,
        how=how,
        risk=risk,
        remember_key=remember_key,
    )


def _make_diff(old: str, new: str, rel: str) -> tuple[str, bool]:
    lines = list(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
            lineterm="",
            n=3,
        )
    )
    truncated = len(lines) > DIFF_LIMIT
    text = "\n".join(lines[:DIFF_LIMIT])
    if truncated:
        text += "\n…（diff 过长，已截断）"
    return text, truncated


# ---------------------------------------------------------------------------
# fs_list
# ---------------------------------------------------------------------------


class FsListArgs(BaseModel):
    path: str = Field(default=".", description="要列出的目录，相对工作区根目录（默认 .）")
    depth: int = Field(default=1, ge=1, le=4, description="递归深度 1-4，默认 1 只列当前层")
    show_hidden: bool = Field(default=False, description="是否包含隐藏文件/目录")
    max_entries: int = Field(default=300, ge=1, le=1000, description="最多返回条目数")


async def fs_list_run(args: FsListArgs) -> str:
    session_id, _ = _ids()
    try:
        root, roots = await load_roots()
        target = resolve_in_roots(args.path, roots, must_exist=True)
        if not target.is_dir():
            return fail(f"{args.path} 不是目录，读取文件请用 fs_read", code="not_a_dir")
        entries, truncated = list_dir(
            root, target, depth=args.depth, show_hidden=args.show_hidden, max_entries=args.max_entries
        )
    except WorkspaceError as exc:
        await audit(session_id, "fs_list", "list", args.path, ok=False, summary=str(exc))
        return fail(str(exc), code="path_denied")
    rel = rel_display(target, root)
    dirs = sum(1 for e in entries if e["type"] == "dir")
    files = len(entries) - dirs
    summary = f"列出 {rel}：{dirs} 个目录，{files} 个文件" + ("（条目过多已截断）" if truncated else "")
    await audit(session_id, "fs_list", "list", rel, summary=summary, detail={"entries": len(entries)})
    return ok(summary, {"path": rel, "entries": entries, "count": len(entries)}, truncated=truncated)


# ---------------------------------------------------------------------------
# fs_read
# ---------------------------------------------------------------------------


class FsReadArgs(BaseModel):
    path: str = Field(description="文件路径，相对工作区根目录")
    start_line: int = Field(default=1, ge=1, description="文本文件起始行（从 1 开始）")
    max_lines: int = Field(default=200, ge=1, le=1000, description="最多读取行数（表格类文档为最大行数）")
    max_chars: int = Field(default=8000, ge=200, le=20000, description="最多返回字符数")


async def fs_read_run(args: FsReadArgs) -> str:
    session_id, _ = _ids()
    try:
        from app.core import governance

        if (await governance.get_gov_config()).get("saver_mode"):
            args.max_chars = min(args.max_chars, 4000)
            args.max_lines = min(args.max_lines, 120)
    except Exception:  # noqa: BLE001
        pass
    try:
        root, roots = await load_roots()
        target = resolve_in_roots(args.path, roots, must_exist=True)
    except WorkspaceError as exc:
        await audit(session_id, "fs_read", "read", args.path, ok=False, summary=str(exc))
        return fail(str(exc), code="path_denied")
    if target.is_dir():
        return fail(f"{args.path} 是目录，请用 fs_list 列出目录内容", code="is_dir")
    rel = rel_display(target, root)
    meta = file_meta(target, root)
    ext = target.suffix.lower()
    size = meta["size"] or 0

    # 图片：只给尺寸信息
    if ext in IMAGE_EXTS:
        dims: dict[str, Any] = {}
        try:
            from PIL import Image

            with Image.open(target) as im:
                dims = {"width": im.width, "height": im.height, "format": im.format}
        except Exception:  # noqa: BLE001
            pass
        summary = f"图片 {rel}（{size} 字节" + (f"，{dims.get('width')}×{dims.get('height')}" if dims else "") + "）"
        await audit(session_id, "fs_read", "read", rel, summary=summary)
        return ok(
            summary + "；图片像素内容无法直接用文本读取",
            {"path": rel, "size": size, "mtime": meta["mtime"], "kind": "image", **dims, "content": ""},
        )

    # 办公文档 / PDF：抽取文本
    if ext in DOC_EXTS:
        try:
            doc = await asyncio.to_thread(extract_document, target, max_rows=max(20, min(args.max_lines, 200)))
        except ExtractError as exc:
            await audit(session_id, "fs_read", "read", rel, ok=False, summary=str(exc))
            return fail(f"读取 {rel} 失败：{exc}", code="extract_failed")
        text = doc["text"]
        truncated = len(text) > args.max_chars or bool(doc["meta"].get("truncated"))
        content = text[: args.max_chars]
        info = ""
        if doc["kind"] == "xlsx":
            sheets = doc["meta"].get("sheets", [])
            info = f"{len(sheets)} 个工作表：" + "、".join(
                f"{s['name']}({s['rows']}行×{s['cols']}列)" for s in sheets[:6]
            )
        elif doc["kind"] == "docx":
            info = f"{doc['meta'].get('paragraphs', 0)} 段、{doc['meta'].get('tables', 0)} 个表格"
        elif doc["kind"] == "pptx":
            info = f"{doc['meta'].get('slides', 0)} 页幻灯片"
        elif doc["kind"] == "pdf":
            info = f"{doc['meta'].get('pages', 0)} 页"
        summary = f"读取 {rel}（{doc['kind']}，{size} 字节" + (f"，{info}" if info else "") + "）"
        await audit(session_id, "fs_read", "read", rel, summary=summary, detail={"size": size, "kind": doc["kind"]})
        data = {
            "path": rel,
            "size": size,
            "mtime": meta["mtime"],
            "kind": doc["kind"],
            "content": content,
            "meta": doc["meta"],
        }
        return ok(summary + ("；内容已截断" if truncated else ""), data, truncated=truncated)

    # 文本 / 代码：按行切片
    raw = await asyncio.to_thread(target.read_bytes)
    if is_probably_binary(target):
        return fail(f"{rel} 是二进制文件，无法按文本读取", code="binary")
    text, enc = decode_text(raw)
    all_lines = text.splitlines()
    total = len(all_lines)
    start = args.start_line
    if start > total and total > 0:
        return fail(f"起始行 {start} 超出文件总行数 {total}", code="out_of_range")
    chunk = all_lines[start - 1 : start - 1 + args.max_lines]
    joined = "\n".join(chunk)
    char_truncated = len(joined) > args.max_chars
    if char_truncated:
        joined = joined[: args.max_chars]
    end_line = start + len(chunk) - 1 if chunk else start - 1
    truncated = char_truncated or (start - 1 + len(chunk) < total)
    next_start_line: int | None = None
    if char_truncated:
        # 当前页最后一行被字符上限截断：下一页从这一行重新读（可配合更小的 max_lines 或更大的 max_chars）
        next_start_line = max(start, end_line)
    elif start - 1 + len(chunk) < total:
        next_start_line = start - 1 + len(chunk) + 1
    summary = f"读取 {rel}（{total} 行，{size} 字节）"
    if truncated:
        summary += "；内容已截断"
        if next_start_line is not None:
            summary += f"，下一页从 start_line={next_start_line} 继续"
    await audit(session_id, "fs_read", "read", rel, summary=summary, detail={"size": size, "lines": len(chunk)})
    data = {
        "path": rel,
        "size": size,
        "mtime": meta["mtime"],
        "kind": "text",
        "encoding": enc,
        "total_lines": total,
        "start_line": start,
        "end_line": end_line,
        "content": joined,
    }
    if next_start_line is not None:
        data["next_start_line"] = next_start_line
    return ok(summary, data, truncated=truncated)


# ---------------------------------------------------------------------------
# fs_search
# ---------------------------------------------------------------------------


class FsSearchArgs(BaseModel):
    query: str = Field(min_length=1, description="要搜索的关键词（文件名或文件内容）")
    path: str = Field(default=".", description="搜索起点目录，相对工作区根目录")
    max_results: int = Field(default=30, ge=1, le=100, description="最多返回多少条命中")
    include_content: bool = Field(default=True, description="是否搜索文件内容（否则只匹配文件名）")


SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "dist", "build", ".agent", ".idea", ".vscode"}
MAX_SCAN_FILE = 1_500_000


def _search_sync(root: Path, target: Path, query: str, max_results: int, include_content: bool) -> tuple[list[dict], bool]:
    q = query.lower()
    hits: list[dict] = []
    truncated = False
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            fp = Path(dirpath) / fn
            try:
                size = fp.stat().st_size
            except OSError:
                continue
            rel = rel_display(fp, root)
            if q in fn.lower():
                hits.append({"path": rel, "match": "name", "line": None, "text": fn})
                if len(hits) >= max_results:
                    return hits, True
            if not include_content or size > MAX_SCAN_FILE:
                continue
            ext = fp.suffix.lower()
            if ext in DOC_EXTS and size <= 5_000_000:
                try:
                    text = extract_document(fp, max_rows=200)["text"]
                except Exception:  # noqa: BLE001
                    continue
            elif ext in DOC_EXTS:
                continue
            else:
                try:
                    head = fp.read_bytes()[:4096]
                except OSError:
                    continue
                if b"\x00" in head:
                    continue
                text, _ = decode_text(fp.read_bytes())
            matched = 0
            for i, line in enumerate(text.splitlines(), 1):
                if q in line.lower():
                    hits.append({"path": rel, "match": "content", "line": i, "text": line.strip()[:240]})
                    matched += 1
                    if len(hits) >= max_results:
                        return hits, True
                    if matched >= 3:
                        break
    return hits, truncated


async def fs_search_run(args: FsSearchArgs) -> str:
    session_id, _ = _ids()
    try:
        root, roots = await load_roots()
        target = resolve_in_roots(args.path, roots, must_exist=True)
        if not target.is_dir():
            return fail("搜索起点必须是目录", code="not_a_dir")
    except WorkspaceError as exc:
        return fail(str(exc), code="path_denied")
    hits, truncated = await asyncio.to_thread(
        _search_sync, root, target, args.query, args.max_results, args.include_content
    )
    rel = rel_display(target, root)
    summary = f"在 {rel} 中搜索「{args.query}」：命中 {len(hits)} 处" + ("（已截断）" if truncated else "")
    await audit(session_id, "fs_search", "search", rel, summary=summary, detail={"query": args.query, "hits": len(hits)})
    return ok(summary, {"query": args.query, "path": rel, "hits": hits, "count": len(hits)}, truncated=truncated)


# ---------------------------------------------------------------------------
# fs_write
# ---------------------------------------------------------------------------


class FsWriteArgs(BaseModel):
    path: str = Field(description="文件路径，相对工作区根目录")
    content: str = Field(description="要写入的完整文本内容（UTF-8）")
    mode: Literal["auto", "create", "overwrite", "append"] = Field(
        default="auto", description="auto：不存在则新建、存在则覆盖（覆盖会请求用户确认）；create 仅新建；overwrite 覆盖；append 追加"
    )


async def fs_write_run(args: FsWriteArgs) -> str:
    session_id, _ = _ids()
    try:
        root, roots = await load_roots()
        target = resolve_in_roots(args.path, roots)
    except WorkspaceError as exc:
        await audit(session_id, "fs_write", "write", args.path, ok=False, summary=str(exc))
        return fail(str(exc), code="path_denied")
    if target.is_dir():
        return fail(f"{args.path} 是目录，不能当文件写入", code="is_dir")
    rel = rel_display(target, root)
    exists = target.exists()
    if exists and args.mode == "create":
        return fail(f"文件已存在：{rel}（mode=create 不会覆盖）", code="exists")
    op = ("overwrite" if args.mode in ("auto", "overwrite") else "append") if exists else "create"

    old_text = ""
    if exists:
        try:
            old_text, _ = decode_text(target.read_bytes())
        except OSError:
            old_text = ""
    new_text = old_text + args.content if op == "append" else args.content

    # 所有写文件操作都会先经过批准卡片（四要素：权限 / 工作方式 / 下一步 / 怎么做）；
    # 低风险（新建、追加且体积不大）可「批准并记住此类操作」，覆盖与大于 1MB 的写入每次必问。
    size_in = len(args.content.encode("utf-8"))
    big_write = size_in > 1024 * 1024
    permission = "写文件"
    method = f"fs_write(path={rel}, mode={op}, 写入 {len(args.content)} 字符)"
    if op == "create":
        title = f"新建文件 {rel}"
        summary_detail = f"将在工作区新建文件 {rel}（{len(args.content)} 字符，{len(args.content.splitlines())} 行）"
        payload = {
            "path": rel,
            "abs_path": str(target),
            "mode": op,
            "size_before": 0,
            "size_after": size_in,
            "detail": f"新文件，{len(args.content.splitlines())} 行；写入后可撤销",
        }
        risk = "high" if big_write else "low"
        dec = await _confirm(
            title,
            summary_detail,
            payload,
            permission=permission,
            method=method,
            next_step=f"在工作区新建文件 {rel} 并写入 {len(args.content)} 字符",
            how=rel,
            risk=risk,
            remember_key="fs_write:create" if not big_write else None,
        )
    else:
        diff, diff_trunc = _make_diff(old_text, new_text, rel)
        before, after = len(old_text.encode("utf-8")), len(new_text.encode("utf-8"))
        title = f"{'覆盖写入' if op == 'overwrite' else '追加写入'} {rel}"
        payload = {
            "path": rel,
            "abs_path": str(target),
            "mode": op,
            "size_before": before,
            "size_after": after,
            "diff": diff,
            "diff_truncated": diff_trunc,
            "detail": f"原文件 {len(old_text.splitlines())} 行，写入后 {len(new_text.splitlines())} 行",
        }
        is_low = op == "append" and not big_write
        dec = await _confirm(
            title,
            f"将修改已有文件 {rel}（{before} B → {after} B）",
            payload,
            permission=permission,
            method=method,
            next_step=f"{'把内容追加到' if op == 'append' else '用新内容覆盖'} {rel}（原文件会先备份，可撤销）",
            how=f"{rel}（{'追加' if op == 'append' else '覆盖'} {len(args.content)} 字符）",
            risk="low" if is_low else "high",
            remember_key="fs_write:append" if is_low else None,
        )
    if dec.get("decision") != "approve":
        reason = dec.get("reason") or "用户拒绝了写入"
        await audit(session_id, "fs_write", "write", rel, ok=False, summary=f"未执行：{reason}")
        return fail(f"写入未执行：{reason}", code="approval_denied")

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        backup_path = ""
        if exists:
            backup_path, _ = await asyncio.to_thread(backup_target, target)
        await asyncio.to_thread(target.write_text, new_text, "utf-8")
        st = target.stat()
    except OSError as exc:
        await audit(session_id, "fs_write", "write", rel, ok=False, summary=f"写入失败：{exc}")
        return fail(f"写入 {rel} 失败：{exc}", code="io_error")

    kind = "write" if exists else "create"
    change_id = await add_change(
        session_id,
        "fs_write",
        path=target,
        kind=kind,
        existed=exists,
        backup_path=backup_path,
        note=f"{op} {len(args.content)} chars",
    )
    await session_state.record_artifact(session_id, rel, kind="file", title=rel)
    summary = f"{'已覆盖' if exists else '已创建'} {rel}（{st.st_size} 字节，{len(new_text.splitlines())} 行）"
    await audit(
        session_id, "fs_write", "write", rel, summary=summary,
        detail={"size": st.st_size, "mode": op, "change_id": change_id},
    )
    return ok(
        summary,
        {
            "path": rel,
            "abs_path": str(target),
            "size": st.st_size,
            "mtime": file_meta(target, root)["mtime"],
            "operation": op,
            "created": not exists,
            "change_id": change_id,
        },
    )


# ---------------------------------------------------------------------------
# fs_delete
# ---------------------------------------------------------------------------


class FsDeleteArgs(BaseModel):
    path: str = Field(description="要删除的文件或目录，相对工作区根目录")
    recursive: bool = Field(default=False, description="删除目录时必须为 true（会连同其中所有内容一起删除）")


def _dir_stats(path: Path) -> tuple[int, int]:
    files = 0
    size = 0
    for p in path.rglob("*"):
        if p.is_file():
            files += 1
            try:
                size += p.stat().st_size
            except OSError:
                pass
    return files, size


async def fs_delete_run(args: FsDeleteArgs) -> str:
    session_id, _ = _ids()
    try:
        root, roots = await load_roots()
        target = resolve_in_roots(args.path, roots, must_exist=True)
    except WorkspaceError as exc:
        await audit(session_id, "fs_delete", "delete", args.path, ok=False, summary=str(exc))
        return fail(str(exc), code="path_denied")
    if any(target == r for r in roots):
        return fail("不能删除工作区根目录或已授权的目录本身", code="protected")
    rel = rel_display(target, root)
    is_dir = target.is_dir()
    if is_dir and not args.recursive:
        return fail(f"{rel} 是目录，确实要连同其中内容一起删除时请传 recursive=true", code="need_recursive")
    if is_dir:
        files, size = await asyncio.to_thread(_dir_stats, target)
        payload = {"path": rel, "abs_path": str(target), "kind": "dir", "files": files, "size": size,
                   "detail": f"目录，包含 {files} 个文件，共 {size} 字节；会先备份为 zip，可撤销"}
        title = f"删除目录 {rel}"
        summary_detail = f"将删除目录 {rel}（含 {files} 个文件，{size} 字节）"
    else:
        size = target.stat().st_size
        payload = {"path": rel, "abs_path": str(target), "kind": "file", "size": size,
                   "detail": f"文件，{size} 字节；会先备份，可撤销"}
        title = f"删除文件 {rel}"
        summary_detail = f"将删除文件 {rel}（{size} 字节）"

    dec = await _confirm(
        title,
        summary_detail,
        payload,
        kind="file_delete",
        permission="删除文件" if not is_dir else "删除目录",
        method=f"fs_delete(path={rel}, recursive={str(args.recursive).lower()})",
        next_step=summary_detail + "（先备份，可撤销）",
        how=rel,
        risk="high",
    )
    if dec.get("decision") != "approve":
        reason = dec.get("reason") or "用户拒绝了删除"
        await audit(session_id, "fs_delete", "delete", rel, ok=False, summary=f"未执行：{reason}")
        return fail(f"删除未执行：{reason}", code="approval_denied")

    try:
        backup_path, _ = await asyncio.to_thread(backup_target, target)
        if is_dir:
            await asyncio.to_thread(shutil.rmtree, target)
        else:
            await asyncio.to_thread(target.unlink)
    except OSError as exc:
        await audit(session_id, "fs_delete", "delete", rel, ok=False, summary=f"删除失败：{exc}")
        return fail(f"删除 {rel} 失败：{exc}", code="io_error")

    change_id = await add_change(
        session_id, "fs_delete", path=target, kind="delete_dir" if is_dir else "delete",
        existed=True, backup_path=backup_path, note=rel,
    )
    summary = f"已删除{'目录' if is_dir else '文件'} {rel}" + (f"（{files} 个文件）" if is_dir else f"（{size} 字节）")
    await audit(session_id, "fs_delete", "delete", rel, summary=summary, detail={"change_id": change_id, "size": size})
    return ok(
        summary,
        {"path": rel, "kind": "dir" if is_dir else "file", "size": size, "change_id": change_id, "can_undo": True},
    )


# ---------------------------------------------------------------------------
# fs_move
# ---------------------------------------------------------------------------


class FsMoveArgs(BaseModel):
    src: str = Field(description="源路径（文件或目录），相对工作区根目录")
    dst: str = Field(description="目标路径；若目标是已存在的目录则移动到该目录下")


async def fs_move_run(args: FsMoveArgs) -> str:
    session_id, _ = _ids()
    try:
        root, roots = await load_roots()
        src = resolve_in_roots(args.src, roots, must_exist=True)
        dst = resolve_in_roots(args.dst, roots)
    except WorkspaceError as exc:
        await audit(session_id, "fs_move", "move", args.src, ok=False, summary=str(exc))
        return fail(str(exc), code="path_denied")
    if any(src == r for r in roots):
        return fail("不能移动工作区根目录", code="protected")
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        return fail(f"目标已存在：{rel_display(dst, root)}，请先删除或换一个路径", code="exists")
    if src.is_dir() and (dst == src or src in dst.parents):
        return fail("不能把目录移动到它自己里面", code="invalid_target")
    src_rel, dst_rel = rel_display(src, root), rel_display(dst, root)
    is_dir = src.is_dir()
    size = None if is_dir else src.stat().st_size
    dec = await _confirm(
        f"移动 {src_rel} → {dst_rel}",
        f"将把{'目录' if is_dir else '文件'} {src_rel} 移动到 {dst_rel}",
        {"src": src_rel, "dst": dst_rel, "abs_src": str(src), "abs_dst": str(dst), "kind": "dir" if is_dir else "file", "size": size},
        kind="file_move",
        permission="移动文件",
        method=f"fs_move(src={src_rel}, dst={dst_rel})",
        next_step=f"把{'目录' if is_dir else '文件'} {src_rel} 移动到 {dst_rel}（可撤销）",
        how=f"{src_rel} → {dst_rel}",
        risk="high",
    )
    if dec.get("decision") != "approve":
        reason = dec.get("reason") or "用户拒绝了移动"
        await audit(session_id, "fs_move", "move", src_rel, ok=False, summary=f"未执行：{reason}")
        return fail(f"移动未执行：{reason}", code="approval_denied")
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.move, str(src), str(dst))
    except OSError as exc:
        await audit(session_id, "fs_move", "move", src_rel, ok=False, summary=f"移动失败：{exc}")
        return fail(f"移动失败：{exc}", code="io_error")
    change_id = await add_change(
        session_id, "fs_move", path=src, new_path=str(dst), kind="move", existed=True, note=f"{src_rel} -> {dst_rel}"
    )
    await session_state.record_artifact(session_id, dst_rel, kind="dir" if is_dir else "file", title=dst_rel)
    summary = f"已移动 {src_rel} → {dst_rel}"
    await audit(session_id, "fs_move", "move", src_rel, summary=summary, detail={"dst": dst_rel, "change_id": change_id})
    return ok(summary, {"src": src_rel, "dst": dst_rel, "kind": "dir" if is_dir else "file", "change_id": change_id})


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------

register(
    ToolSpec(
        name="fs_list",
        display_name="列目录",
        description=(
            "列出工作区内的目录内容，返回每个条目的路径、类型（dir/file）、大小、修改时间。"
            "路径相对于工作区根目录（用 . 表示根目录）。需要看多级结构时把 depth 设为 2-3。"
        ),
        category="files",
        args_model=FsListArgs,
        handler=fs_list_run,
    )
)

register(
    ToolSpec(
        name="fs_read",
        display_name="读取文件",
        description=(
            "读取工作区内的文件。文本/代码按行返回；xlsx/docx/pptx/pdf 会自动抽取文字和表格（xlsx 返回各工作表前若干行，"
            "适合直接读取 sales.xlsx 这类表格）；返回 JSON 含 path、size、mtime、truncated、content。"
            "大文件用 start_line / max_lines / max_chars 分页读取，不要重复读同一段。"
        ),
        category="files",
        args_model=FsReadArgs,
        handler=fs_read_run,
    )
)

register(
    ToolSpec(
        name="fs_search",
        display_name="搜索文件",
        description=(
            "在工作区内按关键词搜索文件名和文本内容（include_content=true 同时搜内容，false 只匹配文件名），"
            "path 指定搜索起点目录，max_results 1-100 默认 30；自动跳过 .git / node_modules / .venv、二进制与超大文件，"
            "单文件最多返回 3 行命中。不确定文件在哪时用它快速定位，再用 fs_read 读完整内容；"
            "返回超过上限置 truncated=true。失败 code=path_denied / not_a_dir。"
        ),
        category="files",
        args_model=FsSearchArgs,
        handler=fs_search_run,
    )
)

register(
    ToolSpec(
        name="fs_write",
        display_name="写文件",
        description=(
            "在工作区内新建或写入文本文件（UTF-8）。每次写入前都会弹出批准卡片：新建为低风险（可在当前会话内"
            "「批准并记住此类操作」），覆盖或追加已有文件时卡片会展示 diff，覆盖与大文件写入每次必问；用户同意后才写入，"
            "写前备份、可撤销。写报告、脚本、数据到工作区都用它；生成 docx/xlsx/pptx/pdf/图片请用 create_artifact。"
        ),
        category="files",
        args_model=FsWriteArgs,
        handler=fs_write_run,
        danger=True,
    )
)

register(
    ToolSpec(
        name="fs_delete",
        display_name="删除文件",
        description=(
            "删除工作区内的文件或目录。必须先经用户确认卡片同意（会先备份，可撤销）；删除目录需要 recursive=true。"
            "只在用户明确要求删除时使用。"
        ),
        category="files",
        args_model=FsDeleteArgs,
        handler=fs_delete_run,
        danger=True,
    )
)

register(
    ToolSpec(
        name="fs_move",
        display_name="移动/重命名",
        description=(
            "移动或重命名工作区内的文件/目录，src 与 dst 均写相对工作区根目录的路径；"
            "若 dst 是已存在目录则移入其中。用于整理产物、改名、归档。每次执行前弹确认卡片（写前备份、可撤销），"
            "不能移动授权根目录本身，也不能把目录移进它自己里面。失败时看 code：approval_denied / path_denied / exists / invalid_target。"
        ),
        category="files",
        args_model=FsMoveArgs,
        handler=fs_move_run,
        danger=True,
    )
)
