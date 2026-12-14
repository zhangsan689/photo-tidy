#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""命令行入口。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import Config, DEFAULTS
from .core import read_taken_time
from .organizer import format_plan_table, organize


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="phototidy",
        description="按拍摄时间把照片整理进 年/月 文件夹（默认移动，建议先 --dry-run）",
        epilog="示例：\n"
               "  phototidy ~/Downloads/照片 ~/相册\n"
               "  phototidy ~/庞杂 ~/相册 --dry-run\n"
               "  phototidy ~/相机卡 ~/相册 --copy --include-videos\n"
               "  phototidy . --info IMG_20230815_140322.jpg",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("source", nargs="?", type=Path,
                        help="源目录（存放待整理照片的地方）")
    parser.add_argument("dest", nargs="?", type=Path,
                        help="目标目录（整理后照片的去处），缺省为 源目录/整理后")
    parser.add_argument("--copy", action="store_true",
                        help="复制模式，保留源文件（默认是移动）")
    parser.add_argument("--dry-run", action="store_true",
                        help="预演：只打印将要发生什么，不动任何文件")
    # 注意：这里不能用 --recursive/--no-recursive 的成对写法。
    # 因为 dest 是可选位置参数，argparse 会把 "--no-recursive" 之后的
    # 值误当成位置参数，导致 args.recursive 直接缺失。
    parser.add_argument("--no-recursive", action="store_true",
                        help="只处理源目录顶层，不遍历子目录")
    parser.add_argument("--include-videos", action="store_true",
                        help="连同视频文件一起整理")
    parser.add_argument("--strict-date", action="store_true",
                        help="严格模式：只用 EXIF／文件名里的日期，"
                             "判断不出的统一放进「未识别日期」，不拿修改时间猜")
    parser.add_argument("--date-fmt", default=DEFAULTS["date_fmt"],
                        help="目标文件夹结构，如 %%Y/%%m（默认）或 %%Y-%%m")
    parser.add_argument("--config", type=Path, help="指定配置文件路径")
    parser.add_argument("--info", type=Path,
                        help="只看某个文件的拍摄时间信息，不做整理")
    parser.add_argument("--init-config", action="store_true",
                        help="在当前目录生成一份示例配置 phototidy.toml")
    parser.add_argument("-v", "--version", action="version",
                        version=f"phototidy {__version__}")
    return parser


def cmd_init_config() -> int:
    target = Path.cwd() / "phototidy.toml"
    if target.exists():
        print(f"⚠️  {target} 已存在，未覆盖。", file=sys.stderr)
        return 1
    body = (
        "# photo-tidy 配置示例\n"
        "[phototidy]\n"
        '# 目标文件夹结构，见 Python strftime 规则\n'
        'date_fmt = "%Y/%m"\n'
        "# 是否遍历子目录\n"
        "recursive = true\n"
        "# 是否连同视频一起处理\n"
        "include_videos = false\n"
        "# true=复制（保留原件），false=移动\n"
        "copy = false\n"
        "# 预演模式，只打印不改动\n"
        "dry_run = false\n"
        "# 忽略的目录名\n"
        'ignore_dirs = [".git", "__pycache__", ".phototidy"]\n'
    )
    target.write_text(body, encoding="utf-8")
    print(f"✅ 已生成配置：{target}")
    return 0


def cmd_info(path: Path) -> int:
    if not path.exists():
        print(f"❌ 文件不存在：{path}", file=sys.stderr)
        return 1
    taken, reason = read_taken_time(path)
    when = taken.strftime("%Y-%m-%d %H:%M:%S") if taken else "无法识别"
    print(f"  文　件：{path.name}")
    print(f"  拍摄时间：{when}")
    print(f"  判定来源：{reason}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.init_config:
        return cmd_init_config()
    if args.info:
        return cmd_info(args.info)
    if not args.source:
        parser.print_help()
        return 0

    config = Config.load(args.config)
    # 命令行参数覆盖配置文件
    if args.copy:
        config.copy = True
    if args.dry_run:
        config.dry_run = True
    if args.include_videos:
        config.include_videos = True
    if args.strict_date:
        config.strict_date = True
    if args.date_fmt != DEFAULTS["date_fmt"]:
        config.date_fmt = args.date_fmt
    if args.no_recursive:
        config.recursive = False

    source: Path = args.source.expanduser()
    dest: Path = (args.dest.expanduser() if args.dest
                  else source / "整理后")

    if config.dry_run:
        print("🔍 预演模式：不会改动任何文件\n")

    try:
        result = organize(source, dest, config)
    except (FileNotFoundError, NotADirectoryError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1

    if result.total == 0:
        print("📭 没找到可整理的照片。")
        print("   支持的格式：" + "、".join(sorted(
            {".jpg", ".jpeg", ".png", ".heic", ".cr2", ".nef", ".arw", ".dng"})))
        return 0

    if config.dry_run:
        print(format_plan_table(result.plans))
        print()
        print(f"共 {result.total} 个文件 → 将整理进 {dest}")
        print("确认无误后去掉 --dry-run 再跑一次即可执行。")
        return 0

    print(result.summary())
    print(f"  目标目录：{dest}")
    return 1 if result.failed else 0


if __name__ == "__main__":
    sys.exit(main())
