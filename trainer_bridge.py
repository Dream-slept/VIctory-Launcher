#!/usr/bin/env python3
# coding: utf8
"""Victory 修改器的启动器侧桥接。

只做四件事，全部走修改器自带的 victorymenu-cli.exe：
  · 找到可见的 VIctory 游戏窗口（victory.exe）
  · 挂载 / 卸载 victorymenu.dll
  · 把游戏窗口切到前台并发送 Home / Esc，唤出或收起游戏内面板
  · 打开修改器的记录与脚本目录

不在 Python 里重新实现玩家/载具/现金等 Native 调用，也不改游戏文件。
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Iterable, Optional


IS_WIN = os.name == "nt"
DLL_NAME = "victorymenu.dll"
CLI_NAME = "victorymenu-cli.exe"
MENU_CLASS = "VictoryMenu.Window"
CREATE_NO_WINDOW = 0x08000000

# 呼出热键：真源是 HKCU\Software\VictoryMenu\MenuKey（REG_DWORD）。
# 菜单线程每秒读一次，所以改完设置最迟 1 秒生效，不用重新注入。
HOTKEY_REG_PATH = r"Software\VictoryMenu"
HOTKEY_REG_NAME = "MenuKey"
HOTKEY_CHOICES: tuple[tuple[int, str], ...] = (
    (0x24, "Home"),
    (0x2D, "Insert"),
    (0x23, "End"),
    (0x21, "PageUp"),
    (0x22, "PageDown"),
    (0xC0, "`"),
    (0x75, "F6"),
    (0x76, "F7"),
    (0x77, "F8"),
    (0x78, "F9"),
    (0x79, "F10"),
    (0x7A, "F11"),
    (0x7B, "F12"),
)
HOTKEY_VK_HOME = 0x24
MOD_NOREPEAT = 0x4000
HOTKEY_PROBE_ID = 0x564D  # 'VM'
ERROR_HOTKEY_ALREADY_REGISTERED = 1409

# Win32 常量
GW_OWNER = 4
SW_RESTORE = 9
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
VK_HOME = 0x24
VK_ESCAPE = 0x1B
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("th32ModuleID", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("GlblcntUsage", wintypes.DWORD),
        ("ProccntUsage", wintypes.DWORD),
        ("modBaseAddr", ctypes.c_void_p),
        ("modBaseSize", wintypes.DWORD),
        ("hModule", wintypes.HMODULE),
        ("szModule", wintypes.WCHAR * 256),
        ("szExePath", wintypes.WCHAR * 260),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


if IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetWindow.restype = wintypes.HWND
    _user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    _user32.GetClientRect.restype = wintypes.BOOL
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _user32.AttachThreadInput.restype = wintypes.BOOL
    _user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    _user32.SendInput.restype = wintypes.UINT

    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MODULEENTRY32W)]
    _kernel32.Module32FirstW.restype = wintypes.BOOL
    _kernel32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MODULEENTRY32W)]
    _kernel32.Module32NextW.restype = wintypes.BOOL


def _pid_of(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _process_path(pid: int) -> str:
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if not _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value
    finally:
        _kernel32.CloseHandle(handle)


def _is_runner_path(path: str) -> bool:
    name = Path(path).name.lower() if path else ""
    if not name.endswith(".exe"):
        return False
    if name.startswith("victory"):
        # 与修改器 C++ 的 expected_runner 保持一致：排除
        # “VIctory启动器_V1.9.50.exe”这种把启动器自己当成游戏的窗口。
        if len(name) > 11 and name[7] not in "_-.":
            return False
        return True
    # GTA6 移植层/不同打包名不一定是 victory.exe。现场日志里的
    # game_scarlett_master.exe 和 Americas/sga 变体都要能列出来并挂载。
    return (name.startswith("game_scarlett") or name.startswith("americas")
            or name.startswith("gta6") or name.startswith("sga"))


def _is_launcher_window(title: str, path: str) -> bool:
    low_title = (title or "").lower()
    low_name = Path(path).name.lower() if path else ""
    return ("启动器" in (title or "") or "launcher" in low_title
            or "启动器" in low_name or "launcher" in low_name)


def _window_title(hwnd: int) -> str:
    length = _user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(hwnd, buf, len(buf))
    return buf.value


def _window_class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(hwnd, buf, len(buf))
    return buf.value


def _client_area(hwnd: int) -> int:
    rect = _RECT()
    if not _user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return 0
    return max(0, int(rect.right)) * max(0, int(rect.bottom))


def _iter_windows():
    found = []

    @_WNDENUMPROC
    def callback(hwnd, _lparam):
        found.append(int(hwnd))
        return True

    if not _user32.EnumWindows(callback, 0):
        return []
    return found


def _module_loaded(pid: int, module_name: str) -> bool:
    if not IS_WIN or not pid:
        return False
    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, int(pid))
    if not snap or snap == INVALID_HANDLE_VALUE:
        return False
    try:
        entry = _MODULEENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        if not _kernel32.Module32FirstW(snap, ctypes.byref(entry)):
            return False
        target = module_name.lower()
        while True:
            if str(entry.szModule).lower() == target:
                return True
            if not _kernel32.Module32NextW(snap, ctypes.byref(entry)):
                return False
    finally:
        _kernel32.CloseHandle(snap)


def _menu_window_for(pid: int) -> int:
    for hwnd in _iter_windows():
        if _pid_of(hwnd) != int(pid) or not _user32.IsWindowVisible(hwnd):
            continue
        if _window_class(hwnd) == MENU_CLASS:
            return hwnd
    return 0


def _focus_window(hwnd: int) -> bool:
    """尽量把窗口切到前台；游戏全屏/跨线程时用 AttachThreadInput 保底。"""
    if not hwnd:
        return False
    try:
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, SW_RESTORE)
        _user32.SetForegroundWindow(hwnd)
        if _user32.GetForegroundWindow() == hwnd:
            return True
        target_tid = _user32.GetWindowThreadProcessId(hwnd, None)
        current_tid = _kernel32.GetCurrentThreadId()
        foreground = _user32.GetForegroundWindow()
        foreground_tid = _user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
        attached = []
        for tid in (foreground_tid, target_tid):
            if tid and tid != current_tid and tid not in attached:
                if _user32.AttachThreadInput(current_tid, tid, True):
                    attached.append(tid)
        try:
            _user32.SetForegroundWindow(hwnd)
            time.sleep(0.15)
            return _user32.GetForegroundWindow() == hwnd
        finally:
            for tid in attached:
                _user32.AttachThreadInput(current_tid, tid, False)
    except Exception:
        return False


def _send_key(vk: int) -> bool:
    inputs = (_INPUT * 2)()
    for index, flags in ((0, 0), (1, KEYEVENTF_KEYUP)):
        inputs[index].type = INPUT_KEYBOARD
        inputs[index].ki.wVk = vk
        inputs[index].ki.wScan = 0
        inputs[index].ki.dwFlags = flags
        inputs[index].ki.time = 0
        inputs[index].ki.dwExtraInfo = 0
    sent = _user32.SendInput(2, inputs, ctypes.sizeof(_INPUT))
    return int(sent) == 2


def hotkey_label(vk: int) -> str:
    """VK 码 -> 展示名；不认识的值按 Home 处理。"""
    for value, name in HOTKEY_CHOICES:
        if value == int(vk):
            return name
    return "Home"


def read_hotkey() -> int:
    r"""读菜单热键（HKCU\Software\VictoryMenu\MenuKey）。"""
    if not IS_WIN:
        return HOTKEY_VK_HOME
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HOTKEY_REG_PATH) as key:
            value, _ = winreg.QueryValueEx(key, HOTKEY_REG_NAME)
        candidate = int(value)
        if any(candidate == vk for vk, _ in HOTKEY_CHOICES):
            return candidate
    except Exception:
        pass
    return HOTKEY_VK_HOME


def write_hotkey(vk: int) -> tuple[bool, str]:
    """写菜单热键；DLL 每秒对齐一次，写完最迟 1 秒生效。"""
    if not IS_WIN:
        return False, "非 Windows 环境"
    vk = int(vk)
    if not any(vk == value for value, _ in HOTKEY_CHOICES):
        return False, "不支持这个键"
    try:
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, HOTKEY_REG_PATH, 0,
                                winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, HOTKEY_REG_NAME, 0, winreg.REG_DWORD, vk)
        return True, ""
    except Exception as e:
        return False, str(e)


def hotkey_taken(vk: int) -> tuple[bool, str]:
    """探测这个键是否被别的程序用 RegisterHotKey 独占。

    返回 (是否可用, 不可用原因)。注意 GetAsyncKeyState 读的是物理按键，
    游戏"用到"某个键不会让这里失败；这里拦的是被其它程序注册独占的情况。
    """
    if not IS_WIN:
        return True, ""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int,
                                          wintypes.UINT, wintypes.UINT]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.UnregisterHotKey.restype = wintypes.BOOL
        if user32.RegisterHotKey(None, HOTKEY_PROBE_ID, MOD_NOREPEAT, int(vk)):
            user32.UnregisterHotKey(None, HOTKEY_PROBE_ID)
            return True, ""
        err = int(ctypes.get_last_error() or 0)
        if err == ERROR_HOTKEY_ALREADY_REGISTERED:
            return False, "已被其它程序全局占用"
        return False, f"注册失败（Windows 错误 {err}）"
    except Exception as e:
        return True, f"无法探测占用：{e}"


class Trainer:
    """一个启动器实例对应一个 Trainer；所有路径都按实际释放目录解析。"""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else None
        self.last_error = ""

    # 路径
    def base_dir(self) -> Optional[Path]:
        candidates: list[Path] = []
        if self.root:
            candidates += [self.root / "trainer", self.root / "bin" / "trainer", self.root]
        here = Path(__file__).resolve().parent
        candidates += [here / "trainer", here / "bin" / "trainer", here.parent / "trainer"]
        meipass = str(getattr(sys, "_MEIPASS", "") or "")
        if meipass:
            candidates += [Path(meipass) / "payload_bin" / "trainer",
                           Path(meipass) / "trainer"]
        seen = set()
        for folder in candidates:
            try:
                key = str(folder.resolve()).lower()
            except Exception:
                key = str(folder).lower()
            if key in seen:
                continue
            seen.add(key)
            if (folder / CLI_NAME).is_file() and (folder / DLL_NAME).is_file():
                return folder
        return None

    def available(self) -> bool:
        return self.base_dir() is not None

    def exe(self, name: str) -> Optional[Path]:
        base = self.base_dir()
        if not base:
            return None
        path = base / name
        return path if path.is_file() else None

    @property
    def cli(self) -> Optional[Path]:
        return self.exe(CLI_NAME)

    @property
    def dll(self) -> Optional[Path]:
        return self.exe(DLL_NAME)

    # 目标窗口
    def targets(self) -> list[dict]:
        if not IS_WIN:
            return []
        own_pid = os.getpid()
        own_exe = ""
        try:
            own_exe = str(Path(sys.executable).resolve()).lower()
        except Exception:
            pass
        best: dict[int, dict] = {}
        for hwnd in _iter_windows():
            try:
                if not _user32.IsWindowVisible(hwnd):
                    continue
                title = _window_title(hwnd)
                pid = _pid_of(hwnd)
                if not pid or pid == own_pid:
                    continue
                path = _process_path(pid)
                if not _is_runner_path(path):
                    continue
                if own_exe and str(Path(path).resolve()).lower() == own_exe:
                    continue
                if _is_launcher_window(title, path):
                    continue
                area = _client_area(hwnd)
                if area <= 0:
                    continue
                item = {
                    "pid": pid,
                    "hwnd": hwnd,
                    "title": title or "VIctory",
                    "path": path,
                    "area": area,
                }
                old = best.get(pid)
                if old is None or old.get("area", 0) < area:
                    best[pid] = item
            except Exception:
                continue
        out = []
        for item in sorted(best.values(), key=lambda v: (v.get("title", ""), v["pid"])):
            item["injected"] = _module_loaded(item["pid"], DLL_NAME)
            item["menu_open"] = bool(_menu_window_for(item["pid"]))
            out.append(item)
        return out

    def find_target(self, pid: int) -> Optional[dict]:
        for item in self.targets():
            if int(item["pid"]) == int(pid):
                return item
        return None

    # CLI
    def _run_cli(self, args: Iterable[str], timeout: int = 35) -> dict:
        cli = self.cli
        if not cli:
            self.last_error = "内置修改器文件缺失：找不到 victorymenu-cli.exe"
            return {"ok": False, "code": -1, "out": self.last_error}
        base = cli.parent
        try:
            cp = subprocess.run(
                [str(cli), *[str(a) for a in args]],
                cwd=str(base),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                creationflags=CREATE_NO_WINDOW if IS_WIN else 0,
            )
            raw = b""
            raw += cp.stdout or b""
            if cp.stderr:
                raw += (b"\n" if raw else b"") + cp.stderr
            text = self._decode_console(raw)
            self.last_error = "" if cp.returncode == 0 else (text.strip() or f"退出码 {cp.returncode}")
            return {"ok": cp.returncode == 0, "code": cp.returncode, "out": text.strip()}
        except subprocess.TimeoutExpired:
            self.last_error = "修改器命令超时（游戏可能未响应）"
            return {"ok": False, "code": -2, "out": self.last_error}
        except Exception as e:
            self.last_error = f"修改器命令失败：{e}"
            return {"ok": False, "code": -3, "out": self.last_error}

    @staticmethod
    def _decode_console(raw: bytes) -> str:
        if not raw:
            return ""
        for enc in ("utf-8", "gb18030", "utf-16-le"):
            try:
                text = raw.decode(enc)
            except Exception:
                continue
            # utf-16-le 误判会产生大量 NUL；只在没有 NUL 时接受。
            if "\x00" not in text:
                return text
        return raw.decode("utf-8", errors="replace")

    def attach(self, pid: int) -> dict:
        res = self._run_cli(["attach", str(int(pid))], timeout=40)
        res["pid"] = int(pid)
        return res

    def detach(self, pid: int) -> dict:
        res = self._run_cli(["detach", str(int(pid))], timeout=20)
        res["pid"] = int(pid)
        return res

    # 菜单/目录
    def toggle_menu(self, pid: int) -> dict:
        target = self.find_target(pid)
        if not target:
            return {"ok": False, "out": "没有找到该 PID 的可见游戏窗口。"}
        menu_hwnd = _menu_window_for(int(pid))
        if menu_hwnd:
            if not _focus_window(menu_hwnd):
                return {"ok": False, "out": "无法把修改器菜单切到前台。"}
            ok = _send_key(VK_ESCAPE)
            return {"ok": ok, "out": "已发送 Esc，关闭修改器菜单。" if ok else "发送 Esc 失败。"}
        if not _focus_window(int(target["hwnd"])):
            return {"ok": False, "out": "无法把游戏窗口切到前台；请手动点一下游戏再按 Home。"}
        ok = _send_key(VK_HOME)
        return {"ok": ok, "out": "已发送 Home；游戏内应出现修改器面板。" if ok
                else "发送 Home 失败；请手动按 Home。"}

    def open_menu(self, pid: int) -> dict:
        """只打开，不切换；菜单已打开时直接返回成功。"""
        if _menu_window_for(int(pid)):
            return {"ok": True, "out": "修改器菜单已经打开。"}
        return self.toggle_menu(pid)

    @staticmethod
    def data_dir() -> Path:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "VictoryMenu"

    def logs_dir(self, create: bool = False) -> Path:
        path = self.data_dir() / "logs"
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def scripts_dir(self, create: bool = False) -> Path:
        path = self.data_dir() / "scripts"
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def examples_dir(self) -> Optional[Path]:
        base = self.base_dir()
        if not base:
            return None
        path = base / "examples"
        return path if path.is_dir() else None

    def install_examples(self) -> dict:
        src = self.examples_dir()
        if not src:
            return {"ok": False, "out": "内置 examples 目录不存在。"}
        dst = self.scripts_dir(create=True)
        copied = 0
        for item in src.glob("*.lua"):
            try:
                target = dst / item.name
                if not target.is_file():
                    shutil.copy2(item, target)
                    copied += 1
            except Exception:
                continue
        return {"ok": True, "copied": copied,
                "out": f"已安装 {copied} 个示例脚本到 {dst}"}


def _selftest() -> int:
    t = Trainer()
    base = t.base_dir()
    print(f"trainer_available={bool(base)}")
    print(f"base={base}")
    print(f"targets={len(t.targets())}")
    for item in t.targets():
        print(f"  PID {item['pid']}  {item['title']}  injected={item['injected']}  "
              f"menu={item['menu_open']}  [{item['path']}]")
    return 0 if base else 1


if __name__ == "__main__":
    raise SystemExit(_selftest())
