# -*- coding: utf-8 -*-
"""核心逻辑测试。"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from phototidy.config import Config
from phototidy.core import (
    build_plan, ensure_unique_within_batch, read_taken_time, scan_files, unique_path,
)
from phototidy.organizer import organize


def make_photo(path: Path, date: datetime | None = None) -> Path:
    """生成一张带（或不带）EXIF 时间的测试图。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), "white").save(path, "JPEG")
    if date:
        from PIL import Image as I
        from PIL.ExifTags import IFD
        img = I.open(path)
        exif = img.getexif()
        exif[36867] = date.strftime("%Y:%m:%d %H:%M:%S")  # DateTimeOriginal
        img.save(path, "JPEG", exif=exif)
    return path


# ── 时间读取 ───────────────────────────────────────────

def test_reads_exif_time(tmp_path: Path):
    photo = make_photo(tmp_path / "a.jpg", datetime(2023, 8, 15, 14, 3, 22))
    taken, reason = read_taken_time(photo)
    assert reason == "exif"
    assert taken == datetime(2023, 8, 15, 14, 3, 22)


def test_falls_back_to_filename(tmp_path: Path):
    photo = make_photo(tmp_path / "IMG_20230815_140322.jpg")
    taken, reason = read_taken_time(photo)
    assert reason == "filename"
    assert taken.date().isoformat() == "2023-08-15"


def test_falls_back_to_mtime(tmp_path: Path):
    photo = make_photo(tmp_path / "noinfo.jpg")
    taken, reason = read_taken_time(photo)
    assert reason == "mtime"
    assert taken is not None


# ── 路径规划 ───────────────────────────────────────────

def test_unique_path_never_overwrites(tmp_path: Path):
    target = tmp_path / "2023" / "08" / "photo.jpg"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"original")
    first = unique_path(target)
    # 两个都被占用时，后缀必须基于原文件名递增，不能滚成 photo_1_1.jpg
    (tmp_path / "2023" / "08" / "photo_1.jpg").write_bytes(b"taken")
    second = unique_path(target)
    assert first.name == "photo_1.jpg"
    assert second.name == "photo_2.jpg"
    assert target.read_bytes() == b"original"


def test_build_plan_groups_by_month(tmp_path: Path):
    files = [
        make_photo(tmp_path / "1.jpg", datetime(2023, 1, 5)),
        make_photo(tmp_path / "2.jpg", datetime(2023, 1, 20)),
        make_photo(tmp_path / "3.jpg", datetime(2023, 2, 1)),
    ]
    plans = build_plan(files, tmp_path / "out", "%Y/%m")
    assert plans[0].dst.parent.name == "01"
    assert plans[2].dst.parent.name == "02"


def test_batch_duplicates_are_separated(tmp_path: Path):
    """两个同名文件在同一批次里不能撞车（组织器统一去重）。"""
    sub1 = tmp_path / "a"
    sub2 = tmp_path / "b"
    f1 = make_photo(sub1 / "same.jpg", datetime(2023, 5, 1))
    f2 = make_photo(sub2 / "same.jpg", datetime(2023, 5, 1))
    plans = ensure_unique_within_batch(
        build_plan([f1, f2], tmp_path / "out", "%Y/%m"))
    assert len({p.dst for p in plans}) == 2


def test_no_rolling_suffix_with_existing_file(tmp_path: Path):
    """磁盘已有 _1、批次内又有两个同名，不能滚出 name_1_1。"""
    out = tmp_path / "out" / "2023" / "08"
    out.mkdir(parents=True)
    make_photo(out / "same.jpg")
    (out / "same_1.jpg").write_bytes(b"taken")
    a = make_photo(tmp_path / "a" / "same.jpg", datetime(2023, 8, 1))
    b = make_photo(tmp_path / "b" / "same.jpg", datetime(2023, 8, 1))
    plans = ensure_unique_within_batch(build_plan([a, b], tmp_path / "out", "%Y/%m"))
    names = [p.dst.name for p in plans]
    assert len(set(names)) == 2
    assert all("_1_1" not in n and "_2_1" not in n for n in names), names


def test_date_like_dir_boundary(tmp_path: Path):
    """08备份 不是月份目录，不能当成 08 月。"""
    p = tmp_path / "2023" / "08备份" / "x.jpg"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"x")
    _, reason = read_taken_time(p)
    assert reason != "filepath"


def test_dest_inside_source_is_not_rescanned(tmp_path: Path):
    """默认 dest=源/整理后，重复跑三次不能增殖出 _1 文件。"""
    from phototidy.config import Config
    from phototidy.organizer import organize
    src = tmp_path / "src"
    make_photo(src / "a.jpg", datetime(2023, 8, 1))
    make_photo(src / "b.jpg", datetime(2023, 8, 2))
    for _ in range(3):
        organize(src, src / "整理后", Config())
    all_files = sorted(p.name for p in src.rglob("*.jpg"))
    assert all_files == ["a.jpg", "b.jpg"], all_files


def test_unknown_date_goes_to_special_folder(tmp_path: Path):
    photo = make_photo(tmp_path / "x.jpg")
    plans = build_plan([photo], tmp_path / "out", "%Y/%m", strict_date=True)
    assert plans[0].dst.parent.name == "未识别日期"


def test_lenient_mode_uses_mtime(tmp_path: Path):
    """非严格模式下，无 EXIF 的照片应按修改时间归类而非丢进未识别。"""
    photo = make_photo(tmp_path / "x.jpg")
    plans = build_plan([photo], tmp_path / "out", "%Y/%m")
    assert plans[0].dst.parent.name != "未识别日期"
    assert plans[0].reason == "mtime"


# ── 扫描 ───────────────────────────────────────────────

def test_scan_respects_extension_and_recursion(tmp_path: Path):
    make_photo(tmp_path / "root.jpg")
    make_photo(tmp_path / "sub" / "deep.jpg")
    (tmp_path / "note.txt").write_text("hi")
    shallow = list(scan_files(tmp_path, recursive=False))
    deep = list(scan_files(tmp_path, recursive=True))
    assert len(shallow) == 1
    assert len(deep) == 2


# ── 执行 ───────────────────────────────────────────────

def test_dry_run_moves_nothing(tmp_path: Path):
    make_photo(tmp_path / "src" / "a.jpg", datetime(2023, 3, 3))
    result = organize(tmp_path / "src", tmp_path / "out",
                      Config(dry_run=True))
    assert result.total == 1
    assert (tmp_path / "src" / "a.jpg").exists()
    assert not (tmp_path / "out").exists()


def test_move_mode_relocates_file(tmp_path: Path):
    make_photo(tmp_path / "src" / "a.jpg", datetime(2023, 3, 3))
    result = organize(tmp_path / "src", tmp_path / "out", Config())
    assert result.done == 1 and not result.failed
    assert not (tmp_path / "src" / "a.jpg").exists()
    assert (tmp_path / "out" / "2023" / "03" / "a.jpg").exists()


def test_copy_mode_keeps_original(tmp_path: Path):
    make_photo(tmp_path / "src" / "a.jpg", datetime(2023, 3, 3))
    result = organize(tmp_path / "src", tmp_path / "out", Config(copy=True))
    assert result.done == 1
    assert (tmp_path / "src" / "a.jpg").exists()
    assert (tmp_path / "out" / "2023" / "03" / "a.jpg").exists()


def test_missing_source_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        organize(tmp_path / "nope", tmp_path / "out", Config())


def test_ignore_dirs_are_skipped(tmp_path: Path):
    make_photo(tmp_path / "src" / "keep.jpg", datetime(2023, 4, 4))
    make_photo(tmp_path / "src" / ".phototidy" / "skip.jpg", datetime(2023, 4, 4))
    result = organize(tmp_path / "src", tmp_path / "out",
                      Config(ignore_dirs=[".phototidy"]))
    assert result.total == 1


def test_日期目录优先于修改时间(tmp_path):
    """照片拷进电脑后 mtime 会变成拷贝当天，此时应按目录名归类。"""
    d = tmp_path / "2019" / "07"
    d.mkdir(parents=True)
    f = d / "IMG_1001.jpg"
    f.write_bytes(b"\xff\xd8\xff\xe0fake")
    when, reason = read_taken_time(f)
    assert reason == "filepath"
    assert (when.year, when.month) == (2019, 7)


def test_非法日期不算文件名日期(tmp_path):
    """20239999 这种不是日期，不能当成 2023-99-99。"""
    f = tmp_path / "20239999.jpg"
    f.write_bytes(b"x")
    _, reason = read_taken_time(f)
    assert reason != "filename"


def test_copy_is_idempotent(tmp_path: Path):
    """copy 模式保留源文件，重复运行不能越复制越多。"""
    from phototidy.config import Config
    from phototidy.organizer import organize
    src = tmp_path / "src"
    make_photo(src / "a.jpg", datetime(2023, 8, 1))
    for _ in range(4):
        organize(src, src / "整理后", Config(copy=True))
    produced = sorted(p.relative_to(src / "整理后").as_posix()
                      for p in (src / "整理后").rglob("*.jpg"))
    assert produced == ["2023/08/a.jpg"], produced


def test_copy_idempotent_with_batch_duplicates(tmp_path: Path):
    """两个同名源文件的复制也不能在重复运行时增殖。"""
    from phototidy.config import Config
    from phototidy.organizer import organize
    src = tmp_path / "src"
    make_photo(src / "a" / "same.jpg", datetime(2023, 8, 1))
    make_photo(src / "b" / "same.jpg", datetime(2023, 8, 1))
    for _ in range(3):
        organize(src, src / "整理后", Config(copy=True))
    assert all("_1_1" not in p.name and "_2" not in p.name
               for p in (src / "整理后").rglob("*.jpg"))


def test_config_toml_fallback(monkeypatch, tmp_path):
    """3.9/3.10 走 toml 降级分支时，配置文件同样能被读到。"""
    import phototidy.config as cfg
    monkeypatch.setattr(cfg.sys, "version_info", (3, 9, 0))
    p = tmp_path / "phototidy.toml"
    p.write_text('[phototidy]\ndate_fmt = "%Y-%m"\ncopy = true\n', encoding="utf-8")
    data = cfg._read_toml(p)
    assert data.get("date_fmt") == "%Y-%m" and data.get("copy") is True


def test_config_loads_fallback(monkeypatch, tmp_path):
    import phototidy.config as cfg
    monkeypatch.setattr(cfg.sys, "version_info", (3, 9, 0))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "phototidy.toml").write_text(
        '[phototidy]\ndate_fmt = "%Y-%m"\n', encoding="utf-8")
    c = cfg.Config.load()
    assert c.date_fmt == "%Y-%m"


def make_heic(path: Path, date: datetime | None = None) -> Path:
    """造一张真 HEIC，带 EXIF DateTimeOriginal。"""
    import pillow_heif
    pillow_heif.register_heif_opener()
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (16, 16), "orange")
    ex = im.getexif()
    if date:
        ex[36867] = date.strftime("%Y:%m:%d %H:%M:%S")
    im.save(path, "HEIF", exif=ex)
    return path


def test_heic_exif(tmp_path: Path):
    """装了插件后 HEIC 能读出拍摄时间，不再掉到 mtime。"""
    p = make_heic(tmp_path / "iPhone.heic", datetime(2022, 5, 6, 7, 8, 9))
    assert read_taken_time(p) == (datetime(2022, 5, 6, 7, 8, 9), "exif")


def test_heic_without_exif(tmp_path: Path):
    """HEIC 没 EXIF 时按原有兜底顺序走，不能被 opener 注册带偏。"""
    p = make_heic(tmp_path / "IMG_20200102.heic")
    when, reason = read_taken_time(p)
    assert reason == "filename" and when.date().isoformat() == "2020-01-02"


def test_heic_opener_state_is_cached(monkeypatch):
    """注册只做一次，重复调用不再 import。"""
    import phototidy.core as core
    monkeypatch.setattr(core, "_heif_opener_state", None)
    assert core._ensure_heif_opener() is True
    monkeypatch.setattr(core, "pillow_heif", None) if hasattr(core, "pillow_heif") else None
    assert core._ensure_heif_opener() is True
    monkeypatch.setattr(core, "_heif_opener_state", None)


def test_heic_opener_missing_plugin(monkeypatch, tmp_path: Path):
    """没装插件时不能崩，退回文件名/修改时间判断。"""
    import phototidy.core as core
    import builtins
    real_import = builtins.__import__
    def fake(name, *a, **kw):
        if name == "pillow_heif":
            raise ImportError("no plugin")
        return real_import(name, *a, **kw)
    monkeypatch.setattr(core, "_heif_opener_state", None)
    monkeypatch.setattr(builtins, "__import__", fake)
    try:
        p = tmp_path / "IMG_20200102.heic"
        p.write_bytes(b"not a real heic")
        when, reason = read_taken_time(p)
        assert reason == "filename" and when.date().isoformat() == "2020-01-02"
    finally:
        monkeypatch.setattr(builtins, "__import__", real_import)
        monkeypatch.setattr(core, "_heif_opener_state", None)


def test_heic_exif_beats_filename(tmp_path: Path):
    """HEIC 自己有 EXIF 时，不该被文件名里的日期抢走优先级。"""
    p = make_heic(tmp_path / "IMG_20200102.heic", datetime(2022, 5, 6, 7, 8, 9))
    when, reason = read_taken_time(p)
    assert reason == "exif" and when.year == 2022
