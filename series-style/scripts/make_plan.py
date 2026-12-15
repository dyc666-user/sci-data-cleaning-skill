#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_plan.py — 从 case.json 与输入盘点起草 series_plan.json。

Skill 的 compile/audit 流程以 plan 为执行输入。本脚本把机械部分一次做对：
  - 图稿清单（case.json 提及的图稿优先，否则 /input 下全部 SVG）；
  - 素材清单与 image 节点映射骨架（路径留空处必须人工补齐，不猜素材）；
  - 跨图样式基线：众数字体、出现频次归并的 color_map（把近似色映射到最频繁的
    代表色）、常见 class 的角色样式初值；
  - case.json 中可识别的素材数量要求写入 required_asset_counts。

草稿不是答案：Agent 必须按 case 的参考样式与保留要求复核修订 font/color/roles
与每处映射，再运行 compile_series.py。纯标准库实现。
"""
import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}\b")
FIGURE_KEYS = ("figure", "artwork", "diagram", "stage", "图稿", "插图稿")
ASSET_KEYS = ("asset", "material", "icon", "素材", "资源")


def local(tag):
    return tag.rsplit("}", 1)[-1]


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
    """产出 (路径, 字符串值)，用于在 case.json 里找文件名线索。"""
    if isinstance(obj, str):
        yield prefix, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f"{prefix}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{prefix}[{i}]")


def classify_mentions(case, inventory):
    """按 case.json 中引用文件处的键名，把点名文件分为 figure / asset / unknown。"""
    files = inventory.get("files", {})
    figure_named, asset_named, unknown_named = set(), set(), set()
    for prefix, text in walk_strings(case):
        keys = [k for k in re.split(r"\.|\[|\]", prefix) if k]
        lowered = " ".join(keys).lower()
        is_fig = any(k in lowered for k in FIGURE_KEYS)
        is_asset = any(k in lowered for k in ASSET_KEYS)
        for rel in files:
            name = rel.replace("\\", "/").rsplit("/", 1)[-1]
            if not name or name.lower() in ("readme", "license"):
                continue
            if name in text:
                if is_asset and not is_fig:
                    asset_named.add(rel)
                elif is_fig:
                    figure_named.add(rel)
                else:
                    unknown_named.add(rel)
    # 点名冲突时键名语义优先：同时被 figure 与 asset 键引用的按 asset 处理
    asset_named |= (figure_named & asset_named)
    figure_named -= asset_named
    return figure_named, asset_named, unknown_named


def scan_svg_style(path):
    """提取 SVG 中使用颜色、字体、字号、class 与 image 节点。"""
    root = ET.parse(path).getroot()
    colors, fonts, sizes, classes, image_nodes = [], [], [], Counter(), []
    for e in root.iter():
        classes.update(e.get("class", "").split())
        if local(e.tag) == "image" and e.get("id"):
            image_nodes.append(e.get("id"))
        for key in ("fill", "stroke", "style", "stop-color"):
            value = e.get(key)
            if value:
                colors.extend(m.group(0).upper() for m in HEX_RE.finditer(value))
        if local(e.tag) in ("text", "tspan"):
            fam = e.get("font-family")
            if not fam:
                m = re.search(r"(?:^|;)\s*font-family\s*:\s*([^;]+)", e.get("style", ""), re.I)
                fam = m.group(1).strip() if m else None
            if fam:
                fonts.append(fam.strip("'\""))
            size = e.get("font-size")
            if size:
                sizes.append(str(size).replace("px", ""))
    return colors, fonts, sizes, classes, image_nodes


def nearest(color, targets):
    c = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    return min(targets, key=lambda t: sum((c[i] - int(t[i:i + 2], 16)) ** 2 for i in range(3)))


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
    case_id = find_case_id(case) or "UNKNOWN_CASE"
    files = inventory.get("files", {})
    svg_files = sorted(rel for rel, meta in files.items()
                       if meta.get("kind") == "svg" and not meta.get("error"))
    figure_named, asset_named, unknown_named = classify_mentions(case, inventory)

    # 图稿：case.json 以 figure 语义点名的 SVG；点名不足时全部 SVG 兜底并提示复核
    named_fig = [rel for rel in svg_files if rel in figure_named]
    named_asset_svg = [rel for rel in svg_files if rel in asset_named]
    figure_files = named_fig if named_fig else svg_files
    notes = []
    if named_asset_svg:
        notes.append(f"按 asset 语义识别的素材 SVG: {named_asset_svg}")
    ambiguous_svg = [rel for rel in svg_files if rel in unknown_named
                     and rel not in figure_files and rel not in named_asset_svg]
    if ambiguous_svg:
        notes.append(f"以下 SVG 被 case 点名但键名语义不明，未列入图稿也未列为素材，请人工判定: {ambiguous_svg}")

    # 素材：点名过的图像文件优先；其余非图稿图像列为候选。映射只在名称匹配时生成，
    # 最终使用以 case 指定的素材与数量为准，候选清单不代表授权使用。
    raster_files = [rel for rel in sorted(files)
                    if rel not in figure_files and files[rel].get("kind") in ("png", "jpg", "jpeg", "webp", "gif")]
    svg_candidates = [rel for rel in sorted(files)
                      if rel not in figure_files and rel not in named_asset_svg and rel not in ambiguous_svg
                      and files[rel].get("kind") == "svg"]
    asset_files = sorted(named_asset_svg + raster_files) + svg_candidates
    if svg_candidates or ambiguous_svg:
        notes.append("以下文件仅作素材候选，未在 case 点名为素材的不得用于映射: "
                     + ", ".join(svg_candidates + ambiguous_svg))

    all_colors, all_fonts, all_sizes, all_classes = [], [], [], Counter()
    per_figure = {}
    for rel in figure_files:
        meta = files.get(rel, {})
        try:
            colors, fonts, sizes, classes, image_nodes = scan_svg_style(Path(meta["path"]))
        except Exception as exc:
            colors, fonts, sizes, classes, image_nodes = [], [], [], Counter(), []
            notes.append(f"{rel}: 样式扫描失败 {type(exc).__name__}: {exc}")
        all_colors.extend(colors)
        all_fonts.extend(fonts)
        all_sizes.extend(sizes)
        all_classes.update(classes)
        per_figure[rel] = {"image_nodes": image_nodes, "fonts": fonts, "colors": colors}

    # color_map：出现次数前 12 的颜色为代表色，其余近似色映射到最近代表色
    counts = Counter(all_colors)
    representatives = [c for c, _ in counts.most_common(12)]
    color_map = {}
    for color in counts:
        if color not in representatives:
            color_map[color] = nearest(color, representatives)

    font_family = Counter(all_fonts).most_common(1)
    font_family = font_family[0][0] if font_family else ""
    size_vals = []
    for s in all_sizes:
        try:
            size_vals.append(float(s))
        except ValueError:
            pass
    base_size = sorted(size_vals)[len(size_vals) // 2] if size_vals else 16.0

    class_roles, roles = {}, {}
    for cls, _ in all_classes.most_common(6):
        cls_l = cls.lower()
        if cls_l in ("title", "heading", "head"):
            class_roles[cls] = "title"
        elif cls_l in ("label", "axis", "tick", "text"):
            class_roles[cls] = "label"
        elif cls_l in ("note", "caption", "comment", "footnote"):
            class_roles[cls] = "note"
    if class_roles:
        roles = {
            "title": {"font_size": round(base_size * 1.6, 1), "font_weight": 700,
                      "fill": "#1F2933"},
            "label": {"font_size": base_size, "font_weight": 400, "fill": "#1F2933"},
            "note": {"font_size": round(base_size * 0.85, 1), "font_weight": 400,
                     "fill": "#52606D"},
        }

    figures = []
    for rel in figure_files:
        stem = rel.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
        figures.append({"id": stem, "source": files[rel]["path"], "output": f"{stem}.svg",
                        "node_roles": {}})

    assets, mappings, required = [], [], {}
    for idx, rel in enumerate(asset_files):
        stem = rel.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
        asset_id = re.sub(r"[^A-Za-z0-9_-]", "_", stem) or f"asset_{idx}"
        assets.append({"asset_id": asset_id, "path": files[rel]["path"], "role": ""})
        for f_rel, info in per_figure.items():
            f_id = f_rel.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
            for node in info["image_nodes"]:
                stem_n = re.sub(r"[^A-Za-z0-9_-]", "_", node.lower())
                if asset_id.lower() in stem_n or stem_n in asset_id.lower():
                    mappings.append({"figure_id": f_id, "node_id": node, "asset_id": asset_id,
                                     "stage": ""})
    if mappings:
        cnt = Counter(m["asset_id"] for m in mappings)
        required = dict(cnt)
    elif len(assets) == 1:
        # 单素材 × 单空 image 节点的常见模式：提出候选映射，标注待确认
        asset_id = assets[0]["asset_id"]
        for f_rel, info in per_figure.items():
            if len(info["image_nodes"]) == 1:
                f_id = f_rel.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
                mappings.append({"figure_id": f_id, "node_id": info["image_nodes"][0],
                                 "asset_id": asset_id, "stage": ""})
        if mappings:
            notes.append("单一素材 × 单 image 节点，已生成候选映射；请按 case 指定逐处确认，"
                         "未指定的图不得沿用此映射。")

    palette = {}
    for c in representatives[:8]:
        palette[f"c{len(palette)}"] = c
    # case.json 文本中明确出现的颜色视为案例指定样式线索
    case_colors = []
    for _, text in walk_strings(case):
        case_colors.extend(m.group(0).upper() for m in HEX_RE.finditer(text))
    for c in dict.fromkeys(case_colors):
        key = f"case_{len(palette)}"
        palette[key] = c
    if case_colors:
        notes.append("palette 中 case_* 项来自 case.json 文本，属于案例指定样式线索，优先于图稿统计色。")

    plan = {
        "case_id": str(case_id),
        "assets": assets,
        "required_asset_counts": required,
        "style": {
            "font_family": font_family,
            "strict_palette": False,
            "palette": palette,
            "color_map": color_map,
            "class_roles": class_roles,
            "roles": roles,
            "global_stroke": {},
        },
        "figures": figures,
        "mappings": mappings,
        "notes": notes + [
            "草稿由 make_plan.py 生成：请按 case 参考样式修订 font_family/color_map/roles；",
            "stage 与 role 需按 case 语义补齐；path 为空的素材映射不得提交；",
            "strict_palette 在确认允许色板后再置 true；参考 style-schema.md。",
        ],
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK draft plan -> {out} case_id={case_id} figures={len(figures)} "
          f"assets={len(assets)} mappings={len(mappings)} colors_mapped={len(color_map)} "
          f"font={font_family or '(none found)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
