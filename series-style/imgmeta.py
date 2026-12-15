#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""imgmeta.py — 零依赖图像元数据读取（仅 Python 标准库）。

返回 (width_px, height_px)。不解码像素数据。不识别时抛出 ValueError。
"""
import struct


def _png_size(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG signature")
    if data[12:16] != b"IHDR":
        raise ValueError("PNG missing IHDR")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def _gif_size(data):
    if data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("not a GIF signature")
    width, height = struct.unpack("<HH", data[6:10])
    return width, height


_SOF_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _jpeg_size(data):
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG signature")
    pos = 2
    n = len(data)
    while pos + 4 <= n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        seg_len = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if seg_len < 2:
            raise ValueError("bad JPEG segment length")
        if marker in _SOF_MARKERS:
            if pos + 9 > n:
                raise ValueError("truncated JPEG SOF")
            height, width = struct.unpack(">HH", data[pos + 5:pos + 9])
            return width, height
        pos += 2 + seg_len
    raise ValueError("JPEG missing SOF marker")


def _webp_size(data):
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("not a WebP RIFF signature")
    fourcc = data[12:16]
    if fourcc == b"VP8X":
        w = int.from_bytes(data[24:27], "little") + 1
        h = int.from_bytes(data[27:30], "little") + 1
        return w, h
    if fourcc == b"VP8 ":
        if data[23:26] != b"\x9d\x01\x2a":
            raise ValueError("bad VP8 keyframe signature")
        w = struct.unpack("<H", data[26:28])[0] & 0x3FFF
        h = struct.unpack("<H", data[28:30])[0] & 0x3FFF
        return w, h
    if fourcc == b"VP8L":
        b0, b1, b2, b3 = data[21:25]
        bits = b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
        w = (bits & 0x3FFF) + 1
        h = ((bits >> 14) & 0x3FFF) + 1
        return w, h
    raise ValueError(f"unsupported WebP chunk {fourcc!r}")


_READERS = {
    b"\x89PNG": _png_size,
    b"GIF8": _gif_size,
    b"\xff\xd8": _jpeg_size,
    b"RIFF": _webp_size,
}


def image_size_from_bytes(data):
    for prefix, reader in _READERS.items():
        if data[:len(prefix)] == prefix:
            width, height = reader(data)
            if width <= 0 or height <= 0:
                raise ValueError(f"non-positive dimensions {width}x{height}")
            return width, height
    raise ValueError("unrecognized image format")


def image_size(path):
    with open(path, "rb") as fh:
        head = fh.read(64)
        if head[:4] == b"RIFF" or head[:2] == b"\xff\xd8":
            # RIFF/WebP 需读全文件头；JPEG 的 SOF 段可能在文件前部任意位置
            data = head + fh.read(8 * 1024 * 1024)
        else:
            data = head
    return image_size_from_bytes(data)
