#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Six synthetic integration tests for the checkpointed multi-step pipeline."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import run_pipeline  # noqa: E402
import analyze  # noqa: E402
import visualize  # noqa: E402


class PipelineIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        cls.work = cls.base / "work"
        cls.output = cls.base / "output"
        cls.plan = ROOT / "examples" / "example_plan.json"
        cls.first = subprocess.run([sys.executable, str(HERE / "run_pipeline.py"), "--plan", str(cls.plan),
                                    "--work", str(cls.work), "--output", str(cls.output)],
                                   cwd=str(ROOT), text=True, capture_output=True, timeout=120)
        if cls.first.returncode != 0:
            raise RuntimeError(f"pipeline setup failed: {cls.first.returncode}\n{cls.first.stdout}\n{cls.first.stderr}")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_01_complete_outputs_and_report(self):
        audit = json.loads((self.output / "pipeline_audit.json").read_text(encoding="utf-8"))
        report = (self.output / "report.md").read_text(encoding="utf-8")
        self.assertEqual(audit["status"], "pass")
        self.assertIn("three_group_comparison", report)
        self.assertIn("0.00113636", report)
        self.assertIn("analysis/three_group_comparison.png", report)
        self.assertNotIn(str(self.work / "analysis"), report)
        self.assertTrue((self.output / "figures" / "figure1_comparison.svg").is_file())
        self.assertTrue((self.output / "figures" / "figure1_comparison.png").is_file())
        self.assertTrue((self.output / "analysis" / "analysis_results.json").is_file())

    def test_02_resume_skips_validated_steps(self):
        proc = subprocess.run([sys.executable, str(HERE / "run_pipeline.py"), "--plan", str(self.plan),
                               "--work", str(self.work), "--output", str(self.output), "--resume"],
                              cwd=str(ROOT), text=True, capture_output=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        state = json.loads((self.output / "pipeline_state.json").read_text(encoding="utf-8"))
        self.assertEqual(set(state["last_run"]["skipped"]),
                         {"inspect", "analyze", "analyze_check", "figures", "figure_audit"})

    def test_03_manifest_hashes_match_actual_files(self):
        manifest = json.loads((self.output / "pipeline_manifest.json").read_text(encoding="utf-8"))
        self.assertGreater(len(manifest["files"]), 15)
        for item in manifest["files"]:
            path = self.output / item["path"]
            self.assertTrue(path.is_file(), item["path"])
            self.assertEqual(run_pipeline.sha256(path), item["sha256"], item["path"])

    def test_04_cross_audit_detects_source_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            clone = Path(td) / "work"
            shutil.copytree(self.work, clone)
            result_path = clone / "analysis" / "analysis_results.json"
            result = json.loads(result_path.read_text(encoding="utf-8"))
            result["source"]["sha256"] = "0" * 64
            result_path.write_text(json.dumps(result), encoding="utf-8")
            state = json.loads((clone / "pipeline_state.json").read_text(encoding="utf-8"))
            audit = run_pipeline.cross_audit(clone, state)
            self.assertEqual(audit["status"], "fail")
            self.assertTrue(any("source SHA256" in x for x in audit["failures"]))

    def test_05_missing_source_fails_without_secondary_exception(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            plan = json.loads(self.plan.read_text(encoding="utf-8"))
            plan["source"]["path"] = str(base / "absent.csv")
            plan["input_dir"] = str(ROOT / "examples" / "input")
            plan_path = base / "missing_plan.json"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            proc = subprocess.run([sys.executable, str(HERE / "run_pipeline.py"), "--plan", str(plan_path),
                                   "--work", str(base / "work"), "--output", str(base / "output")],
                                  cwd=str(ROOT), text=True, capture_output=True, timeout=60)
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("source file not found", proc.stderr)
            self.assertNotIn("TypeError", proc.stderr)
            state = json.loads((base / "output" / "pipeline_state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["status"], "failed")

    def test_06_jsonl_source_matches_statistics_and_visualization(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "rows.jsonl"
            path.write_text('{"group":"A","value":1}\n{"group":"B","value":2}\n', encoding="utf-8")
            a, ap = analyze.load_source({"path": str(path)})
            v, vp = visualize.load_source({"path": str(path)})
            self.assertEqual(len(a), 2)
            self.assertEqual(a.to_dict("records"), v.to_dict("records"))
            self.assertEqual(ap["sha256"], vp["sha256"])
            self.assertEqual(ap["encoding"], "utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
