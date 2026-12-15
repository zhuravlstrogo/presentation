"""Тесты deckforge. Только стандартная библиотека:  python -m unittest discover -s tests"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "presentation" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from deckforge import store, yamlmini  # noqa: E402
from deckforge.design import contrast, load_design, parse_design_md  # noqa: E402
from deckforge.extract import extract  # noqa: E402
from deckforge.html import render_html  # noqa: E402
from deckforge.layouts import LAYOUTS, validate_deck, validate_slide  # noqa: E402
from deckforge.lint import lint_deck  # noqa: E402
from deckforge.pptx import build_pptx  # noqa: E402

ALL_LAYOUTS = ROOT / "examples" / "all-layouts" / "deck.json"


def load_example():
    return json.loads(ALL_LAYOUTS.read_text(encoding="utf-8"))


class TestYaml(unittest.TestCase):
    SAMPLE = """
name: Test   # comment
colors:
  primary: "#1f4fff"
  text: '#2b3440'
list: [a, "b, c", 3]
flow: {x: 1, y: two}
items:
  - name: one
    size: 12px
  - plain
block: |
  line 1
  line 2
folded: >
  a
  b
multi: first
  second
"""

    def test_mini_parser(self):
        d = yamlmini._Parser(self.SAMPLE).parse()
        self.assertEqual(d["name"], "Test")
        self.assertEqual(d["colors"]["primary"], "#1f4fff")
        self.assertEqual(d["colors"]["text"], "#2b3440")
        self.assertEqual(d["list"], ["a", "b, c", 3])
        self.assertEqual(d["flow"], {"x": 1, "y": "two"})
        self.assertEqual(d["items"][0], {"name": "one", "size": "12px"})
        self.assertEqual(d["items"][1], "plain")
        self.assertEqual(d["block"], "line 1\nline 2\n")
        self.assertEqual(d["folded"], "a b\n")
        self.assertEqual(d["multi"], "first second")

    def test_matches_pyyaml_if_available(self):
        try:
            import yaml  # type: ignore
        except ImportError:
            self.skipTest("PyYAML не установлен")
        self.assertEqual(yamlmini._Parser(self.SAMPLE).parse(), yaml.safe_load(self.SAMPLE))


class TestDesign(unittest.TestCase):
    def test_shipped_designs(self):
        for name in ("corporate", "corporate-dark"):
            d = load_design(name)
            c = d["theme"]["colors"]
            self.assertGreaterEqual(contrast(c["text"], c["bg"]), 4.5, name)
            self.assertGreaterEqual(contrast(c["onInverse"], c["inverse"]), 4.5, name)
            self.assertTrue(d["theme"]["fonts"]["heading"])
            self.assertTrue(Path(d["theme"]["logo"]).exists(), name)

    def test_refs_and_slides_section(self):
        text = """---
name: Acme
colors:
  brand: "#ff0000"
  ink: "#111111"
  paper: "#fafafa"
slides:
  company: ACME
  colors:
    primary: "{colors.brand}"
    text: "{colors.ink}"
    background: "{colors.paper}"
---
# Acme
"""
        d = parse_design_md(text)
        t = d["theme"]
        self.assertEqual(t["company"], "ACME")
        self.assertEqual(t["colors"]["text"], "#111111")
        self.assertEqual(t["colors"]["bg"], "#fafafa")

    def test_no_frontmatter_prose_colors(self):
        text = "# Brand\n\n- **Primary Blue** (`#0055ff`): main action color\n- **Background** (`#ffffff`): page\n- **Text** (`#222222`): body\n"
        t = parse_design_md(text)["theme"]
        self.assertGreaterEqual(contrast(t["colors"]["text"], t["colors"]["bg"]), 4.5)

    def test_bad_contrast_is_fixed(self):
        text = '---\nname: Bad\nslides:\n  colors:\n    background: "#ffffff"\n    text: "#eeeeee"\n---\n'
        t = parse_design_md(text)["theme"]
        self.assertGreaterEqual(contrast(t["colors"]["text"], t["colors"]["bg"]), 4.5)


class TestValidation(unittest.TestCase):
    def test_examples_valid(self):
        for p in (ROOT / "examples").glob("*/deck.json"):
            self.assertEqual(validate_deck(json.loads(p.read_text(encoding="utf-8"))), [], p)

    def test_every_layout_example_is_valid(self):
        for name, spec in LAYOUTS.items():
            self.assertEqual(validate_slide(spec["example"]), [], name)

    def test_errors(self):
        self.assertTrue(validate_slide({"layout": "nope"}))
        self.assertTrue(validate_slide({"layout": "bullets", "title": "x"}))  # нет bullets
        self.assertTrue(validate_slide({"layout": "chart", "title": "x", "chart": {
            "type": "bar", "categories": ["a", "b"], "series": [{"name": "s", "values": [1]}]}}))
        self.assertTrue(validate_slide({"layout": "chart", "title": "x", "chart": {
            "type": "bar", "categories": ["a"], "series": [{"name": "s", "values": ["много"]}]}}))
        self.assertTrue(validate_slide({"layout": "title", "title": "x", "colour": "red"}))  # неизвестное поле


class TestLint(unittest.TestCase):
    def setUp(self):
        self.design = load_design("corporate")

    def test_example_clean(self):
        res = lint_deck(load_example(), self.design)
        self.assertFalse([i for i in res["issues"] if i["level"] == "error"], res["issues"])

    def test_catches_problems(self):
        deck = {"meta": {"title": "t"}, "slides": [
            {"layout": "bullets", "title": "Список", "bullets": [f"пункт {i}" for i in range(9)]},
            {"layout": "chart", "title": "TODO", "chart": {"type": "bar", "categories": ["a"],
                                                           "series": [{"name": "s", "values": [1]}]}},
        ]}
        msgs = " ".join(i["msg"] for i in lint_deck(deck, self.design)["issues"]).lower()
        self.assertIn("титул", msgs)
        self.assertIn("источник", msgs)
        self.assertRegex(msgs, "заглушк|todo")


    def test_clarify_placeholders_anywhere(self):
        deck = {"meta": {"title": "t"}, "slides": [
            {"layout": "title", "title": "Итоги"},
            {"layout": "closing", "title": "Шаги", "contacts": ["[уточнить: контакт ответственного]"]},
            {"layout": "bullets", "title": "Вывод", "bullets": ["a", "b", "c"], "notes": "TODO дописать"},
        ]}
        issues = lint_deck(deck, self.design)["issues"]
        self.assertTrue(any(i["slide"] == 2 and i["level"] == "warn" and "уточнить" in i["msg"] for i in issues))
        self.assertTrue(any(i["slide"] == 3 and i["level"] == "error" for i in issues))


class TestStore(unittest.TestCase):
    def test_init_snapshot_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "deck"
            p = store.init_deck(d, "Тест")
            self.assertTrue(store.snapshot(d))
            self.assertFalse(store.snapshot(d))  # без изменений — без копии
            deck = store.load_deck(d)
            deck["slides"].append({"layout": "title", "title": "Новый"})
            time.sleep(0.01)
            p.write_text(json.dumps(deck, ensure_ascii=False), encoding="utf-8")
            self.assertTrue(store.snapshot(d))
            store.undo(d)
            self.assertEqual(store.load_deck(d)["slides"], [])

    def test_json_error_has_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "deck.json").write_text('{"meta": {},\n "slides": [,]}', encoding="utf-8")
            with self.assertRaises(ValueError) as cm:
                store.load_deck(tmp)
            self.assertRegex(str(cm.exception), r"строк|line")


class TestRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.deck = load_example()
        cls.base = ALL_LAYOUTS.parent

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_html(self):
        for name in ("corporate", "corporate-dark"):
            html = render_html(self.deck, load_design(name), self.base)
            self.assertEqual(html.count('class="slide'), len(self.deck["slides"]), name)
            self.assertIn("<svg", html)
            self.assertNotIn("**", re.sub(r"<script.*?</script>", "", html, flags=re.S))

    def test_pptx_structure(self):
        for name in ("corporate", "corporate-dark"):
            design = load_design(name)
            logo = design["theme"].get("logo_png")
            out = build_pptx(self.deck, design, self.tmp / f"{name}.pptx", self.base, Path(logo) if logo else None)
            with zipfile.ZipFile(out) as z:
                self.assertIsNone(z.testzip())
                names = z.namelist()
                for n in names:  # каждая XML-часть корректна
                    if n.endswith(".xml") or n.endswith(".rels"):
                        ET.fromstring(z.read(n))
                    if n.endswith(".xlsx"):
                        import io
                        with zipfile.ZipFile(io.BytesIO(z.read(n))) as x:
                            for m in x.namelist():
                                if m.endswith(".xml") or m.endswith(".rels"):
                                    ET.fromstring(x.read(m))
                slides = [n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)]
                self.assertEqual(len(slides), len(self.deck["slides"]))
                self.assertTrue(any(n.startswith("ppt/charts/chart") for n in names))
                self.assertTrue(any(n.startswith("ppt/notesSlides/") for n in names))
                ct = z.read("[Content_Types].xml").decode()
                for s in slides:  # каждый слайд объявлен в Content_Types и связан с презентацией
                    self.assertIn("/" + s, ct)
                rels = z.read("ppt/_rels/presentation.xml.rels").decode()
                for s in slides:
                    self.assertIn(s.replace("ppt/", ""), rels)
                text = z.read("ppt/slides/slide1.xml").decode()
                self.assertIn(self.deck["slides"][0]["title"].split()[0], text)

    def test_extract_roundtrip(self):
        design = load_design("corporate")
        out = build_pptx(self.deck, design, self.tmp / "rt.pptx", self.base)
        text = extract(out)
        for s in self.deck["slides"]:
            if s.get("title"):
                self.assertIn(s["title"].replace("**", "")[:20], text)


class TestCli(unittest.TestCase):
    def run_cli(self, *args, cwd=None):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, str(SCRIPTS / "deck.py"), *args], capture_output=True,
                              text=True, encoding="utf-8", cwd=cwd, env=env)

    def test_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "my deck"
            r = self.run_cli("init", str(d), "--title", "Проверка", "--design", "corporate")
            self.assertEqual(r.returncode, 0, r.stderr)
            deck = json.loads((d / "deck.json").read_text(encoding="utf-8"))
            deck["slides"] = [LAYOUTS["title"]["example"], LAYOUTS["chart"]["example"], LAYOUTS["closing"]["example"]]
            (d / "deck.json").write_text(json.dumps(deck, ensure_ascii=False), encoding="utf-8")
            r = self.run_cli("check", str(d))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = self.run_cli("build", str(d), "--formats", "pptx,html")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((d / "deck.pptx").exists())
            self.assertTrue((d / "deck.html").exists())
            r = self.run_cli("outline", str(d))
            self.assertIn("Проверка", r.stdout)

    def test_check_fails_on_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_cli("init", tmp, "--title", "x")
            p = Path(tmp) / "deck.json"
            deck = json.loads(p.read_text(encoding="utf-8"))
            deck["slides"] = [{"layout": "bulets", "title": "x"}]
            p.write_text(json.dumps(deck), encoding="utf-8")
            r = self.run_cli("check", tmp)
            self.assertEqual(r.returncode, 1)
            self.assertIn("ОШИБКА", r.stdout)

    def test_info_commands(self):
        for args in (["doctor"], ["designs"], ["design", "corporate"], ["layouts"]):
            r = self.run_cli(*args)
            self.assertEqual(r.returncode, 0, (args, r.stderr))
            self.assertTrue(r.stdout.strip())


if __name__ == "__main__":
    unittest.main()
