"""Редакторские нормы деловой презентации, проверяемые кодом (guide/style.md, разделы 1–7).

  style_issues(deck)  -> [Issue]   замечания по слайдам и колоде в целом
  style_metrics(deck) -> dict      числа для сравнения колод (заголовки, объём, телеграф, латиница, числа, заметки)

Уровни: error — только явный брак (заглушки вроде [уточнить], COMPANY, пустые пункты);
стиль — warn (нужно исправить или осознанно оставить) и info (подсказка).
Нормы общие для любой деловой колоды: ни фактов, ни слов конкретного документа здесь нет.
Модуль использует только стандартную библиотеку.
"""
from __future__ import annotations

import re
import statistics

# ---------- пороги (то, что можно подкрутить, собрано здесь) ----------

TITLE_GOAL = 50          # знаков: цель — одна строка
TITLE_HARD = 60          # знаков: жёсткий предел (guide/style.md, раздел 2)
TITLE_WORDS_MAX = 9
WORDS_PER_SLIDE = 70
WORDS_PER_TABLE_SLIDE = 90
WORDS_MEDIAN = 65
BULLET_WORDS_MAX = 22
BULLETS_MAX = 6          # вместе с подпунктами
LATIN_PER100 = 2.0
ABBR_BASE = 7            # разных сокращений на колоду из ≤12 слайдов
NUMBERS_PER_SLIDE = 8
NOTES_WORDS_MAX = 70
NOTES_WORDS_MIN = 25
NOTES_RATIO_MAX = 1.3
FULL_SENTENCE_WARN = 65  # % пунктов-предложений
FULL_SENTENCE_INFO = 80

NO_TITLE_RULES = ("title", "section")           # заголовок — название, а не вывод
NO_KICKER = ("title", "section", "closing", "agenda", "quote")
FACT_LAYOUTS_NO_SOURCE = ("title", "section", "closing", "quote", "agenda")

WORD = re.compile(r"[0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё\-‑'’.,%&]*")
LATIN = re.compile(r"[A-Za-z]")
NUMTOK = re.compile(r"(?<![\wА-Яа-яЁё.,])(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)")
RANGE_JOIN = re.compile(r"^(?:[–—\-]|до)$")
DATE_RU = re.compile(r"\b\d{1,2}\s+(?:январ|феврал|март|апрел|ма[яй]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-я]*(?:\s+\d{4})?", re.I)
FRACTION = re.compile(r"(?<![\w.,])\d{1,3}/\d{1,3}(?![\w.,])")  # «24/7», «1/3» — одно выражение
ABBR = re.compile(r"(?<![\wА-Яа-яЁё])([A-ZА-ЯЁ][A-ZА-ЯЁ&]{1,}[0-9]?|[A-Z]{1,}-?\d+(?:-\d+)?)(?![\wА-Яа-яЁё])")
ROMAN = re.compile(r"^[IVXLC]+$")
KNOWN_ABBR = {"РФ", "США", "ЕС", "ООН", "ВВП", "НДС", "ИТ", "IT", "ООО", "ПАО", "АО", "ОАО", "ЗАО", "ИП", "ГОСТ", "СНГ", "НДФЛ", "ЦБ", "СМИ",
              "ФИО", "КПЭ", "HR", "PR", "OK", "ОК", "ДА", "НЕТ", "ТЗ", "РК", "АЭС", "ГЭС", "ТЭС", "КНР", "ЖКХ"}
TERMINAL = re.compile(r"[.!?…»)]\s*$")
TELEGRAPH = re.compile(r"^[^.!?]{1,60}(\s[—–]\s|:\s|:$)")
SHORTHAND = re.compile(r"(?<![\w])[><≥≤~≈×]|(?<=\d)\s?×|\b\d+\s?\+(?![\d\w])")
THOUSANDS = re.compile(r"(?<![\d.,\-‑/\w])(\d{4,})(?![\d.,]?\d)(?![\wА-Яа-яЁё]*[\-‑]\d)")
DECIMAL_POINT = re.compile(r"(?<![\w.])\d{1,3}\.\d{1,3}(?![\d.])")
HYPHEN_RANGE = re.compile(r"(?<![\w\-‑./№])(\d+(?:[.,]\d+)?)\s?-\s?(\d+(?:[.,]\d+)?)(?![\w\-‑])")
SPACED_HYPHEN = re.compile(r"(?<=[\wА-Яа-яЁё)»]) - (?=[\wА-Яа-яЁё(«])")
TIGHT_DASH = re.compile(r"(?<=[А-Яа-яЁёA-Za-z])—(?=[А-Яа-яЁёA-Za-z0-9])|(?<=\d)—(?=[А-Яа-яЁёA-Za-z])")
PERCENT_SPACE = re.compile(r"\d[ \u00a0]%")
PRECISE = re.compile(r"(?<![\w.,])(\d{1,3}(?:[ \u00a0]\d{3})*),(\d+)")
BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)
SENT_SPLIT = re.compile(r"(?<=[.!?…])\s+(?=[А-ЯЁA-Z«\"“0-9])")
PLACEHOLDER = re.compile(
    r"lorem ipsum|\bTODO\b|\bTBD\b|\bTBC\b|\bFIXME\b|\bXXX+\b|"
    r"\[\s*(?:уточнить|вставить|заполнить|указать|проверить|нет данных|to confirm|tbc|todo|фио|название|дата|ссылка)[^\]]*\]|"
    r"\{\{[^}]*\}\}|<(?:название|имя|компания|дата|вставьте)[^>]*>", re.I)
COMPANY_STUB = re.compile(r"\bCOMPANY\b")
NOTES_META = re.compile(r"ответ сразу|начните с|оговорка\s*:|важно\s*:|скажите|подчеркните|расскажите|см\.\s*(?:слайд|сл\b)|на этом слайде|слайд\s+\d+|\bсл\.\s*\d+", re.I)

JARGON = [  # (регэксп, как писать)
    (r"шоустоппер", "фактор, который может остановить проект"),
    (r"митигац|митигир", "как снизить риск"),
    (r"хедж", "страхование цены"),
    (r"драйвер", "причина, источник роста"),
    (r"(?<![а-я])кейс", "пример"),
    (r"инсайт", "вывод"),
    (r"апсайд", "потенциал роста"),
    (r"даунсайд", "возможное снижение"),
    (r"дедлайн", "срок"),
    (r"стейкхолдер", "заинтересованные стороны"),
    (r"бенчмарк", "сравнение с эталоном"),
    (r"пайплайн|(?<![a-z])pipeline", "очередь проектов"),
    (r"трекшн", "результаты на старте"),
    (r"go[/\- ]?no[/\- ]?go|(?<![а-я])гейт", "условие перехода к следующему этапу"),
    (r"in[\- ]situ|run[\- ]rate", "своими словами по-русски"),
    (r"executive summary", "краткое изложение"),
    (r"(?<![a-z])r&d(?![a-z])", "исследования, испытания"),
    (r"скоуп", "границы работ"),
    (r"фидбэк|фидбек", "обратная связь"),
]
JARGON_INFO = [(r"опцион", "право участвовать позже (если не о финансовом инструменте)")]
OFFICIALESE = ["в рамках", "осуществлени", "является", "являются", "данный", "данная", "данное", "данного", "данному", "по причине того",
               "в целях", "с целью", "на предмет", "посредством", "в связи с тем, что", "ввиду того"]
CURRENCY = {  # валюта → способы записи
    "USD": [r"\$", r"долл", r"\bUSD\b"],
    "RUB": [r"₽", r"руб", r"\bRUB\b"],
    "EUR": [r"€", r"евро", r"\bEUR\b"],
}


# ---------- вспомогательное ----------

def _s(v) -> str:
    return "" if v is None else str(v)


def strip_md(s) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"\1", _s(s), flags=re.S)


def words(s) -> list:
    return WORD.findall(strip_md(s))


def _med(xs):
    return round(statistics.median(xs), 1) if xs else 0


def _mean(xs):
    return round(sum(xs) / len(xs), 1) if xs else 0


def _pct(a, b):
    return round(100 * a / b) if b else 0


def _issue(slide: int, level: str, code: str, element: str, msg: str) -> dict:
    return {"slide": slide, "level": level, "code": code, "element": element, "msg": msg}


def count_numbers(text: str) -> list:
    """Числа в тексте без годов; диапазон «5–7» и число с тысячами «2 247» — одно число."""
    t = DATE_RU.sub(lambda m: " " * len(m.group(0)), FRACTION.sub(lambda m: " " * len(m.group(0)), strip_md(text)))
    toks = [(m.start(), m.end(), m.group(0)) for m in NUMTOK.finditer(t)]
    out, i = [], 0
    while i < len(toks):
        a, b, raw = toks[i]
        j = i
        while j + 1 < len(toks) and RANGE_JOIN.match(t[toks[j][1]:toks[j + 1][0]].strip() or "?") and toks[j + 1][0] - toks[j][1] <= 4:
            j += 1
        digits = re.sub(r"\D", "", raw)
        is_year = j == i and "," not in raw and "." not in raw and len(digits) == 4 and 1900 <= int(digits) <= 2100 and " " not in raw
        # «1.» в начале строки — номер пункта, не число
        is_ordinal = j == i and a == 0 and re.match(r"^\d{1,2}\s*[.)]\s", t) is not None
        if not is_year and not is_ordinal:
            out.append(t[a:toks[j][1]])
        i = j + 1
    return out


def _walk_strings(v, path=""):
    """Все строки слайда с путями (для заглушек): поля, вложенные списки и словари."""
    if isinstance(v, dict):
        for k, x in v.items():
            yield from _walk_strings(x, f"{path}.{k}" if path else str(k))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from _walk_strings(x, f"{path}[{i}]")
    elif isinstance(v, str):
        yield path, v


# ---------- разбор слайда на роли ----------

def slide_items(s: dict) -> list:
    """Видимые тексты слайда: [{'el': 'bullets[2]', 'text': …, 'kind': …}]. Без notes и source."""
    out: list = []

    def add(el, text, kind):
        t = _s(text).strip()
        if t:
            out.append({"el": el, "text": t, "kind": kind})

    for k, kind in (("kicker", "kicker"), ("title", "title"), ("subtitle", "subtitle"), ("quote", "quote"), ("author", "other"), ("role", "other"),
                    ("caption", "other"), ("date", "other"), ("number", "other")):
        add(k, s.get(k), kind)
    add("takeaway", s.get("takeaway"), "prose")

    def bl(arr, base):
        if not isinstance(arr, list):
            return
        for i, b in enumerate(arr):
            if isinstance(b, dict):
                add(f"{base}[{i}]", b.get("text"), "bullet")
                for j, x in enumerate(b.get("sub") or []):
                    add(f"{base}[{i}].sub[{j}]", x, "bullet")
            else:
                add(f"{base}[{i}]", b, "bullet")

    bl(s.get("bullets"), "bullets")
    bl(s.get("items"), "items")
    for side in ("left", "right"):
        c = s.get(side)
        if isinstance(c, dict):
            add(f"{side}.heading", c.get("heading"), "other")
            add(f"{side}.text", c.get("text"), "prose")
            bl(c.get("bullets"), f"{side}.bullets")
    for i, m in enumerate(s.get("metrics") or []):
        if isinstance(m, dict):
            add(f"metrics[{i}].value", m.get("value"), "value")
            add(f"metrics[{i}].label", m.get("label"), "label")
            add(f"metrics[{i}].delta", m.get("delta"), "label")
    for i, c in enumerate(s.get("cards") or []):
        if isinstance(c, dict):
            add(f"cards[{i}].value", c.get("value"), "value")
            add(f"cards[{i}].heading", c.get("heading"), "label")
            add(f"cards[{i}].text", c.get("text"), "prose")
            bl(c.get("bullets"), f"cards[{i}].bullets")
    for i, st in enumerate(s.get("steps") or []):
        if isinstance(st, dict):
            add(f"steps[{i}].label", st.get("label"), "label")
            add(f"steps[{i}].title", st.get("title"), "label")
            add(f"steps[{i}].text", st.get("text"), "prose")
    for j, c in enumerate(s.get("columns") or []):
        add(f"columns[{j}]", c, "cell")
    for i, r in enumerate(s.get("rows") or []):
        if isinstance(r, list):
            for j, c in enumerate(r):
                add(f"rows[{i}][{j}]", c, "cell")
    ch = s.get("chart")
    if isinstance(ch, dict):
        for i, c in enumerate(ch.get("categories") or []):
            add(f"chart.categories[{i}]", c, "chart")
        for i, x in enumerate(ch.get("series") or []):
            if isinstance(x, dict):
                add(f"chart.series[{i}].name", x.get("name"), "chart")
        add("chart.unit", ch.get("unit"), "chart")
    for i, c in enumerate(s.get("contacts") or []):
        add(f"contacts[{i}]", c, "other")
    return out


def _slide_words(items: list) -> int:
    return sum(len(words(it["text"])) for it in items)


def _is_prose(it: dict) -> bool:
    return it["kind"] in ("bullet", "prose")


def _telegraph(text: str) -> bool:
    t = strip_md(text).strip()
    return bool(TELEGRAPH.search(t)) and not TERMINAL.search(t)


def _abbrs(text: str) -> list:
    out = []
    for a in ABBR.findall(text):
        if ROMAN.match(a) or a in KNOWN_ABBR or re.fullmatch(r"[А-ЯЁ]{6,}", a):
            continue
        out.append(a)
    return out


# ---------- метрики ----------

def style_metrics(deck: dict) -> dict:
    slides = [s for s in (deck.get("slides") or []) if isinstance(s, dict)]
    m: dict = {"slides": len(slides)}
    if not slides:
        return m
    its = [slide_items(s) for s in slides]
    per = [_slide_words(x) for x in its]
    m["words_total"] = sum(per)
    m["words_per_slide_median"] = _med(per)
    m["words_per_slide_max"] = max(per)
    m["slides_over_70_words"] = sum(w > WORDS_PER_SLIDE for w in per)
    titles = [strip_md(s.get("title")) for s in slides if s.get("title")]
    content_titles = [strip_md(s.get("title")) for s in slides if s.get("title") and s.get("layout") not in NO_TITLE_RULES + ("closing",)]
    m["title_chars_mean"] = _mean([len(t) for t in titles])
    m["title_chars_max"] = max((len(t) for t in titles), default=0)
    m["title_words_mean"] = _mean([len(words(t)) for t in titles])
    m["titles_over_50_pct"] = _pct(sum(len(t) > TITLE_GOAL for t in content_titles), len(content_titles))
    m["titles_over_60"] = sum(len(t) > TITLE_HARD for t in titles)
    nums = [len(count_numbers(t)) for t in content_titles]
    m["numbers_in_titles_mean"] = _mean(nums)
    m["titles_with_2plus_numbers_pct"] = _pct(sum(n >= 2 for n in nums), len(content_titles))
    m["titles_two_clause_pct"] = _pct(sum(bool(re.search(r";|, но |, однако |: .*,", t)) for t in content_titles), len(content_titles))
    m["titles_with_latin_pct"] = _pct(sum(bool(LATIN.search(t)) for t in content_titles), len(content_titles))

    prose = [it["text"] for x in its for it in x if _is_prose(it)]
    pw = [len(words(u)) for u in prose]
    m["bullets_n"] = len(prose)
    m["bullet_words_mean"] = _mean(pw)
    m["bullet_words_max"] = max(pw, default=0)
    m["bullets_full_sentence_pct"] = _pct(sum(bool(TERMINAL.search(strip_md(u))) for u in prose), len(prose))
    m["bullets_telegraphic_pct"] = _pct(sum(_telegraph(u) for u in prose), len(prose))
    sents = [z for u in prose if TERMINAL.search(strip_md(u)) for z in SENT_SPLIT.split(strip_md(u)) if len(words(z)) >= 2]
    m["sentence_words_mean"] = _mean([len(words(z)) for z in sents])

    all_text = " \n".join(it["text"] for x in its for it in x)
    ws = words(all_text)
    n = max(1, len(ws))
    lat = [w.strip(".,") for w in ws if LATIN.search(w)]
    m["latin_words_per100"] = round(100 * len(lat) / n, 1)
    m["latin_unique"] = sorted(set(lat))
    body_text = " \n".join(it["text"] for x in its for it in x if it["kind"] != "kicker")
    ab = _abbrs(body_text)
    m["abbr_unique_n"] = len(set(ab))
    m["abbr_unique"] = sorted(set(ab))
    notes_text = " ".join(_s(s.get("notes")) for s in slides)
    m["abbr_not_expanded"] = sorted(a for a in set(ab) if not re.search(r"\(" + re.escape(a) + r"\)", all_text + " " + notes_text))
    low = all_text.lower()
    jar = {}
    for rx, _ in JARGON:
        c = len(re.findall(rx, low))
        if c:
            jar[rx] = c
    m["jargon_hits"] = sum(jar.values())
    m["shorthand_symbols"] = sum(len(SHORTHAND.findall(strip_md(it["text"]))) for x in its for it in x if it["kind"] not in ("cell", "chart"))
    txt_nc = " \n".join(it["text"] for x in its for it in x if it["kind"] != "chart")
    m["thousands_without_space"] = len(_thousands(txt_nc))
    m["decimal_point"] = len(_decimal_points(txt_nc))
    m["hyphen_ranges"] = len(_hyphen_ranges(txt_nc))
    forms = _currency_forms(all_text)
    m["currency_forms"] = {k: v for k, v in forms.items() if v}
    numbers_per = [len(count_numbers(" \n".join(it["text"] for it in x if it["kind"] != "chart"))) for x in its]
    m["numbers_total"] = sum(numbers_per)
    m["numbers_per_slide_max"] = max(numbers_per)
    content = [s for s in slides if s.get("layout") not in ("title", "section")]
    m["numbers_per_content_slide"] = _mean([c for c, s in zip(numbers_per, slides) if s.get("layout") not in ("title", "section")])
    kick = [s for s in slides if s.get("layout") not in NO_KICKER]
    ks = [strip_md(s.get("kicker")) for s in kick if s.get("kicker")]
    m["kicker_pct"] = _pct(len(ks), len(kick))
    m["kicker_words_mean"] = _mean([len(words(k)) for k in ks])
    m["kicker_with_numbers"] = sum(bool(re.search(r"\d", re.sub(r"\b(1[89]|20)\d\d\b", "", k))) for k in ks)
    lays = [_s(s.get("layout")) for s in slides]
    m["layouts_unique"] = len(set(lays))
    m["layouts"] = {k: lays.count(k) for k in sorted(set(lays))}
    m["bullets_layouts"] = lays.count("bullets")
    m["max_same_layout_run"] = _max_run(lays)
    nw = [len(words(s.get("notes"))) for s in slides]
    m["notes_words_mean"] = _mean(nw)
    m["notes_words_max"] = max(nw)
    m["slides_without_notes"] = sum(1 for s in slides if not _s(s.get("notes")).strip())
    m["notes_to_slide_ratio"] = round(sum(nw) / max(1, sum(per)), 2)
    nsent = [z for s in slides for z in SENT_SPLIT.split(_s(s.get("notes")).strip()) if len(words(z)) >= 2]
    m["notes_sentence_words_mean"] = _mean([len(words(z)) for z in nsent])
    m["source_pct_content"] = _pct(sum(bool(_s(s.get("source")).strip()) for s in content), len(content))
    m["source_prefix_in_text"] = sum(bool(re.match(r"^\s*(источник|источники|source)\s*:", _s(s.get("source")), re.I)) for s in slides)
    m["placeholders"] = sum(len(PLACEHOLDER.findall(v)) + len(COMPANY_STUB.findall(v)) for s in slides for _, v in _walk_strings(s))
    m["bold_per_slide"] = _mean([len(BOLD.findall(" ".join(it["text"] for it in x))) for x in its])
    return m


def _max_run(seq) -> int:
    best = cur = 1 if seq else 0
    for a, b in zip(seq, seq[1:]):
        cur = cur + 1 if a == b else 1
        best = max(best, cur)
    return best


def _thousands(text: str) -> list:
    return [x for x in THOUSANDS.findall(text) if not 1900 <= int(x) <= 2100]


def _decimal_points(text: str) -> list:
    out = []
    for mm in DECIMAL_POINT.finditer(text):
        ctx = text[max(0, mm.start() - 12):mm.start()].lower()
        if re.search(r"разд|п\.|§|рис|табл|стр|глав|слайд|v\s*$", ctx):
            continue
        out.append(mm.group(0))
    return out


def _hyphen_ranges(text: str) -> list:
    out = []
    for mm in HYPHEN_RANGE.finditer(text):
        a, b = float(mm.group(1).replace(",", ".")), float(mm.group(2).replace(",", "."))
        if re.search(r"(?:[A-ZА-ЯЁ]{2,}|№|ТУ|СП|ISO)\s?$", text[max(0, mm.start() - 8):mm.start()]):
            continue  # коды и номера документов: «NI 43-101», «ГОСТ 12-34»
        if a < b:
            out.append(mm.group(0))
    return out


def _currency_forms(text: str) -> dict:
    """{валюта: сколько разных способов записи встретилось} — больше 1 значит смешение."""
    return {cur: sum(bool(re.search(rx, text, 0 if rx in (r"\$", r"₽", r"€") else re.I)) for rx in rxs) for cur, rxs in CURRENCY.items()}


# ---------- замечания ----------

def style_issues(deck: dict) -> list:
    """Редакторские замечания по колоде. Сначала error, затем warn и info; внутри — по номеру слайда."""
    issues: list = []
    raw = deck.get("slides") if isinstance(deck, dict) else None
    slides = raw if isinstance(raw, list) else []
    parsed = [(n, s) for n, s in enumerate(slides, 1) if isinstance(s, dict)]
    for n, s in parsed:
        try:
            _slide_issues(n, s, deck, issues)
        except Exception as e:  # noqa: BLE001 — кривой слайд не должен ронять всю проверку
            issues.append(_issue(n, "info", "style_skipped", "", f"Стилевая проверка слайда пропущена: {type(e).__name__}: {e}"))
    try:
        _deck_issues(deck, [s for _, s in parsed], issues)
    except Exception as e:  # noqa: BLE001
        issues.append(_issue(0, "info", "style_skipped", "", f"Стилевая проверка колоды пропущена: {type(e).__name__}: {e}"))
    order = {"error": 0, "warn": 1, "info": 2}
    issues.sort(key=lambda i: (order[i["level"]], i["slide"]))
    return issues


LEAD_IN = re.compile(r"^\*\*([^*]+?)\*\*(?=\s|[.:;,—–-]|$)", re.S)
LEAD_IN_WORDS = 6


def _lead_in(text: str):
    """Жирное «вводное слово» в начале пункта («**Цена.** Поставщик…»): само слово или None.
    Это слово (не больше 6 слов, с буквами), после которого идёт остальной текст пункта; пункт целиком в жирном — не вводное слово."""
    m = LEAD_IN.match(_s(text).strip())
    if not m:
        return None
    lead, rest = m.group(1).strip(), _s(text).strip()[m.end():].lstrip(" .:;,—–-")
    if not re.search(r"[A-Za-zА-Яа-яЁё]", lead) or not rest or len(words(lead)) > LEAD_IN_WORDS:
        return None
    return lead


def _bold_lead_ins_only(items: list) -> bool:
    """True, если ВСЕ жирные фрагменты слайда — единообразные вводные слова: каждый пункт хотя бы одного списка
    (bullets, items, колонка two-column, подпункты) начинается с такого слова, и других жирных фрагментов нет."""
    groups: dict = {}
    for it in items:
        if it["kind"] == "bullet":
            groups.setdefault(it["el"].rsplit("[", 1)[0], []).append(it["text"])
    lead_ins = 0
    for texts in groups.values():
        have = [t for t in texts if BOLD.search(t)]
        if not have:
            continue
        if len(texts) < 2 or len(have) != len(texts) or any(_lead_in(t) is None or len(BOLD.findall(t)) != 1 for t in texts):
            return False
        lead_ins += len(texts)
    return lead_ins > 0 and lead_ins == len(BOLD.findall(" ".join(it["text"] for it in items)))


def _slide_issues(n: int, s: dict, deck: dict, out: list):
    lay = _s(s.get("layout"))
    items = slide_items(s)
    add = lambda level, code, el, msg: out.append(_issue(n, level, code, el, msg))  # noqa: E731

    # --- брак: заглушки и пустые поля (error)
    for path, v in _walk_strings(s):
        if path == "layout":
            continue
        m = PLACEHOLDER.search(v) or COMPANY_STUB.search(v)
        if m:
            add("error", "placeholder", path.split(".")[0], f"Заглушка «{m.group(0)[:40]}» в поле {path}: впишите реальный текст или уберите фразу. Не придумывайте исполнителей: адресуйте шаг аудитории или стороне, названной в источнике")
    for key in ("bullets", "items", "contacts"):
        arr = s.get(key)
        if isinstance(arr, list):
            for i, b in enumerate(arr):
                t = b.get("text") if isinstance(b, dict) else b
                if isinstance(t, str) and not t.strip():
                    add("error", "empty_field", f"{key}[{i}]", f"Пустой пункт {key}[{i}] — заполните или удалите")
    for side in ("left", "right"):
        c = s.get(side)
        if isinstance(c, dict):
            for i, b in enumerate(c.get("bullets") or []):
                t = b.get("text") if isinstance(b, dict) else b
                if isinstance(t, str) and not t.strip():
                    add("error", "empty_field", f"{side}.bullets[{i}]", f"Пустой пункт {side}.bullets[{i}] — заполните или удалите")
    if lay in ("agenda", "bullets") and not any(it["kind"] == "bullet" for it in items):
        add("error", "empty_field", "bullets" if lay != "agenda" else "items", f"Слайд «{lay}» без текста пунктов — он выйдет пустым")
    if lay == "closing" and not any(it["kind"] == "bullet" for it in items):
        add("info", "closing_no_steps", "bullets", "В финале нет шагов: запишите в bullets 3–5 шагов: глагол в инфинитиве; исполнитель — аудитория или стороны из источника")

    # --- заголовок
    title = strip_md(s.get("title"))
    if title:
        _title_issues(n, lay, title, add)
    if "**" in _s(s.get("title")):
        add("info", "bold_in_title", "title", "Жирное выделение в заголовке не нужно: заголовок и так жирный")

    # --- надзаголовок
    k = strip_md(s.get("kicker"))
    if k:
        kw = len(words(k))
        if kw > 6:
            add("warn", "kicker_long", "kicker", f"Надзаголовок {kw} слов — оставьте 2–4: тему, а не мысль")
        elif kw > 4 and not re.search(r"\d{4}", k):
            add("info", "kicker_long", "kicker", f"Надзаголовок {kw} слов — лучше 2–4")
        if re.search(r"\d", re.sub(r"\b(1[89]|20)\d\d\b", "", k)):
            add("warn", "kicker_number", "kicker", "В надзаголовке число-показатель: оставьте тему («Капитальные затраты»), число — в заголовок или на карточку")
        if k.isupper() and len(k) > 6:
            add("info", "kicker_caps", "kicker", "Надзаголовок пишите обычным регистром: капслок делает вёрстка")

    # --- объём
    wc = _slide_words(items)
    limit = WORDS_PER_TABLE_SLIDE if lay == "table" else WORDS_PER_SLIDE
    if lay not in ("title", "section") and wc > limit:
        add("warn", "words_over", "", f"{wc} слов на слайде при норме до {limit}: сократите формулировки, детали перенесите в заметки (шрифт не уменьшайте)")
    prose = [it for it in items if it["kind"] == "bullet"]
    n_bul = len(prose)
    top = len(s.get("bullets") or []) if isinstance(s.get("bullets"), list) else 0
    if lay == "bullets" and (top > BULLETS_MAX or n_bul > BULLETS_MAX + 2):
        add("warn", "bullets_many", "bullets", f"{top} пунктов, с подпунктами {n_bul} — норма 3–5 и не больше {BULLETS_MAX} вместе с подпунктами: сгруппируйте или разбейте слайд")
    elif lay == "bullets" and n_bul > BULLETS_MAX:
        add("info", "bullets_many", "bullets", f"{n_bul} пунктов вместе с подпунктами — норма до {BULLETS_MAX}")
    elif lay == "bullets" and 0 < top < 3:
        add("info", "bullets_few", "bullets", "Меньше 3 пунктов: подойдёт макет two-column или metrics, либо добавьте пункт")
    if lay == "closing" and n_bul > 5:
        add("warn", "bullets_many", "bullets", f"{n_bul} шагов в финале — оставьте 3–5")
    for it in prose:
        w = len(words(it["text"]))
        if w > BULLET_WORDS_MAX:
            add("warn", "bullet_long", it["el"], f"Пункт {w} слов (норма 6–15 слов): разбейте на два предложения или сократите")

    # --- полные предложения, телеграф
    tele = [it for it in items if _is_prose(it) and _telegraph(it["text"])]
    if len(tele) >= 2:
        add("warn", "telegraph", tele[0]["el"], f"Телеграфный стиль в {len(tele)} пунктах («Термин: обрывок», «X — Y» без глагола): перепишите полными предложениями с глаголом и точкой, например «{strip_md(tele[0]['text'])[:50]}…»")

    # --- язык
    vis = [it for it in items if it["kind"] not in ("chart",)]
    vis_text = " \n".join(strip_md(it["text"]) for it in vis)
    low = vis_text.lower()
    hits = [(rx, hint) for rx, hint in JARGON if re.search(rx, low)]
    if hits:
        names = ", ".join(f"«{re.search(rx, low).group(0).strip()}» → {hint}" for rx, hint in hits[:4])
        add("warn", "jargon", "", f"Жаргон или англицизм: {names}. Пишите по-русски")
    for rx, hint in JARGON_INFO:
        if re.search(rx, low):
            add("info", "jargon", "", f"«{re.search(rx, low).group(0)}»: если не о финансовом инструменте — «{hint}»")
    off = sorted({p for p in OFFICIALESE if p in low})
    if off:
        add("info", "officialese", "", f"Канцелярит: {', '.join('«' + p + '»' for p in off[:4])} — перепишите глаголом")
    lat = [w.strip(".,") for w in words(vis_text) if LATIN.search(w)]
    if len(set(lat)) > 3:
        add("info", "latin", "", f"Латиница на слайде ({len(set(lat))}): {', '.join(sorted(set(lat))[:6])} — замените русскими словами, где можно")
    sym_items = [it for it in items if it["kind"] not in ("cell", "chart") and SHORTHAND.search(strip_md(it["text"]))]
    if sym_items:
        sym = sorted({x.strip() for it in sym_items for x in SHORTHAND.findall(strip_md(it["text"]))})
        add("warn", "shorthand_symbols", sym_items[0]["el"], f"Знаки {' '.join(sym)} вместо слов: пишите «более», «около», «в 4 раза» (в таблицах и подписях графиков знаки допустимы)")

    # --- числа и их оформление
    fmt_text = " \n".join(strip_md(it["text"]) for it in items if it["kind"] != "chart")
    th = _thousands(fmt_text)
    if th:
        add("warn", "number_format", "", f"Тысячи без пробела: {', '.join(th[:3])} — пишите «{_group(th[0])}» (неразрывный пробел)")
    dp = _decimal_points(fmt_text)
    if dp:
        add("warn", "number_format", "", f"Десятичная точка: {', '.join(dp[:3])} — в русском тексте запятая («{dp[0].replace('.', ',')}»)")
    hr = _hyphen_ranges(fmt_text)
    if hr:
        fixed = re.sub(r"\s?-\s?", "–", hr[0])
        add("info", "number_format", "", f"Диапазон через дефис: «{hr[0]}» — пишите короткое тире без пробелов («{fixed}»); в кодах и номерах — неразрывный дефис ‑")
    if SPACED_HYPHEN.search(fmt_text):
        add("info", "dash_style", "", "Дефис с пробелами между словами — это тире: «—» (длинное тире с пробелами)")
    if TIGHT_DASH.search(fmt_text):
        add("info", "dash_style", "", "Тире слитно со словами («Срок—6 лет»): поставьте пробелы вокруг «—»")
    if PERCENT_SPACE.search(fmt_text):
        add("info", "number_format", "", "Пробел перед % — пишите слитно: 38%")
    prec = [mm.group(0) for mm in PRECISE.finditer(fmt_text) if len(re.sub(r"\D", "", mm.group(1).lstrip("0") + mm.group(2))) >= 5]
    if prec:
        add("info", "precision", "", f"Длинное число: {', '.join(prec[:3])} — можно округлить до 3 значащих цифр («4 172 600 руб.» → «4,17 млн руб.»), но тогда то же значение пишите в графике и в заметках")
    if lay not in ("table", "chart", "title", "section"):
        nn = len(count_numbers(" \n".join(it["text"] for it in items if it["kind"] != "chart")))
        if nn > NUMBERS_PER_SLIDE:
            add("warn", "too_many_numbers", "", f"{nn} чисел на слайде (норма до {NUMBERS_PER_SLIDE}): оставьте нужные для решения, остальное — в заметки")

    # --- лимиты макетов (раздел 7.3 гайда), только советы
    if lay == "metrics":
        for i, mt in enumerate(s.get("metrics") or []):
            v = strip_md(mt.get("value")) if isinstance(mt, dict) else ""
            if len(v) > 8:
                add("info", "metric_value_long", f"metrics[{i}].value", f"Значение карточки «{v}» длиннее 8 знаков — сократите («2 400 шт.», «38%»), пояснение вынесите в подпись")
        if len(s.get("metrics") or []) > 3:
            add("info", "metrics_cards", "metrics", "Больше 3 карточек: оставьте три главных числа, четвёртая допустима только с очень короткими значениями")
    if lay == "cards":
        for i, c in enumerate(s.get("cards") or []):
            if not isinstance(c, dict):
                continue
            v = strip_md(c.get("value"))
            if len(v) > 8:  # guide/style.md, раздел 8: value карточки ≤ 8 знаков
                add("info", "card_value_long", f"cards[{i}].value", f"Значение карточки «{v}» длиннее 8 знаков — сократите («6 мес.», «38%»), пояснение вынесите в текст")
            hw, tw = len(words(c.get("heading"))), len(words(c.get("text")))
            if hw > 4:
                add("info", "card_heading_long", f"cards[{i}].heading", f"Заголовок карточки {hw} слов — норма до 4")
            if tw > 25:
                add("info", "card_text_long", f"cards[{i}].text", f"Текст карточки {tw} слов — норма до 25: сократите или вынесите в заметки")
    if lay == "table" and isinstance(s.get("rows"), list) and isinstance(s.get("columns"), list):
        if len(s["rows"]) > 5 or len(s["columns"]) > 4:
            add("info", "table_dense", "rows", f"Таблица {len(s['rows'])}×{len(s['columns'])}: норма до 5 строк и 4 колонок, ячейка до 8 слов — лишнее вынесите в заметки")
    if lay == "two-column":
        for side in ("left", "right"):
            c = s.get(side)
            if isinstance(c, dict) and isinstance(c.get("bullets"), list) and len(c["bullets"]) > 3:
                add("info", "column_many", f"{side}.bullets", f"В колонке {len(c['bullets'])} пунктов — норма 2–3")
    if lay == "timeline" and isinstance(s.get("steps"), list) and not 3 <= len(s["steps"]) <= 5:
        add("info", "timeline_steps", "steps", f"{len(s['steps'])} шагов в таймлайне — норма 3–5")
    tk = len(words(s.get("takeaway")))
    if tk > 25:
        add("info", "takeaway_long", "takeaway", f"Вывод у графика {tk} слов — норма 1–2 предложения, до 25 слов")

    # --- выделение: один жирный фрагмент на слайд; исключение — слова-выводы в начале каждого пункта списка
    body = [it for it in items if it["kind"] != "title"]
    nb = len(BOLD.findall(" ".join(it["text"] for it in body)))
    if nb > 1 and not _bold_lead_ins_only(body):
        if nb >= 3:
            add("warn", "bold_many", "", f"{nb} жирных фрагментов — не больше одного на слайд: выделите ключевое число или слово-вывод "
                                         "(исключение — жирное слово-вывод в начале каждого пункта списка: «**Цена.** Поставщик поднял тариф»)")
        else:
            add("info", "bold_many", "", "2 жирных фрагмента: норма — один на слайд (исключение — слова-выводы в начале каждого пункта списка)")

    # --- заметки
    notes = _s(s.get("notes")).strip()
    if notes:
        nw = len(words(notes))
        if nw > NOTES_WORDS_MAX:
            add("warn", "notes_long", "notes", f"Заметки {nw} слов — норма 35–70 (3–5 предложений живой речи): сократите")
        elif nw < NOTES_WORDS_MIN and lay != "section":
            add("info", "notes_short", "notes", f"Заметки {nw} слов — добавьте 1–3 факта, которых нет на слайде (норма 35–70 слов)")
        if "**" in notes:
            add("warn", "notes_markup", "notes", "В заметках остались знаки ** — в заметках разметки нет, уберите")
        mm = NOTES_META.search(notes)
        if mm:
            add("warn", "notes_meta", "notes", f"Метатекст в заметках: «{mm.group(0)}» — пишите речь, которую можно произнести, без отсылок к слайдам и ремарок")
        if ";" in notes:
            add("info", "notes_style", "notes", "В заметках «;» — разбейте на отдельные предложения")
        sw = [len(words(z)) for z in SENT_SPLIT.split(notes) if len(words(z)) >= 2]
        if sw and sum(sw) / len(sw) > 18:
            add("info", "notes_style", "notes", f"Предложения в заметках длинные (в среднем {sum(sw) / len(sw):.0f} слов) — дробите до 10–12")

    # --- источник
    src = _s(s.get("source")).strip()
    if src:
        if re.match(r"^\s*(источник|источники|source)\s*:", src, re.I):
            add("warn", "source_prefix", "source", "В source слово «Источник:» не пишут — его добавляет вёрстка")
        if "§" in src:
            add("warn", "source_symbol", "source", "Знак «§» в source — пишите словами: «разделы 4.1–4.3 и 7»")
        if lay == "title":
            add("info", "source_on_title", "source", "На титульном слайде источник не нужен")
    elif lay not in FACT_LAYOUTS_NO_SOURCE:
        nn = len(count_numbers(" \n".join(it["text"] for it in items if it["kind"] != "chart")))
        if nn >= 2:
            add("info", "source_missing", "source", f"На слайде {nn} чисел, а источника нет — укажите документ и разделы")

    # --- титульный слайд: дата
    if lay == "title" and not _s(s.get("date")).strip():
        d = _s((deck.get("meta") or {}).get("date")).strip()
        import datetime
        today = datetime.date.today()
        if d in (today.isoformat(), today.strftime("%d.%m.%Y")):
            add("info", "date_generation_day", "date", "Дата титула — день генерации. Поставьте дату исходного материала («Отчёт консультанта · Март 2026»)")


def _group(digits: str) -> str:
    return re.sub(r"(?<=\d)(?=(\d{3})+$)", " ", digits)


def _title_issues(n: int, lay: str, title: str, add):
    ln = len(title)
    wcount = len(words(title))
    if lay in NO_TITLE_RULES:
        if ln > 60:
            add("warn", "title_long", "title", f"Название {ln} симв. — на титуле и разделителе 1–4 слова: предмет, а не вывод")
        elif wcount > 6:
            add("info", "title_long", "title", f"Название {wcount} слов — на титуле хватит 1–4 слов, цель — в подзаголовок")
        return
    if ln > TITLE_HARD:
        add("warn", "title_long", "title", f"Заголовок {ln} симв. (цель до {TITLE_GOAL} знаков, не больше {TITLE_HARD}) — оставьте одну мысль, условия и числа перенесите в текст")
    elif lay == "closing" and wcount > 8:
        add("info", "title_long", "title", f"Заголовок финала {wcount} слов — достаточно 2–5")
    nums = count_numbers(title)
    if len(nums) > 1:
        add("warn", "title_numbers", "title", f"{len(nums)} числа в заголовке ({', '.join(nums[:3])}) — оставьте одно (диапазон считается одним): заголовок называет вывод, цифры — на слайде")
    if ";" in title:
        add("warn", "title_two_thoughts", "title", "Заголовок с «;» — две мысли: оставьте одну, вторую вынесите в текст или на следующий слайд")
    elif re.search(r",\s+(но|однако)\s", title):
        add("warn", "title_two_thoughts", "title", "Заголовок вида «X, но Y» — две мысли: оставьте главную")
    elif ":" in title:
        if "," in title.split(":", 1)[1]:
            add("warn", "title_two_thoughts", "title", "Заголовок «X: Y, Z …» перечисляет условия — сформулируйте вывод одной фразой")
        else:
            add("info", "title_two_thoughts", "title", "Двоеточие в заголовке: «тема: вывод» лучше заменить одной фразой-выводом")
    lat = [w for w in words(title) if LATIN.search(w)]
    if len(lat) >= 2:
        add("warn", "title_latin", "title", f"Латиница в заголовке ({', '.join(lat[:3])}) — замените русскими словами")
    elif len(lat) == 1:
        add("info", "title_latin", "title", f"Латиница в заголовке («{lat[0]}») — оправдана только общепринятым сокращением")
    if title.isupper() and ln > 8:
        add("info", "title_caps", "title", "Заголовок капслоком — пишите обычным регистром")
    if lay not in ("closing", "agenda") and wcount <= 2 and not nums:
        add("info", "title_topic", "title", f"Заголовок «{title}» — тема, а не вывод: сформулируйте, что мы хотим сказать этим слайдом")


def _deck_issues(deck: dict, slides: list, out: list):
    n = len(slides)
    if not n:
        return
    add = lambda level, code, msg, el="": out.append(_issue(0, level, code, el, msg))  # noqa: E731
    m = style_metrics(deck)
    lays = [_s(s.get("layout")) for s in slides]

    # заголовки
    if m["titles_over_50_pct"] > 50:
        add("warn", "titles_long_share", f"{m['titles_over_50_pct']}% заголовков длиннее {TITLE_GOAL} знаков (две строки и больше) — норма: не больше трети. Сократите заголовки до одной строки")
    elif m["titles_over_50_pct"] > 34:
        add("info", "titles_long_share", f"{m['titles_over_50_pct']}% заголовков длиннее {TITLE_GOAL} знаков — норма не больше трети; сокращайте при правке")
    # объём
    if n >= 4 and m["words_per_slide_median"] > WORDS_MEDIAN:
        add("warn", "words_median", f"Медиана {m['words_per_slide_median']:.0f} слов на слайд (норма до 60) — колода перегружена, переносите детали в заметки")
    # предложения
    if m["bullets_n"] >= 6:
        fs = m["bullets_full_sentence_pct"]
        if fs < FULL_SENTENCE_WARN:
            add("warn", "full_sentences", f"Полные предложения только в {fs}% пунктов (норма от 80%): пишите «подлежащее + глагол + точка», а не «Термин: обрывок»")
        elif fs < FULL_SENTENCE_INFO:
            add("info", "full_sentences", f"Полные предложения в {fs}% пунктов — норма от 80%")
    # язык
    if m["latin_words_per100"] > LATIN_PER100:
        lat = m["latin_unique"]
        add("warn", "latin_share", f"Латиница: {m['latin_words_per100']} слов на 100 (норма до {LATIN_PER100:g}): {', '.join(lat[:8])}. Заменяйте русскими словами, сокращения расшифровывайте")
    limit = ABBR_BASE if n <= 12 else round(ABBR_BASE + 0.5 * (n - 12))
    if m["abbr_unique_n"] > limit:
        add("warn", "abbr_many", f"{m['abbr_unique_n']} разных сокращений при норме до {limit}: {', '.join(m['abbr_unique'][:10])}. Часть замените словами")
    if m["abbr_not_expanded"]:
        add("info", "abbr_not_expanded", f"Сокращения без расшифровки в скобках при первом упоминании: {', '.join(m['abbr_not_expanded'][:8])}")
    cur = [k for k, v in m["currency_forms"].items() if v > 1]
    if cur:
        names = {"USD": "доллары ($ и «долл.»)", "RUB": "рубли (₽ и «руб.»)", "EUR": "евро (€ и «евро»)"}
        add("info", "currency_mixed", f"Валюта записана разными способами: {', '.join(names[c] for c in cur)} — выберите один на всю колоду")
    # числа
    if m["numbers_per_content_slide"] > 7.5:
        add("warn", "numbers_many", f"В среднем {m['numbers_per_content_slide']} чисел на слайд (норма 5–6): оставьте те, без которых нельзя принять решение")
    # надзаголовки
    kick_layouts = [s for s in slides if s.get("layout") not in NO_KICKER]
    if len(kick_layouts) >= 4 and m["kicker_pct"] < 50:
        add("info", "kicker_coverage", f"Надзаголовок есть только на {m['kicker_pct']}% содержательных слайдов (норма 70–90%): он помогает ориентироваться")
    # заметки
    if m["slides_without_notes"] == n:
        add("warn", "notes_missing", "В колоде нет заметок докладчика: добавьте на каждый слайд 3–5 предложений живой речи")
    elif m["notes_to_slide_ratio"] > NOTES_RATIO_MAX:
        add("warn", "notes_ratio", f"Заметок в {m['notes_to_slide_ratio']} раза больше, чем текста на слайдах (норма 0,6–1,0) — заметки пересказывают лишнее, сократите")
    # макеты
    if n >= 6:
        need = min(7, -(-n * 7 // 10))
        if m["layouts_unique"] < need:
            add("warn", "layout_variety", f"Только {m['layouts_unique']} разных макетов на {n} слайдов (нужно не меньше {need}): добавьте metrics, chart, table, timeline, two-column")
    cap = max(2, round(n * 0.2))
    if m["bullets_layouts"] > cap:
        add("warn", "bullets_overuse", f"{m['bullets_layouts']} слайдов-списков (bullets) на {n} — не больше {cap}: замените часть на metrics, chart, table, two-column")
    run, prev = 0, None
    for i, l in enumerate(lays, 1):
        run = run + 1 if l == prev and l not in ("title", "section") else 1
        prev = l
        if run == 3:
            out.append(_issue(i, "warn", "layout_repeat", "", f"Макет «{l}» уже три слайда подряд — чередуйте макеты"))
        elif run == 2 and l in ("bullets",):
            out.append(_issue(i, "info", "layout_repeat", "", "Два списка подряд — вставьте между ними слайд другого макета"))
    if n >= 4 and lays[-1] != "closing":
        add("info", "no_closing", "Нет заключительного слайда (closing): 3–5 шагов: глагол в инфинитиве; исполнитель — аудитория или стороны из источника")
    # доля заметок для метрики source
    if m["notes_words_mean"] and m["notes_words_mean"] < 20 and m["slides_without_notes"] < n:
        add("info", "notes_short", f"Заметки короткие: в среднем {m['notes_words_mean']:.0f} слов на слайд (норма 35–70)")
