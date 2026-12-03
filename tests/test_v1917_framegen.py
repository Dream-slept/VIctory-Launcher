# coding: utf8
"""V1.9.17 帧生成单一真源回归：同一模式只产出一组 env/args/F1。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core


def test_xemfg_6x_env_and_args_are_one_truth():
    env = core.frame_gen_env("xemfg_6x")
    assert env["VICTORY_MFG_UNLOCKER"] == "1"
    assert env["VICTORY_MENU_FG_TYPE"] == "auto"
    assert env["VICTORY_MENU_FRAMEGEN"] == "6"
    assert env["VICTORY_FRAMEGEN_X"] == "6"
    assert env["VICTORY_FSR_FRAMEGEN"] == "0"
    assert core.frame_gen_args("xemfg_6x") == [
        "--framegen", "6", "--fg-type", "auto"]


def test_fsr3_2x_env_forces_two_x():
    env = core.frame_gen_env("fsr3", 6)  # 现场旧配置：fsr3 + framegen=6
    assert env["VICTORY_MFG_UNLOCKER"] == "0"
    assert env["VICTORY_MENU_FG_TYPE"] == "fsr"
    assert env["VICTORY_MENU_FRAMEGEN"] == "2"
    assert env["VICTORY_FRAMEGEN_X"] == "2"
    assert env["VICTORY_FSR_FRAMEGEN"] == "1"
    assert core.frame_gen_args("fsr3", 6) == [
        "--framegen", "2", "--fg-type", "fsr"]


def test_f1_6x_parses_to_xemfg_6x(tmp_path):
    values = core.f1_env_for_mode("mfg", 6, "1440")
    assert values["VICTORY_MENU_FG_TYPE"] == "auto"
    assert values["VICTORY_MENU_FRAMEGEN"] == "6"
    assert core.mode_from_f1_settings(values) == "xemfg_6x"


def test_f1_actual_path_is_localappdata_victory(tmp_path, monkeypatch):
    # 引擎日志 VICTORY_MENU_FILE 指向 %LOCALAPPDATA%\victory\victory-settings.txt
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert core.f1_settings_home(None) == tmp_path / "victory"
    assert core.write_f1_settings(None, {"VICTORY_MENU_FRAMEGEN": "6"}) is True
    assert (tmp_path / "victory" / "victory-settings.txt").is_file()
    assert core.read_f1_settings(None)["VICTORY_MENU_FRAMEGEN"] == "6"


def test_compat_play_args_keep_f1_6x_not_default_4x():
    # RTX_COMPAT_DEFAULT 自带 framegen=4；UI 曾把它盖到 CLI 上，
    # 出现 UI/env=6x、CLI=--framegen 4 的混用。
    args = core.rtx_play_args({"framegen": 6, "dlss": "performance"},
                              {"fg_mode": "mfg"}, compat=True)
    assert "--framegen" in args
    assert args[args.index("--framegen") + 1] == "6"
    assert args[args.index("--fg-type") + 1] == "auto"


def test_graphics_guard_flags_mfg_without_multiplier():
    import graphics_guard as guard
    r = guard.audit({"dlss": "performance", "framegen": 0},
                    {"mode": "mfg"},
                    {"layer": "nvidia",
                     "rtx_tune": {"fg_mode": "mfg", "fsr3_fg": False},
                     "rtx_compat": True})
    codes = {i["code"] for i in r.get("issues", [])}
    assert "mfg_no_multiplier" in codes


def test_xemfg_env_carries_actual_unlocker_dll(tmp_path, monkeypatch):
    # X6 日志：只有 VICTORY_MFG_UNLOCKER_DLL 指向真实 DLL，引擎才会
    # “MFG Unlocker ... loaded”；只给 =1 时进程里根本没有 MFGUnlocker.dll。
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    dll = tmp_path / "victory" / "mfg-unlocker" / "MFGUnlocker.dll"
    dll.parent.mkdir(parents=True)
    dll.write_bytes(b"MZ")
    env = core.frame_gen_env_with_paths("xemfg_6x")
    assert env["VICTORY_MFG_UNLOCKER"] == "1"
    assert env["VICTORY_MFG_UNLOCKER_DLL"] == str(dll)
