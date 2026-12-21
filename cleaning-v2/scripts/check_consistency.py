#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_consistency.py — 报告数字与结果表/变更日志一致性自检。

从 cleaned.csv 与 change_log.jsonl 重新计算 qc_report.json 中的关键数字，
不一致时逐项列出并以非零退出。交付前必须通过（退出码 0）。

用法:
    python check_consistency.py --cleaned CLEANED.csv --changelog CHANGE_LOG.jsonl --qcreport QC_REPORT.json

退出码: 0 一致; 1 参数/文件错误; 2 发现不一致。
仅依赖 Python 标准库 (>=3.8)。
"""
import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter

KNOWN_MISSING = {""}


def sha256_file(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cleaned", required=True)
    ap.add_argument("--changelog", required=True)
    ap.add_argument("--qcreport", required=True)
    ap.add_argument("--input", help="optional original input for SHA256 verification")
    ap.add_argument("--rules", help="optional original rules for SHA256 verification")
    args = ap.parse_args()

    try:
        with open(args.cleaned, encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))
        with open(args.changelog, encoding="utf-8") as fh:
            changes = [json.loads(ln) for ln in fh if ln.strip()]
        with open(args.qcreport, encoding="utf-8") as fh:
            qc = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot load inputs: {exc}", file=sys.stderr)
        return 1

    problems = []
    header, data = (rows[0], rows[1:]) if rows else ([], [])

    for field, path in (("cleaned_sha256", args.cleaned), ("change_log_sha256", args.changelog),
                        ("input_sha256", args.input), ("rules_sha256", args.rules)):
        if path and qc.get(field):
            actual = sha256_file(path)
            if qc[field] != actual:
                problems.append(f"{field}: report={qc[field]} actual={actual}")

    # 1) 行数一致
    if qc.get("rows_out") != len(data):
        problems.append(f"rows_out: report={qc.get('rows_out')} recomputed={len(data)}")

    # 2) 变更日志条数一致
    if qc.get("change_log_records") != len(changes):
        problems.append(f"change_log_records: report={qc.get('change_log_records')} recomputed={len(changes)}")

    # 3) 逐列数字重算（变更记录按输出列名 column_out 归集，无则退回原列名）
    act_counts = Counter()
    col_actions = {}
    for rec in changes:
        act = rec.get("action")
        rule = rec.get("rule", "")
        act_counts[(rule.split(":")[0], act)] += 1
        for col in str(rec.get("column_out") or rec.get("column", "")).split(","):
            col_actions.setdefault(col, Counter())[(rule.split(":")[0], act)] += 1

    for ci, col in enumerate(header):
        if col.endswith("__raw"):
            continue  # 原始值留档列不参与逐列指标核对
        rep = qc.get("columns", {}).get(col)
        if rep is None:
            problems.append(f"column {col!r} missing from qc_report.columns")
            continue
        vals = [(r[ci] if ci < len(r) else "") for r in data]
        missing = sum(1 for v in vals if v.strip() in KNOWN_MISSING)
        if rep.get("missing_after_clean") != missing:
            problems.append(f"{col}.missing_after_clean: report={rep.get('missing_after_clean')} recomputed={missing}")
        n = qc.get("rows_out") if qc.get("rows_out") is not None else len(data)
        if abs(rep.get("missing_rate", -1) - (missing / n if n else 0.0)) > 1e-9:
            problems.append(f"{col}.missing_rate: report={rep.get('missing_rate')} recomputed={missing / n if n else 0.0}")
        ca = col_actions.get(col, Counter())
        checks = [
            ("sentinel_normalized", ca.get(("sentinel_to_missing", "normalized"), 0)),
            ("unit_converted", ca.get(("unit_convert", "converted"), 0)),
            ("out_of_range_flagged", ca.get(("qc_range", "flag"), 0)),
            ("unparseable_flagged", ca.get(("numeric_parse", "flag"), 0)),
            ("unresolved_unit_flagged", ca.get(("unit_parse", "flag"), 0)),
        ]
        for field, recomputed in checks:
            if rep.get(field) != recomputed:
                problems.append(f"{col}.{field}: report={rep.get(field)} recomputed={recomputed}")

    # 4) 去重处置计数与哈希均来自日志/文件
    for field, key in (("key_duplicate_flags", ("dedup", "flag")),
                       ("key_duplicate_dropped", ("dedup", "dropped")),
                       ("duplicate_conflict_flags", ("dedup_conflict", "flag"))):
        if field in qc and qc[field] != act_counts.get(key, 0):
            problems.append(f"{field}: report={qc[field]} recomputed={act_counts.get(key, 0)}")

    # 5) 禁止填补：cleaned 中不应出现由 change log 之外的"新值"
    if qc.get("imputation_performed") not in (False, None):
        problems.append("imputation_performed must be false for this task")

    # 6) 脚注/说明行排除数必须与日志一致（排除行不得静默）
    if "note_rows_excluded" in qc:
        excluded = sum(1 for r in changes if str(r.get("rule", "")).startswith("note_row:") and r.get("action") == "excluded")
        if qc["note_rows_excluded"] != excluded:
            problems.append(f"note_rows_excluded: report={qc['note_rows_excluded']} recomputed={excluded}")
        if qc.get("rows_in_raw") is not None and qc.get("rows_in_raw") - excluded != qc.get("rows_in"):
            problems.append(f"rows_in_raw - excluded != rows_in: {qc.get('rows_in_raw')} - {excluded} != {qc.get('rows_in')}")

    # 7) 字段级问题清单必须与 columns 段的数字一致
    fil = {item.get("field"): item for item in qc.get("field_issue_list", [])}
    if "field_issue_list" in qc:
        for col, rep in qc.get("columns", {}).items():
            item = fil.get(col)
            if item is None:
                problems.append(f"field_issue_list missing entry for column {col!r}")
                continue
            expect = {
                "missing_before": rep.get("missing_before_clean", 0),
                "sentinel_values": rep.get("sentinel_normalized", 0),
                "out_of_qc_range": rep.get("out_of_range_flagged", 0),
                "unparseable_numeric": rep.get("unparseable_flagged", 0),
                "unit_unresolved": rep.get("unresolved_unit_flagged", 0),
            }
            for prefix, count in expect.items():
                listed = [i for i in item.get("issues", []) if i.startswith(prefix + ":")]
                if count and (not listed or not listed[0].endswith(f":{count}")):
                    problems.append(f"field_issue_list {col} {prefix}: listed={listed} columns={count}")
                if not count and listed:
                    problems.append(f"field_issue_list {col} {prefix}: listed={listed} but columns=0")
            if (rep.get("missing_after_clean", 0) > 0) != any(u.startswith("missing_after:") for u in item.get("unresolved", [])):
                problems.append(f"field_issue_list {col}: missing_after unresolved marker disagrees with columns")

    # 8) 可选：qc 图哈希（图与报告同目录时校验）
    figure = qc.get("qc_figure")
    if figure and figure.get("sha256"):
        fig_path = os.path.join(os.path.dirname(os.path.abspath(args.qcreport)), figure.get("path", "qc_missing.svg"))
        if os.path.isfile(fig_path):
            actual = sha256_file(fig_path)
            if actual != figure["sha256"]:
                problems.append(f"qc_figure.sha256: report={figure['sha256']} actual={actual}")
        else:
            problems.append(f"qc_figure file missing: {fig_path}")

    if problems:
        print("INCONSISTENT:")
        for p in problems:
            print(f"  - {p}")
        return 2
    print(f"OK consistent: rows={len(data)}, changes={len(changes)}, columns={len(header)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
