"""docx_edit：在已有 Word 文档上定点增改并保留原排版，一次调用完成，不写代码反复探测。"""

from __future__ import annotations

import asyncio
import copy
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from pydantic import BaseModel, Field

from app.core import session_state
from app.core.artifacts import preview_html, register_artifact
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

ACTION_DESC = (
    "操作类型：replace（把命中段落文字替换为 text，保留字体/字号/加粗）、"
    "insert_after（在命中段落之后插入 text，\\n 分多段，沿用命中段落样式）、"
    "insert_before（在命中段落之前插入）、append（追加到文档末尾，沿用最后一段样式）、"
    "delete（删除命中段落）、"
    "table_cell（替换第 table_index 个表格第 row 行第 col 列的单元格文字，row/col 从 0 开始）、"
    "table_row（在第 table_index 个表格第 row 行之后插入一行，cells 为各列文字）"
)


class DocxOp(BaseModel):
    action: Literal["replace", "insert_after", "insert_before", "append", "delete", "table_cell", "table_row"] = Field(
        description=ACTION_DESC
    )
    find: str = Field(default="", description="定位文字：按包含匹配查找段落；replace/insert_after/insert_before/delete 必填")
    text: str = Field(default="", description="替换或插入的新文字；可用 \\n 表示多段")
    occurrence: int = Field(default=1, description="匹配第几处（从 1 开始），默认第 1 处")
    table_index: int = Field(default=0, description="表格序号（从 0 开始），table_cell / table_row 使用")
    row: int = Field(default=-1, description="表格行号（从 0 开始，-1 表示末行）")
    col: int = Field(default=-1, description="表格列号（从 0 开始）")
    cells: list[str] = Field(default_factory=list, description="table_row 插入行的各列文字")


class DocxEditArgs(BaseModel):
    path: str = Field(description="源 .docx 路径（相对工作区根目录），例如 resume/XXX简历.docx")
    output: str = Field(default="", description="输出路径；留空则保存为同目录「原文件名-已修改.docx」，不覆盖原文件")
    operations: list[DocxOp] = Field(description="按顺序执行的一组编辑操作；建议一次把所有改动写进这个数组，不要分批反复调用")


def _replace_in_paragraph(p: Paragraph, find: str, text: str) -> bool:
    """在段落内做片段级替换，保留其余文字与各 run 的字体/字号/加粗等格式。"""
    if not find:
        return False
    for r in p.runs:
        if find in r.text:
            r.text = r.text.replace(find, text, 1)
            return True
    full = p.text
    idx = full.find(find)
    if idx < 0:
        return False
    end = idx + len(find)
    pos = 0
    inserted = False
    for r in list(p.runs):
        r_start, r_end = pos, pos + len(r.text)
        pos = r_end
        if r_end <= idx or r_start >= end:
            continue
        before = r.text[: max(0, idx - r_start)]
        after = r.text[max(0, end - r_start) :]
        if not inserted:
            r.text = before + text + after
            inserted = True
        else:
            r.text = before + after
    return inserted


def _set_paragraph_text(p: Paragraph, text: str) -> None:
    """整段替换文字但保留首个 run 的字体/字号/加粗等格式。"""
    runs = p.runs
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r._element.getparent().remove(r._element)
    else:
        p.add_run(text)


def _clone_paragraph(ref: Paragraph, text: str) -> Any:
    """复制参考段落的段落属性与 run 样式，生成同风格的新段落 XML 节点。"""
    new_p = copy.deepcopy(ref._p)
    for child in list(new_p):
        tag = child.tag.split("}")[-1]
        if tag not in ("pPr",):
            new_p.remove(child)
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    r = OxmlElement("w:r")
    sample = next((run for run in ref.runs if run._r.rPr is not None), None)
    if sample is not None:
        r.append(copy.deepcopy(sample._r.rPr))
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    r.append(t)
    new_p.append(r)
    return new_p


def _find_paragraph(doc: Document, needle: str, occurrence: int = 1):
    needle = (needle or "").strip()
    if not needle:
        return None
    hits = [p for p in doc.paragraphs if needle in p.text]
    if 1 <= occurrence <= len(hits):
        return hits[occurrence - 1]
    return None


def _norm(text: str) -> str:
    """归一化段落文本用于查重：忽略空白与全角空格差异。"""
    return re.sub(r"[\s\u3000]+", "", text or "")


def _existing_keys(doc: Document) -> set[str]:
    keys = {_norm(p.text) for p in doc.paragraphs if p.text.strip()}
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    if p.text.strip():
                        keys.add(_norm(p.text))
    return keys


def _apply_ops(doc: Document, ops: list[DocxOp], skipped_out: list[str] | None = None) -> list[str]:
    logs: list[str] = []
    existing = _existing_keys(doc)
    skipped: list[str] = []

    def _insert_lines(lines: list[str], make_p, after_anchor=None, before_anchor=None) -> int:
        count = 0
        for line in lines:
            text = line.strip()
            key = _norm(text)
            if not key:
                continue
            if key in existing:
                skipped.append(text[:60])
                continue
            new_p = make_p(text)
            if after_anchor is not None:
                after_anchor.addnext(new_p)
                after_anchor = new_p
            elif before_anchor is not None:
                before_anchor.addprevious(new_p)
            else:
                doc.add_paragraph(text)
            existing.add(key)
            count += 1
        return count

    for op in ops:
        act = op.action
        if act == "append":
            lines = [s for s in (op.text or "").split("\n") if s.strip()]
            ref = next((p for p in reversed(doc.paragraphs) if p.text.strip()), None)
            n = _insert_lines(
                lines,
                lambda s, r=ref: _clone_paragraph(r, s) if r is not None else s,
                after_anchor=ref._p if ref is not None else None,
            )
            logs.append(f"append ×{n}")
            continue

        if act in ("table_cell", "table_row"):
            if not (0 <= op.table_index < len(doc.tables)):
                raise ValueError(f"找不到第 {op.table_index} 个表格（共 {len(doc.tables)} 个）")
            tbl = Table(doc.tables[op.table_index]._tbl, doc)
            rows = tbl.rows
            if not rows:
                raise ValueError("表格没有行")
            if act == "table_cell":
                r = (len(rows) - 1) if op.row < 0 else op.row
                c = op.col
                if not (0 <= r < len(rows)) or not (0 <= c < len(rows[r].cells)):
                    raise ValueError(f"单元格位置越界：row={r}, col={c}")
                cell = rows[r].cells[c]
                ref = next((p for p in cell.paragraphs if p.text.strip()), cell.paragraphs[0])
                _set_paragraph_text(ref, op.text)
                for extra in cell.paragraphs:
                    if extra._p is not ref._p:
                        extra._element.getparent().remove(extra._element)
                logs.append(f"table_cell[{op.table_index},{r},{c}]")
            else:
                r = (len(rows) - 1) if op.row < 0 else op.row
                if not (0 <= r < len(rows)):
                    raise ValueError(f"表格行号越界：row={r}")
                new_row = copy.deepcopy(rows[r]._tr)
                cells_xml = [c for c in new_row if c.tag.split("}")[-1] == "tc"]
                values = op.cells or [""] * len(cells_xml)
                from docx.oxml import OxmlElement
                from docx.oxml.ns import qn

                for idx, tc in enumerate(cells_xml):
                    for child in list(tc):
                        if child.tag.split("}")[-1] == "p":
                            tc.remove(child)
                    p = OxmlElement("w:p")
                    r_el = OxmlElement("w:r")
                    t = OxmlElement("w:t")
                    t.set(qn("xml:space"), "preserve")
                    t.text = values[idx] if idx < len(values) else ""
                    r_el.append(t)
                    p.append(r_el)
                    tc.append(p)
                rows[r]._tr.addnext(new_row)
                logs.append(f"table_row[{op.table_index}, after {r}]")
            continue

        p = _find_paragraph(doc, op.find, op.occurrence)
        if p is None:
            raise ValueError(f"找不到匹配段落：{op.find!r}（第 {op.occurrence} 处）")
        if act == "replace":
            _replace_in_paragraph(p, op.find, op.text)
            existing.discard(_norm(op.find))
            if op.text.strip():
                existing.add(_norm(op.text))
            logs.append(f"replace：{op.find[:20]}")
        elif act == "delete":
            existing.discard(_norm(p.text))
            p._p.getparent().remove(p._p)
            logs.append(f"delete：{op.find[:20]}")
        elif act in ("insert_after", "insert_before"):
            lines = [s for s in (op.text or "").split("\n") if s.strip()]
            n = _insert_lines(
                lines,
                lambda s, r=p: _clone_paragraph(r, s),
                after_anchor=p._p if act == "insert_after" else None,
                before_anchor=p._p if act == "insert_before" else None,
            )
            logs.append(f"{act} ×{n}")
    if skipped:
        logs.append(f"跳过重复段落 ×{len(skipped)}")
        if skipped_out is not None:
            skipped_out.extend(skipped)
    return logs


def _read_preview_spec(doc: Document, title: str) -> dict[str, Any]:
    paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    return {"title": title, "sections": [{"paragraphs": paras[:120]}]}


async def docx_edit_run(args: DocxEditArgs) -> str:
    ctx = current_ctx()
    session_id = ctx.session_id if ctx else ""
    try:
        root, roots = await load_roots()
        src = resolve_in_roots(args.path, roots)
        out = resolve_in_roots(args.output, roots) if args.output.strip() else src.with_name(f"{src.stem}-已修改{src.suffix}")
        explicit_overwrite = bool(args.output.strip()) and out.resolve() == src.resolve()
    except WorkspaceError as exc:
        await audit(session_id, "docx_edit", "edit", args.path, ok=False, summary=str(exc))
        return fail(str(exc), code="path_denied")
    if not src.exists() or src.is_dir():
        return fail(f"找不到源文件 {args.path}", code="path_denied")
    if src.suffix.lower() != ".docx" or out.suffix.lower() != ".docx":
        return fail("docx_edit 只支持 .docx 文件", code="invalid_args")
    if not args.operations:
        return fail("operations 不能为空", code="invalid_args")
    # 用户选择「另存新版本」：目标文件已存在时自动递增 -v2/-v3，不覆盖上一版
    if not explicit_overwrite and out.exists():
        n = 2
        while n < 100 and out.with_name(f"{out.stem}-v{n}{out.suffix}").exists():
            n += 1
        out = out.with_name(f"{out.stem}-v{n}{out.suffix}")
    rel_src = rel_display(src, root)
    rel_out = rel_display(out, root)

    def _work() -> tuple[list[str], dict[str, Any], str, list[str]]:
        doc = Document(str(src))
        skipped: list[str] = []
        logs = _apply_ops(doc, args.operations, skipped_out=skipped)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f"{out.stem}.__tmp_{uuid.uuid4().hex[:8]}{out.suffix}")
        try:
            doc.save(str(tmp))
            backup = ""
            if out.exists():
                backup, _ = backup_target(out)
            tmp.replace(out)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        preview_spec = _read_preview_spec(Document(str(out)), out.stem)
        return logs, preview_spec, backup, skipped

    try:
        logs, preview_spec, backup_path, skipped = await asyncio.to_thread(_work)
    except Exception as exc:  # noqa: BLE001
        msg = f"编辑 Word 失败：{type(exc).__name__}: {str(exc)[:300]}"
        await audit(session_id, "docx_edit", "edit", rel_src, ok=False, summary=msg)
        return fail(msg, code="edit_failed")

    existed = bool(backup_path)
    size = out.stat().st_size
    preview = ""
    try:
        preview = preview_html("docx", out.stem, preview_spec)
    except Exception:  # noqa: BLE001
        preview = ""
    art = await register_artifact(session_id, out, "docx", title=out.stem, spec=preview_spec, preview=preview)
    change_id = await add_change(
        session_id,
        "docx_edit",
        path=out,
        kind="write" if existed else "create",
        existed=existed,
        backup_path=backup_path,
        note=f"edit docx ({len(logs)} ops)",
    )
    await session_state.record_artifact(session_id, rel_out, kind="docx", title=out.stem)
    mtime = datetime.fromtimestamp(out.stat().st_mtime, tz=timezone.utc).isoformat()
    summary = f"已按 {len(logs)} 项修改编辑 Word：{rel_out}（{size} 字节，保留原排版）"
    if skipped:
        summary += f"，已自动跳过 {len(skipped)} 条重复段落"
    if rel_out == rel_src:
        summary += "，原文件已备份可撤销"
    await audit(
        session_id, "docx_edit", "edit", rel_out, summary=summary,
        detail={"source": rel_src, "operations": logs, "skipped_duplicates": skipped, "change_id": change_id, "artifact_id": art["id"]},
    )
    return ok(
        summary + "，可在界面预览",
        {
            "path": rel_out,
            "source": rel_src,
            "abs_path": str(out),
            "size": size,
            "mtime": mtime,
            "kind": "docx",
            "title": out.stem,
            "operations": logs,
            "skipped_duplicates": skipped,
            "change_id": change_id,
            "artifact_id": art["id"],
            "preview": {"id": art["id"], "kind": "docx", "title": out.stem, "path": rel_out, "size": size},
            "note": "原排版、字体、表格样式已保留；可在界面预览、用本机程序打开或下载。",
        },
    )


_DESC = (
    "在已有 .docx 上定点增改内容并保留原排版（字体、字号、段落与表格样式），一次调用完成所有改动。"
    "用于「改简历 / 补充项目经历 / 替换某段文字 / 给 Word 加内容」等任务，不要写代码反复读取文档结构。"
    "默认另存为「原文件名-已修改.docx」，目标已存在时自动递增 -v2/-v3 新版本，不覆盖上一版；"
    "只有 output 显式等于 path 时才覆盖（会先备份）。自动跳过与原文重复的新段落。"
    "先 fs_read 读取原文了解现有段落，再把全部修改放进一次 operations 数组；标题行与要点行样式不同时分别用各自锚点插入。"
)

register(
    ToolSpec(
        name="docx_edit",
        display_name="编辑 Word",
        description=_DESC,
        category="files",
        args_model=DocxEditArgs,
        handler=docx_edit_run,
        danger=True,
    )
)
