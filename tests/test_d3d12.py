# coding: utf8
"""P3 回归：D3D12SDKPath 读取 + 按次版本精确补齐，不覆盖匹配版本。"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import d3d12_runtime  # noqa: E402


class D3D12Test(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="victory_p3_"))
        self.exe = self.tmp / "victory.exe"
        shutil.copy2(ROOT / "bin" / "victory.exe", self.exe)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_real_exe_exports_path(self):
        info = d3d12_runtime.sdk_info(self.exe)
        self.assertTrue(info["exports"])
        self.assertEqual(info["sdk"], 610)
        self.assertEqual(info["path"].replace("/", "\\"), ".\\D3D12\\")

    def test_provision_620_without_network(self):
        fake = {"exports": True, "sdk": 620, "path": ".\\D3D12\\", "error": ""}
        with mock.patch.object(d3d12_runtime, "sdk_info", return_value=fake):
            rep = d3d12_runtime.provision(self.exe, ROOT, allow_download=False)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["sdk"], 620)
        core = Path(rep["path"]) / "D3D12Core.dll"
        self.assertTrue(core.is_file())
        self.assertEqual(d3d12_runtime.core.version_tuple(
            d3d12_runtime.core.dll_version(core))[1], 620)
        # 已匹配时第二次不应重写
        before = core.stat().st_mtime_ns
        with mock.patch.object(d3d12_runtime, "sdk_info", return_value=fake):
            again = d3d12_runtime.provision(self.exe, ROOT, allow_download=False)
        self.assertTrue(again["ok"])
        self.assertFalse(again["copy"])
        self.assertEqual(core.stat().st_mtime_ns, before)

    def test_inventory_has_all_versions(self):
        inv = d3d12_runtime.inventory(ROOT)
        versions = {x["sdk"] for x in inv}
        for sdk in d3d12_runtime.KNOWN_VERSIONS:
            self.assertIn(sdk, versions)


if __name__ == "__main__":
    unittest.main(verbosity=2)
