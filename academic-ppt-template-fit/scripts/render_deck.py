#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render the actual PPTX and update the deck manifest with real outputs."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

from office_render import render


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--pptx", default="presentation.pptx")
    ap.add_argument("--dpi", type=int, default=120)
    ap.add_argument("--skip-render", action="store_true", help="development only: record that rendering was skipped")
    args = ap.parse_args()
    outdir = Path(args.outdir).resolve(); pptx = Path(args.pptx)
    if not pptx.is_absolute():
        pptx = outdir / pptx
    if args.skip_render:
        result = {"preview_status": "skipped", "preview_reason": "rendering skipped by --skip-render (development only)",
                  "renderer": None, "pdf": None, "png": []}
    else:
        result = render(str(pptx), str(outdir), dpi=args.dpi)
    result["dpi"] = args.dpi
    if result.get("pdf"):
        result["pdf"] = str(Path(result["pdf"]).relative_to(outdir))
        result["pdf_sha256"] = sha256(outdir / result["pdf"])
    pngs = []
    for value in result.get("png", []):
        path = Path(value)
        pngs.append({"path": str(path.relative_to(outdir)), "sha256": sha256(path), "bytes": path.stat().st_size})
    result["png"] = pngs
    result["png_count"] = len(pngs)
    (outdir / "render_log.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest_path = outdir / "deck_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig")) if manifest_path.exists() else {}
    manifest["render"] = result
    if result.get("preview_status") != "ok":
        manifest["status"] = "partial"
        manifest["limitations"] = ["PPTX exists but complete PDF/PNG preview is unavailable; see render_log.json."]
    (outdir / "deck_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK status={result.get('preview_status')} renderer={result.get('renderer')} png={len(pngs)}")
    return 0 if result.get("preview_status") in ("ok", "skipped") else 3


if __name__ == "__main__":
    sys.exit(main())
