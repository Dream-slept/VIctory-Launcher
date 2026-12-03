# coding: utf8
"""V1.9.10：1.4.3 的 play 参数、省内存/纹理占比、全局热键与进度 JSON。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core          # noqa: E402
import global_hotkey                    # noqa: E402
import download_progress                # noqa: E402


def test_rtx_runtime_uses_relay_1():
    # relay=0 + 1.4.3 异步提交会让 DLSS/FSR 触发 0x80000003；
    # relay=2 会让引擎降级成"提交由主线程自己准备"（官方日志里是 relay=1）。
    e = core.rtx_runtime_env()
    assert e["VICTORY_RELAY"] == "1"
    assert e["VICTORY_RELAY_COPY"] == "1"


def test_normalize_rtx_tune_clamps_room():
    t = core.normalize_rtx_tune({"low_memory": 1, "texture_room": 99,
                                 "warmup": 0, "preload": "yes", "fsr3_fg": 1})
    assert t["low_memory"] is True
    assert t["texture_room"] == 97
    assert t["warmup"] is False
    assert t["preload"] is True
    assert t["fsr3_fg"] is True
    assert core.normalize_rtx_tune({"texture_room": -5})["texture_room"] == 50
    assert core.normalize_rtx_tune({"texture_room": 0})["texture_room"] == 0


def test_play_args_use_143_real_flags():
    g = dict(core.GRAPHICS_DEFAULT, output="2560x1440", dlss="quality",
             framegen=3, fps=60, window_max="2560x1440")
    t = {"low_memory": True, "texture_room": 80, "warmup": False,
         "preload": True, "fsr3_fg": False}
    a = core.rtx_play_args(g, t)
    assert a[0] == "play"
    assert "--res" in a and "1440" in a
    assert "--dlss" in a and "quality" in a
    assert "--framegen" in a and "3" in a
    # preload 是独立阶段，不能再塞回 play 的同步预载。
    assert "--preload" not in a
    assert "VICTORY_BO_LOW_MEMORY=1" in a
    assert "VICTORY_TEXTURE_ROOM_PERCENT=80" in a
    assert "VICTORY_WARMUP_RESTART=0" in a
    assert "VICTORY_WINDOW_MAX=2560x1440" in a
    assert "--execute" not in a


def test_compat_profile_matches_original_143_header():
    g = dict(core.GRAPHICS_DEFAULT)
    t = dict(core.RTX_TUNE_DEFAULT)
    a = core.rtx_play_args(g, t, console="series-x", compat=True)
    assert a[:7] == ["play", "--res", "1440", "--dlss", "quality",
                     "--fps", "30"]
    assert "--series-s" not in a
    assert "--framegen" not in a
    env = core.graphics_env(g, "series-x", {}, layer_id="nvidia", compat=True)
    for forbidden in ("VICTORY_OUTPUT", "VICTORY_WINDOW_MAX", "VICTORY_RENDER_SCALE",
                      "VICTORY_RENDER_1080P", "VICTORY_FULLSCREEN_RES"):
        assert forbidden not in env
    # 1.4.3 的 --fps 30 由 play.rs:372 写成 33333；启动器不再自带这个键。
    assert "VICTORY_FRAME_INTERVAL_US" not in env
    # 兼容档不再硬写 95。12 GB 卡开 FG 必须留五分之一显存，
    # 由 play.rs 自动（普通 86 / 开 FG 80）或 rtx_play_args 的 --set 80 决定。
    assert "VICTORY_TEXTURE_ROOM_PERCENT" not in env
    assert env["VICTORY_NATIVE_1440P"] == "1"
    assert env["VICTORY_MENU_RES"] == "1440"
    assert env["VICTORY_MENU_CONSOLE"] == "series-x"
    assert "VICTORY_BO_LOW_MEMORY" not in env
    assert env["VICTORY_MFG_UNLOCKER"] == "1"
    off_env = core.graphics_env(g, "series-x", {}, layer_id="nvidia",
                                compat=True, fg_mode="off")
    assert off_env["VICTORY_MFG_UNLOCKER"] == "1"
    assert off_env["VICTORY_MENU_FRAMEGEN"] == "0"
    sm = core.rtx_play_args(g, t, console="series-s", compat=True)
    assert sm[1] == "--series-s"



def test_play_args_4k_and_ultraperformance_mapping():
    g = dict(core.GRAPHICS_DEFAULT, output="3840x2160",
             dlss="ultraperformance", fps=0)
    a = core.rtx_play_args(g, core.RTX_TUNE_DEFAULT)
    assert "4k" in a
    assert "performance" in a
    assert "ultraperformance" not in a
    assert "1000" in a


def test_fsr3_only_with_dlss_and_2x():
    t = dict(core.RTX_TUNE_DEFAULT, fsr3_fg=True)
    g_off = dict(core.GRAPHICS_DEFAULT, dlss="off", framegen=0)
    a = core.rtx_play_args(g_off, t, dlss_hint="quality")
    # 1.4.3 实测：DLSS off + FSR3 不出帧；按本机推荐档抬到非 off 并明确下发 FSR。
    assert "--dlss" in a and "quality" in a
    assert "--fg-type" in a and "fsr" in a
    assert a[a.index("--framegen") + 1] == "2"
    g_on = dict(core.GRAPHICS_DEFAULT, dlss="quality", framegen=4)
    b = core.rtx_play_args(g_on, t)
    assert "--fg-type" in b and "fsr" in b
    assert b[b.index("--framegen") + 1] == "2"


def test_series_s_flag():
    a = core.rtx_play_args(core.GRAPHICS_DEFAULT, core.RTX_TUNE_DEFAULT,
                           console="series-s")
    assert "--series-s" in a


def test_compat_mfg_appends_framegen_only_when_selected():
    g = dict(core.GRAPHICS_DEFAULT, framegen=4)
    t = dict(core.RTX_TUNE_DEFAULT, fg_mode="mfg")
    a = core.rtx_play_args(g, t, console="series-x", compat=True, fg_mode="mfg")
    assert a[:7] == ["play", "--res", "1440", "--dlss", "quality",
                     "--fps", "30"]
    assert "--series-s" not in a
    assert a[a.index("--framegen") + 1] == "4"
    assert a[a.index("--fg-type") + 1] == "auto"
    # 开 FG 时显式给 80，而不是把 12 GB 卡压到 95。
    assert "VICTORY_TEXTURE_ROOM_PERCENT=80" in a
    assert "VICTORY_BO_LOW_MEMORY=1" not in a
    off = core.rtx_play_args(g, t, console="series-x", compat=True, fg_mode="off")
    assert "--framegen" not in off


class _Var:
    def __init__(self, value):
        self._v = value

    def get(self):
        return self._v


def test_rtx_collect_preserves_mfg_mode():
    # 画质页改纹理/预热会调用 _rtx_collect；不能把弹窗里选过的 MFG 打回 ask。
    import types
    import ui_app
    fake = types.SimpleNamespace(
        cfg={"rtx_tune": dict(core.RTX_TUNE_DEFAULT, fg_mode="mfg")},
        rtx_low_var=_Var(True), rtx_room_var=_Var("80%"),
        rtx_warm_var=_Var(True), rtx_preload_var=_Var(False),
        rtx_fsr3_var=_Var(False), _rtx_room_rev={"80%": 80, "自动": 0},
    )
    tune = ui_app.App._rtx_collect(fake)
    assert tune["fg_mode"] == "mfg"
    fake.rtx_fsr3_var = _Var(True)
    assert ui_app.App._rtx_collect(fake)["fg_mode"] == "fsr3"


def test_global_hotkey_conflict_is_real():
    a = global_hotkey.GlobalHotkey()
    b = global_hotkey.GlobalHotkey()
    r1 = a.register("F11")
    try:
        if not r1[0]:
            pytest.skip("F11 已被当前桌面其它程序占用：" + r1[1])
        r2 = b.register("F11")
        assert r2[0] is False
        assert "占用" in r2[1]
    finally:
        a.unregister()
        b.unregister()


def test_global_hotkey_key_map():
    assert global_hotkey.vk_for_key("f1") == 0x70
    assert global_hotkey.vk_for_key("F12") == 0x7B
    assert global_hotkey.vk_for_key("F13") == 0


def test_progress_json_roundtrip(tmp_path):
    p = tmp_path / "p.json"
    p.write_text(json.dumps({"pct": 42.5, "recv": 100, "total": 200,
                             "speed": 1024, "stage": "下载 x.dll",
                             "done": False, "ok": False}), encoding="utf-8")
    d = download_progress.read_progress(p)
    assert d["pct"] == 42.5
    assert d["done"] is False
    assert "42%" in download_progress.describe(d)
    p.write_text(json.dumps({"pct": 100, "done": True, "ok": True}),
                 encoding="utf-8")
    d = download_progress.read_progress(p)
    assert d["done"] is True and d["state"] == "done"
