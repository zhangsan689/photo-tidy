#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按拍摄时间批量重命名，ExifTool 最常被用的那一招。

日期来源跟 photos 命令共用一套：EXIF、文件名、路径、修改时间依次兜底，
来源会写进结果里，不把「猜出来的」当成「读出来的」。默认只预演，
--yes 才真改；重名自动加序号，绝不覆盖；--fix-mtime 顺手把修改时间
拨回拍摄时间（只动元数据，不碰文件内容）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from phototidy import core

IMG_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tif", ".tiff",
           ".webp", ".gif", ".bmp", ".mp4", ".mov", ".m4v", ".3gp", ".avi"}


def collect(targets, recursive=True):
    out = []
    for t in targets:
        if t.is_file():
            out.append(t)
        elif t.is_dir():
            it = t.rglob("*") if recursive else t.glob("*")
            out += [p for p in it if p.is_file()]
    return sorted({p for p in out if p.suffix.lower() in IMG_EXT})


def plan(files, fmt, prefix, keep_name=False):
    rows = []
    used = set()
    for p in files:
        dt, source = core.read_taken_time(p)
        if dt is None:
            rows.append({"src": str(p), "dst": "", "date": "",
                         "source": source, "status": "没读到日期"})
            continue
        name = prefix + dt.strftime(fmt) + p.suffix.lower()
        if keep_name:
            name = prefix + dt.strftime(fmt) + "_" + p.stem + p.suffix.lower()
        base = p.parent / name
        dst = base
        i = 1
        while dst in used or (dst.exists() and dst != p):
            dst = p.parent / (base.stem + "_" + str(i) + base.suffix)
            i += 1
        used.add(dst)
        rows.append({"src": str(p), "dst": str(dst), "date": dt.isoformat(),
                     "source": source, "status": "改" if dst != p else "已经是"})
    return rows


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mendkit rename",
                                description="按拍摄时间批量重命名，默认只预演")
    p.add_argument("targets", nargs="+", type=Path)
    p.add_argument("--format", default="%Y%m%d_%H%M%S",
                   help="strftime 格式，默认 %%Y%%m%%d_%%H%%M%%S")
    p.add_argument("--prefix", default="IMG_")
    p.add_argument("--keep-name", action="store_true", help="新名字里保留原文件名")
    p.add_argument("--no-recursive", action="store_true")
    p.add_argument("--yes", action="store_true", help="真改，默认只打印")
    p.add_argument("--fix-mtime", action="store_true", help="把修改时间拨回拍摄时间")
    p.add_argument("--json", type=Path, help="把计划写成 JSON")
    a = p.parse_args(argv)
    try:
        a.format.encode("ascii")
        datetime(2020, 1, 1).strftime(a.format)
    except (ValueError, UnicodeEncodeError):
        print("格式串不合法: " + a.format, file=sys.stderr)
        return 2
    files = collect(a.targets, not a.no_recursive)
    if not files:
        print("没找到图片或视频", file=sys.stderr)
        return 1
    rows = plan(files, a.format, a.prefix, a.keep_name)
    changed = 0
    for r in rows:
        if r["status"] == "没读到日期":
            print("跳过 %s（%s）" % (r["src"], r["source"]))
            continue
        if a.yes and r["status"] == "改":
            os.rename(r["src"], r["dst"])
            changed += 1
        if a.fix_mtime and r["date"] and a.yes:
            ts = time.mktime(datetime.fromisoformat(r["date"]).timetuple())
            os.utime(r["dst"], (ts, ts))
        print("%s -> %s  [%s，%s]" %
              (r["src"], r["dst"], r["source"], r["status"]))
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(rows, ensure_ascii=False, indent=2), "utf-8")
        print("JSON: " + str(a.json))
    print("共 %d 个，改 %d 个%s" %
          (len(rows), changed, "" if a.yes else "（预演，加 --yes 才真改）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
