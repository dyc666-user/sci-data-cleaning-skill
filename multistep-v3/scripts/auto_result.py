#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Bind computed facts to the case output contract and write result.json.

The binder is deterministic and evidence-first: every contract field is matched
against a normalized fact index derived from analysis_results.json, figures and
artifacts; the source file and JSON pointer are recorded. Fields that cannot be
bound honestly remain null and are listed in contract_binding.json for the
agent to resolve (optionally via --values).

Usage:
  python auto_result.py --case /input/case.json --task /input/task.md \
      --output /app/output [--values /app/work/result_values.json] [--no-verify]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import sys
from pathlib import Path

from common import (SCHEMA_META, atomic_json, extract_contract, find_case_id,
                    find_contract, key_tokens, load_json, norm_key,
                    parse_contract_from_task, safe_json_value, sha256, utcnow)
from verify_outputs import verify as run_verify

PLACEHOLDER_STRINGS = {"", "todo", "tbd", "placeholder", "example", "示例", "n/a",
                       "none", "null", "?", "pending", "not_computed", "unknown"}


def fmt(x, digits=4):
    if x is None:
        return "NA"
    if isinstance(x, bool):
        return str(x)
    if isinstance(x, (int,)):
        return str(x)
    try:
        v = float(x)
        if math.isnan(v) or math.isinf(v):
            return "NA"
        return f"{v:.{digits}g}"
    except (TypeError, ValueError):
        return str(x)


def fp(parts):
    """JSON pointer string from path components."""
    out = []
    for p in parts:
        s = str(p).replace("~", "~0").replace("/", "~1")
        out.append(s)
    return "/" + "/".join(out) if out else ""


def is_placeholder(value):
    if value is None:
        return True
    if isinstance(value, str) and value.strip().lower() in PLACEHOLDER_STRINGS:
        return True
    if isinstance(value, dict) and not value:
        return True
    return False


def output_files(output, exclude_result=False):
    items = []
    skip = {"artifact_manifest.json"}
    if exclude_result:
        skip |= {"result.json"}
    for p in sorted(Path(output).rglob("*")):
        if p.is_file() and not p.is_symlink() and p.name in skip:
            continue
        if p.is_file() and not p.is_symlink():
            rel = p.relative_to(output).as_posix()
            items.append({"path": rel, "bytes": p.stat().st_size, "sha256": sha256(p)})
    return items


def artifact_entries(output):
    """Stable artifact list for embedding in result.json (hashes live in artifact_manifest.json)."""
    skip = {"result.json", "artifact_manifest.json", "pipeline_manifest.json"}
    out = []
    for p in sorted(Path(output).rglob("*")):
        if p.is_file() and not p.is_symlink():
            rel = p.relative_to(output).as_posix()
            if rel in skip:
                continue
            out.append({"path": rel, "bytes": p.stat().st_size})
    return out


def refresh_pipeline_manifest(output, case_id, status, verification_status=None):
    output = Path(output)
    exclude = {"pipeline_manifest.json", "artifact_manifest.json", "result.json",
               "verification.json", "contract_binding.json", "original_manifest.json"}
    files = []
    for p in sorted(output.rglob("*")):
        if p.is_file() and not p.is_symlink():
            rel = p.relative_to(output).as_posix()
            if rel in exclude:
                continue
            files.append({"path": rel, "bytes": p.stat().st_size, "sha256": sha256(p)})
    atomic_json(output / "pipeline_manifest.json", {
        "case_id": case_id, "status": status, "files": files,
        "note": "Pipeline artifacts covered by sha256; result.json, verification.json, "
                "contract_binding.json and original_manifest.json are checked separately.",
        "updated_utc": utcnow(),
    })
    return files


def write_artifact_manifest(output, case_id, status):
    output = Path(output)
    atomic_json(output / "artifact_manifest.json", {
        "case_id": case_id, "status": status,
        "files": output_files(output), "generated_utc": utcnow(),
    })


def mirror_contract(result, field_names):
    """Mirror contract fields under output_contract; never clobber a field of that name."""
    values = {name: result.get(name) for name in field_names}
    if "output_contract" in field_names:
        result["contract_values"] = values
    else:
        result["output_contract"] = values
    return result


class FactIndex:
    def __init__(self):
        self.items = []
        self._seen = set()

    def add(self, keys, value, source, pointer, kind="scalar", priority=0):
        if value is None:
            return
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return
        if isinstance(keys, str):
            keys = [keys]
        for key in keys:
            if not key:
                continue
            nk = norm_key(key)
            if not nk:
                continue
            dedupe = (nk, source, pointer)
            if dedupe in self._seen:
                continue
            self._seen.add(dedupe)
            self.items.append({
                "key": key, "norm": nk, "tokens": key_tokens(key),
                "value": value, "source": source, "pointer": pointer,
                "kind": kind, "priority": priority,
            })

    def lookup(self, norm):
        return [x for x in self.items if x["norm"] == norm]


def add_aliases(facts, aliases, value, source, pointer, kind="scalar", priority=0):
    seen = []
    for a in aliases:
        if a and a not in seen:
            seen.append(a)
            facts.add(a, value, source, pointer, kind=kind, priority=priority)


def col_aliases(col):
    raw = str(col)
    norm = norm_key(raw)
    base = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", raw).strip()
    toks = re.findall(r"[A-Za-z0-9]+", base)
    out = [raw, norm, norm.replace("_", " "), norm.replace("_", "")]
    if toks:
        out += [toks[0], "_".join(toks), " ".join(toks)]
        if len(toks) >= 2:
            out += ["_".join(toks[:2]), " ".join(toks[:2]), toks[-1]]
        if len(toks) >= 3:
            out += ["_".join(toks[:3]), " ".join(toks[:3])]
    return [norm_key(x) for x in out if str(x).strip()]


def build_facts(case_id, case, plan, analysis, fman, output, state, case_path, task_path,
                original_manifest):
    facts = FactIndex()
    analyses = analysis.get("analyses", [])
    cleaning = analysis.get("cleaning", {})
    qs = analysis.get("quality_summary", {})
    source = analysis.get("source", {})
    src = "analysis/analysis_results.json"
    plan_src = "pipeline_plan.json"

    # ---- core dataset / cleaning facts ------------------------------------
    input_rows = int(cleaning.get("row_count_input", qs.get("input_rows", 0)) or 0)
    clean_rows = int(cleaning.get("row_count_analyzable", qs.get("analyzable_rows", 0)) or 0)
    dups_removed = len(cleaning.get("duplicates", {}).get("dropped_source_rows", []))
    dups_found = int(cleaning.get("duplicates", {}).get("exact_duplicates_found", dups_removed))
    missing_total = int(sum(x.get("count", 0) for x in cleaning.get("missing_normalized", [])))
    missing_by_col = {x.get("column"): int(x.get("count", 0)) for x in cleaning.get("missing_normalized", [])}
    invalid_total = int(qs.get("invalid_numeric_cells", 0) or 0)
    outlier_total = int(qs.get("outliers_flagged", analysis.get("outlier_total", 0)) or 0)
    columns = [str(c) for c in plan.get("columns", [])] if plan.get("columns") else []
    # Fall back to state/source columns if the plan does not store them.
    if not columns:
        columns = [str(c) for c in (plan.get("data_columns") or [])]
    group = plan.get("group_column") or next((a.get("group") for a in analyses if a.get("type") == "group_compare"), None)
    target = plan.get("target_column") or next((a.get("outcome") for a in analyses if a.get("type") == "regression"), None)
    if not columns:
        # Try to read cleaned header.
        cp = Path(output) / "analysis" / "cleaned.csv"
        if cp.is_file():
            try:
                import pandas as pd
                columns = [str(c) for c in pd.read_csv(cp, nrows=1).columns if c != "_source_row"]
            except Exception:
                pass

    dataset = {
        "source": source.get("label") or plan.get("source", {}).get("path"),
        "source_sha256": source.get("sha256"),
        "n_rows_raw": input_rows, "n_rows_clean": clean_rows, "n_columns": len(columns),
        "column_names": columns, "group_column": group, "target_column": target,
        "numeric_columns": plan.get("numeric_columns", []),
        "categorical_columns": plan.get("categorical_columns", []),
        "alpha": analysis.get("alpha", plan.get("alpha", 0.05)),
        "units": analysis.get("units", plan.get("units", {})),
        "dedup": cleaning.get("duplicates", {}),
    }
    facts.add(["dataset", "data", "data_profile", "dataset_profile"], dataset, src, fp(["dataset"]), "object", 100)
    facts.add(["n_columns", "column_count", "num_columns", "n_fields"], len(columns), src, fp(["dataset", "n_columns"]), "integer")
    facts.add(["column_names", "columns", "variables", "fields", "data_columns"], columns, src, fp(["dataset", "column_names"]), "array")
    facts.add(["group_column", "group_variable", "grouping_variable"], group, src, fp(["dataset", "group_column"]), "string")
    facts.add(["target_column", "target_variable", "outcome_variable", "response_variable"], target, src, fp(["dataset", "target_column"]), "string")
    facts.add(["alpha", "significance_level"], analysis.get("alpha", plan.get("alpha", 0.05)), src, fp(["alpha"]), "number")

    add_aliases(facts, ["input_rows", "raw_rows", "rows_raw", "n_rows_raw", "row_count_input",
                        "n_rows", "rows", "raw_row_count", "input_row_count", "observations_raw"],
                input_rows, src, fp(["cleaning", "row_count_input"]), "integer", 100)
    add_aliases(facts, ["clean_rows", "cleaned_rows", "rows_clean", "n_rows_clean", "n_clean",
                        "row_count_analyzable", "analyzed_rows", "analysable_rows",
                        "clean_row_count", "final_rows", "n_rows_final"],
                clean_rows, src, fp(["cleaning", "row_count_analyzable"]), "integer", 100)
    add_aliases(facts, ["removed_rows", "dropped_rows", "rows_dropped", "n_dropped",
                        "rows_removed", "n_removed"],
                input_rows - clean_rows, src, fp(["cleaning", "row_count_analyzable"]), "integer")
    add_aliases(facts, ["duplicates_removed", "duplicates_dropped", "duplicate_rows_removed",
                        "n_duplicate_rows_removed", "duplicate_count_removed", "rows_deduplicated"],
                dups_removed, src, fp(["cleaning", "duplicates", "dropped_source_rows"]), "integer", 100)
    add_aliases(facts, ["duplicate_count", "duplicate_rows", "n_duplicates", "number_of_duplicates",
                        "duplicate_rows_found", "raw_duplicate_count", "exact_duplicate_rows"],
                dups_found, src, fp(["cleaning", "duplicates", "exact_duplicates_found"]), "integer", 95)
    add_aliases(facts, ["missing_total", "missing_count", "missing_cells", "n_missing",
                        "missing_values_total", "missing_values_count", "total_missing", "missing_normalized"],
                missing_total, src, fp(["cleaning", "missing_normalized"]), "integer", 100)
    facts.add(["missing_normalized", "missing_details", "missing_by_column"], cleaning.get("missing_normalized", []),
              src, fp(["cleaning", "missing_normalized"]), "array")
    facts.add(["missing_by_column_counts", "missing_by_column"], missing_by_col, src, fp(["cleaning", "missing_normalized"]), "object")
    add_aliases(facts, ["invalid_numeric_total", "invalid_numeric_count", "invalid_count", "non_numeric_count"],
                invalid_total, src, fp(["quality_summary", "invalid_numeric_cells"]), "integer")
    add_aliases(facts, ["outliers_flagged", "outlier_count", "outliers_total", "iqr_outlier_count",
                        "outlier_count_total", "flagged_outliers", "n_outliers"],
                outlier_total, src, fp(["quality_summary", "outliers_flagged"]), "integer", 100)
    facts.add(["outliers_by_column", "outlier_by_column"], qs.get("outliers_by_column", {}),
              src, fp(["quality_summary", "outliers_by_column"]), "object")
    add_aliases(facts, ["quality_summary", "quality", "data_quality", "quality_report"],
                qs, src, fp(["quality_summary"]), "object", 80)
    facts.add(["cleaning", "cleaning_report", "cleaning_log", "preprocessing", "data_cleaning"], cleaning,
              src, fp(["cleaning"]), "object", 90)
    facts.add(["change_log", "change_records", "changes", "cleaning_changes"], cleaning,
              "analysis/change_log.json", fp([]), "object", 60)
    facts.add(["sources", "source_files", "input_files", "source_provenance"],
              original_manifest.get("files", []), "original_manifest.json", fp(["files"]), "array", 80)
    facts.add(["source_path", "source_file", "data_file", "data_path", "input_file", "dataset_path"],
              (original_manifest.get("files") or [{}])[-1].get("path") if original_manifest.get("files") else None,
              "original_manifest.json", fp(["files"]), "string", 90)
    facts.add(["source_sha256", "input_sha256", "data_sha256", "source_hash"],
              source.get("sha256"), src, fp(["source", "sha256"]), "string", 90)
    facts.add(["source_label", "source_name"], source.get("label") or source.get("path"), src, fp(["source", "label"]), "string")

    # ---- analysis sections ------------------------------------------------
    analysis_core = {
        "analyses": analyses,
        "quality_summary": qs,
        "limitations": analysis.get("limitations", []),
        "environment": analysis.get("environment", {}),
        "alpha": analysis.get("alpha", plan.get("alpha", 0.05)),
        "source": source,
        "units": analysis.get("units", plan.get("units", {})),
        "status": analysis.get("status"),
    }
    facts.add(["analysis", "statistics", "statistical_results", "analysis_results", "results", "statistics_results"],
              analysis_core, src, fp([]), "object", 90)
    facts.add(["analyses", "analysis_list"], analyses, src, fp(["analyses"]), "array", 80)
    facts.add(["limitations", "analysis_limitations"], analysis.get("limitations", []), src, fp(["limitations"]), "array", 80)
    facts.add(["environment", "software_environment"], analysis.get("environment", {}), src, fp(["environment"]), "object")

    # Direct artifact paths (output-relative).
    artifact_paths = {
        "report_path": "report.md", "report": "report.md", "analysis_report": "report.md",
        "cleaned_data": "analysis/cleaned.csv", "cleaned_data_path": "analysis/cleaned.csv",
        "clean_data": "analysis/cleaned.csv", "clean_data_path": "analysis/cleaned.csv",
        "cleaned_csv": "analysis/cleaned.csv", "analysis_results": "analysis/analysis_results.json",
        "analysis_results_path": "analysis/analysis_results.json",
        "statistics_path": "analysis/analysis_results.json",
        "statistics_json": "analysis/analysis_results.json",
        "change_log_path": "analysis/change_log.json",
        "figure_manifest_path": "figures/figure_manifest.json",
        "captions_path": "figures/captions.md", "captions": "figures/captions.md",
        "pipeline_plan_path": "pipeline_plan.json", "plan_path": "pipeline_plan.json",
        "verification_path": "verification.json", "provenance_path": "pipeline_manifest.json",
        "input_inventory_path": "input_inventory.json",
    }
    for k, v in artifact_paths.items():
        facts.add([k], v, v, fp([]), "string", 100)

    # ---- descriptive facts ------------------------------------------------
    desc_results = [a for a in analyses if a.get("type") == "descriptive" and a.get("status") == "success"]
    descriptive_section = {}
    for r in desc_results:
        descriptive_section[r.get("id")] = {"groups": r.get("groups"), "by": r.get("by"),
                                            "group_counts": r.get("group_counts")}
    facts.add(["descriptive", "descriptive_statistics", "summary_statistics", "descriptive_results"],
              descriptive_section, src, fp(["analyses"]), "object", 80)
    for ri, r in enumerate(analyses):
        if r.get("type") != "descriptive" or r.get("status") != "success":
            continue
        by = r.get("by")
        if r.get("group_counts"):
            facts.add(["group_counts", "group_sizes", "counts_by_group", "group_n"], r["group_counts"],
                      src, fp(["analyses", ri, "group_counts"]), "object")
            for g, n in r["group_counts"].items():
                ga = col_aliases(g)
                add_aliases(facts, [f"n_{a}" for a in ga] + [f"group_{a}_size" for a in ga],
                            n, src, fp(["analyses", ri, "group_counts", g]), "integer")
        for gi, (gname, fields) in enumerate((r.get("groups") or {}).items()):
            for ci, (col, s) in enumerate((fields or {}).items()):
                aliases = col_aliases(col)
                ptr = fp(["analyses", ri, "groups", gname, col])
                if not by or str(gname) == "all":
                    for stat_key, stat_aliases in [
                        ("mean", ["mean", "average", "avg"]),
                        ("sd", ["sd", "std", "stdev", "standard_deviation"]),
                        ("median", ["median", "p50", "q50"]),
                        ("q1", ["q1", "p25", "quartile1", "lower_quartile"]),
                        ("q3", ["q3", "p75", "quartile3", "upper_quartile"]),
                        ("min", ["min", "minimum"]),
                        ("max", ["max", "maximum"]),
                        ("n", ["n", "count", "valid_n", "n_valid"]),
                        ("missing", ["missing", "n_missing"]),
                        ("invalid_numeric", ["invalid_numeric", "n_invalid"]),
                        ("iqr_outlier_count", ["outlier_count", "iqr_outlier_count", "n_outliers"]),
                        ("mean_ci", ["mean_ci", "ci_mean", "mean_confidence_interval"]),
                        ("skewness", ["skewness", "skew"]),
                    ]:
                        if s.get(stat_key) is None:
                            continue
                        for al in aliases:
                            for stat_alias in stat_aliases:
                                facts.add(f"{stat_alias}_{al}", s.get(stat_key), src, ptr,
                                          "array" if isinstance(s.get(stat_key), list) else "number")
                if by and str(gname) != "all":
                    ga = col_aliases(gname)
                    for stat_key, stat_aliases in [("mean", ["mean", "average", "avg"]),
                                                   ("sd", ["sd", "std", "stdev"]),
                                                   ("median", ["median"]),
                                                   ("n", ["n", "count", "valid_n"]),
                                                   ("missing", ["missing"]),
                                                   ("iqr_outlier_count", ["outlier_count", "n_outliers"])]:
                        if s.get(stat_key) is None:
                            continue
                        for al in aliases:
                            for gal in ga:
                                for sa in stat_aliases:
                                    facts.add(f"{sa}_{al}_{gal}", s.get(stat_key), src, ptr,
                                              "number" if not isinstance(s.get(stat_key), list) else "array")
                                    facts.add(f"{sa}_{gal}_{al}", s.get(stat_key), src, ptr,
                                              "number" if not isinstance(s.get(stat_key), list) else "array")
                # Group comparison also supplies group means; handled below.

    # ---- group comparison facts ------------------------------------------
    group_results = [a for a in analyses if a.get("type") == "group_compare" and a.get("status") == "success"]
    # Prioritize a target outcome if present.
    group_results.sort(key=lambda a: 0 if target and a.get("outcome") == target else 1)
    group_comp_section = {a.get("id"): a for a in group_results}
    facts.add(["group_comparison", "group_comparison_results", "group_comparisons", "group_tests",
               "group_test_results", "comparison_results", "inferential_statistics",
               "hypothesis_tests", "statistical_tests"],
              group_comp_section if group_comp_section else group_results, src, fp(["analyses"]), "object", 80)
    if group_results:
        facts.add(["group_test", "group_test_result", "primary_group_test", "main_group_test"],
                  group_results[0], src, fp(["analyses"]), "object", 90)
    for ai, a in enumerate(group_results):
        ri = analyses.index(a)
        out_aliases = col_aliases(a.get("outcome"))
        grp_aliases = col_aliases(a.get("group"))
        test = a.get("test") or {}
        method = a.get("method")
        effect = a.get("effect") or {}
        for stat_key, stat_aliases in [
            ("statistic", ["statistic", "test_statistic", "stat", "value"]),
            ("p", ["p", "p_value", "pvalue", "p_val", "significance"]),
            ("df", ["df", "dof"]),
            ("df_between", ["df_between", "df1", "df_num"]),
            ("df_within", ["df_within", "df2", "df_den"]),
        ]:
            if test.get(stat_key) is None:
                continue
            for al in out_aliases:
                for sa in stat_aliases:
                    facts.add(f"{sa}_{al}", test[stat_key], src, fp(["analyses", ri, "test", stat_key]),
                              "number", 20 if ai else 40)
        # Generic primary aliases only from the first (highest-priority) result.
        p_for_sig = test.get("p")
        significant = bool(isinstance(p_for_sig, (int, float)) and p_for_sig < float(analysis.get("alpha", 0.05)))
        for al in out_aliases:
            facts.add(f"significant_{al}", significant, src, fp(["analyses", ri, "test", "p"]), "boolean", 30)
        if ai == 0:
            for stat_key, stat_aliases in [("statistic", ["test_statistic", "statistic"]),
                                            ("p", ["p_value", "p"]),
                                            ("df", ["df", "dof"]),
                                            ("df_between", ["df_between"]),
                                            ("df_within", ["df_within"])]:
                if test.get(stat_key) is not None:
                    facts.add(stat_aliases, test[stat_key], src, fp(["analyses", ri, "test", stat_key]), "number", 95)
            facts.add(["method", "test_method", "statistical_method"], method, src,
                      fp(["analyses", ri, "method"]), "string", 85)
            facts.add(["effect_size", "effect", "effect_estimate"], effect.get("estimate"), src,
                      fp(["analyses", ri, "effect", "estimate"]), "number", 85)
            facts.add(["effect_name", "effect_size_name"], effect.get("name"), src,
                      fp(["analyses", ri, "effect", "name"]), "string")
            facts.add(["assumptions", "assumption_checks", "diagnostics"], a.get("assumptions"), src,
                      fp(["analyses", ri, "assumptions"]), "object", 80)
            facts.add(["significant", "is_significant", "statistically_significant", "significant_difference"],
                      significant, src, fp(["analyses", ri, "test", "p"]), "boolean", 90)
            facts.add(["alpha", "significance_level"], analysis.get("alpha", 0.05), src,
                      fp(["alpha"]), "number", 70)
            facts.add(["group_names", "groups_compared", "group_levels"], a.get("group_labels"), src,
                      fp(["analyses", ri, "group_labels"]), "array", 75)
            facts.add(["n_groups", "group_count", "number_of_groups"],
                      len(a.get("group_labels") or a.get("groups") or {}), src,
                      fp(["analyses", ri, "group_labels"]), "integer", 70)
            facts.add(["group_means", "means_by_group", "group_summary"],
                      {k: (v or {}).get("mean") for k, v in (a.get("groups") or {}).items()},
                      src, fp(["analyses", ri, "groups"]), "object", 80)
            facts.add(["group_summary", "group_statistics"], a.get("groups"), src,
                      fp(["analyses", ri, "groups"]), "object", 75)
        # Method-specific aliases for the primary and sensitivity tests.
        def add_test_aliases(method_name, stat_val, p_val, df1=None, df2=None, ptr_base=None, prio=30):
            if method_name == "one_way_anova":
                names = ["f_statistic", "anova_f", "f_value", "f"]
                pnames = ["anova_p", "p_anova", "f_test_p"]
            elif method_name == "welch_anova":
                names = ["welch_anova_f", "welch_f", "f_statistic"]
                pnames = ["welch_anova_p", "welch_p", "p_welch"]
            elif method_name in {"student_t", "welch_t"}:
                prefix = "student_t" if method_name == "student_t" else "welch_t"
                names = [f"{prefix}_statistic", "t_statistic", "t_value", "t"]
                pnames = [f"{prefix}_p", "t_test_p", "p_t"]
                if method_name == "student_t":
                    names += ["student_t_statistic"]
                    pnames += ["student_t_p_value"]
                else:
                    names += ["welch_t_statistic"]
                    pnames += ["welch_t_p_value"]
            elif method_name == "kruskal":
                names = ["kruskal_h", "kruskal_wallis_h", "h_statistic", "h_value", "h"]
                pnames = ["kruskal_p", "kruskal_wallis_p", "p_kruskal"]
            elif method_name == "mannwhitney":
                names = ["mannwhitney_u", "mann_whitney_u", "u_statistic", "u"]
                pnames = ["mannwhitney_p", "mann_whitney_p", "p_mannwhitney"]
            else:
                names, pnames = [], []
            for al in out_aliases:
                for nm in names:
                    facts.add(f"{nm}_{al}", stat_val, src, ptr_base or fp(["analyses", ri]), "number", prio)
                for nm in pnames:
                    facts.add(f"{nm}_{al}", p_val, src, ptr_base or fp(["analyses", ri]), "number", prio)
            # Non-outcome-specific aliases only when unique/primary.
            if ai == 0:
                for nm in names:
                    facts.add(nm, stat_val, src, ptr_base or fp(["analyses", ri]), "number", prio)
                for nm in pnames:
                    facts.add(nm, p_val, src, ptr_base or fp(["analyses", ri]), "number", prio)
                if df1 is not None:
                    facts.add(["df_between", "df1", "df_num"], df1, src, ptr_base or fp(["analyses", ri]), "number")
                if df2 is not None:
                    facts.add(["df_within", "df2", "df_den"], df2, src, ptr_base or fp(["analyses", ri]), "number")
        add_test_aliases(method, test.get("statistic"), test.get("p"), test.get("df_between"),
                         test.get("df_within"), fp(["analyses", ri, "test"]), 40 if ai == 0 else 25)
        for si, s in enumerate(a.get("sensitivity") or []):
            add_test_aliases(s.get("method"), s.get("statistic"), s.get("p"),
                             s.get("df_between"), s.get("df_within"),
                             fp(["analyses", ri, "sensitivity", si]), 35 if ai == 0 else 20)
        # Effect aliases.
        ename = str(effect.get("name", "")).lower()
        if "eta" in ename:
            for al in out_aliases:
                facts.add(f"eta_squared_{al}", effect.get("estimate"), src, fp(["analyses", ri, "effect", "estimate"]), "number")
            facts.add(["eta_squared", "eta2", "eta_sq", "eta_square"], effect.get("estimate"), src,
                      fp(["analyses", ri, "effect", "estimate"]), "number", 60 if ai == 0 else 20)
        if "hedges" in ename or "cohen" in ename:
            for al in out_aliases:
                facts.add(f"hedges_g_{al}", effect.get("estimate"), src, fp(["analyses", ri, "effect", "estimate"]), "number")
            facts.add(["hedges_g", "cohens_d", "cohen_d", "effect_size_g"], effect.get("estimate"), src,
                      fp(["analyses", ri, "effect", "estimate"]), "number", 60 if ai == 0 else 20)
        if "rank" in ename:
            facts.add(["rank_biserial", "rank_biserial_correlation"], effect.get("estimate"), src,
                      fp(["analyses", ri, "effect", "estimate"]), "number")
        for k, v in (a.get("groups") or {}).items():
            ga = col_aliases(k)
            for al in out_aliases:
                for gal in ga:
                    for nm in ["mean", "sd", "n", "median", "q1", "q3"]:
                        if v.get(nm) is not None:
                            facts.add(f"{nm}_{al}_{gal}", v.get(nm), src,
                                      fp(["analyses", ri, "groups", k]), "number", 30)
                            facts.add(f"{nm}_{gal}_{al}", v.get(nm), src,
                                      fp(["analyses", ri, "groups", k]), "number", 30)
        # Post-hoc pairs and p-values.
        posthoc = a.get("posthoc") or {}
        if posthoc:
            facts.add(["posthoc", "post_hoc", "pairwise_comparisons", "multiple_comparisons"],
                      posthoc, src, fp(["analyses", ri, "posthoc"]), "object", 70 if ai == 0 else 20)
            facts.add(["posthoc_pairs", "pairwise_results"], posthoc.get("pairs", []), src,
                      fp(["analyses", ri, "posthoc", "pairs"]), "array")
            for pi, pair in enumerate(posthoc.get("pairs", [])):
                g1, g2 = str(pair.get("group1")), str(pair.get("group2"))
                a1, a2 = col_aliases(g1), col_aliases(g2)
                for key in ("p_holm", "p_adjusted", "p_raw"):
                    if pair.get(key) is None:
                        continue
                    for x, y in [(g1, g2), (g2, g1)]:
                        for ax in col_aliases(x):
                            for ay in col_aliases(y):
                                facts.add(f"p_{ax}_vs_{ay}", pair.get(key), src,
                                          fp(["analyses", ri, "posthoc", "pairs", pi, key]), "number")
                                facts.add(f"p_{ax}_{ay}", pair.get(key), src,
                                          fp(["analyses", ri, "posthoc", "pairs", pi, key]), "number")
                                facts.add(f"posthoc_p_{ax}_{ay}", pair.get(key), src,
                                          fp(["analyses", ri, "posthoc", "pairs", pi, key]), "number")
        if a.get("mean_difference") is not None:
            for al in out_aliases:
                facts.add(f"mean_difference_{al}", a.get("mean_difference"), src,
                          fp(["analyses", ri, "mean_difference"]), "number")
            if ai == 0:
                facts.add(["mean_difference", "mean_diff", "difference"], a.get("mean_difference"), src,
                          fp(["analyses", ri, "mean_difference"]), "number", 70)
        if a.get("mean_difference_ci") is not None:
            facts.add(["mean_difference_ci", "difference_ci", "ci_difference"], a.get("mean_difference_ci"), src,
                      fp(["analyses", ri, "mean_difference_ci"]), "array", 50 if ai == 0 else 15)

    # ---- correlation facts -----------------------------------------------
    corr_results = [a for a in analyses if a.get("type") == "correlation" and a.get("status") == "success"]
    corr_section = {a.get("id"): a for a in corr_results}
    facts.add(["correlations", "correlation_results", "correlation_analysis"], corr_section,
              src, fp(["analyses"]), "object", 70)
    # Build a Pearson matrix.
    matrix = {}
    for a in corr_results:
        if a.get("method") == "pearson":
            matrix.setdefault(a.get("x"), {})[a.get("y")] = a.get("estimate")
            matrix.setdefault(a.get("y"), {})[a.get("x")] = a.get("estimate")
    if matrix:
        facts.add(["correlation_matrix", "corr_matrix", "pearson_correlation_matrix"], matrix,
                  src, fp(["analyses"]), "object", 85)
    # Target correlations sorted by strength.
    target_corrs = [a for a in corr_results if target and target in (a.get("x"), a.get("y"))]
    for ai, a in enumerate(corr_results):
        ri = analyses.index(a)
        x, y, method = a.get("x"), a.get("y"), a.get("method")
        xa, ya = col_aliases(x), col_aliases(y)
        for alx in xa:
            for aly in ya:
                for pair_x, pair_y in ((alx, aly), (aly, alx)):
                    for prefix in ["corr", "correlation", "correlation_coefficient"]:
                        facts.add(f"{prefix}_{pair_x}_{pair_y}", a.get("estimate"), src,
                                  fp(["analyses", ri, "estimate"]), "number")
                        facts.add(f"{prefix}_{pair_x}_{pair_y}_p", a.get("p"), src,
                                  fp(["analyses", ri, "p"]), "number")
                        facts.add(f"{prefix}_{pair_x}_{pair_y}_p_value", a.get("p"), src,
                                  fp(["analyses", ri, "p"]), "number")
                    facts.add(f"p_{pair_x}_{pair_y}", a.get("p"), src, fp(["analyses", ri, "p"]), "number")
                    facts.add(f"p_value_{pair_x}_{pair_y}", a.get("p"), src, fp(["analyses", ri, "p"]), "number")
                    facts.add(f"n_{pair_x}_{pair_y}", a.get("n"), src, fp(["analyses", ri, "n"]), "number")
                    if method == "pearson":
                        facts.add(f"pearson_r_{pair_x}_{pair_y}", a.get("estimate"), src, fp(["analyses", ri, "estimate"]), "number")
                    elif method == "spearman":
                        facts.add(f"spearman_rho_{pair_x}_{pair_y}", a.get("estimate"), src, fp(["analyses", ri, "estimate"]), "number")
                    # Pair-specific CI/n.
                    facts.add(f"ci_{pair_x}_{pair_y}", a.get("ci"), src, fp(["analyses", ri, "ci"]), "array")
        if ai == 0:
            facts.add(["correlation", "correlation_coefficient", "r", "corr"], a.get("estimate"), src,
                      fp(["analyses", ri, "estimate"]), "number", 80)
            facts.add(["correlation_p", "p_correlation"], a.get("p"), src, fp(["analyses", ri, "p"]), "number", 70)
            if method == "pearson":
                facts.add(["pearson_r", "pearson_correlation"], a.get("estimate"), src,
                          fp(["analyses", ri, "estimate"]), "number", 85)
            if method == "spearman":
                facts.add(["spearman_rho", "spearman_correlation", "rho"], a.get("estimate"), src,
                          fp(["analyses", ri, "estimate"]), "number", 85)
    if target_corrs:
        strongest = max(target_corrs, key=lambda a: abs(a.get("estimate") or 0))
        facts.add(["strongest_correlation", "top_correlation"], strongest, src, fp(["analyses"]), "object", 70)

    # ---- regression facts ------------------------------------------------
    reg_results = [a for a in analyses if a.get("type") == "regression" and a.get("status") == "success"]
    reg = reg_results[0] if reg_results else None
    if reg:
        ri = analyses.index(reg)
        facts.add(["regression", "regression_results", "regression_model", "ols", "ols_results",
                   "ols_regression", "linear_model", "model_results"], reg, src, fp(["analyses", ri]), "object", 90)
        for key, aliases in [
            ("r_squared", ["r_squared", "r2", "rsquared", "r_square", "rsq", "r_sq"]),
            ("adjusted_r_squared", ["adjusted_r_squared", "adj_r_squared", "adjusted_r2", "adj_r2"]),
            ("n", ["n", "n_observations", "n_samples", "sample_size"]),
            ("f", ["f_statistic", "f_value", "f", "model_f"]),
            ("p", ["f_p", "model_p", "p_f", "f_p_value", "regression_p"]),
            ("rmse", ["rmse", "root_mean_squared_error", "residual_rmse"]),
            ("residual_standard_error", ["residual_standard_error", "residual_se", "rse", "sigma"]),
        ]:
            if reg.get(key) is not None:
                for al in aliases:
                    facts.add(al, reg.get(key), src, fp(["analyses", ri, key]),
                              "number" if key != "n" else "integer", 85)
        facts.add(["predictors", "independent_variables", "features_used", "x_variables"], reg.get("predictors", []),
                  src, fp(["analyses", ri, "predictors"]), "array", 70)
        facts.add(["coefficients", "regression_coefficients", "coef_table"], reg.get("coefficients", []),
                  src, fp(["analyses", ri, "coefficients"]), "array", 80)
        for ci, c in enumerate(reg.get("coefficients", [])):
            term = str(c.get("term", ""))
            if term.lower() in {"(intercept)", "intercept", "const", "constant"}:
                ta = ["intercept", "constant", "b0"]
            else:
                ta = col_aliases(term)
            for al in ta:
                for prefix in ["coefficient", "coef", "beta", "estimate"]:
                    facts.add(f"{prefix}_{al}", c.get("estimate"), src,
                              fp(["analyses", ri, "coefficients", ci, "estimate"]), "number")
                facts.add(f"se_{al}", c.get("std_error"), src,
                          fp(["analyses", ri, "coefficients", ci, "std_error"]), "number")
                facts.add(f"p_{al}", c.get("p"), src,
                          fp(["analyses", ri, "coefficients", ci, "p"]), "number")
                facts.add(f"ci_{al}", c.get("ci"), src,
                          fp(["analyses", ri, "coefficients", ci, "ci"]), "array")
        if len(reg.get("predictors", [])) == 1:
            c = reg.get("coefficients", [{}])[-1]
            facts.add(["slope", "regression_slope"], c.get("estimate"), src,
                      fp(["analyses", ri, "coefficients", len(reg.get("coefficients", [])) - 1, "estimate"]), "number", 80)
            facts.add(["intercept"], reg.get("coefficients", [{}])[0].get("estimate"), src,
                      fp(["analyses", ri, "coefficients", 0, "estimate"]), "number", 80)
        if reg.get("assumptions"):
            facts.add(["regression_assumptions", "model_diagnostics"], reg.get("assumptions"), src,
                      fp(["analyses", ri, "assumptions"]), "object", 60)

    # ---- contingency facts ----------------------------------------------
    cont_results = [a for a in analyses if a.get("type") == "contingency" and a.get("status") == "success"]
    if cont_results:
        a = cont_results[0]
        ri = analyses.index(a)
        facts.add(["contingency", "contingency_results", "chi_square_results"], a, src, fp(["analyses", ri]), "object", 80)
        for key, aliases in [
            ("chi2", ["chi2", "chi_square", "chi_square_statistic", "chi2_statistic", "x2"]),
            ("p", ["p", "p_value", "chi2_p", "chi_square_p"]),
            ("cramers_v", ["cramers_v", "cramer_v", "cramers_v_estimate"]),
            ("dof", ["dof", "df", "degrees_of_freedom"]),
        ]:
            val = None
            if key == "chi2":
                val = (a.get("test") or {}).get("statistic")
            elif key == "p":
                val = (a.get("test") or {}).get("p")
            elif key == "cramers_v":
                val = (a.get("effect") or {}).get("estimate")
            elif key == "dof":
                val = (a.get("test") or {}).get("df")
            if val is not None:
                for al in aliases:
                    facts.add(al, val, src, fp(["analyses", ri]), "number", 80)
        facts.add(["contingency_table", "observed_table", "cross_tab"], a.get("table"), src,
                  fp(["analyses", ri, "table"]), "object", 70)

    # ---- figure facts ----------------------------------------------------
    figs = []
    for fig in (fman or {}).get("figures", []):
        if fig.get("status") != "success":
            continue
        fid = fig.get("id")
        png_rel = None
        svg_rel = None
        for fmt, info in (fig.get("files") or {}).items():
            rel = f"figures/{info.get('path')}"
            if fmt == "png":
                png_rel = rel
            elif fmt == "svg":
                svg_rel = rel
        entry = {"id": fid, "png": png_rel, "svg": svg_rel, "caption": fig.get("caption"),
                 "mapping": f"figures/{fig.get('mapping')}" if fig.get("mapping") else None}
        figs.append(entry)
        facts.add([f"figure_{norm_key(fid)}", f"figure_{norm_key(fid)}_path", f"plot_{norm_key(fid)}"],
                  png_rel or svg_rel, "figures/figure_manifest.json", fp(["figures"]), "string", 60)
        facts.add([f"figure_{norm_key(fid)}_png"], png_rel, "figures/figure_manifest.json", fp(["figures"]), "string")
        facts.add([f"figure_{norm_key(fid)}_svg"], svg_rel, "figures/figure_manifest.json", fp(["figures"]), "string")
    figure_paths = [f["png"] for f in figs if f.get("png")]
    facts.add(["figures", "figure_paths", "figure_files", "figure_list", "plots", "charts"],
              figure_paths, "figures/figure_manifest.json", fp(["figures"]), "array", 95)
    facts.add(["figure"], figure_paths[0] if figure_paths else None, "figures/figure_manifest.json",
              fp(["figures"]), "string", 90)
    facts.add(["figure_count", "n_figures", "number_of_figures"], len(figure_paths),
              "figures/figure_manifest.json", fp(["figures"]), "integer", 80)
    facts.add(["figure_manifest", "figure_metadata", "figure_details"], fman or {},
              "figures/figure_manifest.json", fp([]), "object", 70)
    facts.add(["figure_svg_paths", "svg_figures"], [f["svg"] for f in figs if f.get("svg")],
              "figures/figure_manifest.json", fp(["figures"]), "array")

    # ---- anomalies / method summary / evidence ---------------------------
    anomalies = []
    if dups_found:
        anomalies.append({"type": "duplicates", "count": dups_found,
                          "action": "removed" if dups_removed else "preserved_flagged",
                          "rows": cleaning.get("duplicates", {}).get("dropped_source_rows", []),
                          "reason": "exact duplicate rows; first occurrence retained" if dups_removed
                          else "exact duplicate rows present; task did not request removal, so they were preserved"})
    for item in cleaning.get("missing_normalized", []):
        anomalies.append({"type": "missing", "column": item.get("column"), "count": item.get("count"),
                          "action": "normalized_to_missing_not_zero",
                          "examples": item.get("examples", [])[:5]})
    for col, cnt in (qs.get("outliers_by_column") or {}).items():
        if cnt:
            anomalies.append({"type": "outlier", "column": col, "count": cnt,
                              "action": "flagged_only_not_removed", "method": "Tukey IQR 1.5x"})
    for a in analyses:
        for g in (a.get("groups") or {}).values() if isinstance(a.get("groups"), dict) else []:
            for col, s in (g or {}).items():
                if isinstance(s, dict) and s.get("invalid_numeric"):
                    anomalies.append({"type": "invalid_numeric", "column": col,
                                      "count": s.get("invalid_numeric"),
                                      "action": "excluded_from_numeric_analysis"})
                    break
    facts.add(["anomalies", "anomaly_report", "data_issues", "quality_issues"], anomalies, src,
              fp(["quality_summary"]), "array", 85)
    methods = []
    for a in analyses:
        if a.get("status") != "success":
            continue
        m = {"id": a.get("id"), "type": a.get("type")}
        for k in ("method", "outcome", "group", "x", "y", "row", "column", "design"):
            if a.get(k) is not None:
                m[k] = a.get(k)
        methods.append(m)
    facts.add(["methods", "method_summary", "analysis_methods", "analysis_plan"], methods, plan_src,
              fp(["analyses"]), "array", 80)
    return facts, dataset, cleaning, qs, anomalies, methods, group_results, corr_results, reg, reg_results, figs


def bind_fields(contract_info, facts, output, overrides=None, values_evidence=None):
    """Return (bound dict, binding report list, unresolved list)."""
    overrides = overrides or {}
    values_evidence = values_evidence or {}
    output = Path(output)
    bound, report, unresolved = {}, [], []
    field_specs = contract_info.get("fields", [])

    # Direct aliases for generic contract keys. Values are fact keys.
    direct = {
        "status": "status", "case_id": "case_id", "caseid": "case_id",
        "summary": "summary", "key_findings": "key_findings",
        "result": "analysis", "results": "analysis", "analysis": "analysis",
        "statistics": "analysis", "stats": "analysis", "statistical_results": "analysis",
        "analysis_results": "analysis", "cleaning": "cleaning", "cleaned_data": "cleaned_data",
        "report": "report_path", "report_path": "report_path", "report_file": "report_path",
        "figures": "figures", "figure_paths": "figures", "figure": "figure",
        "evidence": "evidence", "sources": "sources", "source": "sources",
        "uncertainty": "uncertainty", "limitations": "limitations", "caveats": "limitations",
        "change_records": "change_log", "change_log": "change_log", "changes": "change_log",
        "verification": "verification", "checks": "verification",
        "anomalies": "anomalies", "quality": "quality_summary", "quality_report": "quality_summary",
        "data_profile": "dataset", "dataset": "dataset", "data": "dataset",
        "methods": "methods", "method_summary": "methods",
        "cleaned_data_path": "cleaned_data", "analysis_results_path": "analysis_results_path",
        "figure_manifest": "figure_manifest", "artifact_manifest": "artifacts",
        "artifacts": "artifacts", "files": "artifacts", "output_files": "artifacts",
        "requirements_coverage": "requirements_coverage",
    }

    def type_penalty(value, expected, name):
        if not expected:
            return 0
        n = str(name).lower()
        if expected == "array":
            return 0 if isinstance(value, list) else -80
        if expected == "object":
            return 0 if isinstance(value, dict) else -80
        if expected in {"integer", "number"}:
            return 0 if isinstance(value, (int, float)) and not isinstance(value, bool) else -90
        if expected == "boolean":
            return 0 if isinstance(value, bool) else -30
        if expected == "string":
            if isinstance(value, str):
                return 5
            if isinstance(value, (int, float, bool)):
                return -5
            if isinstance(value, (list, dict)):
                # Only stringify small sections; large objects are strongly penalized.
                try:
                    return 0 if len(json.dumps(value, ensure_ascii=False)) <= 800 else -80
                except Exception:
                    return -80
        return 0

    def coerce(value, expected, name):
        if expected == "string" and not isinstance(value, str):
            if isinstance(value, (int, float, bool)):
                return str(value)
            if isinstance(value, (list, dict)):
                s = json.dumps(value, ensure_ascii=False)
                return s if len(s) <= 2000 else None
            return str(value)
        if expected == "integer" and isinstance(value, float) and value.is_integer():
            return int(value)
        if expected == "number" and isinstance(value, bool):
            return None
        if expected == "array" and isinstance(value, tuple):
            return list(value)
        return value

    for spec in field_specs:
        name = spec["name"]
        expected = spec.get("type")
        desc = str(spec.get("description") or "")
        # 1. Agent override wins if provided.
        if name in overrides:
            val = overrides[name]
            if isinstance(val, dict) and "value" in val and set(val.keys()) <= {"value", "evidence", "source", "note"}:
                ev = val.get("evidence") or "result_values.json"
                val = val.get("value")
            else:
                ev = values_evidence.get(name, "result_values.json")
            val = safe_json_value(val)
            if not is_placeholder(val):
                bound[name] = val
                report.append({"field": name, "status": "filled", "source": ev,
                               "method": "agent_override", "value_preview": preview(val)})
                continue
        # 2. Direct map.
        nk = norm_key(name)
        candidates = []
        dkey = direct.get(nk)
        if dkey:
            candidates.extend(facts.lookup(norm_key(dkey)))
        # 3. Exact normalized match.
        candidates.extend(facts.lookup(nk))
        # 4. Token/score matching.
        ptoks = set(key_tokens(name))
        for f in facts.items:
            if f["norm"] == nk:
                continue
            ftoks = set(f["tokens"])
            if not ptoks or not ftoks:
                continue
            overlap = len(ptoks & ftoks)
            if not overlap:
                continue
            jac = overlap / max(1, len(ptoks | ftoks))
            score = 28 + 62 * jac + 8 * (overlap / max(1, len(ptoks)))
            if ptoks == ftoks:
                score += 20
            if f["norm"].endswith(nk) or nk.endswith(f["norm"]):
                score += 18
            if score >= 55:
                candidates.append(f)
        # Deduplicate and score.
        best = None
        for f in candidates:
            score = 0
            if f["norm"] == nk:
                score = 200
            elif f["norm"] == norm_key(dkey or ""):
                score = 195
            else:
                ftoks, qtoks = set(f["tokens"]), set(key_tokens(name))
                jac = len(ftoks & qtoks) / max(1, len(ftoks | qtoks))
                score = 28 + 62 * jac + 8 * (len(ftoks & qtoks) / max(1, len(qtoks)))
                if ftoks == qtoks:
                    score += 20
                if f["norm"].endswith(nk) or nk.endswith(f["norm"]):
                    score += 18
            score += min(10, f["priority"] / 10.0)
            score += type_penalty(f["value"], expected, name)
            # Favor output-relative strings for path-like fields.
            if re.search(r"(path|file|artifact|report|figure|data|output)", nk):
                if isinstance(f["value"], str) and (output / f["value"]).exists():
                    score += 12
                elif isinstance(f["value"], str) and (f["value"].startswith("/") or re.match(r"^[A-Za-z]:", f["value"])):
                    score -= 6
            if best is None or score > best[0]:
                best = (score, f)
        if best and best[0] >= 60:
            val = coerce(best[1]["value"], expected, name)
            numeric_fields = {"slope", "intercept", "r_squared", "adjusted_r_squared", "p_value",
                              "test_statistic", "effect_size", "mean", "median", "sd", "count",
                              "n", "alpha", "correlation", "correlation_coefficient", "chi2",
                              "cramers_v", "outliers_flagged", "missing_count", "duplicate_count",
                              "clean_row_count", "input_row_count"}
            if (nk in numeric_fields and expected not in {"array", "object"}
                    and (not isinstance(val, (int, float)) or isinstance(val, bool))):
                val = None
            if val is not None and not is_placeholder(val):
                bound[name] = safe_json_value(val)
                report.append({
                    "field": name, "status": "filled",
                    "source": best[1]["source"], "pointer": best[1]["pointer"],
                    "method": "normalized_fact_match", "score": round(best[0], 1),
                    "value_preview": preview(val),
                })
                continue
        # 5. Artifact filename fallback for *_path/*_file.
        if re.search(r"(path|file|artifact)$", nk):
            stem = re.sub(r"(_path|_file|_artifact)$", "", nk)
            target = None
            for p in sorted(output.rglob("*")):
                if p.is_file() and p.name != "result.json" and norm_key(p.stem) == stem:
                    target = p.relative_to(output).as_posix()
                    break
            if target:
                bound[name] = target
                report.append({"field": name, "status": "filled", "source": target, "pointer": "",
                               "method": "artifact_filename_match", "value_preview": target})
                continue
        unresolved.append(name)
        report.append({
            "field": name, "status": "unresolved", "expected_type": expected,
            "description": desc or None,
            "candidates": [{"key": f["key"], "value_preview": preview(f["value"]),
                            "source": f["source"], "pointer": f["pointer"]}
                           for f in sorted(candidates, key=lambda x: -x.get("priority", 0))[:6]],
        })
    return bound, report, unresolved


def preview(value, limit=200):
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "..."
    try:
        s = json.dumps(safe_json_value(value), ensure_ascii=False)
    except Exception:
        s = str(value)
    return s if len(s) <= limit else s[:limit] + "..."


def extract_requirements(task_text, case):
    reqs = []
    v = None
    for key in ("requirements", "questions", "deliverables", "tasks"):
        v = None
        if isinstance(case, dict) and key in case:
            v = case[key]
            break
    if isinstance(v, list):
        reqs.extend(str(x) for x in v if isinstance(x, str))
    elif isinstance(v, str):
        reqs.extend([x.strip() for x in re.split(r"\n+|(?<=[。.!?;；])\s*", v) if x.strip()])
    if not reqs and isinstance(task_text, str):
        for line in task_text.splitlines():
            s = line.strip()
            if not s:
                continue
            if re.match(r"^([-*]|\d+[.)、]|（\d+）|\(\d+\))\s*", s) or s.endswith(("?", "？")):
                t = re.sub(r"^([-*]|\d+[.)、]|（\d+）|\(\d+\))\s*", "", s)
                if 8 <= len(t) <= 320:
                    reqs.append(t)
    out = []
    seen = set()
    for r in reqs:
        if r not in seen:
            seen.add(r)
            out.append(r)
        if len(out) >= 12:
            break
    return out


def requirement_coverage(requirements, plan, analyses, figures):
    types = {a.get("type") for a in analyses if a.get("status") == "success"}
    plan_types = {a.get("type") for a in plan.get("analyses", [])}
    out = []
    for text in requirements:
        low = text.lower()
        kinds = []
        if re.search(r"(clean|missing|duplicate|outlier|清洗|缺失|重复|异常|去重)", low):
            kinds.append("cleaning")
        if re.search(r"(compare|difference|group|anova|t[- ]?test|kruskal|比较|差异|组间|检验|方差分析)", low):
            kinds.append("group_compare")
        if re.search(r"(correlat|relationship|associat|相关|关联)", low):
            kinds.append("correlation")
        if re.search(r"(regress|predict|ols|linear model|回归|预测|模型)", low):
            kinds.append("regression")
        if re.search(r"(chi|contingency|crosstab|卡方|列联)", low):
            kinds.append("contingency")
        if re.search(r"(figure|plot|chart|visuali|图)", low):
            kinds.append("figures")
        if re.search(r"(report|summary|summarize|报告|总结|说明|描述)", low):
            kinds.append("report")
        evidence = []
        covered = True
        for kind in kinds:
            if kind == "cleaning":
                evidence.append("analysis/change_log.json")
            elif kind == "figures":
                if figures:
                    evidence.extend(figures[:3])
                else:
                    covered = False
            elif kind == "report":
                evidence.append("report.md")
            else:
                ids = [a.get("id") for a in analyses if a.get("type") == kind and a.get("status") == "success"]
                if ids:
                    evidence.extend([f"analysis/analysis_results.json#/{i}" for i in range(len(ids))][:5])
                else:
                    covered = False
        out.append({"requirement": text, "covered": bool(covered and (kinds or True)),
                    "matched_analysis_types": kinds, "evidence": list(dict.fromkeys(evidence))})
    return out


def make_summary(case_id, analysis, cleaning, qs, group_results, corr_results, reg, target, figures,
                 plan, language="zh"):
    zh = (language == "zh")
    findings = []
    input_rows = cleaning.get("row_count_input", 0)
    clean_rows = cleaning.get("row_count_analyzable", 0)
    dups = len(cleaning.get("duplicates", {}).get("dropped_source_rows", []))
    missing = sum(x.get("count", 0) for x in cleaning.get("missing_normalized", []))
    if zh:
        lead = f"输入 {input_rows} 行，清洗后可分析 {clean_rows} 行（删除重复 {dups} 行，缺失规范化 {missing} 个）。"
    else:
        lead = (f"Input {input_rows} rows, {clean_rows} analyzable after cleaning "
                f"({dups} duplicate rows removed, {missing} missing cells normalized).")
    # Group comparisons: target first.
    primary = next((a for a in group_results if target and a.get("outcome") == target), None)
    if primary is None and group_results:
        primary = group_results[0]
    if primary:
        p = (primary.get("test") or {}).get("p")
        stat = (primary.get("test") or {}).get("statistic")
        eff = (primary.get("effect") or {}).get("estimate")
        sig = isinstance(p, (int, float)) and p < float(analysis.get("alpha", 0.05))
        if zh:
            findings.append(
                f"{primary.get('outcome')} 在 {primary.get('group')} 各组间{'差异显著' if sig else '未达到显著差异'}"
                f"（{primary.get('method')}：统计量={fmt(stat)}，p={fmt(p)}，效应量={fmt(eff)}，n={primary.get('n_analyzed', primary.get('observation_accounting', {}).get('analyzed_rows'))}）。")
        else:
            findings.append(
                f"{primary.get('outcome')} across {primary.get('group')} groups was "
                f"{'significantly different' if sig else 'not significantly different'} "
                f"({primary.get('method')}: statistic={fmt(stat)}, p={fmt(p)}, effect={fmt(eff)}).")
        pairs = (primary.get("posthoc") or {}).get("pairs", [])
        sig_pairs = [x for x in pairs if isinstance(x.get("p_holm", x.get("p_adjusted")), (int, float)) and
                     (x.get("p_holm", x.get("p_adjusted"))) < float(analysis.get("alpha", 0.05))]
        if sig_pairs:
            top = min(sig_pairs, key=lambda x: x.get("p_holm", x.get("p_adjusted", 1)))
            pv = top.get("p_holm", top.get("p_adjusted"))
            if zh:
                findings.append(f"事后比较 {top.get('group1')} vs {top.get('group2')} 经校正后仍显著（p={fmt(pv)}）；共 {len(sig_pairs)} 对显著。")
            else:
                findings.append(f"Post-hoc {top.get('group1')} vs {top.get('group2')} remained significant after correction (p={fmt(pv)}); {len(sig_pairs)} pair(s) significant.")
    if reg:
        if zh:
            findings.append(f"OLS 模型以 {reg.get('outcome')} 为因变量（n={reg.get('n')}，R²={fmt(reg.get('r_squared'))}，调整 R²={fmt(reg.get('adjusted_r_squared'))}，预测变量={len(reg.get('predictors', []))} 个）。")
        else:
            findings.append(f"OLS model for {reg.get('outcome')} (n={reg.get('n')}, R²={fmt(reg.get('r_squared'))}, adjusted R²={fmt(reg.get('adjusted_r_squared'))}, {len(reg.get('predictors', []))} predictors).")
    if corr_results:
        if target:
            tc = [a for a in corr_results if target in (a.get("x"), a.get("y")) and a.get("method") == "pearson"]
            if tc:
                top = max(tc, key=lambda a: abs(a.get("estimate") or 0))
                other = top.get("x") if top.get("y") == target else top.get("y")
                if zh:
                    findings.append(f"与 {target} 相关性最强的是 {other}（Pearson r={fmt(top.get('estimate'))}，p={fmt(top.get('p'))}，n={top.get('n')}）；相关不等于因果。")
                else:
                    findings.append(f"Strongest Pearson correlation with {target}: {other} (r={fmt(top.get('estimate'))}, p={fmt(top.get('p'))}, n={top.get('n')}); association is not causation.")
        elif corr_results:
            top = max(corr_results, key=lambda a: abs(a.get("estimate") or 0))
            if zh:
                findings.append(f"最强相关为 {top.get('x')} 与 {top.get('y')}（{top.get('method')}: r={fmt(top.get('estimate'))}，p={fmt(top.get('p'))}）。")
            else:
                findings.append(f"Strongest correlation: {top.get('x')} vs {top.get('y')} ({top.get('method')}: r={fmt(top.get('estimate'))}, p={fmt(top.get('p'))}).")
    if zh:
        findings.append(f"已生成 {len(figures)} 幅 SVG+PNG 图、清洗表、统计 JSON、变更日志与可复算报告。")
    else:
        findings.append(f"Produced {len(figures)} SVG+PNG figure(s), cleaned data, statistics JSON, change log and a recomputable report.")
    summary = " ".join([lead] + findings)
    return summary, findings


def copy_original_snapshot(output, plan, analysis, case_path, task_path):
    output = Path(output)
    orig_dir = output / "original"
    orig_dir.mkdir(parents=True, exist_ok=True)
    entries = []
    def add_copy(src_path, label=None):
        src = Path(src_path)
        if not src.is_file():
            return
        label = label or src.name
        dest = orig_dir / label
        # Avoid clobbering an unrelated file with the same basename.
        if dest.exists() and sha256(dest) != sha256(src):
            stem, suffix = dest.stem, dest.suffix
            dest = orig_dir / f"{stem}__{sha256(src)[:8]}{suffix}"
        shutil.copy2(src, dest)
        entries.append({"path": dest.relative_to(output).as_posix(), "sha256": sha256(dest),
                        "bytes": dest.stat().st_size, "source_path": str(src),
                        "role": "read-only input snapshot"})
    add_copy(case_path, "case.json")
    add_copy(task_path, "task.md")
    source_path = plan.get("source", {}).get("path") or analysis.get("source", {}).get("path")
    if source_path:
        add_copy(source_path, f"data__{Path(source_path).name}" if Path(source_path).name in {"case.json", "task.md"} else Path(source_path).name)
    manifest = {"files": entries, "captured_utc": utcnow(),
                "note": "Byte-for-byte snapshots of the actual case/task/source read by the pipeline; original inputs are never modified."}
    atomic_json(output / "original_manifest.json", manifest)
    return manifest


def append_report_appendix(output, result, verification):
    rp = Path(output) / "report.md"
    if not rp.is_file():
        return
    text = rp.read_text(encoding="utf-8")
    marker = "\n## 交付核验摘要\n"
    if marker in text:
        text = text.split(marker)[0]
    lines = [marker.strip(), "",
             f"- 状态：`{result.get('status')}`；契约字段：{result.get('contract', {}).get('filled', 0)}/{result.get('contract', {}).get('total', 0)} 已绑定"
             + (f"；未解决：{', '.join(result.get('contract', {}).get('unresolved', []))}" if result.get('contract', {}).get('unresolved') else ""),
             f"- 独立复核：**{verification.get('status')}**（{verification.get('summary', {}).get('passed', 0)}/{verification.get('summary', {}).get('total', 0)} 项检查通过；"
             f"{verification.get('summary', {}).get('failed', 0)} 项失败）。检查包括从清洗表独立复算统计量、图件映射与哈希、报告数字回填。",
             f"- 原始输入快照与哈希：`original_manifest.json`；输入清单：`input_inventory.json`；统计事实：`analysis/analysis_results.json`。",
             f"- 机器可读核验：`verification.json`；契约字段绑定证据：`contract_binding.json`。", ""]
    if result.get("limitations"):
        lines += ["### 限制与不确定性", ""] + [f"- {x}" for x in result["limitations"]] + [""]
    rp.write_text(text.rstrip() + "\n\n" + "\n".join(lines), encoding="utf-8")


def build_result(case_path, task_path, output, values_path=None, do_verify=True):
    output = Path(output)
    case = load_json(case_path) if case_path and Path(case_path).is_file() else {}
    task_text = ""
    if task_path and Path(task_path).is_file():
        task_text = Path(task_path).read_text(encoding="utf-8-sig")
    if not task_text:
        task_text = str(case.get("task") or case.get("question") or "")
    plan_path = output / "pipeline_plan.json"
    plan = load_json(plan_path) if plan_path.is_file() else {}
    analysis_path = output / "analysis" / "analysis_results.json"
    analysis = load_json(analysis_path) if analysis_path.is_file() else {
        "case_id": find_case_id(case), "status": "failed", "analyses": [],
        "cleaning": {}, "quality_summary": {}, "source": {}, "limitations": ["analysis_results.json missing"],
    }
    fman_path = output / "figures" / "figure_manifest.json"
    fman = load_json(fman_path) if fman_path.is_file() else {"figures": [], "status": "not_available"}
    state_path = output / "pipeline_state.json"
    state = load_json(state_path) if state_path.is_file() else {}
    orig_manifest_path = output / "original_manifest.json"
    orig_manifest = load_json(orig_manifest_path) if orig_manifest_path.is_file() else {}

    case_id = find_case_id(case) if case else analysis.get("case_id") or plan.get("case_id")
    raw_contract = find_contract(case) if case else None
    if raw_contract is None:
        raw_contract = parse_contract_from_task(task_text)
    if raw_contract is None:
        raw_contract = plan.get("output_contract")
    contract_info = extract_contract(raw_contract)
    language = plan.get("language") or ("zh" if re.search(r"[\u4e00-\u9fff]", task_text) else "en")

    # Overrides and evidence.
    overrides, values_evidence = {}, {}
    if values_path and Path(values_path).is_file():
        try:
            v = load_json(values_path)
            if isinstance(v, dict):
                if isinstance(v.get("_evidence"), dict):
                    values_evidence = v.pop("_evidence")
                overrides = v
        except Exception as exc:
            print(f"WARNING: cannot read values file: {exc}", file=sys.stderr)

    # Refresh the original snapshot before fact building.
    orig_manifest = copy_original_snapshot(output, plan, analysis, case_path, task_path)
    facts, dataset, cleaning, qs, anomalies, methods, group_results, corr_results, reg, reg_results, figs = build_facts(
        case_id, case, plan, analysis, fman, output, state, case_path, task_path, orig_manifest)

    analysis_list = analysis.get("analyses", [])
    target = plan.get("target_column") or (reg.get("outcome") if reg else None)
    summary, findings = make_summary(case_id, analysis, cleaning, qs, group_results,
                                     corr_results, reg, target, figs, plan, language)
    facts.add(["summary", "abstract", "overview"], summary, "result.json", fp(["summary"]), "string", 100)
    facts.add(["key_findings", "findings", "conclusions"], findings, "result.json", fp(["key_findings"]), "array", 90)

    requirements = extract_requirements(task_text, case)
    req_cov = requirement_coverage(requirements, plan, analysis_list, [f["png"] for f in figs if f.get("png")])
    facts.add(["requirements_coverage", "requirement_coverage", "requirements"], req_cov, "result.json",
              fp(["requirements_coverage"]), "array", 80)

    # Provisional status before verification.
    pipeline_status = state.get("status") or analysis.get("status") or "failed"
    if pipeline_status == "success" and any(a.get("status") == "failed" for a in analysis_list):
        pipeline_status = "partial"
    has_product = bool(analysis_list) or bool(figs)
    prelim_status = "failed" if not has_product else ("success" if pipeline_status == "success" else "partial")
    # Honor a contract status enum if spec exists.
    status_spec = next((f for f in contract_info.get("fields", []) if norm_key(f["name"]) == "status"), None)
    def contract_status(value, spec):
        allowed = spec.get("enum") if spec else None
        if allowed:
            allowed = [str(x) for x in allowed]
            mapping = {
                "success": ["success", "complete", "completed", "answered", "ok", "passed", "done"],
                "partial": ["partial", "incomplete", "needs_review", "limited"],
                "failed": ["failed", "fail", "error", "blocked"],
            }[value]
            for cand in mapping:
                if cand in allowed:
                    return cand
            return value
        return value

    status_value = contract_status(prelim_status, status_spec)
    # Provisional placeholder verification object avoids a false "missing contract field" check.
    verification = {"status": "pending", "message": "verification is executed after provisional result.json is written",
                    "checks": [], "summary": {"total": 0, "passed": 0, "failed": 0, "skipped": 0}}
    facts.add(["verification", "checks", "verification_report"], verification, "verification.json", fp([]), "object", 95)
    facts.add(["status"], status_value, "result.json", fp(["status"]), "string", 100)
    facts.add(["case_id", "caseid", "id"], case_id, "case.json", fp(["case_id"]), "string", 100)
    # Base limitations/uncertainty are computed before binding so contract fields
    # receive the real lists rather than empty placeholders.
    limitations = []
    for x in analysis.get("limitations", []):
        if x not in limitations:
            limitations.append(x)
    for f in (fman or {}).get("limitations", []):
        if f not in limitations:
            limitations.append(f)
    if prelim_status != "success":
        limitations.append(f"Pipeline status is {pipeline_status}; see pipeline_state.json and logs/ for details.")
    uncertainty = list(limitations)
    if cleaning.get("duplicates", {}).get("dropped_source_rows"):
        uncertainty.append(f"Removed {len(cleaning['duplicates']['dropped_source_rows'])} exact duplicate row(s); first occurrence kept.")
    if qs.get("outliers_flagged"):
        uncertainty.append(f"{qs['outliers_flagged']} IQR outlier candidate(s) were flagged, not deleted.")
    if qs.get("invalid_numeric_cells"):
        uncertainty.append(f"{qs['invalid_numeric_cells']} non-numeric cell(s) were excluded from numeric analyses.")
    for a in analysis_list:
        if a.get("type") == "group_compare":
            for s in a.get("sensitivity", []) or []:
                if s.get("method") in {"welch_anova", "welch_t"}:
                    uncertainty.append(f"{a.get('id')}: primary {a.get('method')} with alternate {s.get('method')} reported for transparency (p={fmt(s.get('p'))}).")
                    break
    facts.add(["uncertainty", "uncertainties", "caveats"], uncertainty, "result.json", fp(["uncertainty"]), "array", 90)
    facts.add(["limitations", "limits"], limitations, "result.json", fp(["limitations"]), "array", 90)

    # Artifacts and evidence placeholder (filled after binding).
    art_files = artifact_entries(output)
    facts.add(["artifacts", "files", "output_files"], art_files, "artifact_manifest.json", fp(["files"]), "array", 85)
    facts.add(["evidence", "evidence_items"], orig_manifest.get("files", []), "original_manifest.json", fp(["files"]), "array", 70)

    bound, binding_report, unresolved = bind_fields(contract_info, facts, output, overrides, values_evidence)
    if unresolved:
        note = "Unresolved output_contract fields: " + ", ".join(unresolved)
        if note not in limitations:
            limitations.append(note)
        if note not in uncertainty:
            uncertainty.append(note)
    field_evidence = {}
    evidence_list = []
    for item in binding_report:
        if item["status"] == "filled":
            field_evidence[item["field"]] = {
                "source": item.get("source"), "pointer": item.get("pointer"),
                "method": item.get("method"), "value_preview": item.get("value_preview"),
            }
            evidence_list.append({"field": item["field"], "value": item.get("value_preview"),
                                  "source": item.get("source"), "pointer": item.get("pointer"),
                                  "method": item.get("method")})

    # Build the core result.
    result = {
        "case_id": case_id,
        "status": status_value,
        "status_reason": "" if prelim_status == "success" else ("partial: " + "; ".join(limitations[:4])),
        "summary": summary,
        "key_findings": findings,
        "contract": {
            "mode": contract_info.get("mode"),
            "field_names": contract_info.get("field_names", []),
            "required_field_names": contract_info.get("required_field_names", []),
            "requirements": contract_info.get("requirements", []),
            "total": len(contract_info.get("field_names", [])),
            "filled": len(bound),
            "complete": len(unresolved) == 0,
            "unresolved": unresolved,
            "schema_meta_leaked": False,
        },
        "contract_complete": len(unresolved) == 0,
        "dataset": dataset,
        "sources": orig_manifest.get("files", []),
        "cleaning": cleaning,
        "quality": qs,
        "anomalies": anomalies,
        "analysis": analyses_section(analysis),
        "analyses": analysis_list,
        "methods": methods,
        "assumptions": [{"id": a.get("id"), "type": a.get("type"), "assumptions": a.get("assumptions")}
                        for a in analysis_list if a.get("assumptions")],
        "figures": [f["png"] for f in figs if f.get("png")],
        "figure_manifest": fman,
        "artifacts": art_files,
        "evidence": evidence_list,
        "field_evidence": field_evidence,
        "verification": verification,
        "uncertainty": list(dict.fromkeys(uncertainty)),
        "limitations": list(dict.fromkeys(limitations)),
        "change_log": cleaning,
        "requirements_coverage": req_cov,
        "report_path": "report.md",
        "cleaned_data": "analysis/cleaned.csv",
        "analysis_results_path": "analysis/analysis_results.json",
        "figure_manifest_path": "figures/figure_manifest.json",
        "verification_path": "verification.json",
        "pipeline_manifest_path": "pipeline_manifest.json",
        "original_manifest_path": "original_manifest.json",
        "provenance": {
            "case_sha256": sha256(case_path) if case_path and Path(case_path).is_file() else None,
            "task_sha256": sha256(task_path) if task_path and Path(task_path).is_file() else None,
            "source_sha256": analysis.get("source", {}).get("sha256"),
            "plan_sha256": state.get("plan_sha256"),
            "pipeline_manifest": "pipeline_manifest.json",
            "original_snapshot": "original_manifest.json",
            "generated_utc": utcnow(),
        },
        "output_contract": {},
        "contract_binding": {
            "filled": len(bound), "total": len(contract_info.get("fields", [])),
            "unresolved": unresolved,
        },
    }
    # Mirror contract fields at root.
    for name, val in bound.items():
        result[name] = val
    mirror_contract(result, contract_info.get("field_names", []))

    # Write contract_binding report (candidates for unresolved fields).
    binding_doc = {
        "case_id": case_id, "contract_mode": contract_info.get("mode"),
        "fields": binding_report, "unresolved": unresolved,
        "total": len(contract_info.get("fields", [])), "filled": len(bound),
        "note": "Each filled field records source file + JSON pointer; unresolved fields list candidate facts for manual resolution via --values.",
        "generated_utc": utcnow(),
    }
    atomic_json(output / "contract_binding.json", binding_doc)

    # Write provisional result for verification, refresh manifest first.
    atomic_json(output / "result.json", result)
    refresh_pipeline_manifest(output, case_id, prelim_status)
    if do_verify:
        verification = run_verify(output, case_path, plan_path if plan_path.is_file() else None, write=True)
        field_names = contract_info.get("field_names", [])
        # Update result with verification.
        result["verification"] = verification
        result["verification_summary"] = verification.get("summary", {})
        if verification.get("status") != "pass":
            failed_ids = [c["id"] for c in verification.get("checks", []) if c.get("status") == "fail"][:8]
            note = "Independent verification reported failures: " + ", ".join(failed_ids)
            if note not in limitations:
                limitations.append(note)
            if note not in uncertainty:
                uncertainty.append(note)
        for name in field_names:
            if norm_key(name) in {"verification", "verifications", "checks", "verification_report"}:
                result[name] = verification
        # Final status by validation.
        pipeline_ok = pipeline_status == "success"
        analysis_ok = not any(a.get("status") == "failed" for a in analysis_list)
        verify_ok = verification.get("status") == "pass"
        contract_ok = len(unresolved) == 0
        if not has_product:
            final = "failed"
        elif pipeline_ok and analysis_ok and verify_ok and contract_ok:
            final = "success"
        else:
            final = "partial"
        final_status = contract_status(final, status_spec)
        result["status"] = final_status
        reason_bits = []
        if unresolved:
            reason_bits.append("unresolved contract fields: " + ", ".join(unresolved))
        if verification.get("status") != "pass":
            reason_bits.append("verification failed: " + ", ".join(
                c["id"] for c in verification.get("checks", []) if c.get("status") == "fail"
            )[:6])
        if any(a.get("status") == "failed" for a in analysis_list):
            reason_bits.append("analysis failed: " + ", ".join(
                a.get("id", "?") for a in analysis_list if a.get("status") == "failed"))
        if not pipeline_ok:
            reason_bits.append(f"pipeline status: {pipeline_status}")
        result["status_reason"] = "" if final == "success" else ("partial: " + "; ".join(reason_bits or ["see limitations"]))
        result["limitations"] = list(dict.fromkeys(limitations))
        result["uncertainty"] = list(dict.fromkeys(uncertainty))
        result["artifact_note"] = "artifact_manifest.json contains final hashes including result.json"
        for name in field_names:
            nk = norm_key(name)
            if nk == "status":
                result[name] = result["status"]
            elif nk in {"limitations", "limits"}:
                result[name] = result["limitations"]
            elif nk in {"uncertainty", "uncertainties", "caveats"}:
                result[name] = result["uncertainty"]
            elif nk in {"evidence", "evidence_items"}:
                result[name] = evidence_list
            elif nk in {"artifacts", "files", "output_files"}:
                result[name] = artifact_entries(output)
        result["contract_complete"] = contract_ok
        result["contract"]["complete"] = contract_ok
        result["contract"]["filled"] = len(bound)
        result["contract"]["unresolved"] = unresolved
        result["contract_binding"] = {"filled": len(bound), "total": len(contract_info.get("fields", [])),
                                      "unresolved": unresolved}
        # Append verification appendix and refresh manifests.
        append_report_appendix(output, result, verification)
        # Rebuild output_contract mirror after final field updates.
        mirror_contract(result, field_names)
        atomic_json(output / "result.json", result)
        refresh_pipeline_manifest(output, case_id, final)
        write_artifact_manifest(output, case_id, final)
        # Rewrite verification.json? The verification doc remains valid; it does not depend on appendix.
    else:
        write_artifact_manifest(output, case_id, prelim_status)

    return result, binding_doc, verification


def analyses_section(analysis):
    return {
        "analyses": analysis.get("analyses", []),
        "quality_summary": analysis.get("quality_summary", {}),
        "limitations": analysis.get("limitations", []),
        "environment": analysis.get("environment", {}),
        "alpha": analysis.get("alpha"),
        "source": analysis.get("source", {}),
        "units": analysis.get("units", {}),
        "status": analysis.get("status"),
    }


def main():
    ap = argparse.ArgumentParser(description="Bind computed facts to output_contract and build result.json.")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--task", default="/input/task.md")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--values", default=None)
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    try:
        result, binding, verification = build_result(
            args.case, args.task, args.output, args.values, do_verify=not args.no_verify)
    except Exception as exc:
        print(f"ERROR: auto_result failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if not args.quiet:
        print(json.dumps({
            "status": result.get("status"),
            "contract": result.get("contract", {}).get("filled"),
            "contract_total": result.get("contract", {}).get("total"),
            "unresolved": result.get("contract", {}).get("unresolved", []),
            "verification": (result.get("verification") or {}).get("status"),
            "verification_summary": (result.get("verification") or {}).get("summary"),
            "summary": result.get("summary"),
        }, ensure_ascii=False, indent=2))
    return 0 if result.get("status") in {"success", "partial", "complete", "answered", "ok", "passed"} else 2


if __name__ == "__main__":
    sys.exit(main())
