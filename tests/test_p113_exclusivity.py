# coding: utf8
"""V1.9.13 P6：画质/性能互斥真值表。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import exclusivity  # noqa: E402


def st(**kw):
    base = {"ray_tracing": False, "constant_ambient": False, "skin_fix": False,
            "native_1440p": False, "render_scale": 1.0, "framegen": 0,
            "dlssg_sm86": False, "port_constants": False, "port_cbv": False,
            "preload": False, "warmup": False, "fsr3_fg": False,
            "dlss": "off", "external_mode": "off"}
    base.update(kw)
    return base


class ResolveTest(unittest.TestCase):
    def test_ray_checked_cancels_ambient(self):
        r = exclusivity.resolve("ray_tracing", st(ray_tracing=True, constant_ambient=True))
        self.assertIn("constant_ambient", r["uncheck"])
        self.assertIn("不兼容", r["hint"])

    def test_ambient_checked_cancels_ray(self):
        r = exclusivity.resolve("constant_ambient",
                                st(ray_tracing=True, constant_ambient=True))
        self.assertIn("ray_tracing", r["uncheck"])

    def test_skin_fix_cancelled_on_nvidia(self):
        r = exclusivity.resolve("skin_fix", st(skin_fix=True), {"layer": "nvidia"})
        self.assertIn("skin_fix", r["uncheck"])

    def test_native_1440p_forces_scale_to_one(self):
        r = exclusivity.resolve("native_1440p",
                                st(native_1440p=True, render_scale=0.625))
        self.assertEqual(r["set"]["render_scale"], 1.0)
        self.assertEqual(r["uncheck"], [])

    def test_scale_below_one_cancels_native(self):
        r = exclusivity.resolve("render_scale",
                                st(native_1440p=True, render_scale=0.625))
        self.assertIn("native_1440p", r["uncheck"])
        self.assertEqual(r["set"], {})

    def test_builtin_framegen_turns_off_external(self):
        r = exclusivity.resolve("framegen",
                                st(framegen=2, external_mode="afmf"))
        self.assertEqual(r["set"]["external_mode"], "off")

    def test_external_turns_off_builtin(self):
        r = exclusivity.resolve("external_mode",
                                st(framegen=2, fsr3_fg=True, external_mode="lsfg"))
        self.assertEqual(r["set"]["framegen"], 0)
        self.assertIn("fsr3_fg", r["uncheck"])

    def test_sm86_on_ada_is_cancelled(self):
        r = exclusivity.resolve("dlssg_sm86", st(dlssg_sm86=True),
                                {"hw_series": "ada"})
        self.assertIn("dlssg_sm86", r["uncheck"])

    def test_fsr3_needs_dlss_uses_configured_hint(self):
        r = exclusivity.resolve("fsr3_fg", st(fsr3_fg=True, dlss="off"),
                                {"dlss_hint": "performance"})
        self.assertEqual(r["set"]["dlss"], "performance")

    def test_dlss_off_cancels_fsr3(self):
        r = exclusivity.resolve("dlss", st(fsr3_fg=True, dlss="off"))
        self.assertIn("fsr3_fg", r["uncheck"])

    def test_sm86_sets_framegen_two(self):
        r = exclusivity.resolve("dlssg_sm86", st(dlssg_sm86=True, framegen=0))
        self.assertEqual(r["set"]["framegen"], 2)

    def test_framegen_zero_cancels_sm86(self):
        r = exclusivity.resolve("framegen", st(dlssg_sm86=True, framegen=0))
        self.assertIn("dlssg_sm86", r["uncheck"])

    def test_preload_sets_warmup(self):
        r = exclusivity.resolve("preload", st(preload=True, warmup=False))
        self.assertTrue(r["set"]["warmup"])

    def test_soft_port_conflict_only_hints(self):
        r = exclusivity.resolve("port_constants",
                                st(port_constants=True, port_cbv=True))
        self.assertEqual(r["uncheck"], [])
        self.assertIn("实验组合", r["hint"])

    def test_no_change_returns_no_actions(self):
        r = exclusivity.resolve("texture_fix", st())
        self.assertEqual((r["uncheck"], r["set"], r["hint"]), ([], {}, ""))


class NormalizeTest(unittest.TestCase):
    def test_old_conflicting_config_is_normalized(self):
        r = exclusivity.normalize(st(ray_tracing=True, constant_ambient=True,
                                     skin_fix=True, native_1440p=True,
                                     render_scale=0.625, framegen=2,
                                     fsr3_fg=True, preload=True,
                                     dlss="off", external_mode="afmf"),
                                  {"layer": "nvidia"})
        self.assertIn("constant_ambient", r["uncheck"])
        self.assertIn("skin_fix", r["uncheck"])
        self.assertIn("fsr3_fg", r["uncheck"])
        self.assertEqual(r["set"]["render_scale"], 1.0)
        self.assertEqual(r["set"]["framegen"], 0)
        self.assertEqual(r["set"]["warmup"], True)

    def test_normalize_is_idempotent(self):
        r = exclusivity.normalize(st(ray_tracing=True, constant_ambient=True),
                                  {"layer": "fox"})
        r2 = exclusivity.normalize(r["state"], {"layer": "fox"})
        self.assertEqual(r2["uncheck"], ["constant_ambient"])
        self.assertEqual(r2["set"], {})

    def test_audit_issues_mark_hard_conflicts(self):
        issues = exclusivity.audit_issues(
            st(ray_tracing=True, constant_ambient=True), {"layer": "fox"})
        self.assertTrue(any(i["level"] == "error" for i in issues))


if __name__ == "__main__":
    unittest.main(verbosity=2)
