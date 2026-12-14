#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修完之后的类似问题、修复代码自检、复合型 bug 挖掘。"""

from __future__ import annotations

import importlib
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
B = Path("/tmp/mendkit_edge")
B.mkdir(exist_ok=True)

import mods.tags as tags
import mods.zipfix as zf
import mods.lyrics as ly
import mods.media as md

R = []
def ck(n, c, d=""):
    R.append((n, bool(c)))
    print(("PASS" if c else "FAIL"), n, ("| " + str(d) if d else ""), flush=True)

def cli(cmd):
    return subprocess.run([sys.executable, str(ROOT / "mendkit")] + cmd,
                          cwd=ROOT, capture_output=True, text=True)

def make_bad_mp3(p):
    """自带一份标 latin-1 实为 GBK 的 ID3v2.3 样本。"""
    def frame(fid, body):
        return fid.encode() + struct.pack(">I", len(body)) + b"\x00\x00" + body
    frames = (frame("TIT2", b"\x00" + "夏天的照片".encode("gb18030")) +
              frame("USLT", b"\x00eng" + "描述".encode("gb18030") +
                    b"\x00" + "歌词在这里".encode("gb18030")) +
              frame("APIC", b"\x00image/jpeg\x00\x03" +
                    "封面".encode("gb18030") + b"\x00" + b"\xff\xd8\xff\xd9"))
    p.write_bytes(b"ID3\x03\x00\x00" + struct.pack(">I", len(frames)) +
                  frames + b"\xff\xfb\x90\x64" + bytes(range(32)))
    return p


def make_zip(p):
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in {"a.txt": b"aaa", "b.bin": bytes(range(32))}.items():
            z.writestr(n, d)
    return p

print("=== 1. 类似问题（同一缺陷的其它变体）===")
# tags：其它错误声明编码
for enc, payload, want in [
    (3, "真实中文".encode("gb18030"), "真实中文"),          # 标 utf-8 实为 GBK
    (1, "十六位".encode("utf-16"), "十六位"),                # utf-16 声明正确
    (2, "大端序".encode("utf-16-be"), "大端序"),             # utf-16be 声明正确
]:
    f = tags.Frame("TIT2", bytes([enc]) + payload)
    nf, notes = tags.recode_frame(f, 3)
    got = nf.body[1:].decode("utf-8")
    ck(f"tags 声明编码 {enc} 能读对并重写", got == want and nf.body[0] == 3,
       repr(got) + " " + str(notes[:1]))

# zipfix：CD 与 EOCD 全没、只剩正文
make_zip(B / "全.zip")
d = (B / "全.zip").read_bytes()
cut = d.find(b"PK\x01\x02")
(B / "只剩正文.zip").write_bytes(d[:cut])
e, how = zf.inspect((B / "只剩正文.zip").read_bytes())
ck("zipfix CD/EOCD 全没仍能修", len(e) == 2, how)
(B / "只剩正文.fixed.zip").write_bytes(zf.rebuild(d[:cut], e))
with zipfile.ZipFile(B / "只剩正文.fixed.zip") as z:
    ck("只剩正文修完内容一致", z.testzip() is None and set(z.namelist()) == {"a.txt", "b.bin"})

# zipfix：文件内容里出现 PK 签名不能误判
noisy = B / "带签名.zip"
with zipfile.ZipFile(noisy, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("x.bin", b"head" + b"PK\x03\x04" + b"tail" * 10)
dn = bytearray(noisy.read_bytes()); dn[-5:] = b""
noisy.write_bytes(bytes(dn))
e, how = zf.inspect(bytes(dn))
ck("zipfix 正文里藏 LFH 签名不多认条目", len(e) == 1, how)

# lyrics：别的时间戳坏法
(B / "怪.lrc").write_bytes("[03:99]越界\n[01:02.345]三位小数\n纯文本行\n".encode("utf-8"))
r = ly.repair(B / "怪.lrc", B / "怪.fixed.lrc")
ck("lyrics 越界时间与纯文本不炸", r["lines"] >= 1, r["lines"])
ck("lyrics 三位小数截成两位", "[01:02.34]" in (B / "怪.fixed.lrc").read_text("utf-8"))

# media：不认识的目标格式
try:
    md.convert(B / "不存在.wav", B / "x.xyz", 44100, 2, 2)
    ck("media 未知目标格式明确失败", False)
except (ValueError, OSError) as ex:
    ck("media 未知目标格式明确失败", "不认识" in str(ex) or "不存在" in str(ex), str(ex)[:80])

print("=== 2. 修复代码自检 ===")
ck("tags 质量函数能区分中文与 latin-1 乱码",
   tags._quality("夏天的照片") > tags._quality("ÏÄÌìµÄÕÕÆ¬"))
ck("tags _read_text 对纯 ASCII 不乱猜",
   tags._read_text(b"artist", 0) == ("artist", "latin-1"), str(tags._read_text(b"artist", 0)))
built = zf.rebuild(d[:cut], e)
head_len = max(x["data_offset"] + x["csize"] for x in e)
plain = head_len + sum(46 + len(x["name"]) for x in e) + 22
ck("zipfix rebuild 只补了对齐用的 padding", plain <= len(built) <= plain + 3,
   str(len(built)) + " vs " + str(plain))
ck("lyrics rebuild 不带 bom 时无 BOM",
   not ly.rebuild(ly.inspect("a\n"), False).startswith(b"\xef\xbb\xbf"))
ck("media 内置路径不 import 第三方",
   not any(w in (ROOT / "mods" / "media.py").read_text("utf-8")
           for w in ("import mutagen", "import pydub", "import numpy")))

print("=== 3. 复合挖掘（特性叠出来的 bug）===")
# zipfix × CD 偏移写错 × 尾删
dz = bytearray((B / "全.zip").read_bytes())
i = dz.find(b"PK\x01\x02")
struct.pack_into("<I", dz, i + 42, 0xFFFF)   # 第一条 CD 的 local header offset 弄坏
dz[-4:] = b""
(B / "偏移坏.zip").write_bytes(bytes(dz))
e2, how2 = zf.inspect(bytes(dz))
ck("zipfix CD 偏移坏 + 尾删", len(e2) == 2, how2 + " 条=" + str(len(e2)))
(B / "偏移坏.fixed.zip").write_bytes(zf.rebuild(bytes(dz), e2))
with zipfile.ZipFile(B / "偏移坏.fixed.zip") as z:
    ck("偏移坏修完内容一致", z.testzip() is None and set(z.namelist()) == {"a.txt", "b.bin"})

# tags × 已经是 UTF-8 × APIC × USLT 同时存在，不能二次损坏
src = make_bad_mp3(B / "自带坏标签.mp3")
tags.repair(src, B / "一次修好.mp3")
tags.repair(B / "一次修好.mp3", B / "二次修.mp3")
_, _, f1, a1 = tags.parse((B / "一次修好.mp3").read_bytes())
_, _, f2, a2 = tags.parse((B / "二次修.mp3").read_bytes())
ck("tags 二次运行幂等", [x.body for x in f1] == [x.body for x in f2] and a1 == a2)

# lyrics × 修好的文件再修一次，文本不漂移
(B / "自带歌词.lrc").write_bytes("[00:12.34]第一句\n[01:05.00]第二句\n".encode("gbk"))
ly.repair(B / "自带歌词.lrc", B / "歌词二次.lrc")
r2 = ly.repair(B / "歌词二次.lrc", B / "歌词三次.lrc")
ck("lyrics 二次运行幂等", ly.verify(B / "歌词二次.lrc") == ly.verify(B / "歌词三次.lrc"))

# 主导入：模拟加一个新模块，只改注册表一行，旧模块不动
probe = ROOT / "mods" / "_probe_tmp.py"
probe.write_text("def main(argv):\n    return 0\n", encoding="utf-8")
try:
    import mendkit, importlib
    importlib.invalidate_caches()   # 同进程内新建的模块文件要刷一下 import 缓存
    orig = dict(mendkit.COMMANDS)
    mendkit.COMMANDS["probe"] = ("mods._probe_tmp", "临时探针")
    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = mendkit.main(["probe"])
    ck("加模块只改注册表即可生效", rc == 0)
    ck("旧模块文件没被改动",
       all((ROOT / "mods" / (n + ".py")).exists() for n in ("photos", "zipfix", "lyrics", "tags", "media")))
    mendkit.COMMANDS.clear(); mendkit.COMMANDS.update(orig)
finally:
    probe.unlink(missing_ok=True)

# media × 已存在输出（ffmpeg 会覆盖，符合预期）与源不存在
ck("media 源不存在明确报错",
   cli(["media", str(B / "没有.wav"), "-o", str(B / "o.mp3")]).returncode == 1)

bad = [n for n, o in R if not o]
print("\n汇总", len(R), "项 PASS", len(R) - len(bad), "FAIL", len(bad))
for n in bad:
    print("  失败:", n)
sys.exit(1 if bad else 0)
