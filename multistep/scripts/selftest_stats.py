#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthetic unit/integration tests for research-stats. No formal case data."""
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import analyze  # noqa: E402
import inspect_inputs  # noqa: E402


class StatsTests(unittest.TestCase):
    def test_welch_anova_matches_scipy(self):
        groups = [np.array(x, dtype=float) for x in ([1, 2, 4, 8], [2, 3, 5], [10, 12, 11, 14, 15])]
        f, df1, df2, p = analyze.welch_anova(groups)
        ref = stats.f_oneway(*groups, equal_var=False)
        self.assertAlmostEqual(f, ref.statistic, places=11)
        self.assertAlmostEqual(p, ref.pvalue, places=12)
        self.assertEqual(df1, 2)
        self.assertTrue(1 < df2 < 15)

    def test_welch_t_matches_scipy(self):
        df = pd.DataFrame({"g": ["a"] * 4 + ["b"] * 5,
                           "y": [1.0, 2, 4, 8, 2, 3, 5, 8, 13]})
        df.insert(0, "_source_row", np.arange(2, len(df) + 2))
        r = analyze.group_compare(df, {"outcome": "y", "group": "g", "method": "welch_t"},
                                  0.05, np.random.default_rng(1))
        ref = stats.ttest_ind([1, 2, 4, 8], [2, 3, 5, 8, 13], equal_var=False)
        self.assertAlmostEqual(r["test"]["statistic"], ref.statistic, places=12)
        self.assertAlmostEqual(r["test"]["p"], ref.pvalue, places=12)
        self.assertEqual(r["group_labels"], ["a", "b"])

    def test_missing_and_exact_dedup(self):
        df = pd.DataFrame({"id": ["A", "A", "B"], "x": ["-999", "-999", "0"]})
        work, log = analyze.clean_data(df, {"missing_values": ["-999"], "dedup": {"action": "exact"}})
        self.assertEqual(len(work), 2)
        self.assertTrue(pd.isna(work.iloc[0]["x"]))
        self.assertEqual(work.iloc[1]["x"], "0")
        self.assertEqual(log["duplicates"]["dropped_source_rows"], [3])

    def test_paired_alignment(self):
        df = pd.DataFrame({"subject": ["s1", "s1", "s2", "s2", "s3"],
                           "time": ["pre", "post", "pre", "post", "pre"],
                           "value": [1, 3, 2, 5, 9]})
        df.insert(0, "_source_row", np.arange(2, len(df) + 2))
        r = analyze.group_compare(df, {"outcome": "value", "group": "time", "subject": "subject",
                                       "design": "paired", "method": "paired_t"},
                                  0.05, np.random.default_rng(1))
        self.assertEqual(r["n_pairs"], 2)
        self.assertEqual(r["group_labels"], ["post", "pre"])
        self.assertAlmostEqual(r["mean_difference"], 2.5)

    def test_regression_coefficients(self):
        x = np.array([0, 1, 2, 3, 4, 5], dtype=float)
        y = 1 + 2 * x + np.array([0.1, -0.2, 0.15, -0.1, 0.05, 0.0])
        df = pd.DataFrame({"x": x, "y": y, "_source_row": np.arange(2, 8)})
        r = analyze.regression(df, {"outcome": "y", "predictors": ["x"]}, 0.05)
        self.assertAlmostEqual(r["coefficients"][0]["estimate"], 1.0, places=8)
        self.assertAlmostEqual(r["coefficients"][1]["estimate"], 2.0, places=8)
        self.assertGreater(r["r_squared"], 0.998)

    def test_posthoc_methods(self):
        df = pd.DataFrame({"g": ["a"] * 4 + ["b"] * 4 + ["c"] * 4,
                           "y": [1, 2, 3, 4, 3, 4, 5, 6, 8, 9, 10, 11]})
        df.insert(0, "_source_row", np.arange(2, len(df) + 2))
        rng = np.random.default_rng(3)
        tukey = analyze.group_compare(df, {"outcome": "y", "group": "g", "method": "one_way_anova",
                                           "posthoc": "tukey"}, 0.05, rng)
        self.assertEqual(tukey["posthoc"]["method"], "Tukey HSD familywise correction")
        self.assertEqual(len(tukey["posthoc"]["pairs"]), 3)
        self.assertIn("ci", tukey["posthoc"]["pairs"][0])
        kruskal = analyze.group_compare(df, {"outcome": "y", "group": "g", "method": "kruskal",
                                             "posthoc": True}, 0.05, rng)
        self.assertIn("Mann-Whitney", kruskal["posthoc"]["method"])
        self.assertIn("p_holm", kruskal["posthoc"]["pairs"][0])

    def test_select_guard(self):
        self.assertEqual(analyze.validate_select(" SELECT * FROM t; "), "SELECT * FROM t")
        with self.assertRaises(ValueError):
            analyze.validate_select("DELETE FROM t")
        with self.assertRaises(ValueError):
            analyze.validate_select("SELECT 1; DROP TABLE t")

    def test_sqlite_readonly_inventory(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "tiny.db"
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE measurements(id TEXT, value REAL)")
            con.executemany("INSERT INTO measurements VALUES(?,?)", [("a", 1.0), ("b", -999.0)])
            con.commit(); con.close()
            info = inspect_inputs.inspect_sqlite(path)
            self.assertEqual(info["tables"]["measurements"]["row_count"], 2)
            self.assertEqual(info["tables"]["measurements"]["profile"]["fields"]["value"]["sentinel_counts"], {"-999.0": 1})
            ro = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                ro.execute("PRAGMA query_only=ON")
                with self.assertRaises(sqlite3.OperationalError):
                    ro.execute("DELETE FROM measurements")
            finally:
                ro.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
