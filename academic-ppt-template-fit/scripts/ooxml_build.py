#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ooxml_build.py — stdlib-only fallback builder (no python-pptx / lxml / PIL).

Accepts the same deck plan JSON as create_deck.py and writes the same output
files, plus ``template_check.json``.  The template PPTX is treated as a zip of
OPC parts: masters, layouts, themes and the notes master are copied byte for
byte; only slides, their relationships, notes slides, media and the package
bookkeeping parts (``[Content_Types].xml``, ``presentation.xml``, rels) are
generated or edited.

Usage: python ooxml_build.py --plan plan.json --outdir outdir
"""
import argparse
import copy
import hashlib
import json
import os
import platform
import posixpath
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deck_metrics  # noqa: E402
import imgmeta  # noqa: E402

BUILDER = "ooxml-stdlib"

EMU_PER_INCH = 914400
NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
PML_CT = "application/vnd.openxmlformats-officedocument.presentationml."
XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
NS_DECL = " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items())
TABLE_STYLE_ID = "{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}"
TABLE_URI = "http://schemas.openxmlformats.org/drawingml/2006/table"   # note: no "/main"
FOOTER_PH_TYPES = {"dt", "ftr", "sldNum"}
TITLE_PH_TYPES = {"title", "ctrTitle"}
BODY_PH_TYPES = {"body", "obj", None}
IMAGE_CT = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
            "bmp": "image/bmp", "tif": "image/tiff", "tiff": "image/tiff", "webp": "image/webp",
            "emf": "image/x-emf", "wmf": "image/x-wmf"}
LIMIT_NO_NOTES_MASTER = ("template has no notesMaster part; speaker notes were not written into the PPTX "
                         "(no notes master invented) - they are only in speaker_notes.md")
_INVALID_XML_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_NOTES_PART_RE = re.compile(r"^ppt/notesSlides/notesSlide(\d+)\.xml$")
_MEDIA_RE = re.compile(r"^ppt/media/image(\d+)\.[A-Za-z0-9]+$")


def qn(prefix, tag):
    return f"{{{NS[prefix]}}}{tag}"


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256(path):
    return sha256_bytes(Path(path).read_bytes())


def resolve(value, base):
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def esc(text):
    return _xml_escape(_INVALID_XML_CHARS.sub("", str(text)))


def attr(text):
    return esc(text).replace('"', "&quot;")


def emu(inches):
    return int(round(float(inches) * EMU_PER_INCH))


def default_ns_xml(root):
    """Serialise an ElementTree root whose elements live in ONE namespace as a default (unprefixed) xmlns."""
    text = ET.tostring(root, encoding="unicode")
    text = re.sub(r'xmlns:ns\d+="', 'xmlns="', text)
    return re.sub(r"(</?)ns\d+:", r"\1", text)


# --------------------------------------------------------------------------- XML fragments
def rpr_xml(size=None, family=None, color=None, bold=None, italic=None):
    attrs = ['lang="en-US"']
    if size:
        attrs.append(f'sz="{int(round(float(size) * 100))}"')
    if bold is True:
        attrs.append('b="1"')
    elif bold is False:
        attrs.append('b="0"')
    if italic is True:
        attrs.append('i="1"')
    elif italic is False:
        attrs.append('i="0"')
    body = ""
    if color:
        body += f'<a:solidFill><a:srgbClr val="{attr(str(color).replace("#", "").upper())}"/></a:solidFill>'
    if family:
        body += f'<a:latin typeface="{attr(family)}"/><a:ea typeface="{attr(family)}"/>'
    if body:
        return f'<a:rPr {" ".join(attrs)}>{body}</a:rPr>'
    return f'<a:rPr {" ".join(attrs)}/>'


def run_xml(text, rpr=""):
    """Text with \\n -> <a:br/>, \\t -> <a:tab/> (python-pptx behaviour)."""
    pieces = []
    for li, line in enumerate(str(text).split("\n")):
        if li:
            pieces.append("<a:br/>")
        for ti, tab in enumerate(line.split("\t")):
            if ti:
                pieces.append("<a:tab/>")
            if tab:
                pieces.append(f"<a:t>{esc(tab)}</a:t>")
    if not pieces:
        return ""
    if rpr and rpr.endswith("/>"):
        rpr = rpr[:-2] + "></a:rPr>"
    return f"<a:r>{rpr}{''.join(pieces)}</a:r>"


def ppr_xml(lvl=0, algn=None, space_after=None, bullet=None):
    attrs = ""
    if lvl:
        attrs += f' lvl="{int(lvl)}"'
    if algn:
        attrs += f' algn="{algn}"'
    children = ""
    if space_after is not None:
        children += f'<a:spcAft><a:spcPts val="{int(round(float(space_after) * 100))}"/></a:spcAft>'
    if bullet is True:
        children += '<a:buChar char="\u2022"/>'
    elif bullet is False:
        children += "<a:buNone/>"
    if children:
        return f"<a:pPr{attrs}>{children}</a:pPr>"
    return f"<a:pPr{attrs}/>" if attrs else ""


def para_xml(item):
    """item: text, lvl, algn, space_after, bullet, font_size, font_family, color, bold, italic."""
    text = item.get("text", "")
    ppr = ppr_xml(item.get("lvl", 0), item.get("algn"), item.get("space_after"), item.get("bullet"))
    rpr = rpr_xml(item.get("font_size"), item.get("font_family"), item.get("color"),
                  item.get("bold"), item.get("italic"))
    if text == "":
        end = rpr.replace("<a:rPr", "<a:endParaRPr", 1) if rpr else '<a:endParaRPr lang="en-US"/>'
        return f"<a:p>{ppr}{end}</a:p>"
    return f"<a:p>{ppr}{run_xml(text, rpr)}</a:p>"


def txbody_xml(body_pr, items):
    return f"<p:txBody>{body_pr}<a:lstStyle/>{''.join(para_xml(i) for i in items)}</p:txBody>"


PLACEHOLDER_BODY_PR = '<a:bodyPr wrap="square"><a:noAutofit/></a:bodyPr>'   # word_wrap=True, no autosize
TEXTBOX_BODY_PR = '<a:bodyPr wrap="square"><a:noAutofit/></a:bodyPr>'
AUTOFIT_BODY_PR = '<a:bodyPr wrap="none"><a:spAutoFit/></a:bodyPr>'         # python-pptx add_textbox default


def ph_attrs_xml(ph):
    attrs = []
    if ph.get("type"):
        attrs.append(f'type="{ph["type"]}"')
    if ph.get("sz"):
        attrs.append(f'sz="{ph["sz"]}"')
    if ph.get("orient"):
        attrs.append(f'orient="{ph["orient"]}"')
    if ph.get("idx_explicit", True):
        attrs.append(f'idx="{ph.get("idx", "0")}"')
    return "<p:ph " + " ".join(attrs) + "/>"


def placeholder_sp_xml(shape_id, name, ph, body_pr, items=None, xfrm=None):
    tx = f"<p:txBody>{body_pr}<a:lstStyle/><a:p/></p:txBody>" if items is None else txbody_xml(body_pr, items)
    sp_pr = xfrm_spPr_xml(xfrm) if xfrm else "<p:spPr/>"
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{attr(name)}"/><p:cNvSpPr><a:spLocks noGrp="1"/>'
            f'</p:cNvSpPr><p:nvPr>{ph_attrs_xml(ph)}</p:nvPr></p:nvSpPr>{sp_pr}{tx}</p:sp>')


def box_emu(box):
    """{x,y,w,h inches} -> (x, y, cx, cy) EMU tuple."""
    return tuple(emu(box[k]) for k in ("x", "y", "w", "h"))


def xfrm_spPr_xml(box):
    x, y, cx, cy = box
    return f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm></p:spPr>'


def textbox_sp_xml(shape_id, name, x, y, w, h, items, alt_text=None, body_pr=TEXTBOX_BODY_PR):
    descr = f' descr="{attr(alt_text)}"' if alt_text else ""
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{attr(name)}"{descr}/><p:cNvSpPr txBox="1"/><p:nvPr/>'
            f'</p:nvSpPr><p:spPr><a:xfrm><a:off x="{emu(x)}" y="{emu(y)}"/><a:ext cx="{emu(w)}" cy="{emu(h)}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>{txbody_xml(body_pr, items)}</p:sp>')


def pic_sp_xml(shape_id, name, descr, x, y, w, h, rid):
    return (f'<p:pic><p:nvPicPr><p:cNvPr id="{shape_id}" name="{attr(name)}" descr="{attr(descr)}"/>'
            f'<p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
            f'<p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
            f'<p:spPr><a:xfrm><a:off x="{emu(x)}" y="{emu(y)}"/><a:ext cx="{emu(w)}" cy="{emu(h)}"/></a:xfrm>'
            f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>')


def table_gf_xml(shape_id, name, x, y, w, h, rows, rpr_for_row):
    n_rows, n_cols = len(rows), len(rows[0])
    col_w, row_h = emu(w) // n_cols, emu(h) // n_rows
    grid = "".join(f'<a:gridCol w="{col_w}"/>' for _ in range(n_cols))
    trs = []
    for ri, row in enumerate(rows):
        cells = "".join(
            f'<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p>{run_xml(str(value), rpr_for_row(ri))}</a:p></a:txBody>'
            f'<a:tcPr/></a:tc>' for value in row)
        trs.append(f'<a:tr h="{row_h}">{cells}</a:tr>')
    return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{shape_id}" name="{attr(name)}"/>'
            f'<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
            f'<p:xfrm><a:off x="{emu(x)}" y="{emu(y)}"/><a:ext cx="{emu(w)}" cy="{emu(h)}"/></p:xfrm>'
            f'<a:graphic><a:graphicData uri="{TABLE_URI}"><a:tbl><a:tblPr firstRow="1" bandRow="1">'
            f'<a:tableStyleId>{TABLE_STYLE_ID}</a:tableStyleId></a:tblPr><a:tblGrid>{grid}</a:tblGrid>'
            f'{"".join(trs)}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')


# --------------------------------------------------------------------------- package model
class Package:
    """In-memory OPC package: part name -> bytes, preserving the template's part order."""

    def __init__(self, path=None):
        self.parts = {}
        self._ct = None
        if path:
            with zipfile.ZipFile(path) as z:
                for info in z.infolist():
                    if not info.filename.endswith("/"):
                        self.parts[info.filename] = z.read(info.filename)

    # --- content types
    @property
    def ct(self):
        if self._ct is None:
            self._ct = ET.fromstring(self.parts["[Content_Types].xml"])
        return self._ct

    def ct_bytes(self):
        return (XML_DECL + default_ns_xml(self.ct)).encode("utf-8")

    def ensure_default(self, ext, content_type):
        for el in self.ct.findall(f"{{{CT_NS}}}Default"):
            if el.get("Extension", "").lower() == ext.lower():
                return
        el = ET.SubElement(self.ct, f"{{{CT_NS}}}Default")
        el.set("Extension", ext.lower())
        el.set("ContentType", content_type)

    def ensure_override(self, part, content_type):
        for el in self.ct.findall(f"{{{CT_NS}}}Override"):
            if el.get("PartName") == "/" + part:
                el.set("ContentType", content_type)
                return
        el = ET.SubElement(self.ct, f"{{{CT_NS}}}Override")
        el.set("PartName", "/" + part)
        el.set("ContentType", content_type)

    def remove_override(self, part):
        for el in list(self.ct.findall(f"{{{CT_NS}}}Override")):
            if el.get("PartName") == "/" + part:
                self.ct.remove(el)

    # --- relationships
    @staticmethod
    def rels_name(part):
        return posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")

    def rels(self, part):
        name = self.rels_name(part)
        if name not in self.parts:
            return []
        out = []
        for el in ET.fromstring(self.parts[name]).findall(f"{{{REL_NS}}}Relationship"):
            out.append({"Id": el.get("Id"), "Type": el.get("Type"), "Target": el.get("Target"),
                        "TargetMode": el.get("TargetMode")})
        return out

    def set_rels(self, part, rels):
        name = self.rels_name(part)
        if not rels:
            self.parts.pop(name, None)
            return
        root = ET.Element(f"{{{REL_NS}}}Relationships")
        for r in rels:
            el = ET.SubElement(root, f"{{{REL_NS}}}Relationship")
            el.set("Id", r["Id"])
            el.set("Type", r["Type"])
            el.set("Target", r["Target"])
            if r.get("TargetMode"):
                el.set("TargetMode", r["TargetMode"])
        self.parts[name] = (XML_DECL + default_ns_xml(root)).encode("utf-8")

    def next_rid(self, part):
        nums = [int(m.group(1)) for r in self.rels(part) for m in [re.fullmatch(r"rId(\d+)", r["Id"] or "")] if m]
        return f"rId{(max(nums) + 1) if nums else 1}"

    def add_rel(self, part, rel_type, target):
        rels = self.rels(part)
        for r in rels:
            if r["Type"] == rel_type and r["Target"] == target:
                return r["Id"]
        rid = self.next_rid(part)
        rels.append({"Id": rid, "Type": rel_type, "Target": target, "TargetMode": None})
        self.set_rels(part, rels)
        return rid

    @staticmethod
    def resolve(part, target):
        if target.startswith("/"):
            return target.lstrip("/")
        return posixpath.normpath(posixpath.join(posixpath.dirname(part), target))

    def rel_target(self, part, rel_type):
        for r in self.rels(part):
            if r["Type"] == rel_type:
                return self.resolve(part, r["Target"])
        return None

    def remove(self, part):
        self.parts.pop(part, None)
        self.parts.pop(self.rels_name(part), None)
        self.remove_override(part)

    def garbage_collect(self, prefixes=("ppt/slides/", "ppt/notesSlides/", "ppt/media/")):
        """Drop slide/notes/media parts that are no longer reachable from the package root."""
        seen, stack = set(), [""]          # "" = package root (_rels/.rels)
        while stack:
            source = stack.pop()
            if self.rels_name(source) not in self.parts:
                continue
            for r in self.rels(source):
                if r.get("TargetMode") == "External":
                    continue
                target = self.resolve(source, r["Target"])
                if target not in seen:
                    seen.add(target)
                    stack.append(target)
        for name in list(self.parts):
            if name.startswith(prefixes) and name not in seen:
                self.remove(name)

    def write(self, path):
        self.parts["[Content_Types].xml"] = self.ct_bytes()
        order = ["[Content_Types].xml"] + [n for n in self.parts if n != "[Content_Types].xml"]
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name in order:
                z.writestr(name, self.parts[name])


# --------------------------------------------------------------------------- template inspection
def parse_ph(sp):
    nv = sp.find(f"{qn('p', 'nvSpPr')}/{qn('p', 'nvPr')}/{qn('p', 'ph')}")
    if nv is None:
        return None
    box = None
    xfrm = sp.find(f"{qn('p', 'spPr')}/{qn('a', 'xfrm')}")
    if xfrm is not None:
        off, ext = xfrm.find(qn("a", "off")), xfrm.find(qn("a", "ext"))
        if off is not None and ext is not None:
            box = (int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy")))
    name_el = sp.find(f"{qn('p', 'nvSpPr')}/{qn('p', 'cNvPr')}")
    return {"type": nv.get("type"), "idx": nv.get("idx", "0"), "idx_explicit": nv.get("idx") is not None,
            "sz": nv.get("sz"), "orient": nv.get("orient"), "box": box,
            "name": name_el.get("name") if name_el is not None else ""}


def part_placeholders(data):
    return [ph for sp in ET.fromstring(data).iter(qn("p", "sp")) for ph in [parse_ph(sp)] if ph]


def ph_key(ph):
    """body/obj/<no type> are the same inherited-geometry slot."""
    kind = "title" if ph["type"] in TITLE_PH_TYPES else ("obj" if ph["type"] in BODY_PH_TYPES else ph["type"])
    return kind, str(ph["idx"])


def is_body_ph(ph):
    return ph["type"] in BODY_PH_TYPES


class Template:
    def __init__(self, pkg):
        self.pkg = pkg
        self.pres = pkg.parts["ppt/presentation.xml"].decode("utf-8")
        m = re.search(r"<p:sldSz\b([^>]*)/>", self.pres)
        self.slide_w = int(re.search(r'cx="(\d+)"', m.group(1)).group(1)) if m else emu(10)
        self.slide_h = int(re.search(r'cy="(\d+)"', m.group(1)).group(1)) if m else emu(7.5)
        self.masters = self._master_parts()
        self.layouts = self._layouts()
        self.master_boxes = self._master_boxes()
        self.notes_master = self._notes_master()

    def _master_parts(self):
        rels = {r["Id"]: r for r in self.pkg.rels("ppt/presentation.xml")}
        out = []
        for m in re.finditer(r'<p:sldMasterId\b[^>]*r:id="([^"]+)"', self.pres):
            if m.group(1) in rels:
                out.append(Package.resolve("ppt/presentation.xml", rels[m.group(1)]["Target"]))
        if not out:
            out = sorted(n for n in self.pkg.parts if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n))
        return out

    def _layouts(self):
        out = []
        for master in self.masters:
            data = self.pkg.parts[master].decode("utf-8")
            rels = {r["Id"]: r["Target"] for r in self.pkg.rels(master)}
            for m in re.finditer(r'<p:sldLayoutId\b[^>]*r:id="([^"]+)"', data):
                if m.group(1) in rels:
                    out.append(Package.resolve(master, rels[m.group(1)]))
        if not out:
            out = sorted(n for n in self.pkg.parts if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", n))
        layouts = []
        for part in out:
            data = self.pkg.parts[part]
            csld = ET.fromstring(data).find(qn("p", "cSld"))
            layouts.append({"part": part, "name": (csld.get("name") if csld is not None else None) or Path(part).stem,
                            "placeholders": part_placeholders(data)})
        return layouts

    def _master_boxes(self):
        boxes = {}
        for master in self.masters:
            for ph in part_placeholders(self.pkg.parts[master]):
                boxes.setdefault(ph_key(ph), ph["box"])
        return boxes

    def _notes_master(self):
        found = self.pkg.rel_target("ppt/presentation.xml", OFFICE_REL + "notesMaster")
        if found and found in self.pkg.parts:
            return found
        for name in self.pkg.parts:
            if re.match(r"ppt/notesMasters/notesMaster\d+\.xml$", name):
                return name
        return None

    def choose_layout(self, value):
        if isinstance(value, int) and not isinstance(value, bool):
            index = value
        elif isinstance(value, str) and value.strip().isdigit():
            index = int(value)
        else:
            wanted = str(value).strip().lower()
            for layout in self.layouts:
                if (layout["name"] or "").strip().lower() == wanted:
                    return layout
            raise ValueError(f"template layout not found: {value}")
        if not 0 <= index < len(self.layouts):
            raise ValueError(f"layout index out of range: {value}")
        return self.layouts[index]

    def slide_parts(self):
        rels = {r["Id"]: r for r in self.pkg.rels("ppt/presentation.xml")}
        out = []
        for m in re.finditer(r'<p:sldId\b([^>]*)/>', self.pres):
            rid = re.search(r'r:id="([^"]+)"', m.group(1)).group(1)
            target = Package.resolve("ppt/presentation.xml", rels[rid]["Target"]) if rid in rels else None
            out.append(target)
        return out

    def layout_of_slide(self, slide_part):
        target = self.pkg.rel_target(slide_part, OFFICE_REL + "slideLayout")
        if not target or target not in self.pkg.parts:
            return None
        for layout in self.layouts:
            if layout["part"] == target:
                return layout
        csld = ET.fromstring(self.pkg.parts[target]).find(qn("p", "cSld"))
        return {"part": target, "name": csld.get("name") if csld is not None else Path(target).stem,
                "placeholders": part_placeholders(self.pkg.parts[target])}

    def find_placeholder(self, layout, kind, allow_subtitle=False):
        """allow_subtitle: title slides may use the subTitle placeholder as body (create_deck.set_body)."""
        wanted = TITLE_PH_TYPES if kind == "title" else BODY_PH_TYPES | ({"subTitle"} if allow_subtitle else set())
        for ph in layout["placeholders"]:
            if ph["type"] in wanted and (kind == "title" or ph["idx"] in ("0", "1")):
                return ph
        return None

    def placeholder_box(self, layout, kind, allow_subtitle=False):
        """Inherited geometry (EMU tuple x,y,cx,cy) of the layout's title/body placeholder (master fallback)."""
        ph = self.find_placeholder(layout, kind, allow_subtitle)
        if ph is None:
            return None
        return ph["box"] or self.master_boxes.get(ph_key(ph))


# --------------------------------------------------------------------------- fit estimation (mirrors create_deck)
def fit_record(items, box, style, allow_shrink=True):
    """items: paragraph dicts (font sizes mutated on shrink). box: EMU tuple or None."""
    record = {}
    if box is None or not box[2] or not box[3] or not any(str(i.get("text", "")).strip() for i in items):
        return record

    def collect():
        return [{"text": i.get("text", ""), "font_size": i.get("font_size") or 18.0,
                 "space_after": i.get("space_after") if i.get("space_after") is not None else 0} for i in items]

    box_w, box_h = deck_metrics.emu_to_pt(box[2]), deck_metrics.emu_to_pt(box[3])
    fit = deck_metrics.estimate_fit(collect(), box_w, box_h)
    record["fit_estimate"] = fit
    if fit["fit_ratio"] <= 1.0:
        return record
    if not allow_shrink:
        record["overflow_risk"] = f"estimated text height {fit['fit_ratio']}x box; shorten or resize"
        return record
    min_size = float(style.get("min_font_size", 12))
    factor = 1.0 / fit["fit_ratio"]
    shrunk = False
    for item in items:
        if item.get("font_size"):
            new_size = max(min_size, round(float(item["font_size"]) * factor, 1))
            if new_size < float(item["font_size"]):
                item["font_size"] = new_size
                shrunk = True
    if shrunk:
        fit2 = deck_metrics.estimate_fit(collect(), box_w, box_h)
        record["fit_adjusted"] = {"by": "font_shrink", "result_ratio": fit2["fit_ratio"]}
        if fit2["fit_ratio"] > 1.05:
            record["overflow_risk"] = "text likely exceeds box after min-font floor; shorten text or split slide"
    else:
        record["overflow_risk"] = "text likely exceeds box; already at min font size"
    return record


# --------------------------------------------------------------------------- slide composition
class SlideBuild:
    """What goes on one slide; shared by create and adapt modes."""

    def __init__(self, template, spec, style, index, mode, slide_part, layout, native_body, issues=None):
        self.t, self.spec, self.style, self.index, self.mode = template, spec, style, index, mode
        self.slide_part, self.layout, self.native_body = slide_part, layout, native_body
        self.issues = issues if issues is not None else []
        self.placeholders_used, self.fit_records = [], []
        self.pending, self.source_items, self.notes = [], None, ""
        self.title_items = self.body_items = None
        self.body_box = box_emu(spec["body_box"]) if spec.get("body_box") else None

    def _font(self, item, spec, key_size, key_color=None):
        return {"font_size": item.get("font_size", spec.get(key_size, self.style.get(key_size))),
                "font_family": item.get("font_family", spec.get("font_family", self.style.get("font_family"))),
                "color": item.get("color", spec.get(key_color, self.style.get(key_color))) if key_color else item.get("color")}

    def _body_items(self, body, spec):
        items = []
        for raw in body:
            item = {"text": raw} if isinstance(raw, str) else dict(raw)
            entry = {"text": item.get("text", ""), "lvl": int(item.get("level", 0)),
                     "space_after": item.get("space_after", self.style.get("body_space_after", 8)),
                     "bullet": None if self.native_body else bool(item.get("bullet", True)),
                     "bold": item.get("bold"), "italic": item.get("italic")}
            entry.update(self._font(item, spec, "body_font_size", "body_color"))
            items.append(entry)
        return items

    def _text_items(self, element):
        items = []
        for raw in element.get("paragraphs", [element.get("text", "")]):
            item = {"text": raw} if isinstance(raw, str) else dict(raw)
            align = {"left": "l", "center": "ctr", "right": "r"}.get(item.get("align", element.get("align", "left")), "l")
            entry = {"text": item.get("text", ""), "lvl": int(item.get("level", 0)), "algn": align,
                     "space_after": item.get("space_after"), "bullet": bool(item.get("bullet", False)),
                     "bold": item.get("bold", element.get("bold")), "italic": item.get("italic", element.get("italic"))}
            entry.update(self._font(item, element, "body_font_size", "body_color"))
            items.append(entry)
        return items

    def compose(self, base):
        spec, style = self.spec, self.style
        if spec.get("title"):
            self.title_items = [dict({"text": spec["title"], "lvl": 0, "space_after": None, "bold": None, "italic": None},
                                     **self._font({}, spec, "title_font_size"))]
            self.title_items[0]["color"] = style.get("title_color")
            rec = {"element": "title"}
            rec.update(fit_record(self.title_items, self.t.placeholder_box(self.layout, "title"), style, allow_shrink=False))
            self.fit_records.append(rec)
        if spec.get("body") is not None:
            self.body_items = self._body_items(spec["body"], spec)
            box = self.body_box or (self.t.placeholder_box(self.layout, "body", spec.get("kind") == "title" or spec.get("use_subtitle"))
                                    if self.native_body else (0, 0, emu(12.0), emu(5.2)))
            rec = {"element": "body"}
            rec.update(fit_record(self.body_items, box, style))
            self.fit_records.append(rec)
        for element in spec.get("elements", []):
            kind = element.get("type")
            if kind == "text":
                items = self._text_items(element)
                rec = {"element": element.get("name", "Text")}
                rec.update(fit_record(items, (0, 0, emu(element["w"]), emu(element["h"])), style))
                self.fit_records.append(rec)
                self.pending.append(("text", {"name": element.get("name", "Text"), "x": element["x"], "y": element["y"],
                                              "w": element["w"], "h": element["h"], "items": items,
                                              "alt_text": element.get("alt_text")}))
            elif kind == "image":
                path = str(resolve(element["path"], base))
                if not Path(path).is_file():       # same fallback as create_deck.add_image
                    self.issues.append({"code": "FIGURE_SOURCE_MISSING", "severity": "limitation", "slide": self.index,
                                        "detail": path, "disposition": "labelled native placeholder box instead of a broken picture"})
                    self.pending.append(("text", {
                        "name": "FigureMissing", "x": element["x"], "y": element["y"], "w": element["w"], "h": element["h"],
                        "alt_text": None,
                        "items": [{"text": f"[{element.get('ref', 'Figure')}: source image unavailable — {Path(path).name}]",
                                   "font_size": self.style.get("caption_font_size", 12), "font_family": None,
                                   "color": self.style.get("source_color", "595959"), "bold": None, "italic": None,
                                   "lvl": 0, "space_after": None, "algn": "l"}]}))
                    continue
                iw, ih = imgmeta.image_size(path)
                box_ratio, image_ratio = element["w"] / element["h"], iw / ih
                if image_ratio >= box_ratio:      # same contain-fit as create_deck.add_image
                    w, h = element["w"], element["w"] / image_ratio
                else:
                    h, w = element["h"], element["h"] * image_ratio
                self.pending.append(("image", {"name": element.get("name", "EvidenceFigure"), "path": path,
                                               "x": element["x"] + (element["w"] - w) / 2,
                                               "y": element["y"] + (element["h"] - h) / 2, "w": w, "h": h,
                                               "descr": element.get("alt_text", element.get("ref", "paper figure"))}))
            elif kind == "table":
                rows = element["rows"]
                if not rows or not all(len(r) == len(rows[0]) for r in rows):
                    raise ValueError("table rows must be rectangular and non-empty")
                self.pending.append(("table", {"name": element.get("name", "EvidenceTable"), "x": element["x"], "y": element["y"],
                                               "w": element["w"], "h": element["h"], "rows": rows,
                                               "font_size": element.get("font_size", 13)}))
            else:
                raise ValueError(f"unsupported element type {kind}")
        if spec.get("show_source_note", True):
            evidence = spec.get("evidence", [])
            if evidence:
                labels = []
                for e in evidence:
                    label = Path(e["source"]).name
                    locator = f"p.{e['page']}" if e.get("page") else e.get("section", "source")
                    ref = f" {e['ref']}" if e.get("ref") else ""
                    labels.append(f"{label} {locator}{ref}")
                self.source_items = [{"text": "Sources: " + " | ".join(labels), "font_size": 8.5, "font_family": None,
                                      "color": "5A6B7B", "bold": None, "italic": None, "lvl": 0, "space_after": None,
                                      "algn": None}]
        notes = spec.get("notes", {}) or {}
        self.notes = "\n".join([f"Speaker: {notes.get('speaker', '')}", f"Transition: {notes.get('transition', '')}",
                                f"Q&A: {notes.get('qa', '')}"])
        return self


# --------------------------------------------------------------------------- string surgery (adapt mode)
def _sp_spans(xml):
    return [(m.start(), m.end()) for m in re.finditer(r"<p:sp>.*?</p:sp>", xml, re.S)]


def _sp_ph(sp_xml):
    m = re.search(r"<p:ph([^>]*)/>", sp_xml)
    if not m:
        return None
    attrs = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
    return {"type": attrs.get("type"), "idx": attrs.get("idx", "0")}


def _first_block(paragraph, tag):
    m = re.search(rf"<a:{tag}\b[^>]*/>", paragraph)
    if m:
        return m.group(0)
    m = re.search(rf"<a:{tag}\b[^>]*>.*?</a:{tag}>", paragraph, re.S)
    return m.group(0) if m else ""


def rebuild_txbody(sp_xml, items, keep_format=True):
    """Replace the paragraphs of a shape's txBody.  keep_format: reuse the first paragraph's pPr and the first
    run's rPr as templates (deck author's bullets/fonts stay); otherwise paragraphs carry their own formatting."""
    tb = re.search(r"<p:txBody>.*?</p:txBody>", sp_xml, re.S)
    if not tb:
        return sp_xml, False
    inner = tb.group(0)[len("<p:txBody>"):-len("</p:txBody>")]
    body_pr = re.search(r"<a:bodyPr\b[^>]*>.*?</a:bodyPr>|<a:bodyPr\b[^>]*/>", inner, re.S)
    lst = re.search(r"<a:lstStyle\b[^>]*>.*?</a:lstStyle>|<a:lstStyle\b[^>]*/>", inner, re.S)
    paragraphs = re.findall(r"<a:p>.*?</a:p>|<a:p/>", inner, re.S)
    new_paras = []
    if not keep_format:
        new_paras = [para_xml(i) for i in items]
    else:
        ppr_tpl, rpr_tpl = "", ""
        if paragraphs:
            ppr_tpl = _first_block(paragraphs[0], "pPr")
            r = re.search(r"<a:r>(<a:rPr\b[^>]*>.*?</a:rPr>|<a:rPr\b[^>]*/>)", paragraphs[0], re.S)
            if r:
                rpr_tpl = r.group(1)
            else:
                rpr_tpl = _first_block(paragraphs[0], "endParaRPr").replace("<a:endParaRPr", "<a:rPr").replace(
                    "</a:endParaRPr>", "</a:rPr>")
        for item in items:
            text, ppr = str(item.get("text", "")), ppr_tpl
            if item.get("lvl") and ppr:
                if ppr.endswith("/>"):
                    ppr = ppr[:-2] + f' lvl="{int(item["lvl"])}"/>'
                else:
                    ppr = ppr.replace("<a:pPr", f'<a:pPr lvl="{int(item["lvl"])}"', 1)
            if text == "":
                end = rpr_tpl.replace("<a:rPr", "<a:endParaRPr", 1) if rpr_tpl else '<a:endParaRPr lang="en-US"/>'
                new_paras.append(f"<a:p>{ppr}{end}</a:p>")
            else:
                new_paras.append(f"<a:p>{ppr}{run_xml(text, rpr_tpl)}</a:p>")
    head = (body_pr.group(0) if body_pr else "<a:bodyPr/>") + (lst.group(0) if lst else "<a:lstStyle/>")
    return sp_xml[:tb.start()] + "<p:txBody>" + head + "".join(new_paras) + "</p:txBody>" + sp_xml[tb.end():], True


def replace_placeholder_text(xml, kind, items, any_idx=False, allow_subtitle=False):
    """Rewrite the title/body placeholder of a slide/notes XML (string surgery; the rest stays byte-identical)."""
    span = find_placeholder_span(xml, kind, any_idx=any_idx, allow_subtitle=allow_subtitle, last=True)
    if span is None:
        return xml, False
    new_sp, ok = rebuild_txbody(xml[span[0]:span[1]], items)
    if ok:
        return xml[:span[0]] + new_sp + xml[span[1]:], True
    return xml, False


def find_placeholder_span(xml, kind, any_idx=False, allow_subtitle=False, last=False):
    """(start, end) of the title/body placeholder <p:sp> inside a slide XML, or None.
    allow_subtitle: title slides may use the subTitle placeholder as body (create_deck.set_body).
    last: scan from the end (text replacement keeps the original last-match behaviour)."""
    wanted = TITLE_PH_TYPES if kind == "title" else BODY_PH_TYPES | ({"subTitle"} if allow_subtitle else set())
    spans = _sp_spans(xml)
    for start, end in (reversed(spans) if last else spans):
        ph = _sp_ph(xml[start:end])
        if ph and ph["type"] in wanted and (kind == "title" or any_idx or ph["idx"] in ("0", "1")):
            return start, end
    return None


def has_placeholder(xml, kind, allow_subtitle=False):
    return find_placeholder_span(xml, kind, allow_subtitle=allow_subtitle) is not None


_SPPR_RE = re.compile(r"<p:spPr\b[^>]*/>|<p:spPr\b[^>]*>.*?</p:spPr>", re.S)
_XFRM_RE = re.compile(r'<a:off x="(-?\d+)" y="(-?\d+)"/>\s*<a:ext cx="(\d+)" cy="(\d+)"/>')


def set_placeholder_xfrm(xml, kind, box):
    """Give the title/body placeholder an explicit <a:xfrm> (EMU tuple); the rest stays byte-identical."""
    span = find_placeholder_span(xml, kind)
    if span is None:
        return xml, False
    sp_xml = xml[span[0]:span[1]]
    new_sp = _SPPR_RE.sub(lambda m: xfrm_spPr_xml(box), sp_xml, count=1)
    if new_sp == sp_xml:                       # no <p:spPr> at all: insert it where the schema puts it
        new_sp = sp_xml.replace("</p:nvSpPr>", "</p:nvSpPr>" + xfrm_spPr_xml(box), 1)
    return xml[:span[0]] + new_sp + xml[span[1]:], True


def placeholder_xfrm(xml, kind):
    """Explicit (x, y, cx, cy) EMU of the title/body placeholder on this slide, or None when inherited."""
    span = find_placeholder_span(xml, kind)
    if span is None:
        return None
    m = _XFRM_RE.search(xml[span[0]:span[1]])
    return tuple(int(v) for v in m.groups()) if m else None


def has_slide_number(xml):
    """True when the slide itself carries a slide-number field or placeholder."""
    return 'type="slidenum"' in xml or re.search(r'<p:ph\b[^>]*\btype="sldNum"', xml) is not None


def find_shape_by_name(xml, name):
    for start, end in _sp_spans(xml):
        if re.search(rf'<p:cNvPr\b[^>]*\bname="{re.escape(name)}"', xml[start:end]):
            return start, end
    return None


def insertion_point(xml):
    """Index inside <p:spTree> where new shapes go: before a trailing <p:extLst>, else before </p:spTree>."""
    close = xml.index("</p:spTree>")
    stripped = xml[:close].rstrip()
    if stripped.endswith("</p:extLst>"):
        depth = 0
        for m in reversed(list(re.finditer(r"<p:extLst\b[^>]*>|</p:extLst>", stripped))):
            depth += 1 if m.group(0).startswith("</") else -1
            if depth == 0:
                return m.start()
    return close


def next_shape_id(xml):
    ids = [int(x) for x in re.findall(r'<p:cNvPr\b[^>]*\bid="(\d+)"', xml)]
    return (max(ids) + 1) if ids else 2


def ensure_ns(xml):
    """Make sure the root element declares a, r and p (new shapes reference all three)."""
    m = re.search(r"<p:(sld|notes)\b([^>]*)>", xml)
    if not m:
        raise ValueError("slide root element not found")
    extra = "".join(f' xmlns:{k}="{v}"' for k, v in NS.items() if f"xmlns:{k}=" not in m.group(2))
    return xml if not extra else xml[:m.end(2)] + extra + xml[m.end(2):]


# --------------------------------------------------------------------------- notes / media
def notes_master_placeholders(pkg, notes_master):
    out = {"body": None, "sldImg": None, "sldNum": None}
    for ph in part_placeholders(pkg.parts[notes_master]):
        if ph["type"] in out and out[ph["type"]] is None:
            out[ph["type"]] = ph
    return out


def notes_slide_xml(notes_text, nm_ph):
    def empty(name, ph):
        return (f'<p:sp><p:nvSpPr><p:cNvPr id="{empty.n}" name="{name} {empty.n - 1}"/><p:cNvSpPr><a:spLocks noGrp="1"/>'
                f'</p:cNvSpPr><p:nvPr>{ph_attrs_xml(ph)}</p:nvPr></p:nvSpPr><p:spPr/></p:sp>')

    empty.n = 2
    shapes = []
    if nm_ph["sldImg"]:
        shapes.append(empty("Slide Image Placeholder", nm_ph["sldImg"]))
        empty.n += 1
    items = [{"text": line} for line in notes_text.split("\n")]
    body = nm_ph["body"] or {"type": "body", "idx": "1"}
    shapes.append(f'<p:sp><p:nvSpPr><p:cNvPr id="{empty.n}" name="Notes Placeholder {empty.n - 1}"/><p:cNvSpPr>'
                  f'<a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr>{ph_attrs_xml(body)}</p:nvPr></p:nvSpPr><p:spPr/>'
                  f'{txbody_xml("<a:bodyPr/>", items)}</p:sp>')
    empty.n += 1
    if nm_ph["sldNum"]:
        shapes.append(empty("Slide Number Placeholder", nm_ph["sldNum"]))
    tree = ('<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/>'
            '</a:xfrm></p:grpSpPr>') + "".join(shapes)
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n<p:notes {NS_DECL}><p:cSld><p:spTree>{tree}'
            '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>').encode("utf-8")


def next_numbered_part(pkg, pattern):
    nums = [int(m.group(1)) for n in pkg.parts for m in [pattern.match(n)] if m]
    return (max(nums) + 1) if nums else 1


def add_media(pkg, path):
    ext = Path(path).suffix.lstrip(".").lower()
    if ext not in IMAGE_CT:
        raise ValueError(f"unsupported image extension: {ext}")
    data = Path(path).read_bytes()
    for name, blob in pkg.parts.items():
        if _MEDIA_RE.match(name) and blob == data and name.endswith("." + ext):
            return name
    part = f"ppt/media/image{next_numbered_part(pkg, _MEDIA_RE)}.{ext}"
    pkg.parts[part] = data
    pkg.ensure_default(ext, IMAGE_CT[ext])
    return part


# --------------------------------------------------------------------------- rendering
class IdCounter:
    def __init__(self, start):
        self.n = start

    def __call__(self):
        self.n += 1
        return self.n


def render_pending(pkg, slide_part, build):
    """Render elements + SourceNote textbox; returns (xml strings, counts)."""
    out = []
    counts = {"textboxes_added": 0, "pictures": 0, "tables": 0}
    for kind, data in build.pending:
        shape_id = build.next_id()
        if kind == "text":
            out.append(textbox_sp_xml(shape_id, data["name"], data["x"], data["y"], data["w"], data["h"],
                                      data["items"], data["alt_text"]))
            counts["textboxes_added"] += 1
        elif kind == "image":
            media = add_media(pkg, data["path"])
            rid = pkg.add_rel(slide_part, OFFICE_REL + "image", posixpath.relpath(media, posixpath.dirname(slide_part)))
            out.append(pic_sp_xml(shape_id, data["name"], data["descr"], data["x"], data["y"], data["w"], data["h"], rid))
            counts["pictures"] += 1
        else:
            out.append(table_gf_xml(shape_id, data["name"], data["x"], data["y"], data["w"], data["h"], data["rows"],
                                    lambda ri: rpr_xml(data["font_size"], build.style.get("font_family"),
                                                       build.style.get("body_color"), bold=(ri == 0))))
            counts["tables"] += 1
    return out, counts


def source_note_xml(build):
    return textbox_sp_xml(build.next_id(), "SourceNote", 0.5, build.t.slide_h / EMU_PER_INCH - 0.34,
                          build.t.slide_w / EMU_PER_INCH - 1.0, 0.22, build.source_items, body_pr=AUTOFIT_BODY_PR)


def slide_number_xml(build):
    """Right-aligned native slidenum field (GUID-format id; PowerPoint rejects other ids)."""
    w, h = build.t.slide_w / EMU_PER_INCH, build.t.slide_h / EMU_PER_INCH
    fid = "{51ADE%03X-0000-4000-8000-C0DE0000%04X}" % (build.index & 0xFFF, build.index)
    color = attr(str(build.style.get("source_color", "595959")).replace("#", "").upper())
    para = (f'<a:p><a:pPr algn="r"/><a:fld id="{fid}" type="slidenum"><a:rPr lang="en-US" sz="900">'
            f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill></a:rPr><a:t>{build.index}</a:t></a:fld></a:p>')
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{build.next_id()}" name="SlideNumber"/><p:cNvSpPr txBox="1"/><p:nvPr/>'
            f'</p:nvSpPr><p:spPr><a:xfrm><a:off x="{emu(w - 1.35)}" y="{emu(h - 0.42)}"/>'
            f'<a:ext cx="{emu(1.0)}" cy="{emu(0.3)}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
            f'<a:noFill/></p:spPr><p:txBody>{TEXTBOX_BODY_PR}<a:lstStyle/>{para}</p:txBody></p:sp>')


def create_slide(pkg, template, build, layout, slide_part):
    """Build a brand-new slide part from the layout (placeholders inherit geometry from the layout)."""
    build.next_id = IdCounter(1)
    pkg.add_rel(slide_part, OFFICE_REL + "slideLayout", posixpath.relpath(layout["part"], "ppt/slides"))
    shapes = ['<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>']
    for ph in layout["placeholders"]:
        if ph["type"] in FOOTER_PH_TYPES:
            continue
        allow_sub = bool(build.spec.get("kind") == "title" or build.spec.get("use_subtitle"))
        kind = "title" if ph["type"] in TITLE_PH_TYPES else (
            "body" if ph["idx"] in ("0", "1") and (is_body_ph(ph) or (allow_sub and ph["type"] == "subTitle")) else None)
        items = build.title_items if kind == "title" else (build.body_items if kind == "body" else None)
        if items is not None and kind not in build.placeholders_used:
            build.placeholders_used.append(kind)
        elif items is not None:          # second body slot of a two-content layout stays empty
            items = None
        shapes.append(placeholder_sp_xml(build.next_id(), ph["name"] or f"Placeholder {build.next_id.n + 1}", ph,
                                         PLACEHOLDER_BODY_PR if items is not None else "<a:bodyPr/>", items,
                                          build.body_box if (kind == "body" and items is not None) else None))
    counts = {"textboxes_added": 0, "pictures": 0, "tables": 0}
    if build.title_items is not None and "title" not in build.placeholders_used:
        shapes.append(textbox_sp_xml(build.next_id(), "Title", 0.55, 0.35, 12.2, 0.8, build.title_items))
        build.placeholders_used.append("title(textbox)")
        counts["textboxes_added"] += 1
    if build.body_items is not None and "body" not in build.placeholders_used:
        bb = build.spec.get("body_box") or {"x": 0.65, "y": 1.45, "w": 12.0, "h": 5.2}
        shapes.append(textbox_sp_xml(build.next_id(), "Body", bb["x"], bb["y"], bb["w"], bb["h"], build.body_items))
        build.placeholders_used.append("body(textbox)")
        counts["textboxes_added"] += 1
        build.issues.append({"code": "PLACEHOLDER_MISSING", "severity": "info", "slide": build.index,
                             "detail": "layout has no body/subtitle placeholder; native textbox added inside the layout content region",
                             "disposition": "textbox positioned inside the content region; master/layout untouched"})
    extra, c2 = render_pending(pkg, slide_part, build)
    shapes.extend(extra)
    for k in c2:
        counts[k] += c2[k]
    if build.source_items:
        shapes.append(source_note_xml(build))
        counts["textboxes_added"] += 1
    if build.style.get("add_slide_numbers", True) and build.index > 1:   # footer placeholders are never copied here
        shapes.append(slide_number_xml(build))
        counts["textboxes_added"] += 1
    xml = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n<p:sld {NS_DECL}><p:cSld><p:spTree>'
           + "".join(shapes) + '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')
    pkg.parts[slide_part] = xml.encode("utf-8")
    pkg.ensure_override(slide_part, PML_CT + "slide+xml")
    return counts


def adapt_slide(pkg, template, build, slide_part):
    """Edit an existing slide in place: rewrite title/body placeholders, append new shapes."""
    xml = pkg.parts[slide_part].decode("utf-8")
    counts = {"textboxes_added": 0, "pictures": 0, "tables": 0}
    title_ok = body_ok = True
    if build.title_items is not None:
        xml, title_ok = replace_placeholder_text(xml, "title", build.title_items)
        build.placeholders_used.append("title" if title_ok else "title(textbox)")
    if build.body_items is not None:
        allow_sub = bool(build.spec.get("kind") == "title" or build.spec.get("use_subtitle"))
        xml, body_ok = replace_placeholder_text(xml, "body", build.body_items, allow_subtitle=allow_sub)
        build.placeholders_used.append("body" if body_ok else "body(textbox)")
        if body_ok and build.body_box is not None:
            xml, _ = set_placeholder_xfrm(xml, "body", build.body_box)     # planned body_box (place_shape)
        elif body_ok and not build.spec.get("body_box"):                   # BODY_BOX_AUTO, as in create_deck adapt mode
            els = [el for el in build.spec.get("elements", []) if el.get("type") in ("image", "table")]
            cur = placeholder_xfrm(xml, "body") or template.placeholder_box(build.layout, "body")
            if els and cur:
                left, top, width = cur[0] / EMU_PER_INCH, cur[1] / EMU_PER_INCH, cur[2] / EMU_PER_INCH
                el_x = min(el["x"] for el in els)
                if el_x - left > 2.0:
                    new_w = round(el_x - 0.25 - left, 3)
                    if new_w < width:
                        xml, _ = set_placeholder_xfrm(xml, "body", (emu(left), emu(top), emu(new_w), cur[3]))
                        build.issues.append({"code": "BODY_BOX_AUTO", "severity": "info", "slide": build.index,
                                             "detail": f"body placeholder narrowed to {new_w}in to make room for new elements",
                                             "disposition": "placeholder kept; geometry adjusted on the slide only"})
    source_exists = False
    if build.source_items:
        span = find_shape_by_name(xml, "SourceNote")
        if span:
            new_sp, _ = rebuild_txbody(xml[span[0]:span[1]], build.source_items, keep_format=False)
            xml = xml[:span[0]] + new_sp + xml[span[1]:]
            source_exists = True
    xml = ensure_ns(xml)
    build.next_id = IdCounter(next_shape_id(xml) - 1)
    appended = []
    if build.title_items is not None and not title_ok:
        appended.append(textbox_sp_xml(build.next_id(), "Title", 0.55, 0.35, 12.2, 0.8, build.title_items))
        counts["textboxes_added"] += 1
    if build.body_items is not None and not body_ok:
        bb = build.spec.get("body_box") or {"x": 0.65, "y": 1.45, "w": 12.0, "h": 5.2}
        appended.append(textbox_sp_xml(build.next_id(), "Body", bb["x"], bb["y"], bb["w"], bb["h"], build.body_items))
        counts["textboxes_added"] += 1
        build.issues.append({"code": "PLACEHOLDER_MISSING", "severity": "info", "slide": build.index,
                             "detail": "layout has no body/subtitle placeholder; native textbox added inside the layout content region",
                             "disposition": "textbox positioned inside the content region; master/layout untouched"})
    extra, c2 = render_pending(pkg, slide_part, build)
    appended.extend(extra)
    for k in c2:
        counts[k] += c2[k]
    if build.source_items and not source_exists:
        appended.append(source_note_xml(build))
        counts["textboxes_added"] += 1
    if build.style.get("add_slide_numbers", True) and build.index > 1 and not has_slide_number(pkg.parts[slide_part].decode("utf-8")):
        appended.append(slide_number_xml(build))
        counts["textboxes_added"] += 1
    if appended:
        pos = insertion_point(xml)
        xml = xml[:pos] + "".join(appended) + xml[pos:]
    pkg.parts[slide_part] = xml.encode("utf-8")
    return counts


def set_slide_notes(pkg, template, slide_part, notes_text):
    """Create or update the notes slide of a slide. Returns the notes part name or None."""
    if template.notes_master is None:
        return None
    notes_part = pkg.rel_target(slide_part, OFFICE_REL + "notesSlide")
    if notes_part and notes_part in pkg.parts:
        xml = pkg.parts[notes_part].decode("utf-8")
        xml, _ = replace_placeholder_text(xml, "body", [{"text": line} for line in notes_text.split("\n")], any_idx=True)
        pkg.parts[notes_part] = xml.encode("utf-8")
        return notes_part
    nm_ph = notes_master_placeholders(pkg, template.notes_master)
    notes_part = f"ppt/notesSlides/notesSlide{next_numbered_part(pkg, _NOTES_PART_RE)}.xml"
    pkg.parts[notes_part] = notes_slide_xml(notes_text, nm_ph)
    pkg.ensure_override(notes_part, PML_CT + "notesSlide+xml")
    pkg.set_rels(notes_part, [
        {"Id": "rId1", "Type": OFFICE_REL + "notesMaster", "Target": posixpath.relpath(template.notes_master, "ppt/notesSlides"), "TargetMode": None},
        {"Id": "rId2", "Type": OFFICE_REL + "slide", "Target": posixpath.relpath(slide_part, "ppt/notesSlides"), "TargetMode": None},
    ])
    pkg.add_rel(slide_part, OFFICE_REL + "notesSlide", posixpath.relpath(notes_part, posixpath.dirname(slide_part)))
    return notes_part


def ensure_notes_master_listed(pkg, template):
    """presentation.xml must reference the notes master in <p:notesMasterIdLst> for notes to render."""
    pres = pkg.parts["ppt/presentation.xml"].decode("utf-8")
    m = re.search(r"<p:notesMasterIdLst>(.*?)</p:notesMasterIdLst>", pres, re.S)
    if m and "<p:notesMasterId" in m.group(1):
        return
    rid = pkg.add_rel("ppt/presentation.xml", OFFICE_REL + "notesMaster", posixpath.relpath(template.notes_master, "ppt"))
    block = f'<p:notesMasterIdLst><p:notesMasterId r:id="{rid}"/></p:notesMasterIdLst>'
    if m:
        pres = pres[:m.start()] + block + pres[m.end():]
    else:
        anchor = re.search(r"<p:sldIdLst\b[^>]*>|<p:sldSz\b", pres)
        pos = anchor.start() if anchor else pres.index("</p:sldMasterIdLst>") + len("</p:sldMasterIdLst>")
        pres = pres[:pos] + block + pres[pos:]
    pkg.parts["ppt/presentation.xml"] = pres.encode("utf-8")


def remove_all_slides(pkg):
    """CREATE mode: drop every slide part, its sldId entry, relationship and content-type override."""
    for name in list(pkg.parts):
        if name.startswith("ppt/slides/"):
            pkg.remove(name)
    pres = pkg.parts["ppt/presentation.xml"].decode("utf-8")
    rels = pkg.rels("ppt/presentation.xml")
    used = {re.search(r'r:id="([^"]+)"', m.group(0)).group(1) for m in re.finditer(r"<p:sldId\b[^>]*/>", pres)}
    pkg.set_rels("ppt/presentation.xml", [r for r in rels if r["Id"] not in used])
    pres = re.sub(r"<p:sldIdLst\b[^>]*/>|<p:sldIdLst\b[^>]*>.*?</p:sldIdLst>", "", pres, flags=re.S)
    pkg.parts["ppt/presentation.xml"] = pres.encode("utf-8")
    pkg.garbage_collect()


_SLDIDLIST_RE = re.compile(r"<p:sldIdLst\b[^>]*/>|<p:sldIdLst\b[^>]*>")


def add_slide_id(pkg, index, slide_part):
    """Register a new slide part: presentation.xml.rels relationship + <p:sldId> entry (id >= 256).
    An existing <p:sldIdLst> (paired, self-closing or with attributes) is reused, never duplicated."""
    rid = pkg.add_rel("ppt/presentation.xml", OFFICE_REL + "slide", posixpath.relpath(slide_part, "ppt"))
    pres = pkg.parts["ppt/presentation.xml"].decode("utf-8")
    used = {int(x) for x in re.findall(r'<p:sldId\b[^>]*\bid="(\d+)"', pres)}
    sid = 256 + index
    while sid in used:
        sid += 1
    entry = f'<p:sldId id="{sid}" r:id="{rid}"/>'
    existing = _SLDIDLIST_RE.search(pres)
    if existing:
        tag = existing.group(0)
        if tag.endswith("/>"):                                   # <p:sldIdLst/> or <p:sldIdLst attr=".."/>
            pres = pres[:existing.start()] + tag[:-2] + ">" + entry + "</p:sldIdLst>" + pres[existing.end():]
        else:                                                      # append: sldIdLst order is the slide order
            pres = pres.replace("</p:sldIdLst>", entry + "</p:sldIdLst>", 1)
    else:
        anchor = re.search(r"<p:sldSz\b", pres)
        pos = anchor.start() if anchor else pres.index("</p:sldMasterIdLst>") + len("</p:sldMasterIdLst>")
        pres = pres[:pos] + "<p:sldIdLst>" + entry + "</p:sldIdLst>" + pres[pos:]
    pkg.parts["ppt/presentation.xml"] = pres.encode("utf-8")
    return rid


def update_app_xml(pkg, slide_count, notes_count):
    """docProps/app.xml: keep <Slides>/<Notes> truthful; drop stale HeadingPairs/TitlesOfParts counts."""
    name = "docProps/app.xml"
    if name not in pkg.parts:
        return
    xml = pkg.parts[name].decode("utf-8")
    xml = re.sub(r"<Slides>\d+</Slides>", f"<Slides>{slide_count}</Slides>", xml)
    xml = re.sub(r"<Notes>\d+</Notes>", f"<Notes>{notes_count}</Notes>", xml)
    hp = re.search(r"<HeadingPairs>.*?</HeadingPairs>", xml, re.S)
    titles = re.search(r"<TitlesOfParts>.*?</TitlesOfParts>", xml, re.S)
    if hp and titles:
        counts = [int(c) for c in re.findall(r"<vt:i4>(\d+)</vt:i4>", hp.group(0))]
        size = re.search(r'<vt:vector size="(\d+)"', titles.group(0))
        slide_titles = re.search(r"<vt:lpstr>Slide Titles</vt:lpstr></vt:variant><vt:variant><vt:i4>(\d+)</vt:i4>", hp.group(0))
        inconsistent = (size is None or sum(counts) != int(size.group(1)) or len(counts) * 2 != len(re.findall(r"<vt:variant>", hp.group(0)))
                        or (slide_titles is not None and int(slide_titles.group(1)) != slide_count))
        if inconsistent:
            xml = xml.replace(hp.group(0), "").replace(titles.group(0), "")
    pkg.parts[name] = xml.encode("utf-8")


def compare_parts(source_deck, pptx_path):
    with zipfile.ZipFile(source_deck) as z:
        before = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
    with zipfile.ZipFile(pptx_path) as z:
        after = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
    groups = {"master": r"ppt/slideMasters/.*\.xml$", "layout": r"ppt/slideLayouts/slideLayout\d+\.xml$",
              "theme": r"ppt/theme/theme\d+\.xml$"}
    unchanged, flags = [], {}
    for key, pattern in groups.items():
        names = [n for n in before if re.match(pattern, n)]
        same = [n for n in names if after.get(n) == before[n]]
        unchanged += same
        flags[f"{key}_parts_unchanged"] = bool(names) and len(same) == len(names)
    return unchanged, flags


# --------------------------------------------------------------------------- main build
def build(plan_path, outdir):
    plan_path = Path(plan_path).resolve()
    outdir = Path(outdir).resolve()
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))
        if not plan.get("case_id") or not plan.get("slides"):
            raise ValueError("plan requires case_id and slides")
        mode = plan.get("mode", "create")
        adapt = mode == "adapt"
        source_key = "starting_deck" if adapt else "template"
        if source_key not in plan:
            raise ValueError(f"{mode} mode requires {source_key}")
        source_deck = resolve(plan[source_key], plan_path.parent)
        pkg = Package(source_deck)
        if "ppt/presentation.xml" not in pkg.parts:
            raise ValueError(f"not a PPTX package: {source_deck}")
        template = Template(pkg)
        constraints = plan.get("slide_count", {})
        exact = constraints.get("exact")
        if exact is not None and len(plan["slides"]) != exact:
            raise ValueError(f"plan has {len(plan['slides'])} slides, exact requirement is {exact}")
        existing = template.slide_parts()
        if adapt:
            if len(existing) != len(plan["slides"]) or any(p is None for p in existing):
                raise ValueError("adapt mode requires one plan entry per existing slide")
            slide_parts = existing
        else:
            if "min" in constraints and len(plan["slides"]) < constraints["min"]:
                raise ValueError("slide count below minimum")
            if "max" in constraints and len(plan["slides"]) > constraints["max"]:
                raise ValueError("slide count above maximum")
            remove_all_slides(pkg)
            template = Template(pkg)
            slide_parts = [f"ppt/slides/slide{i}.xml" for i in range(1, len(plan["slides"]) + 1)]
        style = plan.get("style", {})
        notes_in_pptx = template.notes_master is not None
        if notes_in_pptx:
            ensure_notes_master_listed(pkg, template)

        evidence_records, notes_lines, change_records, check_slides, issues = [], ["# Speaker notes", ""], [], [], []
        for index, spec in enumerate(plan["slides"], 1):
            slide_part = slide_parts[index - 1]
            if adapt:
                layout = template.layout_of_slide(slide_part)
                if layout is None:
                    raise ValueError(f"slide {index} has no slide layout relationship")
                native_body = has_placeholder(pkg.parts[slide_part].decode("utf-8"), "body",
                                             spec.get("kind") == "title" or spec.get("use_subtitle"))
            else:
                wanted = spec.get("layout", 1)
                try:
                    layout = template.choose_layout(wanted)
                except ValueError:                      # same fallback + LAYOUT_MISSING record as create_deck
                    fallback = (plan.get("_roles") or {}).get("content", 1)
                    layout = template.choose_layout(fallback)
                    issues.append({"code": "LAYOUT_MISSING", "severity": "limitation", "slide": index,
                                   "detail": f"layout {wanted!r} not in template",
                                   "disposition": f"fell back to layout {fallback} ({layout['name']}); logged, not silent"})
                native_body = template.find_placeholder(layout, "body", spec.get("kind") == "title" or spec.get("use_subtitle")) is not None
            layout_name = layout["name"]
            sb = SlideBuild(template, spec, style, index, mode, slide_part, layout, native_body, issues).compose(plan_path.parent)
            for rec in sb.fit_records:
                if rec.get("overflow_risk"):
                    issues.append({"code": "TEXT_OVERFLOW", "severity": "limitation", "slide": index, "element": rec["element"],
                                   "detail": rec["overflow_risk"],
                                   "disposition": ("title not auto-shrunk; shorten the title or allow two lines" if rec["element"] == "title"
                                                   else "font shrunk to min_font_size; text still needs shortening or a split")})
            wants_number = bool(style.get("add_slide_numbers", True)) and index > 1 and not has_slide_number(
                pkg.parts[slide_part].decode("utf-8")) if adapt else False
            untouched = (adapt and sb.title_items is None and sb.body_items is None and not sb.pending
                         and not sb.source_items and not spec.get("notes") and not wants_number)
            if untouched:                     # adapt: a slide the plan does not mention stays byte-identical
                counts = {"textboxes_added": 0, "pictures": 0, "tables": 0}
            else:
                counts = adapt_slide(pkg, template, sb, slide_part) if adapt else create_slide(pkg, template, sb, layout, slide_part)
            if sb.notes and (not adapt or spec.get("notes")):   # adapt never wipes an author's notes with an empty skeleton
                set_slide_notes(pkg, template, slide_part, sb.notes)
            if not adapt:
                add_slide_id(pkg, index, slide_part)
            evidence_records.append({"slide": index, "slide_id": spec.get("id", f"slide_{index}"),
                                     "kind": spec.get("kind", "content"), "claim": spec.get("claim"),
                                     "title": spec.get("title"), "layout": layout_name,
                                     "evidence": spec.get("evidence", [])})
            notes_lines += [f"## Slide {index}: {spec.get('title', spec.get('id', ''))}", "", sb.notes, ""]
            change_records.append({"slide": index, "layout": layout_name, "mode": mode,
                                   "title_updated": bool(spec.get("title")), "body_updated": spec.get("body") is not None,
                                   "elements_added": len(spec.get("elements", [])), "notes_characters": len(sb.notes),
                                   "fit": [r for r in sb.fit_records if len(r) > 1]})
            check_slides.append({"slide": index, "layout": layout_name, "layout_part": layout["part"],
                                 "placeholders_used": list(sb.placeholders_used),
                                 "textboxes_added": counts["textboxes_added"], "pictures": counts["pictures"],
                                 "tables": counts["tables"]})

        # ---- outputs
        outdir.mkdir(parents=True, exist_ok=True)
        pptx_path = outdir / "presentation.pptx"
        update_app_xml(pkg, len(plan["slides"]), len(plan["slides"]) if notes_in_pptx else 0)
        pkg.write(pptx_path)
        limitations = [] if notes_in_pptx else [LIMIT_NO_NOTES_MASTER]
        (outdir / "speaker_notes.md").write_text("\n".join(notes_lines), encoding="utf-8")
        (outdir / "evidence_map.json").write_text(
            json.dumps({"case_id": plan["case_id"], "mode": mode, "slides": evidence_records}, ensure_ascii=False, indent=2), encoding="utf-8")
        resolved_plan = copy.deepcopy(plan)
        resolved_plan[source_key] = str(source_deck)
        for spec in resolved_plan["slides"]:
            for element in spec.get("elements", []):
                if element["type"] == "image":
                    element["path"] = str(resolve(element["path"], plan_path.parent))
            for evidence in spec.get("evidence", []):
                evidence["source"] = str(resolve(evidence["source"], plan_path.parent))
        (outdir / "deck_plan.json").write_text(json.dumps(resolved_plan, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "change_log.json").write_text(json.dumps(change_records, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "issues.json").write_text(
            json.dumps({"case_id": plan["case_id"], "builder": BUILDER, "issues": issues}, ensure_ascii=False, indent=2), encoding="utf-8")
        unchanged, flags = compare_parts(source_deck, pptx_path)
        template_check = {"builder": BUILDER, "template": str(source_deck), "template_sha256": sha256(source_deck),
                          "output_sha256": sha256(pptx_path), **flags, "unchanged_parts": sorted(unchanged),
                          "notes_master": template.notes_master, "notes_in_pptx": notes_in_pptx,
                          "limitations": limitations, "slides": check_slides}
        (outdir / "template_check.json").write_text(json.dumps(template_check, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest = {"case_id": plan["case_id"], "status": "success", "mode": mode, "source_deck": str(source_deck),
                    "source_deck_sha256": sha256(source_deck), "pptx": pptx_path.name, "pptx_sha256": sha256(pptx_path),
                    "slide_count": len(plan["slides"]), "slide_width_inches": template.slide_w / EMU_PER_INCH,
                    "slide_height_inches": template.slide_h / EMU_PER_INCH, "layouts": [x["layout"] for x in change_records],
                    "notes_present": notes_in_pptx, "evidence_slide_count": len(evidence_records),
                    "builder": BUILDER, "notes_in_pptx": notes_in_pptx, "limitations": limitations, "issues": len(issues)}
        (outdir / "deck_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (outdir / "run_log.json").write_text(
            json.dumps({"completed_utc": datetime.now(timezone.utc).isoformat(), "python": platform.python_version(),
                        "python_pptx": None, "plan": str(plan_path), "outdir": str(outdir), "status": "success", "issues": len(issues),
                        "builder": BUILDER}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK slides={len(plan['slides'])} mode={mode} pptx={pptx_path} issues={len(issues)}")
        return 0
    except Exception as exc:
        if os.environ.get("DECK_DEBUG") == "1":
            import traceback
            traceback.print_exc()
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def main():
    ap = argparse.ArgumentParser(description="stdlib-only fallback builder for deck plans")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    return build(args.plan, args.outdir)


if __name__ == "__main__":
    sys.exit(main())
