from pathlib import Path

import hwcheck


def test_complete_game_under_200gb_is_not_critical():
    state, note, critical = hwcheck.disk_policy(150, complete=True)
    assert state == "ok"
    assert critical is False
    assert "本体不足" not in note


def test_complete_game_exact_just_under_200gb():
    state, note, critical = hwcheck.disk_policy(199.9, complete=True)
    assert state == "ok"
    assert critical is False


def test_incomplete_game_50gb_is_critical():
    state, note, critical = hwcheck.disk_policy(50, complete=False)
    assert state == "bad"
    assert critical is True
    assert "208" in note


def test_incomplete_game_120gb_is_warn_not_critical():
    state, note, critical = hwcheck.disk_policy(120, complete=False)
    assert state == "warn"
    assert critical is False


def test_complete_game_5gb_is_warn_not_critical():
    state, note, critical = hwcheck.disk_policy(5, complete=True)
    assert state == "warn"
    assert critical is False
