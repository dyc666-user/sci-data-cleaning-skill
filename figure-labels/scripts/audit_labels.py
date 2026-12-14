#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Audit exact labels, language mode, layout boxes and non-target SVG preservation."""
import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image


def local(tag):
    return tag.rsplit("}", 1)[-1]


def norm(text, lang):
    return "".join(text.split()) if lang.lower().startswith("zh") else " ".join(text.split())


def lang_code(value):
    value = (value or "").lower()
    return "zh" if value.startswith("zh") else ("en" if value.startswith("en") else value)


def by_id(root):
    return {e.get("id"): e for e in root.iter() if e.get("id")}


def paths(root):
    result = {}
    def visit(element, path):
        result[path] = element
        for i, child in enumerate(list(element)):
            visit(child, path + (i,))
    visit(root, ())
    return result


def non_target_differences(source, output, target_ids):
    sp, op = paths(source), paths(output)
    targets = []
    for path, element in sp.items():
        if element.get("id") in target_ids:
            targets.append(path)
    def inside_target(path):
        return any(path[:len(t)] == t for t in targets)
    differences = []
    for path, element in sp.items():
        if inside_target(path):
            continue
        other = op.get(path)
        if other is None:
            differences.append(f"missing element at {path}")
            continue
        if element.tag != other.tag or element.attrib != other.attrib or element.text != other.text or element.tail != other.tail:
            differences.append(f"non-target element changed at {path} id={element.get('id')}")
    for path, element in op.items():
        if not inside_target(path) and path not in sp:
            differences.append(f"new non-target element at {path} id={element.get('id')}")
    return differences


def overlap(a, b):
    x = max(0, min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"]))
    y = max(0, min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"]))
    return x * y


def canvas_size(figure):
    try:
        return float(figure["width"]), float(figure["height"])
    except (TypeError, ValueError):
        parts = figure.get("viewBox", "").replace(",", " ").split()
        if len(parts) == 4:
            return float(parts[2]), float(parts[3])
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--allow-partial", action="store_true")
    args = ap.parse_args()
    root = Path(args.outdir)
    try:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    failures, checks, label_records = [], [], []
    if manifest.get("case_id") != plan.get("case_id"):
        failures.append("case_id differs from plan")
    if len(manifest.get("figures", [])) != len(plan.get("figures", [])):
        failures.append("figure/language output count differs from plan")
    for figure in manifest.get("figures", []):
        fid = figure.get("id")
        if figure.get("status") != "success":
            if not figure.get("error"):
                failures.append(f"{fid}: failed figure lacks error")
            continue
        try:
            source = ET.parse(figure["source"]).getroot()
            output = ET.parse(root / figure["svg"]).getroot()
            target_ids = {x["node_id"] for x in figure["labels"]}
            for difference in non_target_differences(source, output, target_ids):
                failures.append(f"{fid}: {difference}")
            ids = by_id(output)
            language = figure["language"]
            if language not in {"en", "zh", "bilingual"}:
                failures.append(f"{fid}: invalid language mode {language}")
            for label in figure["labels"]:
                node = ids.get(label["node_id"])
                record = {"figure_id": fid, "node_id": label["node_id"], "expected": label["labels"],
                          "language_pass": False, "layout_pass": False, "status": "failed"}
                if node is None:
                    failures.append(f"{fid}/{label['node_id']}: edited text node missing")
                    label_records.append(record)
                    continue
                tspans = [e for e in list(node) if local(e.tag) == "tspan"]
                actual_by_lang = {}
                for tspan in tspans:
                    actual_by_lang.setdefault(lang_code(tspan.get("data-lang")), []).append(tspan.text or "")
                expected_langs = sorted({lang_code(x["lang"]) for x in label["labels"]})
                if language == "bilingual" and expected_langs != ["en", "zh"]:
                    failures.append(f"{fid}/{label['node_id']}: bilingual label needs one Chinese and one English logical label")
                if language in {"en", "zh"} and expected_langs != [language]:
                    failures.append(f"{fid}/{label['node_id']}: label language does not match {language}")
                for expected in label["labels"]:
                    lang = lang_code(expected["lang"])
                    actual = (" " if lang == "en" else "").join(actual_by_lang.get(lang, []))
                    if norm(actual, lang) != norm(expected["text"], lang):
                        failures.append(f"{fid}/{label['node_id']}: visible {lang} text incomplete or altered")
                if sorted(actual_by_lang) != expected_langs:
                    failures.append(f"{fid}/{label['node_id']}: unexpected or missing language lines {sorted(actual_by_lang)}")
                record["actual_by_language"] = actual_by_lang
                record["language_pass"] = not any(label["node_id"] in x and "text" in x or label["node_id"] in x and "language" in x for x in failures)
                box, bbox = label["declared_box"], label["text_bbox"]
                if bbox["width"] > box["width"] + 1e-6 or bbox["height"] > box["height"] + 1e-6:
                    failures.append(f"{fid}/{label['node_id']}: measured text exceeds declared box")
                size = canvas_size(figure)
                if size and (box["x"] < 0 or box["y"] < 0 or box["x"] + box["width"] > size[0] or box["y"] + box["height"] > size[1]):
                    failures.append(f"{fid}/{label['node_id']}: label box outside canvas")
                if any(overlap(box, protected) > 0 for protected in figure.get("protected_boxes", [])):
                    failures.append(f"{fid}/{label['node_id']}: label box overlaps protected graphic")
                for other in figure["labels"]:
                    if other["node_id"] > label["node_id"] and overlap(box, other["declared_box"]) > 0:
                        failures.append(f"{fid}: label boxes overlap: {label['node_id']} / {other['node_id']}")
                record["layout_pass"] = not any(label["node_id"] in x and ("box" in x or "overlap" in x) for x in failures)
                record["status"] = "pass" if record["language_pass"] and record["layout_pass"] else "failed"
                label_records.append(record)
            source_text_ids = {e.get("id") for e in source.iter() if local(e.tag) == "text" and e.get("id")}
            unreviewed = source_text_ids - target_ids - set(figure.get("neutral_node_ids", [])) - set(figure.get("approved_unedited", []))
            if unreviewed:
                failures.append(f"{fid}: unreviewed non-target text nodes: {sorted(unreviewed)}")
            if language == "en":
                for text_id in source_text_ids:
                    node = ids.get(text_id)
                    if node is not None and re.search(r"[\u4e00-\u9fff]", "".join(node.itertext())):
                        failures.append(f"{fid}: English-only figure contains Chinese text at {text_id}")
            preview = figure.get("preview")
            if not preview:
                failures.append(f"{fid}: real PNG preview missing")
            else:
                with Image.open(root / preview["path"]) as im:
                    im.load()
                    if im.size != (preview["width_px"], preview["height_px"]):
                        failures.append(f"{fid}: PNG dimensions differ from manifest")
            checks.append(f"{fid}: exact labels, non-target XML, language mode and declared layout boxes checked")
        except Exception as exc:
            failures.append(f"{fid}: audit error {type(exc).__name__}: {exc}")
    report = {"status": "pass" if not failures else "fail", "failures": failures, "checks": checks,
              "labels": label_records, "visual_review": "REQUIRED: view PNG for glyph rendering, line breaks, crowding and protected graphics"}
    (root / "label_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{'OK' if not failures else 'FAIL'} figures={len(manifest.get('figures', []))} labels={len(label_records)} failures={len(failures)}")
    for item in failures:
        print("FAIL:", item)
    if failures:
        return 2
    if manifest.get("status") != "success":
        return 3 if args.allow_partial else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
