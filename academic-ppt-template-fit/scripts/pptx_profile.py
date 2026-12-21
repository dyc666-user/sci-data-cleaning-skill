#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pptx_profile.py — stdlib-only template adaptation layer.

Reads any PPTX (template or starting deck) directly from its OOXML zip and
returns the facts the planner, builder and verifier need:

* slide size, masters, layouts with placeholder signatures and inferred roles
  (title / section / content / two_content / blank / other);
* theme major/minor fonts and colour scheme;
* SHA-256 of every master/layout/theme part (to prove they are untouched);
* slides of an existing deck with shapes, placeholder types, geometry, text,
  font sizes, pictures, tables and notes — as a uniform structure.

It also lists fonts installed on the machine. No python-pptx needed.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
EMU_PER_INCH = 914400
TEMPLATE_PREFIXES = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")


def _q(prefix, tag):
    return f"{{{NS[prefix]}}}{tag}"


def _sub(parent, prefix, tag, **attrs):
    el = ET.SubElement(parent, _q(prefix, tag))
    for k, v in attrs.items():
        el.set(k, str(v))
    return el


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def rels_target(zf: zipfile.ZipFile, part: str, rid: str):
    """Resolve r:id of `part` (e.g. ppt/slides/slide1.xml) to a part path."""
    folder, name = part.rsplit("/", 1)
    rels_path = f"{folder}/_rels/{name}.rels"
    try:
        root = ET.fromstring(zf.read(rels_path))
    except KeyError:
        return None
    for rel in root.findall(_q("rel", "Relationship")):
        if rel.get("Id") == rid:
            return _normalise(folder, rel.get("Target"))
    return None


def rels_by_type(zf: zipfile.ZipFile, part: str, rel_type: str):
    """All (rid, target) relationships of `part` whose Type ends with rel_type."""
    folder, name = part.rsplit("/", 1)
    try:
        root = ET.fromstring(zf.read(f"{folder}/_rels/{name}.rels"))
    except KeyError:
        return []
    out = []
    for rel in root.findall(_q("rel", "Relationship")):
        if rel.get("Type", "").endswith(rel_type):
            out.append((rel.get("Id"), _normalise(folder, rel.get("Target"))))
    return out


def _normalise(folder: str, target: str):
    if target is None:
        return None
    if target.startswith("/"):
        return target[1:]
    parts = []
    for seg in (folder + "/" + target).split("/"):
        if seg == "..":
            if parts:
                parts.pop()
        elif seg not in ("", "."):
            parts.append(seg)
    return "/".join(parts)


def emu(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def inches(value_emu):
    return round(value_emu / EMU_PER_INCH, 3) if value_emu is not None else None


# ---------------------------------------------------------------- placeholders

PH_ROLES = {"ctrTitle": "title", "title": "title", "subTitle": "subtitle", "body": "body",
            "obj": "body", "dt": "date", "ftr": "footer", "sldNum": "slide_number"}


def _ph_info(sp, parent_tag):
    """Return (type, idx) of a placeholder shape/pic/graphicFrame element or None."""
    nv = None
    for tag in ("nvSpPr", "nvPicPr", "nvGraphicFramePr", "nvGrpSpPr"):
        nv = sp.find(_q("p", tag))
        if nv is not None:
            break
    if nv is None:
        return None
    nv_pr = nv.find(_q("p", "cNvPr"))
    ph = nv.find(_q("p", "nvPr"))
    if ph is None:
        return None
    ph_el = ph.find(_q("p", "ph"))
    if ph_el is None:
        return None
    return (ph_el.get("type") or ("body" if parent_tag == "sp" else "obj"), ph_el.get("idx"))


def _geometry(el):
    xfrm = None
    for path in ("p:spPr/a:xfrm", "p:grpSpPr/a:xfrm", "p:xfrm"):
        xfrm = el.find("/".join(_q(*p.split(":")) for p in path.split("/")))
        if xfrm is not None:
            break
    if xfrm is None:
        return None
    off, ext = xfrm.find(_q("a", "off")), xfrm.find(_q("a", "ext"))
    if off is None or ext is None:
        return None
    return {"x": emu(off.get("x")), "y": emu(off.get("y")), "w": emu(ext.get("cx")), "h": emu(ext.get("cy"))}


def _text_runs(txBody):
    """Paragraphs -> [{text, size, bold, font, runs}] using explicit rPr only."""
    paragraphs = []
    if txBody is None:
        return paragraphs
    for p in txBody.findall(_q("a", "p")):
        runs = []
        for child in p:
            if child.tag == _q("a", "r"):
                t = child.find(_q("a", "t"))
                rpr = child.find(_q("a", "rPr"))
                runs.append({"text": t.text or "" if t is not None else "",
                             "size": emu(rpr.get("sz"), None) / 100 if rpr is not None and rpr.get("sz") else None,
                             "bold": rpr is not None and rpr.get("b") == "1",
                             "font": (rpr.find(_q("a", "latin")).get("typeface")
                                      if rpr is not None and rpr.find(_q("a", "latin")) is not None else None)})
            elif child.tag == _q("a", "fld"):
                t = child.find(_q("a", "t"))
                runs.append({"text": t.text or "" if t is not None else "", "size": None, "bold": False,
                             "font": None, "field": child.get("type")})
        paragraphs.append({"text": "".join(r["text"] for r in runs), "runs": runs,
                           "level": emu((p.find(_q("a", "pPr")).get("lvl") if p.find(_q("a", "pPr")) is not None else None), 0) or 0})
    return paragraphs


def _shape_record(el, zf, part):
    tag = el.tag.split("}")[1]
    name_el = el.find(".//" + _q("p", "cNvPr"))
    rec = {"tag": tag, "name": name_el.get("name") if name_el is not None else tag,
           "geometry": _geometry(el), "ph": None, "text": "", "paragraphs": [], "sizes": [], "fonts": [],
           "image": None, "table": None, "has_field": False}
    ph = _ph_info(el, tag)
    if ph:
        rec["ph"] = {"type": PH_ROLES.get(ph[0], ph[0]), "raw_type": ph[0], "idx": ph[1]}
    if tag == "sp":
        rec["paragraphs"] = _text_runs(el.find(_q("p", "txBody")))
        rec["text"] = "\n".join(p["text"] for p in rec["paragraphs"])
        for p in rec["paragraphs"]:
            for r in p["runs"]:
                if r["size"]:
                    rec["sizes"].append(r["size"])
                if r["font"]:
                    rec["fonts"].append(r["font"])
                if r.get("field"):
                    rec["has_field"] = True
    elif tag == "pic":
        blip = el.find(".//" + _q("a", "blip"))
        if blip is not None:
            target = rels_target(zf, part, blip.get(_q("r", "embed")))
            rec["image"] = {"part": target}
    elif tag == "graphicFrame":
        tbl = el.find(".//" + _q("a", "tbl"))
        if tbl is not None:
            rows = []
            for tr in tbl.findall(_q("a", "tr")):
                rows.append(["".join(t.text or "" for t in tc.iter(_q("a", "t")))
                             for tc in tr.findall(_q("a", "tc"))])
            rec["table"] = {"rows": rows}
    return rec


def layout_geometry(zf: zipfile.ZipFile, layout_part: str):
    """{(raw_type, idx): geometry} for a layout's placeholders, falling back to its master."""
    geom = {}
    master = next((t for _, t in rels_by_type(zf, layout_part, "slideMaster")), None)
    if master:
        geom.update({(k, None): v for k, v in _master_geometry_emu(zf, master).items()})
    try:
        root = ET.fromstring(zf.read(layout_part))
    except KeyError:
        return geom
    tree = root.find(".//" + _q("p", "spTree"))
    for el in (list(tree) if tree is not None else []):
        ph = _ph_info(el, el.tag.split("}")[1])
        if ph:
            g = _geometry(el)
            if g:
                geom[(ph[0], ph[1])] = g
    return geom


def _master_geometry_emu(zf, master_part):
    geom = {}
    try:
        root = ET.fromstring(zf.read(master_part))
    except KeyError:
        return geom
    tree = root.find(".//" + _q("p", "spTree"))
    for el in (list(tree) if tree is not None else []):
        ph = _ph_info(el, el.tag.split("}")[1])
        if ph:
            g = _geometry(el)
            if g:
                geom[ph[0]] = g
    return geom


def read_slide(zf: zipfile.ZipFile, part: str, index: int, geom_cache: dict | None = None):
    root = ET.fromstring(zf.read(part))
    layout = next((t for _, t in rels_by_type(zf, part, "slideLayout")), None)
    layout_name = None
    if layout:
        lay_root = ET.fromstring(zf.read(layout))
        csld = lay_root.find(_q("p", "cSld"))
        layout_name = csld.get("name") if csld is not None else None
    sp_tree = root.find(".//" + _q("p", "spTree"))
    shapes = []
    if sp_tree is not None:
        for el in list(sp_tree):
            if el.tag.split("}")[1] in {"sp", "pic", "graphicFrame", "grpSp", "cxnSp"}:
                shapes.append(_shape_record(el, zf, part))
    if layout:
        geom_cache = geom_cache if geom_cache is not None else {}
        if layout not in geom_cache:
            geom_cache[layout] = layout_geometry(zf, layout)
        inherited = geom_cache[layout]
        for sh in shapes:
            if sh.get("ph") and not sh.get("geometry"):
                g = inherited.get((sh["ph"]["raw_type"], sh["ph"]["idx"])) or inherited.get((sh["ph"]["raw_type"], None))
                if g:
                    sh["geometry"] = dict(g, inherited=True)
    notes_part = next((t for _, t in rels_by_type(zf, part, "notesSlide")), None)
    notes = ""
    if notes_part:
        n_root = ET.fromstring(zf.read(notes_part))
        for sp in n_root.iter(_q("p", "sp")):
            ph = _ph_info(sp, "sp")
            if ph and PH_ROLES.get(ph[0]) == "body":
                notes = "\n".join(p["text"] for p in _text_runs(sp.find(_q("p", "txBody"))))
    return {"index": index, "part": part, "layout": layout_name, "layout_part": layout, "shapes": shapes,
            "notes": notes, "has_notes_slide": bool(notes_part)}


# ------------------------------------------------------------------ templates

def layout_role(placeholders, name=""):
    types = sorted(ph["type"] for ph in placeholders if ph["type"] not in ("date", "footer", "slide_number"))
    bodies = sum(1 for t in types if t == "body")
    has_title = "title" in types
    lower = (name or "").lower()
    if not types:
        return "blank"
    if any(k in lower for k in ("section", "divider", "章节")):
        return "section"
    if "pic" in types or any(k in lower for k in ("picture", "caption", "图")):
        return "figure"
    if has_title and "subtitle" in types and bodies == 0:
        return "title"
    if has_title and bodies == 0:
        return "section"
    if has_title and bodies >= 2:
        return "two_content"
    if has_title:
        return "content"
    return "other"


def theme_facts(zf: zipfile.ZipFile, theme_part: str):
    try:
        root = ET.fromstring(zf.read(theme_part))
    except KeyError:
        return {}
    facts = {"part": theme_part, "name": root.get("name")}
    scheme = root.find(".//" + _q("a", "fontScheme"))
    if scheme is not None:
        for role in ("majorFont", "minorFont"):
            node = scheme.find(_q("a", role))
            if node is None:
                continue
            fonts = {}
            for script in ("latin", "ea", "cs"):
                el = node.find(_q("a", script))
                if el is not None and el.get("typeface") and not el.get("typeface").startswith("+"):
                    fonts[script] = el.get("typeface")
            facts[role] = fonts
    clr = root.find(".//" + _q("a", "clrScheme"))
    if clr is not None:
        colors = {}
        for child in clr:
            tag = child.tag.split("}")[1]
            srgb, sysc = child.find(_q("a", "srgbClr")), child.find(_q("a", "sysClr"))
            if srgb is not None:
                colors[tag] = srgb.get("val")
            elif sysc is not None:
                colors[tag] = sysc.get("lastClr") or "000000"
        facts["colors"] = colors
    return facts


def profile_pptx(path) -> dict:
    """Full read-only profile of a template or deck (see module docstring)."""
    path = Path(path)
    profile = {"path": str(path), "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
               "errors": []}
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        pres = ET.fromstring(zf.read("ppt/presentation.xml"))
        size = pres.find(_q("p", "sldSz"))
        profile["slide_width_inches"] = inches(emu(size.get("cx"))) if size is not None else None
        profile["slide_height_inches"] = inches(emu(size.get("cy"))) if size is not None else None
        profile["template_parts_sha256"] = {
            n: sha256_bytes(zf.read(n)) for n in sorted(names)
            if n.startswith(TEMPLATE_PREFIXES) and n.endswith((".xml", ".rels"))}
        profile["has_notes_master"] = any(n.startswith("ppt/notesMasters/notesMaster") and n.endswith(".xml") for n in names)
        masters = [rid for _, t in rels_by_type(zf, "ppt/presentation.xml", "slideMaster") for rid in [t]]
        layouts, themes = [], []
        for master_part in masters:
            for _, theme_part in rels_by_type(zf, master_part, "theme"):
                themes.append(theme_facts(zf, theme_part))
            for _, layout_part in rels_by_type(zf, master_part, "slideLayout"):
                try:
                    root = ET.fromstring(zf.read(layout_part))
                except KeyError:
                    continue
                csld = root.find(_q("p", "cSld"))
                placeholders, shapes = [], []
                for el in list(root.find(".//" + _q("p", "spTree")) if root.find(".//" + _q("p", "spTree")) is not None else []):
                    tag = el.tag.split("}")[1]
                    if tag not in {"sp", "pic", "graphicFrame"}:
                        continue
                    rec = _shape_record(el, zf, layout_part)
                    rec["tag"] = tag
                    shapes.append(rec)
                    if rec["ph"]:
                        placeholders.append({"type": rec["ph"]["type"], "raw_type": rec["ph"]["raw_type"],
                                             "idx": rec["ph"]["idx"], "name": rec["name"],
                                             **{k: inches(v) for k, v in (rec["geometry"] or {"x": None, "y": None, "w": None, "h": None}).items()}})
                master_geom = _master_geometry(zf, master_part)
                for ph in placeholders:
                    if ph["x"] is None and master_geom.get(ph["raw_type"]):
                        ph.update(master_geom[ph["raw_type"]])
                layouts.append({"index": len(layouts), "part": layout_part, "name": csld.get("name") if csld is not None else None,
                                "placeholders": placeholders, "role": layout_role(placeholders, csld.get("name") if csld is not None else ""), "shapes": len(shapes),
                                "has_slide_number_field": any(r.get("field") == "slidenum" for s in shapes for p in s["paragraphs"] for r in p["runs"])})
        profile["layouts"] = layouts
        profile["themes"] = themes
        master_shapes = []
        for master_part in masters:
            try:
                m_root = ET.fromstring(zf.read(master_part))
            except KeyError:
                continue
            tree = m_root.find(".//" + _q("p", "spTree"))
            for el in (list(tree) if tree is not None else []):
                if _ph_info(el, el.tag.split("}")[1]):
                    continue
                g = _geometry(el)
                name_el = el.find(".//" + _q("p", "cNvPr"))
                if g and None not in g.values():
                    master_shapes.append({"name": name_el.get("name") if name_el is not None else el.tag.split("}")[1],
                                          "geometry": {k: v / EMU_PER_INCH for k, v in g.items()}})
        profile["master_shapes"] = master_shapes
        profile["roles"] = _role_map(layouts)
        slide_parts = []
        for rid, target in rels_by_type(zf, "ppt/presentation.xml", "slide"):
            slide_parts.append(target)
        order = {t: i for i, (_, t) in enumerate(rels_by_type(zf, "ppt/presentation.xml", "slide"))}
        sld_ids = pres.find(".//" + _q("p", "sldIdLst"))
        if sld_ids is not None:
            slide_parts = sorted((rels_target(zf, "ppt/presentation.xml", s.get(_q("r", "id"))) for s in sld_ids),
                                 key=lambda t: order.get(t, 0))
        profile["slide_count"] = len(slide_parts)
        cache = {}
        profile["slides"] = [read_slide(zf, part, i, cache) for i, part in enumerate(slide_parts, 1)]
    return profile


def _master_geometry(zf, master_part):
    geom = {}
    try:
        root = ET.fromstring(zf.read(master_part))
    except KeyError:
        return geom
    for el in list(root.find(".//" + _q("p", "spTree")) if root.find(".//" + _q("p", "spTree")) is not None else []):
        ph = _ph_info(el, el.tag.split("}")[1])
        if ph:
            g = _geometry(el)
            if g:
                geom[ph[0]] = {k: inches(v) for k, v in g.items()}
    return geom


def _role_map(layouts):
    roles = {}
    for lay in layouts:
        roles.setdefault(lay["role"], lay["index"])
    if "content" not in roles:
        for lay in layouts:
            if lay["placeholders"]:
                roles["content"] = lay["index"]
                break
    roles.setdefault("content", 1 if len(layouts) > 1 else 0)
    roles.setdefault("title", 0)
    roles.setdefault("section", roles.get("content", 0))
    roles.setdefault("two_content", roles.get("content", 0))
    roles.setdefault("blank", roles.get("content", 0))
    return roles


def content_box(layout: dict, slide_w: float, slide_h: float, margin: float = 0.5):
    """Content region (inches) for a layout: union of body placeholders, else inset box."""
    bodies = [ph for ph in layout.get("placeholders", []) if ph["type"] in ("body", "subtitle") and ph["x"] is not None]
    if bodies:
        x0 = min(ph["x"] for ph in bodies); y0 = min(ph["y"] for ph in bodies)
        x1 = max(ph["x"] + ph["w"] for ph in bodies); y1 = max(ph["y"] + ph["h"] for ph in bodies)
        return {"x": round(x0, 3), "y": round(y0, 3), "w": round(x1 - x0, 3), "h": round(y1 - y0, 3), "source": "layout_body_placeholders"}
    title_bottom = max((ph["y"] + ph["h"] for ph in layout.get("placeholders", []) if ph["type"] == "title" and ph["y"] is not None), default=1.3)
    return {"x": margin, "y": round(max(title_bottom + 0.15, 1.3), 3), "w": round(slide_w - 2 * margin, 3),
            "h": round(slide_h - max(title_bottom + 0.15, 1.3) - 0.75, 3), "source": "inset_fallback"}


def free_box(shapes: list, slide_w: float, slide_h: float, margin: float = 0.5, bottom: float = 0.75):
    """Largest empty rectangle (inches) right of / below existing shapes; fallback right half."""
    occupied = [(s["geometry"]["x"] / EMU_PER_INCH, s["geometry"]["y"] / EMU_PER_INCH,
                 (s["geometry"]["x"] + s["geometry"]["w"]) / EMU_PER_INCH,
                 (s["geometry"]["y"] + s["geometry"]["h"]) / EMU_PER_INCH)
                for s in shapes if s.get("geometry") and (s.get("text") or s.get("image") or s.get("table"))
                and s["geometry"]["w"] < 0.9 * slide_w * EMU_PER_INCH]
    right_edge = max((b[2] for b in occupied if b[2] < slide_w * 0.75), default=slide_w / 2)
    top = margin + 0.9
    return {"x": round(max(right_edge + 0.2, slide_w / 2 + 0.1), 3), "y": round(top, 3),
            "w": round(slide_w - margin - max(right_edge + 0.2, slide_w / 2 + 0.1), 3),
            "h": round(slide_h - top - bottom, 3), "source": "free_right_region"}


# ---------------------------------------------------------------------- fonts

def installed_fonts() -> list:
    """Lower-case font family names available on this machine (best effort)."""
    families = set()
    try:
        proc = subprocess.run(["fc-list", ":family"], capture_output=True, timeout=20)
        if proc.returncode == 0:
            for line in proc.stdout.decode("utf-8", "replace").splitlines():
                for name in line.split(","):
                    if name.strip():
                        families.add(name.strip().lower())
    except Exception:
        pass
    if not families and sys.platform.startswith("win"):
        try:
            import winreg
            for key in (r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts",):
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as hk:
                    i = 0
                    while True:
                        try:
                            name, _, _ = winreg.EnumValue(hk, i); i += 1
                        except OSError:
                            break
                        name = re.sub(r"\s*\((TrueType|OpenType|All res)\)", "", name, flags=re.I)
                        for part in name.split("&"):
                            families.add(part.strip().lower())
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as hk:
                i = 0
                while True:
                    try:
                        name, _, _ = winreg.EnumValue(hk, i); i += 1
                    except OSError:
                        break
                    name = re.sub(r"\s*\((TrueType|OpenType|All res)\)", "", name, flags=re.I)
                    for part in name.split("&"):
                        families.add(part.strip().lower())
        except Exception:
            pass
    if not families:
        try:
            from matplotlib import font_manager  # optional
            for f in font_manager.fontManager.ttflist:
                families.add(f.name.lower())
        except Exception:
            pass
    return sorted(families)


def font_is_installed(family: str, fonts: list) -> bool:
    if not family or not fonts:
        return True  # cannot tell -> do not claim substitution
    return family.strip().lower() in set(fonts)


if __name__ == "__main__":
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Profile a PPTX template/deck (stdlib only)")
    ap.add_argument("pptx")
    ap.add_argument("--out")
    args = ap.parse_args()
    result = profile_pptx(args.pptx)
    result["slides"] = result["slides"][:50]
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text if not args.out else f"OK layouts={len(result['layouts'])} slides={result['slide_count']} out={args.out}")
