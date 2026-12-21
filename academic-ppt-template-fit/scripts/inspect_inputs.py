#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""inspect_inputs.py — read-only inventory of the case inputs (stdlib only).

Profiles every PDF and PPTX under --input-dir: PDF page count and text-layer
size; PPTX slide size, layouts with placeholder signatures and roles, theme
fonts/colours, notes-master presence, SHA-256 of master/layout/theme parts and
(for a starting deck) every slide's shapes and notes. Also records the fonts
installed on the machine and the case contract. Nothing is modified.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pptx_profile  # noqa: E402


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inspect_pdf(path: Path):
    info = {"kind": "pdf"}
    exe = shutil.which("pdfinfo")
    if exe:
        proc = subprocess.run([exe, str(path)], capture_output=True, timeout=60)
        for line in proc.stdout.decode("utf-8", "replace").splitlines():
            if line.startswith("Pages:"):
                info["pages"] = int(line.split()[1])
            elif line.startswith("Encrypted:"):
                info["encrypted"] = line.split()[1].strip() != "no"
            elif line.startswith("Page size:"):
                info["page_size"] = " ".join(line.split()[2:])
    exe = shutil.which("pdftotext")
    if exe and info.get("pages") and not info.get("encrypted"):
        info["page_text_characters"] = []
        for page in range(1, info["pages"] + 1):
            proc = subprocess.run([exe, "-f", str(page), "-l", str(page), str(path), "-"],
                                  capture_output=True, timeout=60)
            info["page_text_characters"].append(len(proc.stdout.decode("utf-8", "replace").strip()))
    if "pages" not in info:
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            info["pages"] = len(reader.pages)
            info["encrypted"] = reader.is_encrypted
        except Exception as exc:
            info["inspection_error"] = f"{type(exc).__name__}: {exc}"
    return info


def inspect_pptx(path: Path):
    profile = pptx_profile.profile_pptx(path)
    theme = (profile.get("themes") or [{}])[0]
    summary = {"kind": "pptx", "slide_count": profile["slide_count"],
               "slide_width_inches": profile["slide_width_inches"], "slide_height_inches": profile["slide_height_inches"],
               "layouts": [{"index": lay["index"], "name": lay["name"], "role": lay["role"], "part": lay["part"],
                            "placeholders": lay["placeholders"], "has_slide_number_field": lay["has_slide_number_field"]}
                           for lay in profile["layouts"]],
               "roles": profile["roles"], "has_notes_master": profile["has_notes_master"],
               "theme_name": theme.get("name"), "theme_fonts": {k: theme.get(k) for k in ("majorFont", "minorFont")},
               "theme_colors": theme.get("colors"), "template_parts": len(profile["template_parts_sha256"]),
               "slides": [{"index": s["index"], "layout": s["layout"],
                           "shapes": [{"name": sh["name"], "tag": sh["tag"], "ph": sh["ph"], "text": (sh.get("text") or "")[:400],
                                       "geometry": {k: pptx_profile.inches(v) for k, v in (sh.get("geometry") or {}).items()},
                                       "image": bool(sh.get("image")), "table": bool(sh.get("table"))} for sh in s["shapes"]],
                           "notes": s["notes"][:400], "has_notes_slide": s["has_notes_slide"]}
                          for s in profile["slides"]],
               "content_boxes": {str(lay["index"]): pptx_profile.content_box(lay, profile["slide_width_inches"] or 13.333,
                                                                            profile["slide_height_inches"] or 7.5)
                                 for lay in profile["layouts"]}}
    if profile.get("errors"):
        summary["errors"] = profile["errors"]
    return summary, profile


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", default="/input")
    ap.add_argument("--out", required=True)
    ap.add_argument("--profile-out", help="optional full template_profile.json for the template/starting deck")
    args = ap.parse_args()
    root = Path(args.input_dir)
    if not root.is_dir():
        print(f"ERROR: input directory not found: {root}", file=sys.stderr)
        return 1
    result = {"input_dir": str(root), "files": {}, "errors": [], "case": None, "task_md": None,
              "note": "Read-only inventory; the case/task text decides which PPTX is the template or starting deck."}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = str(path.relative_to(root))
        suffix = path.suffix.lower()
        if suffix == ".json" and (path.name.lower() == "case.json" or result["case"] is None):
            try:
                result["case"] = json.loads(path.read_text(encoding="utf-8-sig"))
                result["case_path"] = str(path)
            except Exception as exc:
                result["errors"].append({"file": rel, "error": f"{type(exc).__name__}: {exc}"})
            continue
        if suffix in (".md", ".txt") and path.name.lower() == "task.md":
            result["task_md"] = path.read_text(encoding="utf-8-sig", errors="replace")
            result["task_md_path"] = str(path)
            continue
        if suffix not in {".pdf", ".pptx"}:
            continue
        entry = {"path": str(path), "bytes": path.stat().st_size, "sha256": sha256(path)}
        try:
            if suffix == ".pdf":
                entry.update(inspect_pdf(path))
            else:
                summary, profile = inspect_pptx(path)
                entry.update(summary)
                if args.profile_out and (profile["slide_count"] == 0 or "template" in path.name.lower()):
                    Path(args.profile_out).parent.mkdir(parents=True, exist_ok=True)
                    Path(args.profile_out).write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
            result["errors"].append({"file": rel, "error": entry["error"]})
        result["files"][rel] = entry
    result["fonts_available"] = pptx_profile.installed_fonts()
    result["fonts_cjk_available"] = [f for f in result["fonts_available"]
                                     if any(k in f for k in ("yahei", "simhei", "simsun", "song", "hei", "kai", "noto sans cjk", "source han", "fangsong", "pingfang"))][:20]
    result["tools"] = {name: bool(shutil.which(name)) for name in ("pdftotext", "pdftoppm", "pdfinfo", "soffice", "fc-list")}
    out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OK files={len(result['files'])} errors={len(result['errors'])} fonts={len(result['fonts_available'])} out={out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
