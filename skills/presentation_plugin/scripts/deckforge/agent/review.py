"""Независимые рецензенты в свежем контексте (по умолчанию — модель другого семейства).

Визуальный: полноразмерные PNG всех слайдов + deck.json без заметок. Классы: clipped, overlap, broken_number,
  unreadable, empty, inconsistent, placeholder.
Содержательный: deck.json (с заметками) + источник. Классы: wrong_number, misattributed, false_absence, overstated,
  invented, missing_key_point, title_not_conclusion, jargon, duplicate. Фактические замечания обязаны нести дословную цитату из источника;
  код проверяет её наличие (нормализация пробелов, кавычек, тире) и отбрасывает неподтверждённые.
Агенту уходят только blocker и major. Вердикт pass/fail критерием остановки не служит.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from . import backend
from .llm import extract_json, image_part, text_part

PROMPTS = Path(__file__).resolve().parents[3] / "prompts"   # skills/presentation_plugin/prompts

VISUAL_CLASSES = ["clipped", "overlap", "broken_number", "unreadable", "empty", "inconsistent", "placeholder"]
CONTENT_CLASSES = ["wrong_number", "misattributed", "false_absence", "overstated", "invented", "missing_key_point",
                   "title_not_conclusion", "jargon", "duplicate"]
FACTUAL = {"wrong_number", "misattributed", "false_absence", "overstated", "missing_key_point"}
SEVERITIES = ["blocker", "major", "minor"]
PASS_SEVERITIES = {"blocker", "major"}
MAX_PER_REVIEWER = 12
MAX_SOURCE_CHARS = 400_000

ALIASES = {
    "clip": "clipped", "clipping": "clipped", "overflow": "clipped", "cut": "clipped", "cut_off": "clipped", "truncated": "clipped",
    "overlapping": "overlap", "collision": "overlap", "bleed": "overlap",
    "number_break": "broken_number", "wrap_number": "broken_number", "broken_numbers": "broken_number", "split_number": "broken_number",
    "legibility": "unreadable", "small_text": "unreadable", "contrast": "unreadable", "illegible": "unreadable",
    "blank": "empty", "empty_space": "empty", "whitespace": "empty", "sparse": "empty",
    "inconsistency": "inconsistent", "consistency": "inconsistent", "misaligned": "inconsistent", "alignment": "inconsistent",
    "placeholders": "placeholder", "stub": "placeholder",
    "wrong_value": "wrong_number", "number": "wrong_number", "incorrect_number": "wrong_number", "factual_error": "wrong_number",
    "attribution": "misattributed", "misattribution": "misattributed",
    "no_data": "false_absence", "false_no_data": "false_absence",
    "missing_fact": "missing_key_point", "missing_key_fact": "missing_key_point", "omission": "missing_key_point",
    "missing": "missing_key_point", "overclaim": "overstated", "overstatement": "overstated",
    "hidden_contradiction": "overstated", "contradiction_hidden": "overstated", "contradiction": "overstated",
    "fabricated": "invented", "made_up": "invented", "hallucination": "invented", "unsupported": "invented",
    "wrong_derived": "wrong_number", "rounding": "wrong_number", "rounded": "wrong_number",
    "title_topic": "title_not_conclusion", "topic_title": "title_not_conclusion", "topic": "title_not_conclusion",
    "title": "title_not_conclusion", "terminology": "jargon", "abbreviation": "jargon", "repetition": "duplicate",
    "repeat": "duplicate", "redundant": "duplicate",
}

FALLBACK_VISUAL = """Ты — строгий рецензент вёрстки деловых презентаций. Ты не делал эту колоду: оценивай то, что действительно
видно на слайдах, а не то, что задумано. Смотри каждый слайд и сравнивай слайды между собой.
Ищи только видимые дефекты:
- clipped — текст обрезан или вылезает за блок/край слайда (проверь первым: самый частый дефект);
- overlap — элементы наезжают друг на друга, подпись или источник сталкивается с контентом;
- broken_number — число оторвано от единицы или разорвано переносом («18» на одной строке, «млн» на другой; «35-/40%»);
- unreadable — мелкий или низкоконтрастный текст, тесная таблица, нечитаемые подписи графика;
- empty — пустой или почти пустой слайд, большая пустая область, перекошенный баланс;
- inconsistent — заголовки на разной высоте, разный стиль одинаковых элементов, разнобой форматов чисел;
- placeholder — заглушки: COMPANY, TODO, lorem, [вставить], «Untitled».
Не оценивай содержание, стиль текста и выбор фактов. severity: blocker — слайд нельзя показывать; major — заметно
портит слайд; minor — мелочь."""

FALLBACK_CONTENT = """Ты — рецензент содержания деловой презентации. Сверяй слайды и заметки с источником.
Сообщай только:
- wrong_number — число на слайде не совпадает с источником;
- misattributed — число или факт приписан не тому объекту, году, сценарию;
- false_absence — слайд утверждает, что данных нет, а в источнике они есть;
- overstated — прогноз или оценка поданы как установленный факт, утверждение категоричнее источника, скрыто противоречие источника;
- invented — исполнитель, срок или факт, которых нет в источнике (quote не нужна);
- missing_key_point — пропущен факт, без которого аудитория не примет решение по запросу;
- title_not_conclusion — заголовок называет тему, а не вывод;
- jargon — непонятные аудитории термины, сокращения без расшифровки, латиница без нужды;
- duplicate — одна мысль повторяется на разных слайдах.
Для wrong_number, misattributed, false_absence, overstated, missing_key_point обязательно приведи дословную цитату из источника
(поле quote, копируй символ в символ, 1–2 предложения). Без цитаты замечание будет отброшено.
Не предлагай добавлять текст на слайд, если можно убрать в заметки; не придирайся к вёрстке."""

FORMAT_VISUAL = """
Формат ответа (обязателен): только JSON без пояснений:
{"issues": [{"slide": <номер>, "kind": "clipped|overlap|broken_number|unreadable|empty|inconsistent|placeholder",
 "severity": "blocker|major|minor", "description": "<что видно и где>", "suggested_fix": "<конкретное действие>"}]}
Если дефектов нет — {"issues": []}."""

FORMAT_CONTENT = """
Формат ответа (обязателен): только JSON без пояснений:
{"issues": [{"slide": <номер, 0 — вся колода>, "kind": "wrong_number|misattributed|false_absence|overstated|invented|missing_key_point|title_not_conclusion|jargon|duplicate",
 "severity": "blocker|major|minor", "element": "<поле слайда>", "description": "<что не так>", "suggested_fix": "<конкретное действие>",
 "quote": "<дословная цитата из источника; для invented, title_not_conclusion, jargon, duplicate — пустая строка>"}]}
Если замечаний нет — {"issues": []}."""


# ---------------------------------------------------------------- цитаты

_QUOTES = str.maketrans({"«": '"', "»": '"', "„": '"', "“": '"', "”": '"', "‟": '"', "‘": "'", "’": "'", "‚": "'", "`": "'",
                         "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-",
                         "\u00a0": " ", "\u202f": " ", "\u2009": " ", "\u2007": " ", "\u2002": " ", "\u2003": " ",
                         "ё": "е", "Ё": "Е", "\u00ad": None, "*": None, "_": None, "#": None, "|": " "})


def normalize(text: str) -> str:
    t = str(text or "").translate(_QUOTES)
    t = re.sub(r"\[стр\. \d+\]", " ", t)
    t = t.replace("…", "...")
    t = re.sub(r"\s+", " ", t).strip().lower()
    t = re.sub(r"(?<=\d) (?=\d)", "", t)        # «1 200» = «1200»
    t = re.sub(r" ?- ?", "-", t)                  # пробелы вокруг тире
    return t


MIN_FRAGMENT_WORDS = 3
_GLUE = re.compile(r"\[\s*\.{3}\s*\]|\.{3}")   # после normalize «…» уже «...»


def _trim(t: str) -> str:
    return t.strip(" .,;:\"'()[]")


def quote_fragments(quote: str) -> list:
    """Цитата, склеенная через «…» или «...», по нормализованным фрагментам (пустые отброшены). Без склейки — один фрагмент."""
    return [f for f in (_trim(p) for p in _GLUE.split(normalize(quote))) if f]


def verify_quote(quote: str, source_norm: str, min_len: int = 10) -> bool:
    """Цитата подтверждена источником (source_norm = normalize(источник)).

    Цитата целиком дословно (после нормализации) есть в источнике — подтверждена. Иначе она должна быть склейкой через «…»/«...»:
    тогда каждый фрагмент из ≥ 3 слов обязан дословно встречаться в источнике, и хотя бы один такой фрагмент должен быть.
    Склейка из одних коротких фрагментов (< 3 слов) проверяется строже: в источнике должны быть все её фрагменты."""
    whole = _trim(normalize(quote))
    if len(whole) < min_len:
        return False
    if whole in source_norm:
        return True
    frags = quote_fragments(quote)
    if len(frags) < 2:
        return False
    long = [f for f in frags if len(f.split()) >= MIN_FRAGMENT_WORDS]
    return all(f in source_norm for f in (long or frags))


# ---------------------------------------------------------------- разбор ответа

def _norm_class(c: str, allowed) -> str | None:
    c = re.sub(r"[\s-]+", "_", str(c or "").strip().lower())
    c = ALIASES.get(c, c)
    return c if c in allowed else None


def parse_issues(obj) -> list:
    """Снисходительный разбор: принимает {"issues": [...]}, список, разные имена полей."""
    if isinstance(obj, dict):
        arr = obj.get("issues")
        if arr is None:
            arr = obj.get("findings") or obj.get("problems") or []
    elif isinstance(obj, list):
        arr = obj
    else:
        raise ValueError("ожидался объект с issues")
    if not isinstance(arr, list):
        raise ValueError("issues должен быть массивом")
    out = []
    for it in arr:
        if not isinstance(it, dict):
            continue
        slide = it.get("slide", it.get("n", it.get("slide_number", 0)))
        try:
            slide = int(re.sub(r"\D", "", str(slide)) or 0)
        except ValueError:
            slide = 0
        out.append({
            "slide": slide,
            "class": str(it.get("class") or it.get("kind") or it.get("type") or it.get("category") or ""),
            "severity": str(it.get("severity") or it.get("level") or "").lower().strip(),
            "element": str(it.get("element") or it.get("where") or ""),
            "description": str(it.get("description") or it.get("problem") or it.get("issue") or it.get("msg") or ""),
            "fix": str(it.get("fix") or it.get("suggested_fix") or it.get("suggestion") or ""),
            "quote": str(it.get("quote") or it.get("evidence") or it.get("source_quote") or ""),
        })
    return out


NO_CONCLUSION_LAYOUTS = {"title", "section", "agenda"}  # у титула и разделителей заголовок-тема — норма


def filter_issues(issues: list, kind: str, n_slides: int, source_norm: str = "", layouts: list | None = None) -> tuple:
    """-> (kept, dropped). kind: visual | content. layouts — макеты слайдов по порядку (для фильтра заголовков-тем)."""
    allowed = VISUAL_CLASSES if kind == "visual" else CONTENT_CLASSES
    kept, dropped, seen = [], [], set()
    for it in issues:
        cls = _norm_class(it["class"], allowed)
        sev = it["severity"] if it["severity"] in SEVERITIES else "minor"
        reason = None
        if cls is None:
            reason = f"класс «{it['class']}» вне списка"
        elif sev not in PASS_SEVERITIES:
            reason = f"severity {sev}"
        elif not 0 <= it["slide"] <= n_slides:
            reason = f"нет слайда {it['slide']}"
        elif cls == "title_not_conclusion" and layouts and 1 <= it["slide"] <= len(layouts) \
                and layouts[it["slide"] - 1] in NO_CONCLUSION_LAYOUTS:
            reason = f"заголовок-тема допустим на макете {layouts[it['slide'] - 1]}"
        elif kind == "content" and cls in FACTUAL:
            if not it["quote"].strip():
                reason = "нет цитаты из источника"
            elif not verify_quote(it["quote"], source_norm):
                reason = "цитата не найдена в источнике"
        key = (it["slide"], cls, normalize(it["description"])[:60])
        if reason is None and key in seen:
            reason = "дубль"
        x = dict(it, **{"class": cls or it["class"], "severity": sev, "reviewer": kind})
        if reason:
            dropped.append(dict(x, reason=reason))
        else:
            seen.add(key)
            kept.append(x)
    order = {"blocker": 0, "major": 1}
    kept.sort(key=lambda x: (order.get(x["severity"], 2), x["slide"]))
    if len(kept) > MAX_PER_REVIEWER:
        dropped += [dict(x, reason="сверх лимита замечаний") for x in kept[MAX_PER_REVIEWER:]]
        kept = kept[:MAX_PER_REVIEWER]
    return kept, dropped


def format_issues(kept: list) -> str:
    lines = []
    for i in kept:
        where = f"сл.{i['slide']}" if i["slide"] else "колода"
        el = f" · {i['element']}" if i.get("element") else ""
        s = f"[{i['severity']}] {where} · {i['class']}{el}: {i['description']}"
        if i.get("fix"):
            s += f" → {i['fix']}"
        if i.get("quote") and i["class"] in FACTUAL:
            s += f" (источник: «{i['quote'][:300]}»)"
        lines.append(s)
    return "\n".join(lines)


# ---------------------------------------------------------------- промпты

def load_prompt(name: str, fallback: str, fmt: str, log=None) -> str:
    """Промпт из prompts/<name> (в нём уже есть формат ответа) или встроенная заглушка + формат."""
    f = PROMPTS / name
    if f.is_file():
        return f.read_text(encoding="utf-8")
    if log:
        log(f"ВНИМАНИЕ: нет {f} — используется встроенная заглушка промпта рецензента")
    return fallback + "\n" + fmt


def _fill(prompt: str, values: dict) -> tuple:
    """Подставляет {{ключ}}; -> (текст, использованные ключи)."""
    used = set()

    def rep(m):
        k = m.group(1).strip()
        if k in values:
            used.add(k)
            return values[k]
        return m.group(0)
    return re.sub(r"\{\{\s*([\w.-]+)\s*\}\}", rep, prompt), used


# ---------------------------------------------------------------- вызовы

class RefusalError(RuntimeError):
    """Модель ответила отказом (HTTP 200, stop_reason refusal / content_filter): повторять ей бессмысленно."""


def _ask_json(gw, model, system, parts, effort, stage, tries=2) -> tuple:
    """-> (obj | None, raw_text, error). Повтор при невалидном JSON в том же свежем контексте."""
    history = [{"role": "user", "content": parts}]
    text, err = "", ""
    for k in range(tries):
        t = gw.complete(model, system, history, tools=None, effort=effort, max_tokens=32000, stage=f"{stage}#{k + 1}")
        if t.get("refusal"):
            raise RefusalError(f"[{stage}] {model}: отказ модели (refusal / content_filter)")
        text = t["text"]
        try:
            obj = extract_json(text)
            parse_issues(obj)
            return obj, text, ""
        except (ValueError, json.JSONDecodeError) as e:
            err = str(e)
            history += [t["assistant"], {"role": "user", "content": [text_part(
                f"Ответ не разобран ({err}). Верни только JSON по формату из инструкции, без пояснений.")]}]
    return None, text, err


def review_visual(gw, model, deck_dir, pngs, deck, request="", effort=None, log=None) -> dict:
    sysp = load_prompt("review_visual.md", FALLBACK_VISUAL, FORMAT_VISUAL, log)
    deck_txt = backend.deck_json_text(deck, drop_notes=True)
    sysp, used = _fill(sysp, {"deck": deck_txt, "deck_json": deck_txt, "request": request, "slides": str(len(pngs))})
    parts = [text_part(f"Колода из {len(deck.get('slides') or [])} слайдов. Ниже PNG каждого слайда (1280x720) в порядке номеров.")]
    for k, p in enumerate(pngs, 1):
        parts += [text_part(f"Слайд {k}:"), image_part(p)]
    if "deck" not in used and "deck_json" not in used:
        parts.append(text_part("deck.json (для справки: какие поля и тексты задуманы; судить по картинкам):\n" + deck_txt))
    obj, raw, err = _ask_json(gw, model, sysp, parts, effort, "review_visual")
    return {"obj": obj, "raw": raw, "error": err}


def review_content(gw, model, deck, source_text, request="", effort=None, log=None) -> dict:
    sysp = load_prompt("review_content.md", FALLBACK_CONTENT, FORMAT_CONTENT, log)
    deck_txt = backend.deck_json_text(deck)
    src = source_text[:MAX_SOURCE_CHARS]
    sysp, used = _fill(sysp, {"deck": deck_txt, "deck_json": deck_txt, "source": src, "request": request,
                              "slides": str(len(deck.get("slides") or []))})
    parts = []
    if request and "request" not in used:
        parts.append(text_part(f"Запрос, под который делалась колода: {request}"))
    if "source" not in used:
        cut = " (обрезан)" if len(source_text) > MAX_SOURCE_CHARS else ""
        parts.append(text_part(f"Источник{cut}:\n<<<ИСТОЧНИК\n{src}\nИСТОЧНИК>>>"))
    if "deck" not in used and "deck_json" not in used:
        parts.append(text_part("deck.json (слайды и заметки):\n" + deck_txt))
    obj, raw, err = _ask_json(gw, model, sysp, parts or [text_part("Проверь колоду.")], effort, "review_content")
    return {"obj": obj, "raw": raw, "error": err}


def is_policy_refusal(e: Exception) -> bool:
    """Отказ провайдера по фильтру содержания (не ошибка формата и не сеть): повторять той же моделью бессмысленно."""
    if isinstance(e, RefusalError):
        return True
    s = str(e)
    return ("ContentPolicy" in s or "content_policy" in s or "flagged as potentially violating" in s
            or "content management policy" in s or ("SAFETY" in s and "finish" in s.lower()))


FALLBACK_REVIEWERS = ["gemini/gemini-4-argon", "anthropic/claude-opus-5-5", "openai/gpt-6.1-sol"]


def fallback_reviewer(model: str, author: str | None = None) -> str:
    """Запасной рецензент: семейство не совпадает ни с отказавшим рецензентом, ни (по возможности) с автором колоды."""
    from .llm import family
    bad = {family(model)} | ({family(author)} if author else set())
    for m in FALLBACK_REVIEWERS:
        if family(m) not in bad:
            return m
    return next(m for m in FALLBACK_REVIEWERS if family(m) != family(model))


def run_reviews(gw, model, deck_dir, source_text, request, round_no, out_dir, effort=None, log=None, author=None) -> dict:
    """Рендер всех слайдов + два рецензента параллельно. -> {kept, dropped, errors, files, cost}."""
    deck_dir = Path(deck_dir)
    out_dir = Path(out_dir)
    deck = backend.load_deck(deck_dir)
    n = len(deck.get("slides") or [])
    t0, c0 = time.time(), gw.totals["cost"]
    results, errors, notes = {}, [], []
    rdir = out_dir / "renders" / f"review-{round_no}"
    try:
        pngs = backend.render(deck_dir, None, "full", rdir)["pngs"]
    except Exception as e:  # noqa: BLE001
        pngs = []
        errors.append(f"рендер для визуального рецензента не удался: {e}")

    def call(kind, m, eff):
        if kind == "visual":
            return review_visual(gw, m, deck_dir, pngs, deck, request, eff, log)
        return review_content(gw, m, deck, source_text, request, eff, log)

    def run(kind):
        try:
            results[kind] = call(kind, model, effort)
        except Exception as e:  # noqa: BLE001
            results[kind] = {"obj": None, "raw": "", "error": f"{type(e).__name__}: {e}"}
            if is_policy_refusal(e):
                alt = fallback_reviewer(model, author)
                msg = f"{kind}: {model} отклонил запрос фильтром содержания — рецензирует {alt}"
                notes.append(msg)
                if log:
                    log(msg)
                try:
                    results[kind] = dict(call(kind, alt, None), model=alt)
                except Exception as e2:  # noqa: BLE001
                    results[kind] = {"obj": None, "raw": "", "error": f"{type(e).__name__}: {e}; запасной {alt}: {type(e2).__name__}: {e2}"}

    kinds = (["visual"] if pngs else []) + (["content"] if source_text else [])
    threads = [threading.Thread(target=run, args=(k,)) for k in kinds]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    src_norm = normalize(source_text) if source_text else ""
    kept, dropped = [], []
    for kind in kinds:
        r = results.get(kind) or {}
        if r.get("obj") is None:
            errors.append(f"{kind}: {r.get('error') or 'нет ответа'}")
            continue
        layouts = [s.get("layout") if isinstance(s, dict) else None for s in deck.get("slides") or []]
        k, d = filter_issues(parse_issues(r["obj"]), kind, n, src_norm, layouts)
        kept += k
        dropped += d
    order = {"blocker": 0, "major": 1}
    kept.sort(key=lambda x: (order.get(x["severity"], 2), x["slide"], x["reviewer"]))
    rec = {"round": round_no, "model": model, "kept": kept, "dropped": dropped, "errors": errors, "notes": notes,
           "raw": {k: (v or {}).get("raw", "") for k, v in results.items()},
           "cost": round(gw.totals["cost"] - c0, 4), "seconds": round(time.time() - t0, 1)}
    (out_dir / f"review-{round_no}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec
