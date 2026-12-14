#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复目录信息损坏的 ZIP，只动格式不动数据。

ZIP 的正文是一串 local header + 压缩数据，末尾才是目录和 EOCD。
目录或 EOCD 坏了，普通解压工具连文件列表都读不出来，但数据往往还好。
这里扫描正文、逐条用 CRC 校验数据，再重建目录和 EOCD。
"""

from __future__ import annotations

import argparse
import struct
import sys
import zipfile
import zlib
from pathlib import Path

LFH = b"PK\x03\x04"
CFH = b"PK\x01\x02"
EOCD = b"PK\x05\x06"
DD = b"PK\x07\x08"


def _find_all(data: bytes, sig: bytes) -> list[int]:
    out, i = [], 0
    while True:
        i = data.find(sig, i)
        if i < 0:
            return out
        out.append(i)
        i += 1


def _parse_local(data: bytes, off: int) -> dict | None:
    if off + 30 > len(data):
        return None
    (ver, flags, method, tm, dt, crc, csize, usize,
     nlen, xlen) = struct.unpack_from("<HHHHHIIIHH", data, off + 4)
    start = off + 30
    end = start + nlen + xlen
    if end > len(data) or method not in (0, 8) or flags & 0xF000:
        return None
    return {
        "offset": off, "version": ver, "flags": flags, "method": method,
        "time": tm, "date": dt, "crc": crc, "csize": csize, "usize": usize,
        "name": data[start:start + nlen], "extra": data[start + nlen:end],
        "data_offset": end,
    }


def _parse_central(data: bytes) -> list[dict]:
    out = []
    for off in _find_all(data, CFH):
        if off + 46 > len(data):
            continue
        (vmade, vneed, flags, method, tm, dt, crc, csize, usize,
         nlen, xlen, clen, disk, iattr, eattr, lho) = struct.unpack_from(
            "<HHHHHHIIIHHHHHII", data, off + 4)
        start = off + 46
        if start + nlen + xlen + clen > len(data):
            continue
        out.append({
            "offset": lho, "version": vneed, "flags": flags, "method": method,
            "time": tm, "date": dt, "crc": crc, "csize": csize, "usize": usize,
            "name": data[start:start + nlen], "extra": b"",
        })
    return out


def _check(entry: dict, data: bytes) -> bool:
    """数据本身是否完好：能按声明的方法解出、长度和 CRC 都对得上。"""
    start, size = entry["data_offset"], entry["csize"]
    if start < 0 or size < 0 or start + size > len(data):
        return False
    raw = data[start:start + size]
    try:
        if entry["method"] == 0:
            body = raw
        elif entry["method"] == 8:
            body = zlib.decompressobj(-15).decompress(raw)
        else:
            return False
    except zlib.error:
        return False
    if len(body) != entry["usize"]:
        return False
    return (zlib.crc32(body) & 0xFFFFFFFF) == entry["crc"]


def _scan_locals(data: bytes, locals_: list[dict]) -> list[dict]:
    """目录坏了或 EOCD 被截断：靠正文签名和 CRC 自己找条目。"""
    bounds = sorted(set([o for o in _find_all(data, LFH)] +
                        [o for o in _find_all(data, CFH)] +
                        [o for o in _find_all(data, EOCD)]))
    good = []
    for item in locals_:
        candidate = dict(item)
        if item["flags"] & 0x08 and not item["csize"]:
            later = [b for b in bounds if b > item["data_offset"]]
            if not later:
                continue
            boundary = later[0]
            has_sig = data[boundary:boundary + 4] == DD
            dd_len = 16 if has_sig else 12
            size = boundary - item["data_offset"] - dd_len
            if size <= 0:
                continue
            candidate["csize"] = size
            dd_at = boundary - dd_len
            if dd_at >= 0 and dd_at + 12 <= len(data):
                base = dd_at + (4 if has_sig else 0)
                crc, cs, us = struct.unpack_from("<III", data, base)
                if cs == size:
                    candidate["crc"], candidate["usize"] = crc, us
        if _check(candidate, data):
            good.append(candidate)
    return good


def inspect(data: bytes) -> tuple[list[dict], str]:
    """返回（校验通过的条目，用的哪条路）。

    目录可能只坏了一部分，所以两条路都走一遍，按 local header 偏移合并，
    同一条目优先用目录里的尺寸和 CRC。
    """
    central = _parse_central(data)
    locals_ = [x for x in (_parse_local(data, o) for o in _find_all(data, LFH)) if x]

    by_offset = {x["offset"]: x for x in _scan_locals(data, locals_)}
    if central:
        cd_by_offset = {x["offset"]: x for x in central}
        for loc in locals_:
            cd = cd_by_offset.get(loc["offset"])
            if cd is None:
                continue
            item = dict(by_offset.get(loc["offset"], loc))
            if cd["csize"] and cd["csize"] < len(data):
                item["csize"], item["usize"], item["crc"] = cd["csize"], cd["usize"], cd["crc"]
            by_offset[loc["offset"]] = item

    good = [x for x in by_offset.values() if _check(x, data)]
    if not good:
        return [], "没找到数据完好的条目"
    how = ("目录尚可读，按目录核对正文" if len(central) >= len(good)
           else "目录有损坏，合并正文扫描结果一起重建")
    return good, how


def rebuild(data: bytes, entries: list[dict]) -> bytes:
    """正文原样保留，只重写目录和 EOCD。"""
    end = max(e["data_offset"] + e["csize"] for e in entries)
    head = data[:end]
    cd_offset = len(head)
    cd = bytearray()
    for e in entries:
        cd += struct.pack(
            "<IHHHHHHIIIHHHHHII",
            int.from_bytes(CFH, "little"), 20, e["version"], e["flags"],
            e["method"], e["time"], e["date"], e["crc"], e["csize"],
            e["usize"], len(e["name"]), 0, 0, 0, 0, 0, e["offset"])
        cd += e["name"]
    eocd = struct.pack("<IHHHHIIH", int.from_bytes(EOCD, "little"),
                       0, 0, len(entries), len(entries), len(cd), cd_offset, 0)
    return head + bytes(cd) + eocd


def verify(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as z:
        bad = z.testzip()
        if bad is not None:
            raise ValueError("CRC 校验失败: " + bad)
        return [i.filename for i in z.infolist()]


def repair(src: Path, dst: Path) -> dict:
    data = src.read_bytes()
    entries, how = inspect(data)
    if not entries:
        raise ValueError("没找到数据完好的条目，可能连正文也坏了")
    dst.write_bytes(rebuild(data, entries))
    names = verify(dst)
    return {"path": dst, "entries": len(entries), "how": how, "names": names}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="mendkit zipfix",
        description="重建损坏的 ZIP 目录信息，压缩数据一个字节都不改")
    p.add_argument("src", type=Path, help="坏掉的 zip")
    p.add_argument("-o", "--output", type=Path, help="输出路径，默认 原名.fixed.zip")
    p.add_argument("--verify", action="store_true", help="只检查能不能正常打开")
    a = p.parse_args(argv)
    if a.verify:
        print("\n".join(verify(a.src)))
        return 0
    dst = a.output or a.src.with_suffix(".fixed.zip")
    if dst == a.src:
        print("输出不能覆盖原文件", file=sys.stderr)
        return 1
    try:
        r = repair(a.src, dst)
    except (OSError, ValueError, struct.error) as e:
        print(str(e), file=sys.stderr)
        return 1
    print("修好了: " + str(r["path"]))
    print("  " + r["how"] + "，保住 " + str(r["entries"]) + " 个条目")
    for n in r["names"]:
        print("  " + n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
