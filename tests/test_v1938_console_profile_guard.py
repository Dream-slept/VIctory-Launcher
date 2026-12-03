# coding: utf8
"""V1.9.38：series-s 与 1440p 输出必须在启动前对齐，不能留给引擎退出 1。

现场失败：config 是 series-s + 2560x1440，兼容档命令行是 series-x + --res 1440，
但 F1 的 victory-settings.txt 里残留 VICTORY_MENU_CONSOLE=series-s /
VICTORY_MENU_RES=1080to1440。play.rs:292 先读保存值，于是 series_s=true；
run.rs:169 对 native_1440p 硬校验 Series X，直接报
"1440p output needs the Series X profile" 并以退出码 1 结束。
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


def _play_rs_settings(f1: dict, res_arg: str = "1440", series_s_flag: bool = False):
    """复刻 play.rs settings() 的取值顺序：保存值 > 命令行 flag/默认。"""
    saved_console = f1.get("VICTORY_MENU_CONSOLE")
    if saved_console is None:
        series_s = series_s_flag
    else:
        series_s = str(saved_console).strip().lower() == "series-s"
    saved_res = str(f1.get("VICTORY_MENU_RES") or "").strip().lower()
    res = saved_res if saved_res in ("1440", "4k", "1080to1440") else res_arg
    return series_s, res


def test_series_s_is_only_legal_for_1080_class_output():
    assert core.console_for_output("series-s", {"output": "2560x1440"}) == "series-x"
    assert core.console_for_output("series-s", {"output": "3840x2160"}) == "series-x"
    # 1080 档（Series S 的 720/900 场景放大到 1440）才允许 series-s
    assert core.console_for_output("series-s", {"output": "1920x1080"}) == "series-s"
    assert core.console_for_output("series-s", {"output": "1280x720"}) == "series-s"
    assert core.console_for_output("series-x", {"output": "2560x1440"}) == "series-x"
    # 非法值一律落回引擎默认档
    assert core.console_for_output("scarlett", {"output": "1920x1080"}) == "series-x"


def test_compat_profile_always_resolves_series_x_and_native_1440():
    assert core.menu_res_for_launch({"output": "1920x1080"}, compat=True) == "1440"
    assert core.console_for_output("series-s", {"output": "1920x1080"},
                                   compat=True) == "series-x"
    args = core.rtx_play_args({"output": "2560x1440"}, {}, "series-x", compat=True)
    assert "--series-s" not in args
    assert args[args.index("--res") + 1] == "1440"


def test_f1_env_for_mode_writes_menu_console():
    env = core.f1_env_for_mode("off", 0, "1440", "series-x")
    assert env["VICTORY_MENU_CONSOLE"] == "series-x"
    assert env["VICTORY_MENU_RES"] == "1440"
    env_s = core.f1_env_for_mode("fsr3_2x", 2, "1080to1440", "series-s")
    assert env_s["VICTORY_MENU_CONSOLE"] == "series-s"
    # 不传参数时与默认启动档一致，不会留下 series-s
    assert core.f1_env_for_mode("off", 0)["VICTORY_MENU_CONSOLE"] == "series-x"


def test_sync_f1_console_overwrites_poison_and_verifies(tmp_path):
    settings = tmp_path / "victory-settings.txt"
    settings.write_text(
        "VICTORY_MENU_FG_TYPE=fsr\n"
        "VICTORY_MENU_FRAMEGEN=2\n"
        "VICTORY_MENU_RES=1080to1440\n"
        "VICTORY_MENU_CONSOLE=series-s\n"
        "VICTORY_NATIVE_1440P=1\n",
        encoding="utf-8")

    ok, why = core.sync_f1_console(tmp_path, "series-x", "1440")
    assert ok, why

    got = core.read_f1_settings(tmp_path)
    assert got["VICTORY_MENU_CONSOLE"] == "series-x"
    assert got["VICTORY_MENU_RES"] == "1440"
    # 派生键必须被清掉，否则 series-s 时代仍会带 native 标志进 run.rs
    assert "VICTORY_NATIVE_1440P" not in got
    assert "VICTORY_RENDER_1080P" not in got
    # 其它 F1 项原样保留
    assert got["VICTORY_MENU_FRAMEGEN"] == "2"

    series_s, res = _play_rs_settings(got)
    assert series_s is False
    assert res == "1440"


def test_old_f1_file_would_have_failed_before_sync(tmp_path):
    """反证：未同步时同样的文件确实会推出 series-s + 1440p 的非法组合。"""
    poison = {"VICTORY_MENU_CONSOLE": "series-s",
              "VICTORY_MENU_RES": "1080to1440"}
    series_s, res = _play_rs_settings(poison)
    assert series_s is True
    # run.rs:169：native_1440p 来自 --set VICTORY_NATIVE_1440P=1，与 res 无关
    assert res != "1440"
    assert core.console_for_output("series-s", {"output": "2560x1440"}) == "series-x"


def test_sync_f1_console_reports_unwritable_file(tmp_path):
    target = tmp_path / "victory-settings.txt"
    target.mkdir()  # 目录占位：写文件必然失败
    ok, why = core.sync_f1_console(tmp_path, "series-x", "1440")
    assert ok is False
    assert "写入失败" in why


def test_launch_path_syncs_f1_before_building_play_args():
    """启动链顺序：先判控制台并同步 F1，再拼 play 参数。"""
    src = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    guard = src.index("core.console_for_output(console, gcfg, compat=rtx_compat)")
    sync = src.index("core.sync_f1_console(self.data_root")
    args = src.index("play_args = rtx_play_args(")
    assert guard < sync < args
    # 写失败必须拦住，而不是继续拉起引擎
    assert "设置文件对不上，已停止启动" in src

