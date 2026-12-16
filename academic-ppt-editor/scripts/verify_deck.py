#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify slide structure, source quotes, references, notes and real previews."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import unicodedata
import zipfile
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deck_metrics  # noqa: E402
import imgmeta  # noqa: E402

from pptx import Presentation


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def norm(text):
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)
    return re.sub(r"\s+", "", text).lower()


@lru_cache(maxsize=128)
def pdf_page_text(path, page):
    exe = shutil.which("pdftotext")
    if exe:
        proc = subprocess.run([exe, "-f", str(page), "-l", str(page), "-layout", path, "-"],
                              capture_output=True, timeout=60)
        if proc.returncode == 0:
            return proc.stdout.decode("utf-8", "replace")
    from pypdf import PdfReader
    return PdfReader(path).pages[page - 1].extract_text() or ""


def source_text(source, page):
    path = Path(source)
    if path.suffix.lower() == ".pdf":
        if not page or page < 1:
            raise ValueError("PDF evidence requires a positive page")
        return pdf_page_text(str(path), page)
    return path.read_text(encoding="utf-8-sig")


def canonical_xml(data):
    root = ET.fromstring(data)
    return ET.canonicalize(ET.tostring(root, encoding="unicode"))


def template_parts(path):
    prefix = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")
    with zipfile.ZipFile(path) as z:
        return {name: canonical_xml(z.read(name)) for name in z.namelist()
                if name.startswith(prefix) and name.endswith((".xml", ".rels"))}


def visible_text(slide):
    texts = []
    for shape in slide.shapes:
        if shape.name in {"SourceNote", "SlideNumber"}:
            continue
        if hasattr(shape, "text") and shape.text:
            texts.append(shape.text)
        if getattr(shape, "has_table", False):
            for row in shape.table.rows:
                texts.extend(cell.text for cell in row.cells)
        if getattr(shape, "has_chart", False):
            chart = shape.chart
            if chart.has_title:
                texts.append(chart.chart_title.text_frame.text)
            for series in chart.series:
                texts.append(series.name)
                texts.extend(format(float(value), "g") for value in series.values if value is not None)
            if chart.value_axis.has_title:
                texts.append(chart.value_axis.axis_title.text_frame.text)
            if chart.category_axis.has_title:
                texts.append(chart.category_axis.axis_title.text_frame.text)
    return "\n".join(texts)


def notes_text(slide):
    return slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""


def rectangle(shape):
    return (int(shape.left), int(shape.top), int(shape.left + shape.width), int(shape.top + shape.height))


def intersection_ratio(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    area = max(0, x1 - x0) * max(0, y1 - y0)
    smaller = min(max(1, (a[2]-a[0])*(a[3]-a[1])), max(1, (b[2]-b[0])*(b[3]-b[1])))
    return area / smaller


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True, help="Resolved deck_plan.json written by create_deck.py")
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--skip-render", action="store_true", help="Development-only structural/evidence check")
    args = ap.parse_args()
    outdir = Path(args.outdir).resolve(); plan_path = Path(args.plan).resolve()
    report = {"case_id": None, "status": "running", "checks": {}, "slides": [], "failures": [],
              "visual_review": {"required": True, "status": "pending",
                                "note": "Automated checks do not certify typography or scientific meaning."}}
    def fail(code, message, slide=None):
        item = {"code": code, "message": message}
        if slide is not None:
            item["slide"] = slide
        report["failures"].append(item)
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
        report["case_id"] = plan["case_id"]
        prs = Presentation(str(outdir / "presentation.pptx"))
        report["checks"]["slide_count"] = {"actual": len(prs.slides), "required": plan.get("slide_count", {})}
        constraints = plan.get("slide_count", {})
        expected = constraints.get("exact", len(plan["slides"]))
        if len(prs.slides) != expected or len(prs.slides) != len(plan["slides"]):
            fail("SLIDE_COUNT", f"actual={len(prs.slides)} expected={expected}")
        source_key = "starting_deck" if plan.get("mode") == "adapt" else "template"
        source_parts = template_parts(plan[source_key]); output_parts = template_parts(outdir / "presentation.pptx")
        changed = sorted(name for name in source_parts if name not in output_parts or source_parts[name] != output_parts[name])
        added = sorted(set(output_parts) - set(source_parts))
        report["checks"]["template_preservation"] = {"source_parts": len(source_parts), "changed": changed, "added": added}
        unexpected_added = [name for name in added if not re.fullmatch(r"ppt/theme/theme\d+\.xml", name)]
        if changed or unexpected_added:
            fail("TEMPLATE_CHANGED", f"changed={changed}; unexpected_added={unexpected_added}")
        all_quotes_ok = True
        for index, spec in enumerate(plan["slides"], 1):
            slide = prs.slides[index - 1]
            text = visible_text(slide)
            notes = notes_text(slide)
            slide_result = {"slide": index, "id": spec.get("id"), "claim": spec.get("claim"),
                            "text_characters": len(text), "notes_characters": len(notes), "evidence": [], "warnings": []}
            if not text.strip():
                fail("NO_EDITABLE_TEXT", "slide has no native text", index)
            speaker = re.search(r"Speaker:\s*(.+)", notes)
            transition = re.search(r"Transition:\s*(.+)", notes)
            if not speaker or not speaker.group(1).strip():
                fail("NOTES_MISSING", "Speaker notes missing", index)
            if index < len(prs.slides) and (not transition or not transition.group(1).strip()):
                fail("TRANSITION_MISSING", "Transition missing", index)
            if norm(notes) == norm(text) or (norm(text) and norm(text) in norm(notes)):
                fail("NOTES_DUPLICATE", "notes merely repeat visible slide text", index)
            evidence = spec.get("evidence", [])
            if not evidence:
                fail("EVIDENCE_MISSING", "every slide requires a source locator", index)
            combined_quotes = ""
            for e in evidence:
                item = {"source": e.get("source"), "page": e.get("page"), "section": e.get("section"),
                        "ref": e.get("ref"), "kind": e.get("kind"), "attribution": e.get("attribution"), "verified": False}
                try:
                    if not e.get("source") or not Path(e["source"]).is_file():
                        raise FileNotFoundError(e.get("source"))
                    if not e.get("quote"):
                        raise ValueError("verbatim evidence quote required")
                    content = source_text(e["source"], e.get("page"))
                    item["source_sha256"] = sha256(e["source"])
                    item["verified"] = norm(e["quote"]) in norm(content)
                    combined_quotes += " " + e["quote"]
                    if not item["verified"]:
                        all_quotes_ok = False
                        fail("QUOTE_MISMATCH", f"quote not found: {e['quote'][:120]}", index)
                    if e.get("attribution") not in {"own", "prior_work", "supplement", "metadata"}:
                        fail("ATTRIBUTION_MISSING", "evidence must declare own/prior_work/supplement/metadata", index)
                except Exception as exc:
                    all_quotes_ok = False
                    item["error"] = f"{type(exc).__name__}: {exc}"
                    fail("EVIDENCE_ERROR", item["error"], index)
                slide_result["evidence"].append(item)
            if spec.get("kind") == "results" and evidence and all(e.get("kind") == "schematic" for e in evidence):
                fail("SCHEMATIC_AS_RESULT", "schematic cannot be the sole result evidence", index)
            if plan.get("strict_numbers", True):
                for token in re.findall(r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?[ \t]*(?:%|[A-Za-zμ°/]+)?", text):
                    if norm(token) not in norm(combined_quotes):
                        fail("NUMBER_UNSUPPORTED", f"visible number not found in slide evidence: {token}", index)
            for ref in re.findall(r"\b(?:Fig(?:ure)?|Table)\s*\d+[A-Za-z]?", text, re.I):
                if not any(norm(ref) == norm(e.get("ref", "")) for e in evidence):
                    fail("REF_MISMATCH", f"visible reference absent from evidence map: {ref}", index)
            report["slides"].append(slide_result)
        report["checks"]["all_quotes_verified"] = all_quotes_ok
        # 占位符残留检查：模板提示文字不得留在交付 deck 里
        residue_patterns = re.compile(
            r"(?i)(click to (add|edit)|单击此处(添加|输入)|lorem\s+ipsum|\[insert[^\]]*\]|"
            r"在此输入(标题|文本|内容)|占位符)")
        font_usage = {}
        warnings = []
        for index, slide in enumerate(prs.slides, 1):
            for shape in slide.shapes:
                if not (hasattr(shape, "text") and shape.text):
                    continue
                if shape.name == "SourceNote":
                    continue
                match = residue_patterns.search(shape.text)
                if match:
                    warnings.append(f"slide {index} {shape.name}: possible leftover template prompt text: {match.group(0)!r} "
                                    "(advisory only — fix or confirm it is genuine content)")
                if getattr(shape, "has_text_frame", False):
                    for p in shape.text_frame.paragraphs:
                        for run in p.runs:
                            name = run.font.name
                            if name:
                                font_usage[name] = font_usage.get(name, 0) + 1
        for name, count in sorted(font_usage.items()):
            level = deck_metrics.font_safety(name)
            if level == "qa_unreliable":
                warnings.append(f"font {name!r} ({count} runs) renders unreliably in LibreOffice QA previews; prefer safe fonts or add ~10% slack")
            elif level == "unlisted" and not re.search(r"[一-鿿]", name):
                warnings.append(f"font {name!r} ({count} runs) is outside the safe list; verify it exists in the export environment")
        report["checks"]["font_safety"] = {"fonts": font_usage, "warnings": warnings}
        min_font = plan.get("style", {}).get("min_font_size", 12)
        overflow, small_fonts, overlaps, full_slide_images = [], [], [], []
        native_charts = 0
        for index, slide in enumerate(prs.slides, 1):
            boxes = []
            for shape in slide.shapes:
                if shape.left is None or shape.top is None:
                    continue
                if shape.left < 0 or shape.top < 0 or shape.left + shape.width > prs.slide_width + 100 or shape.top + shape.height > prs.slide_height + 100:
                    overflow.append({"slide": index, "shape": shape.name})
                if getattr(shape, "has_chart", False):
                    native_charts += 1
                if shape.shape_type == 13 and shape.width * shape.height > 0.9 * prs.slide_width * prs.slide_height:
                    full_slide_images.append({"slide": index, "shape": shape.name})
                if hasattr(shape, "text_frame") and shape.has_text_frame and shape.name != "SourceNote":
                    for p in shape.text_frame.paragraphs:
                        for run in p.runs:
                            if run.text.strip() and run.font.size and run.font.size.pt < min_font:
                                small_fonts.append({"slide": index, "shape": shape.name, "pt": run.font.size.pt})
                if (hasattr(shape, "text") and shape.text.strip()) or shape.shape_type == 13 or getattr(shape, "has_table", False) or getattr(shape, "has_chart", False):
                    boxes.append((shape.name, rectangle(shape)))
            for i, (name_a, box_a) in enumerate(boxes):
                for name_b, box_b in boxes[i+1:]:
                    if "SourceNote" in {name_a, name_b}:
                        continue
                    if tuple(sorted((name_a, name_b))) in {tuple(sorted(x)) for x in plan.get("allow_overlap", [])}:
                        continue
                    ratio = intersection_ratio(box_a, box_b)
                    if ratio > 0.08:
                        overlaps.append({"slide": index, "a": name_a, "b": name_b, "ratio": round(ratio, 3)})
        report["checks"]["geometry"] = {"out_of_bounds": overflow, "small_fonts": small_fonts,
                                          "overlaps": overlaps, "full_slide_images": full_slide_images}
        with zipfile.ZipFile(outdir / "presentation.pptx") as package:
            workbooks = [name for name in package.namelist() if name.startswith("ppt/embeddings/") and name.endswith(".xlsx")]
        report["checks"]["native_charts"] = {"count": native_charts, "embedded_workbooks": workbooks}
        if len(workbooks) < native_charts:
            fail("CHART_DATA_MISSING", "native chart is missing its editable embedded workbook")
        # 文本适配估算与图片拉伸检查
        text_overflow, stretched = [], []
        for index, slide in enumerate(prs.slides, 1):
            for shape in slide.shapes:
                if shape.left is None or shape.width is None or shape.name == "SourceNote":
                    continue
                if getattr(shape, "has_text_frame", False) and shape.text.strip() and shape.height:
                    paragraphs = []
                    for p in shape.text_frame.paragraphs:
                        size = next((r.font.size.pt for r in p.runs if r.font.size), 18.0)
                        paragraphs.append({"text": "".join(r.text for r in p.runs), "font_size": size,
                                           "space_after": p.space_after.pt if p.space_after else 0})
                    if any(pp["text"].strip() for pp in paragraphs):
                        fit = deck_metrics.estimate_fit(paragraphs, deck_metrics.emu_to_pt(shape.width),
                                                        deck_metrics.emu_to_pt(shape.height))
                        if fit["fit_ratio"] > 1.25:
                            text_overflow.append({"slide": index, "shape": shape.name, "ratio": fit["fit_ratio"]})
                        elif fit["fit_ratio"] > 1.05:
                            warnings.append(f"slide {index} {shape.name}: estimated text height {fit['fit_ratio']}x box")
                if shape.shape_type == 13:
                    try:
                        iw, ih = shape.image.size
                        native = iw / ih
                        placed = shape.width / shape.height
                        if abs(placed / native - 1) > 0.03:
                            stretched.append({"slide": index, "shape": shape.name,
                                              "native_ratio": round(native, 3), "placed_ratio": round(placed, 3)})
                    except Exception:
                        pass
        report["checks"]["layout_fit"] = {"text_overflow": text_overflow, "image_stretch": stretched}
        for item in text_overflow:
            warnings.append(f"slide {item['slide']} {item['shape']}: estimated text height {item['ratio']}x box "
                            "(advisory — confirm with rendered PNG)")
        for item in stretched:
            warnings.append(f"slide {item['slide']} {item['shape']}: placed ratio {item['placed_ratio']} vs native "
                            f"{item['native_ratio']} (advisory — re-place with preserved aspect)")
        report["warnings"] = warnings
        for code, items in [("OUT_OF_BOUNDS", overflow), ("FONT_TOO_SMALL", small_fonts),
                            ("OVERLAP", overlaps), ("RASTERIZED_SLIDE", full_slide_images)]:
            for item in items:
                fail(code, json.dumps(item, ensure_ascii=False), item.get("slide"))
        if not (outdir / "speaker_notes.md").is_file() or not (outdir / "evidence_map.json").is_file():
            fail("MAPPING_FILES_MISSING", "speaker_notes.md and evidence_map.json are required")
        render_log = outdir / "render_log.json"
        if args.skip_render:
            report["checks"]["render"] = "skipped_by_development_flag"
        elif not render_log.is_file():
            fail("RENDER_MISSING", "render_log.json missing")
        else:
            render = json.loads(render_log.read_text(encoding="utf-8-sig"))
            pngs = render.get("png", [])
            bad_pngs = []
            for item in pngs:
                path = outdir / item["path"]
                try:
                    width_px, height_px = imgmeta.image_size(path)
                    if width_px < 100 or height_px < 100:
                        bad_pngs.append(item["path"])
                except Exception:
                    bad_pngs.append(item["path"])
            report["checks"]["render"] = {"status": render.get("preview_status"), "renderer": render.get("renderer"),
                                           "png_count": len(pngs), "bad_pngs": bad_pngs}
            if render.get("preview_status") != "ok" or len(pngs) != len(prs.slides) or bad_pngs or not (outdir / "slides.pdf").is_file():
                fail("RENDER_INCOMPLETE", "real PDF and one valid PNG per slide are required")
        report["status"] = "pass" if not report["failures"] else "fail"
        (outdir / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK status={report['status']} slides={len(prs.slides)} failures={len(report['failures'])}")
        return 0 if report["status"] == "pass" else 2
    except Exception as exc:
        report["status"] = "fail"; report["failures"].append({"code": "VERIFIER_ERROR", "message": f"{type(exc).__name__}: {exc}"})
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
