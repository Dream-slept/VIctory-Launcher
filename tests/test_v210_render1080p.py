"""2.1.0：1080P 渲染 → 2560×1440 的配置与下发。"""
from victory_launcher import graphics_env, normalize_graphics


def test_render1080p_forces_2560_output_and_native_off():
    g = normalize_graphics({"output": "1920x1080", "native_1440p": True,
                            "upscale": "render1080p", "render_scale": 0.5})
    assert g["output"] == "2560x1440"
    assert g["native_1440p"] is False
    assert g["render_scale"] == 0.75
    assert g["upscale"] == "render1080p"


def test_render1080p_env_has_single_upscale_chain():
    g = normalize_graphics({"upscale": "render1080p", "native_1440p": True})
    env = graphics_env(g, "series-x", custom_window=True)
    assert env["VICTORY_OUTPUT"] == "2560x1440"
    assert env["VICTORY_RENDER_1080P"] == "1"
    assert "VICTORY_RENDER_SCALE" not in env
    assert "VICTORY_FFX_SCALE" not in env
    assert "VICTORY_NATIVE_1440P" not in env


def test_off_keeps_manual_scale():
    g = normalize_graphics({"upscale": "off", "render_scale": 0.67})
    env = graphics_env(g, "series-x", custom_window=True)
    assert env["VICTORY_RENDER_SCALE"] == "0.670"
    assert "VICTORY_RENDER_1080P" not in env
