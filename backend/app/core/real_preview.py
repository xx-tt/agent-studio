"""从磁盘上的真实 Office 文件高保真渲染内嵌预览 HTML。

与生成时保存的 spec 摘要不同，本模块直接解析 .docx / .xlsx / .pptx 的
真实内容与样式（字体、字号、颜色、对齐、缩进、底纹、边框、表格、图片、
幻灯片布局），因此编辑后的文件也能实时、准确地预览。
"""
from __future__ import annotations

import base64
import html
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"w": W, "r": R, "a": A, "wp": WP}


def q(tag: str) -> str:
    prefix, local = tag.split(":")
    return f"{{{NS[prefix]}}}{local}"


def esc(text: Any) -> str:
    return html.escape(str(text if text is not None else ""), quote=True)


def twips_to_px(v: Any, default: float = 0.0) -> float:
    try:
        return round(float(v) / 15.0, 2)
    except (TypeError, ValueError):
        return default


def emu_to_px(v: Any) -> float:
    try:
        return round(float(v) / 9525.0, 2)
    except (TypeError, ValueError):
        return 0.0


def _on(el: etree._Element | None, name: str, default: str = "") -> str:
    if el is None:
        return default
    return el.get(q(name) if ":" in name else name, default)


def _flag(el: etree._Element | None) -> bool:
    if el is None:
        return False
    v = _on(el, "w:val", "1").lower()
    return v not in ("0", "false", "off", "none")


def _safe_url(url: str) -> str:
    u = (url or "").strip()
    if u.startswith(("http://", "https://", "mailto:")):
        return esc(u)
    return ""


def _merge_props(*elements: Any) -> dict[str, etree._Element]:
    """按子元素 tag 合并属性，后者覆盖前者；支持 dict 或 XML 元素。"""
    out: dict[str, etree._Element] = {}
    for el in elements:
        if el is None:
            continue
        if isinstance(el, dict):
            out.update(el)
            continue
        for child in el:
            out[child.tag] = child
    return out


def _css_color(val: str) -> str:
    val = (val or "").strip()
    if not val or val.lower() in ("auto", "none", "transparent"):
        return ""
    if re.fullmatch(r"[0-9a-fA-F]{6}", val):
        return "#" + val
    return ""


def _fill_color(shd: etree._Element | None) -> str:
    if shd is None:
        return ""
    fill = _on(shd, "w:fill", "")
    if fill.lower() in ("auto", "none", "clear"):
        return ""
    return _css_color(fill)


def _font_family(rfonts: etree._Element | None) -> str:
    if rfonts is None:
        return ""
    ea = _on(rfonts, "w:eastAsia", "")
    asc = _on(rfonts, "w:ascii", "") or _on(rfonts, "w:hAnsi", "")
    cs = _on(rfonts, "w:cs", "")
    picks = [x for x in (ea, asc, cs) if x and x.lower() not in ("times new roman", "calibri")]
    if not picks:
        picks = [x for x in (ea, asc) if x]
    if not picks:
        return ""
    seen: list[str] = []
    for p in picks:
        if p not in seen:
            seen.append(p)
    return ", ".join(f"'{p}'" for p in seen) + ", 'Microsoft YaHei', 'SimSun', sans-serif"


def _run_css(rpr: dict[str, etree._Element]) -> str:
    out: list[str] = []
    fonts = _font_family(rpr.get(q("w:rFonts")))
    if fonts:
        out.append(f"font-family:{fonts}")
    sz = rpr.get(q("w:sz"))
    if sz is not None:
        val = _on(sz, "w:val")
        try:
            pt = float(val) / 2.0
            if 1 <= pt <= 400:
                out.append(f"font-size:{pt:g}pt")
        except ValueError:
            pass
    if _flag(rpr.get(q("w:b"))):
        out.append("font-weight:700")
    elif q("w:b") in rpr:
        out.append("font-weight:400")
    if _flag(rpr.get(q("w:i"))):
        out.append("font-style:italic")
    u = rpr.get(q("w:u"))
    if u is not None and _on(u, "w:val", "single").lower() != "none":
        out.append("text-decoration:underline")
    if _flag(rpr.get(q("w:strike"))):
        out.append("text-decoration:line-through")
    col = _css_color(_on(rpr.get(q("w:color")), "w:val", ""))
    if col:
        out.append(f"color:{col}")
    shd = _fill_color(rpr.get(q("w:shd")))
    if shd:
        out.append(f"background:{shd}")
    hl = rpr.get(q("w:highlight"))
    if hl is not None:
        hmap = {"yellow": "#ffff00", "green": "#00ff00", "cyan": "#00ffff", "magenta": "#ff00ff",
                "blue": "#0000ff", "red": "#ff0000", "darkBlue": "#00008b", "darkCyan": "#008b8b",
                "darkGreen": "#006400", "darkMagenta": "#800080", "darkRed": "#8b0000",
                "darkYellow": "#808000", "darkGray": "#a9a9a9", "lightGray": "#d3d3d3", "black": "#000000"}
        out.append(f"background:{hmap.get(_on(hl, 'w:val'), 'transparent')}")
    va = _on(rpr.get(q("w:vertAlign")), "w:val", "")
    if va == "superscript":
        out.append("vertical-align:super;font-size:0.75em")
    elif va == "subscript":
        out.append("vertical-align:sub;font-size:0.75em")
    sp = rpr.get(q("w:spacing"))
    if sp is not None:
        try:
            out.append(f"letter-spacing:{float(_on(sp, 'w:val')) / 20:g}pt")
        except ValueError:
            pass
    return ";".join(out)


def _para_css(ppr: dict[str, etree._Element]) -> str:
    out: list[str] = []
    jc = _on(ppr.get(q("w:jc")), "w:val", "")
    align = {"left": "left", "start": "left", "center": "center", "right": "right",
             "end": "right", "both": "justify", "distribute": "justify"}.get(jc)
    if align:
        out.append(f"text-align:{align}")
    ind = ppr.get(q("w:ind"))
    if ind is not None:
        left = twips_to_px(_on(ind, "w:left", _on(ind, "w:start")))
        right = twips_to_px(_on(ind, "w:right", _on(ind, "w:end")))
        first = twips_to_px(_on(ind, "w:firstLine", _on(ind, "w:firstLineChars")))
        hang = twips_to_px(_on(ind, "w:hanging", _on(ind, "w:hangingChars")))
        if left:
            out.append(f"margin-left:{left:g}px")
        if right:
            out.append(f"margin-right:{right:g}px")
        if first:
            out.append(f"text-indent:{first:g}px")
        elif hang:
            out.append(f"text-indent:-{hang:g}px")
            if not left:
                out.append(f"margin-left:{hang:g}px")
    sp = ppr.get(q("w:spacing"))
    if sp is not None:
        before = twips_to_px(_on(sp, "w:before", _on(sp, "w:beforeLines")))
        after = twips_to_px(_on(sp, "w:after", _on(sp, "w:afterLines")))
        line = _on(sp, "w:line")
        lrule = _on(sp, "w:lineRule", "auto")
        if before:
            out.append(f"margin-top:{before:g}px")
        if after:
            out.append(f"margin-bottom:{after:g}px")
        if line:
            try:
                lv = float(line)
                if lrule == "auto":
                    out.append(f"line-height:{lv / 240:.3f}")
                else:
                    out.append(f"line-height:{lv / 15:g}px")
            except ValueError:
                pass
    shd = _fill_color(ppr.get(q("w:shd")))
    if shd:
        out.append(f"background:{shd}")
    pbdr = ppr.get(q("w:pBdr"))
    if pbdr is not None:
        for side in ("top", "bottom", "left", "right", "between"):
            b = pbdr.find(q(f"w:{side}"))
            if b is None or _on(b, "w:val", "single").lower() in ("none", "nil"):
                continue
            color = _css_color(_on(b, "w:color", "000000")) or "#000"
            try:
                sz = max(1, round(float(_on(b, "w:sz", "4")) / 8.0, 1))
            except ValueError:
                sz = 1
            out.append(f"border-{side}:{sz:g}px solid {color}")
    return ";".join(out)


class _DocxRenderer:
    def __init__(self, path: Path):
        self.path = path
        self.zf = zipfile.ZipFile(path)
        self.doc_xml = etree.fromstring(self.zf.read("word/document.xml"))
        self.styles: dict[str, dict[str, Any]] = {}
        self.default_ppr: dict[str, etree._Element] = {}
        self.default_rpr: dict[str, etree._Element] = {}
        self.rels: dict[str, str] = {}
        self.numbering: dict[str, dict[int, dict[str, str]]] = {}
        self._load_styles()
        self._load_rels()
        self._load_numbering()
        self.page_w = 794
        self.page_h = 1123
        self.margin = (72, 72, 72, 72)
        self._list_counters: dict[tuple[str, int], int] = {}

    def _load_rels(self) -> None:
        try:
            root = etree.fromstring(self.zf.read("word/_rels/document.xml.rels"))
            for rel in root:
                self.rels[rel.get("Id", "")] = rel.get("Target", "")
        except (KeyError, etree.XMLSyntaxError):
            pass

    def _load_styles(self) -> None:
        try:
            root = etree.fromstring(self.zf.read("word/styles.xml"))
        except (KeyError, etree.XMLSyntaxError):
            return
        defaults = root.find(q("w:docDefaults"))
        if defaults is not None:
            rpr = defaults.find(f"{q('w:rPrDefault')}/{q('w:rPr')}")
            ppr = defaults.find(f"{q('w:pPrDefault')}/{q('w:pPr')}")
            self.default_rpr = _merge_props(rpr)
            self.default_ppr = _merge_props(ppr)
        for st in root.findall(q("w:style")):
            sid = _on(st, "w:styleId")
            if not sid:
                continue
            self.styles[sid] = {
                "basedOn": _on(st.find(q("w:basedOn")), "w:val"),
                "pPr": _merge_props(st.find(q("w:pPr"))),
                "rPr": _merge_props(st.find(q("w:rPr"))),
            }

    def _load_numbering(self) -> None:
        try:
            root = etree.fromstring(self.zf.read("word/numbering.xml"))
        except (KeyError, etree.XMLSyntaxError):
            return
        abstracts: dict[str, dict[int, dict[str, str]]] = {}
        for an in root.findall(q("w:abstractNum")):
            aid = _on(an, "w:abstractNumId")
            lvls: dict[int, dict[str, str]] = {}
            for lvl in an.findall(q("w:lvl")):
                ilvl = _on(lvl, "w:ilvl", "0")
                try:
                    lvls[int(ilvl)] = {
                        "fmt": _on(lvl.find(q("w:numFmt")), "w:val", "bullet"),
                        "text": _on(lvl.find(q("w:lvlText")), "w:val", "•"),
                    }
                except ValueError:
                    pass
            abstracts[aid] = lvls
        for num in root.findall(q("w:num")):
            nid = _on(num, "w:numId")
            aid = _on(num.find(q("w:abstractNumId")), "w:val")
            if aid in abstracts:
                self.numbering[nid] = abstracts[aid]

    def _style_chain(self, sid: str, key: str) -> dict[str, etree._Element]:
        chain: list[str] = []
        seen: set[str] = set()
        cur = sid
        while cur and cur in self.styles and cur not in seen:
            seen.add(cur)
            chain.append(cur)
            cur = self.styles[cur].get("basedOn") or ""
        props = dict(self.default_ppr if key == "pPr" else self.default_rpr)
        for s in reversed(chain):
            props.update(self.styles[s][key])
        return props

    def _image_data(self, rid: str) -> str:
        target = self.rels.get(rid, "")
        if not target:
            return ""
        name = target.lstrip("/")
        if not name.startswith("word/"):
            name = "word/" + name
        if name not in self.zf.namelist():
            return ""
        try:
            blob = self.zf.read(name)
            from PIL import Image
            im = Image.open(io.BytesIO(blob))
            max_w, max_h = 1200, 1800
            if im.width > max_w or im.height > max_h:
                im.thumbnail((max_w, max_h))
                buf = io.BytesIO()
                if im.mode in ("RGBA", "LA", "P"):
                    im.save(buf, format="PNG", optimize=True)
                    mime = "image/png"
                else:
                    im.convert("RGB").save(buf, format="JPEG", quality=82, optimize=True)
                    mime = "image/jpeg"
                blob = buf.getvalue()
            else:
                mime = "image/png" if name.lower().endswith(".png") else "image/jpeg"
            return f"data:{mime};base64,{base64.b64encode(blob).decode('ascii')}"
        except Exception:  # noqa: BLE001
            return ""

    def _render_run(self, run: etree._Element, base_rpr: dict[str, etree._Element]) -> str:
        rpr = _merge_props(base_rpr, run.find(q("w:rPr")))
        css = _run_css(rpr)
        pieces: list[str] = []
        for child in run:
            tag = child.tag
            if tag == q("w:t"):
                txt = child.text or ""
                if txt:
                    pieces.append(esc(txt))
            elif tag == q("w:tab"):
                pieces.append('<span style="display:inline-block;width:2em"></span>')
            elif tag == q("w:br"):
                if _on(child, "w:type") == "page":
                    pieces.append('<div class="page-break"></div>')
                else:
                    pieces.append("<br>")
            elif tag == q("w:cr"):
                pieces.append("<br>")
            elif tag == q("w:noBreakHyphen"):
                pieces.append("&#8209;")
            elif tag == q("w:softHyphen"):
                pieces.append("&shy;")
            elif tag == q("w:drawing") or tag == q("w:pict"):
                blip = child.find(f".//{q('a:blip')}")
                if blip is None:
                    continue
                rid = _on(blip, "r:embed") or _on(blip, "r:link")
                if not rid:
                    continue
                uri = self._image_data(rid)
                if not uri:
                    continue
                extent = child.find(f".//{q('wp:extent')}")
                w = emu_to_px(_on(extent, "cx")) if extent is not None else 0
                h = emu_to_px(_on(extent, "cy")) if extent is not None else 0
                style = "max-width:100%;height:auto"
                if w > 0:
                    style += f";width:{min(w, self.page_w - self.margin[1] - self.margin[3]):g}px"
                if h > 0:
                    style += f";height:{h:g}px;object-fit:contain"
                pieces.append(f'<img src="{uri}" alt="" style="{style}">')
        if not pieces:
            return ""
        inner = "".join(pieces)
        return f'<span style="{css}">{inner}</span>' if css else inner

    def _render_para(self, p: etree._Element, in_cell: bool = False) -> str:
        ppr_el = p.find(q("w:pPr"))
        sid = _on(ppr_el.find(q("w:pStyle")), "w:val") if ppr_el is not None else ""
        ppr = _merge_props(self._style_chain(sid, "pPr"), ppr_el)
        rpr = self._style_chain(sid, "rPr")
        css = _para_css(ppr)
        if not in_cell and not css:
            css = "margin-bottom:4px"
        parts: list[str] = []
        # 编号前缀
        numpr = ppr.get(q("w:numPr"))
        if numpr is not None:
            num_id = _on(numpr.find(q("w:numId")), "w:val", "0")
            ilvl = int(_on(numpr.find(q("w:ilvl")), "w:val", "0") or 0)
            lvls = self.numbering.get(num_id, {})
            lvl = lvls.get(ilvl)
            if lvl and num_id != "0":
                key = (num_id, ilvl)
                self._list_counters[key] = self._list_counters.get(key, 0) + 1
                prefix = lvl["text"].replace("%1", str(self._list_counters[key]))
                parts.append(f'<span style="display:inline-block;min-width:1.4em">{esc(prefix)}</span>')
        for child in p:
            if child.tag == q("w:r"):
                parts.append(self._render_run(child, rpr))
            elif child.tag in (q("w:ins"), q("w:smartTag"), q("w:sdt")):
                parts.append(self._render_para_inner(child, rpr))
            elif child.tag == q("w:hyperlink"):
                rid = _on(child, "r:id")
                href = _safe_url(self.rels.get(rid, ""))
                body = "".join(self._render_run(r, rpr) for r in child.findall(q("w:r")))
                if href:
                    parts.append(f'<a href="{href}" target="_blank" rel="noopener" style="color:inherit">{body}</a>')
                else:
                    parts.append(body)
        if not parts:
            return f'<p style="{css}">&nbsp;</p>' if css else "<p>&nbsp;</p>"
        return f'<p style="{css}">{"".join(parts)}</p>'

    def _render_para_inner(self, container: etree._Element, rpr: dict[str, etree._Element]) -> str:
        parts: list[str] = []
        for child in container:
            if child.tag == q("w:r"):
                parts.append(self._render_run(child, rpr))
            elif child.tag in (q("w:ins"), q("w:smartTag"), q("w:sdt")):
                parts.append(self._render_para_inner(child, rpr))
        return "".join(parts)

    def _render_table(self, tbl: etree._Element, depth: int = 0) -> str:
        if depth > 6:
            return ""
        tblpr = tbl.find(q("w:tblPr"))
        borders = tblpr.find(q("w:tblBorders")) if tblpr is not None else None
        default_border = ""
        if borders is not None:
            sides = []
            for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
                b = borders.find(q(f"w:{side}"))
                if b is None or _on(b, "w:val", "single").lower() in ("none", "nil"):
                    continue
                col = _css_color(_on(b, "w:color", "000000")) or "#d0d5dd"
                sz = max(1, round(float(_on(b, "w:sz", "4")) / 8.0, 1))
                sides.append(f"{side}:{sz:g}px solid {col}")
            if sides:
                default_border = ";".join(sides)
        grid = tbl.find(q("w:tblGrid"))
        col_w = [twips_to_px(_on(c, "w:w")) for c in grid.findall(q("w:gridCol"))] if grid is not None else []
        table_style: list[str] = ["border-collapse:collapse;width:100%;table-layout:fixed"]
        if default_border:
            table_style.append(default_border)
        shd = _fill_color(tblpr.find(q("w:shd")) if tblpr is not None else None)
        if shd:
            table_style.append(f"background:{shd}")
        tblw = tblpr.find(q("w:tblW")) if tblpr is not None else None
        if tblw is not None and _on(tblw, "w:type") == "dxa":
            w = twips_to_px(_on(tblw, "w:w"))
            if w > 0:
                table_style[0] = f"border-collapse:collapse;width:{w:g}px;table-layout:fixed"
        jc = _on(tblpr.find(q("w:jc")), "w:val") if tblpr is not None else ""
        if jc in ("center", "right"):
            table_style.append(f"margin-left:{'auto' if jc == 'center' else 'auto'}")
        rows_html: list[str] = []
        for tr in tbl.findall(q("w:tr")):
            cells: list[str] = []
            for tc in tr.findall(q("w:tc")):
                tcpr = tc.find(q("w:tcPr"))
                cs = []
                w_el = tcpr.find(q("w:tcW")) if tcpr is not None else None
                if w_el is not None and _on(w_el, "w:type") == "dxa":
                    w = twips_to_px(_on(w_el, "w:w"))
                    if w > 0:
                        cs.append(f"width:{w:g}px")
                span = int(_on(tcpr.find(q("w:gridSpan")), "w:val", "1") if tcpr is not None else "1")
                attrs = f' colspan="{span}"' if span > 1 else ""
                vmerge = tcpr.find(q("w:vMerge")) if tcpr is not None else None
                if vmerge is not None and _on(vmerge, "w:val", "continue") == "continue":
                    continue
                fill = _fill_color(tcpr.find(q("w:shd")) if tcpr is not None else None)
                if fill:
                    cs.append(f"background:{fill}")
                valign = _on(tcpr.find(q("w:vAlign")), "w:val") if tcpr is not None else ""
                if valign:
                    cs.append(f"vertical-align:{'middle' if valign == 'center' else valign}")
                tcb = tcpr.find(q("w:tcBorders")) if tcpr is not None else None
                if tcb is not None:
                    for side in ("top", "left", "bottom", "right"):
                        b = tcb.find(q(f"w:{side}"))
                        if b is not None and _on(b, "w:val", "single").lower() not in ("none", "nil"):
                            col = _css_color(_on(b, "w:color", "000000")) or "#d0d5dd"
                            sz = max(1, round(float(_on(b, "w:sz", "4")) / 8.0, 1))
                            cs.append(f"border-{side}:{sz:g}px solid {col}")
                mar = tcpr.find(q("w:tcMar")) if tcpr is not None else None
                if mar is not None:
                    parts = []
                    for side in ("top", "left", "bottom", "right"):
                        m = mar.find(q(f"w:{side}"))
                        if m is not None:
                            parts.append(f"padding-{side}:{twips_to_px(_on(m, 'w:w')):g}px")
                    if parts:
                        cs.append(";".join(parts))
                inner: list[str] = []
                for child in tc:
                    if child.tag == q("w:p"):
                        inner.append(self._render_para(child, in_cell=True))
                    elif child.tag == q("w:tbl"):
                        inner.append(self._render_table(child, depth + 1))
                cells.append(f'<td{attrs} style="{";".join(cs)}">{"".join(inner) or "&nbsp;"}</td>')
            if cells:
                rows_html.append("<tr>" + "".join(cells) + "</tr>")
        colgroup = ""
        if col_w:
            colgroup = "<colgroup>" + "".join(f'<col style="width:{w:g}px">' for w in col_w) + "</colgroup>"
        return f'<table style="{";".join(table_style)}">{colgroup}<tbody>{"".join(rows_html)}</tbody></table>'

    def _section_style(self, sectpr: etree._Element) -> tuple[str, str]:
        pgsz = sectpr.find(q("w:pgSz"))
        mar = sectpr.find(q("w:pgMar"))
        if pgsz is not None:
            w = twips_to_px(_on(pgsz, "w:w")) or 794
            h = twips_to_px(_on(pgsz, "w:h")) or 1123
            if _on(pgsz, "w:orient") == "landscape" and w < h:
                w, h = h, w
            self.page_w, self.page_h = w, h
        if mar is not None:
            self.margin = (
                twips_to_px(_on(mar, "w:top"), 72),
                twips_to_px(_on(mar, "w:right"), 72),
                twips_to_px(_on(mar, "w:bottom"), 72),
                twips_to_px(_on(mar, "w:left"), 72),
            )
        page_css = (
            f"width:{self.page_w:g}px;min-height:{self.page_h:g}px;"
            f"padding:{self.margin[0]:g}px {self.margin[1]:g}px {self.margin[2]:g}px {self.margin[3]:g}px"
        )
        box_css = f"width:{self.page_w:g}px"
        return page_css, box_css

    def render(self) -> str:
        body = self.doc_xml.find(q("w:body"))
        if body is None:
            return "<p>（空文档）</p>"
        final_sect = body.find(q("w:sectPr"))
        page_css, box_css = self._section_style(final_sect) if final_sect is not None else (
            "width:794px;min-height:1123px;padding:72px", "width:794px"
        )
        pages: list[str] = []
        buf: list[str] = []
        for child in body:
            if child.tag == q("w:p"):
                ppr = child.find(q("w:pPr"))
                sect = ppr.find(q("w:sectPr")) if ppr is not None else None
                if sect is not None:
                    buf.append(self._render_para(child))
                    pages.append(f'<div class="page" style="{page_css}">{"".join(buf)}</div>')
                    buf = []
                    page_css, box_css = self._section_style(sect)
                    continue
                buf.append(self._render_para(child))
            elif child.tag == q("w:tbl"):
                buf.append(self._render_table(child))
        if buf or not pages:
            pages.append(f'<div class="page" style="{page_css}">{"".join(buf) or "<p>（空文档）</p>"}</div>')
        doc_css = (
            "body{margin:0;background:#eceff3;color:#1a1a1a;"
            'font-family:"SimSun","宋体","Microsoft YaHei",serif;font-size:10.5pt;line-height:1.5}'
            ".doc-wrap{padding:18px 0 40px}"
            ".page{box-sizing:border-box;margin:0 auto 18px;background:#fff;"
            "box-shadow:0 2px 12px rgba(16,24,40,.12);overflow-wrap:break-word}"
            "p{margin:0}p:empty{min-height:1em}"
            "table{empty-cells:show}td{box-sizing:border-box;word-break:break-word}"
            "img{display:block;max-width:100%}"
            ".page-break{height:0;page-break-after:always}"
        )
        return (
            "<!doctype html><html lang=zh-CN><head><meta charset=utf-8>"
            f"<style>{doc_css}</style></head><body>"
            f'<div class="doc-wrap" style="{box_css}">{"".join(pages)}</div>'
            "</body></html>"
        )


def render_docx_html(path: Path) -> str:
    return _DocxRenderer(path).render()


def render_xlsx_html(path: Path) -> str:
    """按真实工作簿渲染 Excel 预览（含合并单元格、样式、列宽）。"""
    import openpyxl
    from openpyxl.utils import get_column_letter

    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    sheets: list[str] = []
    for ws in wb.worksheets:
        max_row = min(ws.max_row or 1, 200)
        max_col = min(ws.max_column or 1, 30)
        merges = {}
        for rng in ws.merged_cells.ranges:
            if rng.min_row <= max_row and rng.min_col <= max_col:
                for r in range(rng.min_row, min(rng.max_row, max_row) + 1):
                    for c in range(rng.min_col, min(rng.max_col, max_col) + 1):
                        merges[(r, c)] = (
                            min(rng.max_row, max_row) - rng.min_row + 1,
                            min(rng.max_col, max_col) - rng.min_col + 1,
                            (r, c) == (rng.min_row, rng.min_col),
                        )
        widths = []
        for c in range(1, max_col + 1):
            dim = ws.column_dimensions.get(get_column_letter(c))
            widths.append(min(max(dim.width or 9, 5), 42) * 7 if dim else 63)
        total_w = sum(widths)
        rows_html: list[str] = []
        for r in range(1, max_row + 1):
            rh = ws.row_dimensions.get(r)
            h = min(max((rh.height or 20) * 1.333, 18), 80) if rh else 22
            cells: list[str] = []
            for c in range(1, max_col + 1):
                if (r, c) in merges:
                    rs, cs, is_origin = merges[(r, c)]
                    if not is_origin:
                        continue
                    rowspan = f' rowspan="{rs}"' if rs > 1 else ""
                    colspan = f' colspan="{cs}"' if cs > 1 else ""
                else:
                    rowspan = colspan = ""
                cell = ws.cell(r, c)
                val = cell.value
                text = "" if val is None else str(val)
                style: list[str] = [f"width:{widths[c - 1]:g}px", "border:1px solid #d0d5dd", "padding:3px 6px", "vertical-align:middle"]
                font = cell.font
                if font:
                    if font.bold:
                        style.append("font-weight:700")
                    if font.italic:
                        style.append("font-style:italic")
                    if font.sz:
                        style.append(f"font-size:{font.sz:g}pt")
                    if font.name:
                        style.append(f"font-family:'{font.name}',sans-serif")
                    if font.color and font.color.rgb and isinstance(font.color.rgb, str) and not font.color.rgb.startswith("00"):
                        col = font.color.rgb[-6:]
                        if re.fullmatch(r"[0-9a-fA-F]{6}", col):
                            style.append(f"color:#{col}")
                fill = cell.fill
                if fill and fill.patternType == "solid" and fill.fgColor and fill.fgColor.rgb:
                    col = str(fill.fgColor.rgb)[-6:]
                    if re.fullmatch(r"[0-9a-fA-F]{6}", col) and col.upper() != "FFFFFF":
                        style.append(f"background:#{col}")
                al = cell.alignment
                if al:
                    if al.horizontal:
                        style.append(f"text-align:{al.horizontal}")
                    if al.vertical:
                        style.append(f"vertical-align:{'middle' if al.vertical == 'center' else al.vertical}")
                    if al.wrap_text:
                        style.append("white-space:pre-wrap")
                if not al or not al.wrap_text:
                    style.append("white-space:nowrap;overflow:hidden;text-overflow:ellipsis")
                cells.append(f'<td{rowspan}{colspan} style="{";".join(style)}">{esc(text)}</td>')
            rows_html.append(f'<tr style="height:{h:g}px">{"".join(cells)}</tr>')
        colgroup = "<colgroup>" + "".join(f'<col style="width:{w:g}px">' for w in widths) + "</colgroup>"
        sheets.append(
            f'<section class="sheet"><h3>{esc(ws.title)}</h3>'
            f'<div class="sheet-scroll"><table style="width:{total_w:g}px;border-collapse:collapse">'
            f"{colgroup}<tbody>{''.join(rows_html)}</tbody></table></div></section>"
        )
    wb.close()
    css = (
        "body{margin:0;background:#eceff3;color:#1a1a1a;font-family:'Microsoft YaHei',sans-serif;font-size:12px}"
        ".wrap{padding:18px}.sheet{background:#fff;margin-bottom:18px;padding:14px;border-radius:4px;box-shadow:0 2px 12px rgba(16,24,40,.1)}"
        ".sheet h3{margin:0 0 10px;font-size:14px;font-weight:600}.sheet-scroll{overflow:auto}"
        "th,td{box-sizing:border-box}tr:first-child td{font-weight:600;background:#f8fafc}"
    )
    return f'<!doctype html><html lang=zh-CN><head><meta charset=utf-8><style>{css}</style></head><body><div class="wrap">{"".join(sheets) or "<p>（空工作簿）</p>"}</div></body></html>'


def render_pptx_html(path: Path) -> str:
    """按真实幻灯片布局渲染 PPTX 预览。"""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.util import Emu

    prs = Presentation(path)
    scale = 960.0 / max(prs.slide_width, 1)
    sw = 960.0
    sh = round(prs.slide_height * scale, 1)
    slides: list[str] = []
    for idx, slide in enumerate(prs.slides, 1):
        bg = "#ffffff"
        try:
            if slide.background.fill.type is not None and slide.background.fill.fore_color.rgb:
                bg = "#" + str(slide.background.fill.fore_color.rgb)[-6:]
        except Exception:  # noqa: BLE001
            pass
        shapes_html: list[str] = []
        for shape in slide.shapes:
            x = round(shape.left * scale, 1)
            y = round(shape.top * scale, 1)
            w = round(shape.width * scale, 1)
            h = round(shape.height * scale, 1)
            base = f"position:absolute;left:{x:g}px;top:{y:g}px;width:{w:g}px;height:{h:g}px;box-sizing:border-box"
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                try:
                    uri = "data:image/png;base64," + base64.b64encode(shape.image.blob).decode("ascii")
                    shapes_html.append(f'<img src="{uri}" alt="" style="{base};object-fit:contain">')
                except Exception:  # noqa: BLE001
                    pass
                continue
            fill = ""
            try:
                if shape.fill.type is not None and shape.fill.fore_color.rgb:
                    fill = "#" + str(shape.fill.fore_color.rgb)[-6:]
            except Exception:  # noqa: BLE001
                pass
            if shape.has_table:
                tbl = shape.table
                rows: list[str] = []
                for row in tbl.rows:
                    tds = []
                    for cell in row.cells:
                        cstyle = "border:1px solid #d0d5dd;padding:4px 6px;vertical-align:middle"
                        try:
                            if cell.fill.type is not None and cell.fill.fore_color.rgb:
                                cstyle += ";background:#" + str(cell.fill.fore_color.rgb)[-6:]
                        except Exception:  # noqa: BLE001
                            pass
                        tds.append(f'<td style="{cstyle}">{esc(cell.text)}</td>')
                    rows.append("<tr>" + "".join(tds) + "</tr>")
                shapes_html.append(f'<div style="{base};overflow:auto"><table style="width:100%;border-collapse:collapse">{"".join(rows)}</table></div>')
                continue
            inner = ""
            if shape.has_text_frame:
                tf = shape.text_frame
                paras: list[str] = []
                for p in tf.paragraphs:
                    pstyle = []
                    if p.alignment:
                        pstyle.append(f"text-align:{str(p.alignment).split()[0].lower()}")
                    runs = []
                    for r in p.runs:
                        rstyle = []
                        if r.font.bold:
                            rstyle.append("font-weight:700")
                        if r.font.italic:
                            rstyle.append("font-style:italic")
                        if r.font.size:
                            rstyle.append(f"font-size:{r.font.size.pt:g}pt")
                        try:
                            if r.font.color and r.font.color.rgb:
                                rstyle.append("color:#" + str(r.font.color.rgb)[-6:])
                        except Exception:  # noqa: BLE001
                            pass
                        if r.font.name:
                            rstyle.append(f"font-family:'{r.font.name}',sans-serif")
                        runs.append(f'<span style="{";".join(rstyle)}">{esc(r.text)}</span>')
                    paras.append(f'<p style="{";".join(pstyle)}">{"".join(runs) or "&nbsp;"}</p>')
                inner = "".join(paras)
            shapes_html.append(f'<div style="{base}{";background:" + fill if fill else ""};overflow:hidden">{inner}</div>')
        slides.append(
            f'<section class="slide" style="width:{sw:g}px;height:{sh:g}px;background:{bg}">'
            f'{"".join(shapes_html)}<div class="pageno">{idx} / {len(prs.slides)}</div></section>'
        )
    css = (
        "body{margin:0;background:#eceff3;color:#1a1a1a;font-family:'Microsoft YaHei',sans-serif}"
        ".wrap{padding:18px}.slide{position:relative;margin:0 auto 18px;background:#fff;box-shadow:0 2px 12px rgba(16,24,40,.12);overflow:hidden}"
        ".slide p{margin:0;line-height:1.35}.pageno{position:absolute;right:12px;bottom:8px;font-size:11px;color:#98a2b3}"
    )
    return f'<!doctype html><html lang=zh-CN><head><meta charset=utf-8><style>{css}</style></head><body><div class="wrap">{"".join(slides)}</div></body></html>'


def render_real_file(path: Path, kind: str) -> str | None:
    """读取磁盘上的真实文件渲染 HTML；不支持或失败返回 None（由调用方回退摘要）。"""
    if not path.is_file():
        return None
    try:
        if path.stat().st_size > 40 * 1024 * 1024:
            return None
        suffix = path.suffix.lower()
        if suffix == ".docx" or (kind == "docx" and suffix in (".doc", ".docx")):
            if suffix != ".docx":
                return None
            return render_docx_html(path)
        if suffix == ".xlsx" or (kind == "xlsx" and suffix in (".xls", ".xlsx")):
            if suffix != ".xlsx":
                return None
            return render_xlsx_html(path)
        if suffix == ".pptx" or (kind == "pptx" and suffix in (".ppt", ".pptx")):
            if suffix != ".pptx":
                return None
            return render_pptx_html(path)
    except Exception:  # noqa: BLE001
        return None
    return None
