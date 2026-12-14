#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复格式坏掉、内容还在的歌词文件。

跟 zipfix 一个思路：正文（歌词文本和时间点）逐一认出来，把外面的
时间戳写法、编码、行尾重新写规范，文本内容一个字不动。
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "big5", "cp1252")
META = re.compile(r"^\[(ar|ti|al|by|offset|length|re|ve)\s*:\s*(.*)\]$", re.I)
STAMP = re.compile(r"\[?(\d{1,3})[:：](\d{1,2})(?:[.:：](\d{1,3}))?\]?")
FULL = re.compile(r"^\s*\[(\d{1,3})[:：](\d{1,2})(?:[.:：](\d{1,3}))?\]\s*(.*)$")


@dataclass
class Line:
    kind: str          # meta / lyric / blank / broken
    raw: str
    key: str = ""
    value: str = ""
    minute: int = 0
    second: int = 0
    frac: str = ""
    text: str = ""


def decode(data: bytes) -> tuple[str, str]:
    for enc in ENCODINGS:
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace"), "utf-8(replace)"


def _frac(raw: str | None) -> str:
    if not raw:
        return "00"
    if len(raw) == 1:
        return raw + "0"
    if len(raw) == 2:
        return raw
    return raw[:2]


def inspect(text: str) -> list[Line]:
    out = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            out.append(Line("blank", raw))
            continue
        m = META.match(line) or re.match(r"^\[([a-z]{2,8})\s*:\s*(.*)\]$", line, re.I)
        if m:
            out.append(Line("meta", raw, key=m.group(1).lower(), value=m.group(2).strip()))
            continue
        m = FULL.match(line)
        if m and int(m.group(2)) < 60:
            out.append(Line("lyric", raw, minute=int(m.group(1)),
                            second=int(m.group(2)), frac=_frac(m.group(3)),
                            text=m.group(4).strip()))
            continue
        # 括号缺了、分隔符怪了、秒写越界了，行里还能认出时间点
        m = STAMP.search(line)
        if m:
            minute, sec = int(m.group(1)), int(m.group(2))
            if sec >= 60:
                minute, sec = minute + sec // 60, sec % 60
            rest = line[m.end():].lstrip(" ]:：.-")
            if rest.strip():
                out.append(Line("broken", raw, minute=minute, second=sec,
                                frac=_frac(m.group(3)), text=rest.strip()))
                continue
        # 没有时间点的歌词文本，沿用上一行的时间，别把字丢了
        prev = next((x for x in reversed(out) if x.kind in ("lyric", "broken")), None)
        if prev is not None:
            out.append(Line("broken", raw, minute=prev.minute, second=prev.second,
                            frac=prev.frac, text=line))
        else:
            out.append(Line("broken", raw, minute=0, second=0, frac="00", text=line))
    return out


def writable(lines: list[Line]) -> list[Line]:
    return [x for x in lines if x.kind in ("lyric", "broken")]


def rebuild(lines: list[Line], bom: bool = False) -> bytes:
    meta = [f"[{x.key}:{x.value}]" for x in lines
            if x.kind == "meta"]
    body_lines = sorted((x for x in lines if x.kind in ("lyric", "broken")),
                        key=lambda x: (x.minute, x.second, int(x.frac or "00")))
    out = meta + [f"[{x.minute:02d}:{x.second:02d}.{x.frac or '00'}]{x.text}"
                  for x in body_lines]
    body = "\n".join(out) + "\n"
    return ("\ufeff" if bom else "").encode("utf-8") + body.encode("utf-8")


def verify(path: Path) -> list[str]:
    text, _ = decode(path.read_bytes())
    times, texts = [], []
    for raw in text.splitlines():
        m = FULL.match(raw.strip())
        if not m:
            continue
        times.append(int(m.group(1)) * 60 + int(m.group(2)) + int(_frac(m.group(3))) / 100)
        texts.append(m.group(4).strip())
    if times != sorted(times):
        raise ValueError("时间戳不是递增的")
    return texts


def repair(src: Path, dst: Path, bom: bool = False) -> dict:
    text, enc = decode(src.read_bytes())
    lines = inspect(text)
    kept = writable(lines)
    if not kept:
        raise ValueError("没认出带时间点的歌词行，可能不是歌词文件")
    dst.write_bytes(rebuild(lines, bom))
    got = verify(dst)
    want = [x.text for x in kept]
    if sorted(got) != sorted(want):
        raise ValueError("重建后文本对不上，已停止写出")
    return {"path": dst, "encoding": enc, "lines": len(kept),
            "broken": sum(1 for x in kept if x.kind == "broken"),
            "text": "\n".join(got)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="mendkit lyrics",
        description="重建坏掉的时间戳、编码和行尾，歌词文本原样保留")
    p.add_argument("src", type=Path, help="坏掉的 lrc / txt")
    p.add_argument("-o", "--output", type=Path, help="输出路径，默认 原名.fixed.lrc")
    p.add_argument("--bom", action="store_true", help="输出带 UTF-8 BOM")
    p.add_argument("--verify", action="store_true", help="只检查格式")
    a = p.parse_args(argv)
    if a.verify:
        print("\n".join(verify(a.src)))
        return 0
    dst = a.output or a.src.with_suffix(".fixed.lrc")
    if dst == a.src:
        print("输出不能覆盖原文件", file=sys.stderr)
        return 1
    try:
        r = repair(a.src, dst, a.bom)
    except (OSError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 1
    print("修好了: " + str(r["path"]))
    print("  原编码 " + r["encoding"] + "，保住 " + str(r["lines"]) +
          " 行，其中 " + str(r["broken"]) + " 行格式是坏的")
    return 0


if __name__ == "__main__":
    sys.exit(main())
