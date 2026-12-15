#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""发照片前把定位信息抹掉，改的是文件里真实的字节。

ExifTool 那类工具的隐私用法是删除指定或全部元数据；这里只做图片，
并且默认写新文件、不覆盖原图。GPS 单独删时只摘掉 IFD0 里的 GPS 指针
(tag 0x8825)，别的 EXIF 原样留着；整段删就把 APP1/Exif、XMP、IPTC、
注释这些段一起拿掉。不重新编码图像，压缩数据一个字节不动。
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

DROP_MARKERS = {0xE1, 0xE2, 0xED, 0xFE}  # APP1/APP2/APP13/COM
EXIF_HEAD = b"Exif\x00\x00"


def _markers(data: bytes):
    """逐段走 JPEG，返回 [(marker, 段起始, 段结束)]；出错返回 None。"""
    if not data.startswith(b"\xff\xd8"):
        return None
    out = []
    i = 2
    n = len(data)
    while i < n - 1:
        if data[i] != 0xFF:
            return None
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        m = data[i]
        i += 1
        if m == 0xD9 or m == 0xDA:  # EOI 或 SOS，后面是压缩流
            out.append((m, i - 2, n))
            break
        if m in (0x01,) or 0xD0 <= m <= 0xD7:
            continue
        if i + 2 > n:
            return None
        ln = struct.unpack_from(">H", data, i)[0]
        if ln < 2 or i + ln > n:
            return None
        out.append((m, i - 2, i + ln))
        i += ln
    return out


def strip_gps_ifd(payload: bytes) -> bytes | None:
    """只摘 GPS IFD 指针，返回新的 APP1 段内容；没有 GPS 就原样返回。"""
    if not payload.startswith(EXIF_HEAD):
        return payload
    tiff = payload[len(EXIF_HEAD):]
    if len(tiff) < 8:
        return payload
    endian = "<" if tiff[:2] == b"II" else (">" if tiff[:2] == b"MM" else None)
    if endian is None:
        return payload
    ifd0 = struct.unpack_from(endian + "I", tiff, 4)[0]
    if ifd0 + 2 > len(tiff):
        return payload
    count = struct.unpack_from(endian + "H", tiff, ifd0)[0]
    start = ifd0 + 2
    end = start + count * 12
    if end + 4 > len(tiff):
        return payload
    entries = [tiff[start + j * 12:start + (j + 1) * 12]
               for j in range(count)]
    kept = [e for e in entries
            if struct.unpack_from(endian + "H", e, 0)[0] != 0x8825]
    if len(kept) == count:
        return payload
    body = struct.pack(endian + "H", len(kept)) + b"".join(kept) + tiff[end:]
    # tiff[:ifd0] 里含 TIFF 头和 IFD0 偏移量，丢掉它新文件会指向错位置
    return EXIF_HEAD + tiff[:ifd0] + body


def strip_jpeg(data: bytes, gps_only: bool) -> tuple[bytes, list[str]]:
    ms = _markers(data)
    if ms is None:
        raise ValueError("不是能解析的 JPEG 段结构")
    out = bytearray(data[:2])
    dropped = []
    for m, s, e in ms:
        seg = data[s:e]
        if m == 0xDA or m == 0xD9:
            out += seg
            continue
        if gps_only:
            payload = seg[4:]
            if m == 0xE1 and payload.startswith(EXIF_HEAD):
                new = strip_gps_ifd(payload)
                if new != payload:
                    dropped.append("GPS IFD")
                    ln = len(new) + 2
                    out += bytes([0xFF, 0xE1]) + struct.pack(">H", ln) + new
                    continue
            out += seg
            continue
        if m in DROP_MARKERS:
            payload = seg[4:]
            what = "Exif/APP1" if m == 0xE1 and payload.startswith(EXIF_HEAD) \
                else "0x%02X 段" % m
            dropped.append(what)
            continue
        out += seg
    return bytes(out), dropped


def strip_png(data: bytes, gps_only: bool) -> tuple[bytes, list[str]]:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("不是 PNG")
    out = bytearray(data[:8])
    dropped = []
    i = 8
    while i + 8 <= len(data):
        ln = struct.unpack_from(">I", data, i)[0]
        typ = data[i + 4:i + 8]
        end = i + 12 + ln
        if end > len(data):
            break
        if typ in (b"eXIf", b"iTXt", b"tEXt", b"zTXt") and not gps_only:
            dropped.append(typ.decode("ascii", "replace"))
        elif typ == b"eXIf" and gps_only:
            dropped.append("eXIf")
        else:
            out += data[i:end]
        i = end
        if typ == b"IEND":
            break
    return bytes(out), dropped


def process(src: Path, dst: Path, gps_only: bool) -> tuple[int, list[str]]:
    data = src.read_bytes()
    ext = src.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        new, dropped = strip_jpeg(data, gps_only)
    elif ext == ".png":
        new, dropped = strip_png(data, gps_only)
    else:
        raise ValueError("只处理 JPEG 和 PNG，别的格式不假装能清")
    if dst == src:
        raise ValueError("输出不能覆盖原文件")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(new)
    return len(data) - len(new), dropped


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mendkit privacy",
                                description="抹掉照片里的 EXIF/GPS，改的是真实字节")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--gps-only", action="store_true",
                   help="只摘 GPS 指针，保留其它 EXIF")
    p.add_argument("-o", "--outdir", type=Path, help="输出目录，默认 原名.clean 后缀")
    p.add_argument("--verify", action="store_true", help="只报告会删什么，不写文件")
    a = p.parse_args(argv)
    ok = 0
    for src in a.files:
        if not src.is_file():
            print("不是文件: " + str(src), file=sys.stderr)
            continue
        if a.outdir:
            dst = a.outdir / src.name
        else:
            dst = src.with_name(src.stem + ".clean" + src.suffix)
        try:
            if a.verify:
                data = src.read_bytes()
                _, dropped = (strip_jpeg(data, a.gps_only)
                              if src.suffix.lower() in (".jpg", ".jpeg")
                              else strip_png(data, a.gps_only))
                saved = 0
            else:
                saved, dropped = process(src, dst, a.gps_only)
        except (ValueError, OSError) as e:
            print(str(src) + ": " + str(e), file=sys.stderr)
            continue
        what = "、".join(dropped) if dropped else "没有可删的元数据"
        print("%s -> %s：%s，少 %d 字节" %
              (src, dst if not a.verify else "(仅检查)", what, saved))
        ok += 1
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
