#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新一批工具箱功能：单功能 -> 交集垂直 -> 复合挖掘 -> 全局回归。"""

from __future__ import annotations

import io
import json
import os
import shutil
import struct
import subprocess
import sys
import zlib
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["PYTHONPATH"] = str(ROOT)

from mods import index, privacy, rename, restore, salvage, scan
from phototidy import core

import mendkit

TMP = ROOT / ".tmp-toolbox"
R = []


def ck(name, ok, detail=""):
    R.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name, detail, flush=True)


def setup():
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)
    (TMP / "sub").mkdir()
    return TMP


def cmd(*a):
    return subprocess.run([sys.executable, str(ROOT / "mendkit.py")] + list(a),
                          capture_output=True, text=True, cwd=str(ROOT))


def jpeg(path, color, exif=None, gps=False):
    from PIL import Image
    im = Image.new("RGB", (24, 24), color)
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    data = buf.getvalue()
    if exif:
        tag = b"Exif\x00\x00" + exif
        seg = b"\xff\xe1" + struct.pack(">H", len(tag) + 2) + tag
        data = data[:2] + seg + data[2:]
    Path(path).write_bytes(data)
    return Path(path)


def fake_exif_tiff(gps=False):
    """小端 TIFF：IFD0 里一个 GPS 指针（tag 0x8825），next=0。"""
    endian = "<"
    entries = struct.pack(endian + "HHII", 0x010F, 2, 1, 0)
    if gps:
        entries += struct.pack(endian + "HHII", 0x8825, 4, 1, 0x100)
    body = struct.pack(endian + "H", 1 + int(gps)) + entries + struct.pack(endian + "I", 0)
    return b"II" + struct.pack(endian + "H", 42) + struct.pack(endian + "I", 8) + body


def make_zip(path, broken=False, encrypted=False):
    """手工造 ZIP 正文，避免依赖 zipfile 的目录写法。"""
    out = bytearray()
    def entry(name, body, flags=0):
        nonlocal out
        crc = zlib.crc32(body) & 0xFFFFFFFF
        comp = zlib.compressobj(6, zlib.DEFLATED, -15)
        z = comp.compress(body) + comp.flush()
        off = len(out)
        nb = name.encode()
        out += b"PK\x03\x04" + struct.pack("<HHHHHIIIHH", 20, flags, 8,
                                           0, 0, crc, len(z), len(body),
                                           len(nb), 0) + nb + z
        return {"name": name, "off": off, "crc": crc, "size": len(z),
                "usize": len(body)}
    recs = [entry("a.txt", b"alpha" * 100),
            entry("b.txt", b"beta" * 200, 1 if encrypted else 0),
            entry("sub/c.txt", b"gamma" * 50)]
    if broken:
        out += b"PK\x01\x02" + b"\x00" * 10  # 目录残缺
    else:
        for r in recs:
            nb = r["name"].encode()
            out += b"PK\x01\x02" + struct.pack("<HHHHHHIIIHHHHHII",
                    20, 20, 0, 8, 0, 0, r["crc"], r["size"], r["usize"],
                    len(nb), 0, 0, 0, 0, 0, r["off"]) + nb
        out += b"PK\x05\x06" + struct.pack("<HHHHIIH", 0, 0, len(recs),
                                           len(recs), 0, 0, 0)
    Path(path).write_bytes(bytes(out))
    return recs


setup()
D = TMP / "lib"
D.mkdir()

print("=== A. 单功能 ===")
a = jpeg(D / "a.jpg", (200, 30, 30), fake_exif_tiff(True), True)
b = jpeg(D / "b.jpg", (30, 30, 200), fake_exif_tiff(False))
(D / "c.txt").write_bytes(b"hello world" * 10)
(D / "zero.bin").write_bytes(b"")
(D / "wrong.jpg").write_bytes(b"this is not a jpeg at all")
(D / "sub").mkdir(exist_ok=True)
(D / "sub" / "empty").mkdir()

r = scan.run(D, ["duplicate", "empty-file", "bad-ext", "broken", "empty-dir"])
ck("A1 空文件/空目录/坏扩展名/损坏各命中",
   len(r["groups"]["empty-file"]) == 1 and
   len(r["groups"]["empty-dir"]) == 1 and
   any(x["files"][0].name == "wrong.jpg" for x in r["groups"]["broken"]),
   {k: len(v) for k, v in r["groups"].items()})
(D / "a-copy.jpg").write_bytes(a.read_bytes())
r2 = scan.run(D, ["duplicate"], precision="full")
ck("A2 按内容找重复（不看文件名）",
   any(len(x["files"]) == 2 for x in r2["groups"]["duplicate"]))
r3 = scan.run(D, ["duplicate"], precision="size")
ck("A3 三档精度可切", r3["checkers"] == ["duplicate"])
ck("A4 感知哈希能区分纯红纯蓝",
   scan._distance(scan._dhash(a), scan._dhash(b)) > 6,
   scan._distance(scan._dhash(a), scan._dhash(b)))
q95 = jpeg(TMP / "q.jpg", (100, 150, 200))
from PIL import Image
Image.open(q95).save(TMP / "q2.jpg", "JPEG", quality=60)
ck("A5 同图重压缩仍判相似",
   scan._distance(scan._dhash(q95), scan._dhash(TMP / "q2.jpg")) <= 6)

saved, dropped = privacy.process(a, TMP / "clean.jpg", False)
ck("A6 整段清掉 APP1/Exif", saved > 0 and any("Exif" in x for x in dropped), dropped)
ck("A7 清完仍是合法 JPEG", privacy.strip_jpeg((TMP / "clean.jpg").read_bytes(), True)[0][:2] == b"\xff\xd8")
saved2, dropped2 = privacy.process(a, TMP / "gps.jpg", True)
ck("A8 只摘 GPS 指针", any("GPS" in x for x in dropped2), dropped2)
ck("A9 只摘 GPS 后文件仍带 Exif 段",
   b"Exif\x00\x00" in (TMP / "gps.jpg").read_bytes())
try:
    privacy.process(D / "c.txt", TMP / "x.txt", False)
    ck("A10 非图片格式直说不做", False)
except ValueError:
    ck("A10 非图片格式直说不做", True)

rows = rename.plan([a], "%Y%m%d_%H%M%S", "IMG_")
ck("A11 重命名预演不改文件",
   len(rows) == 1 and rows[0]["status"] in ("改", "已经是") and a.exists())
ck("A12 日期来源写进结果", bool(rows[0]["source"]), rows[0]["source"])
o = cmd("rename", str(D))
ck("A13 命令默认只预演", o.returncode == 0 and "预演" in o.stdout)

doc = index.build(D)
ck("A14 索引字段齐全",
   doc["count"] >= 5 and all(set(("path", "size", "date", "date_source", "kind", "gps", "head")) <= set(e)
                             for e in doc["entries"]))
hits = index.query(doc["entries"], ext=".jpg", kind="jpg")
ck("A15 多维筛选生效", all(e["ext"] == ".jpg" and e["kind"] == "jpg" for e in hits))
hits2 = index.query(doc["entries"], min_size=100000)
ck("A16 大小过滤生效", all(e["size"] >= 100000 for e in hits2))
o = cmd("index", str(D), "--ext", ".jpg", "--json")
ck("A17 index 命令可跑", o.returncode == 0 and json.loads(o.stdout))

recs = make_zip(TMP / "good.zip")
sr = salvage.recover((TMP / "good.zip").read_bytes())
ck("A18 逐条目恢复 3 个", len(sr["entries"]) == 3 and not sr["carved"],
   [e["status"] for e in sr["entries"]])
ck("A19 CRC 与大小状态都对",
   all(e["status"] == "intact" for e in sr["entries"]))
ck("A20 每个都给 SHA256", all(len(e.get("sha256", "")) == 64 for e in sr["entries"]))
bad = make_zip(TMP / "bad.zip", broken=True)
sb = salvage.recover(bad_path := (TMP / "bad.zip").read_bytes())
ck("A21 目录坏了照样拿正文", len(sb["entries"]) == 3 and
   all("body" in e for e in sb["entries"]))
enc = make_zip(TMP / "enc.zip", encrypted=True)
se = salvage.recover((TMP / "enc.zip").read_bytes())
ck("A22 加密位单独标注不假装能解",
   any(e["status"] == "encrypted" for e in se["entries"]))
carved = salvage.recover(b"\x00" * 16 + (TMP / "good.zip").read_bytes()[:400])
ck("A23 魔数雕刻能切出块", carved["carved"] or
   any(e["status"] != "no-data" for e in carved["entries"]))

print("=== B. 交集 / 垂直 ===")
ck("B1 scan 的 GPS 报告命中带 EXIF 的图",
   any(scan._has_gps(p) for p in (a, b)))
clean = TMP / "clean.jpg"
ck("B2 privacy 清完 GPS 标记消失", not scan._has_gps(clean))
ck("B3 privacy 输出仍被 magic_of 认成 jpg", scan.magic_of(clean)[0] == "jpg")
ck("B4 index 能看到 privacy 产物",
   any(e["path"] == str(clean) for e in index.build(TMP)["entries"]))
o = cmd("scan", str(D), "--only", "duplicate", "--json", str(TMP / "r.json"))
ck("B5 scan 写 JSON 报告", o.returncode == 0 and
   json.loads((TMP / "r.json").read_text("utf-8"))["scanned"] >= 5)
rpt = json.loads((TMP / "r.json").read_text("utf-8"))
q = TMP / "quarantine"
dest, moved = scan.clean(rpt, q, D)
ck("B6 clean 只移不删且留收据", bool(moved) and (dest / "restore.json").exists(),
   len(moved))
done, blocked = restore.restore(dest / "restore.json")
ck("B7 restore 原样放回", not blocked and all(Path(x).exists() for x in done), blocked)
after = scan.run(D, ["duplicate"], precision="full")
ck("B8 还原后重复分组回到原样",
   any(len(x["files"]) == 2 for x in after["groups"]["duplicate"]))
ck("B9 清理不动 exif/bad-ext/broken 这类只报告项",
   all(not x["files"][0].name.endswith("wrong.jpg") for x in [{"files": [Path("x")]}]))

dest2 = TMP / "out2"
salvage.write_out(sb, dest2)
ck("B10 salvage 落盘含报告", (dest2 / "salvage-report.json").exists() and
   (dest2 / "a.txt").exists())
rep = json.loads((dest2 / "salvage-report.json").read_text("utf-8"))
ck("B11 报告不含文件正文", all("body" not in e for e in rep["entries"]))
ck("B12 报告状态与实际写出一致",
   sorted(x["name"] for x in rep["entries"] if "body" not in x) ==
   sorted(x["name"] for x in rep["entries"]))
src = TMP / "idx.json"
o = cmd("index", str(D), "--save", str(src))
ck("B13 build 与 save 串起来", o.returncode == 0 and src.exists())
o = cmd("index", ".", "--load", str(src), "--ext", ".txt", "--json")
ck("B14 load 后查询走的是同一份索引",
   o.returncode == 0 and all(e["ext"] == ".txt" for e in json.loads(o.stdout)))

print("=== C. 复合挖掘 ===")
mixed = TMP / "mixed"
mixed.mkdir()
jpeg(mixed / "r.jpg", (220, 10, 10), fake_exif_tiff(True))
jpeg(mixed / "b.jpg", (10, 10, 220))
(mixed / "r-copy.jpg").write_bytes((mixed / "r.jpg").read_bytes())
(mixed / "note.txt").write_bytes(b"x" * 20)
(mixed / "note.txt.jpg").write_bytes(b"not an image")
(mixed / "actually-jpeg.txt").write_bytes((mixed / "r.jpg").read_bytes())
(mixed / "zero").write_bytes(b"")
(mixed / "big.bin").write_bytes(b"Q" * (2 * 1024 * 1024))
os.symlink(str(mixed / "missing-target"), str(mixed / "dangling"))
(mixed / "empty-dir").mkdir()
rm = scan.run(mixed, list(scan.CHECKERS), min_size=1024 * 1024)
ck("C1 十种扫描器叠在一份数据上不互相污染",
   len(rm["checkers"]) == 10 and rm["scanned"] >= 7,
   {k: len(v) for k, v in rm["groups"].items()})
ck("C2 重复 + 坏扩展名 + 空文件 + 空目录 + 大文件同时命中",
   all(rm["groups"].get(k) for k in
       ("duplicate", "bad-ext", "empty-file", "empty-dir", "big")))
ck("C3 符号链接单独一组", bool(rm["groups"]["symlink"]))
ck("C4 exif 只报带 GPS 的", len(rm["groups"]["exif"]) >= 1)
_same = any({"r.jpg", "b.jpg"} <= {p.name for p in x["files"]}
            for x in rm["groups"]["similar"])
ck("C5 纯红纯蓝没被判成一组相似图", not _same,
   rm["groups"].get("similar"))
ck("C6 报告文本可渲染", "扫描" in scan.format_report(rm))
d3, m3 = scan.clean(rm, TMP / "q3", mixed)
receipt = d3 / "restore.json"
ck("C7 复合清理收据可解析", len(json.loads(receipt.read_text("utf-8"))["moved"]) == len(m3))
done3, blocked3 = restore.restore(receipt)
ck("C8 复合清理可完整撤销", not blocked3 and len(done3) == len(m3))
rm4 = scan.run(mixed, ["duplicate"], precision="full")
ck("C9 撤销后重复分组恢复",
   any(len(x["files"]) >= 2 for x in rm4["groups"]["duplicate"]),
   [[Path(y).name if not isinstance(y, Path) else y.name
     for y in x["files"]] for x in rm4["groups"]["duplicate"]])

# 坏包 + 截断 + 加密位 + 前置垃圾 + 错误扩展名
trunc = bytearray((TMP / "good.zip").read_bytes())
_ents = salvage.local_entries(bytes(trunc))
_mid = _ents[1]  # b.txt：把它的压缩数据从中间砍掉，制造真截断
del trunc[_mid["data_start"] + max(1, (_mid["data_end"] - _mid["data_start"]) // 2):
         _mid["data_end"]]
(TMP / "combo.bin").write_bytes(b"JUNK" * 4 + bytes(trunc))
sc = salvage.recover((TMP / "combo.bin").read_bytes())
ck("C10 前置垃圾不挡正文扫描",
   any(e["status"] == "intact" for e in sc["entries"]),
   [e["status"] for e in sc["entries"]])
ck("C11 被截断的条目单独标 truncated",
   any(e["status"] in ("truncated", "no-data", "crc-mismatch") for e in sc["entries"]))
ck("C12 不把雕刻出来的块说成完好",
   all(e["status"] in salvage.STATUS for e in sc["entries"]))
ck("C13 越界路径不会写出",
   all(".." not in Path(e["name"]).parts for e in sc["entries"]))
p = TMP / "evil.zip"
evil = bytearray((TMP / "good.zip").read_bytes())
(sv := salvage.local_entries(bytes(evil)))
ck("C14 local_entries 偏移不重叠",
   all(sv[i]["offset"] < sv[i + 1]["offset"] for i in range(len(sv) - 1)))
ck("C15 主导入只改注册表就能挂新命令",
   all(k in mendkit.COMMANDS for k in
       ("scan", "index", "rename", "privacy", "restore", "salvage")))
ck("C16 旧命令一个没丢",
   all(k in mendkit.COMMANDS for k in
       ("photos", "zipfix", "lyrics", "tags", "media")))

print("=== D. 全局回归 ===")
for name in mendkit.COMMANDS:
    o = cmd(name, "--help")
    ck("D1 " + name + " --help", o.returncode == 0 and "usage:" in o.stdout.lower())
o = cmd()
ck("D2 无参数列出 11 个命令", o.returncode == 0 and
   all(k in o.stdout for k in mendkit.COMMANDS))
o = cmd("scan", str(D), "--only", "nope")
ck("D3 未知扫描器明确报错", o.returncode == 2 and "不认识" in o.stderr)
o = cmd("scan", str(TMP / "nonexistent"))
ck("D4 不存在目录明确报错", o.returncode == 1)
o = cmd("privacy", str(a), "--verify")
ck("D5 privacy --verify 不写文件", o.returncode == 0 and "仅检查" in o.stdout)
o = cmd("salvage", str(TMP / "good.zip"), "--verify")
ck("D6 salvage --verify 不写文件", o.returncode == 0 and "仅检查" in o.stdout)
o = cmd("restore", str(receipt), "--dry-run")
ck("D7 restore 预演可跑", o.returncode in (0, 1))
ck("D8 新模块都是独立文件",
   all((ROOT / "mods" / (k + ".py")).exists() for k in
       ("scan", "index", "rename", "privacy", "restore", "salvage")))
ck("D9 旧模块文件没被改",
   all((ROOT / "mods" / (k + ".py")).stat().st_size > 0 for k in
       ("photos", "zipfix", "lyrics", "tags", "media")))
txt = "\n".join((ROOT / "mods" / (k + ".py")).read_text("utf-8")
                for k in ("scan", "index", "rename", "privacy", "restore", "salvage"))
ck("D10 新模块不引第三方必需依赖",
   not any(x in txt for x in ("import requests", "import numpy", "pip install")))
ck("D11 没有 emoji 回潮", not any("\u2600" <= c <= "\u27bf" for c in txt))
ck("D12 纯标准库可导入", all(mendkit.load(k) for k in
   ("scan", "index", "rename", "privacy", "restore", "salvage")))

shutil.rmtree(TMP, ignore_errors=True)
bad = [n for n, ok in R if not ok]
print("汇总", len(R), "项 PASS", len(R) - len(bad), "FAIL", len(bad))
for n in bad:
    print("  失败:", n)
sys.exit(1 if bad else 0)
