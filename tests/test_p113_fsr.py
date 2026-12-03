# coding: utf8
"""V1.9.13 P5：RTX FSR3 真实参数与性能开关。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


class FsrArgsTest(unittest.TestCase):
    def test_fsr3_off_dlss_is_raised_and_framegen_once(self):
        args = core.rtx_play_args({"dlss": "off", "fps": 1000, "framegen": 2},
                                  {"fsr3_fg": True}, "series-s",
                                  dlss_hint="quality")
        self.assertEqual(args.count("--framegen"), 1)
        self.assertEqual(args[args.index("--framegen") + 1], "2")
        self.assertEqual(args[args.index("--fg-type") + 1], "fsr")
        self.assertEqual(args[args.index("--dlss") + 1], "quality")
        self.assertIn("--series-s", args)

    def test_fsr3_off_dlss_follows_non_quality_hint(self):
        args = core.rtx_play_args({"dlss": "off", "fps": 1000, "framegen": 2},
                                  {"fsr3_fg": True}, "series-s",
                                  dlss_hint="performance")
        self.assertEqual(args[args.index("--dlss") + 1], "performance")

    def test_fsr3_never_uses_auto_fg_type(self):
        args = core.rtx_play_args({"dlss": "balanced", "framegen": 4},
                                  {"fsr3_fg": True}, "series-x")
        self.assertEqual(args[args.index("--fg-type") + 1], "fsr")
        self.assertNotIn("auto", args[args.index("--fg-type") + 1])

    def test_rtx_play_never_forwards_preload_flag(self):
        args = core.rtx_play_args({}, {"preload": True}, "series-x")
        self.assertNotIn("--preload", args)

    def test_rtx_runtime_relay_is_stable(self):
        # 官方运行日志是 relay=1（异步提交成立）；relay=2 会降级成主线程准备。
        self.assertEqual(core.rtx_runtime_env()["VICTORY_RELAY"], "1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
