# coding: utf8
"""V1.9.36：启动器、引擎输入与原始 HUD 图标必须使用同一份一一对应真源。"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import game_key_prompts as gkp  # noqa: E402
import key_bindings as kb      # noqa: E402
import victory_launcher as core  # noqa: E402


def test_default_binding_is_exactly_24_to_24():
    keys = core.DEFAULT_KEYS["game"]
    assert len(keys) == 24
    assert len(set(core._ENGINE_ACTION.values())) == 24
    assert core.validate_game_keys(keys) == []
    assert "上下文" not in keys


def test_original_icon_button_identity_and_launcher_key():
    expected = {
        30: ("跳跃", "Space", "A"), 31: ("取消", "Ctrl", "B"),
        32: ("换弹", "R", "X"), 33: ("交互", "F", "Y"),
        34: ("切枪", "Q", "LB"), 35: ("瞄准", "Mouse2", "LT"),
        36: ("掩护", "E", "RB"), 37: ("开火", "Mouse1", "RT"),
        38: ("暂停", "Esc", "MENU"), 39: ("地图", "Tab", "VIEW"),
    }
    for icon, (action, key, button) in expected.items():
        assert kb.HUD_ICON_ACTIONS[icon] == action
        assert kb.GAME_BINDINGS[action]["key"] == key
        assert kb.GAME_BINDINGS[action]["engine"] == button


def test_engine_and_hud_are_generated_from_same_key():
    keys = dict(core.DEFAULT_KEYS["game"])
    text = core.engine_keymap_text(keys, True)
    hud = gkp.normalize_bindings(keys)
    for action, spec in kb.GAME_BINDINGS.items():
        key = keys[action]
        if spec["engine"] in ("LT", "RT"):
            assert "MOUSE_TRIGGERS=1" in text
        else:
            codes = ",".join(str(c) for c in core.engine_key_codes(key))
            assert f"{codes}={spec['engine']}" in text, action
        if "hud" in spec:
            token = ("INPUT_" + spec["hud"]).encode()
            cap = "[" + gkp._keycap_label(key) + "]"
            assert hud[token].decode() == cap, action


def test_custom_rebind_changes_engine_and_hud_together():
    keys = dict(core.DEFAULT_KEYS["game"], 换弹="Z")
    assert core.validate_game_keys(keys) == []
    assert "90=X" in core.engine_keymap_text(keys, True)
    assert gkp.normalize_bindings(keys)[b"INPUT_RELOAD"] == b"[Z]"


def test_legacy_defaults_migrate_without_dead_or_duplicate_keys():
    old = dict(core.DEFAULT_KEYS["game"], 换弹="C", 交互="F", 上下文="E",
               切枪="Y", 掩护="Q", 地图="M")
    keys, notes = core.normalize_game_keys(old, legacy=True)
    assert keys["换弹"] == "R"
    assert keys["交互"] == "F"
    assert keys["切枪"] == "Q"
    assert keys["掩护"] == "E"
    assert keys["地图"] == "Tab"
    assert "上下文" not in keys
    assert core.validate_game_keys(keys) == []
    assert notes


def test_dead_duplicate_and_mouse_keys_are_rejected():
    keys = dict(core.DEFAULT_KEYS["game"], 换弹="M")
    assert any("换弹" in x for x in core.validate_game_keys(keys))
    assert core.validate_game_keys(dict(core.DEFAULT_KEYS["game"], 换弹="R")) == []
    keys = dict(core.DEFAULT_KEYS["game"], 换弹="F")
    assert any("同时" in x for x in core.validate_game_keys(keys))
    keys = dict(core.DEFAULT_KEYS["game"], 跳跃="Mouse1")
    assert core.validate_game_keys(keys)
    assert "Mouse1" not in core.VK_OPTIONS and "Mouse2" not in core.VK_OPTIONS


def test_runtime_uses_one_launch_keys_and_never_partial_hud():
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    assert "launch_keys = self._game_keys()" in src
    assert "self.write_keys_file(launch_keys)" in src
    assert "game_launch_dir, self.data_root, launch_keys" in src
    assert 'env["VICTORY_KEYMAP_FILE"] = str(keys_file)' in src
    assert 'env["VICTORY_KEYMAP"]' not in src
    assert '"Mouse2": "鼠标右键"' in src
    assert "v197" not in (ROOT / "game_key_prompts.py").read_text(encoding="utf-8")
