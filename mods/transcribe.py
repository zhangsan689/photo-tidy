#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""语音识别：本机把音视频里的语音转成文字，缺后端就明说，不编。

方案对齐成熟工具的做法：先用 ffmpeg 统一抽成 16k 单声道 wav，再交给本机
转写后端（whisper / whisper-cpp / main / vosk-transcriber）。不联网、不调
云 API、不把音频发出去；没有 ffmpeg 或没装任何后端时每条标 skipped 并写清
原因，绝不返回一段看着像转写结果的假文字。

临时 wav 放在系统临时目录里用完即删。原件全程只读，--json 只额外写一份
结果清单。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BACKENDS = ("whisper", "whisper-cpp", "main", "vosk-transcriber")
AUDIO_EXT = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".wma",
             ".opus", ".aiff", ".aif", ".mp4", ".mov", ".mkv", ".avi",
             ".ts", ".flv", ".webm", ".3gp"}


def _find_backend(prefer=None):
    if prefer:
        return shutil.which(prefer)
    for b in BACKENDS:
        w = shutil.which(b)
        if w:
            return w
    return None


def _wav(ffmpeg, src, tmpdir):
    dst = Path(tmpdir) / (Path(src).stem + ".wav")
    r = subprocess.run(
        [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
         "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
         "-c:a", "pcm_s16le", "-y", str(dst)],
        capture_output=True, timeout=300)
    return dst if r.returncode == 0 and dst.is_file() else None


def _run(exe, wav, lang):
    name = Path(exe).name
    if name.startswith("whisper-cpp"):
        cmd = [exe, "-f", str(wav), "-nt", "-l", lang]
    elif name == "whisper":
        cmd = [exe, str(wav), "--language", lang, "--fp16", "False",
               "--output_format", "txt", "--output_dir", str(wav.parent)]
    elif name == "vosk-transcriber":
        cmd = [exe, "-i", str(wav)]
    else:  # whisper.cpp 的 main
        cmd = [exe, "-f", str(wav), "-nt"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        return "", "后端没跑完: " + str(e)[:120]
    txt = (r.stdout or b"").decode("utf-8", "replace").strip()
    if not txt and name == "whisper":
        p = wav.with_suffix(".txt")
        if p.is_file():
            txt = p.read_text("utf-8", "replace").strip()
    if not txt:
        return "", "后端跑完但没给出文字，不编"
    return txt[:4000], ""


def run_one(src, ffmpeg, exe, lang):
    o = {"file": str(src), "status": "skipped", "text": "", "backend": "",
         "notes": ""}
    if not Path(src).is_file():
        o["notes"] = "不是文件或不存在"
        return o
    if ffmpeg is None:
        o["notes"] = "本机没有 ffmpeg，抽不出音频，没做转写"
        return o
    if exe is None:
        o["notes"] = "没装本机转写后端（whisper/whisper-cpp/vosk），不联网、不编文字"
        return o
    o["backend"] = Path(exe).name
    try:
        with tempfile.TemporaryDirectory(prefix="mendkit-asr-") as td:
            wav = _wav(ffmpeg, src, td)
            if wav is None:
                o["notes"] = "ffmpeg 抽音频没成功，这轮不算"
                return o
            text, note = _run(exe, wav, lang)
            if note:
                o["notes"] = note
                return o
            o["status"] = "transcribed"
            o["text"] = text
    except Exception as e:
        o["notes"] = "这轮没跑完: " + str(e)[:150]
    return o


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="mendkit transcribe",
        description="本机语音转文字，缺后端明说，不联网不编")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--backend", default="", help="指定后端可执行名，默认自动找")
    p.add_argument("--language", default="zh", help="转写语言，默认 zh")
    p.add_argument("--json", type=Path, help="把结果写成 JSON")
    p.add_argument("--quiet", action="store_true", help="只打印汇总")
    a = p.parse_args(argv)
    ffmpeg = shutil.which("ffmpeg")
    exe = _find_backend(a.backend or None)
    if exe is None:
        print("说明: 没找到本机转写后端，全部条目会标 skipped，不会编文字")
    results = [run_one(f, ffmpeg, exe, a.language) for f in a.files]
    if not a.quiet:
        for o in results:
            if o["status"] == "transcribed":
                print("%s [%s]: %s" % (o["file"], o["backend"], o["text"][:300]))
            else:
                print("%s skipped：%s" % (o["file"], o["notes"]))
    st = {}
    for o in results:
        st[o["status"]] = st.get(o["status"], 0) + 1
    print("共 %d 个：%s" %
          (len(results), "，".join("%s %d" % (k, v) for k, v in sorted(st.items()))))
    print("原件全程只读，临时音频用完即删")
    if a.json:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf-8")
        print("结果清单: " + str(a.json))
    return 0


if __name__ == "__main__":
    sys.exit(main())
