#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""音视频真转码，不是改扩展名。

WAV 那一套（重采样、改位深、改声道）整个写在标准库里，任何芯片都能跑。
其它格式要真编码器，本机有 ffmpeg 才做，并且用 ffprobe 核对输出编码；
没有就明说做不了，不会悄悄改个后缀交差。
"""

from __future__ import annotations

import argparse
import json
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

AUDIO_CODECS = {
    ".mp3": ("libmp3lame", "mp3"), ".m4a": ("aac", "aac"),
    ".aac": ("aac", "aac"), ".ogg": ("libvorbis", "vorbis"),
    ".opus": ("libopus", "opus"), ".flac": ("flac", "flac"),
    ".wav": ("pcm_s16le", "pcm_s16le"),
}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".avi"}


def _unpack(data: bytes, width: int) -> list[int]:
    n = len(data) // width
    if width == 1:
        return [b - 128 for b in data]
    if width == 2:
        return list(struct.unpack("<" + "h" * n, data[:n * 2]))
    out = []
    for i in range(n):
        out.append(int.from_bytes(data[i * width:(i + 1) * width], "little", signed=True))
    return out


def _pack(values: list[int], width: int) -> bytes:
    if width == 1:
        return bytes(max(0, min(255, v + 128)) for v in values)
    limit = (1 << (width * 8 - 1)) - 1
    if width == 2:
        return struct.pack("<" + "h" * len(values),
                           *[max(-limit - 1, min(limit, v)) for v in values])
    out = bytearray()
    for v in values:
        out += max(-limit - 1, min(limit, v)).to_bytes(width, "little", signed=True)
    return bytes(out)


def _frames(samples: list[int], src_ch: int, dst_ch: int,
            src_rate: int, dst_rate: int, src_w: int, dst_w: int) -> list[int]:
    n = len(samples) // src_ch
    channels = []
    for c in range(src_ch):
        channels.append(samples[c::src_ch])
    if dst_ch == 1 and src_ch > 1:
        channels = [[sum(x) // len(x) for x in zip(*channels)]]
    elif dst_ch > src_ch:
        channels = channels * dst_ch
    else:
        channels = channels[:dst_ch]
    out_len = max(1, round(n * dst_rate / src_rate))
    out = []
    scale = (1 << (8 * (dst_w - src_w))) if dst_w > src_w else 1
    shrink = (1 << (8 * (src_w - dst_w))) if src_w > dst_w else 1
    for i in range(out_len):
        pos = i * (n - 1) / max(1, out_len - 1) if out_len > 1 else 0
        lo, hi, frac = int(pos), min(int(pos) + 1, n - 1), pos - int(pos)
        for ch in channels:
            v = ch[lo] * (1 - frac) + ch[hi] * frac
            out.append(int(v * scale / shrink))
    return out


def convert_wav(src: Path, dst: Path, rate: int, width: int, channels: int) -> dict:
    with wave.open(str(src), "rb") as w:
        p = w.getparams()
        if p.comptype != "NONE":
            raise ValueError("只处理未压缩的 PCM WAV")
        raw = w.readframes(p.nframes)
    samples = _unpack(raw, p.sampwidth)
    values = _frames(samples, p.nchannels, channels, p.framerate, rate,
                     p.sampwidth, width)
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(_pack(values, width))
    return verify_wav(dst, rate, width, channels)


def verify_wav(path: Path, rate: int, width: int, channels: int) -> dict:
    with wave.open(str(path), "rb") as w:
        got = (w.getframerate(), w.getsampwidth(), w.getnchannels(), w.getnframes())
    want = (rate, width, channels)
    if got[:3] != want:
        raise ValueError("输出参数和要的不一致: " + str(got[:3]))
    if got[3] <= 0:
        raise ValueError("输出没有音频帧")
    return {"rate": got[0], "width": got[1], "channels": got[2], "frames": got[3]}


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=300)


def probe(path: Path) -> dict:
    r = _run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)])
    if r.returncode != 0:
        raise ValueError("ffprobe 读不出来: " + r.stderr.strip()[:200])
    return json.loads(r.stdout)


def convert_external(src: Path, dst: Path) -> dict:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise ValueError("这个格式要真编码器，本机没有 ffmpeg；不改写后缀蒙混过去")
    ext = dst.suffix.lower()
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src)]
    if ext in VIDEO_EXTS:
        cmd += ["-c:v", "libx264", "-c:a", "aac"]
        expect_kind = "video"
    else:
        if ext not in AUDIO_CODECS:
            raise ValueError("不认识的目标格式: " + ext)
        cmd += ["-vn", "-c:a", AUDIO_CODECS[ext][0]]
        expect_kind = "audio"
    cmd.append(str(dst))
    r = _run(cmd)
    if r.returncode != 0:
        raise ValueError("转码失败: " + r.stderr.strip()[:300])
    streams = probe(dst).get("streams", [])
    got = [s for s in streams if s.get("codec_type") == expect_kind]
    if not got:
        raise ValueError("输出里没有目标类型的流，转码没成")
    codec = got[0].get("codec_name", "")
    if expect_kind == "audio" and ext != ".wav":
        expected = AUDIO_CODECS[ext][1]
        if expected not in codec:
            raise ValueError("输出编码是 " + codec + "，不是要求的 " + expected)
    return {"codec": codec, "kind": expect_kind,
            "streams": len(streams), "bytes": dst.stat().st_size,
            "engine": "ffmpeg"}


def verify_external(path: Path) -> dict:
    streams = probe(path).get("streams", [])
    return {"streams": [(s.get("codec_type"), s.get("codec_name")) for s in streams]}


def convert(src: Path, dst: Path, rate: int, width: int, channels: int) -> dict:
    if src.suffix.lower() == ".wav" and dst.suffix.lower() == ".wav":
        r = convert_wav(src, dst, rate, width, channels)
        r["engine"] = "内置 wave 重编码"
        return r
    return convert_external(src, dst)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="mendkit media",
        description="真的重新编码；WAV 走内置实现，其它格式要本机 ffmpeg")
    p.add_argument("src", type=Path)
    p.add_argument("-o", "--output", type=Path, required=True)
    p.add_argument("--rate", type=int, default=44100, help="目标采样率（WAV 内置路径）")
    p.add_argument("--width", type=int, default=2, choices=[1, 2, 3, 4],
                   help="目标采样字节宽（WAV 内置路径）")
    p.add_argument("--channels", type=int, default=2, choices=[1, 2],
                   help="目标声道数（WAV 内置路径）")
    p.add_argument("--probe", action="store_true", help="只查真实编码")
    a = p.parse_args(argv)
    if a.probe:
        try:
            print(json.dumps(verify_external(a.src), ensure_ascii=False, indent=2))
        except (OSError, ValueError) as e:
            print(str(e), file=sys.stderr)
            return 1
        return 0
    if not a.src.exists():
        print("文件不存在: " + str(a.src), file=sys.stderr)
        return 1
    if a.output == a.src:
        print("输出不能覆盖原文件", file=sys.stderr)
        return 1
    try:
        r = convert(a.src, a.output, a.rate, a.width, a.channels)
    except (OSError, ValueError, wave.Error, subprocess.TimeoutExpired) as e:
        print(str(e), file=sys.stderr)
        return 1
    print("写好了: " + str(a.output))
    print("  " + r["engine"])
    for k in ("codec", "kind", "rate", "width", "channels", "frames", "bytes"):
        if k in r:
            print("  " + k + ": " + str(r[k]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
