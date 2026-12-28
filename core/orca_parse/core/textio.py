# -*- coding: utf-8 -*-
"""core.textio —— 文本编码的唯一事实来源（探测、解码、按编码检索）。

ORCA 输出常见三种编码：UTF-8（含 BOM）、Windows PowerShell 重定向产生的 UTF-16-LE（含或不含 BOM），
少数环境为 UTF-16-BE 或本地 ANSI 代码页。此前解析、查看、建模、嗅探各自实现探测逻辑且行为不一，
无 BOM 的 UTF-16 会被当成夹着 NUL 的 UTF-8 而静默解析失败；统一由本模块处理。
"""
from __future__ import annotations

from pathlib import Path
import re

JOB_MARKER_RE = re.compile(r"\${4,}\s*JOB NUMBER\s+(\d+)\s*\${2,}")

__all__ = ["detect_encoding", "decode_bytes", "read_text", "char_width", "encode_needle",
           "file_contains"]

_PROBE = 4096


def detect_encoding(head: bytes) -> tuple[str, str, str]:
    if head[:2] == b"\xff\xfe":
        return "utf-16-le", "utf-16-le", "utf-16"
    if head[:2] == b"\xfe\xff":
        return "utf-16-be", "utf-16-be", "utf-16"
    if head[:3] == b"\xef\xbb\xbf":
        return "utf-8-sig", "utf-8", "utf-8-sig"
    sample = head[:_PROBE]
    if len(sample) >= 4:
        odd_nul = sum(b == 0 for b in sample[1::2])
        even_nul = sum(b == 0 for b in sample[0::2])
        half = max(1, len(sample) // 2)
        if odd_nul >= half // 3 and odd_nul > even_nul:
            return "utf-16-le", "utf-16-le", "utf-16"
        if even_nul >= half // 3 and even_nul > odd_nul:
            return "utf-16-be", "utf-16-be", "utf-16"
    return "utf-8", "utf-8", "utf-8"


def decode_bytes(raw: bytes) -> tuple[str, str]:
    dec, _search, report = detect_encoding(raw[:_PROBE])
    if dec.startswith("utf-16"):
        body = raw[2:] if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw
        if len(body) % 2:
            body = body[:-1]
        return body.decode(dec, errors="replace"), report
    try:
        return raw.decode(dec), report
    except UnicodeDecodeError:
        pass
    for enc in ("gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def read_text(path: str | Path) -> tuple[str, str]:
    return decode_bytes(Path(path).read_bytes())


def char_width(encoding: str) -> int:
    return 2 if "16" in (encoding or "") else 1


def encode_needle(text: str, encoding: str) -> bytes:
    enc = {"utf-8-sig": "utf-8", "utf-16": "utf-16-le"}.get(encoding, encoding)
    return text.encode(enc, errors="ignore")


def file_contains(path: str | Path, needles: list[str] | tuple[str, ...], *,
                  max_bytes: int | None = None) -> bool:
    p = Path(path)
    with open(p, "rb") as fh:
        head = fh.read(_PROBE)
        fh.seek(0)
        raw = fh.read(max_bytes) if max_bytes else fh.read()
    _dec, search, _rep = detect_encoding(head)
    return any(encode_needle(n, search) in raw for n in needles)
