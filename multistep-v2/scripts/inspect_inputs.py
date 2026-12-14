#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Inventory and profile CSV/TSV/JSON/SQLite inputs without modifying them.

Usage: python inspect_inputs.py --input-dir /input --out /app/work/input_inventory.json
Dependencies: Python >=3.10, pandas >=2.0, numpy >=1.24. SQLite uses the stdlib.
Exit: 0 success (including per-file errors recorded in JSON); 1 invalid arguments.
"""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SENTINELS = ["-999", "-999.0", "-99", "N/A", "NA", "n/a", "null", "NULL", "None", "nan", "NaN", "--"]
DATA_SUFFIXES = {".csv", ".tsv", ".txt", ".json", ".jsonl", ".db", ".sqlite", ".sqlite3"}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def finite(x):
    try:
        x = float(x)
        return x if np.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def read_table(path):
    if path.suffix.lower() in {".json", ".jsonl"}:
        return pd.read_json(path, lines=path.suffix.lower() == ".jsonl", dtype=False), "utf-8"
    raw = path.read_bytes()
    chosen = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            raw.decode(enc)
            chosen = enc
            break
        except UnicodeDecodeError:
            continue
    if chosen is None:
        raise ValueError("CSV/TSV is not decodable as UTF-8/UTF-8-BOM/GB18030")
    sep = "\t" if path.suffix.lower() == ".tsv" else None
    return pd.read_csv(path, sep=sep, engine="python", encoding=chosen, dtype=str), chosen


def profile_frame(df):
    raw = df.astype("object")
    total = len(raw)
    out = {"rows": total, "columns": list(map(str, raw.columns)),
           "exact_duplicate_rows": int(raw.duplicated().sum()), "fields": {}}
    for original in raw.columns:
        name = str(original)
        s = raw[original]
        stripped = s.astype(str).str.strip()
        blank = s.isna() | stripped.eq("")
        sentinel = (~blank) & stripped.isin(SENTINELS)
        numeric = pd.to_numeric(s.mask(blank | sentinel), errors="coerce")
        valid = numeric.dropna()
        field = {
            "pandas_dtype": str(s.dtype),
            "missing_blank": int(blank.sum()),
            "sentinel_counts": {str(k): int(v) for k, v in stripped[sentinel].value_counts().items()},
            "unique_nonmissing": int(stripped[~blank].nunique()),
            "numeric_parseable": int(valid.size),
            "non_numeric_examples": stripped[~blank & ~sentinel & numeric.isna()].drop_duplicates().head(5).tolist(),
            "sample_values": stripped[~blank].drop_duplicates().head(5).tolist(),
        }
        if valid.size:
            q1, med, q3 = valid.quantile([0.25, 0.5, 0.75]).tolist()
            iqr = q3 - q1
            outlier_mask = (valid < q1 - 1.5 * iqr) | (valid > q3 + 1.5 * iqr)
            field["numeric_summary"] = {
                "n": int(valid.size), "mean": finite(valid.mean()),
                "sd_sample": finite(valid.std(ddof=1)) if valid.size > 1 else None,
                "min": finite(valid.min()), "q1": finite(q1), "median": finite(med),
                "q3": finite(q3), "max": finite(valid.max()),
                "iqr_outlier_count": int(outlier_mask.sum()),
                "iqr_outlier_source_rows": [int(i) + 2 for i in valid.index[outlier_mask][:30]],
            }
        out["fields"][name] = field
    return out


def quote_ident(name):
    return '"' + name.replace('"', '""') + '"'


def inspect_sqlite(path):
    uri = path.resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.execute("PRAGMA query_only=ON")
    try:
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        result = {"tables": {}}
        for table in tables:
            qt = quote_ident(table)
            schema = [dict(zip(("cid", "name", "type", "notnull", "default", "primary_key"), row))
                      for row in con.execute(f"PRAGMA table_info({qt})")]
            count = con.execute(f"SELECT COUNT(*) FROM {qt}").fetchone()[0]
            df = pd.read_sql_query(f"SELECT * FROM {qt}", con)
            result["tables"][table] = {"row_count": int(count), "schema": schema,
                                       "profile": profile_frame(df)}
        return result
    finally:
        con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", default="/input")
    ap.add_argument("--out", default="/app/work/input_inventory.json")
    args = ap.parse_args()
    root = Path(args.input_dir)
    if not root.is_dir():
        print(f"ERROR: input directory not found: {root}", file=sys.stderr)
        return 1
    inventory = {"input_dir": str(root), "files": {}, "errors": [],
                 "note": "Read-only profile. Sentinels/outliers are candidates, not automatic deletion rules."}
    paths = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in DATA_SUFFIXES)
    for path in paths:
        rel = str(path.relative_to(root))
        entry = {"path": str(path), "bytes": path.stat().st_size, "sha256": sha256(path)}
        try:
            if path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
                entry["kind"] = "sqlite"
                entry.update(inspect_sqlite(path))
            else:
                df, encoding = read_table(path)
                entry.update({"kind": "table", "encoding": encoding, "profile": profile_frame(df)})
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
            inventory["errors"].append({"file": rel, "error": entry["error"]})
        inventory["files"][rel] = entry
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(inventory, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(f"OK inventory={out} files={len(paths)} errors={len(inventory['errors'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
