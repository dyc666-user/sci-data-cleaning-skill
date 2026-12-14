#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Structural and numerical consistency checks for analyze.py outputs.

This does not certify scientific design. It verifies sample accounting, probability/
CI domains, required effect estimates, post-hoc correction, figure existence and
report provenance. Exit 0 pass; 1 unreadable inputs; 2 inconsistency; 3 partial
when --allow-partial is set and only declared failed analyses are present.
"""
import argparse
import json
import sys
from pathlib import Path

import pandas as pd


def valid_ci(ci):
    return (isinstance(ci, list) and len(ci) == 2 and
            all(isinstance(v, (int, float)) for v in ci) and ci[0] <= ci[1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True)
    ap.add_argument("--cleaned", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--allow-partial", action="store_true")
    args = ap.parse_args()
    try:
        results = json.loads(Path(args.results).read_text(encoding="utf-8"))
        cleaned = pd.read_csv(args.cleaned)
        report = Path(args.report).read_text(encoding="utf-8")
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    problems = []
    if results.get("cleaning", {}).get("row_count_analyzable") != len(cleaned):
        problems.append("cleaned row count differs from analysis_results.cleaning")
    if results.get("source", {}).get("sha256", "") not in report:
        problems.append("report lacks source SHA256")
    if results.get("status") == "partial" and not results.get("limitations"):
        problems.append("partial status lacks limitations")
    if not results.get("analyses"):
        problems.append("no analyses present")
    for a in results.get("analyses", []):
        aid = a.get("id", "<unnamed>")
        if a.get("status") == "failed":
            if not a.get("error"):
                problems.append(f"{aid}: failed analysis lacks error")
            continue
        if a.get("status") != "success":
            problems.append(f"{aid}: invalid status")
        accounting = a.get("observation_accounting")
        if a.get("type") in {"group_compare", "correlation", "regression", "contingency"}:
            if not accounting:
                problems.append(f"{aid}: observation accounting missing")
            else:
                accounted = accounting.get("analyzed_rows", 0) + sum(v for k, v in accounting.items() if k.startswith("excluded_"))
                if accounted != accounting.get("input_rows"):
                    problems.append(f"{aid}: observation accounting does not balance ({accounted} != {accounting.get('input_rows')})")
                if json.dumps(accounting, ensure_ascii=False) not in report:
                    problems.append(f"{aid}: report lacks exact observation accounting")
        test = a.get("test")
        if test:
            p = test.get("p")
            if not isinstance(p, (int, float)) or not 0 <= p <= 1:
                problems.append(f"{aid}: invalid p-value")
        if a.get("type") == "group_compare":
            if not a.get("effect", {}).get("name") or "estimate" not in a.get("effect", {}):
                problems.append(f"{aid}: effect estimate missing")
            if a.get("method") in {"welch_t", "student_t", "paired_t"} and not valid_ci(a.get("mean_difference_ci")):
                problems.append(f"{aid}: valid mean-difference CI missing")
            if a.get("posthoc"):
                for pair in a["posthoc"].get("pairs", []):
                    if pair.get("p_holm") is not None and pair["p_holm"] + 1e-15 < pair["p_raw"]:
                        problems.append(f"{aid}: invalid Holm adjusted p")
                    if pair.get("p_adjusted") is not None and not 0 <= pair["p_adjusted"] <= 1:
                        problems.append(f"{aid}: invalid adjusted p")
                    if pair.get("ci") is not None and not valid_ci(pair["ci"]):
                        problems.append(f"{aid}: invalid post-hoc CI")
        if a.get("type") == "correlation":
            if not isinstance(a.get("n"), int) or a["n"] < 3:
                problems.append(f"{aid}: invalid correlation n")
            if a.get("ci") is not None and not valid_ci(a["ci"]):
                problems.append(f"{aid}: invalid correlation CI")
        if a.get("type") == "regression":
            if len(a.get("coefficients", [])) != len(a.get("predictors", [])) + 1:
                problems.append(f"{aid}: coefficient count mismatch")
            for c in a.get("coefficients", []):
                if not valid_ci(c.get("ci")):
                    problems.append(f"{aid}: invalid coefficient CI")
        if a.get("figure") and not Path(a["figure"]).is_file():
            problems.append(f"{aid}: declared figure missing")
    if problems:
        print("INCONSISTENT:")
        for p in problems:
            print(" -", p)
        return 2
    if results.get("status") == "partial":
        print("PARTIAL with explicit limits; checks passed for completed analyses")
        return 3 if args.allow_partial else 2
    print(f"OK checks passed: rows={len(cleaned)} analyses={len(results['analyses'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
