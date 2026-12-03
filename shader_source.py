#!/usr/bin/env python3
# coding: utf8
"""GTA6 shader source preparation for the native victory preheat.

Why this module exists
----------------------
victory translate <file> --warm all only warms containers that
victory can recognise at the top level of the supplied path: raw DXBC
containers and SGD5 records (apps/victory/src/shader.rs).  A compressed
shaders.rpf stores those containers inside 16-byte aligned zlib blocks, so
the scanner returns zero and the process still exits 0.  That is exactly the
reported "0 found, 0 cache" failure.

This module does not guess.  It:
  1. inspects the source (raw containers? compressed RPF? oversized?);
  2. for a compressed RPF, inflates blocks and extracts exact DXBC
     containers / SGD5 records;
  3. writes them into <512 MB carrier parts, so victory's 4 GiB MAX_FILE
     and "whole file in memory" limits cannot silently skip a large pack;
  4. deduplicates by SHA-256 and records every step in source.json.

It never writes into the game directory and never removes the source file.
"""
from __future__ import annotations

import hashlib
import json
import mmap
import os
import re
import shutil
import struct
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

RPF_MAGIC = b"9FPR"
DXBC_MAGIC = b"DXBC"
SGD5_MAGIC = b"SGD5"
SGD5_MARKER = struct.pack("<I", 0x000DDCE7)
MAX_DXBC_PARTS = 256
MAX_DXBC_SIZE = 64 * 1024 * 1024
MAX_SOURCE_PART = 512 * 1024 * 1024
MAX_INFLATE = 64 * 1024 * 1024
MAX_RESOURCE_INFLATE = 512 * 1024 * 1024
ZLIB_SECOND = (0x01, 0x5E, 0x9C, 0xDA)
RPF9_HEADER = 64
RPF9_CHUNK = 64 * 1024
SCAN_STEP = 16
SCAN_CHUNK = 8 * 1024 * 1024
INFLATE_READ = 256 * 1024

Progress = Optional[Callable[[int, int, str], None]]


def _log(progress: Progress, done: int, total: int, text: str) -> None:
    if progress is None:
        return
    try:
        progress(int(done), int(total), text)
    except Exception:
        pass


def _long_path(path: Path) -> str:
    """Windows long-path helper used by the rest of the launcher."""
    p = str(path)
    if os.name == "nt" and not p.startswith("\\\\?\\") and len(p) > 240:
        return "\\\\?\\" + p
    return p


@dataclass
class Inspection:
    path: str
    size: int
    header: str
    raw_dxbc: int
    raw_sgd5: int
    sgd5_records: int
    zlib_candidates: int
    large: bool
    data_start: int = 0
    toc_end: int = 0
    zlib_streams: int = 0
    scan_bytes: int = 0
    scan_mode: str = ""

    @property
    def has_raw(self) -> bool:
        return self.raw_dxbc > 0 or self.raw_sgd5 > 0

    @property
    def expected(self) -> int:
        if self.raw_dxbc:
            return self.raw_dxbc
        return self.sgd5_records or self.raw_sgd5
    @property
    def compressed(self) -> bool:
        return bool(not self.has_raw and (self.header == "9FPR" or self.zlib_streams > 0))


def _valid_dxbc(data: bytes) -> Optional[bytes]:
    """Return the exact container if the DXBC header is self-consistent."""
    if len(data) < 0x20 or data[:4] != DXBC_MAGIC:
        return None
    try:
        total = struct.unpack_from("<I", data, 0x18)[0]
        parts = struct.unpack_from("<I", data, 0x1C)[0]
    except struct.error:
        return None
    if total < 0x20 or total > len(data) or total > MAX_DXBC_SIZE \
            or parts > MAX_DXBC_PARTS:
        return None
    # Validate the part table; this rejects random "DXBC" bytes in archives.
    for i in range(parts):
        at = 0x20 + 4 * i
        if at + 4 > total:
            return None
        try:
            off = struct.unpack_from("<I", data, at)[0]
        except struct.error:
            return None
        if off + 8 > total:
            return None
        try:
            size = struct.unpack_from("<I", data, off + 4)[0]
        except struct.error:
            return None
        if off + 8 + size > total:
            return None
    return bytes(data[:total])


def _iter_dxbc(data) -> list[bytes]:
    """All exact DXBC containers embedded in data (bounded by header size)."""
    out: list[bytes] = []
    pos = 0
    while True:
        at = data.find(DXBC_MAGIC, pos)
        if at < 0:
            break
        # Need enough bytes for the fixed header.
        head = data[at:at + 0x20]
        container = _valid_dxbc(bytes(head)) if len(head) == 0x20 else None
        if container is None and len(head) >= 0x20:
            # _valid_dxbc needs the full body; validate with a bounded slice.
            try:
                total = struct.unpack_from("<I", data, at + 0x18)[0]
                if 0x20 <= total <= MAX_DXBC_SIZE and at + total <= len(data):
                    body = bytes(data[at:at + total])
                    container = _valid_dxbc(body)
            except Exception:
                container = None
        if container is not None:
            out.append(container)
            pos = at + max(1, len(container))
        else:
            pos = at + 4
    return out


def _count_sgd5_records(data) -> int:
    """Count the record marker; the format is documented in victory-game/sgd5.rs."""
    n = 0
    pos = 0
    while True:
        at = data.find(SGD5_MARKER, pos)
        if at < 0:
            return n
        n += 1
        pos = at + 4
        if n > 2_000_000:          # defensive bound, not a real pack size
            return n


def _sgd5_record_at(mm, at: int) -> Optional[bytes]:
    """Unpack one SGD5 record at its marker (raw deflate, not zlib)."""
    try:
        n = struct.unpack_from("<I", mm, at - 4)[0]
        n2 = struct.unpack_from("<I", mm, at + 4)[0]
        usize = struct.unpack_from("<I", mm, at + 8)[0]
    except Exception:
        return None
    if n < 12 or n2 != n or usize > MAX_RESOURCE_INFLATE:
        return None
    packed = mm[at + 12:at + n]
    if len(packed) != n - 12:
        return None
    try:
        d = zlib.decompressobj(-15)
        out = d.decompress(packed, int(usize) + 1)
        if not d.eof or len(out) != int(usize):
            return None
        return bytes(out)
    except zlib.error:
        return None


def _iter_sgd5_file(path: Path, start: int, size: int,
                    progress: Progress = None, cancel=None):
    """Yield (offset, unpacked) for SGD5 records inside an RPF9 data area."""
    try:
        with open(_long_path(Path(path)), "rb") as f:
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                pos = max(0, int(start))
                end = min(int(size), len(mm))
                found = 0
                while pos < end:
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError("cancelled")
                    at = mm.find(SGD5_MARKER, pos, end)
                    if at < 0:
                        break
                    data = _sgd5_record_at(mm, at)
                    if data is not None:
                        found += 1
                        yield at, data
                        if found % 500 == 0:
                            _log(progress, at, end,
                                 f"SGD5 记录解包：{found:,} 个，偏移 {at:,}")
                    pos = at + 4
    except InterruptedError:
        raise
    except Exception:
        return


def _count_sgd5_file(path: Path, start: int, size: int) -> int:
    n = 0
    try:
        with open(_long_path(Path(path)), "rb") as f:
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                pos = max(0, int(start))
                end = min(int(size), len(mm))
                while pos < end:
                    at = mm.find(SGD5_MARKER, pos, end)
                    if at < 0:
                        break
                    n += 1
                    pos = at + 4
    except Exception:
        return n
    return n



def _read_at(f, off: int, length: int) -> bytes:
    try:
        f.seek(int(off))
        return f.read(int(length))
    except Exception:
        return b""


def _iter_magic_offsets(path: Path, magic: bytes, start: int = 0,
                        end: Optional[int] = None):
    """Yield absolute offsets of magic in a streaming file, with overlap."""
    if not magic:
        return
    size = Path(path).stat().st_size
    end = size if end is None else min(size, int(end))
    with open(_long_path(Path(path)), "rb") as f:
        base = max(0, int(start))
        while base < end:
            f.seek(base)
            buf = f.read(min(SCAN_CHUNK, end - base))
            if not buf:
                break
            rel = 0
            while True:
                at = buf.find(magic, rel)
                if at < 0:
                    break
                yield base + at
                rel = at + max(1, len(magic))
            next_base = base + max(1, len(buf) - (len(magic) - 1))
            if next_base <= base:
                break
            base = next_base


def _rpf9_info(path: Path, size: int) -> tuple[str, int, int, str]:
    """Return (header, data_start, toc_end, error) for a 64-byte RPF9 header."""
    try:
        with open(_long_path(path), "rb") as f:
            head = f.read(RPF9_HEADER)
    except Exception as e:
        return "read-error", 0, 0, f"{type(e).__name__}: {e}"
    if len(head) < 4:
        return "unknown", 0, 0, "文件小于 4 字节"
    if head[:4] != RPF_MAGIC:
        if head[:4] == DXBC_MAGIC:
            return "DXBC", 0, 0, ""
        if head[:4] == SGD5_MAGIC:
            return "SGD5", 0, 0, ""
        return "unknown", 0, 0, ""
    if len(head) < RPF9_HEADER:
        return "9FPR-truncated", 0, 0, "RPF9 头不足 64 字节"
    try:
        toc_end = int(struct.unpack_from("<I", head, 0x04)[0])
    except Exception:
        return "9FPR-truncated", 0, 0, "RPF9 toc_end 读取失败"
    data_start = (RPF9_HEADER + toc_end + 15) & ~15
    if data_start > size:
        return "9FPR-truncated", data_start, toc_end, \
            f"RPF9 TOC 越过文件末尾（{data_start:,} > {size:,}）"
    return "9FPR", data_start, toc_end, ""


def _count_raw_dxbc_file(path: Path, size: int) -> int:
    """Count top-level DXBC headers without reading every full container."""
    count = 0
    try:
        with open(_long_path(path), "rb") as f:
            for at in _iter_magic_offsets(path, DXBC_MAGIC, 0, size):
                if at + 0x20 > size:
                    continue
                head = _read_at(f, at, 0x20)
                if len(head) < 0x20:
                    continue
                try:
                    total = int(struct.unpack_from("<I", head, 0x18)[0])
                    parts = int(struct.unpack_from("<I", head, 0x1C)[0])
                except Exception:
                    continue
                if 0x20 <= total <= MAX_DXBC_SIZE and parts <= MAX_DXBC_PARTS \
                        and at + total <= size:
                    count += 1
    except Exception:
        pass
    return count


def _count_marker_file(path: Path, size: int, marker: bytes) -> int:
    n = 0
    try:
        for _ in _iter_magic_offsets(path, marker, 0, size):
            n += 1
            if n > 2_000_000:
                break
    except Exception:
        pass
    return n


def _zlib_header_ok(a: int, b: int) -> bool:
    return (a == 0x78 and b in ZLIB_SECOND and ((a << 8) | b) % 31 == 0)


def _inflate_file(f, pos: int, max_out: int = MAX_INFLATE) -> Optional[tuple[bytes, int]]:
    """Inflate one zlib stream from the current open file at pos.

    Reads only enough compressed bytes to finish the stream, so a scan of a
    multi-GB archive does not hold the whole file in memory. Returns
    (decompressed_bytes, compressed_length) or None.
    """
    try:
        f.seek(int(pos))
    except Exception:
        return None
    d = zlib.decompressobj()
    out = bytearray()
    read_total = 0
    chunk_size = 64 * 1024
    try:
        while len(out) < max_out:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            read_total += len(chunk)
            piece = d.decompress(chunk, max_out - len(out))
            if piece:
                out.extend(piece)
            if d.eof:
                break
            chunk_size = min(4 * 1024 * 1024, chunk_size * 2)
        if not d.eof or not out:
            return None
        consumed = read_total - len(d.unused_data)
        if consumed <= 0:
            return None
        return bytes(out), consumed
    except zlib.error:
        return None
    except Exception:
        return None


def _iter_zlib_file(path: Path, start: int, size: int, stats: dict,
                    progress: Progress = None, cancel=None):
    """Scan 16-byte aligned zlib streams in [start,size); yield
    (offset, data, compressed_length, uncompressed_length).

    RPF9's TOC is AES-CBC encrypted, so its data area is carved exactly like
    RageForge's Rpf9Carver: skip the TOC, walk data in 16-byte steps, and only
    keep streams whose zlib checksum validates. This catches blocks that are
    not in the first/last 16 MiB and blocks that are not 64 KiB-aligned.
    """
    end = int(size)
    pos = (int(start) + 15) & ~15
    last_report = pos
    with open(_long_path(path), "rb") as f:
        while pos < end:
            if cancel is not None and cancel.is_set():
                raise InterruptedError("cancelled")
            try:
                f.seek(pos)
                buf = f.read(min(SCAN_CHUNK, end - pos))
            except Exception:
                break
            if len(buf) < 2:
                break
            found = False
            rel = 0
            limit = len(buf) - 1
            while rel < limit:
                if _zlib_header_ok(buf[rel], buf[rel + 1]):
                    stats["candidates"] = int(stats.get("candidates", 0)) + 1
                    got = _inflate_file(f, pos + rel)
                    if got is not None:
                        data, consumed = got
                        stats["streams"] = int(stats.get("streams", 0)) + 1
                        yield pos + rel, data, consumed, len(data)
                        pos = (pos + rel + consumed + 15) & ~15
                        found = True
                        break
                rel += SCAN_STEP
            if found:
                if pos - last_report >= (8 << 20):
                    _log(progress, pos, max(1, end), f"RPF9 雕刻：已扫描 {pos:,} / {end:,}")
                    last_report = pos
                continue
            pos += max(1, len(buf) - (len(buf) % SCAN_STEP))
            if pos - last_report >= (8 << 20):
                _log(progress, pos, max(1, end), f"RPF9 雕刻：已扫描 {pos:,} / {end:,}")
                last_report = pos
    stats["scanned"] = max(0, end - ((int(start) + 15) & ~15))


def _iter_grouped_zlib(path: Path, start: int, size: int, stats: dict,
                       progress: Progress = None, cancel=None):
    """Join consecutive 64 KiB zlib chunks into one logical resource."""
    current = bytearray()
    current_start = 0
    next_offset = -1
    last_usize = 0
    for offset, data, consumed, usize in _iter_zlib_file(
            path, start, size, stats, progress, cancel):
        if cancel is not None and cancel.is_set():
            raise InterruptedError("cancelled")
        aligned_end = (offset + consumed + 15) & ~15
        if current and offset == next_offset and last_usize == RPF9_CHUNK \
                and len(current) + len(data) <= MAX_RESOURCE_INFLATE:
            current.extend(data)
            next_offset = aligned_end
            last_usize = usize
            continue
        if current:
            yield current_start, bytes(current)
        current = bytearray(data)
        current_start = offset
        next_offset = aligned_end
        last_usize = usize
    if current:
        yield current_start, bytes(current)


def _iter_raw_dxbc_file(path: Path, size: int):
    """Yield exact top-level DXBC containers from a large file."""
    try:
        with open(_long_path(path), "rb") as f:
            for at in _iter_magic_offsets(path, DXBC_MAGIC, 0, size):
                head = _read_at(f, at, 0x20)
                if len(head) < 0x20:
                    continue
                try:
                    total = int(struct.unpack_from("<I", head, 0x18)[0])
                    parts = int(struct.unpack_from("<I", head, 0x1C)[0])
                except Exception:
                    continue
                if not (0x20 <= total <= MAX_DXBC_SIZE and parts <= MAX_DXBC_PARTS):
                    continue
                if at + total > size:
                    continue
                body = _read_at(f, at, total)
                c = _valid_dxbc(body)
                if c is not None:
                    yield c
    except Exception:
        return


def inspect_source(path: str | Path, progress: Progress = None) -> Inspection:
    """Read-only inspection, including the real RPF9 data-area carve.

    RPF9's TOC is AES-CBC encrypted. The only dependable way to find shader
    resources is to start at align16(64 + toc_end), walk the data area in
    16-byte steps, and validate every zlib stream with its checksum. The old
    implementation only sampled the first/last 16 MiB and required 16-byte
    zlib headers there; on a large GTA6 shaders.rpf that reported 0 even when
    the data contained thousands of valid streams.
    """
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError as e:
        return Inspection(str(p), 0, f"stat-error:{e}", 0, 0, 0, 0, False)

    header, data_start, toc_end, hdr_error = _rpf9_info(p, size)
    if header in ("read-error", "stat-error"):
        return Inspection(str(p), size, header, 0, 0, 0, 0, False,
                          data_start, toc_end, 0, 0, "header-error")

    raw_dxbc = _count_raw_dxbc_file(p, size) if size else 0
    raw_sgd5 = sgd5_records = 0
    if size:
        try:
            with open(_long_path(p), "rb") as f:
                head = f.read(8)
            if head[:4] == SGD5_MAGIC:
                raw_sgd5 = 1
                sgd5_records = _count_marker_file(p, size, SGD5_MARKER)
        except Exception:
            pass

    scan_start = data_start if header == "9FPR" else 0
    stats = {"candidates": 0, "streams": 0, "scanned": 0}
    # GTA6 的 shaders.rpf 里外层是 SGD5（记录用 raw deflate），不是 zlib；
    # 旧扫描只找 zlib，会报“有 4,205 个流但没有 DXBC”。先按 SGD5 marker
    # 数记录，实际解包在 prepare_source 里做。
    if header == "9FPR" and size > scan_start:
        sgd5_records = _count_sgd5_file(p, scan_start, size)
    if size > scan_start + 1 and not (raw_dxbc or raw_sgd5):
        try:
            for _ in _iter_zlib_file(p, scan_start, size, stats, progress):
                # Inspection only needs the counts; extraction is separate.
                pass
        except InterruptedError:
            pass
        except Exception as e:
            _log(progress, 0, max(1, size), f"源预检扫描失败：{type(e).__name__}: {e}")

    scan_mode = "rpf9-data" if header == "9FPR" else "whole-file"
    large = size > 4 * 1024 * 1024 * 1024
    if hdr_error and header == "9FPR-truncated":
        _log(progress, 0, max(1, size), f"RPF9 头异常：{hdr_error}")
    return Inspection(str(p), size, header, raw_dxbc, raw_sgd5,
                      sgd5_records, int(stats.get("candidates", 0)), large,
                      data_start, toc_end, int(stats.get("streams", 0)),
                      int(stats.get("scanned", 0)), scan_mode)


def _inflate(mm, pos: int) -> Optional[tuple[bytes, int]]:
    """Inflate one zlib stream at pos; return (data, compressed_length)."""
    d = zlib.decompressobj()
    out = bytearray()
    off = pos
    end = min(len(mm), pos + MAX_INFLATE)
    try:
        while off < end and not d.eof and len(out) < MAX_INFLATE:
            chunk = mm[off:min(off + 262144, end)]
            if not chunk:
                break
            out.extend(d.decompress(chunk, MAX_INFLATE - len(out)))
            off += len(chunk)
        if not d.eof:
            return None
        consumed = (off - pos) - len(d.unused_data)
        return bytes(out), max(1, consumed)
    except zlib.error:
        return None
    except Exception:
        return None


class CarrierWriter:
    """Append exact containers to <512 MB parts, with dedupe in the caller."""

    def __init__(self, out_dir: Path, max_part: int = MAX_SOURCE_PART):
        self.out_dir = Path(out_dir)
        self.max_part = int(max_part)
        self.parts: list[Path] = []
        self.current = None
        self.current_size = 0
        self.total = 0

    def _open_new(self) -> None:
        self.close_current()
        name = f"part-{len(self.parts):03d}.bin"
        self.current = (self.out_dir / name).open("wb")
        self.parts.append(self.out_dir / name)
        self.current_size = 0

    def append(self, data: bytes) -> None:
        if not data:
            return
        if self.current is None or self.current_size + len(data) + 16 > self.max_part:
            self._open_new()
        self.current.write(data)
        self.current.write(b"\0" * 16)
        self.current_size += len(data) + 16
        self.total += 1

    def close_current(self) -> None:
        if self.current is not None:
            try:
                self.current.close()
            except Exception:
                pass
            self.current = None
            self.current_size = 0

    def close(self) -> None:
        self.close_current()


def _write_json(path: Path, data: dict) -> None:
    try:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    except Exception:
        pass


def _clean_partial(out_dir: Path) -> None:
    try:
        for child in out_dir.iterdir():
            if child.is_file() and child.name.startswith("part-"):
                child.unlink(missing_ok=True)
    except Exception:
        pass


def _base_report(insp: Inspection, stage: str, error: str = "",
                 extra: Optional[dict] = None) -> dict:
    report = {
        "source": insp.path, "size": insp.size, "header": insp.header,
        "raw_dxbc": insp.raw_dxbc, "raw_sgd5": insp.raw_sgd5,
        "sgd5_records": insp.sgd5_records,
        "zlib_candidates": insp.zlib_candidates,
        "zlib_streams": insp.zlib_streams, "data_start": insp.data_start,
        "toc_end": insp.toc_end, "scan_bytes": insp.scan_bytes,
        "scan_mode": insp.scan_mode, "stage": stage, "error": error,
    }
    if extra:
        report.update(extra)
    return report


def _failure(insp: Inspection, stage: str, error: str,
             out_dir: Optional[Path] = None, extra: Optional[dict] = None) -> dict:
    report = _base_report(insp, stage, error, extra)
    if out_dir is not None:
        _write_json(out_dir / "source.json", report)
    return {"ok": False, "direct": False, "source": "", "expected": 0,
            "parts": [], "report": report, "error": error}


def prepare_source(path: str | Path, cache_dir: str | Path,
                   progress: Progress = None,
                   cancel=None,
                   max_part: int = MAX_SOURCE_PART,
                   force: bool = False) -> dict:
    """Return a source usable by victory shaders/translate --warm.

    Shape: {"ok": True, "direct": bool, "source": str, "expected": int,
            "report": {...}, "parts": [...], "error": ""}
    """
    p = Path(path)
    cache = Path(cache_dir)
    insp = inspect_source(p, progress)
    _log(progress, 0, max(1, insp.size),
         f"源预检：{insp.header}，{human_size(insp.size)}，顶层 DXBC "
         f"{insp.raw_dxbc:,}，SGD5 记录 {insp.sgd5_records:,}，"
         f"zlib 候选 {insp.zlib_candidates:,}，有效流 {insp.zlib_streams:,}")

    if not insp.size:
        return _failure(insp, "stat", f"shaders.rpf 不存在或为空：{p}")

    out_dir = cache / "preheat-source"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        return _failure(insp, "cache",
                        f"预热临时目录不可写：{out_dir}（{e}）")

    if insp.header == "9FPR-truncated":
        return _failure(
            insp, "header",
            "rpf9-truncated-toc：RPF9 头或 TOC 长度越界，无法定位数据区；"
            "请确认 shaders.rpf 完整、不是半截文件。", out_dir)

    if insp.header not in ("9FPR", "SGD5", "DXBC") and not insp.has_raw \
            and insp.zlib_streams <= 0:
        return _failure(
            insp, "header",
            f"unknown-header-no-shader-containers：无法识别的 shader 源"
            f"（header={insp.header}）：{p}；没有顶层 DXBC/SGD5，"
            "也没有能通过 zlib 校验的数据流。", out_dir)

    # A small uncompressed source can go straight to victory; no carrier.
    if insp.has_raw and not insp.large:
        report = _base_report(insp, "direct")
        _write_json(out_dir / "source.json", report)
        return {"ok": True, "direct": True, "source": str(p),
                "expected": max(1, insp.expected), "parts": [],
                "report": report, "error": ""}

    # Compressed RPF or a >4 GiB file: extract into parts.
    report_path = out_dir / "source.json"
    try:
        old = json.loads(report_path.read_text(encoding="utf-8"))
    except Exception:
        old = {}
    same = (not force and old.get("source") == str(p)
            and int(old.get("size", -1)) == insp.size
            and old.get("parts")
            and int(old.get("containers", 0) or 0) > 0
            and all((out_dir / Path(x).name).is_file() for x in old.get("parts", [])))
    if same:
        parts = [out_dir / Path(x).name for x in old.get("parts", [])]
        expected = int(old.get("containers", 0) or 0)
        _log(progress, 0, max(1, insp.size),
             f"复用已解包的 shader 源：{expected:,} 个容器，{len(parts)} 个分片")
        return {"ok": True, "direct": False, "source": str(out_dir),
                "expected": expected, "parts": [str(x) for x in parts],
                "report": old, "error": ""}

    _clean_partial(out_dir)

    writer = CarrierWriter(out_dir, max_part=max_part)
    seen: set[str] = set()
    containers = 0
    skipped = 0
    blocks = 0
    groups = 0
    sgd5_unpacked = 0
    sgd5_records = int(getattr(insp, "sgd5_records", 0) or 0)
    stats = {"candidates": 0, "streams": 0, "scanned": 0}
    started = time.time()

    def add(data: bytes) -> None:
        nonlocal containers
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            return
        seen.add(digest)
        writer.append(data)
        containers += 1

    def process(resource: bytes) -> None:
        nonlocal skipped
        if not resource:
            skipped += 1
            return
        if resource[:4] == SGD5_MAGIC:
            # Keep a whole record pack; victory's sources() understands it.
            if _count_sgd5_records(resource):
                add(resource)
            else:
                skipped += 1
            return
        found = _iter_dxbc(resource)
        if found:
            for c in found:
                add(c)
        else:
            skipped += 1

    try:
        # GTA6 shaders.rpf：数据区是 SGD5 记录（raw deflate），不是 zlib。
        # 先按 marker 解包；每个记录本身就是一个 DXBC 容器。这样源预检能
        # 从“4,205 个 zlib 流、0 个容器”变成真实记录数（实测 26,503）。
        if insp.header == "9FPR" and sgd5_records > 0:
            for at, resource in _iter_sgd5_file(
                    p, insp.data_start, insp.size, progress, cancel):
                if cancel is not None and cancel.is_set():
                    raise InterruptedError("cancelled")
                sgd5_unpacked += 1
                groups += 1
                process(resource)
                if sgd5_unpacked % 1000 == 0:
                    _log(progress, at, max(1, insp.size),
                         f"SGD5 解包：{sgd5_unpacked:,}/{sgd5_records:,} 条记录，"
                         f"{containers:,} 个容器")
            writer.close()
            if containers > 0:
                report = _base_report(insp, "sgd5")
                report.update({
                    "sgd5_records": sgd5_records,
                    "sgd5_unpacked": sgd5_unpacked,
                    "groups": groups, "containers": containers,
                    "skipped": skipped,
                    "parts": [str(x.name) for x in writer.parts],
                    "bytes": sum(x.stat().st_size for x in writer.parts),
                    "seconds": round(time.time() - started, 1),
                })
                _write_json(report_path, report)
                _log(progress, insp.size, insp.size,
                     f"SGD5 源解包完成：{sgd5_unpacked:,}/{sgd5_records:,} 条记录 → "
                     f"{containers:,} 个容器，{len(writer.parts)} 个分片")
                return {"ok": True, "direct": False, "source": str(out_dir),
                        "expected": containers, "parts": [str(x) for x in writer.parts],
                        "report": report, "error": ""}
            # 记录存在但都不是 DXBC：继续尝试 zlib 数据区，不能直接断言失败。
            writer = CarrierWriter(out_dir, max_part=max_part)
            groups = 0

        if insp.has_raw:
            if insp.raw_sgd5 and insp.header == "SGD5":
                # Large raw SGD5 packs are not carriers; do not pretend.
                raise RuntimeError(
                    "sgd5-large-unsupported：SGD5 整包超过 4 GiB，"
                    "当前提取器不能安全拆分；请换未压缩的 shaders 源。")
            for c in _iter_raw_dxbc_file(p, insp.size):
                if cancel is not None and cancel.is_set():
                    raise InterruptedError("cancelled")
                add(c)
            _log(progress, insp.size, insp.size,
                 f"大文件顶层容器已提取：{containers:,} 个")
        else:
            scan_start = insp.data_start if insp.header == "9FPR" else 0
            for _offset, resource in _iter_grouped_zlib(
                    p, scan_start, insp.size, stats, progress, cancel):
                if cancel is not None and cancel.is_set():
                    raise InterruptedError("cancelled")
                groups += 1
                process(resource)
                if groups % 200 == 0:
                    _log(progress, min(insp.size, _offset), max(1, insp.size),
                         f"RPF9 解包：{stats.get('streams', 0):,} 个 zlib 块，"
                         f"{groups:,} 组，{containers:,} 个容器")
        writer.close()
    except InterruptedError:
        writer.close()
        _clean_partial(out_dir)
        return _failure(insp, "extract", "已取消 shader 源解包", out_dir,
                        {"zlib_blocks": int(stats.get("streams", 0))})
    except Exception as e:
        writer.close()
        _clean_partial(out_dir)
        return _failure(insp, "extract",
                        f"shader 源解包失败：{type(e).__name__}：{e}", out_dir,
                        {"zlib_blocks": int(stats.get("streams", 0))})

    blocks = int(stats.get("streams", 0))
    if containers <= 0:
        _clean_partial(out_dir)
        if insp.header == "9FPR":
            if blocks <= 0:
                error = ("rpf-encrypted-or-unsupported：RPF9 的 TOC 按 AES-CBC "
                         "加密，数据区也没有通过校验的 zlib 流；当前没有可用密钥，"
                         "不能假装预热成功。诊断已记录 data_start/toc_end。")
            else:
                error = ("rpf9-streams-no-shader-containers：数据区有 "
                         f"{blocks:,} 个 zlib 流，但没有解析出 DXBC/SGD5；"
                         "可能是资源被再次加密，或该 rpf 不是 shader 包。")
        else:
            error = ("unknown-header-no-shader-containers：没有找到可识别的 "
                     "DXBC/SGD5 容器，当前 victory 不能预热该源。")
        return _failure(insp, "carve", error, out_dir,
                        {"zlib_blocks": blocks, "groups": groups,
                         "containers": 0, "skipped": skipped})

    report = _base_report(insp, "carve")
    report.update({
        "zlib_blocks": blocks, "groups": groups,
        "containers": containers, "skipped": skipped,
        "parts": [str(x.name) for x in writer.parts],
        "bytes": sum(x.stat().st_size for x in writer.parts),
        "seconds": round(time.time() - started, 1),
    })
    _write_json(report_path, report)
    _log(progress, insp.size, insp.size,
         f"shader 源解包完成：{blocks:,} 个 zlib 块 → {groups:,} 组 → "
         f"{containers:,} 个容器，{len(writer.parts)} 个分片")
    return {"ok": True, "direct": False, "source": str(out_dir),
            "expected": containers, "parts": [str(x) for x in writer.parts],
            "report": report, "error": ""}


def cleanup_source(cache_dir: str | Path) -> None:
    """Delete the large carriers, keep source.json for diagnostics."""
    out_dir = Path(cache_dir) / "preheat-source"
    try:
        for child in out_dir.iterdir():
            if child.is_file() and child.name.startswith("part-"):
                child.unlink(missing_ok=True)
    except Exception:
        pass


def human_size(n: int) -> str:
    try:
        n = float(n)
    except Exception:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return "?"
