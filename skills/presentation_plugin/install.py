"""Установка скилла «presentation» для Claude Code (Windows / macOS / Linux, только Python 3.8+).

Скрипт лежит в папке скилла и ставит её саму. Можно запускать и из уже скопированной вручную копии
(например, из ~/.claude/skills/presentation): тогда файлы не копируются, а только добавляются
разрешения (--allow) и выполняется самопроверка.

    python install.py              -> в профиль пользователя: ~/.claude/skills/presentation
    python install.py --project D  -> в проект: D/.claude/skills/presentation
    python install.py --allow      -> ещё и разрешить запуск deck.py без запроса подтверждения
    python install.py --uninstall  -> удалить

Свои дизайн-системы (designs/<имя>/DESIGN.md) при переустановке сохраняются.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent  # папка скилла: здесь лежат SKILL.md, scripts/, designs/
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".cache", ".history", "preview")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="Установка скилла presentation для Claude Code")
    ap.add_argument("--project", help="папка проекта (иначе — профиль пользователя)")
    ap.add_argument("--allow", action="store_true", help="добавить разрешение Bash для deck.py в settings.json")
    ap.add_argument("--uninstall", action="store_true")
    a = ap.parse_args()

    root = (Path(a.project).resolve() if a.project else Path.home()) / ".claude"
    dest = root / "skills" / "presentation"

    same = dest.resolve() == SRC  # запуск из уже установленной копии

    if a.uninstall:
        if dest.exists():
            shutil.rmtree(dest)
            print(f"Удалено: {dest}")
        else:
            print("Скилл не установлен.")
        return 0

    if not (SRC / "SKILL.md").exists():
        print(f"Не найден {SRC / 'SKILL.md'} — install.py должен лежать в папке скилла рядом с SKILL.md.")
        return 1
    if sys.version_info < (3, 8):
        print("Нужен Python 3.8 или новее.")
        return 1

    # сохраняем пользовательские дизайн-системы, которых нет в поставке
    keep = {}
    if same:
        print(f"Скилл уже на месте: {dest} — копирование пропущено.")
    elif (dest / "designs").exists():
        shipped = {p.name for p in (SRC / "designs").iterdir()}
        for d in (dest / "designs").iterdir():
            if d.is_dir() and d.name not in shipped:
                tmp = root / f".presentation-design-{d.name}"
                if tmp.exists():
                    shutil.rmtree(tmp)
                shutil.copytree(d, tmp)
                keep[d.name] = tmp
    if not same:
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(SRC, dest, ignore=IGNORE)
        for name, tmp in keep.items():
            shutil.copytree(tmp, dest / "designs" / name)
            shutil.rmtree(tmp)
        print(f"Установлено: {dest}")
    if keep:
        print("Сохранены ваши дизайн-системы: " + ", ".join(sorted(keep)))

    if a.allow:
        settings = root / "settings.json"
        data = {}
        if settings.exists():
            try:
                data = json.loads(settings.read_text(encoding="utf-8-sig") or "{}")
            except json.JSONDecodeError:
                print(f"{settings} — некорректный JSON, разрешение не добавлено.")
                data = None
        if data is not None:
            allow = data.setdefault("permissions", {}).setdefault("allow", [])
            rules = ["Bash(python *deck.py *)", "Bash(py -3 *deck.py *)", "Bash(python3 *deck.py *)"]
            added = [r for r in rules if r not in allow]
            allow.extend(added)
            settings.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Разрешения добавлены в {settings}" if added else "Разрешения уже были.")

    # самопроверка
    r = subprocess.run([sys.executable, str(dest / "scripts" / "deck.py"), "doctor"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(r.stdout.strip() or r.stderr.strip())
    print("\nГотово. Перезапустите Claude Code (VS Code: Developer: Reload Window) и попросите: «Сделай презентацию …».")
    return 0


if __name__ == "__main__":
    sys.exit(main())
