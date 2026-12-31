"""文档文本抽取：fs_read 与知识库索引共用。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml",
    ".log", ".ini", ".cfg", ".toml", ".xml", ".html", ".htm", ".css", ".js", ".mjs",
    ".cjs", ".ts", ".tsx", ".jsx", ".vue", ".py", ".java", ".c", ".h", ".cpp", ".hpp",
    ".cs", ".go", ".rs", ".rb", ".php", ".sql", ".sh", ".bat", ".ps1", ".env", ".gitignore",
}
DOC_EXTS = {".xlsx", ".xlsm", ".docx", ".pptx", ".pdf"}


class ExtractError(Exception):
    pass


def decode_text(raw: bytes) -> tuple[str, str]:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "latin-1"):
        try:
            text = raw.decode(enc)
            if enc == "latin-1" and raw.count(b"\x00") > 0:
                continue
            return text, enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace"), "utf-8"


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if hasattr(v, "isoformat"):
        try:
            return v.isoformat(sep=" ") if hasattr(v, "hour") else v.isoformat()
        except Exception:  # noqa: BLE001
            return str(v)
    return str(v).replace("\t", " ").replace("\r", " ").replace("\n", " ")


def extract_xlsx(path: Path, *, max_rows: int = 80) -> dict[str, Any]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    parts: list[str] = []
    sheets: list[dict[str, Any]] = []
    try:
        for ws in wb.worksheets:
            rows: list[list[str]] = []
            got_all = True
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= max_rows:
                    got_all = False
                    break
                rows.append([_cell(v) for v in row])
            # 去掉尾部全空行
            while rows and not any(c for c in rows[-1]):
                rows.pop()
            width = max((len(r) for r in rows), default=0)
            lines = []
            for r in rows:
                r = r + [""] * (width - len(r))
                lines.append("\t".join(r))
            total_rows = ws.max_row if ws.max_row is not None else len(rows)
            total_cols = ws.max_column or width
            note = "" if got_all else f"（仅前 {max_rows} 行）"
            parts.append(
                f"### 工作表「{ws.title}」：{total_rows} 行 × {total_cols} 列{note}\n"
                + ("\n".join(lines) if lines else "（空表）")
            )
            sheets.append(
                {
                    "name": ws.title,
                    "rows": total_rows,
                    "cols": total_cols,
                    "preview_rows": len(rows),
                    "truncated": not got_all,
                }
            )
    finally:
        wb.close()
    return {"kind": "xlsx", "text": "\n\n".join(parts), "meta": {"sheets": sheets}}


def extract_docx(path: Path) -> dict[str, Any]:
    import docx

    doc = docx.Document(str(path))
    parts: list[str] = []
    for p in doc.paragraphs:
        text = p.text.strip()
        if not text:
            continue
        style = (p.style.name or "").lower() if p.style is not None else ""
        if style.startswith("heading") or style == "title":
            parts.append(f"## {text}")
        else:
            parts.append(text)
    for ti, table in enumerate(doc.tables, 1):
        rows = []
        for row in table.rows:
            rows.append("\t".join(c.text.strip().replace("\n", " ") for c in row.cells))
        parts.append(f"## 表格 {ti}\n" + "\n".join(rows))
    return {
        "kind": "docx",
        "text": "\n".join(parts),
        "meta": {"paragraphs": len(doc.paragraphs), "tables": len(doc.tables)},
    }


def extract_pptx(path: Path) -> dict[str, Any]:
    from pptx import Presentation

    prs = Presentation(str(path))
    parts: list[str] = []
    for i, slide in enumerate(prs.slides, 1):
        lines: list[str] = [f"## 幻灯片 {i}"]
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    text = "".join(r.text for r in para.runs).strip() or para.text.strip()
                    if text:
                        lines.append(("  " * para.level) + text)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    lines.append("\t".join(c.text.strip().replace("\n", " ") for c in row.cells))
        parts.append("\n".join(lines))
    return {"kind": "pptx", "text": "\n\n".join(parts), "meta": {"slides": len(prs.slides)}}


def extract_pdf(path: Path, *, max_pages: int = 40) -> dict[str, Any]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    total = len(reader.pages)
    parts: list[str] = []
    for i, page in enumerate(reader.pages[:max_pages], 1):
        try:
            text = page.extract_text() or ""
        except Exception:  # noqa: BLE001
            text = ""
        text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
        if text:
            parts.append(f"## 第 {i} 页\n{text}")
    return {
        "kind": "pdf",
        "text": "\n\n".join(parts),
        "meta": {"pages": total, "truncated": total > max_pages},
    }


def extract_html(path: Path) -> str:
    raw = path.read_bytes()
    text, _ = decode_text(raw)
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(text, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return soup.get_text("\n", strip=True)


def extract_document(path: Path, *, max_rows: int = 80) -> dict[str, Any]:
    """抽取常见文档为纯文本。返回 {kind, text, meta}；不支持的类型抛 ExtractError。"""
    ext = path.suffix.lower()
    if not path.exists() or not path.is_file():
        raise ExtractError("文件不存在")
    if ext in TEXT_EXTS:
        if ext in (".html", ".htm"):
            text = extract_html(path)
            return {"kind": "html", "text": text, "meta": {}}
        text, enc = decode_text(path.read_bytes())
        return {"kind": "text", "text": text, "meta": {"encoding": enc}}
    try:
        if ext in (".xlsx", ".xlsm"):
            return extract_xlsx(path, max_rows=max_rows)
        if ext == ".docx":
            return extract_docx(path)
        if ext == ".pptx":
            return extract_pptx(path)
        if ext == ".pdf":
            return extract_pdf(path)
    except ExtractError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ExtractError(f"解析 {ext} 失败：{type(exc).__name__}: {exc}") from exc
    raise ExtractError(f"不支持读取该类型文件（{ext or '无扩展名'}），可尝试用 python_exec 处理")


def is_probably_binary(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            chunk = f.read(4096)
        return b"\x00" in chunk
    except OSError:
        return True
