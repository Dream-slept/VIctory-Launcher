# coding: utf8
"""P6 回归：FSR 能力不虚报；缺 upscaler 不算可用；FSR3 FG 永远标不支持。"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import fg_support  # noqa: E402


class FsrTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="victory_p6_"))
        self.exe = self.tmp / "game_scarlett_master.exe"
        shutil.copy2(ROOT / "bin" / "victory.exe", self.exe)
        shutil.copy2(ROOT / "assets" / "game_dlls" / "amd_fidelityfx_loader_xbox.dll",
                     self.tmp / "amd_fidelityfx_loader_xbox.dll")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_loader_without_upscaler_not_usable(self):
        cap = fg_support.fsr_capability(self.exe, self.tmp, "quality")
        self.assertFalse(cap["usable"])
        self.assertFalse(cap["effective"])
        self.assertEqual(cap["level"], "warn")
        self.assertIn("upscaler", "；".join(cap["reasons"]))

    def test_with_upscaler_effective(self):
        (self.tmp / "amd_fidelityfx_upscaler_xbox.dll").write_bytes(b"MZ" + b"\0" * 512)
        cap = fg_support.fsr_capability(self.exe, self.tmp, "balanced")
        self.assertTrue(cap["usable"])
        self.assertTrue(cap["effective"])

    def test_fsr3_fg_never_claimed(self):
        cap = fg_support.fsr_capability(self.exe, self.tmp, "quality")
        self.assertFalse(cap["fg"]["supported"])
        self.assertIn("交换链", cap["fg"]["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
