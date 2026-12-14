#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Twelve template-inheritance, typography, consistency and negative tests."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def run(script, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)


class TemplateTests(unittest.TestCase):
    render = True

    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix="ppt_template_selftest_"))
        cls.assets = cls.temp / "work"
        proc = subprocess.run([sys.executable, str(ROOT / "examples" / "make_example_assets.py"), "--outdir", str(cls.assets)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert proc.returncode == 0, proc.stderr
        cls.plan_path = cls.temp / "plan.json"
        shutil.copy2(ROOT / "examples" / "example_plan.json", cls.plan_path)
        cls.profile = cls.temp / "template_profile.json"
        proc = run("profile_template.py", "--template", cls.assets / "template.pptx", "--out", cls.profile)
        assert proc.returncode == 0, proc.stderr
        cls.v1 = cls.temp / "v1"
        proc = run("create_deck.py", "--plan", cls.plan_path, "--outdir", cls.v1)
        assert proc.returncode == 0, proc.stderr
        proc = run("verify_template.py", "--plan", cls.v1 / "deck_plan.json", "--outdir", cls.v1)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        edit = json.loads((ROOT / "examples" / "example_edit_plan.json").read_text(encoding="utf-8"))
        edit["base_plan"] = str(cls.v1 / "deck_plan.json"); edit["starting_deck"] = str(cls.v1 / "presentation.pptx")
        cls.edit_path = cls.temp / "edit.json"; cls.edit_path.write_text(json.dumps(edit), encoding="utf-8")
        cls.v2 = cls.temp / "v2"
        proc = run("edit_deck.py", "--plan", cls.edit_path, "--outdir", cls.v2, "--workdir", cls.temp / "history")
        assert proc.returncode == 0, proc.stderr
        proc = run("verify_edit.py", "--receipt", cls.v2 / "edit_receipt.json", "--outdir", cls.v2)
        assert proc.returncode == 0, proc.stderr
        proc = run("version_deck.py", "diff", "--before", cls.v1 / "presentation.pptx", "--after", cls.v2 / "presentation.pptx",
                   "--out", cls.v2 / "version_diff.json")
        assert proc.returncode == 0, proc.stderr
        if cls.render:
            proc = run("render_deck.py", "--outdir", cls.v2)
            assert proc.returncode == 0, proc.stderr
        for verifier in ("verify_deck.py", "verify_template.py"):
            args = ["--plan", cls.v2 / "deck_plan.json", "--outdir", cls.v2]
            if verifier == "verify_deck.py" and not cls.render:
                args.append("--skip-render")
            proc = run(verifier, *args)
            assert proc.returncode == 0, proc.stdout + proc.stderr

    @classmethod
    def tearDownClass(cls):
        if cls.temp and os.environ.get("DECK_KEEP_TEST") != "1":
            shutil.rmtree(cls.temp, ignore_errors=True)

    def clone(self, name):
        dst = self.temp / name
        shutil.copytree(self.v2, dst, dirs_exist_ok=True)
        return dst

    def test_01_custom_template_profile(self):
        profile = json.loads(self.profile.read_text(encoding="utf-8"))
        self.assertEqual(profile["master_count"], 1)
        self.assertEqual(profile["layouts"][0]["name"], "Academic Title")
        self.assertEqual(profile["layouts"][3]["name"], "Academic Two Content")
        theme = profile["themes"]["ppt/theme/theme1.xml"]
        self.assertEqual(theme["colors"]["accent1"], "1F6F78")
        self.assertEqual(theme["fonts"]["majorFont"]["latin"], "Arial")

    def test_02_layout_roles_placeholder_inheritance_and_chart(self):
        report = json.loads((self.v2 / "template_check.json").read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "pass")
        self.assertEqual(len(report["layout_bindings"]), 6)
        self.assertEqual(len(report["placeholder_bindings"]), 2)
        prs = Presentation(str(self.v2 / "presentation.pptx"))
        chart = prs.slides[3].placeholders[2]
        self.assertTrue(chart.is_placeholder); self.assertTrue(chart.has_chart)
        self.assertEqual(chart.name, "EvidenceChart")
        with zipfile.ZipFile(self.v2 / "presentation.pptx") as package:
            self.assertTrue(any(n.startswith("ppt/embeddings/") and n.endswith(".xlsx") for n in package.namelist()))

    def test_03_real_font_fit_contrast_and_batch_consistency(self):
        report = json.loads((self.v2 / "template_check.json").read_text(encoding="utf-8"))
        self.assertTrue(report["text_measurements"])
        self.assertTrue(all(x["fits"] for x in report["text_measurements"]))
        self.assertGreaterEqual(report["contrast"]["body_color"]["ratio"], 4.5)
        self.assertEqual(len(report["batch_consistency"]["source_note_geometries"]), 1)
        for boxes in report["batch_consistency"]["title_geometries_by_layout"].values():
            self.assertEqual(len(boxes), 1)

    def test_04_evidence_notes_and_real_render(self):
        report = json.loads((self.v2 / "verification.json").read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "pass")
        self.assertTrue(all(e["verified"] for s in report["slides"] for e in s["evidence"]))
        if self.render:
            self.assertEqual(report["checks"]["render"]["png_count"], 6)
            self.assertTrue((self.v2 / "slides.pdf").is_file())

    def test_05_local_edit_preserves_template_and_untouched_slides(self):
        edit = json.loads((self.v2 / "edit_verification.json").read_text(encoding="utf-8"))
        self.assertEqual(edit["status"], "pass"); self.assertEqual(edit["untouched_slides_checked"], 5)
        diff = json.loads((self.v2 / "version_diff.json").read_text(encoding="utf-8"))
        self.assertEqual([x["before_page"] for x in diff["changed_slides"]], [2])
        self.assertFalse(diff["summary"]["template_changed"])

    def test_06_wrong_expected_text_rejected(self):
        plan = {"base_plan": str(self.v2 / "deck_plan.json"), "starting_deck": str(self.v2 / "presentation.pptx"),
                "operations": [{"type": "replace_runs", "slide": 2, "target": {"placeholder_idx": 1, "expected_text": "wrong"},
                                "replacements": [{"expected": "focuses", "new": "targets"}]}]}
        path = self.temp / "bad_guard.json"; path.write_text(json.dumps(plan), encoding="utf-8")
        proc = run("edit_deck.py", "--plan", path, "--outdir", self.temp / "bad_guard_out", "--workdir", self.temp / "bad_guard_history")
        self.assertNotEqual(proc.returncode, 0); self.assertIn("expected_text mismatch", proc.stderr)

    def test_07_unknown_layout_role_rejected(self):
        plan = json.loads(self.plan_path.read_text(encoding="utf-8")); plan["layout_map"]["content"] = "Missing Layout"
        path = self.temp / "bad_layout.json"; path.write_text(json.dumps(plan), encoding="utf-8")
        proc = run("create_deck.py", "--plan", path, "--outdir", self.temp / "bad_layout_out")
        self.assertNotEqual(proc.returncode, 0); self.assertIn("template layout not found", proc.stderr)

    def test_08_unreadable_text_shrink_rejected(self):
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        plan["slides"][0]["title"] = "A very long synthetic presentation title that cannot fit " * 8
        path = self.temp / "overflow.json"; path.write_text(json.dumps(plan), encoding="utf-8")
        proc = run("create_deck.py", "--plan", path, "--outdir", self.temp / "overflow_out")
        self.assertNotEqual(proc.returncode, 0); self.assertIn("minimum font size", proc.stderr)

    def test_09_low_contrast_rejected(self):
        out = self.clone("low_contrast")
        path = out / "deck_plan.json"; plan = json.loads(path.read_text(encoding="utf-8"))
        plan["style"]["body_color"] = "FFFFFF"; path.write_text(json.dumps(plan), encoding="utf-8")
        proc = run("verify_template.py", "--plan", path, "--outdir", out)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("CONTRAST_TOO_LOW", (out / "template_check.json").read_text(encoding="utf-8"))

    def test_10_batch_source_note_inconsistency_rejected(self):
        out = self.clone("inconsistent_notes")
        pptx = out / "presentation.pptx"; prs = Presentation(str(pptx))
        shape = next(s for s in prs.slides[2].shapes if s.name == "SourceNote")
        shape.left += Inches(0.2); prs.save(str(pptx))
        proc = run("verify_template.py", "--plan", out / "deck_plan.json", "--outdir", out)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("SOURCE_NOTE_INCONSISTENT", (out / "template_check.json").read_text(encoding="utf-8"))

    def test_11_image_aspect_distortion_rejected(self):
        out = self.clone("distorted_image")
        pptx = out / "presentation.pptx"; prs = Presentation(str(pptx))
        pic = prs.slides[2].shapes.add_picture(str(self.assets / "figure1.png"), Inches(1), Inches(2), Inches(2), Inches(2))
        pic.name = "Distorted"; prs.save(str(pptx))
        proc = run("verify_template.py", "--plan", out / "deck_plan.json", "--outdir", out)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("IMAGE_ASPECT_DISTORTION", (out / "template_check.json").read_text(encoding="utf-8"))

    def test_12_picture_and_table_placeholder_binding(self):
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        plan["slides"][2].pop("body", None)
        plan["slides"][2]["elements"] = [{"type": "image", "name": "SlotPicture", "placeholder_idx": 1,
                                           "path": "work/figure1.png", "fit": "crop", "alt_text": "synthetic crop test"}]
        plan["slides"][4].pop("body", None)
        plan["slides"][4]["elements"] = [{"type": "table", "name": "SlotTable", "placeholder_idx": 1,
                                           "rows": [["Method", "Scope"], ["Synthetic", "Test"]]}]
        path = self.temp / "slots.json"; path.write_text(json.dumps(plan), encoding="utf-8")
        out = self.temp / "slot_output"
        proc = run("create_deck.py", "--plan", path, "--outdir", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = run("verify_template.py", "--plan", out / "deck_plan.json", "--outdir", out)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        prs = Presentation(str(out / "presentation.pptx"))
        self.assertTrue(prs.slides[2].placeholders[1].is_placeholder)
        self.assertTrue(prs.slides[4].placeholders[1].has_table)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("--skip-render", action="store_true")
    args = parser.parse_args(); TemplateTests.render = not args.skip_render
    unittest.main(argv=[sys.argv[0]], verbosity=2)
