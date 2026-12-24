"""Аудит чисел: каждое число на слайдах и в заметках ищется в тексте источника.

  audit_numbers(deck, source_text) -> [Issue]    warn «число не найдено в источнике — проверьте или укажите, как вычислено»
  audit_stats(deck, source_text)   -> dict       сколько чисел проверено и сколько не найдено (для метрик и сравнения колод)

Поиск устойчив к записи: пробелы и неразрывные пробелы в тысячах, запятая и точка, диапазоны «550–800»,
масштабы «тыс.», «млн», «млрд» («2,2 млрд» = «2 200 млн»), округление до точности, с какой число записано на слайде
(351,08 → «351»; 4 170 млн → «4,2 млрд»). Пропускаются: числа 1–9 без дробной части, номера разделов и слайдов
(«раздел 5.1», «§10.4», «слайды 3–5»), даты вида 02.09.2026. Годы проверяются, как остальные числа.
Только стандартная библиотека; модуль самодостаточен (не зависит от legacy-конвейера).
"""
from __future__ import annotations

import bisect
import re

NUM = re.compile(r"(?<![\w.,/])(\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+|\d+)(?:[.,](\d+))?(?!\d)")
MULT = re.compile(r"\s?(тысяч\w*|тыс|миллион\w*|млн|миллиард\w*|млрд|триллион\w*|трлн|thousand|million|billion|bn)(?![а-яёa-z])", re.I)
SCALE = (("тыс", 1e3), ("thousand", 1e3), ("млн", 1e6), ("миллион", 1e6), ("million", 1e6), ("млрд", 1e9), ("миллиард", 1e9), ("billion", 1e9),
         ("bn", 1e9), ("трлн", 1e12), ("триллион", 1e12))
UCODE = re.compile(r"\[U\+([0-9A-Fa-f]{4,6})\]")
DATE = re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b")
REF = re.compile(r"(?:разд\w*|пункт\w*|пп?\.|§+|глав\w*|слайд\w*|сл\.|рис\w*\.?|табл\w*\.?|стр\.|приложени\w*)\s*(?:№\s*)?"
                 r"\d+(?:[.,]\d+)*(?:\s*(?:[–—\-]|,|и|или)\s*\d+(?:[.,]\d+)*)*", re.I)
RANGE_SEP = re.compile(r"^\s?[–—\-]\s?$|^\s?(?:до|и)\s$")
SKIP_KEYS = {"layout", "source", "id", "number", "highlightColumn", "trend", "type", "image", "date"}


def _fix_ucodes(text: str) -> str:
    return UCODE.sub(lambda m: chr(int(m.group(1), 16)), text or "")


def _norm(text: str) -> str:
    t = _fix_ucodes(text)
    t = t.replace("\u00ad", "").replace("−", "-")
    return t


def _mask(text: str) -> str:
    """Закрывает пробелами даты и ссылки на разделы/слайды (длина строки не меняется)."""
    def blank(m):
        return " " * (m.end() - m.start())
    return REF.sub(blank, DATE.sub(blank, text))


def extract(text: str) -> list:
    """[{'val','dec','mult','raw','start','end','group'}] — числа текста; у левого конца диапазона масштаб правого."""
    t = _mask(_norm(text))
    found = []
    for m in NUM.finditer(t):
        whole = re.sub(r"\s", "", m.group(1))
        frac = m.group(2) or ""
        val = float(whole + ("." + frac if frac else ""))
        end = m.end()
        mm = MULT.match(t, end)
        mult = None
        if mm:
            w = mm.group(1).lower()
            for k, v in SCALE:
                if w.startswith(k):
                    mult = v
                    break
        found.append({"val": val, "dec": len(frac), "mult": mult, "raw": m.group(0), "start": m.start(), "end": end,
                      "group": bool(re.search(r"\s", m.group(1))), "whole": whole, "frac": frac})
    for i in range(len(found) - 1):
        a, b = found[i], found[i + 1]
        if a["mult"] is None and b["mult"] is not None and RANGE_SEP.match(t[a["end"]:b["start"]]):
            a["mult"] = b["mult"]  # «550–800 млн»: 550 тоже в миллионах
    return found


# ---------- источник ----------

class Pool:
    """Все числа источника (и их масштабированные значения) в отсортированном списке: поиск с допуском за O(log n)."""

    def __init__(self, text: str):
        vals = set()
        for e in extract(text):
            vals.add(e["val"])
            if e["mult"]:
                vals.add(e["val"] * e["mult"])
            if len(e["frac"]) == 3 and 1 <= len(e["whole"]) <= 3:  # «1,234» у англоязычных = 1234
                vals.add(float(e["whole"] + e["frac"]))
            if e["group"]:  # «15 25» мог быть перечислением; ложное «нашлось» дешевле ложной тревоги
                for part in re.split(r"[ \u00a0\u202f\u2009]", e["raw"]):
                    if part.strip():
                        vals.add(float(part.replace(",", ".")))
        self.vals = sorted(vals)

    def has(self, cand: float, tol: float) -> bool:
        lo = bisect.bisect_left(self.vals, cand - tol - 1e-9 * max(1.0, abs(cand)))
        return lo < len(self.vals) and self.vals[lo] <= cand + tol + 1e-9 * max(1.0, abs(cand))


def _found(e: dict, pool: Pool) -> bool:
    """Число слайда есть в источнике: точно или с точностью записи (половина последнего знака)."""
    tol = 0.5 * 10 ** (-e["dec"])
    if pool.has(e["val"], tol):
        return True
    if e["mult"]:
        return pool.has(e["val"] * e["mult"], tol * e["mult"])
    return False


def _trivial(e: dict) -> bool:
    return e["dec"] == 0 and e["val"] < 10 and not e["mult"]


# ---------- колода ----------

def _walk(v, path=""):
    """[(путь, текст)]: видимые строки и числа слайда, в том числе значения диаграмм как текст."""
    if isinstance(v, dict):
        for k, x in v.items():
            if k in SKIP_KEYS:
                continue
            yield from _walk(x, f"{path}.{k}" if path else str(k))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from _walk(x, f"{path}[{i}]")
    elif isinstance(v, bool) or v is None:
        return
    elif isinstance(v, (int, float)):
        yield path, (repr(v).replace(".", ",") if isinstance(v, float) else str(v))
    else:
        yield path, str(v)


def slide_strings(slide: dict, with_notes: bool = True) -> list:
    out = [(p, t) for p, t in _walk({k: v for k, v in slide.items() if k != "notes"})]
    if with_notes and isinstance(slide.get("notes"), str) and slide["notes"].strip():
        out.append(("notes", slide["notes"]))
    return out


def audit_stats(deck: dict, source_text: str) -> dict:
    """{'numbers': проверено чисел, 'missing': не найдено, 'items': [{slide, element, raw, ctx}]}."""
    pool = Pool(source_text or "")
    total, items = 0, []
    for n, s in enumerate((deck or {}).get("slides") or [], 1):
        if not isinstance(s, dict):
            continue
        for path, text in slide_strings(s):
            clean = re.sub(r"\*\*", "", text)
            for e in extract(clean):
                if _trivial(e):
                    continue
                total += 1
                if not _found(e, pool):
                    ctx = clean[max(0, e["start"] - 30):e["end"] + 20].replace("\n", " ").strip()
                    items.append({"slide": n, "element": path, "raw": e["raw"] + (" " + MULT.match(clean, e["end"]).group(1) if MULT.match(clean, e["end"]) else ""),
                                  "ctx": ctx})
    return {"numbers": total, "missing": len(items), "items": items}


def audit_numbers(deck: dict, source_text: str) -> list:
    """Issue warn для каждого слайда и элемента, где есть числа, которых нет в источнике. Без источника — пусто."""
    if not source_text or not source_text.strip():
        return []
    st = audit_stats(deck, source_text)
    groups: dict = {}
    for it in st["items"]:
        groups.setdefault((it["slide"], it["element"]), []).append(it)
    out = []
    for (n, el), lst in groups.items():
        nums = [x["raw"].strip() for x in lst]
        if len(lst) == 1:
            msg = f"Число {nums[0]} не найдено в источнике — проверьте или укажите, как вычислено («…{lst[0]['ctx']}…»)"
        else:
            msg = f"Числа {', '.join(nums[:6])}{'…' if len(nums) > 6 else ''} не найдены в источнике — проверьте или укажите, как вычислены"
        out.append({"slide": n, "level": "warn", "code": "number_not_in_source", "element": el, "msg": msg})
    out.sort(key=lambda i: i["slide"])
    return out
