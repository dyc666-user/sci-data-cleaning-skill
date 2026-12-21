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
import zipfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deck_metrics  # noqa: E402
import imgmeta  # noqa: E402

try:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import PP_PLACEHOLDER
    from pptx.enum.text import MSO_AUTO_SIZE, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Inches, Pt
    BUILDER = "python-pptx"
except ImportError:  # evaluation sandbox without python-pptx: stdlib OOXML builder
    BUILDER = "ooxml-stdlib"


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


def set_run_font(run, size=None, family=None, color=None, bold=None, italic=None, family_ea=None):
    if size is not None:
        run.font.size = Pt(size)
    if family or family_ea:
        family = family or family_ea
        run.font.name = family
        rpr = run._r.get_or_add_rPr()
        ea = rpr.find(qn("a:ea"))
        if ea is None:
            from lxml import etree
            ea = etree.SubElement(rpr, qn("a:ea"))
        ea.set("typeface", family_ea or family)
    if color:
        run.font.color.rgb = RGBColor.from_string(color.replace("#", ""))
    if bold is not None:
        run.font.bold = bold
    if italic is not None:
        run.font.italic = italic


def style_frame(frame, size=None, family=None, color=None, family_ea=None):
    for paragraph in frame.paragraphs:
        for run in paragraph.runs:
            set_run_font(run, size, family, color, family_ea=family_ea)


def _collect_fit_paragraphs(shape):
    paragraphs = []
    for p in shape.text_frame.paragraphs:
        size = None
        for run in p.runs:
            if run.font.size:
                size = run.font.size.pt
                break
        paragraphs.append({"text": "".join(r.text for r in p.runs),
                           "font_size": size or 18.0,
                           "space_after": p.space_after.pt if p.space_after else 0})
    return paragraphs


def enforce_fit(shape, style, record, allow_shrink=True):
    """估算文本是否超出文本框；超出时在 min_font_size 下限内整体缩字号并记录。"""
    if not shape.has_text_frame or not shape.width or not shape.height:
        return
    paragraphs = _collect_fit_paragraphs(shape)
    if not any(p["text"].strip() for p in paragraphs):
        return
    box_w = deck_metrics.emu_to_pt(shape.width)
    box_h = deck_metrics.emu_to_pt(shape.height)
    fit = deck_metrics.estimate_fit(paragraphs, box_w, box_h)
    record["fit_estimate"] = fit
    if fit["fit_ratio"] <= 1.0:
        return
    if not allow_shrink:
        record["overflow_risk"] = f"estimated text height {fit['fit_ratio']}x box; shorten or resize"
        return
    min_size = float(style.get("min_font_size", 12))
    factor = 1.0 / fit["fit_ratio"]
    shrunk = False
    for p in shape.text_frame.paragraphs:
        for run in p.runs:
            if run.font.size:
                new_size = max(min_size, round(run.font.size.pt * factor, 1))
                if new_size < run.font.size.pt:
                    run.font.size = Pt(new_size)
                    shrunk = True
    if shrunk:
        fit2 = deck_metrics.estimate_fit(_collect_fit_paragraphs(shape), box_w, box_h)
        record["fit_adjusted"] = {"by": "font_shrink", "result_ratio": fit2["fit_ratio"]}
        if fit2["fit_ratio"] > 1.05:
            record["overflow_risk"] = "text likely exceeds box after min-font floor; shorten text or split slide"
    else:
        record["overflow_risk"] = "text likely exceeds box; already at min font size"


def set_title(slide, text, spec, style):
    title = slide.shapes.title
    if title is None:
        title = slide.shapes.add_textbox(Inches(0.55), Inches(0.35), Inches(12.2), Inches(0.8))
        title.name = "Title"
    title.text = text
    title.text_frame.word_wrap = True
    title.text_frame.auto_size = MSO_AUTO_SIZE.NONE
    style_frame(title.text_frame, spec.get("title_font_size", style.get("title_font_size")),
                spec.get("title_font_family", spec.get("font_family", style.get("title_font_family"))),
                spec.get("title_color", style.get("title_color")),
                family_ea=spec.get("title_font_family_ea", style.get("title_font_family_ea")))
    # keep long titles on one line: shrink the title font in 2pt steps (down to 70%) while it still wraps
    size = spec.get("title_font_size", style.get("title_font_size")) or 30
    box_w, box_h = (title.width or 0) / 914400 * 72, (title.height or 0) / 914400 * 72
    if box_w and box_h:
        for _ in range(6):
            fit = deck_metrics.estimate_fit([{"text": text, "font_size": size, "space_after": 0}], box_w * 0.98, box_h * 1.15)
            if fit["estimated_lines"] <= 1 or size <= round((spec.get("title_font_size", style.get("title_font_size")) or 30) * 0.7, 1):
                break
            size = round(size - 2, 1)
            for p in title.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(size)
    return title


def body_placeholder(slide, allow_subtitle=False):
    types = {PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT}
    if allow_subtitle:
        types.add(PP_PLACEHOLDER.SUBTITLE)
    for ph in slide.placeholders:
        if ph.placeholder_format.type in types:
            return ph
    return None


def second_body_placeholder(slide, first):
    for ph in slide.placeholders:
        if ph is not first and ph.placeholder_format.type in {PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT}:
            return ph
    return None


def fallback_body_box(slide, prs):
    """Content region when the layout has no body/subtitle placeholder (inches)."""
    boxes = [(ph.left, ph.top, ph.left + ph.width, ph.top + ph.height) for ph in slide.slide_layout.placeholders
             if ph.placeholder_format.type in {PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT, PP_PLACEHOLDER.SUBTITLE}
             and ph.left is not None and ph.width]
    w, h = prs.slide_width / 914400, prs.slide_height / 914400
    if boxes:
        x0, y0 = min(b[0] for b in boxes) / 914400, min(b[1] for b in boxes) / 914400
        x1, y1 = max(b[2] for b in boxes) / 914400, max(b[3] for b in boxes) / 914400
        return {"x": round(x0, 3), "y": round(y0, 3), "w": round(x1 - x0, 3), "h": round(y1 - y0, 3)}
    title = slide.shapes.title
    top = (title.top + title.height) / 914400 + 0.15 if title is not None and title.top is not None else 1.3
    return {"x": 0.5, "y": round(top, 3), "w": round(w - 1.0, 3), "h": round(h - top - 0.85, 3)}


def place_shape(shape, box):
    """Move/resize a shape to a planned box (inches); keeps the placeholder itself."""
    shape.left, shape.top = Inches(box["x"]), Inches(box["y"])
    shape.width, shape.height = Inches(box["w"]), Inches(box["h"])


_BULLET_TAGS = ("a:buNone", "a:buChar", "a:buAutoNum")
_AFTER_BULLET_TAGS = ("a:tabLst", "a:defRPr", "a:extLst")


def _insert_bullet_element(pPr, tag, attr=None):
    """bu* 元素必须位于 spcAft 之后、tabLst/defRPr/extLst 之前（pPr 子元素有严格顺序）。"""
    from lxml import etree
    for old_tag in _BULLET_TAGS:
        for old in pPr.findall(qn(old_tag)):
            pPr.remove(old)
    el = etree.SubElement(pPr, qn(tag))
    if attr:
        el.set("char", attr)
    for later in _AFTER_BULLET_TAGS:
        anchor = pPr.find(qn(later))
        if anchor is not None:
            anchor.addprevious(el)
            break
    return el


def apply_bullet(paragraph, char="•"):
    """用段落属性挂项目符号；绝不在文本里写字面 '•'（会与版式符号重复）。"""
    _insert_bullet_element(paragraph._p.get_or_add_pPr(), "a:buChar", char)


def remove_bullet(paragraph):
    _insert_bullet_element(paragraph._p.get_or_add_pPr(), "a:buNone")


def set_body(slide, items, spec, style, issues=None, slide_no=None, prs=None):
    shape = body_placeholder(slide, allow_subtitle=bool(spec.get("kind") == "title" or spec.get("use_subtitle")))
    native_placeholder = shape is not None
    if shape is None:
        cb = spec.get("body_box") or fallback_body_box(slide, prs) if prs is not None else spec.get("body_box") or {"x": 0.5, "y": 1.3, "w": 8.0, "h": 5.0}
        shape = slide.shapes.add_textbox(Inches(cb["x"]), Inches(cb["y"]), Inches(cb["w"]), Inches(cb["h"]))
        shape.name = "Body"
        if issues is not None:
            issues.append({"code": "PLACEHOLDER_MISSING", "severity": "info", "slide": slide_no,
                           "detail": "layout has no body/subtitle placeholder; native textbox added inside the layout content region",
                           "disposition": "textbox positioned inside the content region; master/layout untouched"})
    elif spec.get("body_box"):
        place_shape(shape, spec["body_box"])  # 图文分栏：缩小正文占位符，保留占位符继承
    fill_body(shape, items, spec, style, native_placeholder)
    return shape


def fill_body(shape, items, spec, style, native_placeholder):
    frame = shape.text_frame
    frame.clear(); frame.word_wrap = True; frame.auto_size = MSO_AUTO_SIZE.NONE
    for i, item in enumerate(items):
        if isinstance(item, str):
            item = {"text": item}
        p = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        p.text = item["text"]
        p.level = int(item.get("level", 0))
        p.space_after = Pt(item.get("space_after", style.get("body_space_after", 8)))
        if style.get("line_spacing"):
            p.line_spacing = style["line_spacing"]
        if native_placeholder:
            pass  # 项目符号继承版式
        elif item.get("bullet", True):
            apply_bullet(p)
        else:
            remove_bullet(p)
        for run in p.runs:
            set_run_font(run, item.get("font_size", style.get("body_font_size", 18)),
                         item.get("font_family", style.get("font_family")),
                         item.get("color", style.get("body_color")), item.get("bold"), item.get("italic"),
                         family_ea=item.get("font_family_ea", style.get("font_family_ea")))
    return shape


def add_text(slide, element, style, default_name="Text"):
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
                         item.get("bold", element.get("bold")), item.get("italic", element.get("italic")),
                         family_ea=item.get("font_family_ea", element.get("font_family_ea", style.get("font_family_ea"))))
    if element.get("alt_text"):
        shape._element.nvSpPr.cNvPr.set("descr", element["alt_text"])
    return shape


def contain_box(box, iw, ih):
    """Shrink box to the image's aspect ratio, centred (never stretch)."""
    image_ratio = iw / ih
    if image_ratio >= box["w"] / box["h"]:
        w, h = box["w"], box["w"] / image_ratio
    else:
        h, w = box["h"], box["h"] * image_ratio
    return {"x": box["x"] + (box["w"] - w) / 2, "y": box["y"] + (box["h"] - h) / 2, "w": w, "h": h}


def add_image(slide, element, style, issues=None, slide_no=None):
    path = Path(element["resolved_path"])
    if not path.is_file():
        if issues is None:
            raise FileNotFoundError(str(path))
        issues.append({"code": "FIGURE_SOURCE_MISSING", "severity": "limitation", "slide": slide_no, "detail": str(path),
                       "disposition": "labelled native placeholder box instead of a broken picture"})
        box = {k: element[k] for k in ("x", "y", "w", "h")}
        return add_text(slide, dict(box, type="text", name="FigureMissing", font_size=style.get("caption_font_size", 12),
                                    color=style.get("source_color", "595959"),
                                    paragraphs=[{"text": f"[{element.get('ref', 'Figure')}: source image unavailable — {path.name}]"}]), style)
    iw, ih = imgmeta.image_size(path)
    if element.get("placeholder") == "pic":
        target = next((ph for ph in slide.placeholders if ph.placeholder_format.type == PP_PLACEHOLDER.PICTURE), None)
        if target is not None:
            target.insert_picture(str(path))
            box = contain_box({"x": target.left / 914400, "y": target.top / 914400, "w": target.width / 914400, "h": target.height / 914400}, iw, ih)
            place_shape(target, box)
            target.name = element.get("name", "EvidenceFigure")
            target._element.nvPicPr.cNvPr.set("descr", element.get("alt_text", element.get("ref", "paper figure")))
            return target
    box = contain_box({k: element[k] for k in ("x", "y", "w", "h")}, iw, ih)
    pic = slide.shapes.add_picture(str(path), Inches(box["x"]), Inches(box["y"]), Inches(box["w"]), Inches(box["h"]))
    pic.name = element.get("name", "EvidenceFigure")
    pic._element.nvPicPr.cNvPr.set("descr", element.get("alt_text", element.get("ref", "paper figure")))
    element["placed_box"] = box
    if element.get("caption"):
        cap_h = element.get("caption_height", 0.4)
        cap_lines = deck_metrics.estimate_fit([{"text": element["caption"], "font_size": style.get("caption_font_size", 12), "space_after": 0}],
                                              element["w"] * 72, 10 * 72)["estimated_lines"]
        cap_h = max(cap_h, round(0.27 * max(1, cap_lines), 2))  # grow the caption box for wrapped captions
        add_text(slide, {"type": "text", "name": "FigureCaption", "x": element["x"], "y": box["y"] + box["h"] + 0.03,
                         "w": element["w"], "h": cap_h, "font_size": style.get("caption_font_size", 12),
                         "color": style.get("source_color", "595959"), "italic": True,
                         "paragraphs": [{"text": element["caption"], "font_size": style.get("caption_font_size", 12), "italic": True}]},
                 style, default_name="FigureCaption")
    return pic


def add_table(slide, element, style):
    rows = element["rows"]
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


def source_note(slide, spec, prs, style=None):
    """Compact footer: group evidence by source file and page so the line stays inside the slide."""
    evidence = spec.get("evidence", [])
    if not evidence:
        return
    by_source = {}
    for e in evidence:
        by_source.setdefault(Path(e["source"]).name, []).append(e)
    parts = []
    for label, items in by_source.items():
        pages = sorted({str(e["page"]) for e in items if e.get("page")}, key=lambda v: (len(v), v))
        refs = [e["ref"] for e in items if e.get("ref")]
        loc = ("p." + ",".join(pages)) if pages else (items[0].get("section") or "source")
        if refs and len(refs) <= 2:
            loc += " " + " ".join(refs)
        parts.append(f"{label} {loc}")
    text = "Sources: " + " | ".join(parts)
    if len(text) > 150:
        text = text[:147].rstrip() + "…"
    existing = next((shape for shape in slide.shapes if shape.name == "SourceNote"), None)
    shape = existing or slide.shapes.add_textbox(Inches(0.5), Inches(prs.slide_height / 914400 - 0.36),
                                                 Inches(prs.slide_width / 914400 - 1.0), Inches(0.3))
    shape.name = "SourceNote"
    shape.text_frame.word_wrap = True
    shape.text_frame.text = text
    style_frame(shape.text_frame, (style or {}).get("source_font_size", 9), None, (style or {}).get("source_color", "5A6B7B"))


def set_notes(slide, notes):
    if isinstance(notes, list):
        notes = "\n".join(notes)
    frame = slide.notes_slide.notes_text_frame
    frame.text = notes


def add_slide_number(slide, prs, style, index, layout=None):
    """Native slide-number field (batch consistency); placed where the layout puts its slide-number placeholder."""
    w, h = prs.slide_width / 914400, prs.slide_height / 914400
    box_w, box_h = 1.0, 0.3
    x, y = w - box_w - 0.35, h - box_h - 0.12
    for ph in (layout or slide.slide_layout).placeholders:
        if ph.placeholder_format.type == PP_PLACEHOLDER.SLIDE_NUMBER and ph.left is not None:
            x, y = ph.left / 914400, ph.top / 914400
            box_w, box_h = ph.width / 914400, ph.height / 914400
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(box_w), Inches(box_h))
    shape.name = "SlideNumber"
    from lxml import etree
    p = shape.text_frame.paragraphs[0]._p
    p.set("algn", "r")
    fld = etree.SubElement(p, qn("a:fld"))
    fld.set("id", "{51ADE%03X-0000-4000-8000-C0DE0000%04X}" % (index & 0xFFF, index))
    fld.set("type", "slidenum")
    rpr = etree.SubElement(fld, qn("a:rPr"))
    rpr.set("lang", "en-US"); rpr.set("sz", str(int(style.get("source_font_size", 9) * 100)))
    etree.SubElement(fld, qn("a:t")).text = str(index)
    shape.text_frame.paragraphs[0].font.color.rgb = RGBColor.from_string(style.get("source_color", "595959"))
    return shape


def slide_has_slide_number(slide):
    """True when the slide itself carries a slide-number field or placeholder."""
    xml = slide._element.xml
    if 'type="slidenum"' in xml:
        return True
    return any(ph.placeholder_format.type == PP_PLACEHOLDER.SLIDE_NUMBER for ph in slide.placeholders)


def layout_has_slide_number(layout):
    from pptx.oxml.ns import qn as _qn
    xml = layout._element.xml
    return "<a:fld" in xml and 'type="slidenum"' in xml  # a real field, not the latent placeholder


def template_parts(path):
    prefix = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")
    with zipfile.ZipFile(path) as z:
        return {name: hashlib.sha256(z.read(name)).hexdigest() for name in z.namelist()
                if name.startswith(prefix) and name.endswith((".xml", ".rels"))}


def placeholder_types(slide):
    out = []
    for ph in slide.placeholders:
        t = str(ph.placeholder_format.type).split(".")[-1].lower()
        if ph.text_frame.text.strip() if ph.has_text_frame else False:
            out.append(f"{t}(filled)")
        else:
            out.append(t)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    if BUILDER == "ooxml-stdlib":
        import ooxml_build
        return ooxml_build.build(args.plan, args.outdir)
    plan_path = Path(args.plan).resolve(); base = plan_path.parent
    outdir = Path(args.outdir).resolve()
    issues = []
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
        evidence_records, notes_lines, change_records, check_slides = [], ["# Speaker notes", ""], [], []
        for index, spec in enumerate(plan["slides"], 1):
            if mode == "adapt":
                slide = prs.slides[index - 1]
                layout_name = slide.slide_layout.name
                layout = slide.slide_layout
            else:
                wanted = spec.get("layout", 1)
                try:
                    layout = choose_layout(prs, wanted)
                except ValueError:
                    roles = plan.get("_roles") or {}
                    fallback = roles.get("content", 1)
                    layout = choose_layout(prs, fallback)
                    issues.append({"code": "LAYOUT_MISSING", "severity": "limitation", "slide": index, "detail": f"layout {wanted!r} not in template",
                                   "disposition": f"fell back to layout {fallback} ({layout.name}); logged, not silent"})
                slide = prs.slides.add_slide(layout)
                layout_name = layout.name
            fit_records = []
            before = {"shapes": len(slide.shapes)}
            if spec.get("title"):
                title_shape = set_title(slide, spec["title"], spec, style)
                rec = {"element": "title"}
                enforce_fit(title_shape, style, rec, allow_shrink=False)
                if rec.get("overflow_risk"):
                    issues.append({"code": "TEXT_OVERFLOW", "severity": "limitation", "slide": index, "element": "title", "detail": rec["overflow_risk"],
                                   "disposition": "title not auto-shrunk; shorten the title or allow two lines"})
                fit_records.append(rec)
            if spec.get("body") is not None:
                body_shape = set_body(slide, spec["body"], spec, style, issues, index, prs)
                rec = {"element": "body"}
                enforce_fit(body_shape, style, rec)
                if rec.get("overflow_risk"):
                    issues.append({"code": "TEXT_OVERFLOW", "severity": "limitation", "slide": index, "element": "body", "detail": rec["overflow_risk"],
                                   "disposition": "font shrunk to min_font_size; text still needs shortening or a split"})
                fit_records.append(rec)
            if mode == "adapt" and spec.get("body") is not None and not spec.get("body_box") and body_shape is not None \
                    and any(el["type"] in ("image", "table") for el in spec.get("elements", [])):
                # adapt: keep the author's body placeholder but free the region taken by new figures/tables
                el_x = min(el["x"] for el in spec["elements"] if el["type"] in ("image", "table"))
                if el_x - body_shape.left / 914400 > 2.0:
                    new_w = round(el_x - 0.25 - body_shape.left / 914400, 3)
                    if new_w < body_shape.width / 914400:
                        place_shape(body_shape, {"x": body_shape.left / 914400, "y": body_shape.top / 914400, "w": new_w, "h": body_shape.height / 914400})
                        issues.append({"code": "BODY_BOX_AUTO", "severity": "info", "slide": index, "detail": f"body placeholder narrowed to {new_w}in to make room for new elements",
                                       "disposition": "placeholder kept; geometry adjusted on the slide only"})
            if spec.get("body_right") is not None and mode != "adapt":
                first = body_shape if spec.get("body") is not None else None
                right = second_body_placeholder(slide, first) if first is not None else body_placeholder(slide)
                if right is None:  # single-column layout: split the content region into two text columns
                    left_box = spec.get("body_box") or {"x": 0.5, "y": 1.5, "w": prs.slide_width / 914400 - 1.0, "h": prs.slide_height / 914400 - 2.3}
                    col_w = round((left_box["w"] - 0.25) / 2, 3)
                    if spec.get("body") is not None and first is not None:
                        place_shape(first, {"x": left_box["x"], "y": left_box["y"], "w": col_w, "h": left_box["h"]})
                        spec["body_box"] = {"x": left_box["x"], "y": left_box["y"], "w": col_w, "h": left_box["h"]}
                    right = slide.shapes.add_textbox(Inches(left_box["x"] + col_w + 0.25), Inches(left_box["y"]), Inches(col_w), Inches(left_box["h"]))
                    right.name = "BodyRight"
                fill_body(right, spec["body_right"], spec, style, right in list(slide.placeholders))
                rec = {"element": "body_right"}
                enforce_fit(right, style, rec)
                if rec.get("overflow_risk"):
                    issues.append({"code": "TEXT_OVERFLOW", "severity": "limitation", "slide": index, "element": "body_right",
                                   "detail": rec["overflow_risk"], "disposition": "font shrunk to min_font_size"})
                fit_records.append(rec)
            if spec.get("body_right") is not None and mode != "adapt":
                first = body_shape if spec.get("body") is not None else None
                right = second_body_placeholder(slide, first) if first is not None else body_placeholder(slide)
                if right is None:  # single-column layout: split the content region into two text columns
                    left_box = spec.get("body_box") or {"x": 0.5, "y": 1.5, "w": prs.slide_width / 914400 - 1.0, "h": prs.slide_height / 914400 - 2.3}
                    col_w = round((left_box["w"] - 0.25) / 2, 3)
                    if spec.get("body") is not None and first is not None:
                        place_shape(first, {"x": left_box["x"], "y": left_box["y"], "w": col_w, "h": left_box["h"]})
                        spec["body_box"] = {"x": left_box["x"], "y": left_box["y"], "w": col_w, "h": left_box["h"]}
                    right = slide.shapes.add_textbox(Inches(left_box["x"] + col_w + 0.25), Inches(left_box["y"]), Inches(col_w), Inches(left_box["h"]))
                    right.name = "BodyRight"
                fill_body(right, spec["body_right"], spec, style, right in list(slide.placeholders))
                rec = {"element": "body_right"}
                enforce_fit(right, style, rec)
                if rec.get("overflow_risk"):
                    issues.append({"code": "TEXT_OVERFLOW", "severity": "limitation", "slide": index, "element": "body_right",
                                   "detail": rec["overflow_risk"], "disposition": "font shrunk to min_font_size"})
                fit_records.append(rec)
            for element in spec.get("elements", []):
                if element["type"] == "text":
                    text_shape = add_text(slide, element, style)
                    rec = {"element": element.get("name", "Text")}
                    enforce_fit(text_shape, style, rec)
                    if rec.get("overflow_risk"):
                        issues.append({"code": "TEXT_OVERFLOW", "severity": "limitation", "slide": index, "element": element.get("name"), "detail": rec["overflow_risk"],
                                       "disposition": "font shrunk to min_font_size"})
                    fit_records.append(rec)
                elif element["type"] == "image":
                    element = dict(element, resolved_path=str(resolve(element["path"], base)))
                    add_image(slide, element, style, issues, index)
                elif element["type"] == "table":
                    add_table(slide, element, style)
                else:
                    raise ValueError(f"unsupported element type {element['type']}")
            if spec.get("show_source_note", True):
                source_note(slide, spec, prs, style)
            if style.get("add_slide_numbers", mode != "adapt") and index > 1 and not slide_has_slide_number(slide):
                add_slide_number(slide, prs, style, index, layout if mode != "adapt" else slide.slide_layout)
            notes = spec.get("notes", {})
            note_text = "\n".join([f"Speaker: {notes.get('speaker', '')}",
                                    f"Transition: {notes.get('transition', '')}",
                                    f"Q&A: {notes.get('qa', '')}"])
            set_notes(slide, note_text)
            evidence_records.append({"slide": index, "slide_id": spec.get("id", f"slide_{index}"),
                                     "kind": spec.get("kind", "content"), "claim": spec.get("claim"),
                                     "title": spec.get("title"), "layout": layout_name,
                                     "evidence": spec.get("evidence", [])})
            notes_lines += [f"## Slide {index}: {spec.get('title', spec.get('id', ''))}", "", note_text, ""]
            change_records.append({"slide": index, "layout": layout_name, "mode": mode,
                                   "title_updated": bool(spec.get("title")), "body_updated": spec.get("body") is not None,
                                   "elements_added": len(spec.get("elements", [])), "notes_characters": len(note_text),
                                   "fit": [r for r in fit_records if len(r) > 1]})
            check_slides.append({"slide": index, "layout": layout_name, "mode": mode,
                                 "placeholders_used": placeholder_types(slide),
                                 "shapes_before": before["shapes"], "shapes_after": len(slide.shapes),
                                 "textboxes_added": sum(1 for s in slide.shapes if s.name in {"Body", "Text", "Callout", "FigureCaption", "FigureMissing", "SlideNumber"}),
                                 "pictures": sum(1 for s in slide.shapes if s.shape_type == 13),
                                 "tables": sum(1 for s in slide.shapes if getattr(s, "has_table", False))})
        outdir.mkdir(parents=True, exist_ok=True)
        pptx_path = outdir / "presentation.pptx"
        prs.save(str(pptx_path))
        src_parts, out_parts = template_parts(source_deck), template_parts(pptx_path)
        (outdir / "speaker_notes.md").write_text("\n".join(notes_lines), encoding="utf-8")
        (outdir / "evidence_map.json").write_text(json.dumps({"case_id": plan["case_id"], "mode": mode, "slides": evidence_records}, ensure_ascii=False, indent=2), encoding="utf-8")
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
        (outdir / "issues.json").write_text(json.dumps({"case_id": plan["case_id"], "builder": BUILDER, "issues": issues}, ensure_ascii=False, indent=2), encoding="utf-8")
        template_check = {"builder": BUILDER, "template": str(source_deck), "template_sha256": sha256(source_deck),
                          "output_sha256": sha256(pptx_path), "mode": mode,
                          "master_parts_unchanged": not any(n.startswith("ppt/slideMasters/") and src_parts.get(n) != out_parts.get(n) for n in src_parts),
                          "layout_parts_unchanged": not any(n.startswith("ppt/slideLayouts/") and src_parts.get(n) != out_parts.get(n) for n in src_parts),
                          "theme_parts_unchanged": not any(n.startswith("ppt/theme/") and src_parts.get(n) != out_parts.get(n) for n in src_parts),
                          "template_parts_checked": len(src_parts),
                          "changed_parts": sorted(n for n in src_parts if src_parts[n] != out_parts.get(n)),
                          "added_parts": sorted(set(out_parts) - set(src_parts)),
                          "slides": check_slides}
        (outdir / "template_check.json").write_text(json.dumps(template_check, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest = {"case_id": plan["case_id"], "status": "success", "mode": mode, "builder": BUILDER, "source_deck": str(source_deck),
                    "source_deck_sha256": sha256(source_deck), "pptx": pptx_path.name, "pptx_sha256": sha256(pptx_path),
                    "slide_count": len(prs.slides), "slide_width_inches": prs.slide_width / 914400,
                    "slide_height_inches": prs.slide_height / 914400, "layouts": [x["layout"] for x in change_records],
                    "notes_present": True, "evidence_slide_count": len(evidence_records),
                    "issues": len(issues), "style": {k: style.get(k) for k in ("font_family", "title_font_family", "font_family_ea", "title_font_family_ea", "title_font_size", "body_font_size", "min_font_size")}}
        (outdir / "deck_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "run_log.json").write_text(json.dumps({"completed_utc": datetime.now(timezone.utc).isoformat(),
            "python": platform.python_version(), "python_pptx": __import__("pptx").__version__, "builder": BUILDER, "plan": str(plan_path),
            "outdir": str(outdir), "status": "success", "issues": len(issues)}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK slides={len(prs.slides)} mode={mode} builder={BUILDER} issues={len(issues)} pptx={pptx_path}")
        return 0
    except Exception as exc:
        if os.environ.get("DECK_DEBUG") == "1":
            import traceback
            traceback.print_exc()
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
