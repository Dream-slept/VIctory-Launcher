# coding: utf8
"""V1.9.11 shader RPF9 carving regression tests.

Synthetic RPF9 only: a 64-byte header, an encrypted-looking TOC area, then
16-byte aligned zlib streams. No bytes from any game archive.
"""
from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import shader_source as ss  # noqa: E402


def dxbc(total: int = 0x20) -> bytes:
    data = bytearray(total)
    data[:4] = b"DXBC"
    struct.pack_into("<I", data, 0x18, total)
    struct.pack_into("<I", data, 0x1C, 0)
    return bytes(data)


def rpf9(toc_end: int = 64) -> bytes:
    head = bytearray(64)
    head[:4] = b"9FPR"
    struct.pack_into("<I", head, 0x04, toc_end)
    data_start = (64 + toc_end + 15) & ~15
    body = bytearray(max(0, data_start - 64))
    return bytes(head) + bytes(body)


def sgd5_record(container: bytes, name: str = "shader") -> bytes:
    """One shader record exactly as victory-game/sgd5.rs reads it.

    u8 name_len + name + NUL + u8 kind + u32 n + u32 SGD5
    + u32 n + u32 unpacked_size + raw deflate
    """
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    packed = c.compress(container) + c.flush()
    n = 12 + len(packed)
    return (bytes([len(name)]) + name.encode("ascii") + b"\0" + b"\x01" +
            struct.pack("<I", n) + b"\xE7\xDC\x0D\x00" +
            struct.pack("<I", n) + struct.pack("<I", len(container)) +
            packed)


class Rpf9CarveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="victory_rpf9_"))
        self.cache = self.tmp / "cache"
        self.cache.mkdir(parents=True)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_header_points_to_data_after_encrypted_toc(self):
        p = self.tmp / "shaders.rpf"
        p.write_bytes(rpf9() + zlib.compress(dxbc()))
        insp = ss.inspect_source(p)
        self.assertEqual(insp.header, "9FPR")
        self.assertEqual(insp.data_start, 128)
        self.assertEqual(insp.toc_end, 64)
        self.assertEqual(insp.raw_dxbc, 0)
        self.assertEqual(insp.zlib_streams, 1)
        self.assertGreaterEqual(insp.zlib_candidates, 1)

    def test_extracts_container_from_data_area(self):
        p = self.tmp / "shaders.rpf"
        p.write_bytes(rpf9() + zlib.compress(dxbc()))
        res = ss.prepare_source(p, self.cache)
        self.assertTrue(res["ok"])
        self.assertEqual(res["expected"], 1)
        rep = res["report"]
        self.assertEqual(rep["header"], "9FPR")
        self.assertEqual(rep["data_start"], 128)
        self.assertEqual(rep["toc_end"], 64)
        self.assertEqual(rep["zlib_blocks"], 1)
        self.assertTrue((self.cache / "preheat-source" / "source.json").is_file())
        report = json.loads((self.cache / "preheat-source" / "source.json").read_text(
            encoding="utf-8"))
        self.assertEqual(report["containers"], 1)

    def test_groups_consecutive_64k_chunks_into_one_shader(self):
        p = self.tmp / "shaders.rpf"
        container = dxbc(70_000)
        first = zlib.compress(container[:65_536])
        second = zlib.compress(container[65_536:])
        start = 128
        padding = bytearray(start - 64 - 64)
        body = bytes(padding) + first
        body += b"\0" * ((start + len(body) + 15 & ~15) - (start + len(body)))
        body += second
        p.write_bytes(rpf9() + body)
        res = ss.prepare_source(p, self.cache)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["expected"], 1)
        self.assertGreaterEqual(res["report"]["groups"], 1)
        self.assertEqual(res["report"]["zlib_blocks"], 2)

    def test_no_valid_streams_is_explicit_rpf_encrypted(self):
        p = self.tmp / "shaders.rpf"
        p.write_bytes(rpf9(4096))
        res = ss.prepare_source(p, self.cache)
        self.assertFalse(res["ok"])
        self.assertIn("rpf-encrypted-or-unsupported", res["error"])
        self.assertTrue(res["report"])
        self.assertEqual(res["report"]["header"], "9FPR")
        self.assertEqual(res["report"]["data_start"], 64 + 4096)

    def test_unknown_header_can_still_carve_zlib(self):
        p = self.tmp / "carrier.bin"
        p.write_bytes(b"carrier-header" + b"\0" * 2 + zlib.compress(dxbc()))
        # The stream must start on a 16-byte boundary.
        p.write_bytes(b"carrier-header" + b"\0" * 2 + zlib.compress(dxbc()))
        res = ss.prepare_source(p, self.cache)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["expected"], 1)

    def test_raw_dxbc_is_direct(self):
        p = self.tmp / "raw.bin"
        p.write_bytes(b"MZ" + dxbc())
        insp = ss.inspect_source(p)
        self.assertGreaterEqual(insp.raw_dxbc, 1)
        res = ss.prepare_source(p, self.cache)
        self.assertTrue(res["ok"])
        self.assertTrue(res["direct"])

    def test_real_gta_rpf_sgd5_records_are_extracted(self):
        # 真实 shaders.rpf 的 shader 不是 zlib 流，而是 SGD5 记录（raw deflate）。
        p = self.tmp / "shaders.rpf"
        p.write_bytes(rpf9() + sgd5_record(dxbc(0x80), "VS_BlitGenAmbCube") +
                      sgd5_record(dxbc(0x90), "PS_FullScreenTri"))
        insp = ss.inspect_source(p)
        self.assertEqual(insp.header, "9FPR")
        self.assertEqual(insp.sgd5_records, 2)
        self.assertEqual(insp.raw_sgd5, 0)     # 整包不是裸 SGD5，不能走直通
        res = ss.prepare_source(p, self.cache)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["expected"], 2)
        self.assertEqual(res["report"]["stage"], "sgd5")
        self.assertEqual(res["report"]["sgd5_unpacked"], 2)
        self.assertEqual(res["report"]["containers"], 2)
        report = json.loads((self.cache / "preheat-source" / "source.json").read_text(
            encoding="utf-8"))
        self.assertEqual(report["sgd5_records"], 2)
        self.assertEqual(report["containers"], 2)

    def test_sgd5_marker_inside_packed_data_does_not_mask_real_records(self):
        p = self.tmp / "shaders.rpf"
        # 一条记录 + 一条伪造 marker（n 不合法），真实记录仍要被数到并解出来。
        packed = sgd5_record(dxbc(0x80), "VS_Test")
        fake = b"\x00\x00\x00\x00SGD5\x00\x00\x00\x00\x00\x00\x00\x00"
        p.write_bytes(rpf9() + packed + fake)
        res = ss.prepare_source(p, self.cache)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["expected"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
