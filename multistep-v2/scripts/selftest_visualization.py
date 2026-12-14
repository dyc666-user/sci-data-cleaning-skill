#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthetic tests for research-visualization; no formal case data or scores."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import visualize  # noqa: E402
import audit_figure  # noqa: E402


class VisualizationTests(unittest.TestCase):
    def test_clean_missing_and_exact_dedup(self):
        df = pd.DataFrame({"id": ["A", "A", "B"], "x": ["-999", "-999", "0"]})
        work, log = visualize.clean_data(df, {"missing_values": ["-999"], "dedup": {"action": "exact"}})
        self.assertEqual(len(work), 2)
        self.assertTrue(pd.isna(work.iloc[0]["x"]))
        self.assertEqual(work.iloc[1]["x"], "0")
        self.assertEqual(log["duplicates"]["dropped_source_rows"], [3])

    def test_aggregation_ci_and_n(self):
        df = pd.DataFrame({"group": ["A"] * 4 + ["B"] * 3,
                           "value": [1, 2, 3, 4, 4, 6, 8], "_source_row": range(2, 9)})
        agg, raw = visualize.aggregate_categories(df, "group", "value", "mean", "ci95")
        self.assertEqual(agg["n"].tolist(), [4, 3])
        self.assertAlmostEqual(agg.iloc[0]["value"], 2.5)
        self.assertAlmostEqual(agg.iloc[0]["error_value"], stats_t_ci([1, 2, 3, 4]))

    def test_log_requires_explicit_exclusion(self):
        df = pd.DataFrame({"x": [-1, 0, 1, 10], "y": [1, 2, 3, 4], "_source_row": range(2, 6)})
        with self.assertRaises(ValueError):
            visualize.apply_log_rules(df, {"x": "x", "x_scale": "log"})
        work, excluded = visualize.apply_log_rules(df, {"x": "x", "x_scale": "log", "nonpositive": "exclude"})
        self.assertEqual(excluded, [2, 3])
        self.assertEqual(len(work), 2)

    def test_bar_baseline_and_error_definition(self):
        df = pd.DataFrame({"group": ["A", "A", "B", "B"], "value": [1, 2, 4, 6], "_source_row": range(2, 6)})
        with tempfile.TemporaryDirectory() as td:
            fig, ax = plt.subplots()
            m = visualize.draw_panel(ax, {"id": "p", "type": "bar", "x": "group", "y": "value",
                                          "aggregation": "mean", "error": "ci95"},
                                     df, {}, "f", Path(td), 1)
            self.assertEqual(m["baseline"], "zero")
            self.assertEqual(m["error_meaning"], "two-sided 95% t CI of mean")
            self.assertEqual(m["n_per_category"], {"A": 2, "B": 2})
            plt.close(fig)

    def test_line_preserves_missing_gap(self):
        df = pd.DataFrame({"time": [1, 2, 3, 4], "value": [1, None, 3, 4], "_source_row": range(2, 6)})
        with tempfile.TemporaryDirectory() as td:
            fig, ax = plt.subplots()
            m = visualize.draw_panel(ax, {"id": "p", "type": "line", "x": "time", "y": "value"},
                                     df, {}, "f", Path(td), 1)
            self.assertEqual(m["missing_y"], 1)
            self.assertIn("NaN gaps", m["missing_policy"])
            plot = pd.read_csv(Path(td) / "f__p.csv")
            self.assertTrue(plot["value"].isna().any())
            plt.close(fig)

    def test_significance_requires_evidence(self):
        df = pd.DataFrame({"group": ["A", "A", "B", "B"], "value": [1, 2, 4, 6], "_source_row": range(2, 6)})
        with tempfile.TemporaryDirectory() as td:
            fig, ax = plt.subplots()
            with self.assertRaises(ValueError):
                visualize.draw_panel(ax, {"id": "p", "type": "bar", "x": "group", "y": "value",
                                          "significance": [{"x1": "A", "x2": "B", "p": 0.04, "label": "*"}]},
                                     df, {}, "f", Path(td), 1)
            plt.close(fig)

    def test_font_and_contrast(self):
        self.assertEqual(visualize.choose_font("auto", needs_cjk=False), "DejaVu Sans")
        self.assertGreater(audit_figure.contrast("#0072B2", "#FFFFFF"), 3)
        self.assertLess(audit_figure.contrast("#F0E442", "#FFFFFF"), 3)

    def test_sqlite_readonly_source(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "tiny.db"
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE t(id TEXT, value REAL)")
            con.execute("INSERT INTO t VALUES('a',1.0)")
            con.commit(); con.close()
            df, provenance = visualize.load_source({"path": str(path), "table": "t"})
            self.assertEqual(len(df), 1)
            self.assertEqual(provenance["table"], "t")
            with self.assertRaises(ValueError):
                visualize.load_source({"path": str(path), "query": "DELETE FROM t"})


def stats_t_ci(values):
    from scipy import stats
    a = np.asarray(values, dtype=float)
    return stats.t.ppf(0.975, len(a) - 1) * np.std(a, ddof=1) / np.sqrt(len(a))


if __name__ == "__main__":
    unittest.main(verbosity=2)
