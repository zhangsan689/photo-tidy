#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""坏包里能救多少救多少，逐条目隔离，不一条坏就全放弃。

普通解压工具遇到第 3 个坏条目就中止，结果 0 个文件；成熟修复器的共同做法
是 fail-forward：每个条目单独解，坏的那条跳过，剩下的照常拿出来。这里
按 ZIP 正文里的 local header 逐条试，CRC 对不上、数据被截断都单独标注，
不把「推断出来的」说成「完好的」。目录信息全毁时再退到魔数雕刻，
按文件头从原始字节里切出还能认的块。

边界写清楚：压缩数据本身被覆盖或缺失，谁也还原不出来，只能报告。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

LFH = b"PK\x03\x04"
SIGNATURES = [
    ("jpg", b"\xff\xd8\xff", b"\xff\xd9"),
    ("png", b"\x89PNG\r\n\x1a\n", b"IEND\xaeB`\x82"),
    ("gif", b"GIF89a", b"\x3b"),
    ("pdf", b"%PDF", b"%%EOF"),
    ("zip", b"PK\x03\x04", None),
]

STATUS = ("intact", "crc-mismatch", "truncated", "no-data", "encrypted")


def local_entries(data: bytes):
    out = []
    i = 0
    while True:
        i = data.find(LFH, i)
        if i < 0 or i + 30 > len(data):
            return out
        try:
            (ver, flags, method, tm, dt, crc, csize, usize,
             nlen, xlen) = struct.unpack_from("<HHHHHIIIHH", data, i + 4)
        except struct.error:
            return out
        start = i + 30
        end = start + nlen + xlen
        if end > len(data) or method not in (0, 8):
            i += 4
            continue
        name = data[start:start + nlen].decode("utf-8", "replace")
        rec = {"offset": i, "name": name, "flags": flags, "method": method,
               "crc": crc, "csize": csize, "usize": usize,
               "data_start": end,
               "data_end": end + csize if csize else None}
        if csize == 0 and flags & 0x08:
            rec["data_end"] = None
        out.append(rec)
        i = max(end + (csize or 1), i + 4)


def decode(rec, data: bytes):
    if rec["flags"] & 0x01:
        return None, "encrypted"
    s = rec["data_start"]
    e = rec["data_end"]
    raw = data[s:e] if e is not None else data[s:]
    if not raw:
        return None, "no-data"
    if rec["method"] == 0:
        body, status = raw, "intact"
    else:
        try:
            d = zlib.decompressobj(-15)
            body = d.decompress(raw) + d.flush()
            if not d.eof:
                status = "truncated"
            else:
                status = "intact"
        except zlib.error:
            try:
                d = zlib.decompressobj(-15)
                body = b""
                for k in range(0, len(raw), 4096):
                    try:
                        body += d.decompress(raw[k:k + 4096])
                    except zlib.error:
                        break
                status = "truncated" if body else "no-data"
            except zlib.error:
                return None, "no-data"
    if status == "intact" and zlib.crc32(body) & 0xFFFFFFFF != rec["crc"]:
        status = "crc-mismatch"
    return body, status


def carve(data: bytes):
    """目录全毁时按魔数切块，只给能认出开头和结尾的。"""
    found = []
    for kind, head, tail in SIGNATURES:
        i = 0
        while True:
            i = data.find(head, i)
            if i < 0:
                break
            end = data.find(tail, i + len(head)) if tail else -1
            if tail:
                end = end + len(tail) if end >= 0 else len(data)
            else:
                nxt = data.find(head, i + len(head))
                end = nxt if nxt > 0 else len(data)
            blob = data[i:end]
            found.append({"name": "carved_%04d.%s" % (i, kind),
                          "body": blob, "status": "truncated" if tail and end == len(data) else "intact",
                          "offset": i, "kind": kind})
            i = max(end, i + len(head))
    return found


def recover(data: bytes):
    recs = local_entries(data)
    out = []
    for r in recs:
        body, status = decode(r, data)
        if body is None:
            out.append({"name": r["name"], "status": status, "bytes": 0,
                        "offset": r["offset"], "sha256": ""})
            continue
        out.append({"name": r["name"], "status": status, "bytes": len(body),
                    "offset": r["offset"],
                    "sha256": hashlib.sha256(body).hexdigest(),
                    "body": body})
    used_carve = False
    if not out or all(x["status"] in ("no-data", "encrypted") for x in out):
        used_carve = True
        for c in carve(data):
            c["sha256"] = hashlib.sha256(c["body"]).hexdigest()
            out.append(c)
    return {"entries": out, "carved": used_carve}


def write_out(r: dict, dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    for e in r["entries"]:
        if "body" not in e:
            continue
        name = e["name"].replace("\\", "/").lstrip("/")
        target = dest / name
        if ".." in Path(name).parts:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        k = 1
        while target.exists():
            target = target.with_name(target.stem + "_" + str(k) + target.suffix)
            k += 1
        target.write_bytes(e["body"])
    report = {k: v for k, v in r.items() if k != "entries"}
    report["entries"] = [{k: v for k, v in e.items() if k != "body"}
                         for e in r["entries"]]
    (dest / "salvage-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mendkit salvage",
                                description="坏包逐条目隔离恢复，附状态与 SHA256 报告")
    p.add_argument("src", type=Path, help="损坏的压缩包或任意二进制")
    p.add_argument("-o", "--outdir", type=Path, help="输出目录，默认 原名.salvaged")
    p.add_argument("--verify", action="store_true", help="只报告能救什么，不写文件")
    a = p.parse_args(argv)
    if not a.src.is_file():
        print("不是文件: " + str(a.src), file=sys.stderr)
        return 1
    try:
        data = a.src.read_bytes()
    except OSError as e:
        print(str(e), file=sys.stderr)
        return 1
    r = recover(data)
    counts = {s: sum(1 for e in r["entries"] if e["status"] == s) for s in STATUS}
    good = sum(1 for e in r["entries"] if e["status"] in ("intact", "crc-mismatch", "truncated"))
    print("%s：%d 个条目，能拿出 %d 个%s" %
          (a.src, len(r["entries"]), good,
           "（目录全毁，走了魔数雕刻）" if r["carved"] else ""))
    print("状态: " + "，".join("%s %d" % (k, v) for k, v in counts.items() if v))
    for e in r["entries"][:30]:
        print("  %-8s %10d 字节  %s" % (e["status"], e["bytes"], e["name"]))
    if len(r["entries"]) > 30:
        print("  ...还有 %d 个" % (len(r["entries"]) - 30))
    if not a.verify:
        dest = a.outdir or a.src.with_name(a.src.stem + ".salvaged")
        write_out(r, dest)
        print("写到 " + str(dest) + "，明细在 salvage-report.json")
    else:
        print("（仅检查，没写文件）")
    print("压缩数据本身被覆盖的条目救不回来，报告里标 no-data，不编内容")
    return 0


if __name__ == "__main__":
    sys.exit(main())
