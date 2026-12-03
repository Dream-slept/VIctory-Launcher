# coding: utf8
"""V1.9.39：存档导入/刷新/自动检测的回归测试。

覆盖：
  · 目录签名与 info 缓存（避免每次刷新重解析所有 SAVE）
  · overview 以 active 为准，不再显示槽里的旧快照
  · ZIP 导入的进度、原子性、路径穿越/符号链接拒绝
  · SaveChangeWatcher 能在文件变化后回调
  · 旧版 zip 的 saves 根定位不再 O(n²)
"""
from __future__ import annotations

import json
import os
import struct
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import save_library  # noqa: E402
import save_watch  # noqa: E402
import victory_launcher as core  # noqa: E402

TITLE = "7952987A"
USER = "0009000000000001"
GUID = "00000000-0000-0000-0000-00007952987a"
CONTAINER = "SARC0015~f3ad35e1a05a7da0"


def _save_bytes(title: str, stamp: int, progress: float) -> dict[str, bytes]:
    header = bytearray(296)
    struct.pack_into("<I", header, 0, 6)
    struct.pack_into("<q", header, 16, stamp)
    raw = title.encode("utf-16-le")
    header[36:36 + len(raw)] = raw[:256]
    data = bytearray(0x180)
    struct.pack_into("<I", data, 0, 0x56415341)
    for i, value in enumerate([2, 1, 3, 0x180, 0x170]):
        struct.pack_into("<I", data, 4 + i * 4, value)
    struct.pack_into("<f", data, 0x158, progress)
    names = ["Player", "Slot", "Save Game Header", "Save Game Data"]
    manifest = b"".join(struct.pack("<I", len(n.encode())) + n.encode() for n in names)
    return {"manifest": manifest, "0": bytes(header), "1": bytes(data)}


def _write_save(saves: Path, title: str, stamp: int = 1_800_000_000,
                progress: float = 12.5) -> Path:
    base = saves / USER / GUID / CONTAINER / "v1"
    base.mkdir(parents=True, exist_ok=True)
    for name, payload in _save_bytes(title, stamp, progress).items():
        (base / name).write_bytes(payload)
    return base


def _make_library(tmp_path: Path) -> save_library.SaveLibrary:
    return save_library.SaveLibrary(tmp_path, TITLE, ensure_default=False)


def _zip_save(path: Path, title: str = "测试章节") -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, payload in _save_bytes(title, 1_800_000_100, 33.0).items():
            zf.writestr(f"{TITLE}/saves/{USER}/{GUID}/{CONTAINER}/v1/{name}", payload)
    return path


def test_tree_signature_detects_add_and_rewrite(tmp_path):
    root = tmp_path / "saves"
    root.mkdir()
    (root / "a").write_bytes(b"one")
    first = save_library.tree_signature(root)
    assert first[0] == 1 and first[1] == 3
    (root / "b").write_bytes(b"two")
    assert save_library.tree_signature(root) != first
    second = save_library.tree_signature(root)
    st = (root / "a").stat()
    os.utime(root / "a", ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert save_library.tree_signature(root) != second


def test_info_cache_reuses_parse_until_tree_changes(tmp_path, monkeypatch):
    lib = _make_library(tmp_path)
    _write_save(lib.slot_saves(save_library.DEFAULT), "缓存章节")
    (lib.slot_dir(save_library.DEFAULT) / ".initialized").write_text("x", encoding="utf-8")
    calls = {"n": 0}
    original = save_library.SaveLibrary._read_story

    def counted(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(save_library.SaveLibrary, "_read_story", staticmethod(counted))
    first = lib.info(save_library.DEFAULT)
    again = lib.info(save_library.DEFAULT)
    assert first["latest"]["title"] == "缓存章节"
    assert calls["n"] == 1, "同一签名下不应重复解析 SAVE"
    (lib.slot_saves(save_library.DEFAULT) / "new.bin").write_bytes(b"x")
    third = lib.info(save_library.DEFAULT)
    assert calls["n"] == 2, "目录变化后必须重新解析"
    assert third["files"] == first["files"] + 1


def test_overview_reports_active_save_not_stale_slot(tmp_path):
    lib = _make_library(tmp_path)
    _write_save(lib.slot_saves(save_library.DEFAULT), "旧快照章节", progress=5.0)
    (lib.slot_dir(save_library.DEFAULT) / "name.txt").write_text("本机默认存档", encoding="utf-8")
    (lib.slot_dir(save_library.DEFAULT) / ".initialized").write_text("x", encoding="utf-8")
    _write_save(lib.active, "(自动保存) 新章节", progress=66.0)
    view = lib.overview()
    assert view["active"]["title"] == "(自动保存) 新章节"
    assert view["active"]["progress"] == pytest.approx(66.0)
    assert view["files"] == 3
    assert view["slots"][0]["latest"]["title"] == "旧快照章节"


def test_overview_creates_default_slot_once(tmp_path):
    lib = _make_library(tmp_path)
    _write_save(lib.active, "首次快照")
    assert lib.overview()["slots"][0]["label"] == "本机默认存档"
    marker = lib.slot_dir(save_library.DEFAULT) / ".initialized"
    assert marker.is_file()
    mtime = marker.stat().st_mtime_ns
    time.sleep(0.01)
    lib.overview()
    assert marker.stat().st_mtime_ns == mtime, "已有默认槽不应重复复制"


def test_import_zip_progress_and_atomic_commit(tmp_path):
    archive = _zip_save(tmp_path / "save.zip")
    lib = _make_library(tmp_path)
    seen: list[tuple[str, int, int]] = []
    sid = lib.import_zip(archive, "导入测试", progress=lambda s, d, t: seen.append((s, d, t)))
    assert lib.slot_saves(sid).is_dir()
    assert lib.selected == sid
    assert seen and seen[-1][0] == "导入完成"
    assert not list(lib.root.glob(".pending-*")), "成功后不能留下暂存目录"
    assert lib.info(sid)["latest"]["title"] == "测试章节"


def test_import_zip_rejects_traversal_and_symlink(tmp_path):
    lib = _make_library(tmp_path)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr(f"{TITLE}/saves/../../evil", b"x")
    with pytest.raises(save_library.SaveError):
        lib.import_zip(bad)
    assert not list(lib.root.glob(".pending-*"))
    link = tmp_path / "link.zip"
    with zipfile.ZipFile(link, "w") as zf:
        info = zipfile.ZipInfo(f"{TITLE}/saves/{USER}/{GUID}/{CONTAINER}/v1/0")
        info.create_system = 3
        info.external_attr = (0o120777 << 16)
        zf.writestr(info, b"x")
    with pytest.raises(save_library.SaveError):
        lib.import_zip(link)


def test_save_watcher_fires_after_stable_change(tmp_path):
    saves = tmp_path / "data" / TITLE / "saves"
    saves.mkdir(parents=True)
    (tmp_path / "save_library").mkdir()
    changed = threading.Event()
    watcher = save_watch.SaveChangeWatcher(tmp_path, TITLE, lambda sig: changed.set(), interval=0.05)
    watcher.start()
    try:
        time.sleep(0.12)
        (saves / "new.bin").write_bytes(b"1")
        assert changed.wait(2.0), "存档变化后监听器必须回调"
    finally:
        watcher.stop()
        watcher.join(1.0)


def test_safe_extract_zip_rejects_traversal(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("../evil.txt", b"x")
    with pytest.raises(RuntimeError):
        core.safe_extract_zip(bad, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_find_saves_payload_prefers_shallow_saves(tmp_path):
    root = tmp_path / "extract"
    saves = root / "wrapper" / "saves"
    _write_save(saves, "定位")
    assert core.find_saves_payload(root) == saves
    raw = tmp_path / "raw"
    _write_save(raw, "定位2")
    assert core.find_saves_payload(raw) == raw


def test_ui_save_page_is_background_and_watched():
    ui = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    assert "threading.Thread(target=runner, daemon=True, name=\"save-refresh\")" in ui
    assert "SaveChangeWatcher" in ui
    assert "self._ensure_save_watcher()" in ui
    assert "core.safe_extract_zip" in ui
    assert "core.find_saves_payload" in ui
    assert "def _run_save_bg" in ui
    assert "def _reset_save_state" in ui
    # 旧实现的特征：刷新里同步调 slots()/save_inventory，不允许回归
    refresh = ui.split("def _refresh_save", 1)[1].split("def _finish_save_refresh", 1)[0]
    assert "lib.slots()" not in refresh
    assert "save_inventory(" not in refresh


def test_ui_reset_save_state_drops_cached_library():
    import ui_app

    class Watcher:
        stopped = False

        def stop(self):
            self.stopped = True

    app = object.__new__(ui_app.App)
    app._save_lib_obj = object()
    app._save_last = {"files": 9}
    app._save_dirty = True
    app._save_lib_lock = threading.RLock()
    app._save_watcher = Watcher()
    ui_app.App._reset_save_state(app)
    assert app._save_lib_obj is None
    assert app._save_last is None
    assert app._save_dirty is False
    assert app._save_watcher is None
    assert app._save_lib_lock is not None