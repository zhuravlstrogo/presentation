"""deck.json + тема → автономный HTML (стили, SVG-диаграммы и картинки внутри одного файла).

mode="deck"  — просмотр лентой + режим показа (P) + печать в PDF (@page 1280×720)
mode="sheet" — сетка миниатюр для скриншота (визуальная самопроверка LLM)
"""
from __future__ import annotations

import base64
import mimetypes
import re
from html import escape
from pathlib import Path

from .charts import chart_svg, fmt_num
from .design import accent_inverse, brand_placeholder, shipped_logo
from .layouts import strip_source_prefix, typo_slide, words

W, H = 1280, 720
INVERSE = {"title", "section", "closing"}


def esc(s) -> str:
    return escape(str(s if s is not None else ""), quote=True)


def md(s) -> str:
    """Мини-разметка: **жирный** → акцент."""
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc(s))


def asset_uri(ref, base: Path):
    if not ref:
        return None
    if re.match(r"^(https?:|data:)", str(ref)):
        return str(ref)
    p = (base / ref) if not Path(ref).is_absolute() else Path(ref)
    if not p.is_file():
        return None
    mime = mimetypes.guess_type(str(p))[0] or ("image/svg+xml" if p.suffix.lower() == ".svg" else "application/octet-stream")
    return f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}"


def bullets_html(items) -> str:
    out = []
    for b in items or []:
        if isinstance(b, dict):
            sub = "".join(f"<li>{md(x)}</li>" for x in b.get("sub") or [])
            out.append(f"<li>{md(b.get('text'))}{f'<ul>{sub}</ul>' if sub else ''}</li>")
        else:
            out.append(f"<li>{md(b)}</li>")
    return f'<ul class="bl">{"".join(out)}</ul>'


def fs(ctx, key, prop="font-size") -> str:
    """Кегль, выбранный раскладкой PPTX (layout_plan), — чтобы HTML совпадал с PPTX."""
    v = (ctx.get("plan") or {}).get(key)
    return f' style="{prop}:{v:g}px"' if isinstance(v, (int, float)) else ""


def head(s, ctx=None) -> str:
    k = f'<div class="kicker">{esc(s["kicker"])}</div>' if s.get("kicker") else ""
    t = f'<h2 class="title"{fs(ctx or {}, "title")}>{md(s["title"])}</h2>' if s.get("title") else ""
    return k + t


TREND = {"up": "▲", "down": "▼", "flat": "■"}


def _hero(s, ctx, meta=False):
    o = ['<div class="hero"><div class="accent-bar"></div>', f'<h1 class="hero-title fit"{fs(ctx, "hero_title")}>{md(s["title"])}</h1>']
    if s.get("subtitle"):
        o.append(f'<p class="hero-sub"{fs(ctx, "hero_sub")}>{md(s["subtitle"])}</p>')
    if meta:
        m = " · ".join(esc(x) for x in (s.get("author") or ctx["deck"]["meta"].get("author"), s.get("date") or ctx["deck"]["meta"].get("date")) if x)
        o.append(f'<p class="hero-meta">{m}</p>')
    if s.get("layout") == "closing":
        if s.get("bullets"):
            o.append(f'<ol class="next"{fs(ctx, "hero_bullets")}>' + "".join(f"<li>{md(b)}</li>" for b in s["bullets"]) + "</ol>")
        if s.get("contacts"):
            o.append('<ul class="contacts">' + "".join(f"<li>{esc(c)}</li>" for c in s["contacts"]) + "</ul>")
    return "".join(o) + "</div>"


def r_title(s, ctx):
    return _hero(s, ctx, meta=True)


def r_closing(s, ctx):
    return _hero(s, ctx)


def r_agenda(s, ctx):
    items = "".join(f'<li><span class="num">{i + 1:02d}</span><span>{md(x)}</span></li>' for i, x in enumerate(s["items"]))
    return head({**s, "title": s.get("title") or ctx["words"]["agenda"]}, ctx) + f'<ol class="agenda fit"{fs(ctx, "agenda")}>{items}</ol>'


def r_section(s, ctx):
    num = f'<div class="sec-num">{esc(s["number"])}</div>' if s.get("number") else '<div class="accent-bar"></div>'
    sub = f'<p class="hero-sub">{md(s["subtitle"])}</p>' if s.get("subtitle") else ""
    return f'<div class="sec">{num}<h1 class="sec-title fit"{fs(ctx, "hero_title")}>{md(s["title"])}</h1>{sub}</div>'


def r_bullets(s, ctx):
    return head(s, ctx) + f'<div class="body fit"{fs(ctx, "body")}>{bullets_html(s["bullets"])}</div>'


def r_two(s, ctx):
    cols = []
    for i, c in enumerate((s.get("left") or {}, s.get("right") or {})):
        inner = (f'<h3>{md(c["heading"])}</h3>' if c.get("heading") else "") + (f'<p>{md(c["text"])}</p>' if c.get("text") else "")
        inner += bullets_html(c["bullets"]) if c.get("bullets") else ""
        cols.append(f'<div class="col{" col-r" if i else ""}">{inner}</div>')
    return head(s, ctx) + f'<div class="cols fit"{fs(ctx, "body")}>{"".join(cols)}</div>'


def r_metrics(s, ctx):
    ms = s["metrics"][:4]
    cards = []
    for m in ms:
        arrow = TREND.get(m.get("trend"), "") if m.get("trend") in ("up", "down") else ""
        d = (f'<div class="m-delta t-{m.get("trend") or "flat"}"{fs(ctx, "delta")}>{arrow} {esc(m["delta"])}</div>'
             if m.get("delta") else "")
        cards.append(f'<div class="metric"><div class="m-value fit"{fs(ctx, "value")}>{esc(m["value"])}</div>'
                     f'<div class="m-label"{fs(ctx, "label")}>{md(m["label"])}</div>{d}</div>')
    return head(s, ctx) + f'<div class="metrics n{len(ms)}">{"".join(cards)}</div>'


def r_cards(s, ctx):
    cards = s["cards"][:4]
    has_val = any(c.get("value") for c in cards)
    out = []
    for c in cards:
        v = f'<div class="cd-value"{fs(ctx, "card_value")}>{esc(c.get("value") or "")}</div>' if has_val else ""
        body = (f'<p>{md(c["text"])}</p>' if c.get("text") else "") + (bullets_html(c["bullets"]) if c.get("bullets") else "")
        out.append(f'<div class="card">{v}<h3{fs(ctx, "card_head")}>{md(c.get("heading", ""))}</h3>'
                   f'<div class="cd-body"{fs(ctx, "card_body")}>{body}</div></div>')
    return head(s, ctx) + f'<div class="cards n{len(cards)} fit">{"".join(out)}</div>'


def r_chart(s, ctx):
    tk = s.get("takeaway")
    svg = chart_svg(s["chart"], ctx["theme"], 780 if tk else 1136, 430, ctx.get("lang") or "ru")
    aside = (f'<aside class="takeaway fit"{fs(ctx, "takeaway")}><div class="tk-label">{esc(ctx["words"]["takeaway"])}</div>'
             f'<p>{md(tk)}</p></aside>' if tk else "")
    return head(s, ctx) + f'<div class="chart-wrap{"" if tk else " full"}"><div class="chart-box">{svg}</div>{aside}</div>'


def r_table(s, ctx):
    hl = s.get("highlightColumn")
    th = "".join(f'<th class="{"hl" if i == hl else ""}">{esc(c)}</th>' for i, c in enumerate(s["columns"]))
    rows = []
    for r in s["rows"]:
        tds = []
        for i, c in enumerate(r):
            num = isinstance(c, (int, float)) and not isinstance(c, bool)
            cls = " ".join(x for x in ("hl" if i == hl else "", "numc" if num else "") if x)
            tds.append(f'<td class="{cls}">{fmt_num(c, ctx.get("lang") or "ru") if num else md(c)}</td>')
        rows.append(f"<tr>{''.join(tds)}</tr>")
    colw = (ctx.get("plan") or {}).get("colw")
    cg = ("<colgroup>" + "".join(f'<col style="width:{w * 100:.2f}%">' for w in colw) + "</colgroup>"
          if colw and len(colw) == len(s["columns"]) else "")
    return head(s, ctx) + (f'<div class="tbl-wrap fit"{fs(ctx, "table")}><table class="tbl">{cg}<thead><tr>{th}</tr></thead>'
                           f'<tbody>{"".join(rows)}</tbody></table></div>')


def r_timeline(s, ctx):
    steps = []
    for i, st in enumerate(s["steps"][:6]):
        txt = f'<div class="tl-text"{fs(ctx, "step_text")}>{md(st["text"])}</div>' if st.get("text") else ""
        steps.append(f'<div class="tl-step"><div class="tl-label">{esc(st["label"])}</div><div class="tl-dot{" first" if i == 0 else ""}"></div>'
                     f'<div class="tl-title"{fs(ctx, "step_title")}>{md(st["title"])}</div>{txt}</div>')
    return head(s, ctx) + f'<div class="tl n{min(len(steps), 6)}">{"".join(steps)}</div>'


def r_quote(s, ctx):
    cap = ""
    if s.get("author"):
        role = "<span>%s</span>" % esc(s["role"]) if s.get("role") else ""
        cap = "<figcaption><strong>%s</strong>%s</figcaption>" % (esc(s["author"]), role)
    return f'<figure class="quote"><div class="q-mark">“</div><blockquote class="fit"{fs(ctx, "quote")}>{md(s["quote"])}</blockquote>{cap}</figure>'


def r_image(s, ctx):
    uri = asset_uri(s["image"], ctx["base"])
    img = f'<img src="{esc(uri)}" alt="{esc(s.get("caption") or s.get("title") or "")}">' if uri else f'<div class="img-missing">Изображение не найдено: {esc(s["image"])}</div>'
    cap = f'<figcaption>{md(s["caption"])}</figcaption>' if s.get("caption") else ""
    bleed = "" if (s.get("title") or s.get("kicker")) else " bleed"
    return head(s, ctx) + f'<figure class="img{bleed}">{img}{cap}</figure>'


RENDER = {"title": r_title, "agenda": r_agenda, "section": r_section, "bullets": r_bullets, "two-column": r_two,
          "metrics": r_metrics, "cards": r_cards, "chart": r_chart, "table": r_table, "timeline": r_timeline, "quote": r_quote,
          "image": r_image, "closing": r_closing}


def slide_html(s, n, ctx, with_notes=True) -> str:
    t = ctx["theme"]
    notes_raw = s.get("notes")
    s = typo_slide(s)
    plans = ctx.get("plans") or []
    ctx = {**ctx, "plan": plans[n - 1] if 0 < n <= len(plans) else {}}
    inverse = s["layout"] in INVERSE
    if ctx["logo"]:
        logo = ctx["logo_inverse"] if (inverse and ctx["logo_inverse"]) else ctx["logo"]
        brand = f'<img class="logo" src="{esc(logo)}" alt="{esc("" if ctx["no_brand"] else t.get("company") or "")}">'
    else:
        brand = "" if ctx["no_brand"] else f'<span class="company">{esc(t["company"])}</span>'
    foot_txt = "<span>%s</span>" % esc(t["footer"]) if t.get("footer") else ""
    footer = (f'<footer class="ft"><div class="ft-l">{brand}{foot_txt}</div>'
              f'<div class="ft-c">{esc(t.get("confidentiality") or "")}</div><div class="ft-r">{n}</div></footer>')
    src = f'<div class="src">{esc(ctx["words"]["source"])}: {md(strip_source_prefix(s["source"]))}</div>' if s.get("source") else ""
    notes = ""
    if with_notes and notes_raw:
        notes = f'<aside class="notes"><b>Заметки · {n}</b>{md(notes_raw).replace(chr(10), "<br>")}</aside>'
    return (f'<div class="frame" id="s{n}" data-n="{n}"><section class="slide l-{s["layout"]}{" inverse" if inverse else ""}">'
            f'{RENDER[s["layout"]](s, ctx)}{src}{footer}</section>{notes}</div>')


def css(t: dict) -> str:
    c = t["colors"]
    f = t["fonts"]
    logo_filter = "none" if t["dark"] else "brightness(0) invert(1)"
    return f""":root{{--bg:{c['bg']};--text:{c['text']};--heading:{c['heading']};--primary:{c['primary']};--muted:{c['muted']};--surface:{c['surface']};--hairline:{c['hairline']};--inverse:{c['inverse']};--on-inverse:{c['onInverse']};--radius:{t['radius']}px;--accent-inv:{accent_inverse(t)};--fh:{f['headingCss']};--fb:{f['bodyCss']};--wh:{f['headingWeight']};--wb:{f['bodyWeight']}}}
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{background:#1d1f23;color:#e8e8e8;font-family:var(--fb)}}
.toolbar{{position:sticky;top:0;z-index:10;display:flex;gap:12px;align-items:center;padding:10px 20px;background:#14161a;border-bottom:1px solid #2a2d33;font:13px/1.4 "Segoe UI",system-ui,sans-serif}}
.toolbar b{{font-weight:600;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.toolbar button{{background:#2a2d33;color:#e8e8e8;border:0;border-radius:6px;padding:6px 12px;font:inherit;cursor:pointer}}
.toolbar button:hover{{background:#3a3e46}}
.deck{{display:flex;flex-direction:column;align-items:center;gap:28px;padding:28px 16px 80px}}
.frame{{width:min(100%,1280px);position:relative}}
.frame::before{{content:"";display:block;padding-top:56.25%}}
.slide{{position:absolute;top:0;left:0;width:{W}px;height:{H}px;transform-origin:0 0;transform:scale(var(--s,1));background:var(--bg);color:var(--text);overflow:hidden;padding:56px 72px 84px;display:flex;flex-direction:column;font-family:var(--fb);font-weight:var(--wb);box-shadow:0 8px 30px rgba(0,0,0,.35)}}
.notes{{display:none;margin-top:10px;background:#262930;border-radius:8px;padding:12px 16px;font:14px/1.5 "Segoe UI",system-ui,sans-serif;color:#cfd3da}}
.notes b{{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:#8a909a;margin-bottom:4px}}
body.show-notes .notes{{display:block}}
.slide strong{{color:var(--heading);font-weight:700}}
.kicker{{font-size:15px;font-weight:700;letter-spacing:.1em;text-transform:uppercase;color:var(--primary);margin-bottom:16px;line-height:1.2}}
.title{{font-family:var(--fh);font-weight:var(--wh);font-size:40px;line-height:1.1;color:var(--heading);margin-bottom:32px;max-width:1080px}}
.fit{{min-height:0}}
.body{{flex:1;font-size:26px;line-height:1.32;overflow:hidden}}
.bl{{list-style:none;display:flex;flex-direction:column;gap:.55em}}
.bl>li{{position:relative;padding-left:1.3em}}
.bl>li::before{{content:"";position:absolute;left:0;top:.5em;width:.5em;height:.5em;background:var(--primary);border-radius:calc(var(--radius)/4)}}
.bl ul{{list-style:none;margin-top:.35em;font-size:max(14px,.82em);color:var(--muted);display:flex;flex-direction:column;gap:.25em}}
.bl ul li{{padding-left:1.1em;position:relative}}
.bl ul li::before{{content:"–";position:absolute;left:0}}
.src{{position:absolute;left:72px;right:72px;bottom:52px;font-size:13px;color:var(--muted)}}
.ft{{position:absolute;left:72px;right:72px;bottom:22px;display:flex;align-items:center;font-size:13px;color:var(--muted);gap:16px}}
.ft-l{{flex:1;display:flex;align-items:center;gap:14px}}.ft-c{{flex:1;text-align:center;text-transform:uppercase;letter-spacing:.08em;font-size:11px}}.ft-r{{flex:1;text-align:right;font-variant-numeric:tabular-nums}}
.logo{{height:22px;width:auto}}.company{{font-weight:700;color:var(--heading);letter-spacing:.02em}}
.inverse{{background:var(--inverse);color:var(--on-inverse);--primary:var(--accent-inv)}}
.inverse .ft,.inverse .src{{color:var(--on-inverse);opacity:.7}}.inverse .company,.inverse strong{{color:var(--on-inverse)}}
.inverse .logo.auto{{filter:{logo_filter}}}
.hero,.sec{{flex:1;display:flex;flex-direction:column;justify-content:center;max-width:1040px;overflow:hidden}}
.accent-bar{{width:72px;height:6px;background:var(--primary);margin-bottom:36px;border-radius:calc(var(--radius)/3)}}
.hero-title,.sec-title{{font-family:var(--fh);font-weight:var(--wh);font-size:64px;line-height:1.06;overflow:hidden;padding-bottom:.08em}}
.hero-sub{{font-size:26px;line-height:1.27;margin-top:22px;opacity:.85;max-width:1000px}}
.hero-meta{{margin-top:48px;font-size:17px;opacity:.7}}
.sec-num{{font-family:var(--fh);font-size:120px;font-weight:var(--wh);color:var(--primary);line-height:1;margin-bottom:20px}}
.next{{margin-top:30px;padding-left:1.55em;font-size:22px;line-height:1.27;display:flex;flex-direction:column;gap:.36em;max-width:1040px}}
.next li::marker{{color:var(--primary);font-weight:700}}
.contacts{{list-style:none;margin-top:32px;font-size:19px;opacity:.85;display:flex;flex-direction:column;gap:6px}}
.agenda{{list-style:none;flex:1;display:flex;flex-direction:column;gap:6px;font-size:26px;overflow:hidden}}
.agenda li{{display:flex;gap:28px;align-items:baseline;padding:12px 0;line-height:1.2;border-bottom:1px solid var(--hairline)}}
.agenda .num{{font-family:var(--fh);color:var(--primary);font-weight:700;font-size:max(14px,calc(1em - 4px));font-variant-numeric:tabular-nums}}
.cols{{flex:0 1 auto;max-height:100%;display:grid;grid-template-columns:1fr 1fr;gap:40px;font-size:22px;line-height:1.32;overflow:hidden}}
.col{{background:var(--surface);border-radius:var(--radius);padding:24px 32px 32px;border-top:4px solid var(--hairline)}}
.col-r{{border-top-color:var(--primary)}}
.col h3{{font-family:var(--fh);font-size:26px;line-height:1.15;color:var(--heading);margin-bottom:14px;font-weight:700}}
.col p{{margin-bottom:12px}}
.cards{{flex:0 1 auto;max-height:100%;display:grid;gap:24px;overflow:hidden;align-items:stretch}}
.cards.n2{{grid-template-columns:repeat(2,minmax(0,1fr))}}.cards.n3{{grid-template-columns:repeat(3,minmax(0,1fr))}}.cards.n4{{grid-template-columns:repeat(4,minmax(0,1fr))}}
.card{{background:var(--surface);border-radius:var(--radius);border-top:4px solid var(--primary);padding:24px 28px 28px;min-height:180px}}
.cd-value{{font-family:var(--fh);font-weight:var(--wh);font-size:44px;line-height:1.09;color:var(--primary);margin-bottom:12px;white-space:nowrap}}
.card h3{{font-family:var(--fh);font-size:24px;line-height:1.2;font-weight:700;color:var(--heading)}}
.cd-body{{font-size:20px;line-height:1.38;margin-top:10px}}.cd-body .bl{{gap:.55em}}
.metrics{{flex:1;display:grid;gap:28px;align-content:start;padding-top:48px}}
.metrics.n1{{grid-template-columns:minmax(0,1fr)}}.metrics.n2{{grid-template-columns:repeat(2,minmax(0,1fr))}}.metrics.n3{{grid-template-columns:repeat(3,minmax(0,1fr))}}.metrics.n4{{grid-template-columns:repeat(4,minmax(0,1fr))}}
.metric{{border-top:4px solid var(--primary);padding-top:26px;min-width:0}}
.m-value{{font-family:var(--fh);font-size:68px;font-weight:var(--wh);color:var(--heading);line-height:1.09;white-space:nowrap;overflow:hidden}}
.metrics.n3 .m-value{{font-size:60px}}.metrics.n4 .m-value{{font-size:50px}}
.m-label{{font-size:20px;line-height:1.27;margin-top:14px;color:var(--text)}}
.m-delta{{font-size:16px;line-height:1.27;margin-top:10px;font-weight:700;color:var(--muted)}}
.m-delta.t-up{{color:var(--primary)}}
.chart-wrap{{flex:1;display:grid;grid-template-columns:780px 1fr;gap:40px;min-height:0}}
.chart-wrap.full{{grid-template-columns:1fr}}
.chart-box{{min-height:0;height:430px}}
.chart .ch-grid{{stroke:var(--hairline);stroke-width:1}}.chart .ch-base{{stroke:var(--muted);stroke-width:1.5}}
.chart text{{font-family:var(--fb);fill:var(--muted)}}
.chart .ch-axis{{font-size:15px}}.chart .ch-label{{font-size:15px;font-weight:700;fill:var(--heading)}}
.chart .ch-legend{{font-size:15px;fill:var(--text)}}.chart .ch-legend-lg{{font-size:19px;fill:var(--text)}}
.chart .ch-unit{{font-size:14px}}.chart .ch-cat{{font-size:15px;fill:var(--text)}}
.chart .ch-pct{{font-weight:700;fill:var(--heading)}}.chart .ch-total{{font-size:34px;font-weight:700;fill:var(--heading);font-family:var(--fh)}}
.takeaway{{align-self:center;background:var(--surface);border-left:5px solid var(--primary);border-radius:var(--radius);padding:26px 28px;font-size:21px;line-height:1.32;overflow:hidden;max-height:430px}}
.tk-label{{font-size:14px;font-weight:700;text-transform:uppercase;letter-spacing:.1em;color:var(--primary);margin-bottom:10px}}
.tbl-wrap{{flex:1;overflow:hidden;font-size:19px}}
.tbl{{width:100%;border-collapse:collapse}}
.tbl th{{text-align:left;font-size:max(14px,.8em);text-transform:uppercase;letter-spacing:.06em;color:var(--muted);padding:12px 16px;border-bottom:2px solid var(--heading);font-weight:700}}
.tbl td{{padding:14px 16px;border-bottom:1px solid var(--hairline)}}
.tbl .numc{{text-align:right;font-variant-numeric:tabular-nums}}
.tbl th.hl{{color:var(--primary)}}.tbl td.hl{{background:var(--surface);font-weight:700;color:var(--heading)}}
.tl{{flex:1;display:grid;gap:24px;align-content:center}}
.tl.n2{{grid-template-columns:repeat(2,1fr)}}.tl.n3{{grid-template-columns:repeat(3,1fr)}}.tl.n4{{grid-template-columns:repeat(4,1fr)}}.tl.n5{{grid-template-columns:repeat(5,1fr)}}.tl.n6{{grid-template-columns:repeat(6,1fr)}}
.tl-step{{position:relative}}
.tl-step::before{{content:"";position:absolute;left:0;right:-24px;top:59px;height:2px;background:var(--hairline)}}
.tl-step:last-child::before{{right:0}}
.tl-label{{font-size:16px;font-weight:700;color:var(--primary);letter-spacing:.04em;text-transform:uppercase;height:28px}}
.tl-dot{{width:20px;height:20px;border-radius:50%;background:var(--bg);border:4px solid var(--primary);margin:22px 0 26px;position:relative;z-index:1}}
.tl-dot.first{{background:var(--primary)}}
.tl-title{{font-family:var(--fh);font-size:20px;font-weight:700;color:var(--heading);line-height:1.15}}
.tl-text{{font-size:18px;line-height:1.27;margin-top:10px;color:var(--text)}}
.quote{{flex:1;display:flex;flex-direction:column;justify-content:center;max-width:1040px}}
.q-mark{{font-family:var(--fh);font-size:160px;line-height:.7;color:var(--primary);height:80px}}
.quote blockquote{{font-family:var(--fh);font-size:42px;line-height:1.27;color:var(--heading);font-weight:400;overflow:hidden}}
.quote figcaption{{margin-top:36px;font-size:19px;display:flex;flex-direction:column;gap:4px}}
.quote figcaption span{{color:var(--muted)}}
.img{{flex:1;display:flex;flex-direction:column;gap:14px;min-height:0}}
.img img{{flex:1;min-height:0;width:100%;object-fit:contain;border-radius:var(--radius)}}
.img.bleed{{position:absolute;inset:0}}.img.bleed img{{object-fit:cover;border-radius:0}}
.img figcaption{{font-size:15px;color:var(--muted)}}
.img-missing{{flex:1;display:grid;place-items:center;background:var(--surface);color:var(--muted);border:2px dashed var(--hairline);border-radius:var(--radius)}}
body.present{{background:#000;overflow:hidden}}
body.present .toolbar,body.present .notes{{display:none}}
body.present .deck{{padding:0;gap:0;height:100vh;justify-content:center}}
body.present .frame{{display:none;width:min(100vw,177.78vh)}}
body.present .frame.on{{display:block}}
body.present .slide{{box-shadow:none}}
body.sheet{{background:#8a8f98}}
body.sheet .deck{{display:grid;grid-template-columns:repeat(var(--cols),var(--fw));gap:12px;padding:12px;align-items:start;justify-content:start}}
body.sheet .frame{{width:var(--fw)}}
body.sheet .slide{{box-shadow:none}}
body.sheet .frame::after{{content:attr(data-n);position:absolute;left:0;top:0;background:#e11d48;color:#fff;font:700 18px/1 Arial,sans-serif;padding:5px 9px;border-radius:0 0 6px 0;z-index:5}}
@media print{{
  @page{{size:{W}px {H}px;margin:0}}
  html,body{{background:none}}
  .toolbar,.notes{{display:none!important}}
  .deck{{display:block;padding:0}}
  .frame{{width:{W}px;height:{H}px;page-break-after:always;break-after:page}}
  .frame::before{{display:none}}
  .slide{{position:relative;transform:none;box-shadow:none}}
}}"""


SCRIPT = """(function(){
  var frames=[].slice.call(document.querySelectorAll('.frame'));
  // Автоподгонка: уменьшаем шрифт блока, пока он не помещается в слайд.
  function fit(){[].forEach.call(document.querySelectorAll('.fit'),function(el){var fs=parseFloat(getComputedStyle(el).fontSize),i=0;
    function over(){return el.scrollHeight>el.clientHeight+6||el.scrollWidth>el.clientWidth+2||el.closest('.slide').scrollHeight>H+2;}
    while(over()&&i++<30&&fs>14){fs-=1;el.style.fontSize=fs+'px';}});}
  function scale(){frames.forEach(function(f){var w=f.clientWidth;if(w)f.querySelector('.slide').style.setProperty('--s',w/W);});}
  var cur=0;
  function show(i){cur=Math.max(0,Math.min(frames.length-1,i));frames.forEach(function(f,j){f.classList.toggle('on',j===cur);});scale();history.replaceState(null,'','#s'+(cur+1));}
  function present(on){document.body.classList.toggle('present',on);if(on){show(cur);if(document.documentElement.requestFullscreen)document.documentElement.requestFullscreen().catch(function(){});}else{frames.forEach(function(f){f.classList.remove('on');});scale();frames[cur].scrollIntoView({block:'center'});}}
  window.deck={present:present,show:show,next:function(){show(cur+1);},prev:function(){show(cur-1);},notes:function(){document.body.classList.toggle('show-notes');}};
  if(!document.body.classList.contains('sheet')){
  document.addEventListener('keydown',function(e){var p=document.body.classList.contains('present');
    if(e.key==='p'||e.key==='P'||(e.key==='Enter'&&!p))present(!p);
    else if(e.key==='Escape'&&p)present(false);
    else if(e.key==='n'||e.key==='N')deck.notes();
    else if(p&&['ArrowRight','ArrowDown','PageDown',' '].indexOf(e.key)>=0){e.preventDefault();deck.next();}
    else if(p&&['ArrowLeft','ArrowUp','PageUp'].indexOf(e.key)>=0){e.preventDefault();deck.prev();}});
  document.addEventListener('click',function(e){if(document.body.classList.contains('present'))(e.clientX<innerWidth/3?deck.prev:deck.next)();});
  document.addEventListener('fullscreenchange',function(){if(!document.fullscreenElement&&document.body.classList.contains('present'))present(false);});
  frames.forEach(function(f,i){f.addEventListener('dblclick',function(){cur=i;present(true);});});
  var h=+location.hash.replace('#s','');if(h)cur=h-1;}
  addEventListener('resize',scale);
  fit();scale();if(document.fonts)document.fonts.ready.then(function(){fit();scale();});
  window.__deckReady=true;
})();""".replace("H+2", str(H) + "+2").replace("/W)", "/" + str(W) + ")")


def render_html(deck: dict, design: dict, base: Path, mode: str = "deck", slides=None, cols: int = 2, frame_w: int = 640) -> str:
    t = design["theme"]
    logo = asset_uri(t.get("logo"), base)
    logo_inv = None
    if t.get("logo"):
        inv = Path(t["logo"]).with_name(Path(t["logo"]).stem + "-inverse" + Path(t["logo"]).suffix)
        logo_inv = asset_uri(str(inv), base) if inv.is_file() else None
    no_brand = brand_placeholder(t)
    if no_brand and t.get("logo") and shipped_logo(t["logo"]):
        logo = logo_inv = None  # логотип-заглушка шаблона не рисуется
    meta = deck.get("meta", {})
    try:  # кегли и ширины из раскладки PPTX — одна система измерений для обоих форматов
        from .pptx import layout_plan
        plans = layout_plan(deck, design, base)
    except Exception:
        plans = []
    ctx = {"deck": deck, "theme": t, "base": base, "logo": logo, "logo_inverse": logo_inv, "plans": plans,
           "no_brand": no_brand, "words": words(meta.get("lang")), "lang": meta.get("lang") or "ru"}
    all_slides = deck.get("slides", [])
    nums = slides or list(range(1, len(all_slides) + 1))
    body = "".join(slide_html(all_slides[n - 1], n, ctx, with_notes=(mode == "deck")) for n in nums if 0 < n <= len(all_slides))
    # Логотип без отдельной инверсной версии на тёмном титульном слайде делаем белым
    if not logo_inv:
        body = body.replace('class="logo"', 'class="logo auto"')
    fonts = ""
    if t["fonts"]["googleFonts"] and mode == "deck":
        fams = "&".join("family=" + f.replace(" ", "+") for f in t["fonts"]["googleFonts"])
        fonts = f'<link rel="stylesheet" href="https://fonts.googleapis.com/css2?{fams}&display=swap">'
    if mode == "sheet":
        cls = ' class="sheet"'
        style = f'<style>{css(t)}</style><style>:root{{--cols:{cols};--fw:{frame_w}px}}</style>'
        toolbar = ""
    else:
        cls = ""
        style = f"<style>{css(t)}</style>"
        toolbar = (f'<div class="toolbar"><b>{esc(meta.get("title"))}</b><span>{len(all_slides)} слайдов · {esc(t["name"])}</span>'
                   '<button onclick="deck.notes()">Заметки (N)</button><button onclick="deck.present(true)">▶ Показ (P)</button></div>')
    return (f'<!doctype html><html lang="{esc(meta.get("lang", "ru"))}"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(meta.get("title"))}</title>'
            f'{fonts}{style}</head><body{cls}>{toolbar}<main class="deck">{body}</main><script>{SCRIPT}</script></body></html>')
