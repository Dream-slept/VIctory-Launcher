# coding: utf8
"""V1.9.44：关闭回调、XeSS 回退、40/50 DLSS、虚拟内存窗口与 FSR 扫描。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import fsr_scan  # noqa: E402
import hardware_autoconfig as ha  # noqa: E402
import play_log_diag as diag  # noqa: E402
import ui_app  # noqa: E402
import victory_launcher as vl  # noqa: E402


def _hw(vendor: str, series: int, gpu: str) -> dict:
    return {"vendor": vendor, "series": series, "gpu": gpu, "vram_gb": 8,
            "ram_gb": 32, "tier": f"RTX {series}" if vendor == "NVIDIA" else "",
            "model_number": gpu.split()[-1]}


def test_rtx_40_50_keep_dlss_even_when_components_missing():
    for series, expected in ((40, "performance"), (50, "balanced")):
        hw = _hw("NVIDIA", series, f"NVIDIA GeForce RTX {series}60")
        plan = ha.build_plan(hw, dlss_available=False, fsr_available=False)
        assert plan["graphics"]["dlss"] == expected
        assert plan["graphics"]["framegen"] in (2, 3, 4, 5, 6)
        assert plan["dlss_hw_supported"] is True
        assert plan["dlss_missing"] is True


def test_gta6_xbox_package_uses_series_x_even_8gb_laptop():
    hw = _hw("NVIDIA", 40, "NVIDIA GeForce RTX 4060 Laptop GPU")
    hw.update({"ram_gb": 32, "width": 1920, "height": 1080, "laptop": True})
    normal = ha.build_plan(hw, dlss_available=True, fsr_available=True,
                           series_x_package=True)
    assert normal["console"] == "series-x"
    assert normal["graphics"]["output"] == "1920x1080"
    assert normal["graphics"]["dlss"] == "performance"
    assert normal["graphics"]["framegen"] == 2
    critical = ha.build_plan(
        hw, dlss_available=True, fsr_available=True, series_x_package=True,
        last_log={"severity": "critical", "safe_plan": {"console": "series-s"}})
    assert critical["console"] == "series-x"
    assert critical["graphics"]["dlss"] == "performance"
    assert critical["graphics"]["framegen"] == 0


def test_auto_rules_paragraph_removed():
    source = (ROOT / "ui_app.py").read_text(encoding="utf-8", errors="ignore")
    assert "规则：插帧按 FSR 优先" not in source


def test_auto_low_memory_when_ram_16_or_less():
    # 16GB（含 15.8GiB 读数）不再误开省内存；8GB/12GB 仍然开。
    for ram, expected in ((8, True), (12, True), (15.8, False),
                          (16, False), (16.1, False), (32, False)):
        hw = _hw("NVIDIA", 40, "NVIDIA GeForce RTX 4060 Laptop GPU")
        hw["ram_gb"] = ram
        hw["width"] = 1920
        hw["height"] = 1080
        hw["laptop"] = True
        plan = ha.build_plan(hw, dlss_available=True, fsr_available=True)
        assert plan["rtx_tune"]["low_memory"] is expected, (ram, plan["rtx_tune"])


def test_original_compat_label_has_no_engine_version():
    source = (ROOT / "ui_app.py").read_text(encoding="utf-8", errors="ignore")
    assert "原版兼容档（series-x" in source
    assert "原版 1.4.3 兼容档" not in source


def test_rtx_30_without_dlss_stays_safe():
    hw = _hw("NVIDIA", 30, "NVIDIA GeForce RTX 3060")
    plan = ha.build_plan(hw, dlss_available=False, fsr_available=False)
    assert plan["graphics"]["dlss"] == "off"
    assert plan["graphics"]["framegen"] == 0


def test_dlss_recommendation_is_profile_driven_not_blanket_quality():
    cases = [
        ("RTX 5090", 32, "quality"),
        ("RTX 5080", 16, "quality"),
        ("RTX 5070 Ti", 16, "quality"),
        ("RTX 5070", 12, "quality"),
        ("RTX 5060 Ti", 16, "balanced"),
        ("RTX 5060 Ti", 8, "balanced"),
        ("RTX 5060", 8, "balanced"),
        ("RTX 5050", 8, "performance"),
        ("RTX 4090", 24, "quality"),
        ("RTX 4060", 8, "performance"),
    ]
    for model, vram, expected in cases:
        hw = _hw("NVIDIA", 50 if model.startswith("RTX 50") else 40,
                 f"NVIDIA GeForce {model}")
        hw["vram_gb"] = vram
        plan = ha.build_plan(hw, dlss_available=False, fsr_available=False)
        assert plan["graphics"]["dlss"] == expected, (model, plan["graphics"]["dlss"])
        assert plan["dlss_profile"]["mode"] == expected, model


def test_rtx_50_framegen_is_per_sku_not_blanket_4x():
    cases = [
        ("RTX 5090", 32, 6),
        ("RTX 5080", 16, 6),
        ("RTX 5070 Ti", 16, 5),
        ("RTX 5070", 12, 5),
        ("RTX 5060 Ti", 16, 4),
        ("RTX 5060 Ti", 8, 3),
        ("RTX 5060", 8, 3),
        ("RTX 5050", 8, 2),
    ]
    for model, vram, expected in cases:
        hw = _hw("NVIDIA", 50, f"NVIDIA GeForce {model}")
        hw["vram_gb"] = vram
        plan = ha.build_plan(hw, dlss_available=False, fsr_available=False)
        assert plan["framegen"] == expected, (model, vram, plan["framegen"])
        assert plan["fg_mode"] == "mfg"


def test_rtx_40_framegen_is_per_sku_and_capped_at_2x():
    for model in ("RTX 4090", "RTX 4080", "RTX 4070 Ti",
                  "RTX 4070", "RTX 4060 Ti", "RTX 4060"):
        plan = ha.build_plan(_hw("NVIDIA", 40, f"NVIDIA GeForce {model}"),
                             dlss_available=False, fsr_available=False)
        assert plan["framegen"] == 2, model
        assert plan["fg_mode"] == "dlss"


def test_laptop_50_series_drops_a_step():
    hw = _hw("NVIDIA", 50, "NVIDIA GeForce RTX 5070 Ti Laptop GPU")
    hw["laptop"] = True
    hw["vram_gb"] = 12
    plan = ha.build_plan(hw, dlss_available=False, fsr_available=False)
    assert plan["framegen"] == 4
    assert plan["nvidia_fg"]["laptop"] is True




def test_xess_has_builtin_fallback_component():
    comp = ui_app.XESS_COMPONENT
    assert comp["id"] == "xess-runtime"
    assert len(comp["sha256"]) == 64
    assert comp["fallback_sdk"]["urls"]
    source = (ROOT / "ui_app.py").read_text(encoding="utf-8", errors="ignore")
    assert "XeSS 清单缺失" not in source


def test_component_prompt_is_centered_before_modal():
    source = (ROOT / "ui_app.py").read_text(encoding="utf-8", errors="ignore")
    block = source.split("def _show_component_prompt", 1)[1].split("def _prompt_missing_components", 1)[0]
    assert "center_dialog(dlg, self)" in block
    assert block.index("center_dialog(dlg, self)") < block.index("show_modal(dlg, self")


def test_play_diag_fps_color_thresholds():
    app = ui_app.App.__new__(ui_app.App)
    # critical 是硬错误（exe 非零售、OOM、设备移除等），
    # 不能因为日志里还残留 20fps 就染绿；只有 warn 才按 15fps 分界。
    assert app._diag_fps_color({"fps": 20}, "critical") == ui_app.RED
    assert app._diag_fps_color({"fps": 15}, "warn") == ui_app.GREEN
    assert app._diag_fps_color({"fps": 14}, "warn") == ui_app.GOLD
    assert app._diag_fps_color({"fps": 10}, "warn") == ui_app.GOLD
    assert app._diag_fps_color({"fps": 9.9}, "warn") == ui_app.RED
    assert app._diag_fps_color({}, "critical") == ui_app.RED


def test_play_diag_clear_ignores_same_log_only():
    import os
    import tempfile

    app = ui_app.App.__new__(ui_app.App)
    app.cfg = {}
    fd, path = tempfile.mkstemp(prefix="victory_diag_", suffix=".log")
    os.close(fd)
    try:
        assert app._diag_cleared(path) is False
        meta = app._diag_log_meta(path)
        app.cfg["play_diag_cleared"] = meta
        assert app._diag_cleared(path) is True
        # 同一路径被新日志覆盖（mtime 变化）后必须重新读取，不能被旧标记永久屏蔽。
        stamp = float(meta.get("mtime") or 0) + 5
        os.utime(path, (stamp, stamp))
        assert app._diag_cleared(path) is False
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def test_auto_dlss_survives_restart_migration():
    source = (ROOT / "ui_app.py").read_text(encoding="utf-8", errors="ignore")
    assert 'not self.cfg.get("dlss_user_pick") and not self.cfg.get("dlss_auto_pick")' in source
    apply_block = source.split("def _apply_auto_plan", 1)[1].split("def _video_changed", 1)[0]
    assert 'self.cfg["dlss_auto_pick"] = 1' in apply_block
    assert 'self.cfg["dlss_auto_profile"]' in apply_block


def test_crash_guard_does_not_auto_enable_lsfg():
    source = (ROOT / "ui_app.py").read_text(encoding="utf-8", errors="ignore")
    block = source.split("def _disable_internal_fg_for_crash", 1)[1].split(
        "def _write_crash_diag", 1)[0]
    assert '"mode": "lsfg"' not in block
    assert "ext = fg.normalize_external" in block


def test_pagefile_dialog_is_compact():
    source = (ROOT / "ui_app.py").read_text(encoding="utf-8", errors="ignore")
    block = source.split("class PagefileDialog", 1)[1].split("def _build", 1)[0]
    assert "min(640" in block and "min(460" in block
    assert "min(760" not in block


def test_missing_game_guide_is_not_draggable():
    source = (ROOT / "ui_app.py").read_text(encoding="utf-8", errors="ignore")
    block = source.split("class GameGuideOverlay", 1)[1].split("class ", 1)[0]
    build = block.split("def _build", 1)[1]
    assert "ButtonPress-1" not in build
    assert "B1-Motion" not in build
    assert "self._start_drag" not in build


def test_fsr_fixed_directory_detection():
    p = ROOT.parent / "RELEASE" / "bin" / "nvidia" / "fidelityfx"
    if p.is_dir():
        assert fsr_scan.dir_complete(p) is True
        res = fsr_scan.find_fsr(roots=[ROOT.parent / "RELEASE"], deep=False)
        assert res["ok"] is True and res["stage"] == "fixed"


def test_loading_device_removed_is_critical_and_uses_low_vram_plan(tmp_path):
    log = tmp_path / "victory-nvidia-play-loading.log"
    log.write_text(
        "adapter=NVIDIA GeForce RTX 3050 Laptop GPU own_memory_mb=3977\n"
        "VICTORY_MENU_DLSS=off\n"
        "60.1 fps, 16.6 ms/frame\n"
        "the card has 4023 MB in use of a budget of 3143 MB and a copy is made "
        "up to 3048 MB; the copies made hold 607 MB of at most 608 MB; "
        "672 buffers turned down so far (328 MB), frame 2929\n"
        "the texture queue's room: 3975 MB in use - 0 MB free in texture blocks "
        "+ 607 MB kept for card copies + 82 MB kept for render targets "
        "= 3664 MB against a line of 2139 MB (70.0% of a budget of 3057 MB): no room\n"
        "GPU 设备实例已经暂停。使用 GetDeviceRemovedReason 以确定相应的措施。 (0x887A0005)\n"
        "ERROR victory_gpu::draw: the host device went while buffer views of the heap were made\n",
        encoding="utf-8",
    )
    info = diag.parse_log(log)
    assert info["device_removed"] is True
    assert info["vram_over_budget"] is True
    assert info["vram_used_mb"] == 4023 and info["vram_budget_mb"] == 3143
    result = diag.diagnose(info, hw={"gpu": "NVIDIA GeForce RTX 4060 Laptop GPU",
                                     "vram_gb": 8}, layer_id="nvidia")
    assert result["severity"] == "critical"
    assert result["safe_plan"]["console"] == "series-s"
    assert result["safe_plan"]["texture_room"] == 60
    assert result["safe_plan"]["texture_budget_mb"] == 3072
    assert any("没有选中独显" in x for x in result["reasons"])


def test_gta6_xbox_package_on_4gb_uses_series_s_budget():
    hw = {"vendor": "NVIDIA", "series": 30,
          "gpu": "NVIDIA GeForce RTX 3050 Laptop GPU", "vram_gb": 3.9,
          "ram_gb": 32, "tier": "entry", "laptop": True}
    plan = ha.build_plan(hw, dlss_available=True, fsr_available=True,
                         series_x_package=True)
    assert plan["console"] == "series-s"
    assert plan["rtx_tune"]["texture_budget_mb"] == 3072
    assert plan["rtx_tune"]["texture_room"] == 60
    assert plan["graphics"]["framegen"] == 0 or plan["fg_mode"] == "fsr3"


def test_adapter_name_is_forwarded_to_nvidia_engine():
    g = {"output": "1920x1080", "window_max": "none", "fps": 60,
         "render_scale": 0.67, "ray_tracing": False, "constant_ambient": True,
         "texture_fix": True, "skin_fix": False, "port_constants": True,
         "port_cbv": True, "join_parts": True, "dlss": "performance",
         "framegen": 0}
    env = vl.graphics_env(g, "series-x", {}, layer_id="nvidia",
                          adapter_name="NVIDIA GeForce RTX 4060 Laptop GPU")
    assert env["VICTORY_ADAPTER"] == "NVIDIA GeForce RTX 4060 Laptop GPU"
    assert "VICTORY_ADAPTER" not in vl.graphics_env(
        g, "series-x", {}, layer_id="nvidia")


def test_crash_diag_is_red_even_if_log_still_reports_60fps():
    app = ui_app.App.__new__(ui_app.App)
    assert app._diag_fps_color(
        {"fps": 60.1, "device_removed": True}, "critical") == ui_app.RED
    assert app._diag_fps_color(
        {"fps": 60.1, "vram_over_budget": True}, "warn") == ui_app.RED
    assert app._diag_fps_color({"fps": 20}, "critical") == ui_app.RED
