"""PDF и PNG через установленный Edge/Chrome (headless, командная строка — без Node/puppeteer).
На Windows 10/11 Edge есть всегда. Если есть chrome-headless-shell — предпочитаем его: полный Chrome
с «новым headless» в ~5% запусков зависает, headless-shell — ни разу."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def _candidates():
    env = os.environ.get
    pf86 = env("ProgramFiles(x86)") or r"C:\Program Files (x86)"
    pf = env("ProgramFiles") or r"C:\Program Files"
    local = env("LOCALAPPDATA") or ""
    c = [env("CHROME_PATH")]
    # chrome-headless-shell стабильнее полного Chrome: ищем его раньше остальных
    for name in ("chrome-headless-shell", "chrome-headless-shell.exe"):
        w = shutil.which(name)
        if w:
            c.append(w)
    c += ["/home/ubuntu/tools/chrome/chrome-headless-shell"]
    if os.name == "nt":
        c += [
            os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(pf86, r"Google\Chrome\Application\chrome.exe"),
            local and os.path.join(local, r"Google\Chrome\Application\chrome.exe"),
            local and os.path.join(local, r"Microsoft\Edge\Application\msedge.exe"),
        ]
    c += [
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ]
    for name in ("msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        w = shutil.which(name)
        if w:
            c.append(w)
    return [x for x in c if x]


def find_browser() -> str | None:
    for c in _candidates():
        if os.path.isfile(c):
            return c
    return None


class _TempDir:
    """Временная папка, удаление которой не падает: на Windows фоновые процессы Edge
    (crashpad) ещё несколько секунд держат файлы профиля."""

    def __init__(self, prefix: str):
        self.path = tempfile.mkdtemp(prefix=prefix)

    def __enter__(self) -> str:
        return self.path

    def __exit__(self, *exc):
        shutil.rmtree(self.path, ignore_errors=True)
        return False


TIMEOUT = 30  # секунд на один запуск; при зависании — один повтор со свежим профилем


def _run(args: list, out: Path, timeout: int = TIMEOUT):
    """Запускает браузер; при таймауте повторяет один раз (редкое зависание headless)."""
    exe = find_browser()
    if not exe:
        raise RuntimeError("Не найден Edge/Chrome. Укажите путь в переменной окружения CHROME_PATH.")
    try:
        return _run_once(exe, args, out, timeout)
    except subprocess.TimeoutExpired:
        pass
    try:
        return _run_once(exe, args, out, timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"браузер не ответил за {timeout} с дважды (антивирус/политики?). Повторите или задайте другой браузер в CHROME_PATH "
                           "(лучше chrome-headless-shell)")


def _run_once(exe: str, args: list, out: Path, timeout: int):
    with _TempDir("deckforge-") as prof:
        cmd = [exe, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               "--disable-extensions", "--hide-scrollbars", "--mute-audio", "--allow-file-access-from-files",
               # без фоновых обращений к сервисам — за корпоративным прокси они подвешивают запуск
               "--disable-background-networking", "--disable-component-update", "--disable-sync",
               "--disable-default-apps", "--no-pings", "--disable-features=Translate,OptimizationHints,MediaRouter,AutofillServerCommunication",
               f"--user-data-dir={prof}", "--virtual-time-budget=10000"] + args
        if out.exists():
            try:
                out.unlink()
            except PermissionError:
                raise RuntimeError(f"{out.name} открыт в другой программе — закройте его и повторите")
        # Вывод — в файл, а не в PIPE: дочерние процессы браузера (crashpad) наследуют каналы
        # и держат их открытыми, из-за чего subprocess ждёт до таймаута.
        log = Path(prof) / "stderr.log"
        with open(log, "wb") as errf:  # TimeoutExpired наверх: _run повторит запуск
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=errf, stdin=subprocess.DEVNULL, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        err = log.read_text("utf-8", "replace").strip().splitlines()[-3:]
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError(f"Браузер не создал {out.name}: {' | '.join(err) or 'без сообщения'}")
    return out


def print_pdf(html_file: Path, out: Path) -> Path:
    return _run(["--no-pdf-header-footer", "--print-to-pdf-no-header", f"--print-to-pdf={out}", Path(html_file).resolve().as_uri()], Path(out))


def screenshot(html_file: Path, out: Path, width: int, height: int, transparent: bool = False) -> Path:
    args = [f"--window-size={width},{height}", f"--screenshot={out}"]
    if transparent:
        args.append("--default-background-color=00000000")
    return _run(args + [Path(html_file).resolve().as_uri()], Path(out))


def rasterize_svg(svg: Path, out: Path, height: int = 96) -> Path | None:
    """SVG-логотип → PNG (для PowerPoint). None, если браузера нет."""
    import base64
    import re

    data = Path(svg).read_bytes()
    m = re.search(rb'viewBox="[\d.\-]+ [\d.\-]+ ([\d.]+) ([\d.]+)"', data)
    ratio = float(m.group(1)) / float(m.group(2)) if m else 4.0
    w = max(1, round(height * ratio))
    with _TempDir("deckforge-svg-") as d:
        page = Path(d) / "logo.html"
        page.write_text(
            '<html><body style="margin:0;background:transparent;overflow:hidden">'
            f'<img style="display:block;width:{w}px;height:{height}px" src="data:image/svg+xml;base64,{base64.b64encode(data).decode()}">'
            "</body></html>", encoding="utf-8")
        try:
            return screenshot(page, Path(out), w, height, transparent=True)
        except Exception:
            return None
