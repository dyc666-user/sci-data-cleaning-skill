#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only inventory of SVG and raster figure materials."""
import argparse
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import imgmeta  # noqa: E402

SUFFIXES = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif"}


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
              "note": "Read-only inventory; scientific preservation requirements still come from case/task."}
    for path in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in SUFFIXES):
        rel = str(path.relative_to(root))
        entry = {"path": str(path.resolve()), "bytes": path.stat().st_size,
                 "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "kind": path.suffix.lower()[1:]}
        try:
            if path.suffix.lower() == ".svg":
                svg = ET.parse(path).getroot()
                elements = list(svg.iter())
                entry.update({"width": svg.get("width"), "height": svg.get("height"), "viewBox": svg.get("viewBox"),
                              "node_count": len(elements), "ids": [e.get("id") for e in elements if e.get("id")],
                              "texts": ["".join(e.itertext()) for e in elements if local(e.tag) in {"text", "tspan"}],
                              "image_nodes": [e.get("id") for e in elements if local(e.tag) == "image"]})
            else:
                width_px, height_px = imgmeta.image_size(path)
                entry.update({"width_px": width_px, "height_px": height_px,
                              "orientation": "landscape" if width_px > height_px else ("portrait" if height_px > width_px else "square")})
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
            result["errors"].append({"file": rel, "error": entry["error"]})
        result["files"][rel] = entry
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK files={len(result['files'])} errors={len(result['errors'])} out={out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
