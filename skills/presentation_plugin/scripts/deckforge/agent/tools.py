"""Инструменты агента. Каждый возвращает текст (render — ещё и картинки), никогда не бросает исключений наружу.

write_plan(plan_md)       бриф и «призрачная колода» -> замечания по заголовкам
write_design(design_md)   своя DESIGN.md -> контраст, шрифты, заглушка COMPANY
write_deck(deck_json)     вся колода -> сводка check_all (с источником)
edit_slides(edits)        replace / insert / delete / set по номерам слайдов -> сводка check_all
render(slides, detail)    PNG из собранного PPTX: до 4 полноразмерных или контакт-лист (+ до 2 полноразмерных слайдов
                          с геометрическими замечаниями проверки)
read_source(query, start, length)  поиск и чтение источника
finish(summary)           при 0 error — независимые рецензенты (до 2 раундов), затем финальная сборка
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import backend
from .llm import image_part, text_part

MAX_FULL = 4          # полноразмерных слайдов за один вызов render
MAX_HOTSPOTS = 2      # слайдов с геометрическими замечаниями, прикладываемых полноразмерно к контакт-листу
GEOM_CODES = ("overflow", "shrunk", "table_overflow", "chart_label", "wrap_number", "title_lines")
SHEET_PER = 12        # слайдов на одном контакт-листе
CHECK_LINES = 40      # строк в сводке check

S = {"type": "string"}
I = {"type": "integer"}


def _obj(props: dict, desc: dict | None = None) -> dict:
    p = {k: dict(v, **({"description": desc[k]} if desc and k in desc else {})) for k, v in props.items()}
    return {"type": "object", "properties": p, "required": list(props), "additionalProperties": False}


TOOL_SPECS = [
    {"name": "write_plan",
     "description": "Сохранить план: бриф (кому, зачем, главный вывод) и «призрачную колоду» — таблица "
                    "| № | макет | заголовок | мысль слайда |. Возвращает замечания по заголовкам.",
     "schema": _obj({"plan_md": S}, {"plan_md": "План в Markdown"})},
    {"name": "write_design",
     "description": "Записать свою DESIGN.md (YAML front matter: colors, typography, slides: company, confidentiality, "
                    "chartPalette, rules + короткая проза). Колода начнёт использовать её. Возвращает проверку контраста, шрифтов и заглушек.",
     "schema": _obj({"design_md": S}, {"design_md": "Полный текст DESIGN.md"})},
    {"name": "write_deck",
     "description": "Записать всю колоду deck.json целиком (строка с JSON: {\"meta\": {...}, \"slides\": [...]}). "
                    "Возвращает сводку проверки: сначала error, затем warn.",
     "schema": _obj({"deck_json": S}, {"deck_json": "Полный deck.json как текст JSON"})},
    {"name": "edit_slides",
     "description": "Точечные правки. Номера n относятся к колоде ДО этого вызова. op: replace — заменить слайд n "
                    "(value = JSON слайда); insert — вставить перед слайдом n (n = число слайдов + 1 — в конец); "
                    "delete — удалить слайд n; set — заменить одно поле слайда n по пути path "
                    "(например title, bullets[2], metrics[0].value, chart.categories[1], left.bullets[0]; value — JSON-значение "
                    "или просто текст). Неиспользуемые поля передавайте пустой строкой. Возвращает сводку проверки.",
     "schema": _obj({"edits": {"type": "array", "items": _obj(
         {"op": {"type": "string", "enum": ["replace", "insert", "delete", "set"]}, "n": I, "path": S, "value": S},
         {"op": "Операция", "n": "Номер слайда (с 1)", "path": "Путь к полю для set, иначе пустая строка",
          "value": "JSON слайда (replace/insert), значение поля (set) или пустая строка (delete)"})}})},
    {"name": "render",
     "description": "Собрать PPTX и показать слайды как PNG (то, что увидит пользователь). detail: full — по 1280x720 "
                    f"(не больше {MAX_FULL}); sheet — контакт-лист; auto — full для ≤{MAX_FULL} слайдов, иначе sheet. "
                    f"К контакт-листу сами прикладываются полноразмерные PNG до {MAX_HOTSPOTS} слайдов с геометрическими "
                    "замечаниями проверки (переполнение, ужатый кегль, таблица, подписи графика, разорванное число, заголовок в 3 строки). "
                    "slides: номера; пустой список — все.",
     "schema": _obj({"slides": {"type": "array", "items": I}, "detail": {"type": "string", "enum": ["auto", "full", "sheet"]}})},
    {"name": "read_source",
     "description": "Найти и прочитать фрагменты источника. query — слова или фраза для поиска (пустая строка — без поиска); "
                    "start/length — диапазон символов для чтения подряд (если query пустой).",
     "schema": _obj({"query": S, "start": I, "length": I})},
    {"name": "finish",
     "description": "Завершить работу: разрешено только при 0 error. Запускает независимых рецензентов (визуальный и по "
                    "источнику) и возвращает их серьёзные замечания; после правок снова вызовите finish. "
                    "summary — что сделано и что из замечаний сознательно не исправлено (и почему).",
     "schema": _obj({"summary": S})},
]
TOOL_NAMES = [t["name"] for t in TOOL_SPECS]

RENDER_CHECKLIST = ("Сверь каждый слайд с чек-листом: текст не обрезан и не наезжает на соседние блоки; число не оторвано "
                    "от единицы и не разорвано переносом; заголовок в 1–2 строки и на той же высоте, что на соседних слайдах; "
                    "нет мелкого текста и тесных таблиц; нет пустых половин слайда; подписи графиков читаются; нет заглушек "
                    "(COMPANY, TODO); одна мысль на слайд. Исправь найденное и перерендери только изменённые слайды.")

KNOWN_FONTS = {"arial", "helvetica", "liberation sans", "calibri", "carlito", "cambria", "caladea", "times new roman",
               "liberation serif", "segoe ui", "open sans", "selawik", "inter", "pt sans", "golos", "golos text",
               "montserrat", "manrope", "ibm plex sans", "onest", "noto sans", "georgia"}


# ---------------------------------------------------------------- рабочее пространство

class Workspace:
    """Состояние одного прогона агента: папка колоды, источник, версии, рендеры, раунды рецензии."""

    def __init__(self, out_dir, source_text: str = "", request: str = "", gw=None, reviewer: str | None = None,
                 reviewer_effort: str | None = None, design: str | None = None, max_review_rounds: int = 2,
                 slides_wanted: int | None = None, log=None, tag: str = ""):
        self.dir = Path(out_dir).resolve()
        self.agent_dir = self.dir / "agent"
        self.history_dir = self.agent_dir / "history"
        self.renders_dir = self.agent_dir / "renders"
        for d in (self.dir, self.agent_dir, self.history_dir, self.renders_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.source_text = source_text or ""
        self.request = request
        self.gw = gw
        self.reviewer = reviewer
        self.author: str | None = None   # модель автора: запасной рецензент выбирается не из её семейства
        self.reviewer_effort = reviewer_effort
        self.design_fixed = design          # дизайн, заданный пользователем (--design), или None
        self.max_review_rounds = max_review_rounds
        self.slides_wanted = slides_wanted
        self.log = log or (lambda *a: None)
        self.tag = tag                      # префикс файлов прогона: "" для make, "rev2-" для правок (не затирать прошлые)
        self.step = 0
        self.version = 1 if (self.dir / "deck.json").exists() else 0
        self.renders: list = []             # [{"id", "version", "slides", "announced_stale"}]
        self.review_round = 0
        self.reviews: list = []             # итоги раундов рецензии
        self.finish_summaries: list = []
        self.done = False
        self.finished_by_model = False
        self.final: dict | None = None
        self.last_check: dict | None = None
        self.events: list = []
        self.render_calls = {"sheet": 0, "full": 0}   # успешные вызовы render по виду
        self.full_views = 0                            # полноразмерных слайдов, показанных агенту (в том числе приложенных сами)
        self.hotspot_views = 0                         # из них приложены к контакт-листу автоматически
        self._last_snapshot = None

    @property
    def deck_path(self) -> Path:
        return self.dir / "deck.json"

    def snapshot(self, tool: str):
        if not self.deck_path.exists():
            return
        data = self.deck_path.read_bytes()
        if data == self._last_snapshot:
            return
        self._last_snapshot = data
        (self.history_dir / f"{self.tag}{self.step:03d}-{tool}.json").write_bytes(data)

    def stale_note(self) -> str:
        stale = [r for r in self.renders if r["version"] < self.version and not r["announced_stale"]]
        for r in stale:
            r["announced_stale"] = True
        if not stale:
            return ""
        ids = ", ".join(r["id"] for r in stale)
        return f"Рендеры {ids} выше устарели: колода изменилась после них (сейчас версия v{self.version})."

    def check(self) -> dict:
        res = backend.check(self.dir, self.source_text or None)
        self.last_check = res
        return res

    def finalize(self, reason: str) -> dict:
        """Финальная сборка: pptx, pdf, html, превью."""
        res = backend.build(self.dir)
        res["reason"] = reason
        self.final = res
        self.done = True
        return res


def result(parts, is_error=False) -> dict:
    if isinstance(parts, str):
        parts = [text_part(parts)]
    return {"content": parts, "is_error": is_error}


def format_issue(i: dict) -> str:
    where = f"сл.{i['slide']}" if i.get("slide") else "колода"
    el = f" · {i['element']}" if i.get("element") else ""
    return f"[{i['level']}] {where} {i.get('code') or ''}{el}: {i['msg']}"


def summarize_check(res: dict, limit: int = CHECK_LINES, prev: dict | None = None) -> str:
    issues = res.get("issues") or []
    by = {lv: [i for i in issues if i["level"] == lv] for lv in ("error", "warn", "info")}
    head = f"Проверка: {len(by['error'])} error, {len(by['warn'])} warn, {len(by['info'])} info."
    if prev is not None:
        pe = sum(1 for i in prev.get("issues") or [] if i["level"] == "error")
        pw = sum(1 for i in prev.get("issues") or [] if i["level"] == "warn")
        head += f" (было {pe} error, {pw} warn)"
    if not issues:
        return head + " Замечаний нет."
    lines = [format_issue(i) for i in by["error"] + by["warn"]]
    more = 0
    if len(lines) > limit:
        more = len(lines) - limit
        lines = lines[:limit]
    room = limit - len(lines)
    infos = by["info"][:max(0, room)]
    lines += [format_issue(i) for i in infos]
    tail = []
    if more:
        tail.append(f"… и ещё {more} error/warn (исправьте показанные и проверьте снова)")
    if len(infos) < len(by["info"]):
        tail.append(f"… info не показано: {len(by['info']) - len(infos)}")
    if by["error"]:
        tail.append("error блокируют finish и сборку. warn — исправьте или осознанно оставьте.")
    return "\n".join([head] + lines + tail)


# ---------------------------------------------------------------- write_plan

def _plan_rows(plan_md: str) -> list:
    rows, title_idx = [], None
    for line in plan_md.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) or not c for c in cells):
            continue
        low = [c.lower() for c in cells]
        if title_idx is None and any("заголов" in c or c == "title" for c in low):
            title_idx = next(k for k, c in enumerate(low) if "заголов" in c or c == "title")
            continue
        m = re.match(r"^\D{0,2}(\d{1,2})\D{0,2}$", cells[0]) if cells else None
        if m:
            k = title_idx if title_idx is not None and title_idx < len(cells) else (2 if len(cells) > 2 else len(cells) - 1)
            rows.append((int(m.group(1)), cells[k].replace("**", "").strip()))
    return rows


def title_remarks(n: int, title: str) -> list:
    out = []
    t = title.strip()
    L = len(t)
    if L > 75:
        out.append(f"сл.{n}: заголовок {L} симв. — больше 75, займёт 3 строки; сократите до ≤50")
    elif L > 50:
        out.append(f"сл.{n}: заголовок {L} симв. — вероятно 2 строки; цель ≤50")
    nums = re.findall(r"\d+(?:[.,]\d+)?", re.sub(r"(\d)\s?[–—-]\s?(\d)", r"\1\2", t))
    if len(nums) > 1:
        out.append(f"сл.{n}: в заголовке {len(nums)} числа — оставьте одно (или диапазон), остальное на слайд")
    if ";" in t or re.search(r":\s*\S+.*,.*\bи\b", t):
        out.append(f"сл.{n}: похоже на две мысли в заголовке («;» или «X: Y, Z и W») — оставьте одну")
    return out


def t_write_plan(ws: Workspace, a: dict) -> dict:
    plan = a.get("plan_md") or ""
    if not plan.strip():
        return result("План пуст.", True)
    (ws.agent_dir / "plan.md").write_text(plan, encoding="utf-8")
    rows = _plan_rows(plan)
    notes = []
    if not rows:
        notes.append("Таблица призрачной колоды не найдена (| № | макет | заголовок | мысль |) — заголовки не проверены.")
    seen = {}
    for n, title in rows:
        notes += title_remarks(n, title)
        key = title.lower()
        if key and key in seen:
            notes.append(f"сл.{n}: заголовок повторяет сл.{seen[key]}")
        seen.setdefault(key, n)
    if ws.slides_wanted and rows and abs(len(rows) - ws.slides_wanted) > 1:
        notes.append(f"В плане {len(rows)} слайдов, в запросе — {ws.slides_wanted}.")
    head = f"План сохранён ({len(rows)} слайдов в таблице)."
    return result(head + ("\nЗамечания по заголовкам:\n- " + "\n- ".join(notes) if notes else " Замечаний по заголовкам нет."))


# ---------------------------------------------------------------- write_design

def known_fonts() -> set:
    fams = set(KNOWN_FONTS)
    try:
        from deckforge import fontmetrics
        for attr in ("FAMILIES", "FONTS", "_FACES", "_RATIO"):
            v = getattr(fontmetrics, attr, None)
            if isinstance(v, dict):
                fams |= {str(k).lower() for k in v}
    except ImportError:
        pass
    return fams


def design_remarks(text: str) -> tuple:
    """-> (errors, warns) по тексту DESIGN.md."""
    from deckforge.design import contrast, is_hex, norm_hex, parse_design_md
    errs, warns = [], []
    d = parse_design_md(text)
    if not re.match(r"^\ufeff?---\r?\n", text):
        warns.append("Нет YAML front matter (--- … ---): цвета будут угаданы из прозы.")
    th = d["theme"]
    c = th["colors"]
    raw = (d["tokens"].get("colors") or {})
    for name in ("text", "ink", "body"):
        v = raw.get(name)
        if is_hex(v) and contrast(norm_hex(v), c["bg"]) < 4.5:
            warns.append(f"Цвет {name} {v} к фону {c['bg']}: контраст {contrast(norm_hex(v), c['bg']):.1f}:1 < 4.5 — движок заменит его.")
    if contrast(c["text"], c["bg"]) < 4.5:
        errs.append(f"Контраст текста к фону {contrast(c['text'], c['bg']):.1f}:1 < 4.5:1.")
    if contrast(c["muted"], c["bg"]) < 3:
        warns.append(f"Приглушённый текст {c['muted']} плохо читается на фоне ({contrast(c['muted'], c['bg']):.1f}:1).")
    if contrast(c["primary"], c["bg"]) < 3:
        warns.append(f"Акцент {c['primary']} слабо контрастен к фону ({contrast(c['primary'], c['bg']):.1f}:1).")
    fams = known_fonts()
    for role in ("heading", "body"):
        f = str(th["fonts"].get(role) or "")
        if f and f.lower() not in fams:
            warns.append(f"Шрифт {role} «{f}» не из установленных — при рендере будет подмена. Надёжно: Arial, Calibri, "
                         "Inter, PT Sans, Golos Text, Montserrat, Manrope, IBM Plex Sans, Onest, Noto Sans, Open Sans.")
    company = str(th.get("company") or "").strip()
    if not company or company.upper() in ("COMPANY", "КОМПАНИЯ", "ACME"):
        warns.append("slides.company не задано или заглушка — в футере каждого слайда будет «COMPANY». Укажите короткое название.")
    pal = th.get("palette") or []
    if len(pal) < 2:
        warns.append("В палитре графиков меньше 2 цветов — задайте slides.chartPalette.")
    return errs, warns, d


def t_write_design(ws: Workspace, a: dict) -> dict:
    if ws.design_fixed:
        return result(f"Дизайн задан пользователем ({ws.design_fixed}) — write_design недоступен.", True)
    text = a.get("design_md") or ""
    if not text.strip():
        return result("DESIGN.md пуст.", True)
    try:
        errs, warns, d = design_remarks(text)
    except Exception as e:  # noqa: BLE001
        return result(f"DESIGN.md не разобран: {e}", True)
    (ws.dir / "DESIGN.md").write_text(text, encoding="utf-8")
    msg = [f"DESIGN.md сохранён: «{d['meta']['name']}», фон {d['theme']['colors']['bg']}, текст {d['theme']['colors']['text']}, "
           f"акцент {d['theme']['colors']['primary']}, шрифты {d['theme']['fonts']['heading']} / {d['theme']['fonts']['body']}."]
    if ws.deck_path.exists():
        try:
            deck = json.loads(ws.deck_path.read_text(encoding="utf-8"))
            deck.setdefault("meta", {})["design"] = "DESIGN.md"
            _write_deck_file(ws, deck)
            ws.version += 1
            msg.append("meta.design колоды → DESIGN.md.")
            stale = ws.stale_note()
            if stale:
                msg.append(stale)
        except (ValueError, OSError):
            pass
    msg += [f"[error] {e}" for e in errs] + [f"[warn] {w}" for w in warns]
    if not errs and not warns:
        msg.append("Замечаний нет.")
    return result("\n".join(msg), bool(errs))


# ---------------------------------------------------------------- write_deck / edit_slides

def _json_error(text: str, e: json.JSONDecodeError) -> str:
    a, b = max(0, e.pos - 80), min(len(text), e.pos + 80)
    frag = text[a:b].replace("\n", "⏎")
    return f"JSON не разобран: строка {e.lineno}, столбец {e.colno}: {e.msg}. Фрагмент: …{frag}…"


def _normalize_meta(ws: Workspace, deck: dict):
    meta = deck.setdefault("meta", {})
    if ws.design_fixed:
        meta["design"] = ws.design_fixed
    elif (ws.dir / "DESIGN.md").exists():
        meta["design"] = "DESIGN.md"
    elif not meta.get("design"):
        meta["design"] = "corporate"
    meta.setdefault("lang", "ru")
    if not meta.get("title"):
        first = (deck.get("slides") or [{}])[0]
        meta["title"] = str(first.get("title") or "Презентация") if isinstance(first, dict) else "Презентация"


def _write_deck_file(ws: Workspace, deck: dict):
    ws.deck_path.write_text(json.dumps(deck, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        from deckforge import store
        store.snapshot(ws.dir)  # .history для deck.py undo
    except Exception:  # noqa: BLE001
        pass


def _after_change(ws: Workspace, head: str) -> dict:
    prev = ws.last_check
    ws.version += 1
    res = ws.check()
    parts = [head, summarize_check(res, prev=prev)]
    stale = ws.stale_note()
    if stale:
        parts.append(stale)
    return result("\n".join(parts))


def t_write_deck(ws: Workspace, a: dict) -> dict:
    text = a.get("deck_json") or ""
    try:
        deck = json.loads(text)
    except json.JSONDecodeError as e:
        return result(_json_error(text, e), True)
    if isinstance(deck, list):
        deck = {"slides": deck}
    if not isinstance(deck, dict) or not isinstance(deck.get("slides"), list):
        return result("Ожидался объект {\"meta\": {...}, \"slides\": [...]}.", True)
    _normalize_meta(ws, deck)
    _write_deck_file(ws, deck)
    return _after_change(ws, f"deck.json записан: {len(deck['slides'])} слайдов (v{ws.version + 1}).")


_PATH_TOKEN = re.compile(r"([A-Za-z_][\w-]*)|\[(\d+)\]")


def set_path(obj, path: str, value):
    toks = [(m.group(1), m.group(2)) for m in _PATH_TOKEN.finditer(path)]
    if not toks:
        raise ValueError(f"пустой путь «{path}»")
    cur = obj
    for k, (name, idx) in enumerate(toks):
        last = k == len(toks) - 1
        key = name if name is not None else int(idx)
        if isinstance(key, int):
            if not isinstance(cur, list) or not (0 <= key < len(cur) or (last and key == len(cur))):
                raise ValueError(f"в пути «{path}» нет элемента [{key}]")
            if last:
                if key == len(cur):
                    cur.append(value)
                else:
                    cur[key] = value
                return
            cur = cur[key]
        else:
            if not isinstance(cur, dict):
                raise ValueError(f"в пути «{path}» «{name}» применено не к объекту")
            if last:
                cur[name] = value
                return
            if name not in cur:
                nxt = toks[k + 1]
                cur[name] = [] if nxt[1] is not None else {}
            cur = cur[name]


def apply_edits(slides: list, edits: list) -> tuple:
    """-> (новые slides, описания правок). Номера — по колоде до вызова."""
    n0 = len(slides)
    out = [json.loads(json.dumps(s, ensure_ascii=False)) for s in slides]
    done = []

    def parse_slide(e):
        v = json.loads(e.get("value") or "")
        if not isinstance(v, dict) or not v.get("layout"):
            raise ValueError("value должен быть JSON-объектом слайда с полем layout")
        return v

    for e in edits:  # сначала правки на месте — номера не сдвигаются
        op, n = e.get("op"), int(e.get("n") or 0)
        if op in ("replace", "set", "delete") and not 1 <= n <= n0:
            raise ValueError(f"{op}: слайда {n} нет (в колоде {n0})")
        if op == "insert" and not 1 <= n <= n0 + 1:
            raise ValueError(f"insert: позиция {n} вне 1..{n0 + 1}")
        if op == "replace":
            out[n - 1] = parse_slide(e)
            done.append(f"сл.{n} заменён")
        elif op == "set":
            raw = e.get("value") or ""
            try:
                val = json.loads(raw)
            except json.JSONDecodeError:
                val = raw
            set_path(out[n - 1], e.get("path") or "", val)
            done.append(f"сл.{n}.{e.get('path')} изменён")
    structural = [(int(e["n"]), k, e) for k, e in enumerate(edits) if e.get("op") in ("insert", "delete")]
    # с конца, чтобы номера впереди не сдвигались; на одной позиции: сначала delete, затем insert в исходном порядке
    for n, k, e in sorted(structural, key=lambda t: (-t[0], 0 if t[2]["op"] == "delete" else 1, -t[1])):
        if e["op"] == "delete":
            out.pop(n - 1)
            done.append(f"сл.{n} удалён")
        else:
            out.insert(n - 1, parse_slide(e))
            done.append(f"вставлен слайд перед сл.{n}")
    bad = [e.get("op") for e in edits if e.get("op") not in ("replace", "insert", "delete", "set")]
    if bad:
        raise ValueError(f"неизвестные операции: {bad}")
    return out, done


def t_edit_slides(ws: Workspace, a: dict) -> dict:
    if not ws.deck_path.exists():
        return result("deck.json ещё нет — сначала write_deck.", True)
    edits = a.get("edits") or []
    if not edits:
        return result("Список правок пуст.", True)
    try:
        deck = json.loads(ws.deck_path.read_text(encoding="utf-8"))
        deck["slides"], done = apply_edits(deck.get("slides") or [], edits)
    except json.JSONDecodeError as e:
        return result(f"value не разобран как JSON: строка {e.lineno}, столбец {e.colno}: {e.msg}", True)
    except (ValueError, TypeError, KeyError) as e:
        return result(f"Правки не применены: {e}", True)
    _normalize_meta(ws, deck)
    _write_deck_file(ws, deck)
    return _after_change(ws, f"Применено: {'; '.join(done)}. Слайдов: {len(deck['slides'])} (v{ws.version + 1}).")


# ---------------------------------------------------------------- render

def t_render(ws: Workspace, a: dict) -> dict:
    if not ws.deck_path.exists():
        return result("deck.json ещё нет — сначала write_deck.", True)
    try:
        deck = json.loads(ws.deck_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return result(f"deck.json невалиден: {e}", True)
    from deckforge.layouts import validate_deck
    errs = validate_deck(deck)
    if errs:
        return result("Рендер невозможен, сначала исправьте структуру:\n- " + "\n- ".join(errs[:15]), True)
    n = len(deck.get("slides") or [])
    req = [int(x) for x in a.get("slides") or [] if 1 <= int(x) <= n]
    slides = sorted(set(req)) or list(range(1, n + 1))
    detail = a.get("detail") or "auto"
    if detail == "auto":
        detail = "full" if len(slides) <= MAX_FULL else "sheet"
    cut = []
    if detail == "full" and len(slides) > MAX_FULL:
        cut = slides[MAX_FULL:]
        slides = slides[:MAX_FULL]
    rid = f"{ws.tag}r{len(ws.renders) + 1}"
    out = ws.renders_dir / rid
    try:
        r = backend.render(ws.dir, slides, "sheet" if detail == "sheet" else "full", out)
    except Exception as e:  # noqa: BLE001
        return result(f"Рендер не удался: {e}", True)
    ws.renders.append({"id": rid, "version": ws.version, "slides": slides, "announced_stale": False})
    ws.render_calls[detail] += 1
    rng = _ranges(slides)
    head = f"Рендер {rid} · колода v{ws.version} · слайды {rng} · {'контакт-лист' if detail == 'sheet' else '1280x720'} · {r.get('backend')}"
    parts = [text_part(head)]
    pngs = {_slide_no(p): p for p in r.get("pngs") or []}
    hot, hot_rest = [], []
    if detail == "sheet":
        for sheet in r.get("sheets") or []:
            parts.append(image_part(sheet))
        if r.get("sheets"):
            found = geometry_hotspots(ws.dir, slides)
            hot, hot_rest = found[:MAX_HOTSPOTS], found[MAX_HOTSPOTS:]
        else:  # контакт-лист не построился (например, один слайд): показываем сами слайды
            shown = list(pngs.items())[:MAX_FULL]
            parts += [image_part(p) for _, p in shown]
            ws.full_views += len(shown)
        for num, _issues in hot:
            if num in pngs:
                parts += [text_part(f"Слайд {num} полноразмерно (есть геометрические замечания проверки):"), image_part(pngs[num])]
                ws.full_views += 1
                ws.hotspot_views += 1
    else:
        for num in slides:
            if num in pngs:
                parts += [text_part(f"Слайд {num}:"), image_part(pngs[num])]
                ws.full_views += 1
    notes = []
    if detail == "sheet":
        notes.append("Контакт-лист уменьшен: мелкий текст, подписи диаграмм, сноски и обрезку надёжно видно только "
                     f"на render(detail=\"full\") — открой так подозрительные слайды (до {MAX_FULL} за вызов).")
    if hot or hot_rest:
        notes.append("Геометрические замечания проверки: " + "; ".join(f"сл.{n}: {_hot_summary(iss)}" for n, iss in hot + hot_rest) + ".")
        if hot:
            notes.append(f"Полноразмерно приложен{'ы слайды' if len(hot) > 1 else ' слайд'} {_ranges([n for n, _ in hot])}: сверь замечания с картинкой."
                         + (f" Остальные ({_ranges([n for n, _ in hot_rest])}) открой отдельно: render(slides=[…], detail=\"full\")." if hot_rest else ""))
    if cut:
        notes.append(f"Показаны первые {MAX_FULL}; слайды {_ranges(cut)} запросите отдельно.")
    if r.get("fonts_missing"):
        notes.append("Внимание: шрифты подменены при рендере — " + ", ".join(r["fonts_missing"]) + ". Выберите установленный шрифт.")
    if r.get("empty_slides"):
        notes.append("Выглядят пустыми слайды: " + ", ".join(str(n) for n in r["empty_slides"]) + ".")
    notes += [f"Примечание рендера: {n}" for n in r.get("notes") or []]
    notes.append(RENDER_CHECKLIST)
    parts.append(text_part("\n".join(notes)))
    return result(parts)


def _slide_no(path) -> int:
    m = re.search(r"(\d+)\.png$", Path(path).name)
    return int(m.group(1)) if m else 0


def geometry_hotspots(deck_dir, slides) -> list:
    """Слайды из `slides` с геометрическими замечаниями warn/error (GEOM_CODES): [(номер, [Issue])], самые проблемные первыми.

    Порядок: есть error, затем число замечаний, затем номер слайда. Сбой проверки не мешает рендеру — тогда пусто."""
    try:
        issues = backend.layout_issues(deck_dir)
    except Exception:  # noqa: BLE001
        return []
    wanted = set(slides)
    by: dict = {}
    for i in issues:
        if i.get("code") in GEOM_CODES and i.get("level") in ("warn", "error") and i.get("slide") in wanted:
            by.setdefault(i["slide"], []).append(i)
    return sorted(by.items(), key=lambda kv: (not any(i["level"] == "error" for i in kv[1]), -len(kv[1]), kv[0]))


def _hot_summary(issues: list) -> str:
    seen, out = set(), []
    for i in issues:
        key = (i["code"], i.get("element") or "")
        if key not in seen:
            seen.add(key)
            out.append(f"{i['code']}" + (f" · {i['element']}" if i.get("element") else ""))
    return ", ".join(out[:4]) + (f" и ещё {len(out) - 4}" if len(out) > 4 else "")


def _ranges(nums) -> str:
    nums = sorted(nums)
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}–{nums[j]}")
        i = j + 1
    return ", ".join(out)


# ---------------------------------------------------------------- read_source

_PAGE = re.compile(r"\[стр\. (\d+)\]")


def _page_at(text: str, pos: int) -> str:
    last = None
    for m in _PAGE.finditer(text, 0, pos + 1):
        last = m.group(1)
    return f", стр. {last}" if last else ""


def t_read_source(ws: Workspace, a: dict) -> dict:
    src = ws.source_text
    if not src:
        return result("Источник не задан.", True)
    q = (a.get("query") or "").strip()
    if not q:
        start = max(0, int(a.get("start") or 0))
        length = min(15000, max(200, int(a.get("length") or 6000)))
        frag = src[start:start + length]
        return result(f"Источник, символы {start}–{start + len(frag)} из {len(src)}{_page_at(src, start)}:\n{frag}")
    low = src.lower()
    hits = []
    pos = low.find(q.lower())
    while pos >= 0 and len(hits) < 8:
        hits.append((pos, 99))
        pos = low.find(q.lower(), pos + len(q))
    if not hits:  # по словам: окна, где встречается больше всего слов запроса
        words = [w for w in re.findall(r"\w{3,}", q.lower())]
        stems = [w[:max(4, len(w) - 2)] for w in words]
        cand = {}
        for st in stems:
            for m in re.finditer(re.escape(st), low):
                b = m.start() // 600
                cand.setdefault(b, set()).add(st)
        best = sorted(cand.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:6]
        hits = [(b * 600, len(s)) for b, s in best if len(s) >= max(1, len(stems) // 2)]
    if not hits:
        return result(f"По запросу «{q}» ничего не найдено.")
    out, used = [], []
    for p, _score in sorted(hits):
        a0, b0 = max(0, p - 350), min(len(src), p + 650)
        if any(a0 < u1 and b0 > u0 for u0, u1 in used):
            continue
        used.append((a0, b0))
        out.append(f"--- символы {a0}–{b0}{_page_at(src, a0)} ---\n{src[a0:b0]}")
    return result(f"Найдено фрагментов: {len(out)}\n" + "\n".join(out))


# ---------------------------------------------------------------- finish

def t_finish(ws: Workspace, a: dict) -> dict:
    if not ws.deck_path.exists():
        return result("deck.json ещё нет — завершать нечего.", True)
    summary = a.get("summary") or ""
    ws.finish_summaries.append({"round": ws.review_round, "summary": summary, "step": ws.step})
    res = ws.check()
    errs = [i for i in res["issues"] if i["level"] == "error"]
    if errs:
        return result(f"Завершить нельзя: {len(errs)} error.\n" + summarize_check(res), True)
    if not ws.reviewer or ws.gw is None or ws.review_round >= ws.max_review_rounds:
        why = "рецензенты отключены" if not ws.reviewer else f"лимит раундов рецензии ({ws.max_review_rounds}) исчерпан"
        return _final(ws, f"Готово ({why}).")
    ws.review_round += 1
    from . import review
    t0 = time.time()
    try:
        rv = review.run_reviews(ws.gw, ws.reviewer, ws.dir, ws.source_text, ws.request, f"{ws.tag}{ws.review_round}",
                                ws.agent_dir, effort=ws.reviewer_effort, log=ws.log, author=getattr(ws, "author", None))
    except Exception as e:  # noqa: BLE001
        ws.reviews.append({"round": ws.review_round, "error": str(e), "kept": [], "dropped": []})
        return _final(ws, f"Рецензенты недоступны ({e}).")
    rv["round"] = ws.review_round
    rv["seconds"] = round(time.time() - t0, 1)
    ws.reviews.append(rv)
    kept = rv.get("kept") or []
    if not kept:
        return _final(ws, f"Раунд рецензии {ws.review_round}: серьёзных замечаний нет.")
    last = ws.review_round >= ws.max_review_rounds
    text = [f"Раунд рецензии {ws.review_round}/{ws.max_review_rounds}: {len(kept)} замечаний (blocker/major) "
            f"от независимых рецензентов{', ' + str(len(rv.get('dropped') or [])) + ' отброшено фильтром' if rv.get('dropped') else ''}.",
            review.format_issues(kept),
            "Исправь то, с чем согласен; рецензент может ошибаться — тогда не исправляй и объясни в summary. "
            "Не уплотняй слайды ради замечаний: лишнее — в notes. После правок проверь рендером изменённые слайды и снова вызови finish."
            + (" Это последний раунд: следующий finish соберёт колоду без рецензии." if last else "")]
    return result("\n".join(text))


def _final(ws: Workspace, head: str) -> dict:
    ws.finished_by_model = True
    fin = ws.finalize("finish")
    files = ", ".join(Path(f).name for f in fin["files"]) or "—"
    tail = ("\nПримечания сборки: " + "; ".join(fin["notes"])) if fin["notes"] else ""
    return result(f"{head} Сборка: {files}.{tail}\nРабота завершена.")


# ---------------------------------------------------------------- диспетчер

HANDLERS = {"write_plan": t_write_plan, "write_design": t_write_design, "write_deck": t_write_deck,
            "edit_slides": t_edit_slides, "render": t_render, "read_source": t_read_source, "finish": t_finish}


def dispatch(ws: Workspace, call: dict) -> dict:
    """call = {"id", "name", "args", "args_error"?} -> {"id", "name", "content", "is_error"}."""
    ws.step += 1
    name = call.get("name")
    t0 = time.time()
    if call.get("args_error"):
        r = result(f"Ошибка: {call['args_error']}. Повторите вызов с корректным JSON (ответ мог обрезаться по лимиту — "
                   "тогда передайте меньше за раз, например edit_slides).", True)
    elif name not in HANDLERS:
        r = result(f"Неизвестный инструмент «{name}». Доступны: {', '.join(TOOL_NAMES)}.", True)
    else:
        try:
            r = HANDLERS[name](ws, call.get("args") or {})
        except Exception as e:  # noqa: BLE001 — инструмент не должен ронять цикл
            r = result(f"Внутренняя ошибка инструмента {name}: {type(e).__name__}: {e}", True)
    ws.snapshot(name or "unknown")
    first = next((p["text"] for p in r["content"] if p.get("type") == "text"), "")
    ws.events.append({"step": ws.step, "tool": name, "is_error": r["is_error"], "seconds": round(time.time() - t0, 1),
                      "images": sum(1 for p in r["content"] if p.get("type") == "image"), "head": first[:160],
                      "args": _short_args(call.get("args") or {})})
    return {"id": call.get("id"), "name": name, "content": r["content"], "is_error": r["is_error"]}


def _short_args(a: dict) -> str:
    out = {}
    for k, v in a.items():
        if isinstance(v, str):
            out[k] = v if len(v) <= 60 else f"<{len(v)} симв.>"
        elif isinstance(v, list) and k == "edits":
            out[k] = [f"{e.get('op')} {e.get('n')}{(' ' + e.get('path')) if e.get('path') else ''}" for e in v if isinstance(e, dict)]
        else:
            out[k] = v
    return json.dumps(out, ensure_ascii=False)[:200]

