import pytest

import victory_launcher as core


def test_image_module_parsed_and_diagnosed(tmp_path):
    log = tmp_path / "victory.log"
    log.write_text(
        "first-chance exception at 0x00007FF123456789 in victory.exe: 0xC0000005\n"
        "#0 0x00007ff123456789 victory-image-685965c739848d55.dll+0x1122d9b\n"
        "#1 0x00007ff123456789 victory.exe+0x4477fe\n"
        "read 0xffffffffffffffff: outside the address space\n",
        encoding="utf-8")
    diag = core.parse_victory_log(log)
    assert diag["exit_category"] == "crash"
    assert diag["exception_code"] == "0xC0000005"
    assert diag["image_module"] == "victory-image-685965c739848d55.dll"
    fix = core.diagnose_launch_failure(-1073741819, None, None, diag)
    codes = {c["code"] for c in fix["causes"]}
    assert "image_module" in codes
    assert "victory-image" in fix["advice"] or "隔离" in fix["advice"] or "旧" in fix["advice"]
