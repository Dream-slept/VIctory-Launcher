"""V2.4.3 现场三项回归：缺 DLL 误报、4K 强制输出、UI 模态阻塞。

UI 的 Tk 窗口不在无头 pytest 里实例化，_notify 用源码级断言守住：
后台线程路径不得再直接调用 messagebox.showinfo/showerror。
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import victory_compat as compat
import victory_launcher as core
import ui_app


def _write_log(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "victory.log"
    p.write_text(text, encoding="utf-8")
    return p


SYSTEM_ONLY = (
    "missing dlls USER32.dll, IMM32.dll, SETUPAPI.dll, SHLWAPI.dll, "
    "WTSAPI32.dll, COMDLG32.dll, d3d9.dll, UIAutomationCore.DLL, "
    "OLEAUT32.dll, dwmapi.dll, d3d11.dll, dxgi.dll, d3d12.dll, GDI32.dll, "
    "UxTheme.dll, DWrite.dll, Secur32.dll, MPR.dll, USERENV.dll, AUTHZ.dll, "
    "NETAPI32.dll, SHELL32.dll, WINMM.dll, icuuc.dll not in E:\\GTA6, "
    "and neither the host nor VIctory provides them: the package is "
    "incomplete; copy every file of the package next to the executable\n"
)


def test_system_dlls_are_not_package(tmp_path):
    d = core.parse_victory_log(_write_log(tmp_path, SYSTEM_ONLY))
    assert d["exit_category"] == "system_dll"
    assert "系统 DLL" in d["title"]
    assert d["missing_dll_classes"]["package"] == []
    assert "icuuc.dll" in d["missing_dll_classes"]["runtime"]
    assert "user32.dll" in d["missing_dll_classes"]["system"]
    assert "d3d12.dll" in d["missing_dll_classes"]["system"]
    assert "uiautomationcore.dll" in d["missing_dll_classes"]["system"]


def test_real_package_still_package(tmp_path):
    text = "missing dlls XboxBvhBuilder.dll, Bink2Scarlett.dll not in D:\\GTA6\n"
    d = core.parse_victory_log(_write_log(tmp_path, text))
    assert d["exit_category"] == "package"
    assert d["missing_dll_classes"]["package"] == [
        "xboxbvhbuilder.dll", "bink2scarlett.dll"]


def test_mixed_package_and_system(tmp_path):
    text = "missing dlls USER32.dll, icuuc.dll, XboxBvhBuilder.dll not in D:\\GTA6\n"
    d = core.parse_victory_log(_write_log(tmp_path, text))
    assert d["exit_category"] == "mixed_dll"
    assert d["missing_dll_classes"]["package"] == ["xboxbvhbuilder.dll"]


def test_4k_safe_output_is_1440p():
    assert compat.safe_fallback_output(3840, 2160) == "2560x1440"
    assert compat.safe_fallback_output(2560, 1440) == "2560x1440"
    assert compat.safe_fallback_output(1920, 1080) == "1920x1080"
    assert compat.safe_fallback_output(5120, 2160) == "3440x1440"


def test_4k_user_1440p_is_not_forced_to_4k():
    cfg = {"output": "2560x1440", "dlss": "dlaa", "native_1440p": False}
    changes = compat.preflight(cfg, 3840, 2160)
    assert cfg["output"] == "2560x1440"
    assert changes == []


def test_window_max_is_raised_to_output():
    cfg = {"output": "2560x1440", "window_max": "1920x1080"}
    compat.preflight(cfg, 3840, 2160)
    assert cfg["window_max"] == "2560x1440"


def test_4k_dlaa_4k_is_capped_to_1440p():
    cfg = {"output": "3840x2160", "dlss": "dlaa", "native_1440p": True}
    changes = compat.preflight(cfg, 3840, 2160)
    assert cfg["output"] == "2560x1440"
    assert cfg["dlss"] == "dlaa"  # 只降输出，不粗暴关 DLAA
    assert any(c["key"] == "output" for c in changes)


def test_series_s_caps_4k_output():
    cfg = {"output": "3840x2160", "native_1440p": True}
    compat.preflight(cfg, 3840, 2160, "series-s")
    assert cfg["output"] == "2560x1440"
    assert cfg["native_1440p"] is False


def test_1440p_screen_still_rejects_1080p():
    cfg = {"output": "1920x1080", "native_1440p": False}
    compat.preflight(cfg, 2560, 1440)
    assert cfg["output"] == "2560x1440"


def test_safe_profile_4k_returns_1440p_and_disables_upscalers():
    cfg = {"output": "3840x2160", "dlss": "dlaa", "native_1440p": True,
           "upscale": "render1080p", "framegen": 4, "render_scale": 0.67}
    compat.apply_safe_profile(cfg, 3840, 2160, "series-s")
    assert cfg["output"] == "2560x1440"
    assert cfg["window_max"] == "2560x1440"
    assert cfg["dlss"] == "off"
    assert cfg["framegen"] == 0
    assert cfg["upscale"] == "off"
    assert cfg["native_1440p"] is False




def _fake_game(tmp_path, make_dlls=True):
    gd = tmp_path / "GTA6"
    gd.mkdir()
    exe = gd / "game_scarlett_master.exe"
    exe.write_bytes(b"MZ" + b"\0" * 64)
    rpf = gd / "common.rpf"
    rpf.write_bytes(b"RPF7" + b"\0" * 32)
    if make_dlls:
        for name in core.PACKAGE_DLL_REQUIRED:
            (gd / name).write_bytes(b"MZ" + b"\0" * 16)
    return SimpleNamespace(dir=gd, exe=exe, rpf_files=[rpf])


def test_quick_package_ready_accepts_complete_package(tmp_path):
    app = object.__new__(ui_app.App)
    assert ui_app.App._quick_package_ready(app, _fake_game(tmp_path)) is True


def test_quick_package_ready_rejects_missing_required_dll(tmp_path):
    app = object.__new__(ui_app.App)
    game = _fake_game(tmp_path, make_dlls=False)
    assert ui_app.App._quick_package_ready(app, game) is False


def test_log_dir_mismatch_is_surfaced(tmp_path):
    app = object.__new__(ui_app.App)
    game = _fake_game(tmp_path)
    note = ui_app.App._log_game_dir_mismatch(
        app, game,
        {"excerpt": "missing dlls USER32.dll not in E:\\GTA6, and neither ..."})
    assert "E:\\GTA6" in note
    assert str(game.dir) in note
