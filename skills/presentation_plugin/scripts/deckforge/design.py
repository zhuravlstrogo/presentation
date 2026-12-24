"""DESIGN.md → тема презентации.

DESIGN.md (getdesign.md / Google Stitch / awesome-design-md): YAML-frontmatter с токенами
(colors, typography, rounded, spacing, components) + markdown-проза с правилами бренда.
Поддерживаются и файлы без frontmatter — цвета извлекаются из прозы.
Роли слайда подбираются по именам токенов. Секция `slides:` — наше необязательное расширение.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import yamlmini

SKILL_DIR = Path(__file__).resolve().parents[2]
FM_RE = re.compile(r"^﻿?---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$")
HEX_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


# ---------- цвет ----------

def norm_hex(h: str) -> str:
    h = h.strip().lower()
    if len(h) == 4:
        h = "#" + "".join(c * 2 for c in h[1:])
    return h


def is_hex(v) -> bool:
    return isinstance(v, str) and bool(HEX_RE.match(v.strip()))


def luminance(h: str) -> float:
    n = int(norm_hex(h)[1:], 16)
    ch = []
    for c in ((n >> 16) & 255, (n >> 8) & 255, n & 255):
        c /= 255
        ch.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]


def contrast(a: str, b: str) -> float:
    x, y = sorted((luminance(a), luminance(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def mix(a: str, b: str, t: float) -> str:
    pa, pb = int(norm_hex(a)[1:], 16), int(norm_hex(b)[1:], 16)
    c = [round(((pa >> s) & 255) * (1 - t) + ((pb >> s) & 255) * t) for s in (16, 8, 0)]
    return "#" + "".join("%02x" % x for x in c)


def readable(fg: str, bg: str, ratio: float = 4.5) -> str:
    """Цвет fg, доведённый до контраста ≥ ratio к фону bg: смешивается с белым на тёмном фоне, с чёрным — на светлом.

    Оттенок бренда сохраняется: берётся наименьшая доля смешения, при которой контраст достаточен."""
    fg, bg = norm_hex(fg), norm_hex(bg)
    if contrast(fg, bg) >= ratio:
        return fg
    target = "#ffffff" if contrast("#ffffff", bg) >= contrast("#000000", bg) else "#000000"
    lo, hi = 0.0, 1.0
    for _ in range(16):
        mid = (lo + hi) / 2
        if contrast(mix(fg, target, mid), bg) >= ratio:
            hi = mid
        else:
            lo = mid
    return mix(fg, target, hi)


def text_on(fill: str, dark: str = "#111111", light: str = "#ffffff") -> str:
    """Цвет подписи поверх заливки fill (сектор, сегмент столбца): светлый на тёмном, тёмный на светлом."""
    return light if contrast(light, fill) >= contrast(dark, fill) else dark


def accent_inverse(theme: dict) -> str:
    """Акцент (номера списка, плашка, номер раздела) на тёмных титульных слайдах — с контрастом ≥ 4.5:1 к их фону."""
    c = theme["colors"]
    return c.get("accentInverse") or readable(c["primary"], c["inverse"])


# ---------- загрузка ----------

def parse_design_md(text: str, source: str = "DESIGN.md") -> dict:
    m = FM_RE.match(text)
    fm, prose = {}, text
    if m:
        prose = m.group(2)
        try:
            fm = yamlmini.load(m.group(1)) or {}
        except Exception:
            # часть DESIGN.md в галерее — невалидный YAML; мини-парсер снисходительнее
            fm = yamlmini._Parser(m.group(1)).parse() or {}
        if not isinstance(fm, dict):
            fm = {}
    prose = prose.strip()
    if not fm.get("colors"):
        fm.setdefault("colors", {}).update(colors_from_prose(prose))
        if not fm.get("name"):
            h = re.search(r"^#\s+(.+)$", prose, re.M)
            fm["name"] = h.group(1).strip() if h else Path(source).parent.name
    tokens = resolve_refs(fm)
    return {
        "source": source,
        "meta": {"name": str(tokens.get("name") or "Untitled"), "description": str(tokens.get("description") or "")},
        "tokens": tokens,
        "prose": prose,
        "theme": build_theme(tokens),
    }


def designs_dirs(cwd: Path | None = None) -> list[Path]:
    """Где искать дизайны: проектные (./designs), пользовательские, встроенные в навык."""
    cwd = Path(cwd or os.getcwd())
    dirs = [cwd / "designs", cwd / ".claude" / "designs"]
    extra = os.environ.get("DECK_DESIGNS")
    if extra:
        dirs += [Path(p) for p in extra.split(os.pathsep) if p]
    dirs.append(SKILL_DIR / "designs")
    return dirs


def list_designs(cwd: Path | None = None) -> list[tuple[str, Path]]:
    seen, out = set(), []
    for d in designs_dirs(cwd):
        if d.is_dir():
            for sub in sorted(d.iterdir()):
                f = sub / "DESIGN.md"
                if f.is_file() and sub.name not in seen:
                    seen.add(sub.name)
                    out.append((sub.name, f))
    return out


def resolve_design_path(name_or_path: str, cwd: Path | None = None, base: Path | None = None) -> Path:
    """Имя или путь дизайна → DESIGN.md. Относительный путь ищется сначала от папки колоды (base), потом от cwd."""
    cwd = Path(cwd or os.getcwd())
    p = Path(name_or_path)
    cands = [p, p / "DESIGN.md"] if p.is_absolute() else []
    if base is not None and not p.is_absolute():
        base = Path(base)
        cands += [base / p, base / p / "DESIGN.md"]
        # путь от корня проекта («experiments/x/DESIGN.md»): ищем вверх от папки колоды
        if p.suffix.lower() == ".md":
            cands += [parent / p for parent in list(base.resolve().parents)[:6]]
    cands += [cwd / p, cwd / p / "DESIGN.md"]
    if base is not None and not p.is_absolute():
        cands += [base / "designs" / name_or_path / "DESIGN.md"]
    for cand in cands:
        if cand.is_file():
            return cand.resolve()
    for d in designs_dirs(cwd):
        f = d / name_or_path / "DESIGN.md"
        if f.is_file():
            return f.resolve()
    names = ", ".join(n for n, _ in list_designs(cwd)) or "—"
    raise FileNotFoundError(f'DESIGN.md не найден: "{name_or_path}". Доступные: {names}')


def load_design(name_or_path: str = "corporate", cwd: Path | None = None, base: Path | None = None) -> dict:
    """base — папка колоды: относительный meta.design разрешается от неё (а не от текущей папки)."""
    f = resolve_design_path(name_or_path, cwd, base)
    d = parse_design_md(f.read_text(encoding="utf-8"), source=str(f))
    d["dir"] = str(f.parent)
    t = d["theme"]
    for key in ("logo", "logo_png"):
        if t.get(key) and not re.match(r"^(https?:|data:)", t[key]):
            t[key] = str((f.parent / t[key]).resolve())
    # PNG-версия логотипа для PowerPoint (SVG там отображается не везде)
    if t.get("logo") and not t.get("logo_png"):
        png = Path(t["logo"]).with_suffix(".png")
        if t["logo"].lower().endswith(".png"):
            t["logo_png"] = t["logo"]
        elif png.is_file():
            t["logo_png"] = str(png)
    return d


# ---------- токены ----------

def resolve_refs(obj):
    """Разрешает ссылки вида "{colors.primary}"."""

    def get(path):
        cur = obj
        for k in path.split("."):
            if not isinstance(cur, dict) or k not in cur:
                return None
            cur = cur[k]
        return cur

    def walk(v, depth=0):
        if depth > 10:
            return v
        if isinstance(v, str):
            m = re.match(r"^\{([\w.-]+)\}$", v)
            if m:
                r = get(m.group(1))
                return v if r is None else walk(r, depth + 1)

            def sub(mm):
                r = get(mm.group(1))
                return str(r) if isinstance(r, (str, int, float)) else mm.group(0)

            return re.sub(r"\{([\w.-]+)\}", sub, v)
        if isinstance(v, list):
            return [walk(x, depth) for x in v]
        if isinstance(v, dict):
            return {k: walk(x, depth) for k, x in v.items()}
        return v

    return walk(obj)


# Роли по описанию цвета в прозе (для DESIGN.md без frontmatter)
_PROSE_ROLES = [
    ("primary", r"primary (cta|action|button|brand)|brand colou?r|accent|call[- ]to[- ]action|cta"),
    ("canvas", r"(page|main|dominant|default) background|canvas|background colou?r"),
    ("ink", r"heading|headline|primary text|darkest text|title"),
    ("text", r"body text|paragraph|default text|text colou?r"),
    ("text-muted", r"secondary text|tertiary text|muted|caption|placeholder|meta"),
    ("hairline", r"border|divider|hairline|separator"),
    ("canvas-soft", r"alternate surface|surface|card|panel|section"),
]


def colors_from_prose(prose: str) -> dict:
    colors: dict = {}
    pat = re.compile(r"\*\*([^*\n]{2,40})\*\*\s*\(`?(#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3})`?\)\s*:?\s*([^\n]*)")
    named = []
    for name, hx, desc in pat.findall(prose):
        named.append((name, norm_hex(hx), desc.lower()))
    for role, rx in _PROSE_ROLES:
        for name, hx, desc in named:
            if role not in colors and re.search(rx, desc):
                colors[role] = hx
                break
    for name, hx, _ in named:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        colors.setdefault(slug, hx)
    if "primary" not in colors:
        m = re.search(r"`(#[0-9a-fA-F]{6})`", prose)
        if m:
            colors["primary"] = norm_hex(m.group(1))
    return colors


def _first(colors: dict, names) -> str | None:
    for n in names:
        v = colors.get(n)
        if is_hex(v):
            return norm_hex(v)
    return None


def _font(typo: dict, names) -> str | None:
    for n in names:
        v = typo.get(n)
        if isinstance(v, dict) and v.get("fontFamily"):
            return str(v["fontFamily"]).split(",")[0].strip().strip("'\"")
    for v in typo.values():
        if isinstance(v, dict) and v.get("fontFamily"):
            return str(v["fontFamily"]).split(",")[0].strip().strip("'\"")
    return None


def _weight(typo: dict, names, fallback: int) -> int:
    for n in names:
        v = typo.get(n)
        if isinstance(v, dict) and v.get("fontWeight"):
            try:
                return int(v["fontWeight"])
            except (TypeError, ValueError):
                pass
    return fallback


def _px(v, fallback: float) -> float:
    m = re.match(r"^\s*([\d.]+)", str(v)) if v is not None else None
    return float(m.group(1)) if m else fallback


def _css_stack(font, fallback: str) -> str:
    if not font or font.lower() in ("arial", "liberation sans", "helvetica"):
        return fallback
    return f'"{font}", {fallback}'


def build_theme(t: dict) -> dict:
    c = t.get("colors") or {}
    typo = t.get("typography") or {}
    s = t.get("slides") or {}
    sc = s.get("colors") or {}
    sf = s.get("fonts") or {}
    rules = s.get("rules") or {}

    bg = norm_hex(sc.get("background") or _first(c, ["canvas", "background", "bg", "surface", "base", "white"]) or "#ffffff")
    dark = luminance(bg) < 0.35
    text = sc.get("text") or _first(c, ["on-dark", "on-surface", "text", "foreground", "ink", "white"] if dark else ["text", "on-surface", "foreground", "body", "ink", "black"])
    if not text or contrast(text, bg) < 4.5:
        text = "#f5f5f5" if dark else "#1a1a1a"
    heading = sc.get("heading") or _first(c, ["on-dark", "white", "text"] if dark else ["ink", "heading", "text-strong", "deep-blue", "navy", "text"]) or text
    if contrast(heading, bg) < 4.5:
        heading = text
    primary = sc.get("primary") or _first(c, ["primary", "brand", "accent", "action", "link", "blue"]) or "#2251ff"
    on_primary = _first(c, ["on-primary", "on-brand", "on-accent"]) or ("#111111" if luminance(primary) > 0.45 else "#ffffff")
    muted = sc.get("muted") or _first(c, ["text-muted", "muted", "text-secondary", "secondary-text", "subtle", "gray", "hint"]) or mix(text, bg, 0.4)
    if contrast(muted, bg) < 3:
        muted = mix(text, bg, 0.35)
    surface = sc.get("surface") or _first(c, ["canvas-soft", "surface-soft", "surface-alt", "surface-2", "card", "panel", "canvas-softer"]) or mix(bg, text, 0.04)
    hairline = _first(c, ["hairline", "border", "divider", "outline", "hairline-strong"]) or mix(bg, text, 0.15)
    inverse = sc.get("inverse") or _first(c, ["canvas-soft", "surface", "primary"] if dark else ["deep-blue", "navy", "ink-bg", "dark", "surface-dark", "inverse", "black", "ink"]) or (mix(bg, "#ffffff", 0.08) if dark else heading)
    if contrast(inverse, bg) < 1.6:  # титульный фон должен заметно отличаться от обычного
        inverse = mix(bg, "#ffffff", 0.1) if dark else (heading if contrast(heading, bg) > 4 else "#111111")
    on_inverse = "#ffffff" if luminance(inverse) < 0.35 else "#111111"
    if contrast(primary, bg) < 3:
        primary = mix(primary, "#ffffff", 0.3) if dark else mix(primary, "#000000", 0.3)

    if s.get("chartPalette"):
        palette_src = list(s["chartPalette"])
    else:
        palette_src = [primary] + [
            v for k, v in c.items()
            if is_hex(v) and re.search(r"accent|cyan|teal|green|orange|purple|pink|yellow|secondary|tertiary|chart|data", str(k))
        ] + [heading, muted]
    palette = []
    for v in palette_src:
        if is_hex(v):
            v = norm_hex(v)
            if v not in palette and contrast(v, bg) > 1.3:
                palette.append(v)
    palette = palette[:8] or [primary]

    fallback = "Arial, 'Liberation Sans', Helvetica, sans-serif"
    hfont = sf.get("heading") or _font(typo, ["display", "display-lg", "heading-lg", "h1", "heading", "title"])
    bfont = sf.get("body") or _font(typo, ["body", "body-md", "body-lg", "text", "paragraph"])
    radius = min(_px(s.get("radius", (t.get("rounded") or {}).get("md", (t.get("rounded") or {}).get("sm", 8))), 8), 24)

    return {
        "name": str(t.get("name") or "Untitled"),
        "dark": dark,
        "colors": {"bg": bg, "text": norm_hex(text), "heading": norm_hex(heading), "primary": norm_hex(primary),
                   "onPrimary": on_primary, "muted": norm_hex(muted), "surface": norm_hex(surface),
                   "hairline": hairline, "inverse": norm_hex(inverse), "onInverse": on_inverse,
                   # акцент на слайдах title/section/closing: primary, осветлённый (затемнённый) до контраста 4.5:1
                   "accentInverse": readable(primary, inverse)},
        "palette": palette,
        "fonts": {
            # Имена для PPTX. По умолчанию Arial: есть в Windows и macOS, в LibreOffice — метрически равный
            # Liberation Sans, поэтому вёрстка и измерения совпадают везде.
            "heading": sf.get("pptxHeading") or hfont or "Arial",
            "body": sf.get("pptxBody") or bfont or hfont or "Arial",
            "headingCss": _css_stack(hfont, fallback),
            "bodyCss": _css_stack(bfont or hfont, fallback),
            "headingWeight": _weight(typo, ["display", "heading-lg", "heading"], 600),
            "bodyWeight": _weight(typo, ["body", "body-lg"], 400),
            "googleFonts": list(s.get("googleFonts") or []),
        },
        "radius": radius,
        "logo": s.get("logo"),
        "logo_png": s.get("logoPng"),
        "company": s.get("company"),
        "footer": s.get("footer") or None,
        "confidentiality": s.get("confidentiality") or None,
        "rules": {
            "maxBullets": int(rules.get("maxBullets", 6)),
            "maxWordsPerSlide": int(rules.get("maxWordsPerSlide", 70)),
            "maxTitleChars": int(rules.get("maxTitleChars", 80)),
            "requireSources": bool(rules.get("requireSources", True)),
            "requireNotes": bool(rules.get("requireNotes", False)),
        },
    }


def brand_placeholder(theme: dict) -> bool:
    """Компания не задана (пусто или «COMPANY» из шаблона) — заглушку в футере не рисуем."""
    c = str(theme.get("company") or "").strip()
    return not c or c.upper() == "COMPANY"


def shipped_logo(path) -> bool:
    """Логотип-заглушка из встроенных дизайнов corporate*."""
    try:
        p = Path(path).resolve()
        return p.parent.parent == (SKILL_DIR / "designs").resolve() and p.parent.name.startswith("corporate")
    except (OSError, TypeError, ValueError):
        return False
