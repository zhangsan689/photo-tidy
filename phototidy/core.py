# -*- coding: utf-8 -*-
"""读取拍摄时间，规划目标路径。"""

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

HEIF_EXTS = {".heic", ".heif"}
_heif_opener_state: bool | None = None


def _ensure_heif_opener() -> bool:
    """HEIC 要插件才打得开，注册一次就够；没装插件返回 False 走兜底。"""
    global _heif_opener_state
    if _heif_opener_state is not None:
        return _heif_opener_state
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
        _heif_opener_state = True
    except (ImportError, OSError):
        _heif_opener_state = False
    return _heif_opener_state


@dataclass
class Plan:
    """单个文件的整理计划。"""

    src: Path
    dst: Path
    taken: datetime | None
    reason: str  # exif / filepath / filename / mtime / unknown


def _parse_exif_datetime(raw) -> datetime | None:
    """解析 EXIF 时间字符串。"""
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
    """按 EXIF → 文件名 → 日期目录 → 修改时间 的顺序找拍摄时间。"""
    if path.suffix.lower() in HEIF_EXTS:
        _ensure_heif_opener()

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

    # 文件名里的日期，如 IMG_20230815_140322.jpg
    m = re.search(r"(20\d{2})[-_:. ]?(\d{2})[-_:. ]?(\d{2})", path.stem)
    if m:
        try:
            y, mo, d = (int(x) for x in m.groups())
            if 1 <= mo <= 12 and 1 <= d <= 31:
                return datetime(y, mo, d), "filename"
        except ValueError:
            pass

    # 日期目录要排在 mtime 前：拷贝会改掉 mtime，目录名反而更准。
    m = re.search(r"(20\d{2})[\\/](1[0-2]|0?[1-9])(?=[\\/]|$)", str(path.parent))
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), 1), "filepath"
        except ValueError:
            pass

    # 兜底用 mtime，strict_date 靠 reason 把它和真日期区分开。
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
    """目标已存在就加 _1 / _2，后缀必须基于原文件名递增。"""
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
    """生成整理计划；重名冲突统一交给 ensure_unique_within_batch 处理。"""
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
    """批次内路径不冲突，后缀基于原文件名递增。"""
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
