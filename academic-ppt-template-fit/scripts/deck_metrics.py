#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""deck_metrics.py — 文本适配估算与字体安全（纯标准库，供 create/verify 共用）。

估算不是排版引擎：用经验字宽近似换行，只用于发现明确溢出风险。
安全字体清单参考 anthropics/skills pptx（MIT，见 references/runtime-contract.md）：
预览渲染器（LibreOffice）对这些字体有等宽度替换，溢出 QA 才可信赖。
"""
import math
import re

EMU_PER_PT = 12700
# 文本框内边距（PowerPoint 默认）：左右各 0.1"，上下各 0.05"
INSET_X_PT = 0.1 * 72 * 2
INSET_Y_PT = 0.05 * 72 * 2

SAFE_FONTS = {"arial", "calibri", "cambria", "times new roman", "courier new",
              "bookman old style", "century schoolbook"}
QA_UNRELIABLE_FONTS = {"georgia", "trebuchet ms", "impact", "arial black", "garamond",
                       "consolas", "palatino linotype", "calibri light", "aptos"}

_CJK_RE = re.compile(r"[一-鿿぀-ヿ가-힯豈-﫿]")


def char_width_em(ch):
    """经验字宽（em 为单位）。保守偏宽，避免低估换行。"""
    if ch == " ":
        return 0.30
    if ch in "iljtf.,;:'!|":
        return 0.28
    if ch in "mwMW":
        return 0.85
    if _CJK_RE.match(ch):
        return 1.0
    return 0.55


def text_width_pt(text, font_size_pt):
    return sum(char_width_em(c) for c in text) * font_size_pt


def estimate_fit(paragraphs, box_width_pt, box_height_pt, line_spacing=1.2):
    """paragraphs: [{text, font_size, space_after}]。返回估算结果。"""
    avail_w = max(1.0, box_width_pt - INSET_X_PT)
    avail_h = max(1.0, box_height_pt - INSET_Y_PT)
    lines, max_size = 0, 1.0
    for para in paragraphs:
        text = para.get("text", "")
        size = para.get("font_size") or 18.0
        max_size = max(max_size, size)
        if not text:
            lines += 1
            continue
        width = text_width_pt(text, size)
        lines += max(1, math.ceil(width / avail_w))
        lines += (para.get("space_after", 0) or 0) / (size * line_spacing)
    est_height = lines * max_size * line_spacing
    return {"estimated_lines": round(lines, 2), "estimated_height_pt": round(est_height, 1),
            "available_height_pt": round(avail_h, 1),
            "fit_ratio": round(est_height / avail_h, 3) if avail_h else 99.0}


def font_safety(family):
    if not family:
        return "unknown"
    name = str(family).strip().strip("'\"").lower()
    if name in SAFE_FONTS:
        return "safe"
    if name in QA_UNRELIABLE_FONTS:
        return "qa_unreliable"
    return "unlisted"


def emu_to_pt(value):
    return value / EMU_PER_PT if value is not None else None
