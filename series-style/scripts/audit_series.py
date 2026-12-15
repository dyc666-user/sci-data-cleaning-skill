#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Audit scientific preservation, asset identity and cross-figure style consistency."""
import argparse
import base64
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import imgmeta  # noqa: E402

SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
GEOMETRY = ["x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "rx", "ry",
            "d", "points", "transform", "width", "height", "viewBox"]


def local(tag):
    return tag.rsplit("}", 1)[-1]


def structure(root):
    return [(local(e.tag), e.get("id"), tuple((k, e.get(k)) for k in GEOMETRY if e.get(k) is not None)) for e in root.iter()]


def texts(root):
    return ["".join(e.itertext()) for e in root.iter() if local(e.tag) in {"text", "tspan"}]


def by_id(root):
    return {e.get("id"): e for e in root.iter() if e.get("id")}


def asset_uri(element):
    return element.get("href") or element.get(f"{{{XLINK}}}href") or ""


def allowed_colors(style):
    values = set(style.get("allowed_colors", []))
    values.update(style.get("color_map", {}).values())
    values.update(style.get("palette", {}).values())
    for role in style.get("roles", {}).values():
        for key in ("fill", "stroke"):
            if role.get(key) and str(role[key]).startswith("#"):
                values.add(role[key])
    return {x.upper() for x in values}


def used_colors(root):
    colors = set()
    for element in root.iter():
        for key, value in element.attrib.items():
            if key in {"fill", "stroke", "style", "color", "stop-color", "flood-color", "lighting-color"}:
                colors.update(x.upper() for x in re.findall(r"#[0-9A-Fa-f]{3,8}\b", value))
    return colors


def font_values(root):
    fonts = set()
    missing = []
    for element in root.iter():
        if local(element.tag) not in {"text", "tspan"}:
            continue
        value = element.get("font-family")
        if not value:
            match = re.search(r"(?:^|;)\s*font-family\s*:\s*([^;]+)", element.get("style", ""), re.I)
            value = match.group(1).strip() if match else None
        if value:
            fonts.add(value)
        else:
            missing.append(element.get("id"))
    return fonts, missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--allow-partial", action="store_true")
    args = ap.parse_args()
    root = Path(args.outdir).resolve()
    try:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        style = json.loads((root / "style_config.json").read_text(encoding="utf-8"))["style"]
        asset_map = json.loads((root / "asset_map.json").read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    failures, warnings, checks = [], [], []
    if manifest.get("case_id") != plan.get("case_id"):
        failures.append("manifest case_id differs from plan")
    if len(manifest.get("figures", [])) != len(plan.get("figures", [])):
        failures.append("figure count differs from plan")
    seen_targets = set()
    for mapping in plan.get("mappings", []):
        target = (mapping.get("figure_id"), mapping.get("node_id"))
        if target in seen_targets:
            failures.append(f"duplicate asset mapping target: {target}")
        seen_targets.add(target)
    actual_asset_counts = Counter()
    all_fonts = set()
    for figure in manifest.get("figures", []):
        fid = figure.get("id")
        if figure.get("status") != "success":
            if not figure.get("error"):
                failures.append(f"{fid}: failed figure lacks error")
            continue
        try:
            source = ET.parse(figure["source"]).getroot()
            output = ET.parse(root / figure["svg"]).getroot()
            if structure(source) != structure(output):
                failures.append(f"{fid}: element IDs/tags or scientific geometry changed")
            if texts(source) != texts(output):
                failures.append(f"{fid}: scientific text changed")
            if Counter(local(e.tag) for e in source.iter()) != Counter(local(e.tag) for e in output.iter()):
                failures.append(f"{fid}: element tag counts changed")
            if len(list(source.iter())) != figure.get("node_count"):
                failures.append(f"{fid}: manifest node count differs from source")
            fonts, missing = font_values(output)
            if missing:
                failures.append(f"{fid}: text nodes lack explicit font-family: {missing[:10]}")
            if style.get("font_family") and fonts != {style["font_family"]}:
                failures.append(f"{fid}: inconsistent fonts {sorted(fonts)}")
            all_fonts.update(fonts)
            unauthorized = used_colors(output) - allowed_colors(style)
            if style.get("strict_palette", True) and unauthorized:
                failures.append(f"{fid}: colors outside configured palette: {sorted(unauthorized)}")
            ids = by_id(output)
            for mapping in plan.get("mappings", []):
                if mapping.get("figure_id") != fid:
                    continue
                node = ids.get(mapping["node_id"])
                if node is None or local(node.tag) != "image":
                    failures.append(f"{fid}: mapped image node missing {mapping['node_id']}")
                    continue
                uri = asset_uri(node)
                if not uri.startswith("data:") or ";base64," not in uri:
                    failures.append(f"{fid}/{mapping['node_id']}: asset not embedded")
                    continue
                payload = base64.b64decode(uri.split(";base64,", 1)[1], validate=True)
                asset = next((a for a in asset_map["assets"] if a["asset_id"] == mapping["asset_id"]), None)
                if not asset or hashlib.sha256(payload).hexdigest() != asset["sha256"]:
                    failures.append(f"{fid}/{mapping['node_id']}: embedded asset bytes differ from mapping")
                else:
                    actual_asset_counts[mapping["asset_id"]] += 1
            preview = figure.get("preview")
            if not preview:
                failures.append(f"{fid}: actual PNG preview missing")
            else:
                if imgmeta.image_size(root / preview["path"]) != (preview["width_px"], preview["height_px"]):
                    failures.append(f"{fid}: PNG dimensions differ from manifest")
                checks.append(f"{fid}: source/output structure, text and asset mapping checked; PNG={preview['width_px']}x{preview['height_px']}")
        except Exception as exc:
            failures.append(f"{fid}: audit error {type(exc).__name__}: {exc}")
    for asset_id, expected in plan.get("required_asset_counts", {}).items():
        if actual_asset_counts[asset_id] != expected:
            failures.append(f"asset {asset_id}: used {actual_asset_counts[asset_id]} times, required {expected}")
    if len(all_fonts) > 1:
        failures.append(f"series uses multiple font families: {sorted(all_fonts)}")
    if manifest.get("status") == "partial" and not manifest.get("limitations"):
        failures.append("partial manifest lacks limitations")
    report = {"status": "pass" if not failures else "fail", "failures": failures, "warnings": warnings,
              "checks": checks, "series_fonts": sorted(all_fonts), "asset_usage": dict(actual_asset_counts),
              "scientific_preservation": "structural/text/geometry comparison only; semantic review of generated assets still required",
              "visual_review": "REQUIRED: view every PNG for object identity, stage placement, clipping, labels and cross-figure style"}
    (root / "series_audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{'OK' if not failures else 'FAIL'} figures={len(manifest.get('figures', []))} failures={len(failures)} warnings={len(warnings)}")
    for item in failures:
        print("FAIL:", item)
    if failures:
        return 2
    if manifest.get("status") != "success":
        return 3 if args.allow_partial else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
