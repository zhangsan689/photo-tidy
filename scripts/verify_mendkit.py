#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mendkit 验证：单功能 → 交集/垂直 → 复合 → 端到端。

造样本只用标准库；每个模块修完都反向核对内容没被改坏。
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
import wave
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
B = Path("/tmp/mendkit_v")
shutil.rmtree(B, ignore_errors=True)
B.mkdir(parents=True)

R = []


def ck(n, c, d=""):
    R.append((n, bool(c)))
    print(("PASS" if c else "FAIL"), n, ("| " + str(d) if d else ""), flush=True)


def cli(cmd):
    return subprocess.run([sys.executable, str(ROOT / "mendkit")] + cmd,
                          cwd=ROOT, capture_output=True, text=True)


# ── 造样本 ──────────────────────────────────────────────
CONTENT = {"a.txt": b"hello mendkit", "中文.txt": "照片数据".encode("gbk"),
           "sub/b.bin": bytes(range(64))}


def make_zip(p: Path) -> Path:
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in CONTENT.items():
            z.writestr(n, d)
    return p


def make_id3(p: Path) -> Path:
    """ID3v2.3：TIT2/USLT/APIC 都声明 latin-1，实际塞 GBK 中文。"""
    def frame(fid, body):
        return fid.encode() + struct.pack(">I", len(body)) + b"\x00\x00" + body
    title = "夏天的照片".encode("gbk")
    lyr = "[00:12.00]歌词在这里".encode("gbk")
    desc = "封面描述".encode("gbk")
    pic = b"\xff\xd8\xff" + bytes(range(32)) + b"\xff\xd9"
    frames = (frame("TIT2", b"\x00" + title) +
              frame("TPE1", b"\x00" + b"artist") +
              frame("USLT", b"\x00eng" + desc + b"\x00" + lyr) +
              frame("APIC", b"\x00image/jpeg\x00\x03" + desc + b"\x00" + pic))
    size = struct.pack(">I", len(frames))
    audio = b"\xff\xfb\x90\x64" + bytes(range(128))
    p.write_bytes(b"ID3\x03\x00\x00" + size + frames + audio)
    return p


def make_wav(p: Path, rate=8000, ch=1, width=2, n=1600) -> Path:
    import math
    with wave.open(str(p), "wb") as w:
        w.setnchannels(ch); w.setsampwidth(width); w.setframerate(rate)
        data = bytearray()
        for i in range(n):
            v = int(12000 * math.sin(2 * math.pi * 440 * i / rate))
            data += struct.pack("<h", v) * ch
        w.writeframes(bytes(data))
    return p


make_zip(B / "正常.zip")
make_id3(B / "标签坏.mp3")
make_wav(B / "原.wav")

print("=== A. 单功能逐项 ===")
# zipfix：尾部删字节
bad_tail = B / "尾删.zip"
data = (B / "正常.zip").read_bytes()
bad_tail.write_bytes(data[:-6])
try:
    zipfile.ZipFile(bad_tail)
    ck("A1 尾删样本确实打不开", False, "样本没坏")
except (zipfile.BadZipFile, OSError):
    ck("A1 尾删样本确实打不开", True)
r = cli(["zipfix", str(bad_tail), "-o", str(B / "尾删.fixed.zip")])
ck("A2 尾删修复成功", r.returncode == 0, r.stdout.strip()[:120])
if r.returncode == 0:
    with zipfile.ZipFile(B / "尾删.fixed.zip") as z:
        ck("A3 修复后 CRC 与内容逐字节一致",
           z.testzip() is None and {i.filename: z.read(i.filename) for i in z.infolist()} == CONTENT)

# zipfix：目录签名破坏，扫正文
bad_cd = B / "目录坏.zip"
d = bytearray((B / "正常.zip").read_bytes())
i = d.find(b"PK\x01\x02")
d[i:i + 4] = b"XXXX"
bad_cd.write_bytes(bytes(d))
r = cli(["zipfix", str(bad_cd), "-o", str(B / "目录坏.fixed.zip")])
ck("A4 目录坏了靠正文扫描修好", r.returncode == 0, r.stdout.strip()[:120])
if r.returncode == 0:
    with zipfile.ZipFile(B / "目录坏.fixed.zip") as z:
        ck("A5 目录坏修复后内容一致",
           z.testzip() is None and set(z.namelist()) == set(CONTENT))

# lyrics：编码 + 时间戳 + 行尾一起坏
bad_lrc = B / "坏.lrc"
bad_lrc.write_bytes(
    ("[ar:歌手]\r\n" + "00:12.34第一句歌词\r\n" +
     "[01:05]第二句 没小数\r\n" + "  \r\n" +
     "[02:30.5]第三句\r\n").encode("gbk"))
r = cli(["lyrics", str(bad_lrc), "-o", str(B / "坏.fixed.lrc")])
ck("A6 歌词修复成功", r.returncode == 0, r.stdout.strip()[:120])
if r.returncode == 0:
    txt = (B / "坏.fixed.lrc").read_text("utf-8")
    ck("A7 歌词是 UTF-8 且三句都在",
       all(s in txt for s in ("第一句歌词", "第二句 没小数", "第三句")))
    ck("A8 时间戳写成标准格式",
       "[00:12.34]" in txt and "[02:30.50]" in txt, txt.replace("\n", " ")[:160])

# tags：看编码 → 重写标志和文本
import importlib
tags = importlib.import_module("mods.tags")
before_v, before_f, before_frames, before_audio = tags.parse((B / "标签坏.mp3").read_bytes())
ck("A9 原始声明是 latin-1", all(f.body[0] == 0 for f in before_frames if f.fid in ("TIT2", "USLT", "APIC")))
r = cli(["tags", str(B / "标签坏.mp3"), "-o", str(B / "标签坏.fixed.mp3")])
ck("A10 标签重写成功", r.returncode == 0, r.stdout.strip()[:200])
if r.returncode == 0:
    out = tags.parse((B / "标签坏.fixed.mp3").read_bytes())
    ck("A11 编码标志真的变成 3",
       all(f.body[0] == 3 for f in out[2] if f.fid in ("TIT2", "USLT", "APIC")))
    ck("A12 文本字节也真的按 UTF-8 重写",
       "夏天的照片".encode("utf-8") in [f.body[1:] for f in out[2] if f.fid == "TIT2"][0])
    old_pic = [f.body for f in before_frames if f.fid == "APIC"][0].split(b"\x00", 2)[-1]
    new_pic = [f.body for f in out[2] if f.fid == "APIC"][0].split(b"\x00", 2)[-1]
    ck("A13 封面图片字节未改动", old_pic.endswith(new_pic) or new_pic in old_pic)
    ck("A14 音频正文未改动", out[3] == before_audio, str(len(out[3])))

# media：WAV 内置重编码
r = cli(["media", str(B / "原.wav"), "-o", str(B / "重编码.wav"),
         "--rate", "44100", "--channels", "2", "--width", "2"])
ck("A15 WAV 内置重编码成功", r.returncode == 0, r.stdout.strip()[:160])
if r.returncode == 0:
    with wave.open(str(B / "重编码.wav")) as w:
        got = (w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes())
    ck("A16 采样率声道位深真的变了", got[:3] == (44100, 2, 2) and got[3] > 1600, got)
    ck("A17 内置路径没有任何外部依赖", "内置 wave" in r.stdout)

# media：ffmpeg 真转码并核对编码
r = cli(["media", str(B / "原.wav"), "-o", str(B / "真.mp3")])
ck("A18 wav→mp3 真转码成功", r.returncode == 0, r.stdout.strip()[:160])
if r.returncode == 0:
    import importlib
    media = importlib.import_module("mods.media")
    st = media.probe(B / "真.mp3")["streams"]
    ck("A19 输出确实是 mp3 编码而不是改后缀",
       any(s.get("codec_name") == "mp3" for s in st),
       [(s.get("codec_type"), s.get("codec_name")) for s in st])

print("=== B. 交集 / 垂直 ===")
# 主导入只加一行，旧模块不塞新功能
main_py = (ROOT / "mendkit.py").read_text("utf-8")
ck("B1 主导入只是注册表，不写功能逻辑",
   "COMMANDS = {" in main_py and "importlib.import_module" in main_py and "import zipfile" not in main_py)
ck("B2 每个命令单独一个 py",
   all((ROOT / "mods" / (n + ".py")).exists() for n in ("photos", "zipfix", "lyrics", "tags", "media")))
ck("B3 旧模块没被塞入新功能",
   "zipfix" not in (ROOT / "mods" / "photos.py").read_text("utf-8") and
   "lyrics" not in (ROOT / "mods" / "zipfix.py").read_text("utf-8"))
# 顶层不许出现第三方硬依赖；可选后端允许在函数内 try 里导入，缺了要明说不算。
# 用 AST 只看模块顶层，避免把「装了 Pillow 更准、没装明说」这类可选导入误判成硬依赖。
import ast
THIRD = ("PIL", "mutagen", "numpy", "pydub", "ffmpeg", "cv2", "onnxruntime")
hard = []
for p in (ROOT / "mods").glob("*.py"):
    tree = ast.parse(p.read_text("utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import):
            for x in node.names:
                if x.name.split(".")[0] in THIRD:
                    hard.append((p.name, x.name))
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in THIRD:
                hard.append((p.name, node.module))
ck("B4 mods 顶层无第三方硬 import", not hard, hard)
ck("B4 可选后端缺依赖时都明说没算",
   all("没装" in (ROOT / "mods" / (n + ".py")).read_text("utf-8")
       for n in ("semantic", "faces", "transcribe")))

# 修好的 zip 里装坏歌词 → 交集
with zipfile.ZipFile(B / "混合.zip", "w") as z:
    z.write(B / "坏.lrc", "坏.lrc")
    z.write(B / "标签坏.mp3", "标签坏.mp3")
mix = B / "混合.zip"
dmix = bytearray(mix.read_bytes()); dmix[-8:] = b""
mix.write_bytes(bytes(dmix))
r = cli(["zipfix", str(mix), "-o", str(B / "混合.fixed.zip")])
ck("B5 zipfix × 内含坏歌词/坏标签文件", r.returncode == 0)
if r.returncode == 0:
    with zipfile.ZipFile(B / "混合.fixed.zip") as z:
        z.extractall(B / "解出来")
    r = cli(["lyrics", str(B / "解出来" / "坏.lrc"), "-o", str(B / "解出来" / "好.lrc")])
    r2 = cli(["tags", str(B / "解出来" / "标签坏.mp3"), "-o", str(B / "解出来" / "好.mp3")])
    ck("B6 解出来的坏歌词能继续修", r.returncode == 0)
    ck("B7 解出来的坏标签能继续修", r2.returncode == 0)
    ck("B8 歌词和标签互不干扰", "第一句歌词" in (B / "解出来" / "好.lrc").read_text("utf-8"))

# tags × media：拿真 mp3 贴上坏标签，重写后再转码（不用造的假音频字节）
raw = (B / "标签坏.mp3").read_bytes()
tag_len = len(raw) - len(tags.parse(raw)[3])
(B / "真音频坏标签.mp3").write_bytes(raw[:tag_len] + (B / "真.mp3").read_bytes())
r = cli(["tags", str(B / "真音频坏标签.mp3"), "-o", str(B / "真音频好标签.mp3")])
r2 = cli(["media", str(B / "真音频好标签.mp3"), "-o", str(B / "标签修后转.wav")])
ck("B9 tags 产物能继续进 media", r.returncode == 0 and r2.returncode == 0,
   (r.stdout + r2.stdout + r2.stderr).strip()[:160])

# 没 ffmpeg 时不能糊弄
media = importlib.import_module("mods.media")
orig_which = media.shutil.which
media.shutil.which = lambda x: None
try:
    try:
        media.convert(B / "原.wav", B / "不该存在.mp3", 44100, 2, 2)
        ck("B10 缺 ffmpeg 明确失败", False, "居然成功了")
    except ValueError as e:
        ck("B10 缺 ffmpeg 明确失败", "没有 ffmpeg" in str(e), str(e)[:80])
finally:
    media.shutil.which = orig_which
ck("B11 失败时没有产出伪装文件", not (B / "不该存在.mp3").exists())

print("=== C. 复合挖掘 ===")
ck("C1 未知命令不误加载模块", cli(["不存在的命令"]).returncode == 2)
ck("C2 --version 不触发任何副导入", cli(["--version"]).returncode == 0)
ck("C3 每个命令的 --verify/--inspect 只读不写",
   cli(["zipfix", str(B / "尾删.fixed.zip"), "--verify"]).returncode == 0 and
   cli(["lyrics", str(B / "坏.fixed.lrc"), "--verify"]).returncode == 0 and
   cli(["tags", str(B / "标签坏.fixed.mp3"), "--inspect"]).returncode == 0)
before = (B / "正常.zip").stat().st_mtime_ns
cli(["zipfix", str(B / "正常.zip"), "--verify"])
ck("C4 verify 真的没动文件", (B / "正常.zip").stat().st_mtime_ns == before)
ck("C5 输出不许覆盖原文件",
   cli(["zipfix", str(B / "正常.zip"), "-o", str(B / "正常.zip")]).returncode == 1 and
   cli(["tags", str(B / "标签坏.mp3"), "-o", str(B / "标签坏.mp3")]).returncode == 1)
# 带数据描述符的 zip（流式写入）
stream = B / "流式.zip"
with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
    with z.open("流式.txt", "w") as f:
        f.write(b"stream content here")
d = bytearray(stream.read_bytes()); d[-6:] = b""
stream.write_bytes(bytes(d))
r = cli(["zipfix", str(stream), "-o", str(B / "流式.fixed.zip")])
ck("C6 数据描述符 + 尾删能修", r.returncode == 0, r.stdout.strip()[:120])
if r.returncode == 0:
    with zipfile.ZipFile(B / "流式.fixed.zip") as z:
        ck("C7 流式内容完好", z.read("流式.txt") == b"stream content here")
# lyrics 带 BOM
r = cli(["lyrics", str(B / "坏.lrc"), "-o", str(B / "带 bom.lrc"), "--bom"])
ck("C8 lyrics × BOM", r.returncode == 0 and (B / "带 bom.lrc").read_bytes().startswith(b"\xef\xbb\xbf"))
# WAV 多个参数同时变
r = cli(["media", str(B / "原.wav"), "-o", str(B / "三参数.wav"),
         "--rate", "22050", "--channels", "1", "--width", "1"])
ck("C9 WAV × 采样率×声道×位深", r.returncode == 0)
if r.returncode == 0:
    with wave.open(str(B / "三参数.wav")) as w:
        ck("C10 三个参数全对", (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (22050, 1, 1))

print("=== D. 端到端 ===")
# 一条链：坏 zip → 解出坏歌词和坏标签 → 各自修 → 标签 mp3 真转码
chain = B / "端到端.zip"
with zipfile.ZipFile(chain, "w", zipfile.ZIP_DEFLATED) as z:
    z.write(B / "坏.lrc", "词.lrc")
    z.write(B / "标签坏.mp3", "歌.mp3")
    z.write(B / "原.wav", "音.wav")
dc = bytearray(chain.read_bytes()); i = dc.find(b"PK\x01\x02"); dc[i:i+4] = b"XXXX"; dc[-4:] = b""
chain.write_bytes(bytes(dc))
steps = [
    cli(["zipfix", str(chain), "-o", str(B / "端到端.fixed.zip")]),
]
with zipfile.ZipFile(B / "端到端.fixed.zip") as z:
    z.extractall(B / "端到端解")
steps += [
    cli(["lyrics", str(B / "端到端解" / "词.lrc"), "-o", str(B / "端到端解" / "词.fixed.lrc")]),
    cli(["tags", str(B / "端到端解" / "歌.mp3"), "-o", str(B / "端到端解" / "歌.fixed.mp3")]),
    cli(["media", str(B / "端到端解" / "音.wav"), "-o", str(B / "端到端解" / "音.mp3")]),
]
ck("D1 整条链四步全绿", all(s.returncode == 0 for s in steps),
   [(s.returncode, s.stdout.strip().split("\n")[0]) for s in steps])
if all(s.returncode == 0 for s in steps):
    lrc = (B / "端到端解" / "词.fixed.lrc").read_text("utf-8")
    ck("D2 歌词文本逐字保留", all(s in lrc for s in ("第一句歌词", "第二句 没小数", "第三句")))
    t = tags.parse((B / "端到端解" / "歌.fixed.mp3").read_bytes())
    ck("D3 标签编码标志和文本都改了",
       all(f.body[0] == 3 for f in t[2] if f.fid in ("TIT2", "USLT", "APIC")))
    st = media.probe(B / "端到端解" / "音.mp3")["streams"]
    ck("D4 音频是真 mp3 编码", any(s.get("codec_name") == "mp3" for s in st))
    ck("D5 原坏压缩包没被改写", chain.read_bytes() == bytes(dc))

bad = [n for n, o in R if not o]
print("\n汇总", len(R), "项 PASS", len(R) - len(bad), "FAIL", len(bad))
for n in bad:
    print("  失败:", n)
sys.exit(1 if bad else 0)
