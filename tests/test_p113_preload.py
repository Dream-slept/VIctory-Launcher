# coding: utf8
"""V1.9.13 P3：preload 参数拆分、输出解析、独立进程。"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


class PreloadArgsTest(unittest.TestCase):
    def test_play_args_never_carry_preload(self):
        g = {"output": "1920x1080", "dlss": "quality", "fps": 60, "framegen": 0}
        args = core.rtx_play_args(g, {"preload": True, "warmup": True})
        self.assertEqual(args[0], "play")
        self.assertNotIn("--preload", args)

    def test_parser_ratio_and_stage(self):
        # 不再有 compile / library 阶段，总进度就是 done / total。
        st = core.new_preload_state()
        core.parse_preload_line("100 of 1000 shaders", st)
        self.assertEqual(st["stage"], "translate")
        self.assertEqual((st["done"], st["total"]), (100, 1000))
        self.assertFalse(st["indeterminate"])
        self.assertAlmostEqual(st["overall"], 0.1, places=3)
        core.parse_preload_line("500 of 1000 pipelines built", st)
        self.assertEqual(st["stage"], "translate")
        self.assertAlmostEqual(st["overall"], 0.5, places=3)
        core.parse_preload_line("900 of 1000 pipelines in the library", st)
        self.assertEqual(st["stage"], "translate")
        self.assertAlmostEqual(st["overall"], 0.9, places=3)

    def test_parser_accepts_cache_count_without_total(self):
        st = core.new_preload_state()
        core.parse_preload_line("1000 shaders in the cache, 8 s", st)
        self.assertEqual(st["stage"], "translate")
        self.assertEqual(st["done"], 1000)
        self.assertEqual(st["total"], 0)
        self.assertTrue(st["indeterminate"])

    def test_real_engine_supports_preload(self):
        exe = ROOT / "bin" / "nvidia" / "victory.exe"
        if not exe.is_file():
            self.skipTest("no nvidia engine in source tree")
        probe = core.probe_preload_cli(exe)
        self.assertTrue(probe["supported"], probe.get("summary"))


class PreloadRunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="victory_preload_"))
        self.game = self.tmp / "game"
        self.game.mkdir()
        (self.game / "game_scarlett_master.exe").write_bytes(b"MZ" + b"\0" * 64)
        (self.game / "shaders.rpf").write_bytes(core.RPF_MAGIC + b"\0" * 64)
        self.cache = self.tmp / "cache"
        self.cmd = self.tmp / "fake_preload.cmd"
        self.cmd.write_text(
            "@echo off\r\n"
            "echo 100 of 1000 shaders\r\n"
            "echo 500 of 1000 pipelines built\r\n"
            "echo 900 of 1000 pipelines in the library\r\n"
            "exit /b 0\r\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fake_preload_progress_and_exit_zero(self):
        old_probe = core.probe_preload_cli
        core.probe_preload_cli = lambda *a, **k: {"supported": True, "ok": True,
                                                  "summary": ""}
        snaps = []
        try:
            res = core.run_preload(
                self.tmp, self.game, exe_path=self.cmd, cache_root=self.cache,
                progress=snaps.append, jobs=1, layer="nvidia")
        finally:
            core.probe_preload_cli = old_probe
        self.assertTrue(res["verified"], res)
        self.assertEqual(res["exit_code"], 0)
        self.assertTrue(snaps)
        self.assertEqual(snaps[-1]["stage"], "translate")
        self.assertEqual(snaps[-1]["total"], 1000)
        self.assertTrue((self.cache / ".preload.json").is_file())

    def test_cancel_kills_preload_tree(self):
        old_probe = core.probe_preload_cli
        core.probe_preload_cli = lambda *a, **k: {"supported": True, "ok": True,
                                                  "summary": ""}
        # 用 python 脚本模拟长预载，便于在它睡住时取消。
        script = self.tmp / "slow_preload.py"
        script.write_text(
            "import sys, time\n"
            "print('10 of 100 shaders', flush=True)\n"
            "time.sleep(30)\n", encoding="utf-8")
        cmd = self.tmp / "slow_preload.cmd"
        cmd.write_text(
            "@echo off\r\n"
            f'"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        import threading
        cancel = threading.Event()
        timer = threading.Timer(1.2, cancel.set)
        timer.start()
        try:
            res = core.run_preload(
                self.tmp, self.game, exe_path=cmd, cache_root=self.cache,
                cancel=cancel, jobs=1, layer="nvidia")
        finally:
            timer.cancel()
            core.probe_preload_cli = old_probe
        self.assertTrue(res["cancelled"], res)
        self.assertFalse(res["verified"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
