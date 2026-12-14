# -*- coding: utf-8 -*-
"""复合场景闭环探针：重复运行、重名、日期目录、特性叠加。"""
from __future__ import annotations
import shutil, subprocess, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from PIL import Image
from phototidy.config import Config
from phototidy.core import read_taken_time
from phototidy.organizer import organize

B = Path("/tmp/pt_closure")
shutil.rmtree(B, ignore_errors=True)
R = []

def ck(n, c, d=""):
    R.append((n, bool(c)))
    print(("PASS" if c else "FAIL"), n, d, flush=True)

def mk(p, when=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (8, 8), "blue")
    if when:
        e = im.getexif()
        e[36867] = when.strftime("%Y:%m:%d %H:%M:%S")
        im.save(p, "JPEG", exif=e)
    else:
        im.save(p, "JPEG")
    return p

def cli(s):
    return subprocess.run(f"python3 -m phototidy {s}", cwd=ROOT,
                          shell=True, capture_output=True, text=True)

print("=== 修复点 ===")
s = B / "p1"; mk(s / "a.jpg", datetime(2023, 8, 1))
for _ in range(5): cli(f"{s}")
ck("默认 dest 在源内，跑 5 次不增殖",
   [p.name for p in s.rglob("*.jpg")] == ["a.jpg"])
s = B / "p2"; mk(s / "a.jpg", datetime(2023, 8, 1))
for _ in range(5): cli(f"{s} --copy")
ck("copy + dest 在源内，跑 5 次不增殖",
   sorted(p.relative_to(s).as_posix() for p in s.rglob("*.jpg"))
   == ["a.jpg", "整理后/2023/08/a.jpg"])
out = B / "p4" / "out" / "2023" / "08"
mk(out / "same.jpg"); (out / "same_1.jpg").write_bytes(b"x")
a = mk(B / "p4" / "a" / "same.jpg", datetime(2023, 8, 1))
b = mk(B / "p4" / "b" / "same.jpg", datetime(2023, 8, 1))
r = organize(B / "p4", B / "p4" / "out", Config(copy=True))
ck("磁盘已有 _1 + 批次重名，无滚长后缀",
   all("_1_1" not in p.name for p in (B / "p4" / "out").rglob("*.jpg")))
p = B / "p5" / "2023" / "08备份" / "x.jpg"; mk(p)
ck("08备份 不当成月份目录", read_taken_time(p)[1] != "filepath")

print("=== 类似问题 ===")
s = B / "s1"; mk(s / "src" / "a.jpg", datetime(2021, 2, 3))
cli(f"{s/'src'} {s/'src'/'归档'}"); cli(f"{s/'src'} {s/'src'/'归档'}")
ck("显式 dest 在源内", [p.name for p in (s / "src").rglob("*.jpg")] == ["a.jpg"])
s = B / "s2"; mk(s / "a.jpg", datetime(2020, 1, 1)); cli(f"{s} {s}")
ck("dest == source 不自我吞噬", len(list(s.rglob("*.jpg"))) == 1)

print("=== 复合挖掘 ===")
s = B / "d1"; mk(s / "a.jpg", datetime(2023, 8, 1)); (s / "c.mp4").write_bytes(b"v")
for _ in range(3): cli(f"{s} --copy --include-videos --strict-date")
ck("copy × 视频 × strict × dest 在源内",
   all("_1" not in p.name for p in s.rglob("*") if p.is_file()),
   sorted(p.name for p in s.rglob("*") if p.is_file()))
s = B / "d2"; mk(s / "a" / "same.jpg", datetime(2023, 8, 1)); mk(s / "b" / "same.jpg", datetime(2023, 8, 1))
for _ in range(3): cli(f"{s} --copy")
ck("重名 × copy × 重复运行",
   all("_1_1" not in p.name for p in s.rglob("*") if p.is_file()))
s = B / "d3"; mk(s / "a.jpg", datetime(2023, 8, 1))
r = cli(f"{s} {B/'d3out'} --date-fmt '%Y/%m/%d' --copy --include-videos --strict-date")
ck("多特性叠加 CLI 不崩", r.returncode == 0)
s = B / "d4"; mk(s / "a.jpg", datetime(2023, 8, 1)); cli(f"{s} {s/'整理后'}")
r = cli(f"{s} --dry-run")
ck("全整理完再预演为空", "没找到可整理" in r.stdout)

bad = [n for n, o in R if not o]
print("\n汇总", len(R), "项 PASS", len(R) - len(bad), "FAIL", len(bad))
for n in bad: print("  失败:", n)
sys.exit(1 if bad else 0)
