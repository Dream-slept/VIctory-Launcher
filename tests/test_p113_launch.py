# coding: utf8
"""V1.9.13 P1：session 诊断、TOML 原子/回退、进程树窗口基础。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


class LaunchContractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="victory_p113_"))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_session_is_used_for_toml_comparison(self):
        game = self.tmp / "game"
        session = self.tmp / "session"
        game.mkdir()
        session.mkdir()
        exe = game / "game_scarlett_master.exe"
        exe.write_bytes(b"MZ" + b"\0" * 64)
        (game / "data.rpf").write_bytes(core.RPF_MAGIC + b"\0" * 128)
        (self.tmp / "victory.toml").write_text(
            '[paths]\n'
            f'game_dir = "{str(session).replace(chr(92), chr(92) * 2)}"\n',
            encoding="utf-8")
        gi = SimpleNamespace(dir=game, exe=exe)
        rep = core.diagnose_launch_failure(
            0, gi, self.tmp,
            extra={"session": str(session), "launch_dir": str(session)})
        codes = {c["code"] for c in rep["causes"]}
        self.assertNotIn("toml_game_dir", codes)
        self.assertEqual(rep["launch_dir"], str(session))
        self.assertIn("运行 session", rep["evidence"])

    def test_write_toml_rejects_missing_dir(self):
        root = self.tmp / "root"
        root.mkdir()
        with self.assertRaises(RuntimeError):
            core.write_toml(root, self.tmp / "missing")

    def test_write_toml_falls_back_to_existing_root(self):
        root = self.tmp / "root"
        root.mkdir()
        fallback = self.tmp / "game"
        fallback.mkdir()
        logs = []
        out = core.write_toml(root, self.tmp / "missing", fallback_dir=fallback,
                              log=lambda text, level="dim": logs.append((level, text)))
        self.assertTrue(out.is_file())
        text = out.read_text(encoding="utf-8")
        self.assertIn(str(fallback).replace("\\", "\\\\"), text)
        self.assertTrue(any(level == "warn" for level, _ in logs))

    def test_pid_tree_includes_children(self):
        import ui_app
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(8)"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=0x08000000)
        try:
            time.sleep(0.5)
            pids = ui_app.App._pid_tree_pids(os.getpid())
            self.assertIn(os.getpid(), pids)
            self.assertIn(child.pid, pids)
        finally:
            child.terminate()
            try:
                child.wait(timeout=3)
            except Exception:
                child.kill()


if __name__ == "__main__":
    unittest.main(verbosity=2)
