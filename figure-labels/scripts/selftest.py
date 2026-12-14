#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Eight synthetic tests for exact scientific labels and bilingual SVG layout."""
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import audit_labels  # noqa: E402
import render_preview  # noqa: E402


class LabelLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "out"
        cls.plan_path = ROOT / "examples" / "example_plan.json"
        cls.plan = json.loads(cls.plan_path.read_text(encoding="utf-8"))
        cls.compiled = subprocess.run([sys.executable, str(HERE / "edit_labels.py"), "--plan", str(cls.plan_path),
                                       "--outdir", str(cls.out)], cwd=str(ROOT), text=True, capture_output=True, timeout=60)
        if cls.compiled.returncode != 0:
            raise RuntimeError(cls.compiled.stdout + cls.compiled.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def derived_plan(self, base):
        plan = json.loads(json.dumps(self.plan))
        plan["figures"][0]["source"] = str((ROOT / "examples" / "input" / "figure.svg").resolve())
        return plan

    def run_derived(self, plan, base):
        path = base / "plan.json"
        path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        return subprocess.run([sys.executable, str(HERE / "edit_labels.py"), "--plan", str(path),
                               "--outdir", str(base / "out")], cwd=str(ROOT), text=True, capture_output=True, timeout=60)

    def test_01_non_target_xml_preserved(self):
        source = ET.parse(ROOT / "examples" / "input" / "figure.svg").getroot()
        output = ET.parse(self.out / "figure_bilingual.svg").getroot()
        self.assertEqual(audit_labels.non_target_differences(source, output, {"title", "nucleus_label", "mito_label"}), [])

    def test_02_exact_bilingual_text_and_fitted_sizes(self):
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        figure = manifest["figures"][0]
        self.assertEqual(figure["language"], "bilingual")
        self.assertEqual(len(figure["labels"]), 3)
        for label in figure["labels"]:
            self.assertGreaterEqual(label["fitted_font_size"], 12)
            langs = {x["lang"] for x in label["language_lines"]}
            self.assertEqual(langs, {"zh-CN", "en"})
            self.assertLessEqual(label["text_bbox"]["height"], label["declared_box"]["height"])

    def test_03_english_only_contains_no_chinese(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            plan = self.derived_plan(base)
            figure = plan["figures"][0]
            figure["language"] = "en"
            for edit in figure["edits"]:
                edit["labels"] = [x for x in edit["labels"] if x["lang"].startswith("en")]
            proc = self.run_derived(plan, base)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            root = ET.parse(base / "out" / "figure_bilingual.svg").getroot()
            text = "".join(root.itertext())
            self.assertIsNone(re.search(r"[\u4e00-\u9fff]", text))
            self.assertIn("Protein expression and mitochondrial function", text)

    def test_04_wrong_expected_source_text_fails(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            plan = self.derived_plan(base)
            plan["figures"][0]["edits"][0]["expected_text"] = "Wrong source"
            proc = self.run_derived(plan, base)
            self.assertEqual(proc.returncode, 2)
            manifest = json.loads((base / "out" / "manifest.json").read_text(encoding="utf-8"))
            self.assertIn("source text mismatch", manifest["limitations"][0])

    def test_05_tiny_box_never_deletes_text_to_fit(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            plan = self.derived_plan(base)
            plan["figures"][0]["edits"][2]["box"] = {"x": 550, "y": 165, "width": 10, "height": 10}
            proc = self.run_derived(plan, base)
            self.assertEqual(proc.returncode, 2)
            manifest = json.loads((base / "out" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "failed")
            self.assertTrue(manifest["limitations"])

    def test_06_non_target_tampering_is_detected(self):
        path = self.out / "figure_bilingual.svg"
        original = path.read_bytes()
        try:
            path.write_text(path.read_text(encoding="utf-8").replace('stroke-width="4"', 'stroke-width="9"'), encoding="utf-8")
            proc = subprocess.run([sys.executable, str(HERE / "audit_labels.py"), "--plan", str(self.plan_path),
                                   "--outdir", str(self.out), "--allow-partial"], cwd=str(ROOT), text=True, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 2)
            report = json.loads((self.out / "label_check.json").read_text(encoding="utf-8"))
            self.assertTrue(any("non-target element changed" in x for x in report["failures"]))
        finally:
            path.write_bytes(original)

    def test_07_real_png_and_complete_label_audit(self):
        if not (importlib.util.find_spec("cairosvg") or shutil.which("rsvg-convert") or render_preview.browser_executable()):
            self.skipTest("no SVG renderer available")
        proc = subprocess.run([sys.executable, str(HERE / "render_preview.py"), "--outdir", str(self.out), "--scale", "2"],
                              cwd=str(ROOT), text=True, capture_output=True, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        audit = subprocess.run([sys.executable, str(HERE / "audit_labels.py"), "--plan", str(self.plan_path),
                                "--outdir", str(self.out)], cwd=str(ROOT), text=True, capture_output=True, timeout=60)
        self.assertEqual(audit.returncode, 0, audit.stdout + audit.stderr)
        report = json.loads((self.out / "label_check.json").read_text(encoding="utf-8"))
        self.assertEqual(len(report["labels"]), 3)
        self.assertTrue(all(x["status"] == "pass" for x in report["labels"]))
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["figures"][0]["preview"]["width_px"], manifest["figures"][0]["preview"]["height_px"]), (1600, 1000))

    def test_08_read_only_label_inventory(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "inventory.json"
            proc = subprocess.run([sys.executable, str(HERE / "inspect_labels.py"),
                                   "--input-dir", str(ROOT / "examples" / "input"), "--out", str(out)],
                                  cwd=str(ROOT), text=True, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            inventory = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(len(inventory["files"]["figure.svg"]["labels"]), 6)
            self.assertFalse(inventory["errors"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
