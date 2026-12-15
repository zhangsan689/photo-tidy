#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""格式识别：容器、编码、类别分开看，不靠扩展名下结论。

只支持两三种格式的工具没人用，所以这里铺一张覆盖图片、音频、视频、
压缩包、文档的魔数表，再加一层「扩展名与真实内容是否一致」的核对。
任何一步读不了、认不出，都返回 unknown，不抛异常——认不出是正常结果，
不是错误，后面有回退链接着处理。
"""

from __future__ import annotations

import struct
from pathlib import Path

HEAD = 65536

# (kind, category, container, 判定函数需要的前缀, 允许的扩展名)
SIMPLE = [
    ("png", "image", "png", b"\x89PNG\r\n\x1a\n", {".png"}),
    ("gif", "image", "gif", b"GIF87a", {".gif"}),
    ("gif", "image", "gif", b"GIF89a", {".gif"}),
    ("bmp", "image", "bmp", b"BM", {".bmp"}),
    ("ico", "image", "ico", b"\x00\x00\x01\x00", {".ico"}),
    ("flac", "audio", "flac", b"fLaC", {".flac"}),
    ("ogg", "audio", "ogg", b"OggS", {".ogg", ".oga", ".opus", ".ogv", ".spx"}),
    ("7z", "archive", "7z", b"7z\xbc\xaf\x27\x1c", {".7z"}),
    ("rar", "archive", "rar", b"Rar!\x1a\x07\x00", {".rar"}),
    ("rar", "archive", "rar", b"Rar!\x1a\x07\x01\x00", {".rar", ".cbr"}),
    ("gz", "archive", "gzip", b"\x1f\x8b\x08", {".gz", ".tgz", ".svgz"}),
    ("bz2", "archive", "bzip2", b"BZh", {".bz2", ".tbz2"}),
    ("xz", "archive", "xz", b"\xfd7zXZ\x00", {".xz", ".txz"}),
    ("zst", "archive", "zstd", b"\x28\xb5\x2f\xfd", {".zst", ".zstd"}),
    ("pdf", "document", "pdf", b"%PDF", {".pdf"}),
    ("rtf", "document", "rtf", b"{\\rtf", {".rtf"}),
    ("sqlite", "document", "sqlite", b"SQLite format 3\x00", {".sqlite", ".db", ".sqlite3"}),
    ("flv", "video", "flv", b"FLV\x01", {".flv"}),
    ("mkv", "video", "ebml", b"\x1a\x45\xdf\xa3", {".mkv", ".webm", ".mka", ".mks"}),
    ("ps", "video", "mpeg-ps", b"\x00\x00\x01\xba", {".mpg", ".mpeg", ".vob", ".ps"}),
    ("asf", "media", "asf", b"\x30\x26\xb2\x75\x8e\x66\xcf\x11", {".wmv", ".wma", ".asf"}),
    ("wasm", "other", "wasm", b"\x00asm", {".wasm"}),
    ("class", "other", "class", b"\xca\xfe\xba\xbe", {".class"}),
    ("dex", "other", "dex", b"dex\n035\x00", {".dex"}),
]

FTYP_BRANDS = {
    b"isom": ("mp4", {".mp4"}), b"iso2": ("mp4", {".mp4"}),
    b"mp41": ("mp4", {".mp4"}), b"mp42": ("mp4", {".mp4"}),
    b"avc1": ("mp4", {".mp4", ".m4v"}),
    b"M4V ": ("m4v", {".m4v"}), b"M4A ": ("m4a", {".m4a"}),
    b"M4B ": ("m4a", {".m4b", ".m4a"}),
    b"qt  ": ("mov", {".mov"}),
    b"3gp4": ("3gp", {".3gp"}), b"3gp5": ("3gp", {".3gp"}),
    b"3g2a": ("3gp", {".3g2", ".3gp"}),
    b"heic": ("heic", {".heic", ".heif"}), b"heix": ("heic", {".heic"}),
    b"hevc": ("heic", {".heic", ".heif"}), b"mif1": ("heif", {".heif", ".heic"}),
    b"avif": ("avif", {".avif"}), b"avis": ("avif", {".avif"}),
    b"crx ": ("crx", {".crx"}),
}

CATEGORY = {
    "mp4": "video", "m4v": "video", "mov": "video", "3gp": "video",
    "mkv": "video", "webm": "video", "avi": "video", "flv": "video",
    "ts": "video", "ps": "video", "asf": "media", "wmv": "media",
    "heic": "image", "heif": "image", "avif": "image",
    "m4a": "audio", "aac": "audio", "mp3": "audio", "wav": "audio",
    "aiff": "audio", "flac": "audio", "ogg": "audio", "opus": "audio",
    "wma": "media", "ape": "audio",
    "jpg": "image", "png": "image", "gif": "image", "bmp": "image",
    "ico": "image", "webp": "image", "tif": "image", "qoi": "image",
    "zip": "archive", "gz": "archive", "bz2": "archive", "xz": "archive",
    "zst": "archive", "rar": "archive", "7z": "archive", "tar": "archive",
    "pdf": "document", "rtf": "document", "sqlite": "document",
}


# 不在 SIMPLE / FTYP_BRANDS 里的 kind，也得有正确扩展名，否则会把
# 明明写对的文件名报成「与真实格式不符」
EXTRA_EXT = {
    "wav": {".wav"}, "avi": {".avi"}, "webp": {".webp"},
    "qoi": {".qoi"}, "riff": {".wav", ".avi", ".webp"},
    "aiff": {".aiff", ".aif", ".aifc"},
    "jpg": {".jpg", ".jpeg", ".jpe"}, "zip": {".zip", ".docx", ".xlsx",
            ".pptx", ".apk", ".jar", ".epub", ".odt", ".ods", ".odp"},
    "mp3": {".mp3"}, "mp2": {".mp2", ".mp3"}, "mp1": {".mp1", ".mp3"},
    "aac": {".aac", ".adts"}, "ts": {".ts", ".m2ts", ".mts"},
    "tar": {".tar"}, "mpeg-video": {".m1v", ".m2v", ".mpg", ".mpeg"},
    "mpeg-ps": {".mpg", ".mpeg", ".vob", ".ps"},
    "crx": {".crx"}, "tif": {".tif", ".tiff"},
    "heif": {".heif", ".heic"}, "heic": {".heic", ".heif"},
    "m4a": {".m4a", ".m4b"}, "m4v": {".m4v", ".mp4"},
    "3gp": {".3gp", ".3g2"}, "mov": {".mov"}, "mp4": {".mp4"},
    "avif": {".avif"}, "mkv": {".mkv", ".webm", ".mka", ".mks"},
    "asf": {".asf", ".wmv", ".wma"}, "flv": {".flv"},
}


def _candidate_ext(kind, container):
    for n, cat, cont, sig, exts in SIMPLE:
        if n == kind:
            return exts
    for brand, (k, exts) in FTYP_BRANDS.items():
        if k == kind:
            return exts
    if kind in EXTRA_EXT:
        return EXTRA_EXT[kind]
    return {".zip"} if container == "zip" else set()


def _mpeg_sync(head: bytes):
    """MPEG 音频帧头：11 位同步 + 版本/层/保护位合法性。"""
    # 要读到 head[i+2]，上界必须留够 3 字节，短文件不能越界
    for i in range(0, min(len(head), 4096) - 3):
        if head[i] != 0xFF or (head[i + 1] & 0xE0) != 0xE0:
            continue
        ver = (head[i + 1] >> 3) & 3
        layer = (head[i + 1] >> 1) & 3
        br = (head[i + 2] >> 4) & 15
        sr = (head[i + 2] >> 2) & 3
        if ver == 1 or layer == 0 or br in (0, 15) or sr == 3:
            continue
        return "mp3" if layer == 1 else ("mp2" if layer == 2 else "mp1")
    return None


def _aac_adts(head: bytes):
    for i in range(0, min(len(head), 4096) - 2):
        if head[i] == 0xFF and (head[i + 1] & 0xF6) == 0xF0:
            return "aac"
    return None


def _probe_bytes(head: bytes, tail: bytes, size: int):
    r = {"kind": "unknown", "category": "other", "container": "",
         "codec": "", "confidence": "low", "notes": []}
    if not head:
        r["notes"].append("读不到文件头")
        return r

    if head.startswith(b"ID3") and len(head) >= 10:
        ver = head[3]
        sz = ((head[6] & 0x7F) << 21) | ((head[7] & 0x7F) << 14) | \
             ((head[8] & 0x7F) << 7) | (head[9] & 0x7F)
        r.update(kind="mp3", category="audio", container="id3v2",
                 codec="mpeg-audio", confidence="high",
                 notes=["ID3v2.%d 标签，约 %d 字节" % (ver, sz)])
        return r

    for kind, cat, cont, sig, exts in SIMPLE:
        if head.startswith(sig):
            r.update(kind=kind, category=cat, container=cont,
                     confidence="high")
            if kind == "mkv":
                r["notes"].append("EBML，需看 DocType 区分 mkv/webm")
            return r

    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        kind, _ = FTYP_BRANDS.get(brand, ("mp4", {".mp4"}))
        r.update(kind=kind, category=CATEGORY.get(kind, "video"),
                 container="iso-bmff", codec="", confidence="high",
                 notes=["ftyp brand=" + brand.decode("ascii", "replace")])
        return r

    if head.startswith(b"PK\x03\x04"):
        r.update(kind="zip", category="archive", container="zip",
                 confidence="high")
        return r
    if head.startswith(b"PK\x05\x06") or head.startswith(b"PK\x07\x08"):
        r.update(kind="zip", category="archive", container="zip",
                 confidence="medium", notes=["只有目录或数据描述符，正文可能已丢"])
        return r

    if head.startswith(b"\xff\xd8\xff"):
        r.update(kind="jpg", category="image", container="jpeg",
                 codec="jpeg", confidence="high")
        return r

    if head.startswith(b"RIFF") and len(head) >= 12:
        fourcc = head[8:12]
        table = {b"WAVE": ("wav", "audio", "riff", "pcm"),
                 b"AVI ": ("avi", "video", "riff", ""),
                 b"AVIX": ("avi", "video", "riff", ""),
                 b"WEBP": ("webp", "image", "riff", "webp"),
                 b"QLCM": ("qoi", "image", "riff", "qoi")}
        kind, cat, cont, codec = table.get(fourcc, ("riff", "media", "riff", ""))
        r.update(kind=kind, category=cat, container=cont, codec=codec,
                 confidence="high", notes=["RIFF fourcc=" + fourcc.decode("ascii", "replace")])
        return r

    if head.startswith(b"FORM") and len(head) >= 12 and head[8:12] in (b"AIFF", b"AIFC"):
        r.update(kind="aiff", category="audio", container="aiff",
                 confidence="high")
        return r

    if head.startswith(b"\x00\x00\x00\x18") or head.startswith(b"\x00\x00\x00\x20"):
        if b"ftyp" in head[:32]:
            r.update(kind="mp4", category="video", container="iso-bmff",
                     confidence="medium")
            return r

    if head.startswith(b"OggS"):
        r.update(kind="ogg", category="audio", container="ogg",
                 confidence="high")
        return r

    if head.startswith(b"\x47") and size >= 188 * 2:
        # TS 是 188 字节包，第二个包开头也应是 0x47
        if len(head) >= 189 and head[188] == 0x47:
            r.update(kind="ts", category="video", container="mpeg-ts",
                     codec="", confidence="medium", notes=["188 字节包同步"])
            return r

    if head.startswith(b"\x00\x00\x01\xb3") or head.startswith(b"\x00\x00\x01\x00"):
        r.update(kind="mpeg-video", category="video", container="mpeg-es",
                 confidence="medium")
        return r

    sync = _mpeg_sync(head)
    if sync:
        r.update(kind=sync, category="audio", container="mpeg-frames",
                 codec="mpeg-audio", confidence="medium",
                 notes=["没有 ID3v2，靠帧同步识别"])
        return r

    if _aac_adts(head):
        r.update(kind="aac", category="audio", container="adts",
                 codec="aac", confidence="medium")
        return r

    if len(head) >= 262 and head[257:262] == b"ustar":
        r.update(kind="tar", category="archive", container="tar",
                 confidence="high")
        return r

    if head.startswith(b"\x00\x00\x00\x0c") and b"JUNK" not in head[:16]:
        pass

    if tail and tail.rstrip(b"\x00").endswith(b"APETAGEX"):
        r["notes"].append("尾部有 APEv2 标签")
    if tail and len(tail) >= 128 and tail[-128:-125] == b"TAG":
        r["notes"].append("尾部有 ID3v1 标签")

    return r


def probe(path: Path) -> dict:
    """识别一个文件，永不抛异常。"""
    p = Path(path)
    r = {"path": str(p), "size": 0, "ext": p.suffix.lower(),
         "kind": "unknown", "category": "other", "container": "",
         "codec": "", "confidence": "low", "ext_ok": None, "notes": []}
    try:
        st = p.stat()
        r["size"] = st.st_size
        with p.open("rb") as f:
            head = f.read(HEAD)
            if st.st_size > HEAD:
                try:
                    f.seek(max(0, st.st_size - 4096))
                    tail = f.read(4096)
                except OSError:
                    tail = b""
            else:
                tail = head[-4096:]
    except OSError as e:
        r["notes"].append("读不了: " + str(e))
        return r
    r.update(_probe_bytes(head, tail, st.st_size))
    if r["kind"] != "unknown":
        allowed = _candidate_ext(r["kind"], r["container"])
        r["ext_ok"] = bool(allowed) and r["ext"] in allowed
        if r["ext"] and not r["ext_ok"] and allowed:
            r["notes"].append("扩展名 %s 与真实格式 %s 不符" % (r["ext"], r["kind"]))
    return r


def category_of(kind: str) -> str:
    if kind in CATEGORY:
        return CATEGORY[kind]
    for n, cat, cont, sig, exts in SIMPLE:
        if n == kind:
            return cat
    return "other"


def known_kinds() -> list[str]:
    out = {n for n, _, _, _, _ in SIMPLE}
    out |= {v[0] for v in FTYP_BRANDS.values()}
    out |= {"jpg", "zip", "wav", "avi", "webp", "aiff", "ts",
            "mp3", "mp2", "mp1", "aac", "mpeg-video", "qoi", "riff", "tar"}
    return sorted(out)
