"""V1.9.29 约定：键位 24 动作、LSFG 基帧跟引擎、窗口化不被重试改掉、重试有提示。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import fg_support as fg      # noqa: E402
import game_key_prompts as gkp  # noqa: E402
import victory_launcher as core  # noqa: E402


def test_keymap_covers_all_engine_actions():
    keys = dict(core.DEFAULT_KEYS["game"])
    text = core.engine_keymap_text(keys, True)
    for act in set(core._ENGINE_ACTION.values()):
        if act in ("LT", "RT"):
            continue
        assert f"={act}\n" in text or text.endswith(f"={act}\n"), f"缺少 {act}"
    # 合并重复的“上下文/交互”，24 动作对应 24 个不同引擎输入。
    assert len(core._ENGINE_ACTION) == 24
    assert len(keys) == 24
    assert len(set(core._ENGINE_ACTION.values())) == 24


def test_l3_has_exactly_one_key():
    """F 和 Shift 都映射 L3 会互相顶掉；只允许 Shift。"""
    keys = dict(core.DEFAULT_KEYS["game"])
    l3_keys = [k for k, v in keys.items()
               if core._ENGINE_ACTION.get(k) == "L3"]
    assert l3_keys == ["冲刺"], l3_keys
    assert keys["交互"] == "F" and core._ENGINE_ACTION["交互"] == "Y"
    assert keys["切枪"] == "Q" and core._ENGINE_ACTION["切枪"] == "LB"
    assert keys["掩护"] == "E" and core._ENGINE_ACTION["掩护"] == "RB"


def test_hud_icons_all_ascii_and_bound():
    bind = gkp.normalize_bindings(dict(core.DEFAULT_KEYS["game"]))
    for action in gkp._ACTION_SOURCE:
        token = ("INPUT_" + action).encode()
        assert token in bind, f"HUD 缺 {action}"
        label = bind[token].decode()
        assert label.isascii(), f"{action} 的键帽含非 ASCII：{label!r}"


def test_recommended_fps_follows_engine_not_refresh():
    """240Hz 显示器 + 2× 以前算出 120 fps，引擎只出 30，整段错位。"""
    fps, note = fg.recommended_fps(240, 2, "lsfg")
    assert fps == 30, note
    assert "×2" in note or "2×" in note
    fps60, _ = fg.recommended_fps(60, 2, "lsfg")
    assert fps60 == 30
    # 显式传 0 才退回旧公式，保证独立测算还能用
    legacy, _ = fg.recommended_fps(240, 2, "lsfg", engine_fps=0)
    assert legacy == 120


def test_launch_impl_resets_fullscreen_before_env():
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    i = src.index("def _launch_now_impl")
    j = src.index("VICTORY_FULLSCREEN", i)
    head = src[i:j]
    assert 'fs_mode == "windowed"' in head, "启动前必须按配置复位窗口化"
    assert "self._launch_fullscreen = False" in head


def test_retry_shows_notice():
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    assert "def _notify_retry" in src
    assert "_notify_retry(int(retry))" in src
    # 不允许 AFMF/LSFG 无条件强制全屏
    assert "self._launch_fullscreen = True\n                    prev_fps" not in src
