#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Audit exported figures against their manifest and actual SVG/PNG contents.

Automated checks are not scientific, accessibility, or publisher certification.
A person must still view the PNG at final size. Exit 0 no failures; 1 unreadable;
2 failures; 3 partial accepted with --allow-partial.
"""
import argparse
import json
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd
from PIL import Image


def luminance(hex_color):
    h = hex_color.lstrip("#")
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(c1, c2):
    a, b = luminance(c1), luminance(c2)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--allow-partial", action="store_true")
    args = ap.parse_args()
    root = Path(args.outdir)
    try:
        manifest = json.loads((root / "figure_manifest.json").read_text(encoding="utf-8"))
        captions = (root / "captions.md").read_text(encoding="utf-8")
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    failures, warnings, checks = [], [], []
    if manifest.get("source", {}).get("sha256") not in captions:
        failures.append("captions lack source SHA256")
    if manifest.get("status") == "partial" and not manifest.get("limitations"):
        failures.append("partial manifest lacks limitations")
    if not manifest.get("figures"):
        failures.append("no figures declared")
    for figure in manifest.get("figures", []):
        fid = figure.get("id")
        if figure.get("status") == "failed":
            if not figure.get("error"):
                failures.append(f"{fid}: failure lacks error")
            continue
        try:
            mapping = json.loads((root / figure["mapping"]).read_text(encoding="utf-8"))
        except Exception as exc:
            failures.append(f"{fid}: mapping unreadable: {exc}")
            continue
        if abs(mapping.get("width_mm", 0) - figure.get("width_mm", -1)) > 1e-6:
            failures.append(f"{fid}: mapping width differs from manifest")
        png = figure.get("files", {}).get("png")
        if not png:
            failures.append(f"{fid}: real PNG preview missing")
        else:
            try:
                with Image.open(root / png["path"]) as im:
                    im.load()
                    dpi_info = im.info.get("dpi", (0, 0))
                    dpi = float(dpi_info[0])
                    checks.append(f"{fid}: PNG {im.width}x{im.height}, dpi={dpi:.2f}, mode={im.mode}")
                    if dpi < 299:
                        failures.append(f"{fid}: PNG dpi below 300")
                    effective_width = im.width / dpi * 25.4 if dpi else 0
                    if abs(effective_width - figure["width_mm"]) > 1.0:
                        failures.append(f"{fid}: PNG physical width {effective_width:.2f}mm differs from declared {figure['width_mm']}mm")
                    if im.mode == "RGBA":
                        alpha = im.getchannel("A")
                        if alpha.getextrema()[0] < 255:
                            failures.append(f"{fid}: PNG is not fully opaque despite opaque export policy")
            except Exception as exc:
                failures.append(f"{fid}: PNG unreadable: {exc}")
        svg = figure.get("files", {}).get("svg")
        if not svg:
            failures.append(f"{fid}: editable SVG missing")
        else:
            try:
                tree = ET.parse(root / svg["path"])
                texts = [e for e in tree.getroot().iter() if e.tag.endswith("text")]
                checks.append(f"{fid}: SVG editable text nodes={len(texts)}")
                if not texts:
                    failures.append(f"{fid}: SVG has no editable text nodes; fonts may have been outlined")
            except Exception as exc:
                failures.append(f"{fid}: SVG unreadable: {exc}")
        for panel in mapping.get("panels", []):
            pid = f"{fid}/{panel.get('id')}"
            plot_path = root / panel.get("plot_data", "")
            if not plot_path.is_file():
                failures.append(f"{pid}: plot data missing")
            else:
                try:
                    plot = pd.read_csv(plot_path)
                    if plot.empty:
                        failures.append(f"{pid}: plot data empty")
                except Exception as exc:
                    failures.append(f"{pid}: plot data unreadable: {exc}")
            if panel["type"] == "bar":
                if panel.get("baseline") != "zero":
                    failures.append(f"{pid}: bar baseline not zero")
                if panel.get("error", "none") != "none" and not panel.get("error_meaning"):
                    failures.append(f"{pid}: error bars lack definition")
                if not panel.get("n_per_category"):
                    failures.append(f"{pid}: bar n per category missing")
            if panel["type"] == "line" and panel.get("missing_policy") != "NaN gaps are preserved; no interpolation":
                failures.append(f"{pid}: line missing-data policy not explicit")
            if (panel.get("x_scale") == "log" or panel.get("y_scale") == "log") and "log_excluded_source_rows" not in panel:
                failures.append(f"{pid}: log scale lacks nonpositive-value record")
            for ann in panel.get("significance", []):
                if not ann.get("evidence") or not ann.get("method") or not ann.get("label"):
                    failures.append(f"{pid}: significance annotation lacks evidence/method/label")
                if not isinstance(ann.get("p"), (int, float)) or not 0 <= ann["p"] <= 1:
                    failures.append(f"{pid}: significance p invalid")
            bg = manifest.get("export", {}).get("background", "#FFFFFF")
            for color in panel.get("palette", []):
                ratio = contrast(color, bg)
                if ratio < 3:
                    warnings.append(f"{pid}: {color} contrast {ratio:.2f}:1 below 3:1 screen cue; redundant encoding and visual review required")
    report = {"status": "pass" if not failures else "fail", "failures": failures, "warnings": warnings,
              "checks": checks, "visual_review": "REQUIRED: view actual PNG at final physical size for clipping, labels, legends, fonts and marks",
              "certification": "none; automated audit does not prove scientific validity, accessibility or journal compliance"}
    (root / "visual_audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{'OK' if not failures else 'FAIL'} figures={len(manifest.get('figures', []))} failures={len(failures)} warnings={len(warnings)}")
    for item in failures:
        print("FAIL:", item)
    for item in warnings:
        print("WARN:", item)
    if failures:
        return 2
    if manifest.get("status") != "success":
        return 3 if args.allow_partial else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
