# -*- coding: utf-8 -*-
"""执行整理计划。"""

from __future__ import annotations

import filecmp
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .core import Plan, build_plan, ensure_unique_within_batch, scan_files


@dataclass
class Result:
    plans: list[Plan] = field(default_factory=list)
    done: int = 0
    failed: list[tuple[Path, str]] = field(default_factory=list)
    skipped: int = 0

    @property
    def total(self) -> int:
        return len(self.plans)

    def summary(self) -> str:
        lines = [
            "整理完成",
            f"  扫描到文件：{self.total}",
            f"  成功处理　：{self.done}",
            f"  已跳过　　：{self.skipped}",
            f"  失败　　　：{len(self.failed)}",
        ]
        if self.failed:
            lines.append("  失败明细:")
            for path, reason in self.failed[:10]:
                lines.append(f"    - {path.name} → {reason}")
            if len(self.failed) > 10:
                lines.append(f"    …… 另有 {len(self.failed) - 10} 条")
        return "\n".join(lines)


def _is_within(path: Path, parent: Path) -> bool:
    """path 是否位于 parent 之下。"""
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _same_content_exists(src: Path, folder: Path) -> bool:
    """folder 里是否已有和 src 字节相同的文件（copy 模式幂等用）。"""
    if not folder.exists():
        return False
    try:
        size = src.stat().st_size
    except OSError:
        return False
    for p in folder.iterdir():
        try:
            if p.is_file() and p.stat().st_size == size \
                    and filecmp.cmp(src, p, shallow=False):
                return True
        except OSError:
            continue
    return False


def _progress(done: int, total: int, label: str) -> None:
    if not sys.stderr.isatty():
        return
    width = 28
    ratio = done / total if total else 1
    bar = "█" * int(width * ratio) + "·" * (width - int(width * ratio))
    sys.stderr.write(f"\r  [{bar}] {done}/{total}  {label}")
    sys.stderr.flush()


def organize(source: Path, dest: Path, config: Config) -> Result:
    """整理 source 到 dest。"""
    result = Result()

    if not source.exists():
        raise FileNotFoundError(f"源目录不存在：{source}")
    if not source.is_dir():
        raise NotADirectoryError(f"源路径不是目录：{source}")

    files = sorted(scan_files(source, config.recursive, config.include_videos))
    for directory in config.ignore_dirs or []:
        files = [f for f in files if directory not in f.parts]

    # 默认 dest 就在源内，不排除的话重复运行会把整理好的照片再扫一遍。
    dest_abs = dest.resolve()
    try:
        dest_abs.relative_to(source.resolve())
        dest_inside_source = True
    except ValueError:
        dest_inside_source = False
    if dest_inside_source:
        files = [f for f in files
                 if not _is_within(f.resolve(), dest_abs)]

    if not files:
        return result

    raw_plans = build_plan(files, dest, config.date_fmt,
                           strict_date=config.strict_date)
    if config.copy:
        # copy 保留源文件，得靠内容比对保证幂等。
        kept = [p for p in raw_plans
                if not _same_content_exists(p.src, p.dst.parent)]
        result.skipped += len(raw_plans) - len(kept)
        raw_plans = kept
    plans = ensure_unique_within_batch(raw_plans)
    result.plans = plans
    total = len(plans)

    for index, plan in enumerate(plans, 1):
        label = plan.dst.name
        _progress(index - 1, total, label)
        if plan.src.resolve() == plan.dst.resolve():
            result.skipped += 1
            continue
        if config.dry_run:
            result.done += 1
            continue
        try:
            plan.dst.parent.mkdir(parents=True, exist_ok=True)
            if config.copy:
                shutil.copy2(plan.src, plan.dst)
            else:
                shutil.move(str(plan.src), str(plan.dst))
            result.done += 1
        except Exception as exc:
            result.failed.append((plan.src, str(exc)))
        _progress(index, total, label)

    if sys.stderr.isatty():
        sys.stderr.write("\n")
    return result


def _pad(text: str, width: int) -> str:
    """按终端显示宽度补齐。中文占 2 格，用 str.ljust 会对不齐。"""
    import unicodedata
    visible = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1
                  for ch in text)
    return text + " " * max(0, width - visible)


def format_plan_table(plans: list[Plan], limit: int = 20) -> str:
    """预演时渲染计划表。"""
    rows = ["  " + _pad("源文件", 30) + _pad("拍摄时间", 21)
            + _pad("来源", 10) + "目标文件夹",
            "  " + "-" * 72]
    for plan in plans[:limit]:
        when = plan.taken.strftime("%Y-%m-%d %H:%M:%S") if plan.taken else "未知"
        rows.append("  " + _pad(plan.src.name[:28], 30)
                    + _pad(when, 21) + _pad(plan.reason, 10)
                    + str(plan.dst.parent))
    if len(plans) > limit:
        rows.append(f"  …… 另有 {len(plans) - limit} 个文件")
    return "\n".join(rows)
