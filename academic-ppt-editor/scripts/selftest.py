#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Eleven generation, local-edit, chart, version and negative integration tests."""
import argparse
import copy
import hashlib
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

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def run(script, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class DeckEditorTests(unittest.TestCase):
    render = True

    @classmethod
    def setUpClass(cls):
        cls.temp = Path(tempfile.mkdtemp(prefix="ppt_editor_selftest_"))
        cls.assets = cls.temp / "work"
        proc = subprocess.run([sys.executable, str(ROOT / "examples" / "make_example_assets.py"), "--outdir", str(cls.assets)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        assert proc.returncode == 0, proc.stderr
        cls.plan_path = cls.temp / "plan.json"
        plan = json.loads((ROOT / "examples" / "example_plan.json").read_text(encoding="utf-8"))
        cls.plan_path.write_text(json.dumps(plan), encoding="utf-8")
        cls.v1 = cls.temp / "v1"
        proc = run("create_deck.py", "--plan", cls.plan_path, "--outdir", cls.v1)
        assert proc.returncode == 0, proc.stderr
        edit = json.loads((ROOT / "examples" / "example_edit_plan.json").read_text(encoding="utf-8"))
        edit["base_plan"] = str(cls.v1 / "deck_plan.json")
        edit["starting_deck"] = str(cls.v1 / "presentation.pptx")
        cls.edit_path = cls.temp / "edit.json"; cls.edit_path.write_text(json.dumps(edit), encoding="utf-8")
        cls.v2 = cls.temp / "v2"
        proc = run("edit_deck.py", "--plan", cls.edit_path, "--outdir", cls.v2, "--workdir", cls.temp / "history")
        assert proc.returncode == 0, proc.stderr
        for out in (cls.v1, cls.v2):
            proc = run("verify_edit.py", "--receipt", cls.v2 / "edit_receipt.json", "--outdir", cls.v2) if out == cls.v2 else None
            if proc is not None:
                assert proc.returncode == 0, proc.stderr
            if cls.render:
                proc = run("render_deck.py", "--outdir", out)
                assert proc.returncode == 0, proc.stderr
            proc = run("verify_deck.py", "--plan", out / "deck_plan.json", "--outdir", out,
                       *(["--skip-render"] if not cls.render else []))
            assert proc.returncode == 0, proc.stdout + proc.stderr
        proc = run("version_deck.py", "diff", "--before", cls.v1 / "presentation.pptx", "--after", cls.v2 / "presentation.pptx",
                   "--out", cls.v2 / "version_diff.json")
        assert proc.returncode == 0, proc.stderr

    @classmethod
    def tearDownClass(cls):
        if cls.temp and os.environ.get("DECK_KEEP_TEST") != "1":
            shutil.rmtree(cls.temp, ignore_errors=True)

    def clone(self, name):
        dst = self.temp / name
        shutil.copytree(self.v2, dst, dirs_exist_ok=True)
        return dst

    def edit_plan(self, operations, name):
        plan = {"base_plan": str(self.v2 / "deck_plan.json"), "starting_deck": str(self.v2 / "presentation.pptx"),
                "operations": operations}
        path = self.temp / f"{name}.json"; path.write_text(json.dumps(plan), encoding="utf-8")
        return path

    def test_01_synthetic_pdf_and_real_template(self):
        from pypdf import PdfReader
        self.assertEqual(len(PdfReader(str(self.assets / "synthetic_paper.pdf")).pages), 3)
        self.assertGreaterEqual(len(Presentation(str(self.assets / "template.pptx")).slide_layouts), 3)

    def test_02_native_chart_workbook_axis_and_notes(self):
        prs = Presentation(str(self.v1 / "presentation.pptx"))
        self.assertEqual(len(prs.slides), 6)
        chart_shape = next(s for s in prs.slides[3].shapes if s.name == "EvidenceChart")
        self.assertTrue(chart_shape.has_chart)
        self.assertEqual(list(chart_shape.chart.series[0].values), [80.0, 92.0])
        self.assertEqual(chart_shape.chart.value_axis.minimum_scale, 0.0)
        self.assertEqual(chart_shape.chart.value_axis.maximum_scale, 100.0)
        with zipfile.ZipFile(self.v1 / "presentation.pptx") as package:
            self.assertTrue(any(n.startswith("ppt/embeddings/") and n.endswith(".xlsx") for n in package.namelist()))
        for slide in prs.slides:
            self.assertIn("Speaker:", slide.notes_slide.notes_text_frame.text)

    def test_03_real_render_and_all_evidence_verified(self):
        report = json.loads((self.v2 / "verification.json").read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "pass")
        self.assertTrue(all(e["verified"] for s in report["slides"] for e in s["evidence"]))
        self.assertEqual(report["checks"]["native_charts"]["count"], 1)
        if self.render:
            self.assertEqual(report["checks"]["render"]["png_count"], 6)
            self.assertTrue((self.v2 / "slides.pdf").is_file())

    def test_04_wrong_verbatim_quote_rejected(self):
        out = self.clone("bad_quote")
        path = out / "deck_plan.json"; plan = json.loads(path.read_text(encoding="utf-8"))
        plan["slides"][1]["evidence"][0]["quote"] = "This sentence is not in the paper."
        path.write_text(json.dumps(plan), encoding="utf-8")
        proc = run("verify_deck.py", "--plan", path, "--outdir", out, "--skip-render")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("QUOTE_MISMATCH", (out / "verification.json").read_text(encoding="utf-8"))

    def test_05_guarded_local_edit_and_non_target_preservation(self):
        receipt = json.loads((self.v2 / "edit_receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["operation_count"], 3)
        report = json.loads((self.v2 / "edit_verification.json").read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "pass")
        self.assertGreaterEqual(report["non_target_shapes_checked"], 18)
        self.assertEqual(report["untouched_slides_checked"], 4)
        diff = json.loads((self.v2 / "version_diff.json").read_text(encoding="utf-8"))
        self.assertEqual([x["before_page"] for x in diff["changed_slides"]], [2, 4])
        self.assertFalse(diff["summary"]["template_changed"])
        text = Presentation(str(self.v2 / "presentation.pptx")).slides[1].shapes[1].text
        self.assertIn("focuses on evidence coverage", text)

    def test_06_wrong_expected_text_and_box_rejected(self):
        bad_text = self.edit_plan([{"type": "replace_runs", "slide": 2,
            "target": {"placeholder_idx": 1, "expected_text": "wrong source text"},
            "replacements": [{"expected": "focuses", "new": "targets"}]}], "bad_text_guard")
        proc = run("edit_deck.py", "--plan", bad_text, "--outdir", self.temp / "bad_text_out", "--workdir", self.temp / "bad_text_history")
        self.assertNotEqual(proc.returncode, 0); self.assertIn("expected_text mismatch", proc.stderr)
        bad_box = self.edit_plan([{"type": "move_resize", "slide": 4, "target": {"shape_name": "EvidenceChart"},
            "expected_box": {"x": 0, "y": 0, "w": 1, "h": 1}, "x": 6}], "bad_box_guard")
        proc = run("edit_deck.py", "--plan", bad_box, "--outdir", self.temp / "bad_box_out", "--workdir", self.temp / "bad_box_history")
        self.assertNotEqual(proc.returncode, 0); self.assertIn("expected_box mismatch", proc.stderr)

    def test_07_chart_data_update_and_guard(self):
        expected = {"categories": ["Baseline", "Structured"], "series": [{"name": "Evidence coverage", "values": [80, 92]}]}
        updated = {"categories": ["Baseline", "Structured"], "series": [{"name": "Evidence coverage", "values": [80, 91]}]}
        path = self.edit_plan([{"type": "update_chart", "slide": 4, "target": {"shape_name": "EvidenceChart"},
                                "expected_data": expected, "data": updated}], "chart_update")
        out = self.temp / "chart_updated"
        proc = run("edit_deck.py", "--plan", path, "--outdir", out, "--workdir", self.temp / "chart_history")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        prs = Presentation(str(out / "presentation.pptx"))
        chart = next(s for s in prs.slides[3].shapes if s.name == "EvidenceChart").chart
        self.assertEqual(list(chart.series[0].values), [80.0, 91.0])
        bad = self.edit_plan([{"type": "update_chart", "slide": 4, "target": {"shape_name": "EvidenceChart"},
                               "expected_data": updated, "data": updated}], "bad_chart_guard")
        proc = run("edit_deck.py", "--plan", bad, "--outdir", self.temp / "bad_chart_out", "--workdir", self.temp / "bad_chart_history")
        self.assertNotEqual(proc.returncode, 0); self.assertIn("expected chart data mismatch", proc.stderr)

    def test_08_named_versions_and_rollback(self):
        versions = self.temp / "named_versions"
        for source, label in ((self.v1, "initial"), (self.v2, "revised")):
            proc = run("version_deck.py", "snapshot", "--pptx", source / "presentation.pptx", "--workdir", versions, "--label", label)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        out = self.temp / "rolled_back" / "presentation.pptx"
        proc = run("version_deck.py", "rollback", "--workdir", versions, "--version", "v001", "--out", out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(sha256(out), sha256(self.v1 / "presentation.pptx"))
        self.assertTrue((out.parent / "rollback_log.json").is_file())
        self.assertEqual(len(json.loads((versions / "version_index.json").read_text(encoding="utf-8"))), 2)

    def test_09_slide_count_constraint_enforced(self):
        plan = json.loads(self.plan_path.read_text(encoding="utf-8")); plan["slide_count"]["exact"] = 5
        path = self.temp / "wrong_count.json"; path.write_text(json.dumps(plan), encoding="utf-8")
        proc = run("create_deck.py", "--plan", path, "--outdir", self.temp / "wrong_count_output")
        self.assertNotEqual(proc.returncode, 0); self.assertIn("exact requirement", proc.stderr)

    def test_10_missing_notes_rejected(self):
        out = self.clone("missing_notes")
        pptx = out / "presentation.pptx"; prs = Presentation(str(pptx))
        prs.slides[1].notes_slide.notes_text_frame.text = ""; prs.save(str(pptx))
        proc = run("verify_deck.py", "--plan", out / "deck_plan.json", "--outdir", out, "--skip-render")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("NOTES_MISSING", (out / "verification.json").read_text(encoding="utf-8"))

    def test_11_full_slide_raster_rejected(self):
        out = self.clone("rasterized")
        pptx = out / "presentation.pptx"; prs = Presentation(str(pptx))
        prs.slides[1].shapes.add_picture(str(self.assets / "figure1.png"), 0, 0, prs.slide_width, prs.slide_height)
        prs.save(str(pptx))
        proc = run("verify_deck.py", "--plan", out / "deck_plan.json", "--outdir", out, "--skip-render")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("RASTERIZED_SLIDE", (out / "verification.json").read_text(encoding="utf-8"))

    def test_12_dump_deck_readback_stdlib(self):
        """dump_deck 不依赖 python-pptx，回读文本/备注/图片描述。"""
        proc = run("dump_deck.py", self.v2 / "presentation.pptx")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("## Slide 1", proc.stdout)
        self.assertIn("[notes]", proc.stdout)
        self.assertIn("Speaker:", proc.stdout)

    def test_13_make_deck_plan_scaffold(self):
        case = {"case_id": "SCAFFOLD", "task": "Create exactly 5 slides from the paper.",
                "output_contract": {"fields": ["status"]}}
        case_path = self.temp / "scaffold_case.json"
        case_path.write_text(json.dumps(case), encoding="utf-8")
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

    def test_14_placeholder_residue_warned_not_blocked(self):
        """残留检测是建议性警告，不得阻断验证通过。"""
        out = self.clone("residue")
        pptx = out / "presentation.pptx"; prs = Presentation(str(pptx))
        prs.slides[2].shapes.title.text = "Click to add title"
        prs.save(str(pptx))
        proc = run("verify_deck.py", "--plan", out / "deck_plan.json", "--outdir", out, "--skip-render")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads((out / "verification.json").read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "pass")
        self.assertTrue(any("leftover template prompt" in w for w in report["warnings"]))

    def test_15_stretched_image_warned_not_blocked(self):
        from pptx.util import Inches
        out = self.clone("stretched")
        pptx = out / "presentation.pptx"; prs = Presentation(str(pptx))
        prs.slides[1].shapes.add_picture(str(self.assets / "figure1.png"), Inches(9.2), Inches(6.6), Inches(3.6), Inches(0.6))
        prs.save(str(pptx))
        proc = run("verify_deck.py", "--plan", out / "deck_plan.json", "--outdir", out, "--skip-render")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads((out / "verification.json").read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "pass")
        self.assertTrue(any("placed ratio" in w for w in report["warnings"]))

    def test_16_text_overflow_auto_fit_opt_in(self):
        """auto_fit 默认关闭：超长正文只记录 overflow_risk；显式开启后在下限内缩字号。"""
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        plan["slides"][1]["body"] = [{"text": "Long detailed evidence sentence. " * 40, "font_size": 22}]
        path = self.temp / "overflow_plan.json"; path.write_text(json.dumps(plan), encoding="utf-8")
        out_off = self.temp / "overflow_off"
        proc = run("create_deck.py", "--plan", path, "--outdir", out_off)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        changes = json.loads((out_off / "change_log.json").read_text(encoding="utf-8"))
        body_fit = next((r for r in changes[1]["fit"] if r["element"] == "body"), None)
        self.assertIsNotNone(body_fit)
        self.assertNotIn("fit_adjusted", body_fit, "auto_fit default off must not shrink")
        self.assertIn("overflow_risk", body_fit)
        plan["style"] = dict(plan.get("style", {}), auto_fit=True)
        path.write_text(json.dumps(plan), encoding="utf-8")
        out_on = self.temp / "overflow_on"
        proc = run("create_deck.py", "--plan", path, "--outdir", out_on)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        changes = json.loads((out_on / "change_log.json").read_text(encoding="utf-8"))
        body_fit = next((r for r in changes[1]["fit"] if r["element"] == "body"), None)
        self.assertIn("fit_adjusted", body_fit, "auto_fit=true should shrink")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(); parser.add_argument("--skip-render", action="store_true")
    args = parser.parse_args(); DeckEditorTests.render = not args.skip_render
    unittest.main(argv=[sys.argv[0]], verbosity=2)
