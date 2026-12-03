"""V1.9.22：取消预热后不能再碰已销毁的 Toplevel。

现场报错是 Tk 的 bad window path name ".!toplevel4"：窗口被 destroy 了，
但队列里还留着聚焦、进度动画和 900 ms 自动启动的回调。这里用源码约定锁住
四条：注销定时器、判存在再销毁、取消后不许自动启动、进度回调先看取消位。
"""
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "ui_app.py").read_text(encoding="utf-8")


def _block(start: str, end: str) -> str:
    i = SRC.index(start)
    j = SRC.index(end, i)
    return SRC[i:j]


def test_abort_cancels_pending_after_and_guards_none():
    body = _block("def _preheat_abort", "def _warm_gate")
    assert "after_cancel" in body
    assert "winfo_exists" in body
    assert "if dlg is not None" in body


def test_launch_refuses_after_cancel():
    i = SRC.index("def _preheat_launch(")
    body = SRC[i:i + 1200]
    assert 'getattr(self, "_warm_dialog", None) is None' in body
    guard = body.split('getattr(self, "_warm_dialog", None) is None', 1)[1][:120]
    assert "return" in guard


def test_progress_stops_on_cancel():
    body = _block("def prog(done, total, name)", "def work():")
    assert "_preheat_cancel" in body
    assert "is_set()" in body


def test_focus_after_is_tracked():
    body = _block("dlg.protocol(\"WM_DELETE_WINDOW\", self._preheat_abort)", "self.log(")
    assert "_warm_focus_after" in body
    assert "winfo_exists" in body
