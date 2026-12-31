"""交付物生成：pptx / docx / xlsx / pdf / 图片，以及内嵌预览 HTML。

spec 是一份对模型友好的结构化描述（见各 generate_* 函数支持的字段）；
所有文字内容在预览 HTML 中都会被转义，预览 iframe 也关闭脚本执行。
"""

from __future__ import annotations

import html as _html
import json
import math
from pathlib import Path
from typing import Any

from app.db.models import Artifact
from app.db.session import SessionLocal

PALETTE = ["#B8862B", "#2F8F6B", "#C9962F", "#C2410C", "#8B5CF6", "#0E7490", "#BE185D", "#64748B"]
INK = "#161A22"
MUTED = "#667085"
BORDER = "#E4E7EC"


def esc(s: Any) -> str:
    return _html.escape(str(s if s is not None else ""))


def fmt_num(v: Any) -> str:
    try:
        f = float(v)
    except Exception:  # noqa: BLE001
        return str(v)
    if abs(f - round(f)) < 1e-9:
        return f"{int(round(f)):,}"
    return f"{f:,.2f}"


def _num(v: Any) -> float:
    try:
        return float(v)
    except Exception:  # noqa: BLE001
        return 0.0


def _norm_chart(chart: Any) -> dict[str, Any] | None:
    if not isinstance(chart, dict):
        return None
    cats = chart.get("categories") or chart.get("labels") or []
    series = []
    for s in chart.get("series") or []:
        if isinstance(s, dict):
            series.append({"name": str(s.get("name", "数值")), "values": [_num(v) for v in (s.get("values") or [])]})
    if not series and chart.get("values"):
        series.append({"name": str(chart.get("name", "数值")), "values": [_num(v) for v in chart.get("values") or []]})
    if not cats or not series:
        return None
    return {
        "type": str(chart.get("type", "bar")).lower(),
        "title": str(chart.get("title", "") or ""),
        "categories": [str(c) for c in cats],
        "series": series,
    }


def _norm_table(table: Any) -> dict[str, Any] | None:
    if not isinstance(table, dict):
        return None
    headers = [str(h) for h in (table.get("headers") or [])]
    rows = [[c for c in r] for r in (table.get("rows") or []) if isinstance(r, (list, tuple))]
    if not headers and rows:
        headers = [str(c) for c in rows[0]]
        rows = rows[1:]
    if not headers:
        return None
    width = len(headers)
    rows = [list(r) + [""] * (width - len(r)) for r in rows]
    return {"headers": headers, "rows": [r[:width] for r in rows]}


# ===========================================================================
# PPTX 生成
# ===========================================================================


def generate_pptx(path: Path, spec: dict[str, Any]) -> None:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Emu, Inches, Pt

    ACCENT = RGBColor(0x9A, 0x62, 0x18)
    ACCENT_SOFT = RGBColor(0xEE, 0xF3, 0xFF)
    INK_C = RGBColor(0x16, 0x1A, 0x22)
    MUTED_C = RGBColor(0x66, 0x70, 0x85)
    LINE_C = RGBColor(0xE6, 0xE8, 0xEC)
    LIGHT_C = RGBColor(0xF5, 0xF7, 0xFA)
    WHITE = RGBColor(0xFF, 0xFF, 0xFF)
    FONT = "Microsoft YaHei"
    palette_rgb = [RGBColor.from_string(p.lstrip("#")) for p in PALETTE]

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    total_slides = 1 + len([s for s in (spec.get("slides") or []) if isinstance(s, dict)])
    prs.core_properties.title = str(spec.get("title", ""))[:200]
    prs.core_properties.author = "Agent 测试版"

    def set_font(run, size: float = 14, bold: bool = False, color: RGBColor = INK_C) -> None:
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.name = FONT
        run.font.color.rgb = color
        rpr = run._r.get_or_add_rPr()
        for tag in ("a:ea", "a:cs"):
            el = rpr.find(qn(tag))
            if el is None:
                el = rpr.makeelement(qn(tag), {})
                rpr.append(el)
            el.set("typeface", FONT)

    def rect(slide, left, top, width, height, fill: RGBColor, shape=MSO_SHAPE.RECTANGLE):
        sp = slide.shapes.add_shape(shape, left, top, width, height)
        sp.fill.solid()
        sp.fill.fore_color.rgb = fill
        sp.line.fill.background()
        try:
            sp.shadow.inherit = False
        except Exception:  # noqa: BLE001
            pass
        return sp

    def text_box(slide, left, top, width, height, text: str, size: float = 14, bold: bool = False,
                 color: RGBColor = INK_C, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, spacing: float = 1.2):
        tb = slide.shapes.add_textbox(left, top, width, height)
        tf = tb.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        tf.margin_left = tf.margin_right = Inches(0.04)
        tf.margin_top = tf.margin_bottom = Inches(0.02)
        for i, line in enumerate(str(text).split("\n")):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = align
            p.line_spacing = spacing
            r = p.add_run()
            r.text = line
            set_font(r, size, bold, color)
        return tb

    def add_footer(slide, page: int) -> None:
        rect(slide, Inches(0.6), Inches(7.02), Inches(12.13), Emu(9525), LINE_C)
        text_box(slide, Inches(0.6), Inches(7.08), Inches(6), Inches(0.3), "Agent 测试版 · 自动生成", 9, False, MUTED_C)
        text_box(slide, Inches(11.2), Inches(7.08), Inches(1.53), Inches(0.3), f"{page} / {total_slides}", 9, False, MUTED_C, PP_ALIGN.RIGHT)

    def add_chart(slide, chart_spec: dict, left, top, width, height, palette_base: int = 0) -> None:
        ctype_name = chart_spec["type"]
        ctype = {
            "bar": XL_CHART_TYPE.COLUMN_CLUSTERED,
            "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
            "hbar": XL_CHART_TYPE.BAR_CLUSTERED,
            "line": XL_CHART_TYPE.LINE_MARKERS,
            "pie": XL_CHART_TYPE.PIE,
            "doughnut": XL_CHART_TYPE.DOUGHNUT,
        }.get(ctype_name, XL_CHART_TYPE.COLUMN_CLUSTERED)
        cats = chart_spec["categories"]
        series = chart_spec["series"]
        n = len(cats)
        cd = CategoryChartData()
        cd.categories = cats
        for s in series:
            vals = list(s["values"])[:n] + [0.0] * max(0, n - len(s["values"]))
            cd.add_series(s["name"][:60], vals[:n])
        gf = slide.shapes.add_chart(ctype, left, top, width, height, cd)
        chart = gf.chart
        try:
            chart.font.name = FONT
            chart.font.size = Pt(10)
            chart.font.color.rgb = MUTED_C
        except Exception:  # noqa: BLE001
            pass
        if chart_spec.get("title"):
            chart.has_title = True
            chart.chart_title.text_frame.text = chart_spec["title"][:80]
            for p in chart.chart_title.text_frame.paragraphs:
                for r in p.runs:
                    set_font(r, 13, True, INK_C)
        else:
            chart.has_title = False
        if ctype_name in ("pie", "doughnut"):
            chart.has_legend = True
            chart.legend.position = XL_LEGEND_POSITION.RIGHT
            chart.legend.include_in_layout = False
            chart.legend.font.size = Pt(11)
            plot = chart.plots[0]
            plot.has_data_labels = True
            dl = plot.data_labels
            dl.show_percentage = True
            dl.show_value = False
            dl.show_category_name = False
            dl.font.size = Pt(10)
            try:
                ser = chart.series[0]
                for i in range(min(n, 12)):
                    pt = ser.points[i]
                    pt.format.fill.solid()
                    pt.format.fill.fore_color.rgb = palette_rgb[(i + palette_base) % len(palette_rgb)]
            except Exception:  # noqa: BLE001
                pass
        else:
            chart.has_legend = len(series) > 1
            if chart.has_legend:
                chart.legend.position = XL_LEGEND_POSITION.BOTTOM
                chart.legend.include_in_layout = False
                chart.legend.font.size = Pt(10)
            plot = chart.plots[0]
            try:
                plot.gap_width = 70
            except Exception:  # noqa: BLE001
                pass
            try:
                plot.has_data_labels = True
                dl = plot.data_labels
                dl.font.size = Pt(9)
                dl.number_format = "#,##0.##"
                dl.number_format_is_linked = False
            except Exception:  # noqa: BLE001
                pass
            for i, s in enumerate(chart.series):
                color = palette_rgb[(i + palette_base) % len(palette_rgb)]
                try:
                    if ctype_name == "line":
                        s.format.line.color.rgb = color
                        s.format.line.width = Pt(2.25)
                    else:
                        s.format.fill.solid()
                        s.format.fill.fore_color.rgb = color
                except Exception:  # noqa: BLE001
                    pass
            try:
                va = chart.value_axis
                va.has_major_gridlines = True
                va.major_gridlines.format.line.color.rgb = LINE_C
                va.tick_labels.font.size = Pt(10)
                va.format.line.fill.background()
                ca = chart.category_axis
                ca.tick_labels.font.size = Pt(10)
                ca.format.line.color.rgb = LINE_C
            except Exception:  # noqa: BLE001
                pass
        _ = width, height

    # ---------------- 封面 ----------------
    slide = prs.slides.add_slide(blank)
    rect(slide, 0, 0, prs.slide_width, prs.slide_height, WHITE)
    rect(slide, Inches(9.3), Inches(-1.2), Inches(5.6), Inches(5.6), ACCENT_SOFT, MSO_SHAPE.OVAL)
    rect(slide, Inches(11.1), Inches(4.7), Inches(8.0), Inches(4.2), RGBColor(0xE3, 0xEC, 0xFF), MSO_SHAPE.OVAL)
    text_box(slide, Inches(0.9), Inches(0.7), Inches(7.5), Inches(0.4), "AGENT 测试版 · 自动生成", 11, True, ACCENT)
    rect(slide, Inches(0.9), Inches(2.55), Inches(1.1), Inches(0.09), ACCENT)
    title_text = str(spec.get("title") or "演示文稿")
    title_size = 40 if len(title_text) <= 22 else (32 if len(title_text) <= 40 else 26)
    text_box(slide, Inches(0.9), Inches(2.85), Inches(11.2), Inches(2.2), title_text, title_size, True, INK_C, spacing=1.12)
    subtitle = str(spec.get("subtitle") or "")
    if subtitle:
        text_box(slide, Inches(0.9), Inches(5.25), Inches(10.5), Inches(0.9), subtitle, 18, False, MUTED_C)
    footer = str(spec.get("footer") or spec.get("date") or "")
    if footer:
        text_box(slide, Inches(0.9), Inches(6.55), Inches(8), Inches(0.4), footer, 12, False, MUTED_C)

    page = 1
    for s in [x for x in (spec.get("slides") or []) if isinstance(x, dict)]:
        page += 1
        slide = prs.slides.add_slide(blank)
        rect(slide, 0, 0, prs.slide_width, prs.slide_height, WHITE)
        rect(slide, Inches(0.6), Inches(0.5), Inches(0.16), Inches(0.56), ACCENT)
        title = str(s.get("title") or f"第 {page - 1} 部分")
        text_box(slide, Inches(0.92), Inches(0.4), Inches(11.7), Inches(0.78), title, 26 if len(title) <= 26 else 21, True, INK_C, anchor=MSO_ANCHOR.MIDDLE)
        rect(slide, Inches(0.6), Inches(1.3), Inches(12.13), Emu(12700), LINE_C)

        bullets_raw = s.get("bullets") or s.get("points") or []
        bullets: list[tuple[str, int]] = []
        for b in bullets_raw:
            if isinstance(b, dict):
                bullets.append((str(b.get("text", "")), int(b.get("level", 0) or 0)))
            elif b is not None and str(b).strip():
                bullets.append((str(b), 0))
        table = _norm_table(s.get("table"))
        chart = _norm_chart(s.get("chart"))
        kpis = [k for k in (s.get("kpis") or []) if isinstance(k, dict)]
        notes = str(s.get("notes") or "")
        if notes:
            slide.notes_slide.notes_text_frame.text = notes

        top = Inches(1.6)
        bottom = Inches(6.85)
        full_w = Inches(12.13)
        left = Inches(0.6)

        has_visual = bool(table or chart)
        if kpis:
            k = min(len(kpis), 4)
            gap = Inches(0.25)
            card_w = int((full_w - gap * (k - 1)) / k)
            for i, kp in enumerate(kpis[:4]):
                x = left + i * (card_w + gap)
                rect(slide, x, top, card_w, Inches(1.25), LIGHT_C, MSO_SHAPE.ROUNDED_RECTANGLE)
                text_box(slide, x + Inches(0.22), top + Inches(0.12), card_w - Inches(0.44), Inches(0.35), str(kp.get("label", "")), 11, False, MUTED_C)
                text_box(slide, x + Inches(0.22), top + Inches(0.46), card_w - Inches(0.44), Inches(0.62), str(kp.get("value", "")), 24, True, ACCENT)
            top = top + Inches(1.55)
            if not bullets and not has_visual:
                bottom = Inches(6.85)

        content_h = bottom - top
        if bullets and has_visual:
            text_w = Inches(5.25)
            vis_left = Inches(6.35)
            vis_w = Inches(6.38)
        elif bullets:
            text_w = full_w
            vis_left = left
            vis_w = full_w
        else:
            text_w = Inches(0)
            vis_left = left
            vis_w = full_w

        if bullets:
            tb = slide.shapes.add_textbox(left, top, text_w, content_h)
            tf = tb.text_frame
            tf.word_wrap = True
            tf.margin_left = tf.margin_right = Inches(0.04)
            tf.margin_top = Inches(0.02)
            count = len(bullets)
            size = 18 if count <= 5 else (16 if count <= 7 else 14)
            for i, (text, level) in enumerate(bullets):
                p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                p.level = min(max(level, 0), 3)
                p.space_after = Pt(9 if count <= 6 else 6)
                p.line_spacing = 1.18
                prefix = "• " if level == 0 else "– "
                r = p.add_run()
                r.text = prefix + text
                set_font(r, size - (2 if level > 0 else 0), level == 0 and i == 0, ACCENT if (level == 0 and i == 0) else INK_C)

        if chart:
            chart_h = content_h if not table else int(content_h * 0.58)
            add_chart(slide, chart, vis_left, top, vis_w, chart_h)
            table_top = top + chart_h + Inches(0.12)
            table_h = bottom - table_top
        else:
            table_top = top
            table_h = content_h

        if table:
            headers = table["headers"]
            rows = table["rows"][:8]
            cols = min(len(headers), 8)
            headers = headers[:cols]
            rows = [r[:cols] for r in rows]
            nrows = 1 + len(rows)
            tbl_shape = slide.shapes.add_table(nrows, cols, vis_left, table_top, vis_w, table_h)
            tbl = tbl_shape.table
            try:
                tbl.first_row = True
                tbl.horz_banding = False
            except Exception:  # noqa: BLE001
                pass
            row_h = int(min(Inches(0.42), table_h / max(nrows, 1)))
            for ri in range(nrows):
                tbl.rows[ri].height = row_h
                for ci in range(cols):
                    cell = tbl.cell(ri, ci)
                    cell.margin_left = cell.margin_right = Inches(0.08)
                    cell.margin_top = cell.margin_bottom = Inches(0.03)
                    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                    cell.fill.solid()
                    if ri == 0:
                        cell.fill.fore_color.rgb = ACCENT
                    else:
                        cell.fill.fore_color.rgb = LIGHT_C if ri % 2 == 0 else WHITE
                    value = headers[ci] if ri == 0 else rows[ri - 1][ci]
                    tf = cell.text_frame
                    tf.word_wrap = True
                    p = tf.paragraphs[0]
                    p.alignment = PP_ALIGN.LEFT if ci == 0 else PP_ALIGN.CENTER
                    r = p.add_run()
                    r.text = str(value)
                    fsize = 12 if nrows <= 6 else (11 if nrows <= 8 else 10)
                    set_font(r, fsize, ri == 0, WHITE if ri == 0 else INK_C)

        add_footer(slide, page)

    prs.save(str(path))


# ===========================================================================
# DOCX 生成
# ===========================================================================


def _doc_sections(spec: dict[str, Any]) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    raw = spec.get("sections")
    if isinstance(raw, list) and raw:
        for s in raw:
            if isinstance(s, dict):
                sections.append(s)
    elif spec.get("paragraphs") or spec.get("bullets") or spec.get("tables"):
        sections.append(
            {
                "heading": "",
                "paragraphs": spec.get("paragraphs") or [],
                "bullets": spec.get("bullets") or [],
                "table": spec.get("table"),
                "tables": spec.get("tables"),
            }
        )
    return sections


def generate_docx(path: Path, spec: dict[str, Any]) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    FONT = "Microsoft YaHei"
    doc = Document()
    for sec in doc.sections:
        sec.top_margin = sec.bottom_margin = Pt(54)
        sec.left_margin = sec.right_margin = Pt(60)
    normal = doc.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    normal.paragraph_format.line_spacing = 1.35
    normal.paragraph_format.space_after = Pt(6)

    def style_runs(par, size=None, bold=None, color=None):
        for r in par.runs:
            r.font.name = FONT
            r._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT)
            if size is not None:
                r.font.size = Pt(size)
            if bold is not None:
                r.font.bold = bold
            if color is not None:
                r.font.color.rgb = RGBColor.from_string(color.lstrip("#"))

    title = str(spec.get("title") or "")
    if title:
        h = doc.add_heading(title, level=0)
        h.alignment = WD_ALIGN_PARAGRAPH.LEFT
        style_runs(h, 24, True, "#161A22")
        if spec.get("subtitle"):
            p = doc.add_paragraph(str(spec["subtitle"]))
            style_runs(p, 11, False, "#667085")
        doc.add_paragraph()

    def add_table(t: dict[str, Any]) -> None:
        headers = t["headers"]
        rows = t["rows"]
        table = doc.add_table(rows=1 + len(rows), cols=len(headers))
        table.style = "Table Grid"
        table.autofit = True
        for ci, htext in enumerate(headers):
            cell = table.rows[0].cells[ci]
            cell.text = ""
            run = cell.paragraphs[0].add_run(str(htext))
            run.font.bold = True
            run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            style_runs(cell.paragraphs[0], 10, True, "#FFFFFF")
            tc_pr = cell._tc.get_or_add_tcPr()
            shd = tc_pr.makeelement(qn("w:shd"), {qn("w:val"): "clear", qn("w:color"): "auto", qn("w:fill"): "9A6218"})
            tc_pr.append(shd)
        for ri, row in enumerate(rows, 1):
            for ci, val in enumerate(row[: len(headers)]):
                cell = table.rows[ri].cells[ci]
                cell.text = ""
                p = cell.paragraphs[0]
                run = p.add_run(str(val))
                style_runs(p, 9.5, False, "#161A22")
                if ri % 2 == 0:
                    tc_pr = cell._tc.get_or_add_tcPr()
                    shd = tc_pr.makeelement(qn("w:shd"), {qn("w:val"): "clear", qn("w:color"): "auto", qn("w:fill"): "F5F7FA"})
                    tc_pr.append(shd)
        doc.add_paragraph()

    for s in _doc_sections(spec):
        heading = str(s.get("heading") or s.get("title") or "").strip()
        if heading:
            level = s.get("level") or 1
            try:
                level = max(1, min(int(level), 3))
            except Exception:  # noqa: BLE001
                level = 1
            h = doc.add_heading(heading, level=level)
            style_runs(h, 16 if level == 1 else 13.5, True, "#1F3A8A" if level == 1 else "#161A22")
        for para in s.get("paragraphs") or []:
            if str(para).strip():
                p = doc.add_paragraph(str(para))
                style_runs(p, 10.5, False, "#161A22")
        for b in s.get("bullets") or []:
            if isinstance(b, dict):
                text, lvl = str(b.get("text", "")), int(b.get("level", 0) or 0)
            else:
                text, lvl = str(b), 0
            if not text.strip():
                continue
            style = "List Bullet" if lvl == 0 else "List Bullet 2"
            try:
                p = doc.add_paragraph(text, style=style)
            except Exception:  # noqa: BLE001
                p = doc.add_paragraph(("• " if lvl == 0 else "  – ") + text)
            style_runs(p, 10.5, False, "#161A22")
        tables = []
        if s.get("table"):
            tables.append(_norm_table(s["table"]))
        for t in s.get("tables") or []:
            tables.append(_norm_table(t))
        for t in tables:
            if t:
                add_table(t)

    doc.save(str(path))


# ===========================================================================
# XLSX 生成
# ===========================================================================


def _xlsx_sheets(spec: dict[str, Any]) -> list[dict[str, Any]]:
    sheets = spec.get("sheets")
    if isinstance(sheets, list) and sheets:
        return [s for s in sheets if isinstance(s, dict)]
    if spec.get("headers") is not None or spec.get("rows"):
        return [{"name": spec.get("name") or "Sheet1", "headers": spec.get("headers") or [], "rows": spec.get("rows") or []}]
    return []


def _display_width(text: str) -> int:
    return sum(2 if ord(ch) > 127 else 1 for ch in str(text))


def generate_xlsx(path: Path, spec: dict[str, Any]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    header_fill = PatternFill("solid", fgColor="9A6218")
    alt_fill = PatternFill("solid", fgColor="F5F7FA")
    header_font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF", size=11)
    body_font = Font(name="Microsoft YaHei", color="161A22", size=10.5)
    thin = Side(style="thin", color="E4E7EC")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    sheets = _xlsx_sheets(spec) or [{"name": "Sheet1", "headers": [], "rows": []}]
    for si, s in enumerate(sheets):
        ws = wb.active if si == 0 else wb.create_sheet()
        name = str(s.get("name") or f"Sheet{si + 1}")
        for ch in '\\/*?:[]':
            name = name.replace(ch, "_")
        ws.title = name[:31] or f"Sheet{si + 1}"
        headers = [str(h) for h in (s.get("headers") or [])]
        rows = [list(r) for r in (s.get("rows") or []) if isinstance(r, (list, tuple))]
        width = max([len(headers)] + [len(r) for r in rows]) if (headers or rows) else 0
        if headers:
            for ci in range(width):
                val = headers[ci] if ci < len(headers) else ""
                c = ws.cell(row=1, column=ci + 1, value=val)
                c.fill = header_fill
                c.font = header_font
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.border = border
            ws.row_dimensions[1].height = 22
            ws.freeze_panes = "A2"
        offset = 1 if headers else 0
        widths = [0] * max(width, 1)
        for ci, h in enumerate(headers):
            widths[ci] = max(widths[ci], _display_width(h))
        for ri, row in enumerate(rows):
            for ci in range(width):
                val = row[ci] if ci < len(row) else ""
                if isinstance(val, str) and val.strip() and val.strip().lstrip("-").replace(".", "", 1).isdigit():
                    try:
                        val = float(val) if "." in val else int(val)
                    except Exception:  # noqa: BLE001
                        pass
                c = ws.cell(row=offset + ri + 1, column=ci + 1, value=val)
                c.font = body_font
                c.border = border
                c.alignment = Alignment(vertical="center", horizontal="left" if isinstance(val, str) else "right")
                if ri % 2 == 1:
                    c.fill = alt_fill
                widths[ci] = max(widths[ci], _display_width(str(val) if val is not None else ""))
        for ci, w in enumerate(widths):
            ws.column_dimensions[get_column_letter(ci + 1)].width = min(max(w + 3, 10), 42)
        if headers and rows:
            ws.auto_filter.ref = f"A1:{get_column_letter(max(width, 1))}{offset + len(rows)}"
    wb.save(str(path))


# ===========================================================================
# PDF 生成
# ===========================================================================


def generate_pdf(path: Path, spec: dict[str, Any]) -> None:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape as xesc

    FONT = "STSong-Light"
    try:
        pdfmetrics.registerFont(UnicodeCIDFont(FONT))
    except Exception:  # noqa: BLE001
        FONT = "Helvetica"
    ACCENT = colors.HexColor("#9A6218")
    INK = colors.HexColor("#161A22")
    MUTED = colors.HexColor("#667085")
    LINE = colors.HexColor("#E4E7EC")
    LIGHT = colors.HexColor("#F5F7FA")

    def P(text: Any) -> str:
        return xesc(str(text if text is not None else "")).replace("\n", "<br/>")

    title_style = ParagraphStyle("t", fontName=FONT, fontSize=22, leading=30, textColor=INK, spaceAfter=6)
    sub_style = ParagraphStyle("s", fontName=FONT, fontSize=11, leading=17, textColor=MUTED, spaceAfter=10)
    h1 = ParagraphStyle("h1", fontName=FONT, fontSize=14.5, leading=21, textColor=colors.HexColor("#1F3A8A"), spaceBefore=12, spaceAfter=6)
    body = ParagraphStyle("b", fontName=FONT, fontSize=10.5, leading=17.5, textColor=INK, spaceAfter=5, alignment=TA_LEFT)
    bullet = ParagraphStyle("li", fontName=FONT, fontSize=10.5, leading=17.5, textColor=INK, leftIndent=14, firstLineIndent=-10, spaceAfter=3)
    cell = ParagraphStyle("c", fontName=FONT, fontSize=9, leading=13, textColor=INK)
    cell_head = ParagraphStyle("ch", fontName=FONT, fontSize=9.5, leading=13, textColor=colors.white)

    page_w, page_h = A4
    margin = 18 * mm
    avail = page_w - 2 * margin

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont(FONT, 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(margin, 11 * mm, "Agent 测试版 · 自动生成")
        canvas.drawRightString(page_w - margin, 11 * mm, f"第 {doc_.page} 页")
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.5)
        canvas.line(margin, 14 * mm, page_w - margin, 14 * mm)
        canvas.restoreState()

    doc = SimpleDocTemplate(
        str(path), pagesize=A4, leftMargin=margin, rightMargin=margin, topMargin=16 * mm, bottomMargin=20 * mm,
        title=str(spec.get("title") or "文档"), author="Agent 测试版",
    )
    story: list = []
    if spec.get("title"):
        story.append(Paragraph(P(spec["title"]), title_style))
    if spec.get("subtitle"):
        story.append(Paragraph(P(spec["subtitle"]), sub_style))
    if spec.get("title"):
        story.append(HRFlowable(width="100%", thickness=1.2, color=ACCENT, spaceBefore=2, spaceAfter=10))

    def make_table(t: dict[str, Any]) -> Table:
        headers = t["headers"]
        rows = t["rows"]
        cols = len(headers)
        weights = [max(4, min(28, _display_width(headers[c]))) for c in range(cols)]
        for r in rows[:30]:
            for c in range(cols):
                weights[c] = max(weights[c], min(28, _display_width(r[c])))
        total_w = sum(weights)
        widths = [avail * w / total_w for w in weights]
        data = [[Paragraph(P(headers[c]), cell_head) for c in range(cols)]]
        for r in rows:
            data.append([Paragraph(P(r[c]), cell) for c in range(cols)])
        tbl = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
        style = [
            ("BACKGROUND", (0, 0), (-1, 0), ACCENT),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("GRID", (0, 0), (-1, -1), 0.4, LINE),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
        for ri in range(1, len(data)):
            if ri % 2 == 0:
                style.append(("BACKGROUND", (0, ri), (-1, ri), LIGHT))
        tbl.setStyle(TableStyle(style))
        return tbl

    for s in _doc_sections(spec):
        heading = str(s.get("heading") or s.get("title") or "").strip()
        if heading:
            story.append(Paragraph(P(heading), h1))
        for para in s.get("paragraphs") or []:
            if str(para).strip():
                story.append(Paragraph(P(para), body))
        for b in s.get("bullets") or []:
            text = str(b.get("text", "")) if isinstance(b, dict) else str(b)
            if text.strip():
                story.append(Paragraph("• " + P(text), bullet))
        tables = []
        if s.get("table"):
            tables.append(_norm_table(s["table"]))
        for t in s.get("tables") or []:
            tables.append(_norm_table(t))
        for t in tables:
            if t:
                story.append(Spacer(1, 5))
                story.append(make_table(t))
                story.append(Spacer(1, 6))
    if not story:
        story.append(Paragraph("（空文档）", body))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


# ===========================================================================
# 图片生成（matplotlib）
# ===========================================================================


def generate_image(path: Path, spec: dict[str, Any]) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    available = {f.name for f in font_manager.fontManager.ttflist}
    cjk = [n for n in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "WenQuanYi Micro Hei", "PingFang SC") if n in available]
    matplotlib.rcParams["font.sans-serif"] = cjk + ["DejaVu Sans"]
    matplotlib.rcParams["axes.unicode_minus"] = False

    w = float(spec.get("width") or 10)
    h = float(spec.get("height") or 6)
    dpi = int(spec.get("dpi") or 150)
    chart = _norm_chart(spec.get("chart") or (spec if spec.get("series") or spec.get("values") else None))
    if chart:
        fig, ax = plt.subplots(figsize=(w, h), dpi=dpi)
        ctype = chart["type"]
        cats = chart["categories"]
        series = chart["series"]
        colors_ = PALETTE
        if ctype in ("pie", "doughnut"):
            vals = [max(v, 0) for v in series[0]["values"][: len(cats)]]
            total = sum(vals) or 1
            wedges, texts, autotexts = ax.pie(
                vals, labels=[c[:12] for c in cats[: len(vals)]], autopct=lambda p: f"{p:.1f}%" if p >= 3 else "",
                colors=[colors_[i % len(colors_)] for i in range(len(vals))], startangle=90,
                wedgeprops={"width": 0.42} if ctype == "doughnut" else None,
                textprops={"fontsize": 10},
            )
            for t in autotexts:
                t.set_fontsize(9)
                t.set_color("#FFFFFF")
            ax.axis("equal")
        elif ctype == "line":
            xs = list(range(len(cats)))
            for i, s in enumerate(series):
                ys = s["values"][: len(cats)]
                ax.plot(xs, ys, marker="o", linewidth=2.2, color=colors_[i % len(colors_)], label=s["name"])
                for x, y in zip(xs, ys):
                    ax.annotate(fmt_num(y), (x, y), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=8, color="#475467")
            ax.set_xticks(xs)
            ax.set_xticklabels([c[:10] for c in cats], fontsize=10)
            ax.grid(axis="y", linestyle="--", alpha=0.35)
            ax.spines[["top", "right"]].set_visible(False)
            if len(series) > 1:
                ax.legend(frameon=False, fontsize=10)
        else:
            n = len(cats)
            k = len(series)
            group = 0.76
            bw = group / max(k, 1)
            xs = list(range(n))
            for i, s in enumerate(series):
                ys = s["values"][:n]
                offs = [x - group / 2 + bw * (i + 0.5) for x in xs]
                bars = ax.bar(offs, ys, width=bw, color=colors_[i % len(colors_)], label=s["name"])
                for rect_, y in zip(bars, ys):
                    ax.annotate(fmt_num(y), (rect_.get_x() + rect_.get_width() / 2, rect_.get_height()),
                                textcoords="offset points", xytext=(0, 4), ha="center", fontsize=8, color="#475467")
            ax.set_xticks(xs)
            ax.set_xticklabels([c[:10] for c in cats], fontsize=10)
            ax.grid(axis="y", linestyle="--", alpha=0.35)
            ax.set_axisbelow(True)
            ax.spines[["top", "right"]].set_visible(False)
            if k > 1:
                ax.legend(frameon=False, fontsize=10)
        if chart.get("title"):
            ax.set_title(chart["title"], fontsize=16, fontweight="bold", pad=14)
        fig.tight_layout()
        fig.savefig(str(path), dpi=dpi, facecolor="white")
        plt.close(fig)
        return

    # 没有图表数据时生成一张简洁的文字卡片
    fig = plt.figure(figsize=(w, h), dpi=dpi, facecolor="#F7F5F0")
    fig.patches.append(plt.Rectangle((0.06, 0.08), 0.88, 0.84, transform=fig.transFigure, facecolor="white", edgecolor="#E4E7EC", linewidth=1))
    fig.patches.append(plt.Rectangle((0.09, 0.72), 0.012, 0.12, transform=fig.transFigure, facecolor="#9A6218", edgecolor="none"))
    fig.text(0.12, 0.80, str(spec.get("title") or "图片"), fontsize=24, fontweight="bold", color=INK, va="center")
    y = 0.66
    if spec.get("subtitle"):
        fig.text(0.12, y, str(spec["subtitle"]), fontsize=14, color=MUTED, va="top")
        y -= 0.1
    body_text = spec.get("text") or "\n".join(str(p) for p in (spec.get("paragraphs") or []))
    if body_text:
        fig.text(0.12, y, body_text, fontsize=13, color=INK, va="top", wrap=True, linespacing=1.7)
    fig.savefig(str(path), dpi=dpi, facecolor=fig.get_facecolor())
    plt.close(fig)


# ===========================================================================
# 预览 HTML
# ===========================================================================


def _table_html(t: dict[str, Any] | None, max_rows: int = 40) -> str:
    if not t:
        return ""
    th = "".join(f"<th>{esc(h)}</th>" for h in t["headers"])
    rows = t["rows"][:max_rows]
    trs = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows)
    more = f'<div class="more">仅预览前 {max_rows} 行，共 {len(t["rows"])} 行</div>' if len(t["rows"]) > max_rows else ""
    return f'<table class="tbl"><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>{more}'


def chart_svg(chart: dict[str, Any], width: int = 560, height: int = 280) -> str:
    c = _norm_chart(chart)
    if not c:
        return ""
    cats, series, ctype = c["categories"], c["series"], c["type"]
    n = len(cats)
    pad_l, pad_r, pad_t, pad_b = 48, 14, 30 if c["title"] else 14, 34
    W, H = width, height
    plot_w = W - pad_l - pad_r
    plot_h = H - pad_t - pad_b
    out: list[str] = [f'<svg viewBox="0 0 {W} {H}" class="chart-svg" xmlns="http://www.w3.org/2000/svg">']
    if c["title"]:
        out.append(f'<text x="{pad_l}" y="18" class="ch-title">{esc(c["title"])}</text>')

    if ctype in ("pie", "doughnut"):
        vals = [max(v, 0) for v in series[0]["values"][:n]]
        total = sum(vals) or 1
        cx, cy, r = pad_l + min(plot_w, 260) / 2 - 20, pad_t + plot_h / 2, min(plot_h, 220) / 2
        start = -math.pi / 2
        for i, v in enumerate(vals):
            if v <= 0:
                continue
            ang = 2 * math.pi * v / total
            end = start + ang
            large = 1 if ang > math.pi else 0
            x1, y1 = cx + r * math.cos(start), cy + r * math.sin(start)
            x2, y2 = cx + r * math.cos(end), cy + r * math.sin(end)
            if ctype == "doughnut":
                r2 = r * 0.56
                x3, y3 = cx + r2 * math.cos(end), cy + r2 * math.sin(end)
                x4, y4 = cx + r2 * math.cos(start), cy + r2 * math.sin(start)
                d = f"M{x1:.1f} {y1:.1f} A{r:.1f} {r:.1f} 0 {large} 1 {x2:.1f} {y2:.1f} L{x3:.1f} {y3:.1f} A{r2:.1f} {r2:.1f} 0 {large} 0 {x4:.1f} {y4:.1f} Z"
            else:
                d = f"M{cx:.1f} {cy:.1f} L{x1:.1f} {y1:.1f} A{r:.1f} {r:.1f} 0 {large} 1 {x2:.1f} {y2:.1f} Z"
            out.append(f'<path d="{d}" fill="{PALETTE[i % len(PALETTE)]}" stroke="#fff" stroke-width="1.5"/>')
            if ang / (2 * math.pi) >= 0.05:
                mid = (start + end) / 2
                tx, ty = cx + (r * 0.7) * math.cos(mid), cy + (r * 0.7) * math.sin(mid)
                out.append(f'<text x="{tx:.1f}" y="{ty:.1f}" class="ch-pct" text-anchor="middle">{v / total * 100:.0f}%</text>')
            start = end
        # 图例
        lx = pad_l + min(plot_w, 260) + 10
        for i, cat in enumerate(cats[:10]):
            ly = pad_t + 14 + i * 22
            out.append(f'<rect x="{lx}" y="{ly - 9}" width="10" height="10" rx="2" fill="{PALETTE[i % len(PALETTE)]}"/>')
            out.append(f'<text x="{lx + 16}" y="{ly}" class="ch-label">{esc(cat[:12])} · {fmt_num(series[0]["values"][i] if i < len(series[0]["values"]) else 0)}</text>')
        out.append("</svg>")
        return "".join(out)

    all_vals = [v for s in series for v in s["values"]] or [0]
    vmax = max(all_vals)
    vmin = min(0.0, min(all_vals))
    if vmax == vmin:
        vmax = vmin + 1
    span = vmax - vmin

    def y_of(v: float) -> float:
        return pad_t + plot_h * (1 - (v - vmin) / span)

    # 网格与 y 轴刻度
    for i in range(5):
        val = vmin + span * i / 4
        y = y_of(val)
        out.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{W - pad_r}" y2="{y:.1f}" stroke="#E4E7EC" stroke-width="1"/>')
        out.append(f'<text x="{pad_l - 6}" y="{y + 3:.1f}" class="ch-axis" text-anchor="end">{fmt_num(val)}</text>')

    slot = plot_w / max(n, 1)
    if ctype == "line":
        for si, s in enumerate(series):
            pts = []
            for i, v in enumerate(s["values"][:n]):
                pts.append((pad_l + slot * (i + 0.5), y_of(v)))
            poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
            out.append(f'<polyline points="{poly}" fill="none" stroke="{PALETTE[si % len(PALETTE)]}" stroke-width="2.5" stroke-linejoin="round"/>')
            for x, y in pts:
                out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="#fff" stroke="{PALETTE[si % len(PALETTE)]}" stroke-width="2"/>')
    else:
        k = len(series)
        group = slot * 0.72
        bw = group / max(k, 1)
        for si, s in enumerate(series):
            for i, v in enumerate(s["values"][:n]):
                x = pad_l + slot * i + (slot - group) / 2 + bw * si
                y = y_of(v)
                h = max(y_of(0) - y, 1)
                out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(bw - 2, 2):.1f}" height="{h:.1f}" rx="2" fill="{PALETTE[si % len(PALETTE)]}"/>')
                if n * k <= 14:
                    out.append(f'<text x="{x + bw / 2:.1f}" y="{y - 4:.1f}" class="ch-val" text-anchor="middle">{fmt_num(v)}</text>')
    for i, cat in enumerate(cats[:n]):
        out.append(f'<text x="{pad_l + slot * (i + 0.5):.1f}" y="{H - 10}" class="ch-label" text-anchor="middle">{esc(cat[:8])}</text>')
    if len(series) > 1:
        lx = pad_l
        for si, s in enumerate(series[:6]):
            ly = 14 if not c["title"] else 12
            out.append(f'<rect x="{W - pad_r - 10 - (len(series) - si) * 78}" y="{ly - 8}" width="9" height="9" rx="2" fill="{PALETTE[si % len(PALETTE)]}"/>')
            out.append(f'<text x="{W - pad_r - 10 - (len(series) - si) * 78 + 13}" y="{ly}" class="ch-axis">{esc(s["name"][:6])}</text>')
    out.append("</svg>")
    return "".join(out)


_PREVIEW_CSS = """
*{box-sizing:border-box}html,body{margin:0;padding:0}
body{font-family:"Microsoft YaHei","PingFang SC","Segoe UI",system-ui,sans-serif;background:#f2f0ec;color:#161a22;-webkit-font-smoothing:antialiased}
.doc{max-width:980px;margin:0 auto;padding:22px 18px 30px}
.slide{background:#fff;border-radius:14px;box-shadow:0 6px 24px rgba(16,24,40,.10);aspect-ratio:16/9;padding:4.2% 4.8% 4.6%;margin:0 0 20px;position:relative;overflow:hidden;display:flex;flex-direction:column}
.slide.cover{justify-content:center}
.cover .kicker{font-size:12px;font-weight:700;letter-spacing:.08em;color:#9a6218;margin-bottom:14px}
.cover .bar{width:64px;height:5px;border-radius:3px;background:#9a6218;margin-bottom:16px}
.cover h1{font-size:34px;line-height:1.25;margin:0 0 14px;font-weight:700}
.cover .sub{font-size:17px;color:#667085;margin-bottom:10px}
.cover .foot{font-size:12px;color:#98a2b3;margin-top:26px}
.cover .deco{position:absolute;right:-70px;top:-80px;width:300px;height:300px;border-radius:50%;background:#fbf1df}
.cover .deco.b{right:-100px;bottom:-130px;top:auto;width:260px;height:260px;background:#f6e8cf}
.slide-head{display:flex;align-items:center;gap:10px;margin-bottom:10px;padding-bottom:8px;border-bottom:1px solid #e6e8ec}
.slide-head i{width:5px;height:22px;border-radius:2px;background:#9a6218;display:inline-block}
.slide-head h2{font-size:21px;margin:0;font-weight:700}
.slide-body{flex:1;display:flex;gap:22px;min-height:0}
.slide-body.col{flex-direction:column}
.col-main{flex:1;min-width:0}
.col-vis{flex:1.1;min-width:0;display:flex;flex-direction:column;justify-content:center;gap:8px}
.slide ul{margin:0;padding-left:20px}
.slide li{font-size:15px;line-height:1.65;margin-bottom:6px}
.slide li:first-child{color:#7a4c12;font-weight:600}
.kpis{display:flex;gap:12px;margin-bottom:10px}
.kpi{flex:1;background:#f8f5ef;border-radius:10px;padding:8px 12px}
.kpi .l{font-size:11px;color:#667085}.kpi .v{font-size:21px;font-weight:700;color:#9a6218;line-height:1.3}
.pageno{position:absolute;right:4.8%;bottom:2.6%;font-size:10px;color:#98a2b3}
.tbl{width:100%;border-collapse:collapse;font-size:12.5px;margin:6px 0}
.tbl th{background:#9a6218;color:#fff;font-weight:600;text-align:left;padding:7px 9px;white-space:nowrap}
.tbl td{padding:6px 9px;border-bottom:1px solid #e6e8ec}
.tbl tbody tr:nth-child(even) td{background:#faf7f1}
.chart-svg{width:100%;height:auto;display:block}
.ch-title{font-size:13px;font-weight:700;fill:#161a22}
.ch-axis{font-size:10px;fill:#98a2b3}
.ch-label{font-size:10.5px;fill:#475467}
.ch-val{font-size:9.5px;fill:#667085}
.ch-pct{font-size:11px;fill:#fff;font-weight:700}
.more{font-size:11px;color:#98a2b3;margin-top:4px}
.paper{background:#fff;border-radius:14px;box-shadow:0 6px 24px rgba(16,24,40,.10);padding:46px 54px;margin-bottom:20px}
.paper .doc-title{font-size:26px;font-weight:700;margin:0 0 8px}
.paper .doc-sub{color:#667085;font-size:13px;margin-bottom:22px}
.paper h2{font-size:17px;color:#7a4c12;margin:24px 0 8px}
.paper h3{font-size:15px;margin:16px 0 6px}
.paper p{font-size:13.5px;line-height:1.85;margin:0 0 9px}
.paper ul{margin:0 0 10px;padding-left:22px}.paper li{font-size:13.5px;line-height:1.8;margin-bottom:3px}
.sheet{background:#fff;border-radius:14px;box-shadow:0 6px 24px rgba(16,24,40,.10);padding:18px 20px 22px;margin-bottom:18px;overflow:auto}
.sheet h3{margin:0 0 10px;font-size:15px}
"""


def preview_html(kind: str, title: str, spec: dict[str, Any]) -> str:
    """生成内嵌预览用的完整 HTML 文档（不含脚本，全部内容已转义）。"""
    body_parts: list[str] = []
    if kind == "pptx":
        slides = [s for s in (spec.get("slides") or []) if isinstance(s, dict)]
        total = 1 + len(slides)
        body_parts.append(
            '<section class="slide cover">'
            '<div class="deco"></div><div class="deco b"></div>'
            f'<div class="kicker">AGENT 测试版 · 自动生成</div><div class="bar"></div>'
            f"<h1>{esc(spec.get('title') or title or '演示文稿')}</h1>"
            + (f'<div class="sub">{esc(spec["subtitle"])}</div>' if spec.get("subtitle") else "")
            + (f'<div class="foot">{esc(spec.get("footer") or spec.get("date"))}</div>' if (spec.get("footer") or spec.get("date")) else "")
            + f'<div class="pageno">1 / {total}</div></section>'
        )
        for i, s in enumerate(slides, 1):
            bullets = s.get("bullets") or s.get("points") or []
            table = _norm_table(s.get("table"))
            chart = _norm_chart(s.get("chart"))
            kpis = [k for k in (s.get("kpis") or []) if isinstance(k, dict)]
            has_vis = bool(table or chart)
            cols: list[str] = []
            left_html = ""
            if kpis:
                left_html += '<div class="kpis">' + "".join(
                    f'<div class="kpi"><div class="l">{esc(k.get("label", ""))}</div><div class="v">{esc(k.get("value", ""))}</div></div>'
                    for k in kpis[:4]
                ) + "</div>"
            if bullets:
                items = "".join(
                    f"<li>{esc(b.get('text', '') if isinstance(b, dict) else b)}</li>" for b in bullets if (b.get("text") if isinstance(b, dict) else b)
                )
                left_html += f"<ul>{items}</ul>"
            vis_html = ""
            if chart:
                vis_html += chart_svg(chart, 560, 280)
            if table:
                vis_html += _table_html(table, 8)
            if left_html and vis_html:
                body_html = f'<div class="slide-body"><div class="col-main">{left_html}</div><div class="col-vis">{vis_html}</div></div>'
            elif vis_html and not left_html:
                body_html = f'<div class="slide-body">{vis_html}</div>'
            else:
                body_html = f'<div class="slide-body col"><div class="col-main">{left_html}</div></div>'
            body_parts.append(
                f'<section class="slide"><div class="slide-head"><i></i><h2>{esc(s.get("title") or f"第 {i} 部分")}</h2></div>'
                f"{body_html}<div class=\"pageno\">{i + 1} / {total}</div></section>"
            )
    elif kind == "docx":
        blocks: list[str] = []
        if spec.get("title"):
            blocks.append(f'<div class="doc-title">{esc(spec["title"])}</div>')
        if spec.get("subtitle"):
            blocks.append(f'<div class="doc-sub">{esc(spec["subtitle"])}</div>')
        for s in _doc_sections(spec):
            heading = s.get("heading") or s.get("title")
            if heading:
                blocks.append(f"<h2>{esc(heading)}</h2>")
            for para in s.get("paragraphs") or []:
                if str(para).strip():
                    blocks.append(f"<p>{esc(para)}</p>")
            bullets = s.get("bullets") or []
            if bullets:
                blocks.append("<ul>" + "".join(f"<li>{esc(b.get('text', '') if isinstance(b, dict) else b)}</li>" for b in bullets) + "</ul>")
            tables = []
            if s.get("table"):
                tables.append(_norm_table(s["table"]))
            for t in s.get("tables") or []:
                tables.append(_norm_table(t))
            for t in tables:
                if t:
                    blocks.append(_table_html(t, 60))
        if not blocks:
            blocks.append('<p style="color:#98a2b3">（空文档）</p>')
        body_parts.append('<section class="paper">' + "".join(blocks) + "</section>")
    elif kind == "xlsx":
        for s in _xlsx_sheets(spec) or [{"name": "Sheet1", "headers": [], "rows": []}]:
            t = _norm_table({"headers": s.get("headers") or [], "rows": s.get("rows") or []})
            body_parts.append(f'<section class="sheet"><h3>{esc(s.get("name") or "Sheet1")}</h3>{_table_html(t, 80) if t else "<div class=more>（空表）</div>"}</section>')
    else:
        body_parts.append(f'<section class="paper"><div class="doc-title">{esc(title)}</div></section>')

    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        f"<title>{esc(title)}</title><style>{_PREVIEW_CSS}</style></head>"
        f'<body><div class="doc">{"".join(body_parts)}</div></body></html>'
    )


# ===========================================================================
# Artifact 记录
# ===========================================================================


def artifact_out(row: Artifact, root: Path | None = None) -> dict[str, Any]:
    p = Path(row.path)
    display = str(p)
    if root is not None:
        try:
            rel = p.resolve().relative_to(root.resolve())
            display = rel.as_posix()
        except Exception:  # noqa: BLE001
            display = str(p)
    return {
        "id": row.id,
        "session_id": row.session_id,
        "path": display,
        "abs_path": row.path,
        "name": p.name,
        "kind": row.kind,
        "title": row.title or p.name,
        "size": row.size,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "preview_url": f"/api/artifacts/{row.id}/preview",
        "file_url": f"/api/artifacts/{row.id}/file",
        "has_preview": bool(row.preview_html),
    }


async def register_artifact(
    session_id: str,
    path: Path,
    kind: str,
    *,
    title: str = "",
    spec: dict[str, Any] | None = None,
    preview: str = "",
) -> dict[str, Any]:
    async with SessionLocal() as db:
        row = Artifact(
            session_id=session_id or "",
            path=str(path),
            kind=kind,
            title=title or path.name,
            spec=json.dumps(spec or {}, ensure_ascii=False, default=str),
            preview_html=preview,
            size=path.stat().st_size if path.exists() else 0,
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return artifact_out(row)

