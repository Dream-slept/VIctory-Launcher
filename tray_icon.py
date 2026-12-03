# coding: utf8
"""极简 Windows 托盘图标：只用 ctypes，不依赖 pywin32。

· start() 不再阻塞 UI 线程（旧版 wait(3) 在慢盘/杀软扫描时会把界面卡住 3 秒）；
· 所有 Win32 调用补 argtypes/restype，64 位下句柄不会被截断；
· 建图标失败会置 ok=False，界面据此把窗口恢复回来，不会“窗口没了、托盘也没有”；
· stop() 先 NIM_DELETE 再销毁窗口，退出后不留幽灵托盘图标。
"""
import ctypes
import threading
from ctypes import wintypes

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_TRAY = 0x0400 + 20

NIM_ADD, NIM_DELETE = 0, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD),
                ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
                ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_byte * 16),
                ("hBalloonIcon", wintypes.HICON)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]


def _prototype() -> None:
    """统一声明原型：64 位下句柄是 8 字节，不声明会被当 int 截断。"""
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                       wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                       wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT,
                                   wintypes.LPCWSTR]
    user32.AppendMenuW.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                      ctypes.c_void_p]
    user32.TrackPopupMenu.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                   wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL


_prototype()


class TrayIcon(threading.Thread):
    def __init__(self, icon_path: str, on_show, on_exit, tip: str = "VIctory 启动器"):
        super().__init__(daemon=True)
        self.icon_path = str(icon_path)
        self.on_show = on_show
        self.on_exit = on_exit
        self.tip = tip
        self.hwnd = None
        self.ok = False
        self._icon = None
        self._data = None
        self._ready = threading.Event()

    def start(self, wait: float = 0.0):
        """默认立刻返回；需要确认图标是否建好时传 wait=0.5。"""
        super().start()
        if wait:
            self._ready.wait(wait)

    def wait_ready(self, timeout: float = 1.0) -> bool:
        self._ready.wait(timeout)
        return self.ok

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                if lparam in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self.on_show()
                elif lparam == WM_RBUTTONUP:
                    self._menu(hwnd)
                return 0
            if msg == WM_COMMAND:
                if wparam == 1:
                    self.on_show()
                elif wparam == 2:
                    self.on_exit()
                return 0
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _menu(self, hwnd):
        menu = user32.CreatePopupMenu()
        try:
            user32.AppendMenuW(menu, 0x0000, 1, "显示启动器")
            user32.AppendMenuW(menu, 0x0000, 2, "退出程序")
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)          # 不设前台菜单不消失
            cmd = user32.TrackPopupMenu(menu, 0x0100 | 0x0002, pt.x, pt.y, 0, hwnd, None)
            user32.PostMessageW(hwnd, 0x0000, 0, 0)
        finally:
            user32.DestroyMenu(menu)
        # 0x0100 是 TPM_RETURNCMD：菜单项不会走 WM_COMMAND，
        # 命令只在 TrackPopupMenu 的返回值里，必须在这里分发。
        if cmd == 1:
            self.on_show()
        elif cmd == 2:
            self.on_exit()
        return cmd

    def _add_icon(self) -> bool:
        try:
            icon = user32.LoadImageW(None, self.icon_path, IMAGE_ICON, 32, 32,
                                     LR_LOADFROMFILE)
            self._icon = icon or None
            data = NOTIFYICONDATAW()
            data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            data.hWnd = self.hwnd
            data.uID = 1
            data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            data.uCallbackMessage = WM_TRAY
            data.hIcon = self._icon
            data.szTip = self.tip
            got = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data)))
            if got:
                self._data = data
            return got
        except Exception:
            return False

    def run(self):
        try:
            hinst = kernel32.GetModuleHandleW(None)
            cls = WNDCLASSW()
            cls.lpfnWndProc = WNDPROC(self._wndproc)
            cls.hInstance = hinst
            cls.lpszClassName = "VictoryTrayWnd"
            user32.RegisterClassW(ctypes.byref(cls))
            self.hwnd = user32.CreateWindowExW(0, "VictoryTrayWnd", "VIctory", 0,
                                               0, 0, 0, 0, None, None, hinst, None)
            if not self.hwnd:
                self._ready.set()
                return
            self.ok = self._add_icon()
            self._ready.set()
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            import traceback
            print("TRAY ERR", repr(e))
            traceback.print_exc()
            self._ready.set()
        finally:
            self._ready.set()
            try:
                if self._data is not None:
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._data))
                    self._data = None
            except Exception:
                pass

    def stop(self):
        """先删托盘图标再销毁隐藏窗口：任何顺序失败都不抛。"""
        try:
            if self._data is not None:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._data))
                self._data = None
        except Exception:
            pass
        try:
            if self.hwnd:
                user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass
