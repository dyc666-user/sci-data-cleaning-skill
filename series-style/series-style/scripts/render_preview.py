#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render delivered SVG files to real PNG previews.

Renderer chain, first match wins:
  1. CairoSVG (optional pip package)
  2. rsvg-convert (system tool)
  3. Chromium / Chrome / Edge headless
  4. scripts/svg_raster.py built-in stdlib fallback (approximate; no AA/gradients/clips)

Nothing is installed implicitly. The manifest is updated with real pixel
dimensions, renderer and output hashes. Uses only the standard library plus
the optional renderers above (Pillow is NOT required).
"""
import argparse
import hashlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import imgmeta  # noqa: E402


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def browser_executable():
    names = ["chromium", "chromium-browser", "google-chrome", "chrome", "msedge"]
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    candidates = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                  r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                  r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]
    return next((p for p in candidates if Path(p).is_file()), None)


def length_px(value):
    if value is None:
        return None
    text = str(value).strip()
    units = {"px": 1, "": 1, "in": 96, "cm": 96 / 2.54, "mm": 96 / 25.4, "pt": 96 / 72}
    for unit in ("cm", "mm", "px", "in", "pt"):
        if text.endswith(unit):
            return float(text[:-len(unit)]) * units[unit]
    return float(text)


def dimensions(svg_path):
    root = ET.parse(svg_path).getroot()
    try:
        width, height = length_px(root.get("width")), length_px(root.get("height"))
    except (ValueError, TypeError):
        width = height = None
    if not width or not height:
        viewbox = root.get("viewBox", "").replace(",", " ").split()
        if len(viewbox) == 4:
            width, height = float(viewbox[2]), float(viewbox[3])
    if not width or not height or width <= 0 or height <= 0:
        raise ValueError("SVG needs positive width/height or viewBox")
    return max(1, round(width)), max(1, round(height))


def render(svg_path, png_path, scale=2):
    svg_path, png_path = Path(svg_path).resolve(), Path(png_path).resolve()
    width, height = dimensions(svg_path)
    tw, th = round(width * scale), round(height * scale)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    renderer, command, output = None, None, ""
    if importlib.util.find_spec("cairosvg"):
        import cairosvg
        cairosvg.svg2png(url=str(svg_path), write_to=str(png_path), output_width=tw, output_height=th)
        renderer = "cairosvg"
    elif shutil.which("rsvg-convert"):
        command = [shutil.which("rsvg-convert"), "-w", str(tw), "-h", str(th), "-o", str(png_path), str(svg_path)]
        proc = subprocess.run(command, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=120)
        renderer, output = "rsvg-convert", proc.stdout + proc.stderr
        if proc.returncode != 0:
            raise RuntimeError(f"rsvg-convert exit {proc.returncode}: {output[-2000:]}")
    else:
        browser = browser_executable()
        if browser:
            with tempfile.TemporaryDirectory(prefix="series-svg-render-") as td:
                temp = Path(td)
                tree = ET.parse(svg_path)
                root = tree.getroot()
                root.set("width", str(tw)); root.set("height", str(th))
                scaled = temp / "preview.svg"
                tree.write(scaled, encoding="utf-8", xml_declaration=True)
                command = [browser, "--headless", "--disable-gpu", "--no-first-run", "--disable-extensions",
                           "--hide-scrollbars", "--allow-file-access-from-files", "--force-device-scale-factor=1",
                           f"--window-size={tw},{th}", f"--screenshot={png_path}", f"--user-data-dir={temp / 'profile'}",
                           scaled.as_uri()]
                if platform.system() != "Windows" and hasattr(os, "geteuid") and os.geteuid() == 0:
                    command.insert(1, "--no-sandbox")
                proc = subprocess.run(command, text=True, encoding="utf-8", errors="replace",
                                      capture_output=True, timeout=120)
                renderer, output = Path(browser).name, proc.stdout + proc.stderr
                if proc.returncode != 0 and not png_path.is_file():
                    raise RuntimeError(f"browser exit {proc.returncode}: {output[-2000:]}")
        else:
            import svg_raster
            info = svg_raster.render_file(svg_path, png_path, scale)
            renderer = info["renderer"]
            output = info.get("note", "")
    if not png_path.is_file():
        raise RuntimeError(f"{renderer} completed without PNG output: {output[-2000:]}")
    actual = imgmeta.image_size(png_path)
    if actual != (tw, th):
        raise RuntimeError(f"PNG dimensions {actual} differ from requested {(tw, th)}")
    return {"path": png_path.name, "width_px": tw, "height_px": th, "scale": scale,
            "renderer": renderer, "sha256": sha256(png_path), "bytes": png_path.stat().st_size,
            "command": command, "renderer_output_tail": output[-2000:]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--scale", type=float, default=2.0)
    args = ap.parse_args()
    if not 0.25 <= args.scale <= 8:
        print("ERROR: scale must be 0.25..8", file=sys.stderr)
        return 1
    root = Path(args.outdir).resolve()
    try:
        manifest_path = root / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        failures = []
        for figure in manifest["figures"]:
            if figure.get("status") != "success":
                continue
            try:
                png = root / f"{figure['id']}.png"
                figure["preview"] = render(root / figure["svg"], png, args.scale)
            except Exception as exc:
                figure["preview_error"] = f"{type(exc).__name__}: {exc}"
                failures.append(f"{figure['id']}: {type(exc).__name__}: {exc}")
        manifest["limitations"] = manifest.get("limitations", []) + failures
        if failures:
            manifest["status"] = "partial" if any(f.get("status") == "success" and "preview" in f for f in manifest["figures"]) else "failed"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (root / "render_log.json").write_text(json.dumps({"failures": failures,
            "previews": [{"figure_id": f["id"], **f["preview"]} for f in manifest["figures"] if f.get("preview")]}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{'OK' if not failures else 'FAIL'} previews={sum('preview' in f for f in manifest['figures'])} failures={len(failures)}")
        return 0 if not failures else (3 if manifest["status"] == "partial" else 2)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
