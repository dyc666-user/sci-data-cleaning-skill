#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Robust read-only table loading shared by inspection, planning and analysis.

Supports CSV/TSV/delimited text (with encoding, delimiter and header detection),
JSON/JSONL, XLSX (openpyxl when installed) and SQLite SELECT/table reads.
"""
from __future__ import annotations

import csv
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from common import DATA_SUFFIXES

ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")
DELIMS = (",", "\t", ";", "|", r"\s+")


def quote_ident(name):
    return '"' + str(name).replace('"', '""') + '"'


def detect_encoding(path):
    raw = Path(path).read_bytes()
    for enc in ENCODINGS:
        try:
            raw.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "latin-1"


def _sample_lines(path, encoding, limit=80):
    lines = []
    try:
        with open(path, "r", encoding=encoding, errors="replace") as fh:
            for _ in range(limit):
                line = fh.readline()
                if not line:
                    break
                lines.append(line)
    except OSError:
        pass
    return lines


def sniff_delimiter(path, encoding):
    lines = [ln for ln in _sample_lines(path, encoding) if ln.strip()]
    if not lines:
        return ","
    suffix = Path(path).suffix.lower()
    if suffix == ".tsv":
        return "\t"
    counts = {d: sum(ln.count(d) for ln in lines[:20]) for d in (",", "\t", ";", "|")}
    best = max(counts, key=counts.get)
    if counts[best] > 0:
        # Prefer comma when counts are close: scientific CSVs are most common.
        if best != "," and counts[best] <= counts[","] * 1.0:
            return ","
        return best
    return r"\s+"


def _delimiter_stats(path, encoding, delimiter, limit=80):
    """Return (modal_ncols, consistency, nonempty_ratio) for a candidate delimiter.

    Counts fields with the csv module so delimiters inside quoted fields (e.g.
    'Concrete compressive strength(MPa, megapascals)') are not treated as separators.
    """
    lines = [ln for ln in _sample_lines(path, encoding, limit=limit) if ln.strip()]
    if not lines:
        return 0, 0.0, 0.0
    counts = []
    for line in lines:
        if delimiter == r"\s+":
            counts.append(len(line.split()))
            continue
        try:
            counts.append(len(next(csv.reader([line], delimiter=delimiter))))
        except Exception:
            counts.append(0)
    mode, freq = Counter(counts).most_common(1)[0]
    nonempty = sum(1 for c in counts if c > 0) / len(counts)
    return int(mode), float(freq / len(counts)), float(nonempty)


def _try_read(path, encoding, delimiter, header=None, names=None, nrows=None):
    kw = dict(sep=delimiter, engine="python", encoding=encoding, dtype=str,
              keep_default_na=False, on_bad_lines="skip")
    if header is None:
        kw["header"] = None
    else:
        kw["header"] = 0 if header else None
    if names and not header:
        kw["names"] = names
    if nrows:
        kw["nrows"] = nrows
    return pd.read_csv(path, **kw)


def _score_frame(df):
    if df is None or df.empty:
        return (-1, -1)
    ncols = int(df.shape[1])
    nonempty = float((df.astype(str).apply(lambda c: c.str.strip() != "")).to_numpy().mean())
    return (ncols, nonempty)


def _looks_numeric(series, threshold=0.6):
    s = series.astype(str).str.strip()
    s = s[s != ""]
    if not len(s):
        return False
    conv = pd.to_numeric(s, errors="coerce")
    return float(conv.notna().mean()) >= threshold


def guess_header(df_noheader, explicit_names=None):
    """Return True when the first row looks like column names rather than data."""
    if df_noheader is None or df_noheader.shape[0] < 2 or df_noheader.shape[1] == 0:
        return False
    first = [str(v).strip() for v in df_noheader.iloc[0].tolist()]
    rest = df_noheader.iloc[1:]
    numeric_cols = [i for i in range(df_noheader.shape[1]) if _looks_numeric(rest.iloc[:, i])]
    if not numeric_cols:
        # Pure text tables: a header row is likely unless all values repeat a pattern.
        return not any(c == first[0] for c in first[1:])
    first_is_text = 0
    for i in numeric_cols:
        v = first[i]
        if v == "":
            continue
        try:
            float(v.replace(",", ""))
        except ValueError:
            first_is_text += 1
    if first_is_text / max(1, len(numeric_cols)) >= 0.5:
        return True
    if explicit_names:
        norm_first = [re.sub(r"[^a-z0-9]+", "", x.lower()) for x in first]
        norm_names = [re.sub(r"[^a-z0-9]+", "", str(x).lower()) for x in explicit_names]
        if sum(a == b for a, b in zip(norm_first, norm_names)) >= max(1, len(norm_names) // 2):
            return True
    return False


def read_table_auto(path, encoding=None, delimiter=None, header=None, names=None):
    """Read a delimited text table; return (DataFrame, meta).

    meta: encoding, delimiter, header (bool), names, sheet (optional).
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in {".json", ".jsonl"}:
        df = pd.read_json(path, lines=suffix == ".jsonl", dtype=False)
        return df.astype("object"), {"encoding": "utf-8", "delimiter": None,
                                     "header": True, "names": [str(c) for c in df.columns]}

    if suffix in {".xlsx", ".xls"}:
        try:
            df = pd.read_excel(path, sheet_name=0, dtype=str, keep_default_na=False)
        except Exception as exc:
            raise RuntimeError(f"Excel read failed (xlsx needs openpyxl; xls needs xlrd): {exc}") from exc
        df.columns = [str(c).strip() for c in df.columns]
        return df.astype("object"), {"encoding": None, "delimiter": None,
                                     "header": True, "names": [str(c) for c in df.columns]}

    enc = encoding or detect_encoding(path)
    delim = delimiter or sniff_delimiter(path, enc)
    if delim is None:
        delim = sniff_delimiter(path, enc)
    # If a caller explicitly supplied a header choice, trust it.
    if header is not None:
        if header:
            df = _try_read(path, enc, delim, header=True, names=None)
            df.columns = [str(c).strip() for c in df.columns]
        else:
            df = _try_read(path, enc, delim, header=False,
                           names=names if names else None)
            if not names:
                df.columns = [f"col_{i + 1}" for i in range(df.shape[1])]
            else:
                df.columns = [str(n).strip() for n in df.columns]
        return df.astype("object"), {"encoding": enc, "delimiter": delim,
                                     "header": bool(header), "names": [str(c) for c in df.columns]}

    # Auto-select delimiter: evaluate candidates on a small sample.
    priority = {",": 3, "\t": 3, ";": 2, "|": 2, r"\s+": 1, None: 0}
    candidates = []
    seen = set()
    for d in [delim] + list(DELIMS) + [None]:
        key = "AUTO" if d is None else d
        if key in seen:
            continue
        seen.add(key)
        try:
            if d is None:
                sample = pd.read_csv(path, sep=None, engine="python", encoding=enc,
                                     header=None, nrows=80, dtype=str, keep_default_na=False)
                modal, consistency, nonempty = int(sample.shape[1]), 1.0, 1.0
            else:
                sample = _try_read(path, enc, d, header=False, nrows=80)
                modal, consistency, nonempty = _delimiter_stats(path, enc, d)
            candidates.append({"score": (modal >= 2, round(consistency, 4), round(nonempty, 4),
                                         priority.get(d, 0), min(modal, 40)),
                               "delim": d, "sample": sample})
        except Exception:
            continue
    if not candidates:
        raise RuntimeError(f"could not parse table {path}")
    # Prefer a multi-column parse whose column count is consistent across lines
    # (quoted commas in headers must not create spurious columns); then non-empty
    # cells, then comma/tab conventions.
    candidates.sort(key=lambda x: x["score"], reverse=True)
    best_delim, sample = candidates[0]["delim"], candidates[0]["sample"]
    # Header detection on the sample + a few more rows.
    try:
        preview = _try_read(path, enc, best_delim, header=False, nrows=200)
    except Exception:
        preview = sample
    has_header = guess_header(preview, names)
    if has_header:
        df = _try_read(path, enc, best_delim, header=True, names=None)
        df.columns = [str(c).strip() for c in df.columns]
    else:
        use_names = names
        if use_names and len(use_names) != df_ncols(preview):
            use_names = None
        df = _try_read(path, enc, best_delim, header=False, names=use_names)
        if not use_names:
            df.columns = [f"col_{i + 1}" for i in range(df.shape[1])]
        else:
            df.columns = [str(n).strip() for n in df.columns]
    return df.astype("object"), {"encoding": enc, "delimiter": best_delim,
                                 "header": has_header, "names": [str(c) for c in df.columns]}


def df_ncols(df):
    return int(df.shape[1]) if df is not None else 0


def read_source(spec):
    """Load a plan source spec and return (DataFrame, provenance dict)."""
    path = Path(spec["path"])
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
        con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        con.execute("PRAGMA query_only=ON")
        try:
            if spec.get("query"):
                query = validate_select(spec["query"])
            elif spec.get("table"):
                query = f"SELECT * FROM {quote_ident(spec['table'])}"
            else:
                tables = sqlite_tables(path)
                if not tables:
                    raise ValueError("SQLite database has no tables")
                best = max(tables, key=lambda t: t["rows"])
                query = f"SELECT * FROM {quote_ident(best['name'])}"
            df = pd.read_sql_query(query, con)
        finally:
            con.close()
        label = f"{path} :: {spec.get('table') or spec.get('query') or 'auto-table'}"
        provenance = {"path": str(path), "label": label, "encoding": None,
                      "sha256": file_sha256(path), "kind": "sqlite",
                      "table": spec.get("table"), "query": spec.get("query")}
    elif path.suffix.lower() in {".json", ".jsonl"}:
        df = pd.read_json(path, lines=path.suffix.lower() == ".jsonl", dtype=False)
        provenance = {"path": str(path), "label": str(path), "encoding": "utf-8",
                      "sha256": file_sha256(path), "kind": "json"}
    elif path.suffix.lower() in {".xlsx", ".xls"}:
        df, meta = read_table_auto(path, header=spec.get("header", True))
        provenance = {"path": str(path), "label": str(path), "encoding": None,
                      "sha256": file_sha256(path), "kind": "excel",
                      "sheet": spec.get("sheet")}
    else:
        for enc in [spec.get("encoding")] + list(ENCODINGS):
            try:
                df, meta = read_table_auto(
                    path, encoding=enc, delimiter=spec.get("delimiter"),
                    header=spec.get("header"), names=spec.get("names"))
                break
            except UnicodeDecodeError:
                continue
        else:
            raise RuntimeError(f"could not decode {path}")
        provenance = {"path": str(path), "label": str(path), "encoding": meta.get("encoding"),
                      "sha256": file_sha256(path), "kind": "table",
                      "delimiter": meta.get("delimiter"), "header": meta.get("header")}
    if df.columns.duplicated().any():
        raise ValueError("Duplicate column names require explicit source disambiguation")
    return df.astype("object"), provenance


def file_sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def validate_select(query):
    q = str(query).strip().rstrip(";")
    if not re.match(r"^(SELECT|WITH)\b", q, re.I) or ";" in q:
        raise ValueError("SQLite query must be one read-only SELECT/WITH statement")
    return q


def sqlite_tables(path):
    """Return tables/views with row counts and column names (read-only)."""
    path = Path(path)
    uri = path.resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.execute("PRAGMA query_only=ON")
    try:
        rows = con.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table','view') "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        out = []
        for name, typ in rows:
            try:
                count = con.execute(f"SELECT COUNT(*) FROM {quote_ident(name)}").fetchone()[0]
                cols = [r[1] for r in con.execute(f"PRAGMA table_info({quote_ident(name)})").fetchall()]
            except Exception:
                count, cols = 0, []
            out.append({"name": str(name), "type": str(typ), "rows": int(count), "columns": cols})
        return out
    finally:
        con.close()


def frame_columns(df):
    return [str(c) for c in df.columns]
