#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply guarded local edits to an existing PPTX and retain before/after snapshots."""
import argparse
import copy
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.util import Inches

from create_deck import add_chart, add_image, add_table, add_text, resolve, set_body, set_notes, sha256


def find_shape(slide, operation):
    target = operation.get("target", {})
    matches = []
    for shape in slide.shapes:
        if target.get("shape_name") is not None and shape.name == target["shape_name"]:
            matches.append(shape)
        elif target.get("shape_id") is not None and shape.shape_id == target["shape_id"]:
            matches.append(shape)
        elif target.get("placeholder_idx") is not None and shape.is_placeholder and shape.placeholder_format.idx == target["placeholder_idx"]:
            matches.append(shape)
    if len(matches) != 1:
        raise ValueError(f"target must resolve to exactly one shape, got {len(matches)}: {target}")
    shape = matches[0]
    if "expected_text" in target:
        actual = shape.text if hasattr(shape, "text") else ""
        if actual != target["expected_text"]:
            raise ValueError(f"expected_text mismatch for {shape.name}: {actual!r}")
    return shape


def check_box(shape, expected):
    if not expected:
        return
    actual = {"x": shape.left / 914400, "y": shape.top / 914400, "w": shape.width / 914400, "h": shape.height / 914400}
    for key, value in expected.items():
        if abs(actual[key] - value) > 0.002:
            raise ValueError(f"expected_box mismatch {key}: actual={actual[key]} expected={value}")


def box(shape):
    return {"x": round(shape.left / 914400, 4), "y": round(shape.top / 914400, 4),
            "w": round(shape.width / 914400, 4), "h": round(shape.height / 914400, 4)}


def chart_data(chart):
    return {"categories": [str(c) for c in chart.plots[0].categories],
            "series": [{"name": s.name, "values": list(s.values)} for s in chart.series]}


def replace_runs(shape, replacements):
    if not getattr(shape, "has_text_frame", False):
        raise ValueError("replace_runs requires a text shape")
    counts = []
    for repl in replacements:
        count = 0
        for p in shape.text_frame.paragraphs:
            for run in p.runs:
                occurrences = run.text.count(repl["expected"])
                if occurrences:
                    run.text = run.text.replace(repl["expected"], repl["new"])
                    count += occurrences
        if count != 1:
            raise ValueError(f"run replacement expected exactly once, got {count}: {repl['expected']}")
        counts.append(count)
    return counts


def remove_shape(shape):
    element = shape._element
    element.getparent().remove(element)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--workdir", required=True)
    args = ap.parse_args()
    edit_path = Path(args.plan).resolve(); edit_base = edit_path.parent
    outdir = Path(args.outdir).resolve(); workdir = Path(args.workdir).resolve()
    try:
        edit = json.loads(edit_path.read_text(encoding="utf-8-sig"))
        if edit.get("base_plan"):
            base_path = resolve(edit["base_plan"], edit_base)
            plan = json.loads(base_path.read_text(encoding="utf-8-sig"))
            plan_base = base_path.parent
        else:
            plan = copy.deepcopy(edit)
            plan_base = edit_base
        source = resolve(edit["starting_deck"], edit_base)
        if not source.is_file():
            raise FileNotFoundError(source)
        prs = Presentation(str(source))
        operations = edit.get("operations", [])
        if not operations:
            raise ValueError("at least one explicit edit operation is required")
        if any(op["type"] == "reorder_slides" for op in operations[:-1]):
            raise ValueError("reorder_slides must be the final operation")
        source_hash = sha256(source)
        revision_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_") + source_hash[:10]
        revision_dir = workdir / "revisions" / revision_id
        revision_dir.mkdir(parents=True, exist_ok=False)
        shutil.copy2(source, revision_dir / "before.pptx")
        changes, targets = [], {}
        touched_slides = set()
        for index, op in enumerate(operations, 1):
            if op["type"] == "reorder_slides":
                order = op["new_order"]
                if sorted(order) != list(range(1, len(prs.slides) + 1)):
                    raise ValueError("new_order must be a permutation of all slides")
                id_list = prs.slides._sldIdLst
                original = list(id_list)
                for item in original:
                    id_list.remove(item)
                for slide_number in order:
                    id_list.append(original[slide_number - 1])
                changes.append({"operation": index, "type": op["type"], "new_order": order})
                continue
            slide_number = op.get("slide")
            if not isinstance(slide_number, int) or not 1 <= slide_number <= len(prs.slides):
                raise ValueError(f"invalid slide number: {slide_number}")
            slide = prs.slides[slide_number - 1]
            slide_key = str(slide.slide_id)
            touched_slides.add(slide_key)
            targets.setdefault(slide_key, set())
            record = {"operation": index, "type": op["type"], "slide": slide_number, "slide_id": slide.slide_id}
            if op["type"] == "set_notes":
                before = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""
                notes_value = op.get("notes", {})
                if isinstance(notes_value, dict):
                    notes_value = "\n".join([f"Speaker: {notes_value.get('speaker', '')}",
                                             f"Transition: {notes_value.get('transition', '')}",
                                             f"Q&A: {notes_value.get('qa', '')}"])
                set_notes(slide, notes_value)
                record["before"] = before; record["after"] = slide.notes_slide.notes_text_frame.text
            else:
                if op["type"] in {"add_text", "add_image", "add_table", "add_chart"}:
                    element = copy.deepcopy(op["element"])
                    if op["type"] == "add_text":
                        shape = add_text(slide, element, plan.get("style", {}))
                    elif op["type"] == "add_image":
                        element["resolved_path"] = str(resolve(element["path"], edit_base))
                        shape = add_image(slide, element)
                    elif op["type"] == "add_table":
                        shape = add_table(slide, element, plan.get("style", {}))
                    else:
                        shape = add_chart(slide, element, plan.get("style", {}))
                    record["added_shape"] = {"name": shape.name, "shape_id": shape.shape_id, "box": box(shape)}
                    changes.append(record)
                    continue
                shape = find_shape(slide, op)
                targets[slide_key].add(shape.shape_id)
                record["shape"] = {"name": shape.name, "shape_id": shape.shape_id, "before_box": box(shape)}
                if op["type"] == "replace_runs":
                    record["before_text"] = shape.text
                    record["replacement_counts"] = replace_runs(shape, op["replacements"])
                    record["after_text"] = shape.text
                elif op["type"] == "replace_shape_text":
                    before = shape.text
                    if shape.is_placeholder:
                        set_body(slide, op.get("paragraphs", [op.get("new_text", "")]), op, plan.get("style", {}))
                    else:
                        shape.text_frame.text = op.get("new_text", "")
                    record["before_text"] = before; record["after_text"] = shape.text
                elif op["type"] == "move_resize":
                    check_box(shape, op.get("expected_box"))
                    for key, attr in (("x", "left"), ("y", "top"), ("w", "width"), ("h", "height")):
                        if key in op:
                            setattr(shape, attr, Inches(op[key]))
                    record["after_box"] = box(shape)
                elif op["type"] == "delete_shape":
                    record["deleted"] = True
                    remove_shape(shape)
                elif op["type"] == "update_chart":
                    if not getattr(shape, "has_chart", False):
                        raise ValueError("update_chart target is not a native chart")
                    before = chart_data(shape.chart)
                    if "expected_data" in op and before != op["expected_data"]:
                        raise ValueError(f"expected chart data mismatch: actual={before}")
                    data = CategoryChartData(); data.categories = op["data"]["categories"]
                    for series in op["data"]["series"]:
                        data.add_series(series["name"], series["values"])
                    shape.chart.replace_data(data)
                    record["before_data"] = before; record["after_data"] = chart_data(shape.chart)
                else:
                    raise ValueError(f"unsupported operation: {op['type']}")
            changes.append(record)
        outdir.mkdir(parents=True, exist_ok=True)
        output = outdir / "presentation.pptx"; prs.save(str(output))
        shutil.copy2(output, revision_dir / "after.pptx")
        resolved_plan = copy.deepcopy(plan)
        resolved_plan["mode"] = "adapt"; resolved_plan["starting_deck"] = str(source); resolved_plan.pop("template", None)
        for spec in resolved_plan.get("slides", []):
            for evidence in spec.get("evidence", []):
                evidence["source"] = str(resolve(evidence["source"], plan_base))
            for element in spec.get("elements", []):
                if element.get("path"):
                    element["path"] = str(resolve(element["path"], plan_base))
        (outdir / "deck_plan.json").write_text(json.dumps(resolved_plan, ensure_ascii=False, indent=2), encoding="utf-8")
        evidence = [{"slide": i, "slide_id": s.get("id", f"slide_{i}"), "claim": s.get("claim"),
                     "kind": s.get("kind", "content"), "evidence": s.get("evidence", [])}
                    for i, s in enumerate(resolved_plan.get("slides", []), 1)]
        (outdir / "evidence_map.json").write_text(json.dumps({"case_id": plan["case_id"], "slides": evidence}, ensure_ascii=False, indent=2), encoding="utf-8")
        notes = ["# Speaker notes", ""]
        for i, slide in enumerate(prs.slides, 1):
            notes += [f"## Slide {i}", "", slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else "", ""]
        (outdir / "speaker_notes.md").write_text("\n".join(notes), encoding="utf-8")
        (outdir / "change_log.json").write_text(json.dumps(changes, ensure_ascii=False, indent=2, default=list), encoding="utf-8")
        receipt = {"case_id": plan["case_id"], "revision_id": revision_id, "before": str(revision_dir / "before.pptx"),
                   "after": str(revision_dir / "after.pptx"), "source_sha256": source_hash, "output_sha256": sha256(output),
                   "target_shape_ids": {key: sorted(value) for key, value in targets.items()},
                   "touched_slide_ids": sorted(touched_slides),
                   "operation_count": len(operations), "label": edit.get("revision", {}).get("label", "local edit")}
        (outdir / "edit_receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        (revision_dir / "revision.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest = {"case_id": plan["case_id"], "status": "success", "mode": "edit", "source_deck": str(source),
                    "source_deck_sha256": source_hash, "pptx": "presentation.pptx", "pptx_sha256": sha256(output),
                    "slide_count": len(prs.slides), "revision_id": revision_id, "before_snapshot": receipt["before"],
                    "after_snapshot": receipt["after"], "notes_present": all(s.has_notes_slide for s in prs.slides)}
        (outdir / "deck_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "run_log.json").write_text(json.dumps({"status": "success", "revision_id": revision_id,
            "completed_utc": datetime.now(timezone.utc).isoformat(), "operations": len(operations)}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK revision={revision_id} operations={len(operations)} slides={len(prs.slides)} out={output}")
        return 0
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
