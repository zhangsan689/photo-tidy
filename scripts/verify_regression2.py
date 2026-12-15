#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第二轮：类似问题、修复代码自检、复合场景。"""

from __future__ import annotations

import os
import shutil
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["PYTHONPATH"] = str(ROOT)

from mods import formats, pipeline, strategies_archive, strategies_audio
from mods import strategies_generic, strategies_image, strategies_video

TMP = ROOT / ".tmp-regression2"
R = []


def ck(name, ok, detail=""):
    R.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name, str(detail)[:220], flush=True)


def setup():
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)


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


setup()

print("=== 类似问题 1：其它位移/掩码与长度字段 ===")
d = b"ID3\x04\x00\x00" + bytes([0x7F, 0x7F, 0x7F, 0x7F]) + b"Y" * 268435455
try:
    f = formats.probe(mk("huge.mp3", d))
    ck("S1 极大 syncsafe 值不溢出不崩", f["kind"] == "mp3" and
       "268435455" in f["notes"][0], f["notes"])
except Exception as e:
    ck("S1 极大 syncsafe 值不溢出不崩", False, repr(e))
# ID3 声明长度超过文件实际长度，不许越界读
p = mk("short.mp3", b"ID3\x03\x00\x00" + bytes([0, 0, 0x7F, 0x7F]) + b"X" * 10)
r = strategies_audio.mpeg_frames(ctx(p))
ck("S2 ID3 声明超出文件也不崩", r["status"] in pipeline.OUTCOMES, r["reason"])
ck("S3 越界时原件没动", p.read_bytes().startswith(b"ID3"))

print("=== 类似问题 2：所有 write_result 后缀都不重复扩展名 ===")
suffixes = [".fixed", ".fixed.zip", ".fixed.tar", ".joined", ".extracted",
            ".carved", ".remux", ".gunzipped"]
bad = []
for s in suffixes:
    c = ctx(mk("sample.zip", b"PK\x03\x04" + b"\x00" * 30),
            yes=True, dry_run=False, outdir=TMP / "out")
    o = pipeline.outcome("repaired")
    out = pipeline.write_result(c, o, b"X", s)
    if not out or out.count(".zip") > 1:
        bad.append((s, out))
ck("S4 八种后缀都不产出 .zip.zip", not bad, bad)
# 后缀不带扩展名时仍保留原扩展名
c = ctx(mk("s.mp3", b"\xff\xfb\x90\x00" + b"\x00" * 100),
        yes=True, dry_run=False, outdir=TMP / "out")
out = pipeline.write_result(c, pipeline.outcome("repaired"), b"X", ".carved")
ck("S5 单段后缀仍带原扩展名", out.endswith("s.carved.mp3"), out)

print("=== 类似问题 3：产出与状态是否自洽 ===")
# 修 iso_bmff 那条：无产出必须 failed，且不得残留 outputs
no_moov = mk("nomoov.mp4", b"\x00\x00\x00\x18ftypisom" + b"\x00" * 12 +
             b"\x00\x00\x00\x08mdat" + b"\xff\xd8\xff" + b"\x00" * 20)
c = ctx(no_moov)
r = strategies_video.iso_bmff(c)
ck("S6 无产出判 failed", r["status"] == "failed", r["reason"])
ck("S7 无产出不带 outputs", not r["outputs"])
ck("S8 提示没丢，进了 notes", "ffmpeg" in r["reason"] or "ffmpeg" in
   " ".join(r.get("notes", [])), r["reason"])
# 全链失败时 outputs 必须为空
P = pipeline.build_default()
r = P.run(ctx(mk("junk.bin", b"\x00\x01\x02" * 30)))
ck("S9 终态 failed 不带 outputs", r["status"] == "failed" and not r["outputs"],
   {"status": r["status"], "outputs": r["outputs"]})

print("=== 类似问题 4：override_data 不污染失败报告里的原件校验 ===")
vol = b"PK\x03\x04" + b"\x00" * 60
mk("v.z01", vol)
p = mk("v.zip", vol)
orig = p.read_bytes()
c = ctx(p, reports=TMP / "reports")
r = P.run(c)
ck("S10 分卷链能跑到底", r["status"] in pipeline.OUTCOMES,
   [a["strategy"] for a in r["attempts"]])
if r["status"] == "failed":
    ck("S11 失败报告 sha256 记的是原件不是拼合数据",
       r.get("sha256") == pipeline.sha(orig) or not r.get("sha256"),
       r.get("sha256", "")[:16])
    ck("S12 报告声明原件没动", r.get("original_untouched") is True)
else:
    ck("S11 分卷链未失败，跳过", True)
    ck("S12 分卷链未失败，跳过", True)
ck("S13 原件字节没变", p.read_bytes() == orig)

print("=== 类似问题 5：ext_ok 覆盖全部已知格式 ===")
missing = []
for k in formats.known_kinds():
    if not formats._candidate_ext(k, ""):
        missing.append(k)
ck("S14 每种已知格式都有候选扩展名", not missing, missing)
# 扩展名不符仍要能报出来（别把修复做成一律 True）
f = formats.probe(mk("fake.jpg", b"%PDF-1.7" + b"\x00" * 30))
ck("S15 真不符的仍报 False", f["ext_ok"] is False, f["notes"])
f = formats.probe(mk("real.docx", b"PK\x03\x04" + b"\x00" * 30))
ck("S16 docx 这种 zip 容器被认可", f["ext_ok"] is True, f["notes"])

print("=== 修复代码自检：atoms / dest / run 边界 ===")
a = strategies_video.atoms(b"\x00\x00\x00\x08free" + b"\x00\x00\x00\x00mdat" +
                           b"\x00" * 12)
ck("S17 size=0 后链正常终止", len(a) == 2 and not a[-1]["bad"] and
   a[-1]["size"] == 20, a)
a = strategies_video.atoms(b"\x00\x00\x00\x99moov" + b"\x00" * 4)
ck("S18 越界 atom 仍标 bad", a and a[-1]["bad"])
# dest 与 path.suffix 大小写
c = ctx(mk("UP.ZIP", b"PK\x03\x04"), yes=True, dry_run=False,
        outdir=TMP / "out")
out = pipeline.write_result(c, pipeline.outcome("repaired"), b"X", ".fixed.ZIP")
ck("S19 大小写后缀不出双扩展名", out and out.count(".ZIP") == 1, out)
# 空链 / 单策略 failed
c = ctx(mk("one.bin", b"x"))
p1 = pipeline.Pipeline("one").register(
    pipeline.Strategy("only", lambda _c: pipeline.outcome("failed", "only", "没戏"),
                      priority=1))
r = p1.run(c)
ck("S20 单策略失败也留报告", r["status"] == "failed" and bool(r.get("report")))
ck("S21 终态 reason 含条数与最后策略",
   "1 条策略" in r["reason"] and "only" in r["reason"], r["reason"])
ck("S22 attempts 与链长一致", len(r["attempts"]) == 1)

print("=== 复合挖掘 ===")
# 分卷 + ID3 大标签 + 坏 atom + 只读 + 隔离收尾，叠在一条链上
comp = mk("comp.zip", vol)
c = ctx(comp, yes=True, dry_run=False, outdir=TMP / "outC",
        on_failure="quarantine", reports=TMP / "reportsC")
r = P.run(c)
ck("C1 复合场景不抛异常", r["status"] in pipeline.OUTCOMES,
   [a["strategy"] for a in r["attempts"]])
ck("C2 复合场景原件没动", comp.read_bytes() == vol)
ck("C3 复合场景 attempts 可序列化",
   isinstance(__import__("json").dumps(r["attempts"], default=str), str))
# 策略写坏原件 + 抛异常 + 无产出 + 后续成功，叠一起
def destroy(_c):
    _c.path.write_bytes(b"DESTROYED")
    raise RuntimeError("boom")
def good(_c):
    return pipeline.outcome("intact", "good", "收住了")
m = mk("mix.bin", b"KEEP" * 10)
pm = pipeline.Pipeline("mix").register(
    pipeline.Strategy("destroy", destroy, priority=1),
    pipeline.Strategy("good", good, priority=2))
r = pm.run(ctx(m))
ck("C4 抛异常前改过原件也能被发现", r["status"] == "intact")
ck("C5 原件字节仍是 KEEP", m.read_bytes() == b"KEEP" * 10,
   m.read_bytes()[:20])
# 全链 skipped + override_data（拼合后再没策略能处理）
def sk(_c):
    return pipeline.outcome("skipped", "sk", "不适用")
ps = pipeline.Pipeline("skip").register(
    pipeline.Strategy("sk", sk, priority=1))
f = mk("skip.bin", b"Z" * 20)
c = ctx(f, reports=TMP / "reports")
c.override_data = b"JOINED" * 10
r = ps.run(c)
ck("C6 skipped 终态也留报告", r["status"] == "failed" and bool(r.get("report")),
   r["reason"])
ck("C7 override 不写回原件", f.read_bytes() == b"Z" * 20)

shutil.rmtree(TMP, ignore_errors=True)
bad = [n for n, ok in R if not ok]
print("汇总", len(R), "项 PASS", len(R) - len(bad), "FAIL", len(bad))
for n in bad:
    print("  失败:", n)
sys.exit(1 if bad else 0)
