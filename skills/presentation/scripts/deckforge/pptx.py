"""deck.json + тема → нативный PPTX на чистом Python (zipfile + XML, без python-pptx).

Тексты, таблицы и диаграммы редактируются в PowerPoint; у диаграмм есть встроенная таблица
Excel («Изменить данные»). Каркас (тема, мастер-слайд, мастер заметок) взят из проверенного
шаблона в ooxml/. Координаты считаются в px холста 1280×720, как в HTML-рендере.
"""
from __future__ import annotations

import datetime
import io
import re
import struct
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as _xesc

OOXML = Path(__file__).with_name("ooxml")
EMU = 9525  # EMU на 1 px (96 dpi)
NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
INVERSE = {"title", "section", "closing"}
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def x(s) -> str:
    return _xesc(_BAD.sub("", str(s if s is not None else "")), {'"': "&quot;"})


def E(px) -> int:
    return int(round(px * EMU))


def hexc(c: str) -> str:
    return c.lstrip("#").upper()


def plain(s) -> str:
    return str(s or "").replace("**", "")


def est_lines(text, font_px, width_px, k=0.55) -> int:
    """Грубая оценка числа строк для раскладки (кириллица ~0.55 em на символ)."""
    per_line = max(1, int(width_px / (font_px * k)))
    lines = 0
    for part in plain(text).split("\n"):
        words, cur, n = part.split(), 0, 1
        for w in words:
            if cur and cur + 1 + len(w) > per_line:
                n += 1
                cur = len(w)
            else:
                cur += (1 if cur else 0) + len(w)
        lines += n
    return max(1, lines)


def fit_size(texts, base_px, width_px, height_px, line_h=1.35, min_ratio=0.6, gap_lines=0.0):
    """Подбирает кегль, при котором блок текстов помещается в рамку."""
    size = base_px
    while size > base_px * min_ratio:
        total = sum(est_lines(t, size, width_px) + gap_lines for t in texts) * size * line_h
        if total <= height_px:
            break
        size -= 1
    return size


# ---------- текст ----------

class T:
    """Фабрика runs/абзацев с текущей темой."""

    def __init__(self, theme):
        self.t = theme
        self.C = theme["colors"]
        self.FH = theme["fonts"]["heading"]
        self.FB = theme["fonts"]["body"]
        self.hbold = theme["fonts"]["headingWeight"] >= 600

    def run(self, text, px, color, bold=False, font=None, spc=None, caps=False):
        attrs = f'lang="ru-RU" sz="{int(round(px * 75))}" dirty="0"'
        if bold:
            attrs += ' b="1"'
        if spc:
            attrs += f' spc="{int(spc)}"'
        if caps:
            attrs += ' cap="all"'
        f = x(font or self.FB)
        return (f'<a:r><a:rPr {attrs}><a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill>'
                f'<a:latin typeface="{f}"/><a:cs typeface="{f}"/></a:rPr><a:t>{x(text)}</a:t></a:r>')

    def md(self, text, px, color, bold=False, font=None, strong_color=None):
        """**жирный** → bold-run (цвет заголовков)."""
        out = []
        for part in re.split(r"(\*\*.+?\*\*)", str(text or "")):
            if not part:
                continue
            if part.startswith("**") and part.endswith("**") and len(part) > 4:
                out.append(self.run(part[2:-2], px, strong_color or self.C["heading"], True, font))
            else:
                out.append(self.run(part, px, color, bold, font))
        return "".join(out)

    @staticmethod
    def p(runs, algn="l", line=None, before=None, bullet=None, mar_l=0, indent=0, end_px=None):
        ppr = []
        if line:
            ppr.append(f'<a:lnSpc><a:spcPct val="{int(line * 100000)}"/></a:lnSpc>')
        if before:
            ppr.append(f'<a:spcBef><a:spcPts val="{int(before * 75)}"/></a:spcBef>')
        if bullet is None:
            ppr.append("<a:buNone/>")
        elif bullet[0] == "char":
            ppr.append(f'<a:buClr><a:srgbClr val="{hexc(bullet[2])}"/></a:buClr><a:buSzPct val="{bullet[3] if len(bullet) > 3 else 70000}"/>'
                       f'<a:buFont typeface="Arial"/><a:buChar char="{x(bullet[1])}"/>')
        elif bullet[0] == "num":
            ppr.append(f'<a:buClr><a:srgbClr val="{hexc(bullet[1])}"/></a:buClr><a:buFont typeface="+mj-lt"/><a:buAutoNum type="arabicPeriod"/>')
        attrs = f'algn="{algn}"'
        if mar_l or indent:
            attrs += f' marL="{E(mar_l)}" indent="{E(indent)}"'
        end = f'<a:endParaRPr lang="ru-RU" sz="{int(round(end_px * 75))}" dirty="0"/>' if end_px else ""
        return f'<a:p><a:pPr {attrs}>{"".join(ppr)}</a:pPr>{runs}{end}</a:p>'


# ---------- фигуры ----------

class SlideXml:
    def __init__(self, bg):
        self.bg = bg
        self.items = []
        self.rels = []  # (type, target)
        self._id = 1

    def nid(self):
        self._id += 1
        return self._id

    def rel(self, typ, target):
        self.rels.append((typ, target))
        return f"rId{len(self.rels) + 1}"  # rId1 — layout

    @staticmethod
    def xfrm(x0, y0, w, h, tag="a:xfrm"):
        return f'<{tag}><a:off x="{E(x0)}" y="{E(y0)}"/><a:ext cx="{E(max(w, 0))}" cy="{E(max(h, 0))}"/></{tag}>'

    @staticmethod
    def fill(color):
        return f'<a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill>' if color else "<a:noFill/>"

    def text(self, x0, y0, w, h, paras, anchor="t", fill=None, name="Text", autofit=True, ins=(0, 0, 0, 0)):
        i = self.nid()
        l, t_, r, b = (E(v) for v in ins)
        fit = "<a:normAutofit/>" if autofit else ""
        self.items.append(
            f'<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="{x(name)} {i}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr>{self.xfrm(x0, y0, w, h)}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>{self.fill(fill)}<a:ln><a:noFill/></a:ln></p:spPr>'
            f'<p:txBody><a:bodyPr wrap="square" lIns="{l}" tIns="{t_}" rIns="{r}" bIns="{b}" anchor="{anchor}" rtlCol="0">{fit}</a:bodyPr>'
            f'<a:lstStyle/>{"".join(paras)}</p:txBody></p:sp>')

    def rect(self, x0, y0, w, h, color, radius=0, name="Shape", line=None):
        i = self.nid()
        if radius and min(w, h) > 0:
            adj = min(50000, int(radius / min(w, h) * 100000))
            geom = f'<a:prstGeom prst="roundRect"><a:avLst><a:gd name="adj" fmla="val {adj}"/></a:avLst></a:prstGeom>'
        else:
            geom = '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        ln = f'<a:ln w="{int(line[1] * 12700)}"><a:solidFill><a:srgbClr val="{hexc(line[0])}"/></a:solidFill></a:ln>' if line else "<a:ln><a:noFill/></a:ln>"
        self.items.append(
            f'<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="{name} {i}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr>{self.xfrm(x0, y0, w, h)}{geom}{self.fill(color)}{ln}</p:spPr></p:sp>')

    def ellipse(self, x0, y0, d, fill, line_color, line_px):
        i = self.nid()
        self.items.append(
            f'<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="Dot {i}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr>{self.xfrm(x0, y0, d, d)}<a:prstGeom prst="ellipse"><a:avLst/></a:prstGeom>{self.fill(fill)}'
            f'<a:ln w="{E(line_px)}"><a:solidFill><a:srgbClr val="{hexc(line_color)}"/></a:solidFill></a:ln></p:spPr></p:sp>')

    def line(self, x0, y0, w, color, px=1.0):
        i = self.nid()
        self.items.append(
            f'<p:cxnSp><p:nvCxnSpPr><p:cNvPr id="{i}" name="Line {i}"/><p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr>'
            f'<p:spPr>{self.xfrm(x0, y0, w, 0)}<a:prstGeom prst="line"><a:avLst/></a:prstGeom>'
            f'<a:ln w="{E(px)}"><a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill></a:ln></p:spPr></p:cxnSp>')

    def picture(self, media_name, x0, y0, w, h, descr=""):
        rid = self.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", f"../media/{media_name}")
        i = self.nid()
        self.items.append(
            f'<p:pic><p:nvPicPr><p:cNvPr id="{i}" name="Picture {i}" descr="{x(descr)}"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
            f'<p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
            f'<p:spPr>{self.xfrm(x0, y0, w, h)}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>')

    def chart(self, chart_name, x0, y0, w, h):
        rid = self.rel("http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart", f"../charts/{chart_name}")
        i = self.nid()
        self.items.append(
            f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{i}" name="Chart {i}"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
            f'{self.xfrm(x0, y0, w, h, "p:xfrm")}<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
            f'<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" r:id="{rid}"/></a:graphicData></a:graphic></p:graphicFrame>')

    def table(self, x0, y0, col_w, row_h, rows_xml):
        i = self.nid()
        grid = "".join(f'<a:gridCol w="{E(w)}"/>' for w in col_w)
        self.items.append(
            f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{i}" name="Table {i}"/><p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
            f'{self.xfrm(x0, y0, sum(col_w), row_h * len(rows_xml), "p:xfrm")}<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
            f'<a:tbl><a:tblPr firstRow="1"/><a:tblGrid>{grid}</a:tblGrid>{"".join(rows_xml)}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')

    def xml(self):
        return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:sld {NS}><p:cSld>'
                f'<p:bg><p:bgPr><a:solidFill><a:srgbClr val="{hexc(self.bg)}"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
                '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
                '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
                f'{"".join(self.items)}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')


# ---------- картинки ----------

def image_size(data: bytes):
    """(w, h) для PNG/JPEG/GIF без сторонних библиотек."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", data[6:10])
    if data[:2] == b"\xff\xd8":
        i = 2
        while i < len(data) - 9:
            if data[i] != 0xFF:
                i += 1
                continue
            m = data[i + 1]
            ln = struct.unpack(">H", data[i + 2 : i + 4])[0]
            if m in (0xC0, 0xC1, 0xC2, 0xC3):
                h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                return w, h
            i += 2 + ln
    return None


# ---------- диаграммы ----------

def _col_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def xlsx_bytes(categories, series) -> bytes:
    """Встроенная книга Excel с данными диаграммы (для «Изменить данные» в PowerPoint)."""
    rows = [[""] + [s.get("name", f"Серия {i + 1}") for i, s in enumerate(series)]]
    for ci, c in enumerate(categories):
        rows.append([c] + [s["values"][ci] for s in series])
    cells = []
    for ri, row in enumerate(rows, 1):
        cs = []
        for ci, v in enumerate(row):
            ref = f"{_col_letter(ci)}{ri}"
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                cs.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                cs.append(f'<c r="{ref}" t="inlineStr"><is><t>{x(v)}</t></is></c>')
        cells.append(f'<row r="{ri}">{"".join(cs)}</row>')
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
             f'xmlns:r="{R_NS}"><dimension ref="A1:{_col_letter(len(rows[0]) - 1)}{len(rows)}"/>'
             f'<sheetData>{"".join(cells)}</sheetData></worksheet>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f'<Relationship Id="rId1" Type="{R_NS}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   f'xmlns:r="{R_NS}"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f'<Relationship Id="rId1" Type="{R_NS}/worksheet" Target="worksheets/sheet1.xml"/>'
                   f'<Relationship Id="rId2" Type="{R_NS}/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        z.writestr("xl/styles.xml", (OOXML / "xlsx_styles.xml").read_text(encoding="utf-8"))
    return buf.getvalue()


def chart_xml(chart: dict, theme: dict, font: str) -> str:
    C = theme["colors"]
    pal = theme["palette"]
    typ = chart["type"]
    cats = [str(c) for c in chart["categories"]]
    series = chart["series"][:1] if typ in ("pie", "doughnut") else chart["series"]
    n = len(cats)
    pie = typ in ("pie", "doughnut")

    def txpr(px, color, bold=False):
        b = ' b="1"' if bold else ""
        return (f'<c:txPr><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr sz="{int(px * 75)}"{b}>'
                f'<a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill><a:latin typeface="{x(font)}"/><a:cs typeface="{x(font)}"/>'
                f'</a:defRPr></a:pPr><a:endParaRPr lang="ru-RU"/></a:p></c:txPr>')

    def sp(color, line=False, w=3.0):
        if line:
            return (f'<c:spPr><a:ln w="{E(w)}" cap="rnd"><a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill>'
                    '<a:round/></a:ln></c:spPr>')
        return f'<c:spPr><a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill><a:ln><a:noFill/></a:ln></c:spPr>'

    leader = '<c:showLeaderLines val="1"/>' if pie else ""

    def dlbls(show_val, show_pct=False, pos=None):
        p = f'<c:dLblPos val="{pos}"/>' if pos else ""
        return (f'<c:dLbls><c:numFmt formatCode="#,##0.##" sourceLinked="0"/><c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>'
                f'{txpr(11 / 0.75, C["heading"], True)}{p}<c:showLegendKey val="0"/><c:showVal val="{int(show_val)}"/><c:showCatName val="0"/>'
                f'<c:showSerName val="0"/><c:showPercent val="{int(show_pct)}"/><c:showBubbleSize val="0"/>'
                + leader + "</c:dLbls>")

    sers = []
    last_row = n + 1
    for si, s in enumerate(series):
        col = _col_letter(si + 1)
        color = pal[si % len(pal)]
        tx = (f'<c:tx><c:strRef><c:f>Sheet1!${col}$1</c:f><c:strCache><c:ptCount val="1"/>'
              f'<c:pt idx="0"><c:v>{x(s.get("name", ""))}</c:v></c:pt></c:strCache></c:strRef></c:tx>')
        cat = (f'<c:cat><c:strRef><c:f>Sheet1!$A$2:$A${last_row}</c:f><c:strCache><c:ptCount val="{n}"/>'
               + "".join(f'<c:pt idx="{i}"><c:v>{x(c)}</c:v></c:pt>' for i, c in enumerate(cats))
               + "</c:strCache></c:strRef></c:cat>")
        val = (f'<c:val><c:numRef><c:f>Sheet1!${col}$2:${col}${last_row}</c:f><c:numCache><c:formatCode>General</c:formatCode><c:ptCount val="{n}"/>'
               + "".join(f'<c:pt idx="{i}"><c:v>{v}</c:v></c:pt>' for i, v in enumerate(s["values"]))
               + "</c:numCache></c:numRef></c:val>")
        head = f'<c:ser><c:idx val="{si}"/><c:order val="{si}"/>{tx}'
        if typ == "bar":
            sers.append(head + sp(color) + '<c:invertIfNegative val="0"/>' + dlbls(len(series) <= 2, pos="outEnd") + cat + val + "</c:ser>")
        elif typ == "line":
            marker = (f'<c:marker><c:symbol val="circle"/><c:size val="8"/><c:spPr><a:solidFill><a:srgbClr val="{hexc(C["bg"])}"/></a:solidFill>'
                      f'<a:ln w="{E(2.5)}"><a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill></a:ln></c:spPr></c:marker>')
            sers.append(head + sp(color, line=True) + marker + dlbls(len(series) == 1, pos="t") + cat + val + '<c:smooth val="0"/></c:ser>')
        else:
            dpts = "".join(
                f'<c:dPt><c:idx val="{i}"/><c:bubble3D val="0"/><c:spPr><a:solidFill><a:srgbClr val="{hexc(pal[i % len(pal)])}"/></a:solidFill>'
                f'<a:ln w="{E(2)}"><a:solidFill><a:srgbClr val="{hexc(C["bg"])}"/></a:solidFill></a:ln></c:spPr></c:dPt>' for i in range(n))
            sers.append(head + dpts + dlbls(False, True, "bestFit" if typ == "pie" else None) + cat + val + "</c:ser>")

    ax_line = f'<c:spPr><a:ln w="{E(1.25)}"><a:solidFill><a:srgbClr val="{hexc(C["muted"])}"/></a:solidFill></a:ln></c:spPr>'
    axes = ""
    if not pie:
        axes = (
            f'<c:catAx><c:axId val="5001"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="b"/>'
            f'<c:numFmt formatCode="General" sourceLinked="1"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="low"/>'
            f'{ax_line}{txpr(15, C["muted"])}<c:crossAx val="5002"/><c:crosses val="autoZero"/><c:auto val="1"/><c:lblAlgn val="ctr"/><c:lblOffset val="100"/><c:noMultiLvlLbl val="0"/></c:catAx>'
            f'<c:valAx><c:axId val="5002"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/><c:axPos val="l"/>'
            f'<c:majorGridlines><c:spPr><a:ln w="{E(1)}"><a:solidFill><a:srgbClr val="{hexc(C["hairline"])}"/></a:solidFill></a:ln></c:spPr></c:majorGridlines>'
            f'<c:numFmt formatCode="#,##0.##" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/>'
            f'<c:spPr><a:ln><a:noFill/></a:ln></c:spPr>{txpr(14, C["muted"])}<c:crossAx val="5001"/><c:crosses val="autoZero"/><c:crossBetween val="between"/></c:valAx>')
    ax_ids = '<c:axId val="5001"/><c:axId val="5002"/>'
    if typ == "bar":
        body = f'<c:barChart><c:barDir val="col"/><c:grouping val="clustered"/><c:varyColors val="0"/>{"".join(sers)}<c:gapWidth val="60"/><c:overlap val="-5"/>{ax_ids}</c:barChart>'
    elif typ == "line":
        body = f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{"".join(sers)}<c:marker val="1"/>{ax_ids}</c:lineChart>'
    elif typ == "pie":
        body = f'<c:pieChart><c:varyColors val="1"/>{"".join(sers)}<c:firstSliceAng val="0"/></c:pieChart>'
    else:
        body = f'<c:doughnutChart><c:varyColors val="1"/>{"".join(sers)}<c:firstSliceAng val="0"/><c:holeSize val="58"/></c:doughnutChart>'
    legend = ""
    if pie or len(series) > 1:
        legend = f'<c:legend><c:legendPos val="{"r" if pie else "t"}"/><c:overlay val="0"/>{txpr(15 if not pie else 17, C["text"])}</c:legend>'
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{R_NS}">'
            '<c:date1904 val="0"/><c:lang val="ru-RU"/><c:roundedCorners val="0"/>'
            f'<c:chart><c:autoTitleDeleted val="1"/><c:plotArea><c:layout/>{body}{axes}'
            '<c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr></c:plotArea>'
            f'{legend}<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart>'
            f'<c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>{txpr(14, C["muted"])}'
            '<c:externalData r:id="rId1"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>')


# ---------- сборка слайдов ----------

class Builder:
    def __init__(self, deck, design, base: Path, logo_png: Path | None):
        self.deck, self.design, self.base = deck, design, base
        self.t = design["theme"]
        self.C = self.t["colors"]
        self.tx = T(self.t)
        self.media = {}  # name → bytes
        self.charts = []  # (name, xml, xlsx)
        self.logo = None
        self.logo_inverse = None
        if logo_png and Path(logo_png).is_file():
            self.logo = self.add_media(Path(logo_png))
            inv = Path(logo_png).with_name(Path(logo_png).stem + "-inverse.png")
            if inv.is_file():
                self.logo_inverse = self.add_media(inv)

    def add_media(self, p: Path):
        data = p.read_bytes()
        size = image_size(data)
        if not size:
            return None
        ext = {b"\x89P": "png", b"\xff\xd8": "jpeg", b"GI": "gif"}.get(data[:2], "png")
        name = f"image{len(self.media) + 1}.{ext}"
        self.media[name] = data
        return name, size

    # --- общие элементы ---

    def header(self, s, sx):
        tx, C = self.tx, self.C
        y = 56
        if s.get("kicker"):
            sx.text(72, y, 1136, 22, [tx.p(tx.run(plain(s["kicker"]).upper(), 15, C["primary"], True, spc=150))], name="Kicker")
            y += 36
        if s.get("title"):
            size = 40 if len(plain(s["title"])) <= 60 else 34
            lines = min(3, est_lines(s["title"], size, 1080))
            h = lines * size * 1.18 + 6
            sx.text(72, y, 1080, h, [tx.p(tx.md(s["title"], size, C["heading"], tx.hbold, tx.FH), line=0.95)], name="Title")
            y += h + 28
        return y

    def chrome(self, sx, n, inverse):
        tx, C, t = self.tx, self.C, self.t
        fg = C["onInverse"] if inverse else C["muted"]
        logo = self.logo_inverse if (inverse and self.logo_inverse) else self.logo
        if logo and not (inverse and not t["dark"] and not self.logo_inverse):
            name, (w, h) = logo
            sx.picture(name, 72, 720 - 44, 22 * w / h, 22, t.get("company") or "logo")
        elif t.get("company"):
            sx.text(72, 720 - 46, 400, 24, [tx.p(tx.run(t["company"], 13, C["onInverse"] if inverse else C["heading"], True))], anchor="ctr", name="Company")
        if t.get("footer"):
            sx.text(240, 720 - 46, 300, 24, [tx.p(tx.run(t["footer"], 13, fg))], anchor="ctr", name="Footer")
        if t.get("confidentiality"):
            sx.text(440, 720 - 46, 400, 24, [tx.p(tx.run(t["confidentiality"].upper(), 11, fg, spc=100), algn="ctr")], anchor="ctr", name="Confidentiality")
        sx.text(1108, 720 - 46, 100, 24, [tx.p(tx.run(str(n), 13, fg), algn="r")], anchor="ctr", name="Slide number")

    def bullet_paras(self, items, px, color=None, line=1.15):
        tx, C = self.tx, self.C
        color = color or C["text"]
        out = []
        for b in items or []:
            text = b.get("text") if isinstance(b, dict) else b
            out.append(tx.p(tx.md(text, px, color), line=line, before=px * 0.55, bullet=("char", "■", C["primary"], 60000), mar_l=px * 1.25, indent=-px * 1.25))
            subs = b.get("sub") if isinstance(b, dict) else None
            for sub in subs or []:
                sp = px * 0.82
                out.append(tx.p(tx.md(sub, sp, C["muted"]), line=line, before=sp * 0.25, bullet=("char", "–", C["muted"], 100000), mar_l=px * 1.25 + sp * 1.1, indent=-sp * 1.1))
        return out

    @staticmethod
    def bullet_texts(items):
        out = []
        for b in items or []:
            if isinstance(b, dict):
                out.append(b.get("text", ""))
                out += list(b.get("sub") or [])
            else:
                out.append(b)
        return out

    # --- макеты ---

    def build(self, s, n):
        lay = s["layout"]
        inverse = lay in INVERSE
        sx = SlideXml(self.C["inverse"] if inverse else self.C["bg"])
        getattr(self, "l_" + lay.replace("-", "_"))(s, sx)
        if s.get("source"):
            fg = self.C["onInverse"] if inverse else self.C["muted"]
            sx.text(72, 720 - 76, 1136, 20, [self.tx.p(self.tx.md("Источник: " + str(s["source"]), 13, fg, strong_color=fg))], name="Source")
        self.chrome(sx, n, inverse)
        return sx

    def _hero(self, s, sx, meta=False):
        """Титул/финал: весь текст в одном блоке — PowerPoint сам раскладывает абзацы без наложений."""
        tx, C = self.tx, self.C
        fg = C["onInverse"]
        soft = mix_to(fg, C["inverse"], 0.15)
        title = s["title"]
        size = 64 if len(plain(title)) <= 40 else 54 if len(plain(title)) <= 70 else 46
        paras = [tx.p(tx.md(title, size, fg, tx.hbold, tx.FH, strong_color=fg), line=0.92)]
        est = min(3, est_lines(title, size, 1000, k=0.5)) * size * 1.05
        if s.get("subtitle"):
            paras.append(tx.p(tx.md(s["subtitle"], 26, soft, strong_color=fg), line=1.1, before=20))
            est += est_lines(s["subtitle"], 26, 900, k=0.5) * 26 * 1.3 + 20
        for i, bl in enumerate(s.get("bullets") or []):
            paras.append(tx.p(tx.md(bl, 22, fg, strong_color=fg), line=1.1, before=30 if i == 0 else 8,
                              bullet=("num", C["primary"]), mar_l=34, indent=-34))
            est += est_lines(bl, 22, 960, k=0.5) * 22 * 1.3 + (30 if i == 0 else 8)
        for i, c in enumerate(s.get("contacts") or []):
            paras.append(tx.p(tx.run(c, 19, soft), before=24 if i == 0 else 4))
            est += 19 * 1.3 + (24 if i == 0 else 4)
        if meta:
            m = " · ".join(str(v) for v in (s.get("author") or self.deck.get("meta", {}).get("author"),
                                             s.get("date") or self.deck.get("meta", {}).get("date")) if v)
            if m:
                paras.append(tx.p(tx.run(m, 17, mix_to(fg, C["inverse"], 0.3)), before=44))
                est += 17 * 1.3 + 44
        y = max(90, min(260, (720 - 80 - est) / 2))
        sx.rect(72, y - 42, 72, 6, C["primary"], radius=2)
        sx.text(72, y, 1040, 720 - 70 - y, paras, name="Hero")

    def l_title(self, s, sx):
        self._hero(s, sx, meta=True)

    def l_closing(self, s, sx):
        self._hero(s, sx)

    def l_section(self, s, sx):
        tx, C = self.tx, self.C
        fg = C["onInverse"]
        size = 64 if len(plain(s["title"])) <= 40 else 52
        paras = []
        if s.get("number"):
            paras.append(tx.p(tx.run(s["number"], 120, C["primary"], tx.hbold, tx.FH), line=0.85))
        paras.append(tx.p(tx.md(s["title"], size, fg, tx.hbold, tx.FH, strong_color=fg), line=0.92, before=10))
        if s.get("subtitle"):
            paras.append(tx.p(tx.md(s["subtitle"], 26, mix_to(fg, C["inverse"], 0.15), strong_color=fg), line=1.1, before=20))
        est = (130 if s.get("number") else 0) + min(3, est_lines(s["title"], size, 1000, k=0.5)) * size * 1.05 + (60 if s.get("subtitle") else 0)
        y = max(80, min(250, (720 - 80 - est) / 2))
        if not s.get("number"):
            sx.rect(72, y - 42, 72, 6, C["primary"], radius=2)
        sx.text(72, y, 1040, 720 - 70 - y, paras, name="Section")

    def l_agenda(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header({**s, "title": s.get("title") or "Повестка"}, sx)
        items = s["items"]
        row = min(64, (720 - 100 - y) / max(len(items), 1))
        size = 26 if row >= 56 else 22 if row >= 44 else 18
        for i, it in enumerate(items):
            yy = y + i * row
            sx.text(72, yy, 70, row, [tx.p(tx.run(f"{i + 1:02d}", size - 4, C["primary"], True, tx.FH))], anchor="ctr", name="Num")
            sx.text(150, yy, 1058, row, [tx.p(tx.md(it, size, C["text"]))], anchor="ctr", name="Item")
            sx.line(72, yy + row, 1136, C["hairline"], 1)

    def l_bullets(self, s, sx):
        y = self.header(s, sx)
        h = 720 - 100 - y
        size = fit_size(self.bullet_texts(s["bullets"]), 26, 1100, h, line_h=1.15 * 1.2, gap_lines=0.55)
        sx.text(72, y, 1136, h, self.bullet_paras(s["bullets"], size), name="Body")

    def l_two_column(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx)
        h_max = 720 - 100 - y
        cols = [s.get("left") or {}, s.get("right") or {}]
        texts = []
        for c in cols:
            texts += ([c["text"]] if c.get("text") else []) + self.bullet_texts(c.get("bullets"))
        size = fit_size(texts, 22, 460, h_max - 100, line_h=1.45, gap_lines=0.4)
        need = max(
            (60 if c.get("heading") else 0)
            + sum(est_lines(t, size, 470) + 0.5 for t in (([c["text"]] if c.get("text") else []) + self.bullet_texts(c.get("bullets")))) * size * 1.4
            for c in cols) + 64
        h = min(h_max, max(need, 160))
        for k, c in enumerate(cols):
            x0 = 72 + k * 588
            sx.rect(x0, y, 548, h, C["surface"], radius=self.t["radius"], name="Card")
            sx.rect(x0, y, 548, 4, C["primary"] if k else C["hairline"], name="Accent")
            paras = []
            if c.get("heading"):
                paras.append(tx.p(tx.md(c["heading"], 26, C["heading"], True, tx.FH)))
            if c.get("text"):
                paras.append(tx.p(tx.md(c["text"], size, C["text"]), line=1.15, before=14))
            if c.get("bullets"):
                paras += self.bullet_paras(c["bullets"], size)
            sx.text(x0 + 32, y + 28, 484, h - 44, paras, name="Column")

    def l_metrics(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx) + 40
        ms = s["metrics"][:4]
        k = len(ms)
        gap = 28
        w = (1136 - gap * (k - 1)) / k
        vsize = 68 if k <= 2 else 60 if k == 3 else 50
        for j, m in enumerate(ms):
            x0 = 72 + j * (w + gap)
            sx.rect(x0, y, w, 4, C["primary"], name="Accent")
            vs = vsize
            while vs > 30 and len(str(m["value"])) * vs * 0.55 > w:
                vs -= 2
            paras = [tx.p(tx.run(m["value"], vs, C["heading"], tx.hbold, tx.FH), line=0.95),
                     tx.p(tx.md(m["label"], 20, C["text"]), line=1.1, before=14)]
            if m.get("delta"):
                arrow = {"up": "▲ ", "down": "▼ "}.get(m.get("trend"), "")
                color = C["primary"] if m.get("trend") == "up" else C["muted"]
                paras.append(tx.p(tx.run(arrow + str(m["delta"]), 16, color, True), before=10))
            sx.text(x0, y + 26, w, 720 - 110 - y - 26, paras, name="Metric")

    def l_chart(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx)
        ch = s["chart"]
        n = len(self.charts) + 1
        name = f"chart{n}.xml"
        self.charts.append((name, chart_xml(ch, self.t, self.t["fonts"]["body"]), xlsx_bytes(ch["categories"], ch["series"][:1] if ch["type"] in ("pie", "doughnut") else ch["series"])))
        w = 780 if s.get("takeaway") else 1136
        h = 720 - 110 - y
        if ch.get("unit") and ch["type"] in ("bar", "line"):
            sx.text(72, y - 6, w, 20, [tx.p(tx.run(ch["unit"], 13, C["muted"]), algn="r")], name="Unit")
        sx.chart(name, 72, y + 12, w, h - 12)
        if s.get("takeaway"):
            ty = y + max(0, (h - 300) / 2)
            size = fit_size([s["takeaway"]], 21, 270, 230, line_h=1.4)
            sx.rect(892, ty, 316, 300, C["surface"], radius=self.t["radius"], name="Takeaway")
            sx.rect(892, ty, 5, 300, C["primary"], name="Accent")
            sx.text(918, ty + 26, 270, 256, [tx.p(tx.run("ВЫВОД", 13, C["primary"], True, spc=150)),
                                            tx.p(tx.md(s["takeaway"], size, C["text"]), line=1.15, before=10)], name="Takeaway text")

    def l_table(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx)
        cols, rows, hl = s["columns"], s["rows"], s.get("highlightColumn")
        size = 19 if len(rows) <= 6 else 16
        row_h = min(52, (720 - 110 - y) / (len(rows) + 1))
        # ширины колонок: первая (текстовая) шире
        weights = []
        for ci in range(len(cols)):
            lens = [len(str(cols[ci]))] + [len(plain(r[ci])) if ci < len(r) else 0 for r in rows]
            weights.append(max(6, min(40, max(lens))))
        total = sum(weights)
        col_w = [1136 * w_ / total for w_ in weights]

        def cell(content, px, color, bold, num, fill, border_color, border_px, header=False):
            algn = "r" if num else "l"
            runs = tx.run(content, px, color, bold, spc=60 if header else None) if header else (
                tx.run(content, px, color, bold) if num else tx.md(content, px, color, bold))
            fill_xml = f'<a:solidFill><a:srgbClr val="{hexc(fill)}"/></a:solidFill>' if fill else "<a:noFill/>"
            return (f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/>{tx.p(runs, algn=algn)}</a:txBody>'
                    f'<a:tcPr marL="{E(14)}" marR="{E(14)}" marT="{E(6)}" marB="{E(6)}" anchor="ctr">'
                    '<a:lnL w="0"><a:noFill/></a:lnL><a:lnR w="0"><a:noFill/></a:lnR><a:lnT w="0"><a:noFill/></a:lnT>'
                    f'<a:lnB w="{E(border_px)}"><a:solidFill><a:srgbClr val="{hexc(border_color)}"/></a:solidFill></a:lnB>'
                    f'{fill_xml}</a:tcPr></a:tc>')

        rows_xml = [f'<a:tr h="{E(row_h)}">' + "".join(
            cell(str(c).upper(), size * 0.8, C["primary"] if i == hl else C["muted"], True, False, None, C["heading"], 2, header=True)
            for i, c in enumerate(cols)) + "</a:tr>"]
        for r in rows:
            cells = []
            for i in range(len(cols)):
                v = r[i] if i < len(r) else ""
                num = isinstance(v, (int, float)) and not isinstance(v, bool)
                txt = f"{v:,}".replace(",", " ").replace(".", ",") if num else str(v)
                cells.append(cell(txt, size, C["heading"] if i == hl else C["text"], i == hl, num, C["surface"] if i == hl else None, C["hairline"], 1))
            rows_xml.append(f'<a:tr h="{E(row_h)}">' + "".join(cells) + "</a:tr>")
        sx.table(72, y, col_w, row_h, rows_xml)

    def l_timeline(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx)
        steps = s["steps"][:6]
        k = len(steps)
        gap = 24
        w = (1136 - gap * (k - 1)) / k
        top = y + max(0, (720 - 100 - y - 260) / 2)
        sx.line(72, top + 60, 1136, C["hairline"], 2)
        tsize = 22 if k <= 4 else 19
        for j, st in enumerate(steps):
            x0 = 72 + j * (w + gap)
            sx.text(x0, top, w, 26, [tx.p(tx.run(str(st["label"]).upper(), 16, C["primary"], True, spc=40))], name="Label")
            sx.ellipse(x0, top + 50, 20, C["primary"] if j == 0 else C["bg"], C["primary"], 4)
            paras = [tx.p(tx.md(st["title"], tsize, C["heading"], True, tx.FH), line=1.0)]
            if st.get("text"):
                paras.append(tx.p(tx.md(st["text"], 17, C["text"]), line=1.1, before=10))
            sx.text(x0, top + 96, w, 720 - 100 - top - 96, paras, name="Step")

    def l_quote(self, s, sx):
        tx, C = self.tx, self.C
        q = s["quote"]
        size = 42 if len(q) <= 120 else 34 if len(q) <= 200 else 28
        est = est_lines(q, size, 1040, k=0.5) * size * 1.2 + (90 if s.get("author") else 0)
        top = max(70, min(200, (720 - 90 - 100 - est) / 2))
        sx.text(72, top, 200, 110, [tx.p(tx.run("“", 150, C["primary"], False, "Georgia"), line=0.8)], name="Quote mark")
        paras = [tx.p(tx.md(q, size, C["heading"], False, tx.FH), line=1.1)]
        if s.get("author"):
            paras.append(tx.p(tx.run(s["author"], 19, C["heading"], True), before=36))
            if s.get("role"):
                paras.append(tx.p(tx.run(s["role"], 19, C["muted"]), before=4))
        sx.text(72, top + 100, 1040, 720 - 100 - top - 100, paras, name="Quote")

    def l_image(self, s, sx):
        tx, C = self.tx, self.C
        has_head = bool(s.get("title") or s.get("kicker"))
        y = self.header(s, sx) if has_head else 0
        box = (72, y, 1136, 720 - 110 - y - (30 if s.get("caption") else 0)) if has_head else (0, 0, 1280, 720)
        p = Path(s["image"])
        p = p if p.is_absolute() else self.base / p
        media = self.add_media(p) if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif") else None
        if media:
            name, (iw, ih) = media
            bx, by, bw, bh = box
            r = iw / ih
            w, h = bw, bw / r
            if h > bh:
                h, w = bh, bh * r
            sx.picture(name, bx + (bw - w) / 2, by + (bh - h) / 2 if not has_head else by, w, h, s.get("caption") or "")
        else:
            bx, by, bw, bh = box
            sx.rect(bx, by, bw, bh, C["surface"], radius=self.t["radius"])
            sx.text(bx, by, bw, bh, [tx.p(tx.run(f"Изображение: {s['image']} (нужен PNG/JPG)", 18, C["muted"]), algn="ctr")], anchor="ctr")
        if s.get("caption"):
            sx.text(72, 720 - 108, 1136, 24, [tx.p(tx.md(s["caption"], 15, C["muted"]))], name="Caption")


def mix_to(a: str, b: str, t: float) -> str:
    from .design import mix

    return mix(a, b, t)


# ---------- пакет ----------

CT = {
    "slide": "application/vnd.openxmlformats-officedocument.presentationml.slide+xml",
    "notes": "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml",
    "chart": "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
}


def _rels(items) -> str:
    body = "".join(f'<Relationship Id="rId{i}" Type="{t}" Target="{x(tg)}"/>' for i, (t, tg) in enumerate(items, 1))
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{body}</Relationships>'


def _theme_xml(theme) -> str:
    xml = (OOXML / "theme.xml").read_text(encoding="utf-8")
    C = theme["colors"]
    pal = (theme["palette"] + [C["primary"], C["muted"], C["heading"], C["hairline"], C["surface"], C["text"]])[:6]
    dark_c, light_c = (C["text"], C["bg"]) if not theme["dark"] else (C["bg"], C["text"])
    clr = (f'<a:clrScheme name="Deckforge"><a:dk1><a:srgbClr val="{hexc(dark_c)}"/></a:dk1><a:lt1><a:srgbClr val="{hexc(light_c)}"/></a:lt1>'
           f'<a:dk2><a:srgbClr val="{hexc(C["inverse"])}"/></a:dk2><a:lt2><a:srgbClr val="{hexc(C["surface"])}"/></a:lt2>'
           + "".join(f'<a:accent{i + 1}><a:srgbClr val="{hexc(c)}"/></a:accent{i + 1}>' for i, c in enumerate(pal))
           + f'<a:hlink><a:srgbClr val="{hexc(C["primary"])}"/></a:hlink><a:folHlink><a:srgbClr val="{hexc(C["muted"])}"/></a:folHlink></a:clrScheme>')
    xml = re.sub(r"<a:clrScheme.*?</a:clrScheme>", clr, xml, flags=re.S)
    fh, fb = x(theme["fonts"]["heading"]), x(theme["fonts"]["body"])
    xml = re.sub(r'(<a:majorFont><a:latin typeface=")[^"]*("[^/]*/>)', lambda m: m.group(1) + fh + '"/>', xml, count=1)
    xml = re.sub(r'(<a:minorFont><a:latin typeface=")[^"]*("[^/]*/>)', lambda m: m.group(1) + fb + '"/>', xml, count=1)
    return xml


def _notes_xml(text: str) -> str:
    paras = "".join(f'<a:p><a:r><a:rPr lang="ru-RU" dirty="0"/><a:t>{x(line)}</a:t></a:r></a:p>' for line in str(text).split("\n")) or "<a:p/>"
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:notes {NS}><p:cSld><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
            '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes Placeholder 2"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            f'<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>'
            '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>')


def build_pptx(deck: dict, design: dict, out: Path, base: Path, logo_png: Path | None = None) -> Path:
    b = Builder(deck, design, base, logo_png)
    slides = [b.build(s, i + 1) for i, s in enumerate(deck["slides"])]
    meta = deck.get("meta", {})
    t = design["theme"]
    REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    n = len(slides)
    ct = ['<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
          '<Default Extension="xml" ContentType="application/xml"/>',
          '<Default Extension="png" ContentType="image/png"/><Default Extension="jpeg" ContentType="image/jpeg"/>',
          '<Default Extension="gif" ContentType="image/gif"/>',
          '<Default Extension="xlsx" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"/>',
          '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
          '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>',
          '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>',
          '<Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"/>',
          '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>',
          '<Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presProps+xml"/>',
          '<Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.viewProps+xml"/>',
          '<Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.tableStyles+xml"/>',
          '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>',
          '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>']
    out = Path(out)
    tmp = out.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        w = lambda name, data: z.writestr(name, data)
        w("_rels/.rels", _rels([(f"{REL}/officeDocument", "ppt/presentation.xml"),
                                ("http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties", "docProps/core.xml"),
                                (f"{REL}/extended-properties", "docProps/app.xml")]))
        w("docProps/core.xml",
          '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
          'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:dcmitype="http://purl.org/dc/dcmitype/" '
          'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
          f'<dc:title>{x(meta.get("title"))}</dc:title><dc:creator>{x(meta.get("author") or t.get("company") or "")}</dc:creator>'
          f'<cp:lastModifiedBy>deckforge</cp:lastModifiedBy><cp:revision>1</cp:revision>'
          f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>')
        w("docProps/app.xml",
          '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
          'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
          f'<Application>Microsoft Office PowerPoint</Application><PresentationFormat>Широкоэкранный</PresentationFormat><Slides>{n}</Slides>'
          f'<Notes>{sum(1 for s in deck["slides"] if s.get("notes"))}</Notes><Company>{x(t.get("company") or "")}</Company><AppVersion>16.0000</AppVersion></Properties>')
        # presentation
        pres_rels = [(f"{REL}/slideMaster", "slideMasters/slideMaster1.xml"), (f"{REL}/notesMaster", "notesMasters/notesMaster1.xml")]
        pres_rels += [(f"{REL}/slide", f"slides/slide{i}.xml") for i in range(1, n + 1)]
        pres_rels += [(f"{REL}/presProps", "presProps.xml"), (f"{REL}/viewProps", "viewProps.xml"),
                      (f"{REL}/theme", "theme/theme1.xml"), (f"{REL}/tableStyles", "tableStyles.xml")]
        sld_ids = "".join(f'<p:sldId id="{256 + i}" r:id="rId{3 + i}"/>' for i in range(n))
        w("ppt/presentation.xml",
          f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:presentation {NS} saveSubsetFonts="1">'
          '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
          '<p:notesMasterIdLst><p:notesMasterId r:id="rId2"/></p:notesMasterIdLst>'
          f'<p:sldIdLst>{sld_ids}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/>'
          f'{(OOXML / "defaultTextStyle.xml").read_text(encoding="utf-8")}</p:presentation>')
        w("ppt/_rels/presentation.xml.rels", _rels(pres_rels))
        for name in ("presProps.xml", "viewProps.xml", "tableStyles.xml"):
            w(f"ppt/{name}", (OOXML / name).read_text(encoding="utf-8"))
        w("ppt/theme/theme1.xml", _theme_xml(t))
        w("ppt/slideMasters/slideMaster1.xml", (OOXML / "slideMaster.xml").read_text(encoding="utf-8"))
        w("ppt/slideMasters/_rels/slideMaster1.xml.rels", _rels([(f"{REL}/slideLayout", "../slideLayouts/slideLayout1.xml"), (f"{REL}/theme", "../theme/theme1.xml")]))
        w("ppt/slideLayouts/slideLayout1.xml", (OOXML / "slideLayout.xml").read_text(encoding="utf-8"))
        w("ppt/slideLayouts/_rels/slideLayout1.xml.rels", _rels([(f"{REL}/slideMaster", "../slideMasters/slideMaster1.xml")]))
        w("ppt/notesMasters/notesMaster1.xml", (OOXML / "notesMaster.xml").read_text(encoding="utf-8"))
        w("ppt/notesMasters/_rels/notesMaster1.xml.rels", _rels([(f"{REL}/theme", "../theme/theme1.xml")]))
        for i, (sx, s) in enumerate(zip(slides, deck["slides"]), 1):
            rels = [(f"{REL}/slideLayout", "../slideLayouts/slideLayout1.xml")] + sx.rels
            if s.get("notes"):
                rels.append((f"{REL}/notesSlide", f"../notesSlides/notesSlide{i}.xml"))
                w(f"ppt/notesSlides/notesSlide{i}.xml", _notes_xml(s["notes"]))
                w(f"ppt/notesSlides/_rels/notesSlide{i}.xml.rels",
                  _rels([(f"{REL}/notesMaster", "../notesMasters/notesMaster1.xml"), (f"{REL}/slide", f"../slides/slide{i}.xml")]))
                ct.append(f'<Override PartName="/ppt/notesSlides/notesSlide{i}.xml" ContentType="{CT["notes"]}"/>')
            w(f"ppt/slides/slide{i}.xml", sx.xml())
            w(f"ppt/slides/_rels/slide{i}.xml.rels", _rels(rels))
            ct.append(f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="{CT["slide"]}"/>')
        for k, (name, cxml, xl) in enumerate(b.charts, 1):
            w(f"ppt/charts/{name}", cxml)
            w(f"ppt/embeddings/Microsoft_Excel_Worksheet{k}.xlsx", xl)
            w(f"ppt/charts/_rels/{name}.rels", _rels([(f"{REL}/package", f"../embeddings/Microsoft_Excel_Worksheet{k}.xlsx")]))
            ct.append(f'<Override PartName="/ppt/charts/{name}" ContentType="{CT["chart"]}"/>')
        for name, data in b.media.items():
            w(f"ppt/media/{name}", data)
        w("[Content_Types].xml",
          '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          + "".join(ct) + "</Types>")
    try:
        tmp.replace(out)
    except PermissionError:
        tmp.unlink()
        raise RuntimeError(f"{out.name} открыт в PowerPoint или другой программе — закройте файл и повторите сборку "
                           f"(или соберите под другим именем: --name {out.stem}-v2)")
    return out
