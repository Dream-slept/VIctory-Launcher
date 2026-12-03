# coding: utf8
"""V1.9.42：虚拟内存场景矩阵（SSD/HDD/未知介质）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pagefile_setup as pf  # noqa: E402


def _vol(drive: str, media: str, free: float = 100.0,
         system: bool = False) -> dict:
    return {
        "drive": drive, "root": drive + "\\", "media": media,
        "filesystem": "NTFS", "free_gb": free, "size_gb": 500.0,
        "bus": "NVMe" if media == "SSD" else "SATA",
        "internal": True, "is_system": system,
        "eligible": media == "SSD" and free >= pf.MIN_FREE_GB,
        "reasons": [],
    }


def _setting(drive: str, initial: int, maximum: int,
             allocated: int = 0) -> dict:
    return {"name": drive + "\\pagefile.sys", "initial_mb": initial,
            "maximum_mb": maximum, "allocated_mb": allocated}


def _info(volumes, settings, ram: float = 15.8) -> dict:
    info = {
        "ok": True, "volumes": volumes, "settings": settings,
        "usage": [], "paging_files": [], "ram_gb": ram,
        "eligible_ram": ram <= pf.RAM_LIMIT_GB,
        "system_drive": "C:", "automatic_managed": False,
    }
    info["ssd_total_mb"] = pf.ssd_total_mb(info)
    info["ssd_fixed_20gb"] = pf.ssd_fixed_20gb(info)
    return info


def _plan(monkeypatch, info, drive=""):
    monkeypatch.setattr(pf, "inspect", lambda target="": info)
    return pf.plan_for("", drive=drive)


def test_on_hdd_has_three_choices(monkeypatch):
    info = _info([_vol("C:", "SSD"), _vol("D:", "HDD")],
                 [_setting("C:", 10000, 10000), _setting("D:", 8192, 8192)])
    plan = _plan(monkeypatch, info)
    assert plan["scenario"] == "on_hdd"
    assert plan["needs_apply"] is True
    assert plan["target"]["drive"] == "C:"
    assert [o["id"] for o in plan["options"]] == ["add", "remove_hdd", "keep"]
    assert "推荐" in plan["options"][1]["label"]


def test_ssd_short_has_two_choices(monkeypatch):
    info = _info([_vol("C:", "SSD")], [_setting("C:", 10240, 10240)])
    plan = _plan(monkeypatch, info)
    assert plan["scenario"] == "ssd_low"
    assert plan["needs_apply"] is True
    assert [o["id"] for o in plan["options"]] == ["extend", "keep"]
    assert "20GB" in plan["options"][0]["label"]


def test_ssd_enough_with_hdd_prompts_remove(monkeypatch):
    info = _info([_vol("C:", "SSD"), _vol("D:", "HDD")],
                 [_setting("C:", 20480, 20480), _setting("D:", 4096, 4096)])
    plan = _plan(monkeypatch, info)
    assert plan["scenario"] == "ok_with_hdd"
    assert [o["id"] for o in plan["options"]] == ["remove_hdd", "keep"]


def test_ssd_enough_no_hdd_is_ok(monkeypatch):
    info = _info([_vol("C:", "SSD")], [_setting("C:", 20480, 20480)])
    plan = _plan(monkeypatch, info)
    assert plan["scenario"] == "ok"
    assert plan["needs_apply"] is False
    assert plan["options"] == []


def test_none_only_prompts_on_low_ram(monkeypatch):
    info_low = _info([_vol("C:", "SSD")], [], ram=15.8)
    p1 = _plan(monkeypatch, info_low)
    assert p1["scenario"] == "none" and p1["needs_apply"] is True
    assert [o["id"] for o in p1["options"]] == ["add", "keep"]

    info_high = _info([_vol("C:", "SSD")], [], ram=32.0)
    p2 = _plan(monkeypatch, info_high)
    assert p2["scenario"] == "none" and p2["needs_apply"] is False


def test_no_ssd_but_hdd_is_selectable_with_warning(monkeypatch):
    info = _info([_vol("D:", "HDD")], [_setting("D:", 8192, 8192)])
    plan = _plan(monkeypatch, info)
    assert plan["scenario"] == "hdd_only"
    assert plan["needs_apply"] is True
    assert [o["id"] for o in plan["options"]] == ["add", "keep"]
    assert plan["target"]["drive"] == "D:"
    assert "机械盘" in plan["target_warning"]
    assert [v["drive"] for v in plan["volumes"]] == ["D:"]
    assert "较慢" in plan["options"][0]["label"]
    assert pf.select_volume(info, "D:")["drive"] == "D:"
    assert not pf.select_volume(info, "C:")


def test_user_can_choose_second_ssd_or_hdd(monkeypatch):
    info = _info([_vol("C:", "SSD", 200), _vol("D:", "SSD", 200),
                  _vol("E:", "HDD", 300)],
                 [_setting("C:", 20480, 20480)])
    p = _plan(monkeypatch, info, drive="E:")
    assert p["target"]["drive"] == "E:"
    assert "机械盘" in p["target_warning"]
    p2 = _plan(monkeypatch, info, drive="D:")
    assert p2["target"]["drive"] == "D:"
    assert p2["target_warning"] == ""


def test_unknown_media_never_auto_removed(monkeypatch):
    info = _info([_vol("C:", "SSD"), _vol("E:", "Unknown")],
                 [_setting("C:", 10240, 10240), _setting("E:", 8192, 8192)])
    plan = _plan(monkeypatch, info)
    assert plan["scenario"] == "on_hdd"
    assert plan["can_remove_hdd"] is False
    ids = [o["id"] for o in plan["options"]]
    assert "remove_hdd" not in ids
    assert ids == ["add", "keep"]


def test_prompt_signature_changes_with_layout(monkeypatch):
    base = _info([_vol("C:", "SSD"), _vol("D:", "HDD")],
                 [_setting("C:", 10240, 10240), _setting("D:", 4096, 4096)])
    p1 = _plan(monkeypatch, base)
    changed = _info([_vol("C:", "SSD"), _vol("D:", "HDD")],
                    [_setting("C:", 10240, 10240), _setting("D:", 8192, 8192)])
    p2 = _plan(monkeypatch, changed)
    assert p1["prompt_signature"] != p2["prompt_signature"]


def test_expand_target_prefers_existing_ssd_when_room():
    info = _info([_vol("C:", "SSD", 100), _vol("E:", "SSD", 100)],
                 [_setting("E:", 10240, 10240)])
    assert pf.choose_target(info, "", for_expand=True)["drive"] == "E:"


def test_summary_is_multiline_for_media_scenarios():
    plan = {
        "scenario": "on_hdd", "ssd_total_mb": 10240,
        "target": {"drive": "C:", "media": "SSD", "free_gb": 80},
        "reason": "机械盘",
    }
    text = pf.summary_text(plan)
    assert "机械盘" in text and "目标盘 C:" in text


def test_external_ssd_pagefile_does_not_satisfy_internal_requirement():
    ext = _vol("E:", "SSD")
    ext["internal"] = False
    info = _info([_vol("C:", "SSD"), ext], [_setting("E:", 20480, 20480)])
    assert pf.ssd_total_mb(info) == 0
    assert pf.ssd_fixed_20gb(info) is False


def test_unknown_media_marked_for_title(monkeypatch):
    info = _info([_vol("C:", "SSD"), _vol("E:", "Unknown")],
                 [_setting("C:", 10240, 10240), _setting("E:", 8192, 8192)])
    plan = _plan(monkeypatch, info)
    assert plan["unknown_only"] is True
    assert "介质无法确认" in pf.summary_text(plan)
