# coding: utf8
"""把被游戏 ClipCursor/隐藏的鼠标释放出来（仅 Windows）。

这不是注入，也不结束游戏：只调用 Windows 自己的 ClipCursor(NULL)，
并把 ShowCursor 的负数计数补回可见。游戏下一次收到焦点/捕获消息时可能
再次锁上，所以热键是“解锁一次”，不是永久解除游戏输入。
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

CURSOR_SHOWING = 0x0001
GA_ROOT = 2

class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HANDLE),
                ("ptScreenPos", wintypes.POINT)]


def find_window(pid: int) -> int:
    """返回该进程最大的可见顶层窗口；跳过启动器自己的 Tk 窗口/浮层。"""
    if not pid:
        return 0
    u = ctypes.WinDLL("user32", use_last_error=True)
    wins = []
    cb_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    u.EnumWindows.argtypes = [cb_t, wintypes.LPARAM]
    u.EnumWindows.restype = wintypes.BOOL
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.IsWindowVisible.restype = wintypes.BOOL
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetClassNameW.restype = ctypes.c_int
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowTextW.restype = ctypes.c_int
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.GetWindowRect.restype = wintypes.BOOL

    def _cb(hwnd, _lp):
        p = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value != int(pid) or not u.IsWindowVisible(hwnd):
            return True
        name = ctypes.create_unicode_buffer(128)
        u.GetClassNameW(hwnd, name, 128)
        title = ctypes.create_unicode_buffer(512)
        u.GetWindowTextW(hwnd, title, 512)
        low = title.value.lower()
        if name.value.lower().startswith("tk") or low.startswith("victory") \
                or "弹幕" in low or "overlay" in low:
            return True
        r = wintypes.RECT()
        if not u.GetWindowRect(hwnd, ctypes.byref(r)):
            return True
        area = max(0, r.right - r.left) * max(0, r.bottom - r.top)
        wins.append((area, hwnd))
        return True

    u.EnumWindows(cb_t(_cb), 0)
    if wins:
        wins.sort(reverse=True)
        return int(wins[0][1] or 0)

    # PyInstaller/Tk 下 EnumWindows 偶尔在游戏刚切全屏时枚举不到窗口；
    # 已知移植层游戏窗口类是 sgaWindowClass，按类名保底并核对 PID。
    for cls in ("sgaWindowClass", "sgaWindow"):
        hwnd = int(u.FindWindowW(cls, None) or 0)
        if not hwnd:
            continue
        p = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == int(pid):
            return hwnd
    return 0


def force_foreground(hwnd: int) -> bool:
    """尽力把窗口切到前台；SetForegroundWindow 受限时用 AttachThreadInput 保底。"""
    if not hwnd:
        return False
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    # Tk 传进来的可能是子窗口句柄；前台/置顶必须作用于顶层根窗口。
    try:
        root = int(u.GetAncestor(int(hwnd), GA_ROOT) or 0)
        if root:
            hwnd = root
    except Exception:
        pass
    u.ShowWindow(hwnd, 5)                 # SW_SHOW
    # 全屏/无边框游戏可能一直压在最前面；先临时置顶再抢前台，避免
    # SetForegroundWindow 成功但窗口仍被游戏盖住。
    try:
        u.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)  # HWND_TOPMOST, NOMOVE/NOSIZE/SHOW
    except Exception:
        pass
    u.BringWindowToTop(hwnd)
    ok = bool(u.SetForegroundWindow(hwnd))
    if ok:
        return True
    try:
        fg = u.GetForegroundWindow()
        tid_cur = k.GetCurrentThreadId()
        tid_fg = u.GetWindowThreadProcessId(fg, None)
        if tid_fg and tid_fg != tid_cur:
            u.AttachThreadInput(tid_cur, tid_fg, True)
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
            u.AttachThreadInput(tid_cur, tid_fg, False)
            return bool(u.GetForegroundWindow() == hwnd)
    except Exception:
        pass
    return False


def release_mouse() -> dict:
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.ClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]
    u.ClipCursor.restype = wintypes.BOOL
    u.ShowCursor.argtypes = [wintypes.BOOL]
    u.ShowCursor.restype = ctypes.c_int
    u.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
    u.GetCursorInfo.restype = wintypes.BOOL

    clipped = bool(u.ClipCursor(None))
    shown = False
    for _ in range(32):
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if u.GetCursorInfo(ctypes.byref(ci)) and (ci.flags & CURSOR_SHOWING):
            shown = True
            break
        # ShowCursor 是计数器；只加到可见就停，避免把计数越加越大。
        if u.ShowCursor(True) >= 0:
            shown = True
            break
    return {"ok": True, "clip_released": clipped, "cursor_visible": shown,
            "text": "已释放鼠标裁剪" + ("，光标已显示" if shown else "，光标仍被隐藏")}


def start_hold(launcher_hwnd: int, game_hwnd: int = 0, seconds: float = 8.0,
               stop_event=None) -> None:
    """短时间守住“启动器在前台 + 光标可见”。

    游戏的 capture_mouse 会在 WM_SETFOCUS/WM_MOVE/WM_SIZE/WM_ACTIVATE 时重新
    ClipCursor 并居中光标，只调用一次 release_mouse 会被下一次消息覆盖。
    这里在启动器前台期间持续释放；用户点回游戏（game_hwnd 成为前台）就退出，
    游戏下一次捕获照常工作。
    """
    hwnd = int(launcher_hwnd or 0)
    if not hwnd:
        return

    def _loop():
        u = ctypes.windll.user32
        end = time.time() + max(0.5, float(seconds))
        force_foreground(hwnd)
        last_force = time.time()
        while time.time() < end:
            if stop_event is not None and getattr(stop_event, "is_set", lambda: False)():
                break
            fg = int(u.GetForegroundWindow() or 0)
            if int(game_hwnd or 0) and fg == int(game_hwnd):
                break                      # 用户点回游戏，交还输入
            if fg != hwnd:
                # 用户切到了别的程序：不再和系统抢前台，但把裁剪释放掉。
                release_mouse()
                break
            if time.time() - last_force > 0.35:
                force_foreground(hwnd)
                last_force = time.time()
            release_mouse()
            time.sleep(0.08)

    threading.Thread(target=_loop, name="mouse-unlock-hold", daemon=True).start()


if __name__ == "__main__":
    print(release_mouse())
