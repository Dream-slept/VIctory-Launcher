# coding: utf8
"""P0/P5 导航耗时基线：只读启动 UI，不联网、不启动游戏。

用法：python tools/bench_nav.py [输出 json]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import ui_app  # noqa: E402


def timed(fn):
    t0 = time.perf_counter()
    fn()
    return round((time.perf_counter() - t0) * 1000, 2)


def main() -> int:
    app = ui_app.App(smoke=True)
    # smoke 模式自带 2.2s 自动退出；基准测试要自己控制生命周期，先摘掉它。
    try:
        for aid in app.tk.call("after", "info"):
            try:
                script = str(app.tk.call("after", "info", aid))
            except Exception:
                continue
            if "_smoke_done" in script or "smoke_done" in script:
                app.after_cancel(aid)
    except Exception:
        pass
    out = {}
    try:
        out["init"] = timed(app.update)
        out["go_launch_first"] = timed(lambda: app.go("launch"))
        out["update_launch_first"] = timed(app.update)
        out["go_repo_first"] = timed(lambda: app.go("repo"))
        out["update_repo_first"] = timed(app.update)
        out["go_launch_second"] = timed(lambda: app.go("launch"))
        import cProfile
        import pstats
        prof = cProfile.Profile()
        t0 = time.perf_counter()
        prof.enable()
        app.update()
        prof.disable()
        out["update_launch_second"] = round((time.perf_counter() - t0) * 1000, 2)
        stats = pstats.Stats(prof)
        out["top"] = []
        for func, rec in sorted(stats.stats.items(), key=lambda kv: kv[1][3], reverse=True)[:15]:
            out["top"].append({
                "func": f"{func[0]}:{func[1]}:{func[2]}",
                "calls": rec[1],
                "tottime_ms": round(rec[2] * 1000, 2),
                "cumtime_ms": round(rec[3] * 1000, 2),
            })
        out["go_repo_second"] = timed(lambda: app.go("repo"))
        out["update_repo_second"] = timed(app.update)
        out["go_settings"] = timed(lambda: app.go("settings"))
        out["update_settings"] = timed(app.update)
    finally:
        try:
            app.destroy()
        except Exception:
            pass
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
