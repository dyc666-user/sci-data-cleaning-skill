#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply exact scientific label replacements with measured multilingual SVG layout.

Only declared text nodes are changed. Non-target XML elements and attributes are
preserved. Exact source text, glyph coverage and fitted boxes are validated.
Exit 0 success; 1 plan error; 2 all failed; 3 partial.
"""
import argparse
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from PIL import ImageFont
from fontTools.ttLib import TTFont

SVG = "http://www.w3.org/2000/svg"
XML = "http://www.w3.org/XML/1998/namespace"
ET.register_namespace("", SVG)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def local(tag):
    return tag.rsplit("}", 1)[-1]


def resolve(value, base):
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def find_font(family, explicit=None):
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise FileNotFoundError(path)
        return str(path.resolve())
    candidates = [Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/msyh.ttc"),
                  Path("C:/Windows/Fonts/NotoSansSC-VF.ttf"), Path("C:/Windows/Fonts/simhei.ttf"),
                  Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
                  Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")]
    if family and family.lower() not in {"arial", "sans-serif"}:
        candidates = [Path("C:/Windows/Fonts/NotoSansSC-VF.ttf"), Path("C:/Windows/Fonts/msyh.ttc"),
                      Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")] + candidates
    if family and ("noto" in family.lower() or "cjk" in family.lower() or "hei" in family.lower()):
        preferred = [p for p in candidates if p.is_file() and any(k in p.name.lower() for k in ("noto", "msyh", "simhei"))]
        if preferred:
            return str(preferred[0].resolve())
    if family and family.lower() in {"arial", "dejavu sans"}:
        preferred = [p for p in candidates if p.is_file() and ("arial" in p.name.lower() or "dejavu" in p.name.lower())]
        if preferred:
            return str(preferred[0].resolve())
    fc_match = shutil.which("fc-match")
    if fc_match and family:
        proc = subprocess.run([fc_match, "-f", "%{file}", family], text=True, encoding="utf-8", errors="replace",
                              capture_output=True, timeout=20)
        if proc.returncode == 0 and proc.stdout.strip() and Path(proc.stdout.strip()).is_file():
            return str(Path(proc.stdout.strip()).resolve())
    try:
        from matplotlib import font_manager
        path = font_manager.findfont(family or "DejaVu Sans", fallback_to_default=False)
        if Path(path).is_file():
            return str(Path(path).resolve())
    except Exception:
        pass
    for path in candidates:
        if path.is_file():
            return str(path.resolve())
    raise RuntimeError(f"no measurable font found for {family}")


def check_glyphs(font_path, labels):
    font = TTFont(font_path, fontNumber=0, lazy=True)
    try:
        cmap = set()
        for table in font["cmap"].tables:
            cmap.update(table.cmap)
        missing = sorted({ch for label in labels for ch in label["text"] if not ch.isspace() and ord(ch) not in cmap})
        if missing:
            raise ValueError(f"font lacks required glyphs: {missing[:20]}")
    finally:
        font.close()


def font(font_path, size):
    return ImageFont.truetype(font_path, max(4, round(size * 4)))


def width(font_path, size, text):
    return font(font_path, size).getlength(text) / 4


def tokens(text, lang):
    if lang.lower().startswith("zh"):
        return re.findall(r"[A-Za-z0-9_+\-./%±ΔΨα-ωΑ-Ω]+|\s+|.", text)
    return re.findall(r"\S+\s*", text)


def wrap_label(label, font_path, size, max_width):
    visual = []
    paragraphs = label["text"].split("\n")
    for pi, paragraph in enumerate(paragraphs):
        current = ""
        for token in tokens(paragraph, label["lang"]):
            candidate = current + token
            if current and width(font_path, size, candidate.strip()) > max_width:
                visual.append(current.strip())
                current = token.lstrip()
            else:
                current = candidate
        if current or not paragraph:
            visual.append(current.strip())
        if pi < len(paragraphs) - 1 and not visual:
            visual.append("")
    if not visual:
        visual = [""]
    if any(width(font_path, size, line) > max_width + 1e-6 for line in visual):
        raise ValueError(f"unbreakable token exceeds label box: {label['text']}")
    return visual


def layout_edit(element, edit, default_family):
    original = "".join(element.itertext())
    if original != edit["expected_text"]:
        raise ValueError(f"source text mismatch for {edit['node_id']}: expected {edit['expected_text']!r}, found {original!r}")
    box = edit["box"]
    bx, by, bw, bh = (float(box[k]) for k in ("x", "y", "width", "height"))
    if bw <= 0 or bh <= 0:
        raise ValueError("label box must be positive")
    family = edit.get("font_family", default_family)
    font_path = find_font(family, edit.get("font_path"))
    check_glyphs(font_path, edit["labels"])
    max_size = float(edit.get("font_size", 24))
    min_size = float(edit.get("min_font_size", 10))
    gap = float(edit.get("line_gap", 4))
    anchor = edit.get("text_anchor", "start")
    if anchor not in {"start", "middle", "end"}:
        raise ValueError("text_anchor must be start/middle/end")
    chosen = None
    size = max_size
    while size >= min_size - 1e-9:
        groups, total_height, max_width = [], 0.0, 0.0
        failed = False
        for gi, label in enumerate(edit["labels"]):
            label_size = size * float(label.get("scale", 1.0))
            try:
                lines = wrap_label(label, font_path, label_size, bw)
            except ValueError:
                failed = True
                break
            line_height = label_size * 1.2
            groups.append({"label": label, "size": label_size, "lines": lines, "line_height": line_height})
            total_height += len(lines) * line_height
            if gi < len(edit["labels"]) - 1:
                total_height += gap
            max_width = max(max_width, *(width(font_path, label_size, line) for line in lines))
        if not failed and total_height <= bh + 1e-9:
            chosen = {"size": size, "groups": groups, "height": total_height, "width": max_width}
            break
        size -= 0.5
    if chosen is None:
        raise ValueError(f"label {edit['node_id']} cannot fit without deleting text or going below {min_size}")
    x = bx if anchor == "start" else (bx + bw if anchor == "end" else bx + bw / 2)
    element.set("x", str(x)); element.set("y", str(by))
    element.set("font-family", family); element.set("font-size", str(chosen["size"]))
    element.set("text-anchor", anchor)
    element.set("data-source-text", edit["expected_text"])
    for child in list(element):
        element.remove(child)
    element.text = None
    visual, baseline = [], by
    for gi, group in enumerate(groups):
        label_size = group["size"]
        for line in group["lines"]:
            baseline += label_size if not visual else group["line_height"]
            tspan = ET.SubElement(element, f"{{{SVG}}}tspan")
            tspan.set("x", str(x)); tspan.set("y", str(baseline)); tspan.set("font-size", str(label_size))
            tspan.set(f"{{{XML}}}lang", label_lang(group["label"]))
            tspan.set("data-lang", label_lang(group["label"]))
            tspan.text = line
            visual.append({"text": line, "lang": label_lang(group["label"]), "font_size": label_size,
                           "x": x, "y": baseline, "width": width(font_path, label_size, line)})
        if gi < len(groups) - 1:
            baseline += gap
    return {"node_id": edit["node_id"], "expected_text": original, "labels": edit["labels"],
            "language_lines": visual, "font_family": family, "font_path": font_path,
            "font_sha256": sha256(font_path), "fitted_font_size": chosen["size"], "text_anchor": anchor,
            "declared_box": box, "text_bbox": {"x": bx, "y": by, "width": chosen["width"], "height": chosen["height"]}}


def label_lang(label):
    lang = label["lang"].lower()
    if lang.startswith("zh"):
        return "zh-CN"
    if lang.startswith("en"):
        return "en"
    raise ValueError("only Chinese and English labels are supported")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    plan_path = Path(args.plan).resolve(); base = plan_path.parent
    outdir = Path(args.outdir).resolve()
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
        if not plan.get("case_id") or not plan.get("figures"):
            raise ValueError("plan requires case_id and figures")
        outdir.mkdir(parents=True, exist_ok=True)
        manifest = {"case_id": plan["case_id"], "status": "success", "plan_sha256": sha256(plan_path),
                    "figures": [], "limitations": []}
        label_map = {"case_id": plan["case_id"], "figures": []}
        for figure in plan["figures"]:
            try:
                source = resolve(figure["source"], base)
                tree = ET.parse(source); root = tree.getroot()
                by_id = {e.get("id"): e for e in root.iter() if e.get("id")}
                edits = figure.get("edits", [])
                if len({e["node_id"] for e in edits}) != len(edits):
                    raise ValueError("duplicate edit node_id")
                labels = []
                for edit in edits:
                    if edit["node_id"] not in by_id or local(by_id[edit["node_id"]].tag) != "text":
                        raise ValueError(f"edit target is not a text node: {edit['node_id']}")
                    labels.append(layout_edit(by_id[edit["node_id"]], edit, figure.get("font_family", "DejaVu Sans")))
                destination = outdir / figure.get("output", f"{figure['id']}.svg")
                tree.write(destination, encoding="utf-8", xml_declaration=True)
                record = {"id": figure["id"], "status": "success", "source": str(source), "source_sha256": sha256(source),
                          "svg": destination.name, "svg_sha256": sha256(destination), "language": figure["language"],
                          "neutral_node_ids": figure.get("neutral_node_ids", []),
                          "approved_unedited": figure.get("approved_unedited", []),
                          "protected_boxes": figure.get("protected_boxes", []), "labels": labels,
                          "width": root.get("width"), "height": root.get("height"), "viewBox": root.get("viewBox")}
                manifest["figures"].append(record)
                label_map["figures"].append({"id": figure["id"], "language": figure["language"], "labels": labels})
            except Exception as exc:
                manifest["figures"].append({"id": figure.get("id"), "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
                manifest["limitations"].append(f"{figure.get('id')}: {type(exc).__name__}: {exc}")
        success = sum(f["status"] == "success" for f in manifest["figures"])
        manifest["status"] = "success" if success == len(manifest["figures"]) else ("partial" if success else "failed")
        (outdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "label_map.json").write_text(json.dumps(label_map, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "run_log.json").write_text(json.dumps({"completed_utc": datetime.now(timezone.utc).isoformat(),
            "python": platform.python_version(), "status": manifest["status"], "plan": str(plan_path),
            "outdir": str(outdir)}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK status={manifest['status']} figures={success}/{len(manifest['figures'])} out={outdir}")
        return 0 if manifest["status"] == "success" else (3 if manifest["status"] == "partial" else 2)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
