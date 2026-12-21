#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""draft_rules.py — 从数据字典生成 rules.json 草稿（建议性，需 Agent 按工单复核）。

把字典中的字段名/类型/单位/范围/缺失码/主键逐条翻译成 clean_table 规则，每条带
source=<字典文件>:<字段>。**草稿不是答案**：单位换算因子、编码、脚注行、去重动作等
字典未给出的信息不会被猜测，而是列入 `_draft.todo` 由 Agent 依据工单填写。

用法:
    python draft_rules.py --dictionary DICT.(csv|tsv|xlsx|json|md) [--input RAW.csv]
        [--profile PROFILE.json] --out /app/work/rules_draft.json

字典列名按别名识别（不区分大小写）：field/column/variable/字段/列名/变量；
label/full_name/名称；unit/单位；type/dtype/类型；min/下限；max/上限；
missing/sentinel/na_values/缺失值；key/primary_key/unique/主键；description/说明。
退出码: 0 生成草稿; 1 文件/参数错误。仅依赖标准库 + table_io。
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import table_io  # noqa: E402

ALIASES = {
    "field": ["field", "column", "col", "variable", "var", "field_name", "column_name", "字段", "列名", "变量", "字段名"],
    "label": ["label", "full_name", "long_name", "display_name", "名称", "中文名", "全称"],
    "unit": ["unit", "units", "unit_of_measure", "单位"],
    "type": ["type", "dtype", "data_type", "类型", "数据类型"],
    "min": ["min", "minimum", "lower", "lower_bound", "lo", "min_value", "最小值", "下限"],
    "max": ["max", "maximum", "upper", "upper_bound", "hi", "max_value", "最大值", "上限"],
    "missing": ["missing", "missing_value", "missing_values", "sentinel", "sentinels", "na", "na_values",
                "null_values", "缺失值", "缺失码", "缺失标记"],
    "key": ["key", "primary_key", "pk", "unique", "is_key", "identifier", "主键", "唯一键", "是否主键"],
    "description": ["description", "desc", "note", "notes", "definition", "def", "说明", "描述", "定义"],
}
NUMERIC_TYPE_RE = re.compile(r"(?i)(num|int|float|double|real|decimal|continuous|数值|数字|整数|浮点|连续|计量)")
BLANKS = {"", "na", "n/a", "-", "—", "none", "null", "not applicable", "不适用"}


def norm_header(name):
    return re.sub(r"[\s\-_/]+", "_", str(name or "").strip().lower())


def map_columns(header):
    mapping = {}
    normed = [norm_header(h) for h in header]
    for role, aliases in ALIASES.items():
        for alias in aliases:
            if alias in normed:
                mapping[role] = normed.index(alias)
                break
    return mapping


def split_list(value):
    # 缺失码列里的 "N/A"/"NA" 本身就是哨兵，不能按空白过滤；整格为空时由调用方跳过
    return [p.strip() for p in re.split(r"[;|,，；、]", str(value or "")) if p.strip()]


def to_bound(value):
    s = str(value or "").strip()
    if s.lower() in BLANKS:
        return None
    try:
        return float(s) if "." in s or "e" in s.lower() else int(s)
    except ValueError:
        return None


def parse_number_type(value, unit):
    return bool(NUMERIC_TYPE_RE.search(str(value or ""))) or bool(str(unit or "").strip())


def load_dictionary(path):
    if path.lower().endswith(".json"):
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            for key in ("fields", "columns", "variables", "dictionary", "items"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
        if not isinstance(data, list):
            raise ValueError("dictionary JSON must be a list of field records or contain a 'fields' list")
        header = sorted({k for row in data if isinstance(row, dict) for k in row})
        rows = [[str(row.get(h, "")) for h in header] for row in data if isinstance(row, dict)]
        return header, rows, "json"
    table = table_io.read_table(path)
    if not table["rows"]:
        raise ValueError("dictionary table is empty")
    return table["rows"][0], table["rows"][1:], table["format"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dictionary", required=True)
    ap.add_argument("--input", help="原始表（用于核对字典字段与表头是否对应）")
    ap.add_argument("--profile", help="profile_table.py 输出（提供建议性哨兵值与编码提示）")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    try:
        header, records, fmt = load_dictionary(args.dictionary)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read dictionary: {exc}", file=sys.stderr)
        return 1
    mapping = map_columns(header)
    if "field" not in mapping:
        print(f"ERROR: no field/column name header found in dictionary; headers={header}", file=sys.stderr)
        return 1
    base = os.path.basename(args.dictionary)

    rules = {"encoding": "auto", "delimiter": "auto", "header_row": 0, "sentinels": [],
             "keep_raw_columns": True, "columns": {}, "dedup": {}}
    todo, keys, seen, unmatched = [], [], set(), []
    for i, rec in enumerate(records, start=2):
        get = lambda role: (rec[mapping[role]] if role in mapping and mapping[role] < len(rec) else "")  # noqa: E731
        field = get("field").strip()
        if not field or field.lower() in BLANKS:
            continue
        if field in seen:
            todo.append(f"dictionary row {i}: duplicate field {field!r}; second entry skipped")
            continue
        seen.add(field)
        unit, label, typ = get("unit").strip(), get("label").strip(), get("type").strip()
        col = {"source": f"{base}:{field}"}
        if label and label != field:
            col["rename"] = label
        if parse_number_type(typ, unit):
            col["type"] = "number"
        if unit:
            col["unit_from"] = unit
        lo, hi = to_bound(get("min")), to_bound(get("max"))
        if lo is not None or hi is not None:
            col["range"] = [lo, hi]
            col["range_basis"] = "pre_conversion"  # 字典阈值按来源单位给出；若工单要求换算后口径再改
        sentinels = split_list(get("missing"))
        if sentinels:
            col["sentinels"] = sentinels
        if get("key").strip().lower() in {"y", "yes", "true", "1", "是", "主键"}:
            keys.append(field)
        rules["columns"][field] = col

    # 表头对照：字典字段是否出现在原始表中
    input_header = None
    if args.input:
        try:
            input_header = table_io.read_table(args.input)["rows"][0]
        except Exception as exc:  # 原始表暂不可读时不阻断草稿
            todo.append(f"input could not be read for header check: {exc}")
    if input_header is not None:
        unmatched = sorted(set(rules["columns"]) - set(input_header))
        missing_in_dict = [h for h in input_header if h not in rules["columns"]]
        if unmatched:
            todo.append(f"dictionary fields absent from input header: {unmatched}")
        if missing_in_dict:
            todo.append(f"input columns without dictionary entry (decide: flag-only or add rule): {missing_in_dict}")
    if keys:
        rules["record_id_column"] = keys[0]
        rules["dedup"] = {"keys": keys, "action": "flag_only", "on_conflict": "flag",
                          "source": f"{base}:{','.join(keys)}"}
    todo.insert(0, "review every rule against the workorder; add unit_to/unit_factor (or unit_map) only where the workorder/dictionary states both units")
    todo.insert(1, "set encoding/delimiter/header_row and footer_pattern/skip_rows from the actual file (see profile)")
    todo.insert(2, "dedup.action stays flag_only unless the workorder explicitly requires dropping duplicates")
    suggestions = {}
    if args.profile and os.path.isfile(args.profile):
        try:
            prof = json.load(open(args.profile, encoding="utf-8"))
            for c in prof.get("columns", []):
                if c.get("sentinel_values"):
                    suggestions[c["column"]] = c["sentinel_values"]
            if prof.get("recommended_encoding") and prof["recommended_encoding"] not in ("utf-8", "utf-8-sig"):
                todo.append(f"profile recommends encoding {prof['recommended_encoding']!r}; confirm via workorder/evidence")
            if prof.get("suspected_note_rows"):
                todo.append(f"profile suspects note rows: {[r['row'] for r in prof['suspected_note_rows']]}; "
                            "set footer_pattern or skip_rows accordingly")
        except (OSError, json.JSONDecodeError) as exc:
            todo.append(f"profile not usable: {exc}")
    rules["_draft"] = {"generated_by": "draft_rules.py", "dictionary": base, "dictionary_format": fmt,
                       "dictionary_fields": len(rules["columns"]), "todo": todo,
                       "suggested_sentinels_from_profile (confirm before use)": suggestions}
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(rules, fh, ensure_ascii=False, indent=2)
    print(f"OK draft -> {args.out} fields={len(rules['columns'])} keys={keys} todo={len(todo)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
