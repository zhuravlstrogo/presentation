"""Подсказки для ручной оценки must-know: где в деке встречаются маркеры тезисов M1–M12.

Это не оценка, а навигация: итоговый балл ставится чтением слайдов.
usage: python3 score_hints.py <deck.json>
"""
import json
import re
import sys

MARKERS = {
    "M1": [r"2\s?247", r"351"],
    "M2": [r"JORC", r"NI\s?43"],
    "M3": [r"82", r"88", r"гидромет", r"двухстад", r"токсич", r"мышьяк", r"ртут"],
    "M4": [r"\b77\b", r"123[,.]8", r"550", r"800"],
    "M5": [r"ЛЭП", r"Бийск", r"Чуйск", r"через\s+(РФ|Росси)"],
    "M6": [r"Сийлхэм", r"нацпарк|национальн\w+ парк", r"длинным названием"],
    "M7": [r"шоу-?стоппер|стоп-фактор"],
    "M8": [r"45\s?%", r"35\s?%", r"20\s?%", r"сценари"],
    "M9": [r"Ростех", r"50\s?%", r"стратегическ"],
    "M10": [r"пилот", r"150", r"200\s?т", r"этап"],
    "M11": [r"5[,.]5", r"\$?22", r"окупаем"],
    "M12": [r"58[,.]2", r"72[,.]6", r"противореч", r"предварит", r"достоверн|надёжн|надежн"],
}


def texts(slide):
    body, notes = [], slide.get("notes", "") or ""
    def walk(v, key=""):
        if key in ("notes", "layout", "id"):
            return
        if isinstance(v, str):
            body.append(v)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(x, k)
        elif isinstance(v, (int, float)):
            body.append(str(v))
    walk(slide)
    return " ".join(body), notes


def main(path):
    deck = json.load(open(path, encoding="utf-8"))
    slides = deck["slides"]
    for m, pats in MARKERS.items():
        hits = []
        for i, s in enumerate(slides, 1):
            body, notes = texts(s)
            hb = [p for p in pats if re.search(p, body, re.I)]
            hn = [p for p in pats if re.search(p, notes, re.I)]
            if hb or hn:
                hits.append(f"{i}:{'S' if hb else ''}{'n' if hn else ''}({len(hb)}/{len(hn)})")
        print(f"{m:4} {' '.join(hits) or '—'}")


if __name__ == "__main__":
    main(sys.argv[1])
