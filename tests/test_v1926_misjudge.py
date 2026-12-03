"""V1.9.26 约定：一次干净的 30 fps 运行不能被判成"显存或内存不足"。

现场事故（2026-11-29 18:48，logs/victory_20261129_184820_108.log）：
3796 行、22 秒、30.0 fps、0 条 ERROR，启动器却报
"退出码 1 / 判定：显存或内存不足"。两个独立原因：

1. parse_victory_log 拿整篇文本做子串匹配，
   "the texture queue's room" 里的 "room" 命中关键词 "oom"。
2. _fg_fallback 在 FSR3 0 出帧时无条件 taskkill /F /T 再重启，
   把这份能玩的画面自己杀掉，于是退出码变成 1。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


CLEAN = (
    "2026-11-29T10:48:20Z  INFO victory_gpu::streamline: "
    "the texture queue's room: 1402 MB in use 1358 MB free\n"
    "2026-11-29T10:48:24Z  INFO victory_gpu::shader: "
    "shaders from the cache and translated so far hits=1565 misses=0\n"
    "2026-11-29T10:48:44Z  INFO victory_gpu::frame: 30.0 fps, 33.3 ms/frame\n"
    "2026-11-29T10:48:44Z  INFO victory_gpu::frame: "
    "frame times: 30 frames, median 33.3 ms, p95 34.3 ms, p99 34.9 ms\n"
)


def _log(tmp_path, body):
    p = tmp_path / "victory.log"
    p.write_text(body, encoding="utf-8")
    return str(p)


def test_clean_30fps_log_is_not_oom(tmp_path):
    r = core.parse_victory_log(_log(tmp_path, CLEAN))
    assert r["ok"] is True
    assert r["exit_category"] != "oom", r


def test_clean_30fps_log_is_not_gpu_or_shader(tmp_path):
    """模块前缀 victory_gpu:: 和 "shaders from the cache" 不是故障。"""
    r = core.parse_victory_log(_log(tmp_path, CLEAN))
    assert r["exit_category"] not in ("gpu", "shader"), r
    assert "显存" not in (r["title"] or ""), r
    assert "显存" not in (r["advice"] or ""), r


def test_real_oom_still_detected(tmp_path):
    body = ("2026-11-29T10:00:00Z ERROR victory_gpu::alloc: "
            "out of memory: requested 2048 MB\n")
    r = core.parse_victory_log(_log(tmp_path, body))
    assert r["exit_category"] == "oom", r


def test_room_token_alone_never_triggers_oom(tmp_path):
    body = ("2026-11-29T10:00:00Z WARN victory_gpu::pool: "
            "the texture queue's room is tight: 1402 MB in use\n")
    r = core.parse_victory_log(_log(tmp_path, body))
    assert r["exit_category"] != "oom", r


def test_fg_fallback_never_kills_running_game():
    """V1.9.29：实测 0 出帧只报告，不 taskkill、不自动重启。

    的做法是“先判活，活着就 return”；用户随后要求彻底去掉保底，
    所以现在这条断言更强：函数体里根本不能出现杀进程和重启。
    """
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    i = src.index("def _fg_fallback(")
    j = src.index("def _probe_fg_runtime(")
    body = src[i:j]
    assert "_kill_launch_tree_silent" not in body, "不允许杀游戏"
    assert "after(6000" not in body, "不允许自动重启"
    assert "不自动改设置" in body
