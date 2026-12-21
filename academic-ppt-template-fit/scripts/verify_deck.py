#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_deck.py — page-level evidence, template, notes, geometry, consistency
and render checks on the delivered PPTX. Pure standard library.

Reads the deck through pptx_profile (no python-pptx), compares it with the
resolved deck_plan.json and the source PDF/text, and writes:
  verification.json      pass/fail with coded failures and warnings
  consistency_report.json  batch consistency (title geometry, font ladder, footers, numbering)
  page_deviation.json    per-page planned-vs-built deviations (what to look at)
Exit codes: 0 pass, 2 failures, 3 verifier error.
"""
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deck_metrics  # noqa: E402
import imgmeta  # noqa: E402
import pptx_profile  # noqa: E402

EMU_PER_INCH = 914400
RESIDUE = re.compile(r"(?i)(click to (add|edit)|单击此处(添加|输入|编辑)|lorem\s+ipsum|\[insert[^\]]*\]|在此输入(标题|文本|内容)|占位符)")
REF_RE = re.compile(r"\b(?:Fig(?:ure)?|Table|图|表)\s*\d+[A-Za-z]?", re.I)
NUMBER_RE = re.compile(r"(?<![A-Za-z0-9/\-–])[-+]?\d+(?:\.\d+)?\s*(?:%|[A-Za-zμ°/]+)?")  # skips CIFAR-10, top-1, ResNet-34


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def norm(text):
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)
    return re.sub(r"\s+", "", text).lower()


_ALNUM = re.compile(r"[^0-9a-z一-鿿぀-ヿ가-힯]+")


def norm_loose(text):
    """Letters/digits/CJK only: ignores hyphenation, dashes, punctuation, units and whitespace."""
    return _ALNUM.sub("", unicodedata.normalize("NFKC", text or "").lower())


@lru_cache(maxsize=256)
def pdf_page_text(path, page, mode="reading"):
    """Page text from poppler in both default (reading-order) and -layout modes, or pypdf."""
    exe = shutil.which("pdftotext")
    if exe:
        args = [exe, "-f", str(page), "-l", str(page)] + (["-layout"] if mode == "layout" else []) + [path, "-"]
        proc = subprocess.run(args, capture_output=True, timeout=60)
        if proc.returncode == 0:
            return proc.stdout.decode("utf-8", "replace")
    from pypdf import PdfReader
    return PdfReader(path).pages[page - 1].extract_text() or ""


@lru_cache(maxsize=32)
def pptx_text(path):
    """All slide texts + notes of a PPTX (evidence may point at a starting deck)."""
    slides, _ = load_deck(str(path))
    return "\n".join(f"[slide {s['index']}] " + "\n".join(shape_text(sh) for sh in s["shapes"] if shape_text(sh).strip()) +
                     ("\n[notes] " + s["notes"] if s.get("notes") else "") for s in slides)


def source_text(source, page):
    """Evidence text: PDF page (both extraction modes joined) or text file / PPTX (page = slide index)."""
    path = Path(source)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        if not page or page < 1:
            raise ValueError("PDF evidence requires a positive page")
        return pdf_page_text(str(path), page, "reading") + "\n" + pdf_page_text(str(path), page, "layout")
    if suffix == ".pptx":
        if page:
            slides, _ = load_deck(str(path))
            if not 1 <= page <= len(slides):
                raise ValueError(f"slide {page} outside 1..{len(slides)}")
            s = slides[page - 1]
            return "\n".join(shape_text(sh) for sh in s["shapes"] if shape_text(sh).strip()) + "\n" + (s.get("notes") or "")
        return pptx_text(str(path))
    return path.read_text(encoding="utf-8-sig")


def _overlap(a, b):
    return not (a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"])


def rect_in(shape):
    g = shape.get("geometry")
    if not g or None in g.values():
        return None
    return (g["x"] / EMU_PER_INCH, g["y"] / EMU_PER_INCH, (g["x"] + g["w"]) / EMU_PER_INCH, (g["y"] + g["h"]) / EMU_PER_INCH)


def intersection_ratio(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    area = max(0, x1 - x0) * max(0, y1 - y0)
    smaller = min(max(1e-6, (a[2]-a[0])*(a[3]-a[1])), max(1e-6, (b[2]-b[0])*(b[3]-b[1])))
    return area / smaller


def shape_text(shape):
    parts = [shape.get("text") or ""]
    if shape.get("table"):
        for row in shape["table"]["rows"]:
            parts.extend(row)
    return "\n".join(p for p in parts if p)


def visible_text(slide):
    return "\n".join(shape_text(s) for s in slide["shapes"] if s["name"] not in {"SourceNote", "SlideNumber"} and shape_text(s).strip())


def load_deck(path):
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        pres_part = "ppt/presentation.xml"
        from xml.etree import ElementTree as ET
        pres = ET.fromstring(zf.read(pres_part))
        ns_p, ns_r = pptx_profile.NS["p"], pptx_profile.NS["r"]
        order = {t: i for i, (_, t) in enumerate(pptx_profile.rels_by_type(zf, pres_part, "slide"))}
        sld_ids = pres.find(f".//{{{ns_p}}}sldIdLst")
        parts = []
        if sld_ids is not None:
            for s in sld_ids:
                parts.append(pptx_profile.rels_target(zf, pres_part, s.get(f"{{{ns_r}}}id")))
        parts = [p for p in parts if p]
        parts.sort(key=lambda t: order.get(t, 0))
        cache = {}
        slides = [pptx_profile.read_slide(zf, part, i, cache) for i, part in enumerate(parts, 1)]
        media = {}
        for s in slides:
            for sh in s["shapes"]:
                if sh.get("image") and sh["image"].get("part") in names:
                    try:
                        media.setdefault(sh["image"]["part"], imgmeta.image_size_from_bytes(zf.read(sh["image"]["part"])))
                    except Exception:
                        pass
                    sh["image"]["size"] = media.get(sh["image"]["part"])
        parts_sha = {n: pptx_profile.sha256_bytes(zf.read(n)) for n in names
                     if n.startswith(pptx_profile.TEMPLATE_PREFIXES) and n.endswith((".xml", ".rels"))}
    return slides, parts_sha


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True, help="Resolved deck_plan.json written by create_deck.py")
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--skip-render", action="store_true", help="Development-only structural/evidence check")
    args = ap.parse_args()
    outdir = Path(args.outdir).resolve(); plan_path = Path(args.plan).resolve()
    report = {"case_id": None, "status": "running", "verifier": "stdlib", "checks": {}, "slides": [], "failures": [],
              "visual_review": {"required": True, "status": "pending",
                                "note": "Automated checks do not certify typography or scientific meaning; read every PNG."}}

    def fail(code, message, slide=None):
        item = {"code": code, "message": message}
        if slide is not None:
            item["slide"] = slide
        report["failures"].append(item)

    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
        report["case_id"] = plan["case_id"]
        pptx_path = outdir / "presentation.pptx"
        slides, out_parts = load_deck(pptx_path)
        plan_slides = plan["slides"]
        report["checks"]["slide_count"] = {"actual": len(slides), "required": plan.get("slide_count", {})}
        constraints = plan.get("slide_count", {})
        expected = constraints.get("exact", len(plan_slides))
        if len(slides) != expected or len(slides) != len(plan_slides):
            fail("SLIDE_COUNT", f"actual={len(slides)} expected={expected}")
        source_key = "starting_deck" if plan.get("mode") == "adapt" else "template"
        source_parts = pptx_profile.profile_pptx(plan[source_key])["template_parts_sha256"]
        changed = sorted(n for n in source_parts if out_parts.get(n) != source_parts[n])
        added = sorted(set(out_parts) - set(source_parts))
        report["checks"]["template_preservation"] = {"source_parts": len(source_parts), "changed": changed, "added": added}
        if changed or [n for n in added if not re.fullmatch(r"ppt/theme/theme\d+\.xml", n)]:
            fail("TEMPLATE_CHANGED", f"changed={changed}; unexpected_added={[n for n in added if not re.fullmatch(r'ppt/theme/theme\d+\.xml', n)]}")
        w_in = (plan.get("_slide_width_inches") or None)
        all_quotes_ok = True
        warnings, font_usage = [], {}
        deviations = []
        manifest = load_json(outdir / "deck_manifest.json") or {}
        notes_in_pptx = manifest.get("notes_in_pptx", True)
        notes_outside = False
        template_profile = pptx_profile.profile_pptx(plan[source_key])
        master_shapes = template_profile.get("master_shapes", [])
        slide_w_in = template_profile.get("slide_width_inches") or 13.333
        slide_h_in = template_profile.get("slide_height_inches") or 7.5
        change_log = {}
        for rec in (load_json(outdir / "change_log.json") or []):
            change_log[str(rec.get("slide"))] = (change_log.get(str(rec.get("slide"))) or []) + [r for r in rec.get("fit", []) if r.get("fit_adjusted")]
        for index, spec in enumerate(plan_slides, 1):
            slide = slides[index - 1] if index - 1 < len(slides) else {"shapes": [], "notes": "", "layout": None}
            text = visible_text(slide)
            notes = slide.get("notes") or ""
            slide_result = {"slide": index, "id": spec.get("id"), "claim": spec.get("claim"), "layout": slide.get("layout"),
                            "text_characters": len(text), "notes_characters": len(notes), "evidence": [], "warnings": []}
            dev = {"slide": index, "id": spec.get("id"), "layout_planned": spec.get("layout"), "layout_built": slide.get("layout"),
                   "title_planned": spec.get("title"), "title_built": None, "body_items_planned": len(spec.get("body") or []) if spec.get("body") else 0,
                   "body_items_built": 0, "images_planned": sum(1 for e in spec.get("elements", []) if e["type"] == "image"),
                   "images_built": sum(1 for s in slide["shapes"] if s.get("image")), "tables_planned": sum(1 for e in spec.get("elements", []) if e["type"] == "table"),
                   "tables_built": sum(1 for s in slide["shapes"] if s.get("table")), "fonts_shrunk": [], "overflow_risks": [], "status": "as_planned"}
            if not text.strip():
                fail("NO_EDITABLE_TEXT", "slide has no native text", index)
            speaker = re.search(r"Speaker:\s*(.+)", notes)
            transition = re.search(r"Transition:\s*(.+)", notes)
            notes_md = (outdir / "speaker_notes.md").is_file() and f"## Slide {index}:" in (outdir / "speaker_notes.md").read_text(encoding="utf-8")
            if not speaker or not speaker.group(1).strip():
                if notes_in_pptx is False and notes_md:
                    warnings.append(f"slide {index}: template has no notes master; speaker notes are in speaker_notes.md only (not inside the PPTX)")
                    notes_outside = True
                else:
                    fail("NOTES_MISSING", "Speaker notes missing", index)
            if index < len(slides) and (not transition or not transition.group(1).strip()) and notes_in_pptx is not False:
                fail("TRANSITION_MISSING", "Transition missing", index)
            if norm(notes) and norm(text) and (norm(notes) == norm(text) or norm(text) in norm(notes)):
                fail("NOTES_DUPLICATE", "notes merely repeat visible slide text", index)
            evidence = spec.get("evidence", [])
            if not evidence:
                fail("EVIDENCE_MISSING", "every slide requires a source locator", index)
            combined_quotes = ""
            for e in evidence:
                item = {"source": e.get("source"), "page": e.get("page"), "section": e.get("section"), "ref": e.get("ref"),
                        "kind": e.get("kind"), "attribution": e.get("attribution"), "verified": False}
                try:
                    if not e.get("source") or not Path(e["source"]).is_file():
                        raise FileNotFoundError(e.get("source"))
                    if not e.get("quote"):
                        raise ValueError("verbatim evidence quote required")
                    content = source_text(e["source"], e.get("page"))
                    item["source_sha256"] = sha256(e["source"])
                    item["verified"] = norm_loose(e["quote"]) in norm_loose(content)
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
                quotes_loose = norm_loose(combined_quotes)
                for shape in slide["shapes"]:
                    if shape["name"] in {"SourceNote", "SlideNumber"}:
                        continue
                    for token in NUMBER_RE.findall(shape_text(shape)):
                        tok = token.strip()
                        core = re.search(r"[-+]?\d+(?:\.\d+)?", tok)
                        if not core or (len(core.group(0).lstrip("+-")) < 2 and not tok.endswith("%")):
                            continue  # single digits (list numbers, "Figure 1") are not data claims
                        if norm_loose(core.group(0)) not in quotes_loose and not re.fullmatch(r"Figure\s*\d+|Fig\.?\s*\d+|Table\s*\d+|图\s*\d+|表\s*\d+", tok, re.I):
                            fail("NUMBER_UNSUPPORTED", f"visible number not found in slide evidence: {tok} ({shape['name']})", index)
            for ref in REF_RE.findall(text):
                if not any(norm(ref) == norm(e.get("ref", "")) or norm(ref) == norm(e.get("ref", "")) + "s" for e in evidence):
                    fail("REF_MISMATCH", f"visible reference absent from evidence map: {ref}", index)
            # --- geometry / typography per shape -------------------------------------------------
            boxes = []
            body_items = 0
            for shape in slide["shapes"]:
                name = shape["name"]
                if shape["tag"] == "sp" and shape.get("ph") and shape["ph"]["type"] == "title" and shape.get("text") and dev["title_built"] is None:
                    dev["title_built"] = shape["text"].strip()
                if shape["tag"] == "sp" and shape.get("ph") and shape["ph"]["type"] in (("body", "subtitle") if spec.get("kind") == "title" else ("body",)):
                    body_items += len([p for p in shape["paragraphs"] if p["text"].strip()])
                txt = shape_text(shape)
                if RESIDUE.search(txt):
                    fail("PLACEHOLDER_RESIDUE", f"leftover template prompt text: {RESIDUE.search(txt).group(0)!r}", index)
                for p in shape.get("paragraphs", []):
                    for run in p["runs"]:
                        if run.get("font"):
                            font_usage[run["font"]] = font_usage.get(run["font"], 0) + 1
                box = rect_in(shape)
                if box and (txt.strip() or shape.get("image") or shape.get("table")):
                    boxes.append((name, box))  # empty placeholders are invisible in show mode
                if box and (box[0] < -0.01 or box[1] < -0.01):
                    fail("OUT_OF_BOUNDS", f"{name} starts outside the canvas", index)
            dev["body_items_built"] = body_items
            if dev["title_built"] is None:
                dev["title_built"] = next((s["text"].strip() for s in slide["shapes"] if s["tag"] == "sp" and s.get("ph") and s["ph"]["type"] == "title"), None)
            if (dev["title_planned"] or "").strip() and dev["title_built"] and norm(dev["title_planned"]) != norm(dev["title_built"]):
                dev["status"] = "deviated"; dev["notes"] = ["title differs from plan"]
            if dev["images_built"] != dev["images_planned"] or dev["tables_built"] != dev["tables_planned"]:
                dev["status"] = "deviated"; dev.setdefault("notes", []).append("element count differs from plan")
            for name_a, box_a in boxes:
                for name_b, box_b in boxes[boxes.index((name_a, box_a)) + 1:]:
                    if {"SourceNote", "SlideNumber"} & {name_a, name_b}:
                        continue
                    if tuple(sorted((name_a, name_b))) in {tuple(sorted(x)) for x in plan.get("allow_overlap", [])}:
                        continue
                    ratio = intersection_ratio(box_a, box_b)
                    if ratio > 0.08:
                        fail("OVERLAP", json.dumps({"a": name_a, "b": name_b, "ratio": round(ratio, 3)}), index)
            for shape in slide["shapes"]:
                if shape["tag"] == "sp" and shape.get("text", "").strip() and shape["name"] not in {"SourceNote", "SlideNumber"}:
                    paragraphs = [{"text": p["text"], "font_size": next((r["size"] for r in p["runs"] if r.get("size")), 18.0),
                                   "space_after": 0} for p in shape["paragraphs"]]
                    sizes = [r["size"] for p in shape["paragraphs"] for r in p["runs"] if r.get("size")]
                    min_font = plan.get("style", {}).get("min_font_size", 12)
                    planned_sizes = {"Body": plan.get("style", {}).get("body_font_size"), "Title": plan.get("style", {}).get("title_font_size")}
                    for s in sizes:
                        if s < min_font:
                            fail("FONT_TOO_SMALL", f"{shape['name']} run at {s}pt < min {min_font}pt", index)
                    planned = planned_sizes.get(shape["name"])
                    if planned and sizes and max(sizes) < planned - 0.5:
                        dev["fonts_shrunk"].append({"shape": shape["name"], "planned": planned, "built": max(sizes)})
                    box = rect_in(shape)
                    if box:
                        fit = deck_metrics.estimate_fit(paragraphs, (box[2] - box[0]) * 72, (box[3] - box[1]) * 72)
                        if fit["fit_ratio"] > 1.25:
                            fail("TEXT_OVERFLOW_RISK", json.dumps({"shape": shape["name"], "ratio": fit["fit_ratio"]}), index)
                            dev["overflow_risks"].append({"shape": shape["name"], "ratio": fit["fit_ratio"]})
                        elif fit["fit_ratio"] > 1.05:
                            warnings.append(f"slide {index} {shape['name']}: estimated text height {fit['fit_ratio']}x box")
                if shape.get("image"):
                    size = shape["image"].get("size")
                    if size and shape.get("geometry"):
                        placed = shape["geometry"]["w"] / shape["geometry"]["h"]
                        if abs(placed / (size[0] / size[1]) - 1) > 0.03:
                            fail("IMAGE_STRETCHED", json.dumps({"shape": shape["name"], "native_ratio": round(size[0] / size[1], 3), "placed_ratio": round(placed, 3)}), index)
                        if shape["geometry"]["w"] * shape["geometry"]["h"] > 0.9 * (13.333 * 7.5) * EMU_PER_INCH ** 2:
                            fail("RASTERIZED_SLIDE", f"{shape['name']} covers >90% of a 13.3x7.5in canvas", index)
            for rec in (change_log.get(str(index)) or []):
                if rec.get("fit_adjusted"):
                    dev["fonts_shrunk"].append({"shape": rec.get("element"), **rec["fit_adjusted"]})
            if dev["fonts_shrunk"] or dev["overflow_risks"]:
                dev["status"] = "adjusted" if dev["status"] == "as_planned" else dev["status"]
            title_shape = next((s for s in slide["shapes"] if s.get("ph") and s["ph"]["type"] == "title" and s.get("text")), None)
            if title_shape and title_shape.get("geometry"):
                g = title_shape["geometry"]
                sizes = [r["size"] for p in title_shape["paragraphs"] for r in p["runs"] if r.get("size")] or [plan.get("style", {}).get("title_font_size", 28)]
                fit = deck_metrics.estimate_fit([{"text": title_shape["text"], "font_size": max(sizes), "space_after": 0}],
                                                (g["w"] / EMU_PER_INCH) * 72, (g["h"] / EMU_PER_INCH) * 72)
                dev["title_fit_ratio"] = fit["fit_ratio"]
                if fit["fit_ratio"] > 1.0:
                    warnings.append(f"slide {index}: title wraps to ~{fit['estimated_lines']} lines and exceeds the layout title box; shorten the title")
                over_decoration = any(ms["geometry"]["w"] * ms["geometry"]["h"] < 0.35 * slide_w_in * slide_h_in and _overlap(g, ms["geometry"]) for ms in master_shapes)
                if over_decoration and fit["estimated_lines"] >= 1.5:
                    warnings.append(f"slide {index}: two-line title extends into the template's decorative area (band/logo); shorten the title to one line or use a layout whose title sits below the decoration")
            for s_ in slide["shapes"]:
                if s_["name"] == "SourceNote" and len(s_.get("text") or "") > 160:
                    warnings.append(f"slide {index}: source note is long ({len(s_['text'])} chars); confirm it stays inside the slide")
            deviations.append(dev)
            report["slides"].append(slide_result)
        report["checks"]["all_quotes_verified"] = all_quotes_ok
        renderer = (load_json(outdir / "render_log.json") or {}).get("renderer")
        for name, count in sorted(font_usage.items()):
            level = deck_metrics.font_safety(name)
            if level == "qa_unreliable" and renderer == "libreoffice":
                warnings.append(f"font {name!r} ({count} runs) renders unreliably in LibreOffice QA previews; add ~10% slack")
            elif level == "unlisted" and not re.search(r"[一-鿿]", name) and renderer == "libreoffice":
                warnings.append(f"font {name!r} ({count} runs) is outside the safe list; verify it exists in the export environment")

        report["checks"]["font_safety"] = {"fonts": font_usage, "warnings": [w for w in warnings if w.startswith("font")]}
        # --- batch consistency --------------------------------------------------------------------
        consistency = consistency_report(slides, plan)
        report["checks"]["consistency"] = {k: v for k, v in consistency.items() if k != "per_slide"}
        for item in consistency["failures"]:
            fail("CONSISTENCY", json.dumps(item, ensure_ascii=False), item.get("slide"))
        warnings.extend(consistency["warnings"])
        # --- mapping + render files ----------------------------------------------------------------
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
                try:
                    width_px, height_px = imgmeta.image_size(outdir / item["path"])
                    if width_px < 100 or height_px < 100:
                        bad_pngs.append(item["path"])
                except Exception:
                    bad_pngs.append(item["path"])
            report["checks"]["render"] = {"status": render.get("preview_status"), "renderer": render.get("renderer"),
                                           "png_count": len(pngs), "bad_pngs": bad_pngs}
            if render.get("preview_status") != "ok" or len(pngs) != len(slides) or bad_pngs or not (outdir / "slides.pdf").is_file():
                fail("RENDER_INCOMPLETE", "real PDF and one valid PNG per slide are required")
        report["warnings"] = warnings
        report["notes_outside_pptx"] = notes_outside
        report["status"] = "pass" if not report["failures"] else "fail"
        (outdir / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "consistency_report.json").write_text(json.dumps(consistency, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "page_deviation.json").write_text(json.dumps({"case_id": plan["case_id"], "slides": deviations,
            "summary": {k: sum(1 for d in deviations if d["status"] == k) for k in ("as_planned", "adjusted", "deviated")},
            "note": "planned vs built per page; 'adjusted' = font shrink within min_font_size, 'deviated' = inspect before delivery"},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK status={report['status']} slides={len(slides)} failures={len(report['failures'])} warnings={len(warnings)}")
        return 0 if report["status"] == "pass" else 2
    except Exception as exc:
        report["status"] = "fail"; report["failures"].append({"code": "VERIFIER_ERROR", "message": f"{type(exc).__name__}: {exc}"})
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


def consistency_report(slides, plan, tol=0.06):
    """Batch consistency across the deck: title geometry, body sizes, footers, numbering."""
    per_slide, failures, warnings = [], [], []
    title_boxes, body_sizes, note_slides, number_slides = [], {}, [], []
    for index, slide in enumerate(slides, 1):
        title = next((s for s in slide["shapes"] if s.get("ph") and s["ph"]["type"] == "title"), None)
        body = next((s for s in slide["shapes"] if s.get("ph") and s["ph"]["type"] == "body"), None)
        if title and title.get("geometry") and index > 1:
            title_boxes.append((index, round(title["geometry"]["x"] / EMU_PER_INCH, 2), round(title["geometry"]["y"] / EMU_PER_INCH, 2),
                                round(title["geometry"]["w"] / EMU_PER_INCH, 2)))
        if body:
            for p in body["paragraphs"]:
                for r in p["runs"]:
                    if r.get("size"):
                        body_sizes[r["size"]] = body_sizes.get(r["size"], 0) + 1
        has_note = any(s["name"] == "SourceNote" for s in slide["shapes"])
        has_number = any(s["name"] == "SlideNumber" or s.get("has_field") for s in slide["shapes"])
        if has_note:
            note_slides.append(index)
        if has_number:
            number_slides.append(index)
        per_slide.append({"slide": index, "layout": slide.get("layout"), "title_box": title_boxes[-1][1:] if title and title_boxes and title_boxes[-1][0] == index else None,
                          "source_note": has_note, "slide_number": has_number})
    distinct_boxes = {b[1:] for b in title_boxes}
    title_geometry = {"slides_with_title": len(title_boxes), "distinct_positions": len(distinct_boxes), "consistent": len(distinct_boxes) <= 1}
    if len(title_boxes) >= 3 and not title_geometry["consistent"]:
        failures.append({"check": "title_position", "detail": f"{len(distinct_boxes)} distinct title positions: {sorted(distinct_boxes)[:4]}"})
    sizes = sorted(body_sizes)
    ladder = {"body_sizes": sizes, "levels": len(sizes), "planned_body": plan.get("style", {}).get("body_font_size")}
    if len(sizes) > 3:
        warnings.append(f"body uses {len(sizes)} font sizes {sizes}; a readable ladder has at most 3 levels")
    footer = {"slides_with_source_note": len(note_slides), "of": len(slides), "consistent": len(note_slides) == len(slides)}
    if plan.get("mode") != "adapt" and len(slides) >= 3 and not footer["consistent"]:
        warnings.append(f"source footer missing on {len(slides) - len(note_slides)} slides")
    numbering = {"slides_with_number": len(number_slides), "expected": max(0, len(slides) - 1),
                 "consistent": len(number_slides) >= max(0, len(slides) - 1) if plan.get("style", {}).get("add_slide_numbers", True) else None}
    if numbering["consistent"] is False:
        warnings.append(f"slide numbers present on {len(number_slides)} of {numbering['expected']} content slides")
    return {"title_geometry": title_geometry, "font_ladder": ladder, "footer": footer, "numbering": numbering,
            "per_slide": per_slide, "failures": failures, "warnings": warnings}


if __name__ == "__main__":
    sys.exit(main())
