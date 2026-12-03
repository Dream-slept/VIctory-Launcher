"""V1.9.28 约定：下发给引擎的键位必须是 虚拟键码=动作名。

现场：keys/victory_keys.txt 是 前进=W 这种写法。引擎 gameinput.rs:289 的
parse_keymap 把 = 左边当 u8 键码解析，每一行都失败 → entries 为空 →
直接回落 KeyMap::default()（WASD 左摇杆、IJKL 右摇杆、Z/C 扳机）。
而 HUD 键帽按 Mouse1 / R / E 画，实际却要按 C / Z / X ——
这就是"按键贴图跟实际的按键不一样"。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402

DEFAULT = dict(core.DEFAULT_KEYS["game"])


def _acts(text):
    return [ln.split("=", 1)[1] for ln in text.splitlines()
            if ln.strip() and not ln.startswith("#") and "=" in ln]


def test_wasd_becomes_left_stick():
    t = core.engine_keymap_text(DEFAULT, mouse_enabled=False)
    for want in ("87=LS_UP", "83=LS_DOWN", "65=LS_LEFT", "68=LS_RIGHT"):
        assert want in t, want


def test_ijkl_drive_right_stick():
    """V1.9.33：默认表里方向键归菜单导航，右摇杆走 IJKL。"""
    t = core.engine_keymap_text(DEFAULT, mouse_enabled=False)
    for want in ("73=RS_UP", "75=RS_DOWN", "74=RS_LEFT", "76=RS_RIGHT"):
        assert want in t, want
    for want in ("38=UP", "40=DOWN", "37=LEFT", "39=RIGHT"):
        assert want in t, want


def test_mouse_fire_and_aim_use_triggers():
    t = core.engine_keymap_text(DEFAULT, mouse_enabled=False)
    assert "MOUSE_TRIGGERS=1" in t
    acts = _acts(t)
    assert "RT" not in acts and "LT" not in acts


def test_keyboard_fire_and_aim_map_to_triggers():
    keys = dict(DEFAULT, 开火="X", 瞄准="F")
    t = core.engine_keymap_text(keys, mouse_enabled=False)
    assert "88=RT" in t
    assert "70=LT" in t
    assert "MOUSE_TRIGGERS=1" not in t


def test_mouse_right_follows_setting():
    assert "MOUSE_RIGHT=0" in core.engine_keymap_text(DEFAULT, mouse_enabled=False)
    assert "MOUSE_RIGHT=1" in core.engine_keymap_text(DEFAULT, mouse_enabled=True)


def test_all_default_actions_present():
    acts = _acts(core.engine_keymap_text(DEFAULT, mouse_enabled=False))
    for want in ("LS_UP", "LS_DOWN", "LS_LEFT", "LS_RIGHT",
                 "RS_UP", "RS_DOWN", "RS_LEFT", "RS_RIGHT",
                 "A", "L3", "RB", "LB", "MENU", "VIEW"):
        assert want in acts, f"缺少 {want}"
    # 原始图标 32 已核实为手柄 X；V1.9.37 由真实 R 键触发，交互送 Y。
    assert "X" in acts
    assert "Y" in acts


def test_launcher_passes_engine_variable_and_writes_engine_file():
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    assert 'env["VICTORY_KEYMAP_FILE"]' in src
    assert "engine_keymap_text" in src
    assert "victory-keymap.txt" in src
