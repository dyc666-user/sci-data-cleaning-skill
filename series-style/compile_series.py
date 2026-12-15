#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compile existing scientific SVGs to a shared style without changing their structure.

Only attributes are edited. Text, geometry, viewBox, element IDs and element counts
are preserved. Declared image nodes receive the exact mapped asset bytes as data URIs.
Exit 0 success; 1 plan error; 2 all failed; 3 partial.
"""
import argparse
import base64
import hashlib
import json
import mimetypes
import os
import platform
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG)
ET.register_namespace("xlink", XLINK)
GEOMETRY_ATTRS = {"x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "rx", "ry",
                  "d", "points", "transform", "width", "height", "viewBox"}


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256(path):
    return sha256_bytes(Path(path).read_bytes())


def local(tag):
    return tag.rsplit("}", 1)[-1]


def resolve(value, base):
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def set_style(element, key, value):
    parts = []
    found = False
    for item in element.get("style", "").split(";"):
        if not item.strip() or ":" not in item:
            continue
        k, v = item.split(":", 1)
        if k.strip().lower() == key.lower():
            parts.append(f"{key}:{value}")
            found = True
        else:
            parts.append(f"{k.strip()}:{v.strip()}")
    if not found:
        parts.append(f"{key}:{value}")
    element.set("style", ";".join(parts))


def set_visual(element, key, value):
    key = key.replace("_", "-")
    element.set(key, str(value))
    if element.get("style"):
        set_style(element, key, value)


def replace_colors(root, color_map):
    count = 0
    for element in root.iter():
        for key, value in list(element.attrib.items()):
            updated = value
            for old, new in color_map.items():
                pattern = re.compile(re.escape(old), re.I)
                updated, n = pattern.subn(new, updated)
                count += n
            if updated != value:
                element.set(key, updated)
    return count


def apply_role(element, role):
    for key, value in role.items():
        if key in {"fill", "stroke", "stroke_width", "stroke_linecap", "stroke_linejoin",
                   "font_size", "font_weight", "font_style", "opacity", "fill_opacity", "stroke_opacity"}:
            set_visual(element, key, value)


def compile_svg(source, destination, figure, style, assets, mappings):
    tree = ET.parse(source)
    root = tree.getroot()
    if local(root.tag) != "svg":
        raise ValueError("input root is not SVG")
    if any(local(e.tag) in {"script", "foreignObject"} for e in root.iter()):
        raise ValueError("script/foreignObject is not accepted in scientific SVG input")
    original = list(root.iter())
    original_text = ["".join(e.itertext()) for e in original if local(e.tag) in {"text", "tspan"}]
    original_ids = [e.get("id") for e in original if e.get("id")]
    if len(original_ids) != len(set(original_ids)):
        raise ValueError("SVG element IDs must be unique")
    by_id = {e.get("id"): e for e in original if e.get("id")}
    color_changes = replace_colors(root, style.get("color_map", {}))
    roles = style.get("roles", {})
    role_applications = []
    for element in root.iter():
        classes = set(element.get("class", "").split())
        for class_name in classes:
            role_name = style.get("class_roles", {}).get(class_name)
            if role_name:
                if role_name not in roles:
                    raise ValueError(f"undefined role {role_name}")
                apply_role(element, roles[role_name])
                role_applications.append({"node_id": element.get("id"), "role": role_name, "via": "class"})
    for node_id, role_name in figure.get("node_roles", {}).items():
        if node_id not in by_id:
            raise ValueError(f"role target not found: {node_id}")
        if role_name not in roles:
            raise ValueError(f"undefined role {role_name}")
        apply_role(by_id[node_id], roles[role_name])
        role_applications.append({"node_id": node_id, "role": role_name, "via": "id"})
    font = style.get("font_family")
    if font:
        for element in root.iter():
            if local(element.tag) in {"text", "tspan"}:
                set_visual(element, "font_family", font)
    stroke = style.get("global_stroke", {})
    for element in root.iter():
        has_stroke = element.get("stroke", "none").lower() != "none" or "stroke:" in element.get("style", "")
        if has_stroke:
            for key, value in stroke.items():
                set_visual(element, key, value)
    used_assets = []
    for mapping in mappings:
        if mapping.get("figure_id") != figure["id"]:
            continue
        node_id = mapping["node_id"]
        asset_id = mapping["asset_id"]
        if node_id not in by_id or local(by_id[node_id].tag) != "image":
            raise ValueError(f"asset target must be an existing image node: {node_id}")
        if asset_id not in assets:
            raise ValueError(f"undefined asset {asset_id}")
        asset = assets[asset_id]
        data = Path(asset["source_path"]).read_bytes()
        mime = mimetypes.guess_type(asset["source_path"])[0] or "application/octet-stream"
        if mime == "image/svg+xml" or Path(asset["source_path"]).suffix.lower() == ".svg":
            mime = "image/svg+xml"
        uri = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
        by_id[node_id].set("href", uri)
        by_id[node_id].set(f"{{{XLINK}}}href", uri)
        used_assets.append({"figure_id": figure["id"], "node_id": node_id, "asset_id": asset_id,
                            "stage": mapping.get("stage"), "sha256": sha256_bytes(data), "bytes": len(data)})
    if local(root.tag) != "svg" or len(list(root.iter())) != len(original):
        raise RuntimeError("internal error: element count changed")
    if ["".join(e.itertext()) for e in root.iter() if local(e.tag) in {"text", "tspan"}] != original_text:
        raise RuntimeError("internal error: text changed")
    destination.parent.mkdir(parents=True, exist_ok=True)
    tree.write(destination, encoding="utf-8", xml_declaration=True)
    return {"id": figure["id"], "status": "success", "source": str(source), "source_sha256": sha256(source),
            "svg": destination.name, "svg_sha256": sha256(destination), "node_count": len(original),
            "text_nodes": len(original_text), "color_replacements": color_changes,
            "role_applications": role_applications, "assets": used_assets,
            "viewBox": root.get("viewBox"), "width": root.get("width"), "height": root.get("height")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    plan_path = Path(args.plan).resolve()
    base = plan_path.parent
    outdir = Path(args.outdir).resolve()
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
        if not plan.get("case_id") or not plan.get("figures"):
            raise ValueError("plan requires case_id and figures")
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / "assets").mkdir(exist_ok=True)
        assets, asset_errors = {}, []
        for spec in plan.get("assets", []):
            source = resolve(spec["path"], base)
            asset = dict(spec, source_path=str(source))
            if not source.is_file():
                asset_errors.append(f"asset missing: {spec['asset_id']} {source}")
            else:
                suffix = source.suffix
                copied = outdir / "assets" / f"{spec['asset_id']}{suffix}"
                shutil.copy2(source, copied)
                asset.update({"path": str(copied.relative_to(outdir)).replace(os.sep, "/"), "sha256": sha256(source)})
                assets[spec["asset_id"]] = asset
        atomic_config = {"schema_version": "series-style/v1", "case_id": plan["case_id"], "style": plan["style"]}
        (outdir / "style_config.json").write_text(json.dumps(atomic_config, ensure_ascii=False, indent=2), encoding="utf-8")
        asset_doc = {"schema_version": "asset-stage-map/v1", "case_id": plan["case_id"],
                     "assets": [{k: v for k, v in a.items() if k != "source_path"} for a in assets.values()],
                     "mappings": plan.get("mappings", []), "errors": asset_errors}
        (outdir / "asset_map.json").write_text(json.dumps(asset_doc, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest = {"case_id": plan["case_id"], "status": "success", "plan_sha256": sha256(plan_path),
                    "figures": [], "limitations": list(asset_errors)}
        for figure in plan["figures"]:
            try:
                source = resolve(figure["source"], base)
                if not source.is_file():
                    raise FileNotFoundError(source)
                destination = outdir / figure.get("output", f"{figure['id']}.svg")
                mappings = [m for m in plan.get("mappings", []) if m.get("figure_id") == figure["id"]]
                for asset_id in {m["asset_id"] for m in mappings}:
                    if asset_id not in assets:
                        raise ValueError(f"asset unavailable: {asset_id}")
                result = compile_svg(source, destination, figure, plan["style"], assets, mappings)
                manifest["figures"].append(result)
            except Exception as exc:
                manifest["figures"].append({"id": figure.get("id"), "status": "failed",
                                            "error": f"{type(exc).__name__}: {exc}"})
                manifest["limitations"].append(f"{figure.get('id')}: {type(exc).__name__}: {exc}")
        success = sum(f["status"] == "success" for f in manifest["figures"])
        manifest["status"] = "success" if success == len(manifest["figures"]) else ("partial" if success else "failed")
        (outdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        run_log = {"completed_utc": datetime.now(timezone.utc).isoformat(), "status": manifest["status"],
                   "python": platform.python_version(), "plan": str(plan_path), "outdir": str(outdir)}
        (outdir / "run_log.json").write_text(json.dumps(run_log, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK status={manifest['status']} figures={success}/{len(manifest['figures'])} out={outdir}")
        return 0 if manifest["status"] == "success" else (3 if manifest["status"] == "partial" else 2)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
