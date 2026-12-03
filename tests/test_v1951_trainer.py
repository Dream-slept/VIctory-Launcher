# coding: utf8
"""V1.9.51/1.9.52：修改器桥接、内置文件与启动器窗口过滤。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import trainer_bridge as trainer  # noqa: E402


def test_runner_name_filter_excludes_launcher():
    assert trainer._is_runner_path(r"C:\game\bin\victory.exe")
    assert trainer._is_runner_path(r"C:\game\bin\victory_nvidia.exe")
    assert trainer._is_runner_path(r"C:\game\bin\victory-rtx.exe")
    assert not trainer._is_runner_path(
        r"C:\Users\player\Desktop\VIctory启动器_V1.9.50.exe")
    assert not trainer._is_runner_path(
        r"C:\Users\player\Desktop\VIctory启动器_V1.9.51.exe")
    assert not trainer._is_runner_path(
        r"C:\Users\player\Desktop\VIctory启动器_V1.9.52.exe")
    assert trainer._is_runner_path(r"C:\game\bin\game_scarlett_master.exe")
    assert trainer._is_runner_path(r"C:\game\bin\Americas.exe")
    assert trainer._is_runner_path(r"C:\game\bin\sga.exe")


def test_trainer_payload_is_complete():
    payload = ROOT.parent / "BUILD_STAGE" / "payload_bin" / "trainer"
    assert (payload / "victorymenu-cli.exe").is_file()
    assert (payload / "victorymenu.dll").is_file()
    assert (payload / "LICENSE").is_file()
    assert (payload / "examples" / "quick_actions.lua").is_file()
    assert (payload / "victorymenu.dll").stat().st_size > 1_000_000


def test_install_examples_uses_localappdata():
    if not (ROOT / "bin" / "trainer").is_dir():
        import pytest
        pytest.skip("源码目录没有 bin/trainer，示例安装只在打包环境里跑")
    old = os.environ.get("LOCALAPPDATA")
    with tempfile.TemporaryDirectory(prefix="v1951_trainer_") as tmp:
        os.environ["LOCALAPPDATA"] = tmp
        try:
            engine = trainer.Trainer(ROOT)
            assert engine.available()
            res = engine.install_examples()
            assert res["ok"] is True
            scripts = Path(tmp) / "VictoryMenu" / "scripts"
            assert (scripts / "quick_actions.lua").is_file()
            assert (scripts / "native_invoke.lua").is_file()
        finally:
            if old is None:
                os.environ.pop("LOCALAPPDATA", None)
            else:
                os.environ["LOCALAPPDATA"] = old


def test_trainer_page_and_auto_inject_config_are_wired():
    import ui_app
    assert ("trainer", "修改器", "⚙") in ui_app.NAV
    assert ("settings", "设置和关于", "☰") in ui_app.NAV
    assert ui_app.PAGE_BUILDERS.get("trainer") == "_page_trainer"
    assert hasattr(ui_app.App, "_page_trainer")
    assert hasattr(ui_app.App, "_trainer_auto_after_window")
    assert hasattr(ui_app.App, "_trainer_auto_loop")
    assert hasattr(ui_app.App, "_trainer_feature_grid")
    source = (ROOT / "ui_app.py").read_text(encoding="utf-8")
    assert '"trainer_auto_inject"' in source
    assert 'self.cfg.get("trainer_auto_inject", True)' in source
    assert "self._trainer_auto_after_window(pid)" in source
    assert "def _trainer_attach" in source
    assert "卸载修改器" in source
    assert "检测到游戏窗口，开始自动挂载" in source
    assert "玩家" in source and "武器" in source
