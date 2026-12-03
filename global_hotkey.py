# coding: utf8
"""全局热键（仅 Windows）：F1-F12，注册失败即为被其它程序占用。

用 RegisterHotKey(NULL, ...) 把热键投到本线程的消息队列，再在独立线程
里跑 GetMessageW。这样不需要隐藏窗口，也不会和 Tk 的主循环抢消息。
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WH_KEYBOARD_LL = 13
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
HOTKEY_ID = 0x564B  # 'VK'


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]

_KEYS = {f"F{i}": 0x6F + i for i in range(1, 13)}


def vk_for_key(key: str) -> int:
    """F1..F12 -> VK_F1..VK_F12；其它返回 0。"""
    return _KEYS.get(str(key or "").strip().upper(), 0)


def key_options() -> list[str]:
    return [f"F{i}" for i in range(1, 13)]


class GlobalHotkey:
    """一个进程内只注册一个全局热键；重复 register 会先注销旧的。"""

    def __init__(self, callback=None):
        self._callback = callback
        self._thread = None
        self._tid = 0
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._result = (False, "未注册")
        self._key = ""
        self._last_fire = 0.0

    @property
    def active(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self._result[0])

    def register(self, key: str, callback=None) -> tuple[bool, str]:
        if callback is not None:
            self._callback = callback
        vk = vk_for_key(key)
        if not vk:
            return False, "只支持 F1-F12"
        self.unregister()
        with self._lock:
            self._key = str(key).upper()
            self._stop.clear()
            self._ready.clear()
            self._result = (False, "注册中")
            self._thread = threading.Thread(target=self._run, name="global-hotkey",
                                            daemon=True)
            self._thread.start()
        if not self._ready.wait(2.0):
            self.unregister()
            return False, "注册超时（消息线程没有响应）"
        return self._result

    def unregister(self):
        t = self._thread
        tid = int(self._tid or 0)
        if t is None:
            return
        self._stop.set()
        if tid:
            try:
                _user32().PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        try:
            t.join(1.5)
        except Exception:
            pass
        with self._lock:
            self._thread = None
            self._tid = 0
            self._result = (False, "已停用")

    def _emit(self):
        """F10 的 RegisterHotKey 与低级钩子可能同时到达，250ms 内只触发一次。"""
        now = time.time()
        if now - self._last_fire <= 0.25:
            return
        self._last_fire = now
        try:
            if self._callback:
                self._callback()
        except Exception:
            pass

    def _run(self):
        u = _user32()
        self._tid = int(_kernel32().GetCurrentThreadId())
        vk = vk_for_key(self._key)
        ok = bool(u.RegisterHotKey(None, HOTKEY_ID, MOD_NOREPEAT, vk))
        hook = None
        hook_proc = None
        # F10 即使 RegisterHotKey 返回成功，也装一层低级键盘钩子：部分
        # 录屏/游戏工具会“占用但不报错”，物理 F10 不会产生 WM_HOTKEY；
        # 钩子只观察、不吞键，和 WM_HOTKEY 用 250ms 去重。
        if str(self._key).upper() == "F10":
            hook, hook_proc = self._install_hook(u, vk)
        if not ok:
            err = int(ctypes.get_last_error() or 0)
            if hook:
                self._result = (True, f"{self._key} 已启用（RegisterHotKey 被占用，"
                                      "改用低级键盘钩子）")
            else:
                if err == ERROR_HOTKEY_ALREADY_REGISTERED:
                    msg = f"{self._key} 已被其它程序全局占用，请换一个 F1-F12"
                else:
                    msg = f"{self._key} 注册失败（Windows 错误 {err}）"
                self._result = (False, msg)
                self._ready.set()
                return
        elif hook:
            self._result = (True, f"{self._key} 已注册为全局热键（含键盘钩子兜底）")
        else:
            self._result = (True, f"{self._key} 已注册为全局热键")
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while not self._stop.is_set():
                r = int(u.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if r == 0 or r == -1:
                    break
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    self._emit()
        finally:
            if hook:
                try:
                    u.UnhookWindowsHookEx(hook)
                except Exception:
                    pass
            try:
                if ok:
                    u.UnregisterHotKey(None, HOTKEY_ID)
            except Exception:
                pass

    def _install_hook(self, u, vk):
        try:
            if not u.SetWindowsHookExW:
                return None, None
            HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, ctypes.c_int,
                                          wintypes.WPARAM, wintypes.LPARAM)
            self_ref = self

            def _proc(n_code, w_param, l_param):
                if n_code == 0 and int(w_param) in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    try:
                        data = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                        if int(data.vkCode) == int(vk):
                            # 低级钩子回调本身就在消息线程；这里只把动作
                            # 投给 Tk，不阻塞钩子链。
                            self_ref._emit()
                    except Exception:
                        pass
                return u.CallNextHookEx(None, n_code, w_param, l_param)

            proc = HOOKPROC(_proc)
            self._hook_proc = proc
            u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC,
                                            wintypes.HINSTANCE, wintypes.DWORD]
            u.SetWindowsHookExW.restype = wintypes.HHOOK
            hook = u.SetWindowsHookExW(WH_KEYBOARD_LL, proc, None, 0)
            if not hook:
                return None, None
            u.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int,
                                         wintypes.WPARAM, wintypes.LPARAM]
            u.CallNextHookEx.restype = wintypes.LPARAM
            u.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
            u.UnhookWindowsHookEx.restype = wintypes.BOOL
            return hook, proc
        except Exception:
            return None, None


def _user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    u.RegisterHotKey.restype = wintypes.BOOL
    u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    u.UnregisterHotKey.restype = wintypes.BOOL
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                              wintypes.UINT, wintypes.UINT]
    u.GetMessageW.restype = ctypes.c_int
    u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM]
    u.PostThreadMessageW.restype = wintypes.BOOL
    return u


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentThreadId.restype = wintypes.DWORD
    return k


if __name__ == "__main__":
    # 手动冒烟：python global_hotkey.py F10
    import sys
    h = GlobalHotkey(lambda: print("HOTKEY PRESSED"))
    print(h.register(sys.argv[1] if len(sys.argv) > 1 else "F10"))
    try:
        time.sleep(3)
    finally:
        h.unregister()
        print("stopped")
