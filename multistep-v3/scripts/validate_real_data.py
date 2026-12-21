#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validate the v3 auto pipeline on public UCI Iris, Wine and Concrete datasets.

Uses the real files from a local copy of the UCI data, constructs realistic
case.json/task.md inputs (with contract fields), runs auto_pipeline.py end to
end, and compares selected reported numbers with independent pandas/scipy
calculations. Writes validation/real_data_summary.json.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

SCRIPTS = Path(__file__).resolve().parent
BASE = SCRIPTS.parent


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def run_auto(inp, work, out, timeout=600):
    cmd = [sys.executable, str(SCRIPTS / "auto_pipeline.py"), "--input", str(inp),
           "--work", str(work), "--output", str(out), "--quiet"]
    t0 = time.time()
    proc = subprocess.run(cmd, cwd=str(inp), text=True, encoding="utf-8", errors="replace",
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return proc, time.time() - t0


def load_result(out):
    rp = Path(out) / "result.json"
    return json.loads(rp.read_text(encoding="utf-8")) if rp.is_file() else None


def run_case(name, inp, contract, task, tmp, work_name=None, data_file="data_source.csv", column_names=None):
    inp = Path(inp)
    (inp / "task.md").write_text(task, encoding="utf-8")
    case_doc = {"case_id": name, "data_path": data_file, "output_contract": contract}
    if column_names:
        case_doc["column_names"] = column_names
    write_json(inp / "case.json", case_doc)
    work = tmp / f"work_{work_name or name}"
    out = tmp / f"out_{work_name or name}"
    proc, secs = run_auto(inp, work, out)
    result = load_result(out)
    return proc, secs, result, out, work


def compare(name, result, expected, checks):
    for key, (kind, val) in expected.items():
        got = result.get(key) if result else None
        ok = False
        note = ""
        if kind == "eq":
            ok = got == val
        elif kind == "close":
            tol = val[1]
            try:
                ok = abs(float(got) - float(val[0])) <= tol
            except Exception:
                ok = False
            note = f"expected≈{val[0]} tol={tol}"
        elif kind == "present":
            ok = got is not None and got != []
        checks.append({"dataset": name, "field": key, "reported": got, "expected": val if kind != "present" else "nonempty",
                       "kind": kind, "pass": bool(ok), "note": note})


def test_iris(uci, tmp):
    inp = tmp / "iris_input"
    inp.mkdir(parents=True, exist_ok=True)
    # Use the real UCI file, copied as a headerless CSV-like .data file.
    shutil.copy2(uci / "iris.data", inp / "data_source.csv")
    names = ["sepal_length", "sepal_width", "petal_length", "petal_width", "species"]
    df = pd.read_csv(uci / "iris.data", header=None, names=names)
    dups = int(df.duplicated().sum())
    clean = df.drop_duplicates().copy()
    for c in names[:4]:
        clean[c] = pd.to_numeric(clean[c])
    arrays = [clean.loc[clean.species == g, "petal_width"].to_numpy() for g in clean.species.dropna().unique()]
    anova = stats.f_oneway(*arrays)
    welch = stats.ttest_ind(arrays[0], arrays[1], equal_var=False) if len(arrays) == 2 else None
    kruskal = stats.kruskal(*arrays)
    corr = stats.pearsonr(clean["petal_length"], clean["petal_width"])
    contract = {"type": "object", "properties": {
        "duplicate_count": {"type": "integer"},
        "clean_row_count": {"type": "integer"},
        "petal_width_mean": {"type": "number"},
        "p_value": {"type": "number"},
        "test_statistic": {"type": "number"},
        "test_method": {"type": "string"},
        "effect_size": {"type": "number"},
        "correlation_petal_length_petal_width": {"type": "number"},
        "report_path": {"type": "string"},
        "figures": {"type": "array"},
        "status": {"type": "string", "enum": ["success", "partial", "failed"]},
    }}
    task = "Compare petal_width across species, compute correlations among numeric variables, summarize and plot."
    proc, secs, result, out, work = run_case("uci_iris_validation", inp, contract, task, tmp,
                                             column_names=names)
    expected = {
        "duplicate_count": ("eq", dups),
        "clean_row_count": ("eq", len(clean)),
        "petal_width_mean": ("close", (float(clean.petal_width.mean()), 1e-6)),
        "correlation_petal_length_petal_width": ("close", (float(corr.statistic), 1e-6)),
        "p_value": ("present", True),
        "report_path": ("eq", "report.md"),
        "status": ("eq", "success"),
    }
    checks = []
    if result:
        compare("iris", result, expected, checks)
        contract_fields = result.get("contract", {})
        checks.append({"dataset": "iris", "field": "_contract", "reported": f"{contract_fields.get('filled')}/{contract_fields.get('total')}",
                       "expected": "all filled", "kind": "eq", "pass": contract_fields.get("complete") is True, "note": str(contract_fields.get("unresolved"))})
        checks.append({"dataset": "iris", "field": "_verification", "reported": (result.get("verification") or {}).get("status"),
                       "expected": "pass", "kind": "eq", "pass": (result.get("verification") or {}).get("status") == "pass", "note": ""})
    independent = {
        "input_rows": int(len(df)), "exact_duplicates": dups, "clean_rows": int(len(clean)),
        "petal_width_mean": float(clean.petal_width.mean()),
        "group_means": clean.groupby("species")["petal_width"].mean().to_dict(),
        "anova_F": float(anova.statistic), "anova_p": float(anova.pvalue),
        "kruskal_H": float(kruskal.statistic), "kruskal_p": float(kruskal.pvalue),
        "pearson_petal_length_petal_width": float(corr.statistic), "pearson_p": float(corr.pvalue),
        "expected_min_clean_rows_if_all_duplicates_removed": 147,
    }
    return {"dataset": "iris", "runtime_sec": round(secs, 1), "exit_code": proc.returncode,
            "status": result.get("status") if result else None,
            "test_method": result.get("test_method") if result else None,
            "reported": {k: result.get(k) for k in expected} if result else {},
            "independent": independent, "checks": checks,
            "stderr_tail": proc.stderr[-500:], "work": str(work), "out": str(out)}


def test_wine(uci, tmp):
    inp = tmp / "wine_input"
    inp.mkdir(parents=True, exist_ok=True)
    shutil.copy2(uci / "wine.data", inp / "data_source.csv")
    names = ["class", "alcohol", "malic_acid", "ash", "alcalinity_of_ash", "magnesium",
             "total_phenols", "flavanoids", "nonflavanoid_phenols", "proanthocyanins",
             "color_intensity", "hue", "od280_od315", "proline"]
    df = pd.read_csv(uci / "wine.data", header=None, names=names)
    clean = df.drop_duplicates().copy()
    dups = int(df.duplicated().sum())
    arrays = [clean.loc[clean["class"] == g, "alcohol"].to_numpy() for g in sorted(clean["class"].unique())]
    anova = stats.f_oneway(*arrays)
    corr = stats.pearsonr(clean["alcohol"], clean["proline"])
    contract = {"type": "object", "properties": {
        "duplicate_count": {"type": "integer"},
        "clean_row_count": {"type": "integer"},
        "mean_alcohol": {"type": "number"},
        "p_alcohol": {"type": "number"},
        "test_statistic": {"type": "number"},
        "test_method": {"type": "string"},
        "effect_size_alcohol": {"type": "number"},
        "correlation_alcohol_proline": {"type": "number"},
        "figures": {"type": "array"},
        "status": {"type": "string", "enum": ["success", "partial", "failed"]},
    }}
    task = "Compare alcohol across the three classes; compute correlations and descriptive statistics; produce figures and a report."
    proc, secs, result, out, work = run_case("uci_wine_validation", inp, contract, task, tmp,
                                             column_names=names)
    expected = {
        "duplicate_count": ("eq", dups),
        "clean_row_count": ("eq", len(clean)),
        "mean_alcohol": ("close", (float(clean.alcohol.mean()), 1e-6)),
        "correlation_alcohol_proline": ("close", (float(corr.statistic), 1e-6)),
        "status": ("eq", "success"),
    }
    checks = []
    if result:
        compare("wine", result, expected, checks)
        cf = result.get("contract", {})
        checks.append({"dataset": "wine", "field": "_contract", "reported": f"{cf.get('filled')}/{cf.get('total')}",
                       "expected": "all filled", "kind": "eq", "pass": cf.get("complete") is True, "note": str(cf.get("unresolved"))})
        checks.append({"dataset": "wine", "field": "_verification", "reported": (result.get("verification") or {}).get("status"),
                       "expected": "pass", "kind": "eq", "pass": (result.get("verification") or {}).get("status") == "pass", "note": ""})
        # Primary outcome should be alcohol because the task names it; contract field names must not override task wording.
        checks.append({"dataset": "wine", "field": "_target_column", "reported": (result.get("dataset") or {}).get("target_column"),
                       "expected": "alcohol", "kind": "eq", "pass": (result.get("dataset") or {}).get("target_column") == "alcohol", "note": ""})
    independent = {
        "input_rows": int(len(df)), "exact_duplicates": dups, "clean_rows": int(len(clean)),
        "mean_alcohol": float(clean.alcohol.mean()),
        "alcohol_means_by_class": clean.groupby("class")["alcohol"].mean().to_dict(),
        "anova_F": float(anova.statistic), "anova_p": float(anova.pvalue),
        "pearson_alcohol_proline": float(corr.statistic), "pearson_p": float(corr.pvalue),
    }
    return {"dataset": "wine", "runtime_sec": round(secs, 1), "exit_code": proc.returncode,
            "status": result.get("status") if result else None,
            "test_method": result.get("test_method") if result else None,
            "reported": {k: result.get(k) for k in expected} if result else {},
            "independent": independent, "checks": checks,
            "stderr_tail": proc.stderr[-500:], "work": str(work), "out": str(out)}


def test_concrete(uci, tmp):
    inp = tmp / "concrete_input"
    inp.mkdir(parents=True, exist_ok=True)
    csv_path = uci / "concrete" / "Concrete_Data.csv"
    shutil.copy2(csv_path, inp / "data_source.csv")
    df = pd.read_csv(csv_path)
    target = [c for c in df.columns if "compressive strength" in c.lower()][0]
    predictors = [c for c in df.columns if c != target]
    Y = df[target].to_numpy(dtype=float)
    X = np.column_stack([np.ones(len(df))] + [df[c].to_numpy(dtype=float) for c in predictors])
    beta = np.linalg.lstsq(X, Y, rcond=None)[0]
    fitted = X @ beta
    sse = float(((Y - fitted) ** 2).sum())
    sst = float(((Y - Y.mean()) ** 2).sum())
    r2_full = 1 - sse / sst
    rmse_full = math.sqrt(sse / len(df))
    contract = {"type": "object", "properties": {
        "clean_row_count": {"type": "integer"},
        "mean_strength": {"type": "number"},
        "sd_strength": {"type": "number"},
        "r_squared": {"type": "number"},
        "rmse": {"type": "number"},
        "correlation_cement_strength": {"type": "number"},
        "figures": {"type": "array"},
        "status": {"type": "string", "enum": ["success", "partial", "failed"]},
    }}
    task = "Analyze concrete compressive strength: descriptive statistics, correlations with mix components, OLS regression, and plots."
    # Case data_path must match the copied filename.
    inp_case = tmp / "concrete_input"
    write_json(inp_case / "case.json", {"case_id": "uci_concrete_validation", "data_path": "data_source.csv",
                                        "output_contract": contract})
    (inp_case / "task.md").write_text(task, encoding="utf-8")
    work = tmp / "work_concrete"
    out = tmp / "out_concrete"
    proc, secs = run_auto(inp_case, work, out)
    result = load_result(out)
    expected = {
        "clean_row_count": ("eq", len(df)),
        "mean_strength": ("close", (float(Y.mean()), 1e-4)),
        "sd_strength": ("close", (float(Y.std(ddof=1)), 1e-4)),
        "r_squared": ("close", (float(r2_full), 5e-3)),
        "rmse": ("close", (float(rmse_full), 0.2)),
        "status": ("eq", "success"),
    }
    checks = []
    if result:
        compare("concrete", result, expected, checks)
        cf = result.get("contract", {})
        checks.append({"dataset": "concrete", "field": "_contract", "reported": f"{cf.get('filled')}/{cf.get('total')}",
                       "expected": "all filled", "kind": "eq", "pass": cf.get("complete") is True, "note": str(cf.get("unresolved"))})
        checks.append({"dataset": "concrete", "field": "_verification", "reported": (result.get("verification") or {}).get("status"),
                       "expected": "pass", "kind": "eq", "pass": (result.get("verification") or {}).get("status") == "pass", "note": ""})
        # Validate reported OLS against an independent fit with the exact predictors chosen by the plan.
        reg = next((a for a in (result.get("analysis") or {}).get("analyses", []) if a.get("type") == "regression"), None)
        if reg:
            used = reg.get("predictors", [])
            Xu = np.column_stack([np.ones(len(df))] + [df[c].to_numpy(dtype=float) for c in used])
            bu = np.linalg.lstsq(Xu, Y, rcond=None)[0]
            fit_u = Xu @ bu
            r2_u = 1 - float(((Y - fit_u) ** 2).sum()) / sst
            checks.append({"dataset": "concrete", "field": "_ols_predictors", "reported": used,
                           "expected": f"R2≈{r2_u:.6f}", "kind": "eq",
                           "pass": abs(float(reg.get("r_squared")) - r2_u) < 1e-6,
                           "note": "independent OLS with the exact selected predictors"})
    c_col = [c for c in df.columns if c.lower().startswith("cement")][0]
    corr_cement = stats.pearsonr(df[c_col], df[target])[0]
    independent = {
        "input_rows": int(len(df)), "clean_rows": int(len(df)),
        "target_column": target,
        "mean_strength": float(Y.mean()), "sd_strength": float(Y.std(ddof=1)),
        "ols_full_r_squared": float(r2_full), "ols_full_rmse": float(rmse_full),
        "pearson_cement_strength": float(corr_cement),
    }
    return {"dataset": "concrete", "runtime_sec": round(secs, 1), "exit_code": proc.returncode,
            "status": result.get("status") if result else None,
            "reported": {k: result.get(k) for k in expected} if result else {},
            "independent": independent, "checks": checks,
            "selected_predictors": next((a.get("predictors") for a in (result.get("analysis") or {}).get("analyses", [])
                                          if a.get("type") == "regression"), None) if result else None,
            "stderr_tail": proc.stderr[-500:], "work": str(work), "out": str(out)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uci", default=str(Path(tempfile.gettempdir()) / "uci_data"))
    args = ap.parse_args()
    uci = Path(args.uci)
    for p in (uci / "iris.data", uci / "wine.data", uci / "concrete" / "Concrete_Data.csv"):
        if not p.is_file():
            print(f"ERROR: missing {p}; convert Concrete_Data.xls to csv first.")
            return 2
    tmp = Path(tempfile.mkdtemp(prefix="v3_real_validation_"))
    print(f"validation temp: {tmp}")
    suite = []
    for fn in (test_iris, test_wine, test_concrete):
        try:
            res = fn(uci, tmp)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            res = {"dataset": fn.__name__, "error": f"{type(exc).__name__}: {exc}"}
        suite.append(res)
        print(f"[{res.get('dataset')}] status={res.get('status')} runtime={res.get('runtime_sec')}s "
              f"checks={sum(1 for c in res.get('checks', []) if c.get('pass'))}/{len(res.get('checks', []))}")
        for c in res.get("checks", []):
            if not c.get("pass"):
                print("  FAIL:", c)
    summary = {"generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "note": "Local validation on public UCI data using the same auto_pipeline entry point. "
                       "This is a self-check, not an official challenge score.",
               "datasets": suite,
               "checks_total": sum(len(x.get("checks", [])) for x in suite),
               "checks_passed": sum(sum(1 for c in x.get("checks", []) if c.get("pass")) for x in suite)}
    out = BASE / "validation"
    out.mkdir(exist_ok=True)
    write_json(out / "real_data_summary.json", summary)
    print(f"\nWrote {out / 'real_data_summary.json'} ({summary['checks_passed']}/{summary['checks_total']} checks passed)")
    return 0 if summary["checks_passed"] == summary["checks_total"] else 1


if __name__ == "__main__":
    sys.exit(main())
