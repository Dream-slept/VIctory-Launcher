# coding: utf8
"""V2.1.4：远端 ZIP 按需读取测试。"""
import hashlib
import io
import json
import os
import zipfile

from remote_zip import RemoteZip


def _make_zip(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bin/x64/sl.dlss.dll", b"sl-dlss" * 1000)
        zf.writestr("bin/x64/nvngx_dlss.dll", b"dlss" * 20000)
        zf.writestr("docs/huge.pdf", os.urandom(300000))
        zf.writestr("bin/x64/development/nvngx_dlss.dll", b"dev" * 5000)
    return buf.getvalue()


def test_remote_zip_only_fetches_selected_entries(tmp_path):
    blob = _make_zip(tmp_path)
    requests = []

    def fetch(start, end):
        requests.append((start, end))
        return blob[start:end + 1]

    rz = RemoteZip(fetch, len(blob))
    entries = rz.entries()
    assert "bin/x64/sl.dlss.dll" in entries
    assert "bin/x64/development/nvngx_dlss.dll" in entries

    out = tmp_path / "sl.dlss.dll"
    raw = tmp_path / "sl.dlss.dll.part"
    rz.extract(entries["bin/x64/sl.dlss.dll"], out, raw)

    assert out.read_bytes() == b"sl-dlss" * 1000
    # 不能把整个 zip 读完；中央目录和尾部固定开销之外只读目标条目。
    fetched = sum(end - start + 1 for start, end in requests)
    assert fetched < len(blob) * 0.6


def test_http_open_https_respects_proxy_switch(monkeypatch):
    """V2.1.4：Http(use_proxy=True) 的 HTTPS 分支不能再强制直连。"""
    import urllib.request as ur
    import victory_launcher as vl

    captured = {}

    class _DummyOpener:
        def open(self, *args, **kwargs):
            return None

    def _fake_build(*handlers):
        captured["handlers"] = handlers
        return _DummyOpener()

    proxy_http = vl.Http(use_proxy=True)
    direct_http = vl.Http(use_proxy=False)
    req = ur.Request("https://example.com/streamline.zip")
    monkeypatch.setattr(vl.urllib.request, "build_opener", _fake_build)

    proxy_http.open(req)
    assert not any(isinstance(h, ur.ProxyHandler) for h in captured["handlers"])

    direct_http.open(req)
    assert any(isinstance(h, ur.ProxyHandler) for h in captured["handlers"])


def test_remote_zip_extracts_second_entry_with_cache(tmp_path):
    blob = _make_zip(tmp_path)

    def fetch(start, end):
        return blob[start:end + 1]

    rz = RemoteZip(fetch, len(blob))
    entries = rz.entries()
    out = tmp_path / "nvngx_dlss.dll"
    raw = tmp_path / "nvngx_dlss.dll.part"
    rz.extract(entries["bin/x64/nvngx_dlss.dll"], out, raw)

    assert out.read_bytes() == b"dlss" * 20000
    assert out.stat().st_size == 80000


def test_install_minimal_writes_only_expected_dlls(tmp_path, monkeypatch):
    import nvidia_sdk_install as nv

    names = list(nv.EXPECTED)
    payload = {n: (n.encode() + b"-payload") * 500 for n in names}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for n in names:
            zf.writestr(f"bin/x64/{n}", payload[n])
        zf.writestr("bin/x64/development/nvngx_dlss.dll", b"dev" * 100000)
        zf.writestr("docs/huge.pdf", os.urandom(300000))
    blob = buf.getvalue()
    expected = {n: hashlib.sha256(payload[n]).hexdigest() for n in names}
    monkeypatch.setattr(nv, "EXPECTED", expected)
    monkeypatch.setattr(nv, "_authenticode_ok", lambda p: True)
    monkeypatch.setattr(nv, "_probe_remote_zip", lambda url, use_proxy: len(blob))
    monkeypatch.setattr(nv, "_remote_fetch",
                        lambda url, use_proxy: (lambda a, b: blob[a:b + 1]))

    nv._install_minimal("https://example.com/sdk.zip", tmp_path, None,
                        use_proxy=False)

    for n in names:
        assert (nv._sdk_dir(tmp_path) / n).read_bytes() == payload[n]
    manifest = json.loads((tmp_path / "nvidia-sdk-manifest.json").read_text(
        encoding="utf-8"))
    assert manifest["mode"] == "range"
    assert manifest["package_bytes"] == len(blob)
    assert manifest["download_bytes"] < len(blob)
    assert not (nv._sdk_dir(tmp_path) / "development").exists()
