# coding: utf8
"""V1.9.41：页面文件、显卡四路探测与 3fps 安全档约定。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import hardware_autoconfig as ha  # noqa: E402
import pagefile_setup as pf  # noqa: E402
import play_log_diag as diag  # noqa: E402
import victory_launcher as core  # noqa: E402


def test_pagefile_only_targets_internal_ssd():
    info = {
        "candidates": [
            {"drive": "D:", "eligible": False, "reasons": ["机械盘"]},
            {"drive": "E:", "eligible": True, "root": "E:\\"},
            {"drive": "C:", "eligible": True, "root": "C:\\", "is_system": True},
        ]
    }
    assert pf.choose_target(info, r"E:\Games\GTA6")["drive"] == "E:"
    assert pf.choose_target(info, r"F:\Games\GTA6")["is_system"] is True
    assert pf.PAGEFILE_MB == 20480
    assert pf.RAM_LIMIT_GB == 16.5
    assert pf.MIN_FREE_GB == 22.0


def test_pagefile_script_keeps_utf8_bom():
    raw = (ROOT / "assets" / "scripts" / "pagefile_set.ps1").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "Windows PowerShell 5.1 需要 UTF-8 BOM"
    text = raw.decode("utf-8-sig")
    assert "MediaType" in text and "NVMe" in text
    assert "[switch]$DryRun" in text


def test_play_log_critical_safe_plan():
    log = ROOT / "_pytest_tmp_1941_victory-nvidia-play.log"
    log.write_text(
        "adapter=AMD Radeon RX 9070 GRE own_memory_mb=12119\n"
        "VICTORY_MENU_RES=1440 VICTORY_NATIVE_1440P=1\n"
        "VICTORY_MENU_DLSS=off VICTORY_THIN=1 VICTORY_THIN_THREADS=12\n"
        "VICTORY_DLSS=1 --dlss performance\n"
        "3.3 fps, 305.8 ms/frame\n"
        "the texture queue's room: 10533 MB in use - 1647 MB free in texture blocks "
        "+ 0 MB kept for card copies + 664 MB kept for render targets "
        "= 9550 MB against a line of 9331 MB (92.4% of a budget of 10099 MB): no room\n"
        "textures picked by index: 49635 uploaded so far (3511.0 MB), 40562 waiting\n"
        "pipelines known from earlier runs pipelines=0 shaders=0\n"
        "dropped 1488 without a host pipeline (894 being made)\n"
        "list calls translated by threads of ours per frame (VICTORY_THIN): 23617 in 768.9 ms\n",
        encoding="utf-8",
    )
    try:
        parsed = diag.parse_log(log)
        result = diag.diagnose(parsed, layer_id="nvidia")
        assert parsed["vendor"] == "AMD"
        assert parsed["layer"] == "nvidia"
        assert parsed["no_room"] is True
        assert parsed["textures_waiting"] == 40562
        assert result["severity"] == "critical"
        assert result["safe_plan"] == {
            "console": "series-s", "output": "1920x1080", "texture_room": 82,
            "texture_budget_mb": 8192, "render_scale": 0.67, "native_1440p": False,
            "dlss": "off", "fsr": "off", "framegen": 0, "thin": 1,
            "low_memory": False,
        }
    finally:
        log.unlink(missing_ok=True)


def test_amd_12gb_without_upscale_gets_safe_profile():
    rows = [
        ["CPU", "AMD Ryzen 7 7800X3D（8 核 16 线程 · 4200 MHz）", "", ""],
        ["显卡", "AMD Radeon RX 9070 GRE", "", "足够 · 12 GB"],
        ["内存", "32 GB", "", ""],
        ["系统", "Windows 11", "", ""],
    ]
    hw = ha.parse_hw_rows(
        rows,
        gpu_best={"name": "AMD Radeon RX 9070 GRE", "vendor": "AMD",
                  "vram_gb": 12.0, "width": 2560, "height": 1440, "refresh": 240},
        display={"width": 2560, "height": 1440, "refresh": 240},
    )
    plan = ha.build_plan(hw, display_refresh=240,
                         dlss_available=False, fsr_available=False)
    assert hw["tier"] == "high" and hw["model_number"] == "RX 9070 GRE"
    assert plan["console"] == "series-s"
    assert plan["rtx_compat"] is False
    assert plan["graphics"]["output"] == "1920x1080"
    assert plan["graphics"]["native_1440p"] is False
    assert plan["graphics"]["dlss"] == "off"
    assert plan["graphics"]["framegen"] == 0
    assert plan["rtx_tune"]["texture_room"] == 82
    assert plan["rtx_tune"]["texture_budget_mb"] == 8192
    assert plan["fg_mode"] == "off"
    assert plan["graphics"]["framegen"] == 0
    assert plan["external_fg"]["mode"] in ("off", "lsfg")


def test_critical_log_overrides_any_recommendation():
    hw = {"gpu": "NVIDIA GeForce RTX 3080", "vendor": "NVIDIA", "series": 30,
          "tier": "high", "vram_gb": 12.0, "ram_gb": 32.0,
          "model_number": "RTX 3080", "laptop": False}
    log = {"severity": "critical", "safe_plan": {"console": "series-s"}}
    plan = ha.build_plan(hw, dlss_available=True, fsr_available=True, last_log=log)
    assert plan["console"] == "series-s"
    assert plan["rtx_compat"] is False
    assert plan["graphics"]["output"] == "1920x1080"
    # 严重日志先关帧生成，但不能把 DLSS 一起判死；保留性能档拉基帧。
    assert plan["graphics"]["dlss"] == "performance"
    assert plan["fsr"] == "off"
    assert plan["fg_mode"] == "off"
    assert plan["external_fg"]["mode"] == "off"


def test_rtx4060_laptop_critical_keeps_dlss_performance():
    hw = {"gpu": "NVIDIA GeForce RTX 4060 Laptop GPU", "vendor": "NVIDIA",
          "series": 40, "tier": "mid", "vram_gb": 8.0, "ram_gb": 32.0,
          "model_number": "RTX 4060", "laptop": True,
          "display_width": 1920, "display_height": 1080, "display_refresh": 60}
    log = {"severity": "critical", "safe_plan": {"console": "series-s"}}
    plan = ha.build_plan(hw, dlss_available=True, fsr_available=True, last_log=log)
    assert plan["console"] == "series-s"
    assert plan["graphics"]["output"] == "1920x1080"
    assert plan["graphics"]["dlss"] == "performance"
    assert plan["graphics"]["framegen"] == 0
    assert plan["dlss_profile"]["mode"] == "performance"
    assert plan["external_fg"]["mode"] == "off"


def test_rtx_tune_budget_clamp_and_f1_purge_keys():
    tune = core.normalize_rtx_tune({"texture_budget_mb": 999999})
    assert tune["texture_budget_mb"] == 24576
    assert core.normalize_rtx_tune({"texture_budget_mb": -5})["texture_budget_mb"] == 0
    assert "VICTORY_MENU_DLSS" in core.F1_PURGE_KEYS
    assert "VICTORY_MENU_FPS" in core.F1_PURGE_KEYS
    assert "VICTORY_THIN" in core.F1_PURGE_KEYS
    assert "VICTORY_MENU_DLSS" not in core.RTX_COMPAT_ENV
    assert "VICTORY_MENU_FPS" not in core.RTX_COMPAT_ENV
