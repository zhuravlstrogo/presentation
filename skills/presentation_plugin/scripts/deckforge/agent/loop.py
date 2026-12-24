"""Агентный цикл: модель сама планирует, пишет deck.json, проверяет, смотрит рендер, правит и вызывает finish.

История только дописывается (кэш и сохранённые рассуждения). Лимиты: ходы, стоимость, время.
Журналы в DIR/agent/: calls.jsonl (шлюз), transcript.jsonl, history/ (снимки deck.json), review-N.json, report.md.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import backend, tools
from .llm import family as llm_family
from .llm import text_part

SKILL = Path(__file__).resolve().parents[3]          # skills/presentation_plugin
PROMPTS = SKILL / "prompts"
FULL_SOURCE_CHARS = 200_000

FALLBACK_SYSTEM = """Ты — сильный редактор и верстальщик деловых презентаций. Ты сам ведёшь работу инструментами,
как опытный консультант: план → черновик → проверка → взгляд на рендер → сокращение и правка → finish.

Порядок:
1. write_plan: бриф (аудитория, решение, главный вывод) и призрачная колода — таблица | № | макет | заголовок | мысль |.
   Заголовок — вывод одной фразой, обычно ≤50 знаков, без перечня чисел.
2. write_design (если дизайн не задан): своя DESIGN.md под тему — палитра, шрифт Arial,
   slides.company (реальное название организации или проекта), chartPalette.
3. write_deck: deck.json целиком. Мало слов на слайде, полные простые предложения, одна мысль, числа только нужные,
   уточнения — в notes (3–5 предложений живой речи); неопределённость и противоречия источника — на слайде. У слайдов с данными — source.
4. Исправь все error из проверки; warn — по смыслу.
5. render: посмотри все слайды (контакт-лист), затем подозрительные полноразмерно. Исправляй edit_slides.
6. finish: независимые рецензенты пришлют серьёзные замечания; исправь, с чем согласен, и снова finish.

Цифры и факты — только из источника. Не выдумывай. Пиши по-русски.

{{style}}

Макеты deck.json:
{{layouts}}

{{design_rules}}

Палитры:
{{palettes}}
"""


# ---------------------------------------------------------------- источник

def load_source(path) -> str:
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".pdf":
        try:
            import pymupdf
        except ImportError:
            try:
                import fitz as pymupdf
            except ImportError:
                raise RuntimeError("Для PDF нужен pymupdf (pip install pymupdf) или передайте текст (.txt/.md)") from None
        doc = pymupdf.open(str(p))
        out = [f"[стр. {i}]\n{pg.get_text().strip()}" for i, pg in enumerate(doc, 1)]
        doc.close()
        return "\n\n".join(out)
    if ext in (".docx", ".xlsx", ".xlsm", ".pptx"):
        from deckforge.extract import extract
        return extract(p)
    return p.read_text(encoding="utf-8-sig", errors="replace")


def load_sources(paths) -> str:
    paths = [Path(p) for p in paths or []]
    if not paths:
        return ""
    if len(paths) == 1:
        return load_source(paths[0])
    return "\n\n".join(f"=== Источник {k}: {p.name} ===\n{load_source(p)}" for k, p in enumerate(paths, 1))


def source_toc(text: str, limit: int = 160) -> str:
    lines, pos = [], 0
    for line in text.splitlines(keepends=True):
        s = line.strip()
        if s and len(s) < 120 and (s.startswith("#") or re.match(r"^(\d+(\.\d+)*\.?|[IVX]+\.)\s+\S", s) or s.startswith("=== Источник")
                                   or s.startswith("[стр.")):
            lines.append(f"{pos:>7}  {s}")
        pos += len(line)
    if len(lines) > limit:
        step = len(lines) / limit
        lines = [lines[int(k * step)] for k in range(limit)]
    return "\n".join(lines)


def slides_in_request(request: str) -> int | None:
    m = re.search(r"(\d{1,2})\s*(?:-|–)?\s*(?:слайд|slide)", request or "", re.I)
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- системный промпт

def _read(p: Path, limit: int | None = None) -> str:
    if not p.is_file():
        return ""
    t = p.read_text(encoding="utf-8")
    return t if limit is None or len(t) <= limit else t[:limit] + "\n…[обрезано]"


def design_rules_text(design: str | None, base=None) -> str:
    """Правила заданного дизайна для промпта. base — папка колоды: относительный путь дизайна ищется и от неё."""
    if design:
        try:
            from deckforge.design import load_design
            d = load_design(design, base=base)
            t = d["theme"]
            return (f"Дизайн задан пользователем: «{d['meta']['name']}» ({design}). Не вызывай write_design; meta.design выставится сам.\n"
                    f"Цвета: {json.dumps(t['colors'], ensure_ascii=False)}; шрифты: {t['fonts']['heading']} / {t['fonts']['body']}; "
                    f"правила: {json.dumps(t['rules'], ensure_ascii=False)}\n{d['prose'][:5000]}")
        except Exception as e:  # noqa: BLE001
            return f"Дизайн задан пользователем: {design} (не прочитан: {e})."
    return ("Дизайн не задан: сделай свою DESIGN.md под тему колоды через write_design (формат — как в образце DESIGN.md). "
            "Шрифт — Arial; slides.company — реальное название организации или проекта, не «COMPANY».")


def build_system_prompt(request: str, design: str | None, slides: int | None, log=None, base=None) -> str:
    f = PROMPTS / "agent_system.md"
    if f.is_file():
        tpl = f.read_text(encoding="utf-8")
    else:
        if log:
            log(f"ВНИМАНИЕ: нет {f} — используется встроенный минимальный системный промпт")
        tpl = FALLBACK_SYSTEM
    try:
        from deckforge.layouts import catalog_text
        layouts = catalog_text()
    except Exception:  # noqa: BLE001
        layouts = ""
    values = {
        "style": _read(SKILL / "guide" / "style.md"),
        "layouts": layouts,
        "example_deck": _read(SKILL / "guide" / "example" / "deck.json"),
        "example_design": _read(SKILL / "guide" / "example" / "DESIGN.md"),
        "palettes": _read(SKILL / "designs" / "palettes.md"),
        "design_rules": design_rules_text(design, base),
        "request": request or "",
        "slides": str(slides) if slides else "8–12",
    }
    missing = []

    def rep(m):
        k = m.group(1).strip()
        if k in values:
            if not values[k]:
                missing.append(k)
            return values[k]
        missing.append(k)
        return ""
    out = re.sub(r"\{\{\s*([\w.-]+)\s*\}\}", rep, tpl)
    if missing and log:
        log("Плейсхолдеры без значения: " + ", ".join(sorted(set(missing))))
    return re.sub(r"\n{3,}", "\n\n", out).strip()


# ---------------------------------------------------------------- цикл

class Transcript:
    def __init__(self, path: Path):
        self.path = path

    def write(self, rec: dict):
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _parts_text(parts, limit=1500) -> str:
    t = " ".join(p["text"] if p.get("type") == "text" else f"<img {Path(p.get('path', '')).name}>" for p in parts)
    return t if len(t) <= limit else t[:limit] + "…"


def _calls_brief(calls) -> list:
    return [{"name": c["name"], "args": tools._short_args(c.get("args") or {})} for c in calls]


class AgentRun:
    def __init__(self, gw, ws: tools.Workspace, model: str, effort: str | None, max_turns: int = 40,
                 max_cost: float = 10.0, max_minutes: float = 60.0, log=print):
        self.gw, self.ws, self.model, self.effort = gw, ws, model, effort
        self.max_turns, self.max_cost, self.max_minutes = max_turns, max_cost, max_minutes
        self.log = log
        self.transcript = Transcript(ws.agent_dir / "transcript.jsonl")
        self.turns = 0
        self.stop_reason = ""
        self.t0 = time.time()
        self.warned = set()
        self.texts: list = []

    def _elapsed_min(self) -> float:
        return (time.time() - self.t0) / 60

    def _budget_note(self) -> str:
        notes = []
        left = self.max_turns - self.turns
        cost = self.gw.totals["cost"]
        if left <= 5 and "turns" not in self.warned:
            self.warned.add("turns")
            notes.append(f"Осталось ходов: {left}. Доведи колоду до 0 error и вызови finish.")
        if cost >= 0.8 * self.max_cost and "cost" not in self.warned:
            self.warned.add("cost")
            notes.append(f"Израсходовано ${cost:.2f} из ${self.max_cost:.2f}. Заверши правки и вызови finish.")
        if self._elapsed_min() >= 0.8 * self.max_minutes and "time" not in self.warned:
            self.warned.add("time")
            notes.append(f"Прошло {self._elapsed_min():.0f} из {self.max_minutes:.0f} мин. Заверши работу вызовом finish.")
        return " ".join(notes)

    def run(self, system: str, first_user: list) -> dict:
        (self.ws.agent_dir / "system_prompt.md").write_text(system, encoding="utf-8")
        history = [{"role": "user", "content": first_user}]
        self.transcript.write({"turn": 0, "run": self.ws.tag.rstrip("-") or "make", "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                               "model": self.model, "role": "user", "text": _parts_text(first_user, 3000)})
        nudges = refusals = 0
        while not self.ws.done:
            if self.turns >= self.max_turns:
                self.stop_reason = f"лимит ходов ({self.max_turns})"
                break
            if self.gw.totals["cost"] >= self.max_cost:
                self.stop_reason = f"лимит стоимости (${self.max_cost})"
                break
            if self._elapsed_min() >= self.max_minutes:
                self.stop_reason = f"лимит времени ({self.max_minutes} мин)"
                break
            self.turns += 1
            try:
                t = self.gw.complete(self.model, system, history, tools.TOOL_SPECS, self.effort, stage=f"agent#{self.turns}")
            except Exception as e:  # noqa: BLE001
                self.stop_reason = f"ошибка шлюза: {e}"
                self.log(f"[ход {self.turns}] {self.stop_reason}")
                break
            u = t["usage"]
            self.log(f"[ход {self.turns}] {t['seconds']:.0f} с, ${t['cost']:.3f} (всего ${self.gw.totals['cost']:.2f}), "
                     f"вход {u['in']} (кэш {u['cached']}), выход {u['out']} → "
                     + (", ".join(c["name"] for c in t["calls"]) or (t["stop"] or "текст")))
            if t["refusal"] and not t["calls"]:
                refusals += 1
                self.transcript.write({"turn": self.turns, "role": "assistant", "refusal": True, "text": t["text"][:500]})
                if refusals >= 2:
                    self.stop_reason = "модель отказалась отвечать (refusal)"
                    break
                continue  # повтор того же запроса: историю не трогаем
            history.append(t["assistant"])
            if t["text"].strip():
                self.texts.append(t["text"].strip())
            self.transcript.write({"turn": self.turns, "role": "assistant", "text": t["text"][:4000],
                                   "reasoning": (t.get("reasoning") or "")[:4000], "calls": _calls_brief(t["calls"]),
                                   "usage": u, "cost": round(t["cost"], 5), "seconds": round(t["seconds"], 1), "stop": t["stop"]})
            if not t["calls"]:
                nudges += 1
                if nudges > 2:
                    self.stop_reason = "модель перестала вызывать инструменты"
                    break
                msg = ("Ответ обрезан по лимиту длины. Передавай меньше за один вызов (edit_slides по частям)." if t["truncated"] else
                       "Работа не завершена: продолжай инструментами. Завершение — только вызовом finish.")
                history.append({"role": "user", "content": [text_part(msg)]})
                self.transcript.write({"turn": self.turns, "role": "user", "text": msg})
                continue
            results = []
            for c in t["calls"]:
                if self.ws.done:  # finish уже собрал колоду — остальные вызовы не выполняем
                    results.append({"id": c["id"], "name": c["name"], "content": [text_part("Не выполнено: работа завершена.")],
                                    "is_error": True})
                    continue
                r = tools.dispatch(self.ws, c)
                results.append(r)
                self.log(f"    {c['name']}: {'ОШИБКА ' if r['is_error'] else ''}{_parts_text(r['content'], 200)}")
            note = self._budget_note()
            entry = {"role": "tool", "results": results}
            if note:
                entry["note"] = [text_part(note)]
            history.append(entry)
            self.transcript.write({"turn": self.turns, "role": "tool",
                                   "results": [{"name": r["name"], "is_error": r["is_error"], "text": _parts_text(r["content"])}
                                               for r in results], "note": note or None})
        if self.ws.done and not self.stop_reason:
            self.stop_reason = "finish"
        if not self.ws.done:
            self.log(f"Цикл остановлен: {self.stop_reason}. Финальная проверка и сборка.")
            try:
                res = self.ws.check()
                errs = sum(1 for i in res["issues"] if i["level"] == "error")
                self.ws.finalize(f"без finish: {self.stop_reason}" + (f"; осталось {errs} error" if errs else ""))
            except Exception as e:  # noqa: BLE001
                self.ws.final = {"files": [], "notes": [f"сборка не удалась: {e}"], "reason": self.stop_reason}
        return self.summary()

    def summary(self) -> dict:
        tot = self.gw.totals
        split = cost_split(self.gw)
        chk = _count(i["level"] for i in (self.ws.last_check or {}).get("issues") or [])
        return {"turns": self.turns, "stop": self.stop_reason, "finished_by_model": self.ws.finished_by_model,
                "cost": round(tot["cost"], 4), "cost_agent": round(split["agent"]["cost"], 4),
                "cost_reviewers": round(split["reviewers"]["cost"], 4), "minutes": round(self._elapsed_min(), 1),
                "tokens": {k: tot[k] for k in ("in", "cached", "out", "reasoning")},
                "renders": dict(self.ws.render_calls), "full_views": self.ws.full_views,
                "check": {lv: chk.get(lv, 0) for lv in ("error", "warn", "info")},
                "by_stage": self.gw.by_stage, "files": [str(f) for f in (self.ws.final or {}).get("files") or []]}


# ---------------------------------------------------------------- отчёт

def cost_split(gw) -> dict:
    """Стоимость и вызовы шлюза раздельно: агент (stage agent#N) и рецензенты (review_visual, review_content)."""
    out = {"agent": {"cost": 0.0, "calls": 0}, "reviewers": {"cost": 0.0, "calls": 0}, "other": {"cost": 0.0, "calls": 0}}
    for st, v in gw.by_stage.items():
        k = "agent" if st == "agent" else "reviewers" if st.startswith("review") else "other"
        out[k]["cost"] += v["cost"]
        out[k]["calls"] += v["calls"]
    return out


def check_summary(issues: list) -> list:
    """Итоговая сводка check: строки «error N: код ×n, …» по уровням (уровни без замечаний — «0»)."""
    lines = []
    for lv in ("error", "warn", "info"):
        by = _count(i.get("code") or "?" for i in issues if i["level"] == lv)
        n = sum(by.values())
        codes = ", ".join(f"{c} ×{k}" for c, k in sorted(by.items(), key=lambda kv: (-kv[1], kv[0])))
        lines.append(f"- {lv} {n}" + (f": {codes}" if codes else ""))
    return lines


def write_report(ws: tools.Workspace, run: AgentRun | None, meta: dict, gw) -> Path:
    L = [f"# Отчёт агента deckagent", ""]
    for k, v in meta.items():
        L.append(f"- **{k}:** {v}")
    split = cost_split(gw)
    if run is not None:
        s = run.summary()
        rc = ws.render_calls
        L += ["", "## Итог", "",
              f"- Завершение: {'моделью через finish' if ws.finished_by_model else 'без finish — ' + (s['stop'] or '?')}",
              f"- Ходов модели: {s['turns']}; вызовов инструментов: {len(ws.events)} "
              f"({', '.join(f'{k} {v}' for k, v in _count(e['tool'] for e in ws.events).items())})",
              f"- Рендеров агента: {rc['sheet'] + rc['full']} (контакт-листов {rc['sheet']}, полноразмерных {rc['full']}); "
              f"полноразмерных просмотров слайдов: {ws.full_views}"
              + (f" (из них {ws.hotspot_views} приложены к контакт-листу из-за геометрических замечаний)" if ws.hotspot_views else ""),
              f"- Рендеров для рецензентов: {len(ws.reviews)} (по одному на раунд, все слайды)",
              f"- Время: {s['minutes']} мин",
              f"- Стоимость: агент ${split['agent']['cost']:.2f} ({split['agent']['calls']} вызовов), "
              f"рецензенты ${split['reviewers']['cost']:.2f} ({split['reviewers']['calls']} вызовов)"
              + (f", прочее ${split['other']['cost']:.2f}" if split["other"]["calls"] else "")
              + f"; всего ${s['cost']:.2f}"]
    L += ["", "## Токены и стоимость по этапам", "", "| Этап | Вызовов | Вход | Кэш | Выход | Рассуждения | $ | с |", "|---|---|---|---|---|---|---|---|"]
    for st, v in sorted(gw.by_stage.items()):
        L.append(f"| {st} | {v['calls']} | {v['in']} | {v['cached']} | {v['out']} | {v['reasoning']} | {v['cost']:.3f} | {v['seconds']:.0f} |")
    t = gw.totals
    L.append(f"| **всего** | {t['calls']} | {t['in']} | {t['cached']} | {t['out']} | {t['reasoning']} | {t['cost']:.3f} | {t['seconds']:.0f} |")
    if ws.last_check is not None:
        iss = ws.last_check.get("issues") or []
        L += ["", "## Финальная проверка (check)", ""] + check_summary(iss) + [""]
        L += [f"- {tools.format_issue(i)}" for i in iss if i["level"] in ("error", "warn")][:40]
    if ws.reviews:
        L += ["", "## Рецензии", ""]
        for rv in ws.reviews:
            L.append(f"### Раунд {rv.get('round')} ({rv.get('model', '')}, ${rv.get('cost', 0):.2f}, {rv.get('seconds', 0)} с)")
            if rv.get("error") or rv.get("errors"):
                L.append(f"- Ошибки: {rv.get('error') or '; '.join(rv.get('errors'))}")
            for note in rv.get("notes") or []:
                L.append(f"- {note}")
            kept, dropped = rv.get("kept") or [], rv.get("dropped") or []
            L.append(f"- Передано агенту: {len(kept)}; отброшено фильтром: {len(dropped)}"
                     + (f" ({'; '.join(f'{k} ×{v}' for k, v in _count(d.get('reason', '?') for d in dropped).items())})" if dropped else ""))
            from .review import format_issues
            if kept:
                L += ["", "```", format_issues(kept), "```"]
            nxt = [f for f in ws.finish_summaries if f["round"] == rv.get("round")]
            if nxt:
                L += ["", "Что сделал агент (summary следующего finish):", "", "> " + nxt[-1]["summary"].replace("\n", "\n> ")]
            L.append("")
    if ws.finish_summaries:
        L += ["", "## Summary первого finish", "", "> " + ws.finish_summaries[0]["summary"].replace("\n", "\n> ")]
    if ws.final:
        L += ["", "## Сборка", "", f"Причина: {ws.final.get('reason')}", ""]
        L += [f"- {f}" for f in ws.final.get("files") or []]
        L += [f"- ! {n}" for n in ws.final.get("notes") or []]
    if ws.events:
        L += ["", "## Хронология вызовов", "", "| # | Инструмент | Аргументы | Результат | с |", "|---|---|---|---|---|"]
        for e in ws.events:
            head = e["head"].replace("|", "/").replace("\n", " ")
            L.append(f"| {e['step']} | {e['tool']}{' ✗' if e['is_error'] else ''} | {e['args'].replace('|', '/')[:90]} | "
                     f"{head[:110]}{' +' + str(e['images']) + ' img' if e['images'] else ''} | {e['seconds']} |")
    if run is not None and run.texts:
        L += ["", "## Последнее сообщение модели", "", run.texts[-1][:3000]]
    p = ws.agent_dir / (f"report-{ws.tag.rstrip('-')}.md" if ws.tag else "report.md")
    p.write_text("\n".join(L) + "\n", encoding="utf-8")
    return p


def _reviewer_label(reviewer, effort) -> str:
    return f"{reviewer} (effort {effort or 'по умолчанию'})" if reviewer else "нет"


def _count(it) -> dict:
    out = {}
    for x in it:
        out[x] = out.get(x, 0) + 1
    return out


# ---------------------------------------------------------------- сценарии

def default_reviewer(model: str) -> str:
    """Рецензент — модель другого семейства: для anthropic/* — openai/gpt-6.1-sol, для openai/* и прочих — anthropic/claude-opus-5-5."""
    return "openai/gpt-6.1-sol" if llm_family(model) == "anthropic" else "anthropic/claude-opus-5-5"


def _first_user_make(request: str, source: str, names: list, design: str | None, slides: int | None) -> list:
    parts = [f"Запрос: {request}"]
    if slides:
        parts.append(f"Слайдов: {slides}.")
    parts.append(f"Дизайн: {'задан пользователем — ' + design if design else 'не задан, сделай свою DESIGN.md через write_design'}.")
    if not source:
        parts.append("Источника нет: работай только с запросом и не выдумывай цифры.")
    elif len(source) <= FULL_SOURCE_CHARS:
        parts.append(f"Источник ({', '.join(names)}; {len(source)} символов) целиком:\n<<<ИСТОЧНИК\n{source}\nИСТОЧНИК>>>")
    else:
        parts.append(f"Источник ({', '.join(names)}; {len(source)} символов) слишком велик, чтобы дать целиком. "
                     f"Оглавление (смещение в символах и заголовок) ниже; читай нужное через read_source.\n{source_toc(source)}\n"
                     f"Начало источника:\n{source[:20000]}")
    parts.append("Работай инструментами. Работа завершается только вызовом finish.")
    return [text_part("\n\n".join(parts))]


def make(gw, out_dir, sources, request, model, effort=None, reviewer=None, reviewer_effort=None, design=None,
         max_turns=40, max_cost=10.0, max_minutes=60.0, review_rounds=2, log=print) -> dict:
    out = Path(out_dir).resolve()
    if (out / "deck.json").exists():
        raise FileExistsError(f"{out / 'deck.json'} уже есть — для правки используйте revise")
    source = load_sources(sources)
    slides = slides_in_request(request)
    ws = tools.Workspace(out, source, request, gw, reviewer, reviewer_effort, design, review_rounds, slides, log)
    ws.author = model
    if source:
        (ws.agent_dir / "source.txt").write_text(source, encoding="utf-8")
    warnings = []
    system = build_system_prompt(request, design, slides, log=lambda m: (warnings.append(m), log(m)))
    run = AgentRun(gw, ws, model, effort, max_turns, max_cost, max_minutes, log)
    names = [Path(s).name for s in sources or []]
    try:
        s = run.run(system, _first_user_make(request, source, names, design, slides))
    finally:
        meta = {"Команда": "make", "Модель": f"{model} (effort {effort or 'по умолчанию'})", "Рецензент": _reviewer_label(reviewer, reviewer_effort),
                "Запрос": request, "Источник": ", ".join(str(x) for x in sources or []) or "—", "Папка": str(out),
                "Предупреждения": "; ".join(warnings) or "нет"}
        rp = write_report(ws, run, meta, gw)
    s["report"] = str(rp)
    return s


def revise(gw, deck_dir, request, model, sources=None, effort=None, reviewer=None, reviewer_effort=None,
           max_turns=25, max_cost=5.0, max_minutes=40.0, review_rounds=1, log=print) -> dict:
    d = Path(deck_dir).resolve()
    if not (d / "deck.json").exists():
        raise FileNotFoundError(f"нет {d / 'deck.json'}")
    src_file = d / "agent" / "source.txt"
    source = load_sources(sources) if sources else (src_file.read_text(encoding="utf-8") if src_file.exists() else "")
    deck = json.loads((d / "deck.json").read_text(encoding="utf-8"))
    design_meta = (deck.get("meta") or {}).get("design") or "corporate"
    design = None if (d / "DESIGN.md").exists() and design_meta == "DESIGN.md" else design_meta
    k = 1 + len(list((d / "agent").glob("report-rev*.md")))
    ws = tools.Workspace(d, source, request, gw, reviewer, reviewer_effort, design, review_rounds, None, log, tag=f"rev{k}-")
    ws.author = model
    ws.version = 1
    warnings = []
    system = build_system_prompt(request, design, None, log=lambda m: (warnings.append(m), log(m)), base=d)
    parts = [f"Правка готовой презентации. Запрос на правку: {request}",
             "Текущий deck.json:\n" + json.dumps(deck, ensure_ascii=False, indent=1)]
    if (d / "DESIGN.md").exists():
        parts.append("Текущая DESIGN.md:\n" + (d / "DESIGN.md").read_text(encoding="utf-8"))
    if source:
        parts.append(f"Источник ({len(source)} символов):\n<<<ИСТОЧНИК\n{source[:FULL_SOURCE_CHARS]}\nИСТОЧНИК>>>"
                     if len(source) <= FULL_SOURCE_CHARS else f"Источник велик; оглавление:\n{source_toc(source)}\nчитай через read_source.")
    parts.append("Меняй только то, что просят (edit_slides), проверь рендером изменённые слайды и вызови finish.")
    run = AgentRun(gw, ws, model, effort, max_turns, max_cost, max_minutes, log)
    try:
        s = run.run(system, [text_part("\n\n".join(parts))])
    finally:
        meta = {"Команда": "revise", "Модель": f"{model} (effort {effort or 'по умолчанию'})", "Рецензент": _reviewer_label(reviewer, reviewer_effort),
                "Запрос": request, "Папка": str(d), "Предупреждения": "; ".join(warnings) or "нет"}
        rp = write_report(ws, run, meta, gw)
    s["report"] = str(rp)
    return s


def review_only(gw, deck_dir, sources, reviewer, request="", effort=None, log=print) -> dict:
    from . import review
    d = Path(deck_dir).resolve()
    src_file = d / "agent" / "source.txt"
    source = load_sources(sources) if sources else (src_file.read_text(encoding="utf-8") if src_file.exists() else "")
    (d / "agent").mkdir(exist_ok=True)
    rv = review.run_reviews(gw, reviewer, d, source, request, "standalone", d / "agent", effort=effort, log=log)
    txt = [f"# Рецензия {d.name}", "", f"Рецензент: {reviewer}; ${rv['cost']:.2f}; {rv['seconds']} с", ""]
    if rv["errors"]:
        txt.append("Ошибки: " + "; ".join(rv["errors"]))
    txt += [f"Примечание: {n}" for n in rv.get("notes") or []]
    txt += ["## Замечания (blocker/major)", "", review.format_issues(rv["kept"]) or "нет", "",
            f"## Отброшено фильтром: {len(rv['dropped'])}", ""]
    txt += [f"- [{x['severity']}] сл.{x['slide']} {x['class']}: {x['description'][:200]} — {x['reason']}" for x in rv["dropped"]]
    p = d / "agent" / "review-standalone.md"
    p.write_text("\n".join(txt) + "\n", encoding="utf-8")
    rv["report"] = str(p)
    return rv


__all__ = ["make", "revise", "review_only", "AgentRun", "build_system_prompt", "load_sources", "default_reviewer", "backend"]
