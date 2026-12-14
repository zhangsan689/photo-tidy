# -*- coding: utf-8 -*-
"""分层验证矩阵：单功能 → 交集/垂直 → 端到端。

功能编号：
  F1 docs/demo.png + scripts/make_demo.py
  F2 .github/workflows/ci.yml
  F3 日期识别优先级（filepath 提前、文件名日期合法性）
  F4 python -m phototidy 入口
  F5 新增 2 个测试
  F6 pyproject.toml 的 test 依赖组
  F7 .gitignore 调整
  O  旧功能（dry-run/copy/strict-date/include-videos/重名不覆盖）
"""
from __future__ import annotations
import hashlib, shutil, subprocess, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from PIL import Image
from phototidy.core import read_taken_time

results = []
def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(("PASS" if cond else "FAIL"), name, ("| " + str(detail) if detail else ""), flush=True)

def run(cmd):
    return subprocess.run(cmd, cwd=ROOT, shell=True, capture_output=True, text=True)

def mk(path, when=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (16, 16), "blue")
    if when:
        ex = im.getexif()
        ex[36867] = when.strftime("%Y:%m:%d %H:%M:%S")
        im.save(path, "JPEG", exif=ex)
    else:
        im.save(path, "JPEG")
    return path

print("===== A. 单功能逐项验证 =====")
demo = ROOT / "docs/demo.png"
if demo.exists(): demo.unlink()
r = run("python3 scripts/make_demo.py")
check("F1 生成脚本可运行", r.returncode == 0, r.stderr[-160:])
check("F1 图片存在且是合法 PNG", demo.exists() and demo.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n")
if demo.exists():
    im = Image.open(demo); im.load()
    check("F1 图片尺寸 900x520", im.size == (900, 520), im.size)
check("F1 README 引用路径一致", "![整理前后对比](docs/demo.png)" in (ROOT/"README.md").read_text(encoding="utf-8"))

r = run("check-jsonschema --builtin-schema vendor.github-workflows .github/workflows/ci.yml")
check("F2 workflow schema 校验", r.returncode == 0, (r.stdout+r.stderr)[-260:])
py = (ROOT/"pyproject.toml").read_text(encoding="utf-8")
ci = (ROOT/".github/workflows/ci.yml").read_text(encoding="utf-8")
check("F2 CI 用到的 .[test] 依赖组存在", 'test = [' in py and '.[test]' in ci)
check("F2 CI 覆盖三个 Python 版本", all(v in ci for v in ("3.9", "3.11", "3.13")))

t = Path("/tmp/vmatrix/solo"); shutil.rmtree(t, ignore_errors=True); t.mkdir(parents=True)
w, why = read_taken_time(mk(t/"e.jpg", datetime(2020,2,3,4,5,6)))
check("F3 EXIF 来源", why=="exif" and w==datetime(2020,2,3,4,5,6), (w,why))
w, why = read_taken_time(mk(t/"IMG_20210506_101112.jpg"))
check("F3 文件名来源", why=="filename" and w.date().isoformat()=="2021-05-06", (w,why))
_, why = read_taken_time(mk(t/"20239999.jpg"))
check("F3 非法日期不误认", why!="filename", why)
w, why = read_taken_time(mk(t/"2018"/"11"/"x.jpg"))
check("F3 日期目录来源", why=="filepath" and (w.year,w.month)==(2018,11), (w,why))
w, why = read_taken_time(mk(t/"plain.jpg"))
check("F3 mtime 兜底", why=="mtime" and w is not None, (w,why))

r = run("python3 -m phototidy --version")
check("F4 -m 入口 --version", r.returncode==0 and "phototidy" in r.stdout, r.stdout.strip())
r = run("python3 -m phototidy --help")
check("F4 -m 入口 --help", r.returncode==0 and "--strict-date" in r.stdout)
r = run("python3 -m pytest -q tests/test_core.py -k '日期目录优先于修改时间 or 非法日期不算文件名日期'")
check("F5 两个新用例单跑", r.returncode==0 and "2 passed" in r.stdout, r.stdout.strip()[-140:])
r = run("python3 -m pip install -e '.[test]' -q")
check("F6 CI 安装命令本地可复现", r.returncode==0, r.stderr[-160:])
def ignored(p):
    o = run(f"git check-ignore {p}; echo rc=$?").stdout
    return "rc=0" in o
check("F7 效果图不被忽略", not ignored("docs/demo.png"))
check("F7 示例照片目录被忽略", ignored("demo-photos/x.jpg"))
check("F7 外部工具目录被忽略", ignored("tools/actionlint"))

print("\n===== B. 交集 / 垂直验证 =====")
b = Path("/tmp/vmatrix/cross"); shutil.rmtree(b, ignore_errors=True); b.mkdir(parents=True)
s = b/"src"/"2017"/"05"; mk(s/"a.jpg")
r = run(f"python3 -m phototidy {b/'src'} {b/'out'} --dry-run")
check("F3×F4 目录日期经 CLI 判为 filepath", r.returncode==0 and "filepath" in r.stdout, r.stdout.strip()[-240:])
r = run(f"python3 -m phototidy {b/'src'} {b/'out2'} --strict-date")
check("F3×O strict-date 下 filepath 仍生效", (b/'out2'/'2017'/'05'/'a.jpg').exists())

b2 = Path("/tmp/vmatrix/f1f3"); shutil.rmtree(b2, ignore_errors=True)
r = run(f"python3 -m phototidy {ROOT/'demo-photos'} {b2/'相册'} --dry-run")
check("F3×F1 示例照片预演 6 张", r.returncode==0 and "共 6 个文件" in r.stdout)
r = run(f"python3 -m phototidy {ROOT/'demo-photos'} {b2/'相册'} --copy")
fs = sorted(p.relative_to(b2/'相册').as_posix() for p in (b2/'相册').rglob('*') if p.is_file())
check("F3×F1×O 复制模式实际归类 6 张", len(fs)==6, fs)
check("F3×F1 文件名日期落进 2024/06", any("2024/06" in f for f in fs))
check("F3×F1×O 源目录未被删", len(list((ROOT/'demo-photos').glob('*')))==6)

b3 = Path("/tmp/vmatrix/old"); shutil.rmtree(b3, ignore_errors=True)
s2 = b3/"s"; mk(s2/"a"/"same.jpg", datetime(2019,9,9)); mk(s2/"b"/"same.jpg", datetime(2019,9,9))
run(f"python3 -m phototidy {s2} {b3/'out'}")
names = sorted(p.name for p in (b3/'out').rglob('*.jpg'))
check("O 重名不覆盖", len(names)==2 and "same.jpg" in names and any("_1" in n for n in names), names)
s3 = b3/"s3"; mk(s3/"d.jpg", datetime(2020,1,1))
run(f"python3 -m phototidy {s3} {b3/'out3'} --dry-run")
check("O dry-run 不动文件", (s3/"d.jpg").exists() and not (b3/'out3').exists())
s4 = b3/"s4"; mk(s4/"v.jpg", datetime(2020,1,1)); (s4/"m.mp4").write_bytes(b"fake-mp4")
run(f"python3 -m phototidy {s4} {b3/'out4'} --include-videos --copy")
check("O include-videos 生效", any(p.suffix==".mp4" for p in (b3/'out4').rglob('*')))
r1 = run("python3 -m pip install -e '.[test]' -q")
r2 = run("pytest -v")
r3 = run("phototidy --help")
check("F2×F6 CI 三条命令原样复现", r1.returncode==0 and r2.returncode==0 and r3.returncode==0,
      (r1.returncode, r2.returncode, r3.returncode))

print("\n===== C. 端到端（混合来源 + 内容完整性）=====")
e = Path("/tmp/vmatrix/e2e"); shutil.rmtree(e, ignore_errors=True)
src = e/"乱照片"
mk(src/"a.jpg", datetime(2022,3,4,5,6,7))
mk(src/"IMG_20210506_101112.jpg")
mk(src/"2018"/"11"/"老照片.jpg")
mk(src/"无信息.jpg")
digests = [hashlib.md5(p.read_bytes()).hexdigest() for p in src.rglob('*') if p.is_file()]
r = run(f"python3 -m phototidy {src} {e/'相册'} --dry-run")
check("C 预演成功", r.returncode==0 and "共 4 个文件" in r.stdout)
r = run(f"python3 -m phototidy {src} {e/'相册'}")
out = sorted(p.relative_to(e/'相册').as_posix() for p in (e/'相册').rglob('*') if p.is_file())
check("C 文件数一致", len(out)==len(digests)==4, out)
check("C 内容字节无损坏", all(hashlib.md5((e/'相册'/f).read_bytes()).hexdigest() in set(digests) for f in out))
check("C EXIF → 2022/03", any("2022/03" in f for f in out))
check("C 文件名 → 2021/05", any("2021/05" in f for f in out))
check("C 日期目录 → 2018/11", any("2018/11" in f for f in out))

bad = [n for n, ok in results if not ok]
print("\n===== 汇总 =====")
print(f"共 {len(results)} 项，PASS {len(results)-len(bad)}，FAIL {len(bad)}")
for n in bad: print("  失败:", n)
sys.exit(1 if bad else 0)
