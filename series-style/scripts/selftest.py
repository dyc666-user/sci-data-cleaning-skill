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

    def test_07_no_third_party_imports(self):
        """核心脚本不得有第三方库的顶层 import（惰性/探测导入允许）。"""
        import ast
        for script in ("inspect_series.py", "compile_series.py", "render_preview.py",
                       "audit_series.py", "build_result.py", "make_plan.py",
                       "selftest.py", "svg_raster.py", "imgmeta.py", "font_data.py"):
            tree = ast.parse((HERE / script).read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    continue
                for name in names:
                    root_mod = name.split(".")[0].lower()
                    self.assertNotIn(root_mod, {"pil", "cairosvg", "numpy", "matplotlib"},
                                     f"{script}: top-level import {name}")

    def test_08_builtin_fallback_preview(self):
        """无外部渲染器时，内置回退也必须产出尺寸正确的真实 PNG。"""
        import imgmeta
        import svg_raster
        with tempfile.TemporaryDirectory() as td:
            png = Path(td) / "fallback.png"
            info = svg_raster.render_file(ROOT / "examples" / "input" / "fig_a.svg", png, 2.0)
            self.assertEqual(info["renderer"], "builtin-fallback")
            self.assertEqual(imgmeta.image_size(png), (1280, 720))
            head = png.read_bytes()
            self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")

    def test_09_make_plan_draft(self):
        """make_plan 从 case+盘点生成可编译的草稿计划。"""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            inventory_path = td / "inventory.json"
            subprocess.run([sys.executable, str(HERE / "inspect_series.py"), "--input-dir",
                            str(ROOT / "examples" / "input"), "--out", str(inventory_path)],
                           cwd=str(ROOT), check=True, text=True, capture_output=True, timeout=60)
            case_path = td / "case.json"
            case_path.write_text(json.dumps({"case_id": "SELFTEST", "figures": ["fig_a.svg", "fig_b.svg"],
                                             "output_contract": {"fields": ["status", "figures"]}}), encoding="utf-8")
            plan_path = td / "plan.json"
            proc = subprocess.run([sys.executable, str(HERE / "make_plan.py"), "--case", str(case_path),
                                   "--inventory", str(inventory_path), "--out", str(plan_path)],
                                  cwd=str(ROOT), text=True, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            self.assertEqual(plan["case_id"], "SELFTEST")
            self.assertEqual(len(plan["figures"]), 2)
            for figure in plan["figures"]:
                self.assertTrue(Path(figure["source"]).is_file(), figure["source"])
            # 草稿 + 修订（补字体与 stage 后可编译渲染）
            plan["style"]["font_family"] = "Arial"
            plan["style"]["strict_palette"] = False
            plan["mappings"] = [{"figure_id": "fig_a", "node_id": "asset_a", "asset_id": "cell", "stage": "A. Isolate"},
                                {"figure_id": "fig_b", "node_id": "asset_a", "asset_id": "cell", "stage": "B. Measure"}]
            plan["assets"] = [{"asset_id": "cell", "path": str(ROOT / "examples" / "input" / "cell.svg"), "role": "cell object"}]
            plan["required_asset_counts"] = {"cell": 2}
            plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            outdir = td / "out"
            proc = subprocess.run([sys.executable, str(HERE / "compile_series.py"), "--plan", str(plan_path),
                                   "--outdir", str(outdir)], cwd=str(ROOT), text=True, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            import imgmeta
            subprocess.run([sys.executable, str(HERE / "render_preview.py"), "--outdir", str(outdir),
                            "--scale", "2"], cwd=str(ROOT), check=True, text=True, capture_output=True, timeout=180)
            audit = subprocess.run([sys.executable, str(HERE / "audit_series.py"), "--plan", str(plan_path),
                                    "--outdir", str(outdir)], cwd=str(ROOT), text=True, capture_output=True, timeout=60)
            self.assertEqual(audit.returncode, 0, audit.stdout + audit.stderr)
            for fid in ("fig_a", "fig_b"):
                self.assertEqual(imgmeta.image_size(outdir / f"{fid}.png"), (1280, 720))

    def test_10_build_result_auto(self):
        """--auto 从交付目录预填契约字段，缺失字段会被明确列出。"""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            case_path = td / "case.json"
            case_path.write_text(json.dumps({"case_id": "AUTO", "output_contract": {"fields": {"status": {}, "figures": {}}}}),
                                 encoding="utf-8")
            outdir = td / "out"
            outdir.mkdir()
            (outdir / "manifest.json").write_text(json.dumps({"case_id": "AUTO", "status": "success",
                "figures": [{"id": "fig_a", "status": "success", "svg": "fig_a.svg",
                             "preview": {"path": "fig_a.png", "width_px": 10, "height_px": 10}}]}), encoding="utf-8")
            (outdir / "style_config.json").write_text("{}", encoding="utf-8")
            result_path = outdir / "result.json"
            proc = subprocess.run([sys.executable, str(HERE / "build_result.py"), "--case", str(case_path),
                                   "--auto", "--outdir", str(outdir), "--out", str(result_path)],
                                  cwd=str(ROOT), text=True, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            result = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(result["case_id"], "AUTO")
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["figures"][0]["png"], "fig_a.png")
            self.assertEqual(result["style_config"], "style_config.json")


if __name__ == "__main__":
    unittest.main(verbosity=2)
