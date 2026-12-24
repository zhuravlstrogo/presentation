"""Минимальный YAML-парсер для frontmatter DESIGN.md (без сторонних библиотек).

Поддерживает подмножество, которое встречается в DESIGN.md: вложенные словари по отступам,
списки (`- x`, в т.ч. словари в списках), flow-коллекции `[a, b]` и `{a: b}`, строки в
кавычках, block-скаляры `|` и `>`, многострочные plain-скаляры, комментарии.
Если установлен PyYAML — используется он.
"""
from __future__ import annotations

import re

__all__ = ["load"]


def load(text: str):
    try:
        import yaml  # type: ignore

        return yaml.safe_load(text)
    except ImportError:
        return _Parser(text).parse()


_INT = re.compile(r"^[-+]?\d+$")
_FLOAT = re.compile(r"^[-+]?(\d+\.\d*|\.\d+)([eE][-+]?\d+)?$")


def scalar(s: str):
    s = s.strip()
    if s == "" or s in ("~", "null", "Null", "NULL"):
        return None
    if s[0] == '"' and s.endswith('"') and len(s) >= 2:
        return _unescape_double(s[1:-1])
    if s[0] == "'" and s.endswith("'") and len(s) >= 2:
        return s[1:-1].replace("''", "'")
    low = s.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if _INT.match(s):
        try:
            return int(s)
        except ValueError:
            return s
    if _FLOAT.match(s):
        return float(s)
    return s


def _unescape_double(s: str) -> str:
    out, i = [], 0
    esc = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/", "r": "\r", "0": "\0"}
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            n = s[i + 1]
            if n == "u" and i + 5 < len(s):
                out.append(chr(int(s[i + 2 : i + 6], 16)))
                i += 6
                continue
            out.append(esc.get(n, n))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def strip_comment(s: str) -> str:
    """Убирает ` # комментарий` вне кавычек."""
    q = None
    for i, c in enumerate(s):
        if q:
            if c == q:
                q = None
        elif c in "\"'" and (i == 0 or s[i - 1] in " \t[{,:"):
            q = c
        elif c == "#" and (i == 0 or s[i - 1] in " \t"):
            return s[:i].rstrip()
    return s.rstrip()


def split_key(s: str):
    """'key: value' → (key, value) или None, если это не пара ключ-значение."""
    q = None
    depth = 0
    for i, c in enumerate(s):
        if q:
            if c == q:
                q = None
            continue
        if c in "\"'" and i == 0:
            q = c
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        elif c == ":" and depth == 0 and (i + 1 == len(s) or s[i + 1] in " \t"):
            key = s[:i].strip()
            if not key:
                return None
            return scalar(key) if key[0] in "\"'" else key, s[i + 1 :].strip()
    return None


def parse_flow(s: str):
    s = s.strip()
    pos = 0

    def ws():
        nonlocal pos
        while pos < len(s) and s[pos] in " \t\n":
            pos += 1

    def value():
        nonlocal pos
        ws()
        if pos < len(s) and s[pos] == "[":
            pos += 1
            out = []
            ws()
            if pos < len(s) and s[pos] == "]":
                pos += 1
                return out
            while pos < len(s):
                out.append(value())
                ws()
                if pos < len(s) and s[pos] == ",":
                    pos += 1
                    ws()
                    if pos < len(s) and s[pos] == "]":
                        pos += 1
                        return out
                    continue
                if pos < len(s) and s[pos] == "]":
                    pos += 1
                    return out
                break
            return out
        if pos < len(s) and s[pos] == "{":
            pos += 1
            out = {}
            ws()
            if pos < len(s) and s[pos] == "}":
                pos += 1
                return out
            while pos < len(s):
                ws()
                k = atom(stop=":,}")
                ws()
                v = None
                if pos < len(s) and s[pos] == ":":
                    pos += 1
                    v = value()
                out[k] = v
                ws()
                if pos < len(s) and s[pos] == ",":
                    pos += 1
                    continue
                if pos < len(s) and s[pos] == "}":
                    pos += 1
                    return out
                break
            return out
        return atom(stop=",]}")

    def atom(stop):
        nonlocal pos
        ws()
        if pos < len(s) and s[pos] in "\"'":
            q = s[pos]
            j = pos + 1
            while j < len(s):
                if s[j] == q:
                    if q == "'" and j + 1 < len(s) and s[j + 1] == "'":
                        j += 2
                        continue
                    if q == '"' and s[j - 1] == "\\" and s[j - 2 : j] != "\\\\":
                        j += 1
                        continue
                    break
                j += 1
            tok = s[pos : j + 1]
            pos = j + 1
            return scalar(tok)
        j = pos
        while j < len(s) and s[j] not in stop:
            if s[j] == ":" and ":" in stop and (j + 1 < len(s) and s[j + 1] not in " \t"):
                j += 1  # двоеточие внутри значения (например, URL)
                continue
            j += 1
        tok = s[pos:j]
        pos = j
        return scalar(tok)

    return value()


class _Parser:
    def __init__(self, text: str):
        self.lines = text.replace("\r\n", "\n").replace("\t", "  ").split("\n")

    @staticmethod
    def indent(line: str) -> int:
        return len(line) - len(line.lstrip(" "))

    def significant(self, i: int) -> int:
        while i < len(self.lines):
            st = self.lines[i].strip()
            if st and not st.startswith("#") and st != "---" and st != "...":
                return i
            i += 1
        return i

    def parse(self):
        i = self.significant(0)
        if i >= len(self.lines):
            return None
        val, _ = self.block(i, self.indent(self.lines[i]))
        return val

    def block(self, i: int, ind: int):
        line = self.lines[i]
        st = line.strip()
        if st.startswith("- ") or st == "-":
            return self.seq(i, ind)
        if split_key(strip_comment(st)) is not None:
            return self.mapping(i, ind)
        # одиночный скаляр (многострочный plain)
        parts = []
        while i < len(self.lines):
            j = self.significant(i)
            if j >= len(self.lines) or self.indent(self.lines[j]) < ind:
                break
            parts.append(strip_comment(self.lines[j].strip()))
            i = j + 1
        return scalar(" ".join(parts)), i

    def mapping(self, i: int, ind: int):
        out = {}
        while True:
            i = self.significant(i)
            if i >= len(self.lines):
                break
            line = self.lines[i]
            cur = self.indent(line)
            st = line.strip()
            if cur < ind or (cur == ind and (st.startswith("- ") or st == "-")):
                break
            if cur > ind:
                i += 1  # мусорный отступ — пропускаем
                continue
            kv = split_key(strip_comment(st))
            if kv is None:
                i += 1
                continue
            key, rest = kv
            i += 1
            out[key], i = self.value(rest, i, ind)
        return out, i

    def value(self, rest: str, i: int, ind: int):
        if rest == "":
            j = self.significant(i)
            if j < len(self.lines):
                nxt = self.lines[j]
                nind = self.indent(nxt)
                if nind > ind or (nind == ind and nxt.strip().startswith("- ")):
                    return self.block(j, nind)
            return None, i
        if rest[0] in "|>":
            return self.block_scalar(rest, i, ind)
        if rest[0] in "[{":
            buf = rest
            while not _balanced(buf) and i < len(self.lines):
                buf += " " + strip_comment(self.lines[i].strip())
                i += 1
            return parse_flow(buf), i
        if rest[0] in "\"'" and not (len(rest) > 1 and rest.endswith(rest[0])):
            # строка в кавычках, продолжающаяся на следующих строках
            buf = rest
            while i < len(self.lines) and not (len(buf) > 1 and buf.rstrip().endswith(rest[0])):
                buf += " " + self.lines[i].strip()
                i += 1
            return scalar(buf), i
        # plain-скаляр с возможным продолжением на более глубоком отступе
        parts = [rest]
        while True:
            j = self.significant(i)
            if j >= len(self.lines) or self.indent(self.lines[j]) <= ind:
                break
            nxt = strip_comment(self.lines[j].strip())
            parts.append(nxt)
            i = j + 1
        return scalar(" ".join(parts)), i

    def block_scalar(self, header: str, i: int, ind: int):
        folded = header[0] == ">"
        chomp = "-" if "-" in header else "+" if "+" in header else ""
        body = []
        block_ind = None
        while i < len(self.lines):
            line = self.lines[i]
            if line.strip() == "":
                body.append("")
                i += 1
                continue
            cur = self.indent(line)
            if cur <= ind:
                break
            if block_ind is None:
                block_ind = cur
            body.append(line[block_ind:])
            i += 1
        while body and body[-1] == "" and chomp != "+":
            body.pop()
        if folded:
            text, prev_blank = "", True
            for ln in body:
                if ln == "":
                    text += "\n"
                    prev_blank = True
                elif ln.startswith(" "):
                    text += ("" if prev_blank else "\n") + ln + "\n"
                    prev_blank = True
                else:
                    text += ("" if prev_blank else " ") + ln
                    prev_blank = False
            text = text.rstrip("\n") if not text.endswith("\n\n") else text
        else:
            text = "\n".join(body)
        if chomp != "-":
            text += "\n"
        return text, i

    def seq(self, i: int, ind: int):
        out = []
        while True:
            i = self.significant(i)
            if i >= len(self.lines):
                break
            line = self.lines[i]
            st = line.strip()
            if self.indent(line) != ind or not (st.startswith("- ") or st == "-"):
                break
            content = st[2:] if st.startswith("- ") else ""
            content_c = strip_comment(content)
            if content_c == "":
                j = self.significant(i + 1)
                if j < len(self.lines) and self.indent(self.lines[j]) > ind:
                    v, i = self.block(j, self.indent(self.lines[j]))
                else:
                    v, i = None, i + 1
                out.append(v)
                continue
            if content_c[0] not in "[{\"'" and split_key(content_c) is not None:
                # словарь внутри элемента списка: превращаем "- k: v" в "  k: v"
                sub_ind = ind + 2 + (len(content) - len(content.lstrip(" ")))
                self.lines[i] = " " * sub_ind + content.lstrip(" ")
                v, i = self.mapping(i, sub_ind)
                out.append(v)
                continue
            v, i = self.value(content_c, i + 1, ind)
            out.append(v)
        return out, i


def _balanced(s: str) -> bool:
    depth, q = 0, None
    for c in s:
        if q:
            if c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
    return depth <= 0
