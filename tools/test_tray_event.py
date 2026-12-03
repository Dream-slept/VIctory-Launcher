# coding: utf8
"""托盘隐藏 + 命名事件唤醒测试。"""
from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import ui_app  # noqa: E402

EVENT = "Local\\VictoryLauncher_Show_Test"


def main() -> int:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL,
                                 wintypes.LPCWSTR]
    k32.CreateEventW.restype = wintypes.HANDLE
    ev = k32.CreateEventW(None, False, False, EVENT)
    app = ui_app.App(smoke=True)
    try:
        for aid in app.tk.call("after", "info"):
            try:
                script = str(app.tk.call("after", "info", aid))
            except Exception:
                continue
            if "_smoke_done" in script:
                app.after_cancel(aid)
        app.install_show_event(ev)
        app.update()
        app._hide_to_tray()
        app.update()
        before = app.state()
        print("MANUAL_SHOW_BEFORE=", before)
        try:
            app._show_from_tray()
            app.update()
            print("MANUAL_SHOW_AFTER=", app.state())
        except Exception as e:
            print("MANUAL_SHOW_EXC=", repr(e))
        app._hide_to_tray()
        app.update()
        before = app.state()
        code = ("import ctypes;from ctypes import wintypes;"
                "k=ctypes.WinDLL('kernel32');"
                "h=k.OpenEventW(0x0002,False," + repr(EVENT) + ");"
                "print('HANDLE',bool(h));print('SET',bool(k.SetEvent(h)))")
        res = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, timeout=5)
        print("EVENT_CHILD=", (res.stdout or "").strip(),
              (res.stderr or "").strip()[-300:])
        after = before
        for _ in range(40):
            app.update()
            time.sleep(0.05)
            after = app.state()
            if after != "withdrawn":
                break
        print(f"STATE_BEFORE={before} STATE_AFTER={after}")
        ok = before == "withdrawn" and after != "withdrawn"
    finally:
        try:
            app.destroy()
        except Exception:
            pass
    print("TRAY_EVENT_TEST", "OK" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
