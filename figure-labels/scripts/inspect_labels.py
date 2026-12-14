#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only inventory of SVG text labels and raster figure metadata."""
import argparse
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image


def local(tag):
    return tag.rsplit("}", 1)[-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", default="/input")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    root = Path(args.input_dir)
    if not root.is_dir():
        print(f"ERROR: input directory not found: {root}", file=sys.stderr)
        return 1
    result = {"input_dir": str(root), "files": {}, "errors": [],
              "note": "Inventory only; replacement text and target language must come from case/task."}
    paths = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in {".svg", ".png", ".jpg", ".jpeg", ".webp"})
    for path in paths:
        rel = str(path.relative_to(root))
        entry = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size}
        try:
            if path.suffix.lower() == ".svg":
                svg = ET.parse(path).getroot()
                labels = []
                for element in svg.iter():
                    if local(element.tag) == "text":
                        labels.append({"id": element.get("id"), "text": "".join(element.itertext()),
                                       "x": element.get("x"), "y": element.get("y"), "font_family": element.get("font-family"),
                                       "font_size": element.get("font-size"), "text_anchor": element.get("text-anchor"),
                                       "xml_lang": element.get("{http://www.w3.org/XML/1998/namespace}lang")})
                entry.update({"kind": "svg", "width": svg.get("width"), "height": svg.get("height"),
                              "viewBox": svg.get("viewBox"), "node_count": len(list(svg.iter())), "labels": labels})
                duplicate_ids = len({e.get("id") for e in svg.iter() if e.get("id")}) != len([e for e in svg.iter() if e.get("id")])
                entry["duplicate_ids"] = duplicate_ids
                if duplicate_ids:
                    raise ValueError("duplicate SVG element IDs")
            else:
                with Image.open(path) as im:
                    entry.update({"kind": "raster", "width_px": im.width, "height_px": im.height, "mode": im.mode})
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
            result["errors"].append({"file": rel, "error": entry["error"]})
        result["files"][rel] = entry
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK files={len(paths)} errors={len(result['errors'])} out={out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
