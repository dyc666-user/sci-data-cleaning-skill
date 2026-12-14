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

    if problems:
        print("INCONSISTENT:")
        for p in problems:
            print(f"  - {p}")
        return 2
    print(f"OK consistent: rows={len(data)}, changes={len(changes)}, columns={len(header)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
