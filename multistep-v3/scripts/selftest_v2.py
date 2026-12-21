#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Twelve v2 tests for scope, observation accounting and recovery safety."""
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import analyze  # noqa: E402
import visualize  # noqa: E402
import run_pipeline  # noqa: E402

RNG = np.random.default_rng(42)


def balanced(result):
    a = result["observation_accounting"]
    return a["input_rows"] == a.get("analyzed_rows", 0) + sum(v for k, v in a.items() if k.startswith("excluded_"))


class MultistepV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_01_requested_groups_filter_order_and_balance(self):
        df = pd.DataFrame({"group": ["A", "A", "B", "B", "C", "C", None, "B", "B"],
                           "y": [1, 2, 2, 3, 100, 200, 5, None, "bad"]})
        result = analyze.group_compare(df, {"id": "subset", "outcome": "y", "group": "group",
                                            "groups": ["B", "A"], "method": "welch_t"}, 0.05, RNG)
        self.assertEqual(result["group_labels"], ["B", "A"])
        self.assertEqual(result["groups"]["C"] if "C" in result["groups"] else None, None)
        self.assertEqual(result["mean_difference"], 1.0)
        self.assertTrue(balanced(result))
        self.assertEqual(result["observation_accounting"]["excluded_unrequested_group"], 2)
        self.assertEqual(result["observation_accounting"]["excluded_invalid_outcome"], 1)

    def test_02_paired_requested_groups_and_incomplete_subjects(self):
        rows = [("s1", "pre", 1), ("s1", "post", 2), ("s2", "pre", 2), ("s2", "post", 4),
                ("s3", "pre", 3), ("s4", "other", 99), ("s5", "pre", None), ("s5", "post", 8),
                ("s6", "pre", "bad"), ("s6", "post", 9), (None, "pre", 1), (None, "post", 2)]
        df = pd.DataFrame(rows, columns=["subject", "time", "value"])
        result = analyze.group_compare(df, {"design": "paired", "outcome": "value", "group": "time",
            "subject": "subject", "groups": ["pre", "post"], "method": "paired_t"}, 0.05, RNG)
        self.assertEqual(result["n_pairs"], 2); self.assertEqual(result["group_labels"], ["pre", "post"])
        self.assertEqual(result["observation_accounting"]["incomplete_subjects"], 3)
        self.assertTrue(balanced(result))

    def test_03_correlation_separates_missing_and_invalid(self):
        df = pd.DataFrame({"x": [1, 2, None, 3, "bad", 4], "y": [2, 4, 3, None, 5, 8]})
        result = analyze.correlation(df, {"x": "x", "y": "y", "method": "pearson"}, 0.05)
        self.assertEqual(result["n"], 3); self.assertEqual(result["missing_pairwise_excluded"], 2)
        self.assertEqual(result["invalid_pairwise_excluded"], 1); self.assertTrue(balanced(result))

    def test_04_regression_complete_case_balance(self):
        df = pd.DataFrame({"x": [1, 2, 3, 4, None, "bad"], "y": [2, 4, 6, 8, 10, 12]})
        result = analyze.regression(df, {"outcome": "y", "predictors": ["x"]}, 0.05)
        self.assertEqual(result["n"], 4); self.assertEqual(result["complete_cases_excluded"], 2)
        self.assertTrue(balanced(result))

    def test_05_contingency_and_descriptive_exclusions(self):
        df = pd.DataFrame({"g": ["A", "A", "B", "B", None], "outcome": ["x", "y", "x", "y", "x"],
                           "value": [1, None, 3, "bad", 5]})
        table = analyze.contingency(df, {"row": "g", "column": "outcome"})
        self.assertEqual(table["n"], 4); self.assertTrue(balanced(table))
        cleaned, _ = analyze.clean_data(df, {})
        desc = analyze.descriptive(cleaned, {"columns": ["value"], "by": "g"}, 0.05)
        self.assertEqual(desc["groups"]["B"]["value"]["invalid_numeric"], 1)
        self.assertEqual(desc["groups"]["A"]["value"]["missing"], 1)
        self.assertEqual(desc["observation_accounting"]["excluded_missing_by_group"], 1)

    def test_06_absent_requested_group_fails_clearly(self):
        df = pd.DataFrame({"g": ["A", "A", "B", "B"], "y": [1, 2, 3, 4]})
        with self.assertRaisesRegex(ValueError, "requested groups"):
            analyze.group_compare(df, {"outcome": "y", "group": "g", "groups": ["A", "Z"]}, 0.05, RNG)

    def test_07_analysis_check_rejects_tampered_accounting(self):
        source = self.base / "data.csv"
        pd.DataFrame({"g": ["A", "A", "B", "B"], "y": [1, 2, 3, 4]}).to_csv(source, index=False)
        plan = self.base / "plan.json"
        plan.write_text(json.dumps({"case_id": "T", "source": {"path": str(source)},
            "analyses": [{"id": "cmp", "type": "group_compare", "outcome": "y", "group": "g", "method": "welch_t"}]}), encoding="utf-8")
        out = self.base / "analysis"
        proc = subprocess.run([sys.executable, str(HERE / "analyze.py"), "--plan", str(plan), "--outdir", str(out)], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        path = out / "analysis_results.json"; result = json.loads(path.read_text(encoding="utf-8"))
        result["analyses"][0]["observation_accounting"]["input_rows"] += 1
        path.write_text(json.dumps(result), encoding="utf-8")
        proc = subprocess.run([sys.executable, str(HERE / "check_analysis.py"), "--results", str(path),
                               "--cleaned", str(out / "cleaned.csv"), "--report", str(out / "report.md")], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 2); self.assertIn("does not balance", proc.stdout)

    def test_08_changed_fingerprint_resume_rejected_even_empty_output(self):
        work = self.base / "work"; output = self.base / "output"; work.mkdir(); output.mkdir()
        plan = json.loads((ROOT / "examples" / "example_plan.json").read_text(encoding="utf-8"))
        plan_path = self.base / "plan.json"; plan_path.write_text(json.dumps(plan), encoding="utf-8")
        (work / "pipeline_state.json").write_text(json.dumps({"plan_sha256": "0" * 64, "source_sha256": "0" * 64, "steps": {}}), encoding="utf-8")
        proc = subprocess.run([sys.executable, str(HERE / "run_pipeline.py"), "--plan", str(plan_path),
                               "--work", str(work), "--output", str(output), "--resume"], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1); self.assertIn("plan/source hash changed", proc.stderr)

    def test_09_resume_without_state_cannot_reuse_nonempty_output(self):
        work = self.base / "work"; output = self.base / "output"; output.mkdir()
        (output / "stale.txt").write_text("stale", encoding="utf-8")
        proc = subprocess.run([sys.executable, str(HERE / "run_pipeline.py"), "--plan", str(ROOT / "examples" / "example_plan.json"),
                               "--work", str(work), "--output", str(output), "--resume"], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1); self.assertIn("requires an existing pipeline_state", proc.stderr)

    def test_10_sqlite_query_is_readonly_and_in_provenance(self):
        db = self.base / "data.sqlite"
        con = sqlite3.connect(db); con.execute("CREATE TABLE measurements (id INTEGER, value REAL)")
        con.executemany("INSERT INTO measurements VALUES (?,?)", [(1, 1.5), (2, 2.5)]); con.commit(); con.close()
        query = "SELECT id, value FROM measurements WHERE id >= 1"
        frame, provenance = analyze.load_source({"path": str(db), "query": query})
        self.assertEqual(len(frame), 2); self.assertIn(query, provenance["label"])
        self.assertEqual(provenance["sha256"], hashlib.sha256(db.read_bytes()).hexdigest())
        with self.assertRaisesRegex(ValueError, "read-only"):
            analyze.load_source({"path": str(db), "query": "DELETE FROM measurements"})
    def test_11_panel_where_filters_marks_and_preserves_excluded_rows(self):
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        df = pd.DataFrame({"g": ["A", "A", "B", "B", "C", "C"], "y": [1, 2, 2, 3, 100, 200]})
        cleaned, _ = analyze.clean_data(df, {})
        fig, ax = plt.subplots()
        try:
            mapping = visualize.draw_panel(ax, {"id": "subset", "type": "box", "x": "g", "y": "y",
                                                "where": {"g": ["A", "B"]}}, cleaned, {}, "f", self.base / "plot", 1)
        finally:
            plt.close(fig)
        self.assertEqual(mapping["n_before_filter"], 6); self.assertEqual(mapping["n_after_filter"], 4)
        self.assertEqual(mapping["filter_excluded_source_rows"], [6, 7])
        self.assertEqual(set(mapping["n_per_category"]), {"A", "B"})

    def test_12_pipeline_audit_rejects_statistical_figure_group_mismatch(self):
        plan = json.loads((ROOT / "examples" / "example_plan.json").read_text(encoding="utf-8"))
        plan["source"]["path"] = str(ROOT / "examples" / "input" / "example_data.csv")
        plan["input_dir"] = str(ROOT / "examples" / "input")
        plan["figures"][0]["panels"][0].pop("where")
        path = self.base / "mismatch.json"; path.write_text(json.dumps(plan), encoding="utf-8")
        proc = subprocess.run([sys.executable, str(HERE / "run_pipeline.py"), "--plan", str(path),
                               "--work", str(self.base / "work"), "--output", str(self.base / "output")],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        audit = json.loads((self.base / "output" / "pipeline_audit.json").read_text(encoding="utf-8"))
        self.assertTrue(any("different group scopes" in x for x in audit["failures"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
