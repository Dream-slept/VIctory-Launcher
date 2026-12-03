"""V2.4.4 victory-image 断点回归。

覆盖现场实际失败的流程：
· 大日志只读尾部会丢掉文件头的 image mapped 路径；
· 不同 RVA 被当成同一个崩溃签名；
· cache\\nvidia\\images\\upscaler-dlaa 从未被旧清理函数命中；
· 兼容档 RTX_COMPAT_DEFAULT 把安全档的 native_1440p/DLSS 又盖回去。
"""
from __future__ import annotations

from pathlib import Path

import victory_compat as compat
import victory_launcher as core


def _write_log(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "victory.log"
    p.write_text(text, encoding="utf-8")
    return p


def _image_line(path: str) -> str:
    return ("2026-12-01T11:08:38.856615Z  INFO victory_loader::windows: "
            f"image mapped base=0x7ffb002f0000 preferred=0x140000000 path={path}\n")


def test_large_log_reads_head_image_path_and_tail_offset(tmp_path):
    image = (r"C:\Users\player\AppData\Local\VictoryLauncher\cache"
             r"\nvidia\images/upscaler-dlaa\victory-image-b99f876b74d4a77f.dll")
    head = _image_line(image)
    tail = (
        "Victory: unhandled exception 0x80000003 at "
        "victory-image-b99f876b74d4a77f.dll+0x2237178\n"
        "  rax 0x0\n"
        "  #0  victory-image-b99f876b74d4a77f.dll+0x2237178\n"
        "  #1  victory-image-b99f876b74d4a77f.dll+0x2236dae\n"
        "  #2  victory.exe+0x1ea6dc\n"
    )
    # 构造超过默认 256 KiB 的日志，确保旧实现只读尾部时拿不到头部路径。
    filler = "INFO filler " + ("x" * 120) + "\n"
    log = _write_log(tmp_path, head + (filler * 3000) + tail)
    d = core.parse_victory_log(log)
    assert d["image_module_path"] == image
    assert d["image_offset"] == "0x2237178"
    assert d["image_module"] == "victory-image-b99f876b74d4a77f.dll"
    assert d["image_breakpoint"] is True
    assert d["image_breakpoint_unhandled"] is True


def test_six_distinct_upscaler_modules_are_not_stale(tmp_path):
    root = (r"C:\Users\player\AppData\Local\VictoryLauncher\cache"
            r"\nvidia\images/upscaler-dlaa")
    names = [
        "b99f876b74d4a77f", "2d3fbea0ca5034e7", "f2a1938cf34f2ba6",
        "45d7eba75627fecc", "cb71456919aada87", "f44b2f3a6ef11c20",
    ]
    head = "".join(_image_line(root + rf"\victory-image-{n}.dll")
                   for n in names)
    tail = ("Victory: unhandled exception 0x80000003 at "
            "victory-image-b99f876b74d4a77f.dll+0x2237178\n"
            "  #0  victory-image-b99f876b74d4a77f.dll+0x2237178\n")
    d = core.parse_victory_log(_write_log(tmp_path, head + tail))
    assert len(d["image_module_paths"]) == 6
    assert d["image_stale_module"] is False


def test_same_module_in_two_dirs_is_stale(tmp_path):
    a = (r"C:\cache\nvidia\images\upscaler-dlaa"
         r"\victory-image-b99f876b74d4a77f.dll")
    b = (r"D:\cache\nvidia\images\upscaler-dlaa"
         r"\victory-image-b99f876b74d4a77f.dll")
    head = _image_line(a) + _image_line(b)
    tail = ("Victory: unhandled exception 0x80000003 at "
            "victory-image-b99f876b74d4a77f.dll+0x2237178\n")
    d = core.parse_victory_log(_write_log(tmp_path, head + tail))
    assert d["image_stale_module"] is True


def test_image_advice_names_real_module_and_offset(tmp_path):
    image = (r"C:\Users\player\AppData\Local\VictoryLauncher\cache"
             r"\nvidia\images/upscaler-dlaa\victory-image-b99f876b74d4a77f.dll")
    text = (_image_line(image)
            + "Victory: first-chance exception 0x80000003 at "
              "victory-image-b99f876b74d4a77f.dll+0x2237178\n"
              "  #0  victory-image-b99f876b74d4a77f.dll+0x2237178\n"
              "  #1  victory.exe+0x1e90ff\n")
    d = core.parse_victory_log(_write_log(tmp_path, text))
    advice = core._image_breakpoint_advice(d)
    assert "0x2237178" in advice
    assert "upscaler-dlaa" in advice
    assert "按显示器比例修正输出" not in advice


def test_frame_zero_wins_over_caller_in_first_line(tmp_path):
    image = r"C:\cache\nvidia\images\upscaler-dlaa\victory-image-b99f876b74d4a77f.dll"
    text = (_image_line(image)
            + "Victory: first-chance exception 0x80000003 in victory.exe+0x1\n"
              "  #0  victory-image-b99f876b74d4a77f.dll+0x2237178\n"
              "  #1  victory.exe+0x1e90ff\n")
    d = core.parse_victory_log(_write_log(tmp_path, text))
    assert d["crash_module"] == "victory-image-b99f876b74d4a77f.dll"
    assert d["image_offset"] == "0x2237178"


def _make_cache(root: Path):
    up = root / "nvidia" / "images" / "upscaler-dlaa"
    up.mkdir(parents=True)
    (up / "victory-image-b99f876b74d4a77f.dll").write_bytes(b"x")
    old = root / "nvidia" / "images" / "1080p-to-1440p-sdr"
    old.mkdir(parents=True)
    (old / "victory-image-aaaa1111.dll").write_bytes(b"y")
    return up, old


def test_quarantine_image_cache_uses_real_module_path(tmp_path):
    up, old = _make_cache(tmp_path)
    moved = compat.quarantine_image_cache(
        tmp_path / "nvidia",
        module_path=str(up / "victory-image-b99f876b74d4a77f.dll"),
        stamp="test")
    assert len(moved) == 1
    assert not up.exists()
    assert old.exists()
    assert (tmp_path / "nvidia" / "images_quarantine_test" / "restore.txt").is_file()


def test_quarantine_image_cache_without_path_moves_all(tmp_path):
    up, old = _make_cache(tmp_path)
    moved = compat.quarantine_image_cache(
        tmp_path / "nvidia", stamp="test")
    assert len(moved) == 2
    assert not up.exists()
    assert not old.exists()


def test_crash_signature_includes_rva():
    a = {"exit_category": "image_breakpoint", "exception_code": "0x80000003",
         "crash_module": "victory-image-b99f876b74d4a77f.dll",
         "image_module": "victory-image-b99f876b74d4a77f.dll",
         "image_offset": "0x2219650"}
    b = dict(a, image_offset="0x2237178")
    assert compat.crash_signature(0x80000003, a) != compat.crash_signature(0x80000003, b)


def test_safe_profile_overrides_compat_graphics():
    g = {"output": "2560x1440", "window_max": "2560x1440",
         "native_1440p": True, "dlss": "quality", "framegen": 4,
         "render_scale": 0.9}
    compat.apply_safe_profile(g, 3840, 2160, "series-s")
    played = dict(core.RTX_COMPAT_DEFAULT)
    played.update(compat.safe_graphics_overrides(g))
    assert played["native_1440p"] is False
    assert played["dlss"] == "off"
    assert played["framegen"] == 0
    assert played["output"] == "2560x1440"


def test_graphics_env_compat_safe_profile_drops_native_1440p():
    g = {"output": "2560x1440", "window_max": "2560x1440",
         "native_1440p": False, "dlss": "off", "framegen": 0,
         "render_scale": 1.0, "fps": 30}
    env = core.graphics_env(g, "series-x", {}, layer_id="nvidia",
                            compat=True, safe_profile=True)
    assert "VICTORY_NATIVE_1440P" not in env
    assert env["VICTORY_OUTPUT"] == "2560x1440"
    assert env["VICTORY_RENDER_SCALE"] == "1.000"


def test_rtx_play_args_compat_safe_profile_uses_dlss_off():
    g = {"output": "2560x1440", "native_1440p": False, "dlss": "off",
         "framegen": 0, "render_scale": 1.0, "fps": 30}
    args = core.rtx_play_args(g, {}, "series-x", compat=True)
    assert args[args.index("--dlss") + 1] == "off"
