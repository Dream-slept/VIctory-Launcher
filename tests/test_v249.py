"""V2.4.9 起的启动与切页性能改造回归约定，版本号跟着那个时候的发布号走。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "ui_app.py").read_text(encoding="utf-8")


def test_version_pinned():
    from version import APP_VERSION
    assert APP_VERSION == "6.6.6"


def test_font_cache_uses_named_font():
    # Tk 9 下每次把字体元组交给 create_text 都要重新解析字体；必须走命名
    # Font 缓存，否则 22 个导航按钮就会吃掉 300ms 首屏时间。
    assert "_FONT_CACHE" in SRC
    assert "tkfont.Font(root=root" in SRC
    assert "key = (id(root), px, bool(bold))" in SRC


def test_nav_has_no_color_emoji():
    import ui_app
    for _key, _label, icon in ui_app.NAV:
        assert all(ord(ch) < 0x1F000 for ch in icon), icon


def test_nav_theme_noop_when_unchanged():
    assert "if style == self.style:" in SRC
    assert "return\n        self.style = style\n        self._draw()" in SRC


def test_scroll_present_flag_reaches_flush():
    assert "def _queue_direct(self, px: float, present: bool = True):" in SRC
    assert "self._pending_present = bool(present)" in SRC
    assert "if present:\n                self._present()" in SRC


def test_focus_cache_per_page():
    assert "self._focus_lists = {}" in SRC
    assert "items = self._focus_lists.get(page)" in SRC


def test_scroll_moves_content_window_synchronously():
    # Tk 的 yview_moveto 只改 canvasy，子窗口要等 idle 才搬；必须在
    # _present 里用 SetWindowPos 同步搬内容窗口，否则 DwmFlush 会合成
    # “背景已滚、内容没搬”的半帧，就是用户看到的拖影。
    assert "def _sync_content_pos(self):" in SRC
    assert "self._sync_content_pos()" in SRC
    assert "u32.SetWindowPos(wintypes.HWND(int(self.content.winfo_id())), None," in SRC
    assert "0x0001 | 0x0004 | 0x0010 | 0x0200" in SRC


def test_scroll_present_does_not_block_on_dwm():
    # 内容窗口同步搬位后，这一帧已经完整；再 DwmFlush 只会把主线程
    # 按在垂直同步上（10~40ms），拖动掉帧。_present 里不能再强制 flush。
    start = SRC.index("    def _present(self):")
    end = SRC.index("    def _cancel_direct(self):", start)
    body = SRC[start:end]
    assert "NativeDrag.present()" not in body
    assert "_sync_content_pos()" in body


def test_onedir_spec_collects_instead_of_onefile():
    spec = (ROOT / "victory_v119_onedir.spec").read_text(encoding="utf-8")
    assert "exclude_binaries=True" in spec
    assert "COLLECT(" in spec
