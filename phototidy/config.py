# -*- coding: utf-8 -*-
"""配置加载：支持 ~/.phototidy.toml 与项目内 phototidy.toml。"""

from __future__ import annotations

import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "date_fmt": "%Y/%m",       # 目标文件夹层级
    "recursive": True,         # 是否递归子目录
    "include_videos": False,   # 是否一并处理视频
    "copy": False,             # True=复制模式，False=移动模式
    "dry_run": False,          # 预演模式
    "strict_date": False,      # True=不拿文件修改时间猜日期
    "name_template": "",       # 留空=保留原文件名
    "ignore_dirs": [".git", "__pycache__", ".phototidy"],
}


@dataclass
class Config:
    date_fmt: str = "%Y/%m"
    recursive: bool = True
    include_videos: bool = False
    copy: bool = False
    dry_run: bool = False
    strict_date: bool = False
    name_template: str = ""
    ignore_dirs: list[str] | None = None

    def __post_init__(self):
        if self.ignore_dirs is None:
            self.ignore_dirs = list(DEFAULTS["ignore_dirs"])

    @classmethod
    def load(cls, explicit: Path | None = None) -> "Config":
        data = dict(DEFAULTS)
        for candidate in (explicit, Path.home() / ".phototidy.toml",
                          Path.cwd() / "phototidy.toml"):
            if candidate and candidate.exists():
                try:
                    data.update(_read_toml(candidate))
                except Exception as exc:  # 配置坏了不该让程序崩
                    print(f"⚠️  配置文件读取失败 {candidate}: {exc}", file=sys.stderr)
                break
        known = {k: v for k, v in data.items() if k in DEFAULTS}
        return cls(**known)

    def to_dict(self) -> dict:
        return asdict(self)


def _read_toml(path: Path) -> dict[str, Any]:
    if sys.version_info >= (3, 11):
        import tomllib
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
    else:  # pragma: no cover
        import toml
        raw = toml.loads(path.read_text(encoding="utf-8"))
    section = raw.get("phototidy", raw)
    return {str(k): v for k, v in section.items()}
