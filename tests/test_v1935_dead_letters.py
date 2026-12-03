# coding: utf8
"""V1.9.37：引擎 LETTER_POSITIONS 已补入 R；其余表外字母仍是死键。

R 的 Set-1 扫描码 0x13 现在会保留为 R，因此 82=X 可以真实换弹。
M/V 等未加入表的大写字母仍会被 pad_key() 丢弃，不能进入 UI 选项。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402

PAD_LETTERS = set("QWERYIASDFHJKLZXC")


def test_pad_letters_match_engine_table():
    assert set(core.PAD_LETTERS) == PAD_LETTERS
    assert len(core.PAD_LETTERS) == 17


def test_default_keys_only_use_deliverable_letters():
    for name, key in core.DEFAULT_KEYS["game"].items():
        k = str(key or "")
        if len(k) == 1 and k.isalpha():
            assert k.upper() in PAD_LETTERS, f"{name} 用了引擎收不到的字母 {k}"


def test_keymap_has_no_dead_letter_codes():
    text = core.engine_keymap_text(core.DEFAULT_KEYS["game"], True)
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        left = line.split("=", 1)[0].strip()
        if not left.isdigit():
            continue
        code = int(left)
        if 65 <= code <= 90:
            letter = chr(code)
            assert letter in PAD_LETTERS, f"keymap 出现引擎收不到的字母 {letter}（{code}）"


def test_reload_and_map_are_reachable():
    """换弹使用已加入引擎表的真实 R；地图使用非字母键 Tab。"""
    keys = dict(core.DEFAULT_KEYS["game"])
    assert keys["换弹"] == "R"
    assert keys["换弹"].upper() in PAD_LETTERS
    assert keys["地图"] == "Tab"


def test_ui_options_exclude_dead_letters():
    for opt in core.VK_OPTIONS:
        if len(opt) == 1 and opt.isalpha():
            assert opt.upper() in PAD_LETTERS, f"选项里有收不到的字母 {opt}"
