# coding: utf8
"""V2.4.8：页面串页、滚动拖影、缺失游戏引导不再置顶的回归约定。"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui_app.py"


def _funcs():
    tree = ast.parse(UI.read_text(encoding="utf-8"))
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.setdefault(node.name, node)
    return out


def _src(name: str) -> str:
    return ast.get_source_segment(UI.read_text(encoding="utf-8"), _funcs()[name]) or ""


def test_non_active_pages_are_parked_above_viewport():
    show = _src("show_page")
    ensure = _src("_ensure_page")
    assert "_park_y" in show and "place_configure" in show
    assert "place(x=0, y=0, relwidth=1.0)" in show
    # 旧页必须移到视口外，不能再和当前页同位置叠放（串页实际原因）
    assert "old.place_configure(y=self._park_y)" in show
    assert "_park_y" in ensure
    assert "page.place(x=0, y=getattr(self.scroll_host, \"_park_y\", -20000)" in ensure


def test_scroll_present_syncs_content_then_paints_canvas():
    present = _src("_present")
    step = _src("_step")
    flush = _src("_flush_direct")
    # Tk 的 yview 只改 canvasy，子窗口等 idle 才搬；必须先 SetWindowPos 同步
    # 搬内容窗口，再重画画布。V2.4.9 去掉了每帧 DwmFlush，避免半帧拖影。
    assert "_sync_content_pos()" in present
    assert "NativeDrag.paint(self._canvas.winfo_id())" in present
    assert "NativeDrag.present()" not in present
    assert "update_idletasks" not in present
    assert "_present()" in step and "_present()" in flush


def test_win32_paint_uses_invalidate_rect_and_update_window():
    paint = _src("paint")
    assert "InvalidateRect" in paint
    assert "UpdateWindow" in paint








def test_guide_closes_when_navigating():
    go = _src("go")
    assert "_game_guide" in go and "guide.destroy()" in go
