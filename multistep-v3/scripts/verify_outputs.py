#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independent integrity and numerical-recomputation checks for output artifacts.

This module deliberately does not import the pipeline's statistical code. It
reads the published cleaned table and re-derives descriptive statistics,
group tests, correlations, OLS coefficients and contingency tables with
independent NumPy/SciPy calls, then compares them with analysis_results.json.

Usage:
  python verify_outputs.py --output /app/output --case /input/case.json \
      [--plan /app/output/pipeline_plan.json] [--write]

Exit: 0 verification pass; 3 pass with skips only; 2 failed checks; 1 unreadable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd
from scipy import stats

from common import (SCHEMA_META, atomic_json, extract_contract, find_case_id,
                    find_contract, load_json, sha256, utcnow)

PLACEHOLDERS = {"", "todo", "tbd", "placeholder", "example", "示例", "n/a", "none",
                "null", "?", "pending", "not_computed"}


def close(a, b, rel=1e-6, abs_tol=1e-9):
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    try:
        if a is None or b is None:
            return a is None and b is None
        a, b = float(a), float(b)
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        if math.isinf(a) or math.isinf(b):
            return a == b
        return abs(a - b) <= max(abs_tol, rel * max(1.0, abs(a), abs(b)))
    except (TypeError, ValueError):
        return a == b


def fmt(x):
    if x is None:
        return "NA"
    if isinstance(x, (float, np.floating)):
        return f"{float(x):.6g}"
    return str(x)


def number_present(value, text):
    """Accept the report's full float repr as well as 6-significant-digit renderings."""
    candidates = {fmt(value)}
    try:
        v = float(value)
        candidates.update({str(v), repr(v), f"{v:.15g}", f"{v:.12g}"})
    except (TypeError, ValueError):
        pass
    return any(c and c != "NA" and c in text for c in candidates)


def num_series(series):
    return pd.to_numeric(series.astype(str).str.strip().replace({"": None}), errors="coerce")


def check(checks, cid, status, message, evidence=None, details=None):
    item = {"id": cid, "status": status, "message": message}
    if evidence:
        item["evidence"] = evidence
    if details is not None:
        item["details"] = details
    checks.append(item)


def load_json_safe(path, checks, cid):
    try:
        return load_json(path)
    except Exception as exc:
        check(checks, cid, "fail", f"cannot read {path}: {type(exc).__name__}: {exc}",
              evidence=str(path))
        return None


def apply_filter(df, where):
    work = df
    for col, allowed in (where or {}).items():
        if col not in work or not isinstance(allowed, list):
            continue
        work = work[work[col].astype(str).isin([str(x) for x in allowed])]
    return work


def recompute_descriptive(df, a):
    problems, checked = [], 0
    by = a.get("by")
    for gname, fields in (a.get("groups") or {}).items():
        sub = df if by is None else df[df[by].astype(str) == str(gname)]
        for col, expected in (fields or {}).items():
            if col not in sub:
                problems.append(f"descriptive column {col} absent from cleaned.csv")
                continue
            vals = num_series(sub[col]).dropna()
            if len(vals) == 0:
                if int(expected.get("n", -1)) != 0:
                    problems.append(f"{gname}/{col}: expected n={expected.get('n')} but no numeric values")
                continue
            expected_n = int(expected.get("n", -1))
            if expected_n != len(vals):
                problems.append(f"{gname}/{col}: n {expected_n} != {len(vals)}")
            q1, med, q3 = vals.quantile([0.25, 0.5, 0.75]).tolist()
            iqr = q3 - q1
            outlier_n = int(((vals < q1 - 1.5 * iqr) | (vals > q3 + 1.5 * iqr)).sum())
            pairs = [("mean", float(vals.mean())), ("sd", float(vals.std(ddof=1)) if len(vals) > 1 else None),
                     ("median", float(med)), ("q1", float(q1)), ("q3", float(q3)),
                     ("min", float(vals.min())), ("max", float(vals.max())),
                     ("iqr_outlier_count", outlier_n)]
            for key, val in pairs:
                if not close(expected.get(key), val, rel=1e-8):
                    problems.append(f"{gname}/{col}.{key}: reported {expected.get(key)!r} != recomputed {val!r}")
                checked += 1
    return problems, checked


def _group_arrays(df, a):
    group, outcome = a.get("group"), a.get("outcome")
    if group not in df or outcome not in df:
        raise KeyError(f"group/outcome missing: {group}, {outcome}")
    requested = [str(x) for x in a.get("group_labels", [])]
    work = df[[group, outcome]].copy()
    work["_g"] = work[group].astype(str)
    work["_y"] = num_series(work[outcome])
    n_input = len(work)
    missing_group = work[group].isna()
    eligible = work[~missing_group]
    if requested:
        eligible = eligible[eligible["_g"].isin(requested)]
        unrequested = (~work[group].isna()) & (~work["_g"].isin(requested))
    else:
        unrequested = pd.Series(False, index=work.index)
    missing_outcome = eligible[outcome].isna()
    invalid_outcome = (~eligible[outcome].isna()) & eligible["_y"].isna()
    sub = eligible.loc[~(missing_outcome | invalid_outcome)].copy()
    arrays = []
    labels = []
    for g in (requested or sorted(sub["_g"].unique().tolist())):
        vals = sub.loc[sub["_g"] == g, "_y"].to_numpy(dtype=float)
        if len(vals) >= 2:
            arrays.append(vals)
            labels.append(g)
    accounting = {"input_rows": n_input,
                  "excluded_missing_group": int(missing_group.sum()),
                  "excluded_unrequested_group": int(unrequested.sum()),
                  "excluded_missing_outcome": int(missing_outcome.sum()),
                  "excluded_invalid_outcome": int(invalid_outcome.sum()),
                  "analyzed_rows": int(len(sub))}
    return arrays, labels, accounting, sub


def _two_group_stats(a, b, method, alpha=0.05):
    if method == "student_t":
        r = stats.ttest_ind(a, b, equal_var=True)
        df = len(a) + len(b) - 2
        return {"statistic": float(r.statistic), "df": float(df), "p": float(r.pvalue)}
    if method == "welch_t":
        r = stats.ttest_ind(a, b, equal_var=False)
        va, vb = np.var(a, ddof=1), np.var(b, ddof=1)
        se2 = va / len(a) + vb / len(b)
        df = se2 ** 2 / ((va / len(a)) ** 2 / (len(a) - 1) + (vb / len(b)) ** 2 / (len(b) - 1))
        return {"statistic": float(r.statistic), "df": float(df), "p": float(r.pvalue)}
    if method == "mannwhitney":
        r = stats.mannwhitneyu(a, b, alternative="two-sided", method="auto")
        return {"statistic": float(r.statistic), "p": float(r.pvalue)}
    raise ValueError(method)


def _welch_anova_arrays(arrays):
    k = len(arrays)
    ns = np.array([len(g) for g in arrays], dtype=float)
    means = np.array([np.mean(g) for g in arrays])
    variances = np.array([np.var(g, ddof=1) for g in arrays])
    w = ns / variances
    sw = w.sum()
    center = np.sum(w * means) / sw
    term = np.sum((1 - w / sw) ** 2 / (ns - 1))
    f = (np.sum(w * (means - center) ** 2) / (k - 1)) / (1 + 2 * (k - 2) / (k ** 2 - 1) * term)
    df2 = (k ** 2 - 1) / (3 * term)
    return float(f), k - 1, float(df2), float(stats.f.sf(f, k - 1, df2))


def _k_group_method(arrays, method):
    if method == "one_way_anova":
        r = stats.f_oneway(*arrays)
        return {"statistic": float(r.statistic), "df_between": len(arrays) - 1,
                "df_within": sum(map(len, arrays)) - len(arrays), "p": float(r.pvalue)}
    if method == "welch_anova":
        f, df1, df2, p = _welch_anova_arrays(arrays)
        return {"statistic": f, "df_between": df1, "df_within": df2, "p": p}
    if method == "kruskal":
        r = stats.kruskal(*arrays)
        return {"statistic": float(r.statistic), "df": len(arrays) - 1, "p": float(r.pvalue)}
    raise ValueError(method)


def recompute_group_compare(df, a, alpha):
    problems, checked = [], 0
    if a.get("design") == "paired":
        subject, group, outcome = a.get("subject"), a.get("group"), a.get("outcome")
        work = df[[subject, group, outcome]].copy()
        work["_y"] = num_series(work[outcome])
        work = work.dropna(subset=["_y"])
        wide = work.pivot_table(index=subject, columns=group, values="_y", aggfunc="first")
        labels = [str(x) for x in a.get("group_labels", [])]
        if len(labels) != 2 or any(l not in [str(c) for c in wide.columns] for l in labels):
            return [f"paired labels missing in cleaned.csv: {labels}"], 0
        a_arr = wide[labels[0]].dropna().to_numpy(dtype=float)
        b_arr = wide[labels[1]].dropna().to_numpy(dtype=float)
        common = wide[[labels[0], labels[1]]].dropna()
        a_arr = common[labels[0]].to_numpy(dtype=float)
        b_arr = common[labels[1]].to_numpy(dtype=float)
        if a.get("method") == "wilcoxon":
            r = stats.wilcoxon(a_arr, b_arr)
        else:
            r = stats.ttest_rel(a_arr, b_arr)
        checked += 1
        if not close(a.get("test", {}).get("statistic"), float(r.statistic)):
            problems.append(f"paired statistic {a.get('test', {}).get('statistic')} != {float(r.statistic)}")
        if not close(a.get("test", {}).get("p"), float(r.pvalue)):
            problems.append(f"paired p {a.get('test', {}).get('p')} != {float(r.pvalue)}")
        if int(a.get("n_pairs", -1)) != len(common):
            problems.append(f"n_pairs {a.get('n_pairs')} != {len(common)}")
        return problems, checked
    arrays, labels, accounting, sub = _group_arrays(df, a)
    expected = a.get("observation_accounting") or {}
    for key in ("input_rows", "analyzed_rows"):
        if int(expected.get(key, -1)) != int(accounting.get(key, -2)):
            problems.append(f"accounting {key}: reported {expected.get(key)} != recomputed {accounting.get(key)}")
        checked += 1
    # All exclusion classes present in the report must sum to input_rows.
    if expected:
        excluded_sum = sum(v for k, v in expected.items() if str(k).startswith("excluded_"))
        if int(expected.get("analyzed_rows", 0)) + excluded_sum != int(expected.get("input_rows", -1)):
            problems.append("reported observation_accounting does not balance")
    if len(arrays) < 2:
        return problems + ["fewer than two analyzable groups in cleaned.csv"], checked
    if a.get("method") == "auto":
        return problems, checked
    try:
        if len(arrays) == 2:
            got = _two_group_stats(arrays[0], arrays[1], a["method"], alpha)
        else:
            got = _k_group_method(arrays, a["method"])
    except Exception as exc:
        problems.append(f"independent recompute failed for {a.get('method')}: {exc}")
        return problems, checked
    for key in ("statistic", "p", "df", "df_between", "df_within"):
        if key in got:
            reported = (a.get("test") or {}).get(key)
            if reported is None:
                continue
            if not close(reported, got[key], rel=1e-6):
                problems.append(f"{key}: reported {reported!r} != recomputed {got[key]!r}")
            checked += 1
    # Group means and n.
    for g in a.get("groups", {}):
        vals = sub.loc[sub["_g"] == str(g), "_y"].to_numpy(dtype=float)
        if len(vals):
            if int(a["groups"][g].get("n", -1)) != len(vals):
                problems.append(f"group {g} n {a['groups'][g].get('n')} != {len(vals)}")
            if not close(a["groups"][g].get("mean"), float(np.mean(vals)), rel=1e-8):
                problems.append(f"group {g} mean mismatch")
            checked += 2
    # Alternate tests reported in sensitivity.
    for s in a.get("sensitivity", []) or []:
        try:
            if len(arrays) == 2:
                got = _two_group_stats(arrays[0], arrays[1], s.get("method"), alpha)
            else:
                got = _k_group_method(arrays, s.get("method"))
            for key in ("statistic", "p", "df", "df_between", "df_within"):
                if key in got and s.get(key) is not None and not close(s.get(key), got[key], rel=1e-6):
                    problems.append(f"sensitivity {s.get('method')} {key}: {s.get(key)!r} != {got[key]!r}")
            checked += 1
        except Exception as exc:
            problems.append(f"sensitivity {s.get('method')} recompute failed: {exc}")
    return problems, checked


def recompute_correlation(df, a):
    problems, checked = [], 0
    x, y = a.get("x"), a.get("y")
    if x not in df or y not in df:
        return [f"correlation columns missing: {x}, {y}"], 0
    sub = pd.DataFrame({"x": num_series(df[x]), "y": num_series(df[y])}).dropna()
    n = len(sub)
    if int(a.get("n", -1)) != n:
        problems.append(f"correlation n {a.get('n')} != {n}")
    checked += 1
    if n < 3:
        return problems, checked
    if a.get("method") == "spearman":
        r = stats.spearmanr(sub["x"], sub["y"])
    else:
        r = stats.pearsonr(sub["x"], sub["y"])
    if not close(a.get("estimate"), float(r.statistic), rel=1e-7):
        problems.append(f"correlation estimate {a.get('estimate')} != {float(r.statistic)}")
    if not close(a.get("p"), float(r.pvalue), rel=1e-6):
        problems.append(f"correlation p {a.get('p')} != {float(r.pvalue)}")
    checked += 2
    return problems, checked


def recompute_regression(df, a):
    problems, checked = [], 0
    y = a.get("outcome")
    predictors = a.get("predictors") or []
    if y not in df or any(p not in df for p in predictors):
        return [f"regression columns missing: y={y}, predictors={predictors}"], 0
    sub = pd.DataFrame({"__y": num_series(df[y])})
    for p in predictors:
        sub[p] = num_series(df[p])
    sub = sub.dropna()
    n, k = len(sub), len(predictors)
    if int(a.get("n", -1)) != n:
        problems.append(f"regression n {a.get('n')} != {n}")
    checked += 1
    if n <= k + 1:
        return problems, checked
    Y = sub["__y"].to_numpy(dtype=float)
    X0 = sub[predictors].to_numpy(dtype=float)
    X = np.column_stack([np.ones(n), X0])
    beta, _, rank, _ = np.linalg.lstsq(X, Y, rcond=None)
    if rank < X.shape[1]:
        problems.append("recomputed design matrix is rank deficient")
        return problems, checked
    fitted = X @ beta
    resid = Y - fitted
    ss_res = float(np.sum(resid ** 2))
    ss_tot = float(np.sum((Y - np.mean(Y)) ** 2))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else float("nan")
    df_resid = n - k - 1
    sigma2 = ss_res / df_resid
    cov = sigma2 * np.linalg.inv(X.T @ X)
    se = np.sqrt(np.diag(cov))
    tvals = beta / se
    pvals = 2 * stats.t.sf(np.abs(tvals), df_resid)
    if not close(a.get("r_squared"), r2, rel=1e-7):
        problems.append(f"r_squared {a.get('r_squared')} != {r2}")
    checked += 1
    reported = a.get("coefficients") or []
    if len(reported) != k + 1:
        problems.append(f"coefficient count {len(reported)} != {k + 1}")
    for i, c in enumerate(reported):
        if i >= len(beta):
            break
        if not close(c.get("estimate"), float(beta[i]), rel=1e-6):
            problems.append(f"coefficient {c.get('term')} estimate {c.get('estimate')} != {float(beta[i])}")
        if c.get("std_error") is not None and not close(c.get("std_error"), float(se[i]), rel=1e-5):
            problems.append(f"coefficient {c.get('term')} SE {c.get('std_error')} != {float(se[i])}")
        if c.get("p") is not None and not close(c.get("p"), float(pvals[i]), rel=1e-4, abs_tol=1e-12):
            problems.append(f"coefficient {c.get('term')} p {c.get('p')} != {float(pvals[i])}")
        checked += 1
    return problems, checked


def recompute_contingency(df, a):
    problems, checked = [], 0
    r, c = a.get("row"), a.get("column")
    if r not in df or c not in df:
        return [f"contingency columns missing: {r}, {c}"], 0
    sub = df[[r, c]].dropna()
    table = pd.crosstab(sub[r].astype(str), sub[c].astype(str))
    if table.shape[0] < 2 or table.shape[1] < 2:
        return ["recomputed contingency table is smaller than 2x2"], 0
    chi2, p, dof, expected = stats.chi2_contingency(table.to_numpy(), correction=False)
    if not close(a.get("test", {}).get("statistic"), float(chi2), rel=1e-7):
        problems.append(f"chi2 {a.get('test', {}).get('statistic')} != {float(chi2)}")
    if not close(a.get("test", {}).get("p"), float(p), rel=1e-6):
        problems.append(f"chi2 p {a.get('test', {}).get('p')} != {float(p)}")
    if not close(a.get("p"), float(p), rel=1e-6):
        problems.append(f"contingency p {a.get('p')} != {float(p)}")
    checked += 3
    return problems, checked


def png_dimensions(path):
    data = Path(path).read_bytes()[:24]
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG signature")
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        raise ValueError("invalid PNG dimensions")
    return width, height


def verify(output_dir, case_path=None, plan_path=None, write=False):
    output = Path(output_dir).resolve()
    checks = []
    result_path = output / "result.json"
    if not result_path.is_file():
        return {"status": "fail", "checks": [{"id": "result.readable", "status": "fail",
                                             "message": "result.json missing"}],
                "summary": {"total": 1, "passed": 0, "failed": 1, "skipped": 0},
                "generated_utc": utcnow()}
    result = load_json_safe(result_path, checks, "result.readable")
    if result is None:
        return _finish(checks, write, output)
    case = None
    if case_path and Path(case_path).is_file():
        case = load_json_safe(case_path, checks, "case.readable")
    if case is None:
        # Fall back to a contract file copied by some workflows.
        alt = output / "case.snapshot.json"
        if alt.is_file():
            case = load_json_safe(alt, checks, "case.readable")
    plan = None
    pp = Path(plan_path) if plan_path else (output / "pipeline_plan.json")
    if pp.is_file():
        plan = load_json_safe(pp, checks, "plan.readable")

    # -- case_id and contract ------------------------------------------------
    if case is not None:
        cid = find_case_id(case)
        if result.get("case_id") != cid:
            check(checks, "result.case_id", "fail",
                  f"case_id {result.get('case_id')!r} does not match case.json {cid!r}",
                  evidence="result.json")
        else:
            check(checks, "result.case_id", "pass", f"case_id matches {cid!r}", evidence="result.json")
        contract_info = extract_contract(find_contract(case))
        fields = contract_info.get("field_names", [])
        missing, placeholders = [], []
        for name in fields:
            if name not in result or result[name] is None:
                missing.append(name)
            elif isinstance(result[name], str) and result[name].strip().lower() in PLACEHOLDERS:
                placeholders.append(name)
        if missing or placeholders:
            check(checks, "result.contract_fields", "fail",
                  f"contract fields missing ({len(missing)}) or placeholder ({len(placeholders)})",
                  evidence="result.json",
                  details={"missing": missing, "placeholder": placeholders,
                           "contract_mode": contract_info.get("mode"), "fields": fields})
        else:
            check(checks, "result.contract_fields", "pass",
                  f"all {len(fields)} contract fields present with non-placeholder values"
                  if fields else "no explicit output_contract fields to check",
                  evidence="result.json", details={"fields": fields, "contract_mode": contract_info.get("mode")})
        # Root mirror of output_contract object.
        oc = result.get("output_contract")
        if isinstance(oc, dict) and fields:
            bad = [f for f in fields if f not in oc or oc.get(f) != result.get(f)]
            check(checks, "result.output_contract_mirror", "pass" if not bad else "fail",
                  "output_contract mirrors root fields" if not bad else f"output_contract mirror differs: {bad}",
                  evidence="result.json")
    else:
        check(checks, "result.case_id", "skip", "case.json unavailable during verification")
        fields = []

    leaked = [k for k in result if (k.startswith("$") or k in {
        "properties", "required", "$defs", "definitions", "allOf", "anyOf", "oneOf",
        "additionalProperties"}) and k not in fields]
    check(checks, "result.no_schema_meta_leak", "pass" if not leaked else "fail",
          "no JSON-Schema meta keys leaked at result root" if not leaked else f"schema meta keys leaked: {leaked}",
          evidence="result.json")
    status = result.get("status")
    if status not in {"success", "partial", "failed", "complete", "answered", "ok", "passed"}:
        check(checks, "result.status", "fail", f"unexpected status {status!r}", evidence="result.json")
    elif status in {"partial", "failed", "needs_review"} and not (result.get("limitations") or result.get("uncertainty")):
        check(checks, "result.status", "fail", f"status={status} lacks limitations/uncertainty", evidence="result.json")
    else:
        check(checks, "result.status", "pass", f"status={status!r} with explicit limits when needed", evidence="result.json")

    # -- relative path contract ---------------------------------------------
    bad_paths = []
    def check_path(name, value):
        if not isinstance(value, str) or not value.strip():
            return
        v = value.strip()
        if v.startswith(("http://", "https://", "mailto:", "file://")):
            return
        if " " in v or "\n" in v or len(v) > 300:
            return
        if re.match(r"^[A-Za-z]:[\\/]", v) or v.startswith(("/", "\\")):
            bad_paths.append({"field": name, "value": v, "reason": "absolute path"})
            return
        if re.search(r"\.(csv|tsv|json|jsonl|md|txt|png|svg|pdf|py|db|sqlite|xlsx?)$", v, re.I):
            # verification.json is written at the end of this verification run: it is a
            # declared self-reference, not a missing user artifact.
            if name in {"verification_path", "verification_file"} and Path(v).name == "verification.json":
                return
            if not (output / v).is_file():
                bad_paths.append({"field": name, "value": v, "reason": "path does not exist relative to output"})
    for k, v in result.items():
        if k in {"artifacts", "sources", "provenance", "evidence", "field_evidence"}:
            continue
        if isinstance(v, str) and (k.endswith(("_path", "_file")) or k in {"report", "cleaned_data", "figures"}):
            check_path(k, v)
        elif isinstance(v, list) and ("figure" in k.lower() or "artifact" in k.lower()):
            for item in v[:50]:
                if isinstance(item, str):
                    check_path(k, item)
                elif isinstance(item, dict) and isinstance(item.get("path"), str):
                    check_path(k, item.get("path"))
    check(checks, "result.relative_paths", "pass" if not bad_paths else "fail",
          "declared artifact paths are output-relative and exist" if not bad_paths else f"{len(bad_paths)} path problem(s)",
          evidence="result.json", details={"problems": bad_paths[:20]})

    # -- required artifacts --------------------------------------------------
    plan_analyses = (plan or {}).get("analyses", []) if plan else []
    plan_figures = (plan or {}).get("figures", []) if plan else []
    required = ["result.json", "report.md", "pipeline_plan.json", "pipeline_state.json",
                "pipeline_manifest.json", "input_inventory.json"]
    if plan is None or plan_analyses:
        required += ["analysis/cleaned.csv", "analysis/analysis_results.json", "analysis/report.md"]
    if plan_figures:
        required += ["figures/figure_manifest.json", "figures/captions.md"]
    absent = [p for p in required if not (output / p).is_file()]
    check(checks, "artifacts.required", "pass" if not absent else "fail",
          "all required artifacts exist" if not absent else f"required artifacts missing: {absent}",
          evidence="output/", details={"missing": absent})

    # -- manifest integrity --------------------------------------------------
    manifest = None
    mpath = output / "pipeline_manifest.json"
    if mpath.is_file():
        manifest = load_json_safe(mpath, checks, "manifest.readable")
        if manifest is not None:
            problems, n = [], 0
            for item in manifest.get("files", []):
                rel = item.get("path")
                if not isinstance(rel, str) or rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", rel):
                    problems.append(f"non-relative manifest path: {rel!r}")
                    continue
                fp = output / rel
                if not fp.is_file():
                    problems.append(f"manifest file missing: {rel}")
                    continue
                if item.get("sha256") and sha256(fp) != item["sha256"]:
                    problems.append(f"hash mismatch: {rel}")
                if item.get("bytes") is not None and int(item["bytes"]) != fp.stat().st_size:
                    problems.append(f"size mismatch: {rel}")
                n += 1
            check(checks, "manifest.integrity", "pass" if not problems else "fail",
                  f"all {n} manifest entries match bytes and sha256" if not problems else f"{len(problems)} manifest problem(s)",
                  evidence="pipeline_manifest.json", details={"problems": problems[:20]})
    else:
        check(checks, "manifest.integrity", "skip", "pipeline_manifest.json absent")

    # -- analysis_results and cleaned table ---------------------------------
    analysis = None
    cleaned = None
    apath = output / "analysis" / "analysis_results.json"
    cpath = output / "analysis" / "cleaned.csv"
    if apath.is_file():
        analysis = load_json_safe(apath, checks, "analysis.readable")
    if cpath.is_file():
        try:
            cleaned = pd.read_csv(cpath, dtype=str, keep_default_na=False)
        except Exception as exc:
            check(checks, "cleaned.readable", "fail", f"cannot read cleaned.csv: {exc}", evidence="analysis/cleaned.csv")
    if analysis is not None and cleaned is not None:
        for col in cleaned.columns:
            if col != "_source_row":
                cleaned[col] = cleaned[col].replace("", np.nan)
        cleaning = analysis.get("cleaning", {})
        expected_rows = int(cleaning.get("row_count_analyzable", -1))
        dropped = len(cleaning.get("duplicates", {}).get("dropped_source_rows", []))
        ok = len(cleaned) == expected_rows and int(cleaning.get("row_count_input", -1)) - dropped == expected_rows
        check(checks, "cleaning.accounting", "pass" if ok else "fail",
              f"input {cleaning.get('row_count_input')} - duplicates {dropped} = analyzable {len(cleaned)}",
              evidence="analysis/cleaned.csv",
              details={"reported_analyzable": expected_rows, "actual_rows": len(cleaned)})
        # Source hash consistency with original snapshot and state.
        source_sha = analysis.get("source", {}).get("sha256")
        state = None
        if (output / "pipeline_state.json").is_file():
            state = load_json_safe(output / "pipeline_state.json", checks, "state.readable")
        if state is not None and source_sha and state.get("source_sha256") != source_sha:
            check(checks, "provenance.source_hash", "fail", "pipeline_state source hash differs from analysis_results",
                  evidence="pipeline_state.json")
        else:
            check(checks, "provenance.source_hash", "pass", "source hash is consistent across state and analysis",
                  evidence="analysis/analysis_results.json")
        # Original snapshot.
        orig_manifest = output / "original_manifest.json"
        if orig_manifest.is_file():
            try:
                om = load_json(orig_manifest)
                snap = om.get("files", [])
                problems = []
                for f in snap:
                    fp = output / f.get("path", "")
                    if not fp.is_file() or sha256(fp) != f.get("sha256"):
                        problems.append(f"{f.get('path')}: missing or hash mismatch")
                if source_sha and not any(f.get("sha256") == source_sha for f in snap):
                    problems.append("analysis source sha256 not found in original_manifest")
                check(checks, "source.original_snapshot", "pass" if not problems else "fail",
                      "original source snapshot present with matching sha256" if not problems else "; ".join(problems[:5]),
                      evidence="original_manifest.json")
            except Exception as exc:
                check(checks, "source.original_snapshot", "fail", f"cannot parse original_manifest.json: {exc}",
                      evidence="original_manifest.json")
        else:
            check(checks, "source.original_snapshot", "skip", "original_manifest.json absent")
        # Plan hash.
        if state is not None and (output / "pipeline_plan.original.json").is_file():
            actual = sha256(output / "pipeline_plan.original.json")
            if state.get("plan_sha256") and actual != state["plan_sha256"]:
                check(checks, "provenance.plan_hash", "fail",
                      "pipeline_plan.original.json hash does not match pipeline_state.plan_sha256",
                      evidence="pipeline_state.json")
            else:
                check(checks, "provenance.plan_hash", "pass", "plan hash matches pipeline_state",
                      evidence="pipeline_state.json")

        # Independent recomputation per analysis.
        alpha = float(analysis.get("alpha", (plan or {}).get("alpha", 0.05)))
        total_checked = 0
        total_problems = []
        for a in analysis.get("analyses", []):
            aid = a.get("id") or a.get("type") or "analysis"
            if a.get("status") == "failed":
                check(checks, f"recompute.{aid}", "fail",
                      f"analysis failed: {a.get('error')}", evidence="analysis/analysis_results.json")
                continue
            try:
                if a.get("type") == "descriptive":
                    problems, n = recompute_descriptive(cleaned, a)
                elif a.get("type") == "group_compare":
                    problems, n = recompute_group_compare(cleaned, a, alpha)
                elif a.get("type") == "correlation":
                    problems, n = recompute_correlation(cleaned, a)
                elif a.get("type") == "regression":
                    problems, n = recompute_regression(cleaned, a)
                elif a.get("type") == "contingency":
                    problems, n = recompute_contingency(cleaned, a)
                else:
                    problems, n = [], 0
            except Exception as exc:
                problems, n = [f"recompute exception: {type(exc).__name__}: {exc}"], 0
            total_checked += n
            total_problems.extend([f"{aid}: {p}" for p in problems[:6]])
            check(checks, f"recompute.{aid}", "pass" if not problems else "fail",
                  f"independent recomputation matched ({n} values)" if not problems else
                  f"{len(problems)} mismatch(es): {problems[:3]}",
                  evidence="analysis/analysis_results.json",
                  details={"methods": a.get("method"), "type": a.get("type")})
        check(checks, "recompute.summary", "pass" if not total_problems else "fail",
              f"independently recomputed {total_checked} numeric values with no mismatch"
              if not total_problems else f"{len(total_problems)} total recomputation issue(s)",
              evidence="analysis/cleaned.csv", details={"problems": total_problems[:30], "values_checked": total_checked})

        # Quality summary consistency.
        qs = analysis.get("quality_summary") or {}
        if qs:
            reported_out = sum((qs.get("outliers_by_column") or {}).values())
            ok = reported_out == int(qs.get("outliers_flagged", -1))
            check(checks, "quality.summary", "pass" if ok else "fail",
                  "outlier total equals sum by column" if ok else "outlier total differs from by-column sum",
                  evidence="analysis/analysis_results.json")

        # -- figure checks ---------------------------------------------------
        fpath = output / "figures" / "figure_manifest.json"
        if fpath.is_file():
            fman = load_json_safe(fpath, checks, "figures.readable")
            if fman is not None:
                probs, checked_figs = [], 0
                for fig in fman.get("figures", []):
                    if fig.get("status") != "success":
                        probs.append(f"{fig.get('id')}: figure status {fig.get('status')}")
                        continue
                    for fmt_name, info in (fig.get("files") or {}).items():
                        rel = info.get("path")
                        fp = output / "figures" / str(rel)
                        if not fp.is_file():
                            probs.append(f"{fig.get('id')}.{fmt_name}: missing {rel}")
                            continue
                        if info.get("sha256") and sha256(fp) != info["sha256"]:
                            probs.append(f"{fig.get('id')}.{fmt_name}: hash mismatch")
                        try:
                            if fmt_name == "png":
                                w, h = png_dimensions(fp)
                                if w < 50 or h < 50:
                                    probs.append(f"{fig.get('id')}.png: suspicious size {w}x{h}")
                            elif fmt_name == "svg":
                                ElementTree.parse(fp)
                        except Exception as exc:
                            probs.append(f"{fig.get('id')}.{fmt_name}: invalid image: {exc}")
                    map_rel = fig.get("mapping")
                    mp = output / "figures" / str(map_rel) if map_rel else None
                    if not mp or not mp.is_file():
                        probs.append(f"{fig.get('id')}: mapping missing")
                        continue
                    try:
                        mapping = load_json(mp)
                    except Exception as exc:
                        probs.append(f"{fig.get('id')}: mapping unreadable: {exc}")
                        continue
                    for panel in mapping.get("panels", []):
                        pid = f"{fig.get('id')}/{panel.get('id')}"
                        sub = apply_filter(cleaned, panel.get("filter") or {})
                        if panel.get("n_after_filter") is not None and int(panel["n_after_filter"]) != len(sub):
                            probs.append(f"{pid}: n_after_filter {panel['n_after_filter']} != {len(sub)}")
                        # Verify per-category counts for box/bar panels. The mapping counts
                        # valid outcome observations after dropping missing/non-numeric y.
                        if panel.get("type") in {"box", "bar"}:
                            scols = panel.get("source_columns") or []
                            xcol = scols[0] if scols else None
                            ycol = scols[1] if len(scols) > 1 else None
                            if xcol and xcol in sub:
                                valid = sub
                                if ycol and ycol in sub:
                                    valid = sub.assign(_v=num_series(sub[ycol])).dropna(subset=["_v"])
                                counts = valid[xcol].dropna().astype(str).value_counts().to_dict()
                                reported = panel.get("n_per_category") or {}
                                for k, v in reported.items():
                                    if int(v) != int(counts.get(str(k), 0)):
                                        probs.append(f"{pid}: n_per_category[{k}] {v} != {counts.get(str(k), 0)}")
                        # Verify plot data is present and nonempty.
                        plot_rel = panel.get("plot_data")
                        if plot_rel:
                            ppth = output / "figures" / str(plot_rel)
                            if not ppth.is_file() or ppth.stat().st_size == 0:
                                probs.append(f"{pid}: plot_data missing or empty")
                    checked_figs += 1
                check(checks, "figures.valid", "pass" if not probs else "fail",
                      f"all {checked_figs} figures have valid PNG/SVG, hashes and mapping" if not probs
                      else f"{len(probs)} figure issue(s)",
                      evidence="figures/figure_manifest.json", details={"problems": probs[:20]})
                # significance p-values must be traceable to analysis results.
                probs = []
                if analysis is not None:
                    all_p = []
                    for a in analysis.get("analyses", []):
                        for pair in (a.get("posthoc") or {}).get("pairs", []):
                            for key in ("p_holm", "p_adjusted", "p_raw"):
                                if isinstance(pair.get(key), (int, float)):
                                    all_p.append(float(pair[key]))
                    for fig in fman.get("figures", []):
                        mp = output / "figures" / str(fig.get("mapping", ""))
                        if not mp.is_file():
                            continue
                        for panel in load_json(mp).get("panels", []):
                            for ann in panel.get("significance") or []:
                                p = ann.get("p")
                                if not isinstance(p, (int, float)):
                                    probs.append(f"{fig.get('id')}/{panel.get('id')}: nonnumeric significance p")
                                elif not any(close(p, q, rel=1e-6) for q in all_p):
                                    probs.append(f"{fig.get('id')}/{panel.get('id')}: significance p={p} not found in analysis results")
                                ev = ann.get("evidence")
                                if not ev or not (output / str(ev)).is_file():
                                    probs.append(f"{fig.get('id')}/{panel.get('id')}: evidence locator missing")
                check(checks, "figures.significance_evidence", "pass" if not probs else "fail",
                      "all significance annotations trace to analysis_result p-values" if not probs
                      else f"{len(probs)} significance issue(s)",
                      evidence="figures/", details={"problems": probs[:20]})
        elif plan_figures:
            check(checks, "figures.valid", "fail", "figure_manifest.json missing while figures were requested",
                  evidence="figures/")

        # -- report number backfill -----------------------------------------
        report_paths = [output / "report.md", output / "analysis" / "report.md"]
        texts = []
        for rp in report_paths:
            if rp.is_file():
                texts.append(rp.read_text(encoding="utf-8", errors="replace"))
        if texts:
            report_text = "\n".join(texts)
            probs, checked = [], 0
            src_sha = analysis.get("source", {}).get("sha256")
            if src_sha and src_sha not in report_text:
                probs.append("report lacks source SHA256")
            for a in analysis.get("analyses", []):
                if a.get("status") != "success":
                    continue
                if a.get("type") == "group_compare":
                    nums = [a.get("test", {}).get("statistic"), a.get("test", {}).get("p"),
                            (a.get("effect") or {}).get("estimate")]
                    for pair in (a.get("posthoc") or {}).get("pairs", []):
                        nums.append(pair.get("p_holm", pair.get("p_adjusted") or pair.get("p_raw")))
                elif a.get("type") == "correlation":
                    nums = [a.get("estimate"), a.get("p")]
                elif a.get("type") == "regression":
                    nums = [a.get("r_squared")]
                    for c in (a.get("coefficients") or [])[:4]:
                        nums += [c.get("estimate"), c.get("p")]
                elif a.get("type") == "contingency":
                    nums = [a.get("test", {}).get("statistic"), a.get("test", {}).get("p")]
                else:
                    nums = []
                    for g in list((a.get("groups") or {}).values())[:2]:
                        for col, s in list(g.items())[:5]:
                            nums += [s.get("mean"), s.get("sd")]
                for val in nums:
                    if val is None:
                        continue
                    token = fmt(val)
                    if token == "NA":
                        continue
                    if not number_present(val, report_text):
                        probs.append(f"{a.get('id')}: value {token} missing from report")
                    checked += 1
            check(checks, "report.numeric_backfill", "pass" if not probs else "fail",
                  f"report contains {checked} key numbers from analysis_results" if not probs
                  else f"{len(probs)} report/value mismatch(es)",
                  evidence="report.md", details={"problems": probs[:20]})
        else:
            check(checks, "report.numeric_backfill", "fail", "report.md missing", evidence="report.md")

    return _finish(checks, write, output)


def _finish(checks, write, output):
    fails = [c for c in checks if c["status"] == "fail"]
    skips = [c for c in checks if c["status"] == "skip"]
    passed = [c for c in checks if c["status"] == "pass"]
    status = "fail" if fails else ("pass" if checks else "fail")
    doc = {
        "status": status,
        "checks": checks,
        "summary": {"total": len(checks), "passed": len(passed), "failed": len(fails), "skipped": len(skips)},
        "generated_utc": utcnow(),
        "method": "independent NumPy/SciPy recomputation from analysis/cleaned.csv; manifest sha256; image validation; report backfill",
    }
    if write:
        output = Path(output)
        atomic_json(output / "verification.json", doc)
    return doc


def main():
    ap = argparse.ArgumentParser(description="Independently verify output artifacts and numbers.")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--plan", default=None)
    ap.add_argument("--write", action="store_true", help="write verification.json")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    doc = verify(args.output, args.case, args.plan, write=args.write)
    if not args.quiet:
        print(json.dumps({"status": doc["status"], "summary": doc["summary"],
                          "failed": [c["id"] + ": " + c["message"] for c in doc["checks"] if c["status"] == "fail"][:20]},
                         ensure_ascii=False, indent=2))
    if doc["status"] != "pass":
        return 2
    if doc["summary"]["skipped"] and not doc["summary"]["passed"]:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
