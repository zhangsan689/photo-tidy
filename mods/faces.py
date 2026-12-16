#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人脸检测与本机聚类分组。

成熟相册的人脸功能分两步：先检测框，再按特征把同一个人的框聚成簇，最后
由用户给簇写名字。这里照这个方案，但把口径卡死：无标注时只能叫「人物组簇」，
状态一律 inferred，绝不输出姓名、绝不假装认出了谁。

后端分档，缺什么明说，不编结果：
- cv2 自带 Haar 级联（装了 opencv-python 就有，xml 随包走，不联网）
- 可选 --backend model --model 本地 .onnx 只留接口，没模型就明说没启用，
  不拿检测框冒充特征向量
- 没装 cv2：整批标 skipped，告诉用户这部分没算，不报错、不甩 traceback

全程只读。--save 只写清单 JSON，--export-crops 显式给目录才写裁剪图，
原图一个字节不动。单张坏图不影响下一张。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


def _cv2():
    try:
        import cv2
        return cv2
    except ImportError:
        return None


def _cascade(cv2, min_size):
    path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    c = cv2.CascadeClassifier(path)
    if c.empty():
        return None
    return c


def _hist(cv2, crop, gray):
    """16x16 HSV 直方图，粗特征，只够无标注聚类用。"""
    h, w = gray.shape
    if h < 2 or w < 2:
        return None
    small = cv2.resize(crop, (32, 32))
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    return hist.flatten()


def _dist(a, b):
    """归一化 16x16 HSV 直方图的 L2 距离，范围 0~1.414。"""
    import math
    return math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a, b)))


def detect(path, cv2, cascade, min_size=30):
    """返回 (框列表, 特征列表, 备注)。读不了/没脸都不算失败。"""
    try:
        im = cv2.imread(str(path))
    except Exception as e:
        return [], [], "读不了: " + str(e)[:100]
    if im is None:
        return [], [], "这张图解码不了"
    try:
        gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        rects = cascade.detectMultiScale(
            gray, scaleFactor=1.1, minNeighbors=5,
            minSize=(min_size, min_size))
    except Exception as e:
        return [], [], "检测这步没跑成: " + str(e)[:100]
    boxes, feats = [], []
    for (x, y, w, h) in rects:
        crop = im[y:y + h, x:x + w]
        f = _hist(cv2, crop, gray[y:y + h, x:x + w])
        boxes.append([int(x), int(y), int(w), int(h)])
        feats.append(f)
    return boxes, feats, ""


def group(entries, threshold=0.42):
    """贪心聚类。只给组号，不给身份，结果标 inferred。"""
    clusters = []
    for e in entries:
        for i, box in enumerate(e["boxes"]):
            f = e["feats"][i]
            if f is None:
                e["clusters"].append(0)
                continue
            best, bd = -1, 1e9
            for k, c in enumerate(clusters):
                for rf in c["reps"][:3]:
                    if rf is None:
                        continue
                    d = _dist(f, rf)
                    if d < bd:
                        best, bd = k, d
            if best >= 0 and bd <= threshold:
                clusters[best]["reps"].append(f)
                e["clusters"].append(best + 1)
            else:
                clusters.append({"reps": [f]})
                e["clusters"].append(len(clusters))
    return len(clusters)


def build(root, recursive=True, min_size=30, do_group=False, backend="haar",
          model=None):
    cv2 = _cv2()
    doc = {"root": str(root), "backend": backend, "basis": "haar-cascade",
           "count": 0, "faces": 0, "clusters": 0, "entries": [], "notes": []}
    if cv2 is None:
        doc["notes"].append("opencv-python 没装，人脸这部分没算，不编结果")
        return doc
    if backend == "model":
        if model is None or not Path(model).is_file():
            doc["notes"].append("给了 model 但没给本地 .onnx 模型，没启用，仍走级联检测")
        else:
            doc["notes"].append("本地模型后端这版只留接口，未启用，仍走级联检测")
    cascade = _cascade(cv2, min_size)
    if cascade is None:
        doc["notes"].append("级联文件没加载上，人脸这部分没算")
        return doc
    it = root.rglob("*") if recursive else root.glob("*")
    files = []
    for f in it:
        try:
            if f.is_file() and not f.is_symlink() and f.suffix.lower() in IMAGE_EXT:
                files.append(f)
        except OSError:
            continue
    for f in sorted(files):
        boxes, feats, note = detect(f, cv2, cascade, min_size)
        e = {"path": str(f), "boxes": boxes, "feats": feats,
             "clusters": [], "status": "indexed" if boxes else "no-face",
             "notes": note}
        if note:
            e["status"] = "skipped"
        doc["entries"].append(e)
        doc["faces"] += len(boxes)
    doc["count"] = len(doc["entries"])
    if do_group:
        doc["clusters"] = group(doc["entries"])
    for e in doc["entries"]:
        e.pop("feats", None)  # 特征不落盘，避免清单里塞大数组
    return doc


def export_crops(doc, outdir):
    """显式调用才写裁剪图；原图只读，写不了就明说。"""
    cv2 = _cv2()
    if cv2 is None:
        return 0
    outdir = Path(outdir)
    n = 0
    for e in doc["entries"]:
        try:
            im = cv2.imread(e["path"])
            if im is None:
                continue
        except Exception:
            continue
        for i, (x, y, w, h) in enumerate(e["boxes"]):
            cl = e["clusters"][i] if e["clusters"] else 0
            sub = outdir / ("人物组簇_%d" % cl if cl else "未分组")
            try:
                sub.mkdir(parents=True, exist_ok=True)
                dst = sub / (Path(e["path"]).stem + "_%d.jpg" % i)
                cv2.imwrite(str(dst), im[y:y + h, x:x + w])
                n += 1
            except Exception:
                continue
    return n


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="mendkit faces",
        description="本机人脸检测与人物组簇，默认只读，不联网")
    p.add_argument("root", type=Path, help="照片库目录")
    p.add_argument("--group", action="store_true", help="把人脸粗聚成人物组簇")
    p.add_argument("--save", type=Path, help="把清单写成 JSON")
    p.add_argument("--load", type=Path, help="读已有清单，不重新扫盘")
    p.add_argument("--no-recursive", action="store_true")
    p.add_argument("--min-size", type=int, default=30, help="最小人脸框边长")
    p.add_argument("--backend", choices=["haar", "model"], default="haar")
    p.add_argument("--model", type=Path, help="本地 .onnx 模型（该版只留接口）")
    p.add_argument("--export-crops", type=Path, help="显式给目录才写裁剪图")
    p.add_argument("--json", action="store_true", help="结果按 JSON 打印")
    a = p.parse_args(argv)
    if a.load:
        try:
            doc = json.loads(a.load.read_text("utf-8"))
        except (OSError, ValueError) as e:
            print("清单读不了: " + str(e), file=sys.stderr)
            return 1
    else:
        if not a.root.is_dir():
            print("目录不存在: " + str(a.root), file=sys.stderr)
            return 1
        doc = build(a.root, not a.no_recursive, a.min_size, a.group,
                    a.backend, a.model)
        if a.save:
            a.save.parent.mkdir(parents=True, exist_ok=True)
            a.save.write_text(json.dumps(doc, ensure_ascii=False, indent=2), "utf-8")
            print("清单写到 " + str(a.save))
    for n in doc.get("notes", []):
        print("说明: " + n)
    if a.export_crops:
        k = export_crops(doc, a.export_crops)
        print("导出裁剪图 %d 张到 %s，原图未改动" % (k, a.export_crops))
    if a.json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
    else:
        print("扫了 %d 张图，检出 %d 张脸，人物组簇 %d 个（依据 %s）" %
              (doc.get("count", 0), doc.get("faces", 0),
               doc.get("clusters", 0), doc.get("basis", "?")))
        for e in doc.get("entries", []):
            if e["boxes"]:
                cl = "、".join("组%d" % c if c else "未分组"
                              for c in e.get("clusters", []))
                print("  %s  脸 %d 张 %s" %
                      (e["path"], len(e["boxes"]),
                       ("[" + cl + "]") if cl else ""))
            elif e["notes"]:
                print("  %s  跳过：%s" % (e["path"], e["notes"]))
        print("无标注聚类只给组号，不认人、不编姓名；状态 inferred")
    return 0


if __name__ == "__main__":
    sys.exit(main())
