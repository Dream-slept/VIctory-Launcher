#!/usr/bin/env python3
# coding: utf8
"""VIctory 便携启动器（图形版）

一个文件跑完：检测游戏、写 victory.toml、启动、下载本体与组件、注入存档、键位设置。
只用标准库 + Pillow（用于 PNG/ICO）；没有 Pillow 时自动退化成纯色界面，不会崩。
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import filecmp
import queue
import re
import shutil
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
try:
    import tomllib as _tomllib
except Exception:  # Python < 3.11；打包机固定 3.14，这里只保证源码可导入
    _tomllib = None
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import shader_source
import key_bindings as kb
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

APP_NAME = "victory"
from version import APP_VERSION
TITLE_IDS = ("7952987A",)
GAME_EXE_NAME = "game_scarlett_master.exe"
RPF_NAMES = ("levels.rpf", "shaders.rpf", "textures.rpf", "data.rpf")
# GTA6 Xbox 包的 RPF 头是 "9FPR"（RPF9 的小端写法）。只认扩展名不认头，
# 半截文件也会被当成“完整本体”，最后在游戏里炸成 0x80000003 / 黑屏。
RPF_MAGIC = b"9FPR"
RPF_MIN_BYTES = 8 * 1024 ** 3      # 低于 8GB 的 RPF 总量不可能是完整 GTA6 本体
RPF_WARN_BYTES = 20 * 1024 ** 3    # 8~20GB 给“可能不完整”的警告
# 日志已证实缺这四个 DLL 时，移植层会在 System Init 直接断点
# （0x80000003），换任何参数/控制台都救不回来。启动前必须查。
PACKAGE_DLL_REQUIRED = (
    "XboxBvhBuilder.dll",
    "amd_fidelityfx_loader_xbox.dll",
    "libHttpClient.GDK.dll",
    "Bink2Scarlett.dll",
)
PACKAGE_DLL_OPTIONAL = ("amd_fidelityfx_upscaler_xbox.dll",)
# 日志里的 missing dlls 不全是“游戏包缺文件”。这里把 Windows
# 系统导入、运行库/移植层组件和游戏包 DLL 分开，避免把 USER32/D3D12/icuuc
# 这类名字当成“包不完整”，把用户引到错误的补包方向。
SYSTEM_DLLS = frozenset({
    "user32.dll", "imm32.dll", "setupapi.dll", "shlwapi.dll", "wtsapi32.dll",
    "comdlg32.dll", "d3d9.dll", "uiautomationcore.dll", "oleaut32.dll",
    "dwmapi.dll", "d3d11.dll", "dxgi.dll", "d3d12.dll", "gdi32.dll",
    "uxtheme.dll", "dwrite.dll", "secur32.dll", "mpr.dll", "userenv.dll",
    "authz.dll", "netapi32.dll", "shell32.dll", "winmm.dll", "kernel32.dll",
    "kernelbase.dll", "ntdll.dll", "ole32.dll", "advapi32.dll",
    "comctl32.dll", "ws2_32.dll", "crypt32.dll", "bcrypt.dll", "sechost.dll",
    "rpcrt4.dll", "msvcrt.dll", "version.dll", "winhttp.dll", "wininet.dll",
    "iphlpapi.dll", "dnsapi.dll", "wldap32.dll", "normaliz.dll", "urlmon.dll",
    "propsys.dll", "powrprof.dll", "pdh.dll", "psapi.dll", "mf.dll",
    "mfplat.dll", "mfreadwrite.dll", "avrt.dll", "xinput1_4.dll",
    "xinput9_1_0.dll", "gameinput.dll", "d3d10warp.dll", "d3d10_1.dll",
    "d3dcompiler_47.dll", "opengl32.dll", "glu32.dll", "dbghelp.dll",
})
# 这些不是 Windows 自带系统 DLL，但也不该去游戏本体目录里“补包”。
RUNTIME_DLLS = frozenset({
    "icuuc.dll", "icuin.dll", "icuio.dll", "icutu.dll", "icudt.dll",
    "vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll",
    "msvcp140_1.dll", "msvcp140_2.dll", "concrt140.dll", "ucrtbase.dll",
    "d3d12core.dll", "dxcompiler.dll", "dxil.dll",
    "nvngx_dlss.dll", "nvngx_dlssg.dll", "nvngx_dlssd.dll", "nvngapi64.dll",
    "sl.interposer.dll", "sl.common.dll", "sl.dlss.dll", "sl.dlss_g.dll",
    "sl.reflex.dll", "sl.pcl.dll",
    "amd_fidelityfx_loader_dx12.dll", "amd_fidelityfx_upscaler_dx12.dll",
    "amd_fidelityfx_framegeneration_dx12.dll",
    "libxess.dll", "libxess_fg.dll", "libxell.dll",
})


def classify_missing_dlls(names) -> dict:
    """把日志里的 DLL 名单分成系统 / 游戏包 / 运行库 / 未知四类。

    顺序很重要：先认游戏包 DLL，再认系统 DLL，最后才是运行库。这样
    XboxBvhBuilder.dll 不会被误当成运行库；USER32.dll / icuuc.dll 也不会
    被误判成“游戏包缺文件”。
    """
    package_dlls = {x.lower() for x in PACKAGE_DLL_REQUIRED}
    package_dlls.update(x.lower() for x in PACKAGE_DLL_OPTIONAL)
    out = {"system": [], "package": [], "runtime": [], "unknown": [], "all": []}
    seen = set()
    for raw in names or []:
        name = str(raw or "").strip().lower()
        if not name or name in seen:
            continue
        seen.add(name)
        out["all"].append(name)
        if name in package_dlls:
            out["package"].append(name)
        elif name.startswith(("api-ms-win-", "ext-ms-win-", "api-ms-win-core-")):
            out["system"].append(name)
        elif name in SYSTEM_DLLS:
            out["system"].append(name)
        elif name in RUNTIME_DLLS:
            out["runtime"].append(name)
        else:
            out["unknown"].append(name)
    return out


# 分卷/压缩包的常见形态；用户下好但没解压时只在“确实没有本体”时才提示。
ARCHIVE_RE = re.compile(
    r"(?:\.7z(?:\.\d{3})?|\.zip|\.rar|\.part\d+\.rar|\.r\d{2}|"
    r"\.tar(?:\.gz|\.bz2|\.xz)?|\.tgz|\.(?:0|z)\d{2,3})$", re.I)

D3D12_VERSION = 610  # Agility 1.610.x

ACCENT = "#ff2e88"
ACCENT2 = "#7c5cff"
GOLD = "#ffb020"
GREEN = "#31d07a"
RED = "#ff4d4f"
BG = "#0b0e14"
BG2 = "#121722"
BG3 = "#1a2130"
LINE = "#252d3d"
TXT = "#e8eefc"
TXT2 = "#93a0b8"
TXT3 = "#5f6b82"

GAME_BODY_TORRENT_LINK = "https://pan.quark.cn/s/88f41b6be353"
GAME_BODY_QUARK_LINK = "https://pan.quark.cn/s/eb885f3f1176"
# 兼容旧引用：默认指向新的夸克网盘，不再使用过期的 d6ae...
GAME_BODY_LINK = GAME_BODY_QUARK_LINK
GAME_EXE_LINK = "https://pan.quark.cn/s/1bede9aa4f0b"

# V1.7.6 画质与性能：只注入用户选中的项，不整组塞 FOX_ENV。
GRAPHICS_OUTPUTS = ("1280x720", "1664x936", "1920x1080", "2560x1080",
                    "2560x1440", "3440x1440", "3840x2160")
GRAPHICS_WINDOW_MAX = ("none", "1280x720", "1600x900", "1920x1080",
                       "2560x1080", "2560x1440", "3440x1440", "3840x2160")
GRAPHICS_FPS = (30, 40, 60, 120, 144, 165, 240, 0)   # 0 = 不限制
GRAPHICS_DEFAULT = {
    "output": "2560x1440",
    "window_max": "1920x1080",
    "fps": 60,
    "render_scale": 0.51,
    "ray_tracing": False,
    "constant_ambient": True,
    "texture_fix": True,
    "texture_verify": True,
    "skin_fix": True,
    "port_constants": False,
    "port_cbv": False,
    "join_parts": True,
    "pipeline_book": True,
    # NVIDIA 分支的 DLSS / 插帧；FOX/AMD 分支会自动忽略。
    # 1.4.3 的 --dlss 官方默认就是 quality（play.rs:163），这里跟随官方，
    # 否则启动器默认画面会比官方糊（scene 0.5 vs 0.667）。
    "dlss": "quality",
    "framegen": 0,
    "native_1440p": False,
    # 1080P 渲染后输出 2560×1440（75% 像素量），给“好性能/画质”两档
    # 一个比 720p 清楚、又比原生 1440p 轻的中间档。
    "upscale": "off",
    # RTX 20/30 的 DLSS-G 兼容层（sdli1995/dlssg_for_sm86）。
    "dlssg_sm86": False,
}
DLSS_MODES = ("off", "dlaa", "quality", "balanced", "performance", "ultraperformance")
FRAMEGEN_X = (0, 2, 3, 4, 5, 6)
_DLSS_DEPENDENCY_MODES = ("quality", "balanced", "performance")


def _dlss_dependency_mode(hint: str = "") -> str:
    """帧生成依赖 DLSS 时的保底档：优先用硬件自动档推荐，缺省 balanced。"""
    h = str(hint or "").strip().lower()
    return h if h in _DLSS_DEPENDENCY_MODES else "balanced"
# 帧生成只留一套真源。旧代码里 F1 菜单、CLI、--set 环境变量各写一半，
# 现场出现“F1 6x / CLI FSR3 2x / MFG_UNLOCKER=0”三套值同时存在。
FRAME_GEN_MODES = {
    "off":      {"unlocker": "1", "fg_type": "fsr",  "menu": 0, "x": 0, "fsr": 0},
    "dlss_2x":  {"unlocker": "0", "fg_type": "dlss", "menu": 2, "x": 2, "fsr": 0},
    "fsr3_2x":  {"unlocker": "0", "fg_type": "fsr",  "menu": 2, "x": 2, "fsr": 1},
    "xemfg_2x": {"unlocker": "1", "fg_type": "auto", "menu": 2, "x": 2, "fsr": 0},
    "xemfg_3x": {"unlocker": "1", "fg_type": "auto", "menu": 3, "x": 3, "fsr": 0},
    "xemfg_4x": {"unlocker": "1", "fg_type": "auto", "menu": 4, "x": 4, "fsr": 0},
    "xemfg_5x": {"unlocker": "1", "fg_type": "auto", "menu": 5, "x": 5, "fsr": 0},
    "xemfg_6x": {"unlocker": "1", "fg_type": "auto", "menu": 6, "x": 6, "fsr": 0},
}
FRAME_GEN_LABELS = {
    "off": "关闭", "fsr3_2x": "FSR3 2x",
    "dlss_2x": "DLSS 2x",
    "xemfg_2x": "XeMFG 2x", "xemfg_3x": "XeMFG 3x",
    "xemfg_4x": "XeMFG 4x", "xemfg_5x": "XeMFG 5x", "xemfg_6x": "XeMFG 6x",
}
F1_FG_KEYS = ("VICTORY_MENU_FG_TYPE", "VICTORY_MENU_FRAMEGEN",
              "VICTORY_MFG_UNLOCKER", "VICTORY_FPS_LINE", "VICTORY_MENU_RES")


def normalize_frame_gen_mode(mode, multiplier=0) -> str:
    """把 mfg/fsr3/off/ask 和 2-6 倍率稳定下来到 FRAME_GEN_MODES 的键。"""
    raw = str(mode or "").strip().lower().replace("-", "_")
    if raw in FRAME_GEN_MODES:
        return raw
    try:
        n = int(multiplier or 0)
    except Exception:
        n = 0
    if raw in ("mfg", "xemfg", "auto", "mfg_auto"):
        n = max(2, min(6, n or 4))
        return f"xemfg_{n}x"
    if raw in ("ask", ""):
        # 旧配置的 ask 由原生弹窗落成 mfg/fsr3/off；没弹窗时沿用 graphics.framegen。
        if n >= 2:
            return f"xemfg_{n}x"
        return "off"
    if raw.startswith("xemfg_"):
        try:
            n = max(2, min(6, int(raw.split("_", 1)[1].rstrip("x"))))
            return f"xemfg_{n}x"
        except Exception:
            return "off"
    if raw in ("fsr3", "fsr", "fsr3_2x"):
        return "fsr3_2x"
    if raw in ("dlss", "dlssg", "dlss_2x"):
        # RTX 40 官方 DLSS-G：不加载 MFGUnlocker；50 的 4× 仍走 xemfg。
        return "dlss_2x"
    return "off"


def frame_gen_spec(mode, multiplier=0) -> dict:
    key = normalize_frame_gen_mode(mode, multiplier)
    spec = dict(FRAME_GEN_MODES.get(key) or FRAME_GEN_MODES["off"])
    spec["mode"] = key
    spec["label"] = FRAME_GEN_LABELS.get(key, key)
    return spec


def frame_gen_env(mode, multiplier=0) -> dict:
    """返回唯一一组帧生成环境变量；调用方不要再手写 MENU_FRAMEGEN。

    FSR3 必须同时是 FRAMEGEN=0 / FSR_FRAMEGEN=1。1.4.3 的 play.rs:359
    只在 dlss_on && fg_type != "dlss" 时写 FSR_FRAMEGEN=1；而 FRAMEGEN=1
    会先让引擎走 DLSS-G 分支，在没装 Streamline FG 的 3080 上直接
    "Disabling DLSS-G since it is not supported on current hardware"。
    """
    s = frame_gen_spec(mode, multiplier)
    x = int(s["x"])
    fsr_on = bool(int(s["fsr"]))
    return {
        "VICTORY_MFG_UNLOCKER": str(s["unlocker"]),
        "VICTORY_MENU_FG_TYPE": str(s["fg_type"]),
        "VICTORY_MENU_FRAMEGEN": str(int(s["menu"])),
        "VICTORY_FRAMEGEN": "0" if (fsr_on or x <= 0) else "1",
        "VICTORY_FRAMEGEN_X": str(x),
        "VICTORY_FSR_FRAMEGEN": "1" if fsr_on else "0",
    }


def mfg_unlocker_dll_path() -> Path | None:
    """F1 MFG Unlocker 实际 DLL。

    现场 X6 日志证明引擎只有在收到 VICTORY_MFG_UNLOCKER_DLL 时才会
    实际 LoadLibrary 它；只给 VICTORY_MFG_UNLOCKER=1 时进程里没有
    MFGUnlocker.dll 模块，XeMFG 自然永远 no_inputs。
    """
    local = os.environ.get("LOCALAPPDATA") or ""
    candidates = []
    if local:
        root = Path(local) / "victory" / "mfg-unlocker"
        candidates.extend([root / "MFGUnlocker.dll",
                           root / "RTXMFG-XeSS" / "MFGUnlocker.dll"])
        try:
            base = Path(local) / "Victory" / "ascii_links"
            for p in base.glob("*/mfg-unlocker"):
                candidates.extend([p / "MFGUnlocker.dll",
                                   p / "RTXMFG-XeSS" / "MFGUnlocker.dll"])
        except Exception:
            pass
    for p in candidates:
        try:
            if p.is_file():
                return p
        except Exception:
            continue
    return None


def frame_gen_env_with_paths(mode, multiplier=0) -> dict:
    """在 frame_gen_env 基础上补 MFGUnlocker 的实际 DLL 路径。"""
    env = frame_gen_env(mode, multiplier)
    try:
        dll = mfg_unlocker_dll_path()
        if dll and env.get("VICTORY_MFG_UNLOCKER") == "1":
            env["VICTORY_MFG_UNLOCKER_DLL"] = str(dll)
    except Exception:
        pass
    return env


def frame_gen_args(mode, multiplier=0) -> list[str]:
    """返回唯一一组 play 参数；6x 必须是 --framegen 6 --fg-type auto。"""
    s = frame_gen_spec(mode, multiplier)
    if int(s["x"]) > 0:
        return ["--framegen", str(int(s["x"])), "--fg-type", str(s["fg_type"])]
    # off 由 F1/env 的 VICTORY_MENU_FRAMEGEN=0 表达；不要给原版兼容档
    # 多塞一个 --framegen 0，保持与原版 21.5 fps 日志头完全一致。
    return []


def frame_gen_sets(mode, multiplier=0) -> list[str]:
    """帧生成五键的 --set 形式。

    play 的 prepare() 会清空父 env（除 KEPT），FSR_FRAMEGEN 又不在
    play.rs 的 SETTINGS 常量里，只靠 env 传不进去；F1 的历史 0 还会在
    args 之后后写覆盖，所以 --set 与 write_f1_settings(purge) 必须成对。
    """
    env = frame_gen_env(mode, multiplier)
    out: list[str] = []
    for k in ("VICTORY_MENU_FG_TYPE", "VICTORY_MENU_FRAMEGEN",
              "VICTORY_FSR_FRAMEGEN", "VICTORY_FRAMEGEN",
              "VICTORY_FRAMEGEN_X"):
        out += ["--set", f"{k}={env[k]}"]
    return out


def f1_settings_home(home: Path | str | None = None) -> Path:
    """返回 1.4.3 实际读写 victory-settings.txt 的目录。

    现场日志 victory-nvidia-play-.log 第 1 行同时打印：
        VICTORY_HOME=C:\\...\\Victory\\ascii_links\\2debcd72d9275122
        VICTORY_MENU_FILE=<同一个 HOME>\\victory-settings.txt
    启动器把中文安装目录 E:\\启动器 交给 compat_path() 后变成
    ascii_links\\<hash>；旧代码却把 F1 写到 data_root（E:\\启动器），
    于是“启动器写的 F1”和“引擎读的 F1”是两个文件，DLSS 与帧生成
    设置从未生效。传了 home 就必须走 compat_path，与 VICTORY_HOME 同源。
    """
    if home:
        try:
            return Path(compat_path(home))
        except Exception:
            return Path(home)
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        return Path(local) / "victory"
    return Path(os.environ.get("APPDATA") or ".") / "victory"


def read_f1_settings(home: Path | str | None) -> dict:
    """读 1.4.3 的 victory-settings.txt（F1 原生菜单保存值）。"""
    p = f1_settings_home(home) / "victory-settings.txt"
    out = {}
    try:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip().upper()] = v.strip().strip("\"'")
    except Exception:
        pass
    return out


F1_PURGE_KEYS = (
    "VICTORY_FSR_FRAMEGEN",       # 历史值 0，会把 play.rs 刚设的 1 后写覆盖回 0
    "VICTORY_FRAMEGEN",
    "VICTORY_FRAMEGEN_X",
    "VICTORY_TEXTURE_ROOM_PERCENT",
    "VICTORY_WATER_LIGHT",
    "VICTORY_DLSS",
    "VICTORY_DLSS_MODE",
    "VICTORY_MFG_UNLOCKER_DLL",
    # 日志里 --dlss performance / --fps 1000 先写进 args，旧 F1
    # 又用 MENU_DLSS / MENU_FPS 把它们反压回 off / 30（甚至反过来）。
    # 这两项只认本次 --dlss/--fps 与 --set，旧文件一律清掉。
    "VICTORY_MENU_DLSS",
    "VICTORY_MENU_FPS",
    # THIN 是 list/thin.rs 的精确开关；旧 F1 残留 1 会覆盖分支 env 的 0。
    "VICTORY_THIN",
    # 这两个是 play 按 --res 派生出来的结果键。旧文件里残留
    # NATIVE_1440P=1 + MENU_CONSOLE=series-s 时，run.rs:169 直接退出 1；
    # 分辨率只由 MENU_RES 决定，不让派生键反压。
    "VICTORY_NATIVE_1440P",
    "VICTORY_RENDER_1080P",
)


def write_f1_settings(home: Path | str | None, values: dict, purge: bool = True) -> bool:
    """原子更新 F1 设置文件；保留用户其它 F1 项，不整文件重写。

    purge=True 时先删掉会反压 --set/env 的“毒键”。1.4.3 的 play.rs
    在 args/env 之后把 F1 里所有非 VICTORY_MENU_ 键后写覆盖，只要文件
    还留着历史 VICTORY_FSR_FRAMEGEN=0，启动器设的 1 每次都被打回 0。
    首次清理会留一份 victory-settings.txt.victory.bak。
    """
    p = f1_settings_home(home) / "victory-settings.txt"
    try:
        old = {}
        if p.is_file():
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    old[k.strip().upper()] = v.strip()
            if purge:
                bak = p.with_name(p.name + ".victory.bak")
                if not bak.is_file():
                    try:
                        bak.write_bytes(p.read_bytes())
                    except Exception:
                        pass
        for k, v in (values or {}).items():
            if str(k).upper().startswith("VICTORY_"):
                old[str(k).upper()] = str(v)
        if purge:
            for k in F1_PURGE_KEYS:
                old.pop(k, None)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".v1917.tmp")
        tmp.write_text("\n".join(f"{k}={v}" for k, v in old.items()) + "\n",
                       encoding="utf-8")
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def mode_from_f1_settings(values: dict) -> str:
    """从 F1 文件推断运行模式；冲突值以 MENU_FRAMEGEN / FG_TYPE 为准。"""
    if not isinstance(values, dict):
        return ""
    try:
        menu = int(float(str(values.get("VICTORY_MENU_FRAMEGEN") or 0)))
    except Exception:
        menu = 0
    fg_type = str(values.get("VICTORY_MENU_FG_TYPE") or "").strip().lower()
    if menu <= 0:
        return "off"
    if menu >= 2 and (fg_type in ("auto", "mfg", "xemfg") or menu >= 4):
        return normalize_frame_gen_mode("xemfg", menu)
    if menu == 2 and fg_type in ("fsr", "amd", "fsr3"):
        return "fsr3_2x"
    if menu == 2 and fg_type in ("dlss", "dlssg"):
        return "dlss_2x"
    return ""


def f1_env_for_mode(mode, multiplier=0, menu_res: str = "1440",
                    menu_console: str = "series-x") -> dict:
    s = frame_gen_spec(mode, multiplier)
    return {
        "VICTORY_MENU_FG_TYPE": str(s["fg_type"]),
        "VICTORY_MENU_FRAMEGEN": str(int(s["menu"])),
        # F1 文件里的 MFG=1 会让引擎即使 x=0 也去加载 MFGUnlocker；
        # 关闭内置帧生成时必须是 0，避免 0xC0000409。
        "VICTORY_MFG_UNLOCKER": ("0" if int(s["x"]) <= 0 else str(s["unlocker"])),
        "VICTORY_MENU_RES": str(menu_res or "1440"),
        # play.rs:292 先读这里的保存值再决定 series_s，
        # 不写就会让旧文件里的 series-s 把本次的 series-x 反压回去。
        "VICTORY_MENU_CONSOLE": ("series-s"
                                 if str(menu_console or "").lower() == "series-s"
                                 else "series-x"),
    }


def menu_res_for_launch(graphics, compat: bool = False) -> str:
    """本次启动实际会传给 play 的 --res（与 rtx_play_args 同一映射）。

    1.4.3 的 play 把 --res 1440 翻成 VICTORY_NATIVE_1440P=1、把
    1080to1440 翻成 VICTORY_RENDER_1080P=1；run.rs:169 只允许
    Series X 走 1440p。所以菜单档案里的 MENU_RES 必须与这里一致。
    """
    if compat:
        return "1440"
    g = normalize_graphics(graphics)
    # 1080P 渲染→2560×1440 是单独的引擎档位，不能因为
    # output 被强制成 2560x1440 就退回原生 1440。菜单档案与 CLI 必须
    # 同时写 1080to1440，否则 play 会把这次启动当成原生 1440P。
    if str(g.get("upscale") or "off") == "render1080p":
        return "1080to1440"
    out = str(g.get("output") or "2560x1440").lower()
    if out == "3840x2160":
        return "4k"
    try:
        _w, _h = [int(v) for v in out.split("x", 1)]
    except Exception:
        _w, _h = 0, 0
    if out in ("1920x1080", "1664x936", "1280x720", "2560x1080", "1920x810",
               "1280x540") or (0 < _h <= 1080):
        return "1080to1440"
    return "1440"


def console_for_output(console, graphics, compat: bool = False) -> str:
    """输出分辨率决定控制台档案：1440p/4k 只能用 series-x。

    run.rs:169 anyhow::ensure!(matches!(console, Console::SeriesX),
    "1440p output needs the Series X profile") 是硬校验；series-s 只在
    1080to1440（Series S 的 720/900 场景放大到 1440）下合法。
    """
    c = str(console or "").strip().lower()
    if c not in ("series-x", "series-s"):
        c = "series-x"
    if c == "series-s" and menu_res_for_launch(graphics, compat) != "1080to1440":
        return "series-x"
    return c


def sync_f1_console(home, console: str, menu_res: str) -> tuple[bool, str]:
    """把 F1 文件的 MENU_CONSOLE / MENU_RES 对齐到本次启动。

    返回 (ok, 原因)。写不进去或写进去读回来不一致时必须拦住启动：
    引擎先读保存值，旧值会让它带着 series-s + 1440p 走进 run.rs:169，
    用户看到的仍然是一次退出码 1。
    """
    want_c = "series-s" if str(console or "").lower() == "series-s" else "series-x"
    want_r = str(menu_res or "1440")
    p = f1_settings_home(home) / "victory-settings.txt"
    if not write_f1_settings(home, {"VICTORY_MENU_CONSOLE": want_c,
                                    "VICTORY_MENU_RES": want_r}):
        return False, f"写入失败：{p}"
    got = read_f1_settings(home)
    got_c = str(got.get("VICTORY_MENU_CONSOLE") or "").strip().lower()
    got_r = str(got.get("VICTORY_MENU_RES") or "").strip().lower()
    if got_c != want_c:
        return False, f"{p} 里的 MENU_CONSOLE 仍是 {got_c or '空'}（需要 {want_c}）"
    if got_r != want_r.lower():
        return False, f"{p} 里的 MENU_RES 仍是 {got_r or '空'}（需要 {want_r}）"
    return True, ""

TEXTURE_ROOM_OPTIONS = (0, 95, 90, 86, 84, 82, 80, 70, 60)  # 0 = 自动（普通 86 / 帧生成 80）
RTX_TUNE_DEFAULT = {
    "low_memory": False,
    "texture_room": 0,
    # 0=让引擎按显存自动；非 0 时覆盖引擎预算（MB）。
    # 12 GB 无超分/3fps 安全档写 8192，避免引擎自动给到 10099 MB。
    "texture_budget_mb": 0,
    "warmup": True,
    "preload": False,
    "fsr3_fg": False,
    "fg_mode": "ask",
}
# 原版 1.4.3 现场 21.5 fps 的真实日志头：series-x / 1440 /
# NATIVE_1440P=1 / TEXTURE_ROOM=95 / 无 BO_LOW_MEMORY。不是计划初稿里
# 误判的 series-s + 1080to1440；那组实测只有 9-18 fps 且窗口 1920。
RTX_COMPAT_DEFAULT = {
    "console": "series-x",
    "output": "2560x1440",
    "window_max": "none",
    # 官方实测日志（logs\play-test-home-ext，2026-11-28）是 --fps 30，
    # 引擎写 VICTORY_FRAME_INTERVAL_US=33333。这里以前写 1000：引擎每秒
    # 空转 1000 次 present，把游戏挤到 10 fps。改回官方 30。
    "fps": 30,
    "render_scale": 1.0,
    # 1.4.3 的 --dlss 默认值就是 quality（play.rs:163），官方 Play-VIctory.cmd
    # 也走这一档。以前这里写 "performance"，scene 被压到 0.5，画面和官方
    # 对不上；改回官方默认。用户要更省可以在画质页选 balanced/performance。
    "dlss": "quality",
    "framegen": 0,
    "native_1440p": True,
    "url": "",
}
RTX_COMPAT_TUNE = {
    "low_memory": False,
    "texture_room": 0,   # 0 = 交给引擎自动（普通 86 / 帧生成 80），不再硬压 95
    "warmup": True,
    "preload": False,
    "fsr3_fg": False,
}
# 原版 play-foxhound.ps1 / 日志头逐键复刻；只追加启动器自身必需的路径、
# 鼠标、键位和中文 UI 变量。不要在这里塞 RENDER_SCALE/1080P/OUTPUT/WINDOW_MAX。
# 删掉 TEXTURE_ROOM_PERCENT=95（12 GB 卡开 FG 必须留 80）、
# WATER_LIGHT=1（README 明写 30→25 fps 且船边/桥下海面发黑）、
# MENU_FRAMEGEN=0（由 frame_gen_env 单一真源写）。
RTX_COMPAT_ENV = {
    # 不写 VICTORY_DLSS / VICTORY_DLSS_MODE：由 --dlss 参数决定。
    # 不写 VICTORY_FRAME_INTERVAL_US：由 --fps 写（官方 30 -> 33333）。
    # 以前这里写死 1000（=1000 fps 空转），是现场只有 10 fps 的主因。
    "VICTORY_NATIVE_1440P": "1",
    # VICTORY_THIN 不写：play.rs 的默认就是 "1"，而 list/thin.rs:58 只认
    # 精确的 "1"。以前这里写 "0"、cpu_pool_sets 又写 "12"，两者都会把
    # 精简 list 关掉，和官方默认路径不一致。
    "VICTORY_CARD_AWAKE": "1",
    "VICTORY_ASYNC_SUBMIT": "1",
    "VICTORY_TEXTURE_CATCHUP": "0",
    # VICTORY_WIDE_BACK 不写：shadow.rs:1546 的默认就是 on（只有 =0 才关）。
    # 写了等于重复声明，官方日志里也没有这一键。
    "VICTORY_RELAY_COPY": "1",
    "VICTORY_TEXTURE_NO_WAIT": "1",
    "VICTORY_CARD_REHASH_RUNS": "1",
    "VICTORY_JOIN_COPIES": "1",
    "VICTORY_TEXTURE_POOL": "1",
    "VICTORY_TEXTURE_STAGE_MS": "16",
    "VICTORY_LEVELS_ON_DEMAND": "0",
    "VICTORY_PRELUDE_UPLOADS": "1",
    "VICTORY_SHOW_NEW_LATER": "1",
    "VICTORY_MAP_THREADS": "1",
    # 不再把 MFGUnlocker 和 relay=2 写进“原版兼容档”默认头。
    # 20/30 兼容档如果同时带 VICTORY_MFG_UNLOCKER=1，即使 UI 选了外部
    # LSFG，注入的 MFG DLL 仍会进进程，是 0xC0000409 的高危路径；
    # relay=2 则是已知的 0xC0000005 触发项。只有用户显式选择内部 MFG
    # 或显式打开 nvidia_perf_relay 时才由 frame_gen_env / 用户配置写入。
    "VICTORY_EARLY_DEPTH": "1",
    "VICTORY_PIPELINE_BOOK": "1",
    "VICTORY_SLOT_EVICT": "1",
    "VICTORY_ALLOCATOR_TRIM": "1",
    "VICTORY_BUDGET_PACK": "1",
    "VICTORY_MENU_RES": "1440",
    "VICTORY_MENU_FG_TYPE": "fsr",
}
def cpu_pool_sets(cpus: int | None = None) -> dict:
    """1.4.3 play-gta6-framegen.ps1:113-123 的 CPU 池。

    官方脚本注释：measured on an RTX 4070 SUPER，heavy scenes +22-29 %。
    这些键不在 play.rs 的 SETTINGS 常量里，而 play 会调 prepare() 清空
    父进程环境（除 KEPT），所以只能通过 --set 传，父 env 传不进去。
    """
    try:
        n = int(cpus) if cpus else int(os.cpu_count() or 0)
    except Exception:
        n = 0
    out = {"VICTORY_PLACED_ORDER": "1"}
    # 官方脚本写的是 VICTORY_THIN_THREADS（list/thin.rs:303 读它做线程数）。
    # VICTORY_THIN 是另一个开关，list/thin.rs:58 只在它恰好等于 "1" 时
    # 才开精简 list；写成 "12" 会把它关掉，画面和提交线一起退化。
    if n >= 24:
        out.update({"VICTORY_THIN_THREADS": "12", "VICTORY_UNDER_THREADS": "8",
                    "VICTORY_LAND_THREADS": "8"})
    elif n >= 16:
        out.update({"VICTORY_THIN_THREADS": "12", "VICTORY_UNDER_THREADS": "8",
                    "VICTORY_LAND_THREADS": "6"})
    return out


SL_KNOWN_SHA256 = {
    # NVIDIA Streamline sl.interposer.dll（RTX 1.4.3 包内版本）
    "B1D7395AEBD7B9722841D64DCF7433680020B6A8E421F851C16D5BA0C2182EDF",
}


def streamline_known_ok(dll: Path | str | None) -> bool:
    """sl.interposer.dll 是否命中已知 NVIDIA 官方 SHA-256。

    Win10 的游戏进程里 WinVerifyTrust 对这份 NVIDIA 签名返回 0x8，
    但同一文件在系统级校验是 Valid、证书链完整。只对已知 hash 放行，
    不打开“任意 DLL 都行”的口子。
    """
    if not dll:
        return False
    try:
        p = Path(dll)
        if not p.is_file():
            return False
        return hashlib.sha256(p.read_bytes()).hexdigest().upper() in SL_KNOWN_SHA256
    except Exception:
        return False


def hags_enabled() -> bool | None:
    """Windows 硬件加速 GPU 计划（HwSchMode=2）。

    1.4.3 的 play-gta6-framegen.ps1:56-65 把它当硬门槛：没开就直接提示
    "frame generation will not work until it is on"。返回 None 表示读不到。
    """
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers") as k:
            val, _typ = winreg.QueryValueEx(k, "HwSchMode")
        return int(val) >= 2
    except Exception:
        return None


RTX_BAD_DEFAULTS = {
    "fps": 30,
    "dlss": "off",
    "render_scale": 0.5,
    "window_max": "1920x1080",
}
DLSS_ENV_KEYS = ("VICTORY_DLSS", "VICTORY_DLSS_MODE", "VICTORY_DLSS_PRESET",
                 "VICTORY_FRAMEGEN", "VICTORY_FRAMEGEN_X", "VICTORY_FRAMEGEN_HUDLESS",
                 "VICTORY_STREAMLINE_DIR", "VICTORY_NATIVE_1440P",
                 "VICTORY_TEXTURE_ROOM_PERCENT")


def normalize_graphics(raw) -> dict:
    """把旧配置/手改配置稳定下来到固定类型；非法值回默认，不让 victory 参数校验退出。"""
    out = dict(GRAPHICS_DEFAULT)
    if not isinstance(raw, dict):
        return out
    output = str(raw.get("output") or "").strip().lower()
    if output in GRAPHICS_OUTPUTS:
        out["output"] = output
    wmax = str(raw.get("window_max") or "").strip().lower()
    if wmax in GRAPHICS_WINDOW_MAX:
        out["window_max"] = wmax
    try:
        fps = int(raw.get("fps"))
        # 外部插帧会按“刷新率 ÷ 倍数”算出 49/72/82 这类非整档值，
        # 不能再按 GRAPHICS_FPS 白名单把合法基帧打回 60。
        if 0 <= fps <= 1000:
            out["fps"] = fps
    except Exception:
        pass
    try:
        rs = float(raw.get("render_scale"))
        # 30–100%：允许低配机把内部渲染压到 30%；50% 在 Series S /
        # FidelityFX 上会除零，配置层也统一跳过到 51%，避免旧配置复活。
        if 0.30 <= rs <= 1.0:
            if abs(rs - 0.50) < 1e-6:
                rs = 0.51
            out["render_scale"] = round(rs, 2)
    except Exception:
        pass
    for k in ("ray_tracing", "constant_ambient", "texture_fix", "texture_verify",
              "skin_fix", "port_constants", "port_cbv", "join_parts", "pipeline_book",
              "native_1440p", "dlssg_sm86"):
        if k in raw:
            out[k] = bool(raw.get(k))
    dlss = str(raw.get("dlss") or "off").strip().lower()
    if dlss in DLSS_MODES:
        out["dlss"] = dlss
    try:
        fg = int(raw.get("framegen"))
        if fg in FRAMEGEN_X:
            out["framegen"] = fg
    except Exception:
        pass
    up = str(raw.get("upscale") or "off").strip().lower()
    if up in ("off", "render1080p"):
        out["upscale"] = up
    if out["upscale"] == "render1080p":
        # 这个档的唯一含义：内部 1920×1080，输出 2560×1440。
        # 不允许再叠加原生 1440p 或其它输出，否则引擎参数会互相打架。
        out["output"] = "2560x1440"
        out["native_1440p"] = False
        out["render_scale"] = 0.75
    # Series S 的 30–100% 按用户设置原样下发；50% 仍由上面的
    # 跳过逻辑避开已知除零点，但不再有 62.5% 的额外下限。
    return out


def graphics_env(graphics, console: str, layer_env: Optional[dict] = None,
                 layer_id: str = "", compat: bool = False,
                 custom_window: bool = False, fg_mode: str = "",
                 dlss_hint: str = "", adapter_name: str = "",
                 safe_profile: bool = False) -> dict:
    """生成 VICTORY_；NVIDIA 兼容档只复刻原版 1.4.3 日志头那一组。

    现场证明 V1.9.13 的 VICTORY_OUTPUT / VICTORY_WINDOW_MAX /
    VICTORY_RENDER_SCALE / VICTORY_RENDER_1080P 同时叠加，会把原版
    series-s + 1080to1440 的渲染链改成另一套，表现为画面不全和 3.0 fps。
    所以 NVIDIA 分支默认不再写这些“窗口/缩放”键；只有用户显式打开
    “自定义窗口/渲染比例”才写。FOX 分支保持旧行为，不动它的基线。
    """
    g = normalize_graphics(graphics)
    dep_mode = _dlss_dependency_mode(dlss_hint)
    env: dict[str, str] = {}
    nvidia = str(layer_id or "").lower() == "nvidia"
    # 游戏默认选“显示器所在卡”，混合输出/独显直连异常时会跑到核显或
    # 另一张低显存卡上（日志实测 4060 机器跑成 3050 4GB，加载阶段
    # 0x887A0005）。这里把配置体检选出的最强 NVIDIA 卡显式交给引擎。
    if nvidia and str(adapter_name or "").strip():
        env["VICTORY_ADAPTER"] = str(adapter_name).strip()
    fg_key = normalize_frame_gen_mode(fg_mode, int(g.get("framegen") or 0))
    if nvidia and compat:
        env.update(RTX_COMPAT_ENV)
        env["VICTORY_MENU_CONSOLE"] = str(console or "series-x")
        # 兼容档的基线头是 MENU_FRAME=0 / MFG_UNLOCKER=1；选 FSR3 时
        # 必须把 MFG 关掉，选 MFG 时按倍率写 auto。只由 frame_gen_env 写一次。
        env.update(frame_gen_env_with_paths(fg_key))
        if safe_profile:
            # 兼容档默认写 NATIVE_1440P=1，会在安全档重试时把
            # apply_safe_profile() 的 native_1440p=False 直接盖回去。这里
            # 在最后重新摘掉/覆盖，确保安全档真的到达引擎。
            env.pop("VICTORY_NATIVE_1440P", None)
            env.pop("VICTORY_RENDER_1080P", None)
            out = str(g.get("output") or "")
            if out in GRAPHICS_OUTPUTS:
                env["VICTORY_OUTPUT"] = out
            wm = str(g.get("window_max") or "none")
            if wm in GRAPHICS_WINDOW_MAX and wm != "none":
                env["VICTORY_WINDOW_MAX"] = wm
            try:
                scale = float(g.get("render_scale") or 1.0)
            except (TypeError, ValueError):
                scale = 1.0
            env["VICTORY_RENDER_SCALE"] = f"{scale:.3f}"
            env["VICTORY_FFX_SCALE"] = f"{scale:.3f}"
        return env

    # 非兼容档：FOX 保留旧行为；NVIDIA 只在显式自定义窗口时写窗口/缩放。
    if (not nvidia) or custom_window:
        if g["output"] in GRAPHICS_OUTPUTS:
            env["VICTORY_OUTPUT"] = g["output"]
        if g["window_max"] != "none":
            env["VICTORY_WINDOW_MAX"] = g["window_max"]
    fps = int(g["fps"])
    if fps > 0:
        env["VICTORY_FRAME_INTERVAL_MS"] = f"{1000.0 / fps:.3f}"
        env["VICTORY_TITLE_FPS"] = str(fps)
    else:
        env["VICTORY_FRAME_INTERVAL_MS"] = "0"
        env["VICTORY_TITLE_FPS"] = "0"
    scale = float(g["render_scale"])
    # Series S 也按用户设置的百分比原样下发，不再夹到 62.5%。
    # NVIDIA 分支原来只在“自定义窗口”时写缩放；Series S 用户设了 30% 却
    # 完全不下发，引擎就回到默认 62.5%。这里对 Series S 明确写入。
    write_scale = (not nvidia) or custom_window or str(console or "").lower() == "series-s"
    if write_scale:
        if str(console or "").lower() == "series-s":
            env["VICTORY_FFX_SCALE"] = f"{scale:.3f}"
        env["VICTORY_RENDER_SCALE"] = f"{scale:.3f}"
    if g["ray_tracing"]:
        env["VICTORY_BVH_BUILDER"] = "1"
        env["VICTORY_AMBIENT_RT"] = "0.7,1.5"
    elif isinstance(layer_env, dict) and "VICTORY_BVH_BUILDER" in layer_env:
        env["VICTORY_BVH_BUILDER"] = "0"
    # 光追开启时恒定环境光不参与（界面也会置灰），避免两个替代光互相打架。
    if g["constant_ambient"] and not g["ray_tracing"]:
        env["VICTORY_AMBIENT"] = "constant:0.8"
    if g["texture_fix"]:
        env["VICTORY_STALE_TEXTURES"] = "overlap"
    if g["skin_fix"] and not nvidia:
        # 皮肤修复依赖 THIN=0；NVIDIA 分支必须保持精简 list（THIN=1），
        # 否则 list 提交线程退化，日志里会看到 THIN=0 且帧率明显下降。
        env["VICTORY_THIN"] = "0"
    if g["port_constants"]:
        env["VICTORY_PORT_CONSTANTS"] = "1"
    if g["port_cbv"]:
        env["VICTORY_PORT_CBV"] = "1"
    if g["join_parts"]:
        env["VICTORY_JOIN_PARTS"] = "8"
    # NVIDIA 分支的 DLSS / 插帧。其它分支拿到这些键会不认识，启动器会在
    # _launch_now 里按 layer_id != nvidia 全部剔除。
    if g["dlss"] != "off" or g["framegen"] > 0:
        env["VICTORY_DLSS"] = "1"
        env["VICTORY_DLSS_MODE"] = (dep_mode if g["dlss"] == "off" else g["dlss"])
        env["VICTORY_FRAMEGEN_HUDLESS"] = "1"
        env["VICTORY_TEXTURE_ROOM_PERCENT"] = "80"
    if g["framegen"] > 0:
        env["VICTORY_FRAMEGEN"] = "1"
        env["VICTORY_FRAMEGEN_X"] = str(g["framegen"])
    if nvidia:
        # 唯一写入点：覆盖上面按 g["framegen"] 猜的旧值，保证 MENU/MFG/CLI 一致。
        env.update(frame_gen_env_with_paths(fg_key))
        if int(frame_gen_spec(fg_key)["x"]) > 0:
            env["VICTORY_DLSS"] = "1"
            env["VICTORY_DLSS_MODE"] = (dep_mode if g["dlss"] == "off" else g["dlss"])
            env["VICTORY_FRAMEGEN_HUDLESS"] = "1"
    # 1080P 渲染和原生 1440P 是互斥链，只有显式自定义 1080 输出才下发。
    if (not nvidia) or custom_window:
        if g["native_1440p"]:
            env["VICTORY_NATIVE_1440P"] = "1"
        elif console == "series-x" and str(g["output"]).lower() in ("1920x1080", "1664x936", "1280x720"):
            env["VICTORY_RENDER_1080P"] = "1"
    # 2.1.0 的“1080P 渲染 → 2560×1440”是独立档：引擎内部按 1080p 渲染，
    # 输出固定 2560×1440。必须清掉缩放/原生 1440p 键，避免三套链叠加。
    if g.get("upscale") == "render1080p":
        for k in ("VICTORY_RENDER_SCALE", "VICTORY_FFX_SCALE",
                  "VICTORY_NATIVE_1440P"):
            env.pop(k, None)
        env["VICTORY_OUTPUT"] = "2560x1440"
        env["VICTORY_RENDER_1080P"] = "1"
    return env


def compat_profile() -> tuple[dict, dict]:
    """原版兼容档的深拷贝；UI、迁移和测试共用同一份常量。"""
    return dict(RTX_COMPAT_DEFAULT), dict(RTX_COMPAT_TUNE)


def normalize_rtx_tune(raw) -> dict:
    """1.4.3 的 RTX 调优项；纹理占比按引擎源码钳在 50~97，0=自动。"""
    out = dict(RTX_TUNE_DEFAULT)
    if not isinstance(raw, dict):
        return out
    for k in ("low_memory", "warmup", "preload", "fsr3_fg"):
        out[k] = bool(raw.get(k, out[k]))
    mode = str(raw.get("fg_mode") or "").strip().lower()
    if mode in ("mfg", "fsr3", "off", "ask"):
        out["fg_mode"] = mode
    elif bool(raw.get("fsr3_fg")):
        out["fg_mode"] = "fsr3"
    # 旧 framegen>=2 且没有 fsr3_fg 时保持 ask，不静默替用户选 MFG。
    try:
        room = int(raw.get("texture_room", 0) or 0)
    except Exception:
        room = 0
    if room == 0:
        out["texture_room"] = 0
    else:
        out["texture_room"] = max(50, min(97, room))
    try:
        budget = int(raw.get("texture_budget_mb", 0) or 0)
    except Exception:
        budget = 0
    out["texture_budget_mb"] = max(0, min(24576, budget))
    return out


def is_bad_rtx_default(graphics) -> bool:
    """只匹配 V1.9.13 已知的坏默认，不覆盖用户显式改过的值。"""
    g = graphics if isinstance(graphics, dict) else {}
    return (int(g.get("fps", -1) or -1) == RTX_BAD_DEFAULTS["fps"]
            and str(g.get("dlss") or "").lower() == RTX_BAD_DEFAULTS["dlss"]
            and abs(float(g.get("render_scale", -1) or -1) - RTX_BAD_DEFAULTS["render_scale"]) < 1e-6
            and str(g.get("window_max") or "").lower() == RTX_BAD_DEFAULTS["window_max"])


def rtx_runtime_env() -> dict:
    """1.4.3 RTX 分支必须的运行时覆盖。

    实测：VICTORY_RELAY=0 + 1.4.3 默认异步提交，DLSS/FSR 一进游戏就
    0x80000003（游戏自己的 int3）。

    官方自己的运行日志（logs 目录下的 play-ext3-err.txt）用的是
    VICTORY_RELAY=1 + VICTORY_ASYNC_SUBMIT=1，该文件里写着
    "what shaders wrote is copied back by a thread of its own, beside the
    submitting thread (VICTORY_RELAY=1) exact=true"，异步提交成立；
    同文件里 preparing per frame, the submitting thread: 0.4 ms。
    启动器以前写 2，同一份引擎在同机日志里变成 WARN
    "VICTORY_ASYNC_SUBMIT=1 needs the relay and lists cut at their waits:
    submissions are prepared by the thread that makes them"，
    提交被打回主线程，preparing per frame 从 0.4 ms 涨到 4.0 ms。
    relay=2 是启动器自己选的中间档，官方从未验证过，改回 1。
    """
    return {"VICTORY_RELAY": "1", "VICTORY_RELAY_COPY": "1"}


def rtx_play_args(graphics, tune, console: str = "series-x",
                  fg_mode: str = "", compat: bool = False,
                  fps: int | None = None, dlss_hint: str = "") -> list[str]:
    """按 1.4.3 的 victory play 真实参数拼启动参数。

    兼容档固定为原版 21.5 fps 日志头的真实参数：
        play --res 1440 --dlss performance --fps 1000
    series-x 不追加控制台 flag；只有 series-s 才加 --series-s。
    不追加 --framegen，不再从 output 反推 res，也不写窗口/缩放参数。
    自定义档保留旧映射，但帧生成只由 fg_mode 决定，避免
    fsr3_fg / framegen 两套字段各猜一次。
    """
    g = normalize_graphics(graphics)
    t = normalize_rtx_tune(tune)
    dep_mode = _dlss_dependency_mode(dlss_hint)
    args: list[str] = ["play"]
    if compat:
        # 不再 t.update(RTX_COMPAT_TUNE)。normalize_rtx_tune 的默认值
        # 已等于兼容基线（texture_room=0 自动、warmup=True），无条件 update
        # 会把用户手选的 80/86 又压成旧默认。
        if str(console or "").lower() == "series-s":
            args.append("--series-s")
        # 原版兼容头默认 1000；外部 LSFG/AFMF 必须改为“刷新率 ÷ 倍数”的
        # 基帧（例如 60），否则引擎仍按 1000 跑，外部插帧拿不到稳定基帧。
        base_fps = int(fps) if fps is not None and int(fps) > 0 else 30
        # 1.4.3 的 --dlss 默认值是 quality（play.rs:163），官方入口就是
        # play --res 1440 --dlss quality --fps 1000。以前这里写死
        # performance，scene 被压到 0.5，画面和官方默认档不一致；改为跟随
        # 画质页的选择，默认 quality 与官方逐键对齐。
        dlss_asked = str(g.get("dlss") or dep_mode).strip().lower()
        if dlss_asked not in ("off", "dlaa", "quality", "balanced",
                              "performance", "ultraperformance"):
            dlss_asked = dep_mode
        args += ["--res", "1440", "--dlss", dlss_asked, "--fps", str(base_fps)]
        # 兼容基线（ask/off）不追加 --framegen，保持原版 MENU_FRAMEGEN=0；
        # 用户在原生弹窗里明确选 MFG/FSR3 后才叠加对应参数。
        mode = normalize_frame_gen_mode(fg_mode, int(g.get("framegen") or 0))
        args += frame_gen_args(mode, int(g.get("framegen") or 0))
        args += frame_gen_sets(mode, int(g.get("framegen") or 0))
        try:
            room = int(t.get("texture_room") or 0)
        except Exception:
            room = 0
        fg_on = int(frame_gen_spec(mode, int(g.get("framegen") or 0))["x"]) > 0 or \
            int(frame_gen_spec(mode, int(g.get("framegen") or 0))["fsr"]) > 0
        if not room and fg_on:
            room = 80   # 1.4.3 play.rs:347 注释：FG 吃 1.5-2 GB，留五分之一预算
        if room:
            args += ["--set", f"VICTORY_TEXTURE_ROOM_PERCENT={room}"]
        if t["low_memory"]:
            args += ["--set", "VICTORY_BO_LOW_MEMORY=1"]
        if not t["warmup"]:
            args += ["--set", "VICTORY_WARMUP_RESTART=0"]
        for k, v in cpu_pool_sets().items():
            args += ["--set", f"{k}={v}"]
        return args

    if str(console or "").lower() == "series-s":
        args.append("--series-s")
    out = str(g.get("output") or "2560x1440").lower()
    # 1080P 渲染→2560×1440 必须发 1080to1440，让引擎内部按
    # 1080P 渲染再由引擎放大；不要因为 output 是 2560x1440 就发原生 1440。
    if str(g.get("upscale") or "off") == "render1080p":
        res = "1080to1440"
    elif out == "3840x2160":
        res = "4k"
    else:
        try:
            _w, _h = [int(v) for v in out.split("x", 1)]
        except Exception:
            _w, _h = 0, 0
        if out in ("1920x1080", "1664x936", "1280x720", "2560x1080",
                   "1920x810", "1280x540") or (0 < _h <= 1080):
            res = "1080to1440"
        else:
            res = "1440"
    dlss = str(g.get("dlss") or "off").lower()
    if dlss not in ("off", "dlaa", "quality", "balanced", "performance"):
        # 1.4.3 的 --dlss 没有 ultraperformance；降为 performance，不假装支持。
        dlss = "performance"
    mode = str(fg_mode or "").strip().lower()
    if (not mode or mode in ("ask", "fsr3", "fsr")) and t["fsr3_fg"]:
        mode = "fsr3_2x"
    mode_key = normalize_frame_gen_mode(mode, int(g.get("framegen") or 0))
    fsr3 = mode_key == "fsr3_2x"
    if (fsr3 or int(frame_gen_spec(mode_key)["x"]) > 0) and dlss == "off":
        # 现场验证：--dlss off + FSR3/XeMFG 帧生成在 System Init 阶段不出帧。
        # 1.4.3 的帧生成走 DLSS 超分后的交换链，必须抬到非 off 档；按本机
        # 自动档推荐（UI 传入 dlss_hint），没有上下文时用 balanced，不再写死 quality。
        dlss = dep_mode
    try:
        fps = int(g.get("fps") or 0)
    except Exception:
        fps = 60
    fps = 1000 if fps <= 0 else max(30, min(1000, fps))
    args += ["--res", res, "--dlss", dlss, "--fps", str(fps)]

    # 唯一入口：不再按 fsr3/mfg/off/g.framegen 四个分支各拼一次。
    args += frame_gen_args(mode_key, int(g.get("framegen") or 0))
    args += frame_gen_sets(mode_key, int(g.get("framegen") or 0))
    try:
        room = int(t.get("texture_room") or 0)
    except Exception:
        room = 0
    fg_on = int(frame_gen_spec(mode_key, int(g.get("framegen") or 0))["x"]) > 0 or \
        int(frame_gen_spec(mode_key, int(g.get("framegen") or 0))["fsr"]) > 0
    if not room and fg_on:
        room = 80
    if room:
        args += ["--set", f"VICTORY_TEXTURE_ROOM_PERCENT={room}"]
    if t["low_memory"]:
        args += ["--set", "VICTORY_BO_LOW_MEMORY=1"]
    if not t["warmup"]:
        args += ["--set", "VICTORY_WARMUP_RESTART=0"]
    for k, v in cpu_pool_sets().items():
        args += ["--set", f"{k}={v}"]
    wm = str(g.get("window_max") or "none").lower()
    if wm not in ("none", "不限制") and str(console or "").lower() != "series-s":
        args += ["--set", f"VICTORY_WINDOW_MAX={wm}"]
    return args



# 基础

def _writable(p: Path) -> bool:
    try:
        p.mkdir(parents=True, exist_ok=True)
        t = p / ".victory_write_test"
        t.write_text("ok", encoding="utf-8")
        t.unlink()
        return True
    except Exception:
        return False


def _pick_app_dir() -> Path:
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) \
        else Path(__file__).resolve().parent
    if _writable(base):
        return base
    # exe 放在 Program Files / 只读盘时退到用户目录，不让设置和日志写丢
    root = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "victory"
    _writable(root)
    return root


_APP_DIR = _pick_app_dir()


def _under(path: Path, parent: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except Exception:
        return False


def _cache_component(value: str) -> str:
    """layer 只当目录名用，禁止 ../ 或绝对路径跑出缓存根。"""
    raw = re.sub(r"[^0-9A-Za-z._-]+", "_", str(value or "").strip())
    raw = raw.strip("._-")
    return raw[:48]


def runtime_cache_root(root=None, layer=None) -> Path:
    """着色器缓存根目录：默认放用户 LocalAppData，不再写源码树。

    1.4.3 RTX 引擎带 asset-policy，编译期源码根是 E 盘根目录，
    启动器目录在 E:/bin 时，E:/cache/shaders 会被判定为“源码树内”
    直接拒绝。缓存必须迁到源码树外；优先 LocalAppData，退到 TEMP，
    并显式拒绝落在启动器根目录或源码树盘符根目录下的候选。
    """
    env_dir = str(os.environ.get("VICTORY_CACHE_DIR") or "").strip()
    cands: list[Path] = []
    if env_dir:
        cands.append(Path(env_dir))
    local = str(os.environ.get("LOCALAPPDATA") or "").strip()
    if local:
        cands.append(Path(local) / "VictoryLauncher" / "cache")
        cands.append(Path(local) / "victory" / "cache")
    home = Path.home()
    cands.append(home / "AppData" / "Local" / "VictoryLauncher" / "cache")
    tmp = str(os.environ.get("TEMP") or os.environ.get("TMP") or "").strip()
    if tmp:
        cands.append(Path(tmp) / "VictoryLauncher-cache")
    cands.append(Path(tempfile.gettempdir()) / "VictoryLauncher-cache")

    app_root = Path(root or _APP_DIR)
    safe: list[Path] = []
    for raw in cands:
        try:
            p = Path(raw).expanduser().resolve()
        except Exception:
            continue
        if _under(p, app_root):
            continue
        # 启动器在 E:\bin、源码编译根是 E:\ 时，同盘根目录也可能被 policy
        # 当成源码树；这种情况只信 LocalAppData/TEMP。
        try:
            drive_root = Path(app_root.anchor)
            if app_root.parent == drive_root and p.drive.lower() == app_root.drive.lower():
                continue
        except Exception:
            pass
        safe.append(p)
    base = safe[0] if safe else (Path(tempfile.gettempdir()) / "VictoryLauncher-cache")
    name = _cache_component(layer) if layer else ""
    target = base / name if name else base
    try:
        target.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return target


def apply_high_perf_gpu(root: Path, game_dir=None) -> list[str]:
    """把启动链上的 exe 写入 HKCU DirectX 高性能 GPU 偏好。

    Windows 对没有偏好的 exe 常按“省电”分配到核显；启动器、victory 中间层
    被分到核显后，D3D12 枚举/设备创建会走错适配器，标题可能直接 exit 1。
    这里保留原值里的 AutoHDR 等 token，只替换/追加 GpuPreference=2。
    """
    if os.name != "nt":
        return []
    try:
        import winreg
    except Exception:
        return []
    root = Path(root)
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable))
    for p in (root / "bin" / "victory.exe", root / "victory.exe"):
        if p.is_file():
            candidates.append(p)
    try:
        candidates.extend(p for p in root.glob("VIctory启动器*.exe") if p.is_file())
    except Exception:
        pass
    for base in (root, root / "bin", Path(game_dir) if game_dir else None,
                 Path(game_dir) / "bin" if game_dir else None):
        if not base or not base.is_dir():
            continue
        try:
            for p in base.iterdir():
                low = p.name.lower()
                if p.is_file() and p.suffix.lower() == ".exe" and (
                        "pareto" in low or "residency" in low or "scarlett" in low
                        or "anaconda" in low or low.startswith("game_")):
                    candidates.append(p)
        except Exception:
            pass
    seen = set()
    applied = []
    key_path = r"Software\Microsoft\DirectX\UserGpuPreferences"
    for p in candidates:
        try:
            full = str(p.resolve())
        except Exception:
            full = str(p)
        if full.lower() in seen:
            continue
        seen.add(full.lower())
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0,
                                    winreg.KEY_READ | winreg.KEY_WRITE) as key:
                try:
                    old, _ = winreg.QueryValueEx(key, full)
                except Exception:
                    old = ""
                parts = [t.strip() for t in str(old).split(";") if t.strip()]
                keep = [t for t in parts if not t.lower().startswith("gpupreference=")]
                keep.append("GpuPreference=2")
                winreg.SetValueEx(key, full, 0, winreg.REG_SZ, ";".join(keep) + ";")
                applied.append(full)
        except Exception:
            continue
    return applied


def windows_build() -> int:
    """当前 Windows 内核版本号；读不到返回 0，不能当成 Win10 处理。"""
    try:
        return int(getattr(sys.getwindowsversion(), "build", 0) or 0)
    except Exception:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
                return int(winreg.QueryValueEx(k, "CurrentBuildNumber")[0])
        except Exception:
            return 0


def is_win10() -> bool:
    """Win10（含 1904x/21H2/22H2）为 True；Win11 22000+ 为 False。"""
    build = windows_build()
    return bool(build and build < 22000)


def apply_win10_compat(exes, enabled: bool = True) -> list[str]:
    """给游戏流程写 Win10 兼容层：关闭全屏优化，避免交换链拉伸/黑屏和卡顿。

    只写 HKCU\\...\\AppCompatFlags\\Layers，不要求管理员、不全局改系统设置。
    关闭的是“全屏优化”（DWM 代管全屏），不是禁用游戏全屏；游戏仍可全屏，
    但 Present 不再被 DWM 的 MPO/翻转模型反复重采样。Win11 不写。
    """
    if os.name != "nt":
        return []
    try:
        import winreg
    except Exception:
        return []
    flag = "~ DISABLEDXMAXIMIZEDWINDOWEDMODE"
    token = flag[2:]
    applied = []
    # 关闭兼容模式 / 升到 Win11 后必须把本启动器写过的旧标记删掉，
    # 否则“设置里关掉”只是本次不发，注册表里的旧值会在下次启动继续生效。
    cleanup = (not enabled or not is_win10())
    for p in exes or []:
        try:
            p = Path(p)
            if not p.is_file():
                continue
            full = str(p.resolve())
            with winreg.CreateKeyEx(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers",
                    0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
                try:
                    old, _ = winreg.QueryValueEx(key, full)
                except Exception:
                    old = ""
                parts = [t.strip() for t in str(old).replace(";", " ").split() if t.strip()]
                has = any(t.upper() == token for t in parts)
                rest = [t for t in parts if t not in ("~", token)]
                if cleanup:
                    if has:
                        if rest:
                            winreg.SetValueEx(key, full, 0, winreg.REG_SZ,
                                              " ".join(["~"] + rest))
                        else:
                            winreg.DeleteValue(key, full)
                    continue
                if has:
                    applied.append(full)
                    continue
                # "~" 必须留在最前；后面的 token 原样保留，避免覆盖用户已有兼容层。
                value = " ".join(["~"] + rest + [token])
                winreg.SetValueEx(key, full, 0, winreg.REG_SZ, value)
                applied.append(full)
        except Exception:
            continue
    return applied


def app_dir() -> Path:
    """程序所在目录（打包成 exe 时也正确；只读目录自动退到 LocalAppData）。"""
    return _APP_DIR


def portable_root() -> Path:
    """便携包根目录（launcher_py 的上一层）。"""
    d = app_dir()
    return d.parent if d.name.lower() == "launcher_py" else d


def runtime_bin_roots(root=None, app_root=None) -> list[Path]:
    """返回所有可能的运行库根（已去重）。

    app_dir() 是 exe/释放 payload 所在目录，portable_root()
    是配置/存档根。这两者不能再混用；launcher_py 布局下 root 是父目录，
    实际释放的 bin 在 launcher_py\\bin。
    """
    app = Path(app_root) if app_root else app_dir()
    # app 是 payload 实际释放目录，必须排第一；root 是配置/存档根，只作回退。
    portable = (app.parent if app.name.lower() == "launcher_py"
                else (Path(root) if root else app))
    roots = [app]
    if root:
        roots.append(Path(root))
    roots.append(portable)
    roots.append(app.parent)
    out: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        try:
            b = Path(r) / "bin"
            key = str(b.resolve()).lower()
        except Exception:
            b = Path(r) / "bin"
            key = str(b).lower()
        if key not in seen:
            seen.add(key)
            out.append(b)
    return out


def _runtime_exe_ok(p: Path) -> bool:
    try:
        return p.is_file() and p.stat().st_size >= 2_000_000 and is_pe(p, 2_000_000)
    except Exception:
        return False


def runtime_exe_candidates(root=None, layer=None, app_root=None) -> list[Path]:
    """当前分支所有候选 victory.exe；优先当前 exe 目录，再父目录，最后 payload。"""
    app = Path(app_root) if app_root else app_dir()
    roots = runtime_bin_roots(root, app_root=app)
    layer_name = str(layer or "").strip().strip("/\\")
    out: list[Path] = []
    seen: set[str] = set()

    def add(p: Path):
        try:
            key = str(p.resolve()).lower()
        except Exception:
            key = str(p).lower()
        if key not in seen:
            seen.add(key)
            out.append(p)

    for b in roots:
        if layer_name and layer_name.lower() not in ("fox", "bin", "scarlett-fox"):
            add(b / layer_name / "victory.exe")
        add(b / "victory.exe")
    # 单文件包内置 payload（首次启动释放前也能直接读到）
    try:
        ps = payload_source_dir()
        if ps:
            if layer_name and layer_name.lower() not in ("fox", "bin", "scarlett-fox"):
                add(ps / layer_name / "victory.exe")
            add(ps / "victory.exe")
    except Exception:
        pass
    # 源码/绿色目录可能直接把 victory.exe 放在根
    for r in [Path(root)] if root else []:
        add(Path(r) / "victory.exe")
    return out


def resolve_runtime_exe(root=None, layer=None, app_root=None) -> Optional[Path]:
    """选当前分支真实可用的 victory.exe；找不到返回 None。"""
    for p in runtime_exe_candidates(root, layer, app_root=app_root):
        if _runtime_exe_ok(p):
            return p
    return None


def runtime_bin_root(root=None, app_root=None) -> Path:
    """运行库 bin 目录（放 victory.exe / D3D12 的那一层）。

    优先 exe 所在目录的 bin：payload 释放、检测、启动、修复必须共用这一处。
    若该目录不可写（Program Files/只读盘），退回 app_dir 的 bin。
    """
    app = Path(app_root) if app_root else app_dir()
    app_bin = app / "bin"
    try:
        if _writable(app_bin):
            return app_bin
    except Exception:
        pass
    for b in runtime_bin_roots(root, app_root=app):
        if _writable(b) or _runtime_exe_ok(b / "victory.exe"):
            return b
    return app_bin


def toml_file_ok(path) -> bool:
    """TOML 是否能被标准库实际解析。

    以前只看文件里有没有 [paths] / game_dir，一份被别的工具
    压成单行或带坏转义的 victory.toml 会被当成“已有配置”，引擎随后在
    TOML parse error at line 1, column ... 处直接退出，预热永远 2%。
    """
    try:
        p = Path(path)
        if not p.is_file() or p.stat().st_size <= 0:
            return False
        if _tomllib is None:
            return True
        with open(str(p), "rb") as f:
            data = _tomllib.load(f)
        return isinstance(data, dict)
    except Exception:
        return False


def ensure_valid_toml(root, game_dir, data_root=None, log=None) -> Path:
    """已有 victory.toml 能解析就沿用；损坏就备份并重写成启动器格式。

    只移动不删除，备份名 victory.toml.invalid_<时间戳>.bak。这样既不会
    让引擎读坏文件，也能保留用户原来的内容用于排查。
    """
    root = Path(root)
    p = root / "victory.toml"
    if p.is_file() and toml_file_ok(p):
        return p
    backup = None
    if p.is_file():
        stamp = time.strftime("%Y%m%d_%H%M%S")
        backup = p.with_name(f"victory.toml.invalid_{stamp}.bak")
        try:
            shutil.move(str(p), str(backup))
        except Exception:
            backup = None
    write_toml(root, game_dir, data_root=data_root,
               log=(lambda text, level="dim": log(text, level)) if log else None)
    if log:
        try:
            log("victory.toml 原文件无法解析，已备份为 " +
                (str(backup) if backup else "（移动失败，已直接重写）") +
                " 并重新生成。", "warn")
        except Exception:
            pass
    return p


def toml_candidates(root=None, app_root=None, data_root=None) -> list[Path]:
    """victory.toml 的所有候选位置；已有合法文件时不再误报“还没生成”。"""
    app = Path(app_root) if app_root else app_dir()
    roots = []
    for r in (root, app, data_root, portable_root()):
        if r:
            roots.append(Path(r))
    out: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        p = r / "victory.toml"
        try:
            key = str(p.resolve()).lower()
        except Exception:
            key = str(p).lower()
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def find_existing_toml(root=None, app_root=None, data_root=None) -> Optional[Path]:
    for p in toml_candidates(root, app_root, data_root):
        try:
            if p.is_file() and p.stat().st_size > 0 and toml_file_ok(p):
                # 必须有 [paths] 或 game_dir；纯空表/坏文件不算“已生成”
                text = p.read_text(encoding="utf-8", errors="ignore")
                low = text.lower()
                if "[paths]" in low or "game_dir" in low:
                    return p
        except Exception:
            continue
    return None


def toml_target_root(root=None, app_root=None, data_root=None) -> Path:
    """已有 toml 就写回原位置；没有则写 root。"""
    found = find_existing_toml(root, app_root, data_root)
    if found:
        return found.parent
    return Path(root or portable_root())


def asset(name: str) -> Path:
    """图片/图标：打包后从 _MEIPASS 取，源码运行时从 launcher_py/assets 取。"""
    cands = []
    if getattr(sys, "frozen", False):
        cands.append(Path(getattr(sys, "_MEIPASS", "")) / "assets" / name)
    cands.append(app_dir() / "assets" / name)
    cands.append(Path(__file__).resolve().parent / "assets" / name)
    for p in cands:
        try:
            if p.is_file():
                return p
        except Exception:
            continue
    return cands[-1]


def now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024.0
    return f"{n:.1f} TB"


def long_path(p: str | Path) -> str:
    """给 Windows 的超长路径加 \\\\?\\ 前缀（网络路径用 \\\\?\\UNC\\）。"""
    s = str(p)
    if os.name != "nt" or s.startswith("\\\\?\\"):
        return s
    s = normalize_path(s)
    if len(s) < 240:
        return s
    if s.startswith("\\\\"):
        return "\\\\?\\UNC\\" + s[2:]
    return "\\\\?\\" + s


def friendly_net_text(text: object) -> str:
    """把底层网络报错整理成中文原因。

    只替换 urllib 的英文壳，URL、域名和 IP 原样保留：下载失败时要靠
    日志里的地址判断是哪个源挂了。
    """
    s = str(text)
    s = re.sub(r"<urlopen error [^>]*(?:EOF|violat|timed out)[^>]*>",
               "连接被中断", s, flags=re.I)
    s = s.replace("EOF occurred in violation of protocol", "连接被中断")
    s = s.replace("EOF occurred in violat", "连接被中断")
    s = s.replace("Connection reset by peer", "连接被重置")
    s = s.replace("The read operation timed out", "连接超时")
    s = re.sub(r"<urlopen error [^>]*>", "网络连接失败", s, flags=re.I)
    s = re.sub(r"<urlopen error [^>]*", "网络连接失败", s, flags=re.I)
    return s


class Log:
    """追加写日志：常驻句柄 + 批量 flush，避免每写一行就开关文件。

    每行一次 open/close，在机械盘上写 200 行日志能明显拖慢启动；
    这里改成 1.5 秒批量 flush，进程退出时强制落盘，崩溃也能靠 OS 缓冲留住。
    文件超过 2MB 自动轮转成 .1，避免无限增长。
    """

    MAX_BYTES = 2 * 1024 * 1024

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._fh = None
        self._dirty = 0
        self._last_flush = time.time()

    def _open(self):
        if self._fh is None:
            try:
                self._fh = open(long_path(self.path), "a", encoding="utf-8",
                                errors="replace", buffering=-1)
            except Exception:
                self._fh = None
        return self._fh

    def write(self, level: str, text: str) -> None:
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [{level}] {friendly_net_text(text)}"
        with self._lock:
            fh = self._open()
            if fh is None:
                return
            try:
                fh.write(line + "\n")
                self._dirty += 1
            except Exception:
                return
        if self._dirty >= 24 or (time.time() - self._last_flush) >= 1.5:
            self.flush()

    def flush(self) -> None:
        with self._lock:
            self._dirty = 0
            self._last_flush = time.time()
            try:
                if self._fh is not None:
                    self._fh.flush()
            except Exception:
                pass

    def close(self) -> None:
        self.flush()
        with self._lock:
            try:
                if self._fh is not None:
                    self._fh.close()
            except Exception:
                pass
            self._fh = None


LOG = Log(app_dir() / "logs" / "launcher.log")


def _deep_merge(default: dict, data: dict) -> dict:
    """递归补默认值：旧配置缺 update.public 这类子键时不会再被整块覆盖。"""
    out = dict(default)
    for k, v in data.items():
        base = out.get(k)
        if isinstance(base, dict) and isinstance(v, dict):
            out[k] = _deep_merge(base, v)
        else:
            out[k] = v
    return out


def load_json(path: Path, default: dict) -> dict:
    try:
        with open(long_path(path), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return _deep_merge(default, data)
    except Exception:
        pass
    return dict(default)


_SAVE_LOCK = threading.RLock()
_SAVE_CACHE: dict = {}


def save_json(path: Path, data: dict, force: bool = False) -> bool:
    """原子写：先写 .tmp 再 os.replace；内容没变直接跳过，避免重复落盘。

    的心跳线程每 5 秒就把 config.json 重写一遍，机械盘上能明显感到卡顿。
    config.json 永不使用内容缓存——它只有几 KB，缓存命中会让
    “界面已保存、磁盘还是旧值”变成假成功。其它文件保留缓存，但必须
    校验磁盘 mtime/size，外部改过同一文件时强制重写。
    """
    key = str(path)
    try:
        text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False)
    except Exception as e:
        LOG.write("ERR", f"save_json 序列化失败 {path}: {e}")
        return False
    is_config = path.name.lower() == "config.json"
    with _SAVE_LOCK:
        if not force and not is_config:
            cached = _SAVE_CACHE.get(key)
            if isinstance(cached, tuple) and cached[0] == text and path.is_file():
                try:
                    st = path.stat()
                    if (st.st_size, st.st_mtime_ns) == (cached[1], cached[2]):
                        return True
                except Exception:
                    pass
            elif cached == text and path.is_file():
                # 兼容旧缓存格式：不知道磁盘状态，按未命中处理。
                pass
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            with open(long_path(tmp), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
                try:
                    f.flush()
                    os.fsync(f.fileno())
                except Exception:
                    pass
            os.replace(long_path(tmp), long_path(path))
            try:
                st = path.stat()
                _SAVE_CACHE[key] = (text, st.st_size, st.st_mtime_ns)
            except Exception:
                _SAVE_CACHE[key] = text
            return True
        except Exception as e:
            LOG.write("ERR", f"save_json {path}: {e}")
            return False


def _dir_children(p: Path, limit: int = 240) -> list[Path]:
    try:
        out = []
        with os.scandir(long_path(p)) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        out.append(Path(e.path))
                        if len(out) >= limit:
                            break
                except Exception:
                    continue
        return out
    except Exception:
        return []


def _looks_launcher_root(p: Path) -> bool:
    """目录里是否有启动器特征：存档、配置、键位、fox 层。"""
    try:
        if (p / "data" / TITLE_IDS[0] / "saves").is_dir():
            return True
        if (p / "config.json").is_file() or (p / "launcher_py" / "config.json").is_file():
            return True
        if (p / "keys.json").is_file() or (p / "launcher_py" / "keys.json").is_file():
            return True
        if (p / "bin" / "victory.exe").is_file():
            return True
    except Exception:
        pass
    return False


def _root_cfg_dir(root: Path) -> Path:
    if (root / "config.json").is_file():
        return root
    if (root / "launcher_py" / "config.json").is_file():
        return root / "launcher_py"
    return root


def _root_score(root: Path) -> int:
    score = 0
    saves = root / "data" / TITLE_IDS[0] / "saves"
    if saves.is_dir():
        inv = save_inventory(saves)
        score += 500 if inv["files"] else 0
        score += min(300, inv["files"] * 4)
    cfg_dir = _root_cfg_dir(root)
    cfg = load_json(cfg_dir / "config.json", {}) if (cfg_dir / "config.json").is_file() else {}
    if cfg.get("game_dir"):
        score += 120
    if (cfg_dir / "keys.json").is_file():
        score += 80
    if (root / "bin" / "victory.exe").is_file():
        score += 30
    try:
        score += max(0, 30 - int((time.time() - saves.stat().st_mtime) / 86400))
    except Exception:
        pass
    return score


def _drive_type(root: str | Path) -> int:
    """GetDriveTypeW：2=可移动 3=本地 4=网络 5=光驱 6=RAM。非 Windows 回 3。"""
    if os.name != "nt":
        return 3
    try:
        import ctypes
        return int(ctypes.windll.kernel32.GetDriveTypeW(str(root)))
    except Exception:
        return 3


def is_forbidden_data_root(path) -> bool:
    """明显不是游戏存档根的目录：LGHUB/ProgramData、Windows、Program Files、盘根。

    现场：config.data_root 被写成 C:\\ProgramData\\LGHUB，
    启动器只校验 data\\7952987A 存在就接受，结果在空档案上 0x80000003。
    这些目录即使碰巧有同名子目录也不能当存档根。
    """
    try:
        p = Path(path)
        low = str(p).lower().replace("/", "\\")
    except Exception:
        return True
    if not str(p).strip():
        return True
    parts = [x.lower() for x in p.parts]
    if "lghub" in parts or "logitech" in parts:
        return True
    if low.rstrip("\\") in (r"c:\programdata", r"c:\programdata\lghub",
                            r"c:\windows", r"c:\windows\system32"):
        return True
    if any(x in ("windows", "system32", "syswow64",
                 "program files", "program files (x86)") for x in parts):
        return True
    # 盘根 / 用户主目录本身都不是便携数据根
    try:
        if p.parent == p or p == Path.home():
            return True
    except Exception:
        pass
    return False


def discover_user_data(current_root: Path, budget: float = 6.0) -> dict:
    """找旧的便携根目录：用户可能把新 exe 放到别处，不能只看当前目录。

    先看当前目录和常见用户目录，再扫各盘根目录/一层子目录里的启动器特征目录。
    只读目录结构，不复制、不移动，返回得分最高的那个。

    加了时间预算 + 跳过网络盘/可移动盘/光驱。旧版在 App.__init__
    里同步扫所有盘，窗口还没出来就先卡好几秒；U 盘/网络盘还能卡更久。
    """
    t0 = time.time()
    current_root = Path(current_root)
    home = Path.home()
    roots: set[Path] = set()

    def add(p: Path):
        try:
            p = Path(p)
            if p.is_dir():
                roots.add(p.resolve())
        except Exception:
            pass

    def out_of_time() -> bool:
        return budget > 0 and (time.time() - t0) > budget

    add(current_root)
    add(current_root.parent)
    for base in (home, home / "Desktop", home / "Downloads", home / "Documents",
                 home / "OneDrive", home / "OneDrive" / "Desktop",
                 Path(os.environ.get("LOCALAPPDATA") or "") / "victory",
                 Path(os.environ.get("APPDATA") or "") / "victory"):
        add(base)
        for child in _dir_children(base):
            if _looks_launcher_root(child) or any(
                    k in child.name.lower() for k in ("victory", "victo", "启动器", "launcher")):
                add(child)
            if out_of_time():
                break
            for sub in _dir_children(child, 100):
                if _looks_launcher_root(sub):
                    add(sub)

    # 所有固定盘：盘根、根下一层、带启动器名字的两层
    try:
        import string
        drives = [f"{c}:\\" for c in string.ascii_uppercase
                  if os.path.exists(f"{c}:\\")]
    except Exception:
        drives = []
    for d in drives:
        if out_of_time():
            break
        if _drive_type(d) not in (3, 6):        # 只扫本地盘/内存盘
            continue
        dr = Path(d)
        add(dr)
        for child in _dir_children(dr, 160):
            if out_of_time():
                break
            name = child.name.lower()
            if _looks_launcher_root(child) or any(
                    k in name for k in ("victory", "victo", "启动器", "launcher")):
                add(child)
                for sub in _dir_children(child, 80):
                    if _looks_launcher_root(sub):
                        add(sub)
            # 不按名字猜的目录，只看它的下一层是不是便携根
            for sub in _dir_children(child, 40):
                if _looks_launcher_root(sub):
                    add(sub)

    scored = [(max(0, _root_score(p)), p) for p in roots]
    scored.sort(key=lambda x: (x[0], str(x[1])), reverse=True)
    if not scored:
        return {}
    score, root = scored[0]
    if score <= 0:
        return {}
    cfg_dir = _root_cfg_dir(root)
    # 最好的存档目录不一定也保存着键位：把候选里最新的 config/keys 也带上，
    # 用户在新位置第一次启动时能一起恢复旧设置。
    cfg_candidates, key_candidates = [], []
    for _, r in scored:
        cd = _root_cfg_dir(r)
        for path, box in ((cd / "config.json", cfg_candidates),
                          (cd / "keys.json", key_candidates)):
            try:
                if path.is_file():
                    box.append((path.stat().st_mtime, path))
            except Exception:
                pass
    if (cfg_dir / "config.json").is_file():
        best_cfg = cfg_dir / "config.json"
    else:
        best_cfg = max(cfg_candidates, key=lambda x: x[0],
                       default=(0, cfg_dir / "config.json"))[1]
    if (cfg_dir / "keys.json").is_file():
        best_keys = cfg_dir / "keys.json"
    else:
        best_keys = max(key_candidates, key=lambda x: x[0],
                        default=(0, cfg_dir / "keys.json"))[1]
    return {"root": str(root), "cfg_dir": str(cfg_dir),
            "cfg_file": str(best_cfg), "keys_file": str(best_keys),
            "saves": str(root / "data" / TITLE_IDS[0] / "saves"),
            "score": score,
            "partial": out_of_time(),
            "elapsed": round(time.time() - t0, 2),
            "saves_files": save_inventory(root / "data" / TITLE_IDS[0] / "saves")["files"]}


# PE 检查

def read_pe_exports(path: Path, max_names: int = 512) -> dict:
    """读 PE 导出表：只按需 seek 读头部/导出目录/名字，不把整个 exe 读进内存。

    旧版为了拿几个导出名把 100MB 的 victory.exe 整个 read() 进来，启动时还要
    被调用 3~4 次，机械盘上直接卡住 UI。这里改成流式，并且：
    · 段表/导出目录越界一律跳过，不再 TypeError 中断整个解析；
    · 顺带返回 machine（x86/x64/ARM64）与 is64，用来发现位数不匹配的 DLL。
    """
    out = {"ok": False, "names": [], "machine": 0, "is64": None, "size": 0,
           "subsystem": 0, "timestamp": 0, "sdk_version": 0, "sdk_path": "",
           "image_base": 0}
    try:
        with open(long_path(path), "rb") as f:
            out["size"] = os.fstat(f.fileno()).st_size
            dos = f.read(0x40)
            if len(dos) < 0x40 or dos[:2] != b"MZ":
                return out
            pe = struct.unpack_from("<I", dos, 0x3C)[0]
            if pe <= 0 or pe > out["size"] - 24:
                return out
            f.seek(pe)
            hdr = f.read(24)
            if len(hdr) < 24 or hdr[:4] != b"PE\0\0":
                return out
            machine, nsec = struct.unpack_from("<HH", hdr, 4)
            timestamp = struct.unpack_from("<I", hdr, 8)[0]
            opt_size = struct.unpack_from("<H", hdr, 20)[0]
            opt = pe + 24
            f.seek(opt)
            magic_b = f.read(2)
            if len(magic_b) < 2:
                return out
            magic = struct.unpack_from("<H", magic_b, 0)[0]
            is64 = magic == 0x20B
            # ImageBase 在可选头 +24（PE32+）/ +28（PE32）；D3D12SDKPath
            # 是 const char 变量，里面存的是重定位后的绝对 VA，要靠它换回 RVA。
            try:
                f.seek(opt + (24 if is64 else 28))
                image_base = (struct.unpack_from("<Q", f.read(8), 0)[0] if is64
                              else struct.unpack_from("<I", f.read(4), 0)[0])
            except Exception:
                image_base = 0
            out["image_base"] = image_base
            ddir = opt + (112 if is64 else 96)
            f.seek(ddir)
            erva, esize = struct.unpack_from("<II", f.read(8), 0)
            f.seek(opt + 68)          # Subsystem 在 PE32/PE32+ 都是可选头 +0x44
            subsystem = struct.unpack_from("<H", f.read(2), 0)[0]
            out.update({"ok": True, "machine": machine, "is64": is64,
                        "subsystem": subsystem, "timestamp": timestamp})
            if not erva or not esize:
                return out

            f.seek(opt + opt_size)
            table = f.read(40 * min(nsec, 96))
            secs = []
            for i in range(min(nsec, 96)):
                o = 40 * i
                if o + 40 > len(table):
                    break
                vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", table, o + 8)
                secs.append((vaddr, max(vsize, rawsize), rawptr))

            def r2o(rva: int) -> Optional[int]:
                for va, span, raw in secs:
                    if va <= rva < va + span:
                        return raw + (rva - va)
                return None

            off = r2o(erva)
            if off is None or off + 40 > out["size"]:
                return out
            f.seek(off)
            d = struct.unpack_from("<IIHHIIIIIII", f.read(40), 0)
            nnam, an = d[7], d[9]
            nfun, af, ao = d[6], d[8], d[10]
            if not nnam or not an:
                return out
            # 关键：AddressOfNames 是 RVA，必须先 r2o 再 seek。
            # 旧版直接 f.seek(an + 4i)，只要节的 RawPointer != RVA（几乎所有
            # 正常 PE 都是这样），读到的就是别处的字节，导出名永远为空，
            # has_agility_exports() 于是恒为 False，层类型只能靠体积猜。
            names_off = r2o(an)
            if names_off is None:
                return out
            ords_off = r2o(ao) if ao else None
            funcs_off = r2o(af) if af else None
            for i in range(min(nnam, max_names)):
                f.seek(names_off + 4 * i)
                raw = f.read(4)
                if len(raw) < 4:
                    break
                nrva = struct.unpack_from("<I", raw, 0)[0]
                no = r2o(nrva)
                if no is None:
                    continue
                f.seek(no)
                name = f.read(96).split(b"\0", 1)[0]
                if not name:
                    continue
                text = name.decode("latin-1", "replace")
                out["names"].append(text)
                # D3D12SDKVersion 是数据导出：取 AddressOfFunctions 里的 RVA，
                # 再读该 RVA 处的 DWORD。它必须和包内 D3D12Core.dll 的版本一致，
                # 否则 D3D12CreateDevice 会直接失败（表现为全黑/exit 1）。
                if text == "D3D12SDKVersion" and ords_off is not None \
                        and funcs_off is not None:
                    try:
                        f.seek(ords_off + 2 * i)
                        ordinal = struct.unpack_from("<H", f.read(2), 0)[0]
                        if ordinal < nfun:
                            f.seek(funcs_off + 4 * ordinal)
                            frva = struct.unpack_from("<I", f.read(4), 0)[0]
                            fo = r2o(frva)
                            if fo is not None and fo + 4 <= out["size"]:
                                f.seek(fo)
                                out["sdk_version"] = struct.unpack_from(
                                    "<I", f.read(4), 0)[0]
                    except Exception:
                        pass
                if text == "D3D12SDKPath" and ords_off is not None \
                        and funcs_off is not None:
                    # D3D12SDKPath 是字符串数据导出（通常是 ".\D3D12\"）。
                    # 旧版只判断名字存在，从不读值，导致“导出有、路径错”照样黑屏。
                    try:
                        f.seek(ords_off + 2 * i)
                        ordinal = struct.unpack_from("<H", f.read(2), 0)[0]
                        if ordinal < nfun:
                            f.seek(funcs_off + 4 * ordinal)
                            frva = struct.unpack_from("<I", f.read(4), 0)[0]
                            fo = r2o(frva)
                            if fo is not None and fo < out["size"]:
                                path_rva = None
                                try:
                                    f.seek(fo)
                                    ptr = struct.unpack_from("<Q", f.read(8), 0)[0]
                                    if image_base and image_base <= ptr < image_base + out["size"]:
                                        path_rva = ptr - image_base
                                    elif 0 < ptr < out["size"]:
                                        path_rva = ptr
                                except Exception:
                                    path_rva = None
                                po = r2o(path_rva) if path_rva is not None else fo
                                if po is not None and po < out["size"]:
                                    f.seek(po)
                                    text_path = f.read(260).split(b"\0", 1)[0]
                                    decoded = text_path.decode("latin-1", "replace")
                                    # 只要看起来像目录就收；否则保持空，交给默认 D3D12。
                                    if decoded and all(32 <= ord(ch) < 127 for ch in decoded):
                                        out["sdk_path"] = decoded
                    except Exception:
                        pass
    except Exception as e:
        LOG.write("WARN", f"read_pe_exports {path}: {e}")
    return out


_PE_CACHE: dict = {}


def pe_info(path: Path) -> dict:
    """带缓存（路径+mtime+大小）的 PE 信息读取；同一文件只解析一次。"""
    path = Path(path)
    try:
        st = path.stat()
        key = (str(path).lower(), int(st.st_mtime), st.st_size)
        if key in _PE_CACHE:
            return _PE_CACHE[key]
    except Exception:
        key = None
    info = read_pe_exports(path) if path.is_file() else {"ok": False, "names": [],
                                                         "machine": 0, "is64": None,
                                                         "size": 0}
    if key:
        if len(_PE_CACHE) > 64:
            _PE_CACHE.clear()
        _PE_CACHE[key] = info
    return info


_PE_KIND_CACHE: dict = {}


def read_pe_kind(path: Path) -> dict:
    """只读 DOS/PE/可选头，快速判断 PE32 / PE32+ 与 machine。

    64 位 victory.exe 用 Rust object 的 PeFile64 解析目标，
    遇到 32 位目标会报 unsupported image: expected PE32+, found Pe32。
    这个错误以前只在启动后由引擎打印，启动器无法提前拦住。这里做一个
    不读导出表、不读整文件的轻量 PE 头判断，供候选筛选和启动前闸门共用。
    """
    out = {"ok": False, "machine": 0, "is64": None, "pe_kind": "", "size": 0}
    p = Path(path)
    key = None
    try:
        st = p.stat()
        out["size"] = st.st_size
        key = (str(p).lower(), int(st.st_mtime), st.st_size)
        hit = _PE_KIND_CACHE.get(key)
        if hit is not None:
            return dict(hit)
    except Exception:
        pass
    try:
        with open(long_path(p), "rb") as f:
            dos = f.read(0x40)
            if len(dos) < 0x40 or dos[:2] != b"MZ":
                return out
            pe = struct.unpack_from("<I", dos, 0x3C)[0]
            if pe <= 0 or pe > out["size"] - 26:
                return out
            f.seek(pe)
            hdr = f.read(24)
            if len(hdr) < 24 or hdr[:4] != b"PE\0\0":
                return out
            machine = struct.unpack_from("<H", hdr, 4)[0]
            opt_size = struct.unpack_from("<H", hdr, 20)[0]
            if opt_size < 2:
                return out
            f.seek(pe + 24)
            magic_b = f.read(2)
            if len(magic_b) < 2:
                return out
            magic = struct.unpack_from("<H", magic_b, 0)[0]
            if magic == 0x20B:
                kind, is64 = "PE32+", True
            elif magic == 0x10B:
                kind, is64 = "PE32", False
            else:
                kind, is64 = f"0x{magic:04X}", None
            out.update({"ok": True, "machine": machine, "is64": is64,
                        "pe_kind": kind})
    except Exception as e:
        LOG.write("WARN", f"read_pe_kind {p}: {e}")
    if key:
        if len(_PE_KIND_CACHE) > 128:
            _PE_KIND_CACHE.clear()
        _PE_KIND_CACHE[key] = dict(out)
    return out


def pe_arch(path: Path) -> dict:
    """把 PE 头翻译成位数/架构，供 UI 和启动前闸门显示。"""
    kind = read_pe_kind(path)
    machine = int(kind.get("machine") or 0)
    if kind.get("ok") and kind.get("is64"):
        arch = {0x8664: "x64", 0xAA64: "ARM64"}.get(machine, "unknown64")
    elif kind.get("ok"):
        arch = {0x14C: "x86", 0x1C0: "ARM"}.get(machine, "unknown32")
    else:
        arch = "unknown"
    return {"ok": bool(kind.get("ok")), "machine": machine,
            "is64": kind.get("is64"), "pe_kind": kind.get("pe_kind") or "",
            "arch": arch, "size": int(kind.get("size") or 0), "path": str(path)}


def is_amd64_pe(path: Path) -> bool:
    """只有 AMD64 + PE32+ 才算能交给 64 位 victory.exe 的目标。"""
    a = pe_arch(path)
    return bool(a.get("ok") and a.get("is64") is True
                and int(a.get("machine") or 0) == 0x8664)


def game_exe_arch_problem(path: Path) -> str:
    """返回启动前应展示的位数错误；空字符串表示 AMD64/PE32+，可以继续。

    这里必须把“32 位 PE32”和“不是有效 PE”分开说清楚，避免再把 Rust
    object 的原文 expected PE32+, found Pe32 直接甩给用户。
    """
    p = Path(path)
    a = pe_arch(p)
    name = p.name
    if not a.get("ok"):
        return (f"游戏主程序不是有效的 PE 文件：{p}\n\n"
                "文件缺少 MZ / PE 头，或可选头被截断，victory.exe 无法解析。\n"
                "请确认游戏包已完整解压；如果这是从别处单独拷来的 exe，"
                "请换回完整包里的 game_scarlett_master.exe。")
    if a.get("is64") is True and int(a.get("machine") or 0) == 0x8664:
        return ""
    machine = int(a.get("machine") or 0)
    kind = a.get("pe_kind") or "未知"
    arch = a.get("arch") or "未知架构"
    if a.get("is64") is False or machine == 0x14C:
        return (f"游戏主程序是 32 位 {kind}（{arch}），"
                "而 victory.exe 是 64 位（PE32+），无法解析这个 EXE。\n\n"
                f"文件：{p}\n"
                f"machine=0x{machine:04X}，PE 类型={kind}\n\n"
                "这不是 DLL 或启动器组件的问题：64 位 victory.exe 只接受 "
                "AMD64/PE32+。请换成 64 位的 game_scarlett_master.exe；"
                "如果你用“选择我下好的 exe”放入过文件，先确认那个 exe 本身是 64 位。")
    return (f"游戏主程序不是 AMD64：{name}（{arch} / machine=0x{machine:04X}）。\n\n"
            "victory.exe 是 64 位程序，只能加载 AMD64/PE32+ 的游戏主程序；"
            "ARM64、x86 或其他架构的 EXE 都会在解析阶段失败。\n\n"
            f"文件：{p}\n"
            "请换回完整游戏包里的 64 位 game_scarlett_master.exe。")


def has_agility_exports(path: Path) -> bool:
    """这个 exe 有没有 D3D12SDKVersion / D3D12SDKPath 两个数据导出。"""
    names = set(pe_info(path).get("names") or [])
    return "D3D12SDKVersion" in names and "D3D12SDKPath" in names


def agility_sdk_version(path: Path) -> int:
    """读 D3D12SDKVersion 的实际数值（如 610）。

    D3D12Core.dll 的次版本号必须和它一致：exe 导出 610，却放 1.618 的
    D3D12Core.dll，DXGI 会拒绝创建设备，日志里通常只看到 exit 1 或全黑。
    """
    try:
        return int(pe_info(path).get("sdk_version") or 0)
    except Exception:
        return 0


def pe_machine(path: Path) -> int:
    """0x8664=x64，0x14C=x86，0xAA64=ARM64；读不出来回 0。"""
    try:
        return int(pe_info(path).get("machine") or 0)
    except Exception:
        return 0


def is_pe(path: Path, min_size: int = 200_000) -> bool:
    try:
        if not path.is_file() or path.stat().st_size < min_size:
            return False
        with open(long_path(path), "rb") as f:
            head = f.read(0x200)
        if head[:2] != b"MZ":
            return False
        pe = struct.unpack_from("<I", head, 0x3C)[0] if len(head) >= 0x40 else 0
        if not (0 < pe < len(head)):
            return True  # 头够不到 PE 头就不深究了，MZ 已过
        return head[pe:pe + 4] == b"PE\0\0"
    except Exception:
        return False


def dll_version(path: Path) -> str:
    """读文件版本号，返回 "x.y.z.w"。

    读 VS_FIXEDFILEINFO 时用了 info[1]（dwStrucVersion），
    正确字段是 info[3]（dwFileVersionLS），所以显示永远是 x.y.1.0。
    """
    try:
        import ctypes
        from ctypes import wintypes

        ver = ctypes.WinDLL("version", use_last_error=True)
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                            ctypes.c_void_p]
        ver.GetFileVersionInfoW.restype = wintypes.BOOL
        ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR,
                                       ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(wintypes.UINT)]
        ver.VerQueryValueW.restype = wintypes.BOOL

        size = ver.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
            return ""
        ptr = ctypes.c_void_p()
        length = wintypes.UINT()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return ""
        info = ctypes.cast(ptr, ctypes.POINTER(wintypes.DWORD * 4))[0]
        ms, ls = info[2], info[3]
        return "%d.%d.%d.%d" % ((ms >> 16) & 0xFFFF, ms & 0xFFFF,
                                (ls >> 16) & 0xFFFF, ls & 0xFFFF)
    except Exception:
        return ""


def version_tuple(text: str) -> tuple:
    try:
        # 测试包可能带 -test / -beta 后缀；比较时只取数字主体。
        raw = str(text or "").strip().lstrip("Vv").split("-", 1)[0]
        parts = [int(x) for x in raw.replace(",", ".").split(".")[:4]]
        while len(parts) < 4:
            parts.append(0)
        return tuple(parts)
    except Exception:
        return (0, 0, 0, 0)


# 运行库层自检

FOX_LAYER_MIN = 9_500_000          # cool_fox Rust 层约 9.9MB；旧 C++ 层约 8.3MB
AGILITY_MIN_VERSION = (1, 610, 0, 0)


def payload_source_dir() -> Optional[Path]:
    """单文件 exe 内置的 payload_bin，或源码运行时的项目 bin。"""
    cands = []
    meipass = str(getattr(sys, "_MEIPASS", "") or "")
    if meipass:
        cands.append(Path(meipass) / "payload_bin")
    here = Path(__file__).resolve().parent
    cands += [here / "bin", here.parent / "bin"]
    for p in cands:
        try:
            if p.is_dir() and any(p.rglob("*")):
                return p
        except Exception:
            continue
    return None


def layer_kind(exe: Path) -> tuple[str, bool]:
    """判断移植层类型：(kind, 是否有 D3D12SDK 导出)。

    kind: missing / sdk（带导出，走包内 Agility）/ fox（cool_fox Rust 层，
    本来就不导出）/ unknown（既没导出又不像 fox，可能走系统 D3D12）。
    旧版只按 9.5MB 体积猜，体积一变就误报“没有导出，会全黑”。
    """
    if not exe.is_file():
        return "missing", False
    agility = has_agility_exports(exe)
    if agility:
        return "sdk", True
    try:
        size = exe.stat().st_size
    except Exception:
        size = 0
    if size >= FOX_LAYER_MIN:
        return "fox", False
    return "unknown", False


def runtime_layer_report(root, exe_path=None, d3d_dir=None, layer_label: str = "",
                        require_core: bool = False) -> dict:
    """启动前把整条链需要的东西一次查清，返回可直接展示的结构化报告。

    exe_path/d3d_dir 允许检查当前仓库分支，而不是永远只看 root/bin；
    这样 Scarlett 等分支缺 D3D12Core 时，启动前就能拦住，而不是进游戏黑屏。
    """
    root = Path(root)
    if exe_path:
        exe = Path(exe_path)
        exe_source = "explicit"
    else:
        exe = resolve_runtime_exe(root, layer_label or None)
        exe_source = "resolved"
        if exe is None:
            exe = runtime_bin_root(root) / "victory.exe"
    bin_dir = exe.parent
    d3d_dir = Path(d3d_dir) if d3d_dir else (bin_dir / "D3D12")
    core_dll = d3d_dir / "D3D12Core.dll"
    layers_dll = d3d_dir / "d3d12SDKLayers.dll"

    def fsize(p: Path) -> int:
        try:
            return p.stat().st_size if p.is_file() else 0
        except Exception:
            return 0

    kind, agility = layer_kind(exe)
    exe_pe = pe_info(exe) if exe.is_file() else {}
    sdk_version = agility_sdk_version(exe) if exe.is_file() else 0
    core_pe = pe_info(core_dll) if core_dll.is_file() else {}
    core_ver = dll_version(core_dll) if core_dll.is_file() else ""
    core_sdk = version_tuple(core_ver)[1] if core_ver else 0
    core_match = bool(not sdk_version or not core_sdk or sdk_version == core_sdk)
    sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    vcr = (sys32 / "vcruntime140.dll").is_file()
    msvcp = (sys32 / "msvcp140.dll").is_file()
    vcr1 = (sys32 / "vcruntime140_1.dll").is_file()
    d3d12_sys = (sys32 / "d3d12.dll").is_file()

    def writable(p: Path) -> bool:
        try:
            p.mkdir(parents=True, exist_ok=True)
            t = p / ".victory_wt"
            t.write_text("ok", encoding="utf-8")
            t.unlink()
            return True
        except Exception:
            return False

    cache_root = runtime_cache_root(root)
    cache_ok = writable(cache_root)
    data_ok = writable(root / "data")

    exe_size = fsize(exe)
    core_size = fsize(core_dll)
    needs_core = bool(agility) or bool(require_core)  # 分支目录即使无导出也走包内/同目录 D3D12
    problems: list = []

    if not exe.is_file():
        problems.append({"level": "fatal", "code": "exe",
                         "text": f"缺移植层 {exe.name}（文件没释放/被安全软件隔离）",
                         "path": str(exe)})
    elif exe_size <= 0:
        problems.append({"level": "fatal", "code": "exe_size",
                         "text": f"{exe.name} 是 0 字节（释放时被截断）",
                         "path": str(exe)})
    elif not exe_pe.get("ok"):
        problems.append({"level": "fatal", "code": "exe_pe",
                         "text": f"{exe.name} 不是有效的 PE（可能被安全软件改坏）",
                         "path": str(exe)})
    elif not (exe_pe.get("is64") is True
              and int(exe_pe.get("machine") or 0) == 0x8664):
        # 移植层自身也必须是 AMD64/PE32+。以前只查 D3D12Core，
        # 如果 bin 里的 victory.exe 被换成 32 位版本，会直接以系统错误
        # 退出，日志里看不到“到底是哪一端位数不对”。
        _exe_arch = pe_arch(exe)
        problems.append({"level": "fatal", "code": "exe_bit",
                         "text": (f"{exe.name} 不是 64 位 AMD64（PE32+）："
                                  f"{_exe_arch.get('arch') or '未知'}"
                                  f" / {_exe_arch.get('pe_kind') or '未知'}"
                                  f" / machine=0x{int(_exe_arch.get('machine') or 0):04X}；"
                                  "64 位启动链不能加载 32 位或 ARM64 的移植层"),
                         "path": str(exe)})

    if needs_core:
        if not core_dll.is_file():
            problems.append({"level": "fatal", "code": "core",
                             "text": f"缺 {d3d_dir.name}\\D3D12Core.dll（该层带 D3D12SDK，必须用它）",
                             "path": str(core_dll)})
        elif core_ver and version_tuple(core_ver)[:2] < AGILITY_MIN_VERSION[:2]:
            problems.append({"level": "warn", "code": "core_ver",
                             "text": (f"D3D12Core.dll 是 {core_ver}，低于最低 1.600.x"
                                      + (f"；该 exe 要求 1.{sdk_version}.x" if sdk_version else "")),
                             "path": str(core_dll)})
        elif core_pe.get("is64") is False and exe_pe.get("is64") is True:
            problems.append({"level": "fatal", "code": "core_bit",
                             "text": "D3D12Core.dll 是 32 位，和 64 位 victory.exe 不匹配",
                             "path": str(core_dll)})
        # d3d12SDKLayers.dll 是调试层，正常启动不需要；
        # 不再因为 NVIDIA 目录缺它就把启动前检查标成“有提醒”。
        # 详细环境页可以看 layers_dll.exists / optional，修复时按同版本补齐。
        if sdk_version and core_sdk and sdk_version != core_sdk:
            problems.append({"level": "fatal", "code": "core_sdk",
                             "text": (f"D3D12SDKVersion={sdk_version} 与 "
                                      f"D3D12Core.dll 1.{core_sdk}.x 不匹配；"
                                      "exe 要求 1." + str(sdk_version) +
                                      ".x，放错版本会直接创建设备失败"),
                             "path": str(core_dll)})
    elif core_dll.is_file() and core_ver \
            and version_tuple(core_ver)[:2] < AGILITY_MIN_VERSION[:2]:
        problems.append({"level": "warn", "code": "core_ver_opt",
                         "text": f"包内 D3D12Core.dll 是 {core_ver}（当前层不依赖它，可忽略）",
                         "path": str(core_dll)})

    if not vcr:
        problems.append({"level": "fatal", "code": "vcruntime",
                         "text": "系统缺 vcruntime140.dll（装 VC++ 2015-2022 运行库）",
                         "path": str(sys32 / "vcruntime140.dll")})
    if not msvcp:
        problems.append({"level": "warn", "code": "msvcp",
                         "text": "系统缺 msvcp140.dll（装 VC++ 2015-2022 运行库）",
                         "path": str(sys32 / "msvcp140.dll")})
    if not vcr1:
        problems.append({"level": "warn", "code": "vcruntime1",
                         "text": "系统缺 vcruntime140_1.dll（部分 x64 运行时需要）",
                         "path": str(sys32 / "vcruntime140_1.dll")})
    if not d3d12_sys:
        problems.append({"level": "warn", "code": "d3d12_sys",
                         "text": "系统缺 d3d12.dll（Win7/精简系统不支持 D3D12）",
                         "path": str(sys32 / "d3d12.dll")})
    if not cache_ok:
        problems.append({"level": "fatal", "code": "cache",
                         "text": "缓存目录不可写（着色器缓存无法落盘）",
                         "path": str(cache_root)})
    if not data_ok:
        problems.append({"level": "warn", "code": "data",
                         "text": "data 目录不可写（存档/配置可能存不下来）",
                         "path": str(root / "data")})

    fatal = [p for p in problems if p["level"] == "fatal"]
    warn = [p for p in problems if p["level"] == "warn"]
    return {
        "ok": not fatal,
        "root": str(root),
        "app_dir": str(app_dir()),
        "runtime_root": str(runtime_bin_root(root)),
        "bin_dir": str(bin_dir),
        "resolved_from": exe_source,
        "candidates": [str(p) for p in runtime_exe_candidates(root, layer_label or None)],
        "layer": layer_label or exe.parent.name,
        "d3d_dir": str(d3d_dir),
        "exe": {"path": str(exe), "exists": exe.is_file(), "size": exe_size,
                "human": human_size(exe_size) if exe_size else "0 B",
                "kind": kind, "agility": agility,
                "is64": exe_pe.get("is64"), "machine": exe_pe.get("machine", 0),
                "pe_ok": bool(exe_pe.get("ok"))},
        "needs_agility_dll": needs_core,
        "sdk_version": sdk_version,
        "core_sdk": core_sdk,
        "core_match": core_match,
        "core": {"path": str(core_dll), "exists": core_dll.is_file(),
                 "size": core_size,
                 "human": human_size(core_size) if core_size else "无",
                 "version": core_ver, "is64": core_pe.get("is64")},
        "layers_dll": {"path": str(layers_dll), "exists": layers_dll.is_file(),
                       "optional": True},
        "vcruntime": vcr, "vcruntime140_1": vcr1, "msvcp140": msvcp,
        "system_d3d12": d3d12_sys,
        "cache_writable": cache_ok, "data_writable": data_ok,
        "cache_root": str(cache_root),
        "problems": problems,
        "fatal": len(fatal), "warn": len(warn),
        "summary": (fatal[0]["text"] if fatal else
                    (warn[0]["text"] if warn else "运行库就绪")),
    }


_PAYLOAD_MANIFEST = ".payload.json"


def _payload_file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _payload_fingerprint(src_root: Path) -> str:
    """payload 目录的内容指纹（相对路径 + 文件内容，不依赖 mtime）。

    单文件版每次启动都会把 payload 解压到新的临时目录，因此不能带 mtime；
    但只比较路径和大小会漏掉同尺寸重编的 victory.exe。V1.9.37 起直接哈希
    文件内容，确保 R 键支持版等同尺寸引擎更新不会被旧清单跳过。
    """
    h = hashlib.sha256()
    for p in sorted(src_root.rglob("*")):
        try:
            if p.is_file() and p.name != _PAYLOAD_MANIFEST:
                st = p.stat()
                h.update(f"{p.relative_to(src_root)}|{st.st_size}|{_payload_file_hash(p)}\n"
                         .encode("utf-8", "replace"))
        except Exception:
            continue
    return h.hexdigest()[:16]


def repair_runtime(dst_root, src_root=None, force: bool = False) -> dict:
    """把内置的运行库（victory.exe + D3D12 两个 DLL）释放到 dst_root\\bin。

    和 V1.7.1 的区别：
    · 单个文件失败不再 break 整个循环，最后统一报错（哪个文件、什么错）；
    · 同尺寸文件也比内容，避免同体积重编的 victory.exe 被 mtime/大小跳过；
    · 用 .payload.json 的内容指纹和逐文件 SHA-256 跳过整轮拷贝；
    · 返回结构化结果，界面可以直接显示“补了几个、失败在哪”。
    """
    dst_root = Path(dst_root)
    src_root = Path(src_root) if src_root else payload_source_dir()
    res = {"ok": False, "src": str(src_root or ""), "dst": str(dst_root / "bin"),
           "copied": 0, "skipped": 0, "failed": [], "manifest_hit": False}
    if not src_root or not src_root.is_dir():
        res["failed"].append(("", "找不到内置运行库（payload_bin 不存在）"))
        return res
    dst_bin = dst_root / "bin"
    try:
        if dst_bin.resolve() == src_root.resolve():
            res.update(ok=True, skipped=1)
            return res
    except Exception:
        pass
    try:
        stamp = _payload_fingerprint(src_root)
        man_path = dst_bin / _PAYLOAD_MANIFEST
        if not force and man_path.is_file():
            man = load_json(man_path, {})
            # 指纹对上还不够：必须逐个确认目标文件真的在、大小也对。
            # 旧版只看“victory.exe 在不在”，用户删掉 D3D12Core.dll 后仍然报“就绪”，
            # 结果启动时才以 exit 1 失败。
            files = man.get("list") if isinstance(man.get("list"), list) else []
            intact = bool(files)
            for it in files:
                try:
                    rel = str(it.get("p") or "")
                    size = int(it.get("s") or 0)
                    expected_hash = str(it.get("h") or "").lower()
                    dst = dst_bin / rel
                    if not rel or not dst.is_file() or dst.stat().st_size != size:
                        intact = False
                        break
                    # 旧清单没有内容哈希时强制重走一轮；新清单可识别同尺寸
                    # 的旧引擎、损坏或被手工替换的文件，不能只看文件还在。
                    if not expected_hash or _payload_file_hash(dst) != expected_hash:
                        intact = False
                        break
                except Exception:
                    intact = False
                    break
            if man.get("fp") == stamp and intact:
                res.update(ok=True, manifest_hit=True)
                return res
    except Exception:
        stamp = ""
    for src in src_root.rglob("*"):
        try:
            if not src.is_file():
                continue
            if src.name == _PAYLOAD_MANIFEST and src.parent == src_root:
                continue          # 源目录里的旧清单不参与释放，否则会和目标清单互相覆盖
            rel = src.relative_to(src_root)
            dst = dst_bin / rel
            sst = src.stat()
            if dst.is_file():
                dstt = dst.stat()
                if dstt.st_size == sst.st_size:
                    try:
                        # 同尺寸也必须比内容：Rust 重编后的 victory.exe 很可能
                        # 体积完全不变，mtime/size 快路径会把关键输入修复跳过。
                        if filecmp.cmp(long_path(src), long_path(dst), shallow=False):
                            try:
                                os.utime(long_path(dst), (sst.st_atime, sst.st_mtime))
                            except Exception:
                                pass
                            res["skipped"] += 1
                            continue
                    except Exception:
                        pass
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.is_file():
                bak = dst.with_name(dst.name + ".bak-" + time.strftime("%Y%m%d_%H%M%S"))
                try:
                    dst.replace(bak)
                except Exception:
                    pass
            shutil.copy2(long_path(src), long_path(dst))
            res["copied"] += 1
        except Exception as e:
            try:
                res["failed"].append((str(src.relative_to(src_root)), str(e)))
            except Exception:
                res["failed"].append((str(src), str(e)))
    try:
        if stamp:
            entries = []
            for src in src_root.rglob("*"):
                try:
                    if src.is_file() and not (src.name == _PAYLOAD_MANIFEST
                                              and src.parent == src_root):
                        entries.append({"p": str(src.relative_to(src_root)),
                                        "s": int(src.stat().st_size),
                                        "h": _payload_file_hash(src)})
                except Exception:
                    continue
            save_json(dst_bin / _PAYLOAD_MANIFEST,
                      {"fp": stamp, "at": now_stamp(),
                       "count": res["copied"] + res["skipped"], "list": entries})
    except Exception:
        pass
    res["ok"] = not res["failed"] and (dst_bin / "victory.exe").is_file()
    if res["copied"]:
        LOG.write("INFO", f"已释放内置运行库 {res['copied']} 个文件 -> {dst_bin}")
    if res["failed"]:
        LOG.write("ERR", "释放内置运行库失败：" + "；".join(f"{k}:{v}" for k, v in res["failed"]))
    return res


# 启动日志诊断

_EXIT_HELP = {
    0: ("正常退出", ""),
    1: ("通用错误", "按顺序查：victory.toml 能否解析 → game_dir 是否等于 exe 所在层 → "
                   "D3D12Core 次版本是否匹配 → 是否开了 relay/实验性能 → 日志尾部的 "
                   "error/unsupported。下面“逐项体检”会直接指出中的哪一项。"),
    2: ("找不到文件", "配置或游戏文件路径不对（victory.toml / game_dir）"),
    3: ("找不到路径", "路径不存在/盘符掉线/中文路径拿不到 8.3 短路径/TOML 指向空目录；"
                     "不是“缺运行库”，重装 VC++ 没用"),
    5: ("拒绝访问", "文件被占用、目录只读、安全软件拦截、data.rpf 不可写，或会话硬链接"
                   "跨卷失败；先看“逐项体检”的文件锁/可写项"),
    0xC0000005: ("访问冲突", "先按稳定档重试：relay=0、关闭 dlssg_sm86；仍崩就导出诊断包看异常栈/模块"),
    0xC0000135: ("缺少 DLL", "缺 vcruntime140 / msvcp140 或 D3D12Core.dll"),
    0xC0000142: ("DLL 初始化失败", "DLL 位数不匹配或被拦截"),
    0xC0000409: ("Windows fail-fast / 栈缓冲区异常（STATUS_STACK_BUFFER_OVERRUN）",
                  "这不是一个可以只靠日志关键词定性的“着色器根因”。先导出诊断包："
                  "看 faulting module、异常栈、当时的 fg_mode/relay/console 和 MFG 状态；"
                  "常见来源是引擎 abort、MFGUnlocker/Streamline 注入、dlssg_sm86/winmm 代理、"
                  "驱动 fail-fast。启动器会自动关闭内部 MFG/FSR3、保留外部 LSFG，并隔离旧缓存后重试一次。"),
    0xC000001D: ("非法指令", "CPU 不支持该指令集，或二进制损坏"),
    0x80000003: ("断点异常", "按顺序查：四件套 DLL → appdata0.rpf/RPF 完整性 → 半空档案 → "
                             "未实现接口；缺包时换参数/换控制台都不会好"),
    0xE0434352: (".NET 异常", "系统组件异常"),
}

_LOG_RULES = (
    ("fail_fast", ("0xc0000409", "stack buffer overrun", "stack overflow",
                   "fail-fast", "fail fast", "buffer overrun")),
    ("d3d12", ("createpipeline", "e_invalidarg", "d3d12core", "agility",
               "d3d12sdk", "dxgi_error", "device creation", "create device")),
    ("device_removed", ("device removed", "device_reset", "device hung", "dxgi_error_device")),
    # 不再收 "oom" 这种三字母子串——日志里的 "room"（texture queue's room）
    # 会命中它，把一次 30 fps 的正常运行判成显存不足。"gpu"/"amd"/"nvidia" 同理，
    # 它们命中的是 victory_gpu:: 这类模块前缀，不是故障。
    ("oom", ("out of memory", "e_outofmemory", "insufficient memory",
             "out of video memory", "failed to allocate")),
    ("xuser", ("xuser", "profile", "player profile", "xbox user", "signin")),
    ("import", ("unimplemented", "not supported", "missing import", "stub")),
    ("shader", ("shader", "pipeline state", "ps_cache", "pso")),
    ("gpu", ("adapter", "vulkan", "nvapi", "dxgi_error_unsupported",
             "no capable adapter", "feature level")),
    ("file", ("no such file", "not found", "os error 2", "cannot find")),
)


def _image_breakpoint_advice(diag: dict) -> str:
    """按真实模块/RVA 生成建议，别再对每个断点都说“已修正输出”。"""
    d = diag if isinstance(diag, dict) else {}
    mod = str(d.get("image_module") or "victory-image")
    rva = str(d.get("image_offset") or "").strip()
    path = str(d.get("image_module_path") or "").strip()
    where = f"{path}+{rva}" if path and rva else (
        f"{mod}+{rva}" if rva else (path or mod))
    return (f"崩溃点是 {where} 的 int3，不是缺 DLL；启动器会按日志里的"
            "真实模块路径备份并移走对应的 victory-image 映像缓存，重试时"
            "重新生成。仍复现就导出本次 victory_*.log、image_modules.json "
            "和诊断包，按模块+偏移定位；不要再换分辨率或补 DLL。")


def parse_victory_log(path, max_bytes: int = 262144) -> dict:
    """读移植层日志尾部的关键信息，并给出实际原因分类。

    只按 UTF-8 整文件读；victory 在部分机器上写 UTF-16 或 GBK，
    结果整段乱码、被判成“没有崩溃栈”，于是一次次无效重试。
    """
    out = {"ok": False, "text": "", "tail": "", "exit_category": "", "title": "",
           "advice": "", "excerpt": "", "size": 0, "exception": "",
           "exception_code": "", "frames": "", "crash_module": "",
           "crash_offset": "", "image_module": "", "image_module_path": "",
           "image_module_paths": [], "image_offset": "",
           "image_breakpoint_unhandled": False,
           "missing_dlls": [],
           "missing_dll_classes": {},
           "image_breakpoint": False, "image_xmem_reserve": False,
           "image_stale_module": False}
    try:
        p = Path(path)
        if not p.is_file():
            return out
        size = p.stat().st_size
        out["size"] = size
        with open(long_path(p), "rb") as f:
            # 崩溃栈在文件尾部，但 “image mapped ... path=...” 在启动头部。
            # 只读尾部会丢掉真实缓存路径，V2.4.4 之前正因此一直清错目录。
            # 头部最多读 1 MiB，尾部按 max_bytes；中间不读，避免大日志卡 UI。
            head = f.read(min(size, 1048576)) if size > max_bytes else b""
            if size > max_bytes:
                f.seek(size - max_bytes)
            raw_tail = f.read()
        text = _decode_bytes(raw_tail)
        head_text = _decode_bytes(head) if head else ""
        out["ok"] = True
        text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)
        head_text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", head_text)
        out["text"] = text
        lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
        out["tail"] = "\n".join(lines[-12:])
        # 实际原因匹配只看非 INFO 行。victory 的 INFO 行里满地都是
        # "victory_gpu::"、"shaders from the cache"、"the texture queue's room"，
        # 用整篇文本做子串匹配，会把一次干净退出判成 oom（room 里含 oom）。
        # 现场 3796 行日志没有一条 ERROR，却被报"显存或内存不足"。
        non_info = "\n".join(ln for ln in lines if " INFO " not in ln)
        low = non_info.lower()
        first = ""
        # 包不完整优先级最高。日志里已经有 first-chance exception 时
        # 旧逻辑会归成 crash，掩盖 “missing dlls / package is incomplete”。
        # missing dlls 不等于“游戏包缺文件”——USER32/IMM32/d3d9/d3d11
        # 是系统导入，补游戏包永远修不好，必须单独分类。
        # 先按文件名分类，再决定是不是 package。旧逻辑只要日志里出现
        # “package is incomplete” 就无条件判 package，连 USER32/icuuc 这种
        # 系统/运行库名字也算成游戏包缺文件，现场因此把完整包误报成缺 DLL。
        dll_hit = next((ln for ln in lines if "missing dll" in ln.lower()), "")
        dll_names = [x.lower() for x in re.findall(
            r"[A-Za-z0-9_.-]+\.dll", dll_hit, re.I)]
        dll_classes = classify_missing_dlls(dll_names)
        sys_hit = dll_classes["system"]
        pkg_hit = dll_classes["package"]
        runtime_hit = dll_classes["runtime"]
        unknown_hit = dll_classes["unknown"]
        package_phrase = ("package is incomplete" in low
                          or "copy every file of the package" in low)
        pe_arch_hit = next((ln for ln in lines if (
            "expected pe32+" in ln.lower() or "unsupported image" in ln.lower())), "")
        if pe_arch_hit:
            # Rust object 的原文不再只当“未知退出”。
            # 64 位 victory.exe 的 PeFile64 只接受 PE32+；found Pe32 说明
            # 它解析的目标 EXE 是 32 位，不是 victory.exe 自己坏了。
            out["exit_category"] = "pe_arch"
            out["title"] = "游戏主程序是 32 位（PE32），64 位 victory.exe 无法解析"
            out["advice"] = ("换 64 位 AMD64/PE32+ 的 game_scarlett_master.exe；"
                             "不要用 32 位 exe、32 位汉化壳或安装器改名顶替。"
                             "这不是 DLL 缺失，也不是显卡/D3D12 问题，重试和补运行库都没用。")
            out["excerpt"] = pe_arch_hit.strip()
        elif pkg_hit:
            # 只有名字真的命中游戏包 DLL，才允许判“包不完整”。即使日志
            # 原文写着 package is incomplete，只要名单全是系统/运行库 DLL，
            # 就不能把用户引去重下 12 个 rpf。
            if sys_hit or runtime_hit:
                out["exit_category"] = "mixed_dll"
                out["title"] = "游戏包 DLL 与系统/运行库 DLL 同时缺失"
                out["advice"] = ("先补游戏包里的 XboxBvhBuilder.dll、"
                                 "amd_fidelityfx_loader_xbox.dll、libHttpClient.GDK.dll、"
                                 "Bink2Scarlett.dll；系统 DLL 不要复制到游戏目录，"
                                 "运行库用 VC++ 2015-2022 x64 修复。")
            else:
                out["exit_category"] = "package"
                out["title"] = "游戏包不完整（缺 DLL）"
                out["advice"] = ("先补齐游戏本体目录里的 XboxBvhBuilder.dll、"
                                 "amd_fidelityfx_loader_xbox.dll、libHttpClient.GDK.dll、"
                                 "Bink2Scarlett.dll，再启动；缺包时任何参数重试都会 0x80000003。")
        elif sys_hit:
            out["exit_category"] = "system_dll"
            out["title"] = "日志把 Windows 系统 DLL 当成缺失（不是游戏包缺文件）"
            out["advice"] = ("USER32/IMM32/d3d9/d3d11/D3D12/dwmapi 等由 Windows 提供，"
                             "不要复制到游戏目录，也不要去重下 12 个 rpf。"
                             "先确认日志里的游戏目录就是本次运行的目录；"
                             "只有 exe 旁边真的少了 XboxBvhBuilder 等 4 个 DLL 才需要补包。")
        elif runtime_hit:
            out["exit_category"] = "runtime_dll"
            out["title"] = "运行库/移植层 DLL 缺失（不是游戏包缺文件）"
            out["advice"] = ("icuuc、vcruntime、D3D12Core、Streamline 等属于运行库或"
                             "移植层组件，不要复制到游戏本体目录；先在启动器里修复运行库，"
                             "或重新下载对应画质组件，再启动。")
        elif "missing dll" in low or package_phrase:
            out["exit_category"] = "dll_unknown"
            out["title"] = "日志声称缺 DLL，但没有可识别的游戏包文件名"
            out["advice"] = ("这通常不是游戏包缺文件：先跑一次包完整性复核，"
                             "只有 exe 旁的 XboxBvhBuilder.dll、"
                             "amd_fidelityfx_loader_xbox.dll、libHttpClient.GDK.dll、"
                             "Bink2Scarlett.dll 真的缺失时才补包。")
        if out["exit_category"] in ("package", "mixed_dll", "system_dll",
                                    "runtime_dll", "dll_unknown"):
            out["missing_dlls"] = dll_names
            out["missing_dll_classes"] = dll_classes
            out["excerpt"] = dll_hit.strip()
        exc_lines = [ln.strip() for ln in lines if (
            "first-chance exception" in ln.lower()
            or "unhandled exception" in ln.lower()
            or "panicked at" in ln.lower())]
        # 同一份日志可能先有 first-chance、后有 unhandled；后者才是把进程
        # 带走的致命断点。优先用它，避免拿一个已被恢复的断点做诊断。
        first = next((x for x in exc_lines if "unhandled" in x.lower()),
                     exc_lines[0] if exc_lines else "")
        out["image_breakpoint_unhandled"] = any(
            "unhandled exception" in ln.lower() and "0x80000003" in ln.lower()
            for ln in lines)
        if first:
            out["exception"] = first
            # “exception at 0x... in victory.exe: 0xC0000005”：第一个 0x 是地址，
            # 异常码在冒号后面。优先认 NTSTATUS 形态（0xC0000005 / 0xC... /
            # 0x80000003），不要把读地址 0x0000000000000010 当成异常码。
            low_first = first.lower()
            if "access violation" in low_first:
                out["exception_code"] = "0xC0000005"
            else:
                mc = re.search(r"0x(?:C[0-9A-Fa-f]{7}|8000000[0-9A-Fa-f])", first)
                if mc:
                    out["exception_code"] = mc.group(0).upper().replace("0X", "0x")
            try:
                idx = next(n for n, ln in enumerate(lines)
                           if ln.strip() == first)
            except StopIteration:
                idx = 0
            frames = []
            for ln in lines[idx + 1:]:
                if re.match(r"^\s*#\d+", ln):
                    frames.append(ln.strip())
                elif frames:
                    break
                if len(frames) >= 20:
                    break
            out["frames"] = "\n".join(frames)
            # 先抓“模块+0xRVA”。优先 #0 帧：first-chance 首行可能只写
            # “in victory.exe: 0x80000003”，也可能先写调用者；#0 才是崩溃点。
            # 没有栈帧时才退回首行。
            cm = re.search(
                r"([A-Za-z0-9_.-]+\.(?:dll|exe))[+!]0x([0-9A-Fa-f]+)",
                out["frames"] or first, re.I)
            if not cm:
                cm = re.search(
                    r"([A-Za-z0-9_.-]+\.(?:dll|exe))[+!]0x([0-9A-Fa-f]+)",
                    first, re.I)
            if cm:
                out["crash_module"] = cm.group(1)
                out["crash_offset"] = "0x" + cm.group(2).lower()
                if "victory-image" in cm.group(1).lower():
                    out["image_module"] = cm.group(1)
                    out["image_offset"] = out["crash_offset"]
            if not out["crash_module"]:
                mm = re.search(
                    r"([A-Za-z0-9_.-]+\.(?:dll|exe))\s*(?:[+!]0x[0-9A-Fa-f]+)?",
                    first + "\n" + out["frames"], re.I)
                if mm:
                    out["crash_module"] = mm.group(1)
            # victory-image 的崩溃行不一定出现在异常首行，单独从尾部找；
            # 1.8.3 旧移植层会留下 victory-image-<hash>.dll 的独立缓存。
            mi = re.search(r"victory-image-[0-9a-f]{8,16}\.dll", text, re.I)
            if mi and not out["image_module"]:
                out["image_module"] = mi.group(0)
        # 真实加载路径：日志里的 “image mapped ... path=...”。
        image_paths: list[str] = []
        scan_lines = ([ln.rstrip() for ln in head_text.splitlines() if ln.strip()]
                      + lines)
        for ln in scan_lines:
            if "image mapped" not in ln.lower() or "victory-image" not in ln.lower():
                continue
            pm = re.search(r"path=([^\r\n]+?\.dll)(?:\s|$)", ln, re.I)
            if not pm:
                continue
            raw_path = pm.group(1).strip().strip('"')
            if raw_path and raw_path not in image_paths:
                image_paths.append(raw_path)
        out["image_module_paths"] = image_paths
        if image_paths:
            base = str(out["image_module"] or "").lower()
            match = next((p for p in image_paths
                          if Path(p).name.lower() == base), "")
            out["image_module_path"] = match or image_paths[0]
        # victory-image 也可能只出现在崩溃栈/尾部而没有 first-chance
        # 首行；单独全篇收一次。V2.4.4：不同哈希名是不同组件，不能当旧模块。
        all_images = re.findall(
            r"victory-image-[0-9a-f]{8,16}\.dll",
            (head_text + "\n" + text) if head_text else text, re.I)
        if all_images and not out["image_module"]:
            out["image_module"] = all_images[0]
        # 只有“同名 DLL 出现在多个目录”才是旧副本；同一目录下 6 个不同
        # 哈希名是正常组件（现场日志已证实）。
        if image_paths:
            by_name: dict[str, set[str]] = {}
            for p in image_paths:
                try:
                    parent = str(Path(p).parent).lower()
                except Exception:
                    parent = ""
                by_name.setdefault(Path(p).name.lower(), set()).add(parent)
            out["image_stale_module"] = any(
                len(parents) > 1 for parents in by_name.values())
        else:
            out["image_stale_module"] = False
        low_all = text.lower()
        if ("xmemvirtualalloc" in low_all
                and ("fail" in low_all or "reserve" in low_all or "alloc" in low_all)):
            out["image_xmem_reserve"] = True
        if (out["exception_code"].upper() == "0X80000003"
                and (out["image_module"] or "victory-image" in low_all)):
            out["image_breakpoint"] = True
        if out["exit_category"]:
            pass
        elif first:
            out["exit_category"] = "crash"
            out["title"] = "移植层崩溃（有异常栈）"
            out["advice"] = "把下面的原文发给作者；这类问题多数是未实现接口或存档档案异常。"
        else:
            for cat, keys in _LOG_RULES:
                if any(k in low for k in keys):
                    out["exit_category"] = cat
                    break
        titles = {
            "package": "游戏包不完整（缺 DLL）",
            "pe_arch": "游戏主程序是 32 位（PE32），64 位 victory.exe 无法解析",
            "system_dll": "Windows 系统 DLL 缺失/未加载（不是游戏包缺文件）",
            "runtime_dll": "运行库/移植层 DLL 缺失（不是游戏包缺文件）",
            "mixed_dll": "系统/运行库 DLL 与游戏包 DLL 同时缺失",
            "dll_unknown": "有 DLL 没加载成功（名单无法归类）",
            "image_breakpoint": "victory-image 断点（0x80000003）",
            "image_xmem": "victory-image 地址预留失败（6.5 GB）",
            "image_stale": "检测到多份 victory-image 旧模块",
            "crash": "移植层崩溃（有异常栈）",
            "fail_fast": "Windows fail-fast / 栈缓冲区异常（不是单一“着色器”结论）",
            "d3d12": "D3D12 设备/管线创建失败",
            "device_removed": "显卡设备丢失（TDR / 驱动重置）",
            "oom": "显存或内存不足",
            "xuser": "Xbox 用户/档案初始化失败",
            "import": "碰到未实现的接口",
            "shader": "着色器/管线状态问题",
            "gpu": "显卡适配器选择异常",
            "file": "找不到文件",
        }
        advices = {
            "package": "补齐游戏本体目录缺失的 DLL；只有缺包时才会出现这个断点，换参数没用。",
            "pe_arch": "换 64 位 AMD64/PE32+ 的 game_scarlett_master.exe；"
                       "32 位 exe 不能用，重试/补 DLL/换显卡设置都不会生效。",
            "system_dll": "这些是 Windows 系统导入，不要复制到游戏目录；先确认日志目录就是本次游戏目录，再查系统文件/运行库。",
            "runtime_dll": "修复运行库/画质组件；不要把 icuuc/vcruntime/D3D12Core 复制到游戏本体目录。",
            "mixed_dll": "先修系统运行库，再补游戏包 DLL；两边都补齐再启动。",
            "dll_unknown": "把 missing dlls 原文发作者；先别反复重下游戏包。",
            "image_breakpoint": ("已按显示器比例修正输出并关闭 native_1440p；"
                                 "若仍复现，启动器会自动切 1440p 安全输出、"
                                 "关闭 DLSS/帧生成/放大链后重试一次。"),
            "image_xmem": ("关闭后台占内存的程序，把页面文件设到系统盘并重启；"
                           "启动器已降低本次输出/缩放。"),
            "image_stale": ("保留日志指向/最新的 victory-image DLL，其余移到"
                            "启动器 data_root\\repairs 备份。"),
            "crash": "先导出诊断报告；确认没有装两个启动器/两份缓存，再试一次。",
            "fail_fast": "导出 WER/CrashDumps/引擎崩溃日志；看 faulting module 与异常栈。"
                         "启动器会关闭内部 MFG/FSR3/dlssg_sm86 后重试，保留外部 LSFG；"
                         "不要只凭日志里的 shader 关键词断定是着色器问题。",
            "d3d12": "点“修复运行库”：补齐 bin\\D3D12\\D3D12Core.dll（1.610.x），"
                     "并确认 D3D12Core 与 victory.exe 位数一致。",
            "device_removed": "把显卡驱动更新到最新；关闭超频/降压；把游戏切到独显。",
            "oom": "关掉后台占用显存的程序；纹理/人群密度调低；确认不是核显在跑。",
            "xuser": "档案损坏或被清空：先备份 data，再让启动器重建默认档案。",
            "import": "换 --unimplemented zero 再试（启动器重试会自动切）。",
            "shader": "清空 cache 后重新预热；确认 game_dir 选到 exe 所在那层。",
            "gpu": "在设置里确认独显优先；双显卡机器别让启动器跑在核显上。",
            "file": "检查 victory.toml 里的路径是否存在、盘符是否挂载。",
        }
        if out["exit_category"]:
            out["title"] = titles.get(out["exit_category"], out["title"] or "移植层异常")
            out["advice"] = advices.get(out["exit_category"], out["advice"])
        if out["exception_code"].upper() == "0XC0000005":
            out["title"] = "移植层访问冲突（0xC0000005，有异常栈）"
            out["advice"] = ("日志带异常栈，说明进程读/写了无效地址；先做稳定档重试"
                             "（relay=0、关闭 dlssg_sm86）并导出诊断包；仍复现时按"
                             "crash_module/栈帧定位 DLL，不要当“缺运行库”处理。")
        # victory-image 的已知断点/地址预留失败要盖过通用 crash，
        # 但不能盖过缺包/位数这种更前置的结论。
        kind = ""
        if out["image_breakpoint"]:
            kind = "image_breakpoint"
        elif out["image_xmem_reserve"]:
            kind = "image_xmem"
        elif out["image_stale_module"]:
            kind = "image_stale"
        if kind and out["exit_category"] not in (
                "package", "mixed_dll", "pe_arch"):
            # 系统/运行库 DLL 的误报不能盖过同一份日志里明确的
            # victory-image 0x80000003；只有“真游戏包缺 DLL”和位数错误
            # 才比崩溃结论更前置。
            out["exit_category"] = kind
            out["title"] = titles.get(kind, out["title"])
            out["advice"] = advices.get(kind, out["advice"])
            if kind == "image_breakpoint":
                out["advice"] = _image_breakpoint_advice(out)
        if not out["exit_category"]:
            hits = [ln for ln in lines if re.search(
                r"(?i)(\berror\b|failed|\bfail\b|panic|assert|not supported|"
                r"exception|unsupported)", ln)]
            out["exit_category"] = "unknown"
            out["title"] = "移植层退出（日志里没有明确异常）"
            out["advice"] = "点“重试”会换控制台/relay 再试一次；仍失败就导出诊断报告。"
            out["excerpt"] = "\n".join(hits[-16:])
        else:
            i = next((n for n, ln in enumerate(lines)
                      if ln.strip() == first), None)
            if out["exit_category"] == "package":
                # 保留 “missing dlls …” 原文，再附上断点行；别被通用异常覆盖。
                hit = next((ln for ln in lines if "missing dlls" in ln.lower()), "")
                exc = lines[i].strip() if i is not None else ""
                out["excerpt"] = "\n".join(x for x in (hit.strip(), exc) if x)
            elif i is not None:
                out["excerpt"] = "\n".join(lines[i:i + 20])
            else:
                hits = [ln for ln in lines if re.search(
                    r"(?i)(\berror\b|failed|\bfail\b|panic|assert|unsupported|"
                    r"e_invalidarg|device removed|out of memory)", ln)]
                out["excerpt"] = "\n".join(hits[-16:])
    except Exception as e:
        out["advice"] = f"日志读取失败：{e}"
    return out


def _decode_bytes(raw: bytes) -> str:
    """BOM / 双字节零 / GBK 依次嗅探，尽量别把日志读成乱码。"""
    if not raw:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except Exception:
            pass
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", "replace")
    # 奇数位大量 0x00 → UTF-16LE（英文日志常见）
    sample = raw[:4096]
    zeros = sample[1::2].count(0)
    if len(sample) > 64 and zeros > len(sample) / 4:
        try:
            return raw.decode("utf-16-le", "replace")
        except Exception:
            pass
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "replace")


def classify_exit_code(code) -> dict:
    """退出码 → {raw, signed, hex, name, advice, text}。"""
    try:
        n = int(code) & 0xFFFFFFFF
    except Exception:
        return {"raw": code, "signed": 0, "hex": "0x????????", "name": "未知",
                "advice": "", "text": str(code)}
    signed = n - 0x100000000 if n >= 0x80000000 else n
    name, advice = _EXIT_HELP.get(n, ("未知退出码", ""))
    return {"raw": code, "signed": signed, "hex": "0x%08X" % n, "name": name,
            "advice": advice,
            "text": f"{signed}（0x{n:08X}，{name}）" if name else f"{signed}（0x{n:08X}）"}


def _can_rw_file(path: Path) -> bool:
    try:
        if not Path(path).is_file():
            return False
        fd = os.open(long_path(path), os.O_RDWR)
        os.close(fd)
        return True
    except Exception:
        return False


def _can_write_dir(path: Path) -> bool:
    try:
        p = Path(path)
        p.mkdir(parents=True, exist_ok=True)
        t = p / f".victory_probe_{os.getpid()}"
        t.write_text("ok", encoding="utf-8")
        t.unlink()
        return True
    except Exception:
        return False


def diagnose_launch_failure(code, game=None, root=None, diag=None, extra=None) -> dict:
    """退出码 1/3/5/0x80000003 的逐项体检。

    不再给“装 VC++/换参数”这种泛化建议：每一项都对应一个能验证的文件/配置状态，
    并把命中的硬伤放在最前面。UI 直接展示 causes，诊断包也会落盘。
    """
    n = 0
    try:
        n = int(code) & 0xFFFFFFFF
    except Exception:
        pass
    base = _EXIT_HELP.get(n, ("未知退出码", ""))[0]
    diag = diag or {}
    extra = extra or {}
    causes: list = []
    evidence: list = []

    def add(level, code_id, text, hint=""):
        causes.append({"level": level, "code": code_id, "text": text, "hint": hint})

    gd = None
    exe = None
    try:
        if game is not None and getattr(game, "dir", None):
            gd = Path(game.dir)
        if game is not None and getattr(game, "exe", None):
            exe = Path(game.exe)
    except Exception:
        pass
    root = Path(root) if root else None

    # prompt session 是键帽补丁层，也是引擎本次真实运行根。
    # 诊断必须拿 session 去比 toml，不能拿用户原始游戏根去比，否则会出现
    # “toml 指向 session，诊断说指向原始根”的假硬伤。
    session_raw = str(extra.get("session") or "").strip()
    launch_raw = str(extra.get("launch_dir") or "").strip()
    run_dir = None
    if session_raw or launch_raw:
        try:
            cand = Path(normalize_path(session_raw or launch_raw))
            run_dir = cand
        except Exception:
            run_dir = None
    compare_gd = run_dir if run_dir is not None else gd
    toml_game_dir = ""

    # 路径类（03 的核心；01/05 也会被它连带）
    if gd is not None and not gd.exists():
        add("fatal", "path_missing", f"游戏目录不存在：{gd}",
            "盘符掉线/目录被移动。重新选择 exe 所在目录。")
    if run_dir is not None:
        evidence.append(
            f"原始根：{gd or '无'}；运行 session：{run_dir}；"
            f"toml 比较对象：{compare_gd or '无'}")
    if gd is not None and exe is not None and exe.is_file() and exe.parent != gd:
        add("fatal", "exe_layer", f"exe 在 {exe.parent}，本体在 {gd}：两层目录没合并",
            "启动器会自动把 exe 放回本体根；若失败，手动把 exe 和四个 DLL 放到本体根。")
    if gd is not None:
        s = str(gd)
        if len(s) > 235:
            add("warn", "path_long", f"游戏路径过长（{len(s)} 字符）", "把游戏移到更短的路径，如 D:\\GTA6")
        if any(ord(ch) > 127 for ch in s):
            try:
                short = compat_path(s)
                if short == s:
                    add("warn", "path_8dot3",
                        "中文/空格路径没有拿到 8.3 短路径，移植层可能按窄字符读不到资源",
                        "开启 NTFS 8.3 文件名，或把游戏移到纯英文短路径。")
                else:
                    evidence.append(f"8.3 短路径：{short}")
            except Exception:
                add("warn", "path_8dot3", "中文/空格路径且短路径探测失败", "移到纯英文路径最稳。")

    # 配置类（01 的核心之一）
    toml = None
    if root is not None:
        # 旧版固定读 root/victory.toml；root 是启动器根时永远读不到
        # 游戏根/session 里的配置，反而误报“缺配置”。按真实运行层依次找。
        cands = []
        for base in (root, gd, compare_gd,
                     (exe.parent if exe is not None else None)):
            if base is None:
                continue
            p = Path(base) / "victory.toml"
            if p not in cands:
                cands.append(p)
        for p in cands:
            try:
                if p.is_file():
                    toml = p
                    break
            except Exception:
                continue
        if toml is None:
            toml = cands[0] if cands else (Path(root) / "victory.toml")
        if not toml.is_file():
            add("fatal", "toml_missing", f"缺配置文件：{toml}", "启动时会重写；若反复缺，目录不可写或被拦截。")
        else:
            try:
                text = toml.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'game_dir\s*=\s*"([^"]*)"', text)
                if m:
                    toml_game_dir = m.group(1)
                if m and compare_gd is not None:
                    def _real_norm(value):
                        try:
                            raw = normalize_path(str(value))
                            return os.path.normcase(os.path.realpath(raw)).strip("\\/")
                        except Exception:
                            return os.path.normcase(
                                normalize_path(str(value))).strip("\\/")

                    expect = _real_norm(m.group(1))
                    actual = _real_norm(str(compare_gd))
                    same = bool(expect and actual and expect == actual)
                    if not same and expect and actual:
                        try:
                            same = os.path.samefile(
                                normalize_path(m.group(1)),
                                normalize_path(str(compare_gd)))
                        except Exception:
                            same = False
                    if not same and expect and actual:
                        add("fatal", "toml_game_dir",
                            f"victory.toml 指向 {m.group(1)}，本次实际是 {compare_gd}",
                            "配置和运行目录不是同一层；本次若使用键帽 session，"
                            "toml 应指向 session，不要去改回原始游戏根。")
                    elif same:
                        evidence.append(f"toml 路径别名已解析为同一目录：{compare_gd}")
                if m and gd is not None:
                    # 原始根和 session 的差异单独记为证据，不当作硬伤。
                    try:
                        orig = normalize_path(str(gd)).lower().strip("\\/")
                        conf = normalize_path(m.group(1)).lower().strip("\\/")
                        if conf and orig and conf != orig:
                            evidence.append(
                                f"toml={conf}；原始根={orig}；"
                                f"运行根={normalize_path(str(compare_gd)).lower().strip('\\\\/') if compare_gd else '无'}")
                    except Exception:
                        pass
                if "relay" in text.lower():
                    relay = re.search(r"relay\s*=\s*(\d+)", text)
                    if relay and int(relay.group(1)) not in (0, 1):
                        add("warn", "toml_relay", f"relay={relay.group(1)} 不是 0/1", "启动器会重写。")
            except Exception as e:
                add("warn", "toml_read", f"victory.toml 读取失败：{e}", "检查文件权限/编码。")

    # 包完整性（0x80000003 的核心；01/05 也会被它连带）
    if gd is not None:
        rpfs = []
        try:
            rpfs = sorted([p for p in gd.rglob("*.rpf") if p.is_file()],
                          key=lambda p: str(p).lower())[:64]
        except Exception:
            pass
        if not rpfs:
            add("fatal", "rpf_missing", "本体目录没有任何 .rpf", "选错目录或本体没下全。")
        else:
            total, heads_ok, bad = rpf_health(rpfs)
            if not heads_ok:
                add("fatal", "rpf_head", "RPF 文件头损坏：" + "、".join(bad[:3]),
                    "重下这些 rpf；半截文件会让游戏断点/黑屏。")
            if total < RPF_MIN_BYTES:
                add("fatal", "rpf_size",
                    f"RPF 总量只有 {total / (1024 ** 3):.1f} GB，低于 {RPF_MIN_BYTES / (1024 ** 3):.0f} GB",
                    "本体没下全，换完整包。")
        cfg = gd / "MicrosoftGame.Config"
        if cfg.is_file():
            try:
                ctext = cfg.read_text(encoding="utf-8", errors="ignore").lower()
                if "appdata0.rpf" in ctext and not (gd / "appdata0.rpf").is_file():
                    add("fatal", "appdata0", "配置引用了 appdata0.rpf，但文件不存在",
                        "上游 README 记录的 0x80000003 触发点；补 appdata0.rpf 或完整档案包。")
            except Exception:
                pass
        missing = [n for n in PACKAGE_DLL_REQUIRED if not (exe.parent / n).is_file()] \
            if exe is not None else []
        if missing:
            add("fatal", "dll_missing", "exe 旁缺 DLL：" + "、".join(missing),
                "启动器会从 assets/game_dlls 自动补；补不上说明包被杀软隔离。")
        try:
            if exe is not None and exe.is_file() and not _can_rw_file(exe):
                add("warn", "exe_lock", f"{exe.name} 被占用或只读（无法以读写打开）",
                    "退出游戏/杀软扫描；只读属性去掉。")
        except Exception:
            pass

    # 移植层 exe 完整性（1440p/DLSS 的硬门槛）
    # 游戏明确拒绝“不是未修改 1.0.2.1 零售版”的 game_scarlett_master.exe。
    # 这类 exe 往往被 FPS 补丁/其他构建改过；补 DLL 不会改变校验结果，
    # 唯一可行的软件侧保底是按游戏提示改走 Series S / 1080p class + DLSS off。
    _diag_text = " ".join(str(diag.get(k) or "") for k in
                          ("excerpt", "tail", "text", "exception")).lower()
    if ("unchanged retail executable" in _diag_text
            or "not the unchanged" in _diag_text
            or ("fps patch" in _diag_text and "1080p" in _diag_text)):
        add("fatal", "exe_not_retail",
            "game_scarlett_master.exe 不是未修改的 1.0.2.1 零售版"
            "（被 FPS 补丁/其他构建改过）",
            "移植层拒绝 1440p 输出和 DLSS；按游戏要求改用 Series S / 1080p class "
            "+ DLSS off，或恢复原始零售 exe。启动器可一键切到 1080p 兼容档。")

    # D3D12（01/05 的高频底层原因）
    if exe is not None and exe.is_file():
        try:
            import d3d12_runtime as dr
            info = dr.sdk_info(exe)
            if info.get("exports"):
                d3d = dr.safe_sdk_path(exe, info.get("path"))
                cpath = d3d / "D3D12Core.dll"
                sdk = int(info.get("sdk") or 0)
                if not cpath.is_file():
                    add("fatal", "d3d_missing", f"缺 {cpath}", "启动器会按 exe 的 SDK 版本自动补。")
                else:
                    ver = dll_version(cpath)
                    cv = version_tuple(ver)[1] if ver else 0
                    if sdk and cv and sdk != cv:
                        add("fatal", "d3d_mismatch",
                            f"exe 要 D3D12 1.{sdk}.x，目录里是 {ver}",
                            "版本不匹配会 D3D12CreateDevice 失败（exit 1/5 或黑屏）；P3 会自动换。")
                    evidence.append(f"D3D12：SDK={sdk} Core={ver or '未识别'} 路径={d3d}")
        except Exception as e:
            evidence.append(f"D3D12 体检异常：{e}")

    # 权限/可写（05 的核心）
    if gd is not None:
        try:
            if not _can_write_dir(gd):
                add("fatal", "game_readonly", "游戏目录不可写（无法创建/删除探针文件）",
                    "只读盘/权限不足/受控文件夹访问；把游戏放到可写目录。")
        except Exception:
            pass
        data_rpf = gd / "data.rpf"
        if data_rpf.is_file() and not _can_rw_file(data_rpf):
            add("fatal", "data_rpf_ro", "data.rpf 不可写（键帽修补需要同卷硬链接会话）",
                "去掉只读/杀软拦截；或关掉“随游戏下发键位提示”。")
    if root is not None:
        cache_dir = runtime_cache_root(root)
        for sub, label, path in (("cache", "cache", cache_dir), ("data", "data", root / "data")):
            if not _can_write_dir(path):
                add("fatal", f"{sub}_readonly", f"{label} 目录不可写：{path}",
                    "启动器放在 Program Files/只读目录时常见；换到 D:\\ 或文档目录。")

    # 退出码专属补充
    if n == 1:
        cfgd = extra.get("cfg") or {}
        if bool(cfgd.get("experimental_perf")):
            add("warn", "relay_perf", "开着 experimental_perf（整组 FOX_ENV）",
                "实机复现过窗口 6 秒自关；先用稳定档。")
        if bool(cfgd.get("relay_lsfg")) or bool(cfgd.get("lsfg")):
            add("warn", "lsx", "开着 LSFG/外部插帧", "先关掉外部插帧；它注入失败会让标题 exit 1。")
        cat = str(diag.get("exit_category") or "")
        if cat == "pe_arch":
            add("fatal", "log_pe_arch",
                "日志明确是 unsupported image: expected PE32+, found Pe32",
                "目标游戏 EXE 是 32 位，换 64 位 game_scarlett_master.exe；"
                "重试/补 DLL/换显卡设置都不会生效。")
        if cat == "d3d12":
            add("fatal", "log_d3d12", "日志明确是 D3D12 设备/管线失败", "按 P3 精确版本修复，不要只换 610。")
        if cat == "import":
            add("warn", "log_import", "日志出现 unimplemented/not supported", "换 --unimplemented zero 分支重试。")
    elif n == 3:
        if gd is not None and not gd.exists():
            add("fatal", "exit3_dir", "退出码 3 对应目录不存在", "重新选目录；盘符掉线先确认我的电脑里能看到。")
        if extra.get("session") and not Path(str(extra["session"])).exists():
            add("fatal", "exit3_session", "键帽修补会话目录不存在", "会话在启动前被删/被杀软隔离；关闭键帽修补或重试。")
    elif n == 5:
        if exe is not None and exe.is_file() and not _can_rw_file(exe):
            add("fatal", "exit5_exe", f"退出码 5：{exe.name} 被占用/只读", "关闭占用进程（含旧启动器）、去掉只读。")
        if gd is not None and not _can_write_dir(gd):
            add("fatal", "exit5_dir", "退出码 5：游戏目录不可写", "权限/只读盘/受控文件夹访问。")
        for name in PACKAGE_DLL_REQUIRED:
            p = exe.parent / name if exe is not None else None
            if p is not None and p.is_file() and not _can_rw_file(p):
                add("fatal", "exit5_dll", f"退出码 5：{name} 被占用/只读", "杀软可能正在扫描它；加白名单或重启。")

    # victory-image 崩溃（1.8.3 旧缓存/多实例）
    if n == 0xC0000005 and diag.get("image_module"):
        add("warn", "image_module",
            f"崩溃发生在 {diag['image_module']}（victory-image 移植层模块）",
            "已自动隔离本次着色器缓存并切 relay=0 + 关闭 sm86；仍崩请结束所有旧 "
            "victory/游戏进程，再用安全模式重试。")
    if n == 0xC0000005 and diag.get("exception"):
        evidence.insert(0, "首帧异常：" + str(diag.get("exception"))[:240])

    # 日志证据（有就放最前）
    if diag.get("exception_code"):
        evidence.insert(0, f"异常码：{diag['exception_code']}")
    if diag.get("crash_module"):
        evidence.insert(0, f"崩溃模块：{diag['crash_module']}")
    if diag.get("image_module_path") and diag.get("image_offset"):
        evidence.insert(0, f"崩溃位置：{diag['image_module_path']}+{diag['image_offset']}")

    fatal = [c for c in causes if c["level"] == "fatal"]
    warn = [c for c in causes if c["level"] == "warn"]
    if fatal:
        title = f"{base}（{len(fatal)} 项硬伤）：{fatal[0]['text']}"
        advice = "；".join(c["text"] for c in fatal[:3])
    elif warn:
        title = f"{base}（{len(warn)} 项可疑）"
        advice = "；".join(c["text"] for c in warn[:3])
    else:
        title = base
        advice = _EXIT_HELP.get(n, ("", ""))[1]
    return {"code": n, "title": title, "advice": advice,
            "causes": causes, "fatal": len(fatal), "warn": len(warn),
            "evidence": "\n".join(evidence), "ok": not fatal,
            "original_game_dir": str(gd or ""),
            "launch_dir": str(run_dir or compare_gd or ""),
            "config_game_dir": toml_game_dir}


def launch_manifest(path, root, game, exe, args, env_keys, console, relay, extra=None) -> dict:
    """把本次启动的关键现场写到 logs/last_launch.json，失败时不用靠猜。"""
    info = {
        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "app_version": APP_VERSION,
        "root": str(root),
        "game_dir": str(getattr(game, "dir", "") or ""),
        "game_exe": str(getattr(game, "exe", "") or ""),
        "layer": str(exe),
        "layer_size": 0,
        "args": [str(a) for a in args],
        "console": console,
        "relay": relay,
        "cwd": str(Path(exe).parent),
        "exe_sha8": "",
        "env": {k: str(env_keys.get(k, "")) for k in
                ("VICTORY_GAME_DIR", "VICTORY_CACHE_DIR", "VICTORY_DATA_DIR",
                 "VICTORY_CONFIG", "VICTORY_RELAY", "VICTORY_LOG", "VICTORY_LOG_PATH")},
    }
    try:
        info["layer_size"] = Path(exe).stat().st_size
    except Exception:
        pass
    try:
        with open(long_path(exe), "rb") as f:
            h = hashlib.sha256()
            h.update(f.read(4 * 1024 * 1024))
        info["exe_sha8"] = h.hexdigest()[:8]
    except Exception:
        pass
    if extra:
        info.update(extra)
    try:
        save_json(Path(path), info)
    except Exception:
        pass
    return info


# 游戏目录

@dataclass
class GameInfo:
    dir: Optional[Path] = None
    exe: Optional[Path] = None
    missing: list = field(default_factory=list)
    present: list = field(default_factory=list)
    rpf_files: list = field(default_factory=list)   # 实际找到的 .rpf（可能不叫那四个名字）
    has_body: bool = False
    note: str = ""
    selected: Optional[Path] = None                 # 本次手动选择的路径（即使不完整也保留）
    # 多 exe/包不完整/未解压三个新状态，界面直接拿去显示与修复。
    exe_candidates: list = field(default_factory=list)
    missing_dll: list = field(default_factory=list)
    archives: list = field(default_factory=list)
    nested_dir: Optional[Path] = None
    exe_misplaced: bool = False
    # V1.9.8-fix：包完整性不再只看“有没有一个 .rpf”。
    rpf_bytes: int = 0
    rpf_headers_ok: bool = True
    package_size_ok: bool = True
    appdata_missing: bool = False
    package_note: str = ""

    @property
    def ready(self) -> bool:
        return (bool(self.exe) and self.has_body and self.rpf_headers_ok
                and self.package_size_ok and not self.appdata_missing)

    @property
    def rpf_count(self) -> int:
        return len(self.rpf_files)


SKIP_DIRS = {
"windows", "windowsapps", "system32", "syswow64", "winsxs", "$recycle.bin", "$winreagent",
"program files", "program files (x86)", "programdata", "appdata", "node_modules",
".git", "target", "build", "temp", "tmp", "recovery", "boot", "efi", "msocache",
"perflogs", "intel", "amd", "nvidia", "drivers", "installer", "packages", "servicing",
}

QUICK_HINTS = (
"gta6", "gta 6", "gta vi", "gtavi", "xboxgames", "launchers",
"scarlett", "leonida", "rockstar", "steamapps", "epic games",
)


def _quick_game_evidence(d: Path) -> bool:
    """快查候选必须有强证据，不能只靠目录名。

    D:\\GamePP 这类名字里带 game 的工具目录，不能因为
    game 命中就当游戏目录；至少要有精确 exe 或一个 .rpf。
    """
    try:
        entries = _entries(d, limit=1200)
        for e in entries:
            try:
                name = e.name.lower()
                if e.is_file() and (name == GAME_EXE_NAME.lower() or name.endswith(".rpf")):
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def clean_path(p: str) -> str:
    """把用户粘贴进来的路径洗干净：引号、BOM/零宽字符、file://、全角分隔符。

    中文/空格路径出问题，多数不是文件不存在，而是粘贴时混进了
    全角引号、全角反斜杠、零宽空格，或者路径里 Unicode 组合形式不一致。
    这里先统一成 Windows 能识别的形式，后面再用 resolve_existing() 做保底。
    """
    s = str(p or "")
    s = (s.replace("\ufeff", "").replace("\u200b", "").replace("\u200c", "")
          .replace("\u200d", "").replace("\u2060", ""))
    if s.lower().startswith("file://"):
        s = urllib.parse.unquote(s[7:])
    s = s.strip()
    # 成对的英文/中文引号；只剥最外层，不碰路径中间的合法字符
    for ql, qr in (('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’"), ("「", "」")):
        if len(s) >= 2 and s.startswith(ql) and s.endswith(qr):
            s = s[1:-1].strip()
    s = s.replace("＼", "\\").replace("／", "/").replace("：", ":")
    # 资源管理器复制路径时偶尔带 \t / 不换行空格
    s = s.replace("\t", "").replace("\u00a0", " ")
    try:
        s = os.path.expandvars(os.path.expanduser(s))
    except Exception:
        pass
    return s.rstrip("\\/") if len(s) > 3 else s


def _name_key(s: str) -> str:
    """文件名比较键：NFC + casefold，并去掉 Windows 会自动吞掉的尾随空格/点。"""
    s = unicodedata.normalize("NFC", str(s or ""))
    return s.rstrip(" .").casefold()


def normalize_path(p: str | Path) -> str:
    """绝对化 + NFC 规范化；保留 UNC / 盘符，不强行加 \\\\?\\ 前缀。"""
    s = clean_path(str(p))
    if not s:
        return ""
    # 已经带扩展前缀的先还原，避免 abspath 把 \\?\ 当成相对路径再拼一次
    if s.startswith("\\\\?\\UNC\\"):
        s = "\\\\" + s[8:]
    elif s.startswith("\\\\?\\"):
        s = s[4:]
    try:
        s = os.path.abspath(s)
    except Exception:
        pass
    if os.name == "nt":
        s = s.replace("/", "\\")
        # 去掉重复分隔符（但保留 UNC 开头）
        if s.startswith("\\\\"):
            s = "\\\\" + re.sub(r"\\+", r"\\", s[2:])
        else:
            s = re.sub(r"\\+", r"\\", s)
    return unicodedata.normalize("NFC", s)


def resolve_existing(p: str | Path) -> Path:
    """返回磁盘上真实存在的路径；精确路径不存在时按 NFC/大小写/尾随空格找回。

    有的用户路径是从网页/聊天里复制的，看着一样，实际某个字符是兼容区汉字
    或组合字符，Windows 认为不是同一个文件。逐级比对父目录里的真实名字，
    能把这类“看起来存在、实际打不开”的中文路径救回来。
    """
    s = normalize_path(p)
    if not s:
        return Path("")
    q = Path(s)
    try:
        if os.path.exists(long_path(q)):
            return q
    except Exception:
        pass
    # 把缺失的末尾几段拆出来，找到最近一个真实存在的父目录，再逐段匹配真实名字
    cur = q
    tail: list[str] = []
    for _ in range(8):
        parent, name = cur.parent, cur.name
        if not name or parent == cur:
            break
        tail.append(name)
        cur = parent
        try:
            if os.path.isdir(long_path(cur)):
                break
        except Exception:
            pass
    try:
        if not os.path.isdir(long_path(cur)):
            return q
        for name in reversed(tail):
            hit = None
            for e in os.scandir(long_path(cur)):
                if _name_key(e.name) == _name_key(name):
                    hit = Path(e.path)
                    break
            cur = hit if hit is not None else (cur / name)
        return cur
    except Exception:
        return q


def short_path(p: str | Path) -> str:
    """取 Windows 8.3 短路径；卷关闭 8.3 或路径不存在时返回空字符串。

    部分 Rust/第三方库仍按 ANSI/窄字符路径打开文件，中文目录会直接报
    “找不到资源”。写 victory.toml / 启动参数时优先用纯 ASCII 短路径，
    拿不到短路径再退回 Unicode 原路径，不影响正常机器。
    """
    if os.name != "nt":
        return ""
    try:
        import ctypes
        src = str(p)
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(ctypes.c_wchar_p(src), buf, 32768)
        if n and 0 < n < 32768:
            out = buf.value
            if out and out != src and all(ord(c) < 128 for c in out):
                return out
    except Exception:
        pass
    return ""


_ASCII_LINK_CACHE: dict[str, Path] = {}


def ascii_link(p: str | Path) -> Path:
    """给中文路径做一个纯 ASCII 的目录联接（junction），返回等价 ASCII 路径。

    有些卷关闭了 8.3（GetShortPathNameW 返回空），Rust/第三方层按 ANSI
    打开资源时仍然会把中文目录当成“找不到”。junction 不需要管理员权限，
    Windows 会把 ASCII 路径透明转发到真实目录，文件不需要复制一份。
    失败时返回空 Path，调用方继续用 Unicode 原路径，不因为兼容层报错。
    """
    if os.name != "nt":
        return Path("")
    try:
        q = resolve_existing(p)
        if not q:
            return Path("")
        if all(ord(c) < 128 for c in str(q)):
            return q
        target = q if q.is_dir() else q.parent
        if not target.is_dir():
            return Path("")
        key = hashlib.sha1(str(target).casefold().encode("utf-8")).hexdigest()[:16]
        cached = _ASCII_LINK_CACHE.get(key)
        if cached and cached.is_dir():
            return cached / q.name if q.is_file() else cached
        base = Path(os.environ.get("LOCALAPPDATA") or
                    (Path.home() / "AppData" / "Local")) / "Victory" / "ascii_links"
        base.mkdir(parents=True, exist_ok=True)
        link = base / key
        # 目标换位置/旧联接坏了：清掉重建，不能无限堆积。
        if link.exists() or link.is_symlink():
            try:
                same = os.path.realpath(link).casefold() == os.path.realpath(target).casefold()
            except Exception:
                same = False
            if same:
                _ASCII_LINK_CACHE[key] = link
                return link / q.name if q.is_file() else link
            try:
                subprocess.run(["cmd", "/c", "rmdir", str(link)],
                               capture_output=True, timeout=8,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception:
                return Path("")
        try:
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                               capture_output=True, timeout=12,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0 or not link.is_dir():
                return Path("")
            _ASCII_LINK_CACHE[key] = link
            return link / q.name if q.is_file() else link
        except Exception:
            return Path("")
    except Exception:
        return Path("")


def compat_path(p: str | Path) -> Path:
    """给外部程序/TOML 用的路径：优先纯 ASCII 短路径，其次 ASCII junction。"""
    q = resolve_existing(p)
    try:
        s = str(q)
        if os.name == "nt" and any(ord(c) > 127 for c in s):
            sp = short_path(q)
            if sp:
                return Path(sp)
            link = ascii_link(q)
            # ascii_link 失败时返回 Path("")，而 pathlib 的 Path("") 字符串是
            # "."，布尔值仍为 True；旧代码直接 return link 会把任意不存在的
            # 中文路径变成当前目录，F1/TOML 就会写到启动器根目录。这里只接受
            # 实际可用的绝对链接，失败必须回退原始路径。
            if link and str(link) not in ("", ".") and link.is_absolute():
                return link
    except Exception:
        pass
    return q


def is_drive_root(p: str | Path) -> bool:
    """盘符根/分区根不是游戏目录。"""
    try:
        q = Path(clean_path(str(p)))
        return bool(q.anchor) and q.parent == q
    except Exception:
        return False


def _entries(d: Path, limit: int = 20000) -> list:
    """安全列目录（大小写不敏感交给调用方），坏目录/权限不足直接返回空。"""
    out = []
    try:
        d = resolve_existing(d)
        with os.scandir(long_path(d)) as it:
            for e in it:
                out.append(e)
                if len(out) >= limit:
                    break
    except Exception:
        pass
    return out


_BAD_EXE_KEYS = (
    "unins", "setup", "crash", "launcher", "socialclub", "rockstar", "rmssdk",
    "victory", "redirect", "report", "cyberleek", "repack", "extract", "7z",
    "winrar", "install", "update", "trainer", "cheat", "benchmark", "diagnostic",
)


def _exe_has_xbox_markers(path: Path) -> bool:
    """粗读 PE 头部，找 Xbox/Scarlett 的特征 DLL 名（不解析导入表，够快够稳）。"""
    try:
        with open(long_path(path), "rb") as f:
            blob = f.read(6_000_000).lower()
        return any(m in blob for m in (
            b"d3d12_xs.dll", b"xgameruntime.dll", b"xboxbvhbuilder.dll",
            b"bink2scarlett.dll", b"scarlett",
        ))
    except Exception:
        return False


def _exe_score(path: Path, has_rpf: bool = False) -> int:
    """给候选 exe 打分；负数表示明确不是游戏本体。

    多 exe 的真实场景：目录里同时有 victory.exe、GTA6...CYBERLEEK.exe
    （自解压壳）、game_scarlett_master.exe。只按“名字里有 gta”会选错，
    所以先排除壳/安装器，再按精确名 + Xbox 特征 + 体积排序。
    """
    try:
        name = _name_key(path.name)
    except Exception:
        name = str(path.name).lower()
    arch = pe_arch(path)
    amd64 = bool(arch.get("ok") and arch.get("is64") is True
                 and int(arch.get("machine") or 0) == 0x8664)
    if name == GAME_EXE_NAME.lower():
        # 精确名也要先看位数。32 位 game_scarlett_master.exe
        # 不能再拿 1000 分压过实际的 64 位候选；保留 1 分只是为了
        # 在“目录里只有它”时仍能选中并给出确切的位数错误，而不是
        # 变成含糊的“找不到游戏主程序”。
        return 1000 if amd64 else 1
    if any(b in name for b in _BAD_EXE_KEYS):
        return -1000
    score = 0
    if "scarlett" in name:
        score += 160
    elif "gta6" in name or "gta_vi" in name or "gtavi" in name or "gta vi" in name:
        score += 140
    elif "gta" in name:
        score += 100
    elif "leonida" in name:
        score += 80
    elif "game_" in name:
        score += 60
    try:
        size = path.stat().st_size
        if size >= 100_000_000:
            score += 40
        elif size >= 20_000_000:
            score += 25
        elif size < 3_000_000:
            score -= 80
    except Exception:
        size = 0
    if has_rpf:
        score += 20
    # 头部有 Xbox 特征再抬一档；这一步只对少量候选做，不会扫整个包。
    if score > 0 and size >= 3_000_000 and _exe_has_xbox_markers(path):
        score += 120
    if score > 0 and not amd64:
        # 任何 32 位/ARM64/坏 PE 都不能靠名字、体积或 Xbox 特征压过
        # 可用的 AMD64 候选；保留 1 分用于“只有它”时给出明确诊断。
        return 1
    return score


def _scan_exes(root: Path, max_depth: int = 2, limit_dirs: int = 120) -> list:
    """广度优先找候选 exe，返回 [(score, path)]，按分数降序。"""
    out: list = []
    queue = [(root, 0)]
    seen = set()
    n = 0
    while queue and n < limit_dirs:
        cur, depth = queue.pop(0)
        n += 1
        key = str(cur).lower()
        if key in seen:
            continue
        seen.add(key)
        entries = _entries(cur, limit=8000)
        has_rpf = any(e.name.lower().endswith(".rpf")
                      for e in entries if getattr(e, "is_file", lambda: False)())
        cand = 0
        fallback = []
        for e in entries:
            try:
                if not e.is_file() or not e.name.lower().endswith(".exe"):
                    continue
                p = Path(e.path)
                sc = _exe_score(p, has_rpf)
                if sc < 0:
                    continue
                if sc == 1:
                    # 非 AMD64 的保底候选：只在本目录没有任何强候选时
                    # 取一个用于“告诉用户它为什么不能启动”，不能靠
                    # 数量把实际的 64 位主程序挤出前 6 个。
                    fallback.append((sc, p))
                    continue
                if sc > 0:
                    out.append((sc, p))
                    cand += 1
                    if cand >= 6:
                        break
            except Exception:
                continue
        if not cand and fallback:
            out.append(fallback[0])
        if any(sc >= 1000 for sc, _p in out):
            break       # 精确名已经命中，不再扫子目录
        if depth < max_depth:
            for e in entries:
                try:
                    if (e.is_dir() and not e.name.startswith(".")
                            and e.name.lower() not in SKIP_DIRS):
                        queue.append((Path(e.path), depth + 1))
                except Exception:
                    continue
    out.sort(key=lambda x: (-x[0], str(x[1]).lower()))
    return out


def _find_exe(d: Path) -> Optional[Path]:
    """找游戏 exe：精确名优先，其次 Xbox 特征/名称/体积打分。

    的“有 rpf 就认任意大 exe”已废弃；V1.9.0 用 _exe_score
    明确排除 victory.exe、CYBERLEEK 自解压壳、安装器、补丁器。
    """
    hits = _scan_exes(d, max_depth=2)
    return hits[0][1] if hits else None


def _collect_rpf(root: Path, max_depth: int = 4, max_dirs: int = 500,
                 max_files: int = 40) -> list:
    """递归找 .rpf（不依赖固定文件名），限制深度/目录数，避免在 200GB 目录里卡死。"""
    found = []
    seen = set()
    queue = [(root, 0)]
    n = 0
    deadline = time.time() + 25.0   # 单个目录最多找 25 秒，避免卡死整个 UI
    while queue and len(found) < max_files:
        if time.time() > deadline:
            break
        cur, depth = queue.pop(0)
        n += 1
        if n > max_dirs:
            break
        try:
            key = str(cur).lower()
            if key in seen:
                continue
            seen.add(key)
        except Exception:
            continue
        for e in _entries(cur, limit=30000):
            try:
                if e.is_file() and e.name.lower().endswith(".rpf"):
                    found.append(Path(e.path))
                    if len(found) >= max_files:
                        break
                elif (depth < max_depth and e.is_dir()
                      and not e.name.startswith(".")
                      and e.name.lower() not in SKIP_DIRS):
                    queue.append((Path(e.path), depth + 1))
            except Exception:
                continue
    return found


_PROBE_CACHE: dict = {}


def find_7zip() -> Optional[Path]:
    """定位 7-Zip：PATH 优先，再查常见安装位置。找不到就返回 None。"""
    try:
        exe = shutil.which("7z") or shutil.which("7za") or shutil.which("7zr")
        if exe:
            return Path(exe)
    except Exception:
        pass
    for p in (r"C:\Program Files\7-Zip\7z.exe",
              r"C:\Program Files (x86)\7-Zip\7z.exe",
              r"C:\Program Files\NanaZip\NanaZip.exe",
              r"C:\Program Files\NanaZip\NanaZipC.exe"):
        try:
            if Path(p).is_file():
                return Path(p)
        except Exception:
            continue
    return None


def detect_archives(root: Path, max_depth: int = 2, limit: int = 200) -> list:
    """找“已经下载但还没解压”的证据：7z/zip/rar 分卷、自解压壳。

    只在没有检测到完整本体时用于提示，不影响正常启动。
    """
    root = resolve_existing(root)
    out: list = []
    queue = [(root, 0)]
    seen = set()
    n = 0
    while queue and len(out) < limit and n < 80:
        cur, depth = queue.pop(0)
        n += 1
        key = str(cur).lower()
        if key in seen:
            continue
        seen.add(key)
        for e in _entries(cur, limit=12000):
            try:
                name = e.name.lower()
                if e.is_file():
                    if ARCHIVE_RE.search(name):
                        out.append(Path(e.path))
                    elif name.endswith(".exe") and "cyberleek" in name:
                        # 分卷自解压壳：不是游戏 exe，但证明“已经下好了”。
                        out.append(Path(e.path))
                elif (depth < max_depth and e.is_dir()
                      and not e.name.startswith(".") and name not in SKIP_DIRS):
                    queue.append((Path(e.path), depth + 1))
            except Exception:
                continue
    # 按名字自然排序，让 .7z.001 排在 .7z.053 前面。
    out.sort(key=lambda p: str(p).lower())
    return out


def _has_file(folder: Path, names) -> list:
    names_l = {str(n).lower() for n in names}
    found = []
    for e in _entries(folder, limit=12000):
        try:
            if e.is_file() and e.name.lower() in names_l:
                found.append(Path(e.path))
        except Exception:
            continue
    return found


def rpf_health(paths) -> tuple[int, bool, list]:
    """返回 (总字节, 头是否全部正常, 坏头文件名)。只读前 4 字节，不扫全文件。"""
    total = 0
    bad: list = []
    for p in list(paths or []):
        try:
            path = Path(p)
            total += int(path.stat().st_size)
            with open(long_path(path), "rb") as f:
                if f.read(4) != RPF_MAGIC:
                    bad.append(path.name)
        except Exception:
            bad.append(Path(p).name)
    return total, not bad, bad


def package_report(game_dir, exe=None, rpfs=None) -> dict:
    """V1.9.0 包完整性报告：缺 DLL / 缺 rpf / 是否已下载未解压 / 是否套了一层目录。

    日志实际原因就是缺 DLL：package is incomplete; copy every file of the package
    next to the executable，随后 0x80000003。启动前先查，缺了就明确告诉用户，
    不再让移植层用一个断点掩掉真实原因。
    """
    gd = resolve_existing(Path(normalize_path(game_dir))) if game_dir else Path("")
    exe_p = Path(exe) if exe else (_find_exe(gd) if gd and gd.is_dir() else None)
    dirs = [exe_p.parent] if exe_p and exe_p.parent.is_dir() else []
    # 注意：只认 exe 旁边。x64 子目录或游戏根里的同名 DLL 不会被移植层加载，
    # 必须视为“放错层”，交给 relocatable 自动复制到 exe 旁边。
    missing_dll, found_dll = [], []
    for name in PACKAGE_DLL_REQUIRED:
        hit = None
        for d in dirs:
            try:
                if any(e.name.lower() == name.lower()
                       for e in _entries(d, limit=12000)
                       if getattr(e, "is_file", lambda: False)()):
                    hit = d / name
                    break
            except Exception:
                continue
        if hit:
            found_dll.append(hit)
        else:
            missing_dll.append(name)
    optional_missing = []
    for name in PACKAGE_DLL_OPTIONAL:
        if not any(any(e.name.lower() == name.lower()
                       for e in _entries(d, limit=12000)
                       if getattr(e, "is_file", lambda: False)())
                   for d in dirs):
            optional_missing.append(name)
    # 缺的 DLL 如果只是“放错了层”（比如解压到子目录、exe 却被单独拷出来），
    # 记下真实位置，启动前可以自动复制回 exe 旁边，不用用户手动找。
    relocatable = {}
    if missing_dll and gd.is_dir():
        want = {n.lower(): n for n in missing_dll}
        queue = [(gd, 0)]
        seen = set()
        n_dir = 0
        while queue and n_dir < 60:
            cur, dep = queue.pop(0)
            n_dir += 1
            key = str(cur).lower()
            if key in seen:
                continue
            seen.add(key)
            for e in _entries(cur, limit=8000):
                try:
                    if e.is_file() and e.name.lower() in want:
                        relocatable.setdefault(want[e.name.lower()], Path(e.path))
                    elif (dep < 2 and e.is_dir() and not e.name.startswith(".")
                          and e.name.lower() not in SKIP_DIRS):
                        queue.append((Path(e.path), dep + 1))
                except Exception:
                    continue
    if rpfs is None:
        try:
            rpfs = _collect_rpf(gd, max_depth=3, max_dirs=200) if gd.is_dir() else []
        except Exception:
            rpfs = []
    has_rpf = bool(rpfs)
    rpf_names = {Path(p).name.lower() for p in rpfs}
    missing_rpf = [n for n in RPF_NAMES if n.lower() not in rpf_names]
    # 真实根优先取 exe 所在目录；没有 exe 时取第一个 rpf 所在目录，避免
    # “选到外层文件夹”时把空目录的 0 个 rpf 当成包缺失。
    game_root = Path(exe_p).parent if exe_p else (Path(rpfs[0]).parent if rpfs else gd)
    archives = []
    try:
        archives = detect_archives(gd) if gd.is_dir() else []
        parent = gd.parent
        if (archives == [] and parent and parent != parent.parent
                and parent != Path(parent.anchor)):
            archives = [p for p in detect_archives(parent) if p.parent != gd]
    except Exception:
        archives = []
    nested = None
    if gd.is_dir() and (not exe_p or not has_rpf):
        try:
            for e in _entries(gd, limit=400):
                if not e.is_dir() or e.name.startswith("."):
                    continue
                name = e.name.lower()
                if name in SKIP_DIRS:
                    continue
                sub = Path(e.path)
                subs = _entries(sub, limit=4000)
                has_exe = any(x.name.lower() == GAME_EXE_NAME.lower()
                              for x in subs if getattr(x, "is_file", lambda: False)())
                has_sub_rpf = any(x.name.lower().endswith(".rpf")
                                  for x in subs if getattr(x, "is_file", lambda: False)())
                if has_exe and has_sub_rpf:
                    nested = sub
                    break
        except Exception:
            nested = None
    ok = bool(exe_p) and has_rpf and not missing_dll and not nested
    return {
        "dir": gd,
        "game_root": game_root,
        "exe": exe_p,
        "missing_dll": missing_dll,
        "optional_missing": optional_missing,
        "found_dll": found_dll,
        "archives": archives,
        "has_archive": bool(archives),
        "has_rpf": has_rpf,
        "missing_rpf": missing_rpf,
        "nested": nested,
        "relocatable": relocatable,
        "bundled_available": [n for n in missing_dll if bundled_dll_source(n)],
        "ok": ok,
    }


def fix_relocatable_dlls(report: dict) -> dict:
    """把“放错层”的 DLL 复制到 exe 旁边；内容完全相同才跳过。"""
    rep = report or {}
    exe = rep.get("exe")
    dst = Path(exe).parent if exe else rep.get("dir")
    copied, failed = [], []
    for name, src in (rep.get("relocatable") or {}).items():
        try:
            d = Path(dst) / name
            if _same_file_content(d, Path(src)):
                continue
            _atomic_copy_file(Path(src), d)
            copied.append(name)
        except Exception as e:
            failed.append(f"{name}（{e}）")
    return {"copied": copied, "failed": failed}


def _same_file_content(a: Path, b: Path) -> bool:
    """同大小不等于同内容：损坏/半截文件可能刚好同字节数，必须再比 SHA-256。"""
    try:
        if not (a.is_file() and b.is_file()):
            return False
        if a.stat().st_size != b.stat().st_size:
            return False
        ha = sha256_file(a)
        hb = sha256_file(b)
        return bool(ha) and ha == hb
    except Exception:
        return False


def _atomic_copy_file(src: Path, dst: Path) -> None:
    """先写同目录临时文件再替换；复制失败时原文件不被截断。"""
    tmp = dst.with_name(dst.name + ".victory-dll-tmp")
    try:
        shutil.copy2(long_path(src), long_path(tmp))
        os.replace(long_path(tmp), long_path(dst))
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass


def bundled_dll_source(name: str) -> Optional[Path]:
    """启动器自带的最常见缺失 DLL（assets/game_dlls）。"""
    roots = []
    try:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
    except Exception:
        pass
    try:
        roots.append(app_dir())
    except Exception:
        pass
    for root in roots:
        for sub in (root / "assets" / "game_dlls", root / "game_dlls"):
            p = sub / str(name)
            try:
                if p.is_file() and p.stat().st_size > 1024:
                    return p
            except Exception:
                continue
    return None


def dll_looks_usable(path) -> bool:
    """DLL 不只是“存在”：必须是 x64 PE，且不能被截断成几 KB。"""
    try:
        p = Path(path)
        if not p.is_file() or p.stat().st_size < 4096:
            return False
        info = pe_info(p)
        return bool(info.get("is64")) and int(info.get("machine") or 0) == 0x8664
    except Exception:
        return False


def fix_bundled_dlls(game_dir, names=None, target_dir=None) -> dict:
    """把启动器自带的 4 个常用 DLL 补到 exe 旁边。

    V1.9.8-fix：旧版 dst 固定为 game_dir；exe 被复制回根目录、DLL 还留在
    子目录时会补错位置。target_dir 让调用方明确指定“本次实际启动的 exe 目录”。
    """
    dst = (resolve_existing(Path(normalize_path(target_dir)))
           if target_dir else
           (resolve_existing(Path(normalize_path(game_dir))) if game_dir else None))
    copied, skipped, failed = [], [], []
    if not dst or not dst.is_dir():
        return {"copied": copied, "skipped": skipped, "failed": ["目标目录不存在"],
                "ok": False, "target": str(dst or "")}
    for name in list(names or PACKAGE_DLL_REQUIRED):
        src = bundled_dll_source(name)
        if not src:
            failed.append(f"{name}（启动器未内置）")
            continue
        try:
            d = dst / name
            if dll_looks_usable(d):
                skipped.append(name)
                continue
            if d.exists():
                bak = d.with_name(d.name + f".victory_backup_{now_stamp()}")
                try:
                    shutil.copy2(long_path(d), long_path(bak))
                except Exception:
                    pass
            _atomic_copy_file(src, d)
            if dll_looks_usable(d):
                copied.append(name)
            else:
                failed.append(f"{name}（复制后仍不是有效 x64 PE）")
        except Exception as e:
            failed.append(f"{name}（{e}）")
    return {"copied": copied, "skipped": skipped, "failed": failed,
            "ok": not failed, "target": str(dst)}


def ensure_game_dlls(game_dir, exe=None, names=None, search_game=True) -> dict:
    """启动前统一入口：缺/坏的四件套自动补齐，并复核 exe 目录。

    只覆盖“缺失/明显损坏”的 DLL；已经存在且是有效 x64 PE 的同名文件不覆盖，
    避免把用户更新版本的包反向降级。备份只针对被替换的坏文件。
    """
    gd = resolve_existing(Path(normalize_path(game_dir))) if game_dir else None
    target = Path(exe).parent if exe else (gd if gd and gd.is_dir() else None)
    if not target or not target.is_dir():
        return {"ok": False, "target": str(target or ""), "copied": [], "skipped": [],
                "failed": ["目标目录不存在"], "missing": list(names or PACKAGE_DLL_REQUIRED)}
    names = list(names or PACKAGE_DLL_REQUIRED)
    copied, skipped, failed, missing = [], [], [], []
    for name in names:
        dst = target / name
        if dll_looks_usable(dst):
            skipped.append(name)
            continue
        src = bundled_dll_source(name)
        if not src and search_game and gd:
            src = _find_file_limited(gd, name, max_depth=3)
        if not src or not Path(src).is_file():
            failed.append(f"{name}（启动器未内置，游戏目录也没找到）")
            missing.append(name)
            continue
        if not dll_looks_usable(src):
            failed.append(f"{name}（源文件不是有效 x64 PE：{src}）")
            missing.append(name)
            continue
        try:
            if dst.exists():
                bak = dst.with_name(dst.name + f".victory_backup_{now_stamp()}")
                try:
                    shutil.copy2(long_path(dst), long_path(bak))
                except Exception:
                    pass
            _atomic_copy_file(Path(src), dst)
            if dll_looks_usable(dst):
                copied.append(name)
            else:
                failed.append(f"{name}（复制后校验失败）")
                missing.append(name)
        except Exception as e:
            failed.append(f"{name}（{e}）")
            missing.append(name)
    return {"ok": not failed and not missing, "target": str(target),
            "copied": copied, "skipped": skipped, "failed": failed,
            "missing": missing}


def _find_file_limited(root: Path, name: str, max_depth: int = 3,
                       max_entries: int = 8000) -> Optional[Path]:
    """在完整包里按层找文件（下载包常见 game\\x64 两层），限制总量防止卡死。"""
    key = _name_key(name)
    queue = [(Path(root), 0)]
    seen = 0
    while queue and seen < max_entries:
        d, depth = queue.pop(0)
        for e in _entries(d, limit=max_entries - seen):
            seen += 1
            try:
                if e.is_file() and _name_key(e.name) == key:
                    return Path(e.path)
                if e.is_dir() and depth < max_depth:
                    queue.append((Path(e.path), depth + 1))
            except Exception:
                continue
    return None


def copy_missing_dlls(source_dir, game_dir, names=None) -> dict:
    """从用户指定的完整包把缺失 DLL 复制到游戏目录（SHA-256 内容比对，原子替换）。"""
    src = resolve_existing(Path(normalize_path(source_dir)))
    dst = resolve_existing(Path(normalize_path(game_dir)))
    names = list(names or PACKAGE_DLL_REQUIRED)
    copied, skipped, failed = [], [], []
    if not src.is_dir() or not dst.is_dir():
        return {"copied": copied, "skipped": skipped, "failed": ["源目录或游戏目录不存在"]}
    for name in names:
        try:
            s = src / name
            if not s.is_file():
                # 允许完整包套目录（常见 game\、game\x64\ 两层）
                found = _find_file_limited(src, name, max_depth=3)
                if found is None:
                    failed.append(f"{name}（源目录也没有）")
                    continue
                s = found
            d = dst / name
            if _same_file_content(d, s):
                skipped.append(name)
                continue
            _atomic_copy_file(s, d)
            copied.append(name)
        except Exception as e:
            failed.append(f"{name}（{e}）")
    return {"copied": copied, "skipped": skipped, "failed": failed}


def copy_exe_to_game(exe, game_dir) -> dict:
    """把“下到别处”的 game_scarlett_master.exe 放回本体目录。

    V1.9.8-fix：复制 exe 后顺手补齐四件套，避免“exe 回来了、DLL 还在旧目录”
    继续 0x80000003。
    """
    src = resolve_existing(Path(normalize_path(exe)))
    dst_dir = resolve_existing(Path(normalize_path(game_dir)))
    if not src.is_file() or not dst_dir.is_dir():
        return {"ok": False, "error": "exe 或游戏目录不存在"}
    # 不要为了“把 exe 放回本体目录”反而用 32 位 exe 覆盖掉
    # 原本可用的 64 位主程序。复制前先校验源文件位数。
    if not is_amd64_pe(src):
        _a = pe_arch(src)
        return {"ok": False,
                "error": (f"源 exe 不是 64 位 AMD64/PE32+（"
                          f"{_a.get('arch') or '未知'} / "
                          f"{_a.get('pe_kind') or '未知'}）；"
                          "不能放回游戏目录，否则 victory.exe 会报 "
                          "expected PE32+, found Pe32")}
    dst = dst_dir / GAME_EXE_NAME
    copied = False
    try:
        if src.resolve() != dst.resolve():
            if not (dst.is_file() and dst.stat().st_size == src.stat().st_size):
                shutil.copy2(long_path(src), long_path(dst))
                copied = True
        dlls = ensure_game_dlls(dst_dir, dst, search_game=True)
        return {"ok": dll_looks_usable(dst) or dst.is_file(), "path": dst,
                "skipped": not copied, "dlls": dlls}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def probe_dir(p: str | Path, quick: bool = False, _depth: int = 0) -> GameInfo:
    """检查一个目录：exe 在不在、本体 rpf 齐不齐。不抛异常。

    关键修复：真实整合包的 rpf 不一定叫 levels/shaders/textures/data.rpf，
    也常在 data/、x64/、update/ 子目录里。这里按“任意 .rpf + 递归限深”判断，
    不再因为文件名对不上就误报“只有 exe，没有 rpf”。

    加结果缓存（路径 + 目录 mtime），并对“启动前快速确认”提供
    quick 模式（只扫 1 层），避免每次点启动都在 UI 线程里跑几十秒目录遍历。
    """
    info = GameInfo()
    try:
        d = resolve_existing(Path(normalize_path(p)))
        if not os.path.isdir(long_path(d)):
            info.note = "目录不存在"
            return info
        try:
            key = (str(d).lower(), int(os.stat(long_path(d)).st_mtime), bool(quick))
            hit = _PROBE_CACHE.get(key)
            if hit is not None:
                return hit
        except Exception:
            key = None
        depth = 1 if quick else 5

        hit_list = _scan_exes(d, max_depth=(1 if quick else 2),
                              limit_dirs=(40 if quick else 120))
        exe = hit_list[0][1] if hit_list else None
        info.exe_candidates = [p for _sc, p in hit_list[:6]]
        base = d
        if exe:
            info.exe = exe
            info.present.append(exe.name)
            try:
                _arch = pe_arch(exe)
                if _arch.get("ok") and not is_amd64_pe(exe):
                    info.note = (f"游戏主程序 {exe.name} 是 "
                                 f"{_arch.get('arch') or '非 AMD64'}"
                                 f" / {_arch.get('pe_kind') or '未知'}；"
                                 "64 位 victory.exe 只能启动 AMD64/PE32+，"
                                 "请在启动前换成 64 位 exe")
            except Exception:
                pass
        else:
            info.missing.append(GAME_EXE_NAME)

        # 从 exe 所在目录逐级向上（最多两层）找最近的、实际装着 rpf 的游戏根；
        # 兼容 exe 在 x64/、rpf 在 data/ 这种同级目录的整合包。
        rpfs: list = []
        if exe:
            # 从 exe 所在目录逐级向上最多三层找“实际装着 rpf 的游戏根”。
            # 不能把盘符根当游戏根：G:\ 下面有几百个游戏时，旧逻辑
            # 会把整个盘当成 game_dir，victory 就会去扫 28TB 的 G:\，
            # 既扫不完，也永远不产生缓存条目。
            cands = [exe.parent]
            p = exe.parent.parent
            for _ in range(3):
                if p == p.parent:      # 到盘根就停，别整盘扫
                    break
                if p not in cands:
                    cands.append(p)
                p = p.parent
            if base not in cands and base != Path(base.anchor):
                cands.append(base)
            root = exe.parent
            for cand in cands:
                rpfs = _collect_rpf(cand, max_depth=depth,
                                    max_dirs=(80 if quick else 900))
                if rpfs:
                    root = cand
                    break
            info.dir = root
        else:
            # 没有 exe 时，从 rpf 所在目录反推游戏根；不能返回盘符根。
            rpfs = _collect_rpf(base, max_depth=depth,
                                max_dirs=(80 if quick else 900))
            if rpfs:
                info.dir = rpfs[0].parent
            elif base != Path(base.anchor):
                info.dir = base
            else:
                info.dir = None
                info.note = "这是盘符根目录，不是游戏目录；请选到 game_scarlett_master.exe 所在的那一层"
        info.rpf_files = sorted({str(x).lower(): x for x in rpfs}.values(),
                                key=lambda x: str(x).lower())
        info.has_body = len(info.rpf_files) >= 1
        total_bytes, headers_ok, bad_heads = rpf_health(info.rpf_files)
        info.rpf_bytes = total_bytes
        info.rpf_headers_ok = headers_ok
        info.package_size_ok = total_bytes >= RPF_MIN_BYTES
        info.package_note = ""
        if not headers_ok:
            info.package_note = ("RPF 文件头不是 9FPR（可能被截断/不是 GTA6 包）："
                                 + "、".join(bad_heads[:3]))
        elif info.has_body and not info.package_size_ok:
            info.package_note = (f"RPF 总量只有 {total_bytes / (1024 ** 3):.1f} GB，"
                                 f"低于完整包下限 {RPF_MIN_BYTES / (1024 ** 3):.0f} GB；"
                                 "本体没下全")
        elif info.has_body and total_bytes < RPF_WARN_BYTES:
            info.package_note = f"RPF 总量 {total_bytes / (1024 ** 3):.1f} GB，偏小，建议核对完整包"
        # appdata0.rpf 是上游 README 记录过的 0x80000003 触发点之一：
        # MicrosoftGame.Config 明确引用但目录里没有，就不要假装包完整。
        if info.exe and info.dir:
            try:
                cfg = Path(info.dir) / "MicrosoftGame.Config"
                if cfg.is_file():
                    text = cfg.read_text(encoding="utf-8", errors="ignore")
                    if "appdata0.rpf" in text.lower():
                        app = Path(info.dir) / "appdata0.rpf"
                        if app.is_file():
                            if rpf_health([app])[1] is False:
                                info.rpf_headers_ok = False
                                info.package_note = "appdata0.rpf 文件头损坏"
                        else:
                            info.appdata_missing = True
                            info.package_note = ("MicrosoftGame.Config 引用了 "
                                                 "appdata0.rpf，但目录里没有；"
                                                 "这是 0x80000003 的已知触发点")
            except Exception:
                pass
        # exe 和本体分层：双击启动器时用户常把 exe 单独拷到桌面/下载目录，
        # 或把 exe 放进 x64 子目录。记录真实关系，启动前自动放回本体根。
        if info.exe and info.dir:
            try:
                if Path(info.exe).parent.resolve() != Path(info.dir).resolve():
                    info.exe_misplaced = True
            except Exception:
                info.exe_misplaced = str(info.exe.parent).lower() != str(info.dir).lower()
        # 选中的是本体目录、exe 在上一层/上两层：允许反查，不要求用户再选一次。
        if not info.exe and rpfs and os.name == "nt":
            for up in (Path(d).parent, Path(d).parent.parent, Path(d).parent.parent.parent):
                try:
                    if up == up.parent or not up.is_dir():
                        continue
                    hits = _scan_exes(up, max_depth=1, limit_dirs=30)
                    if hits:
                        info.exe = hits[0][1]
                        info.present.append(info.exe.name)
                        info.exe_misplaced = True
                        break
                except Exception:
                    continue

        want = {n.lower() for n in RPF_NAMES}
        for name in RPF_NAMES:
            if any(x.name.lower() == name for x in rpfs):
                info.present.append(name)
            else:
                info.missing.append(name)
        # present 里塞实际文件名，界面可以显示真实名字
        for x in info.rpf_files[:16]:
            if x.name not in info.present:
                info.present.append(x.name)

        count = len(info.rpf_files)
        # 包完整性只在“exe + 本体”已找到时查 DLL；还没有本体时先不折腾。
        if info.exe and info.has_body:
            check_dirs = [info.exe.parent]
            for dll in PACKAGE_DLL_REQUIRED:
                hit = False
                for cd in check_dirs:
                    try:
                        if any(e.name.lower() == dll.lower()
                               for e in _entries(cd, limit=12000)
                               if getattr(e, "is_file", lambda: False)()):
                            hit = True
                            break
                    except Exception:
                        continue
                if not hit:
                    info.missing_dll.append(dll)
        if not (info.exe and info.ready):
            try:
                # 没找到本体时，同目录/父目录的 .7z.053 / CYBERLEEK.exe 就是
                # “已经下好、只是没解压”的证据；有本体时不提示。
                info.archives = detect_archives(d)
                parent = d.parent
                if (not info.archives and parent and parent != parent.parent
                        and parent != Path(parent.anchor)):
                    info.archives = detect_archives(parent)
            except Exception:
                info.archives = []
            try:
                for e in _entries(d, limit=400):
                    if not e.is_dir() or e.name.startswith("."):
                        continue
                    sub = Path(e.path)
                    subs = _entries(sub, limit=4000)
                    has_sub_exe = any(x.name.lower() == GAME_EXE_NAME.lower()
                                      for x in subs
                                      if getattr(x, "is_file", lambda: False)())
                    has_sub_rpf = any(x.name.lower().endswith(".rpf")
                                      for x in subs
                                      if getattr(x, "is_file", lambda: False)())
                    # 外层已有 exe、子目录只有本体，也算“套了一层”：
                    # 启动前会把外层 exe 放回这个本体目录。
                    if has_sub_rpf and (has_sub_exe or info.exe):
                        info.nested_dir = sub
                        break
            except Exception:
                info.nested_dir = None
        # 父子目录自动下钻——用户选到外层文件夹（例如“GTA6/”里还有
        # “GTA6/game/”才是实际游戏根）不再只给一句提示，而是直接把本体接管
        # 过来；exe 与本体分层的情况仍保留外层 exe，启动前由 copy_exe_to_game
        # 放回实际游戏根。
        if info.nested_dir and not info.ready and _depth < 2:
            try:
                child = probe_dir(info.nested_dir, quick=quick, _depth=_depth + 1)
                if child.has_body:
                    parent_exe = info.exe
                    for attr in ("rpf_files", "has_body", "rpf_bytes",
                                 "rpf_headers_ok", "package_size_ok",
                                 "appdata_missing", "package_note"):
                        setattr(info, attr, getattr(child, attr))
                    info.dir = child.dir
                    info.exe = parent_exe or child.exe
                    if parent_exe and child.dir:
                        try:
                            info.exe_misplaced = (Path(parent_exe).parent.resolve()
                                                  != Path(child.dir).resolve())
                        except Exception:
                            info.exe_misplaced = True
                    elif child.exe:
                        info.exe_misplaced = bool(child.exe_misplaced)
                    info.nested_dir = child.nested_dir or child.dir
                    # 重新核对四件套：exe 外层、DLL 可能也在外层。
                    info.missing_dll = []
                    if info.exe:
                        for dll in PACKAGE_DLL_REQUIRED:
                            try:
                                if not any(e.name.lower() == dll.lower()
                                           for e in _entries(Path(info.exe).parent,
                                                             limit=12000)
                                           if getattr(e, "is_file", lambda: False)()):
                                    info.missing_dll.append(dll)
                            except Exception:
                                info.missing_dll.append(dll)
                    info.package_note = ("已自动下钻到 " + str(info.dir) +
                                         ("；" + info.package_note
                                          if info.package_note else ""))
                    info.note = info.package_note
            except Exception:
                pass
        if info.exe and info.has_body:
            if getattr(info, "package_note", ""):
                info.note = info.package_note
            elif info.exe_misplaced:
                info.note = (f"游戏 exe 不在本体目录：exe 在 {info.exe.parent}，"
                             f"本体在 {info.dir}；启动前会自动把 exe 放回本体根。")
            elif info.missing_dll:
                info.note = ("游戏本体 + exe 都在，但包不完整，缺 "
                             + "、".join(info.missing_dll)
                             + "（启动会 0x80000003 断点）")
            elif info.nested_dir:
                info.note = f"选中的目录套了一层，真正的游戏根是：{info.nested_dir}"
            elif info.archives:
                info.note = f"检测到 {len(info.archives)} 个分卷/压缩包，但当前目录没有完整本体"
            else:
                info.note = f"游戏本体 + exe 齐了（{count} 个 rpf）"
        elif info.exe:
            info.note = "只有 exe、没有 .rpf：要么本体没下全，要么 rpf 在更深的子目录；这不是完整游戏目录"
        elif info.has_body:
            info.note = f"只有本体（{count} 个 rpf），缺 {GAME_EXE_NAME}"
        else:
            info.note = "既没有游戏 exe，也没有 .rpf；这不是游戏目录"
        if key:
            if len(_PROBE_CACHE) > 24:
                _PROBE_CACHE.clear()
            _PROBE_CACHE[key] = info
    except Exception as e:
        info.note = f"检查失败：{e}"
        LOG.write("WARN", f"probe_dir {p}: {e}")
    return info


def drives(include_slow: bool = False) -> list[Path]:
    out = []
    if os.name != "nt":
        return [Path.home()]
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                letter = chr(65 + i)
                root = Path(f"{letter}:\\")
                try:
                    if root.exists():
                        if not include_slow and _drive_type(root) not in (3, 6):
                            continue
                        out.append(root)
                except Exception:
                    pass
    except Exception:
        for letter in "CDEFGH":
            p = Path(f"{letter}:\\")
            if p.exists():
                out.append(p)
    return out


def quick_candidates() -> Iterable[Path]:
    for d in drives():
        for hint in QUICK_HINTS:
            for pattern in (f"{hint}", f"*{hint}*"):
                try:
                    if "*" in pattern:
                        for sub in d.glob(pattern):
                            if sub.is_dir() and _quick_game_evidence(sub):
                                yield sub
                    else:
                        p = d / hint
                        if p.is_dir() and _quick_game_evidence(p):
                            yield p
                except Exception:
                    continue


def _drive_big_enough(d: Path, min_gb: float = 20.0) -> bool:
    """容量太小的盘（U 盘/虚拟盘）不扫；20GB 以下基本装不下本体。"""
    try:
        import shutil as _sh
        return _sh.disk_usage(str(d)).total / (1024 ** 3) >= min_gb
    except Exception:
        return True


def scan_for_game(max_depth: int = 11, budget_sec: float = 300.0,
                  progress: Optional[Callable[[str], None]] = None,
                  cancel: Optional[threading.Event] = None) -> Optional[Path]:
    """所有盘同时扫（每盘一条线程），最多 11 层；只跳过 20GB 以下的盘。

    命中条件不再只看根目录：目录里有 exe 或任意 .rpf 就 probe 一次。
    找到“exe + 至少一个 rpf”才算完成；只有 exe 的目录先记下来继续找，
    避免像以前那样一看到 exe 就停下、把旁边的本体误判成缺失。
    """
    t0 = time.time()
    found: list[Path] = []
    best_exe: list[Path] = []
    stop = threading.Event()
    seen_global = set()
    seen_lock = threading.Lock()
    counter = {"n": 0}

    targets = []
    for d in drives():
        if not _drive_big_enough(d):
            if progress:
                progress(f"跳过（容量不足 20 GB）：{d}")
            continue
        targets.append(d)
    if not targets:
        return None

    def work(d: Path):
        q: queue.Queue = queue.Queue()
        q.put((d, 0))
        seen_local = set()
        while not q.empty():
            if stop.is_set() or (cancel is not None and cancel.is_set()):
                return
            if time.time() - t0 > budget_sec:
                return
            try:
                cur, depth = q.get_nowait()
            except queue.Empty:
                return
            key = str(cur).lower()
            if key in seen_local:
                continue
            seen_local.add(key)
            if progress:
                with seen_lock:
                    counter["n"] += 1
                    n = counter["n"]
                if n % 600 == 0:
                    progress(f"正在扫盘（{len(targets)} 块盘并行，第 {n} 个目录）：{cur}")
            try:
                names = {e.name.lower(): e.name for e in _entries(cur, limit=30000)}
            except Exception:
                continue
            exe_here = GAME_EXE_NAME.lower() in names
            rpf_here = any(n.endswith(".rpf") for n in names)
            if exe_here or rpf_here:
                info = probe_dir(cur)
                if info.ready:
                    with seen_lock:
                        if not found:
                            found.append(info.dir or cur)
                            stop.set()
                    return
                if info.exe:
                    with seen_lock:
                        # 扫盘阶段只接受精确游戏 exe；只有 rpf 目录里的
                        # 任意 fallback exe 不配被当成“候选游戏目录”。
                        if (not best_exe and info.exe.name.lower() == GAME_EXE_NAME.lower()):
                            best_exe.append(info.dir or cur)
            if depth >= max_depth:
                continue
            for n in list(names.values()):
                if n.lower() in SKIP_DIRS or n.startswith("."):
                    continue
                sub = cur / n
                try:
                    if sub.is_dir() and not sub.is_symlink():
                        q.put((sub, depth + 1))
                except Exception:
                    continue

    threads = [threading.Thread(target=work, args=(d,), daemon=True) for d in targets]
    for t in threads:
        t.start()
    for t in threads:
        while t.is_alive():
            t.join(0.25)
            if time.time() - t0 > budget_sec + 3:
                stop.set()
                break
    if found:
        return found[0]
    if best_exe:
        return best_exe[0]
    if progress:
        progress("扫盘结束：这块范围内没找到")
    return None


class Locator:
    """游戏目录定位：配置 → 环境变量 → 上次 → 快查 → 扫盘。"""

    def __init__(self, cfg: dict, log: Callable[[str], None]):
        self.cfg = cfg
        self.log = log
        self.cancel = threading.Event()
        self.last_scan_note = ""

    def candidates(self, selected: Optional[str] = None) -> list[Path]:
        out: list[Path] = []
        if selected:
            sp = resolve_existing(Path(normalize_path(selected)))
            if sp:
                out.append(sp)
        # 启动器 exe 放进游戏目录时，便携根目录本身就是最可靠候选。
        # 只加目录存在且 probe 出完整游戏的，避免把启动器自己的 bin 误当游戏。
        try:
            portable = resolve_existing(portable_root())
            if (portable and os.path.isdir(long_path(portable))
                    and probe_dir(portable).ready
                    and all(str(portable).casefold() != str(x).casefold() for x in out)):
                out.append(portable)
        except Exception:
            pass
        for raw in (self.cfg.get("game_dir", ""), os.environ.get("VICTORY_GAME_DIR", "")):
            if raw:
                p = resolve_existing(Path(normalize_path(raw)))
                if all(str(p).casefold() != str(x).casefold() for x in out):
                    out.append(p)
        for p in quick_candidates():
            if all(str(p).casefold() != str(x).casefold() for x in out):
                out.append(p)
        return out

    def locate(self, deep: bool = False, selected: Optional[str] = None) -> GameInfo:
        """定位游戏目录；selected 是用户本次手动选择的路径，优先级最高。

        手动选择必须只认本次路径，不能被旧的 cfg["game_dir"]
        （例如 D:\\GamePP）覆盖；即使该目录不完整，也返回该目录的缺项信息。
        """
        if selected:
            try:
                sp = resolve_existing(Path(normalize_path(selected)))
                if os.path.isdir(long_path(sp)):
                    info = replace(probe_dir(sp))
                    info.selected = sp
                    # 只有完整游戏才写回配置；不完整的手动选择只用于本次显示/提示，
                    # 不能把用户原来能用的目录覆盖成半成品。
                    if info.dir and info.ready:
                        self.cfg["game_dir"] = str(info.dir)
                    return info
                else:
                    info = GameInfo()
                    info.selected = sp
                    info.note = "手动选择的目录不存在或无法访问"
                    return info
            except Exception as e:
                info = GameInfo()
                info.note = f"手动选择的目录检查失败：{e}"
                return info

        best: Optional[GameInfo] = None
        for p in self.candidates():
            try:
                p = resolve_existing(p)
                if os.path.isdir(long_path(p)):
                    info = probe_dir(p)
                    if info.ready:
                        self.cfg["game_dir"] = str(info.dir)
                        return info
                    if info.exe and best is None:
                        best = info
            except Exception:
                continue
        if best is not None and not deep:
            # 只返回候选项给界面显示，不把“只有 exe”的目录写进 cfg；
            # 这样下一次自动检测/手动选择不会继续被错误目录锁住。
            return best
        if deep:
            self.log("开始深度扫盘（所有盘并行、最多 11 层，跳过小于 20 GB 的盘）…")
            found = scan_for_game(max_depth=11, budget_sec=300.0, progress=self.log,
                                  cancel=self.cancel)
            if found:
                info = probe_dir(found)
                self.cfg["game_dir"] = str(info.dir)
                return info
            self.log("扫盘结束，没找到。请手动选目录。")
        if best is not None:
            return best
        # 旧版可能已经把 D:\GamePP 这类“只有 exe、没有 rpf”的错误目录
        # 写进了 cfg。自动检测找不到完整游戏时把它清掉，避免下次仍从旧目录起步；
        # 手动选择不完整目录走上面的 selected 分支，不会走到这里覆盖用户选择。
        try:
            raw = str(self.cfg.get("game_dir") or "").strip()
            if raw:
                old = resolve_existing(Path(normalize_path(raw)))
                if old and not probe_dir(old).ready:
                    self.cfg["game_dir"] = ""
                    self.log(f"已清除无效的旧游戏目录：{old}")
        except Exception:
            pass
        return GameInfo(note="未找到游戏目录")


# victory.toml

def write_toml(root: Path, game_dir: Path, data_root: Optional[Path] = None,
               fallback_dir: Optional[Path] = None, log=None) -> Path:
    """按 fork 的格式写 victory.toml（路径用转义反斜杠，UTF-8 无 BOM）。
    data_root 可以指向旧便携目录，保证换 exe 位置后仍读写原来的存档。

    写失败不再静默返回一个不存在的路径 —— 那会让 victory 以
    “找不到文件”退出，用户只看到 exit 2/1，完全不知道为什么。
    写之前先验证 game_dir 是绝对路径且真实存在；session 被清掉时
    可用 fallback_dir 回退，但必须留下日志，不能写半截/指向不存在目录的 toml。
    """
    root = Path(normalize_path(root))
    try:
        raw_game = Path(normalize_path(str(game_dir)))
    except Exception as e:
        raise RuntimeError(f"game_dir 非法：{game_dir!r}：{e}")
    if not raw_game.is_absolute():
        raise RuntimeError(f"game_dir 不是绝对路径：{raw_game}")
    if not raw_game.exists():
        fb = None
        if fallback_dir:
            try:
                fb = Path(normalize_path(str(fallback_dir)))
            except Exception:
                fb = None
        if fb is not None and fb.is_absolute() and fb.exists():
            if log:
                try:
                    log(f"启动会话目录不存在，TOML 回退到原始根：{raw_game} → {fb}", "warn")
                except Exception:
                    pass
            raw_game = fb
        else:
            raise RuntimeError(f"game_dir 不存在，且没有可用回退目录：{raw_game}")
    # 外部 Rust 层打开中文路径偶尔会失败：能在 Windows 取到 8.3 短路径时，
    # TOML 里写纯 ASCII 短路径；卷关闭 8.3 时再建 ASCII junction，
    # 都失败才写原始 Unicode 路径（Python/Tk 侧仍用原路径）。
    game_dir = compat_path(raw_game)
    if not Path(game_dir).exists():
        raise RuntimeError(f"compat_path 后的 game_dir 不存在：{game_dir}")
    toml_path = root / "victory.toml"
    data_raw = Path(data_root or root) / "data"
    cache_raw = runtime_cache_root(root)
    # 先把目录建出来，再换 ASCII junction；目录不存在时取不到短路径/联接，
    # 写进 TOML 的中文 cache/data 仍可能被 Rust 层打不开。
    for d in (data_raw, cache_raw):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
    data_dir = compat_path(data_raw)
    cache_dir = compat_path(cache_raw)
    def esc(p: Path) -> str:
        return str(p).replace("\\", "\\\\").replace('"', '\\"')
    text = (
        "# 由图形启动器自动生成，改 launcher_py/config.json 后重新启动即可覆盖\n"
        "[paths]\n"
        f'game_dir = "{esc(game_dir)}"\n'
        f'cache_dir = "{esc(cache_dir)}"\n'
        f'data_dir = "{esc(data_dir)}"\n'
        "test_titles = []\n"
    )
    toml_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = toml_path.with_suffix(".toml.tmp")
    with open(long_path(tmp), "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(long_path(tmp), long_path(toml_path))
    if not toml_path.is_file():
        raise RuntimeError(f"victory.toml 写入后不存在：{toml_path}")
    if not toml_file_ok(toml_path):
        raise RuntimeError(f"victory.toml 写入后无法解析：{toml_path}")
    return toml_path


# 网络

def friendly_net_error(err: object) -> str:
    """把底层网络异常稳定下来成不含 URL/域名/EOF/TLS 原文的中文原因。

    状态灯、对话框和日志都只展示这句话；原始异常只留在内存里供重试
    判断，不写进用户可见文案。
    """
    if isinstance(err, urllib.error.HTTPError):
        if err.code in (401, 403):
            return "下载源拒绝了请求"
        if err.code == 429:
            return "下载源限流，请稍后再试"
        if err.code == 501:
            return "下载源未就绪"
        if 500 <= int(err.code or 0) < 600:
            return "下载源暂时不可用"
        return f"下载源返回 HTTP {err.code}"
    text = str(err or "").lower()
    if any(k in text for k in ("timed out", "timeout", "超时")):
        return "连接超时"
    if any(k in text for k in ("eof", "connection reset", "connection aborted",
                              "remote end closed", "ssl", "tls", "certificate")):
        return "连接被中断"
    if any(k in text for k in ("name or service not known", "getaddrinfo",
                              "nodename nor servname", "域名解析")):
        return "域名解析失败"
    if any(k in text for k in ("connection refused", "actively refused",
                              "拒绝")):
        return "连接被拒绝"
    if any(k in text for k in ("network is unreachable", "no route to host")):
        return "网络不可达，请检查代理/防火墙"
    return "网络请求失败"


class Http:
    """带重试、超时、Range 的最小 HTTP 客户端（标准库实现）。"""

    POOL_IDLE_SECONDS = 20.0

    def __init__(self, timeout: float = 8.0,
                 extra_headers: Optional[dict] = None, use_proxy: bool = False):
        self.timeout = timeout
        self.extra_headers = dict(extra_headers or {})
        self.use_proxy = bool(use_proxy)
        self.ua = f"VictoryLauncher/{APP_VERSION} (+win)"   # 头部只能是 ASCII
        # 默认直连：系统代理没启动时，urlopen 会把所有请求送进本地端口，
        # 表现就是“明明有网，下载一直超时”。需要代理的调用方显式
        # use_proxy=True，下载器在代理失败时也会自动改直连。
        if use_proxy:
            self._opener = urllib.request.build_opener()
        else:
            self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._pool = {}
        self._pool_lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self._ssl_ctx.check_hostname = False
        self._ssl_ctx.verify_mode = ssl.CERT_NONE
        self._pool_hits = 0

    def _drop_conn(self, key: str, conn=None) -> None:
        with self._pool_lock:
            cur = self._pool.pop(key, None)
        for c in (cur, conn):
            if c is None:
                continue
            try:
                c.close()
            except Exception:
                pass

    def _session_request(self, method: str, url: str, body: Optional[bytes],
                         headers: dict, timeout: Optional[float]):
        with self._io_lock:
            return self._session_request_locked(method, url, body, headers, timeout)

    def _session_request_locked(self, method: str, url: str, body: Optional[bytes],
                                headers: dict, timeout: Optional[float]):
        """同一目标复用一条 TCP/TLS 连接，减少握手开销。"""
        self._require_http_url(url)
        p = urllib.parse.urlsplit(url)
        scheme = p.scheme.lower()
        host = p.hostname or ""
        port = p.port or (443 if scheme == "https" else 80)
        key = f"{scheme}://{host}:{port}"
        path = p.path or "/"
        if p.query:
            path += "?" + p.query
        to = max(1.0, float(timeout or self.timeout))
        with self._pool_lock:
            conn = self._pool.get(key)
        created = False
        if conn is not None and time.time() - float(
                getattr(conn, "_victory_last_used", 0.0) or 0.0) > self.POOL_IDLE_SECONDS:
            # 空闲太久的 keep-alive 已被 NAT 单方面关掉时，先换新连接，
            # 不要拿死 socket 去撞一次再重试。
            self._drop_conn(key, conn)
            conn = None
        if conn is None:
            if scheme == "https":
                conn = http.client.HTTPSConnection(host, port, timeout=to,
                                                   context=self._ssl_ctx)
            else:
                conn = http.client.HTTPConnection(host, port, timeout=to)
            created = True
        try:
            if getattr(conn, "sock", None) is not None:
                try:
                    conn.sock.settimeout(to)
                except Exception:
                    pass
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            keep = not resp.will_close
            status, reason, hdrs = resp.status, resp.reason, resp.headers
        except Exception:
            self._drop_conn(key, conn)
            raise
        if not keep:
            self._drop_conn(key, conn)
        else:
            with self._pool_lock:
                if key not in self._pool:
                    self._pool[key] = conn
                    try:
                        conn._victory_last_used = time.time()
                        self._pool_hits += 1
                    except Exception:
                        pass
                elif self._pool[key] is not conn:
                    try:
                        conn.close()
                    except Exception:
                        pass
                else:
                    # 共用成功刷新空闲计时，否则活跃连接会被 20 秒淘汰。
                    try:
                        conn._victory_last_used = time.time()
                    except Exception:
                        pass
        return status, reason, hdrs, data

    def _raise_http(self, url: str, status: int, reason: str, hdrs, data: bytes):
        from io import BytesIO
        raise urllib.error.HTTPError(url, int(status), str(reason or ""), hdrs,
                                     BytesIO(data or b""))


    @staticmethod
    def _require_http_url(url: str) -> str:
        """只允许实际的 HTTP(S) URL，避免把 Windows 路径交给 urlopen。"""
        s = str(url or "").strip()
        try:
            p = urllib.parse.urlsplit(s)
            if p.scheme.lower() not in ("http", "https") or not p.hostname:
                raise ValueError("地址必须是 http:// 或 https://，且包含主机名")
            if "\\" in s or re.match(r"^[A-Za-z]:[\\/]", s):
                raise ValueError("不能使用 Windows 本地路径作为下载地址")
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(f"下载地址无效：{e}")
        return s

    def headers(self, extra: Optional[dict] = None) -> dict:
        h = {"User-Agent": self.ua, "Accept": "application/json, application/octet-stream, */*"}
        if self.extra_headers:
            h.update({str(k): str(v) for k, v in self.extra_headers.items()})
        if extra:
            h.update(extra)
        return h

    def open(self, req: urllib.request.Request, timeout: Optional[float] = None):
        """打开 HTTP(S) 请求。

        下载镜像里有用自签证书或证书链不完整的，这里不校验证书；文件
        完整性由清单里的 SHA-256 保证。HTTP 请求不受影响。

        不要用 ssl.create_default_context()：机器上如果设置了不存在的
        SSL_CERT_FILE/SSL_CERT_DIR，加载默认 CA 会抛 FileNotFoundError。
        """
        self._require_http_url(str(req.full_url))
        ctx = None
        if str(req.full_url).lower().startswith("https://"):
            import ssl
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        if ctx is not None:
            # HTTPS 分支以前写死 ProxyHandler({})，导致
            # Http(use_proxy=True) 对 HTTPS 实际仍直连，整包回退/分段下载
            # 的代理开关形同虚设。这里按实例开关决定是否挂空代理。
            handlers = []
            if not self.use_proxy:
                handlers.append(urllib.request.ProxyHandler({}))
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
            opener = urllib.request.build_opener(*handlers)
            return opener.open(req, timeout=timeout or self.timeout)
        return self._opener.open(req, timeout=timeout or self.timeout)

    def get(self, url: str, retries: int = 3, timeout: Optional[float] = None) -> bytes:
        self._require_http_url(url)
        last = None
        for i in range(max(1, retries)):
            try:
                status, reason, hdrs, data = self._session_request(
                    "GET", url, None, self.headers(), timeout)
                if status >= 400:
                    self._raise_http(url, status, reason, hdrs, data)
                return data
            except urllib.error.HTTPError as e:
                last = e
                if e.code in (401, 403, 404, 416):
                    raise
                time.sleep(0.4 * (2 ** i))
            except Exception as e:
                last = e
                time.sleep(0.4 * (2 ** i))
        if isinstance(last, urllib.error.HTTPError):
            raise last
        raise RuntimeError(f"请求失败：{friendly_net_error(last)}")


def download(url: str, dest: Path, http: Http, expected_sha: str = "",
             expected_size: int = 0, progress: Optional[Callable[[int, int], None]] = None,
             cancel: Optional[threading.Event] = None, retries: int = 4) -> Path:
    """断点续传下载：同名 .part 文件继续，校验 sha256 后原子改名。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    attempt = 0
    last_err = None
    while attempt < retries:
        attempt += 1
        try:
            have = part.stat().st_size if part.exists() else 0
            if expected_size and have >= expected_size:
                pass
            h = http.headers()
            if have > 0:
                h["Range"] = f"bytes={have}-"
            req = urllib.request.Request(url, headers=h)
            with http.open(req, 20) as r:
                total = int(r.headers.get("Content-Length") or 0)
                if have and r.status == 200:
                    have = 0  # 下载源不支持 Range，从头来
                    mode = "wb"
                elif have and r.status == 206:
                    mode = "ab"
                else:
                    mode = "wb"
                    have = 0
                total = total + have
                with open(long_path(part), mode) as f:
                    done = have
                    while True:
                        if cancel is not None and cancel.is_set():
                            raise InterruptedError("已取消")
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, total)
            if expected_sha:
                sha = sha256_file(part)
                if sha.lower() != expected_sha.lower():
                    part.unlink(missing_ok=True)
                    raise RuntimeError(f"校验失败（sha256 不符）{dest.name}")
            os.replace(long_path(part), long_path(dest))
            return dest
        except InterruptedError:
            raise
        except Exception as e:
            last_err = e
            LOG.write("WARN", f"download {url} 第{attempt}次失败：{friendly_net_error(e)}")
            time.sleep(0.6 * attempt)
    raise RuntimeError(f"下载失败（重试 {retries} 次）：{friendly_net_error(last_err)}")


def sha256_file(path: Path, cancel: Optional[threading.Event] = None) -> str:
    h = hashlib.sha256()
    try:
        with open(long_path(path), "rb") as f:
            while True:
                if cancel is not None and cancel.is_set():
                    return ""
                b = f.read(1 << 20)
                if not b:
                    break
                h.update(b)
    except Exception:
        return ""
    return h.hexdigest()


# 更新











# 存档

def saves_root(root: Path, title: str = TITLE_IDS[0]) -> Path:
    return root / "data" / title / "saves"


def save_inventory(p: Path) -> dict:
    files, total = 0, 0
    if not p.is_dir():
        return {"files": 0, "bytes": 0, "dirs": 0, "ok": False}
    for dirpath, dirnames, filenames in os.walk(long_path(p)):
        for f in filenames:
            files += 1
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except Exception:
                pass
    return {"files": files, "bytes": total, "ok": files > 0}


def inject_save(source: Path, root: Path, title: str = TITLE_IDS[0],
                log: Callable[[str], None] = lambda s: None) -> dict:
    """把 source 里的存档注入到 data/<title>/saves，先备份旧的。"""
    src_inv = save_inventory(source)
    if not src_inv["files"]:
        raise RuntimeError(f"源存档是空的：{source}")
    # 用户选的文件夹可能含 junction/符号链接；拒绝，避免复制到别的盘或死循环。
    if os.name == "nt":
        for dirpath, _dirnames, _filenames in os.walk(long_path(source)):
            try:
                attrs = getattr(os.lstat(dirpath), "st_file_attributes", 0)
            except OSError:
                continue
            if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise RuntimeError(f"源目录含链接/重解析点，已拒绝：{dirpath}")
    target = saves_root(root, title)
    backup = None
    if target.is_dir() and save_inventory(target)["files"]:
        backup = root / "data" / "_backup" / f"{title}-{now_stamp()}"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(long_path(target), long_path(backup))
        log(f"旧存档已备份到 {backup}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(long_path(source), long_path(target), dirs_exist_ok=True)
    got = save_inventory(target)
    if got["files"] < src_inv["files"]:
        raise RuntimeError(f"注入后文件数不对：{got['files']} < {src_inv['files']}")
    return {"files": got["files"], "bytes": got["bytes"], "backup": str(backup or "")}


def zip_dir(src: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(long_path(dest), "w", zipfile.ZIP_DEFLATED) as z:
        for dp, _, fs in os.walk(long_path(src)):
            for f in fs:
                p = Path(dp) / f
                z.write(long_path(p), os.path.relpath(path_str(p), str(src)))
    return dest


ZIP_MAX_ENTRIES = 32768
ZIP_MAX_ENTRY = 256 << 20
ZIP_MAX_TOTAL = 512 << 20


def _zip_segment_ok(part: str) -> bool:
    if not part or part in (".", "..") or len(part) > 255:
        return False
    if part.endswith((".", " ")):
        return False
    if any(c in part for c in '<>:"/\\|?*'):
        return False
    return not re.match(r"\A(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?\Z", part, re.I)


def safe_extract_zip(archive: Path, dest: Path) -> dict:
    """安全解压：拒绝绝对路径/../符号链接/重解析点，限制条目数与体积。

    逐条流式写入，不调用 extractall；失败时由调用方清空临时目录。
    """
    archive = Path(archive)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    files = 0
    total = 0
    with zipfile.ZipFile(long_path(archive)) as zf:
        infos = zf.infolist()
        if len(infos) > ZIP_MAX_ENTRIES:
            raise RuntimeError(f"zip 条目过多（{len(infos)}）")
        for entry in infos:
            name = entry.filename.replace("\\", "/")
            if name.endswith("/"):
                continue
            if entry.flag_bits & 0x1:
                raise RuntimeError("zip 含加密条目，拒绝导入")
            mode = (entry.external_attr >> 16) & 0xFFFF
            if mode and stat.S_ISLNK(mode):
                raise RuntimeError("zip 含符号链接，拒绝导入")
            if name.startswith("/") or re.match(r"\A[A-Za-z]:", name):
                raise RuntimeError("zip 含绝对路径，拒绝导入")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if not parts or any(p == ".." for p in parts):
                raise RuntimeError("zip 含 .. 路径，拒绝导入")
            if not all(_zip_segment_ok(p) for p in parts):
                raise RuntimeError("zip 含非法文件名，拒绝导入")
            if entry.file_size > ZIP_MAX_ENTRY:
                raise RuntimeError("zip 单文件超过 256 MiB，拒绝导入")
            total += int(entry.file_size)
            if total > ZIP_MAX_TOTAL:
                raise RuntimeError("zip 解压后超过 512 MiB，拒绝导入")
            out = dest.joinpath(*parts)
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                raw = zf.open(entry)
            except Exception as exc:
                raise RuntimeError(f"无法读取 zip 条目 {name}：{exc}") from exc
            try:
                with raw as src, open(long_path(out), "xb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
            except FileExistsError as exc:
                raise RuntimeError(f"zip 条目重复：{name}") from exc
            if out.stat().st_size != entry.file_size:
                raise RuntimeError(f"zip 条目被截断：{name}")
            files += 1
    return {"files": files, "bytes": total}


def find_saves_payload(root: Path) -> Path:
    """在解压目录里定位实际要注入的 saves 根，只扫描一遍。

    旧实现会对 rglob 出来的每个目录都跑一次 save_inventory，目录一多就是
    O(n²)；这里一次遍历统计每个目录的直接文件数，再按“名为 saves、
    层级最浅、文件最多”选根。没有 saves 目录时，若根下直接是 16 位
    用户目录（0009000000000001），注入根就是解根本。
    """
    root = Path(root)
    counts: dict[Path, tuple[int, bool, bool]] = {}
    stack = [root]
    while stack:
        current = stack.pop()
        files = 0
        has_container = False
        has_user = False
        try:
            with os.scandir(long_path(current)) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if re.fullmatch(r"[0-9A-Fa-f]{16}", entry.name):
                                has_user = True
                            if re.match(r"\ASARC[0-9]+~[0-9a-fA-F]{16}\Z", entry.name):
                                has_container = True
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
        counts[current] = (files, has_container, has_user)

    named = [(p, n) for p, (n, _c, _u) in counts.items() if p.name.lower() == "saves" and n > 0]
    if named:
        depth = min(len(p.parts) for p, _ in named)
        return max((item for item in named if len(item[0].parts) == depth),
                   key=lambda item: item[1])[0]
    # 目录的直接子目录里就是 16 位用户目录：这个目录就是 saves 根。
    user_roots = [(p, n) for p, (n, _c, u) in counts.items() if u]
    if user_roots:
        depth = min(len(p.parts) for p, _ in user_roots)
        return max((item for item in user_roots if len(item[0].parts) == depth),
                   key=lambda item: item[1])[0]
    # 只有 SARC 容器：回到容器所在用户目录的上一级。
    with_container = [(p, n) for p, (n, c, _u) in counts.items() if c]
    if with_container:
        container = max(with_container, key=lambda item: item[1])[0]
        return container.parent
    if counts.get(root, (0, False, False))[0] > 0:
        return root
    best = max(counts.items(), key=lambda item: item[1][0], default=(root, (0, False, False)))
    return best[0]


def path_str(p) -> str:
    return str(p)


# 着色器缓存

def _shader_cache_files(cache: Path, limit: int = 0) -> list[tuple[Path, int]]:
    """只算实际写入的 shader 缓存；pipelines 不是 shader 覆盖率。

    limit > 0 时达到上限就停：普通玩家有 5 万+ 文件，UI 只需要知道
    “够不够 1000 个门槛”，不需要为了一个按钮把 5 万个 stat 全跑完。
    """
    out: list[tuple[Path, int]] = []
    base = cache / "shaders"
    if not base.is_dir():
        return out
    try:
        for dp, _, fs in os.walk(long_path(base)):
            for f in fs:
                p = Path(dp) / f
                try:
                    out.append((p, p.stat().st_size))
                except Exception:
                    pass
                if limit and len(out) >= limit:
                    return out
    except Exception:
        pass
    return out


_SHADER_STATE_CACHE: dict = {}


def probe_shader_cache(root: Path, layer=None, cache_root=None) -> dict:
    """启动/隔离前的轻量探针：只回答“有没有 shader、旧缓存有没有 view_limit”。

    不再为了判断“要不要隔离”去 stat 上万个文件。旧实现会在 UI 线程
    _quarantine_unbounded_cache 里扫完整目录，F 盘机械/网络盘上直接卡 2.3 秒
    （ui_stall_20261130_100544_7892.log）。这里只读 .warm.json + 找到第一个
    文件就停，不计算字节数，也不参与预热进度。
    """
    cache = Path(cache_root) if cache_root else runtime_cache_root(root, layer)
    res = {"exists": cache.is_dir(), "files": 0, "bytes": 0, "warm_at": "",
           "fresh": False, "verified": False, "native_total": 0, "translated": 0,
           "unsupported": 0, "view_limit": 0, "min_required": 1000,
           "path": str(cache), "truncated": True}
    if not res["exists"]:
        return res
    warm = cache / ".warm.json"
    try:
        w = load_json(warm, {})
        res["warm_at"] = str(w.get("at", "") or "")
        res["native_total"] = int(w.get("native_total", 0) or 0)
        res["translated"] = int(w.get("translated", 0) or 0)
        res["unsupported"] = int(w.get("unsupported", 0) or 0)
        res["view_limit"] = int(w.get("view_limit", 0) or 0)
        res["verified"] = bool(w.get("verified", False))
        res["min_required"] = max(1, int(w.get("min_required", 1000) or 1000))
    except Exception:
        pass
    shaders = cache / "shaders"
    if not shaders.is_dir():
        return res
    try:
        for _dp, _dirs, fs in os.walk(long_path(shaders)):
            if fs:
                res["files"] = 1
                break
    except Exception:
        pass
    return res



def preheat_status(files: int, total: int = 0, unsupported: int = 0,
                   verified: bool = False, min_required: int = 0) -> dict:
    """V1.9.14 预热完成说法：target 必须来自真实扫描。

    target = max(源预检容器数, 引擎报告总数)；required = ceil(target  90%)。
    翻译器不支持的文件按“引擎同样无法预热”豁免，但最多只豁免到 98%，
    不能拿 unsupported 把 0 个缓存洗成“完整”。
    """
    files = max(0, int(files or 0))
    total = max(0, int(total or 0))
    unsupported = max(0, int(unsupported or 0))
    target = max(total, int(min_required or 0))
    if target <= 0:
        return {"complete": False, "files": files, "target": 0,
                "required": 0, "unsupported": unsupported,
                "text": "没有读到真实着色器总数，不能判定预热完成"}
    required = max(1, (target * 9 + 9) // 10)
    exempt_target = max(1, (target * 98 + 99) // 100)
    complete = bool(verified) and (
        files >= required or (files + unsupported) >= exempt_target)
    return {"complete": complete, "files": files, "target": target,
            "required": required, "unsupported": unsupported,
            "text": (f"已缓存 {files:,} / {target:,}（门槛 {required:,}，"
                     f"不支持 {unsupported:,}）")}


def shader_cache_state(root: Path, force: bool = False, layer=None,
                       cache_root=None) -> dict:
    """看 cache/shaders 有没有东西、上次预热是什么时候。不抛异常。

    V1.9.8-fix：旧版每次调用都递归 stat 52,758 个文件（实测 1.9 秒），
    而这个函数被 80ms 后的“隐藏预热按钮”回调在 UI 线程里调用，正好撞上
    点仓库页，表现为仓库首点卡死。现在：
      · 只 stat 到 min_required 门槛就停；
      · 按 cache/shaders/warm 的 mtime 做 60 秒缓存；
      · UI 层再包一层后台线程，不在主线程扫目录。
    缓存默认在 LocalAppData，不再读源码树 root/cache。
    cache_root 只给测试/迁移显式指定，生产不要传。
    """
    cache = Path(cache_root) if cache_root else runtime_cache_root(root, layer)
    res = {"exists": cache.is_dir(), "files": 0, "bytes": 0, "warm_at": "", "fresh": False,
           "verified": False, "native_total": 0, "translated": 0, "unsupported": 0, "view_limit": 0,
           "min_required": 1000, "path": str(cache), "truncated": False}
    if not res["exists"]:
        return res
    shaders = cache / "shaders"
    warm = cache / ".warm.json"
    try:
        sig = (str(cache).lower(),
               int(shaders.stat().st_mtime) if shaders.is_dir() else 0,
               int(warm.stat().st_mtime) if warm.is_file() else 0,
               int(cache.stat().st_mtime))
    except Exception:
        sig = (str(cache).lower(), 0, 0, 0)
    hit = _SHADER_STATE_CACHE.get(sig)
    if hit and not force and time.time() - float(hit.get("_at") or 0) < 60:
        return dict(hit["value"])
    try:
        w = load_json(warm, {})
        res["warm_at"] = str(w.get("at", "") or "")
        res["native_total"] = int(w.get("native_total", 0) or 0)
        res["translated"] = int(w.get("translated", 0) or 0)
        res["unsupported"] = int(w.get("unsupported", 0) or 0)
        res["view_limit"] = int(w.get("view_limit", 0) or 0)
        res["verified"] = bool(w.get("verified", False))
        res["min_required"] = max(1, int(w.get("min_required", 1000) or 1000))
    except Exception:
        pass
    limit = max(1000, int(res["min_required"]))
    try:
        got = _shader_cache_files(cache, limit=limit)
        res["files"] = len(got)
        res["bytes"] = sum(s for _, s in got)
        res["truncated"] = len(got) >= limit
        res["fresh"] = (res["files"] >= res["min_required"] and
                        (not warm.is_file() or bool(res.get("verified"))))
    except Exception:
        res["fresh"] = False
    if len(_SHADER_STATE_CACHE) > 12:
        _SHADER_STATE_CACHE.clear()
    _SHADER_STATE_CACHE[sig] = {"_at": time.time(), "value": dict(res)}
    return res


def find_victory_exe(*roots) -> Optional[Path]:
    """找移植层的 victory.exe：层目录优先，其次便携 bin、启动器同目录、游戏 bin。

    原版 FOX 层不再内置，bin\\victory.exe 可能根本不存在。
    层内的 bin\\nvidia\\victory.exe 才是实际会启动的那一个，必须排在前面，
    否则预热/预载会因为“找不到 exe”被整段跳过。
    """
    seen: list[Path] = []
    for raw in roots:
        if not raw:
            continue
        r = Path(raw)
        seen += [r / "bin" / "nvidia" / "victory.exe",
                 r / "bin" / "victory.exe",
                 r / "victory.exe"]
    try:
        seen.append(Path(sys.executable).parent / "bin" / "nvidia" / "victory.exe")
        seen.append(Path(sys.executable).parent / "bin" / "victory.exe")
        seen.append(Path(sys.executable).parent / "victory.exe")
    except Exception:
        pass
    for p in seen:
        try:
            if p.is_file() and p.stat().st_size >= 2_000_000 and is_pe(p, 2_000_000):
                return p
        except Exception:
            continue
    return None


def engine_exe_for(exe_path, layer: str = "") -> Path:
    """把 bin\\victory.exe 换成实际会被启动的层内 exe。

    预载 / 管线预热必须探测实际运行的那一个。
    现场 bin\\victory.exe 是 8,092,160 B 的旧移植层，preload / warm
    都是 unrecognized subcommand；而 RTX 档实际启动的
    bin\\nvidia\\victory.exe 是 11,559,424 B，两个子命令都正常。
    以前探测前者，于是每次启动都误报"当前引擎不支持"，白白跳过预热。
    """
    exe = Path(exe_path)
    layers = [layer] if layer else ["nvidia", "amd", "intel"]
    for lay in layers:
        cand = exe.parent / lay / exe.name
        try:
            if cand.is_file() and cand.stat().st_size >= 2_000_000 \
                    and is_pe(cand, 2_000_000):
                return cand
        except Exception:
            continue
    return exe


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """连同 worker 子进程一起结束；只 terminate 父进程会让 GPU/worker 残留卡住。"""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=5, creationflags=0x08000000)
            return
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass


def host_view_limit(root: Path) -> int:
    """从最近一次移植层日志里读主机 view heap 的 null slot。

    victory 的 shaders 预热不创建 D3D12 设备，默认不会 probe 主机上限；
    如果预热时没带 VICTORY_VIEW_LIMIT，缓存里的 shader 不会把 view index
    夹到 null slot，运行到 1,000,000 槽以上就会在 victory-image.dll
    里触发 0x80000003。预热前必须按最近一次 run 日志补上这个值。
    返回 0 表示没有日志可参考（不要瞎猜，避免在 2M 主机上过度裁剪）。
    """
    root = Path(root).resolve()
    logs: list[Path] = []
    try:
        last = load_json(root / "logs" / "last_launch.json", {})
        rp = str(last.get("run_log") or "")
        if rp:
            logs.append(Path(rp))
        logs += sorted(list((root / "logs").glob("victory_*.log"))
                       + list((root / "logs").glob("leonida_*.log")),
                       key=lambda p: p.stat().st_mtime, reverse=True)[:4]
    except Exception:
        pass
    seen = set()
    for p in logs:
        try:
            key = str(p.resolve()).lower()
            if key in seen or not p.is_file():
                continue
            seen.add(key)
            size = p.stat().st_size
            with open(long_path(p), "rb") as f:
                if size > 524288:
                    f.seek(size - 524288)
                text = _decode_bytes(f.read())
            m = re.search(r"host view heaps hold ([\d,]+) views", text)
            if not m:
                m = re.search(r"host view heap capped at ([\d,]+)", text)
            if m:
                n = int(m.group(1).replace(",", ""))
                if n > 1:
                    return n - 1
        except Exception:
            continue
    return 0


def probe_shader_cli(exe: Path, timeout: float = 8.0) -> dict:
    """预检 victory.exe 支持的着色器命令；只跑 --help，不启动游戏。"""
    exe = Path(exe)
    flags = 0x08000000 if os.name == "nt" else 0
    info = {"ok": False, "exit_code": None, "translate": False, "shaders": False,
            "shader_info": False, "summary": "", "mode": ""}
    try:
        p = subprocess.run(
            [str(exe), "--help"], cwd=str(exe.parent), creationflags=flags,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", timeout=max(1.0, timeout))
        text = (p.stdout or "").strip()
        info["exit_code"] = p.returncode
        info["ok"] = p.returncode == 0
        info["translate"] = bool(re.search(r"(?m)^\s*translate\b", text))
        info["shaders"] = bool(re.search(r"(?m)^\s*shaders\b", text))
        info["shader_info"] = bool(re.search(r"(?m)^\s*shader-info\b", text))
        # shaders 才是“把找到的每个 shader 写进 cache”；translate
        # 的 run 只报告，--warm 只处理路径顶层能识别的容器。模式选择
        # 必须按能力排序，不能再看谁先出现。
        info["mode"] = ("shaders" if info["shaders"] else
                        ("translate-warm" if info["translate"] else ""))
        info["summary"] = "\n".join(text.splitlines()[-12:])[:1200]
    except subprocess.TimeoutExpired:
        info["summary"] = "victory.exe --help 超时"
    except Exception as e:
        info["summary"] = f"--help 预检失败：{type(e).__name__}"
    return info


def probe_preload_cli(exe: Path, timeout: float = 8.0) -> dict:
    """探测 victory.exe shaders 是否存在；只跑 --help，不启动游戏。

    不再跑 preload。官方 preload = shaders + warm + 写管线库，
    中间那步 warm 就是现场看到的「编译管线 1,000 / 83,556」——几万条 PSO
    要跑几小时，启动器等不到头。现在只跑 shaders：只翻译着色器写进
    shader cache，完全不碰管线。
    """
    exe = Path(exe)
    flags = 0x08000000 if os.name == "nt" else 0
    info = {"ok": False, "supported": False, "exit_code": None, "summary": "",
            "cmd": "shaders"}
    try:
        p = subprocess.run(
            [str(exe), "shaders", "--help"], cwd=str(exe.parent),
            creationflags=flags, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", timeout=max(1.0, timeout))
        text = (p.stdout or "").strip()
        info["exit_code"] = p.returncode
        info["ok"] = p.returncode == 0
        info["supported"] = bool(
            p.returncode == 0 and (
                re.search(r"(?im)^\s*Usage:\s*victory\.exe\s+shaders\b", text)
                or "Translate every shader found" in text))
        info["summary"] = "\n".join(text.splitlines()[:8])[:800]
    except subprocess.TimeoutExpired:
        info["summary"] = "victory.exe shaders --help 超时"
    except Exception as e:
        info["summary"] = f"shaders 预检失败：{type(e).__name__}: {e}"
    return info


_PRELOAD_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
# 只保留「翻译着色器」一个阶段，进度就是 done/total。
# 以前把总进度按 translate 0–65% / compile 65–92% / library 92–100% 加权，
# 于是 compile 阶段 1,000/83,556（1.2%）会显示成 65.3%，看着像坏了。
_PRELOAD_STAGE_SPAN = {
    "translate": (0.0, 1.0),
}
_PRELOAD_STAGE_LABEL = {
    "translate": "翻译着色器",
    "starting": "准备中",
}


def new_preload_state() -> dict:
    return {"stage": "starting", "stage_label": "准备中", "done": 1,
            "total": 0, "overall": 0.0, "indeterminate": True,
            "line": "", "msg": "等待引擎输出…"}


def _preload_int(text: str) -> int:
    try:
        return int(str(text).replace(",", "").strip())
    except Exception:
        return 0


def parse_preload_line(line: str, state: dict | None = None) -> dict:
    """解析一条 preload 输出，推进阶段/计数/总进度。

    引擎实际输出既可能是 N of M，也可能只有 N shaders in the cache, X s
    （只报已完成数，没有总数）。没有总数时必须保持不确定进度条，不能假装
    0/26000 的百分比。
    """
    st = state if isinstance(state, dict) else new_preload_state()
    text = _PRELOAD_ANSI.sub("", str(line or "")).strip()
    if not text:
        return st
    low = text.lower()
    # 只剩「翻译着色器」一个阶段，管线相关输出也归到这里，
    # 不再切成 compile / library（那会把总进度从 0 跳到 65%）。
    if "shader" in low or "translat" in low or "pipeline" in low or "cache" in low:
        stage = "translate"
    else:
        stage = st.get("stage") or "starting"
    if stage != st.get("stage"):
        st["stage"] = stage
        st["stage_label"] = _PRELOAD_STAGE_LABEL.get(stage, stage)
        st["done"] = 0
        st["total"] = 0
    st["line"] = text[-220:]
    st["msg"] = text[-220:]

    m = re.search(r"([\d,]+)\s*(?:of|/)\s*([\d,]+)", text, re.I)
    if m:
        done, total = _preload_int(m.group(1)), _preload_int(m.group(2))
        if total > 0:
            st["done"], st["total"] = done, total
    else:
        # 1000 shaders in the cache, 8 s：只有已完成数，没有总数。
        m = re.search(r"([\d,]+)\s+(?:shaders|pipelines)\s+in\s+the\s+cache",
                      text, re.I)
        if m:
            st["done"] = _preload_int(m.group(1))
            st["total"] = 0
        else:
            m = re.search(r"([\d,]+)\s+(?:shaders|pipelines)\b", text, re.I)
            if m and re.search(r"known|made|built|translated|compiled|warm", low):
                st["done"] = max(int(st.get("done") or 0), _preload_int(m.group(1)))

    span = _PRELOAD_STAGE_SPAN.get(str(st.get("stage")), (0.0, 0.65))
    if int(st.get("total") or 0) > 0:
        ratio = max(0.0, min(1.0, float(st["done"]) / float(st["total"])))
        st["overall"] = round(span[0] + (span[1] - span[0]) * ratio, 4)
        st["indeterminate"] = False
    else:
        st["indeterminate"] = True
    return st


def run_preload(root: Path, game_dir, exe_path=None, cache_root=None,
                progress=None, cancel=None, jobs: int = 0,
                stall_timeout: float = 15.0, extra_env: dict | None = None,
                layer=None) -> dict:
    """独立跑 victory.exe preload，把输出变成可取消的进度。

    不再把 --preload 塞给 play 后让引擎静默 20 分钟。这里是
    独立子进程，stdout/stderr 同时读取，按阶段回传进度；取消只杀本次进程树。
    """
    root = Path(root).resolve()
    game = Path(game_dir).resolve() if game_dir else None
    cache = Path(cache_root) if cache_root else runtime_cache_root(root, layer)
    t0 = time.time()
    base = {"verified": False, "cancelled": False, "exit_code": None,
            "files": 0, "bytes": 0, "sec": 0.0, "error": "", "log_tail": [],
            "state": new_preload_state(), "cmdline": ""}
    if not game or not game.is_dir():
        base["error"] = "没找到游戏目录，无法预载"
        return base
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        base["error"] = f"缓存目录不可写：{cache}（{e}）"
        return base
    exe = Path(exe_path) if exe_path else find_victory_exe(root, game)
    if not exe or not Path(exe).is_file():
        base["error"] = "没找到 victory.exe，无法预载"
        return base
    # preload 也要跑在实际启动的那个 exe 上。
    exe = engine_exe_for(exe, str(layer or ""))
    probe = probe_preload_cli(exe)
    if not probe.get("supported"):
        base["error"] = ("当前 victory.exe 不支持 preload 命令。"
                         f"预检：{probe.get('summary') or '无输出'}")
        base["probe"] = probe
        return base

    cpu = int(os.cpu_count() or 4)
    jobs = int(jobs or 0) or max(2, min(8, cpu * 2 // 3))
    try:
        toml_path = ensure_valid_toml(root, game)
    except Exception:
        toml_path = root / "victory.toml"
    env = os.environ.copy()
    env.update({
        "VICTORY_GAME_DIR": str(game),
        "VICTORY_CACHE_DIR": str(cache),
        "VICTORY_DATA_DIR": str(root / "data"),
        "VICTORY_CONFIG": str(toml_path),
        "VICTORY_LOG": "info",
        "VICTORY_PRELOAD_JOBS": str(jobs),
        "VICTORY_HOST_WAVE": "32",
    })
    view_limit = host_view_limit(root)
    if view_limit > 0:
        env["VICTORY_VIEW_LIMIT"] = str(view_limit)
    if extra_env:
        for k, v in dict(extra_env).items():
            env[str(k)] = str(v)
    args = [str(exe), "shaders", str(game), "--jobs", str(jobs)]
    base["cmdline"] = " ".join(args)
    flags = 0x08000000 if os.name == "nt" else 0
    lock = threading.Lock()
    state = new_preload_state()
    tail: list[str] = []
    last_emit = {"at": 0.0}
    activity = {"at": time.time()}

    def emit(force: bool = False):
        now = time.time()
        with lock:
            if not force and now - last_emit["at"] < 0.5:
                return
            last_emit["at"] = now
            snap = dict(state)
        if callable(progress):
            try:
                progress(snap)
            except Exception:
                pass

    def reader(stream, parse_all=True):
        try:
            for raw in iter(stream.readline, ""):
                line = str(raw or "").rstrip("\r\n")
                if not line:
                    continue
                with lock:
                    tail.append(line)
                    if len(tail) > 60:
                        del tail[:-60]
                    activity["at"] = time.time()
                    if parse_all or re.search(
                            r"[\d,]+\s*(?:of|/)\s*[\d,]+|"
                            r"shaders?\s+in\s+the\s+cache|"
                            r"pipelines?\s+(?:known|made|built)|"
                            r"in\s+the\s+library", line, re.I):
                        parse_preload_line(line, state)
                emit()
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    proc = None
    cancelled = False
    try:
        proc = subprocess.Popen(
            args, cwd=str(exe.parent), env=env, creationflags=flags,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            errors="replace", bufsize=1)
        threads = [
            threading.Thread(target=reader, args=(proc.stdout, True), daemon=True),
            threading.Thread(target=reader, args=(proc.stderr, False), daemon=True),
        ]
        for t in threads:
            t.start()
        while proc.poll() is None:
            if cancel is not None and cancel.is_set():
                cancelled = True
                _kill_process_tree(proc)
                break
            if stall_timeout and time.time() - activity["at"] > stall_timeout:
                # 引擎长时间无任何输出时不自动杀：预载可能在编译单条大管线；
                # 只把“仍在运行”写进状态，避免用户误以为卡死。
                with lock:
                    state["msg"] = f"引擎仍在运行（{int(time.time() - t0)} 秒无新输出）"
                emit(force=True)
                activity["at"] = time.time()
            time.sleep(0.1)
        try:
            proc.wait(timeout=8)
        except Exception:
            _kill_process_tree(proc)
        for t in threads:
            t.join(timeout=2)
        code = proc.returncode
    except Exception as e:
        if proc is not None:
            _kill_process_tree(proc)
        base["error"] = f"启动 preload 失败：{type(e).__name__}: {e}"
        base["sec"] = round(time.time() - t0, 2)
        return base

    with lock:
        snap = dict(state)
        tail_snap = list(tail)
    base.update({
        "exit_code": code,
        "cancelled": bool(cancelled),
        "sec": round(time.time() - t0, 2),
        "state": snap,
        "log_tail": tail_snap[-20:],
        "verified": bool(code == 0 and not cancelled),
    })
    if cancelled:
        base["error"] = "用户取消预载，已保留已经写入的缓存。"
    elif code != 0:
        base["error"] = f"预载退出码 {code}；最后输出见 log_tail。"
    else:
        base["error"] = ""
    # 缓存落盘统计，失败也不掩盖退出码。
    try:
        shaders = cache / "shaders"
        files = 0
        total = 0
        for dirpath, _, names in os.walk(long_path(shaders)):
            for n in names:
                files += 1
                try:
                    total += os.path.getsize(os.path.join(dirpath, n))
                except Exception:
                    pass
        base["files"], base["bytes"] = files, total
    except Exception:
        pass
    try:
        save_json(cache / ".preload.json", {
            "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "verified": base["verified"], "cancelled": base["cancelled"],
            "exit_code": code, "sec": base["sec"], "jobs": jobs,
            "game_dir": str(game), "cmdline": base["cmdline"],
            "state": snap, "log_tail": base["log_tail"][-10:],
        })
    except Exception:
        pass
    emit(force=True)
    return base


def native_shader_cache(root: Path, game_dir=None, exe_path=None,
                        progress: Optional[Callable[[int, int, str], None]] = None,
                        cancel: Optional[threading.Event] = None,
                        jobs: int = 0, stall_timeout: float = 0.0,
                        extra_env: Optional[dict] = None, layer=None,
                        cache_root=None) -> dict:
    """用发布版 victory.exe 的 translate 命令翻译整包着色器。

    1.8.2 曾误用 victory.exe shaders，该子命令不存在，进程在参数解析阶段
    exit=2，扫描数恒为 0。1.8.3 按实际 CLI 走：
        victory.exe translate <shaders.rpf> --warm all --jobs <N>
    translate 只接受 shaders.rpf，不接受整个游戏目录。CLI 先用 --help 预检，
    兼容仍提供 shaders 的旧分支；两套都不支持时明确报错，不再盲试。
    """
    root = Path(root).resolve()
    cache = Path(cache_root) if cache_root else runtime_cache_root(root, layer)
    host_limit = host_view_limit(root)
    view_limit = host_limit if host_limit > 0 else 1_000_000
    view_limit_source = "log" if host_limit > 0 else "fallback"
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        return {"verified": False, "empty": False,
                "error": f"缓存目录不可写：{cache}（{e}）。请把启动器放到可写目录，或检查磁盘权限。",
                "files": 0, "bytes": 0, "sec": 0.0, "at": "", "cancelled": False,
                "native_total": 0, "translated": 0, "unsupported": 0, "failed": 0}
    cpu_count = int(os.cpu_count() or 4)
    jobs = int(jobs or 0) or max(1, cpu_count // 2)
    game = Path(game_dir).resolve() if game_dir else None
    if not game or not game.is_dir():
        return {"verified": False, "empty": False, "error": "没找到游戏目录，无法原生预热",
                "files": 0, "bytes": 0, "sec": 0.0, "at": "", "cancelled": False,
                "native_total": 0, "translated": 0, "unsupported": 0, "failed": 0}
    if is_drive_root(game):
        return {"verified": False, "empty": False,
                "error": (f"游戏目录是盘符根目录 {game}，不是游戏文件夹；"
                          "victory 会去扫整个分区，进度不会动。请选到 game_scarlett_master.exe 所在的一层。"),
                "files": 0, "bytes": 0, "sec": 0.0, "at": "", "cancelled": False,
                "native_total": 0, "translated": 0, "unsupported": 0, "failed": 0}
    probed = probe_dir(game)
    if not probed.ready:
        reason = f"这个目录不是完整游戏：{probed.note or '缺 game_scarlett_master.exe 或 rpf'}"
        try:
            save_json(cache / ".warm.json", {
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "verified": False, "error": reason, "reason": reason,
                "cpu_count": cpu_count, "jobs": jobs, "stall_timeout": stall_timeout,
                "game_dir": str(game), "exit_code": None,
            })
        except Exception:
            pass
        return {"verified": False, "empty": False,
                "error": reason,
                "files": 0, "bytes": 0, "sec": 0.0, "at": "", "cancelled": False,
                "native_total": 0, "translated": 0, "unsupported": 0, "failed": 0,
                "diagnostics": str(cache / ".warm.json")}
    if probed.dir and Path(probed.dir) != game:
        game = Path(probed.dir).resolve()

    exe = Path(exe_path) if exe_path else find_victory_exe(root, game)
    if not exe or not Path(exe).is_file():
        reason = "没找到 bin\\victory.exe，无法原生预热"
        try:
            save_json(cache / ".warm.json", {
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "verified": False, "error": reason, "reason": reason,
                "cpu_count": cpu_count, "jobs": jobs, "stall_timeout": stall_timeout,
                "game_dir": str(game), "exit_code": None,
            })
        except Exception:
            pass
        return {"verified": False, "empty": False, "error": reason,
                "files": 0, "bytes": 0, "sec": 0.0, "at": "", "cancelled": False,
                "native_total": 0, "translated": 0, "unsupported": 0, "failed": 0,
                "diagnostics": str(cache / ".warm.json")}

    # translate 只接受 shaders.rpf；从 probe_dir 的真实 rpf 清单里找，不能传游戏目录。
    rpfs = []
    for raw in (getattr(probed, "rpf_files", None) or []):
        try:
            p = Path(raw)
            if p.name.lower() == "shaders.rpf" and p.is_file():
                rpfs.append(p.resolve())
        except Exception:
            continue
    rpfs.sort(key=lambda p: (len(p.parts), str(p).lower()))
    shaders_rpf = rpfs[0] if rpfs else None
    if not shaders_rpf:
        reason = ("未找到 shaders.rpf，不能预热。请确认游戏目录里有 shaders.rpf，"
                  "或重新选择 game_scarlett_master.exe 所在的那一层。")
        try:
            save_json(cache / ".warm.json", {
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "verified": False, "error": reason, "reason": reason,
                "game_dir": str(game), "shaders_rpf": "", "exit_code": None,
            })
        except Exception:
            pass
        return {"verified": False, "empty": False, "error": reason,
                "files": 0, "bytes": 0, "sec": 0.0, "at": "", "cancelled": False,
                "native_total": 0, "translated": 0, "unsupported": 0, "failed": 0,
                "diagnostics": str(cache / ".warm.json")}

    cli_probe = probe_shader_cli(exe)
    shader_mode = str(cli_probe.get("mode") or "")
    shader_cli = exe
    # 默认 FOX 的 8 MB victory.exe 只有 translate，没有 shaders；
    # 而 translate --warm 对压缩 shaders.rpf 的兼容性在不同分支上不一致。
    # 包里带了 NVIDIA 分支的 10 MB victory.exe（有 shaders，且预热不依赖
    # NVIDIA 设备），预热时优先借它做“缓存工人”，实际启动仍用用户选中的层。
    if shader_mode != "shaders":
        helper = root / "bin" / "nvidia" / "victory.exe"
        try:
            if helper.is_file() and helper.resolve() != Path(exe).resolve():
                helper_probe = probe_shader_cli(helper)
                if str(helper_probe.get("mode") or "") == "shaders":
                    cli_probe = helper_probe
                    cli_probe["fallback_from"] = str(exe)
                    shader_mode = "shaders"
                    shader_cli = helper
                    if progress:
                        try:
                            progress(0, 0, "预热改用内置 NVIDIA 分支的 victory shaders 命令")
                        except Exception:
                            pass
        except Exception:
            pass
    if not shader_mode:
        reason = ("当前 victory.exe 不支持着色器预热命令："
                  "--help 未发现 translate/shaders。请更新/更换 victory.exe 后重试。")
        try:
            save_json(cache / ".warm.json", {
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "verified": False, "error": reason, "reason": reason,
                "game_dir": str(game), "shaders_rpf": str(shaders_rpf),
                "cli_probe": cli_probe, "exit_code": None,
            })
        except Exception:
            pass
        return {"verified": False, "empty": False, "error": reason,
                "files": 0, "bytes": 0, "sec": 0.0, "at": "", "cancelled": False,
                "native_total": 0, "translated": 0, "unsupported": 0, "failed": 0,
                "diagnostics": str(cache / ".warm.json")}

    # 进度限流：移植层的输出可能每行都带进度，几千次回调会把 UI 队列冲爆
    # （每次都是一个跨线程 lambda），这里最多 4 次/秒。
    _raw_progress = progress
    _gate = {"at": 0.0}

    def progress(done, total, name):        # noqa: F811 故意遮蔽参数
        if _raw_progress is None:
            return
        now = time.time()
        if done and now - _gate["at"] < 0.25:
            return
        _gate["at"] = now
        try:
            _raw_progress(done, total, name)
        except Exception:
            pass

    def _report(done, text):
        if progress:
            try:
                denom = max(int(expected_containers or 0), int(native_total or 0))
                progress(int(done), denom, text)
            except Exception:
                pass

    # 先预检/按需解包，再决定 CLI 参数。压缩 RPF 直接交给
    # translate --warm all 会在 0.2 秒内扫到 0 个容器并 exit 0，
    # 这不是“预热完成”，而是“根本没喂到 victory 认识的 shader 文件”。
    source_result = shader_source.prepare_source(
        shaders_rpf, cache, progress=progress, cancel=cancel,
        force=False)
    source_report = dict((source_result or {}).get("report") or {})
    source_arg = str((source_result or {}).get("source") or "")
    expected_containers = int((source_result or {}).get("expected", 0) or 0)
    if not source_result or not source_result.get("ok") or not source_arg:
        reason = str((source_result or {}).get("error") or
                     "shader 源预检/解包失败，无法预热。")
        try:
            save_json(cache / ".warm.json", {
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "verified": False, "error": reason, "reason": reason,
                "game_dir": str(game), "shaders_rpf": str(shaders_rpf),
                "cli_probe": cli_probe, "source": source_report,
                "shader_mode": shader_mode, "exit_code": None,
            })
        except Exception:
            pass
        return {"verified": False, "empty": False, "error": reason,
                "files": 0, "bytes": 0, "sec": 0.0, "at": "", "cancelled": False,
                "native_total": 0, "translated": 0, "unsupported": 0, "failed": 0,
                "shaders_rpf": str(shaders_rpf), "source": source_report,
                "diagnostics": str(cache / ".warm.json")}
    source_kind = "direct" if source_result.get("direct") else "carrier"
    native_total = int(expected_containers or 0)
    _report(0, f"shader 源就绪：{source_kind}，{expected_containers:,} 个容器")
    # 门槛必须来自实际扫描总数，而不是固定 1,000。大包按
    # 90%（四舍五入上限），小包也按 90%；0 个容器直接失败。
    if expected_containers > 0:
        min_required = max(1, (int(expected_containers) * 9 + 9) // 10)
    else:
        min_required = 1

    prev = load_json(cache / ".warm.json", {})
    prev_same_game = (not prev.get("game_dir") or
                      str(prev.get("game_dir")) == str(game))
    # 移植层只在结束时才知道总数；这里用源预检得到的容器数作为分母，
    # 进度条不再永远停在“扫描中”。
    expected = expected_containers

    _report(0, f"正在扫描游戏目录：{game}")
    # 默认并发 = CPU 核心一半；旧公式 8 核只给 2、24 核最多 3。
    try:
        toml_path = ensure_valid_toml(root, game)
    except Exception:
        toml_path = root / "victory.toml"
    env = os.environ.copy()
    env.update({
        "VICTORY_GAME_DIR": str(game),
        "VICTORY_CACHE_DIR": str(cache),
        "VICTORY_DATA_DIR": str(root / "data"),
        "VICTORY_CONFIG": str(toml_path),
        "VICTORY_LOG": "info",
        "VICTORY_HOST_WAVE": "32",
    })
    if view_limit > 0:
        env["VICTORY_VIEW_LIMIT"] = str(view_limit)
        note = ("从上次 run 日志读取" if view_limit_source == "log"
                else "没有历史日志，使用 D3D12 上限 fallback")
        _report(0, f"预热按 view 上限 {view_limit:,} 翻译（{note}，避免 0x80000003）")
    if extra_env:
        for k, v in dict(extra_env).items():
            env[str(k)] = str(v)
    if shader_mode == "shaders":
        args = [str(shader_cli), "shaders", source_arg, "--jobs", str(jobs)]
    else:
        # 兼容只提供 translate 的旧分支：carrier 已经是顶层 DXBC/SGD5，
        # translate --warm all 此时才能真的扫到容器。
        args = [str(shader_cli), "translate", source_arg, "--warm", "all",
                "--jobs", str(jobs)]
    flags = 0x08000000 if os.name == "nt" else 0
    t0 = time.time()
    native_total = expected
    unsupported = 0
    translated = 0
    source_zero = False
    tail: list[str] = []
    cancelled = False
    stalled = False
    last_activity = time.time()
    last_stdout_at = 0.0
    last_cache_at = 0.0
    last_stall_note = 0.0
    try:
        proc = subprocess.Popen(
            args, cwd=str(Path(shader_cli).parent), env=env, creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", bufsize=1)
    except Exception as e:
        return {"verified": False, "empty": False, "error": f"原生预热启动失败：{e}",
                "files": 0, "bytes": 0, "sec": 0.0, "at": "", "cancelled": False,
                "native_total": 0, "translated": 0, "unsupported": 0, "failed": 0}

    def _feed(stream):
        nonlocal native_total, unsupported, translated, last_activity, last_stdout_at, source_zero
        try:
            for raw in stream:
                line = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", raw).rstrip()
                if not line:
                    continue
                # 移植层仍在输出就说明进程没死；旧代码声明了 nonlocal
                # 却从不赋值，导致“有输出但 60 秒没新缓存”也被误杀。
                last_stdout_at = time.time()
                last_activity = last_stdout_at
                tail.append(line)
                if len(tail) > 40:
                    tail.pop(0)
                if re.search(r"hashes asked,\s*0\s+found", line, re.IGNORECASE):
                    source_zero = True
                m = re.search(r"([\d,]+)\s+shaders in the cache(?:,\s*([\d,]+)\s+do not translate)?", line,
                              re.IGNORECASE)
                if m and m.group(1).replace(",", "") == "0":
                    source_zero = True
                if m:
                    try:
                        native_total = int(m.group(1).replace(",", ""))
                        if m.group(2):
                            unsupported = int(m.group(2).replace(",", ""))
                        translated = max(0, native_total - unsupported)
                    except Exception:
                        pass
                    if progress:
                        try:
                            _report(native_total, f"原生翻译：{native_total:,} 个着色器")
                        except Exception:
                            pass
                else:
                    # translate 的中文输出没有固定英文摘要；尽量只取明确带
                    # “扫描/共/缓存/无法翻译”的数字，避免把 --jobs 24 当成总数。
                    mt = re.search(r"(?:扫描|共|总计|找到|translate)[^\d]{0,16}([\d,]+)\s*个(?:着色器|容器)", line,
                                   re.IGNORECASE)
                    mc = re.search(r"(?:缓存|写入|翻译)[^\d]{0,16}([\d,]+)\s*个(?:着色器|容器)", line,
                                   re.IGNORECASE)
                    mu = re.search(r"([\d,]+)\s*个(?:无法翻译|未翻译|不支持)", line)
                    if mt:
                        try:
                            native_total = int(mt.group(1).replace(",", ""))
                        except Exception:
                            pass
                    if mc:
                        try:
                            translated = int(mc.group(1).replace(",", ""))
                        except Exception:
                            pass
                    if mu:
                        try:
                            unsupported = int(mu.group(1).replace(",", ""))
                        except Exception:
                            pass
                    if (mt or mc or mu) and progress:
                        try:
                            _report(native_total or translated,
                                    f"原生 translate：总 {native_total:,}，缓存 {translated:,}，"
                                    f"不支持 {unsupported:,}")
                        except Exception:
                            pass
                if not (m or (progress and len(tail) % 4 == 0)):
                    continue
                if not m and progress and len(tail) % 4 == 0:
                    try:
                        _report(native_total, line[:110])
                    except Exception:
                        pass
        except Exception:
            pass

    th = threading.Thread(target=_feed, args=(proc.stdout,), daemon=True)
    th.start()

    # Rust 的 stdout 在管道里会被整块缓冲，界面不能等 2 分钟后才动。
    # 这里按 cache/shaders 里真实落盘的文件数做独立进度，只 os.walk 计数，不读文件。
    stop_watch = threading.Event()
    last_count = [-1]

    def _watch_cache():
        nonlocal last_activity, last_stall_note, last_cache_at
        shaders = cache / "shaders"
        while not stop_watch.wait(2.0):
            try:
                n = 0
                for _, _, fs in os.walk(long_path(shaders)):
                    n += len(fs)
                if n != last_count[0]:
                    last_count[0] = n
                    last_cache_at = time.time()
                    last_activity = last_cache_at
                    if progress:
                        _report(n, f"缓存已写入 {n:,} 个着色器")
                elif progress:
                    idle = time.time() - max(last_activity, last_stdout_at, last_cache_at)
                    if idle >= 15.0 and time.time() - last_stall_note >= 10.0:
                        last_stall_note = time.time()
                        if stall_timeout > 0:
                            _report(n, f"已 {int(idle)} 秒没有新缓存，进程仍在运行；"
                                       f"超过 {int(stall_timeout)} 秒才会中止")
                        else:
                            _report(n, f"已 {int(idle)} 秒没有新缓存，进程仍在运行，"
                                       "不会自动中止；可手动取消")
            except Exception:
                continue

    wt = threading.Thread(target=_watch_cache, daemon=True)
    wt.start()
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            cancelled = True
            _kill_process_tree(proc)
            break
        if stall_timeout and time.time() - last_activity > stall_timeout:
            stalled = True
            _kill_process_tree(proc)
            break
        time.sleep(0.15)
    stop_watch.set()
    if cancelled or stalled:
        try:
            proc.wait(timeout=5)
        except Exception:
            _kill_process_tree(proc)
    th.join(timeout=3)
    wt.join(timeout=1)
    code = proc.returncode if proc.returncode is not None else -1
    if native_total and not translated:
        translated = max(0, native_total - unsupported)

    # 卡住后自动换成单线程重试一次：部分机器是多 worker 在同一个
    # shader 上互等；已落盘的缓存不会重做，单线程只补剩余部分。
    if stalled and jobs > 1 and not (cancel is not None and cancel.is_set()):
        if progress:
            try:
                _report(len(_shader_cache_files(cache)),
                        "预热卡住，自动改用单线程重试（已缓存继续）")
            except Exception:
                pass
        return native_shader_cache(root, game_dir=game, exe_path=exe,
                                   progress=progress, cancel=cancel,
                                   jobs=1, stall_timeout=stall_timeout,
                                   extra_env=extra_env, layer=layer,
                                   cache_root=cache)

    files: list[tuple[Path, int]] = []
    try:
        files = _shader_cache_files(cache)
    except Exception:
        pass
    total_bytes = sum(s for _, s in files)
    # 以“源预检容器数”和“引擎自己报告总数”的较大者为分母；target 必须
    # 来自真实扫描，不能用固定 1000 冒充完整。90% 门槛按新 target 重算。
    target_total = max(int(expected_containers or 0), int(native_total or 0))
    if target_total > 0:
        min_files = max(1, (target_total * 9 + 9) // 10)
    else:
        min_files = 0
    coverage_ok = len(files) >= min_files
    if native_total <= 0 and expected_containers > 0:
        native_total = expected_containers
    if not translated and files:
        translated = len(files)
    ok = (not cancelled and code == 0 and min_files > 0 and len(files) >= min_files
          and not source_zero
          and (native_total <= 0 or len(files) >= min(translated, native_total) * 0.9))
    took = round(time.time() - t0, 1)
    at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not ok:
        tail_text = "\n".join(str(x) for x in tail[-12:])
        lower_tail = tail_text.lower()
        if cancelled:
            reason = "已取消原生预热"
        elif stalled:
            reason = (f"着色器预热卡住：{int(stall_timeout)} 秒没有新缓存，已自动中止。"
                      f"已缓存 {len(files):,} 个，重新点预热会从已有缓存继续。")
        elif source_zero:
            reason = (f"预热源未被 victory 识别：{expected_containers:,} 个预检容器，"
                      f"但运行时输出 0 found；模式={shader_mode}。"
                      f"源：{source_arg}。请把诊断文件发给开发者，不要反复重试。")
        elif code == 2 and ("usage:" in lower_tail or "similar subcommand" in lower_tail):
            reason = (f"CLI 子命令不匹配：exit=2；实际命令：{' '.join(args)}。"
                      f"--help 检测 translate={bool(cli_probe.get('translate'))}、"
                      f"shaders={bool(cli_probe.get('shaders'))}；"
                      "请把诊断文件发给开发者。")
        elif code == 0 and len(files) < min_files:
            reason = (f"原生预热未完成：{shader_mode} 退出 0，但缓存只有 {len(files):,} 个"
                      f"（门槛 {min_files:,}，源预检 {expected_containers:,} 个容器）。"
                      f"实际命令：{' '.join(args)}；源：{source_arg}。"
                      "如果源预检为 0，说明 shaders.rpf 未被解包/格式不支持，"
                      "而不是游戏目录不完整。")
        elif not coverage_ok:
            reason = (f"原生预热不完整：只发现 {native_total:,} 个着色器、写入 {len(files):,} 个，"
                      f"低于门槛 {min_files:,}（源预检 {expected_containers:,}）。"
                      "请把诊断文件发给开发者。")
        else:
            reason = f"原生预热未通过：exit={code}，扫描 {native_total}，缓存 {len(files)}"
        diag = {
            "at": at, "verified": False, "error": reason,
            "started_at": datetime.fromtimestamp(t0).strftime("%Y-%m-%d %H:%M:%S"),
            "cpu_count": cpu_count, "jobs": jobs, "stall_timeout": stall_timeout,
            "last_stdout_at": last_stdout_at, "last_cache_at": last_cache_at,
            "exit_code": code, "reason": reason, "cmdline": args,
            "engine_cmd": " ".join(str(x) for x in args),
            "engine": f"victory.exe {shader_mode}",
            "shader_mode": shader_mode, "shader_exe": str(shader_cli),
            "shaders_rpf": str(shaders_rpf or ""),
            "cli_probe": cli_probe, "game_dir": str(game), "files": len(files),
            "bytes": total_bytes, "native_total": native_total, "translated": translated,
            "unsupported": unsupported, "view_limit": view_limit,
            "view_limit_source": view_limit_source, "log_tail": tail[-12:],
            "source": source_report, "source_arg": source_arg,
            "expected_containers": expected_containers, "min_required": min_files,
        }
        try:
            save_json(cache / ".warm.json", diag)
        except Exception:
            pass
        return {"verified": False, "empty": False,
                "error": reason,
                "files": len(files), "bytes": total_bytes, "sec": took, "at": "",
                "cancelled": cancelled, "stalled": stalled, "native_total": native_total,
                "translated": translated, "unsupported": unsupported,
                "failed": max(0, native_total - len(files)), "log_tail": tail[-12:],
                "cmdline": " ".join(str(x) for x in args),
                "shaders_rpf": str(shaders_rpf or ""),
                "source": source_report, "expected_containers": expected_containers,
                "min_required": min_files,
                "diagnostics": str(cache / ".warm.json")}
    save_json(cache / ".warm.json", {
        "at": at, "files": len(files), "bytes": total_bytes, "sec": took,
        "verified": True, "native_total": native_total, "translated": translated,
        "unsupported": unsupported, "engine": f"victory.exe {shader_mode}",
        "engine_cmd": " ".join(str(x) for x in args), "shader_mode": shader_mode,
        "shader_exe": str(shader_cli),
        "shaders_rpf": str(shaders_rpf or ""), "cli_probe": cli_probe,
        "game_dir": str(game), "view_limit": view_limit,
        "view_limit_source": view_limit_source,
        "source": source_report, "source_arg": source_arg,
        "expected_containers": expected_containers, "min_required": min_files,
        "shader_files": len(files),
        "started_at": datetime.fromtimestamp(t0).strftime("%Y-%m-%d %H:%M:%S"),
        "cpu_count": cpu_count, "jobs": jobs, "stall_timeout": stall_timeout,
        "last_stdout_at": last_stdout_at, "last_cache_at": last_cache_at,
        "exit_code": code, "reason": "完成", "cmdline": args,
        "log_tail": tail[-12:],
    })
    if not source_result.get("direct"):
        shader_source.cleanup_source(cache)
    return {"verified": True, "empty": False, "files": len(files), "bytes": total_bytes,
            "sec": took, "at": at, "cancelled": False, "native_total": native_total,
            "translated": translated, "unsupported": unsupported, "failed": 0,
            "cmdline": " ".join(str(x) for x in args),
            "shaders_rpf": str(shaders_rpf or ""),
            "source": source_report, "expected_containers": expected_containers,
            "min_required": min_files,
            "log_tail": tail[-12:], "diagnostics": str(cache / ".warm.json")}


def warm_pipelines(root: Path, game_dir=None, exe_path=None,
                   cache_root=None, layer=None,
                   progress: Optional[Callable[[int, int, str], None]] = None,
                   cancel: Optional[threading.Event] = None,
                   jobs: int = 0, used_only: bool = True,
                   extra_env: Optional[dict] = None,
                   stall_timeout: float = 900.0) -> dict:
    """官方 victory.exe warm --used：把加载阶段就会画的 D3D12 管线提前编好。

    官方 preload 是三件事（apps\\victory\\src\\main.rs:494-496）：
        translate::precompile(paths, jobs)   ← 启动器以前只做了这一件
        warm::run(jobs, None, false, false)  ← 缺
        warm::into_library(jobs)             ← 缺

    warm 的产物是 pipelines/<key> 与 pipelines/warm-done.txt（按
    fingerprint+key 记账，重跑只做新增、中断可续）。缺了这一步，运行时每遇到
    一个新 PSO 就现编：进新区域/新特效卡顿，PSO 没就绪的 draw 还会被跳过
    （画面缺件）——这正是"画面不完整、帧数不如官方"的结构性原因。

    现场实测（RTX 3080 / 6 进程）：1,724 条 early pipeline 用时 176 s，
    中位 14.6 ms，p90 1.55 s，最慢 8.6 s。全量 83,555 条约 2.4 小时，
    所以默认只做 --used（pipelines/early-pipelines.txt 里加载时会画的）。
    """
    root = Path(root).resolve()
    cache = Path(cache_root) if cache_root else runtime_cache_root(root, layer)
    game = Path(game_dir).resolve() if game_dir else None
    t0 = time.time()
    out = {"ok": False, "verified": False, "before": 0, "after": 0, "made": 0,
           "known": 0, "target": 0, "sec": 0, "error": "", "cmdline": "",
           "cancelled": False, "log_tail": []}
    if not game or not game.is_dir():
        out["error"] = "没找到游戏目录，无法预热管线"
        return out
    exe = Path(exe_path) if exe_path else find_victory_exe(root, game)
    if not exe or not Path(exe).is_file():
        out["error"] = "没找到 victory.exe，无法预热管线"
        return out
    # warm 必须跑在实际启动的那个 exe 上（bin\nvidia\victory.exe）。
    exe = engine_exe_for(exe, str(layer or ""))
    pipe_dir = cache / "pipelines"
    done_file = pipe_dir / "warm-done.txt"
    early_file = pipe_dir / "early-pipelines.txt"

    def count_lines(p: Path) -> int:
        try:
            with open(long_path(p), "rb") as f:
                return sum(1 for _ in f)
        except Exception:
            return 0

    out["before"] = count_lines(done_file)
    if not early_file.is_file():
        # 一次 run 都没跑过（pipelines/early-pipelines.txt 由 run 写）。
        out["error"] = ("还没有运行记录（pipelines/early-pipelines.txt 不存在），"
                        "先正常进一次游戏再预热管线。")
        return out
    try:
        pipe_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        out["error"] = f"缓存目录不可写：{pipe_dir}（{e}）"
        return out

    cpu = int(os.cpu_count() or 4)
    jobs = int(jobs or 0) or max(2, min(8, cpu * 2 // 3))
    try:
        toml_path = ensure_valid_toml(root, game)
    except Exception:
        toml_path = root / "victory.toml"
    env = os.environ.copy()
    env.update({
        "VICTORY_GAME_DIR": str(game),
        "VICTORY_CACHE_DIR": str(cache),
        "VICTORY_DATA_DIR": str(root / "data"),
        "VICTORY_CONFIG": str(toml_path),
        "VICTORY_LOG": "info",
        # main.rs:259 要求把 run 日志里的主机参数带进来，否则编出来的 key 对不上。
        "VICTORY_HOST_WAVE": "32",
    })
    view_limit = host_view_limit(root)
    if view_limit > 0:
        env["VICTORY_VIEW_LIMIT"] = str(view_limit)
    if extra_env:
        for k, v in dict(extra_env).items():
            env[str(k)] = str(v)
    args = [str(exe), "warm", "--used" if used_only else "--again",
            "--jobs", str(jobs)]
    out["cmdline"] = " ".join(args)
    flags = 0x08000000 if os.name == "nt" else 0
    # 预检只跑 --help；不支持的引擎（早期分支没有 warm）直接报出来，不盲试。
    try:
        pr = subprocess.run([str(exe), "warm", "--help"],
                            cwd=str(Path(exe).parent), env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=flags,
                            timeout=10)
        ptxt = pr.stdout.decode("utf-8", "ignore")
        ok_cli = bool(pr.returncode == 0 and
                      re.search(r"(?im)^\s*(Usage:\s*)?victory\.exe\s+warm\b", ptxt))
    except Exception:
        ptxt, ok_cli = "", False
    if not ok_cli:
        out["error"] = ("当前 victory.exe 不支持 warm 命令。"
                        f"预检：{(ptxt or '').strip()[:160] or '无输出'}")
        return out
    tail: list[str] = []
    total_box = {"n": 0}
    try:
        proc = subprocess.Popen(
            args, cwd=str(Path(exe).parent), env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, creationflags=flags)
    except Exception as e:
        out["error"] = f"启动 warm 失败：{type(e).__name__}: {e}"
        return out

    def pump():
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", "ignore").rstrip()
                if not line:
                    continue
                tail.append(line)
                del tail[:-40]
                # 首行：83555 pipelines known, 348 made before (...), 0 bad; 1724 to make, 6 processes
                m = re.search(r"(\d+)\s+pipelines known", line)
                if m:
                    out["known"] = int(m.group(1))
                m = re.search(r";\s*(\d+)\s+to make", line)
                if m:
                    total_box["n"] = int(m.group(1))
                    out["target"] = total_box["n"]
                m = re.search(r"(\d+)\s+made in\s+([\d.]+)\s+s", line)
                if m:
                    out["made"] = int(m.group(1))
        except Exception:
            pass

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    last_done, last_move = out["before"], time.time()
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            out["cancelled"] = True
            try:
                subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=flags,
                               timeout=8)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            break
        now = time.time()
        cur = count_lines(done_file)
        if cur != last_done:
            last_done, last_move = cur, now
        if progress is not None:
            try:
                progress(cur, total_box["n"],
                         f"管线预热 {cur:,} / {total_box['n']:,}" if total_box["n"]
                         else f"管线预热 {cur:,} 条")
            except Exception:
                pass
        if stall_timeout and now - last_move > stall_timeout:
            try:
                subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=flags,
                               timeout=8)
            except Exception:
                pass
            out["error"] = f"warm 停滞超过 {int(stall_timeout)} 秒，已结束"
            break
        time.sleep(0.5)
    try:
        proc.wait(timeout=10)
    except Exception:
        pass
    reader.join(timeout=3)
    out["after"] = count_lines(done_file)
    out["made"] = max(0, out["after"] - out["before"])
    out["sec"] = round(time.time() - t0, 1)
    out["log_tail"] = tail[-12:]
    code = proc.returncode
    # 0 = 全做完；1 = 有 pipeline 让进程结束（引擎自己记账到 warm-bad.txt，不算失败）。
    out["ok"] = (code in (0, 1)) and not out["cancelled"] and bool(out["after"] >= out["before"])
    out["verified"] = bool(out["made"] > 0 or code == 0)
    if not out["ok"] and not out["error"]:
        out["error"] = f"warm 退出码 {code}"
    try:
        save_json(cache / ".warm_pipelines.json", {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "before": out["before"], "after": out["after"],
            "made": out["made"], "sec": out["sec"], "cmd": out["cmdline"]})
    except Exception:
        pass
    return out


def warm_cache(root: Path, progress: Optional[Callable[[int, int, str], None]] = None,
               cancel: Optional[threading.Event] = None, game_dir=None,
               exe_path=None, jobs: int = 0, extra_env: Optional[dict] = None,
               layer=None, cache_root=None) -> dict:
    """兼容旧调用：一律走原生 shader 预热（优先 shaders 写缓存）。"""
    return native_shader_cache(root, game_dir=game_dir, exe_path=exe_path,
                               progress=progress, cancel=cancel, jobs=jobs,
                               extra_env=extra_env, layer=layer,
                               cache_root=cache_root)


# 键位

# 启动器、引擎 keymap 与 HUD 贴图共用 key_bindings.py 的 24 动作真源。
# 每个动作恰好一个引擎输入；不再手工维护可能互相漂移的三张表。
GAME_BINDINGS = kb.GAME_BINDINGS
BUTTON_LABELS = kb.BUTTON_LABELS
HUD_ICON_ACTIONS = kb.HUD_ICON_ACTIONS
_ENGINE_ACTION = {action: spec["engine"] for action, spec in GAME_BINDINGS.items()}
PAD_LETTERS = kb.PAD_LETTERS
VK_OPTIONS = kb.VK_OPTIONS

# Windows 虚拟键码。普通字母还会按 PAD_LETTERS 再过滤一次。
_VK_CODE = {
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    "Up": 38, "Down": 40, "Left": 37, "Right": 39,
    "Space": 32, "Enter": 13, "Esc": 27, "Tab": 9, "Backspace": 8,
    "Shift": 16, "Ctrl": 17, "Alt": 18,
    **{f"F{i}": 111 + i for i in range(1, 13)},
}

# engine 的 gameinput.rs 只上报左右修饰键（0xA0–0xA5），并明确过滤掉
# 通用 0x10–0x12；只写 16/17 会导致 Shift/Ctrl 在游戏里完全没反应。
# 这里展开成左右两个键码，引擎的 160,161=L3 多键语法会任一命中。
_VK_MULTI = {
    "Shift": (0xA0, 0xA1),   # LShift, RShift
    "Ctrl": (0xA2, 0xA3),    # LCtrl, RCtrl
    "Alt": (0xA4, 0xA5),     # LAlt, RAlt
}


def engine_key_codes(key: str) -> list[int]:
    """返回某个界面键名要写进引擎 keymap 的全部虚拟键码。"""
    key = str(key or "").strip()
    if key in _VK_MULTI:
        return list(_VK_MULTI[key])
    code = _VK_CODE.get(key)
    return [code] if code is not None else []


def normalize_game_keys(raw: dict, legacy: bool = False):
    return kb.normalize_game_keys(raw, legacy)


def validate_game_keys(raw: dict) -> list[str]:
    return kb.validate_game_keys(raw)


def engine_keymap_text(game_keys: dict, mouse_enabled: bool = False) -> str:
    """由唯一真源生成引擎实际读取的 虚拟键码=动作名 keymap。"""
    lines = [
        "# Victory keymap for victory.exe gameinput — 虚拟键码=动作名",
        "# 由启动器从 key_bindings.py 自动生成；HUD 与界面使用同一份绑定。",
    ]
    triggers = False
    for name, engine_act in _ENGINE_ACTION.items():
        key = str((game_keys or {}).get(name) or "").strip()
        if not key:
            continue
        if engine_act in ("RT", "LT") and key in ("Mouse1", "Mouse2"):
            triggers = True
            continue
        # pad_key() 会把白名单以外的 A-Z 返回 0；不写这种死键。
        if len(key) == 1 and key.isascii() and key.isalpha() and key not in PAD_LETTERS:
            continue
        codes = engine_key_codes(key)
        if not codes:
            continue
        lines.append(",".join(str(c) for c in codes) + f"={engine_act}")
    if triggers:
        lines.append("MOUSE_TRIGGERS=1")
    lines.append("MOUSE_RIGHT=" + ("1" if mouse_enabled else "0"))
    return "\n".join(lines) + "\n"


DEFAULT_KEYS = {
    "hotkeys": {"launch": "F5", "update": "F6", "save": "F7", "check": "F8"},
    "game": kb.default_game_keys(),
    "pass_env": True,
    "schema": 36,
}

HOTKEY_OPTIONS = [f"F{i}" for i in range(1, 13)] + ["Ctrl+F1", "Ctrl+F2"]


if __name__ == "__main__":
    try:
        from ui_app import main
    except Exception:
        traceback.print_exc()
        input("启动器界面加载失败，回车退出…")
        raise SystemExit(1)
    main()

