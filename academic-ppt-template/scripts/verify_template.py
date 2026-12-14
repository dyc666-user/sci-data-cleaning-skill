#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Audit template inheritance, slot bindings, typography, cropping and batch consistency."""
import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

from pptx import Presentation

from create_deck import body_placeholder, choose_layout
from profile_template import theme_info
from text_layout import measure_shape
from verify_deck import template_parts


def luminance(hex_color):
    values = [int(hex_color[i:i+2], 16) / 255 for i in (0, 2, 4)]
    values = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in values]
    return 0.2126 * values[0] + 0.7152 * values[1] + 0.0722 * values[2]


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def geometry(shape):
    return [round(v / 914400, 4) for v in (shape.left, shape.top, shape.width, shape.height)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    outdir = Path(args.outdir).resolve()
    report = {"status": "running", "layout_bindings": [], "placeholder_bindings": [],
              "text_measurements": [], "batch_consistency": {}, "contrast": {}, "failures": []}
    def fail(code, message, slide=None):
        item = {"code": code, "message": message}
        if slide is not None:
            item["slide"] = slide
        report["failures"].append(item)
    try:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
        prs = Presentation(str(outdir / "presentation.pptx"))
        source_key = "starting_deck" if plan.get("mode") == "adapt" else "template"
        source = plan[source_key]
        old_parts = template_parts(source); new_parts = template_parts(outdir / "presentation.pptx")
        changed = sorted(name for name in old_parts if name not in new_parts or old_parts[name] != new_parts[name])
        report["template"] = {"source": source, "parts_checked": len(old_parts), "changed_parts": changed,
                              "themes": theme_info(outdir / "presentation.pptx")}
        if changed:
            fail("TEMPLATE_CHANGED", str(changed))
        source_notes, title_geometries = [], defaultdict(list)
        crop_allowed = {e.get("name") for s in plan["slides"] for e in s.get("elements", [])
                        if e.get("type") == "image" and e.get("fit") == "crop"}
        for index, (spec, slide) in enumerate(zip(plan["slides"], prs.slides), 1):
            if spec.get("layout_role"):
                role = spec["layout_role"]
                if role not in plan.get("layout_map", {}):
                    fail("LAYOUT_ROLE_UNMAPPED", role, index)
                else:
                    expected = choose_layout(prs, plan["layout_map"][role]).name
                    actual = slide.slide_layout.name
                    report["layout_bindings"].append({"slide": index, "role": role, "expected": expected, "actual": actual,
                                                      "layout_part": str(slide.slide_layout.part.partname)})
                    if expected != actual:
                        fail("WRONG_LAYOUT", f"expected={expected} actual={actual}", index)
            if spec.get("title"):
                if slide.shapes.title is None:
                    fail("TITLE_PLACEHOLDER_MISSING", "title did not use a title placeholder", index)
                else:
                    title_geometries[slide.slide_layout.name].append(geometry(slide.shapes.title))
            if spec.get("body") is not None and body_placeholder(slide) is None:
                fail("BODY_PLACEHOLDER_MISSING", "body did not use a content placeholder", index)
            for element in spec.get("elements", []):
                if element.get("placeholder_idx") is None:
                    continue
                idx = element["placeholder_idx"]
                try:
                    shape = slide.placeholders[idx]
                    binding = {"slide": index, "placeholder_idx": idx, "expected_name": element.get("name"),
                               "actual_name": shape.name, "type": element["type"], "is_placeholder": shape.is_placeholder,
                               "geometry": geometry(shape)}
                    report["placeholder_bindings"].append(binding)
                    if element.get("name") and shape.name != element["name"]:
                        fail("PLACEHOLDER_NAME_MISMATCH", f"expected={element['name']} actual={shape.name}", index)
                    if not shape.is_placeholder:
                        fail("PLACEHOLDER_INHERITANCE_LOST", str(idx), index)
                except Exception as exc:
                    fail("PLACEHOLDER_BINDING_MISSING", f"idx={idx}: {exc}", index)
            for shape in slide.shapes:
                if shape.name == "SourceNote":
                    source_notes.append(geometry(shape))
                if getattr(shape, "has_text_frame", False) and shape.text.strip():
                    try:
                        default = 8.5 if shape.name == "SourceNote" else plan.get("style", {}).get("body_font_size", 18)
                        measured = measure_shape(shape, plan.get("style", {}).get("font_family"),
                                                 plan.get("style", {}).get("font_file"), default)
                        measured["slide"] = index
                        report["text_measurements"].append(measured)
                        if not measured["fits"]:
                            fail("TEXT_OVERFLOW_ESTIMATE", json.dumps(measured, ensure_ascii=False), index)
                        if shape.name != "SourceNote":
                            minimum = plan.get("style", {}).get("min_title_font_size", 24) if shape == slide.shapes.title else plan.get("style", {}).get("min_body_font_size", 16)
                            if measured["font_sizes"] and min(measured["font_sizes"]) < minimum:
                                fail("BELOW_ROLE_MIN_FONT", f"shape={shape.name} sizes={measured['font_sizes']} minimum={minimum}", index)
                    except Exception as exc:
                        fail("FONT_MEASUREMENT_ERROR", f"{shape.name}: {type(exc).__name__}: {exc}", index)
                if shape.shape_type == 13:
                    cropped = any(abs(getattr(shape, key)) > 1e-6 for key in ("crop_left", "crop_right", "crop_top", "crop_bottom"))
                    if cropped and shape.name not in crop_allowed:
                        fail("UNDECLARED_IMAGE_CROP", shape.name, index)
                    if not cropped:
                        image_ratio = shape.image.size[0] / shape.image.size[1]
                        shape_ratio = shape.width / shape.height
                        if abs(image_ratio - shape_ratio) / image_ratio > 0.02:
                            fail("IMAGE_ASPECT_DISTORTION", f"image={image_ratio:.4f} shape={shape_ratio:.4f}", index)
        report["batch_consistency"]["source_note_geometries"] = sorted(set(tuple(x) for x in source_notes))
        if len(set(tuple(x) for x in source_notes)) > 1:
            fail("SOURCE_NOTE_INCONSISTENT", str(report["batch_consistency"]["source_note_geometries"]))
        title_report = {layout: sorted(set(tuple(x) for x in boxes)) for layout, boxes in title_geometries.items()}
        report["batch_consistency"]["title_geometries_by_layout"] = title_report
        for layout, boxes in title_report.items():
            if len(boxes) > 1 and layout not in plan.get("allow_title_geometry_variation", []):
                fail("TITLE_GEOMETRY_INCONSISTENT", f"layout={layout} boxes={boxes}")
        style = plan.get("style", {})
        background = style.get("background_color", "FFFFFF")
        for key, threshold in (("title_color", 3.0), ("body_color", 4.5)):
            if style.get(key):
                ratio = contrast(style[key], background)
                report["contrast"][key] = {"foreground": style[key], "background": background,
                                            "ratio": round(ratio, 2), "minimum": threshold}
                if ratio < threshold:
                    fail("CONTRAST_TOO_LOW", f"{key} ratio={ratio:.2f} minimum={threshold}")
        report["status"] = "pass" if not report["failures"] else "fail"
        (outdir / "template_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK status={report['status']} layouts={len(report['layout_bindings'])} placeholders={len(report['placeholder_bindings'])} failures={len(report['failures'])}")
        return 0 if report["status"] == "pass" else 2
    except Exception as exc:
        report["status"] = "fail"; report["failures"].append({"code": "VERIFIER_ERROR", "message": f"{type(exc).__name__}: {exc}"})
        (outdir / "template_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
