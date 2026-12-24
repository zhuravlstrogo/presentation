"""Тонкая прослойка между агентом и deckforge: проверка, геометрия, рендер, сборка. Своей логики здесь нет.

check(deck_dir, source_text)            -> deckforge.lint.check_all: {"ok", "issues": [Issue], "metrics"}
layout_issues(deck_dir)                 -> deckforge.pptx.layout_issues: геометрия раскладки (без записи файла)
render(deck_dir, slides, mode, out_dir) -> deckforge.render.render_deck: {"pngs", "sheets", "pdf", "backend", "fonts_missing", ...}
build(deck_dir)                         -> deck.py build (pptx, pdf, html) + превью всех слайдов

Дизайн ищется как в deck.py: store.load_design_for(deck, папка колоды) — meta.design вида «DESIGN.md» разрешается
относительно папки колоды, текущая папка процесса не участвует.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import sys
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2]  # …/skills/presentation_plugin/scripts


def load_deck(deck_dir) -> dict:
    from deckforge import store
    return store.load_deck(deck_dir)


def load_design_for(deck: dict, deck_dir):
    from deckforge import store
    return store.load_design_for(deck, Path(deck_dir))


# ---------------------------------------------------------------- проверка

def check(deck_dir, source_text: str | None = None) -> dict:
    """Всё, что проверяется кодом: структура, бренд, стиль, геометрия, числа против источника."""
    from deckforge.lint import check_all
    return check_all(Path(deck_dir).resolve(), source_text)


def layout_issues(deck_dir) -> list:
    """Геометрические замечания раскладки по текущему deck.json: [Issue]. Не пишет файлов."""
    from deckforge.pptx import layout_issues as li
    deck_dir = Path(deck_dir).resolve()
    deck = load_deck(deck_dir)
    return li(deck, load_design_for(deck, deck_dir), deck_dir)


# ---------------------------------------------------------------- рендер

def render(deck_dir, slides=None, mode: str = "full", out_dir=None, cols: int = 3) -> dict:
    """PNG слайдов из собранного PPTX (1280x720). mode: full — картинки слайдов; sheet — ещё и контакт-листы."""
    from deckforge.render import render_deck
    deck_dir = Path(deck_dir).resolve()
    out_dir = Path(out_dir or deck_dir / "preview").resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    r = render_deck(deck_dir, slides=slides, dpi=96, backend="auto", out_dir=out_dir, cols=cols)
    sheets = [Path(p) for p in (r.get("sheets") or ([r["sheet"]] if r.get("sheet") else []))]
    return {"backend": r.get("backend"), "pngs": [Path(p) for p in r.get("pngs") or []], "pdf": r.get("pdf"),
            "fonts_missing": r.get("fonts_missing") or [], "sheets": sheets if mode == "sheet" else [],
            "notes": r.get("notes") or [], "empty_slides": r.get("empty_slides") or [], "seconds": time.time() - t0}


# ---------------------------------------------------------------- сборка

def build(deck_dir, preview: bool = True) -> dict:
    """Финальная сборка в папку колоды: deck.pptx, deck.pdf, deck.html (как `deck.py build`) + превью всех слайдов."""
    deck_dir = Path(deck_dir).resolve()
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    import deck as deck_cli
    files, notes = [], []
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            deck_cli.cmd_build(argparse.Namespace(dir=str(deck_dir), name=None, formats="pptx,pdf,html"))
    except SystemExit:
        notes.append("deck.py build: " + (buf.getvalue().strip()[-600:] or "сборка прервана"))
    except Exception as e:  # noqa: BLE001
        notes.append(f"сборка не выполнена: {type(e).__name__}: {e}")
    notes += [ln.strip().lstrip("! ").strip() for ln in buf.getvalue().splitlines() if ln.strip().startswith("!")]
    files += [deck_dir / f"deck.{ext}" for ext in ("pptx", "pdf", "html") if (deck_dir / f"deck.{ext}").exists()]
    if preview:
        pdir = deck_dir / "preview"
        try:
            r = render(deck_dir, None, "sheet", pdir)
            if r.get("fonts_missing"):
                notes.append("Шрифты подменены при рендере: " + ", ".join(r["fonts_missing"]))
            notes += [n for n in r.get("notes") or [] if n not in notes]
            if r.get("pdf") and Path(r["pdf"]).exists() and not (deck_dir / "deck.pdf").exists():
                shutil.copyfile(r["pdf"], deck_dir / "deck.pdf")  # сборка PDF не удалась, а рендер сделал его
                files.append(deck_dir / "deck.pdf")
            for dup in ("deck.pptx", "deck.pdf"):  # копии сборки внутри preview/ не нужны: итог лежит рядом с deck.json
                if (deck_dir / dup).exists():
                    (pdir / dup).unlink(missing_ok=True)
            files += list(r.get("sheets") or [])
        except Exception as e:  # noqa: BLE001
            notes.append(f"Превью не построено: {e}")
    return {"files": files, "notes": notes}


def deck_json_text(deck: dict, drop_notes: bool = False) -> str:
    d = json.loads(json.dumps(deck, ensure_ascii=False))
    if drop_notes:
        for s in d.get("slides") or []:
            s.pop("notes", None)
    return json.dumps(d, ensure_ascii=False, indent=1)
