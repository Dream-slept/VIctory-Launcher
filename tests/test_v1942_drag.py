# coding: utf8
"""V1.9.42：拖动走原生 SetWindowPos、弹幕层防抖、托盘不再加分层样式。"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import ui_app  # noqa: E402


def test_native_drag_frame_budget():
    assert ui_app.NativeDrag.frame_ms(True) == 8
    assert ui_app.NativeDrag.frame_ms(False) == 33


def test_app_drag_uses_native_drag():
    src = inspect.getsource(ui_app.App._drag_start)
    assert "NativeDrag.press" in src
    assert "NativeDrag.move" not in src  # move 在 _drag_move
    src2 = inspect.getsource(ui_app.App._drag_move)
    assert "NativeDrag.move" in src2


def test_tray_restore_does_not_make_layered_window():
    src = inspect.getsource(ui_app.App._show_from_tray)
    assert 'attributes("-alpha", 1.0)' not in src






def test_pagefile_dialog_uses_native_drag_and_recheck():
    src = inspect.getsource(ui_app.PagefileDialog)
    assert "NativeDrag.press" in src
    assert "重新检测" in src
    assert "不做改变" in src or "options" in src


def test_pagefile_choice_passes_mode_to_apply():
    src = inspect.getsource(ui_app.App._pagefile_apply_path)
    assert "mode=step" not in src
    assert "mode=mode" in src
    assert "pagefile_setup.apply(path, mode=mode)" in src


