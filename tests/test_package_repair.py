# coding: utf8
"""P2 回归：四 DLL 自动补齐、RPF 完整性、半套档案补齐。"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402
import ui_app  # noqa: E402


class PackageRepairTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="victory_p2_"))
        self.game = self.tmp / "game"
        self.game.mkdir()
        shutil.copy2(ROOT / "bin" / "victory.exe", self.game / core.GAME_EXE_NAME)
        for name in core.RPF_NAMES:
            p = self.game / name
            p.write_bytes(core.RPF_MAGIC + b"\x00" * 4096)
        self._old_min = core.RPF_MIN_BYTES
        core.RPF_MIN_BYTES = 1024

    def tearDown(self):
        core.RPF_MIN_BYTES = self._old_min
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_probe_ready_and_headers(self):
        info = core.probe_dir(self.game)
        self.assertTrue(info.exe)
        self.assertTrue(info.has_body)
        self.assertTrue(info.rpf_headers_ok)
        self.assertTrue(info.package_size_ok)
        self.assertTrue(info.ready)

    def test_bad_header_not_ready(self):
        (self.game / "data.rpf").write_bytes(b"BAD!" + b"\x00" * 4096)
        info = core.probe_dir(self.game)
        self.assertFalse(info.rpf_headers_ok)
        self.assertFalse(info.ready)
        self.assertIn("不是 9FPR", info.note)

    def test_ensure_dlls_copies_and_rechecks(self):
        info = core.probe_dir(self.game)
        res = core.ensure_game_dlls(self.game, info.exe)
        self.assertTrue(res["ok"], res)
        self.assertEqual(set(res["copied"]), set(core.PACKAGE_DLL_REQUIRED))
        for name in core.PACKAGE_DLL_REQUIRED:
            self.assertTrue((self.game / name).is_file(), name)
        # 第二次应全部跳过，不反复覆盖
        again = core.ensure_game_dlls(self.game, info.exe)
        self.assertTrue(again["ok"])
        self.assertEqual(again["copied"], [])

    def test_half_seed_profile_filled(self):
        saves = self.tmp / "data" / core.TITLE_IDS[0] / "saves"
        saves.mkdir(parents=True)
        (saves / "SettingsProfileSettings").write_bytes(b"real")
        # 真实档案：一个都不补
        self.assertFalse(ui_app.prepare_default_profile(self.tmp))
        (saves / "SettingsProfileSettings").unlink()
        (saves / "one_seed_file").write_bytes(b"partial")
        # 半套种子：补齐 zip 里缺的条目
        self.assertTrue(ui_app.prepare_default_profile(self.tmp))
        self.assertTrue(any(saves.iterdir()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
