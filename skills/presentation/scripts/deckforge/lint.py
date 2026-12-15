"""Проверка на соответствие правилам бренда (DESIGN.md → slides.rules) и хорошей бизнес-презентации."""
from __future__ import annotations

import json
import re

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
    for st in s.get("steps") or []:
        parts += [st.get("title"), st.get("text")]
    for r in s.get("rows") or []:
        parts += [str(x) for x in r]
    return " ".join(str(p) for p in parts if p)


def lint_deck(deck: dict, design: dict) -> dict:
    r = design["theme"]["rules"]
    C = design["theme"]["colors"]
    issues = []

    def add(level, n, msg):
        issues.append({"level": level, "slide": n, "msg": msg})

    if contrast(C["text"], C["bg"]) < 4.5:
        add("error", 0, f"Контраст текста к фону {contrast(C['text'], C['bg']):.1f}:1 < 4.5:1 — проверьте DESIGN.md")
    slides = deck.get("slides") or []
    if not slides:
        add("error", 0, "В презентации нет слайдов")
    if slides and slides[0].get("layout") != "title":
        add("warn", 1, "Первый слайд должен быть титульным (layout: title)")
    if len(slides) > 25:
        add("warn", 0, f"Слайдов {len(slides)} — больше 25 обычно много; вынесите детали в приложение")
    if len(slides) > 8 and not any(s.get("layout") == "agenda" for s in slides):
        add("info", 0, "Больше 8 слайдов — добавьте повестку (agenda)")

    titles, run = {}, 0
    for n, s in enumerate(slides, 1):
        for e in validate_slide(s, n):
            add("error", n, e)
        lay = s.get("layout")
        title = str(s.get("title") or "")
        if title and len(title.replace("**", "")) > r["maxTitleChars"]:
            add("warn", n, f"Заголовок {len(title)} симв. > {r['maxTitleChars']}: сократите до одной мысли")
        if title and lay not in ("title", "section", "closing", "agenda"):
            key = title.lower().strip()
            if key in titles:
                add("warn", n, f"Заголовок повторяет слайд {titles[key]}")
            titles[key] = n
        w = _words(slide_text(s))
        if w > r["maxWordsPerSlide"] and lay != "table":
            add("warn", n, f"{w} слов > {r['maxWordsPerSlide']}: перенесите детали в notes")
        if lay == "bullets":
            if len(s.get("bullets") or []) > r["maxBullets"]:
                add("warn", n, f"{len(s['bullets'])} пунктов > {r['maxBullets']}: разбейте или сгруппируйте")
            for b in s.get("bullets") or []:
                t = b.get("text") if isinstance(b, dict) else b
                if _words(t) > 25:
                    add("info", n, f"Длинный пункт ({_words(t)} слов): «{str(t)[:50]}…»")
        run = run + 1 if lay == "bullets" else 0
        if run == 4:
            add("warn", n, "4 слайда bullets подряд — замените часть на metrics / chart / two-column / timeline")
        if r["requireSources"] and lay in ("chart", "metrics", "table") and not s.get("source"):
            add("warn", n, f"Слайд с данными ({lay}) без источника (source)")
        if r["requireNotes"] and not s.get("notes") and lay not in ("title", "section"):
            add("info", n, "Нет заметок докладчика (notes)")
        ch = s.get("chart") or {}
        if lay == "chart" and ch.get("type") in ("pie", "doughnut"):
            if len(ch.get("categories") or []) > 6:
                add("warn", n, "Круговая диаграмма с >6 сегментами нечитаема — используйте bar")
            if len(ch.get("series") or []) > 1:
                add("warn", n, "Круговая диаграмма показывает только первую серию")
        if lay == "metrics" and len(s.get("metrics") or []) > 4:
            add("warn", n, "Больше 4 метрик не помещается — оставьте ключевые")
        if lay == "table" and (len(s.get("rows") or []) > 8 or len(s.get("columns") or []) > 6):
            add("warn", n, "Таблица велика для слайда (≤8 строк, ≤6 колонок)")
        if lay == "timeline" and len(s.get("steps") or []) > 6:
            add("warn", n, "Больше 6 этапов — разбейте таймлайн")
        if lay == "closing" and any(len(str(c)) > 60 for c in s.get("contacts") or []):
            add("warn", n, "В contacts длинный текст — решения и шаги пишите в bullets")
        everything = json.dumps(s, ensure_ascii=False)  # заглушки ищем во всех полях, включая notes и contacts
        if re.search(r"lorem ipsum|\bTODO\b|\bTBD\b|XXX|\[\s*вставить", everything, re.I):
            add("error", n, "Текст-заглушка")
        todo = re.findall(r"\[\s*(?:уточнить|проверить|нет данных|to confirm|tbc)[^\]]*\]", everything, re.I)
        if todo:
            add("warn", n, "Нужно уточнить у пользователя: " + "; ".join(todo[:3]) + " — перечислите это в ответе")
    order = {"error": 0, "warn": 1, "info": 2}
    issues.sort(key=lambda x: (order[x["level"]], x["slide"]))
    return {"ok": not any(i["level"] == "error" for i in issues), "issues": issues}


def format_lint(res: dict) -> str:
    if not res["issues"]:
        return "OK: замечаний нет"
    icon = {"error": "ОШИБКА", "warn": "внимание", "info": "совет"}
    lines = [f"[{icon[i['level']]}] {'слайд ' + str(i['slide']) if i['slide'] else 'общее'}: {i['msg']}" for i in res["issues"]]
    return "\n".join(lines)
