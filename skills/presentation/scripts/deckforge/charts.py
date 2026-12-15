"""Диаграммы как inline-SVG для HTML/PDF. (В PPTX диаграммы нативные — см. pptx.py.)"""
from __future__ import annotations

import math
from html import escape


def esc(s) -> str:
    return escape(str(s if s is not None else ""), quote=True)


def fmt_num(v) -> str:
    v = float(v)
    a = abs(v)
    d = 0 if (a >= 100 or v == int(v)) else (1 if a >= 10 else 2)
    s = f"{v:,.{d}f}".replace(",", " ").replace(".", ",")
    if d:
        s = s.rstrip("0").rstrip(",")
    return s.replace(" ", " ")


def nice_max(v: float) -> float:
    if v <= 0:
        return 1
    p = 10 ** math.floor(math.log10(v))
    for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if m * p >= v:
            return m * p
    return 10 * p


def chart_svg(chart: dict, theme: dict, width: int = 760, height: int = 440) -> str:
    t = chart.get("type", "bar")
    if t in ("pie", "doughnut"):
        return _pie(chart, theme, width, height, t == "doughnut")
    return _xy(chart, theme, width, height, t == "line")


def _legend(series, theme, y, width):
    if len(series) < 2:
        return ""
    x, out = 0, []
    for i, s in enumerate(series):
        name = str(s.get("name", ""))
        if x < width:
            out.append(f'<rect x="{x}" y="-10" width="12" height="12" rx="2" fill="{theme["palette"][i % len(theme["palette"])]}"/>'
                       f'<text x="{x + 18}" y="0" class="ch-legend">{esc(name)}</text>')
        x += 30 + len(name) * 8.5
    return f'<g transform="translate(0,{y})">' + "".join(out) + "</g>"


def _xy(chart, theme, width, height, line):
    cats = chart.get("categories", [])
    series = chart.get("series", [])
    unit = f" {chart['unit']}" if chart.get("unit") else ""
    allv = [v for s in series for v in s.get("values", [])] or [0]
    min_v = min(0, min(allv))
    max_v = nice_max(max(max(allv), 0) * 1.08)
    legend_h = 34 if len(series) > 1 else 0
    pl, pr, pt, pb = 64, 16, 24 + legend_h, 44
    W, H = width - pl - pr, height - pt - pb
    rng = (max_v - min_v) or 1

    def y(v):
        return pt + H - (v - min_v) / rng * H

    n = len(cats) or 1
    band = W / n
    o = [f'<svg viewBox="0 0 {width} {height}" width="100%" height="100%" class="chart" xmlns="http://www.w3.org/2000/svg">']
    o.append(_legend(series, theme, 14, width))
    for i in range(5):
        v = min_v + rng * i / 4
        o.append(f'<line x1="{pl}" x2="{width - pr}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="ch-grid"/>')
        o.append(f'<text x="{pl - 10}" y="{y(v) + 5:.1f}" text-anchor="end" class="ch-axis">{fmt_num(v)}</text>')
    for i, c in enumerate(cats):
        o.append(f'<text x="{pl + band * i + band / 2:.1f}" y="{height - pb + 26}" text-anchor="middle" class="ch-axis">{esc(c)}</text>')
    pal = theme["palette"]
    if line:
        for si, s in enumerate(series):
            col = pal[si % len(pal)]
            pts = [(pl + band * i + band / 2, y(v)) for i, v in enumerate(s.get("values", []))]
            o.append(f'<polyline points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in pts)}" fill="none" stroke="{col}" stroke-width="3.5" stroke-linejoin="round" stroke-linecap="round"/>')
            for i, (px, py) in enumerate(pts):
                o.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="5" fill="{theme["colors"]["bg"]}" stroke="{col}" stroke-width="3"/>')
                if len(series) == 1 or i == len(pts) - 1:
                    o.append(f'<text x="{px:.1f}" y="{py - 14:.1f}" text-anchor="middle" class="ch-label">{fmt_num(s["values"][i])}{esc(unit if len(series) == 1 else "")}</text>')
    else:
        gap = band * 0.22
        bw = min(72, (band - gap) / max(len(series), 1))
        gw = bw * len(series)
        for si, s in enumerate(series):
            col = pal[si % len(pal)]
            for i, v in enumerate(s.get("values", [])):
                x = pl + band * i + (band - gw) / 2 + bw * si
                y0 = y(max(0, v))
                h = abs(y(v) - y(0))
                o.append(f'<rect x="{x + 1:.1f}" y="{y0:.1f}" width="{bw - 2:.1f}" height="{max(h, 1):.1f}" rx="{min(3, theme["radius"] / 2)}" fill="{col}"/>')
                if len(series) <= 2 and n <= 12:
                    o.append(f'<text x="{x + bw / 2:.1f}" y="{y0 - 8:.1f}" text-anchor="middle" class="ch-label">{fmt_num(v)}{esc(unit) if len(series) == 1 else ""}</text>')
    o.append(f'<line x1="{pl}" x2="{width - pr}" y1="{y(0):.1f}" y2="{y(0):.1f}" class="ch-base"/>')
    if chart.get("unit") and (len(series) > 1 or line):
        o.append(f'<text x="{width - pr}" y="{pt - 10}" text-anchor="end" class="ch-axis">{esc(chart["unit"])}</text>')
    return "".join(o) + "</svg>"


def _pie(chart, theme, width, height, hole):
    vals = [max(0, v) for v in (chart.get("series") or [{}])[0].get("values", [])]
    total = sum(vals) or 1
    cx = cy = height / 2
    r = height / 2 - 12
    a0 = -math.pi / 2
    pal = theme["palette"]
    o = [f'<svg viewBox="0 0 {width} {height}" width="100%" height="100%" class="chart" xmlns="http://www.w3.org/2000/svg">']
    for i, v in enumerate(vals):
        a1 = a0 + v / total * math.pi * 2
        col = pal[i % len(pal)]
        if len(vals) == 1:
            o.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{col}"/>')
        else:
            p = lambda a: f"{cx + r * math.cos(a):.2f},{cy + r * math.sin(a):.2f}"
            o.append(f'<path d="M{cx},{cy} L{p(a0)} A{r},{r} 0 {1 if a1 - a0 > math.pi else 0} 1 {p(a1)} Z" fill="{col}" stroke="{theme["colors"]["bg"]}" stroke-width="3"/>')
        a0 = a1
    if hole:
        o.append(f'<circle cx="{cx}" cy="{cy}" r="{r * 0.58:.1f}" fill="{theme["colors"]["bg"]}"/>')
        if chart.get("unit") != "%":
            u = f" {chart['unit']}" if chart.get("unit") else ""
            o.append(f'<text x="{cx}" y="{cy + 10}" text-anchor="middle" class="ch-total">{fmt_num(total)}{esc(u)}</text>')
    lx = height + 24
    step = min(48, (height - 20) / max(len(vals), 1))
    top = cy - step * len(vals) / 2 + step / 2
    for i, c in enumerate(chart.get("categories", [])[: len(vals)]):
        yy = top + i * step
        pct = round(vals[i] / total * 100)
        o.append(f'<rect x="{lx}" y="{yy - 9:.1f}" width="16" height="16" rx="3" fill="{pal[i % len(pal)]}"/>')
        o.append(f'<text x="{lx + 28}" y="{yy + 5:.1f}" class="ch-legend-lg"><tspan class="ch-pct">{pct}%</tspan>  {esc(c)}</text>')
    return "".join(o) + "</svg>"
