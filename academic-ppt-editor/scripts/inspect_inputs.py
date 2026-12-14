#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only PDF/PPTX inventory with template layouts and placeholders."""
import argparse
import hashlib
import json
import sys
from pathlib import Path


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inspect_pptx(path):
    from pptx import Presentation
    prs = Presentation(str(path))
    return {"kind": "pptx", "slide_count": len(prs.slides),
            "slide_width_inches": prs.slide_width / 914400, "slide_height_inches": prs.slide_height / 914400,
            "layouts": [{"index": i, "name": layout.name,
                         "placeholders": [{"idx": ph.placeholder_format.idx, "type": str(ph.placeholder_format.type),
                                           "name": ph.name, "x": ph.left, "y": ph.top, "width": ph.width, "height": ph.height}
                                          for ph in layout.placeholders]}
                        for i, layout in enumerate(prs.slide_layouts)],
            "slides": [{"index": i, "layout": slide.slide_layout.name,
                        "shapes": [{"name": sh.name, "type": str(sh.shape_type), "text": sh.text if hasattr(sh, "text") else None}
                                   for sh in slide.shapes]}
                       for i, slide in enumerate(prs.slides, 1)]}


def inspect_pdf(path):
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        info = {"kind": "pdf", "pages": len(reader.pages), "encrypted": reader.is_encrypted,
                "metadata": {str(k): str(v) for k, v in (reader.metadata or {}).items()}}
        if not reader.is_encrypted:
            info["page_text_characters"] = [len(page.extract_text() or "") for page in reader.pages]
        return info
    except Exception as exc:
        return {"kind": "pdf", "inspection_error": f"{type(exc).__name__}: {exc}"}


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
              "note": "Read-only inventory; actual task/case determines template, starting deck, audience and slide limits."}
    for path in sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in {".pdf", ".pptx"}):
        rel = str(path.relative_to(root))
        entry = {"path": str(path), "bytes": path.stat().st_size, "sha256": sha256(path)}
        try:
            entry.update(inspect_pdf(path) if path.suffix.lower() == ".pdf" else inspect_pptx(path))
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
