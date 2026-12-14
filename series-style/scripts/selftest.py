#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Six synthetic tests for series SVG style compilation and auditing."""
import base64
import hashlib
import importlib.util
import json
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
import audit_series  # noqa: E402
import render_preview  # noqa: E402


class SeriesStyleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "out"
        cls.plan = ROOT / "examples" / "example_plan.json"
        cls.compiled = subprocess.run([sys.executable, str(HERE / "compile_series.py"), "--plan", str(cls.plan),
                                       "--outdir", str(cls.out)], cwd=str(ROOT), text=True, capture_output=True, timeout=60)
        if cls.compiled.returncode != 0:
            raise RuntimeError(cls.compiled.stdout + cls.compiled.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_01_structure_text_and_geometry_preserved(self):
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "success")
        self.assertEqual(len(manifest["figures"]), 2)
        for figure in manifest["figures"]:
            source = ET.parse(figure["source"]).getroot()
            output = ET.parse(self.out / figure["svg"]).getroot()
            self.assertEqual(audit_series.structure(source), audit_series.structure(output))
            self.assertEqual(audit_series.texts(source), audit_series.texts(output))

    def test_02_asset_bytes_and_series_fonts_unified(self):
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        expected = hashlib.sha256((ROOT / "examples" / "input" / "cell.svg").read_bytes()).hexdigest()
        fonts = set()
        for figure in manifest["figures"]:
            root = ET.parse(self.out / figure["svg"]).getroot()
            image = audit_series.by_id(root)["asset_a"]
            uri = audit_series.asset_uri(image)
            payload = base64.b64decode(uri.split(";base64,", 1)[1])
            self.assertEqual(hashlib.sha256(payload).hexdigest(), expected)
            current, missing = audit_series.font_values(root)
            self.assertFalse(missing)
            fonts.update(current)
        self.assertEqual(fonts, {"Arial"})

    def test_03_audit_detects_scientific_text_tampering(self):
        path = self.out / "fig_a.svg"
        original = path.read_bytes()
        try:
            path.write_text(path.read_text(encoding="utf-8").replace("A. Isolate", "A. Altered"), encoding="utf-8")
            proc = subprocess.run([sys.executable, str(HERE / "audit_series.py"), "--plan", str(self.plan),
                                   "--outdir", str(self.out), "--allow-partial"], cwd=str(ROOT), text=True, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 2)
            report = json.loads((self.out / "series_audit.json").read_text(encoding="utf-8"))
            self.assertTrue(any("scientific text changed" in x for x in report["failures"]))
        finally:
            path.write_bytes(original)

    def test_04_missing_asset_fails_honestly(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            plan = json.loads(self.plan.read_text(encoding="utf-8"))
            plan["assets"][0]["path"] = str(base / "absent.svg")
            for figure in plan["figures"]:
                figure["source"] = str((ROOT / "examples" / figure["source"]).resolve())
            plan_path = base / "missing.json"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            proc = subprocess.run([sys.executable, str(HERE / "compile_series.py"), "--plan", str(plan_path),
                                   "--outdir", str(base / "out")], cwd=str(ROOT), text=True, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 2)
            manifest = json.loads((base / "out" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "failed")
            self.assertTrue(any("asset missing" in x for x in manifest["limitations"]))

    def test_05_real_png_preview_and_full_audit(self):
        if not (importlib.util.find_spec("cairosvg") or shutil.which("rsvg-convert") or render_preview.browser_executable()):
            self.skipTest("no SVG renderer available")
        proc = subprocess.run([sys.executable, str(HERE / "render_preview.py"), "--outdir", str(self.out)],
                              cwd=str(ROOT), text=True, capture_output=True, timeout=180)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        audit = subprocess.run([sys.executable, str(HERE / "audit_series.py"), "--plan", str(self.plan),
                                "--outdir", str(self.out)], cwd=str(ROOT), text=True, capture_output=True, timeout=60)
        self.assertEqual(audit.returncode, 0, audit.stdout + audit.stderr)
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        for figure in manifest["figures"]:
            self.assertEqual((figure["preview"]["width_px"], figure["preview"]["height_px"]), (1280, 720))
            self.assertTrue((self.out / figure["preview"]["path"]).is_file())

    def test_06_read_only_input_inventory(self):
        with tempfile.TemporaryDirectory() as td:
            inventory_path = Path(td) / "inventory.json"
            proc = subprocess.run([sys.executable, str(HERE / "inspect_series.py"),
                                   "--input-dir", str(ROOT / "examples" / "input"), "--out", str(inventory_path)],
                                  cwd=str(ROOT), text=True, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
            self.assertEqual(len(inventory["files"]), 3)
            self.assertFalse(inventory["errors"])
            self.assertEqual(inventory["files"]["fig_a.svg"]["node_count"], 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
