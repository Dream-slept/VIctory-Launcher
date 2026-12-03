# coding: utf8
"""V1.9.17 会话生命周期回归：稳定会话、保护活动会话、年轻会话不删。"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import game_key_prompts as prompts


def _fake_game(tmp_path: Path):
    game = tmp_path / "game"
    game.mkdir()
    (game / "data.rpf").write_bytes(b"9FPR" + b"0" * 64)
    (game / "game_scarlett_master.exe").write_bytes(b"MZ")
    (game / "extra.bin").write_bytes(b"x")
    return game


def _fake_patched(data_rpf, cache_dir, bindings, log):
    cache_dir.mkdir(parents=True, exist_ok=True)
    patched = cache_dir / "patched.rpf"
    patched.write_bytes(b"9FPR" + b"1" * 64)
    return patched, 1, 16, 16, []


def test_same_content_reuses_same_session(tmp_path, monkeypatch):
    game = _fake_game(tmp_path)
    data_root = tmp_path / "data"
    monkeypatch.setattr(prompts, "build_patched_data", _fake_patched)
    keymap = {"interact": "E", "attack": "F"}

    first = prompts.prepare_session(game, data_root, keymap)
    second = prompts.prepare_session(game, data_root, keymap)

    assert first is not None and second is not None
    assert first["session"] == second["session"]
    assert second["reused"] is True
    assert (second["session"] / "game_scarlett_master.exe").is_file()
    meta = json.loads((second["session"] / ".victory_session.json").read_text(encoding="utf-8"))
    assert meta["source"] == str(game.resolve())


def test_cleanup_protects_active_and_young_sessions(tmp_path, monkeypatch):
    game = _fake_game(tmp_path)
    data_root = tmp_path / "data"
    monkeypatch.setattr(prompts, "build_patched_data", _fake_patched)
    session = prompts.prepare_session(game, data_root, {"interact": "E"})
    assert session is not None
    active = session["session"]
    session_root = active.parent

    old = session_root / "session-old"
    old.mkdir()
    (old / "keep.txt").write_text("old", encoding="utf-8")
    # 旧会话必须被清理；活动会话即使超过 keep 也必须保留。
    for i in range(8):
        p = session_root / f"session-extra{i}"
        p.mkdir()
        (p / "x").write_text("x", encoding="utf-8")
        os.utime(p, (time.time() - 7200, time.time() - 7200))

    prompts.cleanup_sessions(session_root, keep=2, protect=active, min_age_s=600)
    assert active.is_dir()
    assert len(list(session_root.glob("session-*"))) >= 3


def test_cleanup_keeps_young_sessions(tmp_path):
    root = tmp_path / ".victory_prompt_sessions"
    root.mkdir()
    for i in range(5):
        p = root / f"session-young{i}"
        p.mkdir()
        (p / "x").write_text("x", encoding="utf-8")
    prompts.cleanup_sessions(root, keep=1, min_age_s=600)
    assert len(list(root.glob("session-*"))) == 5
