#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Named PPTX snapshots, per-slide native-object diffs and recoverable rollback."""
import argparse
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from pptx import Presentation

from verify_deck import template_parts


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def box(shape):
    return [shape.left, shape.top, shape.width, shape.height]


def chart_data(shape):
    if not getattr(shape, "has_chart", False):
        return None
    return {"categories": [str(c) for c in shape.chart.plots[0].categories],
            "series": [{"name": s.name, "values": list(s.values)} for s in shape.chart.series]}


def shape_record(shape):
    return {"name": shape.name, "type": str(shape.shape_type), "box": box(shape),
            "text": shape.text if hasattr(shape, "text") else None,
            "image_sha1": shape.image.sha1 if shape.shape_type == 13 else None,
            "chart": chart_data(shape)}


def notes(slide):
    return slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""


def snapshot(args):
    pptx = Path(args.pptx).resolve(); workdir = Path(args.workdir).resolve()
    if not pptx.is_file():
        raise FileNotFoundError(pptx)
    versions = workdir / "versions"; versions.mkdir(parents=True, exist_ok=True)
    existing = sorted(p for p in versions.iterdir() if p.is_dir() and re.fullmatch(r"v\d{3}", p.name))
    number = max([int(p.name[1:]) for p in existing] or [0]) + 1
    dest = versions / f"v{number:03d}"; dest.mkdir()
    copied = dest / "presentation.pptx"; shutil.copy2(pptx, copied)
    manifest = {"version": dest.name, "label": args.label, "note": args.note or "", "source": str(pptx),
                "snapshot": str(copied), "sha256": sha256(copied), "created_utc": datetime.now(timezone.utc).isoformat(),
                "parent": existing[-1].name if existing else None}
    (dest / "version.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    index = [{"version": p.name, **json.loads((p / "version.json").read_text(encoding="utf-8-sig"))}
             for p in sorted(versions.glob("v[0-9][0-9][0-9]")) if (p / "version.json").is_file()]
    (workdir / "version_index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK version={dest.name} sha256={manifest['sha256']}")
    return 0


def diff(args):
    before_path = Path(args.before).resolve(); after_path = Path(args.after).resolve()
    before = Presentation(str(before_path)); after = Presentation(str(after_path))
    after_by_id = {str(s.slide_id): (i, s) for i, s in enumerate(after.slides, 1)}
    before_by_id = {str(s.slide_id): (i, s) for i, s in enumerate(before.slides, 1)}
    report = {"before": str(before_path), "after": str(after_path), "before_sha256": sha256(before_path),
              "after_sha256": sha256(after_path), "before_slides": len(before.slides), "after_slides": len(after.slides),
              "changed_slides": [], "added_slide_ids": sorted(set(after_by_id) - set(before_by_id)),
              "deleted_slide_ids": sorted(set(before_by_id) - set(after_by_id))}
    markdown = ["# PPTX version diff", "", f"- Before: `{before_path.name}` ({report['before_sha256']})",
                f"- After: `{after_path.name}` ({report['after_sha256']})", ""]
    for slide_id, (before_index, old_slide) in before_by_id.items():
        if slide_id not in after_by_id:
            continue
        after_index, new_slide = after_by_id[slide_id]
        entry = {"slide_id": slide_id, "before_page": before_index, "after_page": after_index,
                 "position_changed": before_index != after_index, "layout_before": old_slide.slide_layout.name,
                 "layout_after": new_slide.slide_layout.name, "notes_changed": notes(old_slide) != notes(new_slide),
                 "shapes": [], "added_shapes": [], "deleted_shapes": []}
        new_shapes = {s.shape_id: s for s in new_slide.shapes}
        old_shapes = {s.shape_id: s for s in old_slide.shapes}
        for shape_id, old_shape in old_shapes.items():
            if shape_id not in new_shapes:
                entry["deleted_shapes"].append({"shape_id": shape_id, "name": old_shape.name})
                continue
            new_shape = new_shapes[shape_id]
            old_rec, new_rec = shape_record(old_shape), shape_record(new_shape)
            changes = {key: {"before": old_rec[key], "after": new_rec[key]} for key in old_rec if old_rec[key] != new_rec[key]}
            if changes:
                entry["shapes"].append({"shape_id": shape_id, "name": old_shape.name, "changes": changes})
        entry["added_shapes"] = [{"shape_id": shape_id, "name": shape.name} for shape_id, shape in new_shapes.items() if shape_id not in old_shapes]
        if entry["position_changed"] or entry["notes_changed"] or entry["shapes"] or entry["added_shapes"] or entry["deleted_shapes"] or entry["layout_before"] != entry["layout_after"]:
            report["changed_slides"].append(entry)
            markdown += [f"## Slide {before_index} → {after_index} ({slide_id})", ""]
            if entry["position_changed"]:
                markdown.append(f"- Reordered: {before_index} → {after_index}")
            if entry["notes_changed"]:
                markdown.append("- Speaker notes changed")
            for shape in entry["shapes"]:
                markdown.append(f"- {shape['name']}: {', '.join(shape['changes'])}")
            for shape in entry["added_shapes"]:
                markdown.append(f"- Added: {shape['name']}")
            for shape in entry["deleted_shapes"]:
                markdown.append(f"- Deleted: {shape['name']}")
            markdown.append("")
    old_template = template_parts(before_path); new_template = template_parts(after_path)
    report["template_changed_parts"] = sorted(name for name in old_template if name not in new_template or old_template[name] != new_template[name])
    report["summary"] = {"changed_slide_count": len(report["changed_slides"]), "unchanged_slide_count": len(before_by_id) - len(report["deleted_slide_ids"]) - len(report["changed_slides"]),
                         "template_changed": bool(report["template_changed_parts"])}
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = Path(args.markdown) if args.markdown else out.with_suffix(".md")
    md_path.write_text("\n".join(markdown), encoding="utf-8")
    print(f"OK changed_slides={len(report['changed_slides'])} template_changed={report['summary']['template_changed']} out={out}")
    return 0


def rollback(args):
    workdir = Path(args.workdir).resolve()
    if not re.fullmatch(r"v\d{3}", args.version):
        raise ValueError("version must be vNNN")
    source = workdir / "versions" / args.version / "presentation.pptx"
    if not source.is_file():
        raise FileNotFoundError(source)
    expected = json.loads((source.parent / "version.json").read_text(encoding="utf-8-sig"))["sha256"]
    if sha256(source) != expected:
        raise ValueError("snapshot SHA256 mismatch; rollback refused")
    out = Path(args.out).resolve(); out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, out)
    log = {"rolled_back_to": args.version, "source": str(source), "output": str(out), "sha256": sha256(out),
           "created_utc": datetime.now(timezone.utc).isoformat(), "history_preserved": True}
    (out.parent / "rollback_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK rollback={args.version} out={out}")
    return 0


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    snap = sub.add_parser("snapshot"); snap.add_argument("--pptx", required=True); snap.add_argument("--workdir", required=True); snap.add_argument("--label", required=True); snap.add_argument("--note", default="")
    d = sub.add_parser("diff"); d.add_argument("--before", required=True); d.add_argument("--after", required=True); d.add_argument("--out", required=True); d.add_argument("--markdown")
    rb = sub.add_parser("rollback"); rb.add_argument("--workdir", required=True); rb.add_argument("--version", required=True); rb.add_argument("--out", required=True)
    args = parser.parse_args()
    try:
        return {"snapshot": snapshot, "diff": diff, "rollback": rollback}[args.command](args)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
