"""Рендер колоды в картинки: то, что получит пользователь (PPTX), превращается в PNG и контакт-лист.

Бэкенды:
  libreoffice  soffice --headless → PDF (свежий профиль, таймаут) → PNG через PyMuPDF
  powerpoint   Windows: PowerPoint через COM (PowerShell), Slide.Export. НЕ ПРОВЕРЕН в Linux-среде разработки
  html         HTML-вёрстка (html.py) + Edge/Chrome; не совпадает с PPTX на 100%, это запасной вариант
  auto         powerpoint на Windows, если он есть → libreoffice (если есть и soffice, и растеризатор) → html

PyMuPDF и Pillow нужны только для растеризации. Если их нет в текущем Python, модуль пробует другой интерпретатор
(переменная DECK_PYTHON, .venv рядом с проектом, python3 из PATH) и вызывает его отдельным процессом.
Модуль безопасно импортируется на голой stdlib; тяжёлые импорты — внутри функций.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve()
RESULT_MARK = "@@RESULT@@"
PIP_HINT = "pip install pymupdf pillow"

# Метрически совместимые замены: PDF с этими шрифтами считается верным для заказанного шрифта
FONT_ALIASES = {
    "arial": ["liberationsans", "arimo", "helvetica"],
    "helvetica": ["liberationsans", "arimo", "arial"],
    "calibri": ["carlito"],
    "cambria": ["caladea"],
    "timesnewroman": ["liberationserif", "tinos"],
    "couriernew": ["liberationmono", "cousine"],
}


# ---------- поиск программ ----------

def find_soffice() -> str | None:
    """LibreOffice: SOFFICE, PATH, стандартные пути Windows/macOS/Linux, /home/ubuntu/tools/libreoffice/soffice."""
    env = os.environ.get
    c = [env("SOFFICE")]
    for name in ("soffice", "libreoffice", "soffice.exe"):
        c.append(shutil.which(name))
    if os.name == "nt":
        for pf in (env("ProgramFiles") or r"C:\Program Files", env("ProgramFiles(x86)") or r"C:\Program Files (x86)"):
            c.append(os.path.join(pf, "LibreOffice", "program", "soffice.exe"))
    c += ["/Applications/LibreOffice.app/Contents/MacOS/soffice",
          "/usr/bin/soffice", "/usr/local/bin/soffice", "/usr/lib/libreoffice/program/soffice",
          "/opt/libreoffice/program/soffice", "/snap/bin/libreoffice",
          "/home/ubuntu/tools/libreoffice/soffice"]
    for x in c:
        if x and os.path.isfile(x):
            return x
    return None


def powerpoint_available() -> bool:
    """PowerPoint установлен (только Windows): запись COM-класса в реестре."""
    if os.name != "nt":
        return False
    try:
        import winreg  # type: ignore

        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "PowerPoint.Application"))
        return True
    except Exception:
        return False


def _pymupdf():
    try:
        import pymupdf  # type: ignore
        return pymupdf
    except ImportError:
        try:
            import fitz  # type: ignore
            return fitz
        except ImportError:
            return None


def _pil():
    try:
        import PIL.Image  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return False


_ALT: dict = {}


def _alt_python(module: str = "pymupdf") -> str | None:
    """Другой интерпретатор, где есть нужный модуль (для растеризации, когда текущий Python голый)."""
    if module in _ALT:
        return _ALT[module]
    root, proj = HERE.parents[2], HERE.parents[4]
    cands = [os.environ.get("DECK_PYTHON")]
    for base in (root, proj):
        for sub in (".venv/bin/python", "venv/bin/python", ".venv/Scripts/python.exe", "venv/Scripts/python.exe"):
            cands.append(str(base / sub))
    cands.append("/home/ubuntu/tools/venv/bin/python")
    for n in ("python3", "python", "py"):
        cands.append(shutil.which(n))
    seen, found = set(), None
    for c in cands:
        if not c or c in seen or not os.path.isfile(c):
            continue
        seen.add(c)
        if os.path.realpath(c) == os.path.realpath(sys.executable):
            continue
        try:
            r = subprocess.run([c, "-I", "-c", f"import {module}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        except Exception:
            continue
        if r.returncode == 0:
            found = c
            break
    _ALT[module] = found
    return found


def can_rasterize() -> bool:
    """Можно ли получить PNG из PDF: PyMuPDF здесь или в другом интерпретаторе."""
    return bool(_pymupdf() or _alt_python("pymupdf"))


# ---------- операции растеризации (работают и в процессе, и как отдельный процесс-«рабочий») ----------

def _norm_font(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def pptx_fonts(pptx) -> list:
    """Шрифты, которые PPTX просит на слайдах и в диаграммах (a:latin typeface), по убыванию частоты."""
    names: dict = {}
    try:
        with zipfile.ZipFile(pptx) as z:
            for n in z.namelist():
                if re.match(r"ppt/(slides|charts)/[^/]+\.xml$", n):
                    xml = z.read(n).decode("utf-8", "replace")
                    for m in re.finditer(r'<a:(?:latin|ea|cs)\b[^>]*\btypeface="([^"]+)"', xml):
                        t = m.group(1)
                        if t and not t.startswith("+"):
                            names[t] = names.get(t, 0) + 1
    except Exception:
        pass
    return [k for k, _ in sorted(names.items(), key=lambda kv: -kv[1])]


def missing_fonts(requested: list, embedded: list) -> list:
    """Заказанные шрифты, которых нет среди встроенных в PDF (то есть заменённые). Метрически совместимые замены
    (Arial → Liberation Sans, Calibri → Carlito) подменой не считаются."""
    emb = []
    for f in embedded:
        f = re.sub(r"^[A-Z]{6}\+", "", f)
        emb.append((_norm_font(f), _norm_font(f.split("-")[0])))
    out = []
    for name in requested:
        n = _norm_font(name)
        wanted = [n] + FONT_ALIASES.get(n, [])
        ok = any(full.startswith(w) or (len(fam) >= 4 and w.startswith(fam)) for w in wanted for full, fam in emb)
        if not ok:
            out.append(name)
    return out


def _ink_ratio(pix) -> float:
    """Доля пикселей не цвета фона (0 — пустой слайд), по сетке выборки."""
    w, h, n, stride = pix.width, pix.height, pix.n, pix.stride
    data = bytes(pix.samples)
    sx, sy = max(1, w // 160), max(1, h // 90)
    cnt: dict = {}
    total = 0
    for y in range(0, h, sy):
        row = data[y * stride:y * stride + w * n]
        for x in range(0, w * n, sx * n):
            px = row[x:x + n]
            cnt[px] = cnt.get(px, 0) + 1
            total += 1
    return round(1 - max(cnt.values()) / total, 4) if total else 1.0


def _op_rasterize(pdf: str, out_dir: str, nums, dpi: int) -> dict:
    """PDF → slide-NN.png для слайдов nums (None — все; строка «2,5-7» или список). Старые лишние картинки удаляет."""
    pm = _pymupdf()
    if pm is None:
        raise RuntimeError(f"нет PyMuPDF: {PIP_HINT}")
    doc = pm.open(pdf)
    n = len(doc)
    if n == 0:
        raise RuntimeError("PDF без страниц: LibreOffice не смог собрать слайды")
    nums = parse_slides(nums, n)
    out = Path(out_dir)
    _clean_old(out, n)
    pngs, ink, px = [], {}, None
    for i in nums:
        page = doc[i - 1]
        r = page.rect
        z = dpi / 72
        w, h = round(r.width * z), round(r.height * z)  # точный размер: страница LO 960.0094 pt
        pix = page.get_pixmap(matrix=pm.Matrix(w / r.width, h / r.height), alpha=False)
        png = out / f"slide-{i:02d}.png"
        pix.save(str(png))
        pngs.append(str(png))
        ink[str(i)] = _ink_ratio(pix)
        px = [pix.width, pix.height]
    fonts = sorted({re.sub(r"^[A-Z]{6}\+", "", f[3]) for p in doc for f in p.get_fonts()})
    doc.close()
    return {"pngs": pngs, "pages": n, "fonts": fonts, "px": px, "ink": ink}


def _op_pdf_fonts(pdf: str) -> dict:
    pm = _pymupdf()
    if pm is None:
        raise RuntimeError(f"нет PyMuPDF: {PIP_HINT}")
    doc = pm.open(pdf)
    fonts = sorted({re.sub(r"^[A-Z]{6}\+", "", f[3]) for p in doc for f in p.get_fonts()})
    n = len(doc)
    doc.close()
    return {"fonts": fonts, "pages": n}


def _font_file() -> str | None:
    home = Path.home()
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", str(home / ".local/share/fonts/liberation2/LiberationSans-Bold.ttf"),
              "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", r"C:\Windows\Fonts\arialbd.ttf",
              "/Library/Fonts/Arial Bold.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"):
        if os.path.isfile(f):
            return f
    return None


def _op_sheet(pngs: list, out: str, cols: int, labels: list, thumb_w: int) -> dict:
    """Контакт-лист: у каждой миниатюры сверху полоска с подписью (поверх слайда ничего не рисуется)."""
    gap, cap = 14, 28
    if _pil():
        from PIL import Image, ImageDraw, ImageFont  # type: ignore

        ims = [Image.open(p).convert("RGB") for p in pngs]
        tw, th = thumb_w, round(thumb_w * ims[0].height / ims[0].width)
        rows = -(-len(ims) // cols)
        sheet = Image.new("RGB", (cols * tw + (cols + 1) * gap, rows * (th + cap) + (rows + 1) * gap), (60, 64, 72))
        try:
            font = ImageFont.truetype(_font_file() or "DejaVuSans-Bold.ttf", 20)
        except Exception:
            font = ImageFont.load_default()
        d = ImageDraw.Draw(sheet)
        for i, im in enumerate(ims):
            r, c = divmod(i, cols)
            x, y = gap + c * (tw + gap), gap + r * (th + cap + gap)
            d.text((x + 2, y + 2), labels[i], fill=(255, 214, 90), font=font)
            sheet.paste(im.resize((tw, th), Image.LANCZOS), (x, y + cap))
        sheet.save(out)
        return {"sheet": out, "via": "pillow"}
    pm = _pymupdf()
    if pm is None:
        raise RuntimeError(f"для контакт-листа нужен Pillow или PyMuPDF: {PIP_HINT}")
    first = pm.Pixmap(pngs[0])
    tw, th = thumb_w, round(thumb_w * first.height / first.width)
    rows = -(-len(pngs) // cols)
    W, H = cols * tw + (cols + 1) * gap, rows * (th + cap) + (rows + 1) * gap
    doc = pm.open()
    page = doc.new_page(width=W, height=H)
    page.draw_rect(page.rect, color=None, fill=(60 / 255, 64 / 255, 72 / 255))
    ff = _font_file()
    for i, p in enumerate(pngs):
        r, c = divmod(i, cols)
        x, y = gap + c * (tw + gap), gap + r * (th + cap + gap)
        kw = {"fontfile": ff, "fontname": "lbl"} if ff else {}
        page.insert_text((x + 2, y + 20), labels[i], fontsize=18, color=(1, 0.84, 0.35), **kw)
        page.insert_image(pm.Rect(x, y + cap, x + tw, y + cap + th), filename=p)
    page.get_pixmap(matrix=pm.Matrix(1, 1), alpha=False).save(out)
    doc.close()
    return {"sheet": out, "via": "pymupdf"}


_OPS = {"rasterize": _op_rasterize, "pdf_fonts": _op_pdf_fonts, "sheet": _op_sheet}


def _call(op: str, **args) -> dict:
    """Выполняет операцию здесь, если хватает библиотек, иначе — в другом интерпретаторе с PyMuPDF."""
    local = _pymupdf() is not None if op != "sheet" else (_pil() or _pymupdf() is not None)
    if local:
        return _OPS[op](**args)
    py = _alt_python("pymupdf")
    if not py:
        raise RuntimeError("для PNG нужна растеризация PDF: установите PyMuPDF (%s) или задайте DECK_PYTHON — путь к Python, где он есть" % PIP_HINT)
    r = subprocess.run([py, "-I", str(HERE), "_worker", op], input=json.dumps(args), capture_output=True, text=True, encoding="utf-8", timeout=300)
    for line in reversed(r.stdout.splitlines()):
        if line.startswith(RESULT_MARK):
            res = json.loads(line[len(RESULT_MARK):])
            if "error" in res:
                raise RuntimeError(res["error"])
            return res
    raise RuntimeError(f"рабочий процесс {py} не вернул результат: {(r.stderr or r.stdout).strip()[-400:]}")


# ---------- контакт-лист ----------

def contact_sheet(pngs: list, out, cols: int = 3, labels: list | None = None) -> Path:
    """Одна картинка со всеми слайдами; подписи «#N» по номеру из имени файла slide-NN.png."""
    pngs = [str(p) for p in pngs]
    if not pngs:
        raise ValueError("нет картинок для контакт-листа")
    if labels is None:
        labels = []
        for i, p in enumerate(pngs, 1):
            m = re.search(r"(\d+)\.\w+$", Path(p).name)
            labels.append(f"#{int(m.group(1)) if m else i}")
    cols = max(1, min(cols, len(pngs)))
    thumb_w = max(240, min(640, (1800 - 14 * (cols + 1)) // cols))
    _call("sheet", pngs=pngs, out=str(out), cols=cols, labels=[str(x) for x in labels], thumb_w=thumb_w)
    return Path(out)


# ---------- LibreOffice ----------

def _kill_tree(p: subprocess.Popen):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def locale_for_lang(lang) -> str | None:
    """meta.lang («ru», «en», «en-GB», «pt_BR») → локаль для LibreOffice: ru → ru_RU.UTF-8, en → en_US.UTF-8.
    По ней LibreOffice форматирует числа в графиках («123,8» или «123.8»). Нет языка или он неразборчив — None."""
    from .layouts import lang_tag

    if not lang or not str(lang).strip():
        return None
    parts = lang_tag(lang).split("-")
    if len(parts) < 2 or not parts[0].isalpha():
        return None
    region = parts[-1] if len(parts[-1]) == 2 else None
    return f"{parts[0]}_{region}.UTF-8" if region else None


def pptx_lang(pptx) -> str | None:
    """Язык документа из docProps/core.xml (dc:language, его пишет наш сборщик из meta.lang), если он там есть."""
    try:
        with zipfile.ZipFile(pptx) as z:
            xml = z.read("docProps/core.xml").decode("utf-8", "replace")
    except Exception:
        return None
    m = re.search(r"<dc:language>([^<]+)</dc:language>", xml)
    return m.group(1).strip() if m else None


def lo_env(lang=None, base: dict | None = None) -> dict:
    """Окружение для soffice: LANG/LC_ALL по языку колоды. Остальные переменные не трогаем.
    Системная локаль не обязана быть сгенерирована (locale -a): у LibreOffice свои данные о локалях."""
    env = dict(os.environ if base is None else base)
    loc = locale_for_lang(lang)
    if loc:
        env["LANG"] = env["LC_ALL"] = loc
        env.pop("LANGUAGE", None)
    return env


def pptx_to_pdf(pptx, out_pdf=None, timeout: int = 120, soffice: str | None = None, lang=None) -> Path:
    """PPTX → PDF через LibreOffice. Каждый запуск — со свежим профилем (безопасно для параллельных запусков).

    lang — язык колоды (meta.lang): по нему выставляются LANG/LC_ALL, чтобы числа в графиках форматировались по локали
    («123,8» для ru). Не задан — берётся из самого PPTX (dc:language), нет и там — окружение не меняется."""
    soffice = soffice or find_soffice()
    if not soffice:
        raise RuntimeError("LibreOffice не найден. Установите его или задайте путь в переменной SOFFICE. "
                           "Без него можно рендерить через HTML: --backend html (менее точно).")
    pptx = Path(pptx).resolve()
    out_pdf = Path(out_pdf) if out_pdf else pptx.with_suffix(".pdf")
    work = Path(tempfile.mkdtemp(prefix="deckforge-lo-"))
    try:
        prof = work / "profile"
        env = lo_env(lang or pptx_lang(pptx))
        env["LO_PROFILE"] = str(prof)  # обёртка soffice читает LO_PROFILE; для обычного soffice есть -env ниже
        cmd = [soffice, "-env:UserInstallation=" + prof.as_uri(), "--headless", "--norestore", "--nolockcheck", "--nodefault", "--nologo",
               "--convert-to", "pdf", "--outdir", str(work), str(pptx)]
        kw = {"start_new_session": True} if os.name != "nt" else {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, text=True,
                             encoding="utf-8", errors="replace", **kw)
        try:
            log, _ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(p)
            p.communicate()
            raise RuntimeError(f"LibreOffice не уложился в {timeout} с (зависание или огромный файл). Повторите или используйте --backend html")
        made = work / (pptx.stem + ".pdf")
        if p.returncode != 0 or not made.is_file() or made.stat().st_size == 0:
            raise RuntimeError(f"LibreOffice не создал PDF (код {p.returncode}): {(log or '').strip()[-600:]}")
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(made, out_pdf)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return out_pdf


def pdf_fonts(pdf) -> list:
    """Шрифты, встроенные в PDF (без префикса подмножества). Нужен PyMuPDF."""
    return _call("pdf_fonts", pdf=str(pdf))["fonts"]


# ---------- PowerPoint (Windows, COM) ----------

_PS_EXPORT = r"""
param([string]$pptx, [string]$outdir, [int]$dpi, [string]$pdf)
$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject PowerPoint.Application
try {
  # Open(FileName, ReadOnly, Untitled, WithWindow): только чтение, без окна
  $pres = $app.Presentations.Open($pptx, -1, 0, 0)
  $w = [int][math]::Round($pres.PageSetup.SlideWidth * $dpi / 72)
  $h = [int][math]::Round($pres.PageSetup.SlideHeight * $dpi / 72)
  for ($i = 1; $i -le $pres.Slides.Count; $i++) {
    $pres.Slides.Item($i).Export((Join-Path $outdir ('slide-{0:D2}.png' -f $i)), 'PNG', $w, $h)
  }
  try { $pres.SaveAs($pdf, 32) } catch { }   # ppSaveAsPDF; PDF — необязательный бонус
  $pres.Close()
} finally {
  $app.Quit()
}
"""


def _powerpoint_render(pptx: Path, out_dir: Path, nums: list | None, dpi: int, timeout: int) -> dict:
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if not ps:
        raise RuntimeError("PowerShell не найден: бэкенд powerpoint работает только в Windows")
    work = Path(tempfile.mkdtemp(prefix="deckforge-pp-"))
    try:
        script = work / "export.ps1"
        script.write_text(_PS_EXPORT, encoding="utf-8-sig")
        pdf = out_dir / (pptx.stem + ".pdf")
        r = subprocess.run([ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-pptx", str(pptx), "-outdir", str(out_dir),
                            "-dpi", str(dpi), "-pdf", str(pdf)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f"PowerPoint не смог экспортировать слайды: {(r.stderr or r.stdout).strip()[-500:]}")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"PowerPoint не ответил за {timeout} с (закройте открытые окна PowerPoint и повторите)")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    allp = sorted(out_dir.glob("slide-[0-9][0-9].png"))
    if nums:
        keep = {f"slide-{i:02d}.png" for i in nums}
        for p in allp:
            if p.name not in keep:
                p.unlink()
        allp = [p for p in allp if p.name in keep]
    return {"pngs": allp, "pdf": pdf if pdf.is_file() else None, "n": None}


# ---------- HTML ----------

def _html_render(deck: dict, design: dict, d: Path, out_dir: Path, nums: list, dpi: int) -> list:
    from . import browser
    from .html import render_html

    fw = round(13.333 * dpi)
    fh = fw * 9 // 16
    page = out_dir / "_slide.html"
    pngs = []
    try:
        for n in nums:
            page.write_text(render_html(deck, design, d, mode="sheet", slides=[n], cols=1, frame_w=fw), encoding="utf-8")
            pngs.append(browser.screenshot(page, out_dir / f"slide-{n:02d}.png", fw + 24, fh + 24))
    finally:
        page.unlink(missing_ok=True)
    return pngs


# ---------- сборка PPTX и общий рендер ----------

def prepare_logo(design: dict, d: Path):
    """PNG логотипа для PowerPoint: готовый PNG рядом с SVG или растеризация через браузер (с кэшем)."""
    from . import browser

    t = design["theme"]
    if t.get("logo_png") and Path(t["logo_png"]).is_file():
        return Path(t["logo_png"])
    logo = t.get("logo")
    if logo and logo.lower().endswith(".svg") and Path(logo).is_file():
        cache = d / ".cache"
        cache.mkdir(exist_ok=True)
        out = cache / "logo.png"
        if out.is_file() and out.stat().st_mtime >= Path(logo).stat().st_mtime:
            return out
        inv = Path(logo).with_name(Path(logo).stem + "-inverse.svg")
        if inv.is_file():
            browser.rasterize_svg(inv, cache / "logo-inverse.png", 96)
        return browser.rasterize_svg(Path(logo), out, 96)
    return None


def build_deck_pptx(deck_dir, out=None) -> Path:
    """deck.json → PPTX (то, что получит пользователь). Структура проверяется, при ошибках — ValueError."""
    from . import store
    from .layouts import validate_deck
    from .pptx import build_pptx

    d = store.deck_dir(deck_dir)
    deck = store.load_deck(deck_dir)
    errs = validate_deck(deck)
    if errs:
        raise ValueError("исправьте deck.json:\n" + "\n".join(errs))
    design = store.load_design_for(deck, d)
    try:
        lp = prepare_logo(design, d)
    except Exception:
        lp = None  # без логотипа в футере будет название компании
    out = Path(out) if out else d / "deck.pptx"
    out.parent.mkdir(parents=True, exist_ok=True)
    return build_pptx(deck, design, out, d, lp)


def parse_slides(spec, n: int) -> list:
    """«2,5-7» или список чисел → номера слайдов в пределах 1..n (по возрастанию, без повторов)."""
    if spec is None or spec == "":
        return list(range(1, n + 1))
    if isinstance(spec, str):
        out = []
        for part in spec.split(","):
            part = part.strip()
            if "-" in part:
                a, b = part.split("-", 1)
                out += list(range(int(a), int(b) + 1))
            elif part:
                out.append(int(part))
    else:
        out = [int(i) for i in spec]
    return sorted({i for i in out if 1 <= i <= n})


def _choose_backend(backend: str) -> str:
    backend = (backend or "auto").lower()
    if backend in ("libreoffice", "lo", "soffice"):
        return "libreoffice"
    if backend in ("powerpoint", "html"):
        return backend
    if backend != "auto":
        raise ValueError(f"неизвестный бэкенд «{backend}»: auto | libreoffice | powerpoint | html")
    if powerpoint_available():
        return "powerpoint"
    if find_soffice() and can_rasterize():
        return "libreoffice"
    return "html"


def _clean_old(out: Path, n_slides: int | None):
    for f in out.glob("sheet*.png"):
        f.unlink()
    if n_slides:
        for f in out.glob("slide-*.png"):
            m = re.match(r"slide-(\d+)\.png$", f.name)
            if m and int(m.group(1)) > n_slides:
                f.unlink()


def _make_sheets(pngs: list, out: Path, cols: int, per: int = 12) -> tuple:
    if len(pngs) < 2:
        return None, []
    sheets = []
    if len(pngs) <= per:
        sheets.append(contact_sheet(pngs, out / "sheet.png", cols))
    else:
        per = -(-len(pngs) // -(-len(pngs) // per))  # поровну: 13 слайдов → 7 + 6, а не 12 + 1
        for k in range(0, len(pngs), per):
            chunk = pngs[k:k + per]
            nums = [int(re.search(r"(\d+)\.png$", Path(p).name).group(1)) for p in chunk]
            sheets.append(contact_sheet(chunk, out / f"sheet-{nums[0]:02d}-{nums[-1]:02d}.png", cols))
    return sheets[0], sheets


def render_pptx(pptx, out_dir, slides=None, dpi: int = 96, backend: str = "auto", timeout: int = 120, cols: int = 3) -> dict:
    """Рендер готового PPTX-файла (любого, не только нашего). Бэкенды libreoffice | powerpoint | auto (html для PPTX невозможен)."""
    t0 = time.time()
    pptx, out = Path(pptx).resolve(), Path(out_dir)
    if not pptx.is_file():
        raise FileNotFoundError(f"нет файла {pptx}")
    out.mkdir(parents=True, exist_ok=True)
    b = _choose_backend(backend)
    if b == "html":
        raise RuntimeError("PPTX нельзя отрисовать через HTML: нужен LibreOffice (+ PyMuPDF) или PowerPoint")
    res = _render_file(pptx, out, slides, max(40, min(int(dpi), 300)), b, timeout, cols)
    res["seconds"] = round(time.time() - t0, 2)
    return res


def _render_file(pptx: Path, out: Path, slides, dpi: int, b: str, timeout: int, cols: int, lang=None) -> dict:
    notes: list = []
    req = pptx_fonts(pptx)
    if b == "powerpoint":
        r = _powerpoint_render(pptx, out, None, dpi, timeout)
        nums = parse_slides(slides, len(r["pngs"]))
        pngs = [p for p in r["pngs"] if int(re.search(r"(\d+)\.png$", p.name).group(1)) in nums]
        for p in r["pngs"]:
            if p not in pngs:
                p.unlink()
        pdf, missing, empty = r["pdf"], [], []
        notes.append("PowerPoint: подмену шрифтов не определяем (fonts_missing пуст)")
    else:
        if not can_rasterize():
            raise RuntimeError("нет растеризатора PDF → PNG: " + PIP_HINT + " (в этом или другом Python; путь ко второму — DECK_PYTHON)")
        pdf = pptx_to_pdf(pptx, out / (pptx.stem + ".pdf"), timeout, lang=lang)
        ras = _call("rasterize", pdf=str(pdf), out_dir=str(out), nums=slides if isinstance(slides, str) or slides is None else list(slides), dpi=dpi)
        pngs = [Path(p) for p in ras["pngs"]]
        missing = missing_fonts(req, ras["fonts"])
        empty = sorted(int(k) for k, v in ras["ink"].items() if v < 0.002)
    for f in out.glob("sheet*.png"):
        f.unlink()
    sheet, sheets = _make_sheets(pngs, out, cols)
    return {"backend": b, "pngs": pngs, "pdf": pdf, "sheet": sheet, "sheets": sheets, "fonts_missing": missing, "empty_slides": empty,
            "pptx": pptx, "notes": notes}


def render_deck(deck_dir, slides: list | None = None, dpi: int = 96, backend: str = "auto", out_dir=None, timeout: int = 120, cols: int = 3) -> dict:
    """Собирает PPTX из deck.json и рендерит его в PNG: {backend, pngs, pdf, sheet, fonts_missing, seconds, ...}.

    slides — номера слайдов для PNG (PDF всегда целиком); out_dir по умолчанию <папка колоды>/preview.
    В out_dir лежат также deck.pptx и deck.pdf, из которых сделаны картинки, и sheet.png (контакт-лист)."""
    from . import store

    t0 = time.time()
    d = store.deck_dir(deck_dir)
    out = Path(out_dir) if out_dir else d / "preview"
    out.mkdir(parents=True, exist_ok=True)
    dpi = max(40, min(int(dpi), 300))
    b = _choose_backend(backend)
    notes: list = []
    if backend in (None, "auto") and b == "html":
        why = "LibreOffice не найден" if not find_soffice() else "нет PyMuPDF (%s)" % PIP_HINT
        notes.append(f"{why} — картинки сделаны из HTML и могут отличаться от PPTX")
    if b == "html":
        deck = store.load_deck(deck_dir)
        from .layouts import validate_deck

        errs = validate_deck(deck)
        if errs:
            raise ValueError("исправьте deck.json:\n" + "\n".join(errs))
        design = store.load_design_for(deck, d)
        nums = parse_slides(slides, len(deck["slides"]))
        _clean_old(out, len(deck["slides"]))
        pngs = [Path(p) for p in _html_render(deck, design, d, out, nums, dpi)]
        sheet, sheets = _make_sheets(pngs, out, cols) if (len(pngs) > 1 and can_rasterize_sheet()) else (None, [])
        return {"backend": "html", "pngs": pngs, "pdf": None, "sheet": sheet, "sheets": sheets, "fonts_missing": [], "empty_slides": [],
                "pptx": None, "notes": notes, "seconds": round(time.time() - t0, 2)}
    pptx = build_deck_pptx(deck_dir, out / "deck.pptx")
    try:
        lang = (store.load_deck(deck_dir).get("meta") or {}).get("lang")  # локаль LibreOffice — по языку колоды
    except (OSError, ValueError, AttributeError):
        lang = None
    res = _render_file(pptx, out, slides, dpi, b, timeout, cols, lang)
    res["notes"] = notes + res["notes"]
    res["seconds"] = round(time.time() - t0, 2)
    return res


def can_rasterize_sheet() -> bool:
    return _pil() or can_rasterize()


# ---------- запуск как «рабочий» процесс ----------

def _worker_main(op: str):
    try:
        args = json.loads(sys.stdin.read() or "{}")
        res = _OPS[op](**args)
    except Exception as e:  # noqa: BLE001
        res = {"error": f"{type(e).__name__}: {e}"}
    sys.stdout.write("\n" + RESULT_MARK + json.dumps(res, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "_worker":
        _worker_main(sys.argv[2])
    else:
        print("Модуль вызывается из deck.py (deck.py render <папка>).", file=sys.stderr)
        sys.exit(2)
