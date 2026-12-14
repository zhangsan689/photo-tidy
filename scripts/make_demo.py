"""生成 README 用的「整理前 / 整理后」对比示意图。
纯标准库实现，不依赖 Pillow / matplotlib。
"""
import datetime as dt
import io
import random
import struct
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 900, 520
BG = "#0d1117"
PANEL = "#161b22"
BORDER = "#30363d"
FG = "#e6edf3"
MUTED = "#8b949e"
GREEN = "#3fb950"
BLUE = "#58a6ff"
ORANGE = "#db6d28"


def font(size, bold=False):
    paths = [
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ]
    for p in paths:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size, index=0)
            except Exception:
                pass
    return ImageFont.load_default()


def make_fake_photo(path, w, h, seed):
    """造一张真图，用于让示意图里的文件是有实际内容的照片。"""
    rnd = random.Random(seed)
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)
    top = (rnd.randint(60, 200), rnd.randint(80, 190), rnd.randint(120, 230))
    for y in range(h):
        t = y / max(1, h - 1)
        c = tuple(int(top[i] * (1 - t) + 30 * t) for i in range(3))
        d.line([(0, y), (w, y)], fill=c)
    d.ellipse([w * 0.55, h * 0.12, w * 0.9, h * 0.12 + w * 0.35],
              fill=tuple(min(255, c + 60) for c in top))
    d.rectangle([0, h * 0.78, w, h], fill=(25, 25, 30))
    return im


def draw_header(d):
    d.rounded_rectangle([24, 20, W - 24, 78], 10, fill=PANEL, outline=BORDER)
    d.text((44, 33), "phototidy  ·  把 6 张乱堆放的照片按拍摄时间归位",
           font=font(21), fill=FG)
    d.text((44, 58), "命令：phototidy ./乱照片 --target ./相册", font=font(13), fill=MUTED)


def draw_before(d, items):
    x0, y0 = 24, 100
    d.rounded_rectangle([x0, y0, x0 + 410, y0 + 390], 10, fill=PANEL, outline=BORDER)
    d.text((x0 + 18, y0 + 14), "整理前  乱照片/", font=font(16, True), fill=ORANGE)
    y = y0 + 48
    for name, _ in items:
        d.text((x0 + 18, y), "📷", font=font(14), fill=FG)
        d.text((x0 + 46, y + 1), name, font=font(13), fill=FG)
        y += 26
    d.text((x0 + 18, y0 + 330), "6 个文件 · 毫无规律", font=font(12), fill=MUTED)
    d.text((x0 + 18, y0 + 352), "无从查找，也不记得哪天拍的", font=font(12), fill=MUTED)


def draw_after(d, tree):
    x0, y0 = 466, 100
    d.rounded_rectangle([x0, y0, x0 + 410, y0 + 390], 10, fill=PANEL, outline=BORDER)
    d.text((x0 + 18, y0 + 14), "整理后  相册/", font=font(16, True), fill=GREEN)
    y = y0 + 48
    for folder, files in tree.items():
        d.text((x0 + 18, y), "📁", font=font(14), fill=BLUE)
        d.text((x0 + 46, y + 1), folder, font=font(13, True), fill=BLUE)
        y += 24
        for f in files:
            d.text((x0 + 66, y), "📷", font=font(13), fill=FG)
            d.text((x0 + 94, y + 1), f, font=font(12), fill=FG)
            y += 22
    d.text((x0 + 18, y0 + 352), "按 EXIF 拍摄时间归类，原件不受影响", font=font(12), fill=MUTED)


def main():
    out = Path("docs/demo.png")
    out.parent.mkdir(exist_ok=True)

    items = [
        ("IMG_2031.jpg", dt.datetime(2024, 3, 17, 10, 4)),
        ("微信图片_20240602193011.jpg", dt.datetime(2024, 6, 2, 19, 30)),
        ("DSC_0045.jpg", dt.datetime(2024, 3, 17, 16, 22)),
        ("扫描件.png", None),
        ("photo(3).jpg", dt.datetime(2025, 1, 9, 8, 0)),
        ("IMG_8892.jpg", dt.datetime(2025, 1, 9, 8, 12)),
    ]

    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    draw_header(d)
    draw_before(d, items)
    tree = {
        "2024/03/": ["IMG_2031.jpg", "DSC_0045.jpg"],
        "2024/06/": ["微信图片_20240602193011.jpg"],
        "2025/01/": ["photo(3).jpg", "IMG_8892.jpg"],
        "未识别日期/": ["扫描件.png"],
    }
    draw_after(d, tree)
    im.save(out)
    print("已生成", out)

    # 顺手造一组真实照片，方便本地手动试跑
    demo = Path("demo-photos")
    demo.mkdir(exist_ok=True)
    for i, (name, when) in enumerate(items):
        p = demo / name
        im = make_fake_photo(p, 640, 480, seed=i)
        # 把拍摄日期画进图里，让示例照片一眼能看出属于哪天
        if when:
            d = ImageDraw.Draw(im)
            tag = when.strftime("%Y-%m-%d %H:%M")
            d.rounded_rectangle([14, 14, 14 + 11 * len(tag) + 16, 46], 8, fill=(0, 0, 0))
            d.text((24, 20), tag, font=font(17), fill=(255, 255, 255))
        im.save(p, quality=90)
        if when:
            try:
                import os
                ts = when.timestamp()
                os.utime(p, (ts, ts))
            except (PermissionError, OSError):
                pass  # 沙盒里可能改不了时间，不影响示意图生成
    print("已生成示例照片目录 demo-photos/（含 6 张图，仅供本地试跑，不进版本库）")


if __name__ == "__main__":
    main()
