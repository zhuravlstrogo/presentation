#!/usr/bin/env python3
"""deckagent — агент, который сам делает презентацию через API шлюза LiteLLM (как Codex): пишет deck.json,
проверяет, смотрит рендер PPTX, правит; затем независимые рецензенты и финальная сборка.

  deckagent.py make --source FILE [--source FILE2] --request "кому, зачем, сколько слайдов" --out DIR
                    [--model anthropic/claude-opus-5-5] [--effort high] [--reviewer openai/gpt-6.1-sol | none] [--reviewer-effort high]
                    [--design corporate|путь] [--max-turns 40] [--max-cost 10] [--max-minutes 60] [--env .env]
  deckagent.py revise DIR --request "что поменять" [--model …] [--source FILE]
  deckagent.py review DIR [--source FILE] [--reviewer …] [--reviewer-effort …]

Effort (--effort, --reviewer-effort: none | minimal | low | medium | high | xhigh | max) по умолчанию: anthropic/* — high;
openai/gpt-6.1-sol — high (xhigh — флагом); gemini/* и прочие — medium. Модель принимает не всё: лишнее приводится к допустимому.
Рецензент по умолчанию — модель другого семейства: для anthropic/* — openai/gpt-6.1-sol, для openai/* и прочих — anthropic/claude-opus-5-5.
Ключ и URL берутся из .env (API_KEY, URL), который ищется вверх от текущей папки. Для рендера PNG нужны LibreOffice и pymupdf.
Журналы и отчёт: DIR/agent/ (calls.jsonl, transcript.jsonl, history/, review-N.json, report.md).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from deckforge.agent import loop  # noqa: E402
from deckforge.agent.llm import EFFORTS, clamp_effort, find_env, gateway_from_env  # noqa: E402

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

DEFAULT_MODEL = "anthropic/claude-opus-5-5"


def log(msg: str):
    print(msg, flush=True)


def _reviewer(a) -> str | None:
    r = (a.reviewer or "").strip()
    if r.lower() in ("none", "no", "off", "-"):
        return None
    return r or loop.default_reviewer(a.model)


def resolve_effort(model: str, requested: str | None) -> str:
    """Effort запроса или по умолчанию для модели, приведённый к допустимому ею. «none» — без рассуждений, как есть."""
    if requested and requested.lower() == "none":
        return "none"
    return clamp_effort(model, requested)


def _effort_note(model: str, requested: str | None, eff: str) -> str:
    return f"{eff} (запрошено {requested}: {model} принимает не выше {eff})" if requested and requested.lower() != eff else eff


def _design_arg(design: str | None) -> str | None:
    """--design: имя встроенного дизайна остаётся именем; путь (от текущей папки) — абсолютным путём к DESIGN.md.
    Без этого относительный путь потерялся бы: инструменты агента работают с папкой колоды."""
    if not design:
        return None
    p = Path(design).expanduser()
    f = p / "DESIGN.md" if p.is_dir() else p
    if f.is_file():
        return str(f.resolve())
    from deckforge.design import load_design
    load_design(design)  # имя встроенного дизайна или понятная ошибка «DESIGN.md не найден: … Доступные: …» до трат на модель
    return design


def _gateway(a, out_dir: Path):
    env = Path(a.env) if a.env else find_env()
    return gateway_from_env(env, log_path=out_dir / "agent" / "calls.jsonl")


def cmd_make(a):
    out = Path(a.out).resolve()
    design = _design_arg(a.design)
    (out / "agent").mkdir(parents=True, exist_ok=True)
    gw = _gateway(a, out)
    rev = _reviewer(a)
    eff = resolve_effort(a.model, a.effort)
    rev_eff = resolve_effort(rev, a.reviewer_effort) if rev else None
    log(f"deckagent make → {out}\n  модель {a.model} (effort {_effort_note(a.model, a.effort, eff)}), "
        f"рецензент {rev + ' (effort ' + _effort_note(rev, a.reviewer_effort, rev_eff) + ')' if rev else 'нет'}")
    s = loop.make(gw, out, a.source, a.request, a.model, effort=eff, reviewer=rev, reviewer_effort=rev_eff,
                  design=design, max_turns=a.max_turns, max_cost=a.max_cost, max_minutes=a.max_minutes,
                  review_rounds=a.review_rounds, log=log)
    _print_summary(s)


def cmd_revise(a):
    d = Path(a.dir).resolve()
    (d / "agent").mkdir(parents=True, exist_ok=True)
    gw = _gateway(a, d)
    rev = _reviewer(a)
    eff = resolve_effort(a.model, a.effort)
    rev_eff = resolve_effort(rev, a.reviewer_effort) if rev else None
    log(f"deckagent revise → {d}\n  модель {a.model} (effort {_effort_note(a.model, a.effort, eff)}), "
        f"рецензент {rev + ' (effort ' + _effort_note(rev, a.reviewer_effort, rev_eff) + ')' if rev else 'нет'}")
    s = loop.revise(gw, d, a.request, a.model, sources=a.source, effort=eff, reviewer=rev, reviewer_effort=rev_eff,
                    max_turns=a.max_turns, max_cost=a.max_cost, max_minutes=a.max_minutes, review_rounds=a.review_rounds, log=log)
    _print_summary(s)


def cmd_review(a):
    d = Path(a.dir).resolve()
    (d / "agent").mkdir(parents=True, exist_ok=True)
    gw = _gateway(a, d)
    rev = _reviewer(a) or loop.default_reviewer(a.model)
    eff = resolve_effort(rev, a.reviewer_effort or a.effort)  # агента здесь нет: --effort значит effort рецензента
    log(f"deckagent review → {d}\n  рецензент {rev} (effort {eff})")
    rv = loop.review_only(gw, d, a.source, rev, request=a.request or "", effort=eff, log=log)
    from deckforge.agent.review import format_issues
    print(format_issues(rv["kept"]) or "Серьёзных замечаний нет.")
    print(f"\nОтброшено фильтром: {len(rv['dropped'])}; ${rv['cost']:.2f}; отчёт: {rv['report']}")


def _print_summary(s: dict):
    print("\nИтог:", json.dumps({k: s[k] for k in ("turns", "stop", "finished_by_model", "minutes")}, ensure_ascii=False))
    print(f"Стоимость: агент ${s['cost_agent']:.2f}, рецензенты ${s['cost_reviewers']:.2f}, всего ${s['cost']:.2f}")
    r, c = s["renders"], s["check"]
    print(f"Рендеров агента: {r['sheet'] + r['full']} (полноразмерных просмотров слайдов: {s['full_views']}); "
          f"check: error {c['error']}, warn {c['warn']}, info {c['info']}")
    for f in s.get("files") or []:
        print("  " + f)
    print("Отчёт: " + s.get("report", ""))


def main(argv=None):
    p = argparse.ArgumentParser(prog="deckagent.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(s, turns, cost, minutes, rounds):
        s.add_argument("--model", default=DEFAULT_MODEL)
        s.add_argument("--effort", type=str.lower, choices=EFFORTS,
                       help="effort агента (по умолчанию: anthropic/* и openai/gpt-6.1-sol — high, прочие — medium)")
        s.add_argument("--reviewer", help="модель рецензента или none (по умолчанию — другого семейства)")
        s.add_argument("--reviewer-effort", dest="reviewer_effort", type=str.lower, choices=EFFORTS,
                       help="effort рецензента (по умолчанию — по его модели, как у --effort)")
        s.add_argument("--max-turns", type=int, default=turns)
        s.add_argument("--max-cost", type=float, default=cost, help="лимит, $")
        s.add_argument("--max-minutes", type=float, default=minutes)
        s.add_argument("--review-rounds", type=int, default=rounds)
        s.add_argument("--env", help="путь к .env (по умолчанию ищется вверх от текущей папки)")

    s = sub.add_parser("make", help="сделать презентацию")
    s.add_argument("--source", action="append", default=[], help="файл-источник (.md .txt .pdf .docx .xlsx .pptx), можно несколько")
    s.add_argument("--request", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--design", help="дизайн: corporate | corporate-dark | путь к DESIGN.md (иначе модель пишет свой)")
    common(s, 40, 10.0, 60.0, 2)
    s.set_defaults(fn=cmd_make)

    s = sub.add_parser("revise", help="поправить готовую презентацию")
    s.add_argument("dir")
    s.add_argument("--request", required=True)
    s.add_argument("--source", action="append", default=[])
    common(s, 25, 5.0, 40.0, 1)
    s.set_defaults(fn=cmd_revise)

    s = sub.add_parser("review", help="только рецензия")
    s.add_argument("dir")
    s.add_argument("--source", action="append", default=[])
    s.add_argument("--request", default="")
    common(s, 1, 2.0, 20.0, 1)
    s.set_defaults(fn=cmd_review)

    a = p.parse_args(argv)
    try:
        a.fn(a)
    except (FileNotFoundError, FileExistsError, RuntimeError, ValueError) as e:
        print(f"ОШИБКА: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("Прервано.", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
