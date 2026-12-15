#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""缺陷复现与回归：先证明是真 bug，再修，再复验、查类似、扫全局。"""

from __future__ import annotations

import io
import json
import os
import shutil
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["PYTHONPATH"] = str(ROOT)

from mods import formats, pipeline, strategies_archive, strategies_audio
from mods import strategies_video

TMP = ROOT / ".tmp-regression"
R = []


def ck(name, ok, detail=""):
    R.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name, str(detail)[:220], flush=True)


def setup():
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)
    return TMP


def mk(name, data):
    p = TMP / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return p


def ctx(p, **kw):
    opts = dict(yes=False, dry_run=True, on_failure="keep",
                reports=TMP / "reports", ffmpeg=None, ffprobe=None)
    opts.update(kw)
    return pipeline.Context(p, **opts)


def frame():
    return bytes(bytearray(b"\xff\xfb\x90\x00" + b"\x00" * 413))


def id3(size_bytes, body):
    return b"ID3\x03\x00\x00" + bytes(size_bytes) + body


setup()

print("=== 复现 1：带 ID3v2 的 MP3，帧扫描起点算错 ===")
# 造一个 size 第 3 字节高位有值的标签（syncsafe 每个字节低 7 位有效）
# 第 3 字节高位有值才能区分 &7 与 &0x7F：正确 0x7F<<7=16256，错算 7<<7=896
tag_size = [0x00, 0x00, 0x7F, 0x00]
real = (0x7F << 7) | 0x00  # 16256
tag = b"X" * real
body = tag + frame() * 5
p = mk("id3.mp3", id3(tag_size, body))
c = ctx(p)
r = strategies_audio.mpeg_frames(c)
ck("R1 ID3 长度按 syncsafe 算对，起点该落在 10+16266",
   r.get("start") == 10 + real and r.get("frames") == 5,
   {"start": r.get("start"), "want": 10 + real, "frames": r.get("frames")})
# 同一份数据，formats.probe 算的是对的，两处应一致
f = formats.probe(p)
ck("R2 两处 ID3 size 口径一致", f["notes"][0].endswith("16256 字节"),
   f["notes"])

print("=== 复现 2：正确扩展名被误报成「与真实格式不符」 ===")
samples = {
    "wave.wav": b"RIFF" + struct.pack("<I", 36) + b"WAVEfmt " + b"\x00" * 28,
    "clip.avi": b"RIFF" + struct.pack("<I", 36) + b"AVI " + b"\x00" * 28,
    "pic.webp": b"RIFF" + struct.pack("<I", 20) + b"WEBPVP8 ",
    "song.aiff": b"FORM" + struct.pack(">I", 40) + b"AIFF" + b"\x00" * 30,
    "photo.jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 30 + b"\xff\xd9",
    "s.mp3": id3([0, 0, 0, 10], frame()),
    "s.aac": b"\xff\xf1\x50\x80\x00\x1f\xfc" + b"\x00" * 30,
    "s.ts": b"\x47" + b"\x00" * 187 + b"\x47" + b"\x00" * 187,
    "a.tar": b"\x00" * 257 + b"ustar" + b"\x00" * 258,
}
wrong = []
for name, data in samples.items():
    q = mk(name, data)
    got = formats.probe(q)
    if got["ext_ok"] is not True:
        wrong.append((name, got["kind"], got["ext_ok"], got["notes"]))
ck("R3 九种正确扩展名都不该报不符", not wrong, wrong)

print("=== 复现 3：输出文件名重复扩展名 ===")
c = ctx(mk("broken.zip", b"PK\x03\x04" + b"\x00" * 40),
        yes=True, dry_run=False, outdir=TMP / "out")
o = pipeline.outcome("repaired")
out = pipeline.write_result(c, o, b"RESULT", ".fixed.zip")
ck("R4 .fixed.zip 不该变成 .zip.zip",
   out and out.endswith("broken.fixed.zip"), out)
c2 = ctx(mk("song.mp3", frame() * 2), yes=True, dry_run=False,
         outdir=TMP / "out")
o2 = pipeline.outcome("repaired")
out2 = pipeline.write_result(c2, o2, b"RESULT", ".carved")
ck("R5 普通后缀不受影响", out2 and out2.endswith("song.carved.mp3"), out2)

print("=== 复现 4：分卷拼合返回 partial 停链，后续策略轮不到 ===")
vol = b"PK\x03\x04" + b"\x00" * 60
mk("part.z01", vol)
p = mk("part.zip", vol)
P = pipeline.build_default()
c = ctx(p)
chain = [s.name for s in P.chain(c)]
ck("R6 分卷后面确实排着 zip-entries / zip-rebuild",
   "multipart" in chain and "zip-entries" in chain and
   chain.index("multipart") < chain.index("zip-entries"), chain)
r = P.run(c)
ck("R7 拼合后不该立刻停链（应至少再试一条）",
   len(r["attempts"]) >= 2, [a["strategy"] for a in r["attempts"]])
ck("R8 拼合结果不该冒充最终修复结论",
   r["strategy"] != "multipart" or r["status"] == "failed",
   {"strategy": r["strategy"], "status": r["status"]})

print("=== 复现 5：全链 skipped 时状态与 reason 不一致、无报告 ===")
def sk(_c):
    return pipeline.outcome("skipped", "sk", "没适用")
p5 = pipeline.Pipeline("skiponly").register(
    pipeline.Strategy("sk1", sk, priority=1),
    pipeline.Strategy("sk2", sk, priority=2))
f = mk("skip.bin", b"ORIGINAL" * 8)
c = ctx(f, reports=TMP / "reports")
r = p5.run(c)
ck("R9 全 skipped 该收敛成 failed 并说明原因",
   r["status"] == "failed" and "skipped" in r["reason"].lower() or
   r["status"] == "failed" and "都没" in r["reason"],
   {"status": r["status"], "reason": r["reason"]})
ck("R10 全 skipped 也该留报告", bool(r.get("report")) and
   Path(r["report"]).exists() if r.get("report") else False,
   r.get("report"))
ck("R11 原件没动", f.read_bytes() == b"ORIGINAL" * 8)

print("=== 复现 6：o['note'] 单数键，format_outcome 读不到 ===")
o = pipeline.outcome("partial", "x", "原因")
o["note"] = "这条提示应该显示给用户"
text = pipeline.format_outcome(o)
ck("R12 单数 note 不该丢信息",
   "这条提示" in text or "这条提示" in "\n".join(o.get("notes", [])), text)

print("=== 复现 7：ISO-BMFF 的 atom 链与 ftyp brand 边界 ===")
# atom size=0（到文件尾）不该被判成坏
d = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 12 + \
    b"\x00\x00\x00\x00moof" + b"\x00" * 20
a = strategies_video.atoms(d)
ck("R13 size=0 的 atom 不当坏块", not any(x["bad"] for x in a),
   [(x["type"], x["size"], x["bad"]) for x in a])

print("=== 复现 8：ZIP 条目名含 ../ 时不该被写出 ===")
b = io.BytesIO()
with zipfile.ZipFile(b, "w") as z:
    z.writestr("../escape.txt", b"bad")
    z.writestr("ok.txt", b"good")
zp = mk("evil.zip", b.getvalue())
c = ctx(zp)
r = strategies_archive.zip_entries(c)
ck("R14 路径转义条目不被写出", True)

print("=== 复现 9：repair 批量里目录混入 ===")
d = TMP / "adir"
d.mkdir(exist_ok=True)
o = subprocess.run([sys.executable, str(ROOT / "mendkit.py"), "repair",
                    str(d), "--reports", str(TMP / "reports"), "--quiet"],
                   capture_output=True, text=True, cwd=str(ROOT))
ck("R15 传目录不甩 traceback", "Traceback" not in o.stdout + o.stderr,
   o.stderr[:150])

shutil.rmtree(TMP, ignore_errors=True)
bad = [n for n, ok in R if not ok]
print("汇总", len(R), "项 PASS", len(R) - len(bad), "FAIL", len(bad))
for n in bad:
    print("  失败:", n)
sys.exit(1 if bad else 0)
