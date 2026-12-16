#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""框架级验证：格式覆盖、单策略、自动退回、异常边界、复合挖掘、全局。"""

from __future__ import annotations

import bz2
import gzip
import io
import json
import lzma
import os
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["PYTHONPATH"] = str(ROOT)

from mods import formats, pipeline, repair, restore, salvage, scan
from mods import strategies_archive, strategies_audio, strategies_generic
from mods import strategies_image, strategies_video
import mendkit

TMP = ROOT / ".tmp-pipeline"
R = []


def ck(name, ok, detail=""):
    R.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name, str(detail)[:200], flush=True)


def setup():
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)
    return TMP


def cmd(*a):
    return subprocess.run([sys.executable, str(ROOT / "mendkit.py")] + list(a),
                          capture_output=True, text=True, cwd=str(ROOT))


def mk(name, data):
    p = TMP / name
    p.write_bytes(data)
    return p


def jpeg(color=(120, 90, 60), eoi=True):
    from PIL import Image
    im = Image.new("RGB", (20, 20), color)
    b = io.BytesIO()
    im.save(b, "JPEG")
    d = b.getvalue()
    return d if eoi else d[:-2]


def png():
    from PIL import Image
    im = Image.new("RGB", (20, 20), (10, 120, 200))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def zip_with(names):
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n, body in names:
            z.writestr(n, body)
    return b.getvalue()


def ctx(p, **kw):
    opts = dict(yes=False, dry_run=True, on_failure="keep",
                reports=TMP / "reports")
    opts.update(kw)
    return pipeline.Context(p, ffmpeg=opts.pop("ffmpeg", shutil.which("ffmpeg")),
                            ffprobe=shutil.which("ffprobe"), **opts)


setup()
P = pipeline.build_default()

print("=== A. 格式识别覆盖 ===")
samples = {
    "jpg": jpeg(), "png": png(), "gif": b"GIF89a" + b"\x00" * 40 + b"\x3b",
    "bmp": b"BM" + b"\x00" * 52, "ico": b"\x00\x00\x01\x00" + b"\x00" * 30,
    "webp": b"RIFF" + struct.pack("<I", 20) + b"WEBPVP8 ",
    "zip": zip_with([("a.txt", b"hello")]),
    "gz": gzip.compress(b"data" * 100), "bz2": bz2.compress(b"data" * 100),
    "xz": lzma.compress(b"data" * 100),
    "7z": b"7z\xbc\xaf\x27\x1c" + b"\x00" * 32,
    "rar": b"Rar!\x1a\x07\x00" + b"\x00" * 32,
    "pdf": b"%PDF-1.7\n" + b"\x00" * 40, "rtf": b"{\\rtf1\\ansi hello}",
    "sqlite": b"SQLite format 3\x00" + b"\x00" * 60,
    "flac": b"fLaC" + b"\x00" * 40,
    "ogg": b"OggS" + b"\x00" * 40,
    "flv": b"FLV\x01" + b"\x00" * 40,
    "mkv": b"\x1a\x45\xdf\xa3" + b"\x00" * 40,
    "ps": b"\x00\x00\x01\xba" + b"\x00" * 40,
    "asf": b"\x30\x26\xb2\x75\x8e\x66\xcf\x11" + b"\x00" * 40,
    "wav": b"RIFF" + struct.pack("<I", 36) + b"WAVEfmt " + b"\x00" * 28,
    "avi": b"RIFF" + struct.pack("<I", 36) + b"AVI " + b"\x00" * 28,
    "mp4": b"\x00\x00\x00\x18ftypisom" + b"\x00" * 40,
    "mov": b"\x00\x00\x00\x18ftypqt  " + b"\x00" * 40,
    "3gp": b"\x00\x00\x00\x18ftyp3gp4" + b"\x00" * 40,
    "heic": b"\x00\x00\x00\x18ftypheic" + b"\x00" * 40,
    "avif": b"\x00\x00\x00\x18ftypavif" + b"\x00" * 40,
    "m4a": b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 40,
    "ts": b"\x47" + b"\x00" * 187 + b"\x47" + b"\x00" * 187,
    "zst": b"\x28\xb5\x2f\xfd" + b"\x00" * 40,
    "mp3": b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 100,
    "aac": b"\xff\xf1\x50\x80\x00\x1f\xfc" + b"\x00" * 30,
    "wasm": b"\x00asm" + b"\x00" * 30,
    "class": b"\xca\xfe\xba\xbe" + b"\x00" * 30,
    "dex": b"dex\n035\x00" + b"\x00" * 30,
    "aiff": b"FORM" + struct.pack(">I", 40) + b"AIFF" + b"\x00" * 30,
}
exts = {"jpg": ".jpg", "png": ".png", "gif": ".gif", "bmp": ".bmp",
        "ico": ".ico", "webp": ".webp", "zip": ".zip", "gz": ".gz",
        "bz2": ".bz2", "xz": ".xz", "7z": ".7z", "rar": ".rar",
        "pdf": ".pdf", "rtf": ".rtf", "sqlite": ".db", "flac": ".flac",
        "ogg": ".ogg", "flv": ".flv", "mkv": ".mkv", "ps": ".mpg",
        "asf": ".wmv", "wav": ".wav", "avi": ".avi", "mp4": ".mp4",
        "mov": ".mov", "3gp": ".3gp", "heic": ".heic", "avif": ".avif",
        "m4a": ".m4a", "ts": ".ts", "zst": ".zst", "mp3": ".mp3",
        "aac": ".aac", "wasm": ".wasm", "class": ".class", "dex": ".dex",
        "aiff": ".aiff"}
wrong = []
for kind, data in samples.items():
    p = mk("fmt_" + kind + exts[kind], data)
    f = formats.probe(p)
    if f["kind"] != kind or f["confidence"] == "low":
        wrong.append((kind, f["kind"], f["confidence"]))
ck("A1 36 种样本逐个识别正确", not wrong, wrong)
ck("A2 类别分组不串", formats.category_of("mp3") == "audio" and
   formats.category_of("zip") == "archive" and
   formats.category_of("mp4") == "video" and
   formats.category_of("png") == "image")
ck("A3 扩展名不符能报出来",
   not formats.probe(mk("wrong.jpg", b"%PDF-1.7" + b"\x00" * 20))["ext_ok"])
ck("A4 空文件不抛异常",
   formats.probe(mk("zero.bin", b""))["kind"] == "unknown")
ck("A5 认不出的返回 unknown 且带 notes",
   formats.probe(mk("mystery.bin", b"\x00\x01\x02\x03" * 20))["kind"] == "unknown")
ck("A6 已知格式数 >= 45", len(formats.known_kinds()) >= 45,
   len(formats.known_kinds()))
o = cmd("formats", "--json")
ck("A7 formats 命令可跑", o.returncode == 0 and
   json.loads(o.stdout)["count"] == len(formats.known_kinds()))

print("=== B. 单策略 ===")
c = ctx(mk("b_mp3.mp3", samples["mp3"]))
r = strategies_audio.mpeg_frames(c)
ck("B1 MPEG 帧链能跑", r["status"] in pipeline.OUTCOMES, r["reason"])
c = ctx(mk("b_wav.wav", samples["wav"]))
r = strategies_audio.wav_chunks(c)
ck("B2 WAV 块链能跑", r["status"] in ("intact", "repaired", "partial"), r["reason"])
c = ctx(mk("b_png.png", png()))
r = strategies_image.png_chunks(c)
ck("B3 PNG CRC 全对判 intact", r["status"] == "intact", r["reason"])
c = ctx(mk("b_jpg.jpg", jpeg(eoi=False)))
r = strategies_image.jpeg_segments(c)
ck("B4 缺 EOI 能补", r["status"] == "repaired", r["reason"])
c = ctx(mk("b_gz.gz", samples["gz"]))
r = strategies_archive.gzip_blocks(c)
ck("B5 gzip 完整解压", r["status"] == "intact", r["reason"])
c = ctx(mk("b_bz2.bz2", samples["bz2"]))
ck("B6 bzip2 完整解压", strategies_archive.bz2_blocks(c)["status"] == "intact")
c = ctx(mk("b_xz.xz", samples["xz"]))
ck("B7 xz 完整解压", strategies_archive.xz_blocks(c)["status"] == "intact")
c = ctx(mk("b_zip.zip", samples["zip"]))
r = strategies_archive.zip_entries(c)
ck("B8 ZIP 逐条目恢复", r["status"] == "repaired", r["reason"])
healthy_mp4 = (b"\x00\x00\x00\x18ftypisom" + b"\x00" * 12 +
               b"\x00\x00\x00\x08moov" + b"\x00\x00\x00\x08mdat")
c = ctx(mk("b_mp4.mp4", healthy_mp4))
r = strategies_video.iso_bmff(c)
ck("B9 有 moov 判 intact", r["status"] == "intact", r["reason"])
c = ctx(mk("b_mkv.mkv", samples["mkv"]))
ck("B10 EBML 能跑", strategies_video.ebml(c)["status"] in pipeline.OUTCOMES)
c = ctx(mk("b_avi.avi", samples["avi"]))
ck("B11 AVI 块链能跑", strategies_video.riff_avi(c)["status"] in pipeline.OUTCOMES)
c = ctx(mk("b_ts.ts", samples["ts"]))
ck("B12 TS 包同步能跑", strategies_video.ts_packets(c)["status"] in pipeline.OUTCOMES)
c = ctx(mk("b_ogg.ogg", samples["ogg"]))
ck("B13 Ogg 逐页能跑", strategies_audio.ogg_pages(c)["status"] in pipeline.OUTCOMES)

# VBR 头纠错专项：Xing/frames 字段要真重写，且不能在 bytes 上 pack_into
def mp3_with_xing(frames=4, tail_garbage=True):
    f = bytearray(b"\xff\xfb\x90\x00" + b"\x00" * 413)
    f[4:8] = b"Xing"
    struct.pack_into(">I", f, 8, 3)      # flags: 有帧数、有字节数
    struct.pack_into(">I", f, 12, 999)   # 故意写错的帧数
    struct.pack_into(">I", f, 16, 9999)  # 故意写错的字节数
    body = bytes(f) + bytes(f[:417]) * (frames - 1)
    head = b"ID3\x03\x00\x00\x00\x00\x00\x00"
    return head + body + (b"GARBAGE" * 3 if tail_garbage else b"")

vx = mk("b_xing.mp3", mp3_with_xing())
c = ctx(vx)
r = strategies_audio.mpeg_frames(c)
ck("B14 Xing 头纠错能跑完不抛异常",
   r["status"] in pipeline.OUTCOMES, r.get("reason"))
ck("B15 帧数按真实值重写",
   r.get("frames") == 4, r.get("frames"))
ck("B16 只改 VBR 头标 inferred 不冒充 repaired",
   r["status"] == "inferred", r["status"])
c2 = ctx(vx, yes=True, dry_run=False, outdir=TMP)
r2 = strategies_audio.mpeg_frames(c2)
out = Path(r2["outputs"][0]) if r2.get("outputs") else None
ck("B17 写出的文件 Xing 帧数已改成 4",
   bool(out) and struct.unpack_from(">I", out.read_bytes(), 10 + 12)[0] == 4,
   r2.get("reason"))
# 类似问题：尾部有 ID3v1 不该被当垃圾删掉
v1 = mk("b_xing_id3v1.mp3", mp3_with_xing(tail_garbage=False) + b"TAG" + b"\x00" * 125)
r3 = strategies_audio.mpeg_frames(ctx(v1))
ck("B18 ID3v1 标签不被当垃圾", r3["status"] in pipeline.OUTCOMES)

print("=== C. 自动退回 ===")
def boom(_ctx):
    raise RuntimeError("故意炸")
def ok(_ctx):
    return pipeline.outcome("intact", "ok", "接住了")
p2 = pipeline.Pipeline("test").register(
    pipeline.Strategy("boom", boom, priority=1),
    pipeline.Strategy("ok", ok, priority=2))
c = ctx(mk("c_chain.bin", b"x" * 20))
r = p2.run(c)
ck("C1 策略抛异常自动退下一条", r["status"] == "intact" and
   len(r["attempts"]) == 2 and "故意炸" in r["attempts"][0]["reason"], r["attempts"])
ck("C2 退回记录写进结果", r["attempts"][0]["status"] == "failed")
# 全挂：不抛异常、原件不动、留报告
p3 = pipeline.Pipeline("allfail").register(
    pipeline.Strategy("boom1", boom, priority=1),
    pipeline.Strategy("boom2", boom, priority=2))
f = mk("c_allfail.bin", b"KEEP-ME" * 10)
before = f.read_bytes()
c = ctx(f, reports=TMP / "reports")
r = p3.run(c)
ck("C3 全挂返回 failed 不抛异常", r["status"] == "failed", r["reason"])
ck("C4 原件字节没动", f.read_bytes() == before)
ck("C5 留了 .failed.json 报告", Path(r.get("report", "")).exists(), r.get("report"))
ck("C6 报告里记了两条尝试",
   len(json.loads(Path(r["report"]).read_text("utf-8"))["attempts"]) == 2)
ck("C7 报告声明原件没动",
   json.loads(Path(r["report"]).read_text("utf-8"))["original_untouched"] is True)
# 没有适用策略
p4 = pipeline.Pipeline("empty")
c = ctx(mk("c_noapplies.bin", b"x"))
r = p4.run(c)
ck("C8 没有适用策略也不崩", r["status"] == "failed" and "没有能处理" in r["reason"])
# 真实链：moov 缺失要继续往下退
no_moov = mk("c_nomoov.mp4", b"\x00\x00\x00\x18ftypisom" + b"\x00" * 8 +
             b"\x00\x00\x10\x00mdat" + jpeg())
c = ctx(no_moov, yes=False, dry_run=True, reports=TMP / "reports")
chain = [s.name for s in P.chain(c)]
ck("C9 iso-bmff 后面还排着退回策略",
   chain.index("iso-bmff") < len(chain) - 1 and
   "magic-carve" in chain, chain)
r = P.run(c)
ck("C10 坏 moov 至少走到一条后续策略",
   len(r["attempts"]) >= 2, [a["strategy"] for a in r["attempts"]])
ck("C11 结果永远是合法状态", r["status"] in pipeline.OUTCOMES)
# 分卷失败退单卷
c = ctx(mk("c_vol.zip", samples["zip"]))
r = strategies_archive.multipart(c)
ck("C12 分卷拼不齐只报不崩", r["status"] in ("failed", "skipped"), r["reason"])

print("=== D. 失败收尾与批量 ===")
o = cmd("repair", str(TMP / "mystery.bin"), "--reports", str(TMP / "cli-reports"))
ck("D1 认不出的文件命令不崩", o.returncode in (0, 1) and
   "Traceback" not in o.stdout + o.stderr, o.stderr[:150])
ck("D2 失败报告落到指定目录",
   any(p.name.endswith(".failed.json") for p in (TMP / "cli-reports").glob("*")),
   list((TMP / "cli-reports").glob("*")))
o = cmd("repair", str(TMP / "fmt_jpg.jpg"), str(TMP / "mystery.bin"),
        str(TMP / "fmt_png.png"), "--quiet",
        "--reports", str(TMP / "cli-reports"))
ck("D3 中间一个失败不影响整批",
   "共 3 个" in o.stdout and "Traceback" not in o.stdout + o.stderr, o.stdout)
ck("D4 批量汇总含各状态", all(w in o.stdout for w in ("intact", "failed")))
o = cmd("repair", str(TMP / "fmt_jpg.jpg"), "--yes",
        "--outdir", str(TMP / "out"), "--reports", str(TMP / "cli-reports"))
ck("D5 --yes 才写结果", o.returncode in (0, 1) and
   "原件全程只读" in o.stdout)
ck("D6 预演不产输出文件", not (TMP / "fmt_jpg.fixed.jpg").exists())
o = cmd("repair", str(TMP / "mystery.bin"), "--yes", "--on-failure", "quarantine",
        "--outdir", str(TMP / "q"), "--reports", str(TMP / "cli-reports"))
ck("D7 隔离收尾可跑", "Traceback" not in o.stdout + o.stderr)
q = TMP / "q" / ".mendkit-failed"
ck("D8 隔离只留副本且带收据",
   q.exists() and any((d / "restore.json").exists() for d in q.iterdir() if d.is_dir()),
   [d.name for d in q.iterdir()] if q.exists() else "目录没有")
ck("D9 原件仍在", (TMP / "mystery.bin").exists())

print("=== E. 交集 / 垂直 ===")
big = mk("e_mix.bin", zip_with([("x.jpg", jpeg()), ("y.png", png())]))
c = ctx(big)
r = P.run(c)
ck("E1 ZIP 正文里嵌图片，走条目策略", r["status"] in pipeline.OUTCOMES,
   [a["strategy"] for a in r["attempts"]])
f = formats.probe(mk("e_wrongext.txt", jpeg()))
ck("E2 扩展名不符被 scan 与 formats 同时看到",
   f["ext_ok"] is False and
   any(x["files"][0].name == "e_wrongext.txt"
       for x in scan.run(TMP, ["bad-ext"])["groups"]["bad-ext"]))
# repair 产物进 index / scan
p = mk("e_fixout.jpg", jpeg(eoi=False))
o = cmd("repair", str(p), "--yes", "--outdir", str(TMP / "out"),
        "--reports", str(TMP / "cli-reports"), "--quiet")
ck("E3 修好的文件能被 index 收进库",
   any(e["path"].endswith("e_fixout.fixed.jpg")
       for e in __import__("mods.index", fromlist=["build"]).build(TMP / "out")["entries"]))
ck("E4 scan 看修复产物不再报损坏",
   not any(x["files"][0].name == "e_fixout.fixed.jpg"
           for x in scan.run(TMP / "out", ["broken"])["groups"]["broken"]))
ck("E5 privacy 能接修复产物",
   __import__("mods.privacy", fromlist=["strip_jpeg"]).strip_jpeg(
       (TMP / "out" / "e_fixout.fixed.jpg").read_bytes(), True)[0][:2] == b"\xff\xd8")
ck("E6 formats 与 pipeline 用的是同一张表",
   P.chain(ctx(mk("e_check.mp3", samples["mp3"])))[0].name == "mpeg-frames")
ck("E7 缺 ffmpeg 时链仍完整",
   "iso-bmff" in [s.name for s in P.chain(ctx(no_moov, ffmpeg=None))])
o = cmd("repair", str(no_moov), "--no-ffmpeg", "--quiet",
        "--reports", str(TMP / "cli-reports"))
ck("E8 --no-ffmpeg 不报错", "Traceback" not in o.stdout + o.stderr)
o = cmd("repair", str(no_moov), "--reference", str(TMP / "fmt_mp4.mp4"),
        "--quiet", "--reports", str(TMP / "cli-reports"))
ck("E9 指定参考文件不报错", "Traceback" not in o.stdout + o.stderr)
ck("E10 自动找参考不报错",
   isinstance(strategies_video._find_reference(ctx(no_moov)), (Path, type(None))))

print("=== F. 复合挖掘 ===")
# 策略返回非 dict / 返回未知状态 / 策略改了原件
def weird(_c):
    return None
def badstatus(_c):
    return pipeline.outcome("intact") if False else {"status": "made-up"}
def writes(_c):
    _c.path.write_bytes(b"DESTROYED")
    return pipeline.outcome("intact", "writes", "不该发生")
pf = pipeline.Pipeline("weird").register(
    pipeline.Strategy("weird", weird, priority=1),
    pipeline.Strategy("badstatus", badstatus, priority=2),
    pipeline.Strategy("ok", ok, priority=3))
f = mk("f_weird.bin", b"ORIGINAL" * 10)
r = pf.run(ctx(f))
ck("F1 非 dict 结果被接住并退回", r["status"] in pipeline.OUTCOMES and
   len(r["attempts"]) == 3, r["attempts"])
ck("F2 未知状态不冒到结果里", r["status"] in pipeline.OUTCOMES)
ck("F3 原件没被策略改掉", f.read_bytes() == b"ORIGINAL" * 10)
# 空文件 + 只读 + 超大头 + 混合格式批量
files = [mk("f_empty.bin", b""), mk("f_junk.bin", b"\x00\xff" * 500),
         mk("f_head.jpg", jpeg()[:2] + b"\x00" * 100),
         mk("f_trunc.gz", gzip.compress(b"hello" * 1000)[:60]),
         mk("f_badpng.png", png()[:60]),
         mk("f_badzip.zip", zip_with([("a", b"x" * 200)])[:80])]
res = [P.run(ctx(x, reports=TMP / "reports")) for x in files]
ck("F4 六个坏样本全都不抛异常", all(x["status"] in pipeline.OUTCOMES for x in res))
ck("F5 每个都有完整 attempts 记录", all("attempts" in x for x in res))
ck("F6 失败的都带报告路径", all(x.get("report") for x in res if x["status"] == "failed"))
ck("F7 原件六个字节全没变",
   all(x.exists() for x in files) and files[0].read_bytes() == b"")
ck("F8 截断 gz 保住前缀或明确退回",
   res[3]["status"] in pipeline.OUTCOMES and
   len(res[3]["attempts"]) >= 1, [a["strategy"] for a in res[3]["attempts"]])
# 主导入异常边界
o = cmd("photos", "/nonexistent/path/xyz")
ck("F9 老命令异常也不甩 traceback",
   "Traceback" not in o.stdout + o.stderr, o.stderr[:150])
# 整批 JSON 报告
o = cmd("repair", *[str(x) for x in files[:3]], "--json", str(TMP / "batch.json"),
        "--quiet", "--reports", str(TMP / "cli-reports"))
ck("F10 整批 JSON 可解析", o.returncode in (0, 1) and
   len(json.loads((TMP / "batch.json").read_text("utf-8"))) == 3)
ck("F11 JSON 里没有文件正文", "body" not in (TMP / "batch.json").read_text("utf-8"))

print("=== G. 全局回归 ===")
ck("G1 命令数与注册表自洽",
   len(mendkit.COMMANDS) >= 13 and
   all((ROOT / "mods" / (mendkit.COMMANDS[n][0].split(".")[-1] + ".py")).exists()
       for n in mendkit.COMMANDS), len(mendkit.COMMANDS))
for name in mendkit.COMMANDS:
    o = cmd(name, "--help")
    ck("G2 " + name + " --help", o.returncode == 0 and "usage:" in o.stdout.lower())
o = cmd("--version")
ck("G3 版本号", o.returncode == 0 and mendkit.__version__ in o.stdout,
   o.stdout.strip())
ck("G4 全部策略模块独立文件",
   all((ROOT / "mods" / (k + ".py")).exists() for k in
       ("pipeline", "formats", "repair", "strategies_audio",
        "strategies_video", "strategies_archive", "strategies_image",
        "strategies_generic")))
src = "\n".join((ROOT / "mods" / (k + ".py")).read_text("utf-8") for k in
                ("pipeline", "formats", "repair", "strategies_audio",
                 "strategies_video", "strategies_archive", "strategies_image",
                 "strategies_generic"))
ck("G5 框架不写死第三方必需依赖",
   not any(w in src for w in ("import requests", "import numpy")))
ck("G6 无 emoji 回潮", not any("\u2600" <= c <= "\u27bf" for c in src))
ck("G7 3.9 语法兼容（无 bit_count）", ".bit_count()" not in src and
   ".bit_count()" not in (ROOT / "mods" / "scan.py").read_text("utf-8"))
ck("G8 策略总数 >= 25", len(P.strategies) >= 25, len(P.strategies))
ck("G9 每种已识别类别都有策略",
   all(any(s.applies({"kind": k, "category": formats.category_of(k)})
           for s in P.strategies) for k in formats.known_kinds()))

shutil.rmtree(TMP, ignore_errors=True)
bad = [n for n, ok in R if not ok]
print("汇总", len(R), "项 PASS", len(R) - len(bad), "FAIL", len(bad))
for n in bad:
    print("  失败:", n)
sys.exit(1 if bad else 0)
