#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Real-font text measurement and bounded fitting for generated PowerPoint shapes."""
from functools import lru_cache
from pathlib import Path

from pptx.util import Pt


def find_font(family=None, font_file=None):
    if font_file:
        path = Path(font_file)
        if not path.is_file():
            raise FileNotFoundError(path)
        return str(path)
    from matplotlib import font_manager
    return font_manager.findfont(font_manager.FontProperties(family=family or "Arial"), fallback_to_default=False)


@lru_cache(maxsize=128)
def pil_font(path, size):
    from PIL import ImageFont
    return ImageFont.truetype(path, max(1, int(round(size))))


def tokens(text):
    import re
    return re.findall(r"[A-Za-z0-9][A-Za-z0-9_+\-.]*[ \t]*|.", text)


def line_count(text, width, font):
    if not text:
        return 1
    lines = 1
    current = ""
    for token in tokens(text):
        candidate = current + token
        if current and font.getlength(candidate.rstrip()) > width:
            lines += 1
            current = token.lstrip()
        else:
            current = candidate
    return lines


def measure_shape(shape, family=None, font_file=None, default_size=18):
    path = find_font(family, font_file)
    frame = shape.text_frame
    width = shape.width / 12700 - (frame.margin_left or 0) / 12700 - (frame.margin_right or 0) / 12700
    height = shape.height / 12700 - (frame.margin_top or 0) / 12700 - (frame.margin_bottom or 0) / 12700
    if width <= 0 or height <= 0:
        raise ValueError(f"non-positive text area for {shape.name}")
    required = 0.0
    details = []
    sizes = []
    for paragraph in frame.paragraphs:
        text = paragraph.text
        if not text.strip():
            continue
        paragraph_sizes = [run.font.size.pt for run in paragraph.runs if run.font.size]
        size = max(paragraph_sizes or [default_size])
        sizes.extend(paragraph_sizes or [size])
        font = pil_font(path, size)
        count = line_count(text, width, font)
        before = paragraph.space_before.pt if paragraph.space_before else 0
        after = paragraph.space_after.pt if paragraph.space_after else 0
        required += count * size * 1.2 + before + after
        details.append({"text_characters": len(text), "font_size": size, "lines": count})
    return {"shape": shape.name, "font_file": path, "available_width_pt": round(width, 2),
            "available_height_pt": round(height, 2), "required_height_pt": round(required, 2),
            "fits": required <= height * 1.02, "font_sizes": sorted(set(round(s, 2) for s in sizes)),
            "paragraphs": details}


def fit_shape_text(shape, family=None, font_file=None, min_font_size=16):
    measurement = measure_shape(shape, family, font_file)
    if measurement["fits"]:
        return measurement
    runs = [run for p in shape.text_frame.paragraphs for run in p.runs if run.text and run.font.size]
    if not runs:
        raise ValueError(f"cannot fit text without explicit run sizes: {shape.name}")
    while min(run.font.size.pt for run in runs) > min_font_size:
        delta = min(0.5, min(run.font.size.pt for run in runs) - min_font_size)
        for run in runs:
            run.font.size = Pt(max(min_font_size, run.font.size.pt - delta))
        measurement = measure_shape(shape, family, font_file)
        if measurement["fits"]:
            return measurement
    raise ValueError(f"text does not fit at minimum font size {min_font_size}: {shape.name}; {measurement}")
