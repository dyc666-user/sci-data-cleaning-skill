#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""clean_table.py — 规则驱动的科研表格确定性清洗引擎。

只执行 rules.json 显式声明的修复动作；未声明的异常一律 flag 保留原值。
绝不填补缺失/无效值（no imputation），绝不静默修改：每个改动与标记都写入
change_log.jsonl，质量报告数字全部由最终结果重算。

用法:
    python clean_table.py --input RAW --rules RULES.json --outdir DIR [--case-id ID]

退出码: 0 成功; 1 参数/文件/规则错误; 2 输入无法解码。
仅依赖 Python 标准库 (>=3.8)。rules.json 格式见 references/rules-config.md。
"""
import argparse
import csv
import hashlib
import io
import json
import os
import platform
import re
import shutil
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import table_io  # noqa: E402

ENGINE_VERSION = "3.0.0"

NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
SEP_GROUP_RE = re.compile(r"^[+-]?\d{1,3}([,  ]\d{3})+(\.\d+)?([eE][+-]?\d+)?$")
FULLWIDTH_MAP = {ord(c): ord("0") + i for i, c in enumerate("０１２３４５６７８９")}
FULLWIDTH_MAP.update({ord("．"): ord("."), ord("，"): ord(","), ord("％"): ord("%"),
                      ord("－"): ord("-"), ord("＋"): ord("+")})


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    with open(path, "rb") as fh:
        return sha256_bytes(fh.read())


def write_missing_svg(col_report, path, title):
    """逐字段缺失率（清洗前/后）条形图，纯标准库 SVG，确定性输出。"""
    from xml.sax.saxutils import escape
    cols = list(col_report.items())
    row_h, left, top, width = 34, 260, 50, 720
    height = top + row_h * max(1, len(cols)) + 40
    max_rate = max([1e-9] + [c.get("missing_rate_before", 0) for _, c in cols] + [c.get("missing_rate", 0) for _, c in cols])
    bar_max = width - left - 120
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" font-family="Arial, sans-serif" font-size="13">',
             f'<rect width="100%" height="100%" fill="white"/>',
             f'<text x="20" y="28" font-size="16" font-weight="bold">{escape(title)}</text>',
             f'<rect x="{left}" y="34" width="12" height="12" fill="#9aa5b1"/><text x="{left + 18}" y="45">before</text>',
             f'<rect x="{left + 90}" y="34" width="12" height="12" fill="#1f7a8c"/><text x="{left + 108}" y="45">after</text>']
    for i, (name, c) in enumerate(cols):
        y = top + i * row_h
        parts.append(f'<text x="{left - 8}" y="{y + 14}" text-anchor="end">{escape(str(name))}</text>')
        for j, (key, color) in enumerate((("missing_rate_before", "#9aa5b1"), ("missing_rate", "#1f7a8c"))):
            rate = float(c.get(key) or 0)
            w = bar_max * rate / max_rate
            yy = y + j * 13
            parts.append(f'<rect x="{left}" y="{yy}" width="{w:.2f}" height="11" fill="{color}"/>')
            parts.append(f'<text x="{left + w + 6:.2f}" y="{yy + 10}" fill="#333">{rate:.3f}</text>')
    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts) + "\n")


def field_issue_list(col_report):
    """字段级问题清单：每个输出列的问题、已执行动作与未决项，全部由 col_report 推导。"""
    items = []
    for name, c in col_report.items():
        issues, actions, unresolved = [], [], []
        if c["missing_before_clean"]:
            issues.append(f"missing_before:{c['missing_before_clean']}")
        if c["sentinel_normalized"]:
            issues.append(f"sentinel_values:{c['sentinel_normalized']}")
            actions.append("sentinel_to_missing")
        if c["unit_converted"]:
            actions.append(f"unit_converted:{c['unit_converted']}")
        if c["out_of_range_flagged"]:
            issues.append(f"out_of_qc_range:{c['out_of_range_flagged']}")
            unresolved.append("out_of_range_flagged")
        if c["unparseable_flagged"]:
            issues.append(f"unparseable_numeric:{c['unparseable_flagged']}")
            unresolved.append("unparseable_flagged")
        if c["unresolved_unit_flagged"]:
            issues.append(f"unit_unresolved:{c['unresolved_unit_flagged']}")
            unresolved.append("unresolved_unit_flagged")
        if c["missing_after_clean"]:
            unresolved.append(f"missing_after:{c['missing_after_clean']}")
        items.append({"field": name, "issues": issues, "actions_taken": actions,
                      "unresolved": unresolved, "rule_source": c.get("rule_source")})
    return items


def validate_rules(rules, header, rows, header_row):
    if header and len(header) != len(set(header)):
        raise ValueError(f"duplicate input header names: {header}")
    out_header = [rules.get("columns", {}).get(h, {}).get("rename", h) for h in header]
    if len(out_header) != len(set(out_header)):
        raise ValueError(f"duplicate output column names after rename: {out_header}")
    if header:
        unknown = sorted(set(rules.get("columns", {})) - set(header))
        if unknown:
            raise ValueError(f"rules reference missing input columns: {unknown}")
    if rows and not 0 <= header_row < len(rows):
        raise ValueError(f"header_row {header_row} outside available rows {len(rows)}")
    if rules.get("record_id_column") and header and rules["record_id_column"] not in header:
        raise ValueError(f"record_id_column not found: {rules['record_id_column']}")
    dedup = rules.get("dedup", {})
    if dedup.get("action", "flag_only") not in {"flag_only", "drop_duplicates"}:
        raise ValueError("dedup.action must be flag_only or drop_duplicates")
    if dedup.get("on_conflict", "flag") != "flag":
        raise ValueError("dedup conflicts must be flagged; silent conflict resolution is unsupported")
    if header:
        for key in dedup.get("keys", []):
            if key not in header and key not in out_header:
                raise ValueError(f"dedup key not found in input/output headers: {key}")
    for name, cr in rules.get("columns", {}).items():
        if cr.get("type", "string") not in {"number", "string"}:
            raise ValueError(f"unsupported type for {name}: {cr.get('type')}")
        if cr.get("unit_map") is not None:
            if not isinstance(cr["unit_map"], dict) or not cr["unit_map"] or not cr.get("unit_to"):
                raise ValueError(f"unit_map for {name} must be non-empty and declare unit_to")
            if cr.get("unit_factor") not in (None, 1, "1"):
                raise ValueError(f"unit_map and unit_factor are mutually exclusive for {name}")
        if cr.get("unit_factor") not in (None, 1, "1") and not (cr.get("unit_from") and cr.get("unit_to")):
            raise ValueError(f"unit conversion for {name} requires unit_from and unit_to")
        if cr.get("range") is not None:
            if not isinstance(cr["range"], list) or len(cr["range"]) != 2:
                raise ValueError(f"range for {name} must be [lo, hi]")
            from decimal import Decimal, InvalidOperation
            try:
                for bound in cr["range"]:
                    if bound is not None:
                        Decimal(str(bound))
            except InvalidOperation as exc:
                raise ValueError(f"invalid numeric range for {name}: {exc}")
        if cr.get("range_basis", "post_conversion") not in {"pre_conversion", "post_conversion"}:
            raise ValueError(f"invalid range_basis for {name}")
        if cr.get("sig_digits") is not None and (not isinstance(cr["sig_digits"], int) or cr["sig_digits"] < 1):
            raise ValueError(f"sig_digits for {name} must be a positive integer")
    if rows and header:
        expected = len(header)
        ragged = [(i + header_row + 2, len(row)) for i, row in enumerate(rows[header_row + 1:]) if len(row) != expected]
        if ragged:
            raise ValueError(f"ragged rows require source/delimiter resolution before cleaning: {ragged[:10]}; expected_fields={expected}")


class ChangeLog:
    def __init__(self):
        self.records = []
        self.current_record = None
        self.current_rule_source = None

    def add(self, row, column, raw, new, rule, action, note=None, column_out=None):
        rec = {"change_id": f"C{len(self.records) + 1:06d}", "row": row,
               "source_row": row, "column": column, "raw": raw, "new": new,
               "rule": rule, "action": action}
        if self.current_record is not None:
            rec["record_id"] = self.current_record
        if self.current_rule_source:
            rec["rule_source"] = self.current_rule_source
        if column_out is not None and column_out != column:
            rec["column_out"] = column_out
        if note:
            rec["note"] = note
        self.records.append(rec)

    def count(self, **kw):
        return sum(1 for r in self.records if all(r.get(k) == v for k, v in kw.items()))


def decode_input(raw, rules):
    enc = rules.get("encoding", "auto")
    if enc != "auto":
        try:
            return raw.decode(enc), enc, []
        except UnicodeDecodeError as exc:
            raise SystemExit(f"ERROR: declared encoding {enc!r} failed: {exc}")
    for cand in ["utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"]:
        try:
            text = raw.decode(cand)
        except (UnicodeDecodeError, LookupError):
            continue
        notes = []
        if "�" in text:
            notes.append(f"encoding {cand} decoded but contains U+FFFD replacement chars")
        return text, cand, notes
    raise SystemExit("ERROR: input undecodable with candidate encodings "
                     "(utf-8-sig, utf-8, gb18030, big5, latin-1)")


def repair_mojibake(value, mode):
    """按显式声明的模式做码制往返修复。mode 形如 'utf8_via_latin1' / 'utf8_via_gbk'。"""
    via = {"utf8_via_latin1": "latin-1", "utf8_via_gbk": "gbk", "gbk_via_latin1": "latin-1"}
    if mode == "utf8_via_latin1":
        return value.encode("latin-1").decode("utf-8")
    if mode == "utf8_via_gbk":
        return value.encode("gbk").decode("utf-8")
    if mode == "gbk_via_latin1":
        return value.encode("latin-1").decode("gbk")
    raise ValueError(f"unknown mojibake mode {mode!r}; supported: {sorted(via)}")


def normalize_number(raw, colrule):
    """返回 (cleaned_str_or_None, actions)。None 表示无法解析为数值。"""
    s = raw.strip()
    actions = []
    if colrule.get("fullwidth_digits"):
        t = s.translate(FULLWIDTH_MAP)
        if t != s:
            s = t
            actions.append("fullwidth_to_ascii")
    if colrule.get("thousands_sep"):
        if SEP_GROUP_RE.match(s):
            s2 = re.sub(r"[,  ]", "", s)
            if s2 != s:
                s = s2
                actions.append("strip_thousands_sep")
    if colrule.get("decimal_comma"):
        if re.match(r"^[+-]?\d+,\d+$", s):
            s = s.replace(",", ".")
            actions.append("decimal_comma_to_point")
    if NUM_RE.match(s):
        return s, actions
    return None, actions


def resolve_declared_unit(raw, colrule):
    """Return numeric text, detected unit and factor using only explicit unit_map entries."""
    unit_map = colrule.get("unit_map")
    if not unit_map:
        return raw, colrule.get("unit_from"), colrule.get("unit_factor")
    text = raw.strip()
    for unit in sorted(unit_map, key=len, reverse=True):
        prefix = text[:-len(unit)].strip() if text.endswith(unit) else ""
        if prefix and not prefix[-1].isalpha():
            return prefix, unit, unit_map[unit]
    default_unit = colrule.get("unit_from")
    if default_unit in unit_map:
        return text, default_unit, unit_map[default_unit]
    return raw, None, None


def sci_round(value_str, sig):
    """按有效位数格式化（Decimal，避免二进制浮点误差）；sig 为 None 时原样返回。"""
    from decimal import Decimal
    if sig is None:
        return value_str
    d = Decimal(value_str)
    if d == 0:
        return "0"
    tup = d.normalize().as_tuple()
    digits = "".join(str(x) for x in tup.digits) or "0"
    exp10 = len(digits) + tup.exponent - 1
    q = Decimal(1).scaleb(exp10 - sig + 1)
    return format(d.quantize(q), "f") if exp10 - sig + 1 < 0 else format(d.quantize(q).normalize(), "e")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--rules", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--case-id", default=None)
    args = ap.parse_args()

    try:
        with open(args.rules, "rb") as fh:
            rules_bytes = fh.read()
        rules = json.loads(rules_bytes.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot load rules: {exc}", file=sys.stderr)
        return 1
    try:
        with open(args.input, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        print(f"ERROR: cannot read {args.input}: {exc}", file=sys.stderr)
        return 1

    os.makedirs(args.outdir, exist_ok=True)
    clog = ChangeLog()
    started = datetime.now(timezone.utc).isoformat()

    try:
        table = table_io.read_table(args.input, rules, raw=raw)
    except (ValueError, UnicodeDecodeError, table_io.zipfile.BadZipFile, KeyError) as exc:
        print(f"ERROR: cannot decode {args.input}: {exc}", file=sys.stderr)
        return 2
    rows, fmt, enc_used, enc_notes = table["rows"], table["format"], table["encoding"], table["notes"]
    delim = table["delimiter"]
    if not rows:
        # 空表：正常产出空结果与报告
        pass
    header_row = rules.get("header_row", 0)
    if rows and not 0 <= header_row < len(rows):
        print(f"ERROR: header_row {header_row} outside available rows {len(rows)}", file=sys.stderr)
        return 1
    header = rows[header_row] if rows else []
    data = rows[header_row + 1:] if rows else []
    source_row_numbers = list(range(header_row + 2, header_row + 2 + len(data)))  # 1-based，含表头

    # 可选：脚注/说明行排除（skip_rows、footer_pattern）。每条排除都写入 change_log，绝不静默。
    skip_rows = set(int(r) for r in rules.get("skip_rows", []))
    footer_re = re.compile(rules["footer_pattern"]) if rules.get("footer_pattern") else None
    rows_in_raw, note_rows_excluded = len(data), 0
    if (skip_rows or footer_re) and data:
        kept, kept_src, excluded = [], [], []
        in_footer = False
        for ridx, row in zip(source_row_numbers, data):
            first = next((c for c in row if c.strip()), "")
            is_note = (ridx in skip_rows) or (footer_re is not None and (in_footer or footer_re.search(first.strip()) is not None))
            if footer_re is not None and footer_re.search(first.strip()):
                in_footer = True
            if is_note:
                excluded.append((ridx, "skip_rows" if ridx in skip_rows else "footer_pattern", " | ".join(c for c in row if c.strip())[:300]))
                continue
            kept.append(row); kept_src.append(ridx)
        for ridx, rule, text in excluded:
            clog.current_record = f"row:{ridx}"
            clog.add(ridx, None, text, None, f"note_row:{rule}", "excluded",
                     note="note/footnote row excluded from data rows per rules; text preserved here")
        data, source_row_numbers = kept, kept_src
        note_rows_excluded = len(excluded)

    try:
        validate_rules(rules, header, (rows[:header_row + 1] + data) if rows else rows, header_row)
    except ValueError as exc:
        print(f"ERROR: invalid table/rules: {exc}", file=sys.stderr)
        return 1

    colrules = rules.get("columns", {})
    rename_map = {k: v.get("rename", k) for k, v in colrules.items()}
    out_header = [rename_map.get(h, h) for h in header]
    keep_raw = rules.get("keep_raw_columns", True)
    converted_cols = [k for k, v in colrules.items() if v.get("unit_factor") not in (None, 1, "1") or v.get("unit_map")]
    if keep_raw and converted_cols:
        for h in header:
            if h in converted_cols:
                out_header.append(rename_map.get(h, h) + "__raw")

    # 全局哨兵：作用于所有列，列级哨兵追加
    global_sentinels = set(rules.get("sentinels", []))
    cleaned_rows = []
    source_rows = []
    per_col_stats = {h: {"missing": 0, "sentinel": 0, "converted": 0,
                         "out_of_range": 0, "unparseable": 0, "unresolved_unit": 0} for h in header}

    for ridx, row in zip(source_row_numbers, data):  # 原始行号(1-based, 含表头)，排除脚注后保持真实来源行号
        out_row = list(row) + [""] * (len(header) - len(row))
        record_column = rules.get("record_id_column")
        clog.current_record = (out_row[header.index(record_column)] if record_column in header else f"row:{ridx}")
        raw_extras = {}
        for ci, h in enumerate(header):
            cr = colrules.get(h, {})
            clog.current_rule_source = cr.get("source")
            v = out_row[ci]
            st = per_col_stats[h]
            # 1) 乱码修复（显式声明才执行）
            if cr.get("mojibake_repair") and v.strip():
                try:
                    fixed = repair_mojibake(v, cr["mojibake_repair"])
                    if fixed != v:
                        clog.add(ridx, h, v, fixed, f"mojibake_repair:{cr['mojibake_repair']}", "repaired", column_out=rename_map.get(h, h))
                        v = fixed
                except (UnicodeEncodeError, UnicodeDecodeError, ValueError) as exc:
                    clog.add(ridx, h, v, v, f"mojibake_repair:{cr['mojibake_repair']}",
                             "flag", note=f"repair failed, kept raw: {exc}", column_out=rename_map.get(h, h))
            # 2) 哨兵缺失值：归一为空，绝不填 0 或估计值
            sentinels = global_sentinels | set(cr.get("sentinels", []))
            if v.strip() in sentinels or (v.strip() == "" and "" in sentinels):
                if v.strip() != "":
                    clog.add(ridx, h, v, "", "sentinel_to_missing", "normalized", column_out=rename_map.get(h, h))
                    st["sentinel"] += 1
                v = ""
            if v.strip() == "":
                st["missing"] += 1
                out_row[ci] = ""
                continue
            # 3) 数值规范化与单位换算
            if cr.get("type") == "number":
                if v != v.strip():
                    trimmed = v.strip()
                    clog.add(ridx, h, v, trimmed, "whitespace_trim", "normalized", column_out=rename_map.get(h, h))
                    v = trimmed
                numeric_text, detected_unit, factor = resolve_declared_unit(v, cr)
                if cr.get("unit_map") and factor is None:
                    st["unresolved_unit"] += 1
                    clog.add(ridx, h, v, v, "unit_parse", "flag", column_out=rename_map.get(h, h),
                             note="unit absent or not declared in unit_map; raw kept")
                    out_row[ci] = v
                    continue
                num, acts = normalize_number(numeric_text, cr)
                if acts and num is not None:
                    clog.add(ridx, h, v, num, "numeric_normalize:" + "+".join(acts), "normalized", column_out=rename_map.get(h, h))
                if num is None:
                    st["unparseable"] += 1
                    clog.add(ridx, h, v, v, "numeric_parse", "flag", column_out=rename_map.get(h, h),
                             note="not parseable as number; raw kept")
                    out_row[ci] = v
                else:
                    pre_conversion_num = num
                    if cr.get("unit_map") or factor not in (None, 1, "1"):
                        from decimal import Decimal, InvalidOperation
                        try:
                            conv = Decimal(num) * Decimal(str(factor))
                            conv_s = sci_round(format(conv, "f"), cr.get("sig_digits"))
                            raw_extras[h] = v
                            clog.add(ridx, h, v, conv_s,
                                     f"unit_convert:{detected_unit or '?'}->{cr.get('unit_to','?')}x{factor}",
                                     "converted", column_out=rename_map.get(h, h))
                            st["converted"] += 1
                            num = conv_s
                        except InvalidOperation as exc:
                            clog.add(ridx, h, v, v, "unit_convert", "flag", note=f"conversion failed: {exc}", column_out=rename_map.get(h, h))
                    # 4) QC 范围检查：默认只 flag，不剔除不盖帽
                    rng = cr.get("range")
                    if rng:
                        from decimal import Decimal
                        lo, hi = rng[0], rng[1]
                        basis = cr.get("range_basis", "post_conversion")
                        dv = Decimal(num if basis == "post_conversion" else pre_conversion_num)
                        if (lo is not None and dv < Decimal(str(lo))) or (hi is not None and dv > Decimal(str(hi))):
                            st["out_of_range"] += 1
                            clog.add(ridx, h, v, num, f"qc_range:{basis}:[{lo},{hi}]", "flag",
                                     note="out of QC range; value kept", column_out=rename_map.get(h, h))
                    out_row[ci] = num
            else:
                if cr.get("trim_whitespace") and v != v.strip():
                    trimmed = v.strip()
                    clog.add(ridx, h, v, trimmed, "whitespace_trim", "normalized", column_out=rename_map.get(h, h))
                    v = trimmed
                out_row[ci] = v
        if keep_raw and converted_cols:
            for h in header:
                if h in converted_cols:
                    out_row.append(raw_extras.get(h, out_row[header.index(h)]))
        cleaned_rows.append(out_row)
        source_rows.append(ridx)

    # 5) 重复记录：默认 flag_only
    dedup = rules.get("dedup", {})
    dup_group_count = 0
    dup_dropped = 0
    dup_flagged = 0
    dup_conflict = 0
    if dedup.get("keys"):
        key_idx = []
        for k in dedup["keys"]:
            src = k if k in header else None
            if src is None and k in out_header:
                src = header[out_header.index(k)]
            if src is None:
                clog.add(None, k, None, None, "dedup", "flag", note=f"dedup key {k!r} not found in table")
                continue
            key_idx.append(header.index(src))
        if key_idx:
            seen = {}
            action = dedup.get("action", "flag_only")
            clog.current_rule_source = dedup.get("source")
            keep_rows = []
            keep_source = []
            for pos, out_row in enumerate(cleaned_rows):
                ridx = source_rows[pos]
                record_column = rules.get("record_id_column")
                clog.current_record = (out_row[header.index(record_column)] if record_column in header else f"row:{ridx}")
                key_values = [(out_row[i] if i < len(out_row) else "").strip().casefold() for i in key_idx]
                if dedup.get("unicode_nfkc"):
                    import unicodedata
                    key_values = [unicodedata.normalize("NFKC", value) for value in key_values]
                norm = tuple(key_values)
                if norm in seen:
                    first_row, first_pos = seen[norm]
                    dup_group_count += 1
                    keys_out = ",".join(rename_map.get(k, k) for k in dedup["keys"])
                    if dedup.get("on_conflict", "flag") == "flag":
                        for ci, h in enumerate(header):
                            if ci not in key_idx and out_row[ci] != cleaned_rows[first_pos][ci]:
                                dup_conflict += 1
                                clog.add(ridx, h, out_row[ci], out_row[ci], "dedup_conflict", "flag",
                                         note=f"conflicts with value {cleaned_rows[first_pos][ci]!r} at source row {first_row}; no value selected by this check",
                                         column_out=rename_map.get(h, h))
                    if action == "drop_duplicates":
                        dup_dropped += 1
                        clog.add(ridx, ",".join(dedup["keys"]), norm, None,
                                 "dedup:drop_duplicates", "dropped",
                                 note=f"duplicate of row {first_row}", column_out=keys_out)
                        continue
                    dup_flagged += 1
                    clog.add(ridx, ",".join(dedup["keys"]), norm, None,
                             "dedup:flag_only", "flag", note=f"duplicate of row {first_row}; kept",
                             column_out=keys_out)
                else:
                    seen[norm] = (ridx, pos)
                keep_rows.append(out_row)
                keep_source.append(ridx)
            cleaned_rows = keep_rows
            source_rows = keep_source
    # 完全重复行
    exact_dups = len(cleaned_rows) - len({tuple(r) for r in cleaned_rows})

    # 写出 cleaned.csv（UTF-8，LF）
    cleaned_path = os.path.join(args.outdir, "cleaned.csv")
    with open(cleaned_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(out_header)
        w.writerows(cleaned_rows)

    # 变更日志
    log_path = os.path.join(args.outdir, "change_log.jsonl")
    with open(log_path, "w", encoding="utf-8") as fh:
        for rec in clog.records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    record_column = rules.get("record_id_column")
    lineage = [{"output_row": pos + 2, "source_row": source_row,
                "record_id": (row[header.index(record_column)] if record_column in header else f"row:{source_row}")}
               for pos, (row, source_row) in enumerate(zip(cleaned_rows, source_rows))]
    lineage_path = os.path.join(args.outdir, "row_lineage.json")
    with open(lineage_path, "w", encoding="utf-8") as fh:
        json.dump({"rows_in": len(data), "rows_out": len(cleaned_rows), "rows": lineage}, fh, ensure_ascii=False, indent=2)

    # 质量报告：数字全部来自上方统计与最终表
    col_report = {}
    for h in header:
        st = per_col_stats[h]
        out_name = rename_map.get(h, h)
        out_index = out_header.index(out_name)
        final_missing = sum(1 for row in cleaned_rows if out_index >= len(row) or row[out_index].strip() == "")
        col_report[out_name] = {
            "missing_before_clean": st["missing"],
            "missing_after_clean": final_missing,
            "missing_rate_before": (st["missing"] / len(data)) if data else 0.0,
            "missing_rate": (final_missing / len(cleaned_rows)) if cleaned_rows else 0.0,
            "sentinel_normalized": st["sentinel"],
            "unit_converted": st["converted"],
            "out_of_range_flagged": st["out_of_range"],
            "unparseable_flagged": st["unparseable"],
            "unresolved_unit_flagged": st["unresolved_unit"],
            "qc_range_basis": colrules.get(h, {}).get("range_basis", "post_conversion") if colrules.get(h, {}).get("range") else None,
            "rule_source": colrules.get(h, {}).get("source"),
        }
    figure_path = os.path.join(args.outdir, "qc_missing.svg")
    write_missing_svg(col_report, figure_path, f"Missing rate per field (before/after) - {args.case_id}")
    qc = {
        "case_id": args.case_id,
        "input_file": args.input,
        "input_format": fmt,
        "input_sha256": sha256_bytes(raw),
        "rules_sha256": sha256_bytes(rules_bytes),
        "cleaned_sha256": sha256_file(cleaned_path),
        "change_log_sha256": sha256_file(log_path),
        "row_lineage_sha256": sha256_file(lineage_path),
        "qc_figure": {"path": "qc_missing.svg", "sha256": sha256_file(figure_path),
                      "note": "rendered from columns.* missing rates; verify against qc_report.json"},
        "engine_version": ENGINE_VERSION,
        "encoding_used": enc_used or "n/a",
        "encoding_notes": enc_notes,
        "delimiter": {"\t": "\\t"}.get(delim, delim) if delim else "n/a",
        "rows_in": len(data),
        "rows_in_raw": rows_in_raw,
        "note_rows_excluded": note_rows_excluded,
        "rows_out": len(cleaned_rows),
        "exact_duplicate_rows_remaining": exact_dups,
        "key_duplicate_rows": dup_group_count,
        "key_duplicate_flags": dup_flagged,
        "key_duplicate_dropped": dup_dropped,
        "duplicate_conflict_flags": dup_conflict,
        "dedup_action": dedup.get("action", "flag_only") if dedup.get("keys") else None,
        "columns": col_report,
        "field_issue_list": field_issue_list(col_report),
        "change_log_records": len(clog.records),
        "imputation_performed": False,
        "generated_utc": started,
        "generator": "clean_table.py (stdlib, deterministic)",
    }
    qc_path = os.path.join(args.outdir, "qc_report.json")
    with open(qc_path, "w", encoding="utf-8") as fh:
        json.dump(qc, fh, ensure_ascii=False, indent=2)

    md = ["# 数据质量报告（由脚本生成，数字可重算）", ""]
    md.append(f"- case_id: {args.case_id}")
    md.append(f"- 输入: {args.input} | 格式: {qc['input_format']} | 编码: {qc['encoding_used']} | 分隔符: {qc['delimiter']}")
    md.append(f"- 行数: 输入 {qc['rows_in_raw']}（排除脚注/说明行 {note_rows_excluded}）→ 输出 {qc['rows_out']} | 变更/标记记录: {len(clog.records)} 条")
    md.append(f"- 缺失值填补: 未执行（按规则禁止 imputation）")
    md.append(f"- 键重复标记: {dup_group_count} | 完全重复行(剩余): {exact_dups}")
    md.append(f"- 字段级问题清单见 qc_report.json 的 field_issue_list；缺失率图: qc_missing.svg")
    md.append("")
    md.append("## 字段级问题清单")
    md.append("| 字段 | 问题 | 已执行动作 | 未决（需人工确认） |")
    md.append("|---|---|---|---|")
    for item in qc["field_issue_list"]:
        md.append(f"| {item['field']} | {', '.join(item['issues']) or '-'} | {', '.join(item['actions_taken']) or '-'} | {', '.join(item['unresolved']) or '-'} |")
    md.append("")
    md.append("| 列 | 缺失 | 缺失率 | 哨兵归一 | 单位换算 | 超范围flag | 无法解析flag | 单位未决flag |")
    md.append("|---|---|---|---|---|---|---|---|")
    for name, cr in col_report.items():
        md.append(f"| {name} | {cr['missing_after_clean']} | {cr['missing_rate']:.4f} | "
                  f"{cr['sentinel_normalized']} | {cr['unit_converted']} | "
                  f"{cr['out_of_range_flagged']} | {cr['unparseable_flagged']} | {cr['unresolved_unit_flagged']} |")
    if enc_notes:
        md.append("")
        md.append("## 编码提示")
        md.extend(f"- {n}" for n in enc_notes)
    with open(os.path.join(args.outdir, "qc_report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md) + "\n")

    rules_snapshot = os.path.join(args.outdir, "rules_snapshot.json")
    if os.path.abspath(args.rules) != os.path.abspath(rules_snapshot):
        shutil.copyfile(args.rules, rules_snapshot)
    run_log = {
        "case_id": args.case_id, "status": "success", "engine_version": ENGINE_VERSION,
        "started_utc": started, "finished_utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(), "input_sha256": sha256_bytes(raw),
        "rules_sha256": sha256_bytes(rules_bytes), "rows_in": len(data), "rows_out": len(cleaned_rows),
        "randomness_used": False, "imputation_performed": False,
    }
    with open(os.path.join(args.outdir, "run_log.json"), "w", encoding="utf-8") as fh:
        json.dump(run_log, fh, ensure_ascii=False, indent=2)

    print(f"OK cleaned -> {cleaned_path} | rows {len(data)}->{len(cleaned_rows)} | "
          f"changes {len(clog.records)} | encoding {enc_used}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
