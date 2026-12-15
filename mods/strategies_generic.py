#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用兜底：容器体检、魔数雕刻、只报不修。

放在链最后，保证任何格式至少有一条策略能接住，不会出现「没有适用策略」
就当场把文件判死。这里给的是结论和报告，不是伪造的修复结果。
"""

from __future__ import annotations

import struct

from . import pipeline
from .pipeline import outcome


def container_check(ctx):
    fmt = ctx.fmt
    kind = fmt.get("kind")
    size = fmt.get("size", 0)
    if size == 0:
        return outcome("failed", "container-check", "文件是空的，没有可救的数据")
    if kind == "unknown":
        return outcome("failed", "container-check",
                       "认不出格式，退到魔数雕刻试试")
    o = outcome("partial", "container-check",
                "认出 %s（%s），但没有专用修复器，只做了结构体检，不假装修好" %
                (kind, fmt.get("container") or "无容器"))
    o["confidence"] = fmt.get("confidence")
    o["ext_ok"] = fmt.get("ext_ok")
    o["probe_notes"] = fmt.get("notes", [])
    return o


def last_resort(ctx):
    """最后一道：连容器都认不出，就按魔数从字节里找还能认的块。"""
    from . import salvage
    try:
        d = ctx.data()
    except OSError as e:
        return outcome("failed", "last-resort", "读不了: " + str(e))
    found = salvage.carve(d)
    if not found:
        return outcome("failed", "last-resort",
                       "字节里没有可识别的文件头，确实救不回来；原件没动")
    o = outcome("partial", "last-resort",
                "按魔数切出 %d 块，全是推断结果，不保证能打开" % len(found))
    o["carved"] = [{"name": x["name"], "bytes": len(x["body"])} for x in found]
    pipeline.write_result(ctx, o, b"".join(x["body"] for x in found), ".carved")
    return o


def asf_documents(ctx):
    """ASF 与文档类只做结构体检，不假装修复内部对象。"""
    kind = ctx.fmt.get("kind")
    d = ctx.data()
    if kind == "asf":
        declared = struct.unpack_from("<Q", d, 16)[0] if len(d) >= 24 else 0
        o = outcome("intact" if declared == len(d) else "partial",
                    "asf-check",
                    "ASF 头声明 %d 字节，实际 %d" % (declared, len(d)))
        return o
    if kind == "pdf":
        eof = d.rstrip(b"\x00\n\r").endswith(b"%%EOF")
        return outcome("intact" if eof else "partial", "pdf-check",
                       "PDF %s" % ("有 %%EOF" if eof else "缺 %%EOF，可能截断"))
    if kind == "sqlite":
        sz = struct.unpack_from(">H", d, 16)[0] if len(d) >= 18 else 0
        return outcome("intact" if sz and len(d) % sz == 0 else "partial",
                       "sqlite-check", "页大小 %d，文件 %d 字节" % (sz, len(d)))
    return outcome("skipped", "asf-check", "这类没有专用体检")


STRATEGIES = [
    pipeline.Strategy("asf-check", asf_documents,
                      kinds={"asf", "pdf", "sqlite", "rtf"}, priority=50),
    pipeline.Strategy("container-check", container_check, priority=80),
    pipeline.Strategy("last-resort", last_resort, priority=99),
]
