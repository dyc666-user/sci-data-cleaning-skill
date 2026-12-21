#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared stdlib-only helpers for the multistep analysis skill.

No third-party imports here: build_result.py must remain usable in a minimal
Python environment. Table readers live in table_io.py.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_META = {
    "$schema", "$id", "$defs", "definitions", "properties", "required", "allOf",
    "anyOf", "oneOf", "not", "if", "then", "else", "dependentRequired", "items",
    "additionalProperties", "patternProperties", "minProperties", "maxProperties",
    "title", "description", "type", "format", "default", "examples", "enum",
    "const", "nullable", "version", "$comment",
}
DATA_SUFFIXES = {
    ".csv", ".tsv", ".txt", ".dat", ".data", ".json", ".jsonl",
    ".db", ".sqlite", ".sqlite3", ".xlsx",
}
JSON_TYPES = {
    "string": "string", "str": "string", "text": "string", "path": "string",
    "file": "string", "filename": "string", "object": "object", "dict": "object",
    "mapping": "object", "array": "array", "list": "array", "vector": "array",
    "integer": "integer", "int": "integer", "number": "number", "float": "number",
    "double": "number", "boolean": "boolean", "bool": "boolean", "null": "null",
}


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def safe_json_value(value):
    """Convert numpy/pandas scalars and non-finite numbers to JSON-safe values."""
    try:
        import numpy as np  # optional; only used when available
        if isinstance(value, np.integer):
            return int(value)
        if isinstance(value, np.floating):
            value = float(value)
        if isinstance(value, np.bool_):
            return bool(value)
    except Exception:
        pass
    if isinstance(value, float):
        return value if value == value and abs(value) != float("inf") else None
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): safe_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [safe_json_value(v) for v in value]
    return str(value)


def atomic_write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def atomic_json(path, value):
    atomic_write_text(path, json.dumps(safe_json_value(value), ensure_ascii=False,
                                      indent=2, allow_nan=False) + "\n")


def deep_find_key(obj, keys):
    """Return the first value whose key matches any of keys (depth-first)."""
    wanted = {str(k).lower() for k in keys}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in wanted:
                return v
        for v in obj.values():
            found = deep_find_key(v, keys)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = deep_find_key(v, keys)
            if found is not None:
                return found
    return None


def find_case_id(case):
    if isinstance(case, dict):
        for key in ("case_id", "caseId", "caseID", "id"):
            if key in case and isinstance(case[key], (str, int, float)):
                return case[key]
        for v in case.values():
            if isinstance(v, (dict, list)):
                cid = find_case_id(v)
                if cid is not None:
                    return cid
    elif isinstance(case, list):
        for v in case:
            cid = find_case_id(v)
            if cid is not None:
                return cid
    return None


def find_contract(case):
    """Locate the case output contract without mistaking unrelated 'output' keys."""
    if isinstance(case, dict):
        for key in ("output_contract", "outputContract", "outputContractFields",
                    "result_contract", "contract"):
            if key in case:
                return case[key]
        for v in case.values():
            if isinstance(v, (dict, list)):
                found = find_contract(v)
                if found is not None:
                    return found
    elif isinstance(case, list):
        for v in case:
            found = find_contract(v)
            if found is not None:
                return found
    return None


def _resolve_ref(node, root, seen=None):
    seen = set() if seen is None else seen
    if not isinstance(node, dict):
        return node
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        parts = ref[2:].split("/")
        target = root
        for part in parts:
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(target, dict) and part in target:
                target = target[part]
            else:
                return node
        if ref in seen:
            return node
        seen.add(ref)
        merged = dict(_resolve_ref(target, root, seen) or {})
        merged.update({k: v for k, v in node.items() if k != "$ref"})
        return merged
    return node


def _merge_allof(node, root):
    node = _resolve_ref(node, root) or {}
    if not isinstance(node, dict):
        return {}
    merged = {k: v for k, v in node.items() if k != "allOf"}
    props = dict(node.get("properties", {}) or {})
    required = list(node.get("required", []) or [])
    for part in node.get("allOf", []) or []:
        sub = _merge_allof(part, root)
        props.update(sub.get("properties", {}) or {})
        required.extend(sub.get("required", []) or [])
        for k, v in sub.items():
            if k not in {"properties", "required", "allOf"} and k not in merged:
                merged[k] = v
    if props:
        merged["properties"] = props
    if required:
        merged["required"] = list(dict.fromkeys(required))
    return merged


def _type_of(schema):
    if not isinstance(schema, dict):
        return None
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), t[0] if t else None)
    if isinstance(t, str):
        return JSON_TYPES.get(t.lower(), t.lower())
    if "enum" in schema and isinstance(schema["enum"], list):
        vals = [x for x in schema["enum"] if x is not None]
        if vals:
            if all(isinstance(x, bool) for x in vals):
                return "boolean"
            if all(isinstance(x, int) and not isinstance(x, bool) for x in vals):
                return "integer"
            if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in vals):
                return "number"
            if all(isinstance(x, str) for x in vals):
                return "string"
    if "properties" in schema:
        return "object"
    if "items" in schema:
        return "array"
    return None


def _schema_fields(schema, root, required=None, prefix=""):
    schema = _merge_allof(schema, root)
    if not isinstance(schema, dict):
        return []
    required_set = set(schema.get("required", []) or required or [])
    props = schema.get("properties")
    fields = []
    if isinstance(props, dict) and props:
        for name, pspec in props.items():
            pspec = _resolve_ref(pspec, root) or {}
            spec = {
                "name": str(name), "path": prefix + str(name),
                "type": _type_of(pspec), "required": (name in required_set),
                "description": pspec.get("description") if isinstance(pspec, dict) else None,
                "enum": pspec.get("enum") if isinstance(pspec, dict) else None,
                "schema": pspec if isinstance(pspec, dict) else {},
            }
            fields.append(spec)
        return fields
    # Some schemas list required names without properties: still expose them.
    for name in schema.get("required", []) or []:
        fields.append({"name": str(name), "path": prefix + str(name), "type": None,
                       "required": True, "description": None, "enum": None, "schema": {}})
    return fields


def _looks_like_json_schema(obj):
    if not isinstance(obj, dict):
        return False
    return any(k in obj for k in ("$schema", "properties", "$defs", "definitions", "allOf", "oneOf", "anyOf")) and not (
        isinstance(obj.get("fields"), (dict, list)) and "properties" not in obj
    )


def _normalize_type_hint(value):
    if isinstance(value, str):
        v = value.strip().lower()
        # Handle hints such as "int, rows after cleaning" or "list[str]".
        for token in re.split(r"[^a-z_]+", v):
            if token in JSON_TYPES:
                return JSON_TYPES[token]
            if token in {"integer", "int64", "int32"}:
                return "integer"
            if token in {"float64", "float"}:
                return "number"
        if v.startswith("list") or v.startswith("["):
            return "array"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        if "type" in value:
            return _normalize_type_hint(value.get("type"))
        if "properties" in value:
            return "object"
        return "object"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return None


def _list_contract(items):
    fields, requirements, specs = [], [], []
    for idx, item in enumerate(items):
        if isinstance(item, str):
            s = item.strip()
            if not s:
                continue
            if len(s) <= 96 and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.\-]*", s):
                fields.append({"name": s, "path": s, "type": None, "required": True,
                               "description": None, "enum": None, "schema": {}})
            else:
                requirements.append(s)
        elif isinstance(item, dict):
            name = item.get("name") or item.get("field") or item.get("key") or item.get("id")
            if isinstance(name, str) and name.strip():
                specs.append(name.strip())
                fields.append({
                    "name": name.strip(), "path": name.strip(),
                    "type": _normalize_type_hint(item.get("type") or item.get("dtype")),
                    "required": bool(item.get("required", True)),
                    "description": item.get("description") or item.get("desc"),
                    "enum": item.get("enum"),
                    "schema": item.get("schema") if isinstance(item.get("schema"), dict) else {},
                })
            elif item.get("description") or item.get("question"):
                requirements.append(str(item.get("description") or item.get("question")))
    return fields, requirements


def extract_contract(contract):
    """Normalize dict/list/JSON-Schema/string contracts.

    Returns a dict with mode, fields (list of specs), requirements, field_names,
    required_field_names. Never returns schema meta-keys as fields.
    """
    out = {"mode": "none", "fields": [], "requirements": [],
           "field_names": [], "required_field_names": []}
    if contract is None:
        return out
    if isinstance(contract, str):
        out["mode"] = "text"
        if contract.strip():
            out["requirements"] = [contract.strip()]
        return out
    if isinstance(contract, list):
        out["mode"] = "field_list"
        fields, req = _list_contract(contract)
        out["fields"] = fields
        out["requirements"] = req
    elif isinstance(contract, dict):
        # Wrapper keys commonly used by case authors.
        for key in ("fields", "outputs", "expected_fields", "required_fields",
                    "required_outputs", "artifacts"):
            if key in contract and isinstance(contract[key], (list, dict)):
                inner = contract[key]
                if isinstance(inner, dict) and not _looks_like_json_schema(inner) and "properties" not in inner:
                    # A field list wrapped in a dict: e.g. {"fields": {...}}.
                    inner = [{"name": k, "type": v} for k, v in inner.items()]
                sub = extract_contract(inner)
                out.update({k: sub[k] for k in ("fields", "requirements", "mode")})
                break
        if not out["fields"] and not out["requirements"]:
            if _looks_like_json_schema(contract):
                out["mode"] = "json_schema"
                out["fields"] = _schema_fields(contract, contract)
            else:
                out["mode"] = "kv_dict"
                # A dict whose values are schema-like objects.
                if isinstance(contract.get("properties"), dict):
                    out["fields"] = _schema_fields(contract, contract)
                else:
                    specs = []
                    for k, v in contract.items():
                        if str(k).startswith("$") or str(k) in SCHEMA_META:
                            continue
                        specs.append({"name": str(k), "path": str(k),
                                      "type": _normalize_type_hint(v.get("type") if isinstance(v, dict) else v),
                                      "required": bool(v.get("required", True)) if isinstance(v, dict) else True,
                                      "description": (v.get("description") if isinstance(v, dict) else (v if isinstance(v, str) else None)),
                                      "enum": v.get("enum") if isinstance(v, dict) else None,
                                      "schema": v if isinstance(v, dict) else {}})
                    out["fields"] = specs
    else:
        out["mode"] = "text"
        out["requirements"] = [str(contract)]
    seen, fields = set(), []
    for f in out["fields"]:
        if f["name"] not in seen and f["name"] not in SCHEMA_META:
            seen.add(f["name"])
            fields.append(f)
    out["fields"] = fields
    out["field_names"] = [f["name"] for f in fields]
    out["required_field_names"] = [f["name"] for f in fields if f.get("required")]
    return out


def parse_contract_from_task(task_text):
    """Best-effort extraction of a JSON contract block from task.md."""
    if not isinstance(task_text, str) or "output_contract" not in task_text:
        return None
    for match in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", task_text, re.S | re.I):
        try:
            obj = json.loads(match.group(1))
        except Exception:
            continue
        if isinstance(obj, dict):
            if "output_contract" in obj or "outputContract" in obj:
                return find_contract(obj)
            if any(k in obj for k in ("properties", "required", "$schema")):
                return obj
    return None


# --- vocabulary normalization for contract binding -------------------------
CJK_TOKENS = {
    "行数": "rows", "记录数": "rows", "观测数": "rows", "样本量": "n",
    "原始": "raw", "输入": "input", "清洗": "clean", "清理": "clean", "分析": "analysis",
    "缺失": "missing", "缺省": "missing", "重复": "duplicate", "重复行": "duplicate",
    "异常": "outlier", "离群": "outlier", "均值": "mean", "平均数": "mean",
    "标准差": "sd", "中位数": "median", "最小值": "min", "最大值": "max",
    "相关": "correlation", "相关系数": "correlation", "皮尔逊": "pearson",
    "斯皮尔曼": "spearman", "回归": "regression", "系数": "coefficient",
    "截距": "intercept", "斜率": "slope", "决定系数": "r_squared",
    "检验": "test", "统计量": "statistic", "p值": "p", "显著性": "p",
    "图": "figure", "图表": "figures", "报告": "report", "来源": "sources",
    "证据": "evidence", "不确定性": "uncertainty", "限制": "limitations",
    "变更": "change", "变化": "change", "日志": "log", "字段": "columns",
    "列": "columns", "变量": "variables", "分组": "group", "组": "group",
    "目标": "target", "结果": "result", "状态": "status", "摘要": "summary",
}

TOKEN_SYNONYMS = [
    (r"^(n|num|number|count|total|length|size)$", "n"),
    (r"^(row|rows|record|records|observation|observations|line|lines)$", "rows"),
    (r"^(raw|original|input|before)$", "raw"),
    (r"^(clean|cleaned|cleaned_|analyzable|analysable|analyzed|after)$", "clean"),
    (r"^(duplicate|duplicates|duplicated|dup|dups)$", "duplicate"),
    (r"^(missing|missing_|na|nan|null|nulls)$", "missing"),
    (r"^(outlier|outliers|anomaly|anomalies|flag|flagged)$", "outlier"),
    (r"^(feature|features|column|columns|variable|variables|field|fields)$", "column"),
    (r"^(p|pvalue|p_value|pval|sig|significance)$", "p"),
    (r"^(stat|statistic|test_statistic|teststat|value_stat)$", "statistic"),
    (r"^(r2|rsq|rsquared|r_square|r_squared)$", "r2"),
    (r"^(sd|std|stdev|stddev|standard_deviation)$", "sd"),
    (r"^(avg|average|mean|expectation)$", "mean"),
    (r"^(min|minimum)$", "min"),
    (r"^(max|maximum)$", "max"),
    (r"^(corr|correlation|correlation_coefficient|pearson_r|pearson)$", "correlation"),
    (r"^(beta|coef|coefs|coefficient|coefficients|slope|estimate)$", "coefficient"),
    (r"^(figure|figures|plot|plots|chart|charts|image|images)$", "figure"),
    (r"^(report|report_path|report_file|markdown)$", "report"),
    (r"^(source|sources|input_files|inputs)$", "sources"),
    (r"^(dof|df|degrees_of_freedom)$", "df"),
    (r"^(group|groups|grouping|by)$", "group"),
    (r"^(target|outcome|response|dependent|y)$", "target"),
    (r"^(predictor|predictors|feature|features|x)$", "predictor"),
]
SYNONYM_RE = [(re.compile(p), repl) for p, repl in TOKEN_SYNONYMS]


def norm_key(name):
    s = str(name)
    s = s.replace("²", "2").replace("%", "pct").replace("≥", "ge").replace("≤", "le")
    # Translate common Chinese scientific field words before tokenization.
    for zh, en in sorted(CJK_TOKENS.items(), key=lambda kv: -len(kv[0])):
        if zh in s:
            s = s.replace(zh, "_" + en + "_")
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", s)
    s = s.lower()
    s = re.sub(r"[^\w]+", "_", s, flags=re.UNICODE)
    s = re.sub(r"_+", "_", s).strip("_")
    return s


def key_tokens(name):
    s = norm_key(name)
    raw = [t for t in s.split("_") if t]
    out = []
    for t in raw:
        for rx, repl in SYNONYM_RE:
            if rx.match(t):
                t = repl
                break
        if t and t not in out:
            out.append(t)
    return out
