# coding: utf8
"""V1.9.13 P7：在线组件下载器线路/重试/校验。"""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import download_manager as dm  # noqa: E402


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="v113dl_"))
        self.blob = b"V" * (256 * 1024 + 7)
        self.src = self.tmp / "src.bin"
        self.src.write_bytes(self.blob)
        self.sha = hashlib.sha256(self.blob).hexdigest()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_first_url_fails_second_succeeds_and_progress(self):
        snaps = []
        bad = self.tmp / "missing.bin"
        urls = [bad.as_uri(), self.src.as_uri()]
        dest = self.tmp / "out.bin"
        r = dm.download_file(urls, dest, progress=snaps.append, retries=1,
                             expected_size=len(self.blob), sha256=self.sha)
        self.assertTrue(r["ok"])
        self.assertEqual(dest.read_bytes(), self.blob)
        self.assertTrue(snaps)
        self.assertEqual(snaps[-1]["stage"], "校验")
        self.assertEqual(dest.with_name(dest.name + ".part").exists(), False)

    def test_bad_sha_retries_then_fails(self):
        dest = self.tmp / "out.bin"
        with self.assertRaises(dm.DownloadError):
            dm.download_file([self.src.as_uri()], dest, retries=2,
                             expected_size=len(self.blob), sha256="0" * 64)
        self.assertFalse(dest.exists())

    def test_cancel_stops_without_dest(self):
        import threading
        ev = threading.Event()
        ev.set()
        dest = self.tmp / "out.bin"
        with self.assertRaises(dm.DownloadError):
            dm.download_file([self.src.as_uri()], dest, cancel=ev)
        self.assertFalse(dest.exists())

    def test_candidate_urls_dedup_and_template(self):
        urls = dm.candidate_urls("payload/a.zip",
                                 ["https://a/", "https://a", "https://m/{rel}"])
        self.assertEqual(urls, ["https://a/payload/a.zip",
                                "https://m/payload/a.zip"])

    def test_manifest_component(self):
        manifest = {"components": [{
            "id": "x", "file": "src.bin", "dest": "out/x.bin",
            "size": len(self.blob), "sha256": self.sha,
        }]}
        r = dm.download_with_fallback(manifest, "x", self.tmp, [self.tmp.as_uri()])
        self.assertTrue(r["ok"])
        self.assertEqual((self.tmp / "out" / "x.bin").read_bytes(), self.blob)


if __name__ == "__main__":
    unittest.main(verbosity=2)
