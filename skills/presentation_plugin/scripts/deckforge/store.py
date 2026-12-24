"""Презентация = папка с deck.json (+ картинки). LLM правит deck.json сама (Write/Edit),
а движок проверяет, собирает и хранит историю версий для отката."""
from __future__ import annotations

import datetime
import hashlib
import json
import shutil
from pathlib import Path

DECK_FILE = "deck.json"
HISTORY = ".history"
KEEP = 30


def deck_path(d) -> Path:
    p = Path(d)
    return p if p.suffix == ".json" else p / DECK_FILE


def deck_dir(d) -> Path:
    p = Path(d)
    return p.parent if p.suffix == ".json" else p


def init_deck(d, title: str, design: str = "corporate", author: str = "", lang: str = "ru") -> Path:
    p = deck_path(d)
    if p.exists():
        raise FileExistsError(f"{p} уже существует")
    p.parent.mkdir(parents=True, exist_ok=True)
    deck = {
        "meta": {"title": title, "author": author, "date": datetime.date.today().isoformat(), "design": design, "lang": lang},
        "slides": [],
    }
    p.write_text(json.dumps(deck, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def load_deck(d) -> dict:
    p = deck_path(d)
    if not p.exists():
        raise FileNotFoundError(f"Не найден {p}. Создайте: deck.py init <папка> --title \"…\"")
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{p}: невалидный JSON — строка {e.lineno}, столбец {e.colno}: {e.msg}") from None


def _path_like(ref: str) -> bool:
    return "/" in ref or "\\" in ref or ref.lower().endswith(".md")


def load_design_for(deck: dict, d) -> dict:
    """Дизайн колоды (meta.design: имя встроенного дизайна или путь к DESIGN.md) → design.load_design(..., base=папка колоды).

    Относительный путь ищется от папки колоды (копия колоды переносима), затем от текущей папки и среди встроенных дизайнов.
    DESIGN.md рядом с deck.json находится всегда:
      - meta.design не задан → берётся он (нет его — встроенный corporate);
      - meta.design — путь, которого из папки колоды нет (колоду скопировали), → он же, раньше путей от текущей папки;
      - имя, которого нигде нет, → он же, если лежит рядом (иначе FileNotFoundError со списком доступных)."""
    from .design import load_design

    ref = str((deck.get("meta") or {}).get("design") or "").strip()
    base = deck_dir(d).resolve()
    local = base / "DESIGN.md"
    if not ref:
        return load_design(str(local) if local.is_file() else "corporate", base=base)
    try:
        return load_design(ref, cwd=base, base=base)  # от папки колоды и встроенные; текущая папка процесса не участвует
    except FileNotFoundError as e:
        last = e
    if local.is_file() and _path_like(ref):
        return load_design(str(local), base=base)
    try:
        return load_design(ref, base=base)  # как раньше: от текущей папки процесса (./designs, относительный путь)
    except FileNotFoundError as e:
        last = e
    if local.is_file():
        return load_design(str(local), base=base)
    raise last


def snapshot(d) -> bool:
    """Сохраняет версию deck.json в .history, если она отличается от последней."""
    p = deck_path(d)
    if not p.exists():
        return False
    h = deck_dir(d) / HISTORY
    h.mkdir(exist_ok=True)
    data = p.read_bytes()
    files = sorted(h.glob("*.json"))
    if files and files[-1].read_bytes() == data:
        return False
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    (h / f"{stamp}-{hashlib.md5(data).hexdigest()[:6]}.json").write_bytes(data)
    for f in sorted(h.glob("*.json"))[:-KEEP]:
        f.unlink()
    return True


def history(d) -> list:
    h = deck_dir(d) / HISTORY
    return sorted(h.glob("*.json")) if h.is_dir() else []


def undo(d) -> Path:
    """Откат к предыдущей сохранённой версии (текущая остаётся в истории)."""
    snapshot(d)
    files = history(d)
    if len(files) < 2:
        raise RuntimeError("Нет предыдущей версии")
    shutil.copyfile(files[-2], deck_path(d))
    files[-1].rename(files[-1].with_suffix(".undone"))
    return files[-2]


def outline(deck: dict) -> str:
    lines = []
    for i, s in enumerate(deck.get("slides", []), 1):
        t = s.get("title") or (s.get("quote") or "")[:60] or s.get("image") or ""
        lines.append(f"{i:>2}. [{s.get('layout')}] {t}")
    return "\n".join(lines) or "(слайдов нет)"
