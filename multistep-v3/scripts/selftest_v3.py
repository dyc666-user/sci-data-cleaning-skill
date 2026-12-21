#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""End-to-end self-tests for the v3 auto pipeline.

Runs synthetic cases through the same entry point the runtime Skill uses, then
independently checks contract binding, verification, figures, SQLite, headerless
input, failure honesty, rerun archiving and tamper detection.

Usage: python selftest_v3.py [--only NAME ...]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
from common import load_json, sha256  # noqa: E402

FAILS = []
PASSES = []


def check(cond, msg):
    if cond:
        PASSES.append(msg)
        print(f"  PASS: {msg}")
    else:
        FAILS.append(msg)
        print(f"  FAIL: {msg}")


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def write_csv(path, header, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def run_auto(input_dir, work, output, extra=None, timeout=500):
    cmd = [sys.executable, str(SCRIPTS / "auto_pipeline.py"), "--input", str(input_dir),
           "--work", str(work), "--output", str(output), "--quiet"]
    if extra:
        cmd += extra
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=str(input_dir), text=True, encoding="utf-8", errors="replace",
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return proc, time.time() - t0


def common_asserts(out, result, expected_status="success"):
    check(result.get("case_id") is not None, "result has case_id")
    check(result.get("status") == expected_status, f"status={expected_status} (got {result.get('status')})")
    check(isinstance(result.get("verification"), dict), "verification is present")
    if expected_status == "success":
        check((result.get("verification") or {}).get("status") == "pass",
              f"independent verification pass (got {(result.get('verification') or {}).get('status')})")
        fails = [c for c in (result.get("verification") or {}).get("checks", []) if c.get("status") == "fail"]
        if fails:
            print("    VERIFY FAILS:", [(c["id"], c["message"]) for c in fails[:5]])
    check((out / "result.json").is_file() and (out / "report.md").is_file(), "result.json and report.md exist")
    check((out / "original_manifest.json").is_file(), "original snapshot manifest exists")
    check(not any(isinstance(v, str) and (v.startswith("/") or (len(v) > 2 and v[1:3] == ":\\"))
                  for k, v in result.items() if k in {"report_path", "cleaned_data", "analysis_results_path"}),
          "core artifact paths are output-relative")


def make_group_case(root, schema=True, contract_extra=None, override_values=None):
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    rows = []
    # Deterministic, clearly separated groups plus a few anomalies.
    for i in range(12):
        rows.append([f"c{i:02d}", "Control", round(10 + 0.3 * i + (i % 3) * 0.4, 3), round(50 + 0.5 * i, 2), 20 + i])
        rows.append([f"d{i:02d}", "DrugA", round(13 + 0.25 * i + (i % 4) * 0.3, 3), round(60 + 0.4 * i, 2), 22 + i])
        rows.append([f"e{i:02d}", "DrugB", round(17 + 0.2 * i + (i % 2) * 0.5, 3), round(70 + 0.3 * i, 2), 24 + i])
    # Missing sentinels: one numeric -999, one NA in score.
    rows[2][2] = "-999"
    rows[17][3] = "NA"
    # Exact duplicates of two clean rows.
    rows.append(list(rows[0]))
    rows.append(list(rows[1]))
    # Huge outlier in DrugB value.
    rows[29][2] = 950
    write_csv(inp / "data.csv", ["sample_id", "group", "value", "score", "age"], rows)
    (inp / "task.md").write_text(
        "# 分析任务\n\n请清洗数据，比较 value 在 group 各组间的差异并报告效应量；"
        "分析 score 与 age 的相关性，生成清洗数据和图件，并给出可复算报告。\n", encoding="utf-8")
    props = {
        "duplicate_count": {"type": "integer", "description": "Number of exact duplicate rows removed."},
        "missing_count": {"type": "integer", "description": "Missing cells normalized."},
        "outlier_count": {"type": "integer", "description": "IQR outlier candidates flagged."},
        "input_row_count": {"type": "integer"},
        "clean_row_count": {"type": "integer"},
        "group_test": {"type": "object"},
        "p_value": {"type": "number"},
        "test_statistic": {"type": "number"},
        "test_method": {"type": "string"},
        "significant": {"type": "boolean"},
        "effect_size": {"type": "number"},
        "report_path": {"type": "string"},
        "figures": {"type": "array"},
        "status": {"type": "string", "enum": ["success", "partial", "failed"]},
        "summary": {"type": "string"},
    }
    if contract_extra:
        props.update(contract_extra)
    contract = {"type": "object", "properties": props, "required": list(props)}
    case = {"case_id": "synthetic_group_001", "task": "Clean, compare groups, correlate and report.",
            "data_path": "data.csv", "output_contract": contract}
    write_json(inp / "case.json", case)
    return inp, len(rows)


def test_group(root):
    print("\n[1] synthetic group case / JSON Schema contract")
    inp, nrows = make_group_case(root)
    work, out = root / "work", root / "output"
    proc, secs = run_auto(inp, work, out)
    check(proc.returncode == 0, f"auto_pipeline exit 0 (got {proc.returncode}); stderr={proc.stderr[-300:]}")
    check((out / "result.json").is_file(), "result.json produced")
    if not (out / "result.json").is_file():
        print("    STDERR:", proc.stderr[-2000:])
        print("    auto log:", (work / "auto_pipeline.log").read_text(encoding="utf-8")[-3000:] if (work / "auto_pipeline.log").is_file() else "none")
        return None
    r = load_json(out / "result.json")
    common_asserts(out, r)
    contract = load_json(inp / "case.json")["output_contract"]
    for name in contract["properties"]:
        check(name in r, f"contract field at root: {name}")
        check(name in r.get("output_contract", {}), f"contract field mirrored: {name}")
    check(r.get("duplicate_count") == 2, f"duplicate_count=2 (got {r.get('duplicate_count')})")
    check(r.get("missing_count") == 2, f"missing_count=2 (got {r.get('missing_count')})")
    check(r.get("input_row_count") == nrows, f"input_row_count={nrows} (got {r.get('input_row_count')})")
    check(r.get("clean_row_count") == nrows - 2, f"clean_row_count={nrows - 2} (got {r.get('clean_row_count')})")
    check(isinstance(r.get("outlier_count"), int) and r["outlier_count"] >= 1,
          f"outlier_count>=1 (got {r.get('outlier_count')})")
    check(isinstance(r.get("p_value"), (int, float)) and 0 <= r["p_value"] <= 1, f"p_value valid ({r.get('p_value')})")
    check(isinstance(r.get("significant"), bool), f"significant is bool ({r.get('significant')})")
    check(isinstance(r.get("group_test"), dict) and r["group_test"].get("test"), "group_test object present")
    check(isinstance(r.get("figures"), list) and len(r["figures"]) >= 1, "figures list non-empty")
    for fig in r.get("figures", []):
        check(not str(fig).startswith("/") and (out / fig).is_file(), f"figure relative and exists: {fig}")
    check(r.get("report_path") == "report.md" and (out / "report.md").is_file(), "report_path relative")
    check("$schema" not in r and "properties" not in r and "required" not in r, "no schema meta keys at root")
    check(r.get("contract", {}).get("mode") == "json_schema", f"contract mode json_schema (got {r.get('contract', {}).get('mode')})")
    print(f"  runtime {secs:.1f}s")

    # Tamper detection: modify cleaned.csv -> verification must fail.
    cp = out / "analysis" / "cleaned.csv"
    text = cp.read_text(encoding="utf-8")
    lines = text.splitlines()
    if len(lines) > 2:
        # Change one numeric value in a data row.
        parts = lines[1].split(",")
        for i, v in enumerate(parts):
            try:
                float(v)
                parts[i] = str(float(v) + 1000)
                break
            except ValueError:
                continue
        lines[1] = ",".join(parts)
        cp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        proc2 = subprocess.run([sys.executable, str(SCRIPTS / "verify_outputs.py"), "--output", str(out),
                                "--case", str(inp / "case.json")], text=True, capture_output=True)
        check(proc2.returncode != 0, "tampered cleaned.csv fails verification")
        check("recompute" in proc2.stdout or "hash" in proc2.stdout.lower() or "mismatch" in proc2.stdout.lower()
              or "manifest" in proc2.stdout.lower() or "problem" in proc2.stdout.lower(),
              "tamper diagnostic mentions recompute/hash/manifest")
    return inp, work, out


def test_regression(root):
    print("\n[2] regression + correlation case / field_list contract")
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    rows = []
    for i in range(45):
        x1 = 2 + i * 0.7
        x2 = 10 - i * 0.15 + ((i % 5) - 2) * 0.5
        y = 3 + 1.5 * x1 - 0.8 * x2 + ((i % 7) - 3) * 1.1
        rows.append([i, round(x1, 3), round(x2, 3), round(y, 3)])
    write_csv(inp / "measurements.csv", ["sample_id", "x1", "x2", "target"], rows)
    (inp / "task.md").write_text("Fit a linear regression of target on x1 and x2; report correlations and residuals.", encoding="utf-8")
    case = {"case_id": "synthetic_reg_002", "data_path": "measurements.csv",
            "output_contract": {"fields": ["r_squared", "adjusted_r_squared", "coefficients",
                                            "intercept", "coefficient_x1", "correlation_matrix",
                                            "report_path", "status"]}}
    write_json(inp / "case.json", case)
    proc, secs = run_auto(inp, root / "work", root / "output")
    check(proc.returncode == 0, f"auto_pipeline exit 0 (got {proc.returncode})")
    if not (root / "output" / "result.json").is_file():
        print("    STDERR:", proc.stderr[-1500:])
        return
    r = load_json(root / "output" / "result.json")
    common_asserts(root / "output", r)
    check(r.get("contract", {}).get("mode") == "field_list", f"field_list mode (got {r.get('contract', {}).get('mode')})")
    check(isinstance(r.get("r_squared"), (int, float)) and 0.5 < r["r_squared"] < 1.0, f"r_squared plausible ({r.get('r_squared')})")
    check(isinstance(r.get("intercept"), (int, float)), "intercept bound")
    check(isinstance(r.get("coefficient_x1"), (int, float)), "coefficient_x1 bound")
    check(isinstance(r.get("correlation_matrix"), dict), "correlation_matrix bound")
    check(isinstance(r.get("coefficients"), list) and len(r["coefficients"]) == 3, "coefficients bound")
    # Independent expected OLS recomputation from raw data.
    import numpy as np
    X = np.array([[1.0, row[1], row[2]] for row in rows])
    Y = np.array([row[3] for row in rows])
    beta = np.linalg.lstsq(X, Y, rcond=None)[0]
    check(abs(r["intercept"] - beta[0]) < 1e-6 and abs(r["coefficient_x1"] - beta[1]) < 1e-6,
          "bound intercept/coefficient_x1 match independent numpy OLS")
    check("sample_id" not in (r.get("dataset", {}).get("numeric_columns") or []) and
          "sample_id" not in json.dumps(r.get("correlation_matrix", {})),
          "identifier column sample_id excluded from correlation matrix")
    print(f"  runtime {secs:.1f}s")


def test_sqlite(root):
    print("\n[3] SQLite case / JSON Schema properties")
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    db = inp / "experiment.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE measurements (id INTEGER, arm TEXT, strength REAL, temperature REAL)")
    con.execute("CREATE TABLE notes (k TEXT, v TEXT)")
    con.execute("INSERT INTO notes VALUES ('owner','lab')")
    data = []
    for i in range(10):
        data.append((i, "A", 20 + i * 0.5, 100 + i))
        data.append((i + 100, "B", 24 + i * 0.4, 102 + i))
        data.append((i + 200, "C", 28 + i * 0.3, 104 + i))
    con.executemany("INSERT INTO measurements VALUES (?,?,?,?)", data)
    con.commit(); con.close()
    (inp / "task.md").write_text("Query the measurements table and compare strength across arm; produce cleaned data and a box figure.", encoding="utf-8")
    case = {"case_id": "synthetic_sqlite_003", "database_path": "experiment.sqlite",
            "output_contract": {"type": "object", "properties": {
                "mean_strength": {"type": "number"},
                "p_value": {"type": "number"},
                "test_statistic": {"type": "number"},
                "clean_row_count": {"type": "integer"},
                "figure_path": {"type": "string"},
                "figure_manifest_path": {"type": "string"},
                "status": {"type": "string", "enum": ["success", "partial", "failed"]}
            }}}
    write_json(inp / "case.json", case)
    proc, secs = run_auto(inp, root / "work", root / "output")
    check(proc.returncode == 0, f"auto_pipeline exit 0 (got {proc.returncode})")
    if not (root / "output" / "result.json").is_file():
        print("    STDERR:", proc.stderr[-1500:])
        return
    r = load_json(root / "output" / "result.json")
    common_asserts(root / "output", r)
    check(r.get("clean_row_count") == 30, f"clean_row_count=30 (got {r.get('clean_row_count')})")
    check(isinstance(r.get("mean_strength"), (int, float)), f"mean_strength bound ({r.get('mean_strength')})")
    check(isinstance(r.get("p_value"), (int, float)) and 0 <= r["p_value"] <= 1, "p_value bound")
    check(r.get("figure_path") and (root / "output" / str(r["figure_path"])).is_file(), "figure_path bound and exists")
    check(r.get("figure_manifest_path") == "figures/figure_manifest.json", "figure_manifest_path bound")
    # SQLite original snapshot must be a byte-identical copy.
    snap = root / "output" / "original" / "experiment.sqlite"
    check(snap.is_file() and sha256(snap) == sha256(db), "SQLite snapshot hash matches original")
    print(f"  runtime {secs:.1f}s")


def test_headerless(root):
    print("\n[4] headerless .data case with case dictionary")
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    rows = []
    for i in range(8):
        rows.append([round(5.0 + i * 0.1, 2), round(3.4 + i * 0.05, 2), round(1.4 + i * 0.03, 2), round(0.2 + i * 0.02, 2), "setosa"])
        rows.append([round(6.0 + i * 0.1, 2), round(2.8 + i * 0.04, 2), round(4.3 + i * 0.05, 2), round(1.3 + i * 0.04, 2), "versicolor"])
    with open(inp / "iris_like.data", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(",".join(map(str, r)) + "\n")
    (inp / "task.md").write_text("Compare sepal_length across species and compute descriptive statistics.", encoding="utf-8")
    case = {"case_id": "synthetic_headerless_004", "data_path": "iris_like.data",
            "column_names": ["sepal_length", "sepal_width", "petal_length", "petal_width", "species"],
            "output_contract": {"fields": ["mean_sepal_length", "p_value", "group_test", "status"]}}
    write_json(inp / "case.json", case)
    proc, secs = run_auto(inp, root / "work", root / "output")
    check(proc.returncode == 0, f"auto_pipeline exit 0 (got {proc.returncode})")
    if not (root / "output" / "result.json").is_file():
        print("    STDERR:", proc.stderr[-1500:])
        return
    r = load_json(root / "output" / "result.json")
    common_asserts(root / "output", r)
    check(r.get("dataset", {}).get("column_names") == ["sepal_length", "sepal_width", "petal_length", "petal_width", "species"],
          f"headerless names from dictionary: {r.get('dataset', {}).get('column_names')}")
    check(isinstance(r.get("mean_sepal_length"), (int, float)), f"mean_sepal_length bound ({r.get('mean_sepal_length')})")
    expected_mean = sum(float(x[0]) for x in rows) / len(rows)
    check(abs(r.get("mean_sepal_length", -1) - expected_mean) < 1e-6, "mean matches independent calculation")
    check(r.get("group_test", {}).get("group") == "species", "group column inferred as species")
    print(f"  runtime {secs:.1f}s")


def test_failure_and_rerun(root):
    print("\n[5] missing data failure + rerun archive")
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    (inp / "task.md").write_text("Analyze the missing dataset.", encoding="utf-8")
    write_json(inp / "case.json", {"case_id": "synthetic_fail_005", "data_path": "no_such_file.csv",
                                   "output_contract": {"fields": ["p_value", "status"]}})
    proc, secs = run_auto(inp, root / "work", root / "output")
    check(proc.returncode == 2, f"missing data returns 2 (got {proc.returncode})")
    r = load_json(root / "output" / "result.json")
    check(r.get("status") == "failed", f"failed status (got {r.get('status')})")
    check(bool(r.get("limitations")), "failed result has limitations")
    check(r.get("p_value") is None, "failed result does not fabricate p_value")
    check((root / "output" / "original" / "case.json").is_file(), "failed result snapshots case.json")

    # Rerun the group case into the same output; previous output must be archived.
    inp2 = root / "input2"
    inp2.mkdir(parents=True, exist_ok=True)
    rows = [["a1", "X", 1.0, 10.0], ["a2", "X", 1.2, 11.0], ["a3", "X", 1.1, 10.5],
            ["b1", "Y", 3.0, 30.0], ["b2", "Y", 3.2, 31.0], ["b3", "Y", 2.9, 29.0]]
    write_csv(inp2 / "d.csv", ["id", "group", "value", "score"], rows)
    (inp2 / "task.md").write_text("Compare value by group.", encoding="utf-8")
    write_json(inp2 / "case.json", {"case_id": "rerun_006", "data_path": "d.csv",
                                    "output_contract": {"fields": ["p_value", "status", "clean_row_count"]}})
    out = root / "output"
    old = (out / "result.json").read_text(encoding="utf-8")
    proc2, _ = run_auto(inp2, root / "work", out)
    check(proc2.returncode == 0, f"rerun exit 0 (got {proc2.returncode})")
    new = load_json(out / "result.json")
    check(new.get("case_id") == "rerun_006", "rerun replaced result with new case_id")
    archived = list((root / "work" / "archive").glob("synthetic_fail_005_*"))
    check(bool(archived), "previous output archived by case id")
    check(any((p / "result.json").is_file() and load_json(p / "result.json").get("case_id") == "synthetic_fail_005"
              for p in archived), "archived result still readable")
    check(old != (out / "result.json").read_text(encoding="utf-8"), "result changed after rerun")


def test_override(root):
    print("\n[6] agent override values and evidence")
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    rows = [["a1", "X", 1.0], ["a2", "X", 1.2], ["a3", "X", 1.1],
            ["b1", "Y", 3.0], ["b2", "Y", 3.2], ["b3", "Y", 2.9]]
    write_csv(inp / "d.csv", ["id", "group", "value"], rows)
    (inp / "task.md").write_text("Compare value by group; report a custom note.", encoding="utf-8")
    write_json(inp / "case.json", {"case_id": "override_007", "data_path": "d.csv",
                                   "output_contract": {"fields": ["p_value", "status", "custom_note"]}})
    work = root / "work"
    work.mkdir(parents=True, exist_ok=True)
    write_json(work / "result_values.json", {"custom_note": "Agent-verified note; p-value from analysis_results.json"})
    proc, _ = run_auto(inp, work, root / "output")
    check(proc.returncode == 0, f"override run exit 0 (got {proc.returncode})")
    r = load_json(root / "output" / "result.json")
    common_asserts(root / "output", r)
    check(r.get("custom_note", "").startswith("Agent-verified note"), "override value applied")
    check(r.get("output_contract", {}).get("custom_note", "").startswith("Agent-verified note"), "override mirrored")
    check(r.get("contract", {}).get("unresolved") == [], f"no unresolved fields (got {r.get('contract', {}).get('unresolved')})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    base = Path(tempfile.mkdtemp(prefix="v3_selftest_"))
    print(f"selftest base: {base}")
    tests = [("group", test_group), ("regression", test_regression), ("sqlite", test_sqlite),
             ("headerless", test_headerless), ("failure", test_failure_and_rerun), ("override", test_override)]
    try:
        for name, fn in tests:
            if args.only and name not in args.only:
                continue
            root = base / name
            root.mkdir(parents=True, exist_ok=True)
            try:
                fn(root)
            except Exception as exc:
                import traceback
                traceback.print_exc()
                FAILS.append(f"{name}: exception {type(exc).__name__}: {exc}")
    finally:
        if not args.keep:
            print(f"\n(kept temp for inspection) {base}")
    print(f"\n==== {len(PASSES)} passed, {len(FAILS)} failed ====")
    for f in FAILS:
        print("FAIL:", f)
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
