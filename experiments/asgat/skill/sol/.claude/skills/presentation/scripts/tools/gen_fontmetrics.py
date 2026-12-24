"""Генератор таблиц ширин глифов для deckforge/fontmetrics.py (запускается при разработке, не в рантайме).

Нужен fontTools:  /home/ubuntu/tools/venv/bin/python gen_fontmetrics.py [--fonts ~/.local/share/fonts] [--check]

Снимает ширины (advance width, 1/1000 em) с метрически совместимых свободных шрифтов:
  Arial    = Liberation Sans (метрики совпадают с Arial)
  Calibri  = Carlito (метрики совпадают с Calibri)
  Segoe UI ≈ Open Sans (свободного клона с кириллицей нет; Open Sans на ~5% шире — оценка с запасом)
Для прочих семейств считает средний коэффициент ширины относительно Arial на смешанном русско-английском
тексте. Результат вписывается в fontmetrics.py между маркерами BEGIN/END GENERATED.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from fontTools.ttLib import TTFont

HERE = Path(__file__).resolve().parent
TARGET = HERE.parent / "deckforge" / "fontmetrics.py"
FONTS = Path.home() / ".local" / "share" / "fonts"
DEJAVU = [Path("/usr/share/fonts/truetype/dejavu"),
          Path("/home/ubuntu/tools/libreoffice/squashfs-root/opt/libreoffice25.8/share/fonts/truetype")]

FACES = {  # ключ: (файл, запасной DejaVu для отсутствующих глифов: ₽, ₮ и т. п.)
    "arial": ("liberation2/LiberationSans-Regular.ttf", "DejaVuSans.ttf"),
    "arial-b": ("liberation2/LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf"),
    "calibri": ("crosextra/Carlito-Regular.ttf", "DejaVuSans.ttf"),
    "calibri-b": ("crosextra/Carlito-Bold.ttf", "DejaVuSans-Bold.ttf"),
    "segoe": ("opensans/OpenSans-Regular.ttf", "DejaVuSans.ttf"),
    "segoe-b": ("opensans/OpenSans-Bold.ttf", "DejaVuSans-Bold.ttf"),
}

# Семейства, для которых храним только коэффициент ширины к Arial (обычный, жирный)
RATIO_FONTS = {
    "inter": ("google-inter/Inter-Regular.ttf", "google-inter/Inter-Bold.ttf"),
    "golos text": ("google-golostext/GolosText-Regular.ttf", "google-golostext/GolosText-Bold.ttf"),
    "montserrat": ("google-montserrat/Montserrat-Regular.ttf", "google-montserrat/Montserrat-Bold.ttf"),
    "manrope": ("google-manrope/Manrope-Regular.ttf", "google-manrope/Manrope-Bold.ttf"),
    "ibm plex sans": ("google-ibmplexsans/IBMPlexSans-Regular.ttf", "google-ibmplexsans/IBMPlexSans-Bold.ttf"),
    "onest": ("google-onest/Onest-Regular.ttf", "google-onest/Onest-Bold.ttf"),
    "noto sans": ("google-notosans/NotoSans-Regular.ttf", "google-notosans/NotoSans-Bold.ttf"),
    "pt sans": ("ptsans/PT_Sans-Web-Regular.ttf", "ptsans/PT_Sans-Web-Bold.ttf"),
    "times new roman": ("liberation2/LiberationSerif-Regular.ttf", "liberation2/LiberationSerif-Bold.ttf"),
    "open sans": ("opensans/OpenSans-Regular.ttf", "opensans/OpenSans-Bold.ttf"),
    "carlito": ("crosextra/Carlito-Regular.ttf", "crosextra/Carlito-Bold.ttf"),
    "dejavu sans": ("@DejaVuSans.ttf", "@DejaVuSans-Bold.ttf"),
}

RANGES = [
    (0x20, 0x7E), (0xA0, 0xFF), (0x391, 0x3C9), (0x400, 0x45F), (0x490, 0x4FF),
    (0x2000, 0x206F), (0x20A0, 0x20BF), (0x2100, 0x2122), (0x2190, 0x2199),
    (0x2200, 0x2265), (0x25A0, 0x25CF),
]

SAMPLE = ("Выручка выросла на 18% при сохранении маржи. Капитальные затраты оцениваются в 550–800 млн долл. США; "
          "срок окупаемости 5,5–7 лет. Revenue grew 18% year over year while EBITDA margin stayed at 23.5%. "
          "Месторождение, запасы, переработка, концентрат, инфраструктура, электроэнергия, транспорт, риски.")


def find_dejavu(name: str) -> Path:
    for d in DEJAVU:
        if (d / name).is_file():
            return d / name
    raise FileNotFoundError(name)


def font_path(rel: str, fonts: Path) -> Path:
    return find_dejavu(rel[1:]) if rel.startswith("@") else fonts / rel


class Face:
    def __init__(self, path: Path):
        self.f = TTFont(str(path))
        self.upm = self.f["head"].unitsPerEm
        self.cmap = self.f.getBestCmap()
        self.hmtx = self.f["hmtx"].metrics
        hh, os2 = self.f["hhea"], self.f["OS/2"]
        self.line = max((hh.ascent - hh.descent + hh.lineGap), (os2.usWinAscent + os2.usWinDescent)) / self.upm

    def width(self, cp: int):
        g = self.cmap.get(cp)
        if g is None:
            return None
        return self.hmtx[g][0] * 1000.0 / self.upm

    def text(self, s: str) -> float:
        return sum(self.width(ord(c)) or 550 for c in s)


def build(fonts: Path) -> str:
    out = ["# --- BEGIN GENERATED (tools/gen_fontmetrics.py) ---",
           "# ширины в 1/1000 em: {грань: {начальный код: (ширины подряд, 0 — глифа нет)}}",
           "_W = {"]
    lines = {}
    for key, (rel, fb) in FACES.items():
        face, fallback = Face(fonts / rel), Face(find_dejavu(fb))
        lines[key] = round(face.line, 3)
        chunks = []
        for a, b in RANGES:
            ws = []
            for cp in range(a, b + 1):
                w = face.width(cp)
                if w is None and cp in (0x20BD, 0x20AE, 0x20B8, 0x2116, 0x20B4):
                    w = fallback.width(cp)  # так поступают LibreOffice и PowerPoint: глиф из запасного шрифта
                ws.append(int(round(w)) if w is not None else 0)
            # обрезаем нули по краям диапазона, чтобы таблица была компактнее
            while ws and ws[-1] == 0:
                ws.pop()
            start = a
            while ws and ws[0] == 0:
                ws.pop(0)
                start += 1
            if ws:
                chunks.append(f"  0x{start:04X}: ({','.join(map(str, ws))},),")
        out.append(f' "{key}": {{')
        out += ["  " + c for c in chunks]
        out.append(" },")
    out.append("}")
    out.append(f"_LINE = {lines!r}  # высота строки при одинарном интервале, em")
    arial_r, arial_b = Face(fonts / FACES["arial"][0]), Face(fonts / FACES["arial-b"][0])
    ratios = {}
    for fam, (r, b) in RATIO_FONTS.items():
        fr, fbd = Face(font_path(r, fonts)), Face(font_path(b, fonts))
        ratios[fam] = (round(fr.text(SAMPLE) / arial_r.text(SAMPLE), 3), round(fbd.text(SAMPLE) / arial_b.text(SAMPLE), 3),
                       round(fr.line, 3))
    out.append("# коэффициент ширины к Arial (обычный, жирный) и высота строки — сняты с установленных шрифтов")
    out.append("_RATIO = {")
    out += [f"    {k!r}: {v!r}," for k, v in sorted(ratios.items())]
    out.append("}")
    out.append("# --- END GENERATED ---")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--fonts", default=str(FONTS))
    ap.add_argument("--print", action="store_true", help="только напечатать блок")
    a = ap.parse_args(argv)
    block = build(Path(a.fonts).expanduser())
    if a.print or not TARGET.is_file():
        print(block)
        return 0
    src = TARGET.read_text(encoding="utf-8")
    new, n = re.subn(r"# --- BEGIN GENERATED.*?# --- END GENERATED ---", lambda m: block, src, flags=re.S)
    if not n:
        print("маркеры BEGIN/END GENERATED не найдены в fontmetrics.py", file=sys.stderr)
        return 1
    TARGET.write_text(new, encoding="utf-8")
    print(f"обновлено: {TARGET} ({len(block)} байт данных)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
