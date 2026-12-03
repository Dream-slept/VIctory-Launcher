# coding: utf8
"""P7 回归：父子目录自动下钻、exe/本体分层、压缩包后缀识别。"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


def _exe(path: Path):
    shutil.copy2(ROOT / "bin" / "victory.exe", path / core.GAME_EXE_NAME)


def _rpf(path: Path, name="levels.rpf"):
    (path / name).write_bytes(b"9FPR" + b"\0" * 2048)


class AutoDescendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="victory_p7_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parent_empty_child_full_adopts_child(self):
        outer = self.tmp / "GTA6"
        inner = outer / "game"
        outer.mkdir()
        inner.mkdir()
        _exe(inner)
        _rpf(inner)
        info = core.probe_dir(outer)
        self.assertEqual(Path(info.dir), inner)
        self.assertTrue(info.has_body)
        self.assertEqual(Path(info.exe), inner / core.GAME_EXE_NAME)
        self.assertIn("自动下钻", info.note)

    def test_parent_exe_child_body_keep_parent_exe(self):
        outer = self.tmp / "GTA6"
        inner = outer / "game"
        outer.mkdir()
        inner.mkdir()
        _exe(outer)
        _rpf(inner)
        info = core.probe_dir(outer)
        self.assertEqual(Path(info.dir), inner)
        self.assertEqual(Path(info.exe), outer / core.GAME_EXE_NAME)
        self.assertTrue(info.exe_misplaced)
        self.assertTrue(info.has_body)

    def test_archive_suffixes(self):
        d = self.tmp / "pkg"
        d.mkdir()
        for n in ("a.7z.001", "b.tar.gz", "c.zip", "d.z01", "e.part1.rar"):
            (d / n).write_bytes(b"x")
        found = {p.name for p in core.detect_archives(d)}
        self.assertTrue({"a.7z.001", "b.tar.gz", "c.zip", "d.z01",
                         "e.part1.rar"}.issubset(found))


if __name__ == "__main__":
    unittest.main(verbosity=2)
