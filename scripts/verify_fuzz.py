#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全局扫描：每个策略喂空/畸形/正常输入，挖没覆盖到的崩溃与自相矛盾。"""

from __future__ import annotations

import os
import random
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["PYTHONPATH"] = str(ROOT)

from mods import formats, pipeline
from mods import strategies_archive, strategies_audio, strategies_generic
from mods import strategies_image, strategies_video

TMP = ROOT / ".tmp-fuzz"
R = []


def ck(name, ok, detail=""):
    R.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name, str(detail)[:220], flush=True)


def setup():
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)


def mk(data):
    p = TMP / "case.bin"
    p.write_bytes(data)
    return p


def ctx(p):
    return pipeline.Context(p, yes=False, dry_run=True, on_failure="keep",
                            reports=TMP / "reports", ffmpeg=None, ffprobe=None,
                            reference=None)


setup()
P = pipeline.build_default()
random.seed(7)
inputs = {
    "empty": b"",
    "one": b"X",
    "zeros": b"\x00" * 512,
    "random": bytes(random.randrange(256) for _ in range(2048)),
    "ff": b"\xff" * 1024,
    "short-magic": b"PK\x03\x04",
    "bad-riff": b"RIFF" + b"\xff" * 12,
    "bad-ftyp": b"\x00\x00\x00\x18ftyp" + b"\xff" * 8,
    "bad-mpeg": b"ID3\x03\x00\x00" + b"\xff" * 6 + b"\x00" * 40,
}

print("=== 每策略 × 每畸形输入 ===")
crashes, illegal, missing = [], [], []
for s in P.strategies:
    for label, data in inputs.items():
        c = ctx(mk(data))
        try:
            o = s.fn(c)
        except KeyboardInterrupt:
            raise
        except Exception as e:
            # 管线会接住，但策略自己不该在每个畸形输入上都炸
            crashes.append((s.name, label, type(e).__name__, str(e)[:80]))
            continue
        if not isinstance(o, dict):
            missing.append((s.name, label, "非 dict"))
            continue
        if o.get("status") not in pipeline.OUTCOMES:
            illegal.append((s.name, label, o.get("status")))
        if "outputs" in o and not isinstance(o["outputs"], list):
            illegal.append((s.name, label, "outputs 不是 list"))
ck("F1 没有策略在畸形输入上抛异常", not crashes, crashes[:8])
ck("F2 没有非法状态或非 dict 结果", not illegal and not missing,
   (illegal + missing)[:8])

print("=== 状态与产出自洽 ===")
contradictions = []
for s in P.strategies:
    for label, data in inputs.items():
        c = ctx(mk(data))
        try:
            o = s.fn(c)
        except Exception:
            continue
        if o.get("status") in ("intact", "repaired") and o.get("outputs"):
            # 预演模式不该有输出，有了说明 write_result 忽略 dry_run
            contradictions.append((s.name, label, "预演却产出"))
        if o.get("status") == "failed" and o.get("outputs"):
            contradictions.append((s.name, label, "failed 却产出"))
ck("F3 预演不产出、失败不产出", not contradictions, contradictions[:8])

print("=== 整链 × 畸形输入 ===")
bad = []
for label, data in inputs.items():
    p = mk(data)
    before = p.read_bytes()
    c = ctx(p)
    try:
        o = P.run(c)
    except Exception as e:
        bad.append((label, "run 抛异常", repr(e)))
        continue
    if o["status"] not in pipeline.OUTCOMES:
        bad.append((label, "非法终态", o["status"]))
    if p.read_bytes() != before:
        bad.append((label, "原件被改", ""))
    if not isinstance(o.get("attempts"), list):
        bad.append((label, "attempts 缺失", ""))
    if not isinstance(o.get("notes"), list):
        bad.append((label, "notes 缺失", ""))
ck("F4 十种畸形输入全链不崩、原件不动、字段齐全", not bad, bad[:8])

print("=== formats.probe × 畸形输入 ===")
bad2 = []
for label, data in inputs.items():
    p = mk(data)
    try:
        f = formats.probe(p)
    except Exception as e:
        bad2.append((label, repr(e)))
        continue
    if f["kind"] not in formats.known_kinds() + ["unknown", "riff"]:
        bad2.append((label, "未登记 kind", f["kind"]))
    if not isinstance(f["notes"], list):
        bad2.append((label, "notes 非 list"))
ck("F5 格式识别不崩且字段稳定", not bad2, bad2[:8])

print("=== 指纹与快照恢复 ===")
p = mk(b"ORIGINAL" * 100)
c = ctx(p)
ck("F6 初始指纹判原件完好", c.original_intact())
p.write_bytes(b"CHANGED")
ck("F7 改动后指纹能发现", not c.original_intact())
ck("F8 快照能还原", c.restore_original() and p.read_bytes() == b"ORIGINAL" * 100)
c2 = ctx(mk(b"X" * 10))
c2.path.unlink()
ck("F9 文件被删时指纹返回 False", not c2.original_intact())
ck("F10 删了之后 restore 不抛异常", isinstance(c2.restore_original(), bool))
o = pipeline.outcome("failed", reason="x")
c3 = ctx(mk(b"Y" * 20))
c3.path.write_bytes(b"Z" * 20)
r = pipeline.Pipeline("p").register(
    pipeline.Strategy("noop", lambda _c: pipeline.outcome("failed", "noop", "没戏"),
                      priority=1)).run(c3)
ck("F11 _finalize 能发现并还原被改的原件",
   r.get("original_modified") is True and c3.path.read_bytes() == b"Y" * 20,
   {"modified": r.get("original_modified"), "notes": r["notes"]})
ck("F12 还原会写进 notes", any("还原" in n for n in r["notes"]), r["notes"])

shutil.rmtree(TMP, ignore_errors=True)
bad = [n for n, ok in R if not ok]
print("汇总", len(R), "项 PASS", len(R) - len(bad), "FAIL", len(bad))
for n in bad:
    print("  失败:", n)
sys.exit(1 if bad else 0)
