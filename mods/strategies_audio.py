#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""音频类策略：帧级校验、VBR 头纠错、块链修复、逐页隔离。

mp3val 那类工具值得拿过来的优点是 MPEG 帧级校验和 Xing/VBRI 头纠错；
它自己也说"修好只是看起来像好的"，所以这里把这种结果标成 inferred，
不混进 repaired。缺点的部分：一条策略挂了不中止整批，交给管线退回。
"""

from __future__ import annotations

import struct
import zlib

from . import pipeline
from .pipeline import outcome

BITRATES = {
    # (version_bits, layer_bits): 比特率表 kbps
    (3, 3): [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
    (3, 2): [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
    (3, 1): [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448],
    (2, 3): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
    (2, 2): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
    (2, 1): [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256],
}
RATES = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000],
         0: [11025, 12000, 8000]}


def frame_len(head: bytes, i: int):
    if i + 4 > len(head):
        return 0
    b1, b2, b3 = head[i + 1], head[i + 2], head[i + 3]
    ver = (b1 >> 3) & 3
    layer = 4 - ((b1 >> 1) & 3)  # 3,2,1
    bri = (b2 >> 4) & 15
    sri = (b2 >> 2) & 3
    pad = (b2 >> 1) & 1
    if ver == 1 or layer == 4 or bri in (0, 15) or sri == 3:
        return 0
    key = (ver, layer)
    if key not in BITRATES:
        key = (2, layer) if ver == 0 else key
    br = BITRATES[key][bri] * 1000
    sr = RATES[ver][sri]
    if layer == 1:
        return (12 * br // sr + pad) * 4
    return 144 * br // sr + pad


def mpeg_frames(ctx):
    """MPEG 帧链：头尾垃圾、中间流错误、截断末帧、VBR 头帧数。"""
    d = ctx.data()
    i = 0
    if d.startswith(b"ID3"):
        # syncsafe：四个字节各只有低 7 位有效，& 7 会让第 3 字节丢高位
        i = 10 + (((d[6] & 0x7F) << 21) | ((d[7] & 0x7F) << 14) |
                  ((d[8] & 0x7F) << 7) | (d[9] & 0x7F))
    n = len(d)
    first = -1
    for k in range(i, min(n, i + 65536) - 4):
        if d[k] == 0xFF and (d[k + 1] & 0xE0) == 0xE0 and frame_len(d, k):
            first = k
            break
    if first < 0:
        return outcome("failed", "mpeg-frames", "找不到有效的 MPEG 帧头")
    frames, gaps, truncated = [], [], False
    k = first
    while k + 4 <= n:
        L = frame_len(d, k)
        if L <= 0:
            gaps.append((k, min(n, k + 4096)))
            k += 1
            nxt = -1
            for j in range(k, min(n, k + 65536) - 4):
                if d[j] == 0xFF and (d[j + 1] & 0xE0) == 0xE0 and frame_len(d, j):
                    nxt = j
                    break
            if nxt < 0:
                break
            gaps[-1] = (gaps[-1][0], nxt)
            k = nxt
            continue
        if k + L > n:
            truncated = True
            break
        frames.append((k, L))
        k += L
    o = outcome("intact", "mpeg-frames", "%d 个完整帧" % len(frames))
    if not frames:
        return outcome("failed", "mpeg-frames", "一个完整帧都没有")
    o["frames"] = len(frames)
    o["start"] = frames[0][0]
    body_start = frames[0][0]
    body_end = frames[-1][0] + frames[-1][1]
    # 最后一个完整帧之后的垃圾属于「尾部垃圾」，去掉就好，不算流错误；
    # 只有夹在帧与帧之间的才叫 MPEG stream error
    gaps = [g for g in gaps if g[0] < body_end]
    head_garbage = body_start - i
    tail = d[body_end:]
    tail_garbage = len(tail)
    if tail.endswith(b"TAG") and len(tail) == 128:
        tail_garbage = 0
    new = bytearray(d[:i] + d[body_start:body_end] +
                    (tail if not tail_garbage else b""))
    # Xing / VBRI 头里的帧数和字节数，按真实值重写
    xing = new.find(b"Xing", body_start - i, min(len(new), body_start - i + 2000))
    vbri = new.find(b"VBRI", body_start - i + 32, min(len(new), body_start - i + 2000))
    vbr_fixed = False
    if xing >= 0 and xing + 8 <= len(new):
        flags = struct.unpack_from(">I", new, xing + 4)[0]
        pos = xing + 8
        if flags & 1 and pos + 4 <= len(new):
            struct.pack_into(">I", new, pos, len(frames))
            pos += 4
        if flags & 2 and pos + 4 <= len(new):
            struct.pack_into(">I", new, pos, body_end - body_start)
        vbr_fixed = bool(flags & 3)
    if vbri >= 0 and vbri + 18 <= len(new):
        struct.pack_into(">I", new, vbri + 14, body_end - body_start)
        vbr_fixed = True
    changed = (new != d) or vbr_fixed
    if not changed:
        return o
    if gaps or truncated:
        o["status"] = "partial"
        o["reason"] = "有 %d 处流错误%s，只保住 %d 个完整帧，坏数据不会补" % (
            len(gaps), "、末帧被截断" if truncated else "", len(frames))
    elif vbr_fixed:
        o["status"] = "inferred"
        o["reason"] = "重写了 VBR 头的帧数/字节数，看起来像好的，音质没变好"
    else:
        o["status"] = "repaired"
        o["reason"] = "去掉头尾垃圾 %d/%d 字节" % (head_garbage, tail_garbage)
    o["frames"] = len(frames)
    o["gaps"] = len(gaps)
    o["truncated"] = truncated
    pipeline.write_result(ctx, o, bytes(new))
    return o


def wav_chunks(ctx):
    """RIFF 块链：重算长度、丢掉不完整的尾块。"""
    d = ctx.data()
    if not d.startswith(b"RIFF") or len(d) < 12 or d[8:12] != b"WAVE":
        return outcome("skipped", "wav-chunks", "不是 RIFF/WAVE")
    riff = struct.unpack_from("<I", d, 4)[0]
    out = bytearray(d[:12])
    i, fixed, dropped = 12, 0, 0
    while i + 8 <= len(d):
        fourcc, sz = d[i:i + 4], struct.unpack_from("<I", d, i + 4)[0]
        end = i + 8 + sz
        if end > len(d):
            dropped += 1
            break
        out += fourcc + struct.pack("<I", sz) + d[i + 8:end]
        i = end + (sz & 1)
    if struct.unpack_from("<I", d, 4)[0] != len(out) - 8:
        fixed = 1
        struct.pack_into("<I", out, 4, len(out) - 8)
    if not fixed and not dropped:
        return outcome("intact", "wav-chunks", "块链完整，RIFF 长度 %d" % riff)
    o = outcome("repaired" if not dropped else "partial", "wav-chunks",
                "重算 RIFF 长度，丢掉 %d 个不完整尾块" % dropped)
    pipeline.write_result(ctx, o, bytes(out))
    return o


def ogg_pages(ctx):
    """Ogg 逐页隔离：CRC 不对的页跳过，其余原样留下。"""
    d = ctx.data()
    if not d.startswith(b"OggS"):
        return outcome("skipped", "ogg-pages", "不是 Ogg")
    def crc(buf):
        c = 0
        for b in buf:
            c ^= b << 24
            for _ in range(8):
                c = ((c << 1) ^ 0x04c11db7) & 0xFFFFFFFF if c & 0x80000000 \
                    else (c << 1) & 0xFFFFFFFF
        return c
    out, i, bad, good = bytearray(), 0, 0, 0
    while i + 27 <= len(d):
        if d[i:i + 4] != b"OggS":
            break
        segs = d[i + 26]
        if i + 27 + segs > len(d):
            break
        size = sum(d[i + 27:i + 27 + segs])
        end = i + 27 + segs + size
        if end > len(d):
            break
        page = bytearray(d[i:end])
        want = struct.unpack_from("<I", page, 22)[0]
        struct.pack_into("<I", page, 22, 0)
        ok = crc(bytes(page)) == want
        struct.pack_into("<I", page, 22, want)
        if ok:
            out += page
            good += 1
        else:
            bad += 1
        i = end
    if bad == 0 and good > 0:
        return outcome("intact", "ogg-pages", "%d 个页 CRC 全对" % good)
    if good == 0:
        return outcome("failed", "ogg-pages", "没有一页 CRC 对得上")
    o = outcome("partial", "ogg-pages",
                "%d 个页保住，%d 个坏页隔离跳过" % (good, bad))
    pipeline.write_result(ctx, o, bytes(out))
    return o


def flac_blocks(ctx):
    """FLAC 元数据块链 + 帧同步，坏帧不补，只报。"""
    d = ctx.data()
    if not d.startswith(b"fLaC"):
        return outcome("skipped", "flac-blocks", "不是 FLAC")
    i, blocks, bad = 4, 0, 0
    while i + 4 <= len(d):
        h = d[i]
        ln = int.from_bytes(d[i + 1:i + 4], "big")
        last = bool(h & 0x80)
        if i + 4 + ln > len(d):
            bad += 1
            break
        blocks += 1
        i += 4 + ln
        if last:
            break
    else:
        bad += 1
    frames = 0
    j = i
    while j + 2 <= len(d):
        if d[j] == 0xFF and (d[j + 1] & 0xFE) == 0xF8:
            frames += 1
            j += 2
        else:
            j += 1
    o = outcome("intact", "flac-blocks",
                "%d 个元数据块，%d 处帧同步" % (blocks, frames))
    if bad:
        o["status"] = "partial"
        o["reason"] = "元数据块链断了，只有前面 %d 块可信" % blocks
    o["blocks"] = blocks
    o["frame_syncs"] = frames
    return o


def adts_frames(ctx):
    """AAC ADTS：帧长链检查，不看编码内容。"""
    d = ctx.data()
    i, frames, gaps = 0, 0, 0
    while i + 7 <= len(d):
        if d[i] != 0xFF or (d[i + 1] & 0xF6) != 0xF0:
            i += 1
            gaps += 1
            continue
        ln = ((d[i + 3] & 3) << 11) | (d[i + 4] << 3) | (d[i + 5] >> 5)
        if ln < 7 or i + ln > len(d):
            break
        frames += 1
        i += ln
    if frames == 0:
        return outcome("failed", "adts", "没有完整的 ADTS 帧")
    o = outcome("intact", "adts", "%d 个 ADTS 帧" % frames)
    if gaps:
        o["status"] = "partial"
        o["reason"] = "帧链里有 %d 处非帧字节，只数出 %d 帧" % (gaps, frames)
    return o


STRATEGIES = [
    pipeline.Strategy("mpeg-frames", mpeg_frames,
                      kinds={"mp3", "mp2", "mp1"}, priority=10),
    pipeline.Strategy("wav-chunks", wav_chunks, kinds={"wav"}, priority=10),
    pipeline.Strategy("ogg-pages", ogg_pages, kinds={"ogg"}, priority=10),
    pipeline.Strategy("flac-blocks", flac_blocks, kinds={"flac"}, priority=10),
    pipeline.Strategy("adts", adts_frames, kinds={"aac"}, priority=10),
]
