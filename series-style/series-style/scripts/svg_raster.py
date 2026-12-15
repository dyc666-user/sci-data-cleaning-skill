#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""svg_raster.py — 无渲染器环境下的最小 SVG→PNG 回退光栅化器（仅 Python 标准库）。

用途：Harbor 容器缺少 CairoSVG / rsvg-convert / 浏览器时，为交付 SVG 生成
真实像素预览的最后手段。它是近似渲染：支持常用 SVG 子集（rect/circle/
ellipse/line/polyline/polygon/path 的 M/L/H/V/C/S/Q/T/Z、基础 transform、
纯色 fill/stroke、text/tspan 位图字形、image 的 data URI），不做抗锯齿、
渐变、pattern、clip/mask/filter。渲染器与局限必须写入 render_log。

退出接口: render_file(svg_path, png_path, scale) -> info dict; 失败抛异常。
"""
import base64
import io
import math
import re
import struct
import zlib
import xml.etree.ElementTree as ET
from pathlib import Path

from font_data import FONT_TABLE

SVG_NS = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"


def local(tag):
    return tag.rsplit("}", 1)[-1]


# ---------------------------------------------------------------- PNG I/O

def write_png(path, width, height, rgba):
    """rgba: bytearray/bytes of width*height*4."""
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    payload = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
               + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(payload)
    return payload


def decode_png(data):
    """PNG 8bit 解码为 RGBA；不支持的格式抛 ValueError。"""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not PNG")
    pos, width, height, depth, ctype = 8, 0, 0, 8, 2
    idat = bytearray()
    palette, trans = None, None
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        tag = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, depth, ctype, comp, filt, inter = struct.unpack(">IIBBBBB", body)
            if depth != 8 or comp or filt or inter:
                raise ValueError(f"unsupported PNG depth/filter/interlace {depth}/{inter}")
        elif tag == b"PLTE":
            palette = [tuple(body[i:i + 3]) for i in range(0, len(body), 3)]
        elif tag == b"tRNS":
            trans = body
        elif tag == b"IDAT":
            idat.extend(body)
        elif tag == b"IEND":
            break
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if channels is None:
        raise ValueError(f"unsupported PNG color type {ctype}")
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    out = bytearray(width * height * 4)
    prev = bytearray(stride)
    ppos = 0
    for y in range(height):
        ftype = raw[ppos]
        ppos += 1
        line = bytearray(raw[ppos:ppos + stride])
        ppos += stride
        if ftype == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pred) & 0xFF
        prev = line
        base = y * width * 4
        for x in range(width):
            o = x * channels
            if ctype == 0:
                g = line[o]
                out[base + 4 * x:base + 4 * x + 4] = bytes((g, g, g, 255))
            elif ctype == 2:
                out[base + 4 * x:base + 4 * x + 4] = bytes((line[o], line[o + 1], line[o + 2], 255))
            elif ctype == 3:
                idx = line[o]
                if palette is None or idx >= len(palette):
                    raise ValueError("PNG palette missing")
                r, g, b = palette[idx]
                a = trans[idx] if trans and idx < len(trans) else 255
                out[base + 4 * x:base + 4 * x + 4] = bytes((r, g, b, a))
            elif ctype == 4:
                g, a = line[o], line[o + 1]
                out[base + 4 * x:base + 4 * x + 4] = bytes((g, g, g, a))
            else:
                out[base + 4 * x:base + 4 * x + 4] = bytes(
                    (line[o], line[o + 1], line[o + 2], line[o + 3]))
    return width, height, out


# ---------------------------------------------------------------- 颜色 / 画布

NAMED = {"black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
         "green": (0, 128, 0), "blue": (0, 0, 255), "gray": (128, 128, 128),
         "grey": (128, 128, 128), "lightgray": (211, 211, 211), "lightgrey": (211, 211, 211),
         "darkgray": (169, 169, 169), "darkgrey": (169, 169, 169), "yellow": (255, 255, 0),
         "orange": (255, 165, 0), "purple": (128, 0, 128), "pink": (255, 192, 203),
         "cyan": (0, 255, 255), "magenta": (255, 0, 255), "brown": (165, 42, 42),
         "navy": (0, 0, 128), "teal": (0, 128, 128), "lime": (0, 255, 0),
         "maroon": (128, 0, 0), "olive": (128, 128, 0), "silver": (192, 192, 192),
         "gold": (255, 215, 0), "none": None, "transparent": None}


def parse_color(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in NAMED:
        return NAMED.get(text.lower(), None)
    m = re.fullmatch(r"#([0-9A-Fa-f]{3,8})", text)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        if len(h) == 6:
            h += "FF"
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4, 6))
    m = re.match(r"rgba?\(([^)]*)\)", text)
    if m:
        parts = [p.strip() for p in m.group(1).split(",")]
        rgb = [int(float(p)) for p in parts[:3]]
        a = int(float(parts[3]) * 255) if len(parts) > 3 else 255
        return tuple(rgb + [a])
    return None


def parse_opacity(element, key):
    try:
        return max(0.0, min(1.0, float(element.get(key, "1"))))
    except (TypeError, ValueError):
        return 1.0


class Canvas:
    """RGBA 行缓冲画布；局部不透明走快路径，其余做 src-over 混合。"""

    def __init__(self, width, height):
        self.w, self.h = max(1, width), max(1, height)
        self.rows = [bytearray(b"\x00" * (self.w * 4)) for _ in range(self.h)]

    def blend_run(self, y, x0, x1, color):
        if y < 0 or y >= self.h or x1 <= x0:
            return
        x0, x1 = max(0, x0), min(self.w, x1)
        if x1 <= x0:
            return
        r, g, b, a = color
        row = self.rows[y]
        if a >= 255:
            row[x0 * 4:x1 * 4] = bytes((r, g, b, 255)) * (x1 - x0)
            return
        for x in range(x0, x1):
            o = x * 4
            da = row[o + 3]
            na = a + (da * (255 - a) + 127) // 255
            if na <= 0:
                continue
            for i, src in enumerate((r, g, b)):
                row[o + i] = (src * a + row[o + i] * da * (255 - a) // 255 + na // 2) // na
            row[o + 3] = na

    def fill_polygon(self, pts, color):
        if len(pts) < 3 or color is None or color[3] == 0:
            return
        edges = []
        for i in range(len(pts)):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % len(pts)]
            if y1 == y2:
                continue
            edges.append((min(y1, y2), max(y1, y2), x1, y1, x2, y2))
        y0 = max(0, int(math.floor(min(e[0] for e in edges))))
        y1 = min(self.h, int(math.ceil(max(e[1] for e in edges))))
        for y in range(y0, y1):
            scan = y + 0.5
            xs = []
            for lo, hi, xa, ya, xb, yb in edges:
                if lo <= scan < hi:
                    xs.append(xa + (scan - ya) * (xb - xa) / (yb - ya))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                self.blend_run(y, int(math.ceil(xs[i] - 0.5)), int(math.ceil(xs[i + 1] - 0.5)), color)

    def stamp_disc(self, cx, cy, radius, color):
        if radius <= 0 or color is None or color[3] == 0:
            return
        r2 = radius * radius
        y0, y1 = max(0, int(cy - radius)), min(self.h, int(math.ceil(cy + radius)))
        for y in range(y0, y1):
            dy = y + 0.5 - cy
            half = math.sqrt(max(0.0, r2 - dy * dy))
            self.blend_run(y, int(math.ceil(cx - half - 0.5)), int(math.ceil(cx + half - 0.5)), color)

    def stroke_path(self, pts, width, color, closed=False):
        if len(pts) < 2 or color is None or color[3] == 0:
            return
        radius = max(0.5, width / 2.0)
        seq = list(pts) + ([pts[0]] if closed else [])
        for (xa, ya), (xb, yb) in zip(seq, seq[1:]):
            dist = math.hypot(xb - xa, yb - ya)
            steps = max(1, int(dist / max(1.0, radius * 0.9)))
            for i in range(steps + 1):
                t = i / steps
                self.stamp_disc(xa + (xb - xa) * t, ya + (yb - ya) * t, radius, color)

    def composite(self, sub, dx, dy):
        for y in range(sub.h):
            ty = y + dy
            if ty < 0 or ty >= self.h:
                continue
            srow, trow = sub.rows[y], self.rows[ty]
            for x in range(sub.w):
                a = srow[x * 4 + 3]
                if not a:
                    continue
                tx = x + dx
                if tx < 0 or tx >= self.w:
                    continue
                o = tx * 4
                if a >= 255:
                    trow[o:o + 4] = srow[x * 4:x * 4 + 4]
                else:
                    da = trow[o + 3]
                    na = a + (da * (255 - a) + 127) // 255
                    if na:
                        for i in range(3):
                            trow[o + i] = (srow[x * 4 + i] * a + trow[o + i] * da * (255 - a) // 255 + na // 2) // na
                        trow[o + 3] = na

    def to_bytes(self):
        return b"".join(bytes(r) for r in self.rows)


# ---------------------------------------------------------------- transform / path

def mat_mul(a, b):
    return (a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1],
            a[0] * b[2] + a[2] * b[3], a[1] * b[2] + a[3] * b[3],
            a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5])


def mat_point(m, x, y):
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


_TRANSFORM_RE = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")


def parse_transform(text):
    m = (1, 0, 0, 1, 0, 0)
    if not text:
        return m
    for name, argstr in _TRANSFORM_RE.findall(text):
        args = [float(a) for a in re.split(r"[\s,]+", argstr.strip()) if a]
        if name == "matrix" and len(args) == 6:
            t = tuple(args)
        elif name == "translate":
            t = (1, 0, 0, 1, args[0], args[1] if len(args) > 1 else 0)
        elif name == "scale":
            sx = args[0]
            sy = args[1] if len(args) > 1 else sx
            t = (sx, 0, 0, sy, 0, 0)
        elif name == "rotate":
            ang = math.radians(args[0])
            c, s = math.cos(ang), math.sin(ang)
            rot = (c, s, -s, c, 0, 0)
            if len(args) >= 3:
                cx, cy = args[1], args[2]
                t = mat_mul(mat_mul((1, 0, 0, 1, cx, cy), rot), (1, 0, 0, 1, -cx, -cy))
            else:
                t = rot
        elif name == "skewX":
            t = (1, 0, math.tan(math.radians(args[0])), 1, 0, 0)
        elif name == "skewY":
            t = (1, math.tan(math.radians(args[0])), 0, 1, 0, 0)
        else:
            continue
        m = mat_mul(m, t)
    return m


_PATH_TOKEN_RE = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|(-?\d*\.?\d+(?:[eE][-+]?\d+)?)")


def parse_path(d):
    """解析 path d 为折线列表 [(pts, closed), ...]。"""
    tokens = []
    for cmd, num in _PATH_TOKEN_RE.findall(d.replace(",", " ")):
        tokens.append(cmd or float(num))
    subpaths, pts, cur, start = [], [], None, None
    i = 0
    last_c, last_q = None, None

    def num():
        nonlocal i
        v = tokens[i]
        i += 1
        return v

    def emit_closed():
        if pts:
            subpaths.append((pts[:], closed))
            pts.clear()

    closed = False
    cmd = None
    while i < len(tokens):
        if isinstance(tokens[i], str):
            cmd = tokens[i]
            i += 1
            if cmd in "Zz":
                if cur and start:
                    pts.append(start)
                emit_closed()
                closed = False
                cur, start = None, None
                last_c = last_q = None
                continue
            closed = False
        if cmd is None:
            break
        rel = cmd.islower()
        c = cmd.upper()
        try:
            if c == "M":
                emit_closed()
                x, y = num(), num()
                cur = (cur[0] + x, cur[1] + y) if rel and cur else (x, y)
                start = cur
                pts.append(cur)
                cmd = "l" if rel else "L"
            elif c == "L":
                x, y = num(), num()
                cur = (cur[0] + x, cur[1] + y) if rel else (x, y)
                pts.append(cur)
            elif c == "H":
                x = num()
                cur = (cur[0] + x if rel else x, cur[1])
                pts.append(cur)
            elif c == "V":
                y = num()
                cur = (cur[0], cur[1] + y if rel else y)
                pts.append(cur)
            elif c == "C":
                x1, y1, x2, y2, x, y = num(), num(), num(), num(), num(), num()
                if rel:
                    x1, y1, x2, y2, x, y = (cur[0] + x1, cur[1] + y1, cur[0] + x2,
                                             cur[1] + y2, cur[0] + x, cur[1] + y)
                p0 = cur
                for t_i in range(1, 13):
                    t = t_i / 12.0
                    mt = 1 - t
                    px = mt ** 3 * p0[0] + 3 * mt * mt * t * x1 + 3 * mt * t * t * x2 + t ** 3 * x
                    py = mt ** 3 * p0[1] + 3 * mt * mt * t * y1 + 3 * mt * t * t * y2 + t ** 3 * y
                    pts.append((px, py))
                cur = (x, y)
                last_c = (x2, y2)
                last_q = None
            elif c == "S":
                x2, y2, x, y = num(), num(), num(), num()
                if rel:
                    x2, y2, x, y = (cur[0] + x2, cur[1] + y2, cur[0] + x, cur[1] + y)
                x1, y1 = (2 * cur[0] - last_c[0], 2 * cur[1] - last_c[1]) if last_c else cur
                p0 = cur
                for t_i in range(1, 13):
                    t = t_i / 12.0
                    mt = 1 - t
                    px = mt ** 3 * p0[0] + 3 * mt * mt * t * x1 + 3 * mt * t * t * x2 + t ** 3 * x
                    py = mt ** 3 * p0[1] + 3 * mt * mt * t * y1 + 3 * mt * t * t * y2 + t ** 3 * y
                    pts.append((px, py))
                cur = (x, y)
                last_c = (x2, y2)
                last_q = None
            elif c == "Q":
                x1, y1, x, y = num(), num(), num(), num()
                if rel:
                    x1, y1, x, y = (cur[0] + x1, cur[1] + y1, cur[0] + x, cur[1] + y)
                p0 = cur
                for t_i in range(1, 9):
                    t = t_i / 8.0
                    mt = 1 - t
                    pts.append((mt * mt * p0[0] + 2 * mt * t * x1 + t * t * x,
                                mt * mt * p0[1] + 2 * mt * t * y1 + t * t * y))
                cur = (x, y)
                last_q = (x1, y1)
                last_c = None
            elif c == "T":
                x, y = num(), num()
                if rel:
                    x, y = cur[0] + x, cur[1] + y
                x1, y1 = (2 * cur[0] - last_q[0], 2 * cur[1] - last_q[1]) if last_q else cur
                p0 = cur
                for t_i in range(1, 9):
                    t = t_i / 8.0
                    mt = 1 - t
                    pts.append((mt * mt * p0[0] + 2 * mt * t * x1 + t * t * x,
                                mt * mt * p0[1] + 2 * mt * t * y1 + t * t * y))
                cur = (x, y)
                last_q = (x1, y1)
                last_c = None
            elif c == "A":
                # 椭圆弧近似为直线到终点（回退渲染器不展开弧线）
                _rx, _ry, _rot, _laf, _sf, x, y = num(), num(), num(), num(), num(), num(), num()
                if rel:
                    x, y = cur[0] + x, cur[1] + y
                cur = (x, y)
                pts.append(cur)
                last_c = last_q = None
            else:
                break
        except (IndexError, TypeError):
            break
    emit_closed()
    return subpaths


# ---------------------------------------------------------------- 属性继承

INHERITED = ("fill", "stroke", "stroke-width", "font-size", "font-family",
             "opacity", "fill-opacity", "stroke-opacity", "text-anchor")


def style_of(element, parent):
    style = dict(parent)
    style["opacity"] = parent.get("opacity", 1.0)
    for key in INHERITED:
        if element.get(key) is not None:
            style[key] = element.get(key)
    for item in element.get("style", "").split(";"):
        if ":" in item:
            k, v = item.split(":", 1)
            style[k.strip()] = v.strip()
    return style


def paint(style, what):
    color = parse_color(style.get(what))
    if color is None:
        return None
    op = parse_opacity(style, "opacity")
    op_key = f"{what}-opacity"
    if op_key in style:
        try:
            op *= float(style[op_key])
        except ValueError:
            pass
    a = int(round(color[3] * op))
    return (color[0], color[1], color[2], a)


def stroke_width(style):
    try:
        return abs(float(str(style.get("stroke-width", 1)).replace("px", "")))
    except ValueError:
        return 1.0


# ---------------------------------------------------------------- 文本

def glyph_advance(ch, size):
    g = FONT_TABLE.get(ch)
    return ((g.get("adv") or 6.5) if g else 6.5) * size / 10.0


def draw_text(canvas, text, x, y, style, matrix):
    fill = paint(style, "fill")
    if fill is None or fill[3] == 0:
        return
    try:
        size = float(str(style.get("font-size", 16)).replace("px", ""))
    except ValueError:
        size = 16.0
    size = max(4.0, size)
    anchor = style.get("text-anchor", "start")
    widths = [glyph_advance(c, size) for c in text]
    total = sum(widths)
    if anchor == "middle":
        x -= total / 2.0
    elif anchor == "end":
        x -= total
    pen = x
    scale = size / 10.0
    for ch, w in zip(text, widths):
        g = FONT_TABLE.get(ch)
        if g and g.get("w"):
            gx, gy = g["x"], g["y"]
            for ci, col in enumerate(g["cols"]):
                for bit in range(g["h"]):
                    if col & (1 << bit):
                        px = pen + (gx + ci) * scale
                        py = y + (gy + bit) * scale
                        x0, y0 = mat_point(matrix, px, py)
                        x1, y1 = mat_point(matrix, px + scale, py + scale)
                        canvas.fill_polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], fill)
        elif not g:
            bw, bh = size * 0.55, size * 0.72
            x0, y0 = mat_point(matrix, pen, y)
            x1, y1 = mat_point(matrix, pen + bw, y + bh)
            canvas.fill_polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], fill)
        pen += w


# ---------------------------------------------------------------- 主渲染

def _ellipse_pts(cx, cy, rx, ry, n=40):
    return [(cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n))
            for i in range(n)]


def _image_href(element):
    return element.get("href") or element.get(f"{{{XLINK}}}href") or ""


def _render_svg_element(element, canvas, matrix, style):
    tag = local(element.tag)
    st = style_of(element, style)
    if tag in ("defs", "metadata", "title", "desc", "style"):
        return
    if tag == "g" or tag == "svg" or tag == "a":
        inner = mat_mul(matrix, parse_transform(element.get("transform")))
        for child in element:
            _render_svg_element(child, canvas, inner, st)
        return
    if tag == "text":
        inner = mat_mul(matrix, parse_transform(element.get("transform")))
        x, y = element.get("x", "0"), element.get("y", "0")
        try:
            px, py = float(str(x).split()[0]), float(str(y).split()[0])
        except (ValueError, IndexError):
            px, py = 0.0, 0.0
        content = "".join(element.itertext())
        draw_text(canvas, content, px, py, st, inner)
        return
    fill = paint(st, "fill") if tag not in ("line", "polyline") else None
    stroke = paint(st, "stroke")
    sw = stroke_width(st)
    shape = []
    transform = mat_mul(matrix, parse_transform(element.get("transform")))
    if tag == "rect":
        try:
            x = float(element.get("x", 0)); y = float(element.get("y", 0))
            w = float(element.get("width", 0)); h = float(element.get("height", 0))
        except ValueError:
            return
        if w <= 0 or h <= 0:
            return
        rx = float(element.get("rx", element.get("ry", 0)) or 0)
        ry = float(element.get("ry", element.get("rx", 0)) or 0)
        rx, ry = min(rx, w / 2), min(ry, h / 2)
        if rx <= 0 or ry <= 0:
            shape = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        else:
            shape = []
            for cx, cy, a0 in ((x + w - rx, y + ry, -90), (x + w - rx, y + h - ry, 0),
                               (x + rx, y + h - ry, 90), (x + rx, y + ry, 180)):
                for k in range(7):
                    ang = math.radians(a0 + k * 90 / 6)
                    shape.append((cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
        closed = True
    elif tag == "circle":
        try:
            cx, cy, r = float(element.get("cx", 0)), float(element.get("cy", 0)), float(element.get("r", 0))
        except ValueError:
            return
        shape, closed = _ellipse_pts(cx, cy, r, r), True
    elif tag == "ellipse":
        try:
            shape = _ellipse_pts(float(element.get("cx", 0)), float(element.get("cy", 0)),
                                 float(element.get("rx", 0)), float(element.get("ry", 0)))
        except ValueError:
            return
        closed = True
    elif tag == "line":
        try:
            shape = [(float(element.get("x1", 0)), float(element.get("y1", 0))),
                     (float(element.get("x2", 0)), float(element.get("y2", 0)))]
        except ValueError:
            return
        closed = False
    elif tag in ("polyline", "polygon"):
        try:
            nums = [float(v) for v in re.split(r"[\s,]+", (element.get("points") or "").strip()) if v]
            shape = list(zip(nums[0::2], nums[1::2]))
        except ValueError:
            return
        closed = tag == "polygon"
    elif tag == "path":
        for pts, closed_p in parse_path(element.get("d", "")):
            mapped = [mat_point(transform, px, py) for px, py in pts]
            if closed_p and len(mapped) > 2 and fill and fill[3]:
                canvas.fill_polygon(mapped, fill)
            if stroke and stroke[3]:
                canvas.stroke_path(mapped, sw, stroke, closed=closed_p)
        return
    elif tag == "image":
        href = _image_href(element)
        try:
            x = float(element.get("x", 0)); y = float(element.get("y", 0))
            w = float(element.get("width", 0)); h = float(element.get("height", 0))
        except ValueError:
            return
        if w <= 0 or h <= 0:
            return
        p0 = mat_point(transform, x, y)
        p1 = mat_point(transform, x + w, y + h)
        ix0, iy0 = min(p0[0], p1[0]), min(p0[1], p1[1])
        iw, ih = abs(p1[0] - p0[0]), abs(p1[1] - p0[1])
        if iw < 1 or ih < 1:
            return
        try:
            if href.startswith("data:image/svg+xml"):
                payload = base64.b64decode(href.split(";base64,", 1)[1]) if ";base64," in href \
                    else __import__("urllib.parse", fromlist=["parse"]).unquote(href.split(",", 1)[1]).encode()
                sub = render_svg_bytes(payload, int(round(iw)), int(round(ih)))
                canvas.composite(sub, int(round(ix0)), int(round(iy0)))
            elif href.startswith("data:image/png"):
                payload = base64.b64decode(href.split(";base64,", 1)[1])
                sw_, sh_, pixels = decode_png(payload)
                sub = Canvas(sw_, sh_)
                sub.rows = [bytearray(pixels[y * sw_ * 4:(y + 1) * sw_ * 4]) for y in range(sh_)]
                canvas.composite(sub, int(round(ix0)), int(round(iy0)))
            else:
                # JPEG 等无法无依赖解码：画占位框与对角线，明确表示回退限制
                box = [(ix0, iy0), (ix0 + iw, iy0), (ix0 + iw, iy0 + ih), (ix0, iy0 + ih)]
                canvas.stroke_path(box + [box[0]], max(1.0, min(iw, ih) * 0.02), (150, 150, 150, 255), closed=True)
                canvas.stroke_path([(ix0, iy0), (ix0 + iw, iy0 + ih)], 1.0, (150, 150, 150, 255))
                canvas.stroke_path([(ix0 + iw, iy0), (ix0, iy0 + ih)], 1.0, (150, 150, 150, 255))
        except Exception:
            pass
        return
    else:
        for child in element:
            _render_svg_element(child, canvas, transform, st)
        return
    mapped = [mat_point(transform, px, py) for px, py in shape]
    if closed and fill and fill[3]:
        canvas.fill_polygon(mapped, fill)
    if stroke and stroke[3]:
        canvas.stroke_path(mapped, sw, stroke, closed=closed)


def render_svg_bytes(data, target_w, target_h):
    root = ET.fromstring(data)
    vb = (root.get("viewBox") or "").replace(",", " ").split()
    if len(vb) == 4:
        vx, vy, vw, vh = (float(v) for v in vb)
    else:
        vx = vy = 0.0
        vw, vh = float(target_w), float(target_h)
    if vw <= 0 or vh <= 0:
        raise ValueError("bad viewBox")
    sx, sy = target_w / vw, target_h / vh
    base = (sx, 0, 0, sy, -vx * sx, -vy * sy)
    canvas = Canvas(target_w, target_h)
    _render_svg_element(root, canvas, base, {})
    return canvas


def length_px(value):
    if value is None:
        return None
    text = str(value).strip()
    units = {"px": 1, "": 1, "in": 96, "cm": 96 / 2.54, "mm": 96 / 25.4, "pt": 96 / 72}
    for unit in ("cm", "mm", "px", "in", "pt"):
        if text.endswith(unit):
            return float(text[:-len(unit)]) * units[unit]
    return float(text)


def render_file(svg_path, png_path, scale=2.0):
    data = Path(svg_path).read_bytes()
    root = ET.fromstring(data)
    try:
        width, height = length_px(root.get("width")), length_px(root.get("height"))
    except (ValueError, TypeError):
        width = height = None
    if not width or not height or width <= 0 or height <= 0:
        vb = (root.get("viewBox") or "").replace(",", " ").split()
        if len(vb) == 4:
            width, height = float(vb[2]), float(vb[3])
    if not width or not height or width <= 0 or height <= 0:
        raise ValueError("SVG needs positive width/height or viewBox")
    tw, th = max(1, round(width * scale)), max(1, round(height * scale))
    canvas = render_svg_bytes(data, tw, th)
    write_png(png_path, tw, th, canvas.to_bytes())
    return {"path": Path(png_path).name, "width_px": tw, "height_px": th, "scale": scale,
            "renderer": "builtin-fallback",
            "note": "approximate stdlib rasterizer: no AA/gradients/clips; text via bitmap font"}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("svg")
    ap.add_argument("png")
    ap.add_argument("--scale", type=float, default=2.0)
    args = ap.parse_args()
    info = render_file(args.svg, args.png, args.scale)
    print(info)
