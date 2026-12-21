#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""profile_table.py — 科研表格画像工具（只读，不修改输入）。

检测候选编码、分隔符、列结构、疑似哨兵缺失值、疑似乱码列、
数值列中的非数值混入、疑似重复键，输出 JSON 供制定清洗规则使用。

用法:
    python profile_table.py --input RAW --out PROFILE.json [--sample-rows 5]

退出码: 0 成功; 1 参数/文件错误; 2 文件无法以任何候选编码解码。
仅依赖 Python 标准库 (>=3.8)。
"""
import argparse
import csv
import io
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import table_io  # noqa: E402

CANDIDATE_ENCODINGS = ["utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"]
KNOWN_SENTINELS = ["-999", "-999.0", "-99", "N/A", "NA", "n/a", "null", "NULL",
                   "None", "nan", "NaN", "missing", "MISSING", "--", "-", ""]
NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
NUM_WITH_SEP_RE = re.compile(r"^[+-]?\d{1,3}([,  ]\d{3})+(\.\d+)?$")
FULLWIDTH_RE = re.compile(r"[０-９．，％]")
# 典型乱码特征字符：1) 中文 UTF-8 被误读为 latin-1 时高频的拉丁扩展字符；2) GBK 解码失败的经典替代串用字
MOJIBAKE_CHARS = set("ÃÄÅÆÇÈÉÐÑÒÓÔÕÖØÙÚÛÜÝÞßàáâãäåæçèéêëìíîïðñòóôõö÷øùúûüýþÿ") | set("锟斤拷")


def try_decode(raw: bytes):
    """返回 [(encoding, text, error_count, mojibake_score)]，按可行性排序。"""
    results = []
    for enc in CANDIDATE_ENCODINGS:
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        errors = text.count("�")
        sample = text[:20000]
        moji = sum(1 for ch in sample if ch in MOJIBAKE_CHARS)
        results.append({"encoding": enc, "text": text,
                        "replacement_chars": errors, "mojibake_score": moji})
    results.sort(key=lambda r: (r["replacement_chars"],
                                0 if r["encoding"] in ("utf-8-sig", "utf-8") else 1,
                                r["mojibake_score"]))
    return results


def guess_delimiter(text: str):
    lines = [ln for ln in text.splitlines() if ln.strip()][:50]
    if not lines:
        return None, {}
    counts = {}
    for d in ["\t", ",", ";", "|"]:
        per_line = [ln.count(d) for ln in lines]
        common = Counter(per_line).most_common(1)[0]
        counts[d] = {"modal_fields": common[0] + 1, "consistency": common[1] / len(lines)}
    best = max(counts.items(), key=lambda kv: (kv[1]["modal_fields"] > 1, kv[1]["consistency"], kv[1]["modal_fields"]))
    if best[1]["modal_fields"] <= 1:
        return None, counts
    return best[0], counts


def column_profile(name, values):
    prof = {"column": name, "n": len(values)}
    nonempty = [v for v in values if v.strip() != ""]
    prof["empty"] = len(values) - len(nonempty)
    sentinels = [v for v in nonempty if v.strip() in KNOWN_SENTINELS]
    prof["sentinel_values"] = dict(Counter(v.strip() for v in sentinels))
    numeric, sep_like, nonnum, fullwidth = 0, 0, [], 0
    for v in nonempty:
        s = v.strip()
        if s in KNOWN_SENTINELS:
            continue
        if NUM_RE.match(s):
            numeric += 1
        elif NUM_WITH_SEP_RE.match(s):
            sep_like += 1
        elif FULLWIDTH_RE.search(s):
            fullwidth += 1
        else:
            nonnum.append(s)
    prof["numeric_like"] = numeric
    prof["numeric_with_thousands_sep"] = sep_like
    prof["fullwidth_digit_rows"] = fullwidth
    uniq_nonnum = list(dict.fromkeys(nonnum))
    prof["non_numeric_examples"] = uniq_nonnum[:5]
    prof["looks_numeric_column"] = (numeric + sep_like) > 0 and len(uniq_nonnum) <= max(2, (numeric + sep_like) // 10)
    moji_hits = sum(1 for v in nonempty for ch in v if ch in MOJIBAKE_CHARS)
    if moji_hits:
        prof["mojibake_suspect_chars"] = moji_hits
    if len(set(nonempty)) < len(nonempty):
        prof["duplicate_value_count"] = len(nonempty) - len(set(nonempty))
    return prof


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sample-rows", type=int, default=5)
    args = ap.parse_args()

    outdir = os.path.dirname(os.path.abspath(args.out))
    if outdir:
        os.makedirs(outdir, exist_ok=True)

    try:
        with open(args.input, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        print(f"ERROR: cannot read {args.input}: {exc}", file=sys.stderr)
        return 1

    report = {"input": args.input, "bytes": len(raw),
              "has_utf8_bom": raw.startswith(b"\xef\xbb\xbf"),
              "nul_bytes": raw.count(b"\x00")}

    if table_io.is_xlsx(raw):
        try:
            table = table_io.read_table(args.input, {}, raw=raw)
        except Exception as exc:  # xlsx 结构损坏
            report["error"] = f"xlsx cannot be parsed: {exc}"
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(report, fh, ensure_ascii=False, indent=2)
            print(f"ERROR: {report['error']}", file=sys.stderr)
            return 2
        report["input_format"] = "xlsx"
        report["format_notes"] = table["notes"]
        rows = table["rows"]
        report["nonempty_rows"] = len(rows)
        if not rows:
            report["note"] = "empty worksheet"
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(report, fh, ensure_ascii=False, indent=2)
            return 0
        header = rows[0]
        report["header"] = header
        report["sample_rows"] = rows[1:1 + args.sample_rows]
        ncols = len(header)
        ragged = [i for i, r in enumerate(rows[1:], start=2) if len(r) != ncols]
        if ragged:
            report["ragged_rows(row numbers, first 10)"] = ragged[:10]
        report["suspected_note_rows"] = [{"row": i, "text": next(c for c in r if c.strip())[:120]}
                                         for i, r in enumerate(rows[1:], start=2)
                                         if ncols > 1 and sum(1 for c in r if c.strip()) == 1][:10]
        data = rows[1:]
    else:
        decodes = try_decode(raw)
        if not decodes:
            report["error"] = "no candidate encoding could decode the file"
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(report, fh, ensure_ascii=False, indent=2)
            print(f"ERROR: undecodable file, see {args.out}", file=sys.stderr)
            return 2

        best = decodes[0]
        report["encoding_candidates"] = [
            {k: c[k] for k in ("encoding", "replacement_chars", "mojibake_score")} for c in decodes]
        report["recommended_encoding"] = best["encoding"]
        if best["mojibake_score"] > 0:
            report["warning"] = ("best-effort decode still contains mojibake-suspect characters; "
                                 "file may have been transcoded before (e.g. UTF-8 read as GBK/latin-1). "
                                 "Repair only via an explicit rule, see references/fault-taxonomy.md")

        text = best["text"]
        delim, dcounts = guess_delimiter(text)
        report["delimiter_guess"] = {"delimiter": {"\t": "\\t"}.get(delim, delim), "stats": dcounts}

        lines = text.splitlines()
        report["line_count"] = len(lines)
        if table_io.looks_like_markdown(text):
            report["input_format"] = "markdown"
            rows = table_io.parse_markdown_table(text)
            delim = "|"
        else:
            report["input_format"] = "csv"
            if delim:
                reader = csv.reader(io.StringIO(text), delimiter=delim)
                rows = [r for r in reader if any(c.strip() for c in r)]
            else:
                rows = [[ln] for ln in lines if ln.strip()]
        report["nonempty_rows"] = len(rows)
        if not rows:
            report["note"] = "empty table: no non-empty rows"
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(report, fh, ensure_ascii=False, indent=2)
            return 0

        header = rows[0]
        report["header"] = header
        report["sample_rows"] = rows[1:1 + args.sample_rows]
        ncols = len(header)
        ragged = [i for i, r in enumerate(rows[1:], start=2) if len(r) != ncols]
        if ragged:
            report["ragged_rows(line numbers, first 10)"] = ragged[:10]
        # 疑似脚注/说明行：仅一个非空单元格且列数>1（如 "Note: ..."），供 footer_pattern 规则参考
        report["suspected_note_rows"] = [{"row": i, "text": next(c for c in r if c.strip())[:120]}
                                         for i, r in enumerate(rows[1:], start=2)
                                         if ncols > 1 and sum(1 for c in r if c.strip()) == 1][:10]
        data = rows[1:]
    cols = []
    for ci in range(ncols):
        vals = [(r[ci] if ci < len(r) else "") for r in data]
        cols.append(column_profile(header[ci], vals))
    report["columns"] = cols

    # 疑似主键：唯一且非空的列
    key_candidates = []
    for c in cols:
        ci = header.index(c["column"])
        vals = [(r[ci].strip() if ci < len(r) else "") for r in data]
        ne = [v for v in vals if v and v not in KNOWN_SENTINELS]
        if ne and len(set(ne)) == len(ne):
            key_candidates.append(c["column"])
    report["unique_key_candidates"] = key_candidates
    # 完全重复行
    seen, dup = set(), 0
    for r in data:
        t = tuple(r)
        if t in seen:
            dup += 1
        seen.add(t)
    report["exact_duplicate_rows"] = dup

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(f"OK profile -> {args.out} (format={report.get('input_format')}, encoding={report.get('recommended_encoding', 'n/a')}, "
          f"rows={len(data)}, cols={ncols})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
