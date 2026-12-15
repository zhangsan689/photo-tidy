#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一个命令跑完十种扫描，默认只读。

成熟工具受欢迎的不是某个单点功能，是「一个二进制里塞十几个扫描器」。
这里照这个思路做：按内容找重复、按感知哈希找相似图、空文件、空文件夹、
大文件、扩展名与真实格式不符、损坏文件、无效符号链接、临时文件、带
GPS 的照片。所有判定都在本机完成，不联网、不上传文件列表。

--clean 才会动文件，而且只移到隔离区并留一份 restore.json；不直接删。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from collections import defaultdict
from pathlib import Path

MAGIC = [
    ("jpg", b"\xff\xd8\xff", {".jpg", ".jpeg"}),
    ("png", b"\x89PNG\r\n\x1a\n", {".png"}),
    ("gif", b"GIF87a", {".gif"}),
    ("gif", b"GIF89a", {".gif"}),
    ("bmp", b"BM", {".bmp"}),
    ("webp", b"RIFF", {".webp"}),
    ("wav", b"RIFF", {".wav"}),
    ("zip", b"PK\x03\x04", {".zip", ".docx", ".xlsx", ".pptx", ".apk", ".jar", ".epub"}),
    ("pdf", b"%PDF", {".pdf"}),
    ("mp3", b"ID3", {".mp3"}),
    ("tif", b"II*\x00", {".tif", ".tiff"}),
    ("tif", b"MM\x00*", {".tif", ".tiff"}),
]
FTYP = {b"ftyp": {".mp4", ".mov", ".m4v", ".3gp", ".heic", ".heif", ".m4a"}}
TEMP_EXT = {".tmp", ".part", ".!qb", ".crdownload", ".bak", ".swp", ".download"}
CHECKERS = ("duplicate", "similar", "empty-file", "empty-dir", "big",
            "bad-ext", "broken", "symlink", "temp", "exif")


def magic_of(path: Path):
    try:
        with path.open("rb") as f:
            head = f.read(32)
    except OSError:
        return None, b""
    if len(head) >= 12 and head[4:8] in FTYP:
        return "ftyp", head
    for name, sig, _ in MAGIC:
        if head.startswith(sig):
            if name in ("webp", "wav") and head[8:12] not in (b"WEBP", b"WAVE"):
                continue
            return name, head
    if len(head) >= 2 and head[0] in (0xFF, 0xFE) and head[1] in (0xFB, 0xF3, 0xF2, 0xE3):
        return "mp3", head
    return None, head


def _hash(path: Path, precision: str):
    h = hashlib.blake2b(digest_size=16)
    try:
        with path.open("rb") as f:
            if precision == "head":
                h.update(f.read(1024 * 1024))
            else:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _dhash(path: Path, size: int = 9):
    """感知哈希 + 3x3 颜色网格，Pillow 可选。

    只比明暗的话，纯红和纯蓝都会算出同一个全零签名，两张毫不相干的
    纯色图会被判成相似。颜色网格每格 RGB 各取 3 位，补 27 位进去。
    """
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path) as im:
            rgb = im.convert("RGB")
            gray = list(rgb.convert("L").resize((size, size - 1)).getdata())
            grid = list(rgb.resize((3, 3)).getdata())
    except (OSError, ValueError):
        return None
    bits = 0
    for row in range(size - 1):
        for col in range(size - 1):
            bits = (bits << 1) | (1 if gray[row * size + col] > gray[row * size + col + 1] else 0)
    for r, g, b in grid:
        for v in (r, g, b):
            bits = (bits << 3) | (v >> 5)
    return bits


def _distance(a: int, b: int) -> int:
    return bin(a ^ b).count("1")  # bit_count 是 3.10 才有的


def _files(root: Path, recursive: bool):
    it = root.rglob("*") if recursive else root.glob("*")
    out = []
    for p in it:
        try:
            if p.is_file() and not p.is_symlink():
                out.append(p)
        except OSError:
            continue
    return sorted(out)


def _has_gps(path: Path) -> bool:
    """只找 JPEG 里 APP1/Exif 段的 GPS IFD 标记，不解析完整目录。"""
    if path.suffix.lower() not in (".jpg", ".jpeg", ".tif", ".tiff", ".heic", ".heif"):
        return False
    try:
        with path.open("rb") as f:
            head = f.read(256 * 1024)
    except OSError:
        return False
    return (b"GPS" in head
            or b"\x25\x88\x04\x00" in head   # 小端 IFD0 里的 GPS 指针
            or b"\x88\x25\x00\x04" in head)  # 大端同


def run(root: Path, only, precision="head", threshold=6, top=25,
        min_size=100 * 1024 * 1024, recursive=True, exif_optional=True):
    files = _files(root, recursive)
    sizes = {}
    for p in files:
        try:
            sizes[p] = p.stat().st_size
        except OSError:
            sizes[p] = -1
    groups = defaultdict(list)
    for name in only:
        groups[name]  # 没命中的检查器也要有空键，调用方不必到处 .get

    if "duplicate" in only:
        by_size = defaultdict(list)
        for p in files:
            if sizes[p] > 0:
                by_size[sizes[p]].append(p)
        for cand in by_size.values():
            if len(cand) < 2:
                continue
            by_hash = defaultdict(list)
            for p in cand:
                h = "size" if precision == "size" else _hash(p, precision)
                if h:
                    by_hash[h].append(p)
            for same in by_hash.values():
                if len(same) > 1:
                    groups["duplicate"].append({"files": same, "bytes": sizes[same[0]]})

    if "similar" in only:
        pics = []
        missing = False
        for p in files:
            if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"):
                d = _dhash(p)
                if d is None:
                    missing = True
                else:
                    pics.append((p, d))
        if missing:
            groups["_note"].append("相似图扫描需要 Pillow，部分文件没算，结果不完整")
        used = set()
        for i, (a, da) in enumerate(pics):
            if a in used:
                continue
            close = [b for b, db in pics[i + 1:]
                     if b not in used and _distance(da, db) <= threshold]
            if close:
                used.add(a)
                used.update(close)
                groups["similar"].append({"files": [a] + close,
                                         "distance": threshold})

    for p in files:
        ext = p.suffix.lower()
        kind, head = magic_of(p)
        if "empty-file" in only and sizes[p] == 0:
            groups["empty-file"].append({"files": [p]})
        if "big" in only and sizes[p] >= min_size:
            groups["big"].append({"files": [p], "bytes": sizes[p]})
        if "bad-ext" in only and kind and ext:
            allowed = next((a for n, _, a in MAGIC if n == kind), None)
            if kind == "ftyp":
                allowed = FTYP[b"ftyp"]
            if allowed and ext not in allowed:
                groups["bad-ext"].append({"files": [p], "real": kind, "ext": ext})
        if "broken" in only and (not kind or (kind == "jpg" and not _ends_ffd9(p))):
            groups["broken"].append({"files": [p], "why": "开头不是已知格式" if not kind else "JPEG 缺 EOI 结束标记"})
        if "temp" in only and (ext in TEMP_EXT or p.name.startswith("~$")):
            groups["temp"].append({"files": [p]})
        if "exif" in only and _has_gps(p):
            groups["exif"].append({"files": [p], "why": "疑似含 GPS 定位信息"})

    if "symlink" in only:
        it = root.rglob("*") if recursive else root.glob("*")
        for p in it:
            try:
                if p.is_symlink() and not p.exists():
                    groups["symlink"].append({"files": [p]})
            except OSError:
                continue
    if "empty-dir" in only:
        it = root.rglob("*") if recursive else root.glob("*")
        for p in it:
            try:
                if p.is_dir() and not p.is_symlink() and not any(p.iterdir()):
                    groups["empty-dir"].append({"files": [p]})
            except OSError:
                continue
    if "big" in only:
        groups["big"] = sorted(groups["big"], key=lambda x: -x["bytes"])[:top]
    return {"root": str(root), "scanned": len(files), "checkers": list(only),
            "groups": {k: v for k, v in groups.items() if k != "_note"},
            "notes": groups.get("_note", [])}


def _ends_ffd9(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            f.seek(max(0, path.stat().st_size - 2))
            return f.read(2) == b"\xff\xd9"
    except OSError:
        return False


def format_report(r: dict) -> str:
    lines = ["扫描 %s，%d 个文件，跑了 %d 种扫描器" %
             (r["root"], r["scanned"], len(r["checkers"]))]
    total = 0
    for name in CHECKERS:
        g = r["groups"].get(name) or []
        if not g:
            continue
        n = sum(len(x["files"]) for x in g)
        total += n
        lines.append("")
        lines.append("%s：%d 组，%d 项" % (name, len(g), n))
        for item in g[:5]:
            f = item["files"][0]
            extra = ""
            if "bytes" in item:
                extra = "，%.1f MB" % (item["bytes"] / 1048576)
            elif "real" in item:
                extra = "，实际是 " + item["real"] + "，写的是 " + item["ext"]
            elif "why" in item:
                extra = "，" + item["why"]
            lines.append("  " + str(f) + extra)
            if len(item["files"]) > 1:
                lines.append("    同组还有 " + "、".join(str(x) for x in item["files"][1:4]))
        if len(g) > 5:
            lines.append("  ...还有 %d 组" % (len(g) - 5))
    if not total:
        lines.append("")
        lines.append("没找到可疑项")
    for note in r["notes"]:
        lines.append("注意: " + note)
    return "\n".join(lines)


def clean(r: dict, quarantine: Path, root: Path):
    """默认每组保留第一个，其余移进隔离区，留 restore.json 可撤销。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = quarantine / stamp
    moved = []
    seen = set()
    for name, groups in r["groups"].items():
        if name in ("exif", "bad-ext", "broken"):
            continue
        for item in groups:
            for raw in item["files"][1:] if len(item["files"]) > 1 else []:
                p = Path(raw)  # JSON 报告里是字符串，直接调用时是 Path
                if str(p) in seen:
                    continue
                seen.add(str(p))
                try:
                    rel = p.relative_to(root)
                except ValueError:
                    rel = Path(p.name)
                target = dest / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(p), str(target))
                moved.append({"from": str(p), "to": str(target)})
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "restore.json").write_text(
        json.dumps({"root": str(root), "moved": moved}, ensure_ascii=False, indent=2),
        "utf-8")
    return dest, moved


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mendkit scan",
                                description="一个命令跑完十种扫描，默认只读不删")
    p.add_argument("root", type=Path, help="要扫的目录")
    p.add_argument("--only", help="只跑指定的扫描器，逗号分隔；默认全跑")
    p.add_argument("--precision", choices=["size", "head", "full"], default="head",
                   help="重复判定精度：大小 / 前 1MB / 全文件，默认前 1MB")
    p.add_argument("--threshold", type=int, default=6, help="相似图海明距离阈值，默认 6")
    p.add_argument("--top", type=int, default=25, help="大文件列几个，默认 25")
    p.add_argument("--min-size", type=int, default=100 * 1024 * 1024,
                   help="大文件下限字节，默认 100MB")
    p.add_argument("--no-recursive", action="store_true")
    p.add_argument("--json", type=Path, help="把分组结果写成 JSON 报告")
    p.add_argument("--clean", action="store_true", help="每组保留第一个，其余移到隔离区")
    p.add_argument("--quarantine", type=Path, default=None, help="隔离区目录")
    a = p.parse_args(argv)
    if not a.root.is_dir():
        print("目录不存在: " + str(a.root), file=sys.stderr)
        return 1
    only = [x.strip() for x in a.only.split(",")] if a.only else list(CHECKERS)
    bad = [x for x in only if x not in CHECKERS]
    if bad:
        print("不认识的扫描器: " + "、".join(bad), file=sys.stderr)
        return 2
    r = run(a.root, only, a.precision, a.threshold, a.top, a.min_size,
            not a.no_recursive)
    print(format_report(r))
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(r, ensure_ascii=False, indent=2, default=str),
                          "utf-8")
        print("JSON 报告: " + str(a.json))
    if a.clean:
        q = a.quarantine or (a.root / ".mendkit-quarantine")
        dest, moved = clean(r, q, a.root)
        print("移走 %d 个文件到 %s" % (len(moved), dest))
        print("撤销: mendkit restore " + str(dest / "restore.json"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
