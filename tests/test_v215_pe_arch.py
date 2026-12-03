import struct

import envcheck
import victory_launcher as core


def fake_pe(path, machine=0x8664, magic=0x20B, size=0x400):
    """最小可解析 PE：DOS 头 + PE 签名 + 可选头 magic/machine。"""
    data = bytearray(size)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", data, 0x84, machine)
    struct.pack_into("<H", data, 0x94, 0xE0)
    struct.pack_into("<H", data, 0x98, magic)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_pe_arch_distinguishes_pe32_and_pe32plus(tmp_path):
    x86 = fake_pe(tmp_path / "x86.exe", machine=0x14C, magic=0x10B)
    x64 = fake_pe(tmp_path / "x64.exe", machine=0x8664, magic=0x20B)
    arm64 = fake_pe(tmp_path / "arm64.exe", machine=0xAA64, magic=0x20B)

    a = core.pe_arch(x86)
    assert a["ok"] is True
    assert a["is64"] is False
    assert a["pe_kind"] == "PE32"
    assert a["arch"] == "x86"
    assert core.is_amd64_pe(x86) is False

    b = core.pe_arch(x64)
    assert b["is64"] is True
    assert b["pe_kind"] == "PE32+"
    assert b["arch"] == "x64"
    assert core.is_amd64_pe(x64) is True

    c = core.pe_arch(arm64)
    assert c["is64"] is True
    assert c["machine"] == 0xAA64
    assert c["arch"] == "ARM64"
    assert core.is_amd64_pe(arm64) is False


def test_exe_score_does_not_let_32bit_named_game_win(tmp_path):
    bad = fake_pe(tmp_path / core.GAME_EXE_NAME, machine=0x14C, magic=0x10B,
                  size=4_000_000)
    good = fake_pe(tmp_path / "game_other.exe", machine=0x8664, magic=0x20B,
                   size=4_000_000)

    assert core._exe_score(bad) == 1
    assert core._exe_score(good) > 1
    assert core._find_exe(tmp_path) == good


def test_many_32bit_exes_do_not_crowd_out_64bit(tmp_path):
    for i in range(8):
        fake_pe(tmp_path / f"a{i}.exe", machine=0x14C, magic=0x10B,
                size=4_000_000)
    good = fake_pe(tmp_path / "z_game_other.exe", machine=0x8664, magic=0x20B,
                   size=4_000_000)
    assert core._find_exe(tmp_path) == good


def test_only_32bit_game_still_selected_but_blocked(tmp_path):
    bad = fake_pe(tmp_path / core.GAME_EXE_NAME, machine=0x14C, magic=0x10B,
                  size=4_000_000)
    assert core._find_exe(tmp_path) == bad

    msg = core.game_exe_arch_problem(bad)
    assert "32 位" in msg
    assert "PE32" in msg
    assert "expected PE32+" in msg or "64 位" in msg
    assert core.game_exe_arch_problem(fake_pe(
        tmp_path / "ok.exe", machine=0x8664, magic=0x20B)) == ""


def test_copy_exe_to_game_refuses_32bit_source(tmp_path):
    src = fake_pe(tmp_path / "src.exe", machine=0x14C, magic=0x10B)
    game = tmp_path / "game"
    game.mkdir()
    res = core.copy_exe_to_game(src, game)
    assert res["ok"] is False
    assert "64 位" in res["error"]
    assert not (game / core.GAME_EXE_NAME).exists()


def test_runtime_layer_rejects_32bit_victory(tmp_path):
    exe = fake_pe(tmp_path / "victory.exe", machine=0x14C, magic=0x10B)
    rep = core.runtime_layer_report(tmp_path, exe_path=exe, require_core=False)
    assert rep["ok"] is False
    assert any(p.get("code") == "exe_bit" for p in rep["problems"])


def test_parse_victory_log_classifies_pe32_error(tmp_path):
    log = tmp_path / "victory.log"
    log.write_text(
        "Error: parsing D:\\Game\\game_scarlett_master.exe\n"
        "Caused by: unsupported image: expected PE32+, found Pe32\n",
        encoding="utf-8",
    )
    diag = core.parse_victory_log(log)
    assert diag["exit_category"] == "pe_arch"
    assert "32 位" in diag["title"]
    assert "PE32+" in diag["excerpt"] or "Pe32" in diag["excerpt"]


def test_envcheck_reports_pe32_game_exe(tmp_path):
    fake_pe(tmp_path / core.GAME_EXE_NAME, machine=0x14C, magic=0x10B)
    rows, problems = envcheck._check_game(tmp_path)
    row = [r for r in rows if r[0] == "游戏主程序"][0]
    assert "PE32" in row[1]
    assert any("32 位 PE32" in p["text"] for p in problems)
