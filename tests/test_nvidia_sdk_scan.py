import struct
import tempfile
from pathlib import Path

import nvidia_sdk_scan as nv


def fake_pe(path: Path, machine: int = 0x8664, size: int = 65536) -> None:
    data = bytearray(size)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", data, 0x84, machine)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_scan_chinese_space_parentheses_and_nested_path():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "启动器 目录（测试）" / "游戏 (X)"
        sdk = root / "nvidia-sdk" / "Streamline" / "bin" / "x64"
        for name in nv.NVIDIA_SDK_DLLS:
            fake_pe(sdk / name)
        res = nv.scan_nvidia_sdk(roots=[Path(tmp) / "启动器 目录（测试）"],
                                 deep=False, timeout=10)
        assert res["ok"] is True
        assert res["dir"].endswith("bin\\x64") or res["dir"].endswith("bin/x64")
        assert res["count"] == 8
        # 完整时顶层 missing 必须是空列表，不能回退成“8 个都缺”
        assert res["missing"] == []
        assert all(Path(p).is_file() for p in nv.dir_status(sdk)["found"])


def test_partial_and_bad_pe_not_counted():
    with tempfile.TemporaryDirectory() as tmp:
        sdk = Path(tmp) / "nvidia-sdk" / "Streamline" / "bin" / "x64"
        for name in nv.NVIDIA_SDK_DLLS:
            fake_pe(sdk / name, machine=(0x14C if name.endswith("sl.dlss.dll") else 0x8664))
        st = nv.dir_status(sdk)
        assert st["ok"] is False
        assert "sl.dlss.dll" in st["missing"]
        assert nv.count_in_dir(sdk) == 7


def test_part_file_is_not_a_dll():
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "sl.dlss.dll.part"
        fake_pe(p)
        assert nv.is_x64_dll(p) is False


def test_scan_known_dirs_finds_external_dir_outside_roots():
    """V2.1.2：按钮信任的 _dlss_external_dir 必须能被已知目录扫描命中。"""
    with tempfile.TemporaryDirectory() as tmp:
        ext = Path(tmp) / "旧目录 (外置)" / "Streamline" / "bin" / "x64"
        for name in nv.NVIDIA_SDK_DLLS:
            fake_pe(ext / name)
        res = nv.scan_known_dirs([ext])
        assert res["ok"] is True
        assert res["count"] == 8
        assert res["missing"] == []
        assert Path(res["dir"]) == ext
        assert res["stage"] == "known"


def test_scan_known_dirs_reports_partial_when_missing():
    with tempfile.TemporaryDirectory() as tmp:
        ext = Path(tmp) / "nvidia-sdk" / "Streamline" / "bin" / "x64"
        for name in nv.NVIDIA_SDK_DLLS[:-1]:
            fake_pe(ext / name)
        res = nv.scan_known_dirs([ext])
        assert res["ok"] is False
        assert res["count"] == 7
        assert res["missing"] == [nv.NVIDIA_SDK_DLLS[-1]]

