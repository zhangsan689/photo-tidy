#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 scan --clean 移走的东西原样放回去。

清理工具敢让人放心用，靠的不是不删，是随时能退。restore.json 里记了
每个文件的原位置和隔离位置，这里逐条搬回；目标位置已经被占了就明说，
不覆盖别人的东西。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path


def restore(receipt: Path, dry_run=False):
    try:
        doc = json.loads(receipt.read_text("utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError("收据读不了: " + str(e))
    moved = doc.get("moved") or []
    done, blocked = [], []
    for item in moved:
        src, dst = Path(item["to"]), Path(item["from"])
        if not src.is_file():
            blocked.append((str(dst), "隔离区里已经没有这个文件"))
            continue
        if dst.exists():
            blocked.append((str(dst), "原位置已被占用"))
            continue
        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
        done.append(str(dst))
    return done, blocked


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mendkit restore",
                                description="撤销 scan --clean，把文件放回原处")
    p.add_argument("receipt", type=Path, help="隔离区里的 restore.json")
    p.add_argument("--dry-run", action="store_true", help="只打印会还原什么")
    a = p.parse_args(argv)
    try:
        done, blocked = restore(a.receipt, a.dry_run)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    print("还原 %d 个%s" % (len(done), "（预演）" if a.dry_run else ""))
    for x in done[:30]:
        print("  " + x)
    for x, why in blocked:
        print("  没还原 %s：%s" % (x, why), file=sys.stderr)
    return 0 if not blocked else 1


if __name__ == "__main__":
    sys.exit(main())
