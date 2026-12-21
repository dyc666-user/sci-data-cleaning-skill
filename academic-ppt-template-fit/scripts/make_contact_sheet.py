#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_contact_sheet.py — tile preview PNGs into one contact sheet so a reviewer
can inspect every page in one or two image reads. Pillow is optional; without it
the script reports that no sheet was made (exit 3) and nothing is faked."""
import argparse
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", required=True, help="directory with slide-*.png")
    ap.add_argument("--out", required=True)
    ap.add_argument("--cols", type=int, default=2)
    ap.add_argument("--thumb-width", type=int, default=720)
    args = ap.parse_args()
    files = sorted(Path(args.preview).glob("slide*.png"))
    if not files:
        print("ERROR: no slide PNGs", file=sys.stderr)
        return 1
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        print("SKIP contact sheet: Pillow not installed; read the PNGs individually")
        return 3
    thumbs = []
    for path in files:
        im = Image.open(path).convert("RGB")
        h = int(im.height * args.thumb_width / im.width)
        thumbs.append((path, im.resize((args.thumb_width, h))))
    cols = max(1, args.cols)
    rows = (len(thumbs) + cols - 1) // cols
    tw, th = thumbs[0][1].size
    sheet = Image.new("RGB", (cols * (tw + 16) + 16, rows * (th + 36) + 16), "white")
    draw = ImageDraw.Draw(sheet)
    for i, (path, im) in enumerate(thumbs):
        x, y = 16 + (i % cols) * (tw + 16), 16 + (i // cols) * (th + 36)
        sheet.paste(im, (x, y))
        draw.rectangle([x - 1, y - 1, x + tw, y + th], outline="#999999")
        draw.text((x, y + th + 6), f"slide {path.stem.split('-')[-1]}", fill="black")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(args.out)
    print(f"OK contact sheet -> {args.out} ({len(thumbs)} slides, {sheet.width}x{sheet.height})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
