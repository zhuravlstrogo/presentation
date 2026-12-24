"""Текст и таблицы из DOCX / XLSX / PPTX без сторонних библиотек (для подготовки презентации).
PDF читается через PyMuPDF, если он есть (здесь или в другом Python — см. render.py), иначе его читает сам агент.
pptx_as_deck() превращает чужой PPTX в «колоду» для проверок (аудит чисел и т. п.)."""
from __future__ import annotations

import re
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def extract(path, max_rows: int = 300) -> str:
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".docx":
        return docx(p)
    if ext in (".xlsx", ".xlsm"):
        return xlsx(p, max_rows)
    if ext == ".pptx":
        return pptx(p)
    if ext == ".pdf":
        return pdf(p)
    if ext in (".md", ".txt", ".csv", ".tsv", ".json", ".html", ".htm"):
        return p.read_text(encoding="utf-8-sig", errors="replace")
    raise ValueError(f"Формат {ext} не поддерживается: docx, xlsx, pptx, pdf, md, txt, csv, json.")


_PDF_SNIPPET = ("import sys,pymupdf;d=pymupdf.open(sys.argv[1]);"
                "sys.stdout.buffer.write('\\n\\n'.join(p.get_text() for p in d).encode('utf-8'))")


def pdf(p: Path) -> str:
    """Текст PDF: PyMuPDF здесь, иначе — в другом Python, где он есть (DECK_PYTHON, venv, PATH). Страницы разделены пустой строкой."""
    try:
        import pymupdf  # type: ignore
        d = pymupdf.open(str(p))
        return "\n\n".join(pg.get_text() for pg in d)
    except ImportError:
        pass
    try:
        from . import render
        py = render._alt_python("pymupdf")
    except Exception:
        py = None
    if not py:
        raise ValueError("Для PDF нужен PyMuPDF (pip install pymupdf) или откройте PDF инструментом Read и сохраните текст в .md/.txt")
    r = subprocess.run([py, "-I", "-c", _PDF_SNIPPET, str(p)], capture_output=True, timeout=300)
    if r.returncode != 0:
        raise ValueError("Не удалось прочитать PDF: " + r.stderr.decode("utf-8", "replace")[-300:])
    return r.stdout.decode("utf-8", "replace")


def _md_table(rows) -> str:
    rows = [[str(c if c is not None else "").replace("\n", " ").replace("|", "/").strip() for c in r] for r in rows if any(str(c or "").strip() for c in r)]
    if not rows:
        return ""
    n = max(len(r) for r in rows)
    rows = [r + [""] * (n - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * n]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(out)


def docx(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(f"{W}body")
    out = []

    def para_text(el):
        return "".join(t.text or "" for t in el.iter() if t.tag in (f"{W}t", f"{W}tab") and (t.text or t.tag == f"{W}tab")).strip()

    for el in body:
        if el.tag == f"{W}p":
            txt = para_text(el)
            if not txt:
                continue
            style = el.find(f"{W}pPr/{W}pStyle")
            sv = style.get(f"{W}val", "") if style is not None else ""
            m = re.search(r"(?:Heading|Заголовок)\s*(\d)", sv, re.I)
            if m:
                out.append("#" * min(6, int(m.group(1))) + " " + txt)
            elif el.find(f"{W}pPr/{W}numPr") is not None or re.search(r"List", sv, re.I):
                out.append("- " + txt)
            else:
                out.append(txt)
        elif el.tag == f"{W}tbl":
            rows = []
            for tr in el.iter(f"{W}tr"):
                rows.append([" ".join(para_text(pp) for pp in tc.iter(f"{W}p")).strip() for tc in tr.iter(f"{W}tc")])
            out.append(_md_table(rows))
    return "\n\n".join(x for x in out if x)


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref).group(0)
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def xlsx(p: Path, max_rows: int) -> str:
    with zipfile.ZipFile(p) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(f"{S}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{S}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")).iter(f"{PR}Relationship")}
        out = []
        for sh in wb.iter(f"{S}sheet"):
            target = rels.get(sh.get(f"{R}id"), "")
            target = target.lstrip("/")
            path = target if target.startswith("xl/") else "xl/" + target
            if path not in names:
                continue
            root = ET.fromstring(z.read(path))
            rows = []
            for row in root.iter(f"{S}row"):
                cells = {}
                for c in row.iter(f"{S}c"):
                    t = c.get("t")
                    v = c.find(f"{S}v")
                    if t == "s" and v is not None:
                        val = shared[int(v.text)]
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter(f"{S}t"))
                    elif v is not None:
                        val = v.text
                        try:
                            f = float(val)
                            val = str(int(f)) if f == int(f) and abs(f) < 1e15 else str(round(f, 4))
                        except (TypeError, ValueError):
                            pass
                    else:
                        val = ""
                    cells[_col_index(c.get("r", "A1"))] = val
                if cells:
                    rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
                if len(rows) >= max_rows:
                    break
            out.append(f"## Лист «{sh.get('name')}»\n" + (_md_table(rows) or "(пусто)") + (f"\n…показано {max_rows} строк" if len(rows) >= max_rows else ""))
        return "\n\n".join(out)


def _plain(t: str) -> str:
    """Неразрывные пробелы и мягкие переносы — в обычные пробелы/ничто: для чтения и поиска это одно и то же."""
    return t.replace("\u00a0", " ").replace("\u202f", " ").replace("\u00ad", "")


def pptx_slides(p: Path) -> list:
    """[{'texts': [абзацы], 'tables': [строки], 'notes': str}] по слайдам PPTX (номера страниц «01 / 20» отброшены)."""
    with zipfile.ZipFile(p) as z:
        names = set(z.namelist())
        pres = ET.fromstring(z.read("ppt/presentation.xml"))
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("ppt/_rels/presentation.xml.rels")).iter(f"{PR}Relationship")}
        P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
        out = []
        for sid in pres.iter(f"{P}sldId"):
            target = "ppt/" + rels[sid.get(f"{R}id")].lstrip("/").replace("ppt/", "", 1)
            root = ET.fromstring(z.read(target))
            paras = []
            for para in root.iter(f"{A}p"):
                t = _plain("".join(x.text or "" for x in para.iter(f"{A}t"))).strip()
                if t and not re.fullmatch(r"\d{1,2}\s*/\s*\d{1,2}", t):
                    paras.append(t)
            tables = []
            for tbl in root.iter(f"{A}tbl"):
                tables.append([[_plain("".join(x.text or "" for x in tc.iter(f"{A}t"))) for tc in tr.iter(f"{A}tc")] for tr in tbl.iter(f"{A}tr")])
            notes = ""
            rel_path = target.replace("slides/", "slides/_rels/") + ".rels"
            if rel_path in names:
                for r in ET.fromstring(z.read(rel_path)).iter(f"{PR}Relationship"):
                    if r.get("Type", "").endswith("/notesSlide"):
                        npath = "ppt/" + r.get("Target").replace("../", "")
                        if npath in names:
                            nt = [_plain("".join(x.text or "" for x in pp.iter(f"{A}t"))).strip() for pp in ET.fromstring(z.read(npath)).iter(f"{A}p")]
                            notes = " ".join(t for t in nt if t and not t.isdigit())
            out.append({"texts": paras, "tables": tables, "notes": notes})
        return out


def pptx(p: Path) -> str:
    out = []
    for i, s in enumerate(pptx_slides(p), 1):
        paras = list(s["texts"]) + [_md_table(t) for t in s["tables"]]
        out.append(f"## Слайд {i}\n" + "\n".join(paras) + (f"\n> Заметки: {s['notes']}" if s["notes"] else ""))
    return "\n\n".join(out)


def pptx_as_deck(path) -> dict:
    """Чужой PPTX как колода для проверок: {'slides': [{'layout': 'pptx', 'text': [абзацы], 'tables': …, 'notes': …}]}.
    Годится для audit_numbers и подсчёта слов; макеты и заголовки не восстанавливаются."""
    slides = []
    for s in pptx_slides(Path(path)):
        d = {"layout": "pptx", "text": s["texts"]}
        if s["tables"]:
            d["tables"] = s["tables"]
        if s["notes"]:
            d["notes"] = s["notes"]
        slides.append(d)
    return {"meta": {"title": Path(path).stem}, "slides": slides}
