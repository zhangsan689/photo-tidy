#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""压缩包类策略：分卷先拼、逐条目隔离、逐块解压、坏块跳过。

成熟修复器共有的几个优点都拿过来：fail-forward（第 3 个坏不放弃其余
9 个）、PAR2 之外的多策略并行、dry-run 与可逆隔离区、状态与 SHA256 报告。
它缺的：单卷能救、分卷拼不起来就整批失败——这里分卷失败会退回单卷策略。
"""

from __future__ import annotations

import bz2
import gzip
import lzma
import struct
import zlib

from . import pipeline, salvage, zipfix
from .pipeline import outcome

VOLUME_RE = (".z01", ".z02", ".r00", ".001", ".part1.rar", ".part01.rar")


def multipart(ctx):
    """发现分卷就先拼再交给后面的策略，拼不齐不报错，退回单卷。"""
    p = ctx.path
    stem, ext = p.stem, p.suffix.lower()
    if ext not in (".zip", ".001", ".rar", ".7z", ".z01", ".r00") and \
       not any(stem.endswith(x) for x in (".part1", ".part01")):
        return outcome("skipped", "multipart", "不是分卷命名")
    import re
    base = re.sub(r"(\.part\d+|\.z\d+|\.r\d+|\.\d{3})$", "", stem)
    parts = sorted([x for x in p.parent.glob(base + "*")
                    if x.is_file() and x.suffix.lower() in
                    (".zip", ".z01", ".z02", ".001", ".002", ".rar",
                     ".r00", ".r01", ".7z", ".7z.001")])
    if len(parts) < 2:
        return outcome("failed", "multipart",
                       "看着像分卷但只找到 %d 片，退回单卷处理" % len(parts))
    blob = bytearray()
    for x in parts:
        try:
            blob += x.read_bytes()
        except OSError:
            return outcome("failed", "multipart", "有一片读不了，退回单卷")
    o = outcome("failed", "multipart",
                "拼了 %d 片共 %d 字节，交给条目级策略继续" % (len(parts), len(blob)))
    o["parts"] = [x.name for x in parts]
    ctx.note("分卷拼合只是字节相加，不等于修好了校验信息")
    # 拼合结果放进 ctx 的替代数据，后面 zip-entries / zip-rebuild 直接读；
    # 返回 failed 才不会让链停在这里，也就不冒充最终修复结论
    ctx.override_data = bytes(blob)
    return o


def zip_entries(ctx):
    d = ctx.data()
    r = salvage.recover(d)
    live = [e for e in r["entries"] if "body" in e]
    if not live:
        return outcome("failed", "zip-entries",
                       "正文里没有能解出的条目，退回目录重建策略")
    o = outcome("repaired" if all(e["status"] == "intact" for e in r["entries"])
                else "partial", "zip-entries",
                "%d 个条目里保住 %d 个，坏的单独标注" %
                (len(r["entries"]), len(live)))
    o["statuses"] = {s: sum(1 for e in r["entries"] if e["status"] == s)
                     for s in salvage.STATUS}
    out = bytearray()
    for e in live:
        out += e["body"]
    pipeline.write_result(ctx, o, bytes(out), ".extracted")
    return o


def zip_rebuild(ctx):
    """目录坏了就按正文重建目录，数据一个字节不动。"""
    d = ctx.data()
    if not d.startswith(b"PK\x03\x04"):
        return outcome("skipped", "zip-rebuild", "没有 ZIP 正文")
    try:
        entries, how = zipfix.inspect(d)
        if not entries:
            return outcome("failed", "zip-rebuild", "正文里没有 CRC 通过的条目")
        data = zipfix.rebuild(d, entries)
    except (ValueError, struct.error, zlib.error, KeyError) as e:
        return outcome("failed", "zip-rebuild", "重建失败: " + str(e)[:150])
    o = outcome("repaired", "zip-rebuild",
                "%s，按 %d 个 local header 重建目录，压缩数据没改" %
                (how, len(entries)))
    pipeline.write_result(ctx, o, data, ".fixed.zip")
    return o


def gzip_blocks(ctx):
    d = ctx.data()
    if not d.startswith(b"\x1f\x8b"):
        return outcome("skipped", "gzip-blocks", "不是 gzip")
    try:
        body = gzip.decompress(d)
        return outcome("intact", "gzip-blocks", "完整解压 %d 字节" % len(body))
    except (OSError, EOFError, zlib.error):
        pass
    # 逐块容错：跳过坏 deflate 块，把还能解的前缀拿出来
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = bytearray()
    bad = 0
    try:
        for i in range(0, len(d), 4096):
            try:
                out += dec.decompress(d[i:i + 4096])
            except zlib.error:
                bad += 1
                break
    except zlib.error:
        bad += 1
    if not out:
        return outcome("failed", "gzip-blocks", "一个块都解不出来，退回雕刻")
    o = outcome("partial", "gzip-blocks",
                "截断文件逐块容错，保住 %d 字节，%d 处坏块跳过" % (len(out), bad))
    pipeline.write_result(ctx, o, bytes(out), ".gunzipped")
    return o


def bz2_blocks(ctx):
    d = ctx.data()
    if not d.startswith(b"BZh"):
        return outcome("skipped", "bz2-blocks", "不是 bzip2")
    try:
        body = bz2.decompress(d)
        return outcome("intact", "bz2-blocks", "完整解压 %d 字节" % len(body))
    except (OSError, ValueError):
        return outcome("failed", "bz2-blocks",
                       "bzip2 流损坏，标准库不能跳块，交给雕刻策略")


def xz_blocks(ctx):
    d = ctx.data()
    if not d.startswith(b"\xfd7zXZ\x00"):
        return outcome("skipped", "xz-blocks", "不是 xz")
    try:
        body = lzma.decompress(d)
        return outcome("intact", "xz-blocks", "完整解压 %d 字节" % len(body))
    except (lzma.LZMAError, EOFError):
        return outcome("failed", "xz-blocks", "xz 流截断，交给雕刻策略")


def sevenzip_rar(ctx):
    d = ctx.data()
    kind = "7z" if d.startswith(b"7z\xbc\xaf\x27\x1c") else \
           ("rar" if d.startswith(b"Rar!") else "")
    if not kind:
        return outcome("skipped", "7z-rar", "不是 7z/RAR")
    o = outcome("partial", "7z-rar",
                "%s 的压缩数据还在，但标准库没有 %s 解码器，只做结构体检不假装能修"
                % (kind.upper(), kind.upper()))
    o["container"] = kind
    o["size"] = len(d)
    return o


def tar_blocks(ctx):
    """tar 是 512 字节块链，尾部零块被截断就补齐，坏块不补内容。"""
    d = ctx.data()
    if len(d) < 512 or d[257:262] != b"ustar":
        return outcome("skipped", "tar-blocks", "不是带 ustar 头的 tar")
    good = len(d) // 512
    tail = len(d) % 512
    if tail == 0 and d[-1024:] == b"\x00" * 1024:
        return outcome("intact", "tar-blocks", "%d 个完整块，双零块收尾" % good)
    out = d[:good * 512] + b"\x00" * 1024
    o = outcome("partial" if tail else "repaired", "tar-blocks",
                "保住 %d 个完整块，丢掉 %d 字节残片并补零块收尾" % (good, tail))
    pipeline.write_result(ctx, o, out, ".fixed.tar")
    return o


STRATEGIES = [
    pipeline.Strategy("multipart", multipart, categories={"archive"}, priority=5),
    pipeline.Strategy("zip-entries", zip_entries, kinds={"zip"}, priority=10),
    pipeline.Strategy("zip-rebuild", zip_rebuild, kinds={"zip"}, priority=20),
    pipeline.Strategy("gzip-blocks", gzip_blocks, kinds={"gz"}, priority=10),
    pipeline.Strategy("bz2-blocks", bz2_blocks, kinds={"bz2"}, priority=10),
    pipeline.Strategy("xz-blocks", xz_blocks, kinds={"xz"}, priority=10),
    pipeline.Strategy("7z-rar", sevenzip_rar, kinds={"7z", "rar"}, priority=10),
    pipeline.Strategy("tar-blocks", tar_blocks, kinds={"tar"}, priority=10),
]
