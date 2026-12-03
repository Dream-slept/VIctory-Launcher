"""2.1.0 电源计划：状态持久化、恢复无副作用、笔记本判定不崩。"""
import json

import power_plan


def test_state_roundtrip_and_restore_noop(tmp_path):
    assert power_plan.load_state(tmp_path) == {}
    power_plan.save_state(tmp_path, {"remember": "yes", "changed": False})
    assert power_plan.load_state(tmp_path)["remember"] == "yes"
    # 没改过就不能跑 powercfg 去“恢复”一个不存在的旧方案。
    ok, name = power_plan.restore(tmp_path)
    assert ok is False and name == ""


def test_remember_choice(tmp_path):
    power_plan.remember_choice(tmp_path, "skip")
    assert power_plan.load_state(tmp_path)["remember"] == "skip"
    power_plan.remember_choice(tmp_path, "yes")
    assert power_plan.load_state(tmp_path)["remember"] == "yes"


def test_summary_never_raises():
    assert isinstance(power_plan.summary(), str)
