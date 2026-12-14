#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify that local edits did not alter non-target shapes or untouched slides."""
import argparse
import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

from pptx import Presentation

from verify_deck import template_parts


def canonical(element):
    return ET.canonicalize(ET.tostring(ET.fromstring(element.xml), encoding="unicode"))


def notes(slide):
    return slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--receipt", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    outdir = Path(args.outdir).resolve()
    report = {"status": "running", "non_target_shapes_checked": 0, "untouched_slides_checked": 0, "failures": []}
    try:
        receipt = json.loads(Path(args.receipt).read_text(encoding="utf-8-sig"))
        before = Presentation(receipt["before"]); after = Presentation(receipt["after"])
        before_slides = {str(s.slide_id): s for s in before.slides}
        after_slides = {str(s.slide_id): s for s in after.slides}
        if set(before_slides) != set(after_slides):
            report["failures"].append({"code": "SLIDE_ID_SET_CHANGED"})
        touched = set(receipt.get("touched_slide_ids", []))
        target_ids = receipt.get("target_shape_ids", {})
        for slide_id, old_slide in before_slides.items():
            if slide_id not in after_slides:
                continue
            new_slide = after_slides[slide_id]
            if slide_id not in touched:
                report["untouched_slides_checked"] += 1
                if canonical(old_slide._element) != canonical(new_slide._element) or notes(old_slide) != notes(new_slide):
                    report["failures"].append({"code": "UNTOUCHED_SLIDE_CHANGED", "slide_id": slide_id})
            new_shapes = {shape.shape_id: shape for shape in new_slide.shapes}
            targeted = set(target_ids.get(slide_id, []))
            for old_shape in old_slide.shapes:
                if old_shape.shape_id in targeted:
                    continue
                report["non_target_shapes_checked"] += 1
                new_shape = new_shapes.get(old_shape.shape_id)
                if new_shape is None:
                    report["failures"].append({"code": "NON_TARGET_DELETED", "slide_id": slide_id, "shape_id": old_shape.shape_id})
                    continue
                if canonical(old_shape._element) != canonical(new_shape._element):
                    report["failures"].append({"code": "NON_TARGET_SHAPE_CHANGED", "slide_id": slide_id,
                                               "shape_id": old_shape.shape_id, "name": old_shape.name})
                if old_shape.shape_type == 13 and new_shape.shape_type == 13 and old_shape.image.sha1 != new_shape.image.sha1:
                    report["failures"].append({"code": "NON_TARGET_IMAGE_CHANGED", "slide_id": slide_id, "shape_id": old_shape.shape_id})
        old_template = template_parts(receipt["before"]); new_template = template_parts(receipt["after"])
        changed = sorted(name for name in old_template if name not in new_template or old_template[name] != new_template[name])
        if changed:
            report["failures"].append({"code": "TEMPLATE_CHANGED", "parts": changed})
        report["template_parts_checked"] = len(old_template)
        report["status"] = "pass" if not report["failures"] else "fail"
        (outdir / "edit_verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK status={report['status']} non_target_shapes={report['non_target_shapes_checked']} untouched_slides={report['untouched_slides_checked']} failures={len(report['failures'])}")
        return 0 if report["status"] == "pass" else 2
    except Exception as exc:
        report["status"] = "fail"; report["failures"].append({"code": "VERIFIER_ERROR", "message": f"{type(exc).__name__}: {exc}"})
        (outdir / "edit_verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
