#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic, plan-driven scientific descriptive and inferential statistics.

See references/plan-schema.md. Input is never modified. Outputs include cleaned.csv,
change_log.json, analysis_results.json, report.md, run_log.json and real PNG figures.

Exit: 0 all requested analyses completed; 1 argument/input error; 3 honest partial result.
Dependencies: Python >=3.10, numpy, pandas, scipy; matplotlib only for figures.
"""
import argparse
import hashlib
import itertools
import json
import math
import os
import platform
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats


def jdefault(x):
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating,)):
        return float(x) if np.isfinite(x) else None
    if isinstance(x, (np.bool_,)):
        return bool(x)
    if isinstance(x, (pd.Timestamp,)):
        return x.isoformat()
    raise TypeError(type(x).__name__)


def num(x):
    try:
        v = float(x)
        return v if np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def quote_ident(name):
    return '"' + str(name).replace('"', '""') + '"'


def validate_select(query):
    q = query.strip().rstrip(";")
    if not re.match(r"^(SELECT|WITH)\b", q, re.I) or ";" in q:
        raise ValueError("SQLite query must be one read-only SELECT/WITH statement")
    return q


def load_source(spec):
    """Load CSV/TSV/JSON/JSONL/XLSX/SQLite through the shared read-only reader."""
    from table_io import read_source
    return read_source(spec)


def clean_data(df, plan):
    work = df.copy()
    base = int(plan.get("source_row_base", 2))
    work.insert(0, "_source_row", np.arange(base, base + len(work)))
    log = {"missing_normalized": [], "duplicates": {"action": "none", "dropped_source_rows": []},
           "outliers": "IQR candidates are reported in descriptive output; never dropped automatically",
           "row_count_input": int(len(work))}
    global_missing = {str(x).strip() for x in plan.get("missing_values", [])}
    per_col = plan.get("column_missing_values", {})
    for col in list(work.columns):
        if col == "_source_row":
            continue
        missing = global_missing | {str(x).strip() for x in per_col.get(col, [])}
        s = work[col]
        stripped = s.astype(str).str.strip()
        mask = s.isna() | stripped.eq("") | stripped.isin(missing)
        if mask.any():
            examples = [{"source_row": int(r), "raw": None if pd.isna(v) else str(v)}
                        for r, v in zip(work.loc[mask, "_source_row"], s[mask])][:50]
            log["missing_normalized"].append({"column": col, "count": int(mask.sum()), "examples": examples})
            work.loc[mask, col] = pd.NA
    dedup = plan.get("dedup", {})
    action = dedup.get("action", "none")
    # Count exact duplicates regardless of whether the plan removes them.
    try:
        raw_norm = work[list(work.columns[1:])].astype(str).apply(lambda c: c.str.strip().str.lower())
        exact_found = int(raw_norm.duplicated(keep="first").sum())
    except Exception:
        exact_found = 0
    log["duplicates"]["exact_duplicates_found"] = exact_found
    if action != "none":
        keys = dedup.get("keys", [])
        if action == "keys" and not keys:
            raise ValueError("dedup action 'keys' requires non-empty keys")
        use = list(work.columns[1:]) if action == "exact" else keys
        absent = [c for c in use if c not in work.columns]
        if absent:
            raise ValueError(f"dedup columns absent: {absent}")
        normalized = work[use].astype(str).apply(lambda c: c.str.strip().str.lower())
        dup = normalized.duplicated(keep="first")
        log["duplicates"] = {"action": action, "keys": use, "keep": "first",
                             "exact_duplicates_found": int(dup.sum()),
                             "dropped_source_rows": work.loc[dup, "_source_row"].astype(int).tolist()}
        work = work.loc[~dup].copy()
    log["row_count_analyzable"] = int(len(work))
    return work, log


def normality(x):
    x = np.asarray(pd.Series(x).dropna(), dtype=float)
    if len(x) < 3:
        return {"test": "Shapiro-Wilk", "status": "not_run", "reason": "n<3", "n": len(x)}
    if len(x) > 5000:
        return {"test": "Shapiro-Wilk", "status": "not_run", "reason": "n>5000", "n": len(x)}
    if np.ptp(x) == 0:
        return {"test": "Shapiro-Wilk", "status": "not_applicable", "reason": "zero variance", "n": len(x)}
    r = stats.shapiro(x)
    return {"test": "Shapiro-Wilk", "status": "completed", "n": len(x),
            "W": num(r.statistic), "p": num(r.pvalue),
            "interpretation": "p>=alpha means not rejected, not proof of normality"}


def levene(groups):
    if len(groups) < 2 or any(len(g) < 2 for g in groups):
        return {"test": "Levene (median center)", "status": "not_run", "reason": "insufficient group sizes"}
    r = stats.levene(*groups, center="median")
    return {"test": "Levene (median center)", "status": "completed",
            "statistic": num(r.statistic), "p": num(r.pvalue),
            "interpretation": "Diagnostic only; default Welch inference is not selected by this p-value"}


def group_summary(groups):
    result = {}
    for name, values in groups.items():
        a = np.asarray(values, dtype=float)
        result[str(name)] = {"n": int(len(a)), "mean": num(np.mean(a)),
            "sd": num(np.std(a, ddof=1)) if len(a) > 1 else None,
            "median": num(np.median(a)), "q1": num(np.quantile(a, 0.25)),
            "q3": num(np.quantile(a, 0.75)), "min": num(np.min(a)), "max": num(np.max(a))}
    return result


def mean_ci(a, alpha=0.05):
    a = np.asarray(a, dtype=float)
    n = len(a)
    if n < 2:
        return None
    se = stats.sem(a)
    if not np.isfinite(se):
        return None
    half = stats.t.ppf(1 - alpha / 2, n - 1) * se
    return [num(np.mean(a) - half), num(np.mean(a) + half)]


def descriptive(df, spec, alpha):
    cols = spec.get("columns") or [c for c in df.columns if c != "_source_row"]
    by = spec.get("by")
    out = {"type": "descriptive", "id": spec.get("id", "descriptive"), "columns": {}}
    subsets = {"all": df}
    if by:
        if by not in df:
            raise KeyError(by)
        subsets = {str(k): v for k, v in df.groupby(by, dropna=True, sort=True)}
    out["by"] = by
    out["groups"] = {}
    if by:
        out["group_counts"] = {str(k): int(v) for k, v in df.groupby(by, dropna=True, sort=True).size().items()}
    for gname, sub in subsets.items():
        gres = {}
        for col in cols:
            if col not in sub:
                raise KeyError(col)
            s = pd.to_numeric(sub[col], errors="coerce")
            valid = s.dropna()
            if not len(valid):
                gres[col] = {"n": 0, "missing": int(sub[col].isna().sum()),
                             "invalid_numeric": int((sub[col].notna() & s.isna()).sum()),
                             "note": "no numeric observations"}
                continue
            q1, med, q3 = valid.quantile([0.25, 0.5, 0.75]).tolist()
            iqr = q3 - q1
            mask = (valid < q1 - 1.5 * iqr) | (valid > q3 + 1.5 * iqr)
            a = valid.to_numpy(dtype=float)
            gres[col] = {"n": int(len(a)), "missing": int(sub[col].isna().sum()),
                "invalid_numeric": int((sub[col].notna() & s.isna()).sum()),
                "mean": num(np.mean(a)), "sd": num(np.std(a, ddof=1)) if len(a) > 1 else None,
                "mean_ci": mean_ci(a, alpha), "median": num(med), "q1": num(q1), "q3": num(q3),
                "min": num(np.min(a)), "max": num(np.max(a)),
                "skewness": num(stats.skew(a, bias=False)) if len(a) > 2 and np.ptp(a) > 0 else None,
                "iqr_outlier_count": int(mask.sum()),
                "iqr_outlier_source_rows": sub.loc[valid.index[mask], "_source_row"].astype(int).tolist()[:50]}
        out["groups"][gname] = gres
    out["observation_accounting"] = {"input_rows": int(len(df)),
        "excluded_missing_by_group": int(df[by].isna().sum()) if by else 0,
        "note": "n/missing/invalid_numeric are reported separately for each group and numeric column"}
    return out


def hedges_g(a, b, alpha):
    n1, n2 = len(a), len(b)
    sp2 = ((n1 - 1) * np.var(a, ddof=1) + (n2 - 1) * np.var(b, ddof=1)) / (n1 + n2 - 2)
    if sp2 <= 0:
        return {"name": "Hedges g", "estimate": None, "ci": None, "note": "pooled SD is zero"}
    d = (np.mean(a) - np.mean(b)) / math.sqrt(sp2)
    correction = 1 - 3 / (4 * (n1 + n2) - 9)
    g = correction * d
    var = correction ** 2 * ((n1 + n2) / (n1 * n2) + d ** 2 / (2 * (n1 + n2 - 2)))
    z = stats.norm.ppf(1 - alpha / 2)
    return {"name": "Hedges g", "estimate": num(g),
            "ci": [num(g - z * math.sqrt(var)), num(g + z * math.sqrt(var))],
            "ci_method": "approximate normal; pooled-SD standardization",
            "direction": "first listed group minus second"}


def eta_squared(groups):
    allv = np.concatenate(groups)
    grand = np.mean(allv)
    ssb = sum(len(g) * (np.mean(g) - grand) ** 2 for g in groups)
    sst = np.sum((allv - grand) ** 2)
    return ssb / sst if sst > 0 else np.nan


def boot_ci(groups, func, rng, alpha, reps=1000):
    vals = []
    for _ in range(reps):
        sample = [np.asarray(g)[rng.integers(0, len(g), len(g))] for g in groups]
        try:
            value = func(sample)
            if np.isfinite(value):
                vals.append(value)
        except Exception:
            pass
    if len(vals) < max(100, reps // 2):
        return None
    return [num(x) for x in np.quantile(vals, [alpha / 2, 1 - alpha / 2])]


def holm(pvalues):
    p = np.asarray(pvalues, dtype=float)
    order = np.argsort(p)
    adjusted = np.empty(len(p))
    running = 0.0
    m = len(p)
    for rank, idx in enumerate(order):
        running = max(running, (m - rank) * p[idx])
        adjusted[idx] = min(1.0, running)
    return adjusted.tolist()


def welch_anova(groups):
    k = len(groups)
    ns = np.array([len(g) for g in groups], dtype=float)
    means = np.array([np.mean(g) for g in groups])
    variances = np.array([np.var(g, ddof=1) for g in groups])
    if np.any(variances <= 0) or np.any(ns < 2):
        raise ValueError("Welch ANOVA requires n>=2 and nonzero variance in every group")
    w = ns / variances
    sw = w.sum()
    center = np.sum(w * means) / sw
    term = np.sum((1 - w / sw) ** 2 / (ns - 1))
    f = (np.sum(w * (means - center) ** 2) / (k - 1)) / (1 + 2 * (k - 2) / (k ** 2 - 1) * term)
    df2 = (k ** 2 - 1) / (3 * term)
    return f, k - 1, df2, stats.f.sf(f, k - 1, df2)


def sensitivity_tests(arrays, k):
    """Alternate tests on the same analyzable rows, reported for transparency."""
    out = []
    if k == 2:
        a, b = arrays
        for method, equal in (("welch_t", False), ("student_t", True)):
            try:
                r = stats.ttest_ind(a, b, equal_var=equal)
                if equal:
                    df = len(a) + len(b) - 2
                else:
                    va, vb = np.var(a, ddof=1), np.var(b, ddof=1)
                    se2 = va / len(a) + vb / len(b)
                    df = se2 ** 2 / ((va / len(a)) ** 2 / (len(a) - 1) + (vb / len(b)) ** 2 / (len(b) - 1))
                out.append({"method": method, "statistic_name": "t",
                            "statistic": num(r.statistic), "df": num(df), "p": num(r.pvalue)})
            except Exception:
                pass
        try:
            r = stats.mannwhitneyu(a, b, alternative="two-sided", method="auto")
            out.append({"method": "mannwhitney", "statistic_name": "Mann-Whitney U",
                        "statistic": num(r.statistic), "p": num(r.pvalue)})
        except Exception:
            pass
    elif k >= 3:
        try:
            r = stats.f_oneway(*arrays)
            out.append({"method": "one_way_anova", "statistic_name": "F",
                        "statistic": num(r.statistic), "df_between": k - 1,
                        "df_within": sum(map(len, arrays)) - k, "p": num(r.pvalue)})
        except Exception:
            pass
        try:
            f, df1, df2, p = welch_anova(arrays)
            out.append({"method": "welch_anova", "statistic_name": "F",
                        "statistic": num(f), "df_between": df1, "df_within": num(df2), "p": num(p)})
        except Exception:
            pass
        try:
            r = stats.kruskal(*arrays)
            out.append({"method": "kruskal", "statistic_name": "Kruskal-Wallis H",
                        "statistic": num(r.statistic), "df": k - 1, "p": num(r.pvalue)})
        except Exception:
            pass
    return out


def group_compare(df, spec, alpha, rng):
    outcome, group = spec["outcome"], spec["group"]
    design = spec.get("design", "independent")
    requested = spec.get("method", "auto")
    alternative = spec.get("alternative", "two-sided")
    if alternative != "two-sided":
        raise ValueError("This engine currently requires two-sided inference; one-sided tests need a prespecified plan")
    if design == "paired":
        subject = spec["subject"]
        requested_groups = [str(x) for x in spec.get("groups", [])]
        original = df[[subject, group, outcome]].copy()
        original["_group_key"] = original[group].map(str)
        missing_keys = original[subject].isna() | original[group].isna()
        eligible = original.loc[~missing_keys].copy()
        unrequested = ~eligible["_group_key"].isin(requested_groups) if requested_groups else pd.Series(False, index=eligible.index)
        eligible = eligible.loc[~unrequested].copy()
        numeric_outcome = pd.to_numeric(eligible[outcome], errors="coerce")
        missing_outcome = eligible[outcome].isna()
        invalid_outcome = ~missing_outcome & numeric_outcome.isna()
        sub = eligible.loc[~(missing_outcome | invalid_outcome)].copy()
        sub[outcome] = numeric_outcome.loc[sub.index]
        if sub.duplicated([subject, "_group_key"]).any():
            raise ValueError("paired design has duplicate subject-group cells")
        wide_all = sub.pivot(index=subject, columns="_group_key", values=outcome)
        if wide_all.shape[1] != 2:
            raise ValueError("paired engine supports exactly two conditions")
        incomplete_subjects = wide_all.isna().any(axis=1)
        wide = wide_all.dropna()
        ordered_columns = requested_groups if requested_groups else sorted(wide.columns, key=lambda c: str(c))
        if len(ordered_columns) != 2 or any(c not in wide.columns for c in ordered_columns):
            raise ValueError("paired requested groups must both have complete observations")
        wide = wide[ordered_columns]
        labels = list(map(str, ordered_columns))
        accounting = {"input_rows": int(len(original)),
            "excluded_missing_subject_or_group": int(missing_keys.sum()),
            "excluded_unrequested_group": int(unrequested.sum()),
            "excluded_missing_outcome": int(missing_outcome.sum()),
            "excluded_invalid_outcome": int(invalid_outcome.sum()),
            "excluded_incomplete_subject_rows": int(len(sub) - 2 * len(wide)),
            "incomplete_subjects": int(incomplete_subjects.sum()), "analyzed_rows": int(2 * len(wide))}
        a, b = [wide[c].to_numpy(dtype=float) for c in ordered_columns]
        diff = a - b
        method = "paired_t" if requested == "auto" else requested
        if method == "paired_t":
            r = stats.ttest_rel(a, b)
            ci = mean_ci(diff, alpha)
            # For paired designs standardized effect must use SD of differences.
            sd = np.std(diff, ddof=1)
            dz = np.mean(diff) / sd if sd > 0 else np.nan
            effect = {"name": "Cohen dz", "estimate": num(dz), "ci": None,
                      "note": "mean paired difference / SD of differences; raw mean-difference CI supplied"}
            test = {"statistic": num(r.statistic), "df": len(diff) - 1, "p": num(r.pvalue)}
        elif method == "wilcoxon":
            r = stats.wilcoxon(a, b)
            effect = {"name": "median paired difference", "estimate": num(np.median(diff)),
                      "ci": None, "note": "Hodges-Lehmann CI not implemented; see limitations"}
            test = {"statistic": num(r.statistic), "p": num(r.pvalue)}
            ci = mean_ci(diff, alpha)
        else:
            raise ValueError(f"unsupported paired method {method}")
        return {"type": "group_compare", "id": spec.get("id"), "design": design,
            "method": method, "outcome": outcome, "group": group, "group_labels": labels,
            "n_pairs": len(diff), "groups": group_summary({labels[0]: a, labels[1]: b}),
            "assumptions": {"paired_differences": normality(diff)},
            "test": test, "mean_difference": num(np.mean(diff)), "mean_difference_ci": ci,
            "effect": effect, "alternative": alternative, "observation_accounting": accounting}

    requested_groups = [str(x) for x in spec.get("groups", [])]
    original = df[[group, outcome]].copy()
    original["_group_key"] = original[group].map(str)
    missing_group = original[group].isna()
    eligible = original.loc[~missing_group].copy()
    unrequested = ~eligible["_group_key"].isin(requested_groups) if requested_groups else pd.Series(False, index=eligible.index)
    eligible = eligible.loc[~unrequested].copy()
    numeric_outcome = pd.to_numeric(eligible[outcome], errors="coerce")
    missing_outcome = eligible[outcome].isna()
    invalid_outcome = ~missing_outcome & numeric_outcome.isna()
    sub = eligible.loc[~(missing_outcome | invalid_outcome)].copy()
    sub[outcome] = numeric_outcome.loc[sub.index]
    raw_groups = {str(k): v[outcome].to_numpy(dtype=float) for k, v in sub.groupby("_group_key", sort=False)}
    labels = requested_groups if requested_groups else sorted(raw_groups)
    absent = [label for label in labels if label not in raw_groups]
    if absent:
        raise ValueError(f"requested groups have no analyzable observations: {absent}")
    arrays = [raw_groups[k] for k in labels]
    accounting = {"input_rows": int(len(original)),
        "excluded_missing_group": int(missing_group.sum()),
        "excluded_unrequested_group": int(unrequested.sum()),
        "excluded_missing_outcome": int(missing_outcome.sum()),
        "excluded_invalid_outcome": int(invalid_outcome.sum()),
        "analyzed_rows": int(len(sub))}
    if len(arrays) < 2 or any(len(g) < 2 for g in arrays):
        raise ValueError("independent comparison needs at least two groups with n>=2")
    k = len(arrays)
    method = ("welch_t" if k == 2 else "welch_anova") if requested == "auto" else requested
    assumptions = {"normality_by_group": {name: normality(g) for name, g in zip(labels, arrays)},
                   "variance": levene(arrays),
                   "independence": "Must be established from study design; not testable from values alone"}
    result = {"type": "group_compare", "id": spec.get("id"), "design": design, "method": method,
        "outcome": outcome, "group": group, "group_labels": labels,
        "groups": group_summary(dict(zip(labels, arrays))), "assumptions": assumptions,
        "alternative": alternative, "observation_accounting": accounting}
    if k == 2 and method in {"welch_t", "student_t", "mannwhitney"}:
        a, b = arrays
        if method == "mannwhitney":
            r = stats.mannwhitneyu(a, b, alternative="two-sided", method="auto")
            effect_value = 2 * r.statistic / (len(a) * len(b)) - 1
            ci = boot_ci(arrays, lambda gs: 2 * stats.mannwhitneyu(gs[0], gs[1]).statistic / (len(gs[0]) * len(gs[1])) - 1,
                         rng, alpha)
            result.update(test={"statistic": num(r.statistic), "p": num(r.pvalue), "statistic_name": "Mann-Whitney U"},
                effect={"name": "rank-biserial correlation", "estimate": num(effect_value), "ci": ci,
                        "ci_method": "stratified percentile bootstrap, 1000 resamples", "direction": labels[0] + " > " + labels[1]},
                location_shift={"median_difference": num(np.median(a) - np.median(b))})
        else:
            equal = method == "student_t"
            r = stats.ttest_ind(a, b, equal_var=equal)
            if equal:
                dof = len(a) + len(b) - 2
                sp2 = ((len(a) - 1) * np.var(a, ddof=1) + (len(b) - 1) * np.var(b, ddof=1)) / dof
                se = math.sqrt(sp2 * (1 / len(a) + 1 / len(b)))
            else:
                va, vb = np.var(a, ddof=1), np.var(b, ddof=1)
                se2 = va / len(a) + vb / len(b)
                se = math.sqrt(se2)
                dof = se2 ** 2 / ((va / len(a)) ** 2 / (len(a) - 1) + (vb / len(b)) ** 2 / (len(b) - 1))
            diff = np.mean(a) - np.mean(b)
            half = stats.t.ppf(1 - alpha / 2, dof) * se
            result.update(test={"statistic": num(r.statistic), "df": num(dof), "p": num(r.pvalue), "statistic_name": "t"},
                mean_difference=num(diff), mean_difference_ci=[num(diff - half), num(diff + half)],
                effect=hedges_g(a, b, alpha))
    elif k >= 3 and method in {"welch_anova", "one_way_anova", "kruskal"}:
        n = sum(map(len, arrays))
        if method == "kruskal":
            r = stats.kruskal(*arrays)
            est = max(0.0, (r.statistic - k + 1) / (n - k))
            result.update(test={"statistic": num(r.statistic), "df": k - 1, "p": num(r.pvalue), "statistic_name": "Kruskal-Wallis H"},
                effect={"name": "epsilon squared", "estimate": num(est),
                        "ci": boot_ci(arrays, lambda gs: max(0.0, (stats.kruskal(*gs).statistic - k + 1) / (n - k)), rng, alpha),
                        "ci_method": "stratified percentile bootstrap, 1000 resamples"})
        else:
            if method == "welch_anova":
                f, df1, df2, p = welch_anova(arrays)
            else:
                r = stats.f_oneway(*arrays)
                f, df1, df2, p = r.statistic, k - 1, n - k, r.pvalue
            result.update(test={"statistic": num(f), "df_between": df1, "df_within": num(df2), "p": num(p), "statistic_name": "F"},
                effect={"name": "eta squared (descriptive total-SQ decomposition)", "estimate": num(eta_squared(arrays)),
                        "ci": boot_ci(arrays, eta_squared, rng, alpha),
                        "ci_method": "stratified percentile bootstrap, 1000 resamples",
                        "note": "Same eta-squared point estimate for classical and Welch ANOVA; Welch uses adjusted inference"})
    else:
        raise ValueError(f"method {method} is incompatible with {k} independent groups")
    result["sensitivity"] = sensitivity_tests(arrays, k)
    if spec.get("posthoc"):
        pairs = []
        if spec.get("posthoc") == "tukey":
            if method != "one_way_anova":
                raise ValueError("Tukey HSD requires explicitly selected one_way_anova")
            tukey = stats.tukey_hsd(*arrays)
            tukey_ci = tukey.confidence_interval(1 - alpha)
            for i, j in itertools.combinations(range(k), 2):
                pairs.append({"group1": labels[i], "group2": labels[j],
                              "mean_difference": num(np.mean(arrays[i]) - np.mean(arrays[j])),
                              "ci": [num(tukey_ci.low[i, j]), num(tukey_ci.high[i, j])],
                              "p_raw": num(tukey.pvalue[i, j]), "p_adjusted": num(tukey.pvalue[i, j])})
            result["posthoc"] = {"method": "Tukey HSD familywise correction", "pairs": pairs}
        else:
            for i, j in itertools.combinations(range(k), 2):
                a, b = arrays[i], arrays[j]
                pair = {"group1": labels[i], "group2": labels[j]}
                if method == "kruskal":
                    r = stats.mannwhitneyu(a, b, alternative="two-sided", method="auto")
                    pair.update({"statistic": num(r.statistic), "statistic_name": "Mann-Whitney U",
                                 "rank_biserial": num(2 * r.statistic / (len(a) * len(b)) - 1),
                                 "p_raw": num(r.pvalue)})
                else:
                    r = stats.ttest_ind(a, b, equal_var=False)
                    pair.update({"mean_difference": num(np.mean(a) - np.mean(b)),
                                 "statistic": num(r.statistic), "statistic_name": "Welch t", "p_raw": num(r.pvalue)})
                pairs.append(pair)
            adj = holm([p["p_raw"] for p in pairs])
            for p, pa in zip(pairs, adj):
                p["p_holm"] = num(pa)
            method_name = ("pairwise Mann-Whitney with Holm familywise correction" if method == "kruskal"
                           else "pairwise Welch t with Holm familywise correction")
            result["posthoc"] = {"method": method_name, "pairs": pairs}
    return result


def correlation(df, spec, alpha):
    x, y = spec["x"], spec["y"]
    original = df[[x, y]].copy()
    numeric = original.apply(pd.to_numeric, errors="coerce")
    missing_rows = original.isna().any(axis=1)
    invalid_rows = ~missing_rows & numeric.isna().any(axis=1)
    excluded = missing_rows | invalid_rows
    sub = numeric.loc[~excluded]
    a, b = sub[x].to_numpy(dtype=float), sub[y].to_numpy(dtype=float)
    if len(a) < 3 or np.ptp(a) == 0 or np.ptp(b) == 0:
        raise ValueError("correlation needs n>=3 and nonconstant x/y")
    method = spec.get("method", "pearson")
    if method == "pearson":
        r = stats.pearsonr(a, b)
        ci = list(r.confidence_interval(1 - alpha))
        ci_method = "Fisher z exact normal-transformation interval"
    elif method == "spearman":
        r = stats.spearmanr(a, b)
        rho = r.statistic
        if abs(rho) >= 1 or len(a) <= 3:
            ci = None
        else:
            z = np.arctanh(rho)
            half = stats.norm.ppf(1 - alpha / 2) / math.sqrt(len(a) - 3)
            ci = [math.tanh(z - half), math.tanh(z + half)]
        ci_method = "approximate Fisher z interval"
    else:
        raise ValueError(method)
    return {"type": "correlation", "id": spec.get("id"), "method": method, "x": x, "y": y,
            "n": len(a), "estimate": num(r.statistic), "p": num(r.pvalue), "ci": [num(v) for v in ci] if ci else None,
            "ci_method": ci_method, "missing_pairwise_excluded": int(missing_rows.sum()),
            "invalid_pairwise_excluded": int(invalid_rows.sum()),
            "observation_accounting": {"input_rows": int(len(original)),
                "excluded_missing_rows": int(missing_rows.sum()), "excluded_invalid_rows": int(invalid_rows.sum()),
                "analyzed_rows": int(len(sub))},
            "interpretation": "Association does not establish causation; inspect scatterplot and influential observations"}


def regression(df, spec, alpha):
    y, predictors = spec["outcome"], spec["predictors"]
    cols = [y] + predictors
    original = df[cols].copy()
    numeric = original.apply(pd.to_numeric, errors="coerce")
    missing_rows = original.isna().any(axis=1)
    invalid_rows = ~missing_rows & numeric.isna().any(axis=1)
    sub = numeric.loc[~(missing_rows | invalid_rows)]
    n = len(sub)
    p = len(predictors)
    if n <= p + 1:
        raise ValueError(f"regression needs n>{p + 1}; got {n}")
    Y = sub[y].to_numpy(dtype=float)
    X0 = sub[predictors].to_numpy(dtype=float)
    X = np.column_stack([np.ones(n), X0])
    beta, _, rank, _ = np.linalg.lstsq(X, Y, rcond=None)
    if rank < X.shape[1]:
        raise ValueError("design matrix is rank deficient; remove redundant predictors")
    fitted = X @ beta
    resid = Y - fitted
    df_resid = n - p - 1
    sse = float(resid @ resid)
    sst = float(((Y - Y.mean()) ** 2).sum())
    sigma2 = sse / df_resid
    cov = sigma2 * np.linalg.inv(X.T @ X)
    se = np.sqrt(np.diag(cov))
    tcrit = stats.t.ppf(1 - alpha / 2, df_resid)
    coefficients = []
    for i, name in enumerate(["(Intercept)"] + predictors):
        tval = beta[i] / se[i]
        coefficients.append({"term": name, "estimate": num(beta[i]), "std_error": num(se[i]),
            "t": num(tval), "df": df_resid, "p": num(2 * stats.t.sf(abs(tval), df_resid)),
            "ci": [num(beta[i] - tcrit * se[i]), num(beta[i] + tcrit * se[i])]})
    r2 = 1 - sse / sst if sst > 0 else np.nan
    adj = 1 - (1 - r2) * (n - 1) / df_resid
    f = ((sst - sse) / p) / (sse / df_resid) if p else np.nan
    # Breusch-Pagan: auxiliary OLS of squared residuals on the original design.
    aux_beta = np.linalg.lstsq(X, resid ** 2, rcond=None)[0]
    aux_resid = resid ** 2 - X @ aux_beta
    aux_sst = ((resid ** 2 - (resid ** 2).mean()) ** 2).sum()
    aux_r2 = 1 - (aux_resid @ aux_resid) / aux_sst if aux_sst > 0 else 0.0
    bp_lm = n * aux_r2
    vif = {}
    for j, name in enumerate(predictors):
        others = [k for k in range(p) if k != j]
        if not others:
            vif[name] = 1.0
            continue
        target = X0[:, j]
        Z = np.column_stack([np.ones(n), X0[:, others]])
        rr = target - Z @ np.linalg.lstsq(Z, target, rcond=None)[0]
        tt = ((target - target.mean()) ** 2).sum()
        rj = 1 - rr @ rr / tt if tt > 0 else 1.0
        vif[name] = num(1 / (1 - rj)) if rj < 1 else None
    return {"type": "regression", "id": spec.get("id"), "method": "OLS with intercept",
        "outcome": y, "predictors": predictors, "n": n, "complete_cases_excluded": int(missing_rows.sum() + invalid_rows.sum()),
        "observation_accounting": {"input_rows": int(len(original)),
            "excluded_missing_rows": int(missing_rows.sum()), "excluded_invalid_rows": int(invalid_rows.sum()),
            "analyzed_rows": int(n)},
        "coefficients": coefficients, "r_squared": num(r2), "adjusted_r_squared": num(adj),
        "rmse": num(math.sqrt(sse / n)),
        "residual_standard_error": num(math.sqrt(sigma2)),
        "f": num(f), "f_df_model": p, "f_df_residual": df_resid, "p": num(stats.f.sf(f, p, df_resid)),
        "assumptions": {"residual_normality": normality(resid),
            "breusch_pagan": {"LM": num(bp_lm), "df": p, "p": num(stats.chi2.sf(bp_lm, p))},
            "durbin_watson_descriptive": num(np.sum(np.diff(resid) ** 2) / sse),
            "condition_number": num(np.linalg.cond(X)), "vif": vif,
            "independence": "Residual diagnostics do not establish independence or causal identification"},
        "prediction_scope": "Descriptive/associational unless design supports stronger claims"}


def contingency(df, spec):
    a, b = spec["row"], spec["column"]
    original = df[[a, b]]
    missing_rows = original.isna().any(axis=1)
    sub = original.loc[~missing_rows]
    table = pd.crosstab(sub[a], sub[b])
    if table.shape[0] < 2 or table.shape[1] < 2:
        raise ValueError("contingency table needs at least 2x2 observed categories")
    chi2, p, dof, expected = stats.chi2_contingency(table.to_numpy(), correction=False)
    n = table.to_numpy().sum()
    denom = min(table.shape[0] - 1, table.shape[1] - 1)
    v = math.sqrt(chi2 / (n * denom))
    return {"type": "contingency", "id": spec.get("id"), "row": a, "column": b,
        "n": int(n), "table": {str(i): {str(j): int(table.loc[i, j]) for j in table.columns} for i in table.index},
        "test": {"statistic": num(chi2), "df": int(dof), "p": num(p), "statistic_name": "Pearson chi-square"},
        "effect": {"name": "Cramer V", "estimate": num(v), "ci": None, "note": "CI not implemented"},
        "expected_count_min": num(expected.min()), "expected_below_5": int((expected < 5).sum()),
        "observation_accounting": {"input_rows": int(len(original)),
            "excluded_missing_rows": int(missing_rows.sum()), "analyzed_rows": int(n)},
        "warning": "Use exact/Monte Carlo or category review when expected counts are sparse"}


def make_figure(df, spec, result, outdir, seed):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    typ = result["type"]
    aid = result.get("id") or typ
    path = outdir / f"{aid}.png"
    if typ == "group_compare" and result.get("design") == "independent":
        labels = result["group_labels"]
        sub = df[[spec["group"], spec["outcome"]]].dropna()
        sub[spec["outcome"]] = pd.to_numeric(sub[spec["outcome"]], errors="coerce")
        arrays = [sub.loc[sub[spec["group"]].astype(str) == label, spec["outcome"]].dropna().to_numpy() for label in labels]
        fig, ax = plt.subplots(figsize=(7, 4.5))
        ax.boxplot(arrays, tick_labels=labels, showfliers=True)
        rng = np.random.default_rng(seed)
        for i, a in enumerate(arrays, 1):
            ax.scatter(i + rng.uniform(-0.08, 0.08, len(a)), a, s=14, alpha=0.55)
        ax.set_ylabel(spec["outcome"]); ax.set_title(f"{spec['outcome']} by {spec['group']}")
    elif typ == "correlation":
        sub = df[[spec["x"], spec["y"]]].apply(pd.to_numeric, errors="coerce").dropna()
        x, y = sub[spec["x"]].to_numpy(), sub[spec["y"]].to_numpy()
        fig, ax = plt.subplots(figsize=(6, 4.5)); ax.scatter(x, y, s=20, alpha=0.65)
        if len(x) > 1 and np.ptp(x) > 0:
            coef = np.polyfit(x, y, 1); grid = np.linspace(x.min(), x.max(), 100)
            ax.plot(grid, np.polyval(coef, grid), color="black", linewidth=1)
        ax.set_xlabel(spec["x"]); ax.set_ylabel(spec["y"]); ax.set_title(f"{result['method']} r={result['estimate']:.3f}")
    elif typ == "regression":
        cols = [spec["outcome"]] + spec["predictors"]
        sub = df[cols].apply(pd.to_numeric, errors="coerce").dropna()
        Y = sub[spec["outcome"]].to_numpy(); X0 = sub[spec["predictors"]].to_numpy()
        X = np.column_stack([np.ones(len(sub)), X0]); fitted = X @ np.linalg.lstsq(X, Y, rcond=None)[0]
        resid = Y - fitted
        fig, axes = plt.subplots(1, 2, figsize=(10, 4.2))
        axes[0].scatter(fitted, resid, s=18, alpha=0.65); axes[0].axhline(0, color="black", linewidth=1)
        axes[0].set_xlabel("Fitted"); axes[0].set_ylabel("Residual")
        stats.probplot(resid, dist="norm", plot=axes[1]); axes[1].set_title("Residual Q-Q")
    else:
        return None
    fig.tight_layout(); fig.savefig(path, dpi=160); plt.close(fig)
    return str(path)


def fmt(x):
    if x is None:
        return "NA"
    if isinstance(x, float):
        return f"{x:.6g}"
    return str(x)


def build_report(results, cleaning, provenance):
    lines = ["# 统计分析与结果解读报告", "", "本报告由 `analysis_results.json` 自动生成；数值以 JSON 为精确记录。", "",
             f"- 输入：{provenance['label']}", f"- SHA256：`{provenance['sha256']}`",
             f"- 行数：输入 {cleaning['row_count_input']}；分析基表 {cleaning['row_count_analyzable']}",
             f"- 字段单位：`{json.dumps(results.get('units', {}), ensure_ascii=False)}`",
             "- 缺失值按声明规则置为缺失；未填 0、未自动填补；IQR 异常点只标记。", ""]
    for r in results["analyses"]:
        lines += [f"## {r.get('id') or r['type']}", ""]
        if r.get("status") == "failed":
            lines += [f"未完成：{r['error']}", ""]
            continue
        if r.get("observation_accounting"):
            lines += ["观测核算：`" + json.dumps(r["observation_accounting"], ensure_ascii=False) + "`", ""]
        if r["type"] == "descriptive":
            for group, fields in r["groups"].items():
                lines += [f"分组：{group}", "", "|字段|n|原缺失|无效数值|均值|SD|中位数|Q1|Q3|均值95%CI|IQR候选异常数|", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|"]
                for col, s in fields.items():
                    lines.append(f"|{col}|{s['n']}|{s.get('missing')}|{s.get('invalid_numeric')}|{fmt(s.get('mean'))}|{fmt(s.get('sd'))}|{fmt(s.get('median'))}|{fmt(s.get('q1'))}|{fmt(s.get('q3'))}|{fmt(s.get('mean_ci'))}|{s.get('iqr_outlier_count')}|")
                lines.append("")
        elif r["type"] == "group_compare":
            lines += [f"方法：{r['method']}；设计：{r['design']}；组顺序：{r['group_labels']}。", "",
                      f"检验：`{r['test']}`", f"效应量：`{r['effect']}`"]
            if r.get("mean_difference") is not None:
                lines.append(f"均值差（第一组减第二组）={fmt(r['mean_difference'])}，95%CI={fmt(r.get('mean_difference_ci'))}。")
            lines += ["", "假设诊断：`" + json.dumps(r["assumptions"], ensure_ascii=False, default=jdefault) + "`"]
            if r.get("posthoc"):
                lines += ["", "事后比较：" + r["posthoc"]["method"], "", "|组1|组2|差值/效应|原始 p|校正 p|95%CI|", "|---|---|---:|---:|---:|---|"]
                for p in r["posthoc"]["pairs"]:
                    estimate = p.get("mean_difference", p.get("rank_biserial"))
                    adjusted = p.get("p_holm", p.get("p_adjusted"))
                    lines.append(f"|{p['group1']}|{p['group2']}|{fmt(estimate)}|{fmt(p['p_raw'])}|{fmt(adjusted)}|{fmt(p.get('ci'))}|")
            lines += ["", "解释：p 值衡量指定零模型下的不相容程度，不证明因果或实际重要性；结合效应量、区间、设计和测量单位判断。", ""]
        elif r["type"] == "correlation":
            lines += [f"{r['method']}：n={r['n']}，r={fmt(r['estimate'])}，95%CI={fmt(r['ci'])}，p={fmt(r['p'])}。",
                      f"原缺失排除 {r['missing_pairwise_excluded']} 行，非数值无效排除 {r['invalid_pairwise_excluded']} 行。相关不构成因果证据。", ""]
        elif r["type"] == "regression":
            lines += [f"OLS：n={r['n']}，R²={fmt(r['r_squared'])}，调整 R²={fmt(r['adjusted_r_squared'])}。", "",
                      "|项|估计|SE|t|p|95%CI|", "|---|---:|---:|---:|---:|---|"]
            for c in r["coefficients"]:
                lines.append(f"|{c['term']}|{fmt(c['estimate'])}|{fmt(c['std_error'])}|{fmt(c['t'])}|{fmt(c['p'])}|{fmt(c['ci'])}|")
            lines += ["", "诊断：`" + json.dumps(r["assumptions"], ensure_ascii=False, default=jdefault) + "`", ""]
        elif r["type"] == "contingency":
            lines += [f"卡方检验：`{r['test']}`；效应量：`{r['effect']}`", f"期望计数 <5 的单元格：{r['expected_below_5']}。", ""]
        if r.get("figure"):
            lines += [f"真实渲染图：`{r['figure']}`", ""]
    if results["limitations"]:
        lines += ["## 限制与不确定性", ""] + [f"- {x}" for x in results["limitations"]]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    try:
        raw, provenance = load_source(plan["source"])
        work, cleaning = clean_data(raw, plan)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    work.to_csv(outdir / "cleaned.csv", index=False, encoding="utf-8")
    (outdir / "change_log.json").write_text(json.dumps(cleaning, ensure_ascii=False, indent=2, default=jdefault), encoding="utf-8")
    alpha = float(plan.get("alpha", 0.05))
    if not 0 < alpha < 1:
        raise ValueError("alpha must be in (0,1)")
    rng = np.random.default_rng(int(plan.get("seed", 20261213)))
    specs = plan.get("analyses", [])
    if not specs:
        specs = [{"id": "descriptive", "type": "descriptive"}]
    results = {"case_id": plan.get("case_id"), "status": "success", "alpha": alpha,
               "source": provenance, "cleaning": cleaning, "units": plan.get("units", {}),
               "analyses": [], "limitations": [], "seed": int(plan.get("seed", 20261213))}
    handlers = {"descriptive": lambda s: descriptive(work, s, alpha),
                "group_compare": lambda s: group_compare(work, s, alpha, rng),
                "correlation": lambda s: correlation(work, s, alpha),
                "regression": lambda s: regression(work, s, alpha),
                "contingency": lambda s: contingency(work, s)}
    for idx, spec in enumerate(specs):
        aid = spec.get("id") or f"{spec.get('type', 'analysis')}_{idx + 1}"
        spec = dict(spec, id=aid)
        try:
            r = handlers[spec["type"]](spec)
            r["status"] = "success"
            if plan.get("figures", True) and r["type"] != "descriptive":
                try:
                    r["figure"] = make_figure(work, spec, r, outdir, results["seed"] + idx)
                except Exception as exc:
                    results["limitations"].append(f"{aid}: figure failed: {type(exc).__name__}: {exc}")
        except Exception as exc:
            r = {"id": aid, "type": spec.get("type"), "status": "failed", "error": f"{type(exc).__name__}: {exc}"}
            results["status"] = "partial"
            results["limitations"].append(f"{aid}: {r['error']}")
        results["analyses"].append(r)
    # Aggregate descriptive quality counts without double-counting overall and by-group tables.
    desc_overall = [r for r in results["analyses"] if r.get("type") == "descriptive"
                    and r.get("status") == "success" and not r.get("by")]
    if desc_overall:
        q_groups = [desc_overall[0].get("groups", {}).get("all", {})]
    else:
        q_groups = []
        for r in results["analyses"]:
            if r.get("type") == "descriptive" and r.get("status") == "success":
                q_groups.extend(r.get("groups", {}).values())
    outlier_by_col, outlier_total, invalid_total = {}, 0, 0
    for fields in q_groups:
        for col, s in (fields or {}).items():
            oc = int(s.get("iqr_outlier_count", 0) or 0)
            outlier_by_col[col] = outlier_by_col.get(col, 0) + oc
            outlier_total += oc
            invalid_total += int(s.get("invalid_numeric", 0) or 0)
    results["quality_summary"] = {
        "input_rows": int(cleaning["row_count_input"]),
        "analyzable_rows": int(cleaning["row_count_analyzable"]),
        "duplicates_removed": int(len(cleaning.get("duplicates", {}).get("dropped_source_rows", []))),
        "missing_cells_normalized": int(sum(x.get("count", 0) for x in cleaning.get("missing_normalized", []))),
        "invalid_numeric_cells": int(invalid_total),
        "outliers_flagged": int(outlier_total),
        "outliers_by_column": outlier_by_col,
        "outlier_policy": "IQR candidates flagged only; never automatically removed",
    }
    results["outlier_total"] = int(outlier_total)
    results["environment"] = {"python": platform.python_version(), "numpy": np.__version__,
                              "pandas": pd.__version__, "scipy": __import__("scipy").__version__}
    (outdir / "analysis_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2, default=jdefault, allow_nan=False), encoding="utf-8")
    (outdir / "report.md").write_text(build_report(results, cleaning, provenance), encoding="utf-8")
    run_log = {"started_note": "Timestamp records completion only; numeric results are deterministic",
               "completed_utc": datetime.now(timezone.utc).isoformat(), "plan": str(Path(args.plan)),
               "outdir": str(outdir), "status": results["status"], "seed": results["seed"],
               "environment": results["environment"]}
    (outdir / "run_log.json").write_text(json.dumps(run_log, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK status={results['status']} analyses={len(results['analyses'])} out={outdir}")
    return 0 if results["status"] == "success" else 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
