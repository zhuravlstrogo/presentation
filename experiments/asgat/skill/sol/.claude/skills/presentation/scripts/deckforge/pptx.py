"""deck.json + тема → нативный PPTX на чистом Python (zipfile + XML, без python-pptx).

Тексты, таблицы и диаграммы редактируются в PowerPoint; у диаграмм есть встроенная таблица
Excel («Изменить данные»). Каркас (тема, мастер-слайд, мастер заметок) взят из проверенного
шаблона в ooxml/. Координаты считаются в px холста 1280×720, как в HTML-рендере.

Раскладка меряет текст по ширинам глифов (fontmetrics.py), а не по числу символов. Та же раскладка
отдаёт замечания: layout_issues(deck, design, base) — без записи файла — и размеры для HTML (layout_plan).
"""
from __future__ import annotations

import datetime
import io
import re
import struct
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as _xesc

from . import fontmetrics as fm
from .charts import (PIE_INSIDE, chart_series, fmt_num, label_format, label_ink, number_format, pie_shares, unit_in_labels, unit_suffix,
                     value_label, value_labels)
from .design import accent_inverse, brand_placeholder, shipped_logo
from .layouts import _UNITS, lang_tag, strip_source_prefix, typo, typo_slide, words

OOXML = Path(__file__).with_name("ooxml")
EMU = 9525  # EMU на 1 px (96 dpi)
NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
INVERSE = {"title", "section", "closing"}
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")

# Геометрия холста (px)
CW = 1136            # ширина контента между полями 72 px
SRC_Y = 644          # верх однострочной подписи источника
SRC_PX = 13
BOTTOM = 620         # нижняя граница тела слайда
SAFE = 0.995         # запас ширины на расхождения рендеров (PowerPoint / LibreOffice)
TITLE_SIZES = (40, 36, 32)
MIN_PX = 14          # наименьший кегль текста на слайде (кроме источника и футера)
TL_TITLE_MIN, TL_TEXT_MIN = 18, 16  # таймлайн: заголовок и текст шага не мельче
SLIDENUM_ID = "{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}"


def x(s) -> str:
    return _xesc(_BAD.sub("", str(s if s is not None else "")), {'"': "&quot;"})


def E(px) -> int:
    return int(round(px * EMU))


def hexc(c: str) -> str:
    return c.lstrip("#").upper()


def plain(s) -> str:
    return str(s or "").replace("**", "")


_MD = re.compile(r"(\*\*.+?\*\*)")


def md_segs(text, bold=False) -> list:
    """**жирный** → [(текст, жирный)] — для измерения и для runs."""
    out = []
    for part in _MD.split(str(text if text is not None else "")):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            out.append((part[2:-2], True))
        else:
            out.append((part, bold))
    return out or [("", bold)]


def est_lines(text, font_px, width_px, k=None, bold=False, family="Arial") -> int:
    """Число строк текста в рамке шириной width_px (по метрикам шрифта; k оставлен для совместимости)."""
    return max(1, fm.n_lines(md_segs(text, bold), font_px, width_px * SAFE, bold, family))


_UNIT_START = re.compile(r"^\s*" + _UNITS + r"(?![\w])")


def number_breaks(lines) -> list:
    """Переносы, рвущие число: «82–|88%», «550|млн», «$|550», «2|247»."""
    out = []
    for a, b in zip(lines, lines[1:]):
        a, b = a.rstrip(), b.lstrip()
        if not a or not b:
            continue
        frag = f"«…{a[-14:]}⏎{b[:12]}…»"
        if re.search(r"\d[–—-]$", a) and b[0].isdigit():
            out.append(f"{frag}: диапазон разорван по тире")
        elif a[-1].isdigit() and _UNIT_START.match(b):
            out.append(f"{frag}: число отделено от единицы")
        elif a[-1] in "$€£№₽" and b[0].isdigit():
            out.append(f"{frag}: знак отделён от числа")
        elif a[-1].isdigit() and re.match(r"^\d{3}(?!\d)", b):
            out.append(f"{frag}: разряды числа разорваны")
    return out


def sub_px(px) -> float:
    """Кегль подпункта списка: 82% от пункта, но не мельче MIN_PX."""
    return max(MIN_PX, px * 0.82)


def head_px(size) -> float:
    """Кегль шапки таблицы (капсом): 80% от ячеек, но не мельче MIN_PX."""
    return max(MIN_PX, size * 0.8)


# ---------- текст ----------

class T:
    """Фабрика runs/абзацев с текущей темой."""

    def __init__(self, theme, lang="ru-RU"):
        self.t = theme
        self.C = theme["colors"]
        self.FH = theme["fonts"]["heading"]
        self.FB = theme["fonts"]["body"]
        self.hbold = theme["fonts"]["headingWeight"] >= 600
        self.lang = lang

    def run(self, text, px, color, bold=False, font=None, spc=None, caps=False):
        attrs = f'lang="{self.lang}" sz="{int(round(px * 75))}" dirty="0"'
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
        return "".join(self.run(t, px, (strong_color or self.C["heading"]) if (b and not bold) else color, b, font)
                       for t, b in md_segs(text, bold))

    def slidenum(self, n, px, color):
        return (f'<a:fld id="{SLIDENUM_ID}" type="slidenum"><a:rPr lang="{self.lang}" sz="{int(round(px * 75))}" dirty="0">'
                f'<a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill><a:latin typeface="{x(self.FB)}"/></a:rPr>'
                f'<a:t>{n}</a:t></a:fld>')

    def p(self, runs, algn="l", line=None, before=None, bullet=None, mar_l=0, indent=0, end_px=None):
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
        end = f'<a:endParaRPr lang="{self.lang}" sz="{int(round(end_px * 75))}" dirty="0"/>' if end_px else ""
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

    def text(self, x0, y0, w, h, paras, anchor="t", fill=None, name="Text", autofit=True, ins=(0, 0, 0, 0), ph=None):
        """Текстовый блок. ph="title"/"ctrTitle" — настоящий плейсхолдер заголовка (структура и навигация PowerPoint)."""
        i = self.nid()
        l, t_, r, b = (E(v) for v in ins)
        fit = "<a:normAutofit/>" if autofit else "<a:noAutofit/>"
        if ph:
            nv = (f'<p:nvSpPr><p:cNvPr id="{i}" name="{x(name)} {i}"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
                  f'<p:nvPr><p:ph type="{ph}"/></p:nvPr></p:nvSpPr>')
        else:
            nv = f'<p:nvSpPr><p:cNvPr id="{i}" name="{x(name)} {i}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        self.items.append(
            f'<p:sp>{nv}'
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

    def table(self, x0, y0, col_w, row_hs, rows_xml):
        i = self.nid()
        grid = "".join(f'<a:gridCol w="{E(w)}"/>' for w in col_w)
        self.items.append(
            f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{i}" name="Table {i}"/><p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
            f'{self.xfrm(x0, y0, sum(col_w), sum(row_hs), "p:xfrm")}<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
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


def chart_xml(chart: dict, theme: dict, font: str, lang: str = "ru-RU", size=(1136.0, 420.0)) -> str:
    C = theme["colors"]
    pal = theme["palette"]
    typ = chart["type"]
    cats = [str(c) for c in chart["categories"]]
    series = chart_series(chart)
    n = len(cats)
    pie = typ in ("pie", "doughnut")
    bars = typ in ("bar", "barh")
    stacked = bool(chart.get("stacked")) and bars
    show_vals = value_labels(chart)
    num_fmt = number_format(chart)
    label_fmt = label_format(chart) + (f'"{unit_suffix(chart["unit"])}"' if unit_in_labels(chart) else "")
    LBL_PX = 11 / 0.75  # кегль подписей значений (11 pt)

    def txpr(px, color, bold=False):
        b = ' b="1"' if bold else ""
        return (f'<c:txPr><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr sz="{int(px * 75)}"{b}>'
                f'<a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill><a:latin typeface="{x(font)}"/><a:cs typeface="{x(font)}"/>'
                f'</a:defRPr></a:pPr><a:endParaRPr lang="{lang}"/></a:p></c:txPr>')

    def sp(color, line=False, w=3.0):
        if line:
            return (f'<c:spPr><a:ln w="{E(w)}" cap="rnd"><a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill>'
                    '<a:round/></a:ln></c:spPr>')
        return f'<c:spPr><a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill><a:ln><a:noFill/></a:ln></c:spPr>'

    no_sp = "<c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>"

    def flags(val, pct=False):
        return (f'<c:showLegendKey val="0"/><c:showVal val="{int(val)}"/><c:showCatName val="0"/>'
                f'<c:showSerName val="0"/><c:showPercent val="{int(pct)}"/><c:showBubbleSize val="0"/>')

    def rich(text, color):
        """Текст подписи значения. Числа форматируются здесь (по языку колоды), а не форматом Excel: PowerPoint и
        LibreOffice применяют к формату свою локаль, и в русской колоде получалось «2,247» или «124» вместо «123,8»."""
        r = f'sz="{int(LBL_PX * 75)}" b="1"'
        fill = f'<a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill><a:latin typeface="{x(font)}"/><a:cs typeface="{x(font)}"/>'
        return (f'<c:tx><c:rich><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr {r}>{fill}</a:defRPr></a:pPr>'
                f'<a:r><a:rPr lang="{lang}" {r}>{fill}</a:rPr><a:t>{x(text)}</a:t></a:r></a:p></c:rich></c:tx>')

    def dlbls_values(values, pos, color):
        """Подписи значений текстом по точкам (данные остаются числами в таблице диаграммы) + общий формат на случай
        «Сбросить текст подписи»."""
        if not show_vals:
            return ('<c:dLbls>' + no_sp + flags(False) + '</c:dLbls>')
        pts = "".join(
            f'<c:dLbl><c:idx val="{i}"/>{rich(value_label(v, chart, lang), color)}'
            f'<c:numFmt formatCode="{x(label_fmt)}" sourceLinked="0"/>{no_sp}<c:dLblPos val="{pos}"/>{flags(True)}</c:dLbl>'
            for i, v in enumerate(values) if isinstance(v, (int, float)))
        return (f'<c:dLbls>{pts}<c:numFmt formatCode="{x(label_fmt)}" sourceLinked="0"/>{no_sp}'
                f'{txpr(LBL_PX, color, True)}<c:dLblPos val="{pos}"/>{flags(True)}</c:dLbls>')

    def dlbls_pie(n_pts):
        """Проценты на секторах: цвет по яркости сектора; у круговой узкие секторы — подпись снаружи."""
        shares = pie_shares(chart)
        pts = []
        for i in range(n_pts):
            inside = typ == "doughnut" or (i < len(shares) and shares[i] >= PIE_INSIDE)
            ink = label_ink(pal[i % len(pal)], theme) if inside else C["heading"]
            pos = "" if typ == "doughnut" else f'<c:dLblPos val="{"ctr" if inside else "outEnd"}"/>'
            pts.append(f'<c:dLbl><c:idx val="{i}"/><c:numFmt formatCode="0%" sourceLinked="0"/>{no_sp}'
                       f'{txpr(LBL_PX, ink, True)}{pos}{flags(False, True)}</c:dLbl>')
        pos = "" if typ == "doughnut" else '<c:dLblPos val="bestFit"/>'
        return (f'<c:dLbls>{"".join(pts)}<c:numFmt formatCode="0%" sourceLinked="0"/>{no_sp}{txpr(LBL_PX, C["heading"], True)}'
                f'{pos}{flags(False, True)}<c:showLeaderLines val="1"/></c:dLbls>')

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
        vals = s["values"]
        if bars:
            lbl = dlbls_values(vals, "ctr", label_ink(color, theme)) if stacked else dlbls_values(vals, "outEnd", C["heading"])
            sers.append(head + sp(color) + '<c:invertIfNegative val="0"/>' + lbl + cat + val + "</c:ser>")
        elif typ == "line":
            marker = (f'<c:marker><c:symbol val="circle"/><c:size val="8"/><c:spPr><a:solidFill><a:srgbClr val="{hexc(C["bg"])}"/></a:solidFill>'
                      f'<a:ln w="{E(2.5)}"><a:solidFill><a:srgbClr val="{hexc(color)}"/></a:solidFill></a:ln></c:spPr></c:marker>')
            sers.append(head + sp(color, line=True) + marker + dlbls_values(vals, "t", C["heading"]) + cat + val + '<c:smooth val="0"/></c:ser>')
        else:
            dpts = "".join(
                f'<c:dPt><c:idx val="{i}"/><c:bubble3D val="0"/><c:spPr><a:solidFill><a:srgbClr val="{hexc(pal[i % len(pal)])}"/></a:solidFill>'
                f'<a:ln w="{E(2)}"><a:solidFill><a:srgbClr val="{hexc(C["bg"])}"/></a:solidFill></a:ln></c:spPr></c:dPt>' for i in range(n))
            sers.append(head + dpts + dlbls_pie(n) + cat + val + "</c:ser>")

    ax_line = f'<c:spPr><a:ln w="{E(1.25)}"><a:solidFill><a:srgbClr val="{hexc(C["muted"])}"/></a:solidFill></a:ln></c:spPr>'
    axes = ""
    if not pie:
        horiz = typ == "barh"
        hide_val = bars and show_vals  # подписи на столбцах — ось значений и сетка лишние
        grid = "" if hide_val else (f'<c:majorGridlines><c:spPr><a:ln w="{E(1)}"><a:solidFill><a:srgbClr val="{hexc(C["hairline"])}"/>'
                                    '</a:solidFill></a:ln></c:spPr></c:majorGridlines>')
        axes = (
            f'<c:catAx><c:axId val="5001"/><c:scaling><c:orientation val="{"maxMin" if horiz else "minMax"}"/></c:scaling>'
            f'<c:delete val="0"/><c:axPos val="{"l" if horiz else "b"}"/>'
            f'<c:numFmt formatCode="General" sourceLinked="1"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="low"/>'
            f'{ax_line}{txpr(15, C["text"] if horiz else C["muted"])}<c:crossAx val="5002"/><c:crosses val="autoZero"/><c:auto val="1"/>'
            f'<c:lblAlgn val="ctr"/><c:lblOffset val="100"/><c:noMultiLvlLbl val="0"/></c:catAx>'
            f'<c:valAx><c:axId val="5002"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="{int(hide_val)}"/>'
            f'<c:axPos val="{"b" if horiz else "l"}"/>{grid}'
            f'<c:numFmt formatCode="{num_fmt}" sourceLinked="0"/><c:majorTickMark val="none"/><c:minorTickMark val="none"/><c:tickLblPos val="nextTo"/>'
            f'<c:spPr><a:ln><a:noFill/></a:ln></c:spPr>{txpr(14, C["muted"])}<c:crossAx val="5001"/>'
            f'<c:crosses val="{"max" if horiz else "autoZero"}"/><c:crossBetween val="between"/></c:valAx>')
    ax_ids = '<c:axId val="5001"/><c:axId val="5002"/>'
    if bars:
        grouping = "stacked" if stacked else "clustered"
        overlap = 100 if stacked else -5
        gap = 50 if typ == "barh" else (60 if n > 3 else 90)
        body = (f'<c:barChart><c:barDir val="{"bar" if typ == "barh" else "col"}"/><c:grouping val="{grouping}"/><c:varyColors val="0"/>'
                f'{"".join(sers)}<c:gapWidth val="{gap}"/><c:overlap val="{overlap}"/>{ax_ids}</c:barChart>')
    elif typ == "line":
        body = f'<c:lineChart><c:grouping val="standard"/><c:varyColors val="0"/>{"".join(sers)}<c:marker val="1"/>{ax_ids}</c:lineChart>'
    elif typ == "pie":
        body = f'<c:pieChart><c:varyColors val="1"/>{"".join(sers)}<c:firstSliceAng val="0"/></c:pieChart>'
    else:
        body = f'<c:doughnutChart><c:varyColors val="1"/>{"".join(sers)}<c:firstSliceAng val="0"/><c:holeSize val="58"/></c:doughnutChart>'
    legend, plot_layout = "", "<c:layout/>"
    if pie:
        # круг слева, легенда справа с заданной шириной: иначе LibreOffice ужимает шрифт длинной легенды
        fw, fh = size
        pw = min(0.5, (fh * 0.92) / max(fw, 1))
        plot_layout = ('<c:layout><c:manualLayout><c:layoutTarget val="inner"/><c:xMode val="edge"/><c:yMode val="edge"/>'
                       f'<c:x val="0.01"/><c:y val="0.04"/><c:w val="{pw:.3f}"/><c:h val="0.92"/></c:manualLayout></c:layout>')
        lx = pw + 0.05
        # ширина легенды — по самой длинной подписи (иначе короткие подписи встают в одну строку)
        lw_px = max([fm.text_width(c, 17, False, font) for c in cats] or [100]) + 64
        # без широкого минимума: при коротких подписях LibreOffice иначе ставит по две записи в строку
        lw = min(0.99 - lx, max(110.0, lw_px) / max(fw, 1))
        lh_frac = min(0.84, (len(cats) * 40 + 24) / max(fh, 1))
        legend = ('<c:legend><c:legendPos val="r"/><c:layout><c:manualLayout><c:xMode val="edge"/><c:yMode val="edge"/>'
                  f'<c:x val="{lx:.3f}"/><c:y val="{(1 - lh_frac) / 2:.3f}"/><c:w val="{lw:.3f}"/><c:h val="{lh_frac:.3f}"/></c:manualLayout></c:layout>'
                  f'<c:overlay val="0"/>{txpr(17, C["text"])}</c:legend>')
    elif len(series) > 1:
        legend = f'<c:legend><c:legendPos val="t"/><c:overlay val="0"/>{txpr(15, C["text"])}</c:legend>'
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{R_NS}">'
            f'<c:date1904 val="0"/><c:lang val="{lang}"/><c:roundedCorners val="0"/>'
            f'<c:chart><c:autoTitleDeleted val="1"/><c:plotArea>{plot_layout}{body}{axes}'
            '<c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr></c:plotArea>'
            f'{legend}<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart>'
            f'<c:spPr><a:noFill/><a:ln><a:noFill/></a:ln></c:spPr>{txpr(14, C["muted"])}'
            '<c:externalData r:id="rId1"><c:autoUpdate val="0"/></c:externalData></c:chartSpace>')


# ---------- сборка слайдов ----------

class Builder:
    """Раскладка слайдов. Одна и та же для build_pptx, layout_issues и layout_plan."""

    def __init__(self, deck, design, base: Path, logo_png: Path | None = None):
        self.deck, self.design, self.base = deck, design, Path(base)
        self.t = design["theme"]
        self.C = self.t["colors"]
        meta = deck.get("meta") or {}
        self.lang = lang_tag(meta.get("lang"))
        self.words = words(meta.get("lang"))
        self.tx = T(self.t, self.lang)
        self.FH, self.FB = self.tx.FH, self.tx.FB
        self.hbold = self.tx.hbold
        self.media = {}  # name → bytes
        self.charts = []  # (name, xml, xlsx)
        self.logo = None
        self.logo_inverse = None
        self.issues = []
        self.plan = []
        self.n = 0
        self.cur = {}
        self.bottom = BOTTOM
        self.no_brand = brand_placeholder(self.t)
        if logo_png and Path(logo_png).is_file() and not (self.no_brand and shipped_logo(logo_png)):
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

    # --- замечания и измерения ---

    def issue(self, level, code, element, msg):
        self.issues.append({"slide": self.n, "level": level, "code": code, "element": element, "msg": msg})

    def lh(self, font=None, bold=False):
        return fm.line_height(font or self.FB, bold)

    def lines(self, text, px, width, bold=False, font=None, spacing=0.0, md=True):
        segs = md_segs(text, bold) if md else [(str(text), bold)]
        return fm.wrap_ex(segs, px, width * SAFE, bold, font or self.FB, spacing)

    def text_h(self, text, px, width, bold=False, font=None, line=1.0, md=True):
        return len(self.lines(text, px, width, bold, font, md=md)[0]) * px * self.lh(font, bold) * line

    def check(self, text, px, width, element, bold=False, font=None, md=True, words=True):
        """Разрывы чисел и слов при итоговом кегле."""
        lines, info = self.lines(text, px, width, bold, font, md=md)
        for b in number_breaks(lines):
            self.issue("warn", "wrap_number", element,
                       f"{b} — перестройте фразу или поставьте неразрывный дефис U+2011 вместо тире в диапазоне")
        if words and info["broken"]:
            w = info["broken"][0]
            self.issue("warn", "word_break", element,
                       f"Слово «{w}» шире блока ({info['max_word']:.0f} px > {width:.0f} px) и будет разорвано — "
                       "сократите или замените слово")
        return lines

    def shrunk(self, size, base, element, what):
        if size < base * 0.85 - 0.01:
            self.issue("warn", "shrunk", element,
                       f"{what}: кегль уменьшен до {size:.0f} px из {base} ({size / base:.0%}) — сократите текст на ~{1 - (size / base) ** 2:.0%}")

    def overflow(self, element, need, avail, what):
        self.issue("error", "overflow", element,
                   f"{what} не помещается даже на минимальном кегле: нужно ~{need:.0f} px по высоте, есть {avail:.0f} — "
                   f"сократите текст примерно на {max(10, round((1 - avail / max(need, 1)) * 100))}% или разбейте слайд")

    # --- общие элементы ---

    def header(self, s, sx):
        tx, C = self.tx, self.C
        y = 56
        if s.get("kicker"):
            k = plain(s["kicker"]).upper()
            lines, _ = fm.wrap_ex(k, 15, CW * SAFE, True, self.FB, 1.5)
            if len(lines) > 1:
                fit = int(len(k) * CW / max(fm.text_width(k, 15, True, self.FB, 1.5), 1))
                self.issue("warn", "kicker_long", "kicker",
                           f"Надзаголовок не помещается в строку ({len(k)} симв.) — сократите до ~{min(45, fit - 3)} симв. (1–5 слов)")
            elif len(k) > 45:
                self.issue("info", "kicker_long", "kicker", f"Надзаголовок длинный ({len(k)} симв.) — лучше 1–5 слов, до 45 симв.")
            h = max(22, len(lines) * 15 * self.lh() + 4)
            sx.text(72, y, CW, h, [tx.p(tx.run(k, 15, C["primary"], True, spc=113))], name="Kicker", autofit=False)
            self.cur["kicker_lines"] = len(lines)
            y += h + 14
        if s.get("title"):
            size, n = self.title_fit(s["title"], 1080, TITLE_SIZES, "title")
            h = n * size * self.lh(self.FH, self.hbold) * 0.95 + 6
            sx.text(72, y, 1080, h, [tx.p(tx.md(s["title"], size, C["heading"], self.hbold, self.FH), line=0.95)],
                    name="Title", autofit=False, ph="title")
            self.cur["title"] = size
            y += h + 28
        return y

    def title_fit(self, title, width, sizes, element, max_lines=2, hero=False):
        """Первый кегль, при котором заголовок ≤ max_lines строк; замечания title_lines."""
        for size in sizes:
            lines = self.lines(title, size, width, self.hbold, self.FH)[0]
            if len(lines) <= max_lines:
                break
        n = len(lines)
        L = len(plain(title))
        if n > max_lines:
            total = fm.text_width(md_segs(title, self.hbold), size, self.hbold, self.FH)
            fit = int(L * max_lines * width * SAFE / max(total, 1)) - 3
            lvl = "error" if n >= max_lines + 2 else "warn"
            self.issue(lvl, "title_lines", element,
                       f"Заголовок {n} строки даже при {size} px ({L} симв.) — сократите до ≤{fit} симв., одна мысль")
        elif n == max_lines and element == "title" and not hero:
            self.issue("info", "title_lines", element, f"Заголовок в {n} строки ({L} симв.) — если можно, сократите до одной")
        if n <= max_lines and size < sizes[0]:
            self.issue("info", "title_lines", element, f"Заголовок уменьшен до {size} px, чтобы уложиться в {max_lines} строки")
        self.check(title, size, width, element, self.hbold, self.FH)
        return size, n

    def source_box(self, s, inverse):
        """Подпись источника: строки и верхняя граница; задаёт self.bottom."""
        self.bottom = BOTTOM
        if not s.get("source"):
            return None
        text = f"{self.words['source']}: " + strip_source_prefix(s["source"])
        lines = self.lines(text, SRC_PX, CW)[0]
        lh = SRC_PX * self.lh()
        y = SRC_Y - (len(lines) - 1) * lh
        if len(lines) > 1:
            fit = int(len(plain(text)) * CW / max(fm.text_width(md_segs(text), SRC_PX, False, self.FB), 1)) - 5
            self.issue("warn", "source_long", "source",
                       f"Подпись источника в {len(lines)} строки ({len(plain(text))} симв.) — сократите до ~{fit} симв.: "
                       "документ и номера разделов, пояснения — в notes")
        self.bottom = min(BOTTOM, y - 24)
        return text, y, len(lines) * lh + 4

    def chrome(self, sx, n, inverse):
        tx, C, t = self.tx, self.C, self.t
        fg = C["onInverse"] if inverse else C["muted"]
        logo = self.logo_inverse if (inverse and self.logo_inverse) else self.logo
        left = 72
        if logo and not (inverse and not t["dark"] and not self.logo_inverse):
            name, (w, h) = logo
            sx.picture(name, 72, 720 - 44, 22 * w / h, 22, "" if self.no_brand else t.get("company") or "logo")
            left = 72 + 22 * w / h + 24
        elif not self.no_brand:
            comp = str(t["company"])
            sx.text(72, 720 - 46, 400, 24, [tx.p(tx.run(comp, 13, C["onInverse"] if inverse else C["heading"], True))],
                    anchor="ctr", name="Company", autofit=False)
            left = 72 + fm.text_width(comp, 13, True, self.FB) + 24
        if t.get("footer"):
            sx.text(max(left, 72), 720 - 46, 300, 24, [tx.p(tx.run(t["footer"], 13, fg))], anchor="ctr", name="Footer", autofit=False)
        if t.get("confidentiality"):
            sx.text(440, 720 - 46, 400, 24, [tx.p(tx.run(t["confidentiality"].upper(), 11, fg, spc=100), algn="ctr")],
                    anchor="ctr", name="Confidentiality", autofit=False)
        sx.text(1108, 720 - 46, 100, 24, [tx.p(tx.slidenum(n, 13, fg), algn="r")], anchor="ctr", name="Slide number", autofit=False)

    def bullet_paras(self, items, px, color=None, line=1.15, first_before=False):
        tx, C = self.tx, self.C
        color = color or C["text"]
        out = []
        for i, b in enumerate(items or []):
            text = b.get("text") if isinstance(b, dict) else b
            before = px * 0.55 if (i or first_before) else None
            out.append(tx.p(tx.md(text, px, color), line=line, before=before, bullet=("char", "■", C["primary"], 60000),
                            mar_l=px * 1.25, indent=-px * 1.25))
            subs = b.get("sub") if isinstance(b, dict) else None
            for sub in subs or []:
                sp = sub_px(px)
                out.append(tx.p(tx.md(sub, sp, C["muted"]), line=line, before=sp * 0.25, bullet=("char", "–", C["muted"], 100000),
                                mar_l=px * 1.25 + sp * 1.1, indent=-sp * 1.1))
        return out

    def bullets_h(self, items, px, width, line=1.15, first_before=False):
        """Высота списка из bullet_paras при кегле px."""
        h = 0.0
        lh = self.lh() * line
        for i, b in enumerate(items or []):
            text = b.get("text") if isinstance(b, dict) else b
            if i or first_before:
                h += px * 0.55
            h += len(self.lines(text, px, width - px * 1.25)[0]) * px * lh
            for sub in (b.get("sub") if isinstance(b, dict) else None) or []:
                sp = sub_px(px)
                h += sp * 0.25 + len(self.lines(sub, sp, width - px * 1.25 - sp * 1.1)[0]) * sp * lh
        return h

    def check_bullets(self, items, px, width, element):
        for i, b in enumerate(items or []):
            text = b.get("text") if isinstance(b, dict) else b
            self.check(text, px, width - px * 1.25, f"{element}[{i}]")
            for j, sub in enumerate((b.get("sub") if isinstance(b, dict) else None) or []):
                sp = sub_px(px)
                self.check(sub, sp, width - px * 1.25 - sp * 1.1, f"{element}[{i}].sub[{j}]")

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

    # --- слайд ---

    def build(self, s, n):
        self.n = n
        self.cur = {}
        s = typo_slide(s)
        lay = s["layout"]
        inverse = lay in INVERSE
        sx = SlideXml(self.C["inverse"] if inverse else self.C["bg"])
        src = self.source_box(s, inverse)
        getattr(self, "l_" + lay.replace("-", "_"))(s, sx)
        if src:
            text, y, h = src
            fg = self.C["onInverse"] if inverse else self.C["muted"]
            sx.text(72, y, CW, h, [self.tx.p(self.tx.md(text, SRC_PX, fg, strong_color=fg))], name="Source", autofit=False)
        self.chrome(sx, n, inverse)
        self.plan.append(self.cur)
        return sx

    # --- макеты ---

    def _hero(self, s, sx, meta=False, ph="title"):
        """Титул/финал: заголовок-плейсхолдер и блок остального текста под ним, по центру по высоте."""
        tx, C = self.tx, self.C
        fg = C["onInverse"]
        soft = mix_to(fg, C["inverse"], 0.15)
        bottom = min(650, self.bottom + 16) if s.get("source") else 650
        top_min = 90
        avail = bottom - top_min
        meta_line = ""
        if meta:
            meta_line = " · ".join(str(v) for v in (s.get("author") or self.deck.get("meta", {}).get("author"),
                                                   s.get("date") or self.deck.get("meta", {}).get("date")) if v)
        bl, contacts = list(s.get("bullets") or []), list(s.get("contacts") or [])
        acc = accent_inverse(self.t)  # primary с контрастом ≥ 4.5:1 к тёмному фону

        def rest(sub_px, bl_px):
            paras, h, first = [], 0.0, True
            if s.get("subtitle"):
                paras.append(tx.p(tx.md(s["subtitle"], sub_px, soft, strong_color=fg), line=1.1))
                h += self.text_h(s["subtitle"], sub_px, 1000) * 1.1
                first = False
            for i, b in enumerate(bl):
                before = None if first else (bl_px * 1.3 if i == 0 else bl_px * 0.36)
                paras.append(tx.p(tx.md(b, bl_px, fg, strong_color=fg), line=1.1, before=before,
                                  bullet=("num", acc), mar_l=bl_px * 1.55, indent=-bl_px * 1.55))
                h += (before or 0) + self.text_h(b, bl_px, 1040 - bl_px * 1.55) * 1.1
                first = False
            for i, c in enumerate(contacts):
                before = None if first else (24 if i == 0 else 4)
                paras.append(tx.p(tx.run(c, 19, soft), before=before))
                h += (before or 0) + self.text_h(c, 19, 1040, md=False)
                first = False
            if meta_line:
                before = None if first else 44
                paras.append(tx.p(tx.run(meta_line, 17, mix_to(fg, C["inverse"], 0.3)), before=before))
                h += (before or 0) + self.text_h(meta_line, 17, 1040, md=False)
            return paras, h

        gap = 22 if s.get("subtitle") else (34 if bl else 44)
        steps = [(26, 22), (24, 20), (22, 19), (20, 17), (18, 16)]
        chosen = None
        for tsizes in ((64, 56, 50), (50, 46, 42), (42, 38)):
            size, nl = self.title_fit_quiet(s["title"], 1040, tsizes)
            th = nl * size * self.lh(self.FH, self.hbold) * 0.92
            for sub_px, bl_px in steps:
                paras, rh = rest(sub_px, bl_px)
                total = th + (gap + rh if paras else 0)
                if total <= avail:
                    chosen = (size, nl, th, sub_px, bl_px, paras, rh, total)
                    break
            if chosen:
                break
        if not chosen:
            sub_px, bl_px = steps[-1]
            paras, rh = rest(sub_px, bl_px)
            total = th + (gap + rh if paras else 0)
            chosen = (size, nl, th, sub_px, bl_px, paras, rh, total)
            self.overflow("bullets" if bl else "subtitle", total, avail, "Текст титульного/финального слайда")
        size, nl, th, sub_px, bl_px, paras, rh, total = chosen
        self.title_fit(s["title"], 1040, (size,), "title", hero=True)
        if bl and bl_px < 22 * 0.85:
            self.shrunk(bl_px, 22, "bullets", "Пункты финального слайда")
        if s.get("subtitle") and sub_px < 26 * 0.85:
            self.shrunk(sub_px, 26, "subtitle", "Подзаголовок")
        for i, b in enumerate(bl):
            self.check(b, bl_px, 1040 - bl_px * 1.55, f"bullets[{i}]")
        y = max(top_min, min(260, (720 - 80 - total) / 2))
        y = max(top_min, min(y, bottom - total))
        self.cur.update({"hero_title": size, "hero_sub": sub_px, "hero_bullets": bl_px})
        sx.rect(72, y - 42, 72, 6, acc, radius=2)
        sx.text(72, y, 1040, th + 8, [tx.p(tx.md(s["title"], size, fg, self.hbold, self.FH, strong_color=fg), line=0.92)],
                name="Title", autofit=False, ph=ph)
        if paras:
            ry = y + th + gap
            sx.text(72, ry, 1040, max(rh + 8, bottom - ry), paras, name="Hero")

    def title_fit_quiet(self, title, width, sizes, max_lines=2):
        for size in sizes:
            n = len(self.lines(title, size, width, self.hbold, self.FH)[0])
            if n <= max_lines:
                return size, n
        return size, n

    def l_title(self, s, sx):
        self._hero(s, sx, meta=True, ph="ctrTitle")

    def l_closing(self, s, sx):
        if len(s.get("bullets") or []) > 5:
            self.issue("warn", "dropped", "bullets", f"В финале {len(s['bullets'])} пунктов — оставьте до 5 главных решений")
        self._hero(s, sx)

    def l_section(self, s, sx):
        tx, C = self.tx, self.C
        fg = C["onInverse"]
        size, nl = self.title_fit(s["title"], 1040, (64, 56, 52, 46), "title", hero=True)
        th = nl * size * self.lh(self.FH, self.hbold) * 0.92
        num_h = 120 * 0.85 * self.lh(self.FH, self.hbold) if s.get("number") else 0
        sub_h = self.text_h(s["subtitle"], 26, 1000) * 1.1 if s.get("subtitle") else 0
        total = (num_h + 10 if num_h else 0) + th + (22 + sub_h if sub_h else 0)
        y = max(80, min(250, (720 - 80 - total) / 2))
        self.cur["hero_title"] = size
        acc = accent_inverse(self.t)
        if s.get("number"):
            sx.text(72, y, 1040, num_h + 4, [tx.p(tx.run(s["number"], 120, acc, self.hbold, self.FH), line=0.85)],
                    name="Number", autofit=False)
            y += num_h + 10
        else:
            sx.rect(72, y - 42, 72, 6, acc, radius=2)
        sx.text(72, y, 1040, th + 8, [tx.p(tx.md(s["title"], size, fg, self.hbold, self.FH, strong_color=fg), line=0.92)],
                name="Title", autofit=False, ph="title")
        if s.get("subtitle"):
            sx.text(72, y + th + 22, 1040, sub_h + 8,
                    [tx.p(tx.md(s["subtitle"], 26, mix_to(fg, C["inverse"], 0.15), strong_color=fg), line=1.1)], name="Subtitle")

    def l_agenda(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header({**s, "title": s.get("title") or self.words["agenda"]}, sx)
        items = s["items"]
        avail = self.bottom - y
        if len(items) > 7:
            self.issue("warn", "dropped", "items", f"{len(items)} пунктов — в повестке лучше 3–7")
        tw = 1058
        for size in (26, 24, 22, 20, 18, 16):
            base_row = min(64, avail / max(len(items), 1))
            rows = [max(base_row, len(self.lines(it, size, tw)[0]) * size * self.lh() * 1.05 + 18) for it in items]
            if sum(rows) <= avail:
                break
        else:
            self.overflow("items", sum(rows), avail, "Повестка")
        self.shrunk(size, 26, "items", "Пункты повестки")
        self.cur["agenda"] = size
        yy = y
        for i, it in enumerate(items):
            row = rows[i]
            self.check(it, size, tw, f"items[{i}]")
            th = len(self.lines(it, size, tw)[0]) * size * self.lh() * 1.05
            ty = yy + (row - th) / 2
            sx.text(72, ty, 70, size * self.lh() * 1.05, [tx.p(tx.run(f"{i + 1:02d}", max(MIN_PX, size - 4), C["primary"], True, self.FH))],
                    anchor="ctr", name="Num", autofit=False)
            sx.text(150, ty, tw, th + 4, [tx.p(tx.md(it, size, C["text"]), line=1.05)], name="Item", autofit=False)
            sx.line(72, yy + row, CW, C["hairline"], 1)
            yy += row

    def l_bullets(self, s, sx):
        y = self.header(s, sx)
        h = self.bottom - y
        items = s["bullets"]
        for size in range(26, 15, -1):
            need = self.bullets_h(items, size, CW)
            if need <= h:
                break
        else:
            self.overflow("bullets", need, h, "Список")
        self.shrunk(size, 26, "bullets", "Список")
        if len(items) > 6:
            self.issue("warn", "dropped", "bullets", f"{len(items)} пунктов — оставьте до 6, остальное в notes")
        self.check_bullets(items, size, CW, "bullets")
        self.cur["body"] = size
        sx.text(72, y, CW, h, self.bullet_paras(items, size), name="Body")

    def _column_h(self, c, size, tw, head_px=26):
        h = 0.0
        if c.get("heading"):
            h += self.text_h(c["heading"], head_px, tw, True, self.FH)
        if c.get("text"):
            h += (14 if h else 0) + self.text_h(c["text"], size, tw) * 1.15
        if c.get("bullets"):
            h += self.bullets_h(c["bullets"], size, tw, first_before=bool(h))
        return h

    def l_two_column(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx)
        h_max = self.bottom - y
        cols = [s.get("left") or {}, s.get("right") or {}]
        tw = 484
        for size in range(22, 13, -1):
            need = max(self._column_h(c, size, tw) for c in cols)
            if need + 60 <= h_max:
                break
        else:
            self.overflow("left" if self._column_h(cols[0], size, tw) >= self._column_h(cols[1], size, tw) else "right",
                          need + 60, h_max, "Текст колонок")
        self.shrunk(size, 22, "left", "Колонки")
        self.cur["body"] = size
        h = min(h_max, max(need + 64, 160))
        for k, c in enumerate(cols):
            side = ("left", "right")[k]
            x0 = 72 + k * 588
            sx.rect(x0, y, 548, h, C["surface"], radius=self.t["radius"], name="Card")
            sx.rect(x0, y, 548, 4, C["primary"] if k else C["hairline"], name="Accent")
            paras = []
            if c.get("heading"):
                paras.append(tx.p(tx.md(c["heading"], 26, C["heading"], True, self.FH)))
                self.check(c["heading"], 26, tw, f"{side}.heading", True, self.FH)
            if c.get("text"):
                paras.append(tx.p(tx.md(c["text"], size, C["text"]), line=1.15, before=14 if paras else None))
                self.check(c["text"], size, tw, f"{side}.text")
            if c.get("bullets"):
                paras += self.bullet_paras(c["bullets"], size, first_before=bool(paras))
                self.check_bullets(c["bullets"], size, tw, f"{side}.bullets")
            sx.text(x0 + 32, y + 28, tw, h - 44, paras, name="Column")

    def l_metrics(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx) + 40
        allm = s["metrics"]
        if len(allm) > 4:
            self.issue("warn", "dropped", f"metrics[{4}]",
                       f"Метрик {len(allm)}, показаны первые 4 — остальные не попадут на слайд (уберите или используйте table/cards)")
        ms = allm[:4]
        k = len(ms)
        gap = 28
        w = (CW - gap * (k - 1)) / k
        vbase = 68 if k <= 2 else 60 if k == 3 else 50
        vs = vbase
        while vs > 30 and any(fm.text_width(str(m["value"]), vs, self.hbold, self.FH) > w * SAFE for m in ms):
            vs -= 2
        for j, m in enumerate(ms):
            vw = fm.text_width(str(m["value"]), vs, self.hbold, self.FH)
            if vw > w * SAFE:
                fit = int(len(str(m["value"])) * w * SAFE / vw)
                self.issue("warn", "overflow", f"metrics[{j}].value",
                           f"Значение «{m['value']}» не помещается в строку даже при {vs} px — сократите до ~{fit} симв. (детали в label)")
        if vs < vbase * 0.85:
            self.issue("info", "shrunk", "metrics", f"Числа уменьшены до {vs} px из {vbase}: самое длинное значение — сократите")
        avail = self.bottom - y - 26
        for lp in (20, 18, 16):
            dp = 16 if lp >= 18 else 14
            hs = []
            for m in ms:
                h = len(self.lines(str(m["value"]), vs, w, self.hbold, self.FH, md=False)[0]) * vs * self.lh(self.FH, self.hbold) * 0.95
                h += 14 + self.text_h(m["label"], lp, w) * 1.1
                if m.get("delta"):
                    arrow = {"up": "▲ ", "down": "▼ "}.get(m.get("trend"), "")
                    h += 10 + self.text_h(arrow + str(m["delta"]), dp, w, True, md=False)
                hs.append(h)
            if max(hs) <= avail:
                break
        else:
            self.overflow(f"metrics[{hs.index(max(hs))}].label", max(hs), avail, "Подписи метрик")
        if lp < 20:
            self.issue("info", "shrunk", "metrics", f"Подписи метрик уменьшены до {lp} px — сократите label/delta")
        self.cur.update({"value": vs, "label": lp, "delta": dp})
        for j, m in enumerate(ms):
            x0 = 72 + j * (w + gap)
            sx.rect(x0, y, w, 4, C["primary"], name="Accent")
            self.check(m["label"], lp, w, f"metrics[{j}].label")
            paras = [tx.p(tx.run(m["value"], vs, C["heading"], self.hbold, self.FH), line=0.95),
                     tx.p(tx.md(m["label"], lp, C["text"]), line=1.1, before=14)]
            if m.get("delta"):
                arrow = {"up": "▲ ", "down": "▼ "}.get(m.get("trend"), "")
                color = C["primary"] if m.get("trend") == "up" else C["muted"]
                paras.append(tx.p(tx.run(arrow + str(m["delta"]), dp, color, True), line=1.1, before=10))
                self.check(arrow + str(m["delta"]), dp, w, f"metrics[{j}].delta", True, md=False)
            sx.text(x0, y + 26, w, self.bottom - y - 26, paras, name="Metric")

    def chart_checks(self, ch, w, h):
        typ = ch["type"]
        cats = [str(c) for c in ch.get("categories") or []]
        n = max(len(cats), 1)
        if typ in ("pie", "doughnut"):
            pw = min(0.5, (h * 0.92) / max(w, 1))
            leg_w = max(120, (0.94 - pw) * w - 30)
            for i, c in enumerate(cats):
                if len(fm.wrap(c, 17, leg_w, False, self.FB)) > 2:
                    self.issue("warn", "chart_label", f"chart.categories[{i}]",
                               f"Подпись «{c}» длинная для легенды круговой ({len(c)} симв.) — сократите до ~28 симв.")
            return
        if typ == "barh":
            lab_w = w * 0.38
            for i, c in enumerate(cats):
                if len(fm.wrap(c, 15, lab_w, False, self.FB)) > 2:
                    self.issue("warn", "chart_label", f"chart.categories[{i}]",
                               f"Подпись «{c}» в 3+ строки ({len(c)} симв.) — сократите до ~{int(len(c) * 2 * lab_w / fm.text_width(c, 15, False, self.FB))} симв.")
            return
        axis = 0 if (typ == "bar" and value_labels(ch)) else 56
        band = (w - axis - 16) / n
        for i, c in enumerate(cats):
            lines, info = fm.wrap_ex(c, 15, band - 8, False, self.FB)
            if info["broken"] or len(lines) > 2:
                self.issue("warn", "chart_label", f"chart.categories[{i}]",
                           f"Подпись «{c}» шире полосы категории (~{band:.0f} px, {len(lines)} строки) — "
                           + ("используйте type: \"barh\" или сократите подписи" if typ == "bar" else "сократите подписи"))
                break
        if typ == "bar" and value_labels(ch) and not ch.get("stacked"):
            series = ch.get("series") or []
            k = max(len(series), 1)
            room = band * 0.95 if k == 1 else band / (1 + (0.6 if n > 3 else 0.9)) / k * 1.25
            for s in series:
                for v in s.get("values") or []:
                    lab = value_label(v, ch, self.lang)
                    lw = fm.text_width(lab, 14.67, True, self.FB)
                    if lw > room:
                        self.issue("warn", "chart_label", "chart.series",
                                   f"Подпись значения «{lab}» шире столбца (~{lw:.0f} > {room:.0f} px) и наедет на соседние — "
                                   "сократите число (млн → млрд), уберите серию или используйте barh")
                        return

    def l_chart(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx)
        ch = s["chart"]
        n = len(self.charts) + 1
        name = f"chart{n}.xml"
        w = 780 if s.get("takeaway") else CW
        h = self.bottom - y
        self.charts.append((name, chart_xml(ch, self.t, self.FB, self.lang, (w, h - 12)), xlsx_bytes(ch["categories"], chart_series(ch))))
        caption = ch.get("unit") and ch["type"] in ("bar", "barh", "line") and not unit_in_labels(ch)
        if caption:
            sx.text(72, y - 6, w, 20, [tx.p(tx.run(ch["unit"], 14, C["muted"]))], name="Unit", autofit=False)
        sx.chart(name, 72, y + 12, w, h - 12)
        self.chart_checks(ch, w, h - 12)
        self.cur["chart_w"] = w
        if s.get("takeaway"):
            tw = 270
            lab_h = MIN_PX * self.lh() + 10
            for size in range(21, 14, -1):
                need = lab_h + self.text_h(s["takeaway"], size, tw) * 1.15
                if need <= h - 52:
                    break
            else:
                self.overflow("takeaway", need + 52, h, "Вывод справа от графика")
            self.shrunk(size, 21, "takeaway", "Вывод")
            self.check(s["takeaway"], size, tw, "takeaway")
            self.cur["takeaway"] = size
            box_h = min(h, max(160, need + 56))
            ty = y + 12 + max(0, (h - 12 - box_h) / 2)
            sx.rect(892, ty, 316, box_h, C["surface"], radius=self.t["radius"], name="Takeaway")
            sx.rect(892, ty, 5, box_h, C["primary"], name="Accent")
            sx.text(918, ty + 26, tw, box_h - 40, [tx.p(tx.run(self.words["takeaway"].upper(), MIN_PX, C["primary"], True, spc=150)),
                                                   tx.p(tx.md(s["takeaway"], size, C["text"]), line=1.15, before=10)],
                    name="Takeaway text")

    # таблица: ширины колонок по содержимому (как авто-раскладка HTML), высота строк по переносам
    def table_layout(self, cols, rows, size, hl):
        hp = head_px(size)
        pad = 28

        def cells(ci):
            out = [(str(cols[ci]).upper(), hp, True, False)]
            for r in rows:
                v = r[ci] if ci < len(r) else ""
                num = isinstance(v, (int, float)) and not isinstance(v, bool)
                out.append((self.cell_text(v), size, ci == hl, num))
            return out

        nat, mins = [], []
        for ci in range(len(cols)):
            cs = cells(ci)
            nat.append(max(fm.text_width(md_segs(t, b), px, b, self.FB, 0.8 if px == hp else 0) for t, px, b, _ in cs) / SAFE + pad + 2)
            mins.append(max(fm.max_word_width(md_segs(t, b), px, b, self.FB) for t, px, b, _ in cs) / SAFE + pad + 2)
        total_nat, total_min = sum(nat), sum(mins)
        if total_nat <= CW:
            col_w = [w_ + (CW - total_nat) * w_ / total_nat for w_ in nat]
        elif total_min <= CW:
            want = [max(0.0, a - b) for a, b in zip(nat, mins)]
            sw = sum(want) or 1
            col_w = [m + (CW - total_min) * wn / sw for m, wn in zip(mins, want)]
        else:
            col_w = [m * CW / total_min for m in mins]
        return col_w, total_min > CW  # второе — длинные слова не помещаются, будут разрывы

    def cell_text(self, v):
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return typo(fmt_num(v, self.lang))
        return str(v)

    def l_table(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx)
        cols, rows, hl = s["columns"], s["rows"], s.get("highlightColumn")
        avail = self.bottom - y
        lh = self.lh()
        base = 19 if len(rows) <= 6 else 16
        fit = None  # наибольший кегль, при котором таблица влезает, но слова рвутся
        for size in [v for v in (19, 18, 17, 16, 15, 14) if v <= base]:
            col_w, tight = self.table_layout(cols, rows, size, hl)
            hp = head_px(size)
            head_h = max(len(fm.wrap(str(c).upper(), hp, (col_w[i] - 28) * SAFE, True, self.FB, 0.8)) for i, c in enumerate(cols)) * hp * lh + 20
            base_row = max(size * lh + 12, min(52, (avail - head_h) / max(len(rows), 1)))
            row_hs = []
            for r in rows:
                need = max(len(self.lines(self.cell_text(r[i]) if i < len(r) else "", size, col_w[i] - 28, i == hl)[0])
                           for i in range(len(cols))) * size * lh + 12
                row_hs.append(max(base_row, need))
            total = head_h + sum(row_hs)
            if total <= avail:
                if not tight:
                    break
                fit = fit or (size, col_w, hp, head_h, row_hs, total)
        else:
            if fit:  # без разрывов слов не получается — берём крупнейший влезающий кегль
                size, col_w, hp, head_h, row_hs, total = fit
            else:
                self.issue("error", "table_overflow", "rows",
                           f"Таблица выше свободного места на ~{total - avail:.0f} px (нужно {total:.0f}, есть {avail:.0f}) и налезет на "
                           f"{'источник' if s.get('source') else 'футер'} — сократите текст ячеек, уберите строки или разбейте таблицу")
        self.shrunk(size, base, "rows", "Таблица")
        self.cur.update({"table": size, "colw": [round(w_ / CW, 4) for w_ in col_w]})
        for i, c in enumerate(cols):
            self.check(str(c).upper(), hp, col_w[i] - 28, f"columns[{i}]", True, md=False)
        warned = set()
        for ri, r in enumerate(rows):
            for i in range(len(cols)):
                if i in warned:
                    continue
                lines, info = self.lines(self.cell_text(r[i]) if i < len(r) else "", size, col_w[i] - 28, i == hl)
                if info["broken"]:
                    warned.add(i)
                    self.issue("warn", "word_break", f"rows[{ri}][{i}]",
                               f"Колонка {i + 1} узкая: «{info['broken'][0]}» разрывается по буквам — сократите слово или текст соседних колонок")
                for b in number_breaks(lines):
                    self.issue("warn", "wrap_number", f"rows[{ri}][{i}]", f"{b} — сократите текст ячейки")

        def cell(content, px, color, bold, num, fill, border_color, border_px, header=False):
            algn = "r" if num else "l"
            runs = tx.run(content, px, color, bold, spc=60) if header else (
                tx.run(content, px, color, bold) if num else tx.md(content, px, color, bold))
            fill_xml = f'<a:solidFill><a:srgbClr val="{hexc(fill)}"/></a:solidFill>' if fill else "<a:noFill/>"
            return (f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/>{tx.p(runs, algn=algn)}</a:txBody>'
                    f'<a:tcPr marL="{E(14)}" marR="{E(14)}" marT="{E(6)}" marB="{E(6)}" anchor="ctr">'
                    '<a:lnL w="0"><a:noFill/></a:lnL><a:lnR w="0"><a:noFill/></a:lnR><a:lnT w="0"><a:noFill/></a:lnT>'
                    f'<a:lnB w="{E(border_px)}"><a:solidFill><a:srgbClr val="{hexc(border_color)}"/></a:solidFill></a:lnB>'
                    f'{fill_xml}</a:tcPr></a:tc>')

        rows_xml = [f'<a:tr h="{E(head_h)}">' + "".join(
            cell(str(c).upper(), hp, C["primary"] if i == hl else C["muted"], True, False, None, C["heading"], 2, header=True)
            for i, c in enumerate(cols)) + "</a:tr>"]
        for r, rh in zip(rows, row_hs):
            cells_ = []
            for i in range(len(cols)):
                v = r[i] if i < len(r) else ""
                num = isinstance(v, (int, float)) and not isinstance(v, bool)
                cells_.append(cell(self.cell_text(v), size, C["heading"] if i == hl else C["text"], i == hl, num,
                                   C["surface"] if i == hl else None, C["hairline"], 1))
            rows_xml.append(f'<a:tr h="{E(rh)}">' + "".join(cells_) + "</a:tr>")
        sx.table(72, y, col_w, [head_h] + row_hs, rows_xml)

    def l_timeline(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx)
        if len(s["steps"]) > 6:
            self.issue("warn", "dropped", "steps[6]", f"Этапов {len(s['steps'])}, показаны первые 6 — объедините этапы")
        steps = s["steps"][:6]
        k = len(steps)
        gap = 24
        w = (CW - gap * (k - 1)) / k
        avail = self.bottom - y
        lab_lines = max(len(fm.wrap(str(st["label"]).upper(), 16, w * SAFE, True, self.FB, 0.5)) for st in steps)
        if lab_lines > 1:
            self.issue("warn", "overflow", "steps[].label", f"Подпись этапа не помещается в строку (колонка {w:.0f} px) — сократите label до 1–2 слов")
        lab_h = lab_lines * 16 * self.lh() + 8
        # заголовок шага 22/20 px → не меньше 18, текст 18 → не меньше 16: мельче на слайде уже не читается
        tbase, xbase = (22 if k <= 4 else 20), 18
        sizes = [(t_, x_) for t_, x_ in ((tbase, 18), (tbase - 1, 18), (tbase - 2, 17), (tbase - 3, 17), (tbase - 4, 16))
                 if t_ >= TL_TITLE_MIN and x_ >= TL_TEXT_MIN] + [(TL_TITLE_MIN, TL_TEXT_MIN)]

        def block_h(tsize, xs):
            hs = [self.text_h(st["title"], tsize, w, True, self.FH) + (10 + self.text_h(st["text"], xs, w) * 1.1 if st.get("text") else 0)
                  for st in steps]
            return lab_h + 70 + max(hs), hs

        for tsize, xs in sizes:
            block, hs = block_h(tsize, xs)
            if block <= avail:
                break
        else:
            j = hs.index(max(hs))
            self.overflow(f"steps[{j}].text" if steps[j].get("text") else f"steps[{j}].title", block, avail,
                          f"Текст этапов (при минимуме {TL_TITLE_MIN}/{TL_TEXT_MIN} px)")
        if xs < xbase or tsize < tbase:
            self.issue("info", "shrunk", "steps",
                       f"Текст этапов уменьшен до {tsize:g}/{xs:g} px из {tbase}/{xbase} — сократите title/text самого длинного этапа")
        self.cur.update({"step_title": tsize, "step_text": xs})
        top = y + max(0, (avail - max(block, 260)) / 2)
        line_y = top + lab_h + 34
        sx.line(72, line_y, CW, C["hairline"], 2)
        for j, st in enumerate(steps):
            x0 = 72 + j * (w + gap)
            sx.text(x0, top, w, lab_h, [tx.p(tx.run(str(st["label"]).upper(), 16, C["primary"], True, spc=40))], name="Label", autofit=False)
            sx.ellipse(x0, line_y - 10, 20, C["primary"] if j == 0 else C["bg"], C["primary"], 4)
            paras = [tx.p(tx.md(st["title"], tsize, C["heading"], True, self.FH), line=1.0)]
            self.check(st["title"], tsize, w, f"steps[{j}].title", True, self.FH)
            if st.get("text"):
                paras.append(tx.p(tx.md(st["text"], xs, C["text"]), line=1.1, before=10))
                self.check(st["text"], xs, w, f"steps[{j}].text")
            sx.text(x0, line_y + 36, w, self.bottom - line_y - 36, paras, name="Step")

    def l_cards(self, s, sx):
        tx, C = self.tx, self.C
        y = self.header(s, sx)
        cards = s["cards"][:4]
        if len(s["cards"]) > 4:
            self.issue("warn", "dropped", "cards[4]", f"Карточек {len(s['cards'])}, показаны первые 4")
        k = len(cards)
        gap = 24
        w = (CW - gap * (k - 1)) / k
        pad = 28
        tw = w - 2 * pad
        avail = self.bottom - y
        has_val = any(c.get("value") for c in cards)
        vbase = 44 if k <= 3 else 38
        vs = vbase
        while has_val and vs > 26 and any(fm.text_width(str(c.get("value") or ""), vs, self.hbold, self.FH) > tw * SAFE for c in cards):
            vs -= 2
        for j, c in enumerate(cards):
            if c.get("value") and fm.text_width(str(c["value"]), vs, self.hbold, self.FH) > tw * SAFE:
                self.issue("warn", "overflow", f"cards[{j}].value", f"Значение «{c['value']}» не помещается в карточку — сократите")

        def card_h(c, hp, bp):
            h = 0.0
            if has_val:
                h += vs * self.lh(self.FH, self.hbold) * 0.95 + 12
            h += self.text_h(c.get("heading", ""), hp, tw, True, self.FH) * 1.05
            if c.get("text"):
                h += 10 + self.text_h(c["text"], bp, tw) * 1.2
            if c.get("bullets"):
                h += self.bullets_h(c["bullets"], bp, tw, first_before=True)
            return h

        for hp, bp in ((24, 20), (22, 19), (22, 18), (20, 17), (20, 16), (18, 15), (18, 14)):
            need = max(card_h(c, hp, bp) for c in cards)
            if need + 2 * pad + 4 <= avail:
                break
        else:
            self.overflow("cards", need + 2 * pad, avail, "Текст карточек")
        self.shrunk(bp, 20, "cards", "Текст карточек")
        self.cur.update({"card_head": hp, "card_body": bp, "card_value": vs})
        ch = min(avail, max(need + 2 * pad + 8, 180))
        for j, c in enumerate(cards):
            x0 = 72 + j * (w + gap)
            sx.rect(x0, y, w, ch, C["surface"], radius=self.t["radius"], name="Card")
            sx.rect(x0, y, w, 4, C["primary"], name="Accent")
            paras = []
            if has_val:
                paras.append(tx.p(tx.run(str(c.get("value") or " "), vs, C["primary"], self.hbold, self.FH), line=0.95))
            paras.append(tx.p(tx.md(c.get("heading", ""), hp, C["heading"], True, self.FH), line=1.05, before=12 if has_val else None))
            self.check(c.get("heading", ""), hp, tw, f"cards[{j}].heading", True, self.FH)
            if c.get("text"):
                paras.append(tx.p(tx.md(c["text"], bp, C["text"]), line=1.2, before=10))
                self.check(c["text"], bp, tw, f"cards[{j}].text")
            if c.get("bullets"):
                paras += self.bullet_paras(c["bullets"], bp, first_before=True)
                self.check_bullets(c["bullets"], bp, tw, f"cards[{j}].bullets")
            sx.text(x0 + pad, y + pad, tw, ch - pad - 12, paras, name="Card text")

    def l_quote(self, s, sx):
        tx, C = self.tx, self.C
        q = s["quote"]
        cap_h = (19 * self.lh() + 36 + (19 * self.lh() + 4 if s.get("role") else 0)) if s.get("author") else 0
        avail = self.bottom - 170
        for size in (42, 38, 34, 30, 28, 24):
            qh = self.text_h(q, size, 1040, False, self.FH) * 1.1
            if qh + cap_h <= avail:
                break
        else:
            self.overflow("quote", qh + cap_h, avail, "Цитата")
        self.shrunk(size, 42 if len(plain(q)) <= 120 else 34, "quote", "Цитата")
        self.check(q, size, 1040, "quote", font=self.FH)
        self.cur["quote"] = size
        top = max(70, min(200, (720 - 90 - 100 - qh - cap_h) / 2))
        sx.text(72, top, 200, 110, [tx.p(tx.run("“", 150, C["primary"], False, self.FH), line=0.8)], name="Quote mark", autofit=False)
        paras = [tx.p(tx.md(q, size, C["heading"], False, self.FH), line=1.1)]
        if s.get("author"):
            paras.append(tx.p(tx.run(s["author"], 19, C["heading"], True), before=36))
            if s.get("role"):
                paras.append(tx.p(tx.run(s["role"], 19, C["muted"]), before=4))
        sx.text(72, top + 100, 1040, self.bottom - top - 100, paras, name="Quote")

    def l_image(self, s, sx):
        tx, C = self.tx, self.C
        has_head = bool(s.get("title") or s.get("kicker"))
        y = self.header(s, sx) if has_head else 0
        cap_h = 0
        if s.get("caption"):
            nl = len(self.lines(s["caption"], 15, CW)[0])
            cap_h = nl * 15 * self.lh() + 6
            if nl > 1:
                self.issue("warn", "source_long", "caption", f"Подпись к картинке в {nl} строки — сократите до одной строки")
        box = (72, y, CW, self.bottom - y - (cap_h + 8 if cap_h else 0)) if has_head else (0, 0, 1280, 720)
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
            sx.picture(name, bx + (bw - w) / 2, by + (bh - h) / 2 if not has_head else by, w, h, s.get("caption") or s.get("title") or "")
        else:
            self.issue("error", "dropped", "image", f"Картинка «{s['image']}» не найдена или не PNG/JPG — путь относительно папки колоды")
            bx, by, bw, bh = box
            sx.rect(bx, by, bw, bh, C["surface"], radius=self.t["radius"])
            sx.text(bx, by, bw, bh, [tx.p(tx.run(f"{self.words['image_missing']}: {s['image']} (PNG/JPG)", 18, C["muted"]), algn="ctr")], anchor="ctr")
        if s.get("caption"):
            sx.text(72, self.bottom - cap_h + 4, CW, cap_h, [tx.p(tx.md(s["caption"], 15, C["muted"]))], name="Caption", autofit=False)


def mix_to(a: str, b: str, t: float) -> str:
    from .design import mix

    return mix(a, b, t)


# ---------- раскладка без записи файла ----------

def _as_design(design, base):
    if isinstance(design, (str, Path)):
        from .design import load_design
        return load_design(str(design), base=Path(base))
    return design


def _run_layout(deck, design, base):
    b = Builder(deck, _as_design(design, base), base)
    for i, s in enumerate(deck.get("slides") or [], 1):
        try:
            b.build(s, i)
        except Exception as e:  # битый слайд не должен ронять проверку всей колоды
            b.n = i
            b.plan.append({})
            b.issue("error", "render_error", "", f"Слайд не раскладывается: {type(e).__name__}: {e} — проверьте поля макета (deck.py check)")
    return b


def layout_issues(deck: dict, design, base: Path) -> list:
    """Замечания раскладки (та же, что при сборке PPTX) в формате Issue, без записи файла."""
    order = {"error": 0, "warn": 1, "info": 2}
    return sorted(_run_layout(deck, design, base).issues, key=lambda i: (i["slide"], order[i["level"]]))


def layout_plan(deck: dict, design, base: Path) -> list:
    """Кегли и ширины, выбранные раскладкой, по слайдам — HTML-рендер берёт их, чтобы совпасть с PPTX."""
    return _run_layout(deck, design, base).plan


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


def _title_ph(lang: str, ph: str = "title", sid: int = 2) -> str:
    """Плейсхолдер заголовка в мастере/макете: слайды наследуют его тип, поэтому работают «Структура» и названия слайдов."""
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="Title Placeholder {sid - 1}"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            f'<p:nvPr><p:ph type="{ph}"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="{E(72)}" y="{E(92)}"/>'
            f'<a:ext cx="{E(1080)}" cy="{E(100)}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
            '<p:txBody><a:bodyPr vert="horz" wrap="square" lIns="0" tIns="0" rIns="0" bIns="0" rtlCol="0" anchor="t"><a:noAutofit/></a:bodyPr>'
            f'<a:lstStyle/><a:p><a:r><a:rPr lang="{lang}" dirty="0"/><a:t>Заголовок слайда</a:t></a:r></a:p></p:txBody></p:sp>')


def _master_xml(lang: str) -> str:
    xml = (OOXML / "slideMaster.xml").read_text(encoding="utf-8")
    xml = xml.replace("</p:grpSpPr></p:spTree>", "</p:grpSpPr>" + _title_ph(lang) + "</p:spTree>", 1)
    return xml.replace('<p:titleStyle>  <a:lvl1pPr algn="ctr"', '<p:titleStyle>  <a:lvl1pPr algn="l"', 1)


def _layout_xml(lang: str) -> str:
    xml = (OOXML / "slideLayout.xml").read_text(encoding="utf-8")
    return xml.replace("</p:grpSpPr></p:spTree>", "</p:grpSpPr>" + _title_ph(lang) + "</p:spTree>", 1)


def _notes_xml(text: str, lang: str = "ru-RU") -> str:
    paras = "".join(f'<a:p><a:r><a:rPr lang="{lang}" dirty="0"/><a:t>{x(line)}</a:t></a:r></a:p>' for line in str(text).split("\n")) or "<a:p/>"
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
    lang = b.lang
    REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    n = len(slides)
    company = "" if b.no_brand else str(t.get("company") or "")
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
          f'<dc:title>{x(meta.get("title"))}</dc:title><dc:creator>{x(meta.get("author") or company)}</dc:creator>'
          f'<dc:language>{x(lang)}</dc:language><cp:lastModifiedBy>deckforge</cp:lastModifiedBy><cp:revision>1</cp:revision>'
          f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>')
        w("docProps/app.xml",
          '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
          'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
          f'<Application>deckforge</Application><PresentationFormat>{"Широкоэкранный" if lang.startswith("ru") else "Widescreen"}</PresentationFormat><Slides>{n}</Slides>'
          f'<Notes>{sum(1 for s in deck["slides"] if s.get("notes"))}</Notes><Company>{x(company)}</Company></Properties>')
        # presentation
        pres_rels = [(f"{REL}/slideMaster", "slideMasters/slideMaster1.xml"), (f"{REL}/notesMaster", "notesMasters/notesMaster1.xml")]
        pres_rels += [(f"{REL}/slide", f"slides/slide{i}.xml") for i in range(1, n + 1)]
        pres_rels += [(f"{REL}/presProps", "presProps.xml"), (f"{REL}/viewProps", "viewProps.xml"),
                      (f"{REL}/theme", "theme/theme1.xml"), (f"{REL}/tableStyles", "tableStyles.xml")]
        sld_ids = "".join(f'<p:sldId id="{256 + i}" r:id="rId{3 + i}"/>' for i in range(n))
        dts = (OOXML / "defaultTextStyle.xml").read_text(encoding="utf-8")
        w("ppt/presentation.xml",
          f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<p:presentation {NS} saveSubsetFonts="1">'
          '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
          '<p:notesMasterIdLst><p:notesMasterId r:id="rId2"/></p:notesMasterIdLst>'
          f'<p:sldIdLst>{sld_ids}</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/>'
          f'{dts}</p:presentation>')
        w("ppt/_rels/presentation.xml.rels", _rels(pres_rels))
        for name in ("presProps.xml", "viewProps.xml", "tableStyles.xml"):
            w(f"ppt/{name}", (OOXML / name).read_text(encoding="utf-8"))
        w("ppt/theme/theme1.xml", _theme_xml(t))
        w("ppt/slideMasters/slideMaster1.xml", _master_xml(lang))
        w("ppt/slideMasters/_rels/slideMaster1.xml.rels", _rels([(f"{REL}/slideLayout", "../slideLayouts/slideLayout1.xml"), (f"{REL}/theme", "../theme/theme1.xml")]))
        w("ppt/slideLayouts/slideLayout1.xml", _layout_xml(lang))
        w("ppt/slideLayouts/_rels/slideLayout1.xml.rels", _rels([(f"{REL}/slideMaster", "../slideMasters/slideMaster1.xml")]))
        w("ppt/notesMasters/notesMaster1.xml", (OOXML / "notesMaster.xml").read_text(encoding="utf-8"))
        w("ppt/notesMasters/_rels/notesMaster1.xml.rels", _rels([(f"{REL}/theme", "../theme/theme1.xml")]))
        for i, (sx, s) in enumerate(zip(slides, deck["slides"]), 1):
            rels = [(f"{REL}/slideLayout", "../slideLayouts/slideLayout1.xml")] + sx.rels
            if s.get("notes"):
                rels.append((f"{REL}/notesSlide", f"../notesSlides/notesSlide{i}.xml"))
                w(f"ppt/notesSlides/notesSlide{i}.xml", _notes_xml(s["notes"], lang))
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
