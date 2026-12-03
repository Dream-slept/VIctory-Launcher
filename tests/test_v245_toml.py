"""V2.4.5：坏 victory.toml 的校验与自动重生成。

现场：预热到 2.0% 时报
TOML parse error at line 1, column 301，文件是
C:\\Users\\虚幻\\Downloads\\victory.toml。
实际原因不是游戏/显卡，而是启动器只判断文件存在，不判断 TOML 是否合法；
坏文件被原样交给 victory.exe。
"""
from __future__ import annotations

from pathlib import Path

import victory_launcher as core


def test_toml_file_ok_rejects_invalid_single_line(tmp_path: Path):
    p = tmp_path / "victory.toml"
    p.write_text('[paths] game_dir = "C:\\\\GTA6"\n', encoding="utf-8")
    assert core.toml_file_ok(p) is False


def test_find_existing_toml_skips_invalid(tmp_path: Path):
    (tmp_path / "victory.toml").write_text(
        '{"paths": {"game_dir": "C:\\\\GTA6"}}\n', encoding="utf-8")
    assert core.find_existing_toml(tmp_path) is None


def test_ensure_valid_toml_backs_up_and_rewrites(tmp_path: Path):
    root = tmp_path / "root"
    game = tmp_path / "game"
    root.mkdir()
    game.mkdir()
    bad = root / "victory.toml"
    bad.write_text('[paths] game_dir = "C:\\\\GTA6"\n', encoding="utf-8")
    out = core.ensure_valid_toml(root, game)
    assert out == bad
    assert core.toml_file_ok(out) is True
    text = out.read_text(encoding="utf-8")
    assert "[paths]" in text
    assert str(game).replace("\\", "\\\\") in text
    backups = list(root.glob("victory.toml.invalid_*.bak"))
    assert len(backups) == 1
    assert "game_dir" in backups[0].read_text(encoding="utf-8")
