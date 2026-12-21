#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""table_io.py — 表格输入读取（纯标准库，供 clean/profile/draft_rules 共用）。

支持：
- 文本表（CSV/TSV/分号/竖线）：按 rules.encoding / rules.delimiter 解码与分列，auto 自动探测；
- xlsx：直接解析 zip+XML（sharedStrings、第一个 sheet 或 rules.sheet 指定表）；
  取存储值，不应用 Excel 显示格式（千分位等显示格式不会进入数据，日期保持序列数并给出提示）；
- Markdown 管道表（数据字典常见形式）：按 | 切分，跳过分隔行 |---|。

read_table(path, rules=None) -> {"rows": [[...]], "format": "csv|xlsx|markdown",
                                 "encoding": str|None, "delimiter": str|None, "notes": [...]}
空行（所有单元格为空白）被丢弃，与 clean_table 既有行为一致。
"""
import csv
import io
import re
import zipfile
from xml.etree import ElementTree as ET

CANDIDATE_ENCODINGS = ["utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"]
NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def is_xlsx(raw):
    return raw[:2] == b"PK" and b"[Content_Types].xml" in raw[:4096]


def decode_text(raw, rules=None):
    enc = (rules or {}).get("encoding", "auto")
    notes = []
    if enc != "auto":
        return raw.decode(enc), enc, notes
    for cand in CANDIDATE_ENCODINGS:
        try:
            text = raw.decode(cand)
        except (UnicodeDecodeError, LookupError):
            continue
        if "\ufffd" in text:
            notes.append(f"encoding {cand} decoded but contains U+FFFD replacement chars")
        return text, cand, notes
    raise ValueError("input undecodable with candidate encodings (utf-8-sig, utf-8, gb18030, big5, latin-1)")


def detect_delimiter(text):
    counts = {d: sum(ln.count(d) for ln in text.splitlines()[:50]) for d in ["\t", ",", ";", "|"]}
    return max(counts, key=counts.get) if max(counts.values()) > 0 else ","


def parse_markdown_table(text):
    rows = []
    for ln in text.splitlines():
        s = ln.strip()
        if not s.startswith("|"):
            if rows:
                break  # 表格结束
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if cells and all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        rows.append(cells)
    if rows:  # 统一为表头宽度，避免因省略尾部分隔符而错位
        width = len(rows[0])
        rows = [(r + [""] * width)[:width] for r in rows]
    return rows


def _col_index(ref):
    letters = re.match(r"[A-Z]+", ref).group(0)
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def read_xlsx(raw, sheet=None):
    """返回 (rows, notes)。rows 为 list[list[str]]，按出现行序；缺省单元格为空串。"""
    notes = []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = z.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.iter(f"{{{NS_MAIN}}}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{NS_MAIN}}}t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        rid_to_target = {r.get("Id"): r.get("Target") for r in rels.iter(f"{{{NS_PKG_REL}}}Relationship")}
        sheets = []
        for sh in wb.iter(f"{{{NS_MAIN}}}sheet"):
            target = rid_to_target.get(sh.get(f"{{{NS_REL}}}id"), "")
            target = target.lstrip("/")
            if not target.startswith("xl/"):
                target = "xl/" + target
            sheets.append((sh.get("name"), target))
        if not sheets:
            raise ValueError("xlsx has no worksheets")
        chosen = sheets[0][1]
        if sheet is not None:
            if isinstance(sheet, int) or str(sheet).isdigit():
                idx = int(sheet)
                chosen = sheets[idx][1] if 0 <= idx < len(sheets) else None
            else:
                chosen = next((t for n, t in sheets if n == str(sheet)), None)
            if chosen is None:
                raise ValueError(f"sheet {sheet!r} not found; available: {[n for n, _ in sheets]}")
            if chosen != sheets[0][1]:
                notes.append(f"sheet {sheet!r} selected")
        root = ET.fromstring(z.read(chosen))
        rows = []
        for row in root.iter(f"{{{NS_MAIN}}}row"):
            cells = {}
            for c in row.iter(f"{{{NS_MAIN}}}c"):
                ref = c.get("r", "")
                ci = _col_index(ref) if ref else len(cells)
                t = c.get("t")
                v = c.find(f"{{{NS_MAIN}}}v")
                if t == "s" and v is not None and v.text is not None:
                    val = shared[int(v.text)] if int(v.text) < len(shared) else ""
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{{{NS_MAIN}}}t"))
                else:
                    val = v.text if v is not None and v.text is not None else ""
                cells[ci] = val
            if cells:
                width = max(cells) + 1
                rows.append([cells.get(i, "") for i in range(width)])
        if not rows:
            raise ValueError("xlsx worksheet has no cell rows")
    notes.append("xlsx values are stored values without Excel display formatting; "
                 "date cells remain serial numbers unless converted by an explicit rule")
    return rows, notes


def looks_like_markdown(text):
    """首个非空、非标题行为管道表即视为 Markdown 表。"""
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        return s.startswith("|")
    return False


def read_table(path, rules=None, raw=None):
    rules = rules or {}
    if raw is None:
        with open(path, "rb") as fh:
            raw = fh.read()
    if is_xlsx(raw):
        rows, notes = read_xlsx(raw, rules.get("sheet"))
        fmt, enc, delim = "xlsx", None, None
    else:
        text, enc, notes = decode_text(raw, rules)
        if looks_like_markdown(text):
            rows = parse_markdown_table(text)
            fmt, delim = "markdown", "|"
        else:
            delim = rules.get("delimiter", "auto")
            if delim == "auto":
                delim = detect_delimiter(text)
            rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
            fmt = "csv"
    rows = [r for r in rows if any((c or "").strip() for c in r)]
    return {"rows": rows, "format": fmt, "encoding": enc, "delimiter": delim, "notes": notes}
