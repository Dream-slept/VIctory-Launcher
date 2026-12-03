# coding: utf8
"""按需读取远端 ZIP：只下需要的条目，不拉整包。

NVIDIA Streamline 官方 zip 约 263 MB，但启动器只需要 bin/x64 下 8 个 DLL
（解压后约 66 MB，压缩后约 35 MB）。这个模块通过 HTTP Range 读取 ZIP 的
中央目录，然后只请求目标条目所在的压缩数据段；镜像不支持 Range 时抛
RangeNotSupported，由调用方回退整包下载。

不依赖第三方库；只支持 ZIP32、store/deflate，这两种足够覆盖 Streamline 包。
"""
from __future__ import annotations

import binascii
import os
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional


class RemoteZipError(RuntimeError):
    pass


class RangeNotSupported(RemoteZipError):
    pass


@dataclass(frozen=True)
class Entry:
    name: str
    method: int
    crc32: int
    compressed_size: int
    uncompressed_size: int
    header_offset: int


class RemoteZip:
    """用 fetch(start, end) 读取远端 ZIP 的指定字节区间。"""

    def __init__(self, fetch: Callable[[int, int], bytes], total_size: int):
        self._fetch = fetch
        self.total_size = int(total_size or 0)
        self._entries: Optional[dict[str, Entry]] = None

    def entries(self) -> dict[str, Entry]:
        if self._entries is not None:
            return self._entries
        if self.total_size < 22:
            raise RemoteZipError("远端 ZIP 太小")
        tail_start = max(0, self.total_size - 65557)
        tail = self._fetch(tail_start, self.total_size - 1)
        pos = tail.rfind(b"PK\x05\x06")
        if pos < 0:
            raise RemoteZipError("找不到 ZIP 中央目录结尾")
        eocd = tail[pos:pos + 22]
        if len(eocd) != 22:
            raise RemoteZipError("ZIP 中央目录结尾不完整")
        (_, disk, cd_disk, n_disk, n_total, cd_size, cd_off,
         _) = struct.unpack("<4sHHHHIIH", eocd)
        if disk or cd_disk or n_disk != n_total:
            raise RemoteZipError("不支持分卷 ZIP")
        if n_total == 0xFFFF or cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
            raise RemoteZipError("不支持 ZIP64")
        cd = self._fetch(cd_off, cd_off + cd_size - 1)
        if len(cd) != cd_size:
            raise RemoteZipError("ZIP 中央目录长度不符")
        out: dict[str, Entry] = {}
        p = 0
        while p + 46 <= len(cd):
            if cd[p:p + 4] != b"PK\x01\x02":
                break
            (_, _, _, flag, method, _, _, crc, csize, usize,
             nlen, elen, clen, _, _, _, hdr_off) = struct.unpack(
                "<4sHHHHHHIIIHHHHHII", cd[p:p + 46])
            name = cd[p + 46:p + 46 + nlen].decode("utf-8", "replace")
            p += 46 + nlen + elen + clen
            if flag & 1:
                raise RemoteZipError("不支持加密 ZIP")
            out[name.replace("\\", "/")] = Entry(
                name=name.replace("\\", "/"), method=int(method),
                crc32=int(crc), compressed_size=int(csize),
                uncompressed_size=int(usize), header_offset=int(hdr_off))
        if not out:
            raise RemoteZipError("ZIP 中央目录为空")
        self._entries = out
        return out

    def _data_start(self, entry: Entry) -> int:
        hdr = self._fetch(entry.header_offset, entry.header_offset + 29)
        if len(hdr) != 30 or hdr[:4] != b"PK\x03\x04":
            raise RemoteZipError(f"条目本地头损坏：{entry.name}")
        (_, _, flag, method, _, _, _, _, _, nlen, elen) = struct.unpack(
            "<4sHHHHHIIIHH", hdr)
        if method != entry.method:
            raise RemoteZipError(f"条目压缩方式不一致：{entry.name}")
        if flag & 1:
            raise RemoteZipError("不支持加密条目")
        return entry.header_offset + 30 + int(nlen) + int(elen)

    def extract(self, entry: Entry, dest: Path, raw_cache: Path,
                progress: Optional[Callable[[int], None]] = None) -> None:
        """把 entry 解压到 dest，压缩数据缓存在 raw_cache，可断点续取。"""
        dest = Path(dest)
        raw_cache = Path(raw_cache)
        raw_cache.parent.mkdir(parents=True, exist_ok=True)
        have = raw_cache.stat().st_size if raw_cache.exists() else 0
        if have > entry.compressed_size:
            raw_cache.unlink(missing_ok=True)
            have = 0
        if have < entry.compressed_size:
            start = self._data_start(entry) + have
            end = start + (entry.compressed_size - have) - 1
            data = self._fetch(start, end)
            if len(data) != entry.compressed_size - have:
                raise RemoteZipError(f"条目数据长度不符：{entry.name}")
            with open(raw_cache, "ab") as f:
                f.write(data)
            if progress:
                progress(len(data))
        if raw_cache.stat().st_size != entry.compressed_size:
            raise RemoteZipError(f"条目缓存长度不符：{entry.name}")
        self._decompress(raw_cache, dest, entry)

    def _decompress(self, raw: Path, dest: Path, entry: Entry) -> None:
        tmp = dest.with_name(dest.name + ".tmp")
        crc = 0
        try:
            with open(raw, "rb") as src, open(tmp, "wb") as out:
                if entry.method == 0:
                    while True:
                        b = src.read(1 << 20)
                        if not b:
                            break
                        out.write(b)
                        crc = binascii.crc32(b, crc)
                elif entry.method == 8:
                    dec = zlib.decompressobj(-15)
                    while True:
                        b = src.read(1 << 20)
                        if not b:
                            break
                        out.write(dec.decompress(b))
                    out.write(dec.flush())
                    if not dec.eof:
                        raise RemoteZipError(f"deflate 数据不完整：{entry.name}")
                    # CRC 直接从解压后的文件算，避免再缓存一份。
                else:
                    raise RemoteZipError(
                        f"不支持的 ZIP 压缩方式 {entry.method}：{entry.name}")
            if entry.method != 0:
                crc = 0
                with open(tmp, "rb") as f:
                    while True:
                        b = f.read(1 << 20)
                        if not b:
                            break
                        crc = binascii.crc32(b, crc)
            if (crc & 0xFFFFFFFF) != entry.crc32:
                raise RemoteZipError(f"CRC 不符：{entry.name}")
            if tmp.stat().st_size != entry.uncompressed_size:
                raise RemoteZipError(f"解压长度不符：{entry.name}")
            os.replace(tmp, dest)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
