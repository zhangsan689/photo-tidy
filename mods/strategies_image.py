#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图片类策略：JPEG 段链、PNG chunk CRC 重算，坏数据区不补。

Czkawka 那类工具能找出打不开的损坏文件，但只报不修；这里把「找出来」
和「能修的顺手修」接在一起，修不了就明说，不把缺 EOI 说成已恢复画质。
"""

from __future__ import annotations

import struct
import zlib

from . import pipeline, privacy
from .pipeline import outcome


def jpeg_segments(ctx):
    d = ctx.data()
    ms = privacy._markers(d)
    if ms is None:
        return outcome("failed", "jpeg-segments", "JPEG 段结构读不了，退回雕刻")
    bad = [m for m, s, e in ms if e > len(d)]
    # _markers 遇到 SOS 就把剩余字节整体收成一段，EOI 不会单列出来，
    # 所以直接看文件尾，不从段表里找
    has_eoi = d.endswith(b"\xff\xd9") or d.rstrip(b"\xff").endswith(b"\xff\xd9")
    has_sos = any(m == 0xDA for m, s, e in ms)
    if has_eoi and has_sos and not bad:
        return outcome("intact", "jpeg-segments", "%d 个段，SOS/EOI 齐全" % len(ms))
    if not has_sos:
        return outcome("failed", "jpeg-segments", "没有扫描数据段，只剩个头")
    out = bytearray(d)
    if not has_eoi:
        out += b"\xff\xd9"
    o = outcome("repaired" if not bad else "partial", "jpeg-segments",
                "补上 EOI 结束标记" + ("；有 %d 个段长度异常" % len(bad) if bad else ""))
    o["segments"] = len(ms)
    o["had_eoi"] = has_eoi
    pipeline.write_result(ctx, o, bytes(out))
    return o


def png_chunks(ctx):
    d = ctx.data()
    if not d.startswith(b"\x89PNG\r\n\x1a\n"):
        return outcome("skipped", "png-chunks", "不是 PNG")
    out, i, fixed, bad = bytearray(d[:8]), 8, 0, 0
    has_iend = False
    while i + 8 <= len(d):
        ln = struct.unpack_from(">I", d, i)[0]
        typ = d[i + 4:i + 8]
        end = i + 12 + ln
        if end > len(d):
            bad += 1
            break
        body, want = d[i + 8:i + 8 + ln], struct.unpack_from(">I", d, i + 8 + ln)[0]
        got = zlib.crc32(typ + body) & 0xFFFFFFFF
        if got != want:
            fixed += 1
        out += struct.pack(">I", ln) + typ + body + struct.pack(">I", got)
        i = end
        if typ == b"IEND":
            has_iend = True
            break
    if not fixed and not bad and has_iend:
        return outcome("intact", "png-chunks", "chunk CRC 全对，有 IEND")
    o = outcome("repaired" if not bad else "partial", "png-chunks",
                "重算 %d 个 chunk 的 CRC%s" %
                (fixed, "，末尾有 %d 个不完整 chunk" % bad if bad else ""))
    if not has_iend:
        out += struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
        o["reason"] += "，补上 IEND"
    pipeline.write_result(ctx, o, bytes(out))
    return o


def generic_image(ctx):
    """GIF/BMP/WebP/TIFF/HEIC 等只做结构体检，不假装能修压缩数据。"""
    kind = ctx.fmt.get("kind")
    d = ctx.data()
    if kind == "gif":
        ok = d[-1:] == b"\x3b"
        return outcome("intact" if ok else "partial", "image-check",
                       "GIF %s" % ("有结束符" if ok else "缺 0x3B 结束符"))
    if kind == "bmp":
        if len(d) < 54:
            return outcome("failed", "image-check", "BMP 头都没写全")
        sz = struct.unpack_from("<I", d, 2)[0]
        o = outcome("intact" if sz == len(d) else "partial", "image-check",
                    "BMP 头写 %d 字节，实际 %d" % (sz, len(d)))
        return o
    if kind in ("webp", "qoi"):
        sz = struct.unpack_from("<I", d, 4)[0] + 8 if len(d) >= 8 else 0
        return outcome("intact" if sz == len(d) else "partial", "image-check",
                       "%s 头写 %d 字节，实际 %d" % (kind.upper(), sz, len(d)))
    if kind in ("heic", "heif", "avif"):
        return outcome("intact", "image-check",
                       "ISO-BMFF 图片容器，交给 iso-bmff 策略判索引")
    return outcome("skipped", "image-check", "这类图片没有专用检查")


STRATEGIES = [
    pipeline.Strategy("jpeg-segments", jpeg_segments, kinds={"jpg"}, priority=10),
    pipeline.Strategy("png-chunks", png_chunks, kinds={"png"}, priority=10),
    pipeline.Strategy("image-check", generic_image,
                      kinds={"gif", "bmp", "webp", "tif", "ico", "heic",
                             "heif", "avif", "qoi"}, priority=40),
]
