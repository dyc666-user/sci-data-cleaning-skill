#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Eight integration/negative tests using generated synthetic assets only."""
import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def run(script, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)


class DeckTests(unittest.TestCase):
    temp = None
    render = True

    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix="academic_ppt_selftest_"))
        cls.assets = cls.temp / "work"
        proc = subprocess.run([sys.executable, str(ROOT / "examples" / "make_example_assets.py"), "--outdir", str(cls.assets)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert proc.returncode == 0, proc.stderr
        cls.plan_path = cls.temp / "plan.json"
        shutil.copy2(ROOT / "examples" / "example_plan.json", cls.plan_path)
        cls.out = cls.temp / "deck"
        proc = run("create_deck.py", "--plan", cls.plan_path, "--outdir", cls.out)
        assert proc.returncode == 0, proc.stderr
        if cls.render:
            proc = run("render_deck.py", "--outdir", cls.out)
            assert proc.returncode == 0, proc.stderr
        proc = run("verify_deck.py", "--plan", cls.out / "deck_plan.json", "--outdir", cls.out,
                   *(["--skip-render"] if not cls.render else []))
        assert proc.returncode == 0, proc.stderr + proc.stdout

    @classmethod
    def tearDownClass(cls):
        if cls.temp and os.environ.get("DECK_KEEP_TEST") != "1":
            shutil.rmtree(cls.temp, ignore_errors=True)

    def clone(self, name):
        dst = self.temp / name
        shutil.copytree(self.out, dst, dirs_exist_ok=True)
        return dst

    def test_01_synthetic_pdf_and_real_template(self):
        from pypdf import PdfReader
        self.assertEqual(len(PdfReader(str(self.assets / "synthetic_paper.pdf")).pages), 3)
        prs = Presentation(str(self.assets / "template.pptx"))
        self.assertGreaterEqual(len(prs.slide_layouts), 3)

    def test_02_editable_six_slide_deck_and_native_notes(self):
        prs = Presentation(str(self.out / "presentation.pptx"))
        self.assertEqual(len(prs.slides), 6)
        for slide in prs.slides:
            self.assertTrue(any(hasattr(s, "text") and s.text.strip() for s in slide.shapes))
            self.assertIn("Speaker:", slide.notes_slide.notes_text_frame.text)
            self.assertIn("Transition:", slide.notes_slide.notes_text_frame.text)

    def test_03_real_render_and_all_evidence_verified(self):
        report = json.loads((self.out / "verification.json").read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "pass")
        self.assertTrue(report["checks"]["all_quotes_verified"])
        self.assertTrue(all(e["verified"] for s in report["slides"] for e in s["evidence"]))
        if self.render:
            self.assertEqual(report["checks"]["render"]["png_count"], 6)
            self.assertTrue((self.out / "slides.pdf").is_file())

    def test_04_wrong_verbatim_quote_rejected(self):
        out = self.clone("bad_quote")
        plan_path = out / "deck_plan.json"; plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["slides"][1]["evidence"][0]["quote"] = "This sentence is not in the paper."
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        proc = run("verify_deck.py", "--plan", plan_path, "--outdir", out, "--skip-render")
        self.assertNotEqual(proc.returncode, 0)
        report = json.loads((out / "verification.json").read_text(encoding="utf-8"))
        self.assertIn("QUOTE_MISMATCH", [f["code"] for f in report["failures"]])

    def test_05_missing_notes_rejected(self):
        out = self.clone("missing_notes")
        pptx = out / "presentation.pptx"; prs = Presentation(str(pptx))
        prs.slides[1].notes_slide.notes_text_frame.text = ""
        prs.save(str(pptx))
        proc = run("verify_deck.py", "--plan", out / "deck_plan.json", "--outdir", out, "--skip-render")
        self.assertNotEqual(proc.returncode, 0)
        report = json.loads((out / "verification.json").read_text(encoding="utf-8"))
        self.assertIn("NOTES_MISSING", [f["code"] for f in report["failures"]])

    def test_06_slide_count_constraint_enforced(self):
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        plan["slide_count"]["exact"] = 5
        path = self.temp / "wrong_count.json"; path.write_text(json.dumps(plan), encoding="utf-8")
        proc = run("create_deck.py", "--plan", path, "--outdir", self.temp / "wrong_count_output")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("exact requirement", proc.stderr)

    def test_07_adapt_preserves_existing_deck_and_template(self):
        source_plan = json.loads((self.out / "deck_plan.json").read_text(encoding="utf-8"))
        source_plan["mode"] = "adapt"; source_plan["starting_deck"] = str(self.out / "presentation.pptx")
        source_plan.pop("template", None)
        for spec in source_plan["slides"]:
            spec.pop("body", None); spec["elements"] = []
        path = self.temp / "adapt_plan.json"; path.write_text(json.dumps(source_plan), encoding="utf-8")
        out = self.temp / "adapted"
        proc = run("create_deck.py", "--plan", path, "--outdir", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = run("verify_deck.py", "--plan", out / "deck_plan.json", "--outdir", out, "--skip-render")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        prs = Presentation(str(out / "presentation.pptx"))
        self.assertEqual(len(prs.slides), 6)
        self.assertTrue(any(s.name == "Figure1" for s in prs.slides[3].shapes))

    def test_08_full_slide_raster_rejected(self):
        out = self.clone("rasterized")
        pptx = out / "presentation.pptx"; prs = Presentation(str(pptx))
        prs.slides[1].shapes.add_picture(str(self.assets / "figure1.png"), 0, 0, prs.slide_width, prs.slide_height)
        prs.save(str(pptx))
        proc = run("verify_deck.py", "--plan", out / "deck_plan.json", "--outdir", out, "--skip-render")
        self.assertNotEqual(proc.returncode, 0)
        report = json.loads((out / "verification.json").read_text(encoding="utf-8"))
        self.assertIn("RASTERIZED_SLIDE", [f["code"] for f in report["failures"]])

    def test_09_dump_deck_readback_stdlib(self):
        """dump_deck 不依赖 python-pptx，回读文本/备注/图片描述。"""
        proc = run("dump_deck.py", self.out / "presentation.pptx")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("## Slide 1", proc.stdout)
        self.assertIn("[notes]", proc.stdout)
        self.assertIn("Speaker:", proc.stdout)

    def test_10_make_deck_plan_scaffold(self):
        case = {"case_id": "SCAFFOLD", "task": "Create exactly 5 slides from the paper.",
                "output_contract": {"fields": ["status"]}}
        case_path = self.temp / "scaffold_case.json"
        case_path.write_text(json.dumps(case), encoding="utf-8")
        proc = run("make_deck_plan.py", "--case", case_path,
                   "--inventory", self.assets / "input_inventory.json" if (self.assets / "input_inventory.json").is_file() else self.temp / "inv_missing.json",
                   "--out", self.temp / "scaffold_plan.json")
        if not (self.assets / "input_inventory.json").is_file():
            proc = run("inspect_inputs.py", "--input-dir", self.assets, "--out", self.temp / "inv.json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            proc = run("make_deck_plan.py", "--case", case_path,
                       "--inventory", self.temp / "inv.json", "--out", self.temp / "scaffold_plan.json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        plan = json.loads((self.temp / "scaffold_plan.json").read_text(encoding="utf-8"))
        self.assertEqual(plan["case_id"], "SCAFFOLD")
        self.assertEqual(plan["mode"], "create")
        self.assertEqual(plan["slide_count"].get("exact"), 5)
        self.assertEqual(len(plan["slides"]), 5)
        self.assertTrue(plan["style"]["font_family"], "theme font expected from template")

    def test_11_placeholder_residue_rejected(self):
        out = self.clone("residue")
        pptx = out / "presentation.pptx"; prs = Presentation(str(pptx))
        prs.slides[2].shapes.title.text = "Click to add title"
        prs.save(str(pptx))
        proc = run("verify_deck.py", "--plan", out / "deck_plan.json", "--outdir", out, "--skip-render")
        self.assertNotEqual(proc.returncode, 0)
        report = json.loads((out / "verification.json").read_text(encoding="utf-8"))
        self.assertIn("PLACEHOLDER_RESIDUE", [f["code"] for f in report["failures"]])

    def test_12_stretched_image_rejected(self):
        out = self.clone("stretched")
        pptx = out / "presentation.pptx"; prs = Presentation(str(pptx))
        prs.slides[1].shapes.add_picture(str(self.assets / "figure1.png"), Inches(1), Inches(1), Inches(6), Inches(1.2))
        prs.save(str(pptx))
        proc = run("verify_deck.py", "--plan", out / "deck_plan.json", "--outdir", out, "--skip-render")
        self.assertNotEqual(proc.returncode, 0)
        report = json.loads((out / "verification.json").read_text(encoding="utf-8"))
        self.assertIn("IMAGE_STRETCHED", [f["code"] for f in report["failures"]])

    def test_13_text_overflow_detected_and_shrunk(self):
        """超长正文：create 阶段自动缩字号；verify 的溢出估算兜底。"""
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        plan["slides"][1]["body"] = [{"text": "Long detailed evidence sentence. " * 40, "font_size": 22}]
        path = self.temp / "overflow_plan.json"; path.write_text(json.dumps(plan), encoding="utf-8")
        out = self.temp / "overflow_out"
        proc = run("create_deck.py", "--plan", path, "--outdir", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        changes = json.loads((out / "change_log.json").read_text(encoding="utf-8"))
        body_fit = next((r for r in changes[1]["fit"] if r["element"] == "body"), None)
        self.assertIsNotNone(body_fit)
        self.assertIn("fit_adjusted", body_fit, "overflow body should be auto-shrunk")
        prs = Presentation(str(out / "presentation.pptx"))
        sizes = [r.font.size.pt for s in prs.slides[1].shapes if s.has_text_frame
                 for p in s.text_frame.paragraphs for r in p.runs if r.font.size]
        self.assertLess(min(sizes), 22)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-render", action="store_true")
    args = parser.parse_args()
    DeckTests.render = not args.skip_render
    unittest.main(argv=[sys.argv[0]], verbosity=2)
