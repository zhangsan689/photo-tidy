#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语义识别 / 人脸 / 语音转写三个命令的验证。

按老规矩走：单功能 -> 交集 -> 复合 -> 全局回归。重点盯三件事：
1. 原件全程只读（前后 sha256 一致）；
2. 缺依赖 / 缺后端 / 坏文件都明说 skipped，不中断、不编结果；
3. 启发式标签和无标注聚类不许冒充模型语义或具体人名。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["PYTHONPATH"] = str(ROOT)

from mods import faces, semantic, transcribe
import mendkit

TMP = ROOT / ".tmp-recognize"
R = []


def ck(name, ok, detail=""):
    R.append((name, bool(ok)))
    print(("PASS" if ok else "FAIL"), name, detail, flush=True)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def cmd(*a):
    return subprocess.run([sys.executable, str(ROOT / "mendkit.py")] + list(a),
                          capture_output=True, text=True, cwd=str(ROOT))


def pic(path, color, size=(64, 64)):
    from PIL import Image
    im = Image.new("RGB", size, color)
    im.save(path, "JPEG")
    return Path(path)


def setup():
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)
    (TMP / "lib").mkdir()
    pic(TMP / "lib" / "warm.jpg", (230, 120, 40))
    pic(TMP / "lib" / "cool.jpg", (40, 90, 220))
    pic(TMP / "lib" / "green.jpg", (40, 200, 60))
    (TMP / "lib" / "broken.jpg").write_bytes(b"\xff\xd8\xff\x00garbage")
    (TMP / "lib" / "note.txt").write_text("hello", "utf-8")
    return TMP


def section_registry():
    ck("注册表含 semantic/faces/transcribe",
       all(k in mendkit.COMMANDS for k in ("semantic", "faces", "transcribe")))
    ck("usage 列出三个新命令",
       all(k in mendkit.usage() for k in ("semantic", "faces", "transcribe")))
    ck("版本号 0.6.0", mendkit.__version__ == "0.6.0")
    for k in ("semantic", "faces", "transcribe"):
        r = cmd(k, "--help")
        txt = r.stdout + r.stderr
        ck(k + " --help 可用",
           r.returncode == 0 and ("usage" in txt.lower() or "用法" in txt))


def section_semantic():
    before = {p.name: sha(p) for p in (TMP / "lib").iterdir() if p.is_file()}
    doc = semantic.build(TMP / "lib", True)
    ck("semantic 默认 heuristic 口径", doc["basis"] == "heuristic")
    ck("semantic 扫到 5 个文件", doc["count"] == 5, doc["count"])
    e = {Path(x["path"]).name: x for x in doc["entries"]}
    ck("暖色图出暖色调标签", "暖色调" in e["warm.jpg"]["tags"])
    ck("冷色图出冷色调标签", "冷色调" in e["cool.jpg"]["tags"])
    ck("绿图出绿植风景标签", "绿植风景" in e["green.jpg"]["tags"])
    ck("坏图标 skipped 不编标签",
       e["broken.jpg"]["status"] == "skipped" and e["broken.jpg"]["tags"] == [])
    ck("非图片标 skipped 并指去 transcribe",
       e["note.txt"]["status"] == "skipped" and "transcribe" in e["note.txt"]["notes"])
    ck("好图 dhash 非空", all(e[k]["dhash"] for k in ("warm.jpg", "cool.jpg", "green.jpg")))
    ck("原件只读（sha 全一致）",
       all(sha(p) == before[p.name] for p in (TMP / "lib").iterdir() if p.is_file()))

    rows = semantic.query(doc, "暖色调")
    ck("单标签查询命中 1 条",
       len(rows) == 1 and rows[0]["path"].endswith("warm.jpg"))
    ck("标签查询依据标 label-match", rows[0]["basis"] == "label-match")
    ck("AND 查询无虚报", semantic.query(doc, "暖色调 冷色调") == [])
    ck("--any 的 OR 语义",
       len(semantic.query(doc, "暖色调 冷色调", any_match=True)) == 2)
    like = semantic.query(doc, like=TMP / "lib" / "warm.jpg", top=3)
    ck("以图搜图首条是自己", like and like[0]["path"].endswith("warm.jpg"))
    ck("以图搜图标 dhash-distance", like[0]["basis"] == "dhash-distance")
    ck("以图搜图距离升序",
       [int(x["score"]) for x in like] == sorted(int(x["score"]) for x in like))

    d2 = semantic.build(TMP / "lib", True, "onnx", None)
    ck("onnx 没模型退回 heuristic", d2["basis"] == "heuristic")
    ck("onnx 没模型写进 notes",
       any("模型" in n for n in d2["notes"]))
    ck("onnx 没模型不出假向量",
       all(not x["vector"] for x in d2["entries"]))

    save = TMP / "sem.json"
    r = cmd("semantic", str(TMP / "lib"), "--save", str(save), "--json")
    ck("--save 落盘且 JSON 可解析", save.is_file() and
       isinstance(json.loads(save.read_text("utf-8")), dict))
    r2 = cmd("semantic", str(TMP / "lib"), "--load", str(save), "--query", "暖色调", "--json")
    try:
        j = json.loads(r2.stdout[r2.stdout.find("{"):])
        ck("--load 查询结果一致", j["count"] == 1)
    except (ValueError, TypeError):
        ck("--load 查询结果一致", False, r2.stdout[:200])
    ck("--save/--load 不写回原图",
       all(sha(p) == before[p.name] for p in (TMP / "lib").iterdir() if p.is_file()))


def section_faces():
    lib = TMP / "lib"
    before = {p.name: sha(p) for p in lib.iterdir() if p.is_file()}
    face_src = ROOT.parent / "face_test.jpg"
    if face_src.is_file():
        shutil.copy(face_src, lib / "lena.jpg")
    has_cv2 = faces._cv2() is not None
    doc = faces.build(lib, True, 30, True, "haar", None)
    ck("faces 依据写级联", doc["basis"] == "haar-cascade")
    if has_cv2:
        ck("faces 坏图不中断整批", doc["count"] >= 4, doc["count"])
        e = {Path(x["path"]).name: x for x in doc["entries"]}
        ck("坏图标 skipped 带原因",
           e["broken.jpg"]["status"] == "skipped" and e["broken.jpg"]["notes"])
        if face_src.is_file():
            ck("真人脸检出 >=1 张", len(e["lena.jpg"]["boxes"]) >= 1)
            ck("聚类给的是整数号",
               all(isinstance(c, int) for c in e["lena.jpg"]["clusters"]))
            ck("无脸图不出组号", e["warm.jpg"]["clusters"] == [])
    else:
        ck("缺 cv2 时不编人脸条数", doc["count"] == 0 and doc["faces"] == 0)
        ck("缺 cv2 时 CLI 不崩",
           cmd("faces", str(lib), "--group").returncode == 0)
    ck("聚类结果不含姓名/身份字段",
       all("name" not in x and "person" not in x for x in doc["entries"]))
    ck("特征不落盘（feats 已摘掉）",
       all("feats" not in x for x in doc["entries"]))
    ck("faces 原件只读",
       (not has_cv2) or all(sha(p) == before.get(p.name, sha(p))
                            for p in lib.iterdir()
                            if p.is_file() and p.name in before))

    # 没装 cv2 的分支：明说没算，不报错不编
    old = faces._cv2
    faces._cv2 = lambda: None
    try:
        d = faces.build(lib, True, 30, True)
        ck("缺 cv2 整批不报错", d["count"] == 0)
        ck("缺 cv2 明说没算", any("没算" in n for n in d["notes"]))
        ck("缺 cv2 不编人脸", d["faces"] == 0)
    finally:
        faces._cv2 = old

    if has_cv2 and face_src.is_file():
        crops = TMP / "crops"
        snap = sha(lib / "lena.jpg")
        n = faces.export_crops(doc, crops)
        ck("--export-crops 写出裁剪图", n >= 1 and crops.is_dir())
        ck("导出裁剪不动原图", sha(lib / "lena.jpg") == snap)
    r = cmd("faces", str(lib), "--group", "--save", str(TMP / "faces.json"))
    ck("faces CLI 正常", r.returncode == 0 and "人物组簇" in r.stdout)


def section_transcribe():
    f = TMP / "lib" / "warm.jpg"
    snap = sha(f)
    o = transcribe.run_one(f, None, None, "zh")
    ck("无 ffmpeg 明说没做", o["status"] == "skipped" and "ffmpeg" in o["notes"])
    ck("无 ffmpeg 不编文字", o["text"] == "")
    o2 = transcribe.run_one(f, "/usr/bin/ffmpeg", None, "zh")
    ck("无后端明说不编", o2["status"] == "skipped"
       and "不编文字" in o2["notes"] and o2["text"] == "")
    o3 = transcribe.run_one(TMP / "lib" / "nope.mp3", "/usr/bin/ffmpeg", None, "zh")
    ck("不存在文件 skipped 不抛", o3["status"] == "skipped")
    r = cmd("transcribe", str(f), "--json", str(TMP / "asr.json"))
    ck("transcribe CLI 正常", r.returncode == 0 and "skipped" in r.stdout)
    j = json.loads((TMP / "asr.json").read_text("utf-8"))
    ck("--json 清单文字为空", j[0]["text"] == "")
    ck("transcribe 原件只读", sha(f) == snap)
    ck("自动找后端返回空不报错", transcribe._find_backend() is None
       or isinstance(transcribe._find_backend(), str))


def section_composite():
    """复合：三个命令连着跑同一目录，互不写坏对方的数据。"""
    lib = TMP / "lib"
    snap = {p.name: sha(p) for p in lib.iterdir() if p.is_file()}
    d1 = semantic.build(lib, True)
    d2 = faces.build(lib, True, 30, True)
    o = transcribe.run_one(lib / "warm.jpg", "/usr/bin/ffmpeg", None, "zh")
    ck("语义扫全文件、人脸只扫图片", d1["count"] >= len(d2["entries"]))
    ck("复合后原件仍未改",
       all(sha(p) == snap.get(p.name, sha(p)) for p in lib.iterdir()
           if p.is_file() and p.name in snap))
    ck("复合中坏图两边都收敛",
       any(x["status"] == "skipped" for x in d1["entries"])
       and (faces._cv2() is None
            or any(x["status"] == "skipped" for x in d2["entries"])))
    ck("复合中 transcribe 不编", o["text"] == "")
    # 主导入异常边界
    import mods.pipeline as pipe
    def boom(*a, **kw):
        raise RuntimeError("故意炸")
    import contextlib
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rc = pipe.safe_call(boom)
    ck("safe_call 收敛异常不甩 traceback", rc == 3 and "故意炸" in err.getvalue())
    ck("safe_call 明说原件没动", "原件没动" in err.getvalue())

    # 全局：每个命令喂畸形输入都不该跑出 traceback
    bad = TMP / "bad"
    bad.mkdir(exist_ok=True)
    for nm, data in [("zero.jpg", b""), ("tiny.jpg", b"\xff"),
                     ("random.png", os.urandom(200))]:
        (bad / nm).write_bytes(data)
    r = cmd("semantic", str(bad), "--json")
    ck("全局畸形输入 semantic 不甩 traceback", "Traceback" not in r.stdout + r.stderr)
    r = cmd("faces", str(bad), "--group")
    ck("全局畸形输入 faces 不甩 traceback", "Traceback" not in r.stdout + r.stderr)
    r = cmd("transcribe", str(bad / "zero.jpg"))
    ck("全局畸形输入 transcribe 不甩 traceback", "Traceback" not in r.stdout + r.stderr)


def main():
    setup()
    section_registry()
    section_semantic()
    section_faces()
    section_transcribe()
    section_composite()
    ok = sum(1 for _, v in R if v)
    print("\n共 %d 项，通过 %d，失败 %d" % (len(R), ok, len(R) - ok))
    for n, v in R:
        if not v:
            print("  FAIL:", n)
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if ok == len(R) else 1


if __name__ == "__main__":
    sys.exit(main())
