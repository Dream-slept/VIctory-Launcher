"""V1.9.19 回归：fg_support 调用约定 + 自动档 FSR 优先。

覆盖现场崩点：
    AttributeError: module 'fg_support' has no attribute
    'ensure_lossless_game_profile'
以及 TypeError: launch_lossless() got an unexpected keyword 'confirm_timeout'。
"""
from __future__ import annotations

import inspect
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fg_support
import hardware_autoconfig as hw


def test_ensure_lossless_game_profile_exists_and_signature():
    fn = getattr(fg_support, "ensure_lossless_game_profile", None)
    assert callable(fn), "ui_app 依赖的 ensure_lossless_game_profile 不存在"
    params = inspect.signature(fn).parameters
    for name in ("game_exe", "game_dir", "multiplier", "capture_api",
                 "auto_scale", "restart_if_running"):
        assert name in params, f"缺少 ui_app 传入的参数 {name}"


def test_launch_lossless_accepts_confirm_timeout_and_returns_window():
    params = inspect.signature(fg_support.launch_lossless).parameters
    assert "confirm_timeout" in params
    res = fg_support.launch_lossless(path=str(Path(tempfile.gettempdir()) /
                                             "definitely_missing_lsfg.exe"))
    assert res["ok"] is False and res["window"] is False


def test_ensure_profile_writes_threshold_on_copy_only():
    """只改 base_framerate_threshold，其他键原样保留，并留 .bak。"""
    src = Path(tempfile.gettempdir()) / "v119_profile_src.ini"
    src.write_text(
        "[rendering]\nflush = 1\n\n[lsfg]\nui_detection_rate = 1\n"
        "base_framerate_threshold = 10\n\n[fps_counter]\nscale = 1.0\n",
        encoding="utf-8")
    dry = fg_support.ensure_lossless_game_profile(
        multiplier=2, write=False, ini_path=str(src))
    assert dry["written"] is False
    assert "base_framerate_threshold = 10" in src.read_text(encoding="utf-8")

    res = fg_support.ensure_lossless_game_profile(
        multiplier=2, write=True, ini_path=str(src))
    assert res["ok"] and res["written"] is True
    text = src.read_text(encoding="utf-8")
    assert "base_framerate_threshold = 5" in text
    assert "flush = 1" in text and "ui_detection_rate = 1" in text
    assert src.with_suffix(".ini.victory.bak").is_file()

    again = fg_support.ensure_lossless_game_profile(
        multiplier=2, write=True, ini_path=str(src))
    assert again["already"] is True


ROWS_3080 = [
    ["系统", "Windows 10（较新版本）（build 19045）", "ok", ""],
    ["CPU", "12th Gen Intel(R) Core(TM) i7-12700KF", "ok", ""],
    ["显卡（独显）", "NVIDIA GeForce RTX 3080 · 驱动 32.0.16.2140", "ok", "足够 · 12 GB"],
    ["内存", "32 GB · 3600 MHz", "ok", ""],
]


def test_rtx30_auto_plan_uses_fsr_without_lsfg_fallback():
    plan = hw.plan_for_rows(
        ROWS_3080,
        lsfg_exe=r"E:\启动器\Lossless Scaling 3.2.2\LosslessScaling.exe",
        display_refresh=60, fsr_available=True, dlss_available=True)
    assert plan["fg_mode"] == "fsr3"
    assert plan["framegen"] == 2
    assert plan["rtx_tune"]["fsr3_fg"] is True
    assert plan["external_fg"]["mode"] == "off", "LSFG 不能抢在 FSR 前面"
    assert plan["external_fg"]["fallback"] == "off", "LSFG 不参与自动兜底"
    assert plan["fg_priority"] == "fsr3"
    assert plan["rtx_compat"] is True
    # 60Hz 屏 + 内置 2×：基帧应是 30，插帧后才到 60；旧的固定 60 会变成 120。
    assert plan["graphics"]["fps"] == 30
    assert "LSFG 不参与自动兜底" in hw.summary_text(plan)


def test_rtx30_without_lsfg_still_fsr_first(monkeypatch):
    # build_plan 会主动 find_lsfg() 找安装路径；要测“真没有 LSFG”必须把发现函数置空。
    monkeypatch.setattr(hw, "find_lsfg", lambda *a, **k: "")
    plan = hw.plan_for_rows(ROWS_3080, lsfg_exe="", display_refresh=60,
                            fsr_available=True, dlss_available=True)
    assert plan["fg_mode"] == "fsr3"
    assert plan["external_fg"]["mode"] == "off"
    assert plan["external_fg"]["fallback"] == "off"
    assert plan["fg_priority"] == "fsr3"


def test_rtx30_without_fsr_does_not_auto_enable_lsfg():
    plan = hw.plan_for_rows(
        ROWS_3080,
        lsfg_exe=r"E:\启动器\Lossless Scaling 3.2.2\LosslessScaling.exe",
        display_refresh=60, fsr_available=False, dlss_available=True)
    assert plan["fg_mode"] == "off"
    assert plan["framegen"] == 0
    assert plan["external_fg"]["mode"] == "off"
    assert plan["external_fg"]["fallback"] == "off"
    assert plan["fg_priority"] == "native"


def test_fsr_failure_no_longer_auto_switches_to_lsfg():
    """V1.9.29：用户明确要求“LSFG 不用保底，只在用户自己选择打开时打开”。

    旧的自动 FSR3→LSFG 降级必须整段消失；这里断言的是“不替用户改”，
    任何一条回退到自动改配置都会让这条测试失败。
    """
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    start = src.index("def _fg_fallback")
    end = src.index("def _probe_fg_runtime", start)
    block = src[start:end]
    assert 'if cur_mode == "fsr3"' not in block, "不允许再按模式自动降级"
    assert 'ext["mode"] = "lsfg"' not in block, "不允许自动切到 LSFG"
    assert "_kill_launch_tree_silent" not in block, "不允许替用户杀游戏"
    assert "after(6000" not in block, "不允许自动重启"
    assert "不自动改设置" in block
