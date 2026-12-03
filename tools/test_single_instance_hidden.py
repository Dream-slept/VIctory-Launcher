# coding: utf8
"""单实例隐藏窗口测试（使用独立互斥作用域，不干扰用户正在运行的启动器）。"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
APP = ROOT / "ui_app.py"
ENV = dict(os.environ)
ENV["VICTORY_INSTANCE_SCOPE"] = "selftest_hidden"

u32 = ctypes.WinDLL("user32", use_last_error=True)
u32.EnumWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u32.IsWindowVisible.argtypes = [wintypes.HWND]
u32.IsWindowVisible.restype = wintypes.BOOL
u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]


def windows_of_pid(pid: int):
    out = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(h, _l):
        p = wintypes.DWORD()
        u32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid:
            buf = ctypes.create_unicode_buffer(512)
            u32.GetWindowTextW(h, buf, 512)
            cls = ctypes.create_unicode_buffer(256)
            u32.GetClassNameW(h, cls, 256)
            out.append((h, cls.value, buf.value, bool(u32.IsWindowVisible(h))))
        return True

    u32.EnumWindows(cb, 0)
    return out


def main() -> int:
    first = subprocess.Popen([PY, str(APP), "--smoke", "--test-show"],
                             cwd=str(ROOT), env=ENV)
    ok = False
    try:
        wins = []
        for _ in range(200):
            wins = [w for w in windows_of_pid(first.pid)
                    if w[2].lower().startswith("victory") and "tk" in w[1].lower()]
            if wins:
                break
            if first.poll() is not None:
                break
            time.sleep(0.1)
        print("WINDOWS=", [(w[0], w[1], w[2], w[3]) for w in wins],
              "ALIVE=", first.poll())
        if not wins:
            print("NO_WINDOW")
            return 1
        hwnd = wins[0][0]
        u32.ShowWindow(hwnd, 0)      # SW_HIDE，等价于托盘/隐藏状态
        time.sleep(0.2)
        print("AFTER_HIDE_VISIBLE=", bool(u32.IsWindowVisible(hwnd)))
        t0 = time.perf_counter()
        second = subprocess.run([PY, str(APP), "--smoke", "--test-show"],
                                cwd=str(ROOT), env=ENV,
                                capture_output=True, text=True, timeout=8)
        dt = time.perf_counter() - t0
        time.sleep(0.35)
        visible = bool(u32.IsWindowVisible(hwnd))
        print(f"SECOND_RC={second.returncode} SECONDS={dt:.2f} VISIBLE_AFTER={visible}")
        print("SECOND_ERR=", (second.stderr or "").strip()[-500:])
        ok = visible and second.returncode == 0 and dt < 5
    finally:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(first.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except Exception:
            first.kill()
    print("HIDDEN_SINGLE_INSTANCE_TEST", "OK" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
