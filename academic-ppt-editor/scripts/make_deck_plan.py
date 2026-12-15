#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_deck_plan.py — 从 case.json 与输入盘点生成 deck_plan.json 脚手架。

机械部分一次做对：create/adapt 模式识别、模板/起始 deck 绝对路径、
真实 layout 名称、主题字体、页数约束、每页骨架（kind/title/evidence/notes 槽位）。
脚手架不是答案：Agent 必须按论文实际内容填写每页 claim、正文、元素与
逐字 evidence quote，再运行 create_deck.py。纯标准库实现。
"""
import argparse
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"


def find_case_id(case):
    for key in ("case_id", "caseId", "id"):
        if isinstance(case, dict) and isinstance(case.get(key), (str, int)):
            return case[key]
    if isinstance(case, dict):
        for v in case.values():
            if isinstance(v, (dict, list)):
                cid = find_case_id(v)
                if cid is not None:
                    return cid
    if isinstance(case, list):
        for v in case:
            if isinstance(v, (dict, list)):
                cid = find_case_id(v)
                if cid is not None:
                    return cid
    return None


def walk_strings(obj, prefix=""):
    if isinstance(obj, str):
        yield prefix, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f"{prefix}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{prefix}[{i}]")


def theme_fonts(pptx_path):
    """从 ppt/theme/theme1.xml 提取 major/minor 拉丁字体（模板主题字体）。"""
    try:
        with zipfile.ZipFile(pptx_path) as z:
            for name in sorted(n for n in z.namelist()
                               if re.fullmatch(r"ppt/theme/theme\d+\.xml", n)):
                root = ET.fromstring(z.read(name))
                fonts = {}
                for scheme in root.iter(f"{{{A_NS}}}fontScheme"):
                    for role in ("majorFont", "minorFont"):
                        node = scheme.find(f"{{{A_NS}}}{role}")
                        if node is not None:
                            latin = node.find(f"{{{A_NS}}}latin")
                            if latin is not None and latin.get("typeface"):
                                fonts[role] = latin.get("typeface")
                if fonts:
                    return fonts
    except Exception:
        pass
    return {}


def slide_count_hints(case):
    """从 case.json 文本里找页数约束。"""
    hints = {}
    for _, text in walk_strings(case):
        for m in re.finditer(r"(?:exactly|恰好|共|exact)\s*(\d{1,2})\s*(?:页|slides?)", text, re.I):
            hints.setdefault("exact", int(m.group(1)))
        for m in re.finditer(r"(\d{1,2})\s*[-–~]\s*(\d{1,2})\s*(?:页|slides?)", text, re.I):
            hints.setdefault("min", int(m.group(1)))
            hints.setdefault("max", int(m.group(2)))
        for m in re.finditer(r"(?:at most|不超过|至多|最多)\s*(\d{1,2})\s*(?:页|slides?)", text, re.I):
            hints.setdefault("max", int(m.group(1)))
        for m in re.finditer(r"(?:at least|不少于|至少)\s*(\d{1,2})\s*(?:页|slides?)", text, re.I):
            hints.setdefault("min", int(m.group(1)))
    return hints


def adapt_hints(case):
    for _, text in walk_strings(case):
        if re.search(r"(?i)(adapt|starting[_ ]deck|修改|改稿|在此基础上|起始)", text):
            return True
    return False


def layout_kinds(layouts):
    """把模板 layout 粗分为 title/section/content/blank。"""
    result = {}
    for lay in layouts:
        name = (lay.get("name") or "").lower()
        idx = lay.get("index")
        if any(k in name for k in ("title slide", "封面", "cover")) or idx == 0 and "title" in name:
            result.setdefault("title", idx)
        elif any(k in name for k in ("section", "章节", "divider")):
            result.setdefault("section", idx)
        elif "blank" in name or "空白" in name:
            result.setdefault("blank", idx)
        elif "title" in name:
            result.setdefault("content", idx)
    result.setdefault("content", 1)
    result.setdefault("title", 0)
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    try:
        case = json.loads(Path(args.case).read_text(encoding="utf-8-sig"))
        inventory = json.loads(Path(args.inventory).read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    files = inventory.get("files", {})
    pptx_files = {rel: meta for rel, meta in files.items() if meta.get("kind") == "pptx"}
    notes = []
    template_rel, starting_rel = None, None
    for rel in pptx_files:
        name = rel.lower()
        if "template" in name or "模板" in name:
            template_rel = rel
        elif "starting" in name or "deck" in name or "起始" in name:
            starting_rel = rel
    if template_rel is None and len(pptx_files) == 1:
        only = next(iter(pptx_files))
        if adapt_hints(case):
            starting_rel = only
        else:
            template_rel = only
    if template_rel is None and starting_rel is None and pptx_files:
        notes.append("多个 PPTX 且无法从文件名区分模板/起始 deck，请人工指定后再生成计划。")

    adapt = starting_rel is not None
    source_rel = starting_rel if adapt else template_rel
    layouts = []
    if source_rel:
        layouts = pptx_files[source_rel].get("layouts", [])
    kinds = layout_kinds(layouts)
    fonts = theme_fonts(pptx_files[source_rel]["path"]) if source_rel else {}

    hints = slide_count_hints(case)
    constraints = dict(hints)
    if adapt and source_rel:
        existing = pptx_files[source_rel].get("slide_count")
        if existing:
            constraints = {"exact": existing}
            notes.append(f"adapt 模式：页数锁定为起始 deck 的 {existing} 页。")

    slide_specs = []
    if adapt and source_rel:
        for slide in pptx_files[source_rel].get("slides", []):
            slide_specs.append({
                "id": f"slide_{slide['index']}", "kind": "content",
                "title": "", "claim": "", "body": None, "elements": [],
                "evidence": [], "notes": {"speaker": "", "transition": "", "qa": ""},
                "_scaffold_note": "adapt：同序号对应起始 deck 现有页，只更新声明字段",
            })
    else:
        count = constraints.get("exact") or constraints.get("max") or 6
        archetypes = ["title"] + ["content"] * max(0, count - 2) + (["conclusion"] if count >= 2 else [])
        for i, kind in enumerate(archetypes[:count], 1):
            lay_idx = kinds["title"] if kind == "title" else kinds.get("content", 1)
            slide_specs.append({
                "id": f"slide_{i}", "kind": kind, "layout": lay_idx,
                "title": "", "claim": "", "body": [], "elements": [],
                "evidence": [], "notes": {"speaker": "", "transition": "", "qa": ""},
            })
        notes.append("create 骨架按 title → content × n → conclusion 排布；"
                     "如需 section divider 或图文混排，用盘点中的真实 layout 名称/索引替换 layout 字段。")

    plan = {
        "case_id": str(find_case_id(case) or "UNKNOWN_CASE"),
        "mode": "adapt" if adapt else "create",
        ("starting_deck" if adapt else "template"): (files[source_rel]["path"] if source_rel else ""),
        "slide_count": constraints,
        "style": {
            "font_family": fonts.get("minorFont") or fonts.get("majorFont") or "",
            "title_font_family": fonts.get("majorFont") or fonts.get("minorFont") or "",
            "min_font_size": 12,
        },
        "strict_numbers": True,
        "slides": slide_specs,
        "notes": notes + [
            "脚手架由 make_deck_plan.py 生成：请按论文实际内容填写每页 claim/title/body/elements，",
            "evidence 逐条填 source/物理页码/section/ref/attribution/逐字 quote（见 references/narrative-evidence.md），",
            "字体默认取模板主题字体；若改用其他字体，参照 references/runtime-contract.md 的字体安全规则。",
        ],
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK scaffold -> {out} mode={plan['mode']} slides={len(slide_specs)} "
          f"layouts={len(layouts)} theme_fonts={fonts or '(none found)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
