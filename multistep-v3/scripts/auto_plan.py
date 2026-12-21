#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Infer an executable analysis plan from the actual case, task and data.

This is a planning helper, not an answer generator. It reads the real inputs,
profiles the actual table/database, and writes a transparent pipeline plan plus
a context file explaining every inferred role. The agent may inspect/edit the
plan and re-run. No dataset names or expected answers are hard-coded.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import re
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from common import (DATA_SUFFIXES, atomic_json, deep_find_key, extract_contract,
                    find_case_id, find_contract, load_json, norm_key,
                    parse_contract_from_task, safe_json_value, sha256, utcnow)
from table_io import (detect_encoding, read_source, read_table_auto,
                      sqlite_tables, sniff_delimiter)

SENTINEL_TOKENS = {
    "", "na", "n/a", "n.a.", "nan", "none", "null", "nil", "nd", "n.d.", "--",
    "-", "?", "#n/a", "#na", "missing", "unknown", "-999", "-999.0", "-9999",
    "inf", "+inf", "-inf", "infinity", "-infinity",
}
GROUP_NAME_RE = re.compile(
    r"(group|class|species|treatment|condition|category|type|label|sex|gender|"
    r"site|batch|cohort|arm|stage|level|variety|cultivar|diagnosis|status|target)$",
    re.I)
ID_NAME_RE = re.compile(r"(^|_)(id|index|row|sample_id|subject_id|patient_id|participant_id|uuid|record_id)($|_)", re.I)
TARGET_NAME_RE = re.compile(
    r"(strength|target|outcome|response|score|yield|value|measure|concentration|"
    r"price|sales|mpg|profit|rating|grade|result|dependent|response_variable)$", re.I)
GROUP_HINTS = re.compile(
    r"(group|compare|comparison|differ|difference|anova|t[- ]?test|welch|kruskal|"
    r"mann[- ]?whitney|wilcoxon|species|class|across|between|组间|分组|比较|差异|"
    r"检验|方差分析|单因素|秩和)", re.I)
CORR_HINTS = re.compile(r"(correlat|relationship|associat|pearson|spearman|相关|关联|关系)", re.I)
REG_HINTS = re.compile(r"(regress|predict|ols|linear model|determinant|effect of|回归|预测|线性模型|解释|影响)", re.I)
DESC_HINTS = re.compile(r"(descriptive|summar|mean|median|statistic|describe|分布|描述|统计|均值|摘要)", re.I)
CONTINGENCY_HINTS = re.compile(r"(chi[- ]?square|contingency|crosstab|卡方|列联)", re.I)
PAIRED_HINTS = re.compile(r"(paired|before and after|pre[- ]?post|repeated measure|配对|前后|重复测量)", re.I)
CLEAN_HINTS = re.compile(r"(clean|missing|duplicate|outlier|preprocess|清洗|缺失|重复|异常|去重)", re.I)
SQL_HINTS = re.compile(r"(sqlite|sql\b|database|table|join|query|数据库|数据表|查询|连接)", re.I)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")

STRONG_PATH_KEYS = {"data_path", "dataset_path", "datafile", "data_file", "file_path",
                    "filepath", "csv_path", "csv_file", "database_path", "db_path",
                    "sqlite_path", "source_path", "input_path", "dataset_file"}
PATH_KEYS = {"path", "file", "filename", "name", "relative_path", "location", "source",
             "dataset", "data", "csv", "database", "sqlite", "db", "table_path"}


def read_json(path):
    return load_json(path)


def resolve_file(value, bases):
    if not isinstance(value, (str, Path)):
        return None
    s = str(value).strip().strip('"').strip("'")
    if not s or s.startswith(("http://", "https://", "file://")):
        return None
    p = Path(s)
    if p.is_file():
        return p.resolve()
    for base in bases:
        if not base:
            continue
        cand = (Path(base) / p)
        try:
            if cand.is_file():
                return cand.resolve()
        except OSError:
            pass
    # A bare basename may sit somewhere under the input directory.
    if len(p.parts) == 1:
        for base in bases:
            try:
                for found in Path(base).rglob(p.name):
                    if found.is_file():
                        return found.resolve()
            except OSError:
                pass
    return None


def walk_strings(obj, keypath=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f"{keypath}.{k}" if keypath else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{keypath}[{i}]")
    elif isinstance(obj, str):
        yield keypath, obj


def find_embedded(case):
    for key in ("records", "rows", "observations"):
        v = deep_find_key(case, [key])
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v[:5]):
            return pd.DataFrame(v), key
    for key in ("data", "dataset", "table"):
        v = deep_find_key(case, [key])
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v[:5]):
            return pd.DataFrame(v), key
        if isinstance(v, dict) and v and all(isinstance(x, list) for x in list(v.values())[:3]):
            try:
                return pd.DataFrame(v), key
            except Exception:
                pass
    csv_text = deep_find_key(case, ["csv", "csv_text", "data_csv"])
    if isinstance(csv_text, str) and "\n" in csv_text and "," in csv_text:
        from io import StringIO
        return pd.read_csv(StringIO(csv_text), dtype=str, keep_default_na=False), "csv_text"
    return None, None


def discover_candidates(case, case_path, input_dir, task_text):
    bases = [str(Path(case_path).resolve().parent), str(Path(input_dir).resolve())]
    candidates = []
    seen = set()
    excluded_names = {"case.json", "task.md", "challenge.json", "config.json",
                      "protocol.json", "submission.md", "github_url.txt"}

    def add(path, priority, keypath, why):
        if not path:
            return
        rp = Path(path).resolve()
        if rp.name.lower() in excluded_names or rp.suffix.lower() not in DATA_SUFFIXES:
            return
        key = str(rp).lower()
        if key in seen:
            for c in candidates:
                if c["path"] == str(rp):
                    c["priority"] = max(c["priority"], priority)
                    c.setdefault("why", []).append(why)
            return
        seen.add(key)
        candidates.append({"path": str(rp), "priority": int(priority), "keypath": keypath,
                           "why": [why], "bytes": rp.stat().st_size,
                           "name_in_task": rp.name.lower() in task_text.lower()})

    for keypath, s in walk_strings(case):
        basekey = keypath.split(".")[-1].lower() if keypath else ""
        if basekey in {"task", "question", "prompt", "description", "title"}:
            continue
        if not s or len(s) > 500:
            continue
        suffix = Path(s.strip().strip('"')).suffix.lower()
        if suffix not in DATA_SUFFIXES:
            continue
        p = resolve_file(s, bases)
        if not p:
            continue
        priority = 20
        if basekey in STRONG_PATH_KEYS:
            priority = 120
        elif basekey in PATH_KEYS:
            priority = 70
        elif any(w in keypath.lower() for w in ("data", "dataset", "material", "input", "file")):
            priority = 50
        add(p, priority, keypath, f"case path under {keypath}")

    # Direct scan of the input directory.
    for p in sorted(Path(input_dir).rglob("*")):
        if not p.is_file() or p.is_symlink() or p.suffix.lower() not in DATA_SUFFIXES:
            continue
        if p.name.lower() in excluded_names:
            continue
        score = 5
        low = p.name.lower()
        if any(w in low for w in ("data", "dataset", "measure", "observ", "survey", "experiment")):
            score += 8
        if any(w in low for w in ("readme", "dictionary", "codebook", "schema", "notes", "metadata")):
            score -= 40
        if low in task_text.lower():
            score += 30
        add(p, score, "input_scan", "file found in input directory")

    # Embedded table, written later by the caller.
    if not candidates:
        return candidates
    # Probe validity and refine score.
    for c in candidates:
        p = Path(c["path"])
        try:
            if p.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
                tables = sqlite_tables(p)
                c["kind"] = "sqlite"
                c["tables"] = tables
                c["valid"] = any(t["rows"] > 0 for t in tables)
                c["priority"] += 15 if any(t["rows"] > 0 for t in tables) else -100
            else:
                df, meta = read_table_auto(p, header=None)
                c["kind"] = "table"
                c["rows"] = int(df.shape[0])
                c["cols"] = int(df.shape[1])
                c["valid"] = df.shape[0] > 0 and df.shape[1] > 0
                c["encoding"] = meta.get("encoding")
                c["delimiter"] = meta.get("delimiter")
                c["header"] = meta.get("header")
                c["names"] = meta.get("names")
                c["priority"] += 8 if df.shape[1] >= 2 else 0
        except Exception as exc:
            c["valid"] = False
            c["error"] = f"{type(exc).__name__}: {exc}"
            c["priority"] -= 100
    candidates = [c for c in candidates if c.get("valid")]
    candidates.sort(key=lambda c: (c["priority"], c.get("rows", 0), c["bytes"]), reverse=True)
    return candidates


def collect_task_text(case, task_path):
    parts = []
    try:
        parts.append(Path(task_path).read_text(encoding="utf-8-sig"))
    except OSError:
        pass
    for key in ("task", "question", "prompt", "instructions", "requirements",
                "description", "objective", "title"):
        v = deep_find_key(case, [key])
        if isinstance(v, str) and v.strip():
            parts.append(v)
        elif isinstance(v, list):
            parts.extend(str(x) for x in v if isinstance(x, str))
    return "\n".join(parts).strip()


def contract_text(contract_info):
    bits = []
    for f in contract_info.get("fields", []):
        bits.append(f.get("name", ""))
        if f.get("description"):
            bits.append(str(f["description"]))
    bits.extend(contract_info.get("requirements", []))
    return "\n".join(bits)


def is_numeric_column(series, threshold=0.75):
    s = series.astype(str).str.strip()
    nonempty = s[s != ""]
    if not len(nonempty):
        return False
    # Remove common sentinel tokens before testing.
    cleaned = nonempty[~nonempty.str.lower().isin(SENTINEL_TOKENS)]
    if not len(cleaned):
        return False
    conv = pd.to_numeric(cleaned, errors="coerce")
    return float(conv.notna().mean()) >= threshold


def numeric_series(series):
    s = series.astype(str).str.strip()
    s = s.mask(s.str.lower().isin(SENTINEL_TOKENS))
    return pd.to_numeric(s, errors="coerce")


def column_aliases(name):
    raw = str(name).strip()
    base = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", raw).strip()
    aliases = {raw, base}
    tokens = re.findall(r"[A-Za-z0-9]+", base)
    if tokens:
        aliases.add(tokens[0])
        aliases.add(" ".join(tokens))
        aliases.add("_".join(tokens))
        if len(tokens) >= 2:
            aliases.add(" ".join(tokens[:2]))
            aliases.add("_".join(tokens[:2]))
        if len(tokens) >= 3:
            aliases.add(" ".join(tokens[:3]))
            aliases.add("_".join(tokens[:3]))
        # Meaningful tail words such as "compressive strength" -> "strength".
        if len(tokens) >= 2:
            aliases.add(tokens[-1])
            aliases.add(" ".join(tokens[-2:]))
    out = []
    for a in aliases:
        a = str(a).strip()
        if len(a) >= 2 and a not in out:
            out.append(a)
    return out


def find_mentions(text, columns):
    """Return {column: (score, first_position)} for columns mentioned in text."""
    low = text.casefold()
    result = {}
    for col in columns:
        best_score, best_pos = 0, None
        for alias in column_aliases(col):
            a = alias.casefold().strip()
            if len(a) < 3:
                continue
            idx = low.find(a)
            if idx >= 0:
                # Longer, multi-word matches are stronger evidence.
                score = min(60, 10 + 4 * len(a.split()) + len(a))
                if "@" in alias or "(" in alias:
                    score -= 5
                if best_pos is None or idx < best_pos:
                    best_pos = idx
                best_score = max(best_score, score)
        if best_pos is not None:
            result[str(col)] = (best_score, best_pos)
    return result


def extract_schema_names(case, ncols):
    """Find a data-dictionary column list matching ncols (for headerless files)."""
    values = []
    for key in ("column_names", "columns", "variables", "fields", "field_names",
                "data_columns", "schema_fields", "data_dictionary"):
        v = deep_find_key(case, [key])
        if isinstance(v, list) and len(v) == ncols:
            names = []
            for item in v:
                if isinstance(item, str):
                    names.append(item)
                elif isinstance(item, dict):
                    nm = item.get("name") or item.get("column") or item.get("field") or item.get("key")
                    if isinstance(nm, str):
                        names.append(nm)
            if len(names) == ncols and len(set(names)) == ncols:
                values.append(names)
        elif isinstance(v, dict) and len(v) == ncols:
            keys = list(v.keys())
            if all(isinstance(k, str) for k in keys) and len(set(keys)) == ncols:
                # Avoid mistaking output_contract-like dicts for data dictionaries.
                if not any(k.lower() in {"status", "summary", "result", "results", "evidence"} for k in keys):
                    values.append(keys)
    return values[0] if values else None


def extract_missing_tokens(case):
    tokens = []
    for key in ("missing_values", "missing_tokens", "missing_codes", "na_values",
                "null_values", "sentinels", "sentinel_values"):
        v = deep_find_key(case, [key])
        if isinstance(v, list):
            tokens.extend(str(x) for x in v if isinstance(x, (str, int, float)))
        elif isinstance(v, str):
            tokens.extend([x.strip() for x in re.split(r"[,;\s]+", v) if x.strip()])
        elif isinstance(v, dict):
            for val in v.values():
                if isinstance(val, list):
                    tokens.extend(str(x) for x in val if isinstance(x, (str, int, float)))
                elif isinstance(val, (str, int, float)):
                    tokens.append(str(val))
        if tokens:
            break
    return [t for t in dict.fromkeys(tokens) if t != ""]


def extract_units(case, columns):
    units = {}
    for key in ("units", "unit", "field_units", "column_units", "data_units"):
        v = deep_find_key(case, [key])
        if isinstance(v, dict):
            for k, val in v.items():
                if str(k) in columns and isinstance(val, (str, int, float)):
                    units[str(k)] = str(val)
            if units:
                break
        elif isinstance(v, list) and len(v) == len(columns):
            for col, val in zip(columns, v):
                if isinstance(val, str):
                    units[col] = val
            if units:
                break
        elif isinstance(v, str):
            # Single unit only meaningful when there is one numeric column; skip otherwise.
            pass
    return units


def extract_alpha(case, text):
    v = deep_find_key(case, ["alpha", "significance_level"])
    try:
        if isinstance(v, (int, float)) and 0 < float(v) < 1:
            return float(v)
        if isinstance(v, str):
            m = re.search(r"0?\.\d+", v)
            if m:
                return float(m.group(0))
    except Exception:
        pass
    m = re.search(r"(?:alpha|α|显著性水平)\s*[=:：]\s*(0?\.\d+)", text, re.I)
    if m:
        try:
            val = float(m.group(1))
            if 0 < val < 1:
                return val
        except ValueError:
            pass
    return 0.05


def score_group_column(col, series, explicit, mentions, text):
    low = str(col).lower()
    vals = series.astype(str).str.strip()
    vals = vals[~vals.str.lower().isin(SENTINEL_TOKENS) & (vals != "")]
    nuniq = int(vals.nunique())
    if nuniq < 2 or nuniq > 12 or len(vals) < 4:
        return -10 ** 6, nuniq
    score = 0
    if explicit and str(explicit).lower() == low:
        score += 200
    if GROUP_NAME_RE.search(low):
        score += 45
    if ID_NAME_RE.search(low):
        score -= 80
    if 2 <= nuniq <= 6:
        score += 18
    elif nuniq <= 10:
        score += 6
    counts = vals.value_counts()
    if counts.min() >= 3:
        score += 10
    if counts.min() / max(1, counts.max()) >= 0.4:
        score += 5
    if col in mentions:
        score += 30
    # Do not reward generic numeric age-like variables as groups.
    if low in {"age", "time", "year", "date", "id", "index", "row"}:
        score -= 60
    # Reward when task names actual levels of this column.
    if 2 <= nuniq <= 8:
        level_hits = 0
        for lev in vals.unique():
            token = str(lev).strip()
            if not token or len(token) > 30:
                continue
            pat = r"(?<![A-Za-z0-9])" + re.escape(token.casefold()) + r"(?![A-Za-z0-9])"
            if re.search(pat, text.casefold()):
                level_hits += 1
        if level_hits >= 2:
            score += 8 * level_hits
    return score, nuniq


def ordered_mentioned_levels(series, text):
    vals = series.astype(str).str.strip()
    vals = vals[~vals.str.lower().isin(SENTINEL_TOKENS) & (vals != "")]
    positions = []
    low = text.casefold()
    for lev in pd.unique(vals):
        token = str(lev).strip()
        if not token or len(token) > 30:
            continue
        pat = r"(?<![A-Za-z0-9])" + re.escape(token.casefold()) + r"(?![A-Za-z0-9])"
        m = re.search(pat, low)
        if m:
            positions.append((m.start(), str(lev)))
    positions.sort()
    return [lev for _, lev in positions]


def detect_paired(df, group, numeric_cols, explicit_subject, text):
    if not group:
        return None
    subj = None
    if explicit_subject:
        for c in df.columns:
            if str(c).lower() == str(explicit_subject).lower():
                subj = str(c)
                break
    if not subj:
        for c in df.columns:
            if c == group:
                continue
            low = str(c).lower()
            if re.search(r"(subject|patient|participant|unit|individual|person|sample)[_ ]?id", low) or low in {"subject", "patient", "participant", "id"}:
                vals = df[c].astype(str).str.strip()
                if vals.nunique() >= 4:
                    subj = str(c)
                    break
    if not subj or subj == group:
        return None
    # Each subject should have two observations in two conditions for most subjects.
    try:
        sub = df[[subj, group]].astype(str)
        counts = sub.groupby(subj)[group].nunique()
        n_ok = int((counts == 2).sum())
        n_cond = int(sub[group].nunique())
        if n_ok >= max(3, int(0.6 * len(counts))) and 2 <= n_cond <= 4:
            return {"subject": subj, "groups": ordered_mentioned_levels(df[group], text) or None}
    except Exception:
        return None
    return None


def build_plan(case, task_text, contract_info, input_dir, case_path, work_dir):
    warnings = []
    columns = []
    source = None
    df = None
    source_meta = {}
    embedded, embedded_key = find_embedded(case)
    candidates = discover_candidates(case, case_path, input_dir, task_text)
    chosen = None
    if embedded is not None and embedded.shape[0] > 0 and embedded.shape[1] > 0:
        # Use embedded data unless an explicit high-priority external source exists.
        if not candidates or candidates[0]["priority"] < 100:
            work_dir.mkdir(parents=True, exist_ok=True)
            embedded_path = work_dir / "embedded_data.csv"
            embedded.to_csv(embedded_path, index=False, encoding="utf-8")
            chosen = {"kind": "embedded", "path": str(embedded_path), "rows": int(embedded.shape[0]),
                      "cols": int(embedded.shape[1]), "why": [f"case embedded '{embedded_key}'"]}
            source = {"path": str(embedded_path), "kind": "table", "encoding": "utf-8",
                      "delimiter": ",", "header": True, "selection_reason": f"case embedded '{embedded_key}'"}
            df = embedded.astype("object")
            source_meta = {"encoding": "utf-8", "delimiter": ",", "header": True,
                           "names": [str(c) for c in df.columns], "rows": int(df.shape[0]),
                           "cols": int(df.shape[1])}
    if chosen is None:
        if not candidates:
            raise FileNotFoundError(
                "No readable CSV/TSV/JSON/XLSX/SQLite data found. Provide a data file in /input "
                "or an explicit data_path in case.json.")
        chosen = candidates[0]
        if len(candidates) > 1:
            warnings.append("Multiple data candidates found; selected the highest-priority one. "
                            "Alternatives: " + ", ".join(c["path"] for c in candidates[1:4]))
        p = Path(chosen["path"])
        if chosen["kind"] == "sqlite":
            tables = chosen.get("tables") or sqlite_tables(p)
            explicit_table = deep_find_key(case, ["table", "table_name", "sql_table"])
            explicit_query = deep_find_key(case, ["query", "sql", "sql_query"])
            query = None
            table = None
            if isinstance(explicit_query, str) and re.match(r"^\s*(SELECT|WITH)\b", explicit_query, re.I):
                query = explicit_query.strip()
            elif isinstance(explicit_table, str) and any(t["name"].lower() == explicit_table.lower() for t in tables):
                table = next(t["name"] for t in tables if t["name"].lower() == explicit_table.lower())
            else:
                mentioned = [t for t in tables if t["rows"] > 0 and re.search(
                    r"(?<![A-Za-z0-9_])" + re.escape(t["name"]) + r"(?![A-Za-z0-9_])",
                    task_text, re.I)]
                if mentioned:
                    table = max(mentioned, key=lambda t: t["rows"])["name"]
                elif tables:
                    table = max([t for t in tables if t["rows"] > 0] or tables,
                                key=lambda t: (len(t["columns"]), t["rows"]))["name"]
                    if len([t for t in tables if t["rows"] > 0]) > 1:
                        warnings.append("Multiple SQLite tables found; selected the largest. "
                                        "If the task requires a join, edit pipeline_plan.json and provide an explicit query.")
            source = {"path": str(p), "kind": "sqlite", "table": table}
            if query:
                source["query"] = query
            if not table and not query:
                raise ValueError("SQLite database has no usable table")
            df, prov = read_source(source)
            source_meta = {"kind": "sqlite"}
        else:
            meta = {}
            df, meta = read_table_auto(p, header=None)
            # Headerless files: try names from the case dictionary when column count matches.
            if not meta.get("header") and len(df.columns) == df.shape[1]:
                names = extract_schema_names(case, df.shape[1])
                if names:
                    df, meta = read_table_auto(p, names=names)
                    warnings.append("Headerless table named from case data dictionary.")
                else:
                    warnings.append("Headerless table uses generated column names col_1..col_N; "
                                    "provide names in case.json or edit the plan if the dictionary is available.")
            if meta.get("header") is False and df.shape[1] > 0 and all(str(c).startswith("col_") for c in df.columns):
                warnings.append("No column names detected; generated names are used. Check task/dictionary for real names.")
            source = {"path": str(p), "kind": "table",
                      "encoding": meta.get("encoding"), "delimiter": meta.get("delimiter"),
                      "header": meta.get("header"), "names": meta.get("names") if meta.get("header") is False else None}
            source_meta = meta
        if chosen.get("why"):
            source["selection_reason"] = "; ".join(chosen["why"])
    if df is None or df.shape[1] == 0:
        raise ValueError("Selected data source has no columns")
    if df.shape[0] == 0:
        raise ValueError("Selected data source has zero rows")
    columns = [str(c) for c in df.columns]
    if len(set(columns)) != len(columns):
        raise ValueError("Duplicate column names in source")
    # Standardize header whitespace for analysis consistency.
    df.columns = [str(c).strip() for c in df.columns]
    columns = [str(c) for c in df.columns]

    task_part = task_text or ""
    contract_part = contract_text(contract_info) or ""
    text = task_part + "\n" + contract_part
    low_text = text.casefold()
    # Task wording outranks contract field names when inferring the primary outcome.
    mentions_task = find_mentions(task_part, columns)
    mentions_contract = find_mentions(contract_part, columns)
    mentions = {}
    for c in set(mentions_task) | set(mentions_contract):
        mt = mentions_task.get(c)
        mc = mentions_contract.get(c)
        score = (2 * mt[0] if mt else 0) + (mc[0] if mc else 0)
        pos = mt[1] if mt else (mc[1] if mc else None)
        mentions[c] = (score, pos)

    # Numeric vs categorical roles.
    numeric_cols, categorical_cols, noninformative = [], [], []
    for c in columns:
        if c == "_source_row":
            continue
        s = df[c]
        if is_numeric_column(s):
            vals = numeric_series(s)
            if vals.notna().sum() == 0:
                noninformative.append({"column": c, "reason": "no numeric observations"})
            else:
                numeric_cols.append(c)
        else:
            stripped = s.astype(str).str.strip()
            nuniq = int(stripped[stripped != ""].nunique())
            if nuniq <= 1:
                noninformative.append({"column": c, "reason": "constant or empty"})
            elif nuniq > max(50, 0.8 * df.shape[0]):
                noninformative.append({"column": c, "reason": "near-unique text (likely ID)"})
            else:
                categorical_cols.append(c)

    # Exclude high-cardinality identifier-like numeric columns from statistical analyses.
    # Low-cardinality integer codes (e.g. group_id with 3 levels) remain eligible as groups.
    id_like = []
    for c in list(numeric_cols):
        if ID_NAME_RE.search(c.lower()):
            try:
                if numeric_series(df[c]).nunique(dropna=True) > 12:
                    numeric_cols.remove(c)
                    id_like.append(c)
            except Exception:
                pass
    if id_like:
        warnings.append("Identifier-like numeric columns excluded from correlations/regression/group tests: "
                        + ", ".join(id_like))

    explicit_group = deep_find_key(case, ["group_column", "group_col", "group_variable",
                                           "grouping_column", "factor_column", "condition_column"])
    explicit_target = deep_find_key(case, ["target_column", "target_col", "target_variable",
                                            "outcome_column", "outcome_variable", "response_column",
                                            "dependent_variable", "y_column", "value_column",
                                            "value_col", "measure_column", "primary_outcome"])

    # Group selection: categorical first, then low-cardinality integer-coded labels.
    group_candidates = []
    for c in categorical_cols:
        sc, nuniq = score_group_column(c, df[c], explicit_group, mentions, text)
        group_candidates.append({"column": c, "score": sc, "nunique": nuniq, "kind": "categorical"})
    for c in numeric_cols:
        low = c.lower()
        if low not in {"class", "group", "label", "code", "category", "type", "species", "cluster"} and not GROUP_NAME_RE.search(low):
            continue
        if ID_NAME_RE.search(low):
            continue
        # Only integer-coded small cardinality variables.
        vals = numeric_series(df[c]).dropna()
        if len(vals) and (vals % 1 == 0).all() and 2 <= vals.nunique() <= 12:
            sc, nuniq = score_group_column(c, df[c], explicit_group, mentions, text)
            group_candidates.append({"column": c, "score": sc, "nunique": nuniq, "kind": "integer_code"})
    group_candidates.sort(key=lambda x: x["score"], reverse=True)
    group = group_candidates[0]["column"] if group_candidates and group_candidates[0]["score"] > 0 else None
    if explicit_group:
        match = next((c for c in columns if c.lower() == str(explicit_group).lower()), None)
        if match:
            group = match
            if not any(g["column"] == match for g in group_candidates):
                group_candidates.insert(0, {"column": match, "score": 999, "nunique": int(
                    df[match].astype(str).nunique()), "kind": "explicit"})
        else:
            warnings.append(f"Explicit group column {explicit_group!r} not found in data columns.")
    if group and group in numeric_cols:
        # Integer-coded labels are treated as categorical for analysis.
        numeric_cols.remove(group)
        if group not in categorical_cols:
            categorical_cols.append(group)

    # Paired design detection.
    explicit_subject = deep_find_key(case, ["subject_column", "subject_id_column", "subject",
                                            "participant_column", "patient_column", "unit_column"])
    paired = detect_paired(df, group, numeric_cols, explicit_subject, text) if PAIRED_HINTS.search(text) else None
    if paired:
        warnings.append(f"Paired design detected by subject={paired['subject']!r}; missing subjects are excluded explicitly.")

    # Target selection.
    target = None
    if explicit_target:
        if isinstance(explicit_target, dict):
            explicit_target = explicit_target.get("name") or explicit_target.get("column")
        match = next((c for c in numeric_cols if c.lower() == str(explicit_target).lower()), None)
        if match:
            target = match
        else:
            warnings.append(f"Explicit target column {explicit_target!r} not found or not numeric.")
    if not target:
        cand_scores = []
        for c in numeric_cols:
            low = c.lower()
            if ID_NAME_RE.search(low):
                continue
            score = 0
            if TARGET_NAME_RE.search(low):
                score += 18
            if c in mentions:
                score += mentions[c][0]
            if "target" in text.lower() and low in text.lower():
                score += 10
            if score:
                cand_scores.append((score, c))
        if cand_scores:
            cand_scores.sort(reverse=True)
            # Require at least a name-pattern or a mention; avoid arbitrary last column.
            if cand_scores[0][0] >= 18:
                target = cand_scores[0][1]

    # Task intent.
    ask_group = bool(GROUP_HINTS.search(text)) or bool(group and (
        any(k in low_text for k in ("differ", "compare", "across", "between", "组间", "比较", "差异"))))
    ask_corr = bool(CORR_HINTS.search(text))
    ask_reg = bool(REG_HINTS.search(text))
    ask_desc = bool(DESC_HINTS.search(text))
    ask_cont = bool(CONTINGENCY_HINTS.search(text))
    ask_paired = bool(PAIRED_HINTS.search(text))
    if "pca" in low_text or "principal component" in low_text or "主成分" in text:
        warnings.append("Task mentions PCA, but this engine does not implement PCA; inspect unresolved contract fields manually.")

    # Dedup policy.
    dedup = {"action": "none", "keys": []}
    dedup_reason = "No duplicate removal requested; duplicates are counted in the inventory."
    exact_dups = int(df.duplicated().sum())
    explicit_dedup = deep_find_key(case, ["dedup", "duplicate_handling", "duplicates"])
    if isinstance(explicit_dedup, dict):
        dedup = {"action": str(explicit_dedup.get("action", "exact")),
                 "keys": list(explicit_dedup.get("keys", []))}
        dedup_reason = "Explicit dedup policy in case.json."
    elif isinstance(explicit_dedup, bool):
        dedup = {"action": "exact" if explicit_dedup else "none", "keys": []}
        dedup_reason = "Explicit boolean dedup policy in case.json."
    elif isinstance(explicit_dedup, str) and explicit_dedup.lower() in {"exact", "keys", "none"}:
        dedup = {"action": explicit_dedup.lower(), "keys": list(
            deep_find_key(case, ["primary_key", "key_columns", "dedup_keys"]) or [])}
        dedup_reason = "Explicit string dedup policy in case.json."
    elif re.search(r"(do not|don't|不要|不).{0,8}(remove|delete|去重|删除).{0,8}(duplicate|重复)", text, re.I):
        dedup = {"action": "none", "keys": []}
        dedup_reason = "Task explicitly asks to preserve duplicates."
    elif exact_dups > 0 and not paired and (CLEAN_HINTS.search(task_text) or re.search(
            r"(duplicate|dedup|去重|重复)", contract_text(contract_info), re.I)):
        dedup = {"action": "exact", "keys": []}
        dedup_reason = f"{exact_dups} exact duplicate row(s) present and cleaning/deduplication was requested."
    elif exact_dups > 0 and not paired:
        dedup = {"action": "none", "keys": []}
        dedup_reason = (f"{exact_dups} exact duplicate row(s) present but the task did not request removal; "
                        "duplicates preserved and counted in the cleaning report/sensitivity.")
    keys_explicit = deep_find_key(case, ["primary_key", "key_columns", "dedup_keys"])
    if dedup["action"] == "keys" and not dedup["keys"] and isinstance(keys_explicit, list):
        dedup["keys"] = keys_explicit
    if dedup["action"] == "keys" and not dedup["keys"]:
        dedup = {"action": "exact", "keys": []}
        dedup_reason += " Key-based dedup lacked valid keys; fell back to exact dedup."

    # Missing-value tokens: global from case + per-column sentinel detection.
    global_missing = extract_missing_tokens(case)
    column_missing = {}
    for c in numeric_cols + ([group] if group else []):
        s = df[c].astype(str).str.strip()
        vals = s[s != ""]
        found = sorted({v for v in vals.unique() if v.lower() in SENTINEL_TOKENS})
        # Exclude ordinary group labels such as "NA" only when the column is the group column.
        if c == group:
            found = [v for v in found if v.lower() in {"", "nan", "null", "none"}]
        if found:
            column_missing[c] = found

    # Units.
    units = extract_units(case, columns)
    alpha = extract_alpha(case, text)

    analyses = []
    seen_ids = set()

    def add_analysis(spec):
        if len(analyses) >= 90:
            warnings.append("Analysis cap (90) reached; some auto-selected analyses were omitted.")
            return False
        aid = spec.get("id")
        base = re.sub(r"[^A-Za-z0-9_]+", "_", str(aid or spec.get("type"))).strip("_") or "analysis"
        k = 1
        while base in seen_ids:
            k += 1
            base = f"{re.sub(r'[^A-Za-z0-9_]+', '_', str(aid or spec.get('type'))).strip('_')}_{k}"
        seen_ids.add(base)
        spec["id"] = base
        analyses.append(spec)
        return True

    # Descriptive: overall plus by-group (if a group exists).
    desc_cols = [c for c in numeric_cols if c not in {target} or True]
    if desc_cols:
        add_analysis({"id": "descriptive_overall", "type": "descriptive", "columns": desc_cols})
        if group:
            add_analysis({"id": "descriptive_by_group", "type": "descriptive",
                          "columns": desc_cols, "by": group})
    elif group:
        # Only a categorical group column: at least report counts via descriptive on a generated numeric 1.
        pass

    # Group comparison outcomes, prioritized by task mentions/target.
    selected_groups = None
    if group:
        levels = ordered_mentioned_levels(df[group], text)
        explicit_groups = deep_find_key(case, ["groups", "group_values", "group_levels", "levels"])
        all_levels = [str(x) for x in pd.unique(df[group].astype(str).str.strip()) if str(x) not in {"", "nan"}]
        if isinstance(explicit_groups, list) and len(explicit_groups) >= 2:
            selected_groups = [str(x) for x in explicit_groups if str(x) in all_levels]
            if len(selected_groups) != len(explicit_groups):
                warnings.append(f"Some requested groups are absent from data; available={all_levels}")
        elif len(levels) >= 2:
            selected_groups = levels
        if selected_groups and len(selected_groups) < 2:
            selected_groups = None

    if group and group in df.columns:
        outcomes = []
        for c in numeric_cols:
            vals = numeric_series(df[c])
            if vals.nunique(dropna=True) < 2:
                noninformative.append({"column": c, "reason": "constant numeric (skipped group test)"})
                continue
            score = 0
            if c == target:
                score += 50
            if c in mentions:
                score += mentions[c][0]
            if c not in outcomes:
                outcomes.append((score, c))
        outcomes.sort(reverse=True)
        # Use all numeric outcomes for small tables (<=16); otherwise task-mentioned + target + first 6.
        if len(outcomes) <= 16:
            chosen_outcomes = [c for _, c in outcomes]
        else:
            chosen_outcomes = [c for s, c in outcomes if s > 0 or c == target][:10]
            chosen_outcomes += [c for _, c in outcomes if c not in chosen_outcomes][:5]
        # Avoid running group compares when the task is clearly unrelated? The skill's contract
        # always includes group comparison when a group column exists.
        for c in chosen_outcomes:
            arrs = []
            labs = []
            for gv in (selected_groups or all_levels):
                v = numeric_series(df.loc[df[group].astype(str).str.strip() == gv, c]).dropna().to_numpy(dtype=float)
                if len(v) >= 2:
                    arrs.append(v)
                    labs.append(gv)
            if len(arrs) < 2:
                warnings.append(f"Skipped group comparison for {c}: fewer than two groups with n>=2.")
                continue
            method = choose_method(arrs, alpha)
            hint = requested_method(text, len(arrs))
            if hint:
                method = hint
                warnings.append(f"Task explicitly requests method '{hint}' for {c}; used as primary with diagnostics retained.")
            if ask_paired and paired:
                design = "paired"
                method = "paired_t" if method not in {"paired_t", "wilcoxon"} else method
            else:
                design = "independent"
            spec = {"id": f"compare_{safe_id(c)}", "type": "group_compare", "group": group,
                    "outcome": c, "design": design, "method": method, "posthoc": True}
            if design == "paired":
                spec["subject"] = paired["subject"]
            if selected_groups:
                spec["groups"] = selected_groups
            if method == "one_way_anova":
                spec["posthoc"] = "tukey"
            elif method == "kruskal":
                spec["posthoc"] = True
            elif method == "welch_anova":
                spec["posthoc"] = True
            add_analysis(spec)

    # Correlation pairs.
    corr_cols = [c for c in numeric_cols if c not in noninformative]
    pair_specs = []
    if target and len(corr_cols) >= 2:
        for c in corr_cols:
            if c != target and c in mentions:
                pair_specs.append((c, target))
        for c in corr_cols:
            if c != target and (c, target) not in pair_specs:
                pair_specs.append((c, target))
        pair_specs = pair_specs[:12]
    if ask_corr or any("correlation" in f["name"].lower() or "corr" in f["name"].lower()
                       for f in contract_info.get("fields", [])):
        if len(corr_cols) >= 2:
            if len(corr_cols) <= 8:
                all_pairs = list(itertools.combinations(corr_cols, 2))
            else:
                all_pairs = list(itertools.combinations(corr_cols[:8], 2))
            existing = {frozenset(p) for p in pair_specs}
            for p in all_pairs:
                if frozenset(p) not in existing:
                    pair_specs.append(p)
                    existing.add(frozenset(p))
            pair_specs = pair_specs[:40]
    corr_methods = ["pearson"]
    if re.search(r"(spearman|spearman rank|秩相关|斯皮尔曼)", text, re.I):
        corr_methods.append("spearman")
    # For target relationships, also compute rank correlation as a sensitivity check.
    for pair in pair_specs:
        methods = list(corr_methods)
        if target in pair and "spearman" not in methods:
            methods.append("spearman")
        for m in methods:
            add_analysis({"id": f"corr_{safe_id(pair[0])}_{safe_id(pair[1])}_{m[:3]}",
                          "type": "correlation", "x": pair[0], "y": pair[1], "method": m})

    # Regression (OLS).
    run_reg = bool(target and len(corr_cols) >= 2 and (
        ask_reg or any(k in f["name"].lower() for f in contract_info.get("fields", [])
                       for k in ("regress", "r_squared", "r2", "coefficient", "slope", "intercept"))
        or (group is None and TARGET_NAME_RE.search(target.lower()))))
    if run_reg:
        explicit_pred = deep_find_key(case, ["predictors", "features", "independent_variables",
                                              "covariates", "x_columns", "predictor_columns"])
        predictors = []
        if isinstance(explicit_pred, list):
            for p in explicit_pred:
                nm = p.get("name") if isinstance(p, dict) else p
                match = next((c for c in corr_cols if c.lower() == str(nm).lower() and c != target), None)
                if match and match not in predictors:
                    predictors.append(match)
        if not predictors:
            # Prefer predictors named in the task; otherwise all nonconstant numeric predictors.
            named = [c for c in corr_cols if c != target and c in mentions]
            others = [c for c in corr_cols if c != target and c not in named]
            predictors = named + others
        # Drop constant and near-perfectly collinear predictors to keep the design full rank.
        filtered = []
        for c in predictors:
            vals = numeric_series(df[c])
            if vals.nunique(dropna=True) < 2:
                continue
            if filtered:
                # Compare pairwise complete correlation with already included predictors.
                redundant = False
                for prev in filtered:
                    pair = pd.concat([numeric_series(df[prev]), vals], axis=1).dropna()
                    if len(pair) > 3 and pair.iloc[:, 0].nunique() > 1 and pair.iloc[:, 1].nunique() > 1:
                        try:
                            r = stats.pearsonr(pair.iloc[:, 0], pair.iloc[:, 1]).statistic
                            if abs(r) >= 0.999:
                                redundant = True
                                break
                        except Exception:
                            pass
                if redundant:
                    warnings.append(f"Predictor {c!r} is nearly perfectly collinear with an earlier predictor; omitted from OLS.")
                    continue
            filtered.append(c)
        if len(filtered) > 12:
            warnings.append(f"OLS uses the first 12 of {len(filtered)} predictors; edit the plan to change the set.")
            filtered = filtered[:12]
        if filtered:
            add_analysis({"id": "ols_regression", "type": "regression", "outcome": target,
                          "predictors": filtered})
        else:
            warnings.append("Regression was requested but no valid predictors remained.")

    # Contingency tables.
    cat_for_cont = [c for c in categorical_cols if c != group] or categorical_cols
    if ask_cont and len(cat_for_cont) >= 2:
        pairs = list(itertools.combinations(cat_for_cont, 2))[:4]
        for a, b in pairs:
            add_analysis({"id": f"contingency_{safe_id(a)}_{safe_id(b)}", "type": "contingency",
                          "row": a, "column": b})

    # Fallback: if only a categorical group exists, still run descriptive counts in a synthetic way is not
    # supported; emit a clean warning rather than inventing numbers.
    if not analyses and not group:
        # Last resort: descriptive on first numeric; if none, only figures/report with limitations.
        pass

    # Figures.
    figures = []
    lang_zh = bool(CJK_RE.search(task_text))
    box_outcomes = []
    for a in analyses:
        if a["type"] == "group_compare" and a.get("design") == "independent":
            if a["outcome"] not in box_outcomes:
                box_outcomes.append(a["outcome"])
    # Prioritize target / task-mentioned outcomes.
    box_outcomes.sort(key=lambda c: (-(50 if c == target else 0) - (mentions.get(c, (0, 0))[0]), c))
    box_outcomes = box_outcomes[:3]
    if group and box_outcomes:
        panels = []
        for i, outcome in enumerate(box_outcomes):
            panel = {"id": f"panel_{safe_id(outcome)}", "label": chr(65 + i), "type": "box",
                     "x": group, "y": outcome, "title": f"{outcome} by {group}",
                     "significance": "auto" if len(selected_groups or all_levels) <= 5 else []}
            if selected_groups:
                panel["where"] = {group: selected_groups}
            panels.append(panel)
        figures.append({
            "id": "group_comparison", "ncols": min(3, len(panels)),
            "caption": ("组间分布比较：箱线图显示中位数、四分位距与全部原始观测；显著性括号由同一份统计结果自动回填。"
                        if lang_zh else
                        "Group distributions: boxplots show median, IQR and all observations; brackets are filled from the same analysis results."),
            "panels": panels,
        })
    # Scatter with fit line and distribution of target/primary outcome.
    if target and len(corr_cols) >= 2:
        scat_x = next((c for c in corr_cols if c != target and c in mentions), None)
        if scat_x is None:
            scat_x = next((c for c in corr_cols if c != target), None)
        if scat_x:
            panels = [{"id": "scatter", "label": "A", "type": "scatter", "x": scat_x, "y": target,
                       "fit_line": True, "color": group if group else None,
                       "title": f"{target} vs {scat_x}"}]
            panels[0] = {k: v for k, v in panels[0].items() if v is not None}
            panels.append({"id": "target_hist", "label": "B", "type": "hist", "x": target,
                           "bins": 20, "title": f"Distribution of {target}"})
            figures.append({
                "id": "target_relationship", "ncols": 2,
                "caption": ("目标变量与主要预测变量的散点关系（含同源 OLS 拟合线）及目标变量分布。"
                            if lang_zh else
                            "Target vs leading predictor with a same-source OLS fit line, and the target distribution."),
                "panels": panels,
            })
    # Correlation heatmap for >=3 numeric columns when correlation is requested or >=4 numeric exist.
    if len(corr_cols) >= 3 and (ask_corr or target):
        hm_cols = corr_cols[:10]
        figures.append({
            "id": "correlation_heatmap", "ncols": 1,
            "caption": ("数值变量 Pearson 相关热图；数值与颜色同源，仅表示关联而非因果。"
                        if lang_zh else
                        "Pearson correlation heatmap for numeric variables; associations, not causation."),
            "panels": [{"id": "heatmap", "label": "A", "type": "correlation",
                        "columns": hm_cols, "method": "pearson"}],
        })
    elif not figures and corr_cols:
        figures.append({
            "id": "distribution", "ncols": 1,
            "caption": ("主要数值变量的分布。" if lang_zh else "Distribution of the primary numeric variable."),
            "panels": [{"id": "hist", "label": "A", "type": "hist", "x": corr_cols[0], "bins": 20}],
        })
    # Cap publication figures at 4 panels/figures to keep runtime and package small.
    figures = figures[:4]

    plan = {
        "case_id": find_case_id(case),
        "input_dir": str(Path(input_dir).resolve()),
        "source": source,
        "columns": columns,
        "numeric_columns": numeric_cols,
        "categorical_columns": categorical_cols,
        "group_column": group,
        "target_column": target,
        "units": units,
        "missing_values": global_missing,
        "column_missing_values": column_missing,
        "dedup": dedup,
        "alpha": alpha,
        "seed": 20261216,
        "analyses": analyses,
        "style": {"formats": ["svg", "png"], "dpi": 300, "font_family": "auto",
                  "panel_width_mm": 89, "panel_height_mm": 60},
        "figures": figures,
        "language": "zh" if lang_zh else "en",
        "source_row_base": 2 if (source.get("kind") == "table" and source.get("header", True)) else 1,
    }
    if source.get("kind") == "table":
        plan["source_header"] = source.get("header")
        plan["source_names"] = source.get("names")
    context = {
        "generated_utc": utcnow(),
        "case_path": str(Path(case_path).resolve()),
        "input_dir": str(Path(input_dir).resolve()),
        "case_id": plan["case_id"],
        "task_text": task_text,
        "contract": {k: contract_info.get(k) for k in ("mode", "field_names", "required_field_names", "requirements")},
        "source_candidates": [{"path": c["path"], "priority": c["priority"], "kind": c.get("kind"),
                               "rows": c.get("rows"), "cols": c.get("cols"), "why": c.get("why")}
                              for c in candidates[:8]],
        "source_selected": source,
        "source_meta": {k: v for k, v in source_meta.items() if k in ("encoding", "delimiter", "header", "names", "rows", "cols")},
        "rows": int(df.shape[0]),
        "cols": int(df.shape[1]),
        "columns": columns,
        "numeric_columns": numeric_cols,
        "categorical_columns": categorical_cols,
        "noninformative": noninformative,
        "mentions": {k: {"score": v[0], "position": v[1]} for k, v in mentions.items()},
        "group_column": group,
        "group_candidates": group_candidates[:8],
        "selected_groups": selected_groups,
        "target_column": target,
        "paired": paired,
        "intent": {"group": ask_group, "correlation": ask_corr, "regression": ask_reg,
                   "descriptive": ask_desc, "contingency": ask_cont, "paired": ask_paired},
        "dedup": {"policy": dedup, "reason": dedup_reason, "exact_duplicates_in_raw": exact_dups},
        "missing": {"global": global_missing, "per_column": column_missing},
        "alpha": alpha,
        "analyses_requested": [a["id"] + ":" + a["type"] for a in analyses],
        "figures_requested": [f["id"] for f in figures],
        "warnings": warnings,
    }
    return plan, context


def requested_method(text, k):
    """Honor an explicitly requested test; otherwise return None for assumption-gated choice."""
    low = (text or "").casefold()
    if re.search(r"kruskal|克鲁斯卡尔|non[- ]?parametric|非参数", low):
        return "kruskal" if k > 2 else "mannwhitney"
    if re.search(r"mann[- ]?whitney|wilcoxon[- ]?rank|曼[- ]?惠特尼", low):
        return "mannwhitney" if k <= 2 else "kruskal"
    if re.search(r"wilcoxon|威尔科克森", low):
        return "wilcoxon"
    if re.search(r"welch|韦尔奇", low):
        return "welch_t" if k <= 2 else "welch_anova"
    if k > 2 and re.search(r"one[- ]?way\s+anova|\banova\b|方差分析", low):
        return "one_way_anova"
    if k <= 2 and re.search(r"student(?:'s)?\s+t|student[- ]?t|配对\s*t|\bt[- ]?test\b", low):
        return "student_t"
    return None


def choose_method(arrays, alpha):
    """Assumption-gated choice for an independent group comparison.

    Uses classical Student/ANOVA when normality (for small groups) and equal
    variance are not rejected; Welch otherwise; rank tests when distributional
    assumptions are clearly violated in small samples.
    """
    k = len(arrays)
    if k < 2:
        return "welch_t" if k == 2 else "one_way_anova"
    n_total = sum(len(a) for a in arrays)
    # Levene test (median-centered is robust).
    try:
        lev_p = float(stats.levene(*arrays, center="median").pvalue)
    except Exception:
        lev_p = 1.0
    normal_ok = True
    if n_total < 500:  # with larger samples rely on CLT rather than Shapiro power
        for a in arrays:
            if 3 <= len(a) <= 5000:
                try:
                    if len(a) > 2 and np.ptp(a) > 0:
                        if float(stats.shapiro(a).pvalue) < alpha:
                            normal_ok = False
                            break
                except Exception:
                    pass
    if k == 2:
        if not normal_ok:
            return "mannwhitney"
        if lev_p >= alpha:
            return "student_t"
        return "welch_t"
    if not normal_ok:
        return "kruskal"
    if lev_p >= alpha:
        return "one_way_anova"
    return "welch_anova"


def safe_id(name):
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(name)).strip("_").lower()
    return s[:60] or "x"


def main():
    ap = argparse.ArgumentParser(description="Infer a transparent analysis plan from real inputs.")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--task", default="/input/task.md")
    ap.add_argument("--input", dest="input_dir", default=None)
    ap.add_argument("--out", default="/app/work/pipeline_plan.auto.json")
    ap.add_argument("--context", default=None)
    ap.add_argument("--work", default="/app/work")
    args = ap.parse_args()

    case_path = Path(args.case)
    if not case_path.is_file():
        print(f"ERROR: case.json not found: {case_path}")
        return 1
    case = read_json(case_path)
    input_dir = Path(args.input_dir) if args.input_dir else (case_path.parent if case_path.parent.is_dir() else Path("/input"))
    if not input_dir.is_dir():
        input_dir = case_path.parent
    task_text = collect_task_text(case, args.task)
    if not task_text:
        print("WARNING: task.md is empty or missing; planning from case.json only.")
    # Contract: case first, then a JSON block in task.md as fallback.
    raw_contract = find_contract(case)
    if raw_contract is None:
        raw_contract = parse_contract_from_task(task_text)
    contract_info = extract_contract(raw_contract)
    try:
        plan, context = build_plan(case, task_text, contract_info, input_dir, case_path, Path(args.work))
    except Exception as exc:
        print(f"ERROR: auto planning failed: {type(exc).__name__}: {exc}")
        # Write a diagnostic context for the agent instead of crashing silently.
        diag = {"generated_utc": utcnow(), "case_path": str(case_path), "input_dir": str(input_dir),
                "error": f"{type(exc).__name__}: {exc}", "contract": contract_info}
        if args.context:
            atomic_json(args.context, diag)
        return 2
    out = Path(args.out)
    atomic_json(out, plan)
    context_path = Path(args.context) if args.context else out.with_name(out.stem + ".context.json")
    atomic_json(context_path, context)
    print(json.dumps({
        "plan": str(out), "context": str(context_path),
        "case_id": plan.get("case_id"), "source": plan.get("source", {}).get("path"),
        "rows": context.get("source_meta", {}).get("rows"),
        "columns": len(context.get("columns", [])),
        "numeric": len(context.get("numeric_columns", [])),
        "group_column": context.get("group_column"),
        "target_column": context.get("target_column"),
        "analyses": len(plan.get("analyses", [])),
        "figures": len(plan.get("figures", [])),
        "warnings": context.get("warnings", []),
    }, ensure_ascii=False, indent=2))
    return 0 if plan.get("analyses") or plan.get("figures") else 3


if __name__ == "__main__":
    raise SystemExit(main())
