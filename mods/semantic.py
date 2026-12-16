#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语义识别与检索：给本机文件打内容标签，再按标签或以图搜图查回来。

成熟相册的「语义搜索」靠 CLIP 之类模型把图和词映到同一向量空间。本机工具
不能默认拖一个几百兆模型、也不能联网拉模型（出口和隐私都不允许），所以
这里分两档，口径写死在结果里，不混着说：

- heuristic（默认）：只用 Pillow 算本机可见特征，得出「暖色调 / 暗光 /
  白底文档 / 绿植风景」这类内容标签。这是可解释的启发式标注，不是模型
  理解了语义，结果里 basis 会写 heuristic。
- onnx（要显式 --backend onnx --model 本地 .onnx）：用 onnxruntime 跑用户
  自己放好的图像塔，出向量做「以图搜图」。没有文本塔就不假装支持自然语言
  向量检索，文本查询仍走标签匹配。

音频/视频的语音转写在 mods/transcribe.py，不在这儿硬塞。全程只读，--save
才额外写一份索引 JSON，原图一个字节都不动；读不了的图只记 skipped，不
中断整批，也不编标签。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp",
             ".bmp", ".tif", ".tiff", ".gif"}


def _pillow():
    try:
        from PIL import Image, ImageStat, ImageFilter
        return Image, ImageStat, ImageFilter
    except ImportError:
        return None


def dhash(path):
    """9x8 灰度差异 + 3x3 颜色网格，跟 scan 的相似图判定同一口径。"""
    p = _pillow()
    if p is None:
        return None
    Image = p[0]
    try:
        with Image.open(path) as im:
            rgb = im.convert("RGB")
            gray = list(rgb.convert("L").resize((9, 8)).getdata())
            grid = list(rgb.resize((3, 3)).getdata())
    except (OSError, ValueError):
        return None
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (1 if gray[row * 9 + col] > gray[row * 9 + col + 1] else 0)
    for r, g, b in grid:
        for v in (r, g, b):
            bits = (bits << 3) | (v >> 5)
    return bits


def _distance(a, b):
    return bin(a ^ b).count("1")  # int.bit_count 要 3.10，这里守 3.9


def image_tags(path):
    """返回 (标签列表, 备注)。算不了就明说，绝不给一个看着合理的假标签。"""
    p = _pillow()
    if p is None:
        return [], "Pillow 没装，图像内容标签这部分没算"
    Image, ImageStat, ImageFilter = p
    try:
        with Image.open(path) as im:
            rgb = im.convert("RGB")
            w, h = rgb.size
            small = rgb.resize((64, 64))
            px = list(small.getdata())
            stat = ImageStat.Stat(rgb)
    except (OSError, ValueError) as e:
        return [], "这张图读不了: " + str(e)[:120]

    n = len(px)
    bright = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in px) / n
    warm = sum(1 for r, g, b in px if r - b > 25) / n
    cool = sum(1 for r, g, b in px if b - r > 25) / n
    green = sum(1 for r, g, b in px
                if g > r * 1.12 and g > b * 1.12 and g > 60) / n
    hsv = ImageStat.Stat(rgb.convert("HSV"))
    sat = hsv.mean[1]
    detail = sum(stat.stddev) / 3
    try:
        edge = ImageStat.Stat(rgb.convert("L").filter(ImageFilter.FIND_EDGES)).mean[0]
    except (OSError, ValueError):
        edge = 0.0

    tags = []
    if warm > 0.30:
        tags.append("暖色调")
    if cool > 0.30:
        tags.append("冷色调")
    if sat > 95:
        tags.append("高饱和")
    if sat < 30:
        tags.append("低饱和")
    if bright < 70:
        tags.append("暗光")
    if bright > 185:
        tags.append("明亮")
    if green > 0.22:
        tags.append("绿植风景")
    if bright > 190 and sat < 45 and edge > 18:
        tags.append("白底文档")
    if sat < 18 and detail > 12:
        tags.append("近黑白")
    if detail < 8:
        tags.append("低细节")
    if w > h * 1.15:
        tags.append("横图")
    elif h > w * 1.15:
        tags.append("竖图")
    else:
        tags.append("方图")
    return tags, ""


def _onnx_vector(path, model):
    """显式给了本地模型才跑；没装 onnxruntime 或模型不对就抛，由上层收敛。"""
    import onnxruntime as ort
    import numpy as np
    from PIL import Image
    sess = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    inp = sess.get_inputs()[0]
    shape = inp.shape
    size = int(shape[2]) if len(shape) >= 4 and isinstance(shape[2], int) else 224
    with Image.open(path) as im:
        a = np.asarray(im.convert("RGB").resize((size, size)), dtype=np.float32) / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    a = (a - mean) / std
    x = a.transpose(2, 0, 1)[None, ...]
    out = sess.run(None, {inp.name: x})[0]
    v = np.asarray(out, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(v))
    if norm == 0:
        raise ValueError("模型出了全零向量")
    return [float(t) for t in v / norm]


def _cos(a, b):
    return sum(x * y for x, y in zip(a, b))


def build(root, recursive=True, backend="heuristic", model=None):
    """只读扫盘，生成一份可存盘的语义索引。"""
    p = Path(root)
    it = p.rglob("*") if recursive else p.glob("*")
    files = []
    for f in it:
        try:
            if f.is_file() and not f.is_symlink():
                files.append(f)
        except OSError:
            continue
    files = sorted(files)
    doc = {"root": str(p), "basis": backend, "count": 0, "entries": [],
           "notes": []}
    if backend == "onnx":
        if model is None or not Path(model).is_file():
            doc["notes"].append("给了 onnx 但没给本地 .onnx 模型，向量不算，只出启发式标签")
            backend = "heuristic"
            doc["basis"] = "heuristic"
        else:
            try:
                import onnxruntime  # noqa: F401
            except ImportError:
                doc["notes"].append("onnxruntime 没装，向量不算，只出启发式标签")
                backend = "heuristic"
                doc["basis"] = "heuristic"
    for f in files:
        e = {"path": str(f), "tags": [], "dhash": "", "vector": [],
             "status": "skipped", "notes": ""}
        if f.suffix.lower() in IMAGE_EXT:
            tags, note = image_tags(f)
            e["tags"], e["notes"] = tags, note
            e["dhash"] = dhash(f)
            if tags:
                e["status"] = "indexed"
            elif not note:
                e["notes"] = "没算出可用标签"
            if backend == "onnx" and e["status"] == "indexed":
                try:
                    e["vector"] = _onnx_vector(f, model)
                except Exception as exc:
                    e["notes"] = (e["notes"] + " ; " if e["notes"] else "") + \
                                 "模型这轮没跑成: " + str(exc)[:120]
        else:
            e["notes"] = "不是图片，语义标签不算（语音转写用 transcribe）"
        doc["entries"].append(e)
        doc["count"] += 1
    return doc


def query(doc, text="", any_match=False, like=None, top=10):
    """标签查询 + 以图搜图。两条路各自标清依据，不混成一个「语义分数」。"""
    entries = doc.get("entries", [])
    words = [w for w in (text or "").replace("，", " ").replace(",", " ").split() if w]
    if words:
        def hit(e):
            ok = [w in e.get("tags", []) for w in words]
            return any(ok) if any_match else all(ok)
        out = [e for e in entries if hit(e)]
        return [{"path": e["path"], "score": "", "tags": e["tags"],
                 "basis": "label-match"} for e in out]
    if like:
        lp = Path(like)
        v = None
        h = None
        if doc.get("basis") == "onnx":
            try:
                v = _onnx_vector(lp, doc.get("model"))
            except Exception:
                v = None
        if v is None:
            h = dhash(lp)
            if h is None:
                return []
        rows = []
        for e in entries:
            if v is not None and e.get("vector"):
                s = _cos(v, e["vector"])
                rows.append({"path": e["path"], "score": "%.4f" % s,
                             "tags": e["tags"], "basis": "onnx-cosine"})
            elif h is not None and e.get("dhash") not in (None, ""):
                d = _distance(h, int(e["dhash"]))
                rows.append({"path": e["path"], "score": str(d),
                             "tags": e["tags"], "basis": "dhash-distance"})
        rows.sort(key=lambda r: float(r["score"]),
                  reverse=(v is not None))
        return rows[:top]
    return []


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="mendkit semantic",
        description="本机语义标签与检索，默认只读，不联网不拉模型")
    p.add_argument("root", type=Path, help="照片库目录")
    p.add_argument("--query", default="", help="按内容标签查，如 '暖色调 暗光'")
    p.add_argument("--any", action="store_true", help="标签命中任一即可，默认全命中")
    p.add_argument("--like", type=Path, help="以图搜图，给一张图")
    p.add_argument("--top", type=int, default=10, help="以图搜图返回几条")
    p.add_argument("--save", type=Path, help="把索引写成 JSON")
    p.add_argument("--load", type=Path, help="读已有索引，不重新扫盘")
    p.add_argument("--backend", choices=["heuristic", "onnx"], default="heuristic",
                   help="默认启发式标签；onnx 要配 --model 本地模型")
    p.add_argument("--model", type=Path, help="本地 .onnx 图像塔，不联网下载")
    p.add_argument("--no-recursive", action="store_true")
    p.add_argument("--json", action="store_true", help="结果按 JSON 打印")
    a = p.parse_args(argv)
    if a.load:
        try:
            doc = json.loads(a.load.read_text("utf-8"))
        except (OSError, ValueError) as e:
            print("索引读不了: " + str(e), file=sys.stderr)
            return 1
    else:
        if not a.root.is_dir():
            print("目录不存在: " + str(a.root), file=sys.stderr)
            return 1
        doc = build(a.root, not a.no_recursive, a.backend, a.model)
        if a.model:
            doc["model"] = str(a.model)
        if a.save:
            a.save.parent.mkdir(parents=True, exist_ok=True)
            a.save.write_text(json.dumps(doc, ensure_ascii=False, indent=2), "utf-8")
            print("索引写到 " + str(a.save))
    for n in doc.get("notes", []):
        print("说明: " + n)
    rows = query(doc, a.query, a.any, a.like, a.top)
    if a.json:
        print(json.dumps({"basis": doc.get("basis"), "count": len(rows),
                          "rows": rows}, ensure_ascii=False, indent=2))
    elif a.query or a.like:
        print("依据 %s，命中 %d 条：" % (doc.get("basis", "?"), len(rows)))
        for r in rows:
            print("  %s  [%s] %s" % (r["path"], r["basis"],
                                     "、".join(r["tags"]) or "无标签"))
    else:
        indexed = sum(1 for e in doc.get("entries", []) if e["status"] == "indexed")
        print("扫了 %d 个文件，%d 张图出了内容标签，依据 %s" %
              (doc.get("count", 0), indexed, doc.get("basis", "?")))
        for e in doc.get("entries", []):
            if e["status"] == "indexed":
                print("  %s  %s" % (e["path"], "、".join(e["tags"])))
        print("只读扫描，原图未改动；启发式标签不等于模型语义理解")
    return 0


if __name__ == "__main__":
    sys.exit(main())
