#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compare_runs.py — objective, reproducible metrics for any deck output directory,
so a base-agent deck and a Skill deck can be compared on the same footing.

  python compare_runs.py --skill OUT_SKILL --baseline OUT_BASE [--template template.pptx]
                        [--out comparison.json] [--md comparison.md]

Metrics per deck (all computed from the files, nothing self-reported):
  template_inheritance  master/layout/theme parts byte-identical to the template (1/0, or null without a template)
  layouts_used          slides on a named (non-blank) layout / slides
  placeholders_filled   filled placeholders / text shapes
  placeholder_residue   leftover "Click to add…" prompts (count)
  min_font_pt           smallest run size
  overflow_risks        text boxes whose estimated text height > 1.25x the box
  figures               pictures on slides; stretched (placed/native ratio differs > 3%)
  evidence_coverage     slides with >= 1 evidence entry (evidence_map.json) / slides
  notes_coverage        slides with non-empty speaker notes / slides
  title_positions       distinct title box positions (1 = consistent)
  slide_numbers         slides with a slide-number field / slides-1
  render_ok             PDF present and one PNG per slide
  wall_seconds          sum of stage durations when run_timing.json exists
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deck_metrics  # noqa: E402
import imgmeta  # noqa: E402
import pptx_profile  # noqa: E402

EMU = 914400
RESIDUE = re.compile(r"(?i)(click to (add|edit)|单击此处(添加|输入|编辑)|lorem\s+ipsum)")


def load(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def measure(outdir: Path, template: str | None):
    import verify_deck
    pptx = outdir / "presentation.pptx"
    m = {"dir": str(outdir)}
    if not pptx.is_file():
        m["error"] = "no presentation.pptx"
        return m
    slides, parts = verify_deck.load_deck(str(pptx))
    n = len(slides)
    m["slides"] = n
    if template:
        src = pptx_profile.profile_pptx(template)["template_parts_sha256"]
        m["template_inheritance"] = int(all(parts.get(k) == v for k, v in src.items()))
    else:
        m["template_inheritance"] = None
    m["layouts_used"] = f"{sum(1 for s in slides if s.get('layout') and 'blank' not in (s.get('layout') or '').lower())}/{n}"
    filled = text_shapes = 0
    sizes, overflow, residue, figures, stretched, numbers = [], [], [], [], [], 0
    title_boxes, notes_ok = set(), 0
    for s in slides:
        if (s.get("notes") or "").strip():
            notes_ok += 1
        for sh in s["shapes"]:
            txt = verify_deck.shape_text(sh)
            if sh.get("ph") and txt.strip():
                filled += 1
            if sh["tag"] == "sp" and txt.strip():
                text_shapes += 1
                if RESIDUE.search(txt):
                    residue.append(s["index"])
                if sh.get("ph") and sh["ph"]["type"] == "title":
                    g = sh.get("geometry")
                    if g:
                        title_boxes.add((round(g["x"] / EMU, 2), round(g["y"] / EMU, 2), round(g["w"] / EMU, 2)))
                rs = [r["size"] for p in sh["paragraphs"] for r in p["runs"] if r.get("size")]
                sizes += rs
                g = sh.get("geometry")
                if g and rs:
                    paras = [{"text": p["text"], "font_size": max(rs), "space_after": 0} for p in sh["paragraphs"]]
                    fit = deck_metrics.estimate_fit(paras, g["w"] / EMU * 72, g["h"] / EMU * 72)
                    if fit["fit_ratio"] > 1.25:
                        overflow.append(s["index"])
            if sh.get("image"):
                figures.append(s["index"])
                size = sh["image"].get("size") or (None, None)
                g = sh.get("geometry")
                if size[0] and g and abs((g["w"] / g["h"]) / (size[0] / size[1]) - 1) > 0.03:
                    stretched.append(s["index"])
        if any(x.get("has_field") or x["name"] == "SlideNumber" for x in s["shapes"]):
            numbers += 1
    m.update(placeholders_filled=f"{filled}/{max(1, text_shapes)}", placeholder_residue=len(residue),
             min_font_pt=min(sizes) if sizes else None, overflow_risks=len(overflow), figures=len(figures),
             stretched=len(stretched), title_positions=len(title_boxes) if title_boxes else None,
             slide_numbers=f"{numbers}/{max(0, n - 1)}", notes_coverage=f"{notes_ok}/{n}")
    ev = load(outdir / "evidence_map.json", {}) or {}
    slides_ev = ev.get("slides", []) if isinstance(ev, dict) else []
    m["evidence_coverage"] = f"{sum(1 for s in slides_ev if s.get('evidence'))}/{n}" if slides_ev else f"0/{n}"
    rl = load(outdir / "render_log.json", {}) or {}
    m["render_ok"] = bool(rl.get("preview_status") == "ok" and len(rl.get("png", [])) == n and (outdir / "slides.pdf").is_file())
    timing = load(outdir.parent / "work" / "run_timing.json", {}) or load(Path("run_timing.json"), {}) or {}
    m["wall_seconds"] = sum((timing.get("durations") or {}).values()) or None
    m["status"] = (load(outdir / "result.json", {}) or {}).get("status")
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", required=True)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--template")
    ap.add_argument("--out")
    ap.add_argument("--md")
    args = ap.parse_args()
    a, b = measure(Path(args.skill), args.template), measure(Path(args.baseline), args.template)
    keys = [k for k in a if k != "dir" and not isinstance(a[k], dict)]
    table = {"skill": a, "baseline": b, "metrics": keys}
    text = json.dumps(table, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    lines = ["| metric | skill | baseline |", "|---|---|---|"] + [f"| {k} | {a.get(k)} | {b.get(k)} |" for k in keys]
    md = "\n".join(lines) + "\n"
    if args.md:
        Path(args.md).write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
