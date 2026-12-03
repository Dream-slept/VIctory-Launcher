# coding: utf8
"""V1.9.11 keyboard-prompt RPF9 regression tests.

Synthetic RPF9 only: verifies the carving starts after the encrypted TOC and
that the GFX/input_icons probe sees export names beyond the first 112 bytes.
"""
from __future__ import annotations

import struct
import sys
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import game_key_prompts as gp  # noqa: E402


def rpf9_with_payload(payload: bytes, toc_end: int = 64) -> bytes:
    head = bytearray(64)
    head[:4] = b"9FPR"
    struct.pack_into("<I", head, 0x04, toc_end)
    data_start = (64 + toc_end + 15) & ~15
    body = bytearray(max(0, data_start - 64))
    return bytes(head) + bytes(body) + payload


class KeyPromptRpf9Test(unittest.TestCase):
    def test_data_area_starts_after_toc(self):
        payload = zlib.compress(b"not-a-resource")
        archive = rpf9_with_payload(payload)
        # The stream sits at 128, not at the encrypted TOC end (64).
        self.assertEqual(archive.find(payload), 128)
        with mock.patch.object(gp, "replace_button_glyphs",
                               side_effect=AssertionError("should not be called")):
            self.assertEqual(list(gp.replacements(archive, {})), [])

    def test_input_icons_export_past_112_bytes_is_detected(self):
        # GFX header + padding pushes the export name well past the old 112-byte
        # probe; a valid zlib stream is still carved and handed to the patcher.
        resource = (b"GFX" + b"\x00" * 220 + b"platform_xbsx.input_icons"
                    + b"\x00" * 64)
        payload = zlib.compress(resource, 9)
        archive = rpf9_with_payload(payload)
        meta = {"glyphs": 1, "available": 1, "missing_actions": []}
        with mock.patch.object(gp, "replace_button_glyphs",
                               return_value=(resource, meta)):
            patches = list(gp.replacements(archive, {}))
        self.assertEqual(len(patches), 1)
        self.assertTrue(patches[0][3])
        self.assertGreaterEqual(int(patches[0][4].get("glyphs") or 0), 1)


if __name__ == "__main__":
    unittest.main()
