#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dump_deck.py — 成品 PPTX 只读回读（纯标准库，不依赖 python-pptx）。

按页输出标题、各 shape 文本、表格、图片替代文本与演讲备注，供内容 QA、
占位符残留 grep 和"页面文字与计划一致性"人工核对。借鉴 anthropics/skills
pptx 的 slide_text.py 思路（MIT），独立实现。

用法: python dump_deck.py deck.pptx [--out dump.md]
"""
import argparse
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}

RESIDUE_RE = re.compile(r"(?i)(click to (add|edit)|单击此处|lorem|ipsum|TODO|\[insert|"
                        r"在此输入|占位符|x{3,})")


def qn(prefix, tag):
    return f"{{{NS[prefix]}}}{tag}"


def shape_texts(slide_root):
    """按 shape 返回 (name, text)。包含表格单元格。"""
    items = []
    for sp in slide_root.iter():
        tag = sp.tag.rsplit("}", 1)[-1]
        if tag not in ("sp", "graphicFrame", "pic", "grpSp"):
            continue
        name = None
        for nv in sp.iter():
            if nv.tag.rsplit("}", 1)[-1] == "cNvPr":
                name = nv.get("name")
                break
        texts = [t.text or "" for t in sp.iter(qn("a", "t"))]
        text = "".join(texts).strip()
        if text:
            items.append((name or tag, text))
        elif tag == "pic":
            descr = None
            for nv in sp.iter():
                if nv.tag.rsplit("}", 1)[-1] == "cNvPr":
                    descr = nv.get("descr")
                    break
            items.append((name or "Picture", f"[image: {descr or 'no alt text'}]"))
    return items


def notes_text(z, slide_index):
    path = f"ppt/notesSlides/notesSlide{slide_index}.xml"
    if path not in z.namelist():
        return ""
    root = ET.fromstring(z.read(path))
    return "".join(t.text or "" for t in root.iter(qn("a", "t"))).strip()


def slide_order(z):
    """presentation.xml 的 sldIdLst 顺序 → 实际 slideN.xml 路径列表。"""
    pres = ET.fromstring(z.read("ppt/presentation.xml"))
    rels = ET.fromstring(z.read("ppt/_rels/presentation.xml.rels"))
    rid_to_target = {rel.get("Id"): rel.get("Target") for rel in rels}
    order = []
    for sld_id in pres.iter(qn("p", "sldId")):
        rid = sld_id.get(qn("r", "id"))
        target = rid_to_target.get(rid, "")
        target = target.replace("../", "").lstrip("/")
        if not target.startswith("ppt/"):
            target = "ppt/" + target
        order.append(target)
    return order


def dump(pptx_path):
    lines = []
    with zipfile.ZipFile(pptx_path) as z:
        for i, target in enumerate(slide_order(z), 1):
            root = ET.fromstring(z.read(target))
            lines.append(f"## Slide {i} ({target})")
            for name, text in shape_texts(root):
                flag = "  << RESIDUE?" if RESIDUE_RE.search(text) else ""
                for j, line in enumerate(text.splitlines() or [text]):
                    prefix = f"- [{name}] " if j == 0 else "  "
                    lines.append(f"{prefix}{line}{flag if j == 0 else ''}")
            notes = notes_text(z, i)
            if notes:
                lines.append(f"- [notes] {notes[:400]}")
            lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pptx")
    ap.add_argument("--out")
    args = ap.parse_args()
    if not Path(args.pptx).is_file():
        print(f"ERROR: not found: {args.pptx}", file=sys.stderr)
        return 1
    text = dump(args.pptx)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"OK dump -> {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
