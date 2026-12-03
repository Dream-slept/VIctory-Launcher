# coding: utf8
"""V1.9.40：下载脚本必须能从单文件包 _MEIPASS 找到；Shift/Ctrl 必须写左右修饰键码。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


def test_component_script_resolves_from_frozen_meipass(monkeypatch, tmp_path):
    scripts = tmp_path / "assets" / "scripts"
    scripts.mkdir(parents=True)
    target = scripts / "get-amd-fsr.ps1"
    target.write_text("# test\n", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert core.asset("scripts/get-amd-fsr.ps1") == target


def test_component_downloader_is_in_source():
    # NVIDIA 改成进程内 Python 下载器，避免杀软把 ps1 当下载者木马。
    assert core.asset("scripts/get-amd-fsr.ps1").is_file()
    assert (ROOT / "nvidia_sdk_install.py").is_file()


def test_component_script_uses_asset_lookup_not_exe_side_only():
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    assert 'asset("scripts/" + name)' in src
    assert 'app_dir() / "assets" / "scripts" / name' not in src


def test_shift_and_ctrl_use_left_right_virtual_keys():
    keys = dict(core.DEFAULT_KEYS["game"])
    assert core.engine_key_codes("Shift") == [0xA0, 0xA1]
    assert core.engine_key_codes("Ctrl") == [0xA2, 0xA3]
    text = core.engine_keymap_text(keys, True)
    assert "160,161=L3" in text, "Shift 必须写成左右 Shift，引擎过滤通用 16"
    assert "162,163=B" in text, "Ctrl 必须写成左右 Ctrl，引擎过滤通用 17"
    assert "\n16=L3" not in text
    assert "\n17=B" not in text


def test_other_keys_stay_single_code():
    text = core.engine_keymap_text(core.DEFAULT_KEYS["game"], True)
    assert "82=X" in text      # R 换弹（VK_R=0x52）
    assert "88=X" not in text  # 不能回到旧错误键码 X=88
    assert "67=X" not in text  # 不能回到旧错误键码 C=67
    assert "32=A" in text      # Space 跳跃
