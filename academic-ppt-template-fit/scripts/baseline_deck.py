#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""baseline_deck.py — a deliberately naive "base agent" deck for fair comparison.

  python baseline_deck.py --input-dir /input --output OUT [--slides N] [--mode default-template|template-basic]

default-template : python-pptx's own default template (the provided template is ignored);
template-basic   : the provided template, but paragraphs are pasted into one body placeholder
                   per slide — no figures, no evidence map, no notes, no checks.
Both modes split the paper's text into sentences and fill N slides in reading order.
This is the behaviour the Skill is meant to improve on; it is NOT a case answer.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def paper_text(input_dir: Path):
    pdfs = sorted(input_dir.rglob("*.pdf"))
    if not pdfs:
        return "", None
    exe = subprocess.run(["where", "pdftotext"], capture_output=True).stdout.decode().strip().splitlines()
    if exe:
        text = subprocess.run([exe[0], str(pdfs[0]), "-"], capture_output=True, timeout=120).stdout.decode("utf-8", "replace")
        return text, pdfs[0]
    from pypdf import PdfReader
    return "\n".join((p.extract_text() or "") for p in PdfReader(str(pdfs[0])).pages), pdfs[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--slides", type=int, default=8)
    ap.add_argument("--mode", default="default-template", choices=["default-template", "template-basic"])
    args = ap.parse_args()
    from pptx import Presentation
    from pptx.util import Inches, Pt
    input_dir, out = Path(args.input_dir), Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    case = {}
    for cand in input_dir.rglob("case.json"):
        case = json.loads(cand.read_text(encoding="utf-8-sig")); break
    sc = case.get("slide_count")
    if isinstance(sc, dict) and sc.get("exact"):
        args.slides = sc["exact"]
    text, pdf = paper_text(input_dir)
    if args.mode == "default-template" or not list(input_dir.rglob("*.pptx")):
        prs = Presentation()
    else:
        prs = Presentation(str(next(input_dir.rglob("*.pptx"))))
        for sid in list(prs.slides._sldIdLst):
            prs.part.drop_rel(sid.rId); prs.slides._sldIdLst.remove(sid)
    title = case.get("title") or (pdf.stem if pdf else "Paper summary")
    sentences = [s.strip() for s in re.split(r"(?<=[.!?。])\s+", re.sub(r"\s+", " ", text)) if len(s.strip()) > 40]
    per = max(1, len(sentences) // max(1, args.slides - 1))
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = title
    for i in range(1, args.slides):
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = f"{title} ({i})"
        body = slide.placeholders[1]
        chunk = sentences[(i - 1) * per: i * per] or [""]
        body.text_frame.text = "\n".join(chunk)
        for p in body.text_frame.paragraphs:
            for r in p.runs:
                r.font.size = Pt(14)
    prs.save(str(out / "presentation.pptx"))
    (out / "baseline_manifest.json").write_text(json.dumps({"mode": args.mode, "slides": len(prs.slides), "sentences": len(sentences),
                                                            "note": "naive baseline for comparison only"}, indent=2), encoding="utf-8")
    print(f"OK baseline mode={args.mode} slides={len(prs.slides)} -> {out / 'presentation.pptx'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
