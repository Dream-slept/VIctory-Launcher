# coding: utf8
"""双开测试：第二个实例应在 6 秒内退出，且不弹阻塞对话框。"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
APP = ROOT / "ui_app.py"


def main() -> int:
    env = dict(__import__("os").environ)
    env["PYTHONIOENCODING"] = "utf-8"
    first = subprocess.Popen([PY, str(APP), "--smoke"], cwd=str(ROOT),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    time.sleep(1.4)
    t0 = time.perf_counter()
    try:
        second = subprocess.run([PY, str(APP), "--smoke"], cwd=str(ROOT),
                                capture_output=True, text=True, timeout=6, env=env)
        dt = time.perf_counter() - t0
        print(f"SECOND_RC={second.returncode} SECONDS={dt:.2f}")
        print("SECOND_OUT=", (second.stdout or "").strip()[-500:])
        print("SECOND_ERR=", (second.stderr or "").strip()[-1500:])
        ok = second.returncode == 0 and dt < 4.0 and "Traceback" not in (second.stderr or "")
    except subprocess.TimeoutExpired:
        print("SECOND_TIMEOUT (likely blocking MessageBox)")
        ok = False
    finally:
        try:
            first.terminate()
            first.wait(timeout=4)
        except Exception:
            first.kill()
    print("SINGLE_INSTANCE_TEST", "OK" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
