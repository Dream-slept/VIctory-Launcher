# coding: utf8
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import xess_runtime as xr


def test_check_log_accepts_real_215fps_series_x_header(tmp_path):
    header = (
        "# console=series-x build=release preload=False switches: "
        "VICTORY_NATIVE_1440P=1 VICTORY_DLSS_MODE=performance "
        "VICTORY_FRAME_INTERVAL_US=1000 VICTORY_TEXTURE_ROOM_PERCENT=95 "
        "VICTORY_THIN=0 VICTORY_CARD_AWAKE=1 VICTORY_TEXTURE_CATCHUP=0 "
        "VICTORY_WATER_LIGHT=1 VICTORY_MFG_UNLOCKER=1 VICTORY_MENU_RES=1440"
    )
    p = tmp_path / "victory.log"
    p.write_text(header + "\n" + "2026-01-01 INFO host: 21.5 fps, 46.4 ms/frame\n",
                 encoding="utf-8")
    res = xr.check_log(p)
    assert res["header_ok"] is True
    assert res["fps_ok"] is True
    assert res["fps"] == 21.5
    assert res["forbidden"] == []


def test_check_log_rejects_1080to1440_and_low_memory(tmp_path):
    header = (
        "# console=series-s switches: VICTORY_MENU_RES=1080to1440 "
        "VICTORY_BO_LOW_MEMORY=1 VICTORY_TEXTURE_ROOM_PERCENT=84 "
        "VICTORY_THIN=0 VICTORY_MFG_UNLOCKER=1"
    )
    p = tmp_path / "victory.log"
    p.write_text(header + "\n" + "INFO host: 9.4 fps, 106.0 ms/frame\n",
                 encoding="utf-8")
    res = xr.check_log(p)
    assert res["header_ok"] is False
    assert res["fps_ok"] is False
    assert "VICTORY_MENU_RES=1080to1440" in res["forbidden"]
    assert "console=series-x" in res["missing"]
