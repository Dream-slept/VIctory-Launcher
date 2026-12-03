import json
from pathlib import Path

import hardware_autoconfig as ha
import victory_launcher as core


def _hw(**kw):
    base = {
        "vendor": "NVIDIA", "series": 40, "vram_gb": 12, "ram_gb": 32,
        "tier": "high", "gpu": "NVIDIA GeForce RTX 4070", "laptop": False,
        "display_width": 1920, "display_height": 1080, "display_refresh": 60,
    }
    base.update(kw)
    return base


def test_pick_output_matches_display_aspect():
    assert ha._pick_output(_hw(display_width=1920, display_height=1080,
                               vram_gb=8)) == "1920x1080"
    assert ha._pick_output(_hw(display_width=2560, display_height=1080,
                               vram_gb=12)) == "2560x1080"
    assert ha._pick_output(_hw(display_width=2560, display_height=1440,
                               vram_gb=12)) == "2560x1440"
    assert ha._pick_output(_hw(display_width=3840, display_height=2160,
                               vram_gb=16)) == "3840x2160"


def test_16gb_ram_is_not_low_memory():
    plan = ha.build_plan(_hw(ram_gb=15.8, vram_gb=8, tier="mid",
                             gpu="NVIDIA GeForce RTX 4060",
                             display_width=1920, display_height=1080),
                         dlss_available=True, fsr_available=False)
    assert plan["rtx_tune"]["low_memory"] is False
    assert plan["graphics"]["output"] == "1920x1080"


def test_render1080p_uses_engine_res_enum():
    g = core.normalize_graphics({"output": "2560x1440", "upscale": "render1080p"})
    assert core.menu_res_for_launch(g) == "1080to1440"
    args = core.rtx_play_args(g, {}, console="series-x", compat=False)
    i = args.index("--res")
    assert args[i + 1] == "1080to1440"
    env = core.graphics_env(g, "series-x", layer_id="nvidia")
    assert env["VICTORY_RENDER_1080P"] == "1"
    assert env["VICTORY_OUTPUT"] == "2560x1440"
    assert "VICTORY_RENDER_SCALE" not in env
    assert "VICTORY_NATIVE_1440P" not in env


def test_save_json_config_never_uses_stale_cache(tmp_path):
    p = tmp_path / "config.json"
    assert core.save_json(p, {"a": 1})
    p.write_text(json.dumps({"a": 999}), encoding="utf-8")
    assert core.save_json(p, {"a": 1})
    assert json.loads(p.read_text(encoding="utf-8"))["a"] == 1


def test_save_json_detects_external_change(tmp_path):
    p = tmp_path / "other.json"
    assert core.save_json(p, {"a": 1})
    p.write_text(json.dumps({"a": 2}), encoding="utf-8")
    assert core.save_json(p, {"a": 1})
    assert json.loads(p.read_text(encoding="utf-8"))["a"] == 1


def test_performance_profile_is_720p_and_low():
    plan = ha.build_plan(_hw(vram_gb=8, ram_gb=16, tier="mid",
                             gpu="NVIDIA GeForce RTX 4060"),
                         dlss_available=True, fsr_available=False,
                         profile="performance")
    assert plan["graphics"]["output"] == "1280x720"
    # 性能档固定 30% 渲染、帧率不限制（fps=0），不再用 62.5%。
    assert plan["graphics"]["render_scale"] == 0.30
    assert plan["graphics"]["fps"] == 0
    assert plan["graphics"]["dlss"] == "ultraperformance"
    assert plan["console"] == "series-s"
    assert plan["rtx_tune"]["low_memory"] is True
    assert plan["graphics"]["ray_tracing"] is False
    assert plan["graphics"]["join_parts"] is True


def test_trainer_hotkey_is_global_and_not_foreground_gated():
    src = (Path(__file__).resolve().parents[1] / "trainer_src" / "src" / "app.cpp").read_text(
        encoding="utf-8", errors="ignore")
    assert "RegisterHotKey(window_, kHotkeyId" in src
    assert "WM_HOTKEY" in src
    # 不再有 in_game 变量/门槛；桌面呼出直接 open(game)。
    assert "const bool in_game" not in src
    assert "else if (toggle_pressed)" in src
