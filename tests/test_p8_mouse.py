# coding: utf8
"""V1.9.13 P2：鼠标关整条走完境、灵敏度 5.0、DPI 绝对拖动。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import ui_app  # noqa: E402


class MouseEnvTest(unittest.TestCase):
    def test_disabled_mouse_has_no_warp_toggle_capture(self):
        env = ui_app.mouse_launch_env({"enabled": False})
        for key in ("VICTORY_MOUSE", "VICTORY_MOUSE_CAPTURE",
                    "VICTORY_MOUSE_WARP", "VICTORY_MOUSE_TOGGLE",
                    "VICTORY_MOUSE_HIDE", "VICTORY_MOUSE_RATE"):
            self.assertEqual(env[key], "0", key)
        self.assertNotIn("VICTORY_MOUSE_WARP=1", [f"{k}={v}" for k, v in env.items()])

    def test_enabled_mouse_uses_config_values(self):
        env = ui_app.mouse_launch_env({
            "enabled": True, "toggle": False, "hide": False, "rate": False,
            "sens": 5.0, "menu_sens": 3.0,
        })
        self.assertEqual(env["VICTORY_MOUSE"], "1")
        self.assertEqual(env["VICTORY_MOUSE_CAPTURE"], "1")
        self.assertEqual(env["VICTORY_MOUSE_WARP"], "1")
        self.assertEqual(env["VICTORY_MOUSE_TOGGLE"], "0")
        self.assertEqual(env["VICTORY_MOUSE_HIDE"], "0")
        self.assertEqual(env["VICTORY_MOUSE_RATE"], "0")
        self.assertEqual(env["VICTORY_MOUSE_SENS"], "5.000")
        self.assertEqual(env["VICTORY_MOUSE_MENU_SENS"], "3.000")

    def test_out_of_range_sensitivity_falls_back_with_log(self):
        logs = []
        env = ui_app.mouse_launch_env(
            {"enabled": True, "sens": 99, "menu_sens": -1},
            log=lambda text, level="dim": logs.append((level, text)))
        self.assertEqual(env["VICTORY_MOUSE_SENS"], "0.080")
        self.assertEqual(env["VICTORY_MOUSE_MENU_SENS"], "0.200")
        self.assertEqual(len([1 for level, _ in logs if level == "warn"]), 2)

    def test_defaults_are_unchanged(self):
        env = ui_app.mouse_launch_env({"enabled": True})
        self.assertEqual(env["VICTORY_MOUSE_SENS"], "0.080")
        self.assertEqual(env["VICTORY_MOUSE_MENU_SENS"], "0.200")


class DragTargetTest(unittest.TestCase):
    def test_200_moves_no_downward_drift_at_three_dpi(self):
        start_left, start_top = 120, 80
        start_x, start_y = 500, 300
        for dpi in (96, 120, 144):
            scale = dpi / 96.0
            y = start_top
            for i in range(1, 201):
                # 鼠标每帧下移 6 个物理像素；目标始终是起点 + 绝对位移。
                cur_x = start_x + int(round(6 * scale))
                cur_y = start_y + int(round(6 * scale * i))
                _, y = ui_app.App._drag_target(
                    start_left, start_top, start_x, start_y, cur_x, cur_y)
                expected = start_top + int(round(6 * scale * i))
                self.assertLessEqual(abs(y - expected), 2,
                                     f"dpi={dpi} i={i} y={y} expected={expected}")
            self.assertEqual(y, start_top + int(round(6 * scale * 200)))
            self.assertEqual(y - start_top, int(round(6 * scale * 200)))

    def test_target_is_integer_and_absolute(self):
        self.assertEqual(ui_app.App._drag_target(10, 20, 100, 200, 150, 260),
                         (60, 80))


if __name__ == "__main__":
    unittest.main(verbosity=2)
