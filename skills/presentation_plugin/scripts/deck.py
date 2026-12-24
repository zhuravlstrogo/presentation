#!/usr/bin/env python3
"""deckforge — инструмент для LLM-агента (Claude Code и др.): корпоративные презентации
из deck.json по DESIGN.md. Только стандартная библиотека Python 3.8+.

Рабочий цикл: init → правка deck.json → check → render → посмотреть PNG → исправить → build.

  python deck.py doctor                         окружение: LibreOffice, PyMuPDF, Pillow, браузер, PowerPoint, шрифты
  python deck.py designs                        список дизайн-систем
  python deck.py design [имя]                   правила бренда (прочитать перед работой)
  python deck.py design-add <имя|url> [--as N]  подключить DESIGN.md из галереи / по ссылке
  python deck.py layouts                        каталог макетов с примерами JSON
  python deck.py init <папка> --title "…" [--design corporate] [--author "…"]
  python deck.py check <папка> [--source файл] [--json]
                                                структура, бренд, стиль (заголовки, объём, язык, заметки), геометрия,
                                                числа против источника (--source: txt/md/docx/pdf/pptx). Код выхода 1 при error
  python deck.py render <папка> [--slides 2,5-7] [--backend auto|libreoffice|powerpoint|html] [--dpi 96] [--sheet]
                                                собирает PPTX и рисует PNG в <папка>/preview/ (то, что получит пользователь).
                                                Откройте картинки и проверьте обрезку, наезды, пустоты, читаемость
  python deck.py build <папка> [--formats pptx,pdf,html]
                                                собрать файлы (PDF — из PPTX через LibreOffice, иначе через браузер)
  python deck.py preview <папка> [--slides 1,3-5]  быстрый HTML-предпросмотр (приблизительный; для проверки — render)
  python deck.py extract <файл> [--out f.md]    текст и таблицы из docx / xlsx / pptx / pdf
  python deck.py outline <папка>                оглавление
  python deck.py undo <папка>                   откатить deck.json к предыдущей версии
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from deckforge import browser, store  # noqa: E402
from deckforge import render as render_mod  # noqa: E402
from deckforge.design import SKILL_DIR, designs_dirs, list_designs, load_design, parse_design_md  # noqa: E402
from deckforge.html import render_html  # noqa: E402
from deckforge.layouts import catalog_text, validate_deck  # noqa: E402
from deckforge.lint import check_all, font_installed, format_issues, format_lint, lint_deck  # noqa: E402
from deckforge.pptx import build_pptx  # noqa: E402

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")  # кириллица в консоли Windows
    except Exception:
        pass


def fail(msg: str, code: int = 1):
    print(f"ОШИБКА: {msg}", file=sys.stderr)
    sys.exit(code)


def parse_range(spec: str | None, n: int) -> list:
    if not spec:
        return list(range(1, n + 1))
    out = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out += list(range(int(a), int(b) + 1))
        elif part:
            out.append(int(part))
    return [i for i in out if 1 <= i <= n]


def load(dir_):
    deck = store.load_deck(dir_)
    design = store.load_design_for(deck, dir_)  # load_design(..., base=папка колоды); DESIGN.md рядом с deck.json находится всегда
    return deck, design


def logo_png(design: dict, d: Path):
    """PNG логотипа для PowerPoint (см. render.prepare_logo)."""
    return render_mod.prepare_logo(design, d)


# ---------- команды ----------

def cmd_doctor(a):
    ok = sys.version_info >= (3, 8)
    print(f"Python {sys.version.split()[0]} — {'OK' if ok else 'нужен 3.8+'}")
    so = render_mod.find_soffice()
    ver = ""
    if so:
        try:
            import subprocess

            ver = subprocess.run([so, "--version"], capture_output=True, text=True, timeout=60).stdout.strip().splitlines()[0]
        except Exception:
            ver = "версия не определена"
    print(f"LibreOffice (PPTX → PDF → PNG, основной рендер): {so + ' · ' + ver if so else 'НЕ НАЙДЕН — задайте SOFFICE или установите; без него PNG рисуются из HTML (менее точно)'}")
    mu = render_mod._pymupdf()
    if mu:
        print("PyMuPDF (PDF → PNG): есть")
    else:
        alt = render_mod._alt_python("pymupdf")
        print("PyMuPDF (PDF → PNG): " + (f"в этом Python нет, но есть в {alt} — рендер пойдёт через него" if alt else "НЕТ — pip install pymupdf (или DECK_PYTHON=путь к Python, где он есть)"))
    pil = "есть" if render_mod._pil() else (f"в этом Python нет, но есть в {render_mod._alt_python('PIL')}" if render_mod._alt_python("PIL") else "нет — контакт-лист соберёт PyMuPDF (pip install pillow необязателен)")
    print("Pillow (контакт-лист): " + pil)
    b = browser.find_browser()
    print(f"Браузер для HTML/PDF-запасного пути: {b or 'НЕ НАЙДЕН — HTML-рендер и PDF без LibreOffice недоступны. Задайте CHROME_PATH.'}")
    if os.name == "nt":
        print("PowerPoint (COM): " + ("есть — доступен бэкенд powerpoint" if render_mod.powerpoint_available() else "не найден"))
    else:
        print("PowerPoint (COM): только Windows")
    fonts = []
    for f in ("Arial", "Liberation Sans", "Calibri", "Carlito", "Segoe UI"):
        r = font_installed(f)
        fonts.append(f"{f} {'да' if r else ('нет' if r is False else '?')}")
    print("Шрифты: " + ", ".join(fonts) + "  (нужен Arial или Liberation Sans, иначе PDF подменит шрифт)")
    can = bool(so and render_mod.can_rasterize())
    print("Рендер для проверки: " + ("PPTX через LibreOffice — всё готово" if can else "ограничен: " + ("нет LibreOffice" if not so else "нет PyMuPDF") + (", HTML-запасной путь работает" if b else ", и браузера нет — рендера нет")))
    print("Папки дизайнов: " + "; ".join(str(p) for p in designs_dirs() if p.is_dir()))
    print("Дизайны: " + ", ".join(n for n, _ in list_designs()))
    try:
        import yaml  # noqa: F401
        print("PyYAML: есть (необязательно)")
    except ImportError:
        print("PyYAML: нет — используется встроенный парсер (это нормально)")


def cmd_designs(a):
    for name, f in list_designs():
        d = parse_design_md(f.read_text(encoding="utf-8"), str(f))
        desc = d["meta"]["description"]
        print(f"- {name}: {d['meta']['name']}" + (f" — {desc[:150]}" if desc else "") + f"\n    {f}")


def cmd_design(a):
    d = load_design(a.name or "corporate")
    t = d["theme"]
    print(f"# {d['meta']['name']}  ({d['source']})\n{d['meta']['description']}\n")
    print("Роли темы:", json.dumps({"colors": t["colors"], "palette": t["palette"], "fonts": {"heading": t["fonts"]["heading"], "body": t["fonts"]["body"]},
                                    "company": t.get("company"), "confidentiality": t.get("confidentiality")}, ensure_ascii=False))
    print("Правила:", json.dumps(t["rules"], ensure_ascii=False), "\n")
    prose = d["prose"]
    print(prose[:8000] + ("\n…[обрезано]" if len(prose) > 8000 else ""))


def cmd_design_add(a):
    src = a.source
    url = src if re.match(r"^https?://", src) else f"https://raw.githubusercontent.com/VoltAgent/awesome-design-md/main/design-md/{src}/DESIGN.md"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            text = r.read().decode("utf-8")
    except Exception as e:
        fail(f"не удалось скачать {url}: {e}")
    d = parse_design_md(text)
    name = a.as_name or (re.sub(r"[^a-z0-9]+", "-", d["meta"]["name"].lower()).strip("-") if url == src else src)
    target = (Path.cwd() / "designs" / name) if a.project else (SKILL_DIR / "designs" / name)
    target.mkdir(parents=True, exist_ok=True)
    (target / "DESIGN.md").write_text(text, encoding="utf-8")
    c = d["theme"]["colors"]
    print(f"Добавлен «{d['meta']['name']}» → {target / 'DESIGN.md'}\nфон {c['bg']}, текст {c['text']}, акцент {c['primary']}, шрифт {d['theme']['fonts']['heading']}")
    print("Важно: DESIGN.md из галереи — анализ чужих брендов. Используйте как референс стиля, не выдавайте презентацию за материалы этой компании.")


def cmd_layouts(a):
    print("Формат deck.json: {\"meta\": {\"title\", \"author\", \"date\", \"design\", \"lang\"}, \"slides\": [ {\"layout\": …, поля…} ]}\n"
          "В тексте можно **жирный** (не больше одного акцента на слайд). У любого слайда: notes (заметки докладчика), source (источник).\n")
    print(catalog_text())


def cmd_init(a):
    d = store.deck_dir(a.dir)
    design = a.design
    found = load_design(design, base=d)  # проверим, что дизайн существует (путь — от папки колоды, затем от текущей)
    if re.search(r"[/\\]|\.md$", design, re.I) and not Path(design).is_absolute():
        # свой путь к DESIGN.md пишем от папки колоды: так он находится и из другой текущей папки, и после переноса вместе с колодой
        try:
            design = os.path.relpath(found["source"], d.resolve()).replace(os.sep, "/")
        except ValueError:  # другой диск в Windows
            design = found["source"]
    p = store.init_deck(a.dir, a.title, design, a.author or "", a.lang)
    print(f"Создан {p}. Теперь заполните slides (см. `deck.py layouts`), затем `deck.py check {a.dir}`.")


def cmd_outline(a):
    deck, _ = load(a.dir)
    print(f"«{deck.get('meta', {}).get('title')}» · дизайн: {deck.get('meta', {}).get('design')}\n{store.outline(deck)}")


def read_sources(paths) -> str:
    """Текст источников для сверки чисел: txt/md/docx/xlsx/pptx/pdf, несколько файлов склеиваются."""
    from deckforge.extract import extract

    return "\n\n".join(extract(p) for p in paths or [])


def cmd_check(a):
    src = read_sources(a.source) if a.source else None
    res = check_all(a.dir, src)
    if store.deck_path(a.dir).exists():
        store.snapshot(a.dir)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        try:
            deck, design = load(a.dir)
            print(f"«{deck.get('meta', {}).get('title')}» · {len(deck.get('slides', []))} слайдов · дизайн {design['meta']['name']}"
                  + (f" · источник сверен ({res['metrics'].get('audit_numbers', 0)} чисел)" if src else " · источник не задан (--source): числа не сверялись"))
        except Exception:
            pass
        issues = [i for i in res["issues"] if not (a.no_info and i["level"] == "info")]
        print(format_issues(issues, codes=a.codes))
        c = res["metrics"].get("issues", {})
        print(f"\nИтого: ошибок {c.get('error', 0)}, предупреждений {c.get('warn', 0)}, советов {c.get('info', 0)}"
              + ("" if res["metrics"].get("layout_checked", True) else " (геометрия слайдов не проверена: нет layout_issues в этой сборке)"))
        if a.metrics:
            skip = {"issues", "layouts", "latin_unique", "abbr_unique", "abbr_not_expanded", "currency_forms"}
            print("\nМетрики:\n" + "\n".join(f"  {k}: {v}" for k, v in res["metrics"].items() if k not in skip))
    if not res["ok"]:
        sys.exit(1)


def cmd_render(a):
    d = store.deck_dir(a.dir)
    if a.backend == "auto" and not render_mod.find_soffice():
        print("! LibreOffice не найден: картинки будут из HTML и могут отличаться от PPTX (см. `deck.py doctor`)", flush=True)
    slides = render_mod.parse_slides(a.slides, len(store.load_deck(a.dir).get("slides", []))) if a.slides else None
    print("Рендер (обычно 1–5 с)…", flush=True)
    r = render_mod.render_deck(a.dir, slides=slides, dpi=a.dpi, backend=a.backend, out_dir=a.out)
    print(f"Бэкенд: {r['backend']} · {len(r['pngs'])} PNG · {r['seconds']} с" + (f" · PPTX {r['pptx']}" if r.get("pptx") else ""))
    for n in r.get("notes", []):
        print(f"  ! {n}")
    if r.get("fonts_missing"):
        print("  ! Шрифты заменены (в PDF их нет): " + ", ".join(r["fonts_missing"]) + " — вёрстка и ширина строк на этой машине отличаются от Windows; смените шрифт в DESIGN.md (Arial) или установите заказанный")
    if r.get("empty_slides"):
        print("  ! Выглядят пустыми слайды: " + ", ".join(map(str, r["empty_slides"])))
    print("Картинки (откройте и проверьте: обрезка, наезды, пустоты, читаемость, баланс):")
    if a.sheet and r.get("sheets"):
        for f in r["sheets"]:
            print(f"  контакт-лист: {f}")
    else:
        for f in r["pngs"]:
            print(f"  {f}")
        for f in r.get("sheets") or []:
            print(f"  контакт-лист: {f}")


def cmd_preview(a):
    deck, design = load(a.dir)
    errs = validate_deck(deck)
    if errs:
        fail("исправьте deck.json:\n" + "\n".join(errs))
    d = store.deck_dir(a.dir)
    out = d / "preview"
    out.mkdir(exist_ok=True)
    for old in out.glob("sheet-*.png"):
        old.unlink()
    nums = parse_range(a.slides, len(deck["slides"]))
    per = 1 if a.full else 6
    cols = 1 if a.full else min(a.cols, max(1, len(nums)))
    fw = 1280 if a.full else 640
    fh = fw * 9 // 16
    files = []
    print(f"Рендер {-(-len(nums) // per)} лист(ов) в браузере (~5–10 с на лист)…", flush=True)
    for k in range(0, len(nums), per):
        chunk = nums[k : k + per]
        rows = -(-len(chunk) // cols)
        page = out / "_sheet.html"
        page.write_text(render_html(deck, design, d, mode="sheet", slides=chunk, cols=cols, frame_w=fw), encoding="utf-8")
        name = f"sheet-{chunk[0]:02d}-{chunk[-1]:02d}.png" if len(chunk) > 1 else f"sheet-{chunk[0]:02d}.png"
        files.append(browser.screenshot(page, out / name, cols * fw + 12 * (cols + 1), rows * fh + 12 * (rows + 1)))
    (out / "_sheet.html").unlink(missing_ok=True)
    print("Превью (откройте картинки и проверьте: переполнение, пустоты, читаемость, баланс):")
    for f in files:
        print(f"  {f}")


def cmd_build(a):
    deck, design = load(a.dir)
    errs = validate_deck(deck)
    if errs:
        fail("исправьте deck.json:\n" + "\n".join(errs))
    store.snapshot(a.dir)
    d = store.deck_dir(a.dir)
    stem = a.name or "deck"
    formats = [f.strip() for f in a.formats.split(",") if f.strip()]
    made, notes = [], []
    pptx_file = d / f"{stem}.pptx"
    html_file = d / f"{stem}.html"
    soffice = render_mod.find_soffice()
    pdf_from_pptx = "pdf" in formats and bool(soffice)
    if "pptx" in formats or pdf_from_pptx:
        lp = None
        try:
            lp = logo_png(design, d)
        except Exception as e:
            notes.append(f"логотип не растеризован ({e}) — в PPTX будет название компании")
        build_pptx(deck, design, pptx_file, d, lp)
        if "pptx" in formats:
            made.append(pptx_file)
    if "html" in formats or ("pdf" in formats and not pdf_from_pptx):
        html_file.write_text(render_html(deck, design, d), encoding="utf-8")
        if "html" in formats:
            made.append(html_file)
    if "pdf" in formats:
        pdf_file = d / f"{stem}.pdf"
        try:
            if pdf_from_pptx:
                print("PDF: из PPTX через LibreOffice (обычно 2–5 с)…", flush=True)
                made.append(render_mod.pptx_to_pdf(pptx_file, pdf_file))
                try:
                    missing = render_mod.missing_fonts(render_mod.pptx_fonts(pptx_file), render_mod.pdf_fonts(pdf_file))
                    if missing:
                        notes.append("в PDF заменены шрифты: " + ", ".join(missing) + " — смените шрифт в DESIGN.md (Arial) или установите заказанный")
                except Exception:
                    pass  # без PyMuPDF список подменённых шрифтов не проверить — не страшно
            elif browser.find_browser():
                print("PDF: рендер HTML в браузере (LibreOffice не найден; обычно 5–15 с)…", flush=True)
                made.append(browser.print_pdf(html_file, pdf_file))
            else:
                notes.append("PDF пропущен: не найден ни LibreOffice (SOFFICE), ни Edge/Chrome (CHROME_PATH)")
        except RuntimeError as e:
            notes.append(f"PDF не собран: {e}")
    if "html" not in formats:
        html_file.unlink(missing_ok=True)
    if "pptx" not in formats and pdf_from_pptx:
        pptx_file.unlink(missing_ok=True)
    print("Готово:")
    for f in made:
        print(f"  {f}")
    for n in notes:
        print(f"  ! {n}")
    res = check_all(a.dir)
    shown = [i for i in res["issues"] if i["level"] != "info"]
    if shown:
        print("\nЗамечания проверки (подробнее: deck.py check):\n" + format_issues(shown))


def cmd_extract(a):
    from deckforge.extract import extract

    text = extract(a.file, a.max_rows)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"Сохранено: {a.out} ({len(text)} символов)")
    else:
        print(text)


def cmd_undo(a):
    f = store.undo(a.dir)
    deck = store.load_deck(a.dir)
    print(f"deck.json откатан к версии {f.name}\n{store.outline(deck)}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="deck.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    sub.add_parser("designs").set_defaults(fn=cmd_designs)
    s = sub.add_parser("design")
    s.add_argument("name", nargs="?")
    s.set_defaults(fn=cmd_design)
    s = sub.add_parser("design-add")
    s.add_argument("source")
    s.add_argument("--as", dest="as_name")
    s.add_argument("--project", action="store_true", help="сохранить в ./designs текущего проекта")
    s.set_defaults(fn=cmd_design_add)
    sub.add_parser("layouts").set_defaults(fn=cmd_layouts)
    s = sub.add_parser("init")
    s.add_argument("dir")
    s.add_argument("--title", required=True)
    s.add_argument("--design", default="corporate")
    s.add_argument("--author")
    s.add_argument("--lang", default="ru")
    s.set_defaults(fn=cmd_init)
    for name, fn in (("outline", cmd_outline), ("undo", cmd_undo)):
        s = sub.add_parser(name)
        s.add_argument("dir")
        s.set_defaults(fn=fn)
    s = sub.add_parser("check", help="проверка колоды")
    s.add_argument("dir")
    s.add_argument("--source", action="append", help="файл источника для сверки чисел (можно несколько раз)")
    s.add_argument("--json", action="store_true", help="результат в JSON: {ok, issues, metrics}")
    s.add_argument("--codes", action="store_true", help="показывать коды замечаний")
    s.add_argument("--no-info", action="store_true", help="скрыть советы (info)")
    s.add_argument("--metrics", action="store_true", help="напечатать метрики колоды")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("render", help="PPTX → PNG для визуальной проверки")
    s.add_argument("dir")
    s.add_argument("--slides", help="например 2,5-7 (по умолчанию все)")
    s.add_argument("--backend", default="auto", choices=["auto", "libreoffice", "powerpoint", "html"])
    s.add_argument("--dpi", type=int, default=96, help="96 dpi = 1280×720")
    s.add_argument("--sheet", action="store_true", help="показать только контакт-лист (картинки слайдов тоже созданы)")
    s.add_argument("--out", help="папка для PNG (по умолчанию <папка колоды>/preview)")
    s.set_defaults(fn=cmd_render)
    s = sub.add_parser("preview")
    s.add_argument("dir")
    s.add_argument("--slides", help="например 1,3-5")
    s.add_argument("--cols", type=int, default=2)
    s.add_argument("--full", action="store_true", help="каждый слайд отдельной картинкой 1280×720")
    s.set_defaults(fn=cmd_preview)
    s = sub.add_parser("build")
    s.add_argument("dir")
    s.add_argument("--formats", default="pptx,pdf,html")
    s.add_argument("--name", help="имя файлов (по умолчанию deck)")
    s.set_defaults(fn=cmd_build)
    s = sub.add_parser("extract")
    s.add_argument("file")
    s.add_argument("--out")
    s.add_argument("--max-rows", type=int, default=300)
    s.set_defaults(fn=cmd_extract)
    a = p.parse_args(argv)
    try:
        a.fn(a)
    except PermissionError as e:
        fail(f"нет доступа к файлу {getattr(e, 'filename', '') or ''} — возможно, он открыт в другой программе. {e}")
    except (FileNotFoundError, FileExistsError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile) as e:
        fail(str(e))


if __name__ == "__main__":
    main()
