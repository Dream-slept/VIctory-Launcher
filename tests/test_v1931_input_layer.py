"""V1.9.31 约定：E/R 必须有真实按钮、鼠标视角默认开、FOX 层退场。

现场问题：
  · 游戏里按 E / R 完全没反应 —— keymap 写成 69=Y、82=X，
    而游戏内 X/Y 没有对应动作。
  · 鼠标不能转视角 —— config 里 mouse.enabled=false，
    生成的 keymap 带 MOUSE_RIGHT=0，引擎就不把鼠标映射到右摇杆。
  · 仓库里还挂着原版 FOX 保底分支 —— 用户要求只保留 RTX 调优版。
"""
from pathlib import Path

import pytest

import victory_launcher as core

ROOT = Path(__file__).resolve().parents[1]


def _parse(text: str):
    """把 虚拟键码=动作名 解析成 {vk: act}。"""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if k.isdigit():
            out[int(k)] = v
    return out


def test_e_and_r_map_to_real_buttons():
    """V1.9.37：R 原生进入引擎并送 X 换弹；F/Q/E 保持原图对应。"""
    text = core.engine_keymap_text(core.DEFAULT_KEYS["game"], True)
    assert "70=Y" in text, "F 绑 Y（交互）"
    assert "82=X" in text, "R 绑 X（换弹）"
    assert "81=LB" in text, "Q 绑 LB（切枪）"
    assert "69=RB" in text, "E 绑 RB（掩护）"
    assert "67=" not in text, "C 不再占换弹"
    assert "88=" not in text, "X 不再与 R 重复触发换弹"


def test_no_binding_points_to_dead_xy():
    """V1.9.37：四个面板键 A/B/X/Y 与 LB/RB 全部按原始图标对应。"""
    text = core.engine_keymap_text(core.DEFAULT_KEYS["game"], True)
    assert "82=X" in text, "R 键应绑到换弹"
    assert "81=LB" in text, "Q 键应绑到切枪"
    assert "70=Y" in text, "F 键应绑到交互"
    assert "69=RB" in text, "E 键应绑到掩护"


def test_mouse_right_written_when_enabled():
    on = core.engine_keymap_text(core.DEFAULT_KEYS["game"], True)
    off = core.engine_keymap_text(core.DEFAULT_KEYS["game"], False)
    assert "MOUSE_RIGHT=1" in on
    assert "MOUSE_RIGHT=0" in off


def test_mouse_enabled_by_default():
    """界面默认配置里鼠标视角必须是开的，否则进游戏不能转视角。"""
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    assert '"mouse": {"enabled": True' in src


def test_default_layer_is_nvidia():
    """默认分支必须是 RTX 调优版，不再回落到 fox。"""
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    assert 'self.cfg.get("layer") or "fox"' not in src
    assert 'self.cfg.get("layer") or NVIDIA_LAYER_ID' in src




def test_find_victory_exe_prefers_layer_dir():
    """FOX 不再内置后，找 exe 必须优先层目录，否则预热/预载整段跳过。"""
    src = (ROOT / "victory_launcher.py").read_text(encoding="utf-8")
    start = src.index("def find_victory_exe")
    body = src[start:start + 1400]
    i_layer = body.find('"bin" / "nvidia" / "victory.exe"')
    i_plain = body.find('"bin" / "victory.exe"')
    assert i_layer != -1 and i_plain != -1
    assert i_layer < i_plain, "层目录必须排在裸 bin 之前"
