"""Проверки колоды.

  lint_deck(deck, design)   правила бренда (DESIGN.md → slides.rules) и базовые правила хорошей презентации (формат прежний:
                            {"ok", "issues": [{"level", "slide", "msg", + "code", "element"}]})
  check_all(deck_dir, src)  сводная проверка для агента и CLI: структура + бренд + стиль + геометрия + числа + DESIGN.md,
                            единый формат Issue {slide, level, code, element, msg}
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .design import contrast
from .layouts import validate_slide


def _words(s) -> int:
    return len(str(s or "").replace("**", "").split())


def _bl(arr):
    out = []
    for b in arr or []:
        if isinstance(b, dict):
            out += [b.get("text", "")] + list(b.get("sub") or [])
        else:
            out.append(b)
    return out


def slide_text(s: dict) -> str:
    parts = [s.get(k) for k in ("title", "subtitle", "kicker", "quote", "takeaway", "caption")]
    parts += _bl(s.get("bullets")) if s.get("layout") != "closing" else list(s.get("bullets") or [])
    for col in ("left", "right"):
        c = s.get(col) or {}
        parts += [c.get("heading"), c.get("text")] + _bl(c.get("bullets"))
    parts += list(s.get("items") or [])
    for m in s.get("metrics") or []:
        parts += [m.get("value"), m.get("label"), m.get("delta")]
    for c in s.get("cards") or []:
        if isinstance(c, dict):
            parts += [c.get("value"), c.get("heading"), c.get("text")] + _bl(c.get("bullets"))
    for st in s.get("steps") or []:
        parts += [st.get("title"), st.get("text")]
    for r in s.get("rows") or []:
        parts += [str(x) for x in r]
    return " ".join(str(p) for p in parts if p)


def lint_deck(deck: dict, design: dict) -> dict:
    r = design["theme"]["rules"]
    C = design["theme"]["colors"]
    issues = []

    def add(level, n, msg, code="", element=""):
        issues.append({"level": level, "slide": n, "msg": msg, "code": code, "element": element})

    if contrast(C["text"], C["bg"]) < 4.5:
        add("error", 0, f"Контраст текста к фону {contrast(C['text'], C['bg']):.1f}:1 < 4.5:1 — проверьте DESIGN.md", "contrast")
    slides = deck.get("slides") or []
    if not slides:
        add("error", 0, "В презентации нет слайдов", "no_slides")
    if slides and slides[0].get("layout") != "title":
        add("warn", 1, "Первый слайд должен быть титульным (layout: title)", "first_not_title")
    if len(slides) > 25:
        add("warn", 0, f"Слайдов {len(slides)} — больше 25 обычно много; вынесите детали в приложение", "too_many_slides")
    if len(slides) > 15 and not any(s.get("layout") == "agenda" for s in slides):  # guide/style.md: повестка — только если слайдов больше 15
        add("info", 0, f"Слайдов {len(slides)} (больше 15) — добавьте повестку (agenda), чтобы аудитория не потерялась", "no_agenda")

    titles, run = {}, 0
    for n, s in enumerate(slides, 1):
        for e in validate_slide(s, n):
            add("error", n, e, "schema")
        lay = s.get("layout")
        title = str(s.get("title") or "")
        if title and len(title.replace("**", "")) > r["maxTitleChars"]:
            add("warn", n, f"Заголовок {len(title)} симв. > {r['maxTitleChars']}: сократите до одной мысли", "title_long", "title")
        if title and lay not in ("title", "section", "closing", "agenda"):
            key = title.lower().strip()
            if key in titles:
                add("warn", n, f"Заголовок повторяет слайд {titles[key]}", "duplicate_title", "title")
            titles[key] = n
        w = _words(slide_text(s))
        if w > r["maxWordsPerSlide"] and lay != "table":
            add("warn", n, f"{w} слов > {r['maxWordsPerSlide']}: перенесите детали в notes", "words_over")
        if lay == "bullets":
            if len(s.get("bullets") or []) > r["maxBullets"]:
                add("warn", n, f"{len(s['bullets'])} пунктов > {r['maxBullets']}: разбейте или сгруппируйте", "bullets_many", "bullets")
            for b in s.get("bullets") or []:
                t = b.get("text") if isinstance(b, dict) else b
                if _words(t) > 25:
                    add("info", n, f"Длинный пункт ({_words(t)} слов): «{str(t)[:50]}…»", "bullet_long", "bullets")
        run = run + 1 if lay == "bullets" else 0
        if run == 4:
            add("warn", n, "4 слайда bullets подряд — замените часть на metrics / chart / two-column / timeline", "bullets_run")
        if r["requireSources"] and lay in ("chart", "metrics", "table") and not s.get("source"):
            add("warn", n, f"Слайд с данными ({lay}) без источника (source)", "source_missing", "source")
        if r["requireNotes"] and not s.get("notes") and lay not in ("title", "section"):
            add("info", n, "Нет заметок докладчика (notes)", "notes_missing", "notes")
        ch = s.get("chart") or {}
        if lay == "chart" and ch.get("type") in ("pie", "doughnut"):
            if len(ch.get("categories") or []) > 6:
                add("warn", n, "Круговая диаграмма с >6 сегментами нечитаема — используйте bar", "pie_many", "chart")
            if len(ch.get("series") or []) > 1:
                add("warn", n, "Круговая диаграмма показывает только первую серию", "pie_series", "chart")
        if lay == "metrics" and len(s.get("metrics") or []) > 4:
            add("warn", n, "Больше 4 метрик не помещается — оставьте ключевые", "metrics_many", "metrics")
        if lay == "table" and (len(s.get("rows") or []) > 8 or len(s.get("columns") or []) > 6):
            add("warn", n, "Таблица велика для слайда (≤8 строк, ≤6 колонок)", "table_big", "rows")
        if lay == "timeline" and len(s.get("steps") or []) > 6:
            add("warn", n, "Больше 6 этапов — разбейте таймлайн", "timeline_many", "steps")
        if lay == "closing" and any(len(str(c)) > 60 for c in s.get("contacts") or []):
            add("warn", n, "В contacts длинный текст — решения и шаги пишите в bullets", "contacts_long", "contacts")
        everything = json.dumps(s, ensure_ascii=False)  # заглушки ищем во всех полях, включая notes и contacts
        if re.search(r"lorem ipsum|\bTODO\b|\bTBD\b|XXX|\[\s*вставить", everything, re.I):
            add("error", n, "Текст-заглушка", "placeholder")
        todo = re.findall(r"\[\s*(?:уточнить|проверить|нет данных|to confirm|tbc)[^\]]*\]", everything, re.I)
        if todo:
            add("warn", n, "Нужно уточнить у пользователя: " + "; ".join(todo[:3]) + " — перечислите это в ответе", "todo")
    order = {"error": 0, "warn": 1, "info": 2}
    issues.sort(key=lambda x: (order[x["level"]], x["slide"]))
    return {"ok": not any(i["level"] == "error" for i in issues), "issues": issues}


def format_lint(res: dict) -> str:
    if not res["issues"]:
        return "OK: замечаний нет"
    icon = {"error": "ОШИБКА", "warn": "внимание", "info": "совет"}
    lines = [f"[{icon[i['level']]}] {'слайд ' + str(i['slide']) if i['slide'] else 'общее'}: {i['msg']}" for i in res["issues"]]
    return "\n".join(lines)


# ---------- единый формат и сводная проверка ----------

ORDER = {"error": 0, "warn": 1, "info": 2}
# коды, которые могут прийти и из lint_deck, и из style_lint: оставляем один (первый — из style_lint, у него подробнее текст)
OVERLAP = {"title_long", "words_over", "bullets_many", "source_missing", "placeholder", "bullet_long", "notes_missing", "kicker_long"}


def make_issue(slide: int, level: str, code: str, element: str, msg: str) -> dict:
    return {"slide": slide, "level": level, "code": code, "element": element, "msg": msg}


def _as_issue(i: dict) -> dict:
    return make_issue(int(i.get("slide") or 0), i.get("level", "info"), i.get("code") or "lint", i.get("element") or "", i.get("msg", ""))


def _merge(groups: list) -> list:
    """Склеивает списки замечаний: точные повторы и перекрывающиеся коды (по слайду) убираются, порядок — error, warn, info."""
    seen, first_group, out = set(), {}, []
    placeholder_slides = {i["slide"] for g in groups for i in g if i["code"] == "placeholder"}
    for gi, g in enumerate(groups):
        for i in g:
            if i["code"] == "todo" and i["slide"] in placeholder_slides:
                continue  # [уточнить] уже помечено как заглушка (error)
            key = (i["slide"], i["level"], i["code"], i["element"], i["msg"])
            if key in seen:
                continue
            if i["code"] in OVERLAP:  # то же замечание из другой проверки — пропускаем; из той же — оставляем (разные элементы)
                k2 = (i["slide"], i["code"])
                if first_group.setdefault(k2, gi) != gi:
                    continue
            seen.add(key)
            out.append(i)
    out.sort(key=lambda i: (ORDER.get(i["level"], 3), i["slide"]))
    return out


def format_issues(issues: list, codes: bool = False) -> str:
    """Текст для человека и для модели: «[ОШИБКА] слайд 3 (title): …»."""
    if not issues:
        return "OK: замечаний нет"
    icon = {"error": "ОШИБКА", "warn": "внимание", "info": "совет"}
    lines = []
    for i in issues:
        where = f"слайд {i['slide']}" if i["slide"] else "колода"
        if i.get("element"):
            where += f" ({i['element']})"
        tag = f" [{i['code']}]" if codes else ""
        lines.append(f"[{icon.get(i['level'], i['level'])}] {where}{tag}: {i['msg']}")
    return "\n".join(lines)


def counts(issues: list) -> dict:
    return {lvl: sum(1 for i in issues if i["level"] == lvl) for lvl in ("error", "warn", "info")}


# ---------- DESIGN.md ----------

COMPANY_STUBS = re.compile(r"^\s*(company|your company|company name|название компании|название|ваша компания|логотип|logo|lorem.*|todo|tbd|xxx+|\[.*\])\s*$", re.I)
FONT_FILE_ALIASES = {"timesnewroman": ["times"], "couriernew": ["cour"], "trebuchetms": ["trebuc"], "comicsansms": ["comic"],
                     "segoeuilight": ["segoeuil"], "segoeuisemibold": ["seguisb"], "calibrilight": ["calibril"], "arialnarrow": ["arialn"],
                     "lucidaconsole": ["lucon"], "palatinolinotype": ["pala"], "centurygothic": ["gothic"], "arialblack": ["ariblk"]}
FONT_METRIC_ALIASES = {"arial": ["liberationsans", "arimo", "helvetica"], "helvetica": ["liberationsans", "arimo"], "calibri": ["carlito"],
                       "cambria": ["caladea"], "timesnewroman": ["liberationserif", "tinos"], "couriernew": ["liberationmono", "cousine"]}
_FONTS: dict = {}


def _font_dirs() -> list:
    home = Path.home()
    d = []
    if os.name == "nt":
        d += [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts", Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"]
    d += [Path("/System/Library/Fonts"), Path("/Library/Fonts"), home / "Library" / "Fonts", Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
          home / ".fonts", home / ".local" / "share" / "fonts"]
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        d.append(Path(xdg) / "fonts")
    return [x for x in d if str(x) and x.is_dir()]


def _fonts_index() -> set:
    """Нормализованные имена файлов и папок шрифтов в стандартных каталогах (кэш). Пусто — каталогов нет, определить нельзя."""
    if "idx" not in _FONTS:
        idx, count = set(), 0
        for base in _font_dirs():
            for root, dirs, files in os.walk(base):
                for dn in dirs:
                    idx.add(re.sub(r"[^a-z0-9]", "", dn.lower()))
                for f in files:
                    if f.lower().endswith((".ttf", ".otf", ".ttc", ".otc")):
                        idx.add(re.sub(r"[^a-z0-9]", "", f.rsplit(".", 1)[0].lower()))
                        count += 1
                if count > 30000:
                    break
        _FONTS["idx"] = idx
    return _FONTS["idx"]


def font_installed(name: str):
    """True / False — шрифт найден / не найден; None — каталоги шрифтов не нашли, определить нельзя.
    Метрически совместимая замена (Arial → Liberation Sans, Calibri → Carlito) считается установленным шрифтом."""
    idx = _fonts_index()
    if not idx:
        return None
    n = re.sub(r"[^a-z0-9]", "", str(name).lower())
    if not n:
        return None
    base = re.sub(r"(semibold|medium|light|extrabold|bold|black|regular|italic)+$", "", n) or n
    wanted = {n, base} | set(FONT_FILE_ALIASES.get(n, [])) | set(FONT_METRIC_ALIASES.get(n, [])) | set(FONT_METRIC_ALIASES.get(base, []))
    return any(w in f for w in wanted if len(w) >= 3 for f in idx)


def is_builtin_corporate(design: dict) -> bool:
    """Дизайн — встроенный шаблон corporate* из навыка (в нём название компании — заглушка COMPANY)."""
    try:
        from .design import SKILL_DIR

        f = Path(design.get("source", "")).resolve()
        return f.parent.parent == (SKILL_DIR / "designs").resolve() and f.parent.name.startswith("corporate")
    except Exception:
        return False


def design_issues(design: dict) -> list:
    """DESIGN.md: заглушка вместо названия компании, неустановленный шрифт."""
    t = design["theme"]
    out = []
    builtin = is_builtin_corporate(design)
    company = str(t.get("company") or "").strip()
    stub = not company or bool(COMPANY_STUBS.match(company))
    if stub and builtin:
        out.append(make_issue(0, "warn", "company_placeholder", "design.company",
                              "Встроенный шаблон corporate: в футере будет заглушка «COMPANY». Для готовой колоды сделайте свою DESIGN.md "
                              "с реальным названием компании или проекта (slides.company)"))
    elif stub:
        out.append(make_issue(0, "error", "company_placeholder", "design.company",
                              f"В DESIGN.md slides.company {'пусто' if not company else '— заглушка «' + company + '»'}: впишите реальное название компании или проекта (оно стоит в футере)"))
    for key in ("footer", "confidentiality"):
        v = str(t.get(key) or "").strip()
        if v and (re.search(r"\bCOMPANY\b|lorem|\bTODO\b|\bXXX+\b", v, re.I) or re.fullmatch(r"\[.*\]", v)):
            out.append(make_issue(0, "error" if not builtin else "warn", "company_placeholder", f"design.{key}", f"В DESIGN.md slides.{key} заглушка «{v}» — впишите реальный текст или оставьте пустым"))
    seen = set()
    for role in ("heading", "body"):
        f = t["fonts"].get(role)
        if f and f not in seen:
            seen.add(f)
            if font_installed(f) is False:
                out.append(make_issue(0, "warn", "font_missing", f"design.fonts.{role}",
                                      f"Шрифт «{f}» из DESIGN.md не найден на этой машине: PDF и превью подставят другой, вёрстка поплывёт, а у получателя "
                                      "его тоже может не быть. Возьмите Arial или Calibri (или установите шрифт)"))
    return out


# ---------- сводная проверка ----------

def check_all(deck_dir, source_text: str | None = None) -> dict:
    """Всё, что можно проверить кодом: {"ok": bool, "issues": [Issue], "metrics": dict}.

    deck_dir — папка колоды или путь к deck.json. source_text — текст источника для сверки чисел (необязателен).
    ok = нет ни одного error. Упавшая проверка не роняет остальные: вместо неё — info с кодом check_failed."""
    from . import store

    try:
        deck = store.load_deck(deck_dir)
    except (ValueError, FileNotFoundError) as e:
        return {"ok": False, "issues": [make_issue(0, "error", "json", "", str(e))], "metrics": {}}
    d = store.deck_dir(deck_dir)
    groups: list = []
    metrics: dict = {}

    def guard(name, fn):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            groups.append([make_issue(0, "info", "check_failed", name, f"Проверка «{name}» не выполнена: {type(e).__name__}: {e}")])
            return None

    design = None
    try:
        design = store.load_design_for(deck, d)
    except (FileNotFoundError, ValueError) as e:
        groups.append([make_issue(0, "error", "design_missing", "meta.design", f"{e}. Укажите существующий дизайн или путь к DESIGN.md в meta.design")])
        try:
            from .design import load_design

            design = load_design("corporate")
        except Exception:
            design = None

    from .layouts import validate_deck
    errs = validate_deck(deck)
    if errs:  # структуру показываем с номером слайда, остальные проверки на кривом слайде ненадёжны
        groups.append([make_issue(int(m.group(1)) if (m := re.match(r"слайд (\d+)", e)) else 0, "error", "schema", "", e) for e in errs])

    from .style_lint import style_issues, style_metrics
    st = guard("стиль", lambda: style_issues(deck))
    if st is not None:
        groups.append(st)
    mt = guard("метрики стиля", lambda: style_metrics(deck))
    if mt:
        metrics.update(mt)
    if design is not None:
        lr = guard("правила бренда", lambda: lint_deck(deck, design))
        if lr is not None:
            groups.append([_as_issue(i) for i in lr["issues"] if not (i.get("code") == "schema" and errs)])
        di = guard("DESIGN.md", lambda: design_issues(design))
        if di is not None:
            groups.append(di)
        try:  # геометрия — функция коллеги в pptx.py; нет её — молча пропускаем
            from . import pptx as _pptx

            layout_fn = getattr(_pptx, "layout_issues", None)
        except Exception as e:  # noqa: BLE001
            layout_fn = None
            groups.append([make_issue(0, "info", "check_failed", "геометрия", f"Проверка геометрии не выполнена: {type(e).__name__}: {e}")])
        metrics["layout_checked"] = bool(layout_fn)
        if layout_fn and not errs:
            li = guard("геометрия", lambda: layout_fn(deck, design, d))
            if li is not None:
                groups.append([_as_issue(i) for i in li])
    if source_text and source_text.strip():
        from .audit import audit_numbers, audit_stats

        groups.append(guard("числа", lambda: audit_numbers(deck, source_text)) or [])
        ast = guard("числа", lambda: audit_stats(deck, source_text))
        if ast:
            metrics["audit_numbers"] = ast["numbers"]
            metrics["audit_missing"] = ast["missing"]
    issues = _merge(groups)
    metrics["issues"] = counts(issues)
    return {"ok": not any(i["level"] == "error" for i in issues), "issues": issues, "metrics": metrics}
