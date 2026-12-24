"""Диаграммы как inline-SVG для HTML/PDF (в PPTX диаграммы нативные — см. pptx.py) и общие правила подписей.

Правила одни для обоих рендеров: подписи значений — у столбцов до 2 серий (стек — до 4) и у линии с одной
серией; короткая единица («%», «млн ₽», ≤7 симв.) при одной серии пишется в подписях, иначе — подписью над графиком;
при подписях на столбцах ось значений и сетка не рисуются.
Числа в подписях — по языку колоды (ru: «2 247», «123,8»; en: «2,247», «123.8»), с точностью данных (≤ 2 знаков);
в PPTX подписи пишутся текстом, а не форматом Excel, чтобы не зависеть от локали PowerPoint/LibreOffice.
Проценты круговой — на секторах, цвет подписи по яркости сектора (label_ink).
"""
from __future__ import annotations

import math
from html import escape

from . import fontmetrics as fm
from .design import luminance, text_on


def esc(s) -> str:
    return escape(str(s if s is not None else ""), quote=True)


# Разделители чисел по языку колоды: (десятичный, тысячи). По умолчанию — как в английском.
_SEP_SPACE = ("ru", "uk", "be", "kk", "uz", "ky", "tg", "fr", "pl", "cs", "sk", "bg", "fi", "sv", "nb", "no", "nn", "lt", "lv",
              "et", "hu", "hy", "ka", "az")
_SEP_DOT = ("de", "es", "it", "pt", "tr", "nl", "id", "da", "ro", "el", "sr", "hr", "sl", "vi")


def num_seps(lang="ru") -> tuple:
    """Десятичный разделитель и разделитель тысяч для языка: ru → («,», U+00A0), en → («.», «,»), de → («,», «.»)."""
    l = str(lang or "ru").replace("_", "-").split("-")[0].lower()
    if l in _SEP_SPACE:
        return ",", "\u00a0"
    if l in _SEP_DOT:
        return ",", "."
    return ".", ","


def decimals(v, cap: int = 2) -> int:
    """Знаков после запятой в числе из данных (123.8 → 1, 351.08 → 2), не больше cap."""
    v = float(v)
    if not math.isfinite(v) or v == int(v):
        return 0
    r = repr(v)
    if "e" in r or "E" in r:
        return cap
    return min(cap, len(r.split(".")[1].rstrip("0")))


def fmt_num(v, lang="ru") -> str:
    """Число по правилам языка колоды без потери точности данных: ru — «2 247», «123,8», «351,08»; en — «2,247», «123.8».

    Знаков после запятой — сколько в данных, но не больше 2; разряды через неразрывный пробел (ru), запятую (en)."""
    v = float(v)
    d = decimals(v)
    s = f"{v:,.{d}f}"
    if d:
        s = s.rstrip("0").rstrip(".")
    if s in ("-0", "−0"):
        s = "0"
    dec, th = num_seps(lang)
    return s.replace(",", "\x00").replace(".", dec).replace("\x00", th)


def nice_max(v: float) -> float:
    if v <= 0:
        return 1
    p = 10 ** math.floor(math.log10(v))
    for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if m * p >= v:
            return m * p
    return 10 * p


# ---------- общие правила (PPTX и HTML) ----------

def chart_series(chart: dict) -> list:
    return (chart.get("series") or [])[:1] if chart.get("type") in ("pie", "doughnut") else (chart.get("series") or [])


def value_labels(chart: dict) -> bool:
    """Показывать ли подписи значений: столбцы — до 2 серий (стек — до 4), линия — 1 серия."""
    typ, n = chart.get("type"), len(chart.get("series") or [])
    if typ in ("bar", "barh"):
        return n <= (4 if chart.get("stacked") else 2) and len(chart.get("categories") or []) <= 12
    if typ == "line":
        return n == 1
    return False


def unit_in_labels(chart: dict) -> bool:
    """Короткая единица («%», «млн ₽») пишется в подписях значений; длинная — подписью над графиком."""
    u = str(chart.get("unit") or "").strip()
    one = len(chart.get("series") or []) == 1  # у соседних столбцов двух серий подписи с единицей наезжают
    return bool(u) and len(u) <= 7 and one and value_labels(chart) and chart.get("type") not in ("pie", "doughnut") and not chart.get("stacked")


def unit_suffix(unit) -> str:
    u = str(unit or "").strip()
    return u if u in ("%", "‰") else ("\u00a0" + u if u else "")


def _values(chart: dict) -> list:
    return [v for s in chart_series(chart) for v in s.get("values") or [] if isinstance(v, (int, float)) and not isinstance(v, bool)]


def number_format(chart: dict) -> str:
    """Формат чисел оси нативной диаграммы: разряды у целых, без хвостовой точки («550.») у дробных."""
    vals = _values(chart)
    if all(float(v).is_integer() for v in vals):
        return "#,##0"
    if max([abs(v) for v in vals] or [0]) < 1000:
        return "General"
    return "#,##0"  # при значениях от тысячи деления оси круглые — «1 400», а не «1 400,0»


def label_format(chart: dict) -> str:
    """Запасной формат подписей значений (если в PowerPoint сбросить текст подписи): точность как в данных, ≤ 2 знаков."""
    d = max([decimals(v) for v in _values(chart)] or [0])
    return "#,##0" + ("" if d == 0 else ".0" if d == 1 else ".0#")


def value_label(v, chart: dict, lang="ru") -> str:
    """Текст подписи значения — один для PPTX и HTML: число по языку колоды + короткая единица."""
    return fmt_num(v, lang) + (unit_suffix(chart.get("unit")) if unit_in_labels(chart) else "")


def label_ink(fill: str, theme: dict) -> str:
    """Цвет подписи на заливке (сегмент стека, сектор круга): белый на тёмной, тёмный на светлой."""
    h = theme["colors"].get("heading", "#111111")
    return text_on(fill, dark=h if luminance(h) < 0.2 else "#111111")


PIE_INSIDE = 0.06  # сектор меньше 6% — подпись процента снаружи (внутри не помещается)


def pie_shares(chart: dict) -> list:
    vals = [max(0, v) for v in ((chart_series(chart) or [{}])[0].get("values") or [])]
    total = sum(vals) or 1
    return [v / total for v in vals]


def wrap_label(text, max_px, px=15, max_lines=3, family="Arial", bold=False):
    """Перенос подписи по словам под ширину max_px по метрикам шрифта; лишнее обрезается «…»."""
    lines = fm.wrap(str(text), px, max(max_px, px * 2), bold, family)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip() + "…"
    out = []
    for ln in lines:
        while len(ln) > 2 and fm.text_width(ln, px, bold, family) > max_px:
            ln = ln[:-2].rstrip() + "…"
        out.append(ln)
    return out or [""]


# ---------- SVG ----------

def chart_svg(chart: dict, theme: dict, width: int = 760, height: int = 440, lang="ru") -> str:
    """SVG диаграммы; lang — язык колоды (разделители чисел в подписях и на оси)."""
    t = chart.get("type", "bar")
    font = (theme.get("fonts") or {}).get("body") or "Arial"
    if t in ("pie", "doughnut"):
        return _pie(chart, theme, width, height, t == "doughnut", font, lang)
    if t == "barh":
        return _barh(chart, theme, width, height, font, lang)
    return _xy(chart, theme, width, height, t == "line", font, lang)


def _legend(series, theme, y, width, font):
    """Легенда сверху в одну или несколько строк. → (svg, высота)."""
    if len(series) < 2:
        return "", 0
    x, row, out = 0.0, 0, []
    for i, s in enumerate(series):
        name = str(s.get("name", ""))
        w = 18 + fm.text_width(name, 15, False, font) + 22
        if x and x + w > width:
            x, row = 0.0, row + 1
        out.append(f'<rect x="{x:.1f}" y="{row * 24 - 10}" width="12" height="12" rx="2" fill="{theme["palette"][i % len(theme["palette"])]}"/>'
                   f'<text x="{x + 18:.1f}" y="{row * 24}" class="ch-legend">{esc(name)}</text>')
        x += w
    return f'<g transform="translate(0,{y})">' + "".join(out) + "</g>", (row + 1) * 24 + 10


def _caption(chart, x, y):
    if chart.get("unit") and not unit_in_labels(chart):
        return f'<text x="{x}" y="{y}" text-anchor="start" class="ch-unit">{esc(chart["unit"])}</text>'
    return ""


def _xy(chart, theme, width, height, line, font, lang="ru"):
    cats = chart.get("categories", [])
    series = chart.get("series", [])
    stacked = bool(chart.get("stacked")) and not line
    show = value_labels(chart)
    hide_axis = show and not line
    if stacked:
        sums = [sum(max(0, s["values"][i]) for s in series if i < len(s.get("values", []))) for i in range(len(cats))]
        negs = [sum(min(0, s["values"][i]) for s in series if i < len(s.get("values", []))) for i in range(len(cats))]
        allv = sums + negs or [0]
    else:
        allv = [v for s in series for v in s.get("values", [])] or [0]
    min_v = min(0, min(allv))
    max_v = nice_max(max(max(allv), 0) * (1.12 if show else 1.05))
    cap = 26 if (chart.get("unit") and not unit_in_labels(chart)) else 0
    o = [f'<svg viewBox="0 0 {width} {height}" width="100%" height="100%" class="chart" xmlns="http://www.w3.org/2000/svg">']
    leg, leg_h = _legend(series, theme, 14 + cap, width, font)
    o.append(leg)
    o.append(_caption(chart, 0, 16))
    pl = 8 if hide_axis else 64
    pr, pt = 16, 24 + leg_h + cap
    n = len(cats) or 1
    band = (width - pl - pr) / n
    cat_lines = [wrap_label(c, band - 8, 15, 3, font) for c in cats]
    pb = 22 + 18 * max([len(l) for l in cat_lines] or [1])
    W, H = width - pl - pr, height - pt - pb
    rng = (max_v - min_v) or 1

    def y(v):
        return pt + H - (v - min_v) / rng * H

    if not hide_axis:
        for i in range(5):
            v = min_v + rng * i / 4
            o.append(f'<line x1="{pl}" x2="{width - pr}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="ch-grid"/>')
            o.append(f'<text x="{pl - 10}" y="{y(v) + 5:.1f}" text-anchor="end" class="ch-axis">{fmt_num(round(v, 6), lang)}</text>')
    for i, lines in enumerate(cat_lines):
        cx = pl + band * i + band / 2
        tsp = "".join(f'<tspan x="{cx:.1f}" dy="{0 if j == 0 else 18}">{esc(l)}</tspan>' for j, l in enumerate(lines))
        o.append(f'<text x="{cx:.1f}" y="{height - pb + 22}" text-anchor="middle" class="ch-axis">{tsp}</text>')
    pal = theme["palette"]
    if line:
        for si, s in enumerate(series):
            col = pal[si % len(pal)]
            pts = [(pl + band * i + band / 2, y(v)) for i, v in enumerate(s.get("values", []))]
            o.append(f'<polyline points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in pts)}" fill="none" stroke="{col}" stroke-width="3.5" stroke-linejoin="round" stroke-linecap="round"/>')
            for i, (px, py) in enumerate(pts):
                o.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="5" fill="{theme["colors"]["bg"]}" stroke="{col}" stroke-width="3"/>')
                if show:
                    o.append(f'<text x="{px:.1f}" y="{py - 14:.1f}" text-anchor="middle" class="ch-label">{esc(value_label(s["values"][i], chart, lang))}</text>')
    elif stacked:
        bw = min(96, band * 0.62)
        for i in range(len(cats)):
            pos = neg = 0.0
            x = pl + band * i + (band - bw) / 2
            for si, s in enumerate(series):
                vals = s.get("values", [])
                if i >= len(vals):
                    continue
                v = vals[i]
                a, b = (pos, pos + v) if v >= 0 else (neg + v, neg)
                if v >= 0:
                    pos += v
                else:
                    neg += v
                y0, y1 = y(b), y(a)
                o.append(f'<rect x="{x:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{max(y1 - y0, 1):.1f}" fill="{pal[si % len(pal)]}"/>')
                if show and y1 - y0 >= 20:
                    ink = label_ink(pal[si % len(pal)], theme)
                    o.append(f'<text x="{x + bw / 2:.1f}" y="{(y0 + y1) / 2 + 5:.1f}" text-anchor="middle" class="ch-label" style="fill:{ink}">{fmt_num(v, lang)}</text>')
    else:
        gap = band * (0.38 if n > 3 else 0.47)
        bw = min(96, (band - gap) / max(len(series), 1))
        gw = bw * len(series)
        for si, s in enumerate(series):
            col = pal[si % len(pal)]
            for i, v in enumerate(s.get("values", [])):
                x = pl + band * i + (band - gw) / 2 + bw * si
                y0 = y(max(0, v))
                h = abs(y(v) - y(0))
                o.append(f'<rect x="{x + 1:.1f}" y="{y0:.1f}" width="{bw - 2:.1f}" height="{max(h, 1):.1f}" rx="{min(3, theme["radius"] / 2)}" fill="{col}"/>')
                if show:
                    o.append(f'<text x="{x + bw / 2:.1f}" y="{y0 - 8:.1f}" text-anchor="middle" class="ch-label">{esc(value_label(v, chart, lang))}</text>')
    o.append(f'<line x1="{pl}" x2="{width - pr}" y1="{y(0):.1f}" y2="{y(0):.1f}" class="ch-base"/>')
    return "".join(o) + "</svg>"


def _barh(chart, theme, width, height, font, lang="ru"):
    """Горизонтальные столбцы: длинные подписи категорий слева, значения у концов столбцов."""
    cats = [str(c) for c in chart.get("categories", [])]
    series = chart.get("series", [])
    stacked = bool(chart.get("stacked"))
    show = value_labels(chart)
    pal = theme["palette"]
    n = len(cats) or 1
    cap = 26 if (chart.get("unit") and not unit_in_labels(chart)) else 0
    o = [f'<svg viewBox="0 0 {width} {height}" width="100%" height="100%" class="chart" xmlns="http://www.w3.org/2000/svg">']
    leg, leg_h = _legend(series, theme, 14 + cap, width, font)
    o.append(leg)
    o.append(_caption(chart, 0, 16))
    lab_w = min(width * 0.38, max(fm.text_width(c, 15, False, font) for c in cats or [""]) + 16)
    if stacked:
        tots = [sum(max(0, s["values"][i]) for s in series if i < len(s.get("values", []))) for i in range(len(cats))]
    else:
        tots = [v for s in series for v in s.get("values", [])]
    max_v = max(tots + [0]) or 1
    val_w = max([fm.text_width(value_label(v, chart, lang), 14.67, True, font) for v in tots] or [0]) + 12 if show and not stacked else 12
    pt = 8 + leg_h + cap
    pl, pr, pb = lab_w, val_w, 8
    W, H = width - pl - pr, height - pt - pb
    band = H / n
    o.append(f'<line x1="{pl}" x2="{pl}" y1="{pt}" y2="{pt + H}" class="ch-base"/>')
    for i, c in enumerate(cats):
        cy = pt + band * i + band / 2
        lines = wrap_label(c, lab_w - 16, 15, 2, font)
        y0 = cy + 5 - (len(lines) - 1) * 9
        tsp = "".join(f'<tspan x="{pl - 12:.1f}" dy="{0 if j == 0 else 18}">{esc(l)}</tspan>' for j, l in enumerate(lines))
        o.append(f'<text x="{pl - 12:.1f}" y="{y0:.1f}" text-anchor="end" class="ch-cat">{tsp}</text>')
        if stacked:
            bh = min(44, band * 0.62)
            x = pl
            for si, s in enumerate(series):
                vals = s.get("values", [])
                v = max(0, vals[i]) if i < len(vals) else 0
                w = v / max_v * W
                o.append(f'<rect x="{x:.1f}" y="{cy - bh / 2:.1f}" width="{max(w, 0):.1f}" height="{bh:.1f}" fill="{pal[si % len(pal)]}"/>')
                if show and w >= fm.text_width(fmt_num(v, lang), 14.67, True, font) + 10:
                    ink = label_ink(pal[si % len(pal)], theme)
                    o.append(f'<text x="{x + w / 2:.1f}" y="{cy + 5:.1f}" text-anchor="middle" class="ch-label" style="fill:{ink}">{fmt_num(v, lang)}</text>')
                x += w
        else:
            k = max(len(series), 1)
            bh = min(40, band * 0.64 / k)
            top = cy - bh * k / 2
            for si, s in enumerate(series):
                vals = s.get("values", [])
                v = vals[i] if i < len(vals) else 0
                w = max(0, v) / max_v * W
                yy = top + si * bh
                o.append(f'<rect x="{pl:.1f}" y="{yy + 1:.1f}" width="{max(w, 1):.1f}" height="{bh - 2:.1f}" rx="{min(3, theme["radius"] / 2)}" fill="{pal[si % len(pal)]}"/>')
                if show:
                    o.append(f'<text x="{pl + w + 8:.1f}" y="{yy + bh / 2 + 5:.1f}" text-anchor="start" class="ch-label">{esc(value_label(v, chart, lang))}</text>')
    return "".join(o) + "</svg>"


def _pie(chart, theme, width, height, hole, font, lang="ru"):
    """Круг/кольцо слева, легенда справа; проценты — на секторах (как в PPTX), цвет подписи по яркости сектора."""
    vals = [max(0, v) for v in (chart.get("series") or [{}])[0].get("values", [])]
    total = sum(vals) or 1
    shares = [v / total for v in vals]
    outside = not hole and any(0 < sh < PIE_INSIDE for sh in shares)
    cx = cy = height / 2
    r = height / 2 - (34 if outside else 12)
    a0 = -math.pi / 2
    pal = theme["palette"]
    o = [f'<svg viewBox="0 0 {width} {height}" width="100%" height="100%" class="chart" xmlns="http://www.w3.org/2000/svg">']
    labels = []
    for i, v in enumerate(vals):
        a1 = a0 + v / total * math.pi * 2
        col = pal[i % len(pal)]
        if len(vals) == 1:
            o.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{col}"/>')
        else:
            p = lambda a: f"{cx + r * math.cos(a):.2f},{cy + r * math.sin(a):.2f}"
            o.append(f'<path d="M{cx},{cy} L{p(a0)} A{r},{r} 0 {1 if a1 - a0 > math.pi else 0} 1 {p(a1)} Z" fill="{col}" stroke="{theme["colors"]["bg"]}" stroke-width="3"/>')
        if v > 0:
            mid = (a0 + a1) / 2
            if hole:
                rr, ink = r * 0.79, label_ink(col, theme)  # середина кольца (дырка 58%)
            elif shares[i] >= PIE_INSIDE:
                rr, ink = r * 0.64, label_ink(col, theme)
            else:
                rr, ink = r + 18, theme["colors"]["heading"]  # узкий сектор — подпись снаружи, на фоне слайда
            labels.append(f'<text x="{cx + rr * math.cos(mid):.1f}" y="{cy + rr * math.sin(mid) + 5:.1f}" text-anchor="middle" '
                          f'class="ch-label ch-pct" style="fill:{ink}">{round(shares[i] * 100)}%</text>')
        a0 = a1
    if hole:
        o.append(f'<circle cx="{cx}" cy="{cy}" r="{r * 0.58:.1f}" fill="{theme["colors"]["bg"]}"/>')
        if chart.get("unit") != "%":
            u = unit_suffix(chart.get("unit"))
            o.append(f'<text x="{cx}" y="{cy + 10}" text-anchor="middle" class="ch-total">{fmt_num(total, lang)}{esc(u)}</text>')
    o += labels
    lx = height + 24
    fs = 19 if len(vals) <= 4 else 16
    avail = max(120, width - lx - 28 - 4)
    step = min(64, (height - 20) / max(len(vals), 1))
    top = cy - step * len(vals) / 2 + step / 2
    for i, c in enumerate(chart.get("categories", [])[: len(vals)]):
        yy = top + i * step
        lines = wrap_label(c, avail, fs, 2, font)
        y0 = yy + 5 - (len(lines) - 1) * (fs * 0.6)
        o.append(f'<rect x="{lx}" y="{yy - 9:.1f}" width="16" height="16" rx="3" fill="{pal[i % len(pal)]}"/>')
        tsp = f'<tspan x="{lx + 28}">{esc(lines[0])}</tspan>' + "".join(
            f'<tspan x="{lx + 28}" dy="{fs * 1.2:.0f}">{esc(l)}</tspan>' for l in lines[1:])
        o.append(f'<text x="{lx + 28}" y="{y0:.1f}" style="font-size:{fs}px" class="ch-legend-lg">{tsp}</text>')
    return "".join(o) + "</svg>"
