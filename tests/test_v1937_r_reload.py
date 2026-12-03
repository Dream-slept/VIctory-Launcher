# coding: utf8
"""V1.9.37：物理 R 换弹必须同时贯穿启动器、引擎 keymap 与 HUD。"""
from pathlib import Path
import json
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import game_key_prompts as gkp  # noqa: E402
import victory_launcher as core  # noqa: E402


def test_r_is_the_only_default_reload_keyboard_key():
    keys = dict(core.DEFAULT_KEYS["game"])
    assert keys["换弹"] == "R"
    assert core.validate_game_keys(keys) == []
    lines = core.engine_keymap_text(keys, True).splitlines()
    assert "82=X" in lines
    assert "88=X" not in lines
    assert "67=X" not in lines
    assert gkp.normalize_bindings(keys)[b"INPUT_RELOAD"] == b"[R]"


def test_v1935_c_and_v1936_x_defaults_both_migrate_to_r():
    for old_key in ("C", "X"):
        old = dict(core.DEFAULT_KEYS["game"], 换弹=old_key)
        keys, notes = core.normalize_game_keys(old, legacy=True)
        assert keys["换弹"] == "R"
        assert any("换弹" in note and old_key in note and "R" in note for note in notes)
        assert core.validate_game_keys(keys) == []


def test_r_is_selectable_but_unsupported_letters_remain_blocked():
    assert "R" in core.VK_OPTIONS
    assert "M" not in core.VK_OPTIONS and "V" not in core.VK_OPTIONS
    for dead in ("M", "V"):
        bad = dict(core.DEFAULT_KEYS["game"], 换弹=dead)
        assert any("换弹" in error for error in core.validate_game_keys(bad))
    ui = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    # V1.9.38 把 schema 抬到 38（本次不改动 R 绑定，只加控制台/分辨率门禁）
    assert 'self.keys["schema"] = 38' in ui
    assert 'int(self.keys.get("schema") or 0) < 38' in ui


def test_payload_fingerprint_detects_same_size_same_mtime_engine(tmp_path):
    src = tmp_path / "payload"
    engine = src / "nvidia" / "victory.exe"
    engine.parent.mkdir(parents=True)
    engine.write_bytes(b"AAAA")
    stamp = (1_700_000_000, 1_700_000_000)
    os.utime(engine, stamp)
    before = core._payload_fingerprint(src)
    engine.write_bytes(b"RBBB")
    os.utime(engine, stamp)
    after = core._payload_fingerprint(src)
    assert engine.stat().st_size == 4
    assert before != after


def test_payload_update_replaces_same_size_engine_and_detects_tamper(tmp_path):
    src = tmp_path / "payload"
    dst = tmp_path / "install"
    source_engine = src / "nvidia" / "victory.exe"
    live_engine = dst / "bin" / "nvidia" / "victory.exe"
    source_engine.parent.mkdir(parents=True)
    live_engine.parent.mkdir(parents=True)
    source_engine.write_bytes(b"RRRR")
    live_engine.write_bytes(b"XXXX")
    stamp = (1_700_000_000, 1_700_000_000)
    os.utime(source_engine, stamp)
    os.utime(live_engine, stamp)

    first = core.repair_runtime(dst, src)
    assert first["copied"] == 1 and not first["failed"]
    assert live_engine.read_bytes() == b"RRRR"
    manifest = json.loads((dst / "bin" / ".payload.json").read_text(encoding="utf-8"))
    assert all(item.get("h") for item in manifest["list"])

    # 清单仍声称最新，但同尺寸旧引擎被换回去时，内容哈希必须强制修复。
    live_engine.write_bytes(b"XXXX")
    os.utime(live_engine, stamp)
    second = core.repair_runtime(dst, src)
    assert second["copied"] == 1 and not second["manifest_hit"]
    assert live_engine.read_bytes() == b"RRRR"
    third = core.repair_runtime(dst, src)
    assert third["manifest_hit"] and third["copied"] == 0
