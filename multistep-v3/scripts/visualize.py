#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plan-driven scientific visualization with editable SVG and real raster previews.

Input is never modified. See references/plan-schema.md. Each figure produces SVG,
PNG (and optional PDF/TIFF), per-panel plot data, an encoding map, caption/alt text,
and source provenance. Exit 0 complete; 1 plan/input error; 3 partial; 2 all failed.
"""
import argparse
import hashlib
import json
import math
import platform
import re
import sqlite3
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

PALETTE = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#7F3C8D", "#A6761D", "#4B4B4B", "#56B4E9"]
MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*"]
LINESTYLES = ["-", "--", "-.", ":", (0, (5, 1)), (0, (3, 1, 1, 1)), (0, (1, 1)), (0, (7, 2))]
HATCHES = ["", "//", "xx", "..", "\\\\", "++", "--", "oo"]
FONT_CANDIDATES = ["Noto Sans CJK SC", "Source Han Sans SC", "Microsoft YaHei", "SimHei",
                   "Arial Unicode MS", "Noto Sans SC", "DejaVu Sans"]


def num(x):
    try:
        v = float(x)
        return v if np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def jdefault(x):
    if isinstance(x, np.integer):
        return int(x)
    if isinstance(x, np.floating):
        return float(x) if np.isfinite(x) else None
    if isinstance(x, (np.bool_,)):
        return bool(x)
    if isinstance(x, pd.Timestamp):
        return x.isoformat()
    raise TypeError(type(x).__name__)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def quote_ident(x):
    return '"' + str(x).replace('"', '""') + '"'


def load_source(spec):
    from table_io import read_source
    return read_source(spec)


def clean_data(df, plan):
    work = df.copy()
    base = int(plan.get("source_row_base", 2))
    work.insert(0, "_source_row", np.arange(base, base + len(work)))
    log = {"row_count_input": len(work), "missing_normalized": [],
           "duplicates": {"action": "none", "dropped_source_rows": []},
           "outlier_policy": "No automatic outlier deletion"}
    global_missing = {str(x).strip() for x in plan.get("missing_values", [])}
    per_col = plan.get("column_missing_values", {})
    for col in work.columns[1:]:
        vals = work[col]
        stripped = vals.astype(str).str.strip()
        codes = global_missing | {str(x).strip() for x in per_col.get(col, [])}
        mask = vals.isna() | stripped.eq("") | stripped.isin(codes)
        if mask.any():
            log["missing_normalized"].append({"column": col, "count": int(mask.sum()),
                "examples": [{"source_row": int(r), "raw": None if pd.isna(v) else str(v)}
                             for r, v in zip(work.loc[mask, "_source_row"], vals[mask])][:50]})
            work.loc[mask, col] = pd.NA
    dedup = plan.get("dedup", {})
    action = dedup.get("action", "none")
    try:
        raw_norm = work[list(work.columns[1:])].astype(str).apply(lambda c: c.str.strip().str.lower())
        exact_found = int(raw_norm.duplicated(keep="first").sum())
    except Exception:
        exact_found = 0
    log["duplicates"]["exact_duplicates_found"] = exact_found
    if action != "none":
        keys = dedup.get("keys", [])
        use = list(work.columns[1:]) if action == "exact" else keys
        if not use or any(c not in work for c in use):
            raise ValueError("invalid dedup columns")
        normalized = work[use].astype(str).apply(lambda c: c.str.strip().str.lower())
        dup = normalized.duplicated(keep="first")
        log["duplicates"] = {"action": action, "keys": use, "keep": "first",
                             "exact_duplicates_found": int(dup.sum()),
                             "dropped_source_rows": work.loc[dup, "_source_row"].astype(int).tolist()}
        work = work.loc[~dup].copy()
    log["row_count_analyzable"] = len(work)
    return work, log


def axis_label(column, units, override=None):
    if override:
        return override
    unit = units.get(column)
    return f"{column} ({unit})" if unit else str(column)


def choose_font(requested="auto", needs_cjk=False):
    available = {f.name for f in font_manager.fontManager.ttflist}
    if requested and requested != "auto":
        if requested not in available:
            raise ValueError(f"requested font not installed: {requested}")
        return requested
    if not needs_cjk and "DejaVu Sans" in available:
        return "DejaVu Sans"
    for name in FONT_CANDIDATES:
        if name in available:
            return name
    return "sans-serif"


def group_values(df, column):
    return sorted(df[column].dropna().astype(str).unique().tolist())


def save_plot_data(df, plot_dir, figure_id, panel_id):
    plot_dir.mkdir(parents=True, exist_ok=True)
    path = plot_dir / f"{figure_id}__{panel_id}.csv"
    df.to_csv(path, index=False, encoding="utf-8")
    return f"plot_data/{figure_id}__{panel_id}.csv"


def apply_panel_filter(df, panel):
    where = panel.get("where", {})
    if not isinstance(where, dict):
        raise ValueError("panel where must be an object of column -> allowed values")
    work = df
    excluded = []
    for column, allowed in where.items():
        if column not in work or not isinstance(allowed, list) or not allowed:
            raise ValueError(f"panel filter for {column} requires a nonempty allowed-value list")
        mask = work[column].astype(str).isin([str(x) for x in allowed])
        excluded += work.loc[~mask, "_source_row"].astype(int).tolist()
        work = work.loc[mask].copy()
    return work, sorted(set(excluded))


def apply_log_rules(df, panel):
    work = df.copy()
    excluded = []
    for axis in ("x", "y"):
        col = panel.get(axis)
        scale = panel.get(f"{axis}_scale", "linear")
        if scale not in {"linear", "log"}:
            raise ValueError("only linear/log scales are supported")
        if scale == "log" and col:
            values = pd.to_numeric(work[col], errors="coerce")
            bad = values.notna() & (values <= 0)
            if bad.any():
                if panel.get("nonpositive") != "exclude":
                    raise ValueError(f"{axis} log scale has nonpositive values; set nonpositive=exclude explicitly")
                excluded += work.loc[bad, "_source_row"].astype(int).tolist()
                work = work.loc[~bad].copy()
    return work, sorted(set(excluded))


def aggregate_categories(df, x, y, aggregation, error, order=None):
    sub = df[[x, y, "_source_row"]].dropna(subset=[x]).copy()
    sub[y] = pd.to_numeric(sub[y], errors="coerce")
    sub = sub.dropna(subset=[y])
    rows = []
    for category, part in sub.groupby(x, sort=True):
        a = part[y].to_numpy(dtype=float)
        n = len(a)
        mean = np.mean(a)
        sd = np.std(a, ddof=1) if n > 1 else np.nan
        se = sd / math.sqrt(n) if n > 1 else np.nan
        ci_half = stats.t.ppf(0.975, n - 1) * se if n > 1 else np.nan
        value = {"mean": mean, "median": np.median(a), "sum": np.sum(a), "count": n}[aggregation]
        err = {"none": 0.0, "sd": sd, "se": se, "ci95": ci_half}[error]
        rows.append({x: str(category), "value": value, "n": n, "sd": sd, "se": se,
                     "ci95_low": mean - ci_half if n > 1 else np.nan,
                     "ci95_high": mean + ci_half if n > 1 else np.nan,
                     "error_value": err, "source_rows": ";".join(map(str, part["_source_row"].astype(int)))})
    out = pd.DataFrame(rows)
    if order:
        if set(order) != set(out[x]):
            raise ValueError("category_order must contain every observed category exactly once")
        out = out.set_index(x).loc[order].reset_index()
    return out, sub


def resolve_auto_significance(panel, outdir):
    """Fill panel['significance']='auto' from same-source group_compare post-hoc results."""
    sig = panel.get("significance")
    if sig != "auto":
        if isinstance(sig, str):
            panel = dict(panel, significance=[])
        return panel
    rel = panel.get("significance_from") or "analysis/analysis_results.json"
    candidates = [outdir.parent / rel, Path.cwd() / rel, outdir / rel]
    path = next((p for p in candidates if p.is_file()), None)
    if path is None:
        panel = dict(panel, significance=[])
        return panel
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        panel = dict(panel, significance=[])
        return panel
    outcome, group = panel.get("y"), panel.get("x")
    where_groups = None
    if isinstance(panel.get("where"), dict) and group in panel["where"]:
        where_groups = {str(x) for x in panel["where"][group]}
    best = None
    for a in doc.get("analyses", []):
        if a.get("type") != "group_compare" or a.get("status") != "success":
            continue
        if a.get("outcome") != outcome or a.get("group") != group:
            continue
        pairs = (a.get("posthoc") or {}).get("pairs", [])
        if not pairs:
            continue
        if where_groups is not None and not all(
                str(p.get("group1")) in where_groups and str(p.get("group2")) in where_groups for p in pairs):
            continue
        best = (a, pairs)
        break
    annotations = []
    if best:
        a, pairs = best
        method = (a.get("posthoc") or {}).get("method") or a.get("method")
        for p in pairs:
            pv = p.get("p_holm", p.get("p_adjusted", p.get("p_raw")))
            if not isinstance(pv, (int, float)) or not 0 <= pv <= 1:
                continue
            annotations.append({
                "x1": str(p.get("group1")), "x2": str(p.get("group2")),
                "p": float(pv), "label": f"p={pv:.3g}", "method": method,
                "evidence": "analysis/analysis_results.json",
                "analysis_id": a.get("id"),
            })
    panel = dict(panel, significance=annotations)
    return panel


def add_significance(ax, panel, xpos):
    annotations = panel.get("significance", [])
    if not annotations:
        return
    ymin, ymax = ax.get_ylim()
    span = ymax - ymin
    if span <= 0:
        return
    for i, ann in enumerate(annotations):
        if ann["x1"] not in xpos or ann["x2"] not in xpos:
            raise ValueError("significance annotation category absent")
        p = ann.get("p")
        if not isinstance(p, (int, float)) or not 0 <= p <= 1:
            raise ValueError("significance annotation requires valid numeric p")
        if not ann.get("evidence") or not ann.get("method") or not ann.get("label"):
            raise ValueError("significance annotation requires evidence, method and label")
        y = ymax + span * (0.05 + 0.10 * i)
        x1, x2 = xpos[ann["x1"]], xpos[ann["x2"]]
        ax.plot([x1, x1, x2, x2], [y, y + span * 0.02, y + span * 0.02, y], color="black", linewidth=0.8, clip_on=False)
        ax.text((x1 + x2) / 2, y + span * 0.025, ann["label"], ha="center", va="bottom", fontsize=8)
    ax.set_ylim(ymin, ymax + span * (0.08 + 0.10 * len(annotations)))


def draw_panel(ax, panel, df, units, figure_id, plot_dir, seed):
    typ = panel["type"]
    pid = panel["id"]
    work, filter_excluded = apply_panel_filter(df, panel)
    n_before_filter = len(df)
    work, log_excluded = apply_log_rules(work, panel)
    if typ == "bar" and (panel.get("x_scale") == "log" or panel.get("y_scale") == "log"):
        raise ValueError("bar charts use a zero baseline and do not support log axes")
    ax.set_xscale(panel.get("x_scale", "linear"))
    ax.set_yscale(panel.get("y_scale", "linear"))
    mapping = {"id": pid, "label": panel.get("label"), "type": typ,
               "source_columns": [], "x_scale": panel.get("x_scale", "linear"),
               "y_scale": panel.get("y_scale", "linear"), "log_excluded_source_rows": log_excluded,
               "filter": panel.get("where", {}), "n_before_filter": n_before_filter,
               "n_after_filter": len(work), "filter_excluded_source_rows": filter_excluded,
               "significance": panel.get("significance", [])}
    rng = np.random.default_rng(seed)
    if typ == "scatter":
        x, y, color = panel["x"], panel["y"], panel.get("color")
        mapping["source_columns"] = [x, y] + ([color] if color else [])
        sub = work[[x, y, "_source_row"] + ([color] if color else [])].copy()
        sub[x] = pd.to_numeric(sub[x], errors="coerce"); sub[y] = pd.to_numeric(sub[y], errors="coerce")
        sub = sub.dropna(subset=[x, y])
        groups = group_values(sub, color) if color else [None]
        if len(groups) > len(PALETTE):
            raise ValueError("too many color categories; use faceting or an explicit aggregated encoding")
        pieces = []
        for i, group in enumerate(groups):
            part = sub if group is None else sub[sub[color].astype(str) == group]
            label = str(group) if group is not None else panel.get("series_label", "observations")
            ax.scatter(part[x], part[y], s=22, alpha=0.72, color=PALETTE[i], marker=MARKERS[i],
                       edgecolors="white", linewidths=0.25, label=label)
            p = part.copy(); p["series"] = label; p["color"] = PALETTE[i]; p["marker"] = MARKERS[i]
            pieces.append(p)
        plot = pd.concat(pieces) if pieces else sub
        mapping.update({"n": len(sub), "encoding": {"x": "position", "y": "position", "group": "color + marker"},
                        "palette": PALETTE[:len(groups)], "markers": MARKERS[:len(groups)]})
        if panel.get("fit_line") and len(sub) >= 3 and np.ptp(sub[x].to_numpy(dtype=float)) > 0:
            xv = sub[x].to_numpy(dtype=float)
            yv = sub[y].to_numpy(dtype=float)
            lr = stats.linregress(xv, yv)
            grid = np.linspace(float(np.min(xv)), float(np.max(xv)), 100)
            ax.plot(grid, lr.intercept + lr.slope * grid, color="black", linewidth=1.2,
                    linestyle="--", label="OLS fit")
            mapping["fit"] = {"n": int(len(sub)), "slope": float(lr.slope), "intercept": float(lr.intercept),
                              "r": float(lr.rvalue), "p": float(lr.pvalue), "stderr": float(lr.stderr),
                              "method": "ordinary least squares on plotted complete pairs"}
        if color and len(groups) > 1:
            ax.legend(frameon=False, fontsize=7)
    elif typ == "line":
        x, y, color = panel["x"], panel["y"], panel.get("color")
        mapping["source_columns"] = [x, y] + ([color] if color else [])
        sub = work[[x, y, "_source_row"] + ([color] if color else [])].copy()
        sub[x] = pd.to_datetime(sub[x], errors="coerce") if panel.get("x_type") == "datetime" else pd.to_numeric(sub[x], errors="coerce")
        sub[y] = pd.to_numeric(sub[y], errors="coerce")
        sub = sub.dropna(subset=[x])
        groups = group_values(sub, color) if color else [None]
        if len(groups) > len(PALETTE):
            raise ValueError("too many line categories")
        pieces = []
        for i, group in enumerate(groups):
            part = sub if group is None else sub[sub[color].astype(str) == group]
            part = part.sort_values(x)
            label = str(group) if group is not None else panel.get("series_label", "series")
            ax.plot(part[x], part[y], color=PALETTE[i], linestyle=LINESTYLES[i], marker=MARKERS[i],
                    markersize=3.5, linewidth=1.2, label=label)
            p = part.copy(); p["series"] = label; p["color"] = PALETTE[i]; p["linestyle"] = str(LINESTYLES[i])
            pieces.append(p)
        plot = pd.concat(pieces) if pieces else sub
        mapping.update({"n": len(sub), "missing_y": int(sub[y].isna().sum()),
                        "encoding": {"x": "ordered position", "y": "position", "group": "color + linestyle + marker"},
                        "missing_policy": "NaN gaps are preserved; no interpolation", "palette": PALETTE[:len(groups)]})
        if color and len(groups) > 1:
            ax.legend(frameon=False, fontsize=7)
    elif typ in {"bar", "box"}:
        x, y = panel["x"], panel["y"]
        mapping["source_columns"] = [x, y]
        if typ == "bar":
            aggregation = panel.get("aggregation", "mean")
            error = panel.get("error", "none")
            agg, raw = aggregate_categories(work, x, y, aggregation, error, panel.get("category_order"))
            labels = agg[x].tolist(); positions = np.arange(len(labels))
            for i, row in agg.iterrows():
                ax.bar(positions[i], row["value"], width=0.72, color=PALETTE[i % len(PALETTE)],
                       hatch=HATCHES[i % len(HATCHES)], edgecolor="black", linewidth=0.5,
                       yerr=row["error_value"] if error != "none" and np.isfinite(row["error_value"]) else None,
                       capsize=3, label=str(row[x]))
            if panel.get("raw_points", True):
                for i, label in enumerate(labels):
                    vals = raw.loc[raw[x].astype(str) == label, y].to_numpy(dtype=float)
                    ax.scatter(positions[i] + rng.uniform(-0.12, 0.12, len(vals)), vals,
                               color="black", s=9, alpha=0.5, zorder=3)
            ax.axhline(0, color="black", linewidth=0.6)
            ax.set_xticks(positions, labels)
            add_significance(ax, panel, {label: i for i, label in enumerate(labels)})
            plot = agg
            mapping.update({"n_per_category": {str(r[x]): int(r["n"]) for _, r in agg.iterrows()},
                            "aggregation": aggregation, "error_definition": error,
                            "error_meaning": {"none": "none", "sd": "sample SD", "se": "sample SD/sqrt(n)",
                                              "ci95": "two-sided 95% t CI of mean"}[error],
                            "baseline": "zero", "category_order": labels, "raw_points": panel.get("raw_points", True),
                            "palette": PALETTE[:len(labels)], "hatches": HATCHES[:len(labels)]})
            if len(labels) > 1:
                ax.legend(frameon=False, fontsize=7)
        else:
            sub = work[[x, y, "_source_row"]].dropna(subset=[x]).copy()
            sub[y] = pd.to_numeric(sub[y], errors="coerce"); sub = sub.dropna(subset=[y])
            labels = group_values(sub, x)
            if len(labels) > len(PALETTE):
                raise ValueError("too many boxplot categories")
            arrays = [sub.loc[sub[x].astype(str) == label, y].to_numpy(dtype=float) for label in labels]
            ax.boxplot(arrays, tick_labels=labels, showfliers=True)
            for i, label in enumerate(labels, 1):
                vals = arrays[i - 1]
                ax.scatter(i + rng.uniform(-0.09, 0.09, len(vals)), vals, s=11, alpha=0.55,
                           color=PALETTE[i - 1], marker=MARKERS[i - 1])
            add_significance(ax, panel, {label: i + 1 for i, label in enumerate(labels)})
            ax.set_xticks(range(1, len(labels) + 1),
                          [f"{label}\nn={len(a)}" for label, a in zip(labels, arrays)])
            plot = sub
            mapping.update({"n_per_category": {label: len(a) for label, a in zip(labels, arrays)},
                            "encoding": {"distribution": "box + all raw points", "group": "position + color + marker"},
                            "outliers": "Matplotlib showfliers=True; no deletion", "palette": PALETTE[:len(labels)]})
    elif typ == "hist":
        x, color = panel["x"], panel.get("color")
        mapping["source_columns"] = [x] + ([color] if color else [])
        sub = work[[x, "_source_row"] + ([color] if color else [])].copy()
        sub[x] = pd.to_numeric(sub[x], errors="coerce"); sub = sub.dropna(subset=[x])
        if sub.empty:
            raise ValueError("histogram has no numeric observations")
        bins = panel.get("bins", 10)
        if not isinstance(bins, int) or bins < 1:
            raise ValueError("bins must be a positive integer in this implementation")
        edges = np.histogram_bin_edges(sub[x], bins=bins)
        groups = group_values(sub, color) if color else [None]
        if len(groups) > len(PALETTE):
            raise ValueError("too many histogram groups")
        pieces = []
        mapping["bins"] = {"count": bins, "edges": edges.tolist(), "density": bool(panel.get("density", False)), "groups": {}}
        for i, group in enumerate(groups):
            part = sub if group is None else sub[sub[color].astype(str) == group]
            label = str(group) if group is not None else panel.get("series_label", "observations")
            counts, _ = np.histogram(part[x], bins=edges, density=bool(panel.get("density", False)))
            ax.hist(part[x], bins=edges, density=bool(panel.get("density", False)), histtype="stepfilled",
                    alpha=0.28, color=PALETTE[i], label=label, edgecolor=PALETTE[i], linewidth=1.2,
                    linestyle=LINESTYLES[i])
            mapping["bins"]["groups"][label] = counts.tolist()
            p = part.copy(); p["series"] = label
            p["bin_left"] = pd.cut(part[x], bins=edges, include_lowest=True).apply(lambda v: v.left).astype(str)
            p["bin_right"] = pd.cut(part[x], bins=edges, include_lowest=True).apply(lambda v: v.right).astype(str)
            pieces.append(p)
        plot = pd.concat(pieces) if pieces else sub
        mapping.update({"n": len(sub), "encoding": {"x": "declared bins", "y": "density" if panel.get("density") else "count"}})
        if color:
            ax.legend(frameon=False, fontsize=7)
    elif typ == "correlation":
        cols = panel["columns"]
        method = panel.get("method", "pearson")
        numeric = work[cols].apply(pd.to_numeric, errors="coerce")
        corr = numeric.corr(method=method)
        im = ax.imshow(corr.to_numpy(), vmin=-1, vmax=1, cmap="RdBu_r", interpolation="nearest")
        ax.set_xticks(range(len(cols)), cols, rotation=45, ha="right", fontsize=7)
        ax.set_yticks(range(len(cols)), cols, fontsize=7)
        cb = ax.figure.colorbar(im, ax=ax, shrink=0.85)
        cb.set_label(f"{method.title()} correlation")
        if len(cols) <= 12:
            for i in range(len(cols)):
                for j in range(len(cols)):
                    value = corr.iloc[i, j]
                    ax.text(j, i, "" if pd.isna(value) else f"{value:.2f}", ha="center", va="center", fontsize=6,
                            color="white" if pd.notna(value) and abs(value) > 0.55 else "black")
        records = []
        for i, c1 in enumerate(cols):
            for j, c2 in enumerate(cols):
                records.append({"variable_1": c1, "variable_2": c2, "correlation": corr.iloc[i, j],
                                "n_pairwise": int(numeric[[c1, c2]].dropna().shape[0])})
        plot = pd.DataFrame(records)
        mapping.update({"source_columns": cols, "method": method, "color_scale": {"vmin": -1, "vcenter": 0, "vmax": 1, "cmap": "RdBu_r"},
                        "n": len(work), "encoding": {"correlation": "color + numeric annotation when <=12 variables"}})
    else:
        raise ValueError(f"unsupported panel type {typ}")
    if typ != "correlation":
        ax.set_xlabel(axis_label(panel["x"], units, panel.get("xlabel")))
        ylabel = panel.get("ylabel")
        if ylabel is None and typ == "hist":
            ylabel = "Density" if panel.get("density") else "Count"
        ax.set_ylabel(axis_label(panel.get("y", panel.get("x")), units, ylabel))
        ax.grid(axis="y", color="#DDDDDD", linewidth=0.5, alpha=0.7)
        ax.set_axisbelow(True)
    if panel.get("title"):
        ax.set_title(panel["title"], fontsize=9)
    if panel.get("label"):
        ax.text(-0.16, 1.06, panel["label"], transform=ax.transAxes, fontweight="bold", fontsize=10, va="top")
    mapping["plot_data"] = save_plot_data(plot, plot_dir, figure_id, pid)
    return mapping


def panel_caption(m):
    typ = m["type"]
    text = f"({m.get('label') or m['id']}) {typ}；字段：{', '.join(m['source_columns'])}。"
    if m.get("n") is not None:
        text += f" 观测数 n={m['n']}。"
    if m.get("n_per_category"):
        text += " 各类别 n=" + json.dumps(m["n_per_category"], ensure_ascii=False) + "。"
    if typ == "bar":
        text += f" 柱为 {m['aggregation']}；误差线为 {m['error_meaning']}；基线为 0。"
    if typ == "line":
        text += " 缺失观测保留为断点，不插值连接。"
    if typ == "hist":
        text += f" 固定 {m['bins']['count']} 个箱，边界记录于映射文件。"
    if typ == "correlation":
        text += f" {m['method']} 相关，色标固定 [-1,1]；相关不表示因果。"
    if m.get("fit"):
        f = m["fit"]
        text += f" 虚线为同源 OLS 拟合：斜率={f['slope']:.4g}，r={f['r']:.4g}，p={f['p']:.3g}，n={f['n']}。"
    if m.get("log_excluded_source_rows"):
        text += f" 对数轴显式排除非正值 source_row={m['log_excluded_source_rows']}。"
    if m.get("significance"):
        text += " 显著性标记均有 p、方法和证据定位，详见映射文件。"
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    try:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
        raw, source = load_source(plan["source"])
        work, cleaning = clean_data(raw, plan)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    outdir = Path(args.outdir); outdir.mkdir(parents=True, exist_ok=True)
    work.to_csv(outdir / "source_data.csv", index=False, encoding="utf-8")
    (outdir / "change_log.json").write_text(json.dumps(cleaning, ensure_ascii=False, indent=2), encoding="utf-8")
    style = plan.get("style", {})
    formats = style.get("formats", ["svg", "png"])
    if not {"svg", "png"}.issubset(formats):
        raise ValueError("formats must include svg and png")
    dpi = int(style.get("dpi", 300))
    if dpi < 300:
        raise ValueError("publication preview requires dpi>=300")
    try:
        font = choose_font(style.get("font_family", "auto"),
                           needs_cjk=bool(re.search(r"[\u4e00-\u9fff]", json.dumps(plan.get("figures", []), ensure_ascii=False))))
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    units = plan.get("units", {})
    manifest = {"case_id": plan.get("case_id"), "status": "success", "source": source,
                "cleaning": cleaning, "units": units, "seed": int(plan.get("seed", 20261214)),
                "export": {"formats": formats, "dpi": dpi, "svg_fonttype": "none",
                           "font_family": font, "font_note": "Editable SVG text depends on viewer-installed fonts; PNG is the fixed-appearance preview",
                           "background": style.get("background", "#FFFFFF"), "bbox_inches": None},
                "figures": [], "limitations": []}
    caption_lines = ["# 图注与替代文本", "",
                     f"数据源 SHA256：`{source['sha256']}`。缺失、去重和异常口径见 change_log.json。", ""]
    rc = {"font.family": font, "font.size": float(style.get("font_size", 8)),
          "axes.linewidth": 0.8, "svg.fonttype": "none", "pdf.fonttype": 42, "ps.fonttype": 42,
          "axes.unicode_minus": True, "savefig.facecolor": style.get("background", "#FFFFFF"),
          "savefig.transparent": False}
    for fi, figure in enumerate(plan.get("figures", [])):
        fid = figure["id"]
        try:
            panels = figure["panels"]
            ncols = int(figure.get("ncols", min(2, len(panels))))
            nrows = math.ceil(len(panels) / ncols)
            width_mm = float(figure.get("panel_width_mm", style.get("panel_width_mm", 89))) * ncols
            height_mm = float(figure.get("panel_height_mm", style.get("panel_height_mm", 60))) * nrows
            with matplotlib.rc_context(rc), warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                fig, axes = plt.subplots(nrows, ncols, figsize=(width_mm / 25.4, height_mm / 25.4),
                                         layout="constrained", squeeze=False)
                mappings = []
                for pi, panel in enumerate(panels):
                    ax = axes.flat[pi]
                    panel = dict(panel, id=panel.get("id", f"p{pi+1}"), label=panel.get("label", chr(65 + pi)))
                    panel = resolve_auto_significance(panel, outdir)
                    mappings.append(draw_panel(ax, panel, work, units, fid, outdir / "plot_data", manifest["seed"] + fi * 100 + pi))
                for pi in range(len(panels), nrows * ncols):
                    axes.flat[pi].set_visible(False)
                files = {}
                for fmt in formats:
                    path = outdir / f"{fid}.{fmt}"
                    kwargs = {"dpi": dpi, "bbox_inches": None, "facecolor": rc["savefig.facecolor"]}
                    if fmt == "tiff":
                        kwargs["pil_kwargs"] = {"compression": "tiff_lzw"}
                    fig.savefig(path, format=fmt, **kwargs)
                    files[fmt] = {"path": path.name, "bytes": path.stat().st_size, "sha256": sha256(path)}
                plt.close(fig)
            mapping_path = outdir / "mapping" / f"{fid}.json"
            mapping_path.parent.mkdir(exist_ok=True)
            mapping_doc = {"figure_id": fid, "width_mm": width_mm, "height_mm": height_mm,
                           "panels": mappings, "font_warnings": [str(w.message) for w in caught]}
            mapping_path.write_text(json.dumps(mapping_doc, ensure_ascii=False, indent=2, default=jdefault, allow_nan=False), encoding="utf-8")
            entry = {"id": fid, "status": "success", "width_mm": width_mm, "height_mm": height_mm,
                     "files": files, "mapping": mapping_path.relative_to(outdir).as_posix(),
                     "caption": figure.get("caption", "See panel-level generated caption."),
                     "alt_text": figure.get("alt_text", " ".join(panel_caption(m) for m in mappings))}
            manifest["figures"].append(entry)
            caption_lines += [f"## {fid}", "", figure.get("caption", "合成/实际数据图件；具体语境按任务填写。"), ""]
            caption_lines += [panel_caption(m) for m in mappings]
            caption_lines += ["", f"替代文本：{entry['alt_text']}", ""]
            if caught:
                manifest["limitations"].append(f"{fid}: font/render warnings: " + "; ".join(str(w.message) for w in caught[:10]))
        except Exception as exc:
            manifest["figures"].append({"id": fid, "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
            manifest["limitations"].append(f"{fid}: {type(exc).__name__}: {exc}")
    succeeded = sum(f["status"] == "success" for f in manifest["figures"])
    if succeeded == 0:
        manifest["status"] = "failed"
    elif succeeded < len(manifest["figures"]):
        manifest["status"] = "partial"
    manifest["environment"] = {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
                               "scipy": __import__("scipy").__version__, "matplotlib": matplotlib.__version__}
    (outdir / "figure_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=jdefault, allow_nan=False), encoding="utf-8")
    (outdir / "captions.md").write_text("\n".join(caption_lines), encoding="utf-8")
    run_log = {"completed_utc": datetime.now(timezone.utc).isoformat(), "plan": str(Path(args.plan)),
               "outdir": str(outdir), "status": manifest["status"], "seed": manifest["seed"], "environment": manifest["environment"]}
    (outdir / "run_log.json").write_text(json.dumps(run_log, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK status={manifest['status']} figures={succeeded}/{len(manifest['figures'])} out={outdir}")
    return 0 if manifest["status"] == "success" else (3 if manifest["status"] == "partial" else 2)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
