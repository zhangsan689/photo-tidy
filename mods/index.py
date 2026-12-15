#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给本机照片库建一份离线索引，然后按多个条件查。

照片管理器受欢迎的一块是「按元数据、日期、相机、标签多维度筛选」，
不是只有时间线。索引就是个 JSON，放在本机，不建数据库、不跑服务、
不联网；字段全是可重复核对的确定性信息，不带 AI 猜测结果。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from phototidy import core

from .scan import magic_of, _has_gps


def entry(p: Path):
    try:
        st = p.stat()
    except OSError:
        return None
    dt, source = core.read_taken_time(p)
    kind, _ = magic_of(p)
    h = hashlib.blake2b(digest_size=8)
    try:
        with p.open("rb") as f:
            h.update(f.read(65536))
    except OSError:
        pass
    return {
        "path": str(p), "name": p.name, "ext": p.suffix.lower(),
        "size": st.st_size, "mtime": int(st.st_mtime),
        "date": dt.isoformat() if dt else "", "date_source": source,
        "kind": kind or "", "gps": _has_gps(p), "head": h.hexdigest(),
    }


def build(root: Path, recursive=True):
    it = root.rglob("*") if recursive else root.glob("*")
    rows = []
    for p in it:
        try:
            if p.is_file() and not p.is_symlink():
                e = entry(p)
                if e:
                    rows.append(e)
        except OSError:
            continue
    return {"root": str(root), "count": len(rows), "entries": sorted(rows, key=lambda x: x["path"])}


def query(entries, text="", ext="", kind="", since="", until="",
          min_size=None, max_size=None, gps=None, source=""):
    out = []
    for e in entries:
        if text and text.lower() not in (e["path"] + " " + e["name"]).lower():
            continue
        if ext and e["ext"] not in {x.strip().lower() for x in ext.split(",")}:
            continue
        if kind and e["kind"] != kind:
            continue
        if since and (not e["date"] or e["date"][:10] < since):
            continue
        if until and (not e["date"] or e["date"][:10] > until):
            continue
        if min_size is not None and e["size"] < min_size:
            continue
        if max_size is not None and e["size"] > max_size:
            continue
        if gps is not None and e["gps"] != gps:
            continue
        if source and e["date_source"] != source:
            continue
        out.append(e)
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mendkit index",
                                description="建离线索引，或按多个条件查")
    p.add_argument("root", type=Path, help="照片库目录")
    p.add_argument("--save", type=Path, help="把索引写成 JSON")
    p.add_argument("--load", type=Path, help="读已有索引，不重新扫盘")
    p.add_argument("--no-recursive", action="store_true")
    p.add_argument("--text", default="", help="路径或文件名里含有")
    p.add_argument("--ext", default="", help="扩展名，逗号分隔")
    p.add_argument("--kind", default="", help="真实格式，如 jpg / png / ftyp")
    p.add_argument("--since", default="", help="起始日期 YYYY-MM-DD")
    p.add_argument("--until", default="", help="截止日期 YYYY-MM-DD")
    p.add_argument("--min-size", type=int)
    p.add_argument("--max-size", type=int)
    p.add_argument("--gps", choices=["yes", "no"], help="只要含 / 不含定位的")
    p.add_argument("--source", default="", help="日期来源，如 exif / filepath / mtime")
    p.add_argument("--json", action="store_true", help="结果按 JSON 打印")
    a = p.parse_args(argv)
    if a.load:
        try:
            doc = json.loads(a.load.read_text("utf-8"))
        except (OSError, ValueError) as e:
            print("索引读不了: " + str(e), file=sys.stderr)
            return 1
        entries = doc.get("entries", [])
        root = Path(doc.get("root", "."))
    else:
        if not a.root.is_dir():
            print("目录不存在: " + str(a.root), file=sys.stderr)
            return 1
        doc = build(a.root, not a.no_recursive)
        entries = doc["entries"]
        root = a.root
        if a.save:
            a.save.parent.mkdir(parents=True, exist_ok=True)
            a.save.write_text(json.dumps(doc, ensure_ascii=False, indent=2), "utf-8")
            print("索引写到 " + str(a.save))
    rows = query(entries, a.text, a.ext, a.kind, a.since, a.until,
                 a.min_size, a.max_size,
                 None if a.gps is None else a.gps == "yes", a.source)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print("库里 %d 个文件，命中 %d 个" % (len(entries), len(rows)))
        for e in rows[:100]:
            bits = [e["path"], "%.1f MB" % (e["size"] / 1048576)]
            if e["date"]:
                bits.append(e["date"][:10] + "/" + e["date_source"])
            if e["kind"]:
                bits.append(e["kind"])
            if e["gps"]:
                bits.append("含定位")
            print("  " + " | ".join(bits))
        if len(rows) > 100:
            print("  ...还有 %d 个" % (len(rows) - 100))
    return 0


if __name__ == "__main__":
    sys.exit(main())
