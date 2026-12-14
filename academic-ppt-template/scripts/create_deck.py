#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build or adapt an editable academic PPTX using actual master/layout definitions."""
import argparse
import copy
import hashlib
import json
import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.enum.text import MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from text_layout import fit_shape_text


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def resolve(value, base):
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def remove_all_slides(prs):
    for slide_id in list(prs.slides._sldIdLst):
        prs.part.drop_rel(slide_id.rId)
        prs.slides._sldIdLst.remove(slide_id)


def choose_layout(prs, value):
    if isinstance(value, int):
        if not 0 <= value < len(prs.slide_layouts):
            raise ValueError(f"layout index out of range: {value}")
        return prs.slide_layouts[value]
    for layout in prs.slide_layouts:
        if layout.name == value:
            return layout
    raise ValueError(f"template layout not found: {value}")


def set_run_font(run, size=None, family=None, color=None, bold=None, italic=None):
    if size is not None:
        run.font.size = Pt(size)
    if family:
        run.font.name = family
        rpr = run._r.get_or_add_rPr()
        ea = rpr.find(qn("a:ea"))
        if ea is None:
            from lxml import etree
            ea = etree.SubElement(rpr, qn("a:ea"))
        ea.set("typeface", family)
    if color:
        run.font.color.rgb = RGBColor.from_string(color.replace("#", ""))
    if bold is not None:
        run.font.bold = bold
    if italic is not None:
        run.font.italic = italic


def style_frame(frame, size=None, family=None, color=None):
    for paragraph in frame.paragraphs:
        for run in paragraph.runs:
            set_run_font(run, size, family, color)


def set_title(slide, text, spec, style):
    title = slide.shapes.title
    if title is None:
        title = slide.shapes.add_textbox(Inches(0.55), Inches(0.35), Inches(12.2), Inches(0.8))
        title.name = "Title"
    title.text = text
    title.text_frame.word_wrap = True
    title.text_frame.auto_size = MSO_AUTO_SIZE.NONE
    style_frame(title.text_frame, spec.get("title_font_size", style.get("title_font_size")),
                spec.get("font_family", style.get("font_family")), style.get("title_color"))
    if style.get("auto_fit"):
        fit_shape_text(title, spec.get("font_family", style.get("font_family")), style.get("font_file"),
                       spec.get("min_title_font_size", style.get("min_title_font_size", 24)))
    return title


def body_placeholder(slide):
    for ph in slide.placeholders:
        if ph.placeholder_format.type in {PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT}:
            return ph
    return None


def set_body(slide, items, spec, style):
    shape = body_placeholder(slide)
    if shape is None:
        shape = slide.shapes.add_textbox(Inches(0.65), Inches(1.45), Inches(12.0), Inches(5.2))
        shape.name = "Body"
        native_placeholder = False
    else:
        native_placeholder = True
    frame = shape.text_frame
    frame.clear(); frame.word_wrap = True; frame.auto_size = MSO_AUTO_SIZE.NONE
    for i, item in enumerate(items):
        if isinstance(item, str):
            item = {"text": item}
        p = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        text = item["text"]
        p.text = text if native_placeholder else ("• " + text if item.get("bullet", True) else text)
        p.level = int(item.get("level", 0))
        p.space_after = Pt(item.get("space_after", style.get("body_space_after", 8)))
        for run in p.runs:
            set_run_font(run, item.get("font_size", style.get("body_font_size", 18)),
                         item.get("font_family", style.get("font_family")), item.get("color", style.get("body_color")),
                         item.get("bold"), item.get("italic"))
    if style.get("auto_fit"):
        fit_shape_text(shape, style.get("font_family"), style.get("font_file"),
                       style.get("min_body_font_size", 16))
    return shape


def inherit_placeholder(placeholder, shape):
    ph = placeholder._element.find(".//" + qn("p:ph"))
    if ph is None:
        raise ValueError("source placeholder has no p:ph definition")
    if hasattr(shape._element, "nvGraphicFramePr"):
        nvpr = shape._element.nvGraphicFramePr.nvPr
    elif hasattr(shape._element, "nvPicPr"):
        nvpr = shape._element.nvPicPr.nvPr
    else:
        nvpr = shape._element.nvSpPr.nvPr
    nvpr.append(copy.deepcopy(ph))
    placeholder._element.getparent().remove(placeholder._element)
    return shape


def add_text(slide, element, style, default_name="Text"):
    if element.get("placeholder_idx") is not None:
        shape = slide.placeholders[element["placeholder_idx"]]
    else:
        shape = slide.shapes.add_textbox(Inches(element["x"]), Inches(element["y"]),
                                         Inches(element["w"]), Inches(element["h"]))
    shape.name = element.get("name", default_name)
    frame = shape.text_frame; frame.clear(); frame.word_wrap = True; frame.auto_size = MSO_AUTO_SIZE.NONE
    paragraphs = element.get("paragraphs", [element.get("text", "")])
    for i, item in enumerate(paragraphs):
        if isinstance(item, str):
            item = {"text": item}
        p = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        p.text = item["text"]
        p.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}.get(item.get("align", element.get("align", "left")), PP_ALIGN.LEFT)
        for run in p.runs:
            set_run_font(run, item.get("font_size", element.get("font_size", style.get("body_font_size", 18))),
                         item.get("font_family", element.get("font_family", style.get("font_family"))),
                         item.get("color", element.get("color", style.get("body_color"))),
                         item.get("bold", element.get("bold")), item.get("italic", element.get("italic")))
    if style.get("auto_fit"):
        fit_shape_text(shape, element.get("font_family", style.get("font_family")), style.get("font_file"),
                       element.get("min_font_size", style.get("min_body_font_size", 16)))
    if element.get("alt_text"):
        shape._element.nvSpPr.cNvPr.set("descr", element["alt_text"])
    return shape


def add_image(slide, element):
    path = Path(element["resolved_path"])
    if element.get("placeholder_idx") is not None:
        placeholder = slide.placeholders[element["placeholder_idx"]]
        if hasattr(placeholder, "insert_picture"):
            pic = placeholder.insert_picture(str(path))
        else:
            with Image.open(path) as im:
                iw, ih = im.size
            pic = slide.shapes.add_picture(str(path), placeholder.left, placeholder.top, placeholder.width, placeholder.height)
            image_ratio = iw / ih; box_ratio = placeholder.width / placeholder.height
            if image_ratio > box_ratio:
                crop = (1 - box_ratio / image_ratio) / 2
                pic.crop_left = crop; pic.crop_right = crop
            elif image_ratio < box_ratio:
                crop = (1 - image_ratio / box_ratio) / 2
                pic.crop_top = crop; pic.crop_bottom = crop
            inherit_placeholder(placeholder, pic)
        pic.name = element.get("name", "EvidenceFigure")
        pic._element.nvPicPr.cNvPr.set("descr", element.get("alt_text", element.get("ref", "paper figure")))
        return pic
    with Image.open(path) as im:
        iw, ih = im.size
    box_ratio = element["w"] / element["h"]
    image_ratio = iw / ih
    if image_ratio >= box_ratio:
        w, h = element["w"], element["w"] / image_ratio
    else:
        h, w = element["h"], element["h"] * image_ratio
    x = element["x"] + (element["w"] - w) / 2
    y = element["y"] + (element["h"] - h) / 2
    pic = slide.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(w), Inches(h))
    pic.name = element.get("name", "EvidenceFigure")
    pic._element.nvPicPr.cNvPr.set("descr", element.get("alt_text", element.get("ref", "paper figure")))
    return pic


def add_table(slide, element, style):
    rows = element["rows"]
    if element.get("placeholder_idx") is not None:
        placeholder = slide.placeholders[element["placeholder_idx"]]
        if hasattr(placeholder, "insert_table"):
            shape = placeholder.insert_table(len(rows), len(rows[0]))
        else:
            shape = slide.shapes.add_table(len(rows), len(rows[0]), placeholder.left, placeholder.top,
                                           placeholder.width, placeholder.height)
            inherit_placeholder(placeholder, shape)
    else:
        shape = slide.shapes.add_table(len(rows), len(rows[0]), Inches(element["x"]), Inches(element["y"]),
                                       Inches(element["w"]), Inches(element["h"]))
    shape.name = element.get("name", "EvidenceTable")
    table = shape.table
    for ri, row in enumerate(rows):
        for ci, value in enumerate(row):
            cell = table.cell(ri, ci); cell.text = str(value)
            for p in cell.text_frame.paragraphs:
                for run in p.runs:
                    set_run_font(run, element.get("font_size", 13), style.get("font_family"),
                                 style.get("body_color"), bold=(ri == 0))
    return shape


def add_chart(slide, element, style):
    data = CategoryChartData()
    data.categories = element["categories"]
    for series in element["series"]:
        data.add_series(series["name"], series["values"])
    chart_types = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED,
                   "line": XL_CHART_TYPE.LINE_MARKERS}
    if element.get("chart_type", "column") not in chart_types:
        raise ValueError(f"unsupported native chart type: {element.get('chart_type')}")
    if element.get("placeholder_idx") is not None:
        placeholder = slide.placeholders[element["placeholder_idx"]]
        if hasattr(placeholder, "insert_chart"):
            shape = placeholder.insert_chart(chart_types[element.get("chart_type", "column")], data)
        else:
            shape = slide.shapes.add_chart(chart_types[element.get("chart_type", "column")], placeholder.left, placeholder.top,
                                           placeholder.width, placeholder.height, data)
            inherit_placeholder(placeholder, shape)
    else:
        shape = slide.shapes.add_chart(chart_types[element.get("chart_type", "column")], Inches(element["x"]),
                                       Inches(element["y"]), Inches(element["w"]), Inches(element["h"]), data)
    shape.name = element.get("name", "EvidenceChart")
    chart = shape.chart
    chart.has_title = bool(element.get("title"))
    if chart.has_title:
        chart.chart_title.text_frame.text = element["title"]
        style_frame(chart.chart_title.text_frame, element.get("title_font_size", 16), style.get("font_family"),
                    style.get("body_color"))
    chart.has_legend = len(element["series"]) > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    if element.get("value_axis_title"):
        chart.value_axis.has_title = True
        chart.value_axis.axis_title.text_frame.text = element["value_axis_title"]
    if element.get("value_axis_min") is not None:
        chart.value_axis.minimum_scale = float(element["value_axis_min"])
    if element.get("value_axis_max") is not None:
        chart.value_axis.maximum_scale = float(element["value_axis_max"])
    if element.get("category_axis_title"):
        chart.category_axis.has_title = True
        chart.category_axis.axis_title.text_frame.text = element["category_axis_title"]
    shape._element.nvGraphicFramePr.cNvPr.set("descr", element.get("alt_text", element.get("ref", "data-bound paper chart")))
    return shape


def source_note(slide, spec, prs):
    evidence = spec.get("evidence", [])
    if not evidence:
        return
    labels = []
    for e in evidence:
        label = Path(e["source"]).name
        locator = f"p.{e['page']}" if e.get("page") else e.get("section", "source")
        ref = f" {e['ref']}" if e.get("ref") else ""
        labels.append(f"{label} {locator}{ref}")
    existing = next((shape for shape in slide.shapes if shape.name == "SourceNote"), None)
    shape = existing or slide.shapes.add_textbox(Inches(0.5), Inches(prs.slide_height / 914400 - 0.38),
                                                 Inches(prs.slide_width / 914400 - 1.0), Inches(0.28))
    shape.name = "SourceNote"
    shape.text_frame.text = "Sources: " + " | ".join(labels)
    style_frame(shape.text_frame, 8.5, None, "5A6B7B")


def set_notes(slide, notes):
    if isinstance(notes, list):
        notes = "\n".join(notes)
    frame = slide.notes_slide.notes_text_frame
    frame.text = notes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    plan_path = Path(args.plan).resolve(); base = plan_path.parent
    outdir = Path(args.outdir).resolve()
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
        if not plan.get("case_id") or not plan.get("slides"):
            raise ValueError("plan requires case_id and slides")
        mode = plan.get("mode", "create")
        source_key = "starting_deck" if mode == "adapt" else "template"
        if source_key not in plan:
            raise ValueError(f"{mode} mode requires {source_key}")
        source_deck = resolve(plan[source_key], base)
        prs = Presentation(str(source_deck))
        constraints = plan.get("slide_count", {})
        exact = constraints.get("exact")
        if exact is not None and len(plan["slides"]) != exact:
            raise ValueError(f"plan has {len(plan['slides'])} slides, exact requirement is {exact}")
        if mode == "adapt":
            if len(prs.slides) != len(plan["slides"]):
                raise ValueError("adapt mode requires one plan entry per existing slide")
        else:
            remove_all_slides(prs)
        if "min" in constraints and len(plan["slides"]) < constraints["min"]:
            raise ValueError("slide count below minimum")
        if "max" in constraints and len(plan["slides"]) > constraints["max"]:
            raise ValueError("slide count above maximum")
        style = plan.get("style", {})
        evidence_records, notes_lines, change_records = [], ["# Speaker notes", ""], []
        for index, spec in enumerate(plan["slides"], 1):
            if mode == "adapt":
                slide = prs.slides[index - 1]
                layout_name = slide.slide_layout.name
            else:
                layout_value = spec.get("layout", 1)
                if spec.get("layout_role"):
                    if spec["layout_role"] not in plan.get("layout_map", {}):
                        raise ValueError(f"layout role not mapped: {spec['layout_role']}")
                    layout_value = plan["layout_map"][spec["layout_role"]]
                layout = choose_layout(prs, layout_value)
                slide = prs.slides.add_slide(layout)
                layout_name = layout.name
            if spec.get("title"):
                set_title(slide, spec["title"], spec, style)
            if spec.get("body") is not None:
                set_body(slide, spec["body"], spec, style)
            for element in spec.get("elements", []):
                if element["type"] == "text":
                    add_text(slide, element, style)
                elif element["type"] == "image":
                    element = dict(element, resolved_path=str(resolve(element["path"], base)))
                    if not Path(element["resolved_path"]).is_file():
                        raise FileNotFoundError(element["resolved_path"])
                    add_image(slide, element)
                elif element["type"] == "table":
                    add_table(slide, element, style)
                elif element["type"] == "chart":
                    add_chart(slide, element, style)
                else:
                    raise ValueError(f"unsupported element type {element['type']}")
            if spec.get("show_source_note", True):
                source_note(slide, spec, prs)
            notes = spec.get("notes", {})
            note_text = "\n".join([f"Speaker: {notes.get('speaker', '')}",
                                   f"Transition: {notes.get('transition', '')}",
                                   f"Q&A: {notes.get('qa', '')}"])
            set_notes(slide, note_text)
            evidence_records.append({"slide": index, "slide_id": spec.get("id", f"slide_{index}"),
                                     "claim": spec.get("claim"), "kind": spec.get("kind", "content"),
                                     "evidence": spec.get("evidence", [])})
            notes_lines += [f"## Slide {index}: {spec.get('title', spec.get('id', ''))}", "", note_text, ""]
            change_records.append({"slide": index, "layout": layout_name, "layout_role": spec.get("layout_role"), "mode": mode,
                                   "placeholder_elements": [e.get("placeholder_idx") for e in spec.get("elements", []) if e.get("placeholder_idx") is not None],
                                   "title_updated": bool(spec.get("title")), "body_updated": spec.get("body") is not None,
                                   "elements_added": len(spec.get("elements", [])), "notes_characters": len(note_text)})
        outdir.mkdir(parents=True, exist_ok=True)
        pptx_path = outdir / "presentation.pptx"
        prs.save(str(pptx_path))
        (outdir / "speaker_notes.md").write_text("\n".join(notes_lines), encoding="utf-8")
        (outdir / "evidence_map.json").write_text(json.dumps({"case_id": plan["case_id"], "slides": evidence_records}, ensure_ascii=False, indent=2), encoding="utf-8")
        resolved_plan = copy.deepcopy(plan)
        resolved_plan[source_key] = str(source_deck)
        for spec in resolved_plan["slides"]:
            for element in spec.get("elements", []):
                if element["type"] == "image":
                    element["path"] = str(resolve(element["path"], base))
            for evidence in spec.get("evidence", []):
                evidence["source"] = str(resolve(evidence["source"], base))
        (outdir / "deck_plan.json").write_text(json.dumps(resolved_plan, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "change_log.json").write_text(json.dumps(change_records, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest = {"case_id": plan["case_id"], "status": "success", "mode": mode, "source_deck": str(source_deck),
                    "source_deck_sha256": sha256(source_deck), "pptx": pptx_path.name, "pptx_sha256": sha256(pptx_path),
                    "slide_count": len(prs.slides), "slide_width_inches": prs.slide_width / 914400,
                    "slide_height_inches": prs.slide_height / 914400, "layouts": [x["layout"] for x in change_records],
                    "notes_present": True, "evidence_slide_count": len(evidence_records)}
        (outdir / "deck_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "run_log.json").write_text(json.dumps({"completed_utc": datetime.now(timezone.utc).isoformat(),
            "python": platform.python_version(), "python_pptx": __import__("pptx").__version__, "plan": str(plan_path),
            "outdir": str(outdir), "status": "success"}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK slides={len(prs.slides)} mode={mode} pptx={pptx_path}")
        return 0
    except Exception as exc:
        if os.environ.get("DECK_DEBUG") == "1":
            import traceback
            traceback.print_exc()
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
