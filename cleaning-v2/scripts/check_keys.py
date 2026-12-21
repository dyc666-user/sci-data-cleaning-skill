#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_keys.py — 跨表主键对齐检查（只读、建议性）。

比较多张清洗后表格在指定键列上的覆盖：每表行数/键缺失/键重复、各表相对"全集"缺少的键、
两两差异。用于回答"三个表里的同一个样品是否都能对上"。不修改任何表，不裁决冲突，
不自动连接或补行。

用法:
    python check_keys.py --table nameA=pathA.csv --table nameB=pathB.csv --key sample_id \
        [--out /app/output/key_alignment.json]
退出码: 0 完成（即使存在不对齐，结果在报告中）; 1 文件/参数错误。仅依赖标准库 + table_io。
"""
import argparse
import json
import os
import sys
import unicodedata
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import table_io  # noqa: E402


def norm_key(value):
    return unicodedata.normalize("NFKC", str(value or "")).strip().casefold()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", action="append", required=True, help="name=path，可重复")
    ap.add_argument("--key", action="append", required=True, help="键列名（可为多列）")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    report = {"key_columns": args.key, "tables": {}, "pairwise": {}}
    key_sets = {}
    try:
        for spec in args.table:
            name, _, path = spec.partition("=")
            if not path:
                raise ValueError(f"--table expects name=path, got {spec!r}")
            rows = table_io.read_table(path)["rows"]
            header, data = (rows[0], rows[1:]) if rows else ([], [])
            missing_cols = [k for k in args.key if k not in header]
            if missing_cols:
                report["tables"][name] = {"path": path, "status": "key column missing", "missing_columns": missing_cols}
                continue
            idx = [header.index(k) for k in args.key]
            keys, key_missing = [], 0
            for r in data:
                parts = [r[i] if i < len(r) else "" for i in idx]
                if any(not p.strip() for p in parts):
                    key_missing += 1
                    continue
                keys.append(tuple(norm_key(p) for p in parts))
            counts = Counter(keys)
            key_sets[name] = set(counts)
            report["tables"][name] = {
                "path": path, "status": "ok", "rows": len(data), "key_missing_rows": key_missing,
                "unique_keys": len(counts), "duplicate_key_rows": len(keys) - len(counts),
                "duplicate_key_examples": ["/".join(k) for k, n in counts.items() if n > 1][:5],
            }
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    universe = set().union(*key_sets.values()) if key_sets else set()
    for name, keys in key_sets.items():
        absent = sorted(universe - keys)
        report["tables"][name]["keys_missing_vs_union"] = len(absent)
        report["tables"][name]["keys_missing_examples"] = ["/".join(k) for k in absent[:10]]
    names = sorted(key_sets)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            report["pairwise"][f"{a}|{b}"] = {f"only_in_{a}": len(key_sets[a] - key_sets[b]),
                                               f"only_in_{b}": len(key_sets[b] - key_sets[a]),
                                               "shared": len(key_sets[a] & key_sets[b])}
    aligned = bool(key_sets) and all(not (universe - k) for k in key_sets.values())
    report["alignment"] = ("all tables cover the same key set" if aligned
                           else "key sets differ or a table lacks the key column; see keys_missing_examples")
    report["note"] = "advisory: missing keys are reported, never imputed or auto-joined"
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(f"OK key alignment -> {args.out} tables={len(report['tables'])} union_keys={len(universe)} aligned={aligned}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
