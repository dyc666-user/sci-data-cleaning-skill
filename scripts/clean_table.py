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
import io
import json
import os
import re
import sys
from datetime import datetime, timezone

NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
SEP_GROUP_RE = re.compile(r"^[+-]?\d{1,3}([,  ]\d{3})+(\.\d+)?([eE][+-]?\d+)?$")
FULLWIDTH_MAP = {ord(c): ord("0") + i for i, c in enumerate("０１２３４５６７８９")}
FULLWIDTH_MAP.update({ord("．"): ord("."), ord("，"): ord(","), ord("％"): ord("%"),
                      ord("－"): ord("-"), ord("＋"): ord("+")})


class ChangeLog:
    def __init__(self):
        self.records = []

    def add(self, row, column, raw, new, rule, action, note=None, column_out=None):
        rec = {"row": row, "column": column, "raw": raw, "new": new,
               "rule": rule, "action": action}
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

    with open(args.rules, encoding="utf-8-sig") as fh:
        rules = json.load(fh)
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
        text, enc_used, enc_notes = decode_input(raw, rules)
    except SystemExit as exc:
        print(str(exc), file=sys.stderr)
        return 2

    delim = rules.get("delimiter", "auto")
    if delim == "auto":
        counts = {d: sum(ln.count(d) for ln in text.splitlines()[:50]) for d in ["\t", ",", ";", "|"]}
        delim = max(counts, key=counts.get) if max(counts.values()) > 0 else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        # 空表：正常产出空结果与报告
        pass
    header_row = rules.get("header_row", 0)
    header = rows[header_row] if rows else []
    data = rows[header_row + 1:] if rows else []

    colrules = rules.get("columns", {})
    rename_map = {k: v.get("rename", k) for k, v in colrules.items()}
    out_header = [rename_map.get(h, h) for h in header]
    keep_raw = rules.get("keep_raw_columns", True)
    converted_cols = [k for k, v in colrules.items() if v.get("unit_factor") not in (None, 1, "1")]
    if keep_raw and converted_cols:
        for h in header:
            if h in converted_cols:
                out_header.append(rename_map.get(h, h) + "__raw")

    # 全局哨兵：作用于所有列，列级哨兵追加
    global_sentinels = set(rules.get("sentinels", []))
    cleaned_rows = []
    per_col_stats = {h: {"missing": 0, "sentinel": 0, "converted": 0,
                         "out_of_range": 0, "unparseable": 0} for h in header}

    for ridx, row in enumerate(data, start=header_row + 2):  # 原始行号(1-based, 含表头)
        out_row = list(row) + [""] * (len(header) - len(row))
        raw_extras = {}
        for ci, h in enumerate(header):
            cr = colrules.get(h, {})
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
                num, acts = normalize_number(v, cr)
                if acts and num is not None:
                    clog.add(ridx, h, v, num, "numeric_normalize:" + "+".join(acts), "normalized", column_out=rename_map.get(h, h))
                if num is None:
                    st["unparseable"] += 1
                    clog.add(ridx, h, v, v, "numeric_parse", "flag", column_out=rename_map.get(h, h),
                             note="not parseable as number; raw kept")
                    out_row[ci] = v
                else:
                    factor = cr.get("unit_factor")
                    if factor not in (None, 1, "1"):
                        from decimal import Decimal, InvalidOperation
                        try:
                            conv = Decimal(num) * Decimal(str(factor))
                            conv_s = sci_round(format(conv, "f"), cr.get("sig_digits"))
                            raw_extras[h] = v
                            clog.add(ridx, h, v, conv_s,
                                     f"unit_convert:{cr.get('unit_from','?')}->{cr.get('unit_to','?')}x{factor}",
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
                        dv = Decimal(num)
                        if (lo is not None and dv < Decimal(str(lo))) or (hi is not None and dv > Decimal(str(hi))):
                            st["out_of_range"] += 1
                            clog.add(ridx, h, v, num, f"qc_range:[{lo},{hi}]", "flag",
                                     note="out of QC range; value kept", column_out=rename_map.get(h, h))
                    out_row[ci] = num
            else:
                out_row[ci] = v
        if keep_raw and converted_cols:
            for h in header:
                if h in converted_cols:
                    out_row.append(raw_extras.get(h, out_row[header.index(h)]))
        cleaned_rows.append(out_row)

    # 5) 重复记录：默认 flag_only
    dedup = rules.get("dedup", {})
    dup_group_count = 0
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
            keep_rows = []
            for pos, out_row in enumerate(cleaned_rows):
                ridx = pos + header_row + 2
                norm = tuple((out_row[i] if i < len(out_row) else "").strip().lower() for i in key_idx)
                if norm in seen:
                    dup_group_count += 1
                    keys_out = ",".join(rename_map.get(k, k) for k in dedup["keys"])
                    if action == "drop_duplicates":
                        clog.add(ridx, ",".join(dedup["keys"]), norm, None,
                                 "dedup:drop_duplicates", "dropped",
                                 note=f"duplicate of row {seen[norm]}", column_out=keys_out)
                        continue
                    clog.add(ridx, ",".join(dedup["keys"]), norm, None,
                             "dedup:flag_only", "flag", note=f"duplicate of row {seen[norm]}; kept",
                             column_out=keys_out)
                else:
                    seen[norm] = ridx
                keep_rows.append(out_row)
            cleaned_rows = keep_rows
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

    # 质量报告：数字全部来自上方统计与最终表
    col_report = {}
    for h in header:
        st = per_col_stats[h]
        n = len(data)
        col_report[rename_map.get(h, h)] = {
            "missing_after_clean": st["missing"],
            "missing_rate": (st["missing"] / n) if n else 0.0,
            "sentinel_normalized": st["sentinel"],
            "unit_converted": st["converted"],
            "out_of_range_flagged": st["out_of_range"],
            "unparseable_flagged": st["unparseable"],
        }
    qc = {
        "case_id": args.case_id,
        "input_file": args.input,
        "encoding_used": enc_used,
        "encoding_notes": enc_notes,
        "delimiter": {"\t": "\\t"}.get(delim, delim),
        "rows_in": len(data),
        "rows_out": len(cleaned_rows),
        "exact_duplicate_rows_remaining": exact_dups,
        "key_duplicate_flags": dup_group_count,
        "dedup_action": dedup.get("action", "flag_only") if dedup.get("keys") else None,
        "columns": col_report,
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
    md.append(f"- 输入: {args.input} | 编码: {enc_used} | 分隔符: {qc['delimiter']}")
    md.append(f"- 行数: 输入 {qc['rows_in']} → 输出 {qc['rows_out']} | 变更/标记记录: {len(clog.records)} 条")
    md.append(f"- 缺失值填补: 未执行（按规则禁止 imputation）")
    md.append(f"- 键重复标记: {dup_group_count} | 完全重复行(剩余): {exact_dups}")
    md.append("")
    md.append("| 列 | 缺失 | 缺失率 | 哨兵归一 | 单位换算 | 超范围flag | 无法解析flag |")
    md.append("|---|---|---|---|---|---|---|")
    for name, cr in col_report.items():
        md.append(f"| {name} | {cr['missing_after_clean']} | {cr['missing_rate']:.4f} | "
                  f"{cr['sentinel_normalized']} | {cr['unit_converted']} | "
                  f"{cr['out_of_range_flagged']} | {cr['unparseable_flagged']} |")
    if enc_notes:
        md.append("")
        md.append("## 编码提示")
        md.extend(f"- {n}" for n in enc_notes)
    with open(os.path.join(args.outdir, "qc_report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md) + "\n")

    print(f"OK cleaned -> {cleaned_path} | rows {len(data)}->{len(cleaned_rows)} | "
          f"changes {len(clog.records)} | encoding {enc_used}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
