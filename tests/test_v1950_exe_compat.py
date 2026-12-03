# coding: utf8
"""V1.9.50：移植层“exe 不是未修改零售版”的识别与 1080p 兼容档。"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import play_log_diag as diag  # noqa: E402
import ui_app  # noqa: E402
import victory_launcher as vl  # noqa: E402

_MESSAGE = (
    "D:\\XLQ\\.victory_prompt_sessions\\session-77948452318488e0\\"
    "game_scarlett_master.exe is not the unchanged retail executable of "
    "version 1.0.2.1 (another build, or changed in place, for example by an "
    "FPS patch). 1440p output and DLSS need the unchanged file: restore it, "
    "or choose the 1080p class or DLSS off."
)


def test_parse_marks_exe_integrity_rejection():
    log = ROOT / "_pytest_tmp_1950_exe.log"
    log.write_text("Error: " + _MESSAGE + "\n", encoding="utf-8")
    info = diag.parse_log(log)
    assert info["exe_not_retail"] is True
    assert info["crash_stage"] == "exe_integrity"
    result = diag.diagnose(info)
    assert any("不是未修改" in x for x in result["reasons"])


def test_diagnose_launch_failure_surfaces_exe_not_retail():
    result = vl.diagnose_launch_failure(
        1, None, None, {"excerpt": _MESSAGE, "exit_category": "d3d12"})
    codes = [c.get("code") for c in result.get("causes") or []]
    assert "exe_not_retail" in codes
    fatal = [c for c in result["causes"] if c.get("level") == "fatal"]
    assert fatal and fatal[0]["code"] == "exe_not_retail"


def test_compat_plan_uses_game_allowed_1080p_class_and_no_dlss():
    src = inspect.getsource(ui_app.App._apply_exe_compat_plan)
    assert '"output": "1920x1080"' in src
    assert '"dlss": "off"' in src
    assert '"framegen": 0' in src
    assert '"dlssg_sm86": False' in src
    assert 'self.cfg["console"] = "series-s"' in src
    assert 'self.cfg["console_auto"] = False' in src
    assert 'self.cfg["rtx_compat"] = False' in src
    assert "1080to1440" in src
