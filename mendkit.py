#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""主导入：命令注册表与分发。

加新功能时在 mods/ 下单独建一个 py，暴露 main(argv) -> int，
然后只改下面 COMMANDS 一行就行。这里不写具体功能逻辑。
"""

from __future__ import annotations

import importlib
import sys

__version__ = "0.6.0"

COMMANDS = {
    "repair": ("mods.repair", "批量修复，自动退回，原件不动"),
    "formats": ("mods.repair", "列出能识别的格式与容器"),
    "photos": ("mods.photos", "按拍摄时间整理照片"),
    "scan": ("mods.scan", "一个命令跑完十种扫描，默认只读"),
    "index": ("mods.index", "建离线索引并按多个条件查"),
    "rename": ("mods.rename", "按拍摄时间批量重命名"),
    "privacy": ("mods.privacy", "抹掉照片里的 EXIF/GPS"),
    "restore": ("mods.restore", "撤销 scan 的清理"),
    "salvage": ("mods.salvage", "坏包逐条目隔离恢复"),
    "zipfix": ("mods.zipfix", "修复目录信息损坏的 ZIP"),
    "lyrics": ("mods.lyrics", "修复格式损坏的歌词"),
    "tags": ("mods.tags", "重写 MP3 标签和封面的编码"),
    "media": ("mods.media", "音视频真实转码"),
    "semantic": ("mods.semantic", "本机语义标签与检索，不联网不拉模型"),
    "faces": ("mods.faces", "人脸检测与人物组簇，不认人不编姓名"),
    "transcribe": ("mods.transcribe", "本机语音转文字，缺后端明说"),
}


def load(name):
    """只在实际用到时导入，缺某个外部依赖不影响别的命令。"""
    if name not in COMMANDS:
        raise KeyError(name)
    module_path = COMMANDS[name][0]
    return importlib.import_module(module_path)


def usage() -> str:
    lines = ["mendkit " + __version__, "", "用法: mendkit <命令> [参数]", "", "命令:"]
    width = max(len(k) for k in COMMANDS)
    for name, (_, desc) in COMMANDS.items():
        lines.append("  " + name.ljust(width) + "  " + desc)
    lines.append("")
    lines.append("每个命令都有自己的 --help。")
    return "\n".join(lines)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(usage())
        return 0
    if args[0] in ("-v", "--version"):
        print("mendkit " + __version__)
        return 0
    name, rest = args[0], args[1:]
    if name not in COMMANDS:
        print("未知命令: " + name, file=sys.stderr)
        print(usage(), file=sys.stderr)
        return 2
    try:
        module = load(name)
    except ImportError as exc:
        print("这个命令需要的模块没装好: " + str(exc), file=sys.stderr)
        return 3
    from mods.pipeline import safe_call
    fn = module.main_formats if name == "formats" else module.main
    return safe_call(fn, rest)


if __name__ == "__main__":
    sys.exit(main())
