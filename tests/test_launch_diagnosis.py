# coding: utf8
"""P4 回归：01/03/05 逐项体检能指出具体硬伤，而不是只给泛化建议。"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


class DiagnosisTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="victory_p4_"))
        self.game = self.tmp / "game"
        self.game.mkdir()
        shutil.copy2(ROOT / "bin" / "victory.exe", self.game / core.GAME_EXE_NAME)
        (self.game / "data.rpf").write_bytes(core.RPF_MAGIC + b"\0" * 4096)
        self.info = core.probe_dir(self.game)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_exit3_reports_path_and_package(self):
        rep = core.diagnose_launch_failure(3, self.info, self.tmp)
        codes = {c["code"] for c in rep["causes"]}
        self.assertIn("rpf_size", codes)
        self.assertIn("toml_missing", codes)
        self.assertFalse(rep["ok"])

    def test_exit1_config_missing_is_fatal(self):
        rep = core.diagnose_launch_failure(1, self.info, self.tmp)
        self.assertIn("toml_missing", {c["code"] for c in rep["causes"]})
        self.assertIn("硬伤", rep["title"] or "")

    def test_exit5_writable_probe(self):
        rep = core.diagnose_launch_failure(5, self.info, self.tmp)
        self.assertTrue(rep["causes"])
        # 临时目录通常可写，不应误报 cache/data 只读
        self.assertNotIn("cache_readonly", {c["code"] for c in rep["causes"]})

    def test_classify_contains_actionable_text(self):
        txt = core.classify_exit_code(3)["advice"]
        self.assertIn("8.3", txt)
        txt5 = core.classify_exit_code(5)["advice"]
        self.assertIn("硬链接", txt5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
