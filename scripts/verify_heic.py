# -*- coding: utf-8 -*-
"""HEIC 支持的单功能 → 交集/垂直 → 复合 → 端到端验证。"""
from __future__ import annotations
import hashlib, shutil, subprocess, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from PIL import Image
import pillow_heif
pillow_heif.register_heif_opener()
from phototidy.config import Config
from phototidy.core import read_taken_time, scan_files
from phototidy.organizer import organize

B = Path("/tmp/pt_heic")
shutil.rmtree(B, ignore_errors=True)
R = []
def ck(n, c, d=""):
    R.append((n, bool(c)))
    print(("PASS" if c else "FAIL"), n, ("| " + str(d) if d else ""), flush=True)
def heic(p, when=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (16, 16), "orange")
    ex = im.getexif()
    if when: ex[36867] = when.strftime("%Y:%m:%d %H:%M:%S")
    im.save(p, "HEIF", exif=ex)
    return p
def jpg(p, when=None):
    p.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (16, 16), "blue")
    ex = im.getexif()
    if when: ex[36867] = when.strftime("%Y:%m:%d %H:%M:%S")
    im.save(p, "JPEG", exif=ex)
    return p
def cli(s):
    return subprocess.run(f"python3 -m phototidy {s}", cwd=ROOT,
                          shell=True, capture_output=True, text=True)

print("=== A. 单功能 ===")
p = heic(B / "a" / "iPhone.heic", datetime(2022, 5, 6, 7, 8, 9))
ck("A1 HEIC EXIF", read_taken_time(p) == (datetime(2022, 5, 6, 7, 8, 9), "exif"))
q = heic(B / "a" / "IMG_20200102.heic")
ck("A2 无 EXIF 的 HEIC 走文件名", read_taken_time(q)[1] == "filename")
ck("A3 扫描能认出 .heic", "iPhone.heic" in [x.name for x in scan_files(B / "a")])
ck("A4 普通 jpg 不受 opener 全局注册影响",
   read_taken_time(jpg(B / "a" / "普通.jpg", datetime(2021, 1, 2, 3, 4, 5)))[1] == "exif")
ck("A5 EXIF 优先于 HEIC 文件名", read_taken_time(heic(B / "a" / "IMG_20200102_x.heic", datetime(2022, 5, 6)))[1] == "exif")

print("=== B. 交集 / 垂直（HEIC × 旧特性）===")
s = B / "b1"; heic(s / "iPhone.heic", datetime(2022, 5, 6, 7, 8, 9))
r = cli(f"{s} {B/'b1out'} --strict-date --dry-run")
ck("B1 HEIC × strict-date", r.returncode == 0 and "exif" in r.stdout, r.stdout.strip()[-180:])
s = B / "b2"; heic(s / "无信息.heic")
r = cli(f"{s} {B/'b2out'} --strict-date")
ck("B2 HEIC × strict-date 无日期进未识别",
   (B / "b2out" / "未识别日期" / "无信息.heic").exists())
s = B / "b3"; heic(s / "iPhone.heic", datetime(2022, 5, 6, 7, 8, 9))
for _ in range(3): cli(f"{s} --copy")
ck("B3 HEIC × copy × 重复运行幂等",
   all("_1" not in x.name for x in s.rglob("*.heic")),
   sorted(x.relative_to(s).as_posix() for x in s.rglob("*.heic")))
s = B / "b4"; heic(s / "a" / "same.heic", datetime(2022, 5, 6)); heic(s / "b" / "same.heic", datetime(2022, 5, 6))
r = organize(s, s / "整理后", Config())
ck("B4 HEIC × 重名不覆盖",
   sorted(x.name for x in (s / "整理后" / "2022" / "05").glob("*")) == ["same.heic", "same_1.heic"])
s = B / "b5" / "2019" / "07"; heic(s / "老.heic")
ck("B5 HEIC × 日期目录", read_taken_time(s / "老.heic")[1] == "filepath")
s = B / "b6"; heic(s / "iPhone.heic", datetime(2022, 5, 6)); (s / "v.mp4").write_bytes(b"fake")
r = cli(f"{s} {B/'b6out'} --include-videos --copy")
ck("B6 HEIC × include-videos", r.returncode == 0 and (B / "b6out" / "2022" / "05" / "iPhone.heic").exists())
s = B / "b7"; heic(s / "iPhone.heic", datetime(2022, 5, 6))
r = cli(f"{s} {B/'b7out'} --date-fmt '%Y-%m' --copy")
ck("B7 HEIC × date-fmt", (B / "b7out" / "2022-05" / "iPhone.heic").exists())
s = B / "b8"; heic(s / "iPhone.heic", datetime(2022, 5, 6))
r = cli(f"{s} --dry-run")
ck("B8 HEIC × 默认 dest 在源内预演", r.returncode == 0 and "exif" in r.stdout)

print("=== C. 复合挖掘 ===")
s = B / "c1"; heic(s / "a.heic", datetime(2022, 5, 6)); jpg(s / "b.jpg", datetime(2023, 1, 1))
for _ in range(3): cli(f"{s} --copy --include-videos --strict-date")
ck("C1 HEIC × JPEG × copy × strict × 重复运行",
   all("_1" not in x.name for x in s.rglob("*") if x.is_file()),
   sorted(x.name for x in s.rglob("*") if x.is_file()))
s = B / "c2"; heic(s / "2019" / "07" / "a.heic"); heic(s / "2019" / "07备份" / "b.heic")
r = cli(f"{s} {s/'整理后'} --strict-date --dry-run")
ck("C2 HEIC × 合法/非法日期目录混合", r.returncode == 0 and "共 2 个文件" in r.stdout)
s = B / "c3"; heic(s / "坏.heic", datetime(2022, 5, 6))
(s / "坏2.heic").write_bytes(b"this is not a heic")
r = cli(f"{s} {B/'c3out'} --copy")
ck("C3 损坏 HEIC 不中断整批", r.returncode == 0 and (B / "c3out" / "2022" / "05" / "坏.heic").exists())
s = B / "c4"; heic(s / "iPhone.heic", datetime(2022, 5, 6))
r = cli(f"{s} {s}")
ck("C4 HEIC × dest==source 不自我吞噬", len(list(s.rglob("*.heic"))) == 1)
s = B / "c5"; heic(s / "a.heic", datetime(2022, 5, 6))
cli(f"{s} {s/'整理后'}")
r = cli(f"{s} --dry-run")
ck("C5 HEIC 全整理完再预演为空", "没找到可整理" in r.stdout)

print("=== D. 端到端（混合来源 + 字节完整性）===")
e = B / "e2e"; src = e / "乱照片"
heic(src / "iPhone.heic", datetime(2022, 5, 6, 7, 8, 9))
jpg(src / "IMG_20210506_101112.jpg")
heic(src / "2018" / "11" / "老.heic")
heic(src / "无信息.heic")
(src / "v.mp4").write_bytes(b"fake-mp4")
digests = {hashlib.md5(x.read_bytes()).hexdigest(): x.suffix
           for x in src.rglob("*") if x.is_file()}
r = cli(f"{src} {e/'相册'} --include-videos --copy")
out = sorted(x.relative_to(e / "相册").as_posix() for x in (e / "相册").rglob("*") if x.is_file())
ck("D1 五个文件全落地", len(out) == 5, out)
ck("D2 字节无损",
   all(hashlib.md5((e / "相册" / f).read_bytes()).hexdigest() in digests for f in out))
ck("D3 HEIC 走 EXIF → 2022/05", any("2022/05" in f and f.endswith(".heic") for f in out))
ck("D4 文件名日期 → 2021/05", any("2021/05" in f for f in out))
ck("D5 日期目录 → 2018/11", any("2018/11" in f for f in out))
ck("D6 视频也整理", any(f.endswith(".mp4") for f in out))

bad = [n for n, o in R if not o]
print("\n汇总", len(R), "项 PASS", len(R) - len(bad), "FAIL", len(bad))
for n in bad: print("  失败:", n)
sys.exit(1 if bad else 0)
