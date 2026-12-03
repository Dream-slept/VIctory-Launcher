"""V1.9.27 约定：预热必须走官方 preload 的第二件事 victory warm。

官方三件事（apps\\victory\\src\\main.rs:494-496）：
    translate::precompile(paths, jobs)
    warm::run(jobs, None, false, false, None)
    warm::into_library(jobs)

及以前启动器只做第一件（translate --warm all），而 pipelines 目录里
从没出现过 warm-done.txt —— 说明 warm 一次都没跑过。PSO 全留给运行时现编，
表现为进新区域/新特效卡顿、PSO 未就绪的 draw 被跳过（画面缺件）。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


def test_missing_game_dir_is_reported(tmp_path):
    r = core.warm_pipelines(ROOT, game_dir=None, cache_root=tmp_path)
    assert r["ok"] is False
    assert "游戏目录" in r["error"]


def test_missing_exe_is_reported(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    (tmp_path / "pipelines").mkdir(parents=True, exist_ok=True)
    (tmp_path / "pipelines" / "early-pipelines.txt").write_text("a\n", encoding="utf-8")
    r = core.warm_pipelines(ROOT, game_dir=game, exe_path=tmp_path / "nope.exe",
                            cache_root=tmp_path)
    assert r["ok"] is False
    assert r["error"]


def test_no_run_record_asks_for_one_playthrough(tmp_path):
    """early-pipelines.txt 由 run 写；没有它就不要盲跑 warm。"""
    game = tmp_path / "game"
    game.mkdir()
    (game / "game_scarlett_master.exe").write_bytes(b"MZ")
    exe = tmp_path / "victory.exe"
    exe.write_bytes(b"MZ")
    r = core.warm_pipelines(ROOT, game_dir=game, exe_path=exe, cache_root=tmp_path)
    assert r["ok"] is False
    assert "先正常进一次游戏" in r["error"]


def test_warm_uses_official_used_flag():
    src = (ROOT / "victory_launcher.py").read_text(encoding="utf-8")
    i = src.index("def warm_pipelines(")
    j = src.index("def warm_cache(")
    body = src[i:j]
    assert '"warm"' in body, "必须调用官方 warm 子命令"
    assert '"--used"' in body, "默认只做加载阶段会画的那批"
    assert "warm-done.txt" in body, "进度按官方记账文件算"
    assert "VICTORY_HOST_WAVE" in body, "main.rs:259 要求带上 run 的主机参数"


def test_preheat_chain_no_longer_compiles_pipelines():
    """V1.9.32：用户要求不要编译管线，预热链只跑 translate。"""
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    i = src.index("def _preheat_run(")
    j = src.index("def _preheat_retry_run(")
    body = src[i:j]
    assert "warm_cache(" in body
    assert "warm_pipelines(" not in body, "预热链不得再调 warm_pipelines"
