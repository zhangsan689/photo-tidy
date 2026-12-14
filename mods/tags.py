#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 MP3 标签里的歌词、封面描述按真实编码重新写一遍。

改的不只是那个编码标志位：连文本字节本身一起按新编码写回去，
再重算帧长和整个 ID3 头。封面图片和音频正文一个字节都不动。
"""

from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

ENC_NAMES = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}
CANDIDATES = ("utf-8", "gb18030", "big5", "cp1252", "latin-1")


@dataclass
class Frame:
    fid: str
    body: bytes
    flags: int = 0


def _syncsafe(n: int) -> bytes:
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F,
                  (n >> 7) & 0x7F, n & 0x7F])


def _unsync(data: bytes) -> int:
    return (data[0] << 21) | (data[1] << 14) | (data[2] << 7) | data[3]


def _decode(raw: bytes, enc: int) -> str | None:
    try:
        return raw.decode(ENC_NAMES.get(enc, "latin-1"))
    except (UnicodeError, LookupError):
        return None


def _quality(s: str) -> float:
    """像不像正常文本。latin-1 解出来的高位符号会明显扣分。"""
    if not s:
        return 0.0
    score = 0
    for c in s:
        o = ord(c)
        if o < 32 or 0x7F <= o <= 0x9F or c == "\ufffd":
            score -= 2
        elif 0xA0 <= o <= 0xFF:
            score -= 1
        else:
            score += 1
    return score / len(s)


def _guess(raw: bytes) -> tuple[str, str]:
    best, codec, score = raw.decode("latin-1"), "latin-1", _quality(raw.decode("latin-1"))
    for c in CANDIDATES:
        try:
            s = raw.decode(c)
        except UnicodeError:
            continue
        q = _quality(s)
        if q > score:
            best, codec, score = s, c, q
    return best, codec


def _read_text(raw: bytes, enc: int) -> tuple[str, str]:
    """声明编码常常是错的，尤其标 0(latin-1) 却塞了 GBK 中文。"""
    declared = ENC_NAMES.get(enc, "?")
    text = _decode(raw, enc)
    if text is None or "\ufffd" in text:
        return _guess(raw)
    # latin-1 能解任意字节且不报错，只有明显好过它时才改判，
    # 免得把正常的 é ü 之类拉丁字母当成乱码
    if enc == 0 and any(b >= 0x80 for b in raw):
        guess, actual = _guess(raw)
        if _quality(guess) > _quality(text) + 0.3:
            return guess, actual
    return text, declared


def _terminator(enc: int) -> bytes:
    return b"\x00\x00" if enc in (1, 2) else b"\x00"


def _split_desc(body: bytes, enc: int) -> tuple[bytes, bytes]:
    term = _terminator(enc)
    i = body.find(term)
    if i < 0:
        return body, b""
    return body[:i], body[i + len(term):]


def recode_frame(f: Frame, version: int) -> tuple[Frame, list[str]]:
    """返回新帧和这次改动说明。"""
    body, enc, out, notes = f.body, f.body[0] if f.body else 0, b"", []
    declared = ENC_NAMES.get(enc, "?")

    if f.fid.startswith("T") and f.fid not in ("TXXX",):
        if not body:
            return f, notes
        text, actual = _read_text(body[1:], enc)
        if actual != declared:
            notes.append(f"{f.fid}: 声明 {declared}，实际按 {actual} 才读得通")
        text = text.rstrip("\x00")
        out = b"\x03" + text.encode("utf-8")

    elif f.fid in ("USLT", "COMM", "TXXX", "WXXX"):
        rest = body[1:]
        if f.fid in ("COMM", "USLT"):
            rest = rest[3:]                     # lang
        desc, payload = _split_desc(rest, enc)
        dtext, dactual = _read_text(desc, enc)
        ptext, pactual = _read_text(payload, enc)
        if dactual != declared or pactual != declared:
            notes.append(f"{f.fid}: 声明 {declared}，描述按 {dactual}、正文按 {pactual} 才读得通")
        prefix = body[1:4] if f.fid in ("COMM", "USLT") else b""
        out = (b"\x03" + prefix + dtext.encode("utf-8") + b"\x00" +
               ptext.encode("utf-8"))

    elif f.fid == "APIC":
        rest = body[1:]
        nul = rest.find(b"\x00")
        if nul < 0:
            return f, notes
        mime, rest = rest[:nul], rest[nul + 1:]
        if not rest:
            return f, notes
        pic_type, rest = rest[:1], rest[1:]
        desc, image = _split_desc(rest, enc)
        dtext, dactual = _read_text(desc, enc)
        if dactual != declared:
            notes.append(f"APIC: 描述声明 {declared}，实际按 {dactual} 才读得通")
        notes.append(f"APIC: MIME {mime.decode('latin-1')}，图片 {len(image)} 字节未改动")
        out = (b"\x03" + mime + b"\x00" + pic_type +
               dtext.encode("utf-8") + b"\x00" + image)

    elif f.fid == "SYLT":
        notes.append("SYLT 结构特殊，原样保留")
        return f, notes

    else:
        return f, notes

    if enc != 3:
        notes.append(f"{f.fid}: 编码标志 {enc}({declared}) → 3(utf-8)，文本字节同步重写")
    return Frame(f.fid, out, f.flags), notes


def parse(data: bytes) -> tuple[int, int, list[Frame], bytes]:
    if len(data) < 10 or data[:3] != b"ID3":
        raise ValueError("没有 ID3v2 头")
    version, flags, size_raw = data[3], data[5], data[6:10]
    if version in (3, 4):
        size = _unsync(size_raw) if version == 4 else struct.unpack(">I", size_raw)[0]
        head_len = 10
    elif version == 2:
        size, head_len = struct.unpack(">I", size_raw)[0], 10
    else:
        raise ValueError("不认识的 ID3 版本: " + str(version))
    end = min(head_len + size, len(data))
    pos, frames = head_len, []
    while pos < end:
        if version == 2:
            if pos + 6 > end:
                break
            fid = data[pos:pos + 3].decode("latin-1")
            n = int.from_bytes(data[pos + 3:pos + 6], "big")
            pos += 6
            fl = 0
        else:
            if pos + 10 > end:
                break
            fid = data[pos:pos + 4].decode("latin-1")
            raw_size = data[pos + 4:pos + 8]
            n = _unsync(raw_size) if version == 4 else struct.unpack(">I", raw_size)[0]
            fl = struct.unpack(">H", data[pos + 8:pos + 10])[0]
            pos += 10
        if n <= 0 or pos + n > end or not fid.strip("\x00"):
            break
        frames.append(Frame(fid, data[pos:pos + n], fl))
        pos += n
    return version, flags, frames, data[end:]


def build(version: int, flags: int, frames: list[Frame], audio: bytes) -> bytes:
    out = bytearray()
    for f in frames:
        if version == 2:
            out += f.fid[:3].encode("latin-1") + len(f.body).to_bytes(3, "big")
        else:
            sz = _syncsafe(len(f.body)) if version == 4 else struct.pack(">I", len(f.body))
            out += f.fid.encode("latin-1") + sz + struct.pack(">H", f.flags)
        out += f.body
    while len(out) % 4:
        out += b"\x00"
    size = _syncsafe(len(out)) if version == 4 else struct.pack(">I", len(out))
    return b"ID3" + bytes([version, 0, flags]) + size + bytes(out) + audio


def verify(path: Path, expected: list[str]) -> list[str]:
    version, flags, frames, audio = parse(path.read_bytes())
    bad, texts = [], []
    for f in frames:
        if f.fid.startswith("T") or f.fid in ("USLT", "COMM", "TXXX", "WXXX", "APIC"):
            if not f.body:
                continue
            if f.body[0] != 3:
                bad.append(f.fid + " 编码标志不是 3")
                continue
            try:
                texts.append(f.body[1:].decode("utf-8", "strict"))
            except UnicodeError:
                bad.append(f.fid + " 文本不是真 UTF-8")
    if bad:
        raise ValueError("; ".join(bad))
    for e in expected:
        if not any(e in t for t in texts):
            raise ValueError("文本丢失: " + e)
    return texts


def repair(src: Path, dst: Path) -> dict:
    version, flags, frames, audio = parse(src.read_bytes())
    new, notes = [], []
    for f in frames:
        nf, n = recode_frame(f, version)
        new.append(nf)
        notes.extend(n)
    dst.write_bytes(build(version, flags, new, audio))
    return {"path": dst, "version": version, "frames": len(new),
            "notes": notes, "audio_bytes": len(audio)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="mendkit tags",
        description="重写 ID3 文本帧的编码标志和文本字节，统一到 UTF-8")
    p.add_argument("src", type=Path, help="带 ID3v2 标签的 mp3")
    p.add_argument("-o", "--output", type=Path, help="输出路径，默认 原名.fixed.mp3")
    p.add_argument("--inspect", action="store_true", help="只列出帧和编码，不改文件")
    a = p.parse_args(argv)
    try:
        version, flags, frames, audio = parse(a.src.read_bytes())
    except (OSError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 1
    if a.inspect:
        print("ID3v2." + str(version) + "，帧 " + str(len(frames)) +
              " 个，音频正文 " + str(len(audio)) + " 字节")
        for f in frames:
            enc = f.body[0] if f.body else 0
            print("  " + f.fid + "  " + str(len(f.body)) + " 字节  编码 " +
                  str(enc) + "(" + ENC_NAMES.get(enc, "?") + ")")
        return 0
    dst = a.output or a.src.with_suffix(".fixed.mp3")
    if dst == a.src:
        print("输出不能覆盖原文件", file=sys.stderr)
        return 1
    r = repair(a.src, dst)
    for n in r["notes"]:
        print("  " + n)
    print("写好了: " + str(r["path"]) + "，音频正文 " +
          str(r["audio_bytes"]) + " 字节未改动")
    return 0


if __name__ == "__main__":
    sys.exit(main())
