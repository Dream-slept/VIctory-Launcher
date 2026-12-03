# coding: utf8
"""测试的公共前置。

源码包里故意不带 bin/（游戏 exe 和运行库）和 BUILD_STAGE/payload_bin（修改器成品），
有几个用例要拿它们当样本，缺了就自动跳过，别让整轮测试红一片。
本地打包目录齐全时，这些用例照常跑。
"""
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]

# 这些用例要先拷一份 victory.exe 当"游戏目录"样本
_NEED_GAME_BIN = {
    "test_auto_descend.py",
    "test_d3d12.py",
    "test_fsr.py",
    "test_launch_diagnosis.py",
    "test_package_repair.py",
}
# 这些用例要读修改器的成品 dll
_NEED_TRAINER = {"test_v1951_trainer.py"}


def pytest_collection_modifyitems(config, items):
    no_bin = not (_ROOT / "bin" / "victory.exe").is_file()
    no_trainer = not (_ROOT.parent / "BUILD_STAGE" / "payload_bin" / "trainer").is_dir()
    for item in items:
        name = Path(str(item.fspath)).name
        if no_bin and name in _NEED_GAME_BIN:
            item.add_marker(pytest.mark.skip(
                reason="源码包里没有 bin/victory.exe，这类用例要本地打包目录"))
        elif no_trainer and name in _NEED_TRAINER and (
                "payload" in item.name or "examples" in item.name):
            item.add_marker(pytest.mark.skip(
                reason="源码包里没有修改器二进制 payload_bin/trainer"))
