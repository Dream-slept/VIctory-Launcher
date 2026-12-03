# coding: utf8
"""P5 回归：着色器状态扫描有上限、走缓存，不再为 UI 按钮扫 5 万文件。"""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


class ShaderStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="victory_p5_"))
        shaders = self.tmp / "cache" / "shaders"
        shaders.mkdir(parents=True)
        for i in range(1200):
            (shaders / f"f{i}.cache").write_bytes(b"x")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_scan_caps_at_threshold(self):
        t0 = time.perf_counter()
        st = core.shader_cache_state(self.tmp, force=True,
                                     cache_root=self.tmp / "cache")
        self.assertGreaterEqual(st["files"], 1000)
        self.assertTrue(st["fresh"])
        self.assertTrue(st["truncated"])
        self.assertLess(time.perf_counter() - t0, 1.0)

    def test_second_call_is_cached(self):
        core.shader_cache_state(self.tmp, force=True,
                                cache_root=self.tmp / "cache")
        t0 = time.perf_counter()
        st2 = core.shader_cache_state(self.tmp, cache_root=self.tmp / "cache")
        self.assertEqual(st2["files"], 1000)
        self.assertLess(time.perf_counter() - t0, 0.05)

    def test_failed_warm_marker_is_not_treated_as_fresh(self):
        warm = self.tmp / "cache" / ".warm.json"
        warm.write_text('{"verified": false, "min_required": 1000}', encoding="utf-8")
        st = core.shader_cache_state(self.tmp, force=True,
                                     cache_root=self.tmp / "cache")
        self.assertFalse(st["fresh"])
        self.assertFalse(st["verified"])

    def test_verified_warm_marker_is_fresh(self):
        warm = self.tmp / "cache" / ".warm.json"
        warm.write_text('{"verified": true, "min_required": 1000}', encoding="utf-8")
        st = core.shader_cache_state(self.tmp, force=True,
                                     cache_root=self.tmp / "cache")
        self.assertTrue(st["fresh"])
        self.assertTrue(st["verified"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
