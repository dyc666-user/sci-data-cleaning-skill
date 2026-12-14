#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Profile real PPTX masters, layout roles, placeholders, theme fonts and colors."""
import argparse
import hashlib
import json
import sys
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from pptx import Presentation

A = "http://schemas.openxmlformats.org/drawingml/2006/main"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def theme_info(path):
    with zipfile.ZipFile(path) as package:
        names = sorted(n for n in package.namelist() if n.startswith("ppt/theme/") and n.endswith(".xml"))
        themes = {}
        for name in names:
            root = ET.fromstring(package.read(name))
            scheme = root.find(f".//{{{A}}}clrScheme")
            colors = {}
            if scheme is not None:
                for child in scheme:
                    value = child.find(f"{{{A}}}srgbClr")
                    system = child.find(f"{{{A}}}sysClr")
                    colors[child.tag.split("}")[-1]] = value.get("val") if value is not None else system.get("lastClr") if system is not None else None
            font_scheme = root.find(f".//{{{A}}}fontScheme")
            fonts = {}
            if font_scheme is not None:
                for kind in ("majorFont", "minorFont"):
                    node = font_scheme.find(f"{{{A}}}{kind}")
                    fonts[kind] = {tag: node.find(f"{{{A}}}{tag}").get("typeface") if node is not None and node.find(f"{{{A}}}{tag}") is not None else None
                                   for tag in ("latin", "ea", "cs")}
            themes[name] = {"colors": colors, "fonts": fonts}
        return themes


def role_candidates(layout):
    placeholders = list(layout.placeholders)
    types = [str(p.placeholder_format.type) for p in placeholders]
    has_title = any("TITLE" in t for t in types)
    content = [t for t in types if "BODY" in t or "OBJECT" in t or "PICTURE" in t or "TABLE" in t or "CHART" in t]
    roles = []
    if has_title and any("SUBTITLE" in t for t in types):
        roles.append("title")
    if has_title and len(content) >= 2:
        roles.append("two_content")
    if has_title and len(content) == 1:
        roles.append("content")
    if has_title and not content:
        roles.append("title_only")
    if not placeholders:
        roles.append("blank")
    return roles


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    path = Path(args.template).resolve()
    try:
        prs = Presentation(str(path))
        result = {"template": str(path), "sha256": sha256(path), "bytes": path.stat().st_size,
                  "slide_width_inches": prs.slide_width / 914400, "slide_height_inches": prs.slide_height / 914400,
                  "master_count": len(prs.slide_masters), "themes": theme_info(path), "layouts": [],
                  "existing_slide_layout_usage": dict(Counter(s.slide_layout.name for s in prs.slides))}
        for index, layout in enumerate(prs.slide_layouts):
            entry = {"index": index, "name": layout.name, "part": str(layout.part.partname),
                     "master_part": str(layout.slide_master.part.partname), "role_candidates": role_candidates(layout),
                     "placeholders": [{"idx": p.placeholder_format.idx, "type": str(p.placeholder_format.type),
                                       "name": p.name, "x": round(p.left / 914400, 4), "y": round(p.top / 914400, 4),
                                       "w": round(p.width / 914400, 4), "h": round(p.height / 914400, 4)}
                                      for p in layout.placeholders]}
            result["layouts"].append(entry)
        out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK layouts={len(result['layouts'])} masters={result['master_count']} out={out}")
        return 0
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
