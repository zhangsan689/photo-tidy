#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一处理管线：策略注册、异常边界、自动回退、可逆落盘。

修失败不该让 Python 当场甩 traceback，更不该把处理对象弄死。这里定三条
框架规矩：

1. 任何策略抛任何异常都被接住，记进 attempts，自动换下一条策略；
2. 原件全程只读，策略要出结果只能写新文件，且写完才承认成功；
3. 全挂了返回 failed 状态和一份报告，不抛异常、不删原件、不改原件。

状态沿用成熟修复器那套说法：intact / repaired / inferred / partial /
skipped / failed。inferred 与 partial 必须带原因，不许混进 repaired。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

from . import formats

OUTCOMES = ("intact", "repaired", "inferred", "partial", "skipped", "failed")
SUCCESS = ("intact", "repaired", "inferred", "partial")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def outcome(status, strategy="", reason="", **kw):
    if status not in OUTCOMES:
        raise ValueError("未知状态: " + status)
    o = {"status": status, "strategy": strategy, "reason": reason,
         "attempts": [], "outputs": [], "sha256": "", "bytes": 0}
    o.update(kw)
    return o


class Context:
    """一次处理所需的全部外部条件，缺什么就记什么，不让策略自己去猜。"""

    def __init__(self, path, yes=False, outdir=None, reference=None,
                 on_failure="keep", reports=None, ffmpeg=None,
                 ffprobe=None, dry_run=False):
        self.path = Path(path)
        self.yes = yes
        self.outdir = Path(outdir) if outdir else None
        self.reference = Path(reference) if reference else None
        self.on_failure = on_failure
        self.reports = Path(reports) if reports else None
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.dry_run = dry_run
        self.fmt = formats.probe(self.path)
        self.notes = []
        self.started = time.time()
        self.override_data = None
        self.snapshot = self._snapshot()

    def _snapshot(self):
        """原件指纹 + 小文件完整快照，用来发现「策略改了原件」并退回去。"""
        s = {"size": -1, "mtime_ns": -1, "head": "", "bytes": None}
        try:
            st = self.path.stat()
            s["size"], s["mtime_ns"] = st.st_size, st.st_mtime_ns
            with self.path.open("rb") as f:
                head = f.read(65536)
                if st.st_size <= 32 * 1024 * 1024:
                    s["bytes"] = head + f.read()
                else:
                    try:
                        f.seek(max(0, st.st_size - 65536))
                        s["tail"] = f.read(65536)
                    except OSError:
                        pass
                s["head"] = sha(head + s.get("tail", b""))
        except OSError:
            pass
        return s

    def restore_original(self):
        """原件被策略改过就尽量还原；还原不了返回 False，明说而不装没事。"""
        snap = self.snapshot
        if snap["bytes"] is None:
            return False
        try:
            self.path.write_bytes(snap["bytes"])
        except OSError:
            return False
        try:
            # 时间戳拨不回去只是元数据差异，字节已经还原，不该判失败
            os.utime(str(self.path), ns=(snap["mtime_ns"], snap["mtime_ns"]))
        except OSError:
            pass
        return True

    def original_intact(self):
        try:
            st = self.path.stat()
        except OSError:
            return False
        snap = self.snapshot
        if st.st_size != snap["size"] or st.st_mtime_ns != snap["mtime_ns"]:
            return False
        try:
            with self.path.open("rb") as f:
                head = f.read(65536)
                tail = b""
                if st.st_size > 65536:
                    f.seek(max(0, st.st_size - 65536))
                    tail = f.read(65536)
            return sha(head + tail) == snap["head"]
        except OSError:
            return False

    def dest(self, suffix=".fixed"):
        # suffix 自带完整扩展名（如 .fixed.zip）时不要再拼一次原后缀，
        # 否则 broken.zip 会变成 broken.fixed.zip.zip
        if suffix.count(".") > 1 and suffix.endswith(self.path.suffix):
            name = self.path.stem + suffix
        else:
            name = self.path.stem + suffix + self.path.suffix
        return (self.outdir / name) if self.outdir else self.path.with_name(name)

    def data(self):
        return self.override_data if self.override_data is not None \
            else self.path.read_bytes()

    def note(self, text):
        self.notes.append(text)


class Strategy:
    def __init__(self, name, fn, kinds=None, categories=None, priority=50):
        self.name = name
        self.fn = fn
        self.kinds = set(kinds or [])
        self.categories = set(categories or [])
        self.priority = priority

    def applies(self, fmt):
        if not self.kinds and not self.categories:
            return True
        return (fmt.get("kind") in self.kinds or
                fmt.get("category") in self.categories)


class Pipeline:
    def __init__(self, name="default"):
        self.name = name
        self.strategies = []

    def register(self, *ss):
        for s in ss:
            self.strategies.append(s)
        self.strategies.sort(key=lambda x: x.priority)
        return self

    def chain(self, ctx):
        return [s for s in self.strategies if s.applies(ctx.fmt)]

    def run(self, ctx):
        """永不抛异常。逐策略试，任一失败自动退到下一条，全挂给报告。"""
        result = outcome("failed", strategy="", reason="没有适用的策略")
        attempts = []
        chain = self.chain(ctx)
        if not chain:
            result["reason"] = "没有能处理 %s 的策略" % ctx.fmt.get("kind")
            result["attempts"] = attempts
            return self._finalize(ctx, result)

        for s in chain:
            try:
                o = s.fn(ctx)
                if not isinstance(o, dict):
                    o = outcome("failed", s.name, "策略没返回结果对象")
                o.setdefault("status", "failed")
                o.setdefault("strategy", s.name)
                o.setdefault("attempts", [])
                o["strategy"] = s.name
            except KeyboardInterrupt:
                raise
            except Exception as exc:  # 框架异常边界：策略炸了也不许冒泡
                o = outcome("failed", s.name,
                            "策略异常已接住: %s: %s" %
                            (type(exc).__name__, str(exc)[:200]))
            attempts.append({"strategy": s.name, "status": o["status"],
                             "reason": o.get("reason", "")})
            if o["status"] in SUCCESS:
                o["attempts"] = attempts
                return self._finalize(ctx, o)
            result = o
        result["attempts"] = attempts
        result["strategy"] = ""
        result["status"] = "failed"
        result["reason"] = "%d 条策略都没成，最后一条 %s 给出 %s: %s" % (
            len(chain), attempts[-1]["strategy"], attempts[-1]["status"],
            attempts[-1]["reason"])
        return self._finalize(ctx, result)

    def _finalize(self, ctx, o):
        o["file"] = str(ctx.path)
        o["kind"] = ctx.fmt.get("kind")
        o["category"] = ctx.fmt.get("category")
        o["size"] = ctx.fmt.get("size")
        o["notes"] = list(ctx.notes)
        # 早期策略用单数 note 塞过提示，统一并进来，别让信息静默丢掉
        single = o.pop("note", "")
        if single:
            o["notes"].append(single)
        o["elapsed"] = round(time.time() - ctx.started, 3)
        if not ctx.original_intact():
            o["original_modified"] = True
            if ctx.restore_original():
                o["notes"].append("有策略改动了原件，已从快照还原")
            else:
                o["notes"].append("原件被策略改动，文件太大没留完整快照，无法自动还原")
        if o["status"] == "failed":
            self._failure(ctx, o)
        return o

    def _failure(self, ctx, o):
        """失败收尾：原件不动，只留报告和可选的隔离副本。"""
        o["original_untouched"] = True
        # 报告里的校验和指原件，不能拿 ctx.data()（可能是分卷拼合后的替代数据）
        try:
            o["sha256"] = sha(ctx.path.read_bytes())
        except OSError:
            o["sha256"] = ""
        report = ctx.reports or (ctx.path.parent / ".mendkit-reports")
        try:
            report.mkdir(parents=True, exist_ok=True)
            f = report / (ctx.path.name + ".failed.json")
            f.write_text(json.dumps(o, ensure_ascii=False, indent=2, default=str),
                         "utf-8")
            o["report"] = str(f)
        except OSError as e:
            o["report"] = "报告写不了: " + str(e)
        if ctx.on_failure == "quarantine" and ctx.yes:
            q = (ctx.outdir or ctx.path.parent) / ".mendkit-failed"
            stamp = time.strftime("%Y%m%d-%H%M%S")
            try:
                d = q / stamp
                d.mkdir(parents=True, exist_ok=True)
                # copy2 会连权限和时间戳一起搬，受限环境下 utime/chmod
                # 会抛 Operation not permitted，副本写成了收据却没落盘
                shutil.copyfile(str(ctx.path), str(d / ctx.path.name))
                try:
                    shutil.copystat(str(ctx.path), str(d / ctx.path.name))
                except OSError:
                    pass
                (d / "restore.json").write_text(json.dumps(
                    {"root": str(ctx.path.parent), "moved": [],
                     "copies": [{"from": str(ctx.path), "to": str(d / ctx.path.name)}]},
                    ensure_ascii=False, indent=2), "utf-8")
                o["quarantine"] = str(d)
            except OSError as e:
                o["quarantine"] = "隔离副本没写成: " + str(e)


def safe_call(fn, *a, **kw):
    """给老命令套一层同样的边界：不把 traceback 甩给用户。"""
    try:
        return fn(*a, **kw)
    except KeyboardInterrupt:
        raise
    except SystemExit:
        raise
    except Exception as exc:
        sys.stderr.write("这个命令没跑完，原件没动: %s: %s\n" %
                         (type(exc).__name__, str(exc)[:300]))
        return 3


def write_result(ctx, o, data: bytes, suffix=".fixed"):
    """只有确认写成了才返回输出路径；写不了返回空，不假装成功。"""
    if ctx.dry_run:
        return ""
    dst = ctx.dest(suffix)
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        k = 1
        while dst.exists() and dst != ctx.path:
            dst = dst.with_name(dst.stem + "_" + str(k) + dst.suffix)
            k += 1
        if dst == ctx.path:
            return ""
        dst.write_bytes(data)
    except OSError as e:
        ctx.note("结果写不了: " + str(e))
        return ""
    o["outputs"].append(str(dst))
    o["bytes"] = len(data)
    o["sha256"] = sha(data)
    return str(dst)


def format_outcome(o) -> str:
    lines = ["%s  [%s / %s] -> %s" %
             (o.get("file", ""), o.get("kind", "?"),
              o.get("category", "?"), o["status"])]
    if o.get("reason"):
        lines.append("  " + o["reason"])
    if o.get("strategy"):
        lines.append("  策略: " + o["strategy"])
    for a in o.get("attempts", []):
        if a["status"] not in SUCCESS:
            lines.append("  退回: %s -> %s%s" %
                         (a["strategy"], a["status"],
                          "（" + a["reason"] + "）" if a["reason"] else ""))
    for out in o.get("outputs", []):
        lines.append("  输出: " + out)
    if o.get("report"):
        lines.append("  报告: " + o["report"])
    if o.get("quarantine"):
        lines.append("  隔离副本: " + o["quarantine"])
    for n in list(o.get("notes", [])) + ([o["note"]] if o.get("note") else []):
        lines.append("  注意: " + n)
    return "\n".join(lines)


def build_default():
    """把各类策略装进一条链，顺序即回退顺序。"""
    from . import strategies_archive, strategies_audio, strategies_image
    from . import strategies_video, strategies_generic
    p = Pipeline("mendkit-repair")
    for mod in (strategies_audio, strategies_video, strategies_archive,
                strategies_image, strategies_generic):
        p.register(*mod.STRATEGIES)
    return p
