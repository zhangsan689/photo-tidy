#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量修复入口：一条回退链接住所有格式，单文件失败不影响整批。

默认只预演，策略照跑，给结论和退回记录；`--yes` 才写结果文件。
原件全程只读。任何一层抛异常都被管线接住换成下一条策略，最后全挂
也只是给一份 .failed.json 报告，不会甩 traceback，也不会把文件弄死。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from . import formats, pipeline


def _tools(no_ffmpeg=False):
    if no_ffmpeg:
        return None, None
    return shutil.which("ffmpeg"), shutil.which("ffprobe")


def run_one(path: Path, a, pipe):
    ff, fp = _tools(a.no_ffmpeg)
    ctx = pipeline.Context(
        path, yes=a.yes, outdir=a.outdir, reference=a.reference,
        on_failure=a.on_failure, reports=a.reports, ffmpeg=ff,
        ffprobe=fp, dry_run=not a.yes)
    return pipe.run(ctx)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mendkit repair",
                                description="批量修复，自动退回，原件不动")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--yes", action="store_true", help="真写结果文件，默认只预演")
    p.add_argument("--outdir", type=Path, help="结果目录，默认和原件同目录")
    p.add_argument("--reference", type=Path, help="健康参考文件，不给就自动找")
    p.add_argument("--on-failure", choices=["keep", "quarantine"], default="keep",
                   help="全挂了怎么收尾，默认只留报告")
    p.add_argument("--reports", type=Path, help="报告目录，默认 .mendkit-reports")
    p.add_argument("--no-ffmpeg", action="store_true", help="跳过外部转码策略")
    p.add_argument("--json", type=Path, help="把整批结果写成 JSON")
    p.add_argument("--quiet", action="store_true", help="只打印汇总")
    a = p.parse_args(argv)
    if a.outdir:
        a.outdir.mkdir(parents=True, exist_ok=True)
    pipe = pipeline.build_default()
    results = []
    for f in a.files:
        if not f.is_file():
            o = pipeline.outcome("failed", reason="不是文件或不存在: " + str(f))
            o["file"] = str(f)
            results.append(o)
        else:
            results.append(run_one(f, a, pipe))
        if not a.quiet:
            print(pipeline.format_outcome(results[-1]))
    status = {}
    for o in results:
        status[o["status"]] = status.get(o["status"], 0) + 1
    print("共 %d 个：%s" %
          (len(results), "，".join("%s %d" % (k, v)
                                  for k, v in sorted(status.items()))))
    print("原件全程只读，策略失败自动退下一条，全挂留 .failed.json 报告")
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(results, ensure_ascii=False,
                                     indent=2, default=str), "utf-8")
        print("整批报告: " + str(a.json))
    return 1 if status.get("failed") else 0


def main_formats(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mendkit formats",
                                description="列出能识别的格式与容器")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    kinds = formats.known_kinds()
    groups = {}
    for k in kinds:
        groups.setdefault(formats.category_of(k), []).append(k)
    if a.json:
        print(json.dumps({"count": len(kinds), "groups": groups},
                         ensure_ascii=False, indent=2))
    else:
        print("能识别 %d 种格式，分 %d 类：" % (len(kinds), len(groups)))
        for cat, ks in sorted(groups.items()):
            print("  %-10s %s" % (cat, "、".join(ks)))
        print("容器与编码分开看，扩展名只作参考，不拿来下结论")
    return 0


if __name__ == "__main__":
    sys.exit(main())
