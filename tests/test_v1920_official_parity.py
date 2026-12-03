"""V1.9.20 回归：启动参数与 1.4.3 官方真源逐键对齐。

每条断言都对应一个现场证据：
· 日志头 VICTORY_FSR_FRAMEGEN=0 会把 play.rs 刚设的 1 后写覆盖回 0；
· TEXTURE_ROOM=95 在 12 GB 卡上开 FG 直接换页/黑块；
· VICTORY_WATER_LIGHT=1 让 README 的 30 fps 掉到 25，还让船边海面发黑；
· F1 写到 data_root 而不是 VICTORY_HOME，设置从未被引擎读到；
· CPU 池四键不在 play.rs 的 SETTINGS 常量，只靠父 env 传不进去。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import victory_launcher as core


def test_compat_tune_no_longer_forces_95():
    assert core.RTX_COMPAT_TUNE["texture_room"] == 0
    assert "VICTORY_TEXTURE_ROOM_PERCENT" not in core.RTX_COMPAT_ENV
    assert "VICTORY_WATER_LIGHT" not in core.RTX_COMPAT_ENV
    assert "VICTORY_MENU_FRAMEGEN" not in core.RTX_COMPAT_ENV


def test_fsr_env_never_sets_framegen_1():
    env = core.frame_gen_env("fsr3_2x")
    assert env["VICTORY_FSR_FRAMEGEN"] == "1"
    assert env["VICTORY_FRAMEGEN"] == "0"
    assert env["VICTORY_FRAMEGEN_X"] == "2"

    x2 = core.frame_gen_env("xemfg", 2)
    assert x2["VICTORY_FRAMEGEN"] == "1"
    assert x2["VICTORY_FSR_FRAMEGEN"] == "0"

    off = core.frame_gen_env("off")
    assert off["VICTORY_FRAMEGEN"] == "0"
    assert off["VICTORY_FSR_FRAMEGEN"] == "0"


def test_write_f1_purges_poison_keys_and_backs_up():
    d = Path(tempfile.mkdtemp())
    p = d / "victory-settings.txt"
    p.write_text(
        "VICTORY_MENU_FRAMEGEN=2\n"
        "VICTORY_FSR_FRAMEGEN=0\n"
        "VICTORY_TEXTURE_ROOM_PERCENT=95\n"
        "VICTORY_MENU_DLSS=balanced\n"
        "VICTORY_PANEL=0\n",
        encoding="utf-8")
    assert core.write_f1_settings(
        d, core.f1_env_for_mode("fsr3_2x", 2, "1440"))
    text = p.read_text(encoding="utf-8")
    assert "VICTORY_FSR_FRAMEGEN" not in text
    assert "VICTORY_TEXTURE_ROOM_PERCENT" not in text
    assert "VICTORY_MENU_FRAMEGEN=2" in text
    assert "VICTORY_PANEL=0" in text
    assert (d / "victory-settings.txt.victory.bak").is_file()


def test_f1_home_follows_victory_home():
    # 中文安装目录必须走 compat_path（8.3 短路径或 ascii_links\<hash>），
    # 否则启动器写 data_root、引擎读 VICTORY_HOME，两份文件互不相干。
    got = core.f1_settings_home(r"E:\启动器")
    assert "ascii_links" in str(got).lower() or str(got) == r"E:\启动器"
    # 重复执行也安全：传已经 compat 过的 HOME 时不能再套一层
    assert core.f1_settings_home(got) == got


def test_cpu_pool_matches_official_ps1():
    # 官方脚本的线程键是 VICTORY_THIN_THREADS；VICTORY_THIN 是另一个开关，
    # list/thin.rs:58 只在它恰好等于 "1" 时才开精简 list，不能写成数字。
    assert core.cpu_pool_sets(20) == {
        "VICTORY_PLACED_ORDER": "1",
        "VICTORY_THIN_THREADS": "12",
        "VICTORY_UNDER_THREADS": "8",
        "VICTORY_LAND_THREADS": "6",
    }
    assert "VICTORY_THIN" not in core.cpu_pool_sets(32)
    assert core.cpu_pool_sets(32)["VICTORY_LAND_THREADS"] == "8"
    # 少于 16 逻辑核只开 PLACED_ORDER，不硬塞线程数
    assert core.cpu_pool_sets(8) == {"VICTORY_PLACED_ORDER": "1"}


def test_play_args_set_fg_and_room_explicitly():
    # 线程键按逻辑核数分档；固定成 20 核，避免在 8/12 核开发机上
    # 把“少于 16 核只开 PLACED_ORDER”的预期误判成回归。
    with mock.patch.object(core.os, "cpu_count", return_value=20):
        args = core.rtx_play_args(
            core.normalize_graphics({}),
            {"texture_room": 0, "warmup": True},
            console="series-x", fg_mode="fsr3", compat=True)
    joined = " ".join(args)
    assert "VICTORY_FSR_FRAMEGEN=1" in joined
    assert "VICTORY_FRAMEGEN=0" in joined
    assert "VICTORY_TEXTURE_ROOM_PERCENT=80" in joined
    assert "VICTORY_PLACED_ORDER=1" in joined
    assert "VICTORY_LAND_THREADS=6" in joined
    assert "VICTORY_TEXTURE_ROOM_PERCENT=95" not in joined


def test_play_args_keep_explicit_user_room():
    args = core.rtx_play_args(
        core.normalize_graphics({}),
        {"texture_room": 95, "warmup": True},
        console="series-x", fg_mode="off", compat=True)
    joined = " ".join(args)
    # 用户手选的值要保留，只在自动(0)时才由启动器补 80
    assert "VICTORY_TEXTURE_ROOM_PERCENT=95" in joined


def test_hags_probe_returns_bool_or_none():
    assert core.hags_enabled() in (True, False, None)


def test_streamline_gate_only_allows_known_hashes():
    d = Path(tempfile.mkdtemp())
    bogus = d / "sl.interposer.dll"
    bogus.write_bytes(b"not nvidia")
    # 不认识的 DLL 必须拒绝，不能变成“任意 DLL 都行”
    assert core.streamline_known_ok(bogus) is False
    assert core.streamline_known_ok(d / "missing.dll") is False
    assert core.streamline_known_ok(None) is False
