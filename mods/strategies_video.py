#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""视频类策略：moov 检测、索引重建、块链、逐包隔离。

untrunc 那类工具专治 MP4 的 moov atom 丢失，但要一个健康参考视频、
还常绑死某个旧版 ffmpeg。这里把「需要参考」做成可选项：先自动在同目录
找同 brand 的健康文件当参考，找不到就退到重封装，再退到魔数雕刻，
每一步都不抛异常。缺工具只是少一条策略，不是整批失败。
"""

from __future__ import annotations

import struct
import subprocess

from . import formats, pipeline, salvage
from .pipeline import outcome


def atoms(d: bytes):
    out, i = [], 0
    while i + 8 <= len(d):
        sz = struct.unpack_from(">I", d, i)[0]
        typ = d[i + 4:i + 8]
        if sz == 1 and i + 16 <= len(d):
            sz = struct.unpack_from(">Q", d, i + 8)[0]
            hdr = 16
        else:
            hdr = 8
        if sz == 0:
            # size=0 表示这个 atom 一直延伸到文件尾，是合法写法
            sz = len(d) - i
        if sz < hdr or i + sz > len(d):
            out.append({"type": typ, "start": i, "size": -1, "bad": True})
            break
        out.append({"type": typ, "start": i, "size": sz, "bad": False})
        i += sz
    return out


def iso_bmff(ctx):
    d = ctx.data()
    a = atoms(d)
    types = [x["type"] for x in a]
    frag = b"moof" in d[:65536]
    if frag:
        return outcome("intact", "iso-bmff",
                       "分片 MP4（有 moof），天然抗截断，不需要重建 moov")
    if b"moov" in types and not any(x["bad"] for x in a):
        o = outcome("intact", "iso-bmff", "moov 在，索引完整")
        o["atoms"] = [t.decode("ascii", "replace") for t in types]
        return o
    o = outcome("partial", "iso-bmff",
                "moov 缺失或 atom 长度坏了，媒体数据还在但播放器读不到")
    o["atoms"] = [t.decode("ascii", "replace") for t in types]
    o["has_mdat"] = b"mdat" in types
    # 优先用 ffmpeg 重封装重建索引；没有工具就只报告，不假装修好
    enc = ctx.ffmpeg
    if enc:
        dst = ctx.dest(".remux")
        if ctx.yes:
            try:
                r = subprocess.run([enc, "-y", "-v", "error", "-i", str(ctx.path),
                                    "-c", "copy", str(dst)],
                                   capture_output=True, timeout=300)
                if r.returncode == 0 and dst.exists() and dst.stat().st_size:
                    o["outputs"].append(str(dst))
                    o["sha256"] = pipeline.sha(dst.read_bytes())
                    o["bytes"] = dst.stat().st_size
                    o["strategy"] = "iso-bmff-remux"
                    o["reason"] = "用 ffmpeg 重封装重建了索引，媒体流没重编码"
                    o["status"] = "repaired"
                    return o
                o["note"] = "ffmpeg 重封装没成功: " + r.stderr.decode("utf-8", "replace")[:150]
            except (OSError, subprocess.SubprocessError) as e:
                o["note"] = "ffmpeg 不可用，跳过重封装: " + str(e)[:150]
        else:
            o["note"] = "预演：加 --yes 会试 ffmpeg -c copy 重封装"
    else:
        o["note"] = "本机没有 ffmpeg，重封装这条走不了，交给后面的雕刻策略"
    ref = ctx.reference or _find_reference(ctx)
    if ref and ref.exists() and ref != ctx.path:
        o["reference"] = str(ref)
        o["note"] = (o.get("note", "") +
                     "；可参考同 brand 健康文件 " + ref.name).strip("；")
    # 没产出任何结果就不能算成功停链，否则后面的雕刻策略永远轮不到
    if not o.get("outputs"):
        info = o.get("note", "")
        o["status"] = "failed"
        o["reason"] = o["reason"] + ("；" + info if info else "")
        o["note"] = ""
        ctx.note(info)
    return o


def _find_reference(ctx):
    """自动在同目录找同 brand 的健康文件，不劳用户手填。"""
    brand = b""
    try:
        head = ctx.path.open("rb").read(16)
        if head[4:8] == b"ftyp":
            brand = head[8:12]
    except OSError:
        return None
    for p in sorted(ctx.path.parent.glob("*")):
        if p == ctx.path or not p.is_file():
            continue
        try:
            with p.open("rb") as f:
                h = f.read(16)
            if h[4:8] == b"ftyp" and h[8:12] == brand:
                with p.open("rb") as f:
                    if b"moov" in f.read(2 * 1024 * 1024):
                        return p
        except OSError:
            continue
    return None


def ebml(ctx):
    d = ctx.data()
    if not d.startswith(b"\x1a\x45\xdf\xa3"):
        return outcome("skipped", "ebml", "不是 EBML")
    cues = b"Cues" in d[:2 * 1024 * 1024] or b"\x1c\x53\xbb\x6b" in d[:2 * 1024 * 1024]
    seg = b"\x18\x53\x80\x67" in d[:4096]
    o = outcome("intact", "ebml", "有 Segment" + ("，有 Cues 索引" if cues else ""))
    if not seg:
        o["status"] = "partial"
        o["reason"] = "Segment 头没找到，可能是截断的 MKV/WebM"
    elif not cues:
        o["status"] = "partial"
        o["reason"] = "缺 Cues 索引，能播但拖动会卡；ffmpeg 重封装可重建"
        if ctx.ffmpeg and ctx.yes:
            dst = ctx.dest(".remux")
            try:
                r = subprocess.run([ctx.ffmpeg, "-y", "-v", "error", "-i",
                                    str(ctx.path), "-c", "copy", str(dst)],
                                   capture_output=True, timeout=300)
                if r.returncode == 0 and dst.exists():
                    o.update(status="repaired", reason="重封装重建了 Cues")
                    o["outputs"].append(str(dst))
            except (OSError, subprocess.SubprocessError):
                pass
    o["has_cues"] = cues
    return o


def riff_avi(ctx):
    d = ctx.data()
    if not d.startswith(b"RIFF") or d[8:12] not in (b"AVI ", b"AVIX"):
        return outcome("skipped", "riff-avi", "不是 RIFF AVI")
    out = bytearray(d[:12])
    i, chunks, bad = 12, 0, 0
    while i + 8 <= len(d):
        sz = struct.unpack_from("<I", d, i + 4)[0]
        end = i + 8 + sz
        if end > len(d):
            bad += 1
            break
        out += d[i:end]
        i = end + (sz & 1)
        chunks += 1
    idx = b"idx1" in d[:65536]
    struct.pack_into("<I", out, 4, len(out) - 8)
    o = outcome("intact", "riff-avi", "%d 个块，idx1 %s" %
                (chunks, "在" if idx else "不在"))
    if bad:
        o.update(status="partial", reason="尾块不完整，重算了 RIFF 长度，保住 %d 块" % chunks)
        pipeline.write_result(ctx, o, bytes(out))
    elif not idx:
        o.update(status="partial", reason="缺 idx1 索引，播放能开但拖动不便")
    return o


def ts_packets(ctx):
    d = ctx.data()
    if len(d) < 188 * 2 or d[0] != 0x47:
        return outcome("skipped", "ts-packets", "不是 188 字节 TS 包")
    good, bad, out = 0, 0, bytearray()
    i = 0
    while i + 188 <= len(d):
        if d[i] == 0x47:
            out += d[i:i + 188]
            good += 1
            i += 188
        else:
            bad += 1
            nxt = d.find(b"\x47", i + 1)
            if nxt < 0:
                break
            i = nxt
    if good == 0:
        return outcome("failed", "ts-packets", "没有对齐的 TS 包")
    o = outcome("intact", "ts-packets", "%d 个 188 字节包" % good)
    if bad:
        o.update(status="partial", reason="%d 处失步，逐包隔离保住 %d 个" % (bad, good))
        pipeline.write_result(ctx, o, bytes(out))
    return o


def flv_tags(ctx):
    d = ctx.data()
    if not d.startswith(b"FLV\x01"):
        return outcome("skipped", "flv-tags", "不是 FLV")
    i, tags, bad = 9 + 4, 0, 0
    while i + 15 <= len(d):
        sz = int.from_bytes(d[i + 5:i + 8], "big")
        total = 11 + sz + 4
        if i + total > len(d):
            bad += 1
            break
        tags += 1
        i += total
    o = outcome("intact", "flv-tags", "%d 个 FLV tag" % tags)
    if bad:
        o.update(status="partial", reason="末尾 tag 被截断，前面 %d 个可用" % tags)
    return o


def carve_fallback(ctx):
    """最后一道：目录信息全毁时按魔数从原始字节切块。"""
    try:
        d = ctx.data()
    except OSError as e:
        return outcome("failed", "magic-carve", "读不了: " + str(e))
    found = salvage.carve(d)
    if not found:
        return outcome("failed", "magic-carve", "字节里没有任何可识别的文件头")
    body = b"".join(x["body"] for x in found)
    o = outcome("partial", "magic-carve",
                "索引全毁，按魔数切出 %d 块，都是推断出来的，不保证能打开" % len(found))
    o["carved"] = [{"name": x["name"], "bytes": len(x["body"])} for x in found]
    pipeline.write_result(ctx, o, body, ".carved")
    return o


STRATEGIES = [
    pipeline.Strategy("iso-bmff", iso_bmff,
                      kinds={"mp4", "m4v", "mov", "3gp", "m4a", "heic",
                             "heif", "avif"}, priority=10),
    pipeline.Strategy("ebml", ebml, kinds={"mkv"}, priority=10),
    pipeline.Strategy("riff-avi", riff_avi, kinds={"avi"}, priority=10),
    pipeline.Strategy("ts-packets", ts_packets, kinds={"ts"}, priority=10),
    pipeline.Strategy("flv-tags", flv_tags, kinds={"flv"}, priority=10),
    pipeline.Strategy("magic-carve", carve_fallback, priority=90),
]
