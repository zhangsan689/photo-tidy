# -*- coding: utf-8 -*-
"""核心逻辑：读取照片拍摄时间，规划目标路径。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator

# 支持的图片 / 视频扩展名（小写）
IMAGE_EXTS = {
    ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp",
    ".heic", ".heif", ".webp", ".cr2", ".nef", ".arw", ".dng", ".raf",
}
VIDEO_EXTS = {".mp4", ".mov", ".avi", ".m4v", ".3gp", ".mkv"}

SUPPORTED_EXTS = IMAGE_EXTS | VIDEO_EXTS

EXIF_TAGS = (
    "DateTimeOriginal",
    "DateTimeDigitized",
    "DateTime",
    "CreateDate",
    "MediaCreateDate",
    "TrackCreateDate",
)


@dataclass
class Plan:
    """单个文件的整理计划。"""

    src: Path
    dst: Path
    taken: datetime | None
    reason: str  # exif / filepath / filename / mtime / unknown


def _parse_exif_datetime(raw) -> datetime | None:
    """把 EXIF 里的时间字符串解析成 datetime。"""
    if raw is None:
        return None
    text = str(raw).strip().strip("\x00")
    if not text:
        return None
    # 常见格式：'2023:08:15 14:03:22'，也兼容带时区/带 T 的写法
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%Y:%m:%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def read_taken_time(path: Path) -> tuple[datetime | None, str]:
    """按优先级读取拍摄时间：EXIF → 文件名 → 日期目录 → 修改时间。"""
    # 1) EXIF
    try:
        from PIL import Image
        from PIL.ExifTags import TAGS

        with Image.open(path) as img:
            info = img.getexif()
            tags = {TAGS.get(k, k): v for k, v in info.items()}
            for tag in EXIF_TAGS:
                dt = _parse_exif_datetime(tags.get(tag))
                if dt:
                    return dt, "exif"
            # 部分相机把信息放在 IFD 子目录里
            for ifd_id in info.get_ifd(0x8769).values() if hasattr(info, "get_ifd") else []:
                dt = _parse_exif_datetime(ifd_id)
                if dt:
                    return dt, "exif"
    except Exception:
        pass

    import re

    # 2) 文件名里的日期，如 IMG_20230815_140322.jpg / 2023-08-15 照片.jpg
    #    只认看起来像日期的写法，且必须能通过日历校验（排除 20239999 这类误匹配）
    m = re.search(r"(20\d{2})[-_:. ]?(\d{2})[-_:. ]?(\d{2})", path.stem)
    if m:
        try:
            y, mo, d = (int(x) for x in m.groups())
            if 1 <= mo <= 12 and 1 <= d <= 31:
                return datetime(y, mo, d), "filename"
        except ValueError:
            pass

    # 3) 路径里的日期目录，如 .../2023/08/xxx.jpg
    #    必须排在「文件修改时间」之前：照片从旧相册拷进来时 mtime 会变成拷贝当天，
    #    而目录名往往是人当初按时间分的，更接近真实拍摄时间。
    m = re.search(r"(20\d{2})[\\/](1[0-2]|0?[1-9])(?=[\\/]|$)", str(path.parent))
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), 1), "filepath"
        except ValueError:
            pass

    # 4) 兜底：文件修改时间。
    #    标记为 "mtime" 而非 "unknown"——调用方据此区分
    #    「完全无从判断」和「有值但只是文件系统时间」。
    try:
        return datetime.fromtimestamp(path.stat().st_mtime), "mtime"
    except OSError:
        return None, "unknown"


def scan_files(root: Path, recursive: bool = True,
               include_videos: bool = False) -> Iterator[Path]:
    """遍历目录，产出支持的媒体文件。"""
    exts = SUPPORTED_EXTS if include_videos else IMAGE_EXTS
    iterator = root.rglob("*") if recursive else root.glob("*")
    for p in iterator:
        if p.is_file() and p.suffix.lower() in exts:
            yield p


def unique_path(dst: Path) -> Path:
    """目标已存在时追加 _1 / _2，绝不覆盖。

    注意：必须基于「原始文件名」递增。若在上一次结果上继续加后缀，
    photo_1.jpg 被占用时会算出 photo_1_1.jpg，越滚越长。
    """
    if not dst.exists():
        return dst
    stem, suffix, parent = dst.stem, dst.suffix, dst.parent
    i = 1
    while True:
        candidate = parent / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return candidate
        i += 1


def build_plan(files: list[Path], dest: Path, date_fmt: str,
               strict_date: bool = False) -> list[Plan]:
    """为一批文件生成整理计划。

    strict_date=False（默认）：识别不出拍摄时间时用文件修改时间兜底，
        保证照片仍能按大致时间归类。
    strict_date=True：只用 EXIF / 文件名 / 路径里的日期，
        完全判断不出的统一放进「未识别日期」，不拿 mtime 猜。

    批次内与目标目录已有文件的重名冲突，统一由
    ensure_unique_within_batch 处理，这里不做任何去重，
    避免两处各加一次后缀滚出 name_1_1 这种名字。
    """
    plans: list[Plan] = []
    for src in files:
        taken, reason = read_taken_time(src)
        if strict_date and reason in ("mtime", "unknown"):
            folder = dest / "未识别日期"
        elif taken is None:
            folder = dest / "未识别日期"
        else:
            folder = dest / taken.strftime(date_fmt)
        target = unique_path(folder / src.name)
        plans.append(Plan(src=src, dst=target, taken=taken, reason=reason))
    return plans


def ensure_unique_within_batch(plans: list[Plan]) -> list[Plan]:
    """确保同一批次内不会有两条计划指向同一路径。

    后缀必须基于「原始文件名」递增：若在上一次结果上继续追加，
    会滚出 name_1_1.jpg、name_1_1_1.jpg 这种越来越长的名字。
    磁盘上已存在的文件与批次内已分配的目标，共用同一套已占用集合。
    """
    used: set[Path] = set()
    result: list[Plan] = []
    for plan in plans:
        target = plan.dst
        if target not in used and not target.exists():
            used.add(target)
            result.append(plan)
            continue
        stem, suffix, parent = plan.dst.stem, plan.dst.suffix, plan.dst.parent
        # 去掉 unique_path 可能已经加过的 _N，回到原始文件名再递增
        import re as _re
        m = _re.search(r"^(.*)_(\d+)$", stem)
        base = m.group(1) if m else stem
        i = 1
        while True:
            candidate = parent / f"{base}_{i}{suffix}"
            if candidate not in used and not candidate.exists():
                break
            i += 1
        used.add(candidate)
        result.append(Plan(plan.src, candidate, plan.taken, plan.reason))
    return result
