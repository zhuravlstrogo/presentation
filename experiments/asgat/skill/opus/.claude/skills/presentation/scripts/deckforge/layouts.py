"""Каталог макетов слайдов — контракт данных между LLM и движком.

LLM не пишет HTML/CSS/XML: она заполняет поля макета в deck.json, а вёрстку делает движок
по теме из DESIGN.md. Поэтому слайд не может выйти «не в фирменном стиле».
"""
from __future__ import annotations

import json
import math
import re

# Надзаголовок (kicker) есть у всех макетов с заголовком слайда, кроме agenda/title/section/closing/quote
KICKER = ("str", "Надзаголовок: тема или контекст данных, 2–4 слова, ≤ 40 знаков, без вывода и чисел-показателей; обычным регистром (капслок делает вёрстка)")

# поле: (тип, описание). Типы: str, [str], bullets, column, cards, metrics, chart, rows, steps, int
LAYOUTS: dict = {
    "title": {
        "use": "Титульный слайд. Всегда первый.",
        "fields": {"title": ("str", "Название: 1–4 слова о предмете, а не вывод"), "subtitle": ("str", "Подзаголовок: цель одной строкой, ≤ 70 знаков"),
                   "author": ("str", "Автор / подразделение — только если указаны в материале"), "date": ("str", "Дата материала, напр. «Март 2026»")},
        "required": ["title"],
        "example": {"layout": "title", "title": "План на 2027 год", "subtitle": "Приоритеты и бюджет для решения правления",
                    "date": "Ноябрь 2026"},
    },
    "agenda": {
        "use": "Повестка — только если слайдов больше 15; 3–7 пунктов.",
        "fields": {"title": ("str", "Обычно «Повестка»"), "items": ("[str]", "Пункты повестки, 3–7")},
        "required": ["items"],
        "example": {"layout": "agenda", "title": "Повестка", "items": ["Результаты года", "Проблемы", "План на 2027", "Решения"]},
    },
    "section": {
        "use": "Разделитель смысловых блоков. В короткой колоде (до 15 слайдов) не нужен.",
        "fields": {"title": ("str", "Название раздела"), "subtitle": ("str", "Пояснение"), "number": ("str", "Номер, напр. «02»")},
        "required": ["title"],
        "example": {"layout": "section", "number": "02", "title": "План на 2027", "subtitle": "Приоритеты и ресурсы"},
    },
    "bullets": {
        "use": "Заголовок-вывод + 3–5 тезисов. Простых bullets — не больше двух на колоду, один макет не ставьте дважды подряд.",
        "fields": {"kicker": KICKER, "title": ("str", "Заголовок-вывод"),
                   "bullets": ("bullets", "Тезисы: строка или {text, sub:[…]} с подпунктами (до 3). Пункт — полное предложение, 6–15 слов")},
        "required": ["title", "bullets"],
        "example": {"layout": "bullets", "kicker": "Планы на год", "title": "Три приоритета на 2027 год",
                    "bullets": [{"text": "**Партнёры.** Мы расширим продажи через независимых дистрибьюторов.", "sub": ["К концу года подключим 40 партнёров."]},
                                "**Линейка.** Перезапустим ассортимент для розничных покупателей.",
                                "**Затраты.** Снизим стоимость обслуживания клиента на 15%."],
                    "source": "Проект стратегии"},
    },
    "two-column": {
        "use": "Сравнение: было/стало, проблема/решение, за/против. Правая колонка акцентная.",
        "fields": {"kicker": KICKER, "title": ("str", "Заголовок-вывод"),
                   "left": ("column", "{heading ≤ 4 слов, text | bullets (2–3 пункта)}"), "right": ("column", "{heading ≤ 4 слов, text | bullets (2–3 пункта)}")},
        "required": ["title", "left", "right"],
        "example": {"layout": "two-column", "kicker": "Каналы продаж", "title": "Партнёры продают больше собственных магазинов",
                    "left": {"heading": "Магазины", "bullets": ["Они окупаются дольше четырёх лет.", "Продажи в них не растут."]},
                    "right": {"heading": "Партнёры", "bullets": ["Их продажи выросли на **42%** за год.", "Новые точки не требуют вложений."]},
                    "source": "Отчёт по каналам продаж"},
    },
    "metrics": {
        "use": "2–3 ключевых числа; четвёртая карточка — только если все значения ≤ 6 знаков. Нужен source.",
        "fields": {"kicker": KICKER, "title": ("str", "Заголовок-вывод"),
                   "metrics": ("metrics", "[{value, label, delta?, trend?: up|down|flat}] — 2–3 карточки (четвёртая — только если все value ≤ 6 знаков); value ≤ 8 знаков («2 400 шт.», «38%»); label и delta — по ≤ 6 слов, delta — динамика или пояснение")},
        "required": ["title", "metrics"],
        "example": {"layout": "metrics", "kicker": "Итоги года", "title": "Выручка выросла на 18% при сохранении маржи",
                    "metrics": [{"value": "4,2 млрд", "label": "Выручка 2026, руб.", "delta": "+18% за год", "trend": "up"},
                                {"value": "23,5%", "label": "Операционная маржа", "delta": "+0,4 пункта", "trend": "up"},
                                {"value": "2 400", "label": "Новых клиентов за год", "delta": "План — 2 000", "trend": "up"}],
                    "source": "Управленческая отчётность"},
    },
    "chart": {
        "use": "Диаграмма: bar — сравнение (с флагом stacked: true — из чего складывается итог), barh — сравнение с длинными подписями категорий, line — динамика, pie/doughnut — доли (≤ 5 сегментов). Нужен source.",
        "fields": {"kicker": KICKER, "title": ("str", "Заголовок-вывод о том, что видно на графике"),
                   "chart": ("chart", "{type: bar|barh|line|pie|doughnut, categories:[…], series:[{name, values:[числа]}], unit?, stacked?: true}. stacked — флаг для bar и barh, а не тип диаграммы: серии складываются в столбец. Подпись категории ≤ 14 знаков; серий 1–3 (у одной серии имя не показывается); у pie и doughnut одна серия, ≤ 5 сегментов, легенда ≤ 22 знаков. Короткая unit (≤7 симв.: «%», «шт.») пишется в подписях значений, длинная («млн руб.») — над графиком"),
                   "takeaway": ("str", "Вывод в блоке справа: 1–2 предложения, ≤ 25 слов")},
        "required": ["title", "chart"],
        "example": {"layout": "chart", "kicker": "Динамика продаж", "title": "Корпоративные клиенты дали почти весь прирост",
                    "chart": {"type": "bar", "categories": ["2024", "2025", "2026"],
                              "series": [{"name": "Корпоративные", "values": [520, 610, 680]}, {"name": "Розница", "values": [400, 390, 410]}],
                              "unit": "млн руб."},
                    "takeaway": "Розничные продажи за три года почти не изменились.", "source": "Управленческая отчётность"},
    },
    "table": {
        "use": "Таблица до 5 строк × 4 колонок, ячейка ≤ 8 слов. Числа — числами. Нужен source.",
        "fields": {"kicker": KICKER, "title": ("str", "Заголовок-вывод"), "columns": ("[str]", "Заголовки (единицу измерения — в заголовок колонки)"),
                   "rows": ("rows", "Строки: массивы строк/чисел"), "highlightColumn": ("int", "Индекс колонки-вывода (с 0)")},
        "required": ["title", "columns", "rows"],
        "example": {"layout": "table", "kicker": "Бюджет", "title": "Корпоративные продажи получат больше всех",
                    "columns": ["Направление", "2026, млн руб.", "2027, млн руб."], "rows": [["Корпоративные продажи", 120, 210], ["Розница", 90, 110]],
                    "highlightColumn": 2, "source": "Проект бюджета"},
    },
    "cards": {
        "use": "2–4 карточки в ряд: параллельные варианты, риски, направления — вместо списка из равноправных пунктов. Три карточки читаются лучше четырёх.",
        "fields": {"kicker": KICKER, "title": ("str", "Заголовок-вывод"),
                   "cards": ("cards", "[{heading, text | bullets (до 3), value?}] — 2–4 карточки; value ≤ 8 знаков — крупное число над заголовком, только если число и есть суть карточки; heading ≤ 4 слов, text ≤ 25 слов (при четырёх карточках — ≤ 15)")},
        "required": ["title", "cards"],
        "example": {"layout": "cards", "kicker": "Варианты", "title": "Три пути на рынок различаются сроком и риском",
                    "cards": [{"value": "6 мес.", "heading": "Партнёры", "text": "Партнёры запустят продажи быстро, но маржа будет ниже на 5 пунктов."},
                              {"value": "12 мес.", "heading": "Собственные продажи", "text": "Мы сохраним полный контроль, но придётся нанять 20 человек."},
                              {"value": "18 мес.", "heading": "Покупка игрока", "text": "Мы получим готовую базу клиентов, но заплатим больше."}],
                    "source": "Анализ вариантов выхода на рынок"},
    },
    "timeline": {
        "use": "Дорожная карта / этапы или цепочка «откуда → через что → куда», 3–5 шагов.",
        "fields": {"kicker": KICKER, "title": ("str", "Заголовок-вывод"),
                   "steps": ("steps", "[{label: срок или этап, title, text?}] — 3–5 шагов; label ≤ 14 знаков, title ≤ 4 слов, text ≤ 20 слов")},
        "required": ["title", "steps"],
        "example": {"layout": "timeline", "kicker": "План запуска", "title": "Запуск пройдёт в три этапа",
                    "steps": [{"label": "Март 2027", "title": "Пилот", "text": "Пять партнёров проверят схему продаж."},
                              {"label": "Июнь 2027", "title": "Масштабирование"}, {"label": "Сентябрь 2027", "title": "Все регионы"}]},
    },
    "quote": {
        "use": "Цитата или ключевой тезис крупно (до 200 символов). Цитату и автора берите только из источника.",
        "fields": {"quote": ("str", "Текст"), "author": ("str", "Автор"), "role": ("str", "Должность / компания")},
        "required": ["quote"],
        "example": {"layout": "quote", "quote": "Партнёры помогли нам выйти в регионы быстрее, чем мы планировали.",
                    "author": "Директор по развитию", "role": "Интервью, ноябрь 2026"},
    },
    "image": {
        "use": "Картинка / скриншот / схема (PNG или JPG, путь относительно папки презентации).",
        "fields": {"kicker": KICKER, "title": ("str", "Заголовок (без него — картинка на весь слайд)"),
                   "image": ("str", "Путь к файлу"), "caption": ("str", "Подпись")},
        "required": ["image"],
        "example": {"layout": "image", "title": "Новый интерфейс личного кабинета", "image": "assets/screen.png",
                    "caption": "Экран входа в личный кабинет"},
    },
    "closing": {
        "use": "Финал: решение и 3–5 шагов (bullets). Шаг — глагол в инфинитиве; исполнитель — аудитория или стороны из источника, срок — только из источника.",
        "fields": {"title": ("str", "Решение в 2–5 словах, напр. «Одобрить вариант Б»"), "subtitle": ("str", "Одна фраза, ≤ 70 знаков"),
                   "bullets": ("[str]", "Шаги, 3–5, каждый ≤ 20 слов, глагол в инфинитиве («Провести тендер до мая») — нумеруются"),
                   "contacts": ("[str]", "Только реальные контакты из материала; нет их — поле не заполняйте")},
        "required": ["title"],
        "example": {"layout": "closing", "title": "Одобрить партнёрскую модель", "subtitle": "Она быстрее остальных выводит продажи в регионы.",
                    "bullets": ["Подписать договоры с пилотными партнёрами.", "Утвердить бюджет пилота на 40 млн руб.",
                                "Вернуться к масштабированию по итогам пилота."]},
    },
}

CHART_TYPES = ("bar", "barh", "line", "pie", "doughnut")

COMMON = {"notes": ("str", "Заметки докладчика"), "source": ("str", "Источник данных"), "id": ("str", "Необязательный id")}


def catalog_text(with_examples: bool = True) -> str:
    out = []
    for name, l in LAYOUTS.items():
        fields = ", ".join((k + "*" if k in l["required"] else k) for k in l["fields"])
        out.append(f"## {name}\n{l['use']}\nПоля (* — обязательные): {fields}; всегда можно: notes, source")
        for k, (_, d) in l["fields"].items():
            out.append(f"  - {k}: {d}")
        if with_examples:
            out.append("  Пример: " + json.dumps(l["example"], ensure_ascii=False))
        out.append("")
    return "\n".join(out)


def _is_str(v) -> bool:
    return isinstance(v, str)


def _check_type(kind: str, v, path: str, errs: list):
    if kind == "str":
        if not isinstance(v, (str, int, float)):
            errs.append(f"{path}: ожидается строка")
    elif kind == "int":
        if not isinstance(v, int) or isinstance(v, bool):
            errs.append(f"{path}: ожидается целое число")
    elif kind == "[str]":
        if not isinstance(v, list) or not all(isinstance(x, (str, int, float)) for x in v):
            errs.append(f"{path}: ожидается список строк")
    elif kind == "bullets":
        if not isinstance(v, list):
            errs.append(f"{path}: ожидается список")
            return
        for i, b in enumerate(v):
            if isinstance(b, dict):
                if not _is_str(b.get("text")):
                    errs.append(f"{path}[{i}]: нужен text")
                if "sub" in b and not (isinstance(b["sub"], list) and all(_is_str(x) for x in b["sub"])):
                    errs.append(f"{path}[{i}].sub: ожидается список строк")
            elif not _is_str(b):
                errs.append(f"{path}[{i}]: строка или {{text, sub}}")
    elif kind == "column":
        if not isinstance(v, dict):
            errs.append(f"{path}: ожидается объект {{heading, text | bullets}}")
            return
        if not any(v.get(k) for k in ("heading", "text", "bullets")):
            errs.append(f"{path}: пустая колонка")
        if "bullets" in v:
            _check_type("bullets", v["bullets"], path + ".bullets", errs)
    elif kind == "metrics":
        if not isinstance(v, list):
            errs.append(f"{path}: ожидается список")
            return
        for i, m in enumerate(v):
            if not isinstance(m, dict) or not m.get("value") or not m.get("label"):
                errs.append(f"{path}[{i}]: нужны value и label")
            elif m.get("trend") not in (None, "up", "down", "flat"):
                errs.append(f"{path}[{i}].trend: up | down | flat")
    elif kind == "cards":
        if not isinstance(v, list):
            errs.append(f"{path}: ожидается список карточек")
            return
        if not 2 <= len(v) <= 4:
            errs.append(f"{path}: нужно 2–4 карточки, сейчас {len(v)}")
        for i, c in enumerate(v):
            if not isinstance(c, dict):
                errs.append(f"{path}[{i}]: ожидается объект {{heading, text | bullets, value?}}")
                continue
            extra = set(c) - {"heading", "text", "bullets", "value"}
            if extra:
                errs.append(f"{path}[{i}]: неизвестные поля {', '.join(sorted(extra))} (есть: heading, text, bullets, value)")
            if not c.get("heading"):
                errs.append(f"{path}[{i}]: нужен heading")
            if not (c.get("text") or c.get("bullets")):
                errs.append(f"{path}[{i}]: нужен text или bullets")
            if "bullets" in c:
                _check_type("bullets", c["bullets"], f"{path}[{i}].bullets", errs)
            for k in ("heading", "text", "value"):
                if k in c and not isinstance(c[k], (str, int, float)):
                    errs.append(f"{path}[{i}].{k}: ожидается строка")
    elif kind == "steps":
        if not isinstance(v, list):
            errs.append(f"{path}: ожидается список")
            return
        for i, s in enumerate(v):
            if not isinstance(s, dict) or not s.get("label") or not s.get("title"):
                errs.append(f"{path}[{i}]: нужны label и title")
    elif kind == "rows":
        if not isinstance(v, list) or not all(isinstance(r, list) for r in v):
            errs.append(f"{path}: ожидается список строк-массивов")
    elif kind == "chart":
        if not isinstance(v, dict):
            errs.append(f"{path}: ожидается объект")
            return
        if v.get("type") not in CHART_TYPES:
            errs.append(f"{path}.type: " + " | ".join(CHART_TYPES))
        extra = set(v) - {"type", "categories", "series", "unit", "stacked"}
        if extra:
            errs.append(f"{path}: неизвестные поля {', '.join(sorted(extra))} (есть: type, categories, series, unit, stacked)")
        if "stacked" in v and not isinstance(v["stacked"], bool):
            errs.append(f"{path}.stacked: true или false")
        if v.get("stacked") and v.get("type") not in ("bar", "barh"):
            errs.append(f"{path}.stacked: только для bar и barh")
        cats = v.get("categories")
        if not isinstance(cats, list) or not cats:
            errs.append(f"{path}.categories: непустой список подписей")
            cats = []
        series = v.get("series")
        if not isinstance(series, list) or not series:
            errs.append(f"{path}.series: непустой список серий")
            return
        for s in series:
            vals = s.get("values") if isinstance(s, dict) else None
            name = s.get("name") if isinstance(s, dict) else "?"
            if not isinstance(vals, list):
                errs.append(f"{path}: у серии «{name}» нет values")
                continue
            if len(vals) != len(cats):
                errs.append(f"{path}: в серии «{name}» {len(vals)} значений, а категорий {len(cats)}")
            if any(isinstance(x, bool) or not isinstance(x, (int, float)) or (isinstance(x, float) and not math.isfinite(x)) for x in vals):
                errs.append(f"{path}: в серии «{name}» есть нечисловые значения (числа пишите без кавычек и единиц)")


def validate_slide(slide, n: int | None = None) -> list:
    where = f"слайд {n}" if n else "слайд"
    if not isinstance(slide, dict):
        return [f"{where}: ожидается объект"]
    l = LAYOUTS.get(slide.get("layout"))
    if not l:
        return [f'{where}: неизвестный layout "{slide.get("layout")}". Доступны: {", ".join(LAYOUTS)}']
    where = f"{where} ({slide['layout']})"
    errs: list = []
    for r in l["required"]:
        v = slide.get(r)
        if v is None or v == "" or v == [] or v == {}:
            errs.append(f'{where}: не заполнено обязательное поле "{r}"')
    for k, v in slide.items():
        if k == "layout":
            continue
        spec = l["fields"].get(k) or COMMON.get(k)
        if not spec:
            errs.append(f'{where}: поле "{k}" не поддерживается этим макетом (есть: {", ".join(l["fields"])})')
            continue
        if v is not None:
            _check_type(spec[0], v, f"{where}.{k}", errs)
    if slide["layout"] == "table" and isinstance(slide.get("columns"), list) and isinstance(slide.get("rows"), list):
        for i, r in enumerate(slide["rows"]):
            if isinstance(r, list) and len(r) != len(slide["columns"]):
                errs.append(f"{where}: в строке {i + 1} {len(r)} ячеек, а колонок {len(slide['columns'])}")
    return errs


def validate_deck(deck) -> list:
    if not isinstance(deck, dict) or not isinstance(deck.get("slides"), list):
        return ['deck.json: ожидается {"meta": {...}, "slides": [...]}']
    errs = []
    for i, s in enumerate(deck["slides"]):
        errs += validate_slide(s, i + 1)
    return errs


def strip_source_prefix(text) -> str:
    """Рендер сам пишет «Источник:» — убираем такой же префикс из поля, чтобы не было «Источник: Источник: …»."""
    return re.sub(r"^\s*(источник|источники|source)\s*:\s*", "", str(text), flags=re.I)


# ---------- типографика и язык (общие для PPTX и HTML) ----------

NBSP = "\u00a0"
_UNITS = (r"(?:%|‰|°C?|₽|\$|€|£|¥|₮|₸|руб\.?|коп\.?|долл\.?|евро|юаней|тугриков|трлн|млрд|млн|тыс\.?|"
          r"т/год|т/сут|т|кг|г/т|г|мг|км²?|м²|м³|м|см|мм|га|л|"
          r"МВт·ч|кВт·ч|ГВт|МВт|кВт|Вт|кВ|В|"
          r"лет|года?|год|гг?\.|мес\.?|месяцев|месяца|недель|нед\.?|дн\.?|дней|ч|мин|сек|"
          r"п\.\s?п\.|б\.\s?п\.|чел\.?|шт\.?|раза?|oz|унц\.?|bbl|bn|mn|m|k|USD|RUB|EUR|CNY|MNT|x|×)")
_NUM_UNIT = re.compile(r"(\d)[ \t](?=" + _UNITS + r"(?![\w]))")
_THOUSANDS = re.compile(r"(?<![\d,.])(\d{1,3})[ \t](?=\d{3}(?!\d))")
_NUM_WORD = re.compile(r"(?<![\d.,])(\d{1,4})[ \t](?=[А-Яа-яЁё]{2,})")
_SIGN_NUM = re.compile(r"(№|§|\$|€|£|~|≈|±|<|>|≤|≥)[ \t](?=\d)")
_ONE_LETTER = re.compile(r"(?<![\w\-])([вксуояиаВКСУОЯИА])[ \t](?=\w)")
_DASH_SPACE = re.compile(r"[ \t]+(—)(?=[ \t])")


def typo(text) -> str:
    """Неразрывные пробелы, как в хорошей вёрстке: «2 247 т», «$550 млн», «№ 5», «в Монголии», «… — …».

    Число не отрывается от единицы, разряды — друг от друга, однобуквенный предлог — от слова,
    тире — от предыдущего слова. Текст для зрителя не меняется (U+00A0 выглядит как пробел)."""
    s = str(text)
    if not s or s.isspace():
        return s
    for _ in range(2):  # «2 247 т»: сначала разряды, потом единица
        s = _THOUSANDS.sub(r"\1" + NBSP, s)
    s = _NUM_UNIT.sub(r"\1" + NBSP, s)
    s = _NUM_WORD.sub(r"\1" + NBSP, s)  # «12 дистрибьюторов», «3 этапа»
    s = _SIGN_NUM.sub(r"\1" + NBSP, s)
    s = _ONE_LETTER.sub(r"\1" + NBSP, s)
    s = _DASH_SPACE.sub(NBSP + r"\1", s)
    return s


_NO_TYPO = {"layout", "image", "id", "type", "trend", "notes"}


def typo_slide(slide):
    """Копия слайда с typo() во всех текстовых полях (кроме служебных и заметок)."""
    def walk(v, key=None):
        if key in _NO_TYPO:
            return v
        if isinstance(v, str):
            return typo(v)
        if isinstance(v, list):
            return [walk(x, key if key in ("bullets", "items", "categories", "columns", "rows", "sub", "contacts") else None)
                    for x in v]
        if isinstance(v, dict):
            return {k: walk(x, k) for k, x in v.items()}
        return v
    return walk(slide) if isinstance(slide, dict) else slide


_LANG_TAGS = {"ru": "ru-RU", "en": "en-US", "de": "de-DE", "fr": "fr-FR", "es": "es-ES", "it": "it-IT", "pt": "pt-BR",
              "zh": "zh-CN", "ja": "ja-JP", "ko": "ko-KR", "uk": "uk-UA", "kk": "kk-KZ", "mn": "mn-MN", "be": "be-BY",
              "uz": "uz-Latn-UZ", "tr": "tr-TR", "pl": "pl-PL", "ar": "ar-SA"}


def lang_tag(lang) -> str:
    """meta.lang («ru», «en», «en-GB») → тег языка для PowerPoint (проверка орфографии)."""
    l = str(lang or "ru").strip().replace("_", "-")
    if "-" in l:
        a, b = l.split("-", 1)
        return f"{a.lower()}-{b.upper() if len(b) == 2 else b}"
    return _LANG_TAGS.get(l.lower(), f"{l.lower()}-{l.upper()}" if len(l) == 2 else "ru-RU")


_WORDS = {
    "ru": {"source": "Источник", "takeaway": "Вывод", "agenda": "Повестка", "image_missing": "Изображение"},
    "en": {"source": "Source", "takeaway": "Takeaway", "agenda": "Agenda", "image_missing": "Image"},
}


def words(lang) -> dict:
    """Служебные слова слайдов на языке колоды (по умолчанию русский)."""
    return _WORDS.get(str(lang or "ru").split("-")[0].lower(), _WORDS["ru"])
