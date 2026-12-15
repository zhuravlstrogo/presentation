"""Каталог макетов слайдов — контракт данных между LLM и движком.

LLM не пишет HTML/CSS/XML: она заполняет поля макета в deck.json, а вёрстку делает движок
по теме из DESIGN.md. Поэтому слайд не может выйти «не в фирменном стиле».
"""
from __future__ import annotations

import json
import math

# поле: (тип, описание). Типы: str, [str], bullets, column, metrics, chart, rows, steps, int
LAYOUTS: dict = {
    "title": {
        "use": "Титульный слайд. Всегда первый.",
        "fields": {"title": ("str", "Название презентации"), "subtitle": ("str", "Подзаголовок"),
                   "author": ("str", "Автор / подразделение"), "date": ("str", "Дата")},
        "required": ["title"],
        "example": {"layout": "title", "title": "Итоги 2026 и план на 2027", "subtitle": "Стратегическая сессия правления",
                    "author": "Департамент стратегии", "date": "Декабрь 2026"},
    },
    "agenda": {
        "use": "Повестка, 3–7 пунктов. Нужна, если слайдов больше 8.",
        "fields": {"title": ("str", "Обычно «Повестка»"), "items": ("[str]", "Пункты повестки")},
        "required": ["items"],
        "example": {"layout": "agenda", "title": "Повестка", "items": ["Результаты года", "Проблемы", "План на 2027", "Решения"]},
    },
    "section": {
        "use": "Разделитель смысловых блоков.",
        "fields": {"title": ("str", "Название раздела"), "subtitle": ("str", "Пояснение"), "number": ("str", "Номер, напр. «02»")},
        "required": ["title"],
        "example": {"layout": "section", "number": "02", "title": "План на 2027", "subtitle": "Приоритеты и ресурсы"},
    },
    "bullets": {
        "use": "Заголовок-вывод + 3–6 тезисов. Не ставьте больше 3 таких слайдов подряд.",
        "fields": {"kicker": ("str", "Надзаголовок (тема, капслоком)"), "title": ("str", "Заголовок-вывод"),
                   "bullets": ("bullets", "Тезисы: строка или {text, sub:[…]} с подпунктами (до 3)")},
        "required": ["title", "bullets"],
        "example": {"layout": "bullets", "kicker": "Приоритеты", "title": "Три приоритета на 2027 год",
                    "bullets": [{"text": "Масштабировать **B2B** через партнёров", "sub": ["Цель: 40 партнёров"]},
                                "Перезапустить B2C-линейку", "Сократить cost-to-serve на 15%"]},
    },
    "two-column": {
        "use": "Сравнение: было/стало, проблема/решение, за/против. Правая колонка акцентная.",
        "fields": {"kicker": ("str", "Надзаголовок"), "title": ("str", "Заголовок-вывод"),
                   "left": ("column", "{heading, text | bullets}"), "right": ("column", "{heading, text | bullets}")},
        "required": ["title", "left", "right"],
        "example": {"layout": "two-column", "title": "Партнёрский канал окупился, офлайн — нет",
                    "left": {"heading": "Не сработало", "bullets": ["Офлайн-точки: окупаемость 4+ года"]},
                    "right": {"heading": "Сработало", "bullets": ["Партнёры: **+42%** продаж"]}},
    },
    "metrics": {
        "use": "2–4 ключевые цифры (KPI). Нужен source.",
        "fields": {"kicker": ("str", "Надзаголовок"), "title": ("str", "Заголовок-вывод"),
                   "metrics": ("metrics", "[{value, label, delta?, trend?: up|down|flat}]")},
        "required": ["title", "metrics"],
        "example": {"layout": "metrics", "title": "Выручка выросла на 18% при сохранении маржи",
                    "metrics": [{"value": "₽4,2 млрд", "label": "Выручка 2026", "delta": "+18% г/г", "trend": "up"},
                                {"value": "23,5%", "label": "EBITDA-маржа", "delta": "+0,4 п.п.", "trend": "up"}],
                    "source": "Управленческая отчётность"},
    },
    "chart": {
        "use": "Диаграмма: bar — сравнение, line — динамика, pie/doughnut — доли (≤6). Нужен source.",
        "fields": {"kicker": ("str", "Надзаголовок"), "title": ("str", "Заголовок-вывод о том, что видно на графике"),
                   "chart": ("chart", "{type: bar|line|pie|doughnut, categories:[…], series:[{name, values:[числа]}], unit?}"),
                   "takeaway": ("str", "Вывод в блоке справа (1–2 предложения)")},
        "required": ["title", "chart"],
        "example": {"layout": "chart", "title": "B2B обеспечил две трети прироста",
                    "chart": {"type": "bar", "categories": ["Q1", "Q2", "Q3"],
                              "series": [{"name": "B2B", "values": [520, 610, 680]}, {"name": "B2C", "values": [400, 390, 410]}],
                              "unit": "млн ₽"},
                    "takeaway": "B2C стагнирует третий квартал подряд.", "source": "Отчётность"},
    },
    "table": {
        "use": "Таблица до 8 строк × 6 колонок. Числа — числами. Нужен source.",
        "fields": {"kicker": ("str", "Надзаголовок"), "title": ("str", "Заголовок-вывод"), "columns": ("[str]", "Заголовки"),
                   "rows": ("rows", "Строки: массивы строк/чисел"), "highlightColumn": ("int", "Индекс колонки-акцента (с 0)")},
        "required": ["title", "columns", "rows"],
        "example": {"layout": "table", "title": "Инвестиции сконцентрированы на B2B",
                    "columns": ["Направление", "2026", "2027"], "rows": [["B2B", 120, 210], ["B2C", 90, 110]],
                    "highlightColumn": 2, "source": "Проект бюджета"},
    },
    "timeline": {
        "use": "Дорожная карта / этапы, 3–6 шагов.",
        "fields": {"kicker": ("str", "Надзаголовок"), "title": ("str", "Заголовок"),
                   "steps": ("steps", "[{label: срок, title, text?}]")},
        "required": ["title", "steps"],
        "example": {"layout": "timeline", "title": "Запуск в три этапа",
                    "steps": [{"label": "Q1 2027", "title": "Пилот", "text": "5 партнёров"},
                              {"label": "Q2 2027", "title": "Масштабирование"}, {"label": "Q3 2027", "title": "Вся РФ"}]},
    },
    "quote": {
        "use": "Цитата или ключевой тезис крупно (до 200 символов).",
        "fields": {"quote": ("str", "Текст"), "author": ("str", "Автор"), "role": ("str", "Должность / компания")},
        "required": ["quote"],
        "example": {"layout": "quote", "quote": "Партнёрская модель позволила выйти в регионы втрое быстрее.",
                    "author": "Ирина Смирнова", "role": "Директор по развитию"},
    },
    "image": {
        "use": "Картинка / скриншот / схема (PNG или JPG, путь относительно папки презентации).",
        "fields": {"kicker": ("str", "Надзаголовок"), "title": ("str", "Заголовок (без него — картинка на весь слайд)"),
                   "image": ("str", "Путь к файлу"), "caption": ("str", "Подпись")},
        "required": ["image"],
        "example": {"layout": "image", "title": "Новый интерфейс личного кабинета", "image": "assets/screen.png",
                    "caption": "Релиз 12.2026"},
    },
    "closing": {
        "use": "Финал: решения / следующие шаги (bullets) и контакты.",
        "fields": {"title": ("str", "Напр. «Решения, которые нужны сегодня»"), "subtitle": ("str", "Призыв к действию"),
                   "bullets": ("[str]", "Решения / шаги, до 5 — нумеруются"), "contacts": ("[str]", "Только контакты")},
        "required": ["title"],
        "example": {"layout": "closing", "title": "Решения, которые нужны сегодня",
                    "bullets": ["Утвердить бюджет 415 млн ₽", "Назначить владельца программы"], "contacts": ["strategy@company.ru"]},
    },
}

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
        if v.get("type") not in ("bar", "line", "pie", "doughnut"):
            errs.append(f"{path}.type: bar | line | pie | doughnut")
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
