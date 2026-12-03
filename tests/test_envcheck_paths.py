from pathlib import Path

import envcheck


def make_rpf(path: Path, size: int = 16) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"9FPR" + b"\0" * max(0, size - 4))


def test_resolve_nested_chinese_game_root(tmp_path):
    outer = tmp_path / "下载 目录（外层）"
    game = outer / "GTA6 Xbox 游戏包 (完整)"
    game.mkdir(parents=True)
    (game / "MicrosoftGame.Config").write_text("<Game/>", encoding="utf-8")
    for name in envcheck.REQUIRED_RPF:
        make_rpf(game / name)
    assert envcheck._resolve_game_root(outer) == game


def test_check_game_uses_nested_root(tmp_path):
    outer = tmp_path / "外层 目录 (1)"
    game = outer / "GTA6 游戏包（Xbox）"
    game.mkdir(parents=True)
    (game / "MicrosoftGame.Config").write_text("<Game/>", encoding="utf-8")
    for name in envcheck.REQUIRED_RPF:
        make_rpf(game / name)
    rows, problems = envcheck._check_game(outer)
    values = {r[0]: r[1] for r in rows}
    assert str(game) in values["游戏目录"]
    assert values["游戏声明"] == "MicrosoftGame.Config 存在"
    assert values["游戏 RPF"].startswith(f"{len(envcheck.REQUIRED_RPF)} 个")
    assert not any("缺少 MicrosoftGame.Config" in str(r) for r in rows)
    assert not any("game_rpf" == p.get("code") for p in problems)


def test_layout_score_prefers_config_and_rpf(tmp_path):
    game = tmp_path / "x"
    game.mkdir()
    (game / "MicrosoftGame.Config").write_text("x")
    make_rpf(game / "common.rpf")
    score, rpf = envcheck._layout_score(game)
    assert score >= 120
    assert rpf >= 1
