#!/usr/bin/env python3
# coding: utf8
"""图形界面：VIctory 便携启动器。

只用标准库 tkinter；有 Pillow 时用真图做横幅/图标，没有就退化成纯色，不会崩。
"""

from __future__ import annotations

from typing import Optional

import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
import tkinter as tk
from tkinter import ttk
import tkinter.font as tkfont

import victory_launcher as core
import d3d12_runtime
import hwcheck
import envcheck
import fg_support as fg
import nvidia_fg
import power_plan
import game_key_prompts
import save_library
import achievements
import nvidia_sdk_scan as nvscan
import graphics_guard
import exclusivity
import global_hotkey
import mouse_unlock
import download_progress
import xess_runtime
import download_manager as dlman
import hardware_autoconfig
import play_log_diag
import pagefile_setup
import nvidia_sdk_install
import amd_fsr_install
import trainer_bridge as trainer
import game_state
import save_mover
import play_stats
import victory_compat
import image_compat
from victory_launcher import (
    ACCENT, ACCENT2, APP_VERSION, BG, BG2, BG3,
    GAME_BODY_LINK, GAME_BODY_QUARK_LINK,
    GAME_EXE_LINK, GAME_EXE_NAME, GOLD, GREEN, LINE, RED, TXT, TXT2, TXT3, TITLE_IDS,
    LOG, app_dir, asset, clean_path, compat_path, dll_version,
    has_agility_exports, human_size, inject_save, load_json, long_path, now_stamp,
    portable_root, probe_dir,
    is_forbidden_data_root,
    save_inventory, save_json, saves_root, sha256_file, write_toml, zip_dir,
    friendly_net_text, classify_exit_code, launch_manifest, parse_victory_log,
    payload_source_dir, pe_info, repair_runtime, runtime_layer_report,
    runtime_cache_root,
    GRAPHICS_DEFAULT, GRAPHICS_OUTPUTS, GRAPHICS_WINDOW_MAX,
    normalize_graphics, graphics_env, normalize_rtx_tune,
    rtx_play_args, rtx_runtime_env,
    RTX_COMPAT_DEFAULT, RTX_COMPAT_TUNE,
    is_bad_rtx_default, preheat_status,
)

W, H = 1260, 930
FOX_LAYER_MIN = core.FOX_LAYER_MIN  # 兼容旧引用；实际判定统一走 core.layer_kind
BRAND_NAME = "VIctory 启动器"

def physically_installed_ram_gb() -> float:
    """返回物理安装内存（含硬件保留），避免把 32GB 机器看成 29.7GB。"""
    if os.name != "nt":
        return 0.0
    try:
        import ctypes
        from ctypes import wintypes

        kb = ctypes.c_ulonglong(0)
        fn = ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory
        fn.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
        fn.restype = wintypes.BOOL
        if not fn(ctypes.byref(kb)) or not kb.value:
            return 0.0
        return float(kb.value) / (1024.0 * 1024.0)
    except Exception:
        return 0.0


def memory_status() -> dict:
    """返回物理内存/提交内存快照；读不到时返回空 dict，不阻断启动。"""
    if os.name != "nt":
        return {}
    try:
        import ctypes
        from ctypes import wintypes

        class _MEMSTATUS(ctypes.Structure):
            _fields_ = [("dwLength", wintypes.DWORD),
                        ("dwMemoryLoad", wintypes.DWORD),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        ms = _MEMSTATUS()
        ms.dwLength = ctypes.sizeof(_MEMSTATUS)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            return {}
        return {
            "total_phys_gib": ms.ullTotalPhys / (1024 ** 3),
            "avail_phys_gib": ms.ullAvailPhys / (1024 ** 3),
            "avail_commit_gib": ms.ullAvailPageFile / (1024 ** 3),
            "load_percent": int(ms.dwMemoryLoad),
        }
    except Exception:
        return {}


def is_fox_layer(path) -> bool:
    """cool_fox 的 Rust 移植层不导出 D3D12SDK；统一交给 core.layer_kind 判定。"""
    try:
        return core.layer_kind(Path(path))[0] == "fox"
    except Exception:
        return False

# cool_fox / VIctory-7900XTX 推荐的 Pareto 性能环境；用户已有同名变量时不覆盖。
FOX_ENV = {
    "VICTORY_AMBIENT_AIR": "1.5",
    "VICTORY_TEXTURE_NO_WAIT": "1",
    "VICTORY_CARD_REHASH_RUNS": "1",
    "VICTORY_JOIN_COPIES": "1",
    "VICTORY_INDIRECT_WINDOW": "1",
    "VICTORY_RELAY_COPY": "1",
    "VICTORY_CARD_STEPS": "2",
    "VICTORY_INDIRECT_BATCH": "2",
    "VICTORY_MAP_THREADS": "1",
    "VICTORY_CARD_AWAKE": "1",
    "VICTORY_SHOW_AFTER": "1",
    "VICTORY_AMBIENT": "0.8",
    "VICTORY_THIN": "1",
    "VICTORY_JOIN_PARTS": "8",
    "VICTORY_UPLOAD_AHEAD": "1",
    "VICTORY_LEVELS_ON_DEMAND": "1",
    "VICTORY_CARD_BUFFERS_MIN_KB": "64",
}

BANNER_H = 146
TITLEBAR_H = 38
LOG_H = 118
SIDEBAR_W = 202
UI_VER = 4
UI_SCALE = 1.0           # 导航、按钮、卡片保持原来的紧凑尺寸
FONT_SCALE = 1.06        # 字体只轻微放大，避免导航显得臃肿

NAV = [
    ("launch", "启动游戏", "▶"),
    ("trainer", "修改器", "⚙"),
    ("video", "画质与性能", "▦"),
    ("hw", "配置体检", "▦"),
    ("save", "存档库", "▣"),
    ("ach", "成就", "●"),
    ("keys", "键位设置", "⌨"),
    ("settings", "设置和关于", "☰"),
]

# 长页面的下滑提示；只有内容确实超出一屏的页面才写。
SCROLL_HINTS = {
    "video": "",  # 画质页改用前三次浮层，避免与浮层重复
    "settings": "下面还有内容",
}

# 启动时只建“启动游戏”一页；其余页面首次点导航时再建，避免 10 页一次性
# 构建把主窗口卡成 2~4 秒的黑屏/白屏。
PAGE_BUILDERS = {
    "launch": "_page_launch",
    "trainer": "_page_trainer",
    "video": "_page_video",
    "hw": "_page_hw",
    "save": "_page_save",
    "ach": "_page_achievements",
    "keys": "_page_keys",
    "settings": "_page_settings",
}


NVIDIA_SDK_DLLS = ("sl.interposer.dll", "sl.common.dll", "sl.dlss.dll",
                   "sl.dlss_g.dll", "sl.reflex.dll", "sl.pcl.dll",
                   "nvngx_dlss.dll", "nvngx_dlssg.dll")
AMD_FSR_FILES = {
    "amd_fidelityfx_loader_dx12.dll":
        "e2191d3c0828be45eb8affd4e3ec0378f2293adc345b772a7170edcf3b021ecb",
    "amd_fidelityfx_framegeneration_dx12.dll":
        "e6843252f58b0341a0d80f6a20bc0d840643ee95bc48c22cac08745344577bb6",
}

# XeSS 的内置回退清单。发布包外部 assets 被旧版覆盖、或单文件
# 解压目录里只剩旧清单时，不能让“安装/修复 XeSS 运行库”直接弹“清单缺失”。
# 这个条目与 assets/payload_manifest.json 的 xess-runtime 完全一致；先尝试
# 本地 payload，再走 Intel 官方 SDK 保底，所有文件仍做 SHA-256 校验。
XESS_COMPONENT = {
    "id": "xess-runtime",
    "file": "payload/xess_runtime.zip",
    "dest": "xess_runtime.zip",
    "size": 13450570,
    "sha256": "afc35ba70d7c6882d5aa0306c7ced0bbbb2a8c25718d16b5575cbfd2a9b510d2",
    "urls": [
        # 单机版不联网下载：把 xess_runtime.zip 放进 payload 目录就行。
        # 想走网络下载，在这里加一条能直接下到这个 zip 的地址。
    ],
    "root": "RTXMFG-XeSS",
    "files_sha256": {
        "libxess_fg.dll":
            "ec5e0c65e075570c6ede72618bb666d0be0c2e10b2ea9762c0fe8cb8e375ab27",
        "libxell.dll":
            "d2030dcd694fda8f2ec7e044b13e6db8f0b56d4ba9113a5efad334e3f3ded8c7",
    },
    "fallback_sdk": {
        "name": "XeSS_SDK_3.0.2.zip",
        "size": 76839749,
        "sha256": "88b8a373f30e33f3558a77a93e634f11b8132fc3047ea1a8edeead32b8471990",
        "urls": [
            "https://gh-proxy.com/https://github.com/intel/xess/releases/download/v3.0.2/XeSS_SDK_3.0.2.zip",
            "https://gh-proxy.org/https://github.com/intel/xess/releases/download/v3.0.2/XeSS_SDK_3.0.2.zip",
            "https://ghfast.top/https://github.com/intel/xess/releases/download/v3.0.2/XeSS_SDK_3.0.2.zip",
            "https://github.com/intel/xess/releases/download/v3.0.2/XeSS_SDK_3.0.2.zip",
        ],
    },
}
# MFGUnlocker 单独组件。旧逻辑只装 XeSS，导致
# “XeSS 已就位，跳过安装；当前未找到 MFGUnlocker.dll”死循环。
MFG_COMPONENT = {
    "id": "mfg-unlocker",
    "file": "payload/mfg_unlocker.zip",
    "dest": "mfg_unlocker.zip",
    "size": 5334929,
    "sha256": "e002d624e3e7ba5cedab7211043c096fe8f555c30ff43500235a0686c7893f22",
    "urls": [
        # 同上：放 payload 目录，或者自己填一个下载地址。
    ],
    "root": "mfg-unlocker",
    "files_sha256": {
        "MFGUnlocker.dll":
            "a9b1c01727fa72763bef8f604e44ec165ce1c98272de00719572b766a11cf28f",
    },
}

DEFAULT_CFG = {
    "game_dir": "",
    "console": "series-x",
    "console_auto": True,
    "unimplemented": "trap",
    "relay": "off",
    "log": "info",
    "experimental_perf": False,
    "auto_detect": True,
    "warm_skip": False,
    "fullscreen_mode": "ask",
    "graphics": dict(GRAPHICS_DEFAULT),
    "win10_compat": "auto",
    # 外部插帧（AFMF 2 / LSFG）与 Win10 进程级优化
    "external_fg": {"mode": "off", "multiplier": 2,
                    "borderless": True, "auto_hotkey": False},
    "fsr": "off",
    "win10_tweaks": {"boost": True, "gamedvr_off": False, "mpo_fix": False},
    # NVIDIA 分支默认稳定档（relay=0）；只有用户明确勾选才启用 relay=2 性能档
    "nvidia_perf_relay": False,
    "links": {"body": GAME_BODY_LINK, "exe": GAME_EXE_LINK},
    # 默认开启鼠标视角。以前默认 False 会写 MOUSE_RIGHT=0，
    # 引擎就不把鼠标映射到右摇杆，进游戏后完全不能转视角。
    "mouse": {"enabled": True, "sens": 0.02, "toggle": True,
              "global_unlock": True, "unlock_hotkey": "F10"},
    "hotkeys": {"launch": "F5", "save": "F7", "check": "F8"},
    "rtx_tune": dict(core.RTX_TUNE_DEFAULT),
    "rtx_compat": True,
    "rtx_fg_mode": "ask",
    "rtx_warm_intro": False,
    "first_run": True,
    "first_run_tip_190": True,
    # 画质页前三次进入的浮层提示计数
    "ui_tips": {"video_scroll": 0},
}


# 分支 catalog 的 VICTORY_ 只允许这些“表现/显存”键；relay/窗口注入等
# 会改启动生命周期或绕过启动器安全策略的键一律忽略。
LAYER_ENV_SAFE_KEYS = {
    "VICTORY_QUEUE2", "VICTORY_INDIRECT_WINDOW", "VICTORY_TEXTURE_NO_WAIT",
    "VICTORY_TEXTURE_STAGE_MB", "VICTORY_TEXTURE_STAGE_MS",
    "VICTORY_EARLY_TEXTURES_MS", "VICTORY_PAGE_WRITES",
    "VICTORY_STALE_TEXTURES", "VICTORY_TEXTURE_BUDGET_MB",
    "VICTORY_CARD_BUFFERS_MIN_MB", "VICTORY_CARD_BUFFERS_MB",
    "VICTORY_D3D12_DRED", "VICTORY_D3D12_DEBUG",
    "VICTORY_FSR_4K", "VICTORY_FIDELITYFX_DIR",
    "VICTORY_BVH_BUILDER", "VICTORY_AMBIENT_RT", "VICTORY_AMBIENT",
    "VICTORY_THIN", "VICTORY_JOIN_PARTS", "VICTORY_PORT_CONSTANTS",
    "VICTORY_PORT_CBV", "VICTORY_OUTPUT", "VICTORY_WINDOW_MAX",
    "VICTORY_RENDER_SCALE", "VICTORY_FFX_SCALE", "VICTORY_FRAME_INTERVAL_MS",
    "VICTORY_TITLE_FPS", "VICTORY_MIP_DROP", "VICTORY_VRAM_BUDGET_MB",
    # NVIDIA 分支 / DLSS / 插帧
    "VICTORY_RELAY", "VICTORY_RELAY_COPY", "VICTORY_WIDE_BACK", "VICTORY_LATE_WAIT",
    "VICTORY_CARD_REHASH_RUNS", "VICTORY_JOIN_COPIES", "VICTORY_CARD_STEPS",
    "VICTORY_CARD_AWAKE", "VICTORY_CARD_BUFFERS_MIN_KB", "VICTORY_INDIRECT_BATCH",
    "VICTORY_MAP_THREADS", "VICTORY_SHOW_AFTER", "VICTORY_UPLOAD_AHEAD",
    # mandy/leonida 的 play.ps1 每次都下发它（0 = 不抬标题线程优先级）
    "VICTORY_TITLE_PRIORITIES",
    "VICTORY_LEVELS_ON_DEMAND",
    "VICTORY_WC_NO_BACK", "VICTORY_WC_NO_BACK_MIN_KB", "VICTORY_SOFT_VIEWS",
    "VICTORY_ASYNC_SUBMIT", "VICTORY_WATER_LIGHT", "VICTORY_MFG_UNLOCKER",
    "VICTORY_TEXTURE_POOL", "VICTORY_RIPE_BLOCKS", "VICTORY_TEXTURE_CATCHUP",
    "VICTORY_PRELUDE_UPLOADS", "VICTORY_SHOW_NEW_LATER", "VICTORY_POOL_SMALL",
    "VICTORY_TABLED_REREAD", "VICTORY_QUEUE_HOST_TEXTURES", "VICTORY_HEAP_SYNC_FIRST",
    "VICTORY_SYNC_IN_PLACE", "VICTORY_SPANS_QUICK", "VICTORY_SYNC_FINE",
    "VICTORY_HEAP_SYNC_AT_SUBMIT", "VICTORY_AMBIENT_AIR", "VICTORY_AMBIENT_SPECULAR",
    "VICTORY_EARLY_DEPTH", "VICTORY_LEAVE_OUT", "VICTORY_PIPELINE_BOOK",
    "VICTORY_HELPER_PRIORITY", "VICTORY_TEXSPK_PASS_MS", "VICTORY_PASSES_HOT",
    "VICTORY_BUDGET_PACK", "VICTORY_SLOT_EVICT", "VICTORY_ALLOCATOR_TRIM",
    "VICTORY_RENDER_1080P", "VICTORY_FSR_FRAMEGEN",
    "VICTORY_DLSS", "VICTORY_DLSS_MODE", "VICTORY_DLSS_PRESET",
    "VICTORY_FRAMEGEN", "VICTORY_FRAMEGEN_X", "VICTORY_FRAMEGEN_HUDLESS",
    "VICTORY_STREAMLINE_DIR", "VICTORY_NATIVE_1440P", "VICTORY_TEXTURE_ROOM_PERCENT",
}

# 离线启动时，Scarlett 分支仍要带上原包 start.bat
# 的显存/纹理参数；否则会退回默认路径，典型表现就是有声音但黑屏。
KNOWN_LAYER_ENV = {
    "scarlett-fox": {
        "VICTORY_QUEUE2": "1",
        "VICTORY_INDIRECT_WINDOW": "1",
        "VICTORY_TEXTURE_NO_WAIT": "1",
        "VICTORY_TEXTURE_STAGE_MB": "1024",
        "VICTORY_TEXTURE_STAGE_MS": "900",
        "VICTORY_EARLY_TEXTURES_MS": "250",
        "VICTORY_PAGE_WRITES": "slots",
        "VICTORY_STALE_TEXTURES": "overlap",
        "VICTORY_TEXTURE_BUDGET_MB": "9500",
        "VICTORY_CARD_BUFFERS_MIN_MB": "1",
        "VICTORY_CARD_BUFFERS_MB": "256",
        "VICTORY_D3D12_DRED": "light",
    },
}
# leonida：清单里 env.console 也是 series-x（它的 CLI 默认值同样是 SeriesX）；
# 这里给一份离线保底，避免清单缺失时掉到用户选的 series-s。
KNOWN_LAYER_CONSOLE = {"scarlett-fox": "series-x", "leonida": "series-x"}
NVIDIA_LAYER_ID = "nvidia"
# 运行时目录里出现了第二种运行时。victory 系列是 fox 系 fork（命令行
# run/play + victory.toml + VICTORY_ 环境变量）；leonida 是 mandy /
# Leonida Continued 编出来的运行时（run <exe> --console ... --execute，
# 配置走 [paths] 的 leonida.toml，环境变量 LEONIDA_，但作者显式保留了
# VICTORY_ 作为别名）。两者命令行同形，差别在“谁管画质/键帽/设置文件”，
# 所以启动链里按 engine 分支，不能按分支 id 硬编码。
LEONIDA_LAYER_ID = "leonida"
ENGINE_LEONIDA = "leonida"
ENGINE_VICTORY = "victory"
LEONIDA_EXE_NAMES = ("leonida.exe",)


def layer_engine(layer, exe=None) -> str:
    """判定分支用哪种运行时：catalog 的 engine 优先，其次 exe 名，最后按 id。

    catalog 里有 engine 时按它判定；清单没这条
    时不能让界面把 leonida 当 victory 启动，因此再看 exe 名和分支 id。
    """
    eng = str((layer or {}).get("engine") or "").strip().lower()
    if eng in (ENGINE_LEONIDA, ENGINE_VICTORY):
        return eng
    try:
        name = Path(str(exe or (layer or {}).get("exe") or "")).name.lower()
    except Exception:
        name = ""
    if name in LEONIDA_EXE_NAMES:
        return ENGINE_LEONIDA
    if str((layer or {}).get("id") or "").strip().lower() == LEONIDA_LAYER_ID:
        return ENGINE_LEONIDA
    return ENGINE_VICTORY
# 来自 VIctory-NVIDIA-main/scripts/play-foxhound.ps1 的表现/显存档。
# relay/relay-copy/wide-back 不再写进分支元数据：relay=2 是已知 0xC0000005
# 触发项，是否启用改由用户配置 nvidia_perf_relay 明确决定。
NVIDIA_LAYER_ENV = {
    # list/thin.rs 只认精确的 "1"；旧值 "0" 会关闭精简 list，日志里
    # THIN=0 时 list 提交线程退化，是现场帧率偏低的原因之一。
    "VICTORY_THIN": "1",
    "VICTORY_JOIN_PARTS": "8",
    "VICTORY_CARD_REHASH_RUNS": "1",
    "VICTORY_JOIN_COPIES": "1",
    "VICTORY_CARD_STEPS": "2",
    # 回到原版 1.4.3 日志头的值；旧版的无条件 1080P/THIN=1/
    # CARD_AWAKE=0/TEXTURE_CATCHUP=1 是 3.0 fps 与画面不全的直接差异。
    "VICTORY_CARD_AWAKE": "1",
    "VICTORY_HELPER_PRIORITY": "1",
    "VICTORY_TEXSPK_PASS_MS": "8",
    "VICTORY_PASSES_HOT": "1",
    "VICTORY_BUDGET_PACK": "1",
    "VICTORY_SLOT_EVICT": "1",
    "VICTORY_ALLOCATOR_TRIM": "1",
    "VICTORY_WIDE_BACK": "1",
    "VICTORY_CARD_BUFFERS_MIN_KB": "64",
    "VICTORY_INDIRECT_WINDOW": "1",
    "VICTORY_INDIRECT_BATCH": "2",
    "VICTORY_UPLOAD_AHEAD": "1",
    "VICTORY_SHOW_AFTER": "1",
    "VICTORY_MAP_THREADS": "1",
    "VICTORY_WC_NO_BACK": "1",
    "VICTORY_WC_NO_BACK_MIN_KB": "1024",
    "VICTORY_SOFT_VIEWS": "copies",
    "VICTORY_TEXTURE_POOL": "1",
    "VICTORY_RIPE_BLOCKS": "0",
    "VICTORY_TEXTURE_NO_WAIT": "1",
    "VICTORY_TEXTURE_CATCHUP": "0",
    "VICTORY_TEXTURE_STAGE_MS": "16",
    "VICTORY_LEVELS_ON_DEMAND": "0",
    "VICTORY_PRELUDE_UPLOADS": "1",
    "VICTORY_SHOW_NEW_LATER": "1",
    "VICTORY_POOL_SMALL": "0",
    "VICTORY_TABLED_REREAD": "1",
    "VICTORY_QUEUE_HOST_TEXTURES": "0",
    "VICTORY_HEAP_SYNC_FIRST": "1",
    "VICTORY_SYNC_IN_PLACE": "1",
    "VICTORY_SPANS_QUICK": "1",
    "VICTORY_SYNC_FINE": "1",
    "VICTORY_HEAP_SYNC_AT_SUBMIT": "1",
    "VICTORY_AMBIENT": "0.8",
    "VICTORY_AMBIENT_AIR": "1.5",
    "VICTORY_AMBIENT_SPECULAR": "1",
    "VICTORY_EARLY_DEPTH": "1",
    "VICTORY_PIPELINE_BOOK": "1",
    "VICTORY_ASYNC_SUBMIT": "1",
}
KNOWN_LAYER_ENV[NVIDIA_LAYER_ID] = NVIDIA_LAYER_ENV
KNOWN_LAYER_CONSOLE[NVIDIA_LAYER_ID] = "series-x"


def safe_layer_env(raw) -> dict:
    """白名单 + 长度/换行校验，防止外部清单的脏值把子进程环境搞崩。"""
    out = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        key = str(k or "").strip()
        if key not in LAYER_ENV_SAFE_KEYS:
            continue
        val = str(v or "").strip()
        if not val or len(val) > 96 or "\n" in val or "\r" in val:
            continue
        out[key] = val
    return out


def mouse_launch_env(mouse_cfg, log=None) -> dict:
    """把设置页的鼠标配置翻译成引擎环境变量。

    关闭鼠标时 WARP/TOGGLE/HIDE/RATE/CAPTURE 必须全部为 0，
    不能再出现“MOUSE=0 但 WARP=1”的半关闭状态；灵敏度上限 5.0，
    数值原样下发，不做界面 5 = 引擎 0.5 的隐式换算。
    """
    m = mouse_cfg if isinstance(mouse_cfg, dict) else {}
    on = bool(m.get("enabled"))
    out = {
        "VICTORY_MOUSE": "1" if on else "0",
        "VICTORY_MOUSE_CAPTURE": "1" if on else "0",
    }

    def _sens(key, default):
        try:
            val = float(m.get(key, default) if m.get(key) is not None else default)
            if not math.isfinite(val) or val <= 0 or val > 5.0:
                raise ValueError(f"out of range {val}")
            return f"{val:.3f}"
        except Exception as e:
            if callable(log):
                log(f"鼠标 {key}={m.get(key)!r} 非法（{e}），回退默认 {default:.3f}。",
                    "warn")
            return f"{float(default):.3f}"

    out["VICTORY_MOUSE_SENS"] = _sens("sens", 0.080)
    out["VICTORY_MOUSE_MENU_SENS"] = _sens("menu_sens", 0.200)
    if on:
        out["VICTORY_MOUSE_WARP"] = "1"
        out["VICTORY_MOUSE_TOGGLE"] = "1" if m.get("toggle", True) else "0"
        out["VICTORY_MOUSE_HIDE"] = "1" if m.get("hide", True) else "0"
        out["VICTORY_MOUSE_RATE"] = "1" if m.get("rate", True) else "0"
    else:
        # 只关相机不够：warp/clip 仍会把光标拉回中心，拖动窗口会持续下漂。
        out["VICTORY_MOUSE_WARP"] = "0"
        out["VICTORY_MOUSE_TOGGLE"] = "0"
        out["VICTORY_MOUSE_HIDE"] = "0"
        out["VICTORY_MOUSE_RATE"] = "0"
    out["VICTORY_KBM_GTA"] = "1" if m.get("kbm_gta", True) else "0"
    out["VICTORY_PC_KEYCAPS"] = "1" if m.get("pc_keycaps", True) else "0"
    return out


VK_DISPLAY = {
    "Mouse1": "鼠标左键", "Mouse2": "鼠标右键", "Mouse3": "鼠标中键",
    "Mouse4": "侧键1", "Mouse5": "侧键2",
    "Space": "空格", "Shift": "Shift", "Ctrl": "Ctrl", "Alt": "Alt", "Esc": "Esc", "Tab": "Tab",
    "Up": "方向↑", "Down": "方向↓", "Left": "方向←", "Right": "方向→",
}
VK_DISPLAY_REV = {v: k for k, v in VK_DISPLAY.items()}

NO_GAME_TEXT = "没有找到游戏文件"
BUG_LIMIT = 3
BUG_MAX_CHARS = 200
DM_MAX_CHARS = 20          # 一条弹幕最多 20 字
DM_PER_MIN = 1             # 1 分钟 1 条
DM_PER_DAY = 50            # 一天最多 50 条
DM_LIFE_MS = 10000         # 飘 10 秒慢慢消散


def apply_ui_scale(scale: float) -> float:
    """按屏幕可用高度整体缩放界面（0.82~1.0）。

    小屏笔记本（1366×768 / 1280×720）上旧版只是把 1260×930 的窗口压小，
    字号、按钮、行高都不变，结果文字被裁、按钮挤在一起。这里同步缩放
    UI_SCALE / FONT_SCALE 以及标题栏、横幅、日志面板的固定高度，
    窗口和内容一起收，视觉比例保持不变。
    """
    global UI_SCALE, FONT_SCALE, BANNER_H, TITLEBAR_H, LOG_H
    try:
        s = float(scale)
    except Exception:
        s = 1.0
    s = max(0.82, min(1.0, s))
    UI_SCALE = round(s, 3)
    FONT_SCALE = round(1.06 * (0.55 + 0.45 * s), 3)   # 字体只收 45%，避免小屏字太小
    # 横幅是装饰性的，窄屏上比正文更该缩：0.9 以下再打八二折
    BANNER_H = int(round(146 * s * (1.0 if s >= 0.9 else 0.82)))
    TITLEBAR_H = int(round(38 * s))
    # 日志面板在窄屏上最该让位：0.9 以下压到 62%，把高度让给启动参数和按钮区
    LOG_H = int(round(118 * (s if s >= 0.9 else 0.62)))
    return UI_SCALE


def requested_ui_scale() -> float:
    """--ui-scale=0.9 或环境变量 VICTORY_UI_SCALE 强制指定缩放；默认自动。"""
    val = ""
    for a in sys.argv:
        if a.startswith("--ui-scale="):
            val = a.split("=", 1)[1]
    if not val:
        val = os.environ.get("VICTORY_UI_SCALE", "")
    try:
        if val:
            return max(0.82, min(1.0, float(val)))
    except Exception:
        pass
    return 0.0


_FONT_CACHE: dict = {}


def font(size: int = 10, bold: bool = False):
    face = "Microsoft YaHei UI"
    # 负数字号 = 像素单位，不随系统 DPI 放大；这里按界面比例统一放大。
    px = -max(8, int(round(size * 1.333 * FONT_SCALE)))
    root = getattr(tk, "_default_root", None)
    if root is None:
        return (face, px, "bold" if bold else "normal")
    # Tk 9 每次把 (family, size, weight) 元组传给 create_text 都要
    # 重新解析字体；22 个导航按钮累计 300ms+。同一窗口内共用命名 Font 后
    # 单次 create_text 从约 10ms 降到 0.1ms。
    key = (id(root), px, bool(bold))
    f = _FONT_CACHE.get(key)
    if f is None:
        try:
            f = tkfont.Font(root=root, family=face, size=px,
                            weight="bold" if bold else "normal")
            _FONT_CACHE[key] = f
        except Exception:
            return (face, px, "bold" if bold else "normal")
    return f


def mono(size: int = 9) -> tuple:
    return ("Consolas", -max(7, int(round(size * 1.333 * (1.0 + (FONT_SCALE - 1.0) * 0.7)))))


def round_rect(cv: tk.Canvas, x1, y1, x2, y2, r=10, **kw):
    pts = [
        x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2 - r,
        x2, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r,
        x1, y1 + r, x1, y1,
    ]
    return cv.create_polygon(pts, smooth=True, **kw)


class SlimScrollbar(tk.Canvas):
    """V1.7.6 右侧竖向滚动条：细轨道 + 圆角滑块，支持拖动/点轨道翻页。

    只做竖向，不创建横向滚动条；内容超宽时由页面自己换行/压缩。
    """

    def __init__(self, master, host, width=10, bg=BG):
        self.host = host
        self.w = int(width * UI_SCALE)
        super().__init__(master, width=self.w, bg=bg, highlightthickness=0, bd=0,
                         cursor="arrow")
        self.first = 0.0
        self.last = 1.0
        self._drag_off = None
        self._hover = False
        # 滚动条显隐与重绘都合并到 idle。滚动时 yscrollcommand
        # 每秒会回调几十次，之前每次都 grid()/grid_remove()+delete("all")，
        # 会把布局管理器一起拖进每一帧，直接造成拖动条卡顿。
        self._visible = False
        self._draw_job = None
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Configure>", lambda e: self._schedule_draw())

    def _schedule_draw(self):
        if self._draw_job is not None:
            return
        try:
            self._draw_job = self.after_idle(self._draw_scheduled)
        except Exception:
            self._draw_job = None

    def _draw_scheduled(self):
        self._draw_job = None
        try:
            if not self.winfo_exists():
                return
            self._draw()
        except Exception:
            pass

    def _set_visible(self, need: bool):
        need = bool(need)
        if need == self._visible:
            return
        self._visible = need
        # 不再 grid()/grid_remove()。滚动条列一增一减会让整个
        # SmoothScrollHost 重新布局，连带 content 里 12 个页面全部重排，
        # 切页/滚动都会卡 300ms 以上。列固定占位，不需要时只清空画布。
        self._schedule_draw()

    def set_view(self, first, last):
        try:
            self.first = max(0.0, min(1.0, float(first)))
            f2 = max(0.0, min(1.0, float(last)))
            self.last = max(self.first, f2)
        except Exception:
            self.first, self.last = 0.0, 1.0
        self._set_visible((self.last - self.first) < 0.998)
        self._schedule_draw()

    def _track(self):
        h = max(1, self.winfo_height())
        return 3, max(4, h - 3)

    def _thumb(self):
        y1, y2 = self._track()
        span = max(1, y2 - y1)
        frac = max(0.02, self.last - self.first)
        th = max(int(30 * UI_SCALE), int(span * frac))
        top = int(y1 + span * self.first)
        if top + th > y2:
            top = max(y1, y2 - th)
        return top, top + th

    def _draw(self):
        self.delete("all")
        if self.last - self.first >= 0.998:
            return
        w = max(1, self.winfo_width())
        y1, y2 = self._track()
        # 轨道：细、低对比，不抢内容
        self.create_rectangle(w // 2 - 1, y1, w // 2 + 1, y2,
                              fill="#1b2230", outline="")
        t1, t2 = self._thumb()
        color = ACCENT if (self._drag_off is not None or self._hover) else "#7b5470"
        pad = 2
        round_rect(self, pad, t1, w - pad, t2, r=max(3, (w - 2 * pad) // 2),
                   fill=color, outline="")

    def _enter(self, _e=None):
        self._hover = True
        self.configure(cursor="hand2")
        self._schedule_draw()

    def _leave(self, _e=None):
        self._hover = False
        self.configure(cursor="arrow")
        self._schedule_draw()

    def _press(self, e):
        t1, t2 = self._thumb()
        if t1 <= e.y <= t2:
            self._drag_off = e.y - t1
        else:
            # 点轨道空白：直接翻一屏；拖动时完全不缓动，页面跟手走，
            # 避免“滑块已经到位、内容还在追”的拖影。
            page = max(0.05, self.last - self.first)
            target = self.first - page if e.y < t1 else self.first + page
            self.host.scroll_to_fraction(target, animate=False)
            self._drag_off = None
        self._schedule_draw()

    def _motion(self, e):
        if self._drag_off is None:
            return
        y1, y2 = self._track()
        t1, t2 = self._thumb()
        th = t2 - t1
        usable = max(1, (y2 - y1) - th)
        frac = max(0.0, min(1.0, (e.y - self._drag_off - y1) / usable))
        # 先移动滑块本身，页面内容由 host 在本次 idle 合并后只应用一次。
        # 这样鼠标事件再密，也不会每个事件都做一次全页布局。
        span = max(0.02, self.last - self.first)
        self.first = frac
        self.last = min(1.0, frac + span)
        self._schedule_draw()
        self.host.scroll_to_fraction(frac, animate=False)

    def _release(self, _e=None):
        self._drag_off = None
        self._schedule_draw()


class DarkScrollbar(tk.Canvas):
    """V2.4.1：深色细滚动条，替代 Windows 原生的浅色 ttk.Scrollbar。

    原生滚动条带上下箭头、浅灰底，和启动器的深色卡片完全不是一个风格。
    这里只画细轨道 + 圆角滑块，支持拖动、点轨道翻页；Listbox / Text 都能用，
    目标控件只需要实现 yview / yview_moveto。
    """

    def __init__(self, master, target, width=10, bg=BG2):
        self.target = target
        self.w = max(8, int(int(width) * UI_SCALE))
        super().__init__(master, width=self.w, bg=bg, highlightthickness=0, bd=0,
                         cursor="arrow")
        self.first = 0.0
        self.last = 1.0
        self._drag_off = None
        self._hover = False
        self._draw_job = None
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Configure>", lambda _e: self._schedule_draw())

    def _schedule_draw(self):
        if self._draw_job is not None:
            return
        try:
            self._draw_job = self.after_idle(self._draw_scheduled)
        except Exception:
            self._draw_job = None

    def _draw_scheduled(self):
        self._draw_job = None
        try:
            if self.winfo_exists():
                self._draw()
        except Exception:
            pass

    # ttk.Scrollbar 的 set() 兼容入口：Text/Listbox 可以直接把
    # yscrollcommand 绑到这里，不需要改调用方。
    def set(self, first, last):
        self.set_view(first, last)

    def set_view(self, first, last):
        try:
            self.first = max(0.0, min(1.0, float(first)))
            f2 = max(0.0, min(1.0, float(last)))
            self.last = max(self.first, f2)
        except Exception:
            self.first, self.last = 0.0, 1.0
        self._schedule_draw()

    def _track(self):
        h = max(1, self.winfo_height())
        return 4, max(5, h - 4)

    def _thumb(self):
        y1, y2 = self._track()
        span = max(1, y2 - y1)
        frac = max(0.02, self.last - self.first)
        th = max(int(30 * UI_SCALE), int(span * frac))
        top = int(y1 + span * self.first)
        if top + th > y2:
            top = max(y1, y2 - th)
        return top, top + th

    def _draw(self):
        self.delete("all")
        w = max(1, self.winfo_width())
        y1, y2 = self._track()
        # 轨道始终保留，避免滚动条出现/消失时列表宽度跳动。
        self.create_line(w // 2, y1, w // 2, y2, fill="#1b2230", width=2)
        if self.last - self.first >= 0.998:
            return
        t1, t2 = self._thumb()
        color = ACCENT if (self._drag_off is not None or self._hover) else "#7b5470"
        pad = 2
        round_rect(self, pad, t1, w - pad, t2,
                   r=max(3, (w - 2 * pad) // 2), fill=color, outline="")

    def _enter(self, _e=None):
        self._hover = True
        if self.last - self.first < 0.998:
            self.configure(cursor="hand2")
        self._schedule_draw()

    def _leave(self, _e=None):
        self._hover = False
        self.configure(cursor="arrow")
        self._schedule_draw()

    def _press(self, e):
        if self.last - self.first >= 0.998:
            return
        t1, t2 = self._thumb()
        if t1 <= e.y <= t2:
            self._drag_off = e.y - t1
        else:
            page = max(0.05, self.last - self.first)
            target = self.first - page if e.y < t1 else self.first + page
            self.target.yview_moveto(max(0.0, min(1.0, target)))
            self._drag_off = None
        self._schedule_draw()

    def _motion(self, e):
        if self._drag_off is None:
            return
        y1, y2 = self._track()
        t1, t2 = self._thumb()
        th = t2 - t1
        usable = max(1, (y2 - y1) - th)
        frac = max(0.0, min(1.0, (e.y - self._drag_off - y1) / usable))
        self.target.yview_moveto(frac)
        self._schedule_draw()

    def _release(self, _e=None):
        self._drag_off = None
        self._schedule_draw()


class SmoothScrollHost(tk.Frame):
    """整页顺滑竖向滚动容器。

    · 鼠标滚轮：60px/格，指数缓动，不瞬移；
    · 右侧 SlimScrollbar：拖动时直接跟手（不再二次缓动，避免拖影）；
    · 三处长页面底部有“下方还有内容”气泡提示；
    · 内容宽度永远等于视口宽度，scrollregion 只算高度，所以不可能出现横条。
    """

    def __init__(self, master, bg=BG, hint_text: str = ""):
        super().__init__(master, bg=bg)
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0,
                                 yscrollincrement=1)
        self._canvas.grid(row=0, column=0, sticky="nsew")
        self._bar = SlimScrollbar(self, self, width=12, bg=bg)
        self._bar.grid(row=0, column=1, sticky="ns", pady=(6, 6))
        self.content = tk.Frame(self._canvas, bg=bg)
        self._win = self._canvas.create_window((0, 0), window=self.content, anchor="nw")
        self._canvas.configure(yscrollcommand=self._sync_bar)
        self._target = 0.0
        self._anim = None
        self._refresh_after = None
        self._last_refresh_key = None
        # 直接滚动（滚轮/拖条/跳转）合并到 idle，只落一次 yview。
        # 以前每个 B1-Motion 都 update_idletasks()+DwmFlush()，鼠标事件一密
        # 就把主线程堵在布局/合成里，表现就是拖影和卡顿。
        self._pending_px = None
        self._scroll_job = None
        self._last_step_at = 0.0
        self._last_win_w = 0
        # 画布内窗口的高度一旦变化，Tk 会把窗口里所有叠放页面全部
        # 重新布局；切页时每换一个高度不同的页面就重排 12 页，实测单次
        # 300~600ms。这里只增不减，保持一个固定高度，切页只改 scrollregion。
        self._content_h = 3000
        self._content_applied = False
        # 页面不再 pack/unpack，也不再把全部页面同时映射；切页只
        # place 当前页、place_forget 旧页。Tk 每次重新 pack 都会把整页几百个
        # 控件重新算一遍几何（实测单次 0.3~4 秒）；place 不参与父 Frame 的
        # 几何传播，单页映射只重绘当前页，短页也不会漏出旧页内容。
        self._active_page = None
        # 非活动页停在画布视口上方 20000px 处。它仍然是 mapped，
        # Tk 会按真实宽度把整页控件布局算完；切页时只把它移到 y=0，不再
        # 重新排版。停在视口外则不会像“同位置叠放”那样从短页下面漏出来。
        self._park_y = -20000
        self._focus_saved = {}
        # 每页实际能拿 Tab 焦点的控件很少（输入框/按钮），缓存后
        # 切页只改这十几个，不再遍历并 configure 整页几百个 Label。
        self._focus_lists = {}
        # 第一次实际向下滚动时触发（用于懒建长页下半部分）；只触发一次。
        self.on_scroll = None
        self._hint_text = str(hint_text or "")
        # 固定在视口底部中央；只在内容确实还有下方时出现。
        self._hint = tk.Label(self, text=self._hint_text, bg="#2a2237", fg=GOLD,
                              font=font(9), padx=12, pady=5, bd=0,
                              highlightthickness=1, highlightbackground="#6b5a3a",
                              cursor="hand2")
        self._hint.bind("<Button-1>", lambda e: self.wheel(1.2))
        self._canvas.bind("<Configure>", self._on_canvas)
        self.content.bind("<Configure>", lambda e: self._schedule_refresh())


    def _view_h(self) -> int:
        try:
            return max(1, self._canvas.winfo_height())
        except Exception:
            return 1

    def _total_h(self) -> int:
        try:
            # 页面用 place 叠放，place 不参与父 Frame 的几何传播，
            # 因此内容高度必须取“当前可见页”的请求高度。
            page = getattr(self, "_active_page", None)
            if page is not None:
                h = int(page.winfo_reqheight())
                if h > 1:
                    return h
            # 优先用内容请求高度：不触发 bbox 的全量布局查询。只有内容还没
            # 完成第一次布局（reqheight<=1）时才退回 canvas bbox。
            h = int(self.content.winfo_reqheight())
            if h > 1:
                return h
            box = self._canvas.bbox("all")
            return int(box[3]) if box else 1
        except Exception:
            return 1

    def _max_px(self) -> int:
        return max(0, self._total_h() - self._view_h())

    def _walk_widgets(self, widget):
        yield widget
        try:
            for child in widget.winfo_children():
                yield from self._walk_widgets(child)
        except Exception:
            return

    _FOCUS_CLASSES = (tk.Entry, tk.Text, tk.Button, tk.Checkbutton,
                      tk.Radiobutton, tk.Listbox, tk.Scale, tk.Spinbox)

    def _set_page_focusable(self, page, enabled: bool):
        """叠放后隐藏页仍然 mapped，必须把它的 Tab 焦点关掉，
        否则 Tab 会跑到被盖住的页面控件上。恢复时写回原 takefocus。

        只处理实际可聚焦的控件并缓存；不再每次切页遍历整页
        几百个 Label 逐个 cget/configure（实测 36ms/22 次）。
        """
        if page is None:
            return
        try:
            items = self._focus_lists.get(page)
            if items is None:
                items = []
                for w in self._walk_widgets(page):
                    if not isinstance(w, self._FOCUS_CLASSES):
                        continue
                    try:
                        orig = w.cget("takefocus")
                    except Exception:
                        continue
                    if str(orig) == "0":
                        continue
                    items.append((w, orig))
                self._focus_lists[page] = items
            for w, orig in items:
                try:
                    w.configure(takefocus=orig if enabled else 0)
                except Exception:
                    continue
        except Exception:
            return

    def hide_page(self, page):
        if page is not None and page is not self._active_page:
            try:
                page.place_configure(y=self._park_y)
            except Exception:
                try:
                    page.place_forget()
                except Exception:
                    pass
            self._set_page_focusable(page, False)

    def show_page(self, page):
        """切换页面：活动页在 y=0，其余页停在视口外的 y=-20000。

        旧实现把 12 页全部 place 在 y=0 再 lift。短页面（设置/
        更新）高度不足视口时，下面的旧页会从空白区漏出来，表现为“串页”；
        滚动时 Tk 还会重绘所有叠放页，拖影和卡顿都消不掉。现在非活动页
        停在视口上方，既保持 mapped（几何已经算好，切页只移动不重排），
        又不会露出来。页面移入/移出用 place_configure，不触发 pack 的
        全量几何传播。
        """
        if page is None:
            return
        if page is self._active_page:
            try:
                page.place_configure(x=0, y=0, relwidth=1.0)
                page.lift()
            except Exception:
                pass
            try:
                page.after_idle(lambda p=page: p.event_generate("<Configure>"))
            except Exception:
                pass
            return
        old = self._active_page
        try:
            self._set_page_focusable(old, False)
            if old is not None and old is not page:
                old.place_configure(y=self._park_y)
            if not page.winfo_ismapped():
                page.place(x=0, y=0, relwidth=1.0)
            else:
                page.place_configure(x=0, y=0, relwidth=1.0)
            self._set_page_focusable(page, True)
            page.lift()
        except Exception:
            # 极端情况下退回 pack，保证页面至少能显示。
            try:
                page.pack(fill="both", expand=True)
            except Exception:
                pass
        self._active_page = page
        self._last_refresh_key = None
        self._schedule_refresh()
        # 页面可能在主窗还是 1x1 时构建，绑定 <Configure> 之前宽度
        # 就已经从 1 跳到最终值，之后不会再有 Configure，页面会一直按旧宽度排。
        # 只有页面宽度确实小于视口时才补发一次，已排好的页面不再重排。
        try:
            if page.winfo_width() + 2 < self._canvas.winfo_width():
                page.after_idle(lambda p=page: p.event_generate("<Configure>"))
        except Exception:
            pass

    def _on_canvas(self, e):
        # 宽度强制跟随视口；只有高度进入 scrollregion，因此不会有横向滚动。
        try:
            w = max(1, int(e.width))
            if w != self._last_win_w:
                self._last_win_w = w
                self._canvas.itemconfigure(self._win, width=w)
        except Exception:
            pass
        self._schedule_refresh()

    def _schedule_refresh(self):
        """合并同一轮布局里的多次 Configure，避免一次切页重复算 5~8 遍。"""
        if self._refresh_after is not None:
            return
        try:
            self._refresh_after = self.after_idle(self._do_scheduled_refresh)
        except Exception:
            self._refresh_after = None

    def _do_scheduled_refresh(self):
        self._refresh_after = None
        self.refresh()

    def refresh(self):
        try:
            w = max(1, self._canvas.winfo_width())
            h = max(1, self._total_h())
            view_h = self._view_h()
            # canvas 的 scrollregion 固定成一个足够高的虚拟高度，
            # 切页只更新滚动条比例和 _target，不 configure scrollregion /
            # itemconfigure height。Tk 一旦收到这两个配置，会把 content 里
            # 12 个叠放页面全部重新布局，单次 300~900ms，这是切页卡顿实际原因。
            need_h = max(int(h), int(view_h))
            if need_h > self._content_h:
                self._content_h = need_h + 200
            content_changed = False
            if not self._content_applied:
                self._content_applied = True
                content_changed = True
            cur_h = 0
            try:
                cur_h = int(float(self._canvas.itemcget(self._win, "height") or 0))
            except Exception:
                pass
            if content_changed or cur_h != self._content_h:
                self._canvas.itemconfigure(self._win, width=w,
                                           height=self._content_h)
            region = f"0 0 {w} {self._content_h}"
            try:
                cur_region = str(self._canvas.cget("scrollregion") or "").strip()
            except Exception:
                cur_region = ""
            if cur_region != region:
                self._canvas.configure(scrollregion=(0, 0, w, self._content_h))
            self._target = min(self._target, self._max_px())
            self._sync_bar()
            self._update_hint()
            self._last_refresh_key = (w, int(h), int(view_h), int(self._content_h))
        except Exception:
            pass

    def _sync_bar(self, _first=None, _last=None):
        """按当前页真实高度换算滚动条比例。

        canvas 的 scrollregion 是固定的虚拟高度（避免重排），不能再把
        canvas.yview() 直接喂给滚动条，否则短页面会显示成内容很长。
        """
        try:
            h = max(1, int(self._total_h()))
            view = max(1, int(self._view_h()))
            maxpx = max(0, h - view)
            px = max(0.0, min(float(self._target), float(maxpx)))
            self._bar.set_view(px / h, min(1.0, (px + view) / h))
        except Exception:
            pass

    def set_hint(self, text: str):
        """切换页面时替换气泡文案；空字符串 = 本页不提示。"""
        self._hint_text = str(text or "")
        try:
            self._hint.configure(text=self._hint_text)
        except Exception:
            pass
        self._update_hint()

    def _update_hint(self):
        try:
            if not self._hint_text or self._max_px() <= 12:
                self._hint.place_forget()
                return
            if float(self._target) >= self._max_px() - 12:
                self._hint.place_forget()
                return
            # 气泡改成 place 覆盖层。以前用 grid 单独占一行，
            # 每次显隐都会改变画布高度，content 里所有页面跟着重排；
            # 现在只移动一个小 Label，不动任何页面几何。
            self._hint.place(relx=0.5, rely=1.0, y=-14, anchor="s")
            self._hint.lift()
        except Exception:
            pass

    def _sync_content_pos(self):
        """把画布里的内容窗口立即搬到当前滚动位置。

        Tk 的 canvas.yview_moveto 只更新 canvasy()，实际 SetWindowPos 子窗口
        要等下一次 idle。生产环境的 _present 在 idle 之前就 DwmFlush，合成器
        拿到的是“画布背景已经滚了、内容窗口还在旧位置”的半帧，快速滚动时
        表现为一条旧内容重复/拖影。这里按 canvasy 直接同步移动内容 HWND，
        随后只重画画布背景，既不跑整棵 Tk 空闲队列，也不会再出现半帧。
        """
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND,
                                         ctypes.c_int, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_int,
                                         wintypes.UINT]
            u32.SetWindowPos.restype = wintypes.BOOL
            px = int(round(float(self._canvas.canvasy(0))))
            u32.SetWindowPos(wintypes.HWND(int(self.content.winfo_id())), None,
                             0, -px, 0, 0,
                             0x0001 | 0x0004 | 0x0010 | 0x0200)
        except Exception:
            pass

    def _present(self):
        """先把内容窗口搬到本帧位置、画布重画，再交给 DWM 自然合成。

        内容窗口已经用 SetWindowPos 同步搬到位，画布背景也只重画
        自己，这一帧是完整的；再调 DwmFlush 只会把主线程按在合成器上等
        垂直同步（实测 10~40ms），拖动反而掉到 20~40fps。去掉强制 flush，
        让 DWM 在下一个刷新周期取走完整帧，既没有半帧拖影，也不堵输入。
        """
        try:
            self._sync_content_pos()
            NativeDrag.paint(self._canvas.winfo_id())
        except Exception:
            pass

    def _cancel_direct(self):
        job = self._scroll_job
        self._scroll_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._pending_px = None

    def _queue_direct(self, px: float, present: bool = True):
        self._pending_px = max(0.0, float(px))
        self._pending_present = bool(present)
        if self._scroll_job is not None:
            return
        try:
            # after_idle 会把同一轮鼠标移动里的几十个 B1-Motion 合并成一次；
            # 事件队列一直繁忙时用 after(1) 保底，保证拖动仍然跟手。
            self._scroll_job = self.after_idle(self._flush_direct)
        except Exception:
            self._scroll_job = None
            self._flush_direct()

    def _flush_direct(self):
        self._scroll_job = None
        px = self._pending_px
        present = getattr(self, "_pending_present", True)
        self._pending_px = None
        self._pending_present = False
        if px is None:
            return
        try:
            maxpx = self._max_px()
            px = max(0.0, min(float(maxpx), float(px)))
            self._target = px
            # canvas 的 scrollregion 是固定的虚拟高度，像素 -> 比例必须
            # 除以 _content_h，不能除以当前页高度，否则滚轮会跳。
            self._canvas.yview_moveto(px / max(1, self._content_h))
            self._sync_bar()
            self._update_hint()
            # 切页时的归零不需要 DwmFlush。旧代码不管 present=False
            # 都在 idle 里刷一次合成器，12 页白等约 70ms。
            if present:
                self._present()
        except Exception:
            pass

    def scroll_to_px(self, px: float, animate=True, present=True):
        if px > 1.0 and self.on_scroll is not None:
            cb, self.on_scroll = self.on_scroll, None
            try:
                cb()
            except Exception:
                LOG.write("WARN", "滚动懒加载失败：" + traceback.format_exc())
        maxpx = self._max_px()
        px = max(0.0, min(float(maxpx), float(px)))
        total = max(1, self._total_h())
        if not animate:
            if self._anim is not None:
                try:
                    self.after_cancel(self._anim)
                except Exception:
                    pass
                self._anim = None
            self._target = px
            self._queue_direct(px, present=present)
            return
        self._cancel_direct()
        self._target = px
        if self._anim is None:
            self._last_step_at = time.perf_counter()
            self._anim = self.after(16, self._step)

    def scroll_to_fraction(self, frac: float, animate=True):
        maxpx = self._max_px()
        try:
            f = max(0.0, min(1.0, float(frac)))
        except Exception:
            f = 0.0
        self.scroll_to_px(f * maxpx, animate=animate)

    def wheel(self, delta: float):
        # delta 单位是“格”，正数向下。快速连滚时在目标值上累加，
        # 不要每一格都从当前可见位置重新算，否则连滚会“吃掉”前几格。
        try:
            cur = self._target if self._anim is not None else self._canvas.canvasy(0)
        except Exception:
            cur = self._target
        self.scroll_to_px(cur + 62.0 * float(delta))

    def _step(self):
        self._anim = None
        try:
            now = time.perf_counter()
            dt = now - float(getattr(self, "_last_step_at", now) or now)
            self._last_step_at = now
            cur = float(self._canvas.canvasy(0))
            diff = self._target - cur
            if abs(diff) < 1.2:
                self._canvas.yview_moveto(
                    max(0.0, self._target) / max(1, self._content_h))
                self._sync_bar()
                self._update_hint()
                self._present()
                return
            # 按真实帧间隔追赶，避免机器忙时固定 22% 导致越拖越慢；
            # 上限 0.55，保留缓动手感，同时 3~5 帧内稳定下来。
            step = diff * min(0.55, max(0.28, dt * 22.0))
            if abs(step) < 1.0:
                step = 1.0 if diff > 0 else -1.0
            self._canvas.yview_moveto(
                max(0.0, cur + step) / max(1, self._content_h))
            self._sync_bar()
            self._update_hint()
            self._present()
            self._anim = self.after(16, self._step)
        except Exception:
            self._anim = None


class RButton(tk.Canvas):
    """圆角按钮：有 hover、按下、禁用三种状态。"""

    STYLES = {
        "primary": (ACCENT, "#ff5ba0", "#190410", ""),
        "secondary": (BG3, "#243049", TXT, LINE),
        "ghost": (BG2, BG3, TXT2, LINE),
        "success": ("#1f8a4c", "#26a65b", "#ffffff", "#2fbf71"),
        "danger": ("#3a1620", "#4d1d29", "#ff8fa3", "#5b2230"),
        "danger_bright": ("#6e1f2c", "#8a293a", "#ffffff", "#ff5d6c"),
        "gold": (GOLD, "#ffc75a", "#20160a", ""),
        "nav": (BG2, BG2, TXT2, ""),
        "nav_on": (BG2, BG2, TXT, ACCENT),
    }

    def __init__(self, master, text, command=None, width=200, height=42, style="secondary",
                 radius=10, f=None, anchor_text=None, icon=None):
        bg = master.cget("bg")
        width = int(width * UI_SCALE)
        height = int(height * UI_SCALE)
        radius = int(radius * UI_SCALE)
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0,
                         bd=0, cursor="hand2")
        self.command = command
        self.style = style
        self.w, self.h = width, height
        self.radius = radius
        self.f = f or font(10, True)
        self.enabled = True
        self.text_value = text
        self.anchor_text = anchor_text
        self.icon = icon
        self._draw()
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def theme(self, style: str):
        # 切页时 12 个导航按钮都会被重新 theme。样式没变还 delete("all")
        # 重画，等于每切一次页白扔 20~40ms；未变化直接返回。
        if style == self.style:
            return
        self.style = style
        self._draw()

    def label(self, text: str):
        self.text_value = text
        self._draw()

    def set_enabled(self, on: bool):
        self.enabled = on
        self.configure(cursor="hand2" if on else "arrow")
        self._draw()

    def _colors(self):
        fill, hover, fg, border = self.STYLES.get(self.style, self.STYLES["secondary"])
        if not self.enabled:
            return BG3, BG3, TXT3, LINE
        return fill, hover, fg, border

    def _draw(self):
        self.delete("all")
        fill, hover, fg, border = self._colors()
        cur = hover if getattr(self, "_hover", False) else fill
        hid = None
        if border:
            hid = round_rect(self, 1, 1, self.w - 1, self.h - 1, self.radius, fill=cur,
                             outline=border, width=1)
        else:
            hid = round_rect(self, 1, 1, self.w - 1, self.h - 1, self.radius, fill=cur,
                             outline=cur, width=1)
        if self.style in ("nav", "nav_on"):
            self.itemconfigure(hid, fill=BG2, outline=BG2)
            if self.style == "nav_on":
                self.create_polygon([1, 10, 4, 10, 4, self.h - 10, 1, self.h - 10],
                                    fill=ACCENT, outline=ACCENT)
            x = 22
            if self.icon:
                x = 16
                self.create_text(x, self.h // 2, text=self.icon, anchor="w",
                                 fill=fg, font=font(11))
                self.create_text(x + 30, self.h // 2, text=self.text_value, anchor="w",
                                 fill=fg, font=self.f)
            else:
                self.create_text(x, self.h // 2, text=self.text_value, anchor="w",
                                 fill=fg, font=self.f)
            return
        self.create_text(16 if self.anchor_text == "left" else self.w // 2, self.h // 2,
                         text=self.text_value, anchor="w" if self.anchor_text == "left" else "center",
                         fill=fg, font=self.f)

    def _on_enter(self, _=None):
        self._hover = True
        self._draw()

    def _on_leave(self, _=None):
        self._hover = False
        self._draw()

    def _on_press(self, _=None):
        if not self.enabled:
            return
        self._press = True
        self._draw()

    def _on_release(self, _=None):
        if not self.enabled:
            return
        self._press = False
        self._draw()
        if self.command:
            try:
                self.command()
            except Exception:
                LOG.write("ERR", traceback.format_exc())


class Card(tk.Frame):
    def __init__(self, master, title: str = "", subtitle: str = "", pad: int = 14):
        pad = int(pad * UI_SCALE)
        super().__init__(master, bg=BG2, highlightbackground=LINE, highlightthickness=1, bd=0)
        self.head = tk.Frame(self, bg=BG2)
        self.head.pack(fill="x", padx=pad, pady=(pad, 4))
        if title:
            tk.Label(self.head, text=title, bg=BG2, fg=TXT, font=font(11, True)).pack(side="left")
        if subtitle:
            tk.Label(self.head, text=subtitle, bg=BG2, fg=TXT3, font=font(9)).pack(side="left", padx=8)
        self.body = tk.Frame(self, bg=BG2)
        self.body.pack(fill="both", expand=True, padx=pad, pady=(0, pad))


class WinBtn(tk.Canvas):
    """自绘标题栏上的最小化 / 关闭。"""

    def __init__(self, master, text, command, danger=False, w=46, h=28):
        bg = master.cget("bg")
        super().__init__(master, width=w, height=h, bg=bg, highlightthickness=0, bd=0,
                         cursor="hand2")
        self.label = text
        self.command = command
        self.danger = danger
        self.w, self.h = w, h
        self._hover = False
        self._draw()
        self.bind("<Enter>", lambda e: self._set(True))
        self.bind("<Leave>", lambda e: self._set(False))
        self.bind("<ButtonRelease-1>", lambda e: self.command and self.command())

    def _set(self, on):
        self._hover = on
        self._draw()

    def _draw(self):
        bg = self.cget("bg")
        if self._hover:
            fill = "#c4262f" if self.danger else "#232c3d"
        else:
            fill = bg
        fg = "#ffffff" if (self._hover and self.danger) else (
            "#ff8a96" if self.danger else "#9aa6b8")
        self.delete("all")
        # 悬停时才出现圆角底，平时就是透明按钮，比整块方形好看
        if fill != bg:
            r = 7
            pts = [1 + r, 1, self.w - 1 - r, 1, self.w - 1, 1, self.w - 1, 1 + r,
                   self.w - 1, self.h - 1 - r, self.w - 1, self.h - 1,
                   self.w - 1 - r, self.h - 1, 1 + r, self.h - 1, 1, self.h - 1,
                   1, self.h - 1 - r, 1, 1 + r, 1, 1]
            self.create_polygon(pts, fill=fill, outline=fill, smooth=True, splinesteps=12)
        self.create_text(self.w // 2, self.h // 2, text=self.label, fill=fg,
                         font=font(10 if self.label != "×" else 11, True))


class Chip:
    """横幅右上角的状态灯（三态：好 / 一般 / 坏）。"""

    def __init__(self, cv: tk.Canvas, x: int, y: int, label: str):
        self.cv = cv
        self.x, self.y = x, y
        self.label = label
        self.dot = cv.create_oval(x, y - 4, x + 8, y + 4, fill=TXT3, outline="")
        self.text = cv.create_text(x + 14, y, text=f"{label} 检测中", anchor="w",
                                   fill=TXT2, font=font(9))

    def set(self, ok: bool, text: str, color: str = ""):
        self.cv.itemconfigure(self.dot, fill=color or (GREEN if ok else RED))
        self.cv.itemconfigure(self.text, text=f"{self.label} {text}", fill=TXT2)


class NativeDrag:
    """V1.9.42：所有无边框窗共用的原生拖动器。

    旧实现有两个问题：
    1. 主窗每个 <B1-Motion> 都直接 SetWindowPos，鼠标 1000Hz 时一秒能发几百次，
       低配机/游戏独占全屏时 Tk 重绘追不上，出现拖影；
    2. 验证窗/游戏引导窗用 Tk geometry() 逐帧挪窗，Tk 会把实际的移动和重绘
       推迟到 idle，旧帧留在屏幕上就是鬼影。

    这里把移动合并成每帧最多一次 SetWindowPos（约 8ms，DWM 关闭时 33ms），
    绝对坐标差不变，DPI 125%/150% 不会漂。任何 Win32 失败才回退 Tk geometry。
    """

    _DWM = None
    _LAST_LOG = 0.0

    @classmethod
    def dwm_enabled(cls) -> bool:
        if cls._DWM is not None:
            return bool(cls._DWM)
        if os.name != "nt":
            cls._DWM = True
            return True
        try:
            import ctypes
            from ctypes import wintypes
            enabled = wintypes.BOOL()
            fn = ctypes.windll.dwmapi.DwmIsCompositionEnabled
            fn.argtypes = [ctypes.POINTER(wintypes.BOOL)]
            fn.restype = ctypes.c_long
            cls._DWM = bool(fn(ctypes.byref(enabled)) == 0 and enabled.value)
        except Exception:
            cls._DWM = True
        return bool(cls._DWM)

    @classmethod
    def frame_ms(cls, dwm: Optional[bool] = None) -> int:
        """DWM 正常 8ms（≈60fps）；独占全屏关 DWM 时 33ms，别和 GPU 抢消息循环。"""
        if dwm is None:
            dwm = cls.dwm_enabled()
        return 8 if dwm else 33

    @staticmethod
    def _owner(widget):
        """返回实际持有 _drag_active/_sync_overlay 的对象。"""
        try:
            top = widget.winfo_toplevel()
        except Exception:
            top = None
        if top is not None and hasattr(top, "_sync_overlay"):
            return top
        app = getattr(widget, "app", None)
        if app is not None and hasattr(app, "_sync_overlay"):
            return app
        return top

    @classmethod
    def present(cls):
        """把本帧交给 DWM 合成后再返回，避免旧帧停留在屏幕上形成拖影。"""
        if os.name != "nt" or not cls.dwm_enabled():
            return
        try:
            import ctypes
            ctypes.windll.dwmapi.DwmFlush()
        except Exception:
            pass

    @classmethod
    def paint(cls, hwnd) -> None:
        """同步重画画布窗口本身，再把本帧交给 DWM。

        内容子窗口由 SmoothScrollHost._sync_content_pos 在 _present 里先
        用 SetWindowPos 同步搬到当前滚动位置，因此这里只需要重画画布
        背景（实测 0.04ms），不能再对整棵子窗口树发 RDW_ALLCHILDREN：
        成就页一次要重画上百个控件，实测 12~17ms，直接吃掉 60fps 预算。
        """
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p,
                                           wintypes.BOOL]
            u32.InvalidateRect.restype = wintypes.BOOL
            u32.UpdateWindow.argtypes = [wintypes.HWND]
            u32.UpdateWindow.restype = wintypes.BOOL
            h = wintypes.HWND(int(hwnd))
            u32.InvalidateRect(h, None, False)
            u32.UpdateWindow(h)
        except Exception:
            pass

    @classmethod
    def _set_active(cls, widget, active: bool):
        owner = cls._owner(widget)
        for obj in (widget, owner):
            if obj is None:
                continue
            try:
                obj._drag_active = bool(active)
            except Exception:
                pass

    @classmethod
    def press(cls, widget, event):
        if getattr(widget, "_nd_active", False):
            return "break"
        widget._nd_active = True
        widget._nd_native = False
        widget._nd_pending = None
        widget._nd_after = None
        widget._nd_start_tk = (int(widget.winfo_x()), int(widget.winfo_y()),
                               int(event.x_root), int(event.y_root))
        cls._set_active(widget, True)
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            u.GetAncestor.restype = wintypes.HWND
            u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            u.GetWindowRect.restype = wintypes.BOOL
            u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            u.GetCursorPos.restype = wintypes.BOOL
            u.SetCapture.argtypes = [wintypes.HWND]
            u.SetCapture.restype = wintypes.HWND
            base = wintypes.HWND(widget.winfo_toplevel().winfo_id() or 0)
            hwnd = u.GetAncestor(base, 2) or base  # GA_ROOT
            pt = wintypes.POINT()
            rect = wintypes.RECT()
            u.GetCursorPos(ctypes.byref(pt))
            if not u.GetWindowRect(hwnd, ctypes.byref(rect)):
                raise RuntimeError("GetWindowRect failed")
            widget._nd_hwnd = int(hwnd)
            widget._nd_left = int(rect.left)
            widget._nd_top = int(rect.top)
            widget._nd_pt = (int(pt.x), int(pt.y))
            widget._nd_native = True
            try:
                u.SetCapture(hwnd)
            except Exception:
                pass
        except Exception:
            widget._nd_native = False
        return "break"

    @classmethod
    def move(cls, widget, event):
        if not getattr(widget, "_nd_active", False):
            return cls.press(widget, event)
        if getattr(widget, "_nd_native", False):
            try:
                import ctypes
                from ctypes import wintypes
                pt = wintypes.POINT()
                ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
                x, y = App._drag_target(
                    getattr(widget, "_nd_left", 0), getattr(widget, "_nd_top", 0),
                    getattr(widget, "_nd_pt", (0, 0))[0],
                    getattr(widget, "_nd_pt", (0, 0))[1],
                    int(pt.x), int(pt.y))
                widget._nd_pending = (int(x), int(y))
            except Exception:
                widget._nd_native = False
        if not getattr(widget, "_nd_native", False):
            left, top, sx, sy = getattr(widget, "_nd_start_tk", (0, 0, 0, 0))
            x, y = App._drag_target(left, top, sx, sy, int(event.x_root), int(event.y_root))
            widget._nd_pending = (int(x), int(y))
        if getattr(widget, "_nd_after", None) is None:
            try:
                widget._nd_after = widget.after(cls.frame_ms(),
                                                lambda w=widget: cls._flush(w))
            except Exception:
                widget._nd_after = None
        return "break"

    @classmethod
    def _flush(cls, widget):
        try:
            widget._nd_after = None
        except Exception:
            return
        if not getattr(widget, "_nd_active", False):
            return
        pending = getattr(widget, "_nd_pending", None)
        if not pending:
            return
        x, y = pending
        t0 = time.perf_counter()
        moved = False
        if getattr(widget, "_nd_native", False):
            try:
                import ctypes
                from ctypes import wintypes
                # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER
                fn = ctypes.windll.user32.SetWindowPos
                fn.argtypes = [wintypes.HWND, wintypes.HWND,
                               ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                               wintypes.UINT]
                fn.restype = wintypes.BOOL
                moved = bool(fn(
                    wintypes.HWND(int(widget._nd_hwnd)), None,
                    int(x), int(y), 0, 0,
                    0x0001 | 0x0004 | 0x0010 | 0x0200))
                if not moved:
                    widget._nd_native = False
            except Exception:
                widget._nd_native = False
        if not moved and not getattr(widget, "_nd_native", False):
            try:
                widget.geometry(f"+{int(x)}+{int(y)}")
                moved = True
            except Exception:
                pass
        if moved:
            cls.present()
        dt = time.perf_counter() - t0
        if dt > 0.05 and time.time() - cls._LAST_LOG > 10:
            cls._LAST_LOG = time.time()
            try:
                LOG.write("WARN", f"拖动单帧耗时 {dt * 1000:.0f}ms"
                                  f"（native={bool(getattr(widget, '_nd_native', False))}）")
            except Exception:
                pass
        if moved and getattr(widget, "_nd_pending", None) != (x, y):
            try:
                widget._nd_after = widget.after(cls.frame_ms(),
                                                lambda w=widget: cls._flush(w))
            except Exception:
                widget._nd_after = None

    @classmethod
    def release(cls, widget):
        aid = getattr(widget, "_nd_after", None)
        if aid is not None:
            try:
                widget.after_cancel(aid)
            except Exception:
                pass
            widget._nd_after = None
        if getattr(widget, "_nd_active", False):
            cls._flush(widget)
        widget._nd_active = False
        widget._nd_pending = None
        widget._nd_native = False
        try:
            import ctypes
            ctypes.windll.user32.ReleaseCapture()
        except Exception:
            pass
        cls._set_active(widget, False)
        owner = cls._owner(widget)
        if owner is not None and hasattr(owner, "_sync_overlay"):
            try:
                if hasattr(owner, "_queue_overlay_sync"):
                    owner.after_idle(owner._queue_overlay_sync)
                else:
                    owner.after_idle(owner._sync_overlay)
            except Exception:
                pass
        return "break"


def show_modal(dlg, master=None, topmost: bool = False, focus: bool = True,
               keep_topmost: bool = False):
    """V1.9.0：先把窗口显示出来，再抓模态。

    以前各处直接 transient(已 withdraw 的父窗) + grab_set()：Toplevel
    还没 map 时 grab 会抛 "window not viewable"，异常被吞掉，用户看到
    “点按钮没反应”；侥幸 grab 成功但窗口不可见时，输入会被整片吃掉。
    这里统一处理：父窗不可见就不 transient，deiconify/lift 后轮询到
    viewable 再 grab，失败只记日志，不让调用方崩掉。
    """
    try:
        if master is not None and master.winfo_exists() and master.winfo_viewable():
            dlg.transient(master)
    except Exception:
        pass
    try:
        dlg.deiconify()
    except Exception:
        pass
    if topmost:
        try:
            dlg.attributes("-topmost", True)
        except Exception:
            pass
    try:
        dlg.lift()
    except Exception:
        pass
    try:
        dlg.update_idletasks()
    except Exception:
        pass

    def _grab(tries: int = 0):
        try:
            if not dlg.winfo_exists():
                return
        except Exception:
            return
        try:
            if dlg.winfo_viewable():
                dlg.grab_set()
                if focus:
                    try:
                        dlg.focus_force()
                    except Exception:
                        pass
                if topmost and not keep_topmost:
                    dlg.after(900, lambda: _drop_topmost(dlg))
                return
        except Exception as e:
            LOG.write("WARN", f"show_modal: grab 未生效（{e}）")
        if tries < 12:
            try:
                dlg.after(25, lambda: _grab(tries + 1))
            except Exception:
                pass

    try:
        dlg.after_idle(lambda: _grab(0))
    except Exception:
        pass


def _drop_topmost(dlg):
    try:
        if dlg.winfo_exists():
            dlg.attributes("-topmost", False)
    except Exception:
        pass

def center_dialog(dlg, master=None, w: int = 0, h: int = 0):
    """按父窗（可见时）或屏幕居中，并保证不超出工作区。

    Toplevel 在 Windows 首次 map 时仍可能被系统改回默认位置，
    尤其是 transient + overrideredirect 的组合。这里不只钉一次，而是在
    map 后 0/60/180/420ms 各钉一次；主窗不可见时退回当前屏幕工作区。
    """
    try:
        dlg.update_idletasks()
        w = int(w or max(320, dlg.winfo_reqwidth()))
        h = int(h or max(220, dlg.winfo_reqheight()))
        sw, sh = dlg.winfo_screenwidth(), dlg.winfo_screenheight()

        def place():
            try:
                if not dlg.winfo_exists():
                    return
                x = y = 0
                if (master is not None and master.winfo_exists()
                        and master.state() == "normal"
                        and master.winfo_width() > 1 and master.winfo_height() > 1):
                    mx, my = master.winfo_rootx(), master.winfo_rooty()
                    mw, mh = master.winfo_width(), master.winfo_height()
                    x = mx + max(0, (mw - w) // 2)
                    y = my + max(0, (mh - h) // 2)
                else:
                    x, y = (sw - w) // 2, (sh - h - 48) // 2
                x = max(8, min(x, max(8, sw - w - 8)))
                y = max(8, min(y, max(8, sh - h - 48)))
                dlg.geometry(f"{w}x{h}+{int(x)}+{int(y)}")
            except Exception:
                pass

        place()
        try:
            for ms in (0, 60, 180, 420):
                dlg.after(ms, place)
            dlg.bind("<Map>", lambda _e: dlg.after(30, place), add="+")
        except Exception:
            pass
    except Exception:
        try:
            dlg.geometry(f"{w or 520}x{h or 360}")
        except Exception:
            pass






class GameGuideOverlay(tk.Frame):
    """游戏本体/exe 缺失时的三选一引导，嵌在启动器页面区内。

    旧实现是独立浮窗并强制置顶，会压在浏览器/游戏/资源管理器
    上面，用户明确要求不要置顶。现在改成主窗内的覆盖层：跟随启动器
    最小化/移动，不抢系统焦点，不占任务栏，也不存在“掉到主窗后面还
    握着鼠标捕获”的死锁问题。点导航切换页面时会自动销毁。
    """

    def __init__(self, app, kind: str, on_choice, info=None):
        parent = getattr(app, "_page_holder", None) or app
        super().__init__(parent, bg=BG)
        self.app = app
        self.kind = "exe" if kind == "exe" else "body"
        self.on_choice = on_choice
        self.info = info
        self._done = False
        self.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        self.lift()
        self._build()
        self.bind("<Escape>", lambda _e: self._choose("close"))
        try:
            self.focus_set()
        except Exception:
            pass

    def _build(self):
        shell = tk.Frame(self, bg="#0d1119", highlightthickness=1,
                         highlightbackground=ACCENT)
        shell.pack(fill="both", expand=True)
        bar = tk.Frame(shell, bg="#0d1119", height=36)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        title = tk.Label(bar, text="游戏文件引导", bg="#0d1119", fg=TXT,
                         font=font(10.5, True))
        title.pack(side="left", padx=(14, 0))
        close = tk.Label(bar, text="×", bg="#0d1119", fg=TXT2, font=font(14),
                         cursor="hand2", padx=12)
        close.pack(side="right", fill="y")
        close.bind("<Button-1>", lambda _e: self._choose("close"))
        tk.Frame(shell, bg=ACCENT, height=2).pack(fill="x")

        body = tk.Frame(shell, bg=BG2)
        body.pack(fill="both", expand=True, padx=24, pady=18)
        archives = list(getattr(self.info, "archives", None) or []) if self.info else []
        if self.kind == "body" and archives:
            title_text = "已经下载，但还没解压"
        else:
            title_text = ("没有检测到游戏本体" if self.kind == "body"
                          else "没有检测到游戏 exe")
        tk.Label(body, text=title_text,
                 bg=BG2, fg=TXT, font=font(17, True)).pack(anchor="w")
        if self.kind == "body" and archives:
            first = Path(archives[0]).name
            text = (f"检测到 {len(archives)} 个分卷/压缩包，第一个是：{first}\n"
                    f"路径：{Path(archives[0]).parent}\n\n"
                    "你已经下好了，不需要重新下载；把这些分卷解压到同一个文件夹，"
                    "直到能看到 game_scarlett_master.exe 和 .rpf 文件为止。")
        elif self.kind == "body":
            text = ("游戏本体约 208 GB，请先确认是否下载、是否解压。\n"
                    "没下载：点下面的“去下载本体”，会在浏览器里打开链接。\n"
                    "下载并解压后：在启动页用“浏览”选到 game_scarlett_master.exe 所在的那一层。")
        else:
            text = ("本体已经在，但缺少 game_scarlett_master.exe。\n"
                    "没下载：点下面的“去下载 exe”，会在浏览器里打开链接。\n"
                    "下载后解压，把 exe 放进游戏本体文件夹，再重新选择目录。")
        tk.Label(body, text=text, bg=BG2, fg=TXT2, font=font(10), justify="left",
                 wraplength=760).pack(anchor="w", pady=(10, 12))

        if self.kind == "body" and archives:
            options = (
                ("一键解压到…", "用 7-Zip 解压；不覆盖已有文件", "extract"),
                ("我已经解压好了", "回启动页重新选择游戏目录", "browse"),
                ("我其实还没下载", "在浏览器里打开本体下载链接", "download"),
            )
        elif self.kind == "body":
            options = (
                ("我还没下载本体", "在浏览器里打开本体下载链接", "download"),
                ("下载了，但还没解压", "解压后去启动页选择目录", "browse"),
                ("下载并解压了，但没找到", "去启动页浏览位置，重新选择", "browse"),
            )
        else:
            options = (
                ("我还没下载 exe", "在浏览器里打开单独 exe 的下载链接", "download"),
                ("下载了，但还没解压", "解压后去启动页选择目录", "browse"),
                ("解压了，但不在本体文件夹", "把 exe 放进本体目录后重新选择", "browse"),
            )
        for label, desc, action in options:
            row = tk.Frame(body, bg=BG3, highlightthickness=1, highlightbackground=LINE)
            row.pack(fill="x", pady=5)
            txt = tk.Frame(row, bg=BG3)
            txt.pack(side="left", fill="both", expand=True, padx=12, pady=9)
            tk.Label(txt, text=label, bg=BG3, fg=TXT, font=font(10, True)).pack(anchor="w")
            tk.Label(txt, text=desc, bg=BG3, fg=TXT3, font=font(8.5)).pack(anchor="w", pady=(2, 0))
            RButton(row, "选择", lambda a=action: self._choose(a), width=78, height=34,
                    style="secondary", f=font(8.5)).pack(side="right", padx=10, pady=8)

    def _choose(self, action: str):
        if self._done:
            return
        self._done = True
        try:
            self.destroy()
        except Exception:
            pass
        try:
            self.on_choice(action)
        except Exception:
            LOG.write("ERR", traceback.format_exc())




class VariantDialog(tk.Toplevel):
    """分支详情：内存/显存/推荐配置/帧率/稳定性/画面渲染。"""

    def __init__(self, app, v: dict):
        super().__init__(app)
        self.title(f"运行分支 · {v.get('name', '')}")
        self.configure(bg=BG)
        self.transient(app)
        self.resizable(False, False)
        w, h = 760, 600
        try:
            app.update_idletasks()
            x = app.winfo_rootx() + max(0, (app.winfo_width() - w) // 2)
            y = app.winfo_rooty() + max(0, (app.winfo_height() - h) // 2)
            self.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            self.geometry(f"{w}x{h}")
        head = tk.Frame(self, bg=BG2)
        head.pack(fill="x")
        tk.Label(head, text=str(v.get("name") or ""), bg=BG2, fg=TXT, font=font(13, True))\
            .pack(anchor="w", padx=16, pady=(12, 0))
        tk.Label(head, text=f"{v.get('author', '')}   ·   {v.get('tag', '')}",
                 bg=BG2, fg=TXT3, font=font(9)).pack(anchor="w", padx=16, pady=(0, 10))
        txt = tk.Text(self, bg=BG, fg=TXT2, bd=0, relief="flat", font=font(9.5),
                      wrap="word", padx=18, pady=12, insertbackground=TXT)
        txt.pack(fill="both", expand=True)
        sb = DarkScrollbar(self, txt, width=12, bg=BG)
        sb.place(relx=1.0, rely=0.16, relheight=0.72, anchor="ne", width=12)
        txt.configure(yscrollcommand=sb.set)
        req = v.get("requirements") or {}
        lines = [str(v.get("summary") or ""), ""]
        lines.append("【需要多少内存】" + str(req.get("ram", "未标注")))
        lines.append("【需要多少显存】" + str(req.get("vram", "未标注")))
        lines.append("【CPU】" + str(req.get("cpu", "未标注")))
        lines.append("【显卡】" + str(req.get("gpu", "未标注")))
        lines.append("【系统】" + str(req.get("os", "Windows 10/11 x64")))
        lines.append("")
        lines.append("【帧率实测】")
        for p in v.get("perf") or []:
            lines.append(f"  · {p.get('label')}：{p.get('value')}")
        lines.append("")
        lines.append("【稳定性】" + str(v.get("stability", "")))
        lines.append("【画面渲染】" + str(v.get("render", "")))
        lines.append("")
        lines.append("【说明】")
        for n in v.get("notes") or []:
            lines.append("  · " + str(n))
        env = v.get("env") or {}
        if env:
            lines.append("")
            lines.append("【分支推荐的 VICTORY_* 变量（启动器只强制注入渲染相关项）】")
            for k, val in list(env.items())[:24]:
                lines.append(f"  {k}={val}")
        lines.append("")
        lines.append(f"【文件】{v.get('size', 0) / 1048576:.0f} MB   sha256 {str(v.get('sha256') or '')[:32]}…")
        txt.insert("1.0", "\n".join(lines))
        txt.configure(state="disabled")
        RButton(self, "关闭", self.destroy, width=100, height=34, style="ghost")\
            .place(relx=1.0, x=-18, y=h - 46, anchor="e")


class MfgDialog(tk.Toplevel):
    """V1.9.14 原生中文 MFG 选择框。

    旧实现会把 RTX 调优引擎的 PowerShell 菜单顶到前台；这里只用 Tk，
    三选一写回 cfg，取消返回 None，不替用户默认开启。
    """

    def __init__(self, master, compat: bool = True, xess_ready: bool = True):
        super().__init__(master)
        self.result = None
        self.title("帧生成方式")
        self.configure(bg=BG)
        self.resizable(False, False)
        try:
            self.transient(master)
            self.attributes("-topmost", True)
            self.grab_set()
        except Exception:
            pass
        wdt, hgt = 620, 390
        try:
            self.update_idletasks()
            x = max(0, master.winfo_rootx() + (master.winfo_width() - wdt) // 2)
            y = max(0, master.winfo_rooty() + (master.winfo_height() - hgt) // 2)
            self.geometry(f"{wdt}x{hgt}+{x}+{y}")
        except Exception:
            self.geometry(f"{wdt}x{hgt}")
        inner = tk.Frame(self, bg=BG2)
        inner.pack(fill="both", expand=True, padx=2, pady=2)
        tk.Frame(inner, bg=ACCENT, height=4).pack(fill="x")
        head = tk.Frame(inner, bg=BG2)
        head.pack(fill="x", padx=22, pady=(16, 4))
        tk.Label(head, text="这次怎么开帧生成？", bg=BG2, fg=TXT,
                 font=font(16, True)).pack(side="left")
        tk.Label(inner, text=(
            ("当前是原版兼容档：series-x / 原生 1440p / DLSS 质量（官方默认档） / fps 30。\n"
             if compat else "当前是 RTX 调优自定义档。\n") +
            ("XeSS 运行库已就位。" if xess_ready else
             "XeSS 运行库还缺 libxess_fg.dll / libxell.dll；选 MFG 会自动安装，期间有真实进度条。") +
            "\n\nMFG 和 FSR3 都会禁用另一条插帧路径；选“关闭”最稳，但不会插帧。"),
            bg=BG2, fg=TXT2, font=font(9.5), justify="left", anchor="w",
            wraplength=560).pack(fill="x", padx=22, pady=(6, 10))
        box = tk.Frame(inner, bg=BG2)
        box.pack(fill="x", padx=22, pady=(0, 8))
        self._choice(box, "开启 XeMFG（推荐）",
                     "VICTORY_MFG_UNLOCKER=1 · 需要 XeSS 两个 DLL · 原生中文，不弹 PowerShell",
                     "mfg", "primary")
        self._choice(box, "AMD FSR3 帧生成（固定 2×）",
                     "需要 DLSS 超分 + AMD 两个 DLL；与 MFG 互斥",
                     "fsr3", "secondary")
        self._choice(box, "关闭帧生成",
                     "最稳；原版兼容档默认就是关闭，先复现原版帧数",
                     "off", "ghost")
        bottom = tk.Frame(inner, bg=BG2)
        bottom.pack(fill="x", side="bottom", padx=22, pady=(4, 16))
        RButton(bottom, "取消启动", self._cancel, width=120, height=38,
                style="ghost", f=font(9.5)).pack(side="right")
        self.bind("<Escape>", lambda e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.after(80, lambda: self.focus_force())

    def _choice(self, parent, title, desc, value, style):
        row = tk.Frame(parent, bg=BG3)
        row.pack(fill="x", pady=4)
        left = tk.Frame(row, bg=BG3)
        left.pack(side="left", fill="x", expand=True, padx=(12, 6), pady=8)
        tk.Label(left, text=title, bg=BG3, fg=TXT, font=font(10, True),
                 anchor="w").pack(fill="x")
        tk.Label(left, text=desc, bg=BG3, fg=TXT3, font=font(8.5),
                 anchor="w", justify="left", wraplength=390).pack(fill="x")
        RButton(row, "选择", lambda v=value: self._pick(v), width=92, height=32,
                style=style, f=font(9)).pack(side="right", padx=10)
        row.bind("<Button-1>", lambda e, v=value: self._pick(v))

    def _pick(self, value):
        self.result = value
        self._close()

    def _cancel(self):
        self.result = None
        self._close()

    def _close(self):
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()

    def show(self):
        self.wait_window()
        return self.result


class PagefileDialog(tk.Toplevel):
    """V1.9.42：虚拟内存分层选择框。

    机械盘场景给三个选择，SSD 不足 20GB 给两个选择；所有按钮都明确写出
    后果，不做默认写入。窗口本身共用 NativeDrag，拖动不会拖影。
    """

    def __init__(self, app, plan: dict, on_choice, on_recheck=None):
        super().__init__(app)
        self.app = app
        self.plan = dict(plan or {})
        self.on_choice = on_choice
        self.on_recheck = on_recheck
        self.result = None
        self.title("虚拟内存设置")
        self.overrideredirect(True)
        self.configure(bg="#0d1119")
        self.resizable(False, False)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        # 旧版 760×680 在 1080p/150% 缩放下几乎占满半屏，
        # 实际内容只有几行；缩成 640×460 的紧凑卡片，小屏再用 400 保底。
        w = min(640, max(520, sw - 80))
        h = min(460, max(400, sh - 200))
        x = max(8, (sw - w) // 2)
        y = max(8, (sh - h - 40) // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self._build()
        self._fit_height()
        show_modal(self, master=None, topmost=True)
        self.after(80, lambda: self.focus_force())

    def _fit_height(self):
        """按实际内容收高：无选项时约 360px，有选项时最多 460px 后滚动。"""
        try:
            self.update_idletasks()
            need = self._host.content.winfo_reqheight() + 36 + 2 + 24
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            h = min(640, max(360, need))
            if sh > 0 and h > sh - 160:
                h = max(320, sh - 160)
            w = min(640, max(520, sw - 80))
            x = max(8, (sw - w) // 2)
            y = max(8, (sh - h - 40) // 2)
            self.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            pass

    def _build(self):
        shell = tk.Frame(self, bg="#0d1119", highlightthickness=1,
                         highlightbackground=ACCENT)
        shell.pack(fill="both", expand=True)
        bar = tk.Frame(shell, bg="#0d1119", height=36)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        title = tk.Label(bar, text="虚拟内存设置", bg="#0d1119", fg=TXT,
                         font=font(10.5, True))
        title.pack(side="left", padx=(14, 0))
        close = tk.Label(bar, text="×", bg="#0d1119", fg=TXT2,
                         font=font(14), cursor="hand2", padx=12)
        close.pack(side="right", fill="y")
        close.bind("<Button-1>", lambda _e: self._close())
        for w in (bar, title):
            w.bind("<ButtonPress-1>", lambda e: NativeDrag.press(self, e))
            w.bind("<B1-Motion>", lambda e: NativeDrag.move(self, e))
            w.bind("<ButtonRelease-1>", lambda e: NativeDrag.release(self))
        tk.Frame(shell, bg=ACCENT, height=2).pack(fill="x")

        host = SmoothScrollHost(shell, bg=BG)
        host.pack(fill="both", expand=True)
        body = host.content
        body.pack_propagate(True)
        self._host = host
        self._title_lbl = tk.Label(body, text="虚拟内存检查结果", bg=BG, fg=TXT,
                                   font=font(16, True), anchor="w", justify="left",
                                   wraplength=590)
        self._title_lbl.pack(fill="x", padx=22, pady=(12, 2))
        self._detail_lbl = tk.Label(body, text="", bg=BG, fg=TXT2, font=font(9),
                                    anchor="w", justify="left", wraplength=590)
        self._detail_lbl.pack(fill="x", padx=22, pady=(2, 6))
        self._drive_box = tk.Frame(body, bg=BG)
        self._drive_box.pack(fill="x")
        self._drive_var = tk.StringVar(value="")
        self._volumes_by_drive = {}
        self._options_box = tk.Frame(body, bg=BG)
        self._options_box.pack(fill="x")

        bottom = tk.Frame(body, bg=BG)
        bottom.pack(fill="x", padx=22, pady=(6, 12))
        RButton(bottom, "稍后再说", self._close, width=130, height=36,
                style="ghost", f=font(9)).pack(side="right")
        self._recheck_btn = RButton(bottom, "重新检测", self._recheck, width=130,
                                    height=36, style="secondary", f=font(9))
        self._recheck_btn.pack(side="right", padx=(0, 8))
        self.bind("<Escape>", lambda _e: self._close())
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._render_plan(self.plan)
        self.after(40, host.refresh)

    def _render_plan(self, plan: dict):
        """只重建选项区，窗口本身不销毁，重新检测时不会闪一下。"""
        self.plan = dict(plan or {})
        scenario = str(self.plan.get("scenario") or "")
        titles = {
            "on_hdd": "机械盘上有虚拟内存，SSD 上不够 20GB",
            "ok_with_hdd": "SSD 已够 20GB，但机械盘还保留虚拟内存",
            "ssd_low": "SSD 虚拟内存不足 20GB",
            "none": "建议创建 20GB 固定虚拟内存",
            "hdd_only": "没有 SSD，可在机械盘创建虚拟内存",
            "no_disk": "没有可写入的固定盘",
        }
        title = titles.get(scenario, "虚拟内存检查结果")
        if scenario == "on_hdd" and self.plan.get("unknown_only"):
            title = "检测到介质无法确认的页面文件"
        try:
            self._title_lbl.configure(text=title)
            self._detail_lbl.configure(text=self._detail_text())
        except Exception:
            pass
        self._render_drives()
        for w in list(self._options_box.winfo_children()):
            try:
                w.destroy()
            except Exception:
                pass
        options = [o for o in (self.plan.get("options") or []) if isinstance(o, dict)]
        if options:
            tk.Label(self._options_box, text="请选择处理方式（不会替你默认执行）：",
                     bg=BG, fg=TXT3, font=font(9), anchor="w").pack(
                         fill="x", padx=22, pady=(2, 3))
            for opt in options:
                self._option_row(self._options_box, opt)
        else:
            tk.Label(self._options_box,
                     text=str(self.plan.get("reason") or
                              "当前无需修改，点击下方“重新检测”可再次检查。"),
                     bg=BG, fg=TXT3, font=font(9), anchor="w",
                     justify="left", wraplength=590).pack(fill="x", padx=22, pady=(4, 6))
        try:
            self.after(10, self._host.refresh)
            self.after(30, self._fit_height)
        except Exception:
            pass

    def update_plan(self, plan: dict):
        self._render_plan(plan)
        self.set_rechecking(False)

    def set_rechecking(self, busy: bool):
        try:
            self._recheck_btn.label("正在检测…" if busy else "重新检测")
            self._recheck_btn.set_enabled(not busy)
        except Exception:
            pass

    def _render_drives(self):
        """V2.4.2：列出所有可写固定盘，机械盘可选但明确提示更慢。"""
        for w in list(self._drive_box.winfo_children()):
            try:
                w.destroy()
            except Exception:
                pass
        vols = [v for v in (self.plan.get("volumes") or []) if isinstance(v, dict)]
        self._volumes_by_drive = {str(v.get("drive") or ""): v for v in vols
                                  if v.get("drive")}
        if not vols:
            return
        tk.Label(self._drive_box, text="写入盘（可自选；机械盘会更慢）：",
                 bg=BG, fg=TXT3, font=font(9), anchor="w").pack(
                     fill="x", padx=22, pady=(2, 3))
        grid = tk.Frame(self._drive_box, bg=BG)
        grid.pack(fill="x", padx=22, pady=(0, 2))
        for col in (0, 1):
            grid.grid_columnconfigure(col, weight=1)
        target = str(self.plan.get("target_drive") or "")
        if target not in self._volumes_by_drive:
            target = str(vols[0].get("drive") or "")
        self._drive_var.set(target)
        for i, v in enumerate(vols):
            media = str(v.get("media") or "")
            mark = "推荐" if v.get("recommended") else ("较慢" if media == "HDD" else "谨慎")
            text = f"{v.get('drive')} · {v.get('media_label') or media} · " \
                   f"剩余 {float(v.get('free_gb') or 0):.0f} GB · {mark}"
            fg = GREEN if v.get("recommended") else (GOLD if media == "HDD" else TXT2)
            rb = tk.Radiobutton(
                grid, text=text, variable=self._drive_var,
                value=str(v.get("drive") or ""),
                command=lambda: self._on_drive_change(recompute=True),
                bg=BG2, fg=fg, selectcolor=BG3, activebackground=BG3,
                activeforeground=TXT, indicatoron=False, bd=0, relief="flat",
                anchor="w", justify="left", padx=8, pady=5,
                font=font(8.5, bool(v.get("recommended"))), cursor="hand2")
            rb.grid(row=i // 2, column=i % 2, sticky="ew", padx=(0, 6), pady=2)
        self._drive_warn = tk.Label(
            self._drive_box, text="", bg=BG, fg=GOLD, font=font(8.5),
            anchor="w", justify="left", wraplength=590)
        self._drive_warn.pack(fill="x", padx=22, pady=(2, 4))
        self._on_drive_change()

    def _on_drive_change(self, recompute: bool = False):
        drive = str(self._drive_var.get() or "")
        v = self._volumes_by_drive.get(drive) or {}
        if not v:
            return
        media = str(v.get("media") or "").upper()
        warn = str(v.get("warning") or "")
        self.plan["target"] = dict(v)
        self.plan["target_drive"] = drive
        self.plan["target_warning"] = warn
        root = str(v.get("root") or (drive + "\\"))
        self.plan["path"] = str(Path(root) / "pagefile.sys")
        try:
            self._drive_warn.configure(
                text=(warn or "SSD：推荐；写入速度较快。"),
                fg=(GOLD if media != "SSD" else GREEN))
        except Exception:
            pass
        try:
            self._detail_lbl.configure(text=self._detail_text())
        except Exception:
            pass
        # 用户切换盘符后按新目标重算选项：在机械盘上是“创建（较慢）”，
        # 在已有 20GB 的 SSD 上则不应继续显示“扩到 20GB”。
        if recompute and not getattr(self, "_drive_recomputing", False):
            self._drive_recomputing = True
            try:
                self.after(10, self._recompute_for_drive)
            except Exception:
                self._drive_recomputing = False

    def _recompute_for_drive(self):
        try:
            drive = str(self._drive_var.get() or "")
            plan = pagefile_setup.plan_for("", drive=drive)
            self._render_plan(plan)
        except Exception:
            pass
        finally:
            self._drive_recomputing = False

    def _detail_text(self) -> str:
        p = self.plan
        target = p.get("target") or {}
        lines = [f"物理内存：{float(p.get('ram_gb') or 0):.1f} GB"]
        lines.append(f"SSD 页面文件合计：{float(p.get('ssd_total_mb') or 0) / 1024:.1f} GB")
        hdd = p.get("hdd_entries") or []
        unk = p.get("unknown_entries") or []
        if hdd:
            lines.append("机械盘页面文件：" + "；".join(
                f"{e.get('drive')} 约 {float(e.get('total_mb') or 0) / 1024:.1f} GB"
                for e in hdd))
        if unk:
            lines.append("无法确认介质的页面文件：" + "；".join(
                f"{e.get('drive')} 约 {float(e.get('total_mb') or 0) / 1024:.1f} GB"
                for e in unk) + "（不会自动移除）")
        if target.get("drive"):
            warn = str(p.get("target_warning") or
                       pagefile_setup._volume_warning(target.get("media")))
            lines.append(f"当前选择：{target.get('drive')}（{target.get('media') or '介质未知'}，"
                         f"剩余 {target.get('free_gb')} GB）")
            if warn:
                lines.append(warn)
        lines.append("写入需要管理员权限；设置保存后必须重启才生效。")
        return "\n".join(lines)

    def _option_row(self, parent, opt: dict):
        row = tk.Frame(parent, bg=BG3)
        row.pack(fill="x", pady=3, padx=22)
        left = tk.Frame(row, bg=BG3)
        left.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=6)
        recommended = "推荐" in str(opt.get("label") or "")
        tk.Label(left, text=str(opt.get("label") or ""), bg=BG3,
                 fg=(GREEN if recommended else TXT), font=font(10, True),
                 anchor="w").pack(fill="x")
        tk.Label(left, text=str(opt.get("desc") or ""), bg=BG3, fg=TXT3,
                 font=font(8.5), anchor="w", justify="left",
                 wraplength=440).pack(fill="x")
        RButton(row, "选择", lambda oid=str(opt.get("id") or ""): self._pick(oid),
                width=92, height=32,
                style=("primary" if recommended else "secondary"),
                f=font(9)).pack(side="right", padx=10)

    def _pick(self, choice: str):
        self.result = choice
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass
        try:
            self.app.after_idle(lambda: self.on_choice(self.plan, choice))
        except Exception:
            try:
                self.on_choice(self.plan, choice)
            except Exception:
                pass

    def _recheck(self):
        """原地重新扫描并更新本窗口，不销毁/重建 Toplevel（避免闪动）。"""
        self.set_rechecking(True)
        if self.on_recheck:
            try:
                self.on_recheck(self)
            except Exception:
                self.set_rechecking(False)

    def _close(self):
        self.result = None
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


class _ThreadJob:
    """把后台安装函数伪装成 Popen：poll() 返回 None/0/1，共用原下载进度轮询。"""

    def __init__(self, fn):
        self.rc = None
        self.error = None
        self._fn = fn
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        try:
            self._fn()
            self.rc = 0
        except Exception as exc:
            self.error = exc
            self.rc = 1

    def poll(self):
        return self.rc


class App(tk.Tk):
    def __init__(self, smoke: bool = False):
        if os.name == "nt":
            try:
                import ctypes
                ctypes.WinDLL("shell32").SetCurrentProcessExplicitAppUserModelID(
                    ctypes.c_wchar_p("Victory.Launcher.1"))
            except Exception:
                pass
        super().__init__()
        # 主窗口先藏起来，界面建完再显示，避免用户看到半成品。
        self.withdraw()
        self.smoke = smoke
        self._ui_locked = True
        self._game_guide = None
        self._game_guide_sig = ""
        self._game_guide_pending = None
        self._game_guide_retry = None
        self.root_dir = portable_root()
        # 用户可能把新 exe 放到别的文件夹；先把旧存档/配置目录找出来，再读配置。
        # 已经记住且目录还在就直接用，避免每次启动都扫全盘。
        cached = load_json(app_dir() / "config.json", DEFAULT_CFG)
        saved_root = str(cached.get("data_root") or "").strip()
        self._legacy: dict = {}
        if saved_root:
            try:
                p = Path(clean_path(saved_root))
                if is_forbidden_data_root(p):
                    LOG.write("WARN", f"拒绝可疑存档目录：{p}（LGHUB/系统目录/盘根），改为重新发现")
                    self._legacy = {}
                elif (p / "data" / TITLE_IDS[0]).is_dir():
                    self._legacy = {"root": str(p), "cfg_dir": str(p),
                                    "saves": str(saves_root(p, TITLE_IDS[0])),
                                    "score": 1,
                                    # 启动路径不扫描存档树；数量交给后台 overview 显示。
                                    "saves_files": 0}
                    self.data_root = p
                else:
                    self._legacy = {}
            except Exception:
                self._legacy = {}
        if not self._legacy:
            # 只给 2 秒预算：先让窗口出来，剩下的交给后台补扫。
            # V1.7.1 在这里同步扫所有盘（每盘 160 个目录 × 每个 40~100 个子目录），
            # 窗口还没出来就先卡几秒。
            self._legacy = core.discover_user_data(self.root_dir, budget=0.3)
            self._need_data_rescan = bool(self._legacy.get("partial"))
        if not self._legacy or not self._legacy.get("root"):
            self.data_root = self.root_dir
        else:
            self.data_root = Path(self._legacy["root"])
        # 启动器自身也写入独显偏好；本次进程可能已按旧偏好启动，
        # 但下一次以及它拉起的 victory.exe 会走高性能 GPU。
        # 写注册表不是启动必需，延后到窗口出来之后再做，避免拖慢启动。
        self.after(2600, self._apply_gpu_pref_bg)
        self._restore_data()
        self.cfg = load_json(app_dir() / "config.json", DEFAULT_CFG)
        # 旧配置/首次启动可能没有 mouse 子项；1.9.31 起默认开启鼠标视角，
        # 这里逐项补默认，避免界面显示关闭、引擎写 MOUSE_RIGHT=0。
        try:
            if not isinstance(self.cfg.get("mouse"), dict):
                self.cfg["mouse"] = {}
            for _k, _v in DEFAULT_CFG["mouse"].items():
                self.cfg["mouse"].setdefault(_k, _v)
        except Exception:
            LOG.write("WARN", "鼠标默认值迁移失败：" + traceback.format_exc())
        # 画质页只读缓存；后台预热一次 DLSS 能力判断，避免首开同步等 nvidia-smi。
        # warm 线程会和 Tk 抢 GIL，实测让首屏控件创建慢 200ms+；
        # 窗口显示后再预热，页面读缓存即可。
        try:
            self.after(320, lambda: nvidia_fg.warm_capability(
                self.root_dir, self.cfg.get("hw_result")))
        except Exception:
            pass
        # 不再把旧配置里的 layer=nvidia 强制改回 fox。
        # 保留用户已经选定的分支；没设过时用内置 RTX 调优版。
        # LSFG：缓存目录固定到启动器缓存根，用户选定目录优先于全盘扫描。
        fg.set_scan_cache_dir(runtime_cache_root(self.root_dir))
        ext0 = self.cfg.get("external_fg") if isinstance(self.cfg.get("external_fg"), dict) else {}
        ld0 = str((ext0 or {}).get("lossless_dir") or "").strip()
        if ld0:
            fg.set_lossless_search_dirs([ld0])
        self._nvidia_stable_retry = False
        self._nvidia_disable_sm86_once = False
        self._launch_is_nvidia = False
        # V1.9.8 hotfix：游戏进程/启动会话状态，供按钮和日志判断用。
        self._game_active = False
        self._game_pid = 0
        self._fg_scan_progress = {}
        self._fg_scan_after = None
        # victory 的合法 --console 只有 series-x / series-s。旧版 UI 存过
        # scarlett / xbox-series-x，必须迁移，不然每次启动都是退出码 2。
        if self.cfg.get("console") in ("scarlett", "series-s"):
            self.cfg["console"] = "series-s"
        elif self.cfg.get("console") in ("xbox-series-x", "series-x"):
            self.cfg["console"] = "series-x"
        else:
            self.cfg["console"] = "series-s"
        # 画质字段逐项稳定下来；旧配置/手改值非法就回默认。
        self.cfg["graphics"] = normalize_graphics(self.cfg.get("graphics"))
        # config 的 fg_mode 与 graphics.framegen 必须一开始就一致。
        # 现场 fsr3_fg=true + framegen=6 会显示 6x，但 CLI 归一化后只发 2x。
        try:
            tune0 = normalize_rtx_tune(self.cfg.get("rtx_tune"))
            mode0 = str(tune0.get("fg_mode") or "ask").strip().lower()
            g0 = self.cfg["graphics"]
            if mode0 in ("fsr3", "fsr", "fsr3_2x"):
                g0["framegen"] = 2
                tune0["fsr3_fg"] = True
            elif mode0 == "mfg":
                g0["framegen"] = max(2, min(6, int(g0.get("framegen") or 4)))
                tune0["fsr3_fg"] = False
            elif mode0 == "off":
                g0["framegen"] = 0
                tune0["fsr3_fg"] = False
        except Exception:
            pass
        # NVIDIA 分支默认走原版 1.4.3 兼容；已知坏默认只迁移一次。
        layer_now = str(self.cfg.get("layer") or NVIDIA_LAYER_ID).lower()
        if layer_now == "nvidia" and "rtx_compat" not in self.cfg:
            self.cfg["rtx_compat"] = True
        if (layer_now == "nvidia" and not self.cfg.get("rtx_compat_migrated")
                and is_bad_rtx_default(self.cfg.get("graphics"))):
            self.cfg["graphics"] = dict(RTX_COMPAT_DEFAULT)
            self.cfg["rtx_tune"] = dict(RTX_COMPAT_TUNE)
            self.cfg["console"] = "series-s"
            self.cfg["rtx_compat"] = True
            self.cfg["rtx_compat_migrated"] = 1
            try:
                save_json(app_dir() / "config.json", self.cfg)
            except Exception:
                pass
        # 启动参数从启动页迁到“画质与性能”，变量必须在这里先建，
        # 否则先打开画质页时 _page_video / save_cfg 会拿不到 var_console。
        self.var_console = tk.StringVar(value=self.cfg.get("console", "series-s"))
        self.var_unimpl = tk.StringVar(value=self.cfg.get("unimplemented", "trap"))
        self.var_relay = tk.StringVar(value=self.cfg.get("relay", "gpu"))
        self.var_loglevel = tk.StringVar(value=self.cfg.get("log", "info"))
        # Win10 兼容模式 auto/on/off；旧配置没这一项时自动判断系统。
        w10 = str(self.cfg.get("win10_compat") or "auto").strip().lower()
        if w10 not in ("auto", "on", "off"):
            w10 = "auto"
        self.cfg["win10_compat"] = w10
        saved_data = str(self.cfg.get("data_root") or "").strip()
        if saved_data:
            try:
                p = Path(clean_path(saved_data))
                if is_forbidden_data_root(p):
                    LOG.write("WARN", f"配置里的存档目录不可用：{p}，保留自动发现结果")
                elif (p / "data" / TITLE_IDS[0]).is_dir():
                    self.data_root = p
                    self._legacy = {"root": str(p), "cfg_dir": str(p),
                                    "saves": str(saves_root(p, TITLE_IDS[0])),
                                    "score": 1,
                                    # 启动路径不扫描存档树；数量交给后台 overview 显示。
                                    "saves_files": 0}
            except Exception:
                pass
        self.cfg["data_root"] = str(self.data_root)
        if str(cached.get("data_root") or "") != str(self.data_root):
            save_json(app_dir() / "config.json", self.cfg)
        # 键盘/热键单独存 keymap.json，和配置分开，免得互相覆盖。
        _keymap_file = app_dir() / "keymap.json"
        self.keys = load_json(_keymap_file, {})
        if not self.keys.get("game") and not self.keys.get("hotkeys"):
            _legacy = load_json(app_dir() / "keys.json", {})
            if _legacy.get("game") or _legacy.get("hotkeys"):
                self.keys = _legacy
        if not self.keys:
            self.keys = json.loads(json.dumps(core.DEFAULT_KEYS))
        # 迁移 X/C 换弹到真实 R；引擎已补入 R 的扫描码支持。
        _legacy_keys = int(self.keys.get("schema") or 0) < 38
        _normalized_keys, _key_notes = core.normalize_game_keys(
            self.keys.get("game"), legacy=_legacy_keys)
        self.keys["game"] = _normalized_keys
        self.keys["schema"] = 38
        self.keys.setdefault("hotkeys", dict(core.DEFAULT_KEYS["hotkeys"]))
        # 键位、引擎与 HUD 必须始终同时下发，不能关掉其中一条造成错位。
        self.keys["pass_env"] = True
        if _legacy_keys or _key_notes:
            save_json(_keymap_file, self.keys)
        for _note in _key_notes:
            LOG.write("INFO", "键位迁移：" + _note)
        self.info = core.GameInfo(note="未检测")
        self.locator = core.Locator(self.cfg, lambda s: self.ui(lambda: self.log(s)))
        self.ui_q: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.cancel = threading.Event()
        self.dl_progress = None
        self._images = {}
        self._last_banner_w = 0
        self._closing = False
        self._minimizing = False
        self._map_ignore = False
        self._tray = None
        self._pre_min_geom = ""
        self._borderless = True
        self._warm_dialog = None
        self._fs_prompt = None
        self._launch_fullscreen = str(self.cfg.get("fullscreen_mode") or "ask").lower() != "windowed"
        self._job_seq = 0
        # 存档页：扫描/解析/导入全部走独立线程，不能占用 UI 线程或全局 worker。
        self._save_lib_obj = None
        self._save_lib_lock = threading.Lock()
        self._save_op_lock = threading.Lock()
        self._save_refresh_lock = threading.Lock()
        self._save_refresh_busy = False
        self._save_refresh_pending = False
        self._save_refresh_seq = 0
        self._save_last = None
        self._save_watcher = None
        self._save_dirty = False
        self._auto_checking = True
        self._auto_deep = False
        self._detect_inflight = False
        self._detect_done = False
        self._detect_failed = False
        self._hw_cache = (self.cfg.get("hw_result")
                          if self.cfg.get("hw_ver") == 2
                          and isinstance(self.cfg.get("hw_result"), dict) else None)
        # 本进程只探测一次：硬件探测结果按 game_dir + exe mtime 固化，
        # 切页/重复点“自动识别”都共用；只有换游戏目录或显式重新检测才失效。
        self._hw_probe_cache = None
        self._hw_probe_lock = threading.Lock()
        # 组件探测同样只做一次：自动识别/切页读缓存，只有下载完成或用户点
        # “重新检查”才失效。
        self._dlss_count_cache = None
        self._dlss_avail_cache = None
        self._fsr_avail_cache = None
        self._fsr_complete_cache = None
        self._verified_code = ""
        self._page = "launch"

        self.title(f"{BRAND_NAME} V{APP_VERSION}")
        self.win_w, self.win_h = W, H
        self._place_window()
        self.minsize(int(self.win_w * 0.8), int(self.win_h * 0.8))
        self.resizable(False, False)
        self.configure(bg=BG)
        try:
            # 保持普通顶层窗口（Windows 才保证任务栏按钮），再把系统标题栏样式去掉。
            self.overrideredirect(False)
            self._borderless = True
            self.update_idletasks()
            self._apply_borderless()
            self._place_window()      # 去掉边框后按 1260×930 重新居中
        except Exception:
            self._borderless = False
        self._set_icon()
        self._taskbar_fix()
        self._style_ttk()
        self._build()
        self._bind_hotkeys()
        self.after(600, lambda: getattr(self, "scroll_host", None) and self.scroll_host.refresh())
        self.bind("<Map>", self._restore_borderless)
        self.bind("<Unmap>", self._on_unmap)
        # Tk 的窗口句柄在首次 Map 后才稳定；稍后再贴一次任务栏/Alt+Tab 图标
        self.after(260, lambda: self._set_icon(force=True))
        self.after(1100, lambda: self._set_icon(force=True))
        self.after(300, self._taskbar_fix)
        self.after(1200, self._taskbar_fix)
        self.after(900, self._recenter_exact)
        self.after(1800, self._recenter_exact)
        self.after(70, self._pump)
        threading.Thread(target=self._ui_watchdog_loop, daemon=True).start()
        # 全局只做竖向滚轮；Text/下拉/尺度条保留自己的原生滚动。
        self.bind_all("<MouseWheel>", self._on_mousewheel_all, add="+")
        self.after(120, self._first_scan)
        self._first_scan_waits = 0
        self.after(1800, self._bg_scan_user_data)
        # 启动器打开时后台预热一次硬件探测；之后自动识别/切页只读缓存。
        self.after(1100, self._warm_hw_probe_once)
        if smoke:
            self.after(2200, self._smoke_done)
        self.after(40, self._enter_launcher)
        # 修改器自动挂载：页面打开时刷新列表；游戏运行中即使页面没开也会
        # 自动挂载（可在修改器页关掉自动加载）。
        self.after(1200, self._trainer_auto_loop)
        # 模态抓取看门狗：兜住"弹窗把输入吃死、界面点不动"的历史问题。
        self.after(2000, self._grab_guard)
        # 启动后延迟检查虚拟内存；机械盘/SSD 不足场景按介质分层询问。
        self._pagefile_dlg = None
        self._pagefile_pending = None
        self.after(9000, self._pagefile_boot_check)
        # 笔记本电源计划：主界面出来后再检测，避免和启动引导抢模态。
        self._power_plan_dlg = None
        self.after(2600, self._power_plan_boot_check)
        self.after(5000, self._restore_pending_sessions)

    # 基础

    def _on_mousewheel_all(self, event):
        """滚轮落到哪个页面，就滚哪个整页；不产生任何横向滚动。"""
        try:
            w = event.widget
            cls = w.winfo_class()
            # 原生可滚控件保留自己的行为，避免一次滚轮滚两层。
            # TCombobox / Scale 不在这里放行：它们会改选项/数值，必须先走
            # _wheel_guard，把滚动转给整页。
            if cls in ("Text", "Listbox", "TSpinbox"):
                return None
            if cls == "TCombobox" and self._combo_popdown_open(w):
                return None
            d = int(getattr(event, "delta", 0) or 0)
            if d == 0:
                d = 120 if int(getattr(event, "num", 0) or 0) == 4 else -120
            if d == 0:
                return None
            # 用户已经主动滚动，浮层立即让位（V1.9.5）
            if getattr(self, "_video_tip", None) is not None:
                self._hide_video_tip()
            if self._scroll_page_from(w, d):
                return "break"
            return None
        except Exception:
            return None

    def _scroll_page_from(self, widget, delta: int) -> bool:
        p = widget
        host = None
        while p is not None:
            if isinstance(p, SmoothScrollHost):
                host = p
                break
            p = getattr(p, "master", None)
        if host is None or host._max_px() <= 0:
            return False
        host.wheel(-int(delta) / 120.0)
        return True

    def _combo_popdown_open(self, widget) -> bool:
        """下拉列表展开时让原生列表自己滚；收起时不改选项。"""
        try:
            pop = widget.tk.call("ttk::combobox::PopdownWindow", str(widget))
            if not pop:
                return False
            return bool(int(widget.tk.call("winfo_ismapped", pop)) or
                        int(widget.tk.call("winfo_viewable", pop)))
        except Exception:
            return False

    def _wheel_guard(self, widget):
        """控件级截住滚轮，再转发给整页；展开的下拉列表放行。"""
        def handler(event):
            try:
                if widget.winfo_class() == "TCombobox" and self._combo_popdown_open(widget):
                    return None
                d = int(getattr(event, "delta", 0) or 0)
                if d == 0:
                    num = int(getattr(event, "num", 0) or 0)
                    d = 120 if num == 4 else (-120 if num == 5 else 0)
                if d and self._scroll_page_from(widget, d):
                    return "break"
                # 即使页面已经滚到边界，也不能把事件交回 Combobox/Scale。
                return "break"
            except Exception:
                return "break"

        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            try:
                widget.bind(seq, handler, add="+")
            except Exception:
                pass

    def _fit_content_height(self):
        """小屏上页面被压扁时，把窗口往上顶一点，别把最后一行（弹幕/按钮）裁掉。

        页面是 place(relheight=1) 铺满 holder 的，内容比窗口高就直接截断；
        这里量一下页面自然高度，按差值加窗高，上限是工作区高度。
        """
        try:
            self.update_idletasks()
            need = max((f.winfo_reqheight() for f in self.pages.values()), default=0)
            cur = self.pages["launch"].winfo_height() if self.pages.get("launch") else 0
            extra = need - cur
            if extra < 6 or not cur:
                return
            area = self._monitor_area(getattr(self, "_hwnd", 0)) or self._work_area()
            max_h = area[3] - 8
            nh = int(min(max_h, self.win_h + extra + 4))
            if nh - self.win_h < 6:
                return
            self.win_h = nh
            gw = max(700, self.win_w - (16 if getattr(self, "_borderless", False) else 0))
            x = self.winfo_rootx()
            y = int(min(max(area[1], self.winfo_rooty()), area[1] + max(0, area[3] - nh)))
            self.geometry(f"{gw}x{nh}+{x}+{y}")
            LOG.write("INFO", f"页面内容比可见区高 {extra}px，窗口高度自适应为 {nh}。")
        except Exception:
            LOG.write("WARN", "自适应窗口高度失败：" + traceback.format_exc())

    @staticmethod
    def _work_area() -> tuple:
        """主屏可用区域（扣掉任务栏）。拿不到就退回整屏。"""
        try:
            import ctypes
            from ctypes import wintypes
            r = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)
            if r.right - r.left > 400 and r.bottom - r.top > 300:
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:
            pass
        return 0, 0, 1920, 1040

    @staticmethod
    def _monitor_area(hwnd=None) -> tuple:
        """hwnd 所在那块显示器的可用区域；多屏时用这块，避免把副屏弹窗拽回主屏。"""
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD),
                            ("rcMonitor", wintypes.RECT),
                            ("rcWork", wintypes.RECT),
                            ("dwFlags", wintypes.DWORD)]

            u = ctypes.windll.user32
            u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            u.MonitorFromWindow.restype = wintypes.HANDLE
            u.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
            u.GetMonitorInfoW.restype = wintypes.BOOL
            mon = u.MonitorFromWindow(wintypes.HWND(int(hwnd)) if hwnd else None, 2)
            if mon:
                mi = MONITORINFO()
                mi.cbSize = ctypes.sizeof(MONITORINFO)
                if u.GetMonitorInfoW(mon, ctypes.byref(mi)):
                    r = mi.rcWork
                    if (r.right - r.left > 400) and (r.bottom - r.top > 300):
                        return (r.left, r.top, r.right - r.left, r.bottom - r.top)
        except Exception:
            pass
        return None

    def _center_popup(self, win, w: int, h: int):
        """所有自绘弹窗统一相对主窗口正中；主窗口不可见时退回工作区正中。

        首次 map 时 transient/overrideredirect 仍可能把窗口拉到 0,0，
        因此不再只钉一次，而是在 map 后和 0/80/250/500ms 各钉一次。
        """
        def place():
            try:
                if not win.winfo_exists():
                    return
                self.update_idletasks()
                hwnd = getattr(self, "_hwnd", 0)
                if self.winfo_viewable() and self.winfo_width() > 300:
                    x = self.winfo_rootx() + (self.winfo_width() - w) // 2
                    y = self.winfo_rooty() + (self.winfo_height() - h) // 2
                else:
                    wx, wy, ww, wh = self._work_area()
                    x = wx + (ww - w) // 2
                    y = wy + (wh - h) // 2
                # 只在“主窗口所在那块屏”的可用区域里夹，副屏/竖屏都不会跑出边界
                area = self._monitor_area(hwnd) or self._work_area()
                wx, wy, ww, wh = area
                x = max(wx, min(x, wx + max(0, ww - w)))
                y = max(wy, min(y, wy + max(0, wh - h)))
                win.geometry(f"{w}x{h}+{x}+{y}")
            except Exception:
                try:
                    win.geometry(f"{w}x{h}")
                except Exception:
                    pass

        place()
        try:
            for ms in (0, 80, 250, 500):
                win.after(ms, place)
        except Exception:
            pass
        try:
            win.bind("<Map>", lambda _e: win.after(40, place), add="+")
        except Exception:
            pass

    def _set_geom_exact(self, geom: str):
        """按 GetWindowRect 的精确外框设置 geometry（去掉 Tk 8px×2 边框补偿）。"""
        try:
            parts = geom.split("+")
            w, h = [int(v) for v in parts[0].split("x")]
            x, y = int(parts[1]), int(parts[2])
            if os.name == "nt" and getattr(self, "_borderless", False):
                w = max(800, w - 16)
            self.geometry(f"{w}x{h}+{x}+{y}")
        except Exception:
            try:
                self.geometry(geom)
            except Exception:
                pass

    def _recenter_exact(self):
        if self.state() == "normal":
            self._place_window()

    def _place_window(self):
        """1260×930 基准，在工作区里居中；小屏按可用高度整体缩放。"""
        wx, wy, ww, wh = self._work_area()
        target_w, target_h = W, H
        avail_w = max(800, ww - 16)
        avail_h = max(600, wh - 16)
        sc = min(1.0, avail_w / target_w, avail_h / target_h)
        # 首次定位时把缩放应用到整套控件；之后的重新居中直接沿用算好的比例，
        # 否则第二次调用会退回 1.0，把小屏缩放又撑回去。
        if not getattr(self, "_ui_sc", 0.0):
            forced = requested_ui_scale()
            s = forced or sc
            if s and abs(1.0 - s) >= 0.02:
                apply_ui_scale(s)
                sc = min(UI_SCALE, avail_w / target_w, avail_h / target_h)
            self._ui_sc = sc
            if abs(1.0 - sc) >= 0.02:
                self.log(f"屏幕可用区 {ww}×{wh}，界面按 {int(sc * 100)}% 缩放。", "dim")
        else:
            sc = self._ui_sc
        w, h = int(target_w * sc), int(target_h * sc)
        ui = self.cfg.get("ui") if isinstance(self.cfg.get("ui"), dict) else {}
        if ui.get("ver") != UI_VER or int(ui.get("w") or 0) != w or int(ui.get("h") or 0) != h:
            self.cfg["ui"] = {"w": w, "h": h, "scale": round(sc, 3), "ver": UI_VER}
            try:
                save_json(app_dir() / "config.json", self.cfg)
                self._mirror_data()
            except Exception:
                pass
        self.win_w, self.win_h = w, h
        x = wx + max(0, (ww - w) // 2)
        y = wy + max(0, (wh - h) // 2)
        # 普通顶层去标题栏后 Tk 会额外算 8px 两侧边框；减去后 GetWindowRect 才是精确 1260。
        geom_w = max(800, w - (16 if os.name == "nt" and getattr(self, "_borderless", False) else 0))
        try:
            self.geometry(f"{geom_w}x{h}+{x}+{y}")
        except Exception:
            self.geometry(f"{geom_w}x{h}")

    def _backup_dir(self) -> Path:
        return self.data_root / "data" / "_backup" / "launcher-latest"

    def _restore_data(self):
        """换启动器/换位置之后，从旧目录或最近镜像里恢复 config/keys。"""
        try:
            old = self._legacy or {}
            old_cfg = Path(old.get("cfg_dir") or old.get("root") or "")
            bak = self._backup_dir()
            for name in ("config.json", "keys.json"):
                dst = app_dir() / name
                src = bak / name
                if not dst.is_file() and src.is_file():
                    shutil.copy2(src, dst)
                    LOG.write("INFO", f"已从镜像恢复 {name}")
                    continue
                if not dst.is_file() and old_cfg:
                    src = Path(old.get("keys_file" if name == "keys.json" else "cfg_file")
                               or (old_cfg / name))
                    if src.is_file():
                        shutil.copy2(src, dst)
                        LOG.write("INFO", f"已从旧目录恢复 {name}：{src}")
        except Exception as e:
            LOG.write("WARN", f"恢复用户数据失败：{e}")

    def _mirror_data(self):
        """把 config/keys 异步镜像到 data\\_backup\\launcher-latest。

        旧版在 Tk 主线程里 shutil.copy2；备份目录在机械盘/杀软扫描目录时，
        每次改下拉框都会卡 100–300ms。现在合并成单后台线程，连续保存只跑
        最后一轮，界面不等磁盘。
        """
        self._mirror_pending = True
        lock = getattr(self, "_mirror_lock", None)
        if lock is None:
            lock = self._mirror_lock = threading.Lock()
        with lock:
            if getattr(self, "_mirror_busy", False):
                return
            self._mirror_busy = True

        def work():
            while True:
                with lock:
                    self._mirror_pending = False
                try:
                    bak = self._backup_dir()
                    bak.mkdir(parents=True, exist_ok=True)
                    keys = getattr(self, "_mirror_keys", None)
                    if keys is None:
                        keys = self._mirror_keys = {}
                    for name in ("config.json", "keys.json"):
                        src = app_dir() / name
                        if not src.is_file():
                            continue
                        st = src.stat()
                        key = (int(st.st_mtime), st.st_size)
                        if keys.get(name) == key:
                            continue
                        shutil.copy2(src, bak / name)
                        keys[name] = key
                except Exception as e:
                    LOG.write("WARN", f"镜像备份失败：{e}")
                with lock:
                    if not self._mirror_pending:
                        self._mirror_busy = False
                        return

        threading.Thread(target=work, name="mirror-data", daemon=True).start()

    def _set_icon(self, force: bool = False):
        ico = core.asset("app.ico")
        # iconbitmap(default=...) 会再走一次 Tk 的 ico 解析/缩略图，
        # 实测约 100ms；下面 LoadImageW + WM_SETICON 已经把大小图标都设齐。
        # HICON 只加载一次：每次恢复窗口都 LoadImage 256/32 会明显卡顿
        try:
            import ctypes
            hwnd = getattr(self, "_hwnd", 0) or self.winfo_id()
            key = (str(ico), int(hwnd))
            if not force and getattr(self, "_icon_key", None) == key:
                return
            if ico.exists() and os.name == "nt":
                h = ctypes.windll.user32.LoadImageW(0, str(ico), 1, 256, 256,
                                                    0x00000010)
                hs = ctypes.windll.user32.LoadImageW(0, str(ico), 1, 32, 32,
                                                     0x00000010)
                if h:
                    for which in (1, 0):      # ICON_BIG, ICON_SMALL
                        ctypes.windll.user32.SendMessageW(hwnd, 0x0080, which, h)
                    u = ctypes.windll.user32
                    u.SetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                                   ctypes.c_void_p]
                    u.SetClassLongPtrW.restype = ctypes.c_void_p
                    u.SetClassLongPtrW(hwnd, -14, h)          # GCLP_HICON
                    if hs:
                        u.SetClassLongPtrW(hwnd, -34, hs)     # GCLP_HICONSM
                self._icon_big, self._icon_small = h, hs
                self._icon_key = key
        except Exception:
            pass
        try:
            from PIL import Image, ImageTk
            p = core.asset("logo44.png")
            if p.exists() and "icon" not in self._images:
                im = Image.open(p).convert("RGBA").resize((32, 32))
                self._images["icon"] = ImageTk.PhotoImage(im)
                self.iconphoto(True, self._images["icon"])
        except Exception:
            pass

    def _apply_borderless(self):
        """普通顶层窗口去系统标题栏：保留 WS_OVERLAPPED，任务栏按钮才会在前台显示。"""
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            u.GetAncestor.restype = wintypes.HWND
            root = u.GetAncestor(wintypes.HWND(self.winfo_id() or 0), 2) or \
                wintypes.HWND(self.winfo_id() or 0)
            self._hwnd = int(root)
            get_long = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
            set_long = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
            get_long.argtypes = [wintypes.HWND, ctypes.c_int]
            get_long.restype = ctypes.c_void_p
            set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
            set_long.restype = ctypes.c_void_p
            u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_uint]
            style = int(get_long(root, -16) or 0)
            # 去掉 WS_CAPTION 和 WS_THICKFRAME：无系统标题栏、无 8px 拉伸边框，
            # 窗口尺寸才和 1260×930 完全一致。
            new = (style & ~(0x00C00000 | 0x00040000 | 0x00800000)) | 0x00020000
            if new != style:
                set_long(root, -16, ctypes.c_void_p(new))
                u.SetWindowPos(root, None, 0, 0, 0, 0, 0x0027)
            self._hwnd = int(root)
        except Exception as e:
            LOG.write("WARN", f"无边框样式设置失败：{e}")

    def _taskbar_fix(self):
        """给实际的顶层窗口加 WS_EX_APPWINDOW：无边框窗口也要有任务栏按钮和图标。"""
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            u.GetAncestor.restype = wintypes.HWND
            base = wintypes.HWND(self.winfo_id() or 0)
            root = u.GetAncestor(base, 2) or base  # GA_ROOT
            self._hwnd = int(root)

            get_long = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
            set_long = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
            get_long.argtypes = [wintypes.HWND, ctypes.c_int]
            get_long.restype = ctypes.c_void_p
            set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
            set_long.restype = ctypes.c_void_p
            u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_uint]
            u.SetWindowPos.restype = wintypes.BOOL

            GWL_EXSTYLE, GWL_STYLE, GWLP_HWNDPARENT = -20, -16, -8
            TOOLWIN, APPWIN, MINBOX = 0x00000080, 0x00040000, 0x00020000
            style = int(get_long(root, GWL_EXSTYLE) or 0)
            new_style = (style & ~TOOLWIN) | APPWIN
            changed = new_style != style
            if changed:
                set_long(root, GWL_EXSTYLE, ctypes.c_void_p(new_style))
            st = int(get_long(root, GWL_STYLE) or 0)
            new_st = st | MINBOX
            if new_st != st:
                set_long(root, GWL_STYLE, ctypes.c_void_p(new_st))
                changed = True
            # 有无主窗口（owner）也会让任务栏不显示按钮；直接清掉。
            try:
                set_long(root, GWLP_HWNDPARENT, None)
                changed = True
            except Exception:
                pass
            if changed:
                u.SetWindowPos(root, None, 0, 0, 0, 0, 0x0027)  # FRAMECHANGED
            self._taskbar_list(True)       # 主动加入任务栏，前台也显示按钮
            self._set_icon()               # 实际的顶层 HWND 上贴任务栏图标（有缓存）
        except Exception as e:
            LOG.write("WARN", f"任务栏图标设置失败：{e}")

    def _taskbar_list(self, add: bool = True):
        """用 ITaskbarList::AddTab/DeleteTab 控制任务栏按钮。

        WM_SETICON/WS_EX_APPWINDOW 只能让 Windows“愿意”显示，无边框 Tk
        窗口在前台时仍可能不出按钮；这里显式加入/移除任务栏标签页。
        """
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes
            class GUID(ctypes.Structure):
                _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                            ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]
            CLSID = GUID(0x56FDF344, 0xFD6D, 0x11D2,
                         (ctypes.c_ubyte * 8)(0x95, 0x89, 0x00, 0xC0, 0x4F, 0xD9, 0x0E, 0x8A))
            IID = GUID(0x56FDF342, 0xFD6D, 0x11D2,
                       (ctypes.c_ubyte * 8)(0x95, 0x89, 0x00, 0xC0, 0x4F, 0xD9, 0x0E, 0x8A))
            if getattr(self, "_tb_obj", None) is None:
                try:
                    ctypes.windll.ole32.CoInitialize(None)
                except Exception:
                    pass
                ole = ctypes.windll.ole32
                ole.CoCreateInstance.restype = ctypes.c_long
                ole.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                 ctypes.c_uint, ctypes.c_void_p,
                                                 ctypes.c_void_p]
                p = ctypes.c_void_p()
                hr = ole.CoCreateInstance(ctypes.byref(CLSID), None, 1,
                                          ctypes.byref(IID), ctypes.byref(p))
                if hr != 0 or not p:
                    return
                self._tb_obj = p
                vt = ctypes.cast(p, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
                self._tb_init = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vt[3])
                self._tb_add = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p,
                                                  wintypes.HWND)(vt[4])
                self._tb_del = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p,
                                                  wintypes.HWND)(vt[5])
                if self._tb_init(p) != 0:
                    self._tb_obj = None
                    return
            hwnd = int(getattr(self, "_hwnd", 0) or 0)
            if not hwnd:
                return
            if add and not getattr(self, "_tb_added", False):
                if self._tb_add(self._tb_obj, wintypes.HWND(hwnd)) == 0:
                    self._tb_added = True
            elif (not add) and getattr(self, "_tb_added", False):
                try:
                    self._tb_del(self._tb_obj, wintypes.HWND(hwnd))
                finally:
                    self._tb_added = False
        except Exception as e:
            LOG.write("WARN", f"任务栏标签设置失败：{e}")

    def _build_titlebar(self):
        """自绘标题栏：没有系统白条，左边图标+名字，右边最小化/关闭，整条可拖动。"""
        bar = tk.Frame(self, bg="#0d1119", height=TITLEBAR_H)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        self.titlebar = bar

        icon = tk.Canvas(bar, width=24, height=24, bg="#0d1119", highlightthickness=0, bd=0)
        icon.pack(side="left", padx=(10, 6), pady=(TITLEBAR_H - 24) // 2)
        try:
            from PIL import Image, ImageTk, ImageDraw
            im = Image.open(core.asset("logo480.png")).convert("RGBA").resize((24, 24), Image.LANCZOS)
            mask = Image.new("L", (24, 24), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, 23, 23), fill=255)
            im.putalpha(mask)
            self._images["tb_icon"] = ImageTk.PhotoImage(im)
            icon.create_image(0, 0, image=self._images["tb_icon"], anchor="nw")
        except Exception:
            icon.create_oval(1, 1, 22, 22, fill=ACCENT2, outline="")

        title = tk.Label(bar, text=BRAND_NAME, bg="#0d1119", fg=TXT, font=font(10, True))
        title.pack(side="left")
        ver = tk.Label(bar, text=f"V{APP_VERSION}", bg="#0d1119", fg=TXT3, font=mono(9))
        ver.pack(side="left", padx=(8, 0))

        WinBtn(bar, "×", self._win_close, danger=True).pack(side="right", padx=(0, 8),
                                                           pady=(TITLEBAR_H - 28) // 2)
        WinBtn(bar, "—", self._win_min).pack(side="right", pady=(TITLEBAR_H - 28) // 2)

        for w in (bar, title, ver):
            w.bind("<Button-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
            w.bind("<ButtonRelease-1>", self._drag_end)
            w.bind("<Double-Button-1>", lambda e: None)

    @staticmethod
    def _drag_target(start_left: int, start_top: int, start_x: int, start_y: int,
                     cur_x: int, cur_y: int) -> tuple:
        """绝对拖动目标：只按起点的光标差移动，不做逐帧增量累加。"""
        return (int(start_left) + int(cur_x) - int(start_x),
                int(start_top) + int(cur_y) - int(start_y))

    def _drag_start(self, ev):
        """V1.9.42：统一走 NativeDrag，合并高频鼠标事件，避免拖动时刷屏重绘。"""
        return NativeDrag.press(self, ev)

    def _drag_move(self, ev):
        return NativeDrag.move(self, ev)

    def _drag_end(self, ev=None):
        return NativeDrag.release(self)

    def _win_min(self):
        """最小化到任务栏：保持窗口在原位置，贴 HICON 后立即 iconify。

        早期版本先把窗口移到屏幕外、再切普通窗口，任务栏缩略图会变成
        一个空白小框，用户看到“最小化弹出一个框”。现在不再移屏，
        窗口位置留在原处，恢复也几乎不用重排，卡顿明显减少。
        """
        try:
            self._pre_min_geom = self.winfo_geometry()
            self._minimizing = True
            self._map_ignore = True
            # 必须在当前位置切普通顶层，任务栏才会接管；切完立刻 iconify，
            # 中间不安排延时，避免闪出原生标题栏小框。
            self.overrideredirect(False)
            self.update_idletasks()
            self._taskbar_fix()
            self._set_icon(force=True)
            self.iconify()
            self.after(120, lambda: setattr(self, "_map_ignore", False))
        except Exception:
            try:
                self.iconify()
            except Exception:
                pass

    def _do_iconify(self):
        try:
            self.update_idletasks()
            self._taskbar_fix()
            self._set_icon(force=True)
            self.iconify()
        except Exception:
            pass
        self.after(80, lambda: setattr(self, "_map_ignore", False))

    def _on_unmap(self, _ev=None):
        """最小化时的窗口事件；单机版没有浮层要收，留个空实现给 bind。"""
        pass

    def _restore_borderless(self, _ev=None):
        """从任务栏点回来：恢复尺寸和无边框。"""
        if getattr(self, "_ui_locked", False):
            return
        if getattr(self, "_map_ignore", False):
            return
        if not getattr(self, "_minimizing", False):
            return
        try:
            self._minimizing = False
            geom = getattr(self, "_pre_min_geom", "")
            if geom:
                self._set_geom_exact(geom)
            if self._borderless:
                self._apply_borderless()
            # 补一次 APPWINDOW/任务栏，避免恢复后图标消失
            self.after(30, self._taskbar_fix)
        except Exception:
            pass

    def _win_close(self):
        """点 ×：按记住的选择执行；没记住就问一次。"""
        action = str(self.cfg.get("close_action") or "").strip().lower()
        if action == "exit":
            self._exit_app()
            return
        if action == "tray":
            self._hide_to_tray()
            return
        try:
            self._close_dialog()
        except Exception:
            LOG.write("WARN", "关闭弹窗失败：" + traceback.format_exc())
            self._exit_app()

    def _ensure_tray(self):
        if self._tray is None:
            self._start_tray()
        return self._tray

    def _start_tray(self):
        if os.name != "nt":
            return
        try:
            from tray_icon import TrayIcon
            self._tray = TrayIcon(core.asset("app.ico"),
                                  on_show=lambda: self.ui(self._show_from_tray),
                                  on_exit=lambda: self.ui(self._exit_app))
            self._tray.start()          # 非阻塞：建图标在后台线程，界面不卡
            self.after(700, self._verify_tray)
        except Exception as e:
            LOG.write("WARN", f"托盘图标创建失败：{e}")
            self._tray = None

    def _verify_tray(self):
        """托盘没建成功就把窗口放回来，别让用户找不到程序。"""
        t = self._tray
        if t is None or getattr(t, "ok", False):
            return
        LOG.write("WARN", "托盘图标没有建起来，已恢复主窗口。")
        self._tray = None
        if getattr(self, "_minimizing", False):
            self._minimizing = False
            try:
                self._show_from_tray()
            except Exception:
                pass

    def _hide_to_tray(self):
        if self._tray is None:
            self._start_tray()
        if self._tray is None:          # 托盘没起来就退回普通最小化，别让窗口丢
            self._win_min()
            return
        try:
            self._pre_min_geom = self.winfo_geometry()
            self._minimizing = True
            self._taskbar_list(False)    # 关闭到托盘时从任务栏移除
            self.withdraw()
        except Exception as e:
            LOG.write("WARN", f"隐藏到托盘失败：{e}")

    def _show_from_tray(self):
        try:
            self._minimizing = False
            self.deiconify()
            geom = getattr(self, "_pre_min_geom", "")
            if geom:
                self._set_geom_exact(geom)
            self._apply_borderless()
            self._taskbar_fix()
            self._taskbar_list(True)
            self.lift()
            self.focus_force()
            # 窗口回前台就不再占托盘，避免任务栏和托盘同时出现。
            if self._tray is not None:
                try:
                    self._tray.stop()
                finally:
                    self._tray = None
        except Exception:
            pass

    def _exit_app(self):
        """退出：先标记 closing，立即销毁窗口，再用硬超时保底。

        旧版只有 destroy 后 0.8 秒的 os._exit；若 destroy 本身被 Tk 主线程
        里的长任务/非 daemon 线程拖住，窗口会“关不掉”。这里一进来就起
        1.5 秒硬退出计时器，并先 withdraw 让窗口立刻消失，给用户即时反馈。
        """
        if getattr(self, "_exit_begin", False):
            # 重复点关闭/托盘退出：直接强退，不再走第二遍清理。
            try:
                os._exit(0)
            except Exception:
                return
        self._exit_begin = True
        # 游戏运行中关闭启动器必须先警告并卸载修改器；游戏本体不杀，
        # 存档监听保持原样，下次启动按现有存档重新扫描。
        game_pid = int(getattr(self, "_game_pid", 0) or 0)
        if game_pid > 0 and self._victory_pid_alive(game_pid):
            try:
                ok = messagebox.askyesno(
                    "游戏正在运行",
                    "游戏还在运行。关闭启动器会卸载本次注入的修改器，"
                    "游戏本身继续运行。\n\n仍要关闭启动器？", parent=self)
            except Exception:
                ok = False
            if not ok:
                self._exit_begin = False
                return
            try:
                self._trainer_engine().detach(game_pid)
                self.log("关闭启动器前已卸载修改器。", "ok")
            except Exception as e:
                self.log("关闭前卸载修改器失败：" + str(e), "warn")
        self._closing = True
        # 先让窗口消失，再做注销热键/停托盘/恢复电源这些收尾；用户感知的
        # “关窗”时间只取决于这一次 withdraw（通常 <50ms）。
        try:
            self.withdraw()
        except Exception:
            pass
        try:
            obj = getattr(self, "_global_hk_obj", None)
            if obj is not None:
                obj.unregister()
        except Exception:
            pass
        try:
            proc = getattr(self, "_comp_proc", None)
            if proc is not None and proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
        try:
            t = threading.Timer(1.5, lambda: os._exit(0))
            t.daemon = True
            t.start()
        except Exception:
            pass
        try:
            self.withdraw()
        except Exception:
            pass
        # 电源计划恢复放在窗口消失之后、硬退出计时器之前；正常 100–400ms，
        # 失败也只记日志，不拖住关闭流程。
        try:
            _t0 = time.monotonic()
            _ok, _plan_name = power_plan.restore(self.data_root)
            if _ok:
                self.log(f"已恢复进入前的电源计划：{_plan_name}"
                         f"（{int((time.monotonic() - _t0) * 1000)}ms）。", "dim")
        except Exception:
            LOG.write("WARN", "恢复电源计划失败：" + traceback.format_exc())
        try:
            if getattr(self, "_cfg_timer", None) is not None:
                try:
                    self.after_cancel(self._cfg_timer)
                except Exception:
                    pass
                self._cfg_timer = None
                try:
                    self._flush_cfg(quiet=True)
                except Exception:
                    pass
            if self._tray is not None:
                try:
                    self._tray.stop()
                finally:
                    self._tray = None
            try:
                LOG.flush()
            except Exception:
                pass
            self.destroy()
        except Exception:
            LOG.write("WARN", "退出清理异常：" + traceback.format_exc())
        try:
            self.after(0, lambda: os._exit(0))
        except Exception:
            pass

    def _close_dialog(self):
        dlg = tk.Toplevel(self)
        self._close_dlg = dlg
        dlg.withdraw()
        dlg.overrideredirect(True)
        edge = tk.Frame(dlg, bg="#39445a")
        edge.pack(fill="both", expand=True)
        inner = tk.Frame(edge, bg=BG2)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        # 顶部一条粉色细线 + 图标，去掉原生复选框，整体不那么“系统弹窗味”
        tk.Frame(inner, bg=ACCENT, height=3).pack(fill="x")
        wdt, hgt = 486, 274
        self._center_popup(dlg, wdt, hgt)

        def close_dialog(_e=None):
            self._close_dlg = None
            try:
                dlg.grab_release()
            except Exception:
                pass
            try:
                dlg.destroy()
            except Exception:
                pass

        dlg.protocol("WM_DELETE_WINDOW", close_dialog)
        dlg.bind("<Escape>", close_dialog)

        head = tk.Frame(inner, bg=BG2)
        head.pack(fill="x", padx=26, pady=(18, 4))
        try:
            from PIL import Image, ImageTk, ImageDraw
            im = Image.open(core.asset("logo480.png")).convert("RGBA").resize((38, 38), Image.LANCZOS)
            mask = Image.new("L", (38, 38), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, 37, 37), fill=255)
            im.putalpha(mask)
            self._images["close_logo"] = ImageTk.PhotoImage(im)
            tk.Label(head, image=self._images["close_logo"], bg=BG2).pack(side="left", padx=(0, 10))
        except Exception:
            pass
        tk.Label(head, text="关闭 victory", bg=BG2, fg=TXT, font=font(16, True)).pack(side="left")
        close = WinBtn(head, "×", close_dialog, danger=True, w=38, h=28)
        close.pack(side="right")

        tk.Label(inner, text="要退出程序，还是隐藏到托盘继续挂着？",
                 bg=BG2, fg=TXT3, font=font(10)).pack(anchor="w", padx=26, pady=(6, 16))
        tk.Label(inner, text="退出后弹幕、更新检查和在线人数都会停止；隐藏到托盘后任务栏按钮会收起，后台继续运行。",
                 bg=BG2, fg=TXT3, font=font(9)).pack(anchor="w", padx=26, pady=(0, 14))

        var = tk.BooleanVar(value=False)
        chkrow = tk.Frame(inner, bg=BG2)
        chkrow.pack(anchor="w", padx=24, pady=(0, 16))
        box = tk.Canvas(chkrow, width=20, height=20, bg=BG2, highlightthickness=0, bd=0,
                        cursor="hand2")
        box.pack(side="left", padx=(0, 8))

        def draw_box():
            box.delete("all")
            if var.get():
                round_rect(box, 1, 1, 19, 19, 6, fill=ACCENT, outline=ACCENT)
                box.create_line(5, 10, 9, 14, 15, 6, fill="#ffffff", width=2)
            else:
                round_rect(box, 1, 1, 19, 19, 6, fill=BG3, outline=LINE)
        draw_box()

        def toggle(_ev=None):
            var.set(not var.get())
            draw_box()

        box.bind("<Button-1>", toggle)
        lbl = tk.Label(chkrow, text="记住我的选择，下次不再问", bg=BG2, fg=TXT2,
                       font=font(10), cursor="hand2")
        lbl.pack(side="left")
        lbl.bind("<Button-1>", toggle)

        def remember(mode):
            if var.get():
                self.cfg["close_action"] = mode
                save_json(app_dir() / "config.json", self.cfg)
                self._mirror_data()

        def to_tray():
            remember("tray")
            self._close_dlg = None
            try:
                dlg.grab_release()
                dlg.destroy()
            except Exception:
                pass
            self._hide_to_tray()

        def to_exit():
            remember("exit")
            self._close_dlg = None
            try:
                dlg.grab_release()
                dlg.destroy()
            except Exception:
                pass
            self._exit_app()

        row = tk.Frame(inner, bg=BG2)
        row.pack(fill="x", padx=26, pady=(2, 22))
        RButton(row, "隐藏到托盘", to_tray, width=196, height=46,
                style="secondary", f=font(11, True)).pack(side="left")
        RButton(row, "退出程序", to_exit, width=176, height=46,
                style="gold", f=font(11, True)).pack(side="right")

        dlg.transient(self)
        dlg.deiconify()
        dlg.after(80, lambda: (dlg.lift(), dlg.focus_force(), dlg.grab_set()))

    def _style_ttk(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure("V.Horizontal.TProgressbar", troughcolor=BG3, bordercolor=BG3,
                     background=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT, thickness=6)
        st.configure("Warm.Horizontal.TProgressbar", troughcolor="#0b1220", bordercolor="#0b1220",
                     background=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT, thickness=16)
        st.configure("TCombobox", fieldbackground=BG3, background=BG3, foreground=TXT,
                     arrowcolor=TXT2, bordercolor=LINE, lightcolor=BG3, darkcolor=BG3,
                     selectbackground=BG3, selectforeground=TXT)
        st.map("TCombobox", fieldbackground=[("readonly", BG3)],
               foreground=[("readonly", TXT)], background=[("readonly", BG3)])
        self.option_add("*TCombobox*Listbox.background", BG3)
        self.option_add("*TCombobox*Listbox.foreground", TXT)
        self.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.option_add("*TCombobox*Listbox.selectForeground", "#fff")

    def _build(self):
        self._build_titlebar()

        self.banner = tk.Canvas(self, height=BANNER_H, bg=BG, highlightthickness=0, bd=0)
        self.banner.pack(fill="x")
        self.banner.bind("<Configure>", self._on_banner_configure)

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=14, pady=(8, 0))

        side = tk.Frame(body, bg=BG, width=SIDEBAR_W)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)

        tk.Label(side, text="导航", bg=BG, fg=TXT3, font=font(8)).pack(anchor="w", pady=(2, 6))
        self.nav_buttons = {}
        for key, label, icon in NAV:
            b = RButton(side, label, command=lambda k=key: self.go(k, True), icon=icon,
                        width=SIDEBAR_W - 12, height=40, style="nav", radius=8, f=font(10, True))
            b.pack(pady=2)
            self.nav_buttons[key] = b

        foot = tk.Frame(side, bg=BG)
        foot.pack(side="bottom", fill="x", pady=(6, 4))
        tk.Label(foot, text=f"V{APP_VERSION}", bg=BG, fg=TXT3, font=mono(9)).pack(anchor="w")

        content = tk.Frame(body, bg=BG)
        content.pack(side="left", fill="both", expand=True, padx=(12, 0))
        holder = SmoothScrollHost(content, bg=BG)
        holder.pack(fill="both", expand=True)
        self.scroll_host = holder
        self._page_holder = holder
        self.pages = {}
        for key, _, _ in NAV:
            # 所有页统一由 SmoothScrollHost 做竖向滚动（只竖不横）。
            f = tk.Frame(holder.content, bg=BG)
            self.pages[key] = f
        self._built_pages = set()
        self._page_builders = dict(PAGE_BUILDERS)
        self._ensure_page("launch")
        # 其余页在 go() 里懒构建：启动路径不再同步创建 10 个页面。
        # 用户切到别的窗口/最小化时，利用空闲把剩余页构建好；这样挂机很久
        # 再回来点导航，不会再吃首次构建的 0.3~1.5 秒。
        self._prewarm_order = [k for k, _, _ in NAV if k != "launch"]
        self._prewarm_i = 0
        self._prewarm_job = None
        if not self.smoke:
            self._prewarm_job = self.after(2600, self._prewarm_tick)


        logf = tk.Frame(self, bg=BG)
        logf.pack(fill="x", padx=14, pady=(8, 8))
        head = tk.Frame(logf, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="运行日志", bg=BG, fg=TXT3, font=font(8)).pack(side="left")
        self.log_tail = tk.Label(head, text="", bg=BG, fg=TXT3, font=font(8))
        self.log_tail.pack(side="right", padx=(0, 14))
        wrap = tk.Frame(logf, bg=BG2, highlightbackground=LINE, highlightthickness=1)
        wrap.pack(fill="x")
        self.log_text = tk.Text(wrap, height=5, bg=BG2, fg=TXT2, bd=0, relief="flat",
                                insertbackground=TXT, font=mono(9), wrap="word",
                                padx=10, pady=8)
        self.log_text.pack(fill="both", expand=True)
        for tag, color in (("info", TXT2), ("ok", GREEN), ("warn", GOLD), ("err", RED),
                           ("dim", TXT3), ("accent", ACCENT)):
            self.log_text.tag_configure(tag, foreground=color)
        self.log_text.configure(state="disabled")
        self.log("启动器界面已构建，单机模式直接进入。", "dim")
        # 存档监听不再等用户第一次点“存档库”：游戏启动后写入的新档
        # 也要能被发现，回到存档页时立即看到。
        self._ensure_save_watcher()

    def _on_banner_configure(self, ev):
        if abs(ev.width - self._last_banner_w) < 8:
            return
        self._last_banner_w = ev.width
        self.after(80, lambda: self._draw_banner(ev.width, ev.height))

    def _draw_banner(self, w: int, h: int):
        cv = self.banner
        cv.delete("all")
        if w < 40:
            return
        cv.create_rectangle(0, 0, w, h, fill=BG2, outline="")
        try:
            from PIL import Image, ImageTk, ImageDraw
            cache = getattr(self, "_banner_cache", None)
            if cache is None:
                cache = self._banner_cache = {}
            # 窗口重绘/切页会反复触发 <Configure>；同尺寸直接共用 PhotoImage，
            # 不再重开 1024 宽的 splash 做一次 LANCZOS 重采样。
            if cache.get("key") == (w, h) and "banner" in self._images:
                cv.create_image(0, 0, image=self._images["banner"], anchor="nw")
            else:
                src = cache.get("src")
                if src is None:
                    src = cache["src"] = Image.open(core.asset("splash.png")).convert("RGB")
                img = src
                iw, ih = img.size
                ratio = max(w / iw, h / ih)
                nw, nh = int(iw * ratio), int(ih * ratio)
                img = img.resize((nw, nh), Image.LANCZOS)
                left = (nw - w) // 2
                top = int((nh - h) * 0.32)
                img = img.crop((left, top, left + w, top + h))
                shade = Image.new("RGB", (w, h), (4, 6, 10))
                img = Image.blend(img, shade, 0.58)
                grad = Image.new("L", (1, h))
                for y in range(h):
                    grad.putpixel((0, y), int(70 + 150 * (y / max(1, h - 1))))
                black = Image.new("RGB", (w, h), (0, 0, 0))
                img = Image.composite(black, img, grad.resize((w, h)))
                draw = ImageDraw.Draw(img)
                draw.rectangle([0, h - 2, w, h], fill=(255, 46, 136))
                self._images["banner"] = ImageTk.PhotoImage(img)
                cache["key"] = (w, h)
                cv.create_image(0, 0, image=self._images["banner"], anchor="nw")
        except Exception:
            cv.create_rectangle(0, 0, w, h, fill="#151a26", outline="")
            cv.create_rectangle(0, h - 2, w, h, fill=ACCENT, outline="")

        # 标题区随宽度/DPI 自适应：先算真实文字宽度，再决定字号和状态灯位置，
        # 避免 victory 大字/副标题在窄屏或高缩放下压到右边的“本体/EXE”状态。
        compact = w < 1000
        logo_sz = 96 if w >= 1040 else 76
        logo_x = 30 if w >= 1040 else 24
        text_x = logo_x + logo_sz + 18
        title_sz = 25 if w >= 1000 else 21
        sub_sz = 10 if w >= 920 else 9
        meta_sz = 9 if w >= 920 else 8

        cache = getattr(self, "_banner_font_cache", None)
        if cache is None:
            cache = self._banner_font_cache = {}

        def _font(sz, bold=False):
            key = (int(sz), bool(bold))
            obj = cache.get(key)
            if obj is None:
                obj = tkfont.Font(family="Microsoft YaHei UI", size=sz,
                                  weight=("bold" if bold else "normal"))
                cache[key] = obj
            return obj

        f_title = _font(title_sz, True)
        f_sub = _font(sub_sz)
        f_meta = _font(meta_sz)
        lh_title = f_title.metrics("linespace")
        lh_sub = f_sub.metrics("linespace")
        lh_meta = f_meta.metrics("linespace")
        sub_text = "GTA6 · Xbox Series 移植层 · 便携启动器"
        meta_text = f"V{APP_VERSION}   ·   画面优先 · 存档 / 更新 / 键位 一站搞定"
        title_y = 8 + lh_title // 2
        sub_y = title_y + lh_title // 2 + 5 + lh_sub // 2
        meta_y = sub_y + lh_sub // 2 + 4 + lh_meta // 2

        try:
            from PIL import Image, ImageTk, ImageDraw
            logo = Image.open(core.asset("logo480.png")).convert("RGBA").resize(
                (logo_sz, logo_sz), Image.LANCZOS)
            mask = Image.new("L", (logo_sz, logo_sz), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, logo_sz - 1, logo_sz - 1), fill=255)
            logo.putalpha(mask)
            self._images["logo"] = ImageTk.PhotoImage(logo)
            cv.create_image(logo_x, (h - logo_sz) // 2, image=self._images["logo"], anchor="nw")
        except Exception:
            cv.create_oval(logo_x, (h - logo_sz) // 2, logo_x + logo_sz,
                           (h - logo_sz) // 2 + logo_sz, fill=BG3, outline=ACCENT)

        cv.create_text(text_x, title_y, text="victory", anchor="w", fill="#fff",
                       font=(f_title.actual("family"), title_sz, "bold"))
        cv.create_text(text_x, sub_y, text=sub_text, anchor="w", fill="#cfd8ea",
                       font=(f_sub.actual("family"), sub_sz))
        cv.create_text(text_x, meta_y, text=meta_text, anchor="w", fill=TXT2,
                       font=(f_meta.actual("family"), meta_sz))

        # 状态灯固定放横幅底部一行：和标题/副标题错开垂直位置，任何分辨率都不会盖字
        self.chips = {}
        chip_w, chip_gap = 104, 8
        chips_total = chip_w * 4 + chip_gap * 3
        x0 = w - chips_total - 18
        if w >= 760 and x0 > text_x + 40:
            chip_y = h - 24
            for i, (k, label) in enumerate((("body", "本体"), ("exe", "EXE"),
                                            ("core", "核心"), ("agil", "移植层"))):
                self.chips[k] = Chip(cv, x0 + i * (chip_w + chip_gap), chip_y, label)
            self._refresh_chips()

    def rt_report(self, refresh: bool = False, layer_id: str | None = None,
                  exe_path=None, d3d_dir=None, require_core: bool = False) -> dict:
        """运行库自检结果（按当前分支缓存；换层/修复后传 refresh=True 重算）。"""
        layer_id = str(layer_id or self.cfg.get("layer") or NVIDIA_LAYER_ID)
        if exe_path is None:
            try:
                exe_path = self._layer_exe()
            except Exception:
                exe_path = core.resolve_runtime_exe(self.root_dir, layer_id)
        if d3d_dir is None and exe_path:
            try:
                dinfo = d3d12_runtime.sdk_info(Path(exe_path))
                d3d_dir = (d3d12_runtime.safe_sdk_path(Path(exe_path), dinfo.get("path"))
                           if dinfo.get("exports") else Path(exe_path).parent / "D3D12")
            except Exception:
                d3d_dir = Path(exe_path).parent / "D3D12"
        key = f"{layer_id or ''}|{exe_path or ''}|{d3d_dir or ''}|{int(bool(require_core))}"
        if refresh or getattr(self, "_rt_cache", None) is None \
                or getattr(self, "_rt_key", "") != key:
            try:
                self._rt_cache = runtime_layer_report(
                    self.root_dir, exe_path=exe_path, d3d_dir=d3d_dir,
                    layer_label=layer_id or "", require_core=require_core)
                self._rt_key = key
            except Exception as e:
                LOG.write("WARN", f"运行库自检失败：{e}")
                self._rt_cache = {"ok": False, "summary": f"自检失败：{e}", "problems": [],
                                  "exe": {"exists": False, "kind": "missing"},
                                  "core": {"exists": False, "version": ""},
                                  "needs_agility_dll": False}
                self._rt_key = key
        return self._rt_cache

    def rt_short(self, rt: dict) -> tuple[str, str]:
        """(文案, 颜色) —— 三态，不再用“会全黑”这种吓人又不准的说法。"""
        exe_kind = (rt.get("exe") or {}).get("kind", "missing")
        core = rt.get("core") or {}
        probs = rt.get("problems") or []
        fatal = [p for p in probs if p.get("level") == "fatal"]
        if fatal:
            return fatal[0]["text"], RED
        if exe_kind == "fox":
            note = "fox Rust 层，走系统 D3D12"
            if core.get("exists") and core.get("version"):
                note += f"（包内 {core['version']} 备用）"
            return note, GREEN
        if exe_kind == "sdk":
            return (f"D3D12SDK 导出 + 核心 {core.get('version') or '缺'}"
                    if core.get("exists") else "带导出但缺 D3D12Core.dll"), GREEN
        if rs := [p for p in probs if p.get("level") == "warn"]:
            return rs[0]["text"], GOLD
        if exe_kind == "unknown":
            return "未识别层（无 D3D12SDK 导出，将用系统 D3D12，可能黑屏）", GOLD
        return rt.get("summary") or "未检测", TXT3

    def _refresh_chips(self):
        if not hasattr(self, "chips"):
            return
        rt = self.rt_report()
        exe_kind = (rt.get("exe") or {}).get("kind", "missing")
        core = rt.get("core") or {}
        if "body" in self.chips:
            self.chips["body"].set(self.info.has_body, "齐" if self.info.has_body else "缺")
        if "exe" in self.chips:
            self.chips["exe"].set(bool(self.info.exe), "就绪" if self.info.exe else "缺")
        if "core" in self.chips:
            if not rt.get("needs_agility_dll"):
                self.chips["core"].set(True, "不需要", TXT2)
            elif core.get("exists"):
                self.chips["core"].set(True, core.get("version") or "就绪")
            else:
                self.chips["core"].set(False, "缺")
        if "agil" in self.chips:
            self.chips["agil"].set(exe_kind in ("fox", "sdk"),
                                  {"fox": "fox 层", "sdk": "带导出"}.get(exe_kind, "未识别"),
                                  GREEN if exe_kind in ("fox", "sdk") else GOLD)

    # 页面：启动

    def _page_launch(self, f: tk.Frame):
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x")
        tk.Label(row, text="游戏目录", bg=BG, fg=TXT3, font=font(9)).pack(side="left")
        self.dir_var = tk.StringVar(value=self.cfg.get("game_dir", ""))
        self.dir_entry = tk.Entry(row, textvariable=self.dir_var, bg=BG3, fg=TXT, insertbackground=TXT,
                       relief="flat", font=mono(9), highlightthickness=1,
                       highlightbackground=LINE, highlightcolor=ACCENT)
        self.dir_entry.pack(side="left", fill="x", expand=True, padx=8, ipady=12, pady=1)
        self.browse_btn = RButton(row, "浏览", self.choose_dir, width=78, height=34, style="ghost")
        self.browse_btn.pack(side="left", padx=2)

        card = Card(f, "检测结果")
        card.pack(fill="x", pady=10)
        self.info_labels = {}
        for key, label in (("state", "状态"), ("exe", "游戏 exe"), ("rpf", "本体 rpf"),
                           ("core", "D3D12 核心"), ("agil", "移植层")):
            r = tk.Frame(card.body, bg=BG2)
            r.pack(fill="x", pady=2)
            tk.Label(r, text=label, width=14, anchor="w", bg=BG2, fg=TXT3, font=font(9)).pack(side="left")
            v = tk.Label(r, text="—", anchor="w", bg=BG2, fg=TXT2, font=font(9))
            v.pack(side="left")
            self.info_labels[key] = v
        # 运行分支单独一行，切换后立刻能看到当前用的是哪一份
        lr = tk.Frame(card.body, bg=BG2)
        lr.pack(fill="x", pady=2)
        tk.Label(lr, text="运行分支", width=14, anchor="w", bg=BG2, fg=TXT3,
                 font=font(9)).pack(side="left")
        self.layer_lbl = tk.Label(lr, text="RTX 调优版", anchor="w",
                                  bg=BG2, fg=TXT2, font=font(9))
        self.layer_lbl.pack(side="left", fill="x", expand=True)

        # 运行库整链状态：缺什么、到底需不需要，都写在这一行，不再靠猜
        rrow = tk.Frame(card.body, bg=BG2)
        rrow.pack(fill="x", pady=(7, 0))
        tk.Label(rrow, text="运行库", width=14, anchor="w", bg=BG2, fg=TXT3,
                 font=font(9)).pack(side="left")
        self.rt_label = tk.Label(rrow, text="检测中…", anchor="w", bg=BG2, fg=TXT2,
                                 font=font(9), justify="left")
        self.rt_label.pack(side="left", fill="x", expand=True)
        self.rt_fix = RButton(rrow, "一键修复", lambda: self.fix_runtime(),
                              width=86, height=26, style="secondary", f=font(8.5, True))
        self.rt_fix.pack(side="right", padx=(6, 0))
        self.rt_fix.pack_forget()

        # 启动参数已迁到“画质与性能”页，启动页只保留检测/启动按钮，
        # 不再在这里重复放一套下拉框。

        btns = tk.Frame(f, bg=BG)
        btns.pack(fill="x", pady=6)
        self.btn_launch = RButton(btns, "▶  启动游戏", lambda: self.launch(),
                                  width=230, height=52, style="primary", f=font(13, True))
        self.btn_launch.pack(side="left")
        self.btn_end_game = RButton(btns, "■ 结束游戏", lambda: self._end_game(),
                                    width=136, height=52, style="ghost", f=font(10))
        # 平时不显示；确认游戏 PID 启动后由 _set_game_active(True) 显示。
        self.btn_end_game.set_enabled(False)
        self.btn_launch_v = RButton(btns, "带日志启动（结束后回看）", lambda: self.launch(verbose=True),
                                    width=250, height=52, style="secondary", f=font(10))
        self.btn_launch_v.pack(side="left", padx=10)
        self.btn_preheat = RButton(btns, "着色器预热", lambda: self._preheat_only(),
                                    width=160, height=52, style="secondary", f=font(10))
        self.btn_preheat.pack(side="left", padx=(10, 0), before=self.btn_launch_v)
        RButton(btns, "打开游戏目录", self.open_game_dir, width=150, height=52,
                style="ghost", f=font(10)).pack(side="right")
        self.btn_launch.set_enabled(False)
        self.btn_launch_v.set_enabled(False)
        self.after(0, self._refresh_preheat_button)
        # 启动器自己重启时，游戏可能还在跑；按 last_launch.json 恢复按钮运行态。
        self.after(1400, self._restore_running_state)

        # 启动按钮下面一条紧凑统计。只读本地文件，不在这里扫盘。
        stats_box = tk.Frame(f, bg=BG2, highlightbackground=LINE, highlightthickness=1,
                             bd=0)
        stats_box.pack(fill="x", pady=(4, 0))
        sbody = tk.Frame(stats_box, bg=BG2)
        sbody.pack(fill="x", padx=12, pady=5)
        self._lb_stats_labels = {}
        for col, (key, title, note) in enumerate((
                ("time", "游戏时长", "只算游戏世界画面"),
                ("start", "启动时间", "进游戏世界才开始算"),
                ("progress", "游戏进度", "存档剧情完成度"),
                ("tasks", "任务进度", "成就完成度"))):
            sbody.grid_columnconfigure(col, weight=1)
            cell = tk.Frame(sbody, bg=BG2)
            cell.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 14, 0))
            tk.Label(cell, text=title, bg=BG2, fg=TXT3, font=font(8),
                     anchor="w").pack(fill="x")
            val = tk.Label(cell, text="—", bg=BG2, fg=TXT, font=font(12, True),
                           anchor="w")
            val.pack(fill="x")
            n = tk.Label(cell, text=note, bg=BG2, fg=TXT3, font=font(7.5), anchor="w")
            n.pack(fill="x")
            self._lb_stats_labels[key] = val
            if key == "tasks":
                self._lb_stats_labels["tasks_note"] = n
            elif key == "start":
                self._lb_stats_labels["start_note"] = n
        self._lb_update_stats_labels()
        self.after(1600, self._lb_refresh_stats_bg)

        # 弹性空隙：窗口高时留点呼吸感，小屏自动收成 0。
        tk.Frame(f, bg=BG, height=2).pack(fill="both", expand=True)

    # 本地分支与运行时

    FOX_FALLBACK = {
        "id": "fox", "name": "原版 FOX（官方移植层）", "author": "官方 fox / 随机内置",
        "tag": "保底 · 兼容优先", "bundled": False, "exists": False, "size": 0,
        "summary": "启动器自带的原版移植层，切到任何分支都不会删掉它。",
        "requirements": {"ram": "建议 16 GB 起", "vram": "建议 8 GB 起",
                         "cpu": "支持 AVX2", "gpu": "D3D12 SM6.6", "os": "Windows 10/11 x64"},
        "perf": [{"label": "1080p 默认", "value": "原版基线"}],
        "stability": "高：官方代码，保底分支",
        "render": "原版渲染：无光追、默认分辨率",
        "notes": ["其它分支闪退/黑屏时，切回原版先确认游戏本体没问题"],
        "env": {},
    }

    # NVIDIA 分支本地内置（bin\nvidia），不依赖外部清单。
    NVIDIA_META = {
        "id": NVIDIA_LAYER_ID, "name": "RTX 调优版",
        "author": "VIctory RTX 调优版（本地内置）",
        "tag": "RTX 专用 · 内置调优引擎", "bundled": True, "exists": True,
        "local": True, "size": 0,
        "summary": "RTX 调优引擎：play 启动、D3D12 1.614、DLSS/帧生成、"
                   "AMD FSR3 帧生成、省内存、纹理显存占比、首启预热与启动前预载。",
        "requirements": {"ram": "建议 32 GB（省内存模式可压到 16 GB 起）",
                         "vram": "8 GB 起（纹理占比可 50–97%）",
                         "cpu": "支持 AVX2", "gpu": "NVIDIA RTX + SM6.6",
                         "os": "Windows 10 2004 / Windows 11 x64"},
        "perf": [{"label": "调优参数", "value": "play --res/--dlss/--framegen"}],
        "stability": "本地内置：调优引擎编译产物，启动走 play 而不是 run",
        "render": "DLSS 超分 5 档；RTX 40 按具体型号 2×；RTX 50 按型号 2×–6×"
                  "（5050=2×、5060=3×、5060 Ti 8GB=3×/16GB=4×、"
                  "5070/5070 Ti=5×、5080/5090=6×）；"
                  "DLSS 建议按型号/显存/分辨率选 quality/balanced/performance。"
                  "RTX 20/30 没有官方 DLSS-G，默认内置 FSR3 2×；"
                  "LSFG 不参与自动兜底，只在你手动选择外部插帧时启用",
        "notes": ["只有选了这个分支，RTX 调优卡的省内存/纹理占比/预热/预载/FSR3 才生效",
                  "启动用 victory.exe play；旧 run 模式不再用于本分支",
                  "D3D12 固定请求 1.614：play 会先核对 exe 旁 D3D12\\D3D12Core.dll 的版本",
                  "游戏内 FPS 线强制关闭（VICTORY_FPS_LINE=0），启动器也不读游戏 FPS"],
        "env": dict(NVIDIA_LAYER_ENV),
    }

    def _runtime_bin_root(self) -> Path:
        """当前 exe 真实的 bin 目录；释放/检测/启动/修复共用这一处。"""
        try:
            return core.runtime_bin_root(self.root_dir)
        except Exception:
            return self.root_dir / "bin"

    def _runtime_install_root(self) -> Path:
        """repair_runtime 需要的“bin 的父目录”。"""
        return self._runtime_bin_root().parent

    def _nvidia_exe(self):
        """只认真实 nvidia 子目录里的 RTX 引擎，不把 FOX 回退当成 NVIDIA。"""
        try:
            p = core.resolve_runtime_exe(self.root_dir, NVIDIA_LAYER_ID)
            if p and p.parent.name.lower() == "nvidia":
                return p
        except Exception:
            pass
        return None









































    def _enter_launcher(self):
        """界面建完，把主窗口显示出来。"""
        if self._closing:
            return
        self._ui_locked = False
        self._sync_launch_buttons()
        self.after(0, self._sync_launch_buttons)
        try:
            self.deiconify()
            self.state("normal")
            self._place_window()
            self.lift()
        except Exception:
            pass
        self.go("launch")
        self._sync_launch_buttons()
        self._sync_launch_buttons()
        # F10 解锁必须在进入主界面时就注册，不能等用户打开“键位/鼠标”
        # 页才注册（旧版只在页面构建时调用一次，实际启动游戏时热键根本不存在）。
        self.after(500, self._restore_global_unlock)
        if self.smoke:
            # 冒烟模式不叠首次提示和缺游戏引导，避免自动化测试被模态窗挡住。
            return
        first_tip_due = bool(self.cfg.get("first_run_tip_190", True))
        if first_tip_due:
            # 第一次进启动器先告诉用户“右下角英文按回车”，
            # 看完这条再弹缺游戏/缺包的引导，避免两个模态窗同时抢焦点。
            self.after(450, self._show_first_run_tip)
        else:
            self.after(300, lambda: self._maybe_show_game_guide(getattr(self, "info", None)))

    def _build_launch_args_card(self, parent):
        """启动参数卡（从启动页迁入画质页；变量在 App.__init__ 已建好）。"""
        card = Card(parent, "启动参数", "这些参数会拼进 victory.exe 命令行")
        card.pack(fill="x", pady=(10, 0))
        grid = tk.Frame(card.body, bg=BG2)
        grid.pack(fill="x")
        items = (("主机代", self.var_console, ["series-x", "series-s"]),
                 ("未实现接口", self.var_unimpl, ["trap", "zero"]),
                 ("加速模式", self.var_relay, ["off", "gpu", "relay2", "combo"]),
                 ("日志级别", self.var_loglevel, ["error", "warn", "info", "debug"]))
        for i, (label, var, values) in enumerate(items):
            row, col = divmod(i, 2)
            tk.Label(grid, text=label, bg=BG2, fg=TXT3, font=font(9), anchor="w",
                     width=10).grid(row=row, column=col * 2, sticky="w",
                                    padx=(0, 4), pady=(0, 6))
            cb = ttk.Combobox(grid, textvariable=var, values=values, width=14,
                              state="readonly")
            cb.grid(row=row, column=col * 2 + 1, sticky="w",
                    padx=(0, 14), pady=(0, 6))
            cb.bind("<<ComboboxSelected>>", lambda e: self.save_cfg())
            self._wheel_guard(cb)
        tk.Label(card.body,
                 text="日志级别只影响 logs 目录的详细程度；debug 会明显增大日志体积，"
                      "提交问题前再开。",
                 bg=BG2, fg=TXT3, font=font(8), anchor="w", justify="left",
                 wraplength=440).pack(fill="x", pady=(3, 0))
        return card

    def _page_video(self, f: tk.Frame):
        """V1.7.6 画质与性能：截图里的选项全部落盘并映射成 victory env。"""
        self._video_init_done = False
        self._play_diag_scheduled = False
        f.grid_columnconfigure(0, weight=1, uniform="vid")
        f.grid_columnconfigure(1, weight=1, uniform="vid")
        left = tk.Frame(f, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        right = tk.Frame(f, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        self._video_left_col, self._video_right_col = left, right
        self._video_lower_built = False
        self.g = normalize_graphics(self.cfg.get("graphics"))
        # 旧版本把 dlss 默认写成 performance 并落盘，而 1.4.3 的
        # --dlss 官方默认是 quality（play.rs:163）。没有显式选择标记的旧
        # 配置统一回到官方默认档；自动识别写入的 balanced/performance 用
        # dlss_auto_pick 标记保留，不再被这里覆盖回 quality。
        if not self.cfg.get("dlss_user_pick") and not self.cfg.get("dlss_auto_pick"):
            self.g["dlss"] = "quality"
        # 旧配置里 fps=1000 是启动器自己写的，引擎据此把
        # VICTORY_FRAME_INTERVAL_US 写成 1000（1 ms 一帧），每秒空转
        # 1000 次 present，实测只剩 10 fps；官方实测是 --fps 30。
        if not self.cfg.get("fps_user_pick") and int(self.g.get("fps") or 0) > 60:
            self.g["fps"] = 30
        self.g_vars = {}

        # 硬件自动档。先读真实配置，再落到启动参数；
        # 不能把“最高倍率”当默认，否则 3080 会被塞 6× MFG 并出现
        # xemfgInputFrames=0 / 0xC0000409。
        card_auto = Card(left, "自动识别电脑配置",
                         "应用自适应游戏选项")
        card_auto.pack(fill="x")
        # 不再默认放一行“点下面按钮…”的小字；只有检测中/检测后才有状态。
        self.auto_hw_lbl = tk.Label(
            card_auto.body, text="",
            bg=BG2, fg=TXT3, font=font(8.5), anchor="w", justify="left",
            wraplength=460)
        auto_row = tk.Frame(card_auto.body, bg=BG2)
        auto_row.pack(fill="x", pady=(2, 2))
        self.auto_hw_btn = RButton(
            auto_row, "自动识别并应用", self._auto_detect_profile,
            width=170, height=32, style="primary", f=font(9, True))
        self.auto_hw_btn.pack(side="left")
        RButton(auto_row, "只检测不修改", self._auto_detect_profile_only,
                width=118, height=32, style="ghost", f=font(8.5)).pack(side="left", padx=6)
        perf_row = tk.Frame(card_auto.body, bg=BG2)
        perf_row.pack(fill="x", pady=(6, 0))
        self.auto_perf_btn = RButton(
            perf_row, "性能模式（帧率为上·舍弃画质）",
            lambda: self._auto_detect_profile(True, "performance"),
            width=310, height=34, style="success", f=font(9, True))
        self.auto_perf_btn.pack(side="left")
        self._auto_profile_busy = False

        # 最近一次实机日志诊断。只读日志，不落盘；用户确认后
        # 才套用安全档，避免“自动识别”把用户配置静默改掉。
        card_diag = Card(left, "上次运行诊断", "只读最新 play 日志，不会改配置")
        card_diag.pack(fill="x", pady=(10, 0))
        self.play_diag_lbl = tk.Label(
            card_diag.body, text="切换本页后自动读取最近一次 play 日志。",
            bg=BG2, fg=TXT3, font=font(8.5), anchor="w", justify="left",
            wraplength=460)
        self.play_diag_lbl.pack(fill="x", pady=(2, 4))
        diag_row = tk.Frame(card_diag.body, bg=BG2)
        diag_row.pack(fill="x", pady=(2, 0))
        self.play_diag_apply_btn = RButton(
            diag_row, "应用安全档", self._apply_safe_from_log,
            width=100, height=30, style="ghost", f=font(8.5))
        self.play_diag_apply_btn.pack(side="left")
        self.play_diag_apply_btn.configure(state="disabled")
        RButton(diag_row, "仅查看原因", self._show_safe_reason,
                width=100, height=30, style="ghost", f=font(8.5)).pack(
                    side="left", padx=6)
        RButton(diag_row, "重新读取日志", self._refresh_play_diag,
                width=108, height=30, style="ghost", f=font(8.5)).pack(
                    side="left")
        self.play_diag_clear_btn = RButton(
            diag_row, "清除记录", self._clear_play_diag,
            width=90, height=30, style="ghost", f=font(8.5))
        self.play_diag_clear_btn.pack(side="left", padx=6)
        self._play_diag = None
        self._play_diag_busy = False

        card = Card(left, "分辨率与帧率", "修改后下次启动生效")
        card.pack(fill="x")
        for key, label, values in (
                ("output", "输出分辨率", list(GRAPHICS_OUTPUTS)),
                ("window_max", "窗口上限", list(GRAPHICS_WINDOW_MAX)),
                ("fps", "帧率目标", ["30", "40", "60", "120", "144", "165", "240", "不限制"])):
            row = tk.Frame(card.body, bg=BG2)
            row.pack(fill="x", pady=(5, 2))
            tk.Label(row, text=label, width=10, anchor="w", bg=BG2, fg=TXT3,
                     font=font(9)).pack(side="left")
            if key == "fps":
                cur = "不限制" if int(self.g.get("fps") or 0) == 0 else str(self.g.get("fps"))
            elif key == "window_max" and self.g.get("window_max") == "none":
                cur = "不限制"
            else:
                cur = str(self.g.get(key))
            var = tk.StringVar(value=cur)
            cb = ttk.Combobox(row, textvariable=var, values=values, width=18,
                              state="readonly")
            cb.pack(side="left", fill="x", expand=True)
            cb.bind("<<ComboboxSelected>>", lambda e: self._video_save())
            self._wheel_guard(cb)
            self.g_vars[key] = var
        urow = tk.Frame(card.body, bg=BG2)
        urow.pack(fill="x", pady=(5, 2))
        tk.Label(urow, text="渲染方式", width=10, anchor="w", bg=BG2, fg=TXT3,
                 font=font(9)).pack(side="left")
        up_labels = {"off": "跟随输出分辨率",
                     "render1080p": "1080P 渲染 → 2560×1440"}
        up_rev = {v: k for k, v in up_labels.items()}
        var_up = tk.StringVar(
            value=up_labels.get(str(self.g.get("upscale") or "off"), up_labels["off"]))
        cb_up = ttk.Combobox(urow, textvariable=var_up,
                             values=list(up_labels.values()), width=18,
                             state="readonly")
        cb_up.pack(side="left", fill="x", expand=True)
        cb_up.bind("<<ComboboxSelected>>", lambda e: self._video_upscale_changed())
        self._wheel_guard(cb_up)
        self.g_vars["upscale"] = var_up
        self._upscale_rev = up_rev
        srow = tk.Frame(card.body, bg=BG2)
        srow.pack(fill="x", pady=(8, 0))
        tk.Label(srow, text="渲染缩放", width=10, anchor="w", bg=BG2, fg=TXT3,
                 font=font(9)).pack(side="left")
        self.g_scale_var = tk.DoubleVar(value=float(self.g.get("render_scale", 0.51)))
        self._scale_last = float(self.g_scale_var.get())
        self.g_scale_lbl = tk.Label(srow, text="", width=16, anchor="e", bg=BG2,
                                    fg=TXT, font=mono(10))
        self.g_scale_lbl.pack(side="right")
        scale = tk.Scale(srow, variable=self.g_scale_var, from_=0.30, to=1.00, resolution=0.01,
                         orient="horizontal", showvalue=0, bg=BG2, fg=TXT, troughcolor=BG3,
                         activebackground=ACCENT, highlightthickness=0, bd=0,
                         sliderrelief="flat", command=self._video_scale_moved)
        scale.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._wheel_guard(scale)
        self._sync_scale_label()
        self.g_hint = tk.Label(card.body, text="", bg=BG2, fg=GOLD, font=font(8.5),
                               anchor="w", justify="left", wraplength=440)
        self.g_hint.pack(fill="x", pady=(8, 0))

        self._build_launch_args_card(left)

        card_c = Card(left, "主机模式", "Series S 内存更省，但可能丢头部网格")
        card_c.pack(fill="x", pady=(10, 0))
        for val, label in (("series-x", "Series X（完整头发/脸部，内存更高）"),
                           ("series-s", "Series S（省内存，可能丢头部网格）")):
            tk.Radiobutton(card_c.body, text=label, value=val, variable=self.var_console,
                           command=self._video_console_changed, bg=BG2, fg=TXT2,
                           selectcolor=BG3, activebackground=BG2, activeforeground=TXT,
                           font=font(9), anchor="w", highlightthickness=0, bd=0)\
                .pack(fill="x", anchor="w", pady=1)

        card2 = Card(right, "画质与渲染", "带星号的是兼容修复，失败可在本页关掉")
        card2.pack(fill="x")
        self.g_checks = {}
        for key, label in (
                ("ray_tracing", "光追（实验，帧数大幅下降）"),
                ("constant_ambient", "恒定环境光（修复过曝发白）"),
                ("texture_fix", "纹理校验修复（消除紫红贴图）★"),
                ("skin_fix", "人物皮肤/脸部修复 THIN=0 ★"),
                ("port_constants", "渲染端口 1：GPU 原地读缓冲（实验）"),
                ("port_cbv", "渲染端口 5：GPU 读常量缓冲（实验）")):
            var = tk.BooleanVar(value=bool(self.g.get(key)))
            cb = tk.Checkbutton(card2.body, text=label, variable=var,
                                command=lambda k=key: self._video_changed(k), bg=BG2, fg=TXT2,
                                selectcolor=BG3, activebackground=BG2,
                                activeforeground=TXT, font=font(9), anchor="w",
                                highlightthickness=0, bd=0)
            cb.pack(fill="x", anchor="w", pady=1)
            self.g_checks[key] = (var, cb)

        card3 = Card(left, "性能与兼容", "")
        card3.pack(fill="x", pady=(10, 0))
        for key, label in (
                ("join_parts", "并行帧准备 JOIN_PARTS=8（更高帧数）"),
                ("pipeline_book", "记录管线用于预热")):
            var = tk.BooleanVar(value=bool(self.g.get(key)))
            cb = tk.Checkbutton(card3.body, text=label, variable=var,
                                command=lambda k=key: self._video_changed(k), bg=BG2, fg=TXT2,
                                selectcolor=BG3, activebackground=BG2,
                                activeforeground=TXT, font=font(9), anchor="w",
                                highlightthickness=0, bd=0)
            cb.pack(fill="x", anchor="w", pady=1)
            self.g_checks[key] = (var, cb)
        tk.Label(card3.body, text="光追与恒定环境光互斥；THIN=0 会关闭多线程 list 翻译，"
                                 "部分分支能减轻皮肤/头发异常，但帧数会降。",
                 bg=BG2, fg=TXT3, font=font(8.5), anchor="w", justify="left",
                 wraplength=440).pack(fill="x", pady=(6, 0))

        card4 = Card(right, "NVIDIA DLSS / 插帧",
                     "20/30 超分 + FSR3 优先；40 官方 2×；50 按型号 2×–6×")
        card4.pack(fill="x", pady=(10, 0))
        self.dlss_vars = {}
        dlss_labels = {"off": "关闭", "dlaa": "DLAA（原生抗锯齿）",
                       "quality": "质量", "balanced": "平衡",
                       "performance": "性能", "ultraperformance": "超性能"}
        dlss_rev = {v: k for k, v in dlss_labels.items()}
        fg_labels = {0: "关闭", 2: "2×", 3: "3×", 4: "4×", 5: "5×", 6: "6×"}
        fg_rev = {v: k for k, v in fg_labels.items()}
        for key, label, values, cur in (
                ("dlss", "DLSS 模式", list(dlss_labels.values()),
                 dlss_labels.get(str(self.g.get("dlss") or "off"), "关闭")),
                ("framegen", "帧生成", list(fg_labels.values()),
                 fg_labels.get(int(self.g.get("framegen") or 0), "关闭"))):
            row = tk.Frame(card4.body, bg=BG2)
            row.pack(fill="x", pady=(5, 2))
            tk.Label(row, text=label, width=10, anchor="w", bg=BG2, fg=TXT3,
                     font=font(9)).pack(side="left")
            var = tk.StringVar(value=cur)
            cb = ttk.Combobox(row, textvariable=var, values=values, width=18,
                              state="readonly")
            cb.pack(side="left", fill="x", expand=True)
            cb.bind("<<ComboboxSelected>>", lambda e, k=key: self._video_changed(k))
            self._wheel_guard(cb)
            self.dlss_vars[key] = var
        nrow = tk.Frame(card4.body, bg=BG2)
        nrow.pack(fill="x", pady=(8, 0))
        var_n = tk.BooleanVar(value=bool(self.g.get("native_1440p")))
        tk.Checkbutton(nrow, text="Series X 原生 1440p（VICTORY_NATIVE_1440P=1）",
                       variable=var_n, command=lambda: self._video_changed("native_1440p"),
                       bg=BG2, fg=TXT2,
                       selectcolor=BG3, activebackground=BG2, activeforeground=TXT,
                       font=font(9), anchor="w", highlightthickness=0, bd=0)\
            .pack(fill="x", anchor="w")
        self.dlss_vars["native_1440p"] = var_n
        srow = tk.Frame(card4.body, bg=BG2)
        srow.pack(fill="x", pady=(6, 0))
        var_sm86 = tk.BooleanVar(value=bool(self.g.get("dlssg_sm86")))
        self._sm86_text = ("RTX 20/30 帧生成兼容层（实验）\n"
                           "dlssg_sm86 需 R580+ / HAGS；可能 0 输入帧或 0xC0000409")
        self.dlssg_sm86_cb = tk.Checkbutton(
            srow, text=self._sm86_text,
            variable=var_sm86, command=lambda: self._video_changed("dlssg_sm86"), bg=BG2, fg=TXT2,
            selectcolor=BG3, activebackground=BG2, activeforeground=TXT,
            font=font(9), anchor="w", justify="left", highlightthickness=0, bd=0)
        self.dlssg_sm86_cb.pack(fill="x", anchor="w")
        self.dlss_vars["dlssg_sm86"] = var_sm86
        self.nvidia_perf_var = tk.BooleanVar(
            value=bool(self.cfg.get("nvidia_perf_relay")))
        self.nvidia_perf_cb = tk.Checkbutton(
            card4.body, text="NVIDIA 异步 relay（性能档，可能 0xC0000005）",
            variable=self.nvidia_perf_var, command=self._nvidia_perf_toggle,
            bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
            activeforeground=TXT, font=font(9), anchor="w", justify="left",
            highlightthickness=0, bd=0)
        self.nvidia_perf_cb.pack(fill="x", anchor="w", pady=(4, 0))
        self.dlss_hint = tk.Label(card4.body, text="", bg=BG2, fg=TXT3, font=font(8.5),
                                  anchor="w", justify="left", wraplength=460)
        self.dlss_hint.pack(fill="x", pady=(6, 0))
        self.dlss_pb = ttk.Progressbar(card4.body, style="Warm.Horizontal.TProgressbar",
                                       maximum=100, value=0)
        self.dlss_pb.pack(fill="x", pady=(8, 0))
        self.dlss_stage = tk.Label(card4.body, text="", bg=BG2, fg=TXT3, font=font(8.5),
                                   anchor="w", justify="left", wraplength=460)
        self.dlss_stage.pack(fill="x", pady=(3, 0))
        srcrow = tk.Frame(card4.body, bg=BG2)
        srcrow.pack(fill="x", pady=(7, 0))
        tk.Label(srcrow, text="下载源", bg=BG2, fg=TXT3, font=font(8.5),
                 anchor="w").pack(side="left")
        _src_key = str(self.cfg.get("nvidia_download_source") or "auto")
        _src_label = nvidia_sdk_install.MIRROR_KEY_TO_LABEL.get(_src_key, "自动（推荐，失败自动换线）")
        self.nvidia_source_var = tk.StringVar(value=_src_label)
        self.nvidia_source_cb = ttk.Combobox(
            srcrow, textvariable=self.nvidia_source_var, width=28, state="readonly",
            values=[label for _key, label in nvidia_sdk_install.MIRROR_OPTIONS])
        self.nvidia_source_cb.pack(side="left", padx=(8, 0))
        self.nvidia_source_cb.bind("<<ComboboxSelected>>", lambda e: self._nvidia_source_changed())
        self._wheel_guard(self.nvidia_source_cb)
        self.dlss_row = tk.Frame(card4.body, bg=BG2)
        self.dlss_row.pack(fill="x", pady=(8, 0))
        self.dlss_btn = RButton(self.dlss_row, "下载 NVIDIA DLSS 组件（按需约 35 MB）",
                                self._download_nvidia_sdk, width=300, height=32,
                                style="secondary", f=font(9))
        self.dlss_btn.pack(side="left", anchor="w")
        self.dlss_recheck_btn = RButton(self.dlss_row, "重新检查 DLSS 组件",
                                        self._recheck_nvidia_sdk, width=162, height=32,
                                        style="ghost", f=font(9))
        self.dlss_recheck_btn.pack(side="left", anchor="w", padx=(8, 0))
        self.g_audit_btn = RButton(card4.body, "检查画质 / 性能设置冲突",
                                  self._audit_graphics, width=238, height=32,
                                  style="ghost", f=font(9))
        self.g_audit_btn.pack(anchor="w", pady=(6, 0))
        self.g_audit_lbl = tk.Label(card4.body, text="", bg=BG2, fg=TXT3, font=font(8.5),
                                   anchor="w", justify="left", wraplength=460)
        self.g_audit_lbl.pack(fill="x", pady=(3, 0))
        self._refresh_dlss_sdk_ui()
        # 映射表存成类属性，_video_collect 直接用，避免每次重建。
        self._dlss_rev, self._fg_rev = dlss_rev, fg_rev

        self.after(80, self._video_page_init)
        self._schedule_play_diag_once()

    def _video_build_lower(self):
        """画质页下半部分按需构建：首屏只画常用卡，滚到下面再建。"""
        if getattr(self, "_video_lower_built", False):
            return
        self._video_lower_built = True
        left = getattr(self, "_video_left_col", None)
        right = getattr(self, "_video_right_col", None)
        if left is None or right is None:
            return
        # V1.9.1 外部插帧：AFMF 2 / Lossless Scaling
        card5 = Card(right, "外部插帧 · AFMF 2 / LSFG",
                     "驱动级或外部程序；启动器负责条件、基帧和拉起")
        card5.pack(fill="x", pady=(10, 0))
        self.fg_vars = {}
        ext = fg.normalize_external(self.cfg.get("external_fg"))
        mode_labels = {"off": "关闭", "afmf": "AMD AFMF 2（驱动级）",
                       "lsfg": "Lossless Scaling（LSFG）"}
        mode_rev = {v: k for k, v in mode_labels.items()}
        mrow = tk.Frame(card5.body, bg=BG2)
        mrow.pack(fill="x", pady=(2, 2))
        tk.Label(mrow, text="方案", width=10, anchor="w", bg=BG2, fg=TXT3,
                 font=font(9)).pack(side="left")
        self.fg_mode_var = tk.StringVar(value=mode_labels.get(ext["mode"], "关闭"))
        mode_cb = ttk.Combobox(mrow, textvariable=self.fg_mode_var,
                               values=list(mode_labels.values()), width=26,
                               state="readonly")
        mode_cb.pack(side="left", fill="x", expand=True)
        mode_cb.bind("<<ComboboxSelected>>", lambda e: self._fg_mode_changed())
        self._wheel_guard(mode_cb)
        self.fg_vars["mode"] = self.fg_mode_var
        frow = tk.Frame(card5.body, bg=BG2)
        frow.pack(fill="x", pady=(5, 2))
        tk.Label(frow, text="LSFG 倍数", width=10, anchor="w", bg=BG2, fg=TXT3,
                 font=font(9)).pack(side="left")
        self.fg_mult_var = tk.StringVar(value=f"{ext['multiplier']}×")
        mult_cb = ttk.Combobox(frow, textvariable=self.fg_mult_var,
                               values=["2×", "3×", "4×"], width=8, state="readonly")
        mult_cb.pack(side="left")
        mult_cb.bind("<<ComboboxSelected>>", lambda e: self._fg_save())
        self._wheel_guard(mult_cb)
        self.fg_vars["multiplier"] = self.fg_mult_var
        disp0 = (getattr(self, "_fg_snapshot", None) or {}).get("display") or {}
        self.fg_disp_label = tk.Label(
            frow, text="  显示器 " + (f"{disp0.get('refresh')} Hz"
                                      if disp0.get("refresh") else "检测中…"),
            bg=BG2, fg=TXT3, font=font(8.5))
        self.fg_disp_label.pack(side="left", padx=(8, 0))
        self.fg_border_var = tk.BooleanVar(value=bool(ext.get("borderless", True)))
        tk.Checkbutton(card5.body, text="启动后接管为无边框全屏（AFMF/LSFG 必需）",
                       variable=self.fg_border_var, command=self._fg_save,
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), anchor="w",
                       highlightthickness=0, bd=0).pack(fill="x", anchor="w")
        self.fg_vars["borderless"] = self.fg_border_var
        self.fg_hotkey_var = tk.BooleanVar(value=bool(ext.get("auto_hotkey")))
        tk.Checkbutton(card5.body, text="LSFG 窗口出现后自动发 Ctrl+Alt+S（默认快捷键）",
                       variable=self.fg_hotkey_var, command=self._fg_save,
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), anchor="w",
                       highlightthickness=0, bd=0).pack(fill="x", anchor="w")
        self.fg_vars["auto_hotkey"] = self.fg_hotkey_var
        self.fg_status = tk.Label(card5.body, text="正在检测显卡/驱动/Steam 库…",
                                  bg=BG2, fg=TXT3, font=font(8.5), anchor="w",
                                  justify="left", wraplength=460)
        self.fg_status.pack(fill="x", pady=(6, 0))
        self.fg_conf = tk.Label(card5.body, text="LSFG 配置：读取中…", bg=BG2, fg=TXT3,
                                font=font(8.5), anchor="w", justify="left", wraplength=460)
        self.fg_conf.pack(fill="x", pady=(4, 0))
        self.fg_launch_state = tk.Label(card5.body, text="", bg=BG2, fg=TXT3,
                                        font=font(8.5), anchor="w", justify="left",
                                        wraplength=460)
        self.fg_launch_state.pack(fill="x", pady=(2, 0))
        self.fg_warn = tk.Label(card5.body, text="", bg=BG2, fg=GOLD, font=font(8.5),
                                anchor="w", justify="left", wraplength=460)
        self.fg_warn.pack(fill="x", pady=(4, 0))
        self.fg_scan = tk.Label(card5.body, text="", bg=BG2, fg=ACCENT2, font=font(8),
                                anchor="w", justify="left", wraplength=460)
        self.fg_scan.pack(fill="x", pady=(2, 0))

        self.fg_btn_row1 = tk.Frame(card5.body, bg=BG2)
        self.fg_btn_row1.pack(fill="x", pady=(6, 0))
        self.fg_btn_row2 = tk.Frame(card5.body, bg=BG2)
        self.fg_btn_row2.pack(fill="x", pady=(6, 0))
        self.fg_buttons = {}
        b = RButton(self.fg_btn_row1, "下载 LSFG 3.2.2", self._download_lsfg,
                    width=168, height=32, style="primary", f=font(9, True))
        b.pack(side="left")
        self.fg_buttons["download"] = b
        b = RButton(self.fg_btn_row1, "打开目录", self._open_lossless_dir, width=96,
                    height=32, style="ghost", f=font(8.5))
        b.pack(side="left", padx=6)
        self.fg_buttons["open"] = b
        b = RButton(self.fg_btn_row1, "启动 LSFG", self._start_lossless, width=100,
                    height=32, style="secondary", f=font(8.5))
        b.pack(side="left")
        self.fg_buttons["start"] = b
        b = RButton(self.fg_btn_row1, "停止扫描", self._stop_lossless_scan, width=96,
                    height=32, style="ghost", f=font(8.5))
        b.pack(side="left", padx=6)
        self.fg_buttons["stop"] = b

        b = RButton(self.fg_btn_row2, "选择 LSFG 目录", self._choose_lossless_dir,
                    width=118, height=28, style="ghost", f=font(8))
        b.pack(side="left")
        self.fg_buttons["choose"] = b
        b = RButton(self.fg_btn_row2, "注册组件", self._register_lossless, width=86,
                    height=28, style="secondary", f=font(8))
        b.pack(side="left", padx=6)
        self.fg_buttons["register"] = b
        b = RButton(self.fg_btn_row2, "重新检测", lambda: self._refresh_fg(True),
                    width=86, height=28, style="ghost", f=font(8))
        b.pack(side="left")
        self.fg_buttons["refresh"] = b
        b = RButton(self.fg_btn_row2, "打开 AMD Software", self._open_amd_software,
                    width=128, height=28, style="ghost", f=font(8))
        b.pack(side="left", padx=6)
        self.fg_buttons["amd"] = b
        self.fg_hint = tk.Label(card5.body, text="", bg=BG2, fg=TXT3, font=font(8),
                                anchor="w", justify="left", wraplength=460)
        self.fg_hint.pack(fill="x", pady=(6, 0))
        self._fg_buttons_show({"download", "choose", "refresh", "amd"})

        # V1.9.8 FSR 3.1 超分 / 帧生成真实矩阵
        card_fsr = Card(left, "FSR 3.1 / 帧生成真实矩阵",
                        "只标能真实生效的；FSR3 FG 不做假开关")
        card_fsr.pack(fill="x", pady=(10, 0))
        fsr_labels = {"off": "关闭", "quality": "质量", "balanced": "平衡",
                      "performance": "性能"}
        self._fsr_rev = {v: k for k, v in fsr_labels.items()}
        frow = tk.Frame(card_fsr.body, bg=BG2)
        frow.pack(fill="x", pady=(2, 2))
        tk.Label(frow, text="FSR 超分", width=10, anchor="w", bg=BG2, fg=TXT3,
                 font=font(9)).pack(side="left")
        self.fsr_var = tk.StringVar(
            value=fsr_labels.get(str(self.cfg.get("fsr") or "off"), "关闭"))
        fsr_cb = ttk.Combobox(frow, textvariable=self.fsr_var,
                              values=list(fsr_labels.values()), width=18,
                              state="readonly")
        fsr_cb.pack(side="left", fill="x", expand=True)
        fsr_cb.bind("<<ComboboxSelected>>", lambda e: self._video_save())
        self._wheel_guard(fsr_cb)
        self.fsr_matrix = tk.Label(card_fsr.body, text="正在核对 FidelityFX/插帧组件…",
                                   bg=BG2, fg=TXT3, font=font(8.5), anchor="w",
                                   justify="left", wraplength=460)
        self.fsr_matrix.pack(fill="x", pady=(6, 0))
        tk.Label(card_fsr.body,
                 text="RTX 调优引擎已集成 FSR3 帧生成（固定 2×，需 DLSS 超分 + AMD 两个 DLL）。"
                      "1.4.3 实测可能报 line of submissions did not start；失败请改用外部 LSFG，"
                      "AFMF2/LSFG 仍是驱动/外部程序，启动器只负责条件和拉起。",
                 bg=BG2, fg=TXT3, font=font(8), anchor="w", justify="left",
                 wraplength=460).pack(fill="x", pady=(4, 0))
        self.fsr_pb = ttk.Progressbar(card_fsr.body, style="Warm.Horizontal.TProgressbar",
                                      maximum=100, value=0)
        self.fsr_pb.pack(fill="x", pady=(8, 0))
        self.fsr_dl_lbl = tk.Label(card_fsr.body, text="", bg=BG2, fg=TXT3,
                                   font=font(8.5), anchor="w", justify="left",
                                   wraplength=460)
        self.fsr_dl_lbl.pack(fill="x", pady=(3, 0))
        fsr_dl_row = tk.Frame(card_fsr.body, bg=BG2)
        fsr_dl_row.pack(fill="x", pady=(8, 0))
        self.fsr_dl_btn = RButton(fsr_dl_row, "下载 AMD FSR3 组件（约 30 MB）",
                                  self._download_amd_fsr, width=260, height=32,
                                  style="secondary", f=font(9))
        self.fsr_dl_btn.pack(side="left")

        # V1.9.10 RTX 调优：直接借 1.4.3 的真实开关，不伪造
        card_rtx = Card(left, "RTX 调优（内置引擎）",
                        "仅在选择 RTX 调优版时生效")
        card_rtx.pack(fill="x", pady=(10, 0))
        tune = normalize_rtx_tune(self.cfg.get("rtx_tune"))
        self.rtx_compat_var = tk.BooleanVar(value=bool(self.cfg.get("rtx_compat", True)))
        self.rtx_compat_cb = tk.Checkbutton(
            card_rtx.body,
            text="原版兼容档（series-x / 2560x1440 / NATIVE_1440P=1 / DLSS performance；"
                 "实测约 21.5 fps，推荐先复现原版帧数；不是 series-s/1080to1440）",
            variable=self.rtx_compat_var, command=self._rtx_compat_changed,
            bg=BG2, fg=TXT, selectcolor=BG3, activebackground=BG2,
            activeforeground=TXT, font=font(9, True), anchor="w",
            highlightthickness=0, bd=0)
        self.rtx_compat_cb.pack(fill="x", anchor="w", pady=(0, 4))
        self.rtx_low_var = tk.BooleanVar(value=bool(tune.get("low_memory")))
        tk.Checkbutton(card_rtx.body, text="省内存模式（系统内存缓存 5 秒内回收，切场景略容易掉帧）",
                       variable=self.rtx_low_var, command=self._rtx_tune_changed,
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), anchor="w",
                       highlightthickness=0, bd=0).pack(fill="x", anchor="w")
        rtx_room_row = tk.Frame(card_rtx.body, bg=BG2)
        rtx_room_row.pack(fill="x", pady=(6, 0))
        tk.Label(rtx_room_row, text="纹理显存占比", bg=BG2, fg=TXT3,
                 font=font(9)).pack(side="left")
        room_labels = ["自动（普通 86 / 帧生成 80）", "95%（纹理最多，最吃显存）",
                       "90%", "86%（引擎普通档）", "84%（1080p 档更省）",
                       "80%（开帧生成时推荐）", "70%（小显存更稳）",
                       "60%（极省，纹理容易糊）"]
        self._rtx_room_rev = {label: val for label, val in zip(
            room_labels, (0, 95, 90, 86, 84, 80, 70, 60))}
        cur_room = int(tune.get("texture_room") or 0)
        cur_label = next((label for label, val in self._rtx_room_rev.items()
                          if val == cur_room), room_labels[0])
        self.rtx_room_var = tk.StringVar(value=cur_label)
        room_cb = ttk.Combobox(rtx_room_row, textvariable=self.rtx_room_var,
                               values=room_labels, width=34, state="readonly")
        room_cb.pack(side="left", padx=(8, 0), fill="x", expand=True)
        room_cb.bind("<<ComboboxSelected>>", lambda e: self._rtx_tune_changed())
        self._wheel_guard(room_cb)
        self.rtx_warm_var = tk.BooleanVar(value=bool(tune.get("warmup")))
        self.rtx_warm_cb = tk.Checkbutton(card_rtx.body,
                       text="启动前预热着色器（首次使用 RTX 调优版会先询问利弊；可在这里关闭）",
                       variable=self.rtx_warm_var,
                       command=lambda: self._rtx_tune_changed("warmup"),
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), anchor="w",
                       highlightthickness=0, bd=0)
        self.rtx_warm_cb.pack(fill="x", anchor="w")
        self.rtx_preload_var = tk.BooleanVar(value=bool(tune.get("preload")))
        self.rtx_preload_cb = tk.Checkbutton(card_rtx.body,
                       text="启动前预载着色器（可能数分钟甚至更久；进游戏更顺，只对 RTX 版有效）",
                       variable=self.rtx_preload_var,
                       command=lambda: self._rtx_tune_changed("preload"),
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), anchor="w",
                       highlightthickness=0, bd=0)
        self.rtx_preload_cb.pack(fill="x", anchor="w")
        self.rtx_fsr3_var = tk.BooleanVar(value=bool(tune.get("fsr3_fg")))
        tk.Checkbutton(card_rtx.body,
                       text="AMD FSR3 帧生成（固定 2×；必须先开 DLSS 超分，需 AMD 两个 DLL；"
                            "1.4.3 提交链可能不启动，失败请改 LSFG）",
                       variable=self.rtx_fsr3_var,
                       command=lambda: self._rtx_tune_changed("fsr3_fg"),
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), anchor="w",
                       highlightthickness=0, bd=0).pack(fill="x", anchor="w")
        self.rtx_status = tk.Label(card_rtx.body, text="", bg=BG2, fg=TXT3,
                                   font=font(8.5), anchor="w", justify="left",
                                   wraplength=460)
        self.rtx_status.pack(fill="x", pady=(6, 0))
        self.comp_pb = ttk.Progressbar(card_rtx.body, style="Warm.Horizontal.TProgressbar",
                                      maximum=100, value=0)
        self.comp_pb.pack(fill="x", pady=(6, 0))
        self.comp_stage = tk.Label(card_rtx.body, text="", bg=BG2, fg=TXT3,
                                   font=font(8.5), anchor="w", justify="left",
                                   wraplength=460)
        self.comp_stage.pack(fill="x", pady=(3, 0))
        self.xemfg_status = tk.Label(
            card_rtx.body, text="正在读取 XeMFG 运行库…", bg=BG2, fg=TXT3,
            font=font(8.5), anchor="w", justify="left", wraplength=460)
        self.xemfg_status.pack(fill="x", pady=(5, 0))
        xrow = tk.Frame(card_rtx.body, bg=BG2)
        xrow.pack(fill="x", pady=(5, 0))
        RButton(xrow, "安装/修复 XeSS 运行库", lambda: self._install_xess_runtime(False),
                width=170, height=30, style="secondary", f=font(8.5)).pack(side="left")
        RButton(xrow, "XeMFG 自检", lambda: self._run_xemfg_selfcheck(False),
                width=118, height=30, style="ghost", f=font(8.5)).pack(side="left", padx=6)
        RButton(xrow, "打开 XeMFG 目录", self._open_mfg_dir,
                width=128, height=30, style="ghost", f=font(8.5)).pack(side="left")
        self.after(900, lambda: self._refresh_xemfg_ui())
        rtx_btn_row = tk.Frame(card_rtx.body, bg=BG2)
        rtx_btn_row.pack(fill="x", pady=(8, 0))
        RButton(rtx_btn_row, "保存 RTX 调优设置", self._save_rtx_tune,
                width=170, height=34, style="primary", f=font(9, True)).pack(side="right")
        RButton(rtx_btn_row, "打开 RTX 调优目录", self._open_rtx_dir,
                width=136, height=34, style="ghost", f=font(9)).pack(side="left")
        self._rtx_sync_ui()
        self._refresh_fsr_download_ui()

        # V1.9.1 Win10 专项：HAGS / MPO / GameDVR / 进程提权
        card6 = Card(right, "Windows 10 专项")
        card6.pack(fill="x", pady=(10, 0))
        tw = fg.normalize_win10(self.cfg.get("win10_tweaks"))
        self.w10_boost_var = tk.BooleanVar(value=bool(tw.get("boost", True)))
        tk.Checkbutton(card6.body, text="启动后把游戏进程设为高优先级并关闭 Power Throttling",
                       variable=self.w10_boost_var, command=self._w10_save,
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), anchor="w",
                       highlightthickness=0, bd=0).pack(fill="x", anchor="w")
        self.w10_status = tk.Label(card6.body, text="正在读取 HAGS / MPO / D3D12Core…",
                                   bg=BG2, fg=TXT3, font=font(8.5), anchor="w",
                                   justify="left", wraplength=440)
        self.w10_status.pack(fill="x", pady=(6, 0))
        self.w10_history = tk.Label(card6.body, text="", bg=BG2, fg=TXT3,
                                    font=font(8), anchor="w", justify="left",
                                    wraplength=440)
        self.w10_history.pack(fill="x", pady=(3, 0))
        wrow = tk.Frame(card6.body, bg=BG2)
        wrow.pack(fill="x", pady=(7, 0))
        RButton(wrow, "开启 HAGS", lambda: self._w10_action("hags"), width=92, height=30,
                style="secondary", f=font(8.5)).pack(side="left")
        RButton(wrow, "关闭 Game DVR", lambda: self._w10_action("dvr"), width=118,
                height=30, style="ghost", f=font(8.5)).pack(side="left", padx=6)
        RButton(wrow, "关 MPO（修闪烁）", lambda: self._w10_action("mpo_on"), width=128,
                height=30, style="ghost", f=font(8.5)).pack(side="left")
        wrow2 = tk.Frame(card6.body, bg=BG2)
        wrow2.pack(fill="x", pady=(5, 0))
        RButton(wrow2, "恢复 MPO", lambda: self._w10_action("mpo_off"), width=96,
                height=28, style="ghost", f=font(8.5)).pack(side="left")
        RButton(wrow2, "关闭 HAGS", lambda: self._w10_action("hags_off"), width=92,
                height=28, style="ghost", f=font(8.5)).pack(side="left", padx=6)
        RButton(wrow2, "重新检测", lambda: self._refresh_win10_only(True), width=96,
                height=28, style="ghost", f=font(8.5)).pack(side="left", padx=6)
        tk.Label(card6.body,
                 text="HAGS/MPO 写 HKLM 需要管理员，且要重启才生效；GameDVR 与进程提权"
                      "只影响本机/本次进程，不改游戏文件。",
                 bg=BG2, fg=TXT3, font=font(8), anchor="w", justify="left",
                 wraplength=440).pack(fill="x", pady=(6, 0))
        self.after(120, lambda: self._refresh_win10_only(False))
        # 旧配置可能有互斥项同时开着：进页面就按同一张表归一化并落盘，
        # 不让用户看到“勾着但不生效”的假状态。
        # 首开先把整页画出来，归一化/落盘放到 80ms 后做一次，
        # 不再在点击“画质与性能”的同一帧里同步跑两遍。
        self.after(80, self._video_page_init)

    def _video_build_lower_from_scroll(self):
        if getattr(self, "_page", None) != "video":
            return
        self._video_build_lower()

    def _video_page_init(self):
        """画质页映射后的单次初始化：只归一化一次，避免重复探测/重复写盘。"""
        if getattr(self, "_video_init_done", False):
            return
        if not getattr(self, "_video_lower_built", False):
            # 下半部分还没构建，变量不全；等首次滚动建完再统一归一化。
            return
        self._video_init_done = True
        try:
            self._apply_exclusivity(initial=True)
            self._video_save(skip_apply=True)
        except Exception:
            LOG.write("WARN", "画质页初始化失败：" + traceback.format_exc())

    def _fg_collect(self) -> dict:
        mode_label = str(getattr(self, "fg_mode_var", tk.StringVar(value="关闭")).get())
        mode = {"关闭": "off", "AMD AFMF 2（驱动级）": "afmf",
                "Lossless Scaling（LSFG）": "lsfg"}.get(mode_label, "off")
        try:
            mult = int(str(self.fg_mult_var.get()).replace("×", "").strip())
        except Exception:
            mult = 2
        old = fg.normalize_external(self.cfg.get("external_fg"))
        return fg.normalize_external({
            "mode": mode, "multiplier": mult,
            "borderless": bool(self.fg_border_var.get()) if hasattr(self, "fg_border_var") else True,
            "auto_hotkey": bool(self.fg_hotkey_var.get()) if hasattr(self, "fg_hotkey_var") else False,
            "lossless_dir": old.get("lossless_dir", ""),
            "lossless_reg": old.get("lossless_reg", ""),
            "lossless_reg_mtime": old.get("lossless_reg_mtime", 0),
        })

    def _fg_mode_changed(self):
        # 外部插帧模式变化要和内置帧生成走同一张互斥表，不能只存 external_fg。
        # 只有用户亲手改这一项才算“手动选择”，自动档不能把它当成保底。
        self.cfg["fg_user_pick"] = 1
        self._video_changed_key = "external_mode"
        self._video_save()

    def _fg_save(self):
        self.cfg["fg_user_pick"] = 1
        self.cfg["external_fg"] = self._fg_collect()
        self.save_cfg()
        self._video_sync_ui()

    def _w10_collect(self) -> dict:
        old = self.cfg.get("win10_tweaks") if isinstance(
            self.cfg.get("win10_tweaks"), dict) else {}
        return fg.normalize_win10(dict(old, **{
            "boost": bool(self.w10_boost_var.get()) if hasattr(self, "w10_boost_var") else True,
            "gamedvr_off": bool(old.get("gamedvr_off", False)),
            "mpo_fix": bool(old.get("mpo_fix", False)),
        }))

    def _w10_save(self):
        self.cfg["win10_tweaks"] = self._w10_collect()
        self.save_cfg()

    def _refresh_fg(self, force: bool = False):
        """后台读显卡/驱动/HAGS/Steam 库，避免卡住 Tk 主线程。"""
        if getattr(self, "_fg_busy", False):
            return
        self._fg_busy = True
        root = self.root_dir

        def progress(data):
            self.ui(lambda d=dict(data or {}): self._on_fg_progress(d))

        def work():
            if force:
                fg.find_lossless(force=True, allow_scan=True, progress=progress)
            snap = fg.status_snapshot(root / "bin" / "D3D12", progress=progress,
                                      force=force)
            try:
                game_exe = getattr(getattr(self, "info", None), "exe", None)
                snap["fsr"] = fg.fsr_capability(
                    game_exe or self._layer_exe(), root,
                    self.cfg.get("fsr") or "off")
            except Exception as e:
                snap["fsr"] = {"usable": False, "effective": False,
                               "level": "na", "reasons": [f"检测失败：{e}"],
                               "fg": {"supported": False, "reason": "FSR3 FG 不支持"}}
            try:
                snap["nvidia"] = nvidia_fg.capability(root, self.cfg.get("hw_result"))
            except Exception:
                snap["nvidia"] = {}
            ls = snap.get("lsfg") or {}
            reg = str(ls.get("reg") or "")
            if reg:
                ext = fg.normalize_external(self.cfg.get("external_fg"))
                try:
                    mtime = Path(reg).stat().st_mtime
                except Exception:
                    mtime = 0
                already = (str(ext.get("lossless_reg") or "") == reg and
                           abs(float(ext.get("lossless_reg_mtime") or 0) - mtime) < 2)
                if not already:
                    snap["_reg_result"] = fg.import_lossless_reg(reg)
                    snap["_reg_path"] = reg
                    snap["_reg_mtime"] = mtime
            return snap

        def done(snap):
            self._fg_busy = False
            self._fg_scan_progress = {}
            try:
                if getattr(self, "fg_scan", None) is not None:
                    self.fg_scan.configure(text="")
            except Exception:
                pass
            self._fg_snapshot = snap or {}
            self._handle_fg_reg_result(self._fg_snapshot)
            try:
                self._render_fg()
            except Exception:
                LOG.write("ERR", "渲染插帧状态失败\n" + traceback.format_exc())

        def runner():
            snap = work()
            self.ui(lambda: done(snap))

        try:
            threading.Thread(target=runner, daemon=True).start()
        except Exception as e:
            self._fg_busy = False
            LOG.write("WARN", f"检测插帧条件失败：{e}")

    def _on_fg_progress(self, data):
        self._fg_scan_progress = dict(data or {})
        try:
            if getattr(self, "fg_scan", None) is not None:
                self._render_fg_progress()
            # 扫描期间必须让“停止扫描”出现在第一行，否则全盘扫描只能等它跑完。
            if getattr(self, "fg_buttons", None):
                names = {"download", "stop", "choose", "refresh", "amd"}
                ls = (getattr(self, "_fg_snapshot", None) or {}).get("lsfg") or {}
                if ls.get("found"):
                    names.add("open")
                    if ls.get("usable"):
                        names.add("start")
                self._fg_buttons_show(names)
        except Exception:
            pass

    def _render_fg_progress(self):
        d = getattr(self, "_fg_scan_progress", {}) or {}
        if not d:
            self.fg_scan.configure(text="")
            return
        cur = str(d.get("current") or "")
        if len(cur) > 74:
            cur = "…" + cur[-73:]
        self.fg_scan.configure(
            text=(f"全盘扫描中：{cur} · 已扫 {int(d.get('scanned_dirs') or 0):,} 个目录"
                  f" · {float(d.get('elapsed') or 0):.0f}s"))

    def _handle_fg_reg_result(self, snap):
        res = (snap or {}).get("_reg_result")
        if not res:
            return
        path = str(snap.get("_reg_path") or "")
        mtime = float(snap.get("_reg_mtime") or 0)
        if res.get("ok"):
            self.cfg["external_fg"] = dict(
                fg.normalize_external(self.cfg.get("external_fg")),
                lossless_reg=path, lossless_reg_mtime=mtime)
            self.save_cfg(quiet=True)
            self.log("Lossless Scaling 注册组件已自动导入。", "ok")
            return
        if res.get("needs_admin"):
            self.log("LSFG 注册组件需要管理员；改为手动导入注册组件。", "warn")
            if not getattr(self, "_fg_reg_dialog_open", False):
                self._show_lossless_reg_dialog(path, res.get("text") or "")
            return
        self.log("LSFG 注册组件自动导入失败：" + (res.get("text") or ""), "warn")

    def _fg_buttons_show(self, names):
        names = set(names or [])
        if not getattr(self, "fg_buttons", None):
            return
        order = (("download", 0, 0), ("open", 6, 0), ("start", 0, 0), ("stop", 6, 0),
                 ("choose", 0, 0), ("register", 6, 0), ("refresh", 0, 0),
                 ("amd", 6, 0))
        for row in (self.fg_btn_row1, self.fg_btn_row2):
            for w in row.winfo_children():
                w.pack_forget()
        for key, pad, _ in order:
            b = self.fg_buttons.get(key)
            if b is not None and key in names:
                b.pack(side="left", padx=(pad, 0))

    def _download_lsfg(self):
        self.log("打开 LSFG 3.2.2 下载页；解压后点“选择 LSFG 目录”。", "ok")
        self.open_url(fg.LSFG_DOWNLOAD_URL)

    def _open_lossless_dir(self):
        ls = (getattr(self, "_fg_snapshot", None) or {}).get("lsfg") or {}
        d = str(ls.get("dir") or "")
        if not d:
            self.log("还没找到 LSFG 目录；先点“下载 LSFG 3.2.2”或“选择 LSFG 目录”。", "warn")
            return
        try:
            os.startfile(long_path(Path(d)))
        except Exception as e:
            self.log(f"打开 LSFG 目录失败：{e}", "warn")

    def _choose_lossless_dir(self):
        p = filedialog.askdirectory(
            title="选择 LosslessScaling.exe 所在目录",
            mustexist=True, parent=self)
        if not p:
            return
        info = fg.lossless_from_dir(p)
        if not info:
            messagebox.showwarning(
                "没有找到 LSFG",
                "这个目录（及下一层）没有 LosslessScaling.exe。\n\n"
                "请先解压 Lossless Scaling 3.2.2，再选解压后的文件夹。",
                parent=self)
            return
        ext = fg.normalize_external(self.cfg.get("external_fg"))
        ext["lossless_dir"] = info.get("dir") or ""
        self.cfg["external_fg"] = ext
        fg.set_lossless_search_dirs([info.get("dir") or ""])
        self.save_cfg(quiet=True)
        if not info.get("valid", True):
            try:
                messagebox.showwarning(
                    "LSFG 组件不完整",
                    "已找到 LosslessScaling.exe，但校验未通过：\n"
                    f"{info.get('valid_reason') or '缺少运行组件'}\n\n"
                    "目录已记录；请重新解压完整包后再点“选择 LSFG 目录”。",
                    parent=self)
            except Exception:
                pass
            self.log(f"已指定 LSFG（组件不完整）：{info.get('exe')} · {info.get('valid_reason')}",
                     "warn")
        else:
            self.log(f"已指定 LSFG：{info.get('exe')}", "ok")
        self._refresh_fg(True)

    def _register_lossless(self):
        ls = (getattr(self, "_fg_snapshot", None) or {}).get("lsfg") or {}
        reg = str(ls.get("reg") or "")
        if not reg:
            self.log("LSFG 目录里没有注册文件（注册.reg / register.reg）。", "warn")
            self._open_lossless_dir()
            return
        res = fg.import_lossless_reg(reg)
        if res.get("ok"):
            try:
                mtime = Path(reg).stat().st_mtime
            except Exception:
                mtime = 0
            ext = fg.normalize_external(self.cfg.get("external_fg"))
            ext["lossless_reg"] = reg
            ext["lossless_reg_mtime"] = mtime
            self.cfg["external_fg"] = ext
            self.save_cfg(quiet=True)
            self.log("LSFG 注册组件已导入。", "ok")
        elif res.get("needs_admin"):
            self._show_lossless_reg_dialog(reg, res.get("text") or "")
        else:
            self.log("LSFG 注册失败：" + (res.get("text") or ""), "warn")
            self._show_lossless_reg_dialog(reg, res.get("text") or "")
        self._refresh_fg(False)

    def _show_lossless_reg_dialog(self, reg: str, detail: str = ""):
        self._fg_reg_dialog_open = True
        dlg = tk.Toplevel(self)
        dlg.title("Lossless Scaling 注册组件")
        dlg.configure(bg=BG2)
        dlg.transient(self)
        dlg.attributes("-topmost", True)
        dlg.resizable(False, False)
        try:
            dlg.grab_set()
        except Exception:
            pass
        w, h = 560, 300
        self._center_popup(dlg, w, h)
        tk.Label(dlg, text="注册组件需要管理员权限", bg=BG2, fg=GOLD,
                 font=font(12, True), anchor="w").pack(fill="x", padx=20, pady=(16, 6))
        tk.Label(dlg, text=(detail or "自动导入被系统拒绝。可以点“以管理员重试”，"
                            "或打开文件夹手动双击 注册.reg。"),
                 bg=BG2, fg=TXT2, font=font(9), anchor="w", justify="left",
                 wraplength=510).pack(fill="x", padx=20)
        tk.Label(dlg, text=reg, bg=BG2, fg=TXT3, font=mono(8), anchor="w",
                 justify="left", wraplength=510).pack(fill="x", padx=20, pady=(8, 0))
        row = tk.Frame(dlg, bg=BG2)
        row.pack(fill="x", padx=20, pady=(16, 0))

        def close():
            self._fg_reg_dialog_open = False
            dlg.destroy()

        def admin():
            res = fg.import_lossless_reg(reg, admin=True)
            self.log(res.get("text") or "", "warn" if not res.get("ok") else "ok")
            close()

        def manual():
            try:
                os.startfile(long_path(Path(reg).parent))
            except Exception as e:
                self.log(f"打开文件夹失败：{e}", "warn")

        RButton(row, "以管理员重试", admin, width=130, height=34, style="primary",
                f=font(9, True)).pack(side="left")
        RButton(row, "打开文件夹手动运行", manual, width=170, height=34,
                style="secondary", f=font(9)).pack(side="left", padx=8)
        RButton(row, "关闭", close, width=80, height=34, style="ghost",
                f=font(9)).pack(side="right")
        dlg.protocol("WM_DELETE_WINDOW", close)

    def _stop_lossless_scan(self):
        fg.cancel_lossless_scan()
        self.log("已请求停止 LSFG 全盘扫描；已扫结果保留。", "warn")
        try:
            self.fg_scan.configure(text="正在停止全盘扫描…")
        except Exception:
            pass

    def _render_fg(self):
        snap = getattr(self, "_fg_snapshot", None) or {}
        if not snap:
            return
        af = snap.get("afmf") or {}
        ls = snap.get("lsfg") or {}
        w10 = snap.get("win10") or {}
        gpu = snap.get("gpu") or {}
        disp = snap.get("display") or {}
        try:
            self.fg_disp_label.configure(
                text="  显示器 " + (f"{disp.get('refresh')} Hz"
                                    if disp.get("refresh") else "未识别"))
        except Exception:
            pass
        af_state = "可用" if af.get("usable") else "不可用"
        if af.get("driver"):
            af_state += f"（Adrenalin {af.get('driver')}）"
        af_reason = "；".join((af.get("reasons") or [])[:2])
        if ls.get("found"):
            ls_state = (f"LSFG {ls.get('version') or '3.x'} · "
                        f"{ls.get('dir') or ls.get('path')}")
            if not bool(ls.get("valid", True)):
                ls_state += " · 组件不完整"
        else:
            ls_state = "LSFG 未找到（可下载/选择目录）"
        ext_now = fg.normalize_external(self.cfg.get("external_fg"))
        reg = str(ls.get("reg") or "")
        reg_mtime = 0
        try:
            reg_mtime = Path(reg).stat().st_mtime if reg else 0
        except Exception:
            pass
        reg_imported = bool(reg and str(ext_now.get("lossless_reg") or "") == reg
                            and abs(float(ext_now.get("lossless_reg_mtime") or 0)
                                    - reg_mtime) < 2)
        reg_state = ("已导入" if reg_imported else
                     "检测到注册文件" if reg else "未找到注册文件")
        line1 = f"AFMF：{af_state}" + (f" · {af_reason}" if af_reason else "")
        line2 = f"{ls_state} · 注册：{reg_state}"
        self.fg_status.configure(
            text=(line1 + "\n" + line2 +
                  f"\n显卡：{gpu.get('name') or '未识别'} · 显示器 "
                  f"{disp.get('width')}×{disp.get('height')} {disp.get('refresh')}Hz"),
            fg=(GREEN if af.get("usable") or ls.get("usable") else TXT3))

        # 插帧/超分“是否真的能生效”矩阵
        fsr = snap.get("fsr") or {}
        nv = snap.get("nvidia") or {}
        gcfg = normalize_graphics(self.cfg.get("graphics"))
        layer = str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
        dlss_req = str(gcfg.get("dlss") or "off") != "off" or int(gcfg.get("framegen") or 0) > 0
        dlssg_req = int(gcfg.get("framegen") or 0) > 0
        ext_before = fg.normalize_external(self.cfg.get("external_fg"))
        if layer != NVIDIA_LAYER_ID:
            dlss_state = "不可用：当前包/分支不是 NVIDIA（没内置 bin/nvidia）"
        elif not dlss_req:
            dlss_state = "未请求（DLSS/帧生成为关闭）"
        elif ext_before.get("mode") == "lsfg":
            dlss_state = ("外部 LSFG 已请求；DLSS 超分可用，内置帧生成保持关闭"
                          if str(gcfg.get("dlss") or "off") != "off"
                          else "外部 LSFG 已请求；DLSS 超分关闭")
        elif nv.get("series") in ("ada", "blackwell"):
            dlss_state = "已请求；RTX 40 官方 2×、RTX 50 官方多帧，需 Streamline 组件"
        elif nv.get("series") in ("turing", "ampere"):
            dlss_state = ("已请求；RTX 20/30 没有官方 DLSS-G，"
                          "MFG/dlsg_sm86 兼容层是实验路径（可能 0 输入帧/0xC0000409）")
        else:
            dlss_state = "已请求；未识别到 RTX 显卡，能否生效存疑"
        ext_now = fg.normalize_external(self.cfg.get("external_fg"))
        mode = str(ext_now.get("mode") or "off")
        if mode == "afmf":
            af_state = ("已请求 · " + ("可用，进游戏按 ALT+R 确认" if af.get("usable")
                                       else "不可用：" + ("；".join((af.get("reasons") or [])[:1]) or "条件不足")))
        else:
            af_state = "未请求"
        if mode == "lsfg":
            lsfg_state = ("已请求 · " + ("LSFG 可用" if ls.get("usable") else
                                        "不可用：" + ("；".join((ls.get("reasons") or [])[:1]) or "条件不足")))
        else:
            lsfg_state = "未请求"
        fsr_state = ("已请求 · " + ("可生效" if fsr.get("effective") else
                                     "不可用：" + ("；".join((fsr.get("reasons") or [])[:1]) or "组件缺失"))
                     if str(fsr.get("requested") or "off") != "off" else
                     "未请求" + ("（组件可用）" if fsr.get("usable") else "（组件不可用）"))
        fg3 = fsr.get("fg") or {}
        is_nv = (str(self.cfg.get("layer") or "") == NVIDIA_LAYER_ID
                 or bool(getattr(self, "_launch_is_nvidia", False)))
        if is_nv:
            amd_ok = getattr(self, "_fsr_complete_cache", None)
            if amd_ok:
                fg3_line = "FSR3 帧生成：RTX 调优版可请求（固定 2×，需 DLSS 超分）"
            else:
                fg3_line = ("FSR3 帧生成：正在后台校验组件…" if amd_ok is None
                            else "FSR3 帧生成：缺 AMD 两个 DLL（画质页可下载）")
        else:
            fg3_line = "FSR3 帧生成：不可用 · " + (fg3.get("reason") or "上游未集成交换链")
        lines = [
            "DLSS 帧生成：" + dlss_state,
            "AFMF 2：" + af_state,
            "LSFG：" + lsfg_state,
            "FSR 3.1 超分：" + fsr_state,
            fg3_line,
        ]
        try:
            self.fsr_matrix.configure(
                text="\n".join(lines),
                fg=(GREEN if (fsr.get("effective") or (af.get("usable") and mode == "afmf")
                              or (ls.get("usable") and mode == "lsfg"))
                    else GOLD if (dlssg_req or mode != "off" or
                                  str(fsr.get("requested") or "off") != "off") else TXT3))
        except Exception:
            pass

        lcfg = snap.get("lossless_cfg") or {}
        try:
            has_game_cfg = bool((lcfg.get("config") or {}).get("game_profile"))
            cfg_exists = bool(lcfg.get("exists"))
            self.fg_conf.configure(
                text=(lcfg.get("text") or "LSFG 配置：未读取到"),
                fg=(GREEN if (lcfg.get("ok") and has_game_cfg) else
                    GOLD if cfg_exists else TXT3))
        except Exception:
            pass

        found = bool(ls.get("found"))
        usable = bool(ls.get("usable"))
        valid = bool(ls.get("valid", True))
        scanning = bool(ls.get("scanning")) or bool(getattr(self, "_fg_scan_progress", {}))
        names = {"refresh", "choose", "amd"}
        if found:
            names.add("open")
            if usable:
                names.add("start")
            if reg and not reg_imported:
                names.add("register")
        else:
            names.add("download")
        if scanning:
            names.add("stop")
            names.add("download")
        self._fg_buttons_show(names)
        for key in ("download", "open", "start", "register", "stop", "choose", "refresh"):
            b = self.fg_buttons.get(key)
            if b is None:
                continue
            if key == "start":
                b.set_enabled(usable)
            elif key == "register":
                b.set_enabled(bool(reg))
            elif key == "open":
                b.set_enabled(found)
        if not found:
            self.fg_warn.configure(
                text="未找到 Lossless Scaling 3.2.2：先点“下载 LSFG 3.2.2”，"
                     "解压后点“选择 LSFG 目录”。", fg=GOLD)
        elif not usable:
            if not valid:
                reason = (ls.get("valid_reason") or
                          "LosslessScaling.exe / 运行组件校验未通过")
                self.fg_warn.configure(
                    text=f"已找到 LSFG，但组件校验未通过：{reason}；"
                         "请重新解压完整目录（不要只复制 exe）。", fg=GOLD)
            else:
                reason = "；".join((ls.get("reasons") or [])[:2]) or "系统条件不满足"
                self.fg_warn.configure(
                    text=f"已找到 LSFG，但当前系统条件不满足：{reason}；"
                         "请查看下面的条件说明。", fg=GOLD)
        else:
            self.fg_warn.configure(text="", fg=GOLD)
        if not scanning:
            try:
                self.fg_scan.configure(text="")
            except Exception:
                pass
        # 自动命中路径落盘，但不覆盖用户手动选择的目录。
        if found and ls.get("dir") and not str(ext_now.get("lossless_dir") or "").strip():
            ext_now["lossless_dir"] = str(ls.get("dir"))
            self.cfg["external_fg"] = ext_now
            fg.set_lossless_search_dirs([ls.get("dir")])
            try:
                self.save_cfg(quiet=True)
            except Exception:
                pass

        mode = self._fg_collect().get("mode", "off")
        if mode == "off":
            self.fg_hint.configure(
                text=("AFMF 2：AMD 驱动级插帧，RX 7000/9000 可用无边框；RX 6000 只支持"
                      "独占全屏，本层做不到。LSFG：任意显卡，但必须窗口/无边框，付费。"
                      "两者都只提升观感，不降低输入延迟。"), fg=TXT3)
        elif mode == "afmf":
            cond = "；".join((af.get("conditions") or [])[:3])
            self.fg_hint.configure(
                text=(("条件满足时启动器会把窗口接管为无边框全屏，并按刷新率÷2 锁基帧。"
                      if af.get("usable") else
                      "当前机器不满足 AFMF 条件，启动时会自动退回关闭：") +
                      (cond or af_reason) +
                      "\n好处：不改游戏、驱动里 ALT+R 可验证；代价：驱动开关必须手动开，"
                      "基础帧低于 40 时延迟更明显。"),
                fg=(GREEN if af.get("usable") else GOLD))
        else:
            cond = "；".join((ls.get("conditions") or [])[:3])
            reason = ("；".join((ls.get("reasons") or [])[:2]) or
                      (ls.get("valid_reason") or "组件不完整"))
            if ls.get("usable"):
                tip = ("启动器会先读取/写入 LSFG 配置，再拉起 Lossless Scaling，"
                       "把游戏窗口接管为无边框全屏，按刷新率÷倍数锁基帧。")
            elif ls.get("found") and not bool(ls.get("valid", True)):
                tip = f"已找到 LSFG，但组件校验未通过：{reason}；先重新解压完整目录："
            elif ls.get("found"):
                tip = f"已找到 LSFG，但当前系统条件不满足：{reason}；启动时会自动退回关闭："
            else:
                tip = ("当前机器没找到可用的 LSFG：先点“下载 LSFG 3.2.2”，"
                       "解压后点“选择 LSFG 目录”；启动时会自动退回关闭：")
            self.fg_hint.configure(
                text=(tip + (cond or reason) +
                      "\n好处：不挑显卡、任何窗口都能插；代价：多一层延迟、低基帧有鬼影。"
                      "启动器会自动把游戏加入 LSFG 配置、Type 选 LSFG 3、倍数与这里一致；"
                      "Capture API 由系统决定（Win10 用 DXGI，Win11 24H2+ 才用 WGC）。"),
                fg=(GREEN if ls.get("usable") else GOLD))

        self._render_win10(w10)

    def _render_win10(self, w10: dict):
        try:
            w10 = dict(w10 or {})
            hags = (w10.get("hags") or {}).get("text", "?")
            mpo = (w10.get("mpo") or {}).get("text", "?")
            dvr = (w10.get("dvr") or {}).get("text", "?")
            ag = (w10.get("agility") or {})
            ag_txt = (f"D3D12Core {ag.get('version')}" if ag.get("version")
                      else "D3D12Core 未找到")
            if str(self.cfg.get("layer") or "") == NVIDIA_LAYER_ID:
                try:
                    exe = Path(self._layer_exe() or (self.root_dir / "bin" / "nvidia" / "victory.exe"))
                    info = d3d12_runtime.sdk_info(exe)
                    d3d = (d3d12_runtime.safe_sdk_path(exe, info.get("path"))
                           if info.get("exports") else exe.parent / "D3D12")
                    ver = dll_version(d3d / "D3D12Core.dll") if (d3d / "D3D12Core.dll").is_file() else ""
                    ag_txt = (f"D3D12Core {ver or '未找到'} / exe 请求 {info.get('sdk') or '?'}"
                              f"（RTX 调优版固定 614）")
                except Exception:
                    pass
            ubr_ok = w10.get("ubr_ok")
            ubr_txt = ("UBR 满足 KB5029331" if ubr_ok is True else
                       "UBR 低于 3393，建议打 KB5029331" if ubr_ok is False else "UBR 未判定")
            hags_enabled = (w10.get("hags") or {}).get("enabled")
            mpo_state = "off" if (w10.get("mpo") or {}).get("disabled") else "on"
            dvr_enabled = (w10.get("dvr") or {}).get("enabled", True)
            self.w10_status.configure(
                text=(f"{w10.get('text', '系统未知')} · {ubr_txt}\n"
                      f"HAGS：{hags} · {self._w10_advice('hags', hags_enabled)}\n"
                      f"MPO：{mpo} · {self._w10_advice('mpo', mpo_state)}\n"
                      f"GameDVR：{dvr} · {self._w10_advice('dvr', dvr_enabled)}\n"
                      f"Agility：{ag_txt}（必须和 victory.exe 的 D3D12SDKVersion 同版本）"),
                fg=(GREEN if (w10.get("is_win10") and ubr_ok is not False) else TXT3))
            self._render_w10_history(w10)
        except Exception:
            LOG.write("WARN", "渲染 Win10 专项失败：" + traceback.format_exc())

    def _w10_advice(self, key: str, state=None) -> str:
        """给用户一句“开好还是关好”，并区分“当前已经这样”的情况。"""
        key = str(key or "").lower()
        layer = str(self.cfg.get("layer") or "").lower()
        hw = self.cfg.get("hw_result") if isinstance(self.cfg.get("hw_result"), dict) else {}
        gpu = str(hw.get("gpu") or hw.get("name") or "").upper()
        is_nv = (layer == "nvidia" or "NVIDIA" in gpu or "RTX" in gpu
                 or "GEFORCE" in gpu)
        if key == "hags":
            if state is True:
                return "建议：保持开启"
            if is_nv:
                return "建议：开（DLSS 帧生成必需；FSR3 可选）"
            return "建议：开（更稳；FSR3 不强制，若黑屏再关）"
        if key == "mpo":
            if state == "off":
                return "建议：保持关闭"
            return "建议：开（默认；有闪烁/黑屏再关）"
        if key == "dvr":
            if state is False:
                return "建议：保持关闭"
            return "建议：关（减少后台录制占用）"
        return ""

    def _render_w10_history(self, w10: dict):
        try:
            tw = fg.normalize_win10(self.cfg.get("win10_tweaks"))
            hist = tw.get("history") or []
            if hist:
                last = hist[-1] or {}
                state = "成功" if last.get("ok") else "失败"
                reboot = "（重启后生效）" if last.get("reboot") else ""
                self.w10_history.configure(
                    text=f"上次操作：{last.get('action') or '?'} · {state}{reboot} · "
                         f"{last.get('at') or ''}")
            elif tw.get("hags_applied_at"):
                self.w10_history.configure(
                    text=f"已记录：HAGS={tw.get('hags_state') or '?'} · "
                         f"{tw.get('hags_applied_at')}（重启后生效）")
            else:
                self.w10_history.configure(text="还没有通过启动器改过 Win10 项；"
                                                "手动改完会在这里记录检测到的状态。")
        except Exception:
            pass

    def _record_w10_state(self, w10: dict):
        """把当前注册表状态写进配置；外部手动改动也能在下次检测时留痕。"""
        try:
            tw = fg.normalize_win10(self.cfg.get("win10_tweaks"))
            hags = (w10.get("hags") or {}).get("enabled")
            hags_state = "" if hags is None else ("on" if hags else "off")
            mpo_disabled = bool((w10.get("mpo") or {}).get("disabled"))
            dvr_on = bool((w10.get("dvr") or {}).get("enabled", True))
            changed = []
            if hags_state and hags_state != tw.get("hags_state"):
                tw["hags_state"] = hags_state
                tw["hags_applied_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                changed.append(f"HAGS={hags_state}")
            if mpo_disabled != bool(tw.get("mpo_fix")):
                tw["mpo_fix"] = mpo_disabled
                tw["mpo_applied_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                changed.append("MPO=" + ("off" if mpo_disabled else "on"))
            if (not dvr_on) != bool(tw.get("gamedvr_off")):
                tw["gamedvr_off"] = not dvr_on
                tw["gamedvr_applied_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                changed.append("GameDVR=" + ("off" if not dvr_on else "on"))
            if changed:
                hist = list(tw.get("history") or [])
                hist.append({"action": "检测到外部变更", "ok": True, "reboot": False,
                             "detail": "，".join(changed),
                             "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
                tw["history"] = hist[-20:]
                self.cfg["win10_tweaks"] = tw
                self.save_cfg(quiet=True)
                self.log("Win10 状态已记录：" + "，".join(changed), "info")
        except Exception as exc:
            LOG.write("WARN", f"记录 Win10 状态失败：{exc}")

    def _refresh_win10_only(self, force: bool = False):
        """只读 HAGS/MPO/GameDVR/D3D12Core，不重扫 LSFG、不跑全盘。"""
        if getattr(self, "_w10_busy", False):
            return
        self._w10_busy = True
        try:
            self.w10_status.configure(text="正在读取 Windows 10 图形状态…", fg=TXT3)
        except Exception:
            pass

        def work():
            try:
                return fg.win10_report(self.root_dir / "bin" / "D3D12")
            except Exception as exc:
                LOG.write("WARN", f"Win10 专项检测失败：{exc}")
                return {}

        def done(w10):
            self._w10_busy = False
            if not w10:
                try:
                    self.w10_status.configure(text="Win10 状态读取失败；详见日志。", fg=GOLD)
                except Exception:
                    pass
                return
            self._w10_last_report = w10
            self._record_w10_state(w10)
            self._render_win10(w10)

        def runner():
            res = work()
            self.ui(lambda: done(res))

        threading.Thread(target=runner, name="win10-refresh", daemon=True).start()

    def _open_amd_software(self):
        for p in (Path(r"C:\Program Files\AMD\CNext\CNext\amdsoftware.exe"),
                  Path(r"C:\Program Files\AMD\CNext\CNext\RadeonSoftware.exe")):
            if p.is_file():
                try:
                    subprocess.Popen([str(p)], cwd=str(p.parent))
                    self.log(f"已打开 AMD Software：{p}", "ok")
                    return
                except Exception as e:
                    self.log(f"打开 AMD Software 失败：{e}", "warn")
        self.log("没找到 AMD Software（CNext\\CNext）；请从开始菜单手动打开。", "warn")

    def _start_lossless(self):
        ls = (getattr(self, "_fg_snapshot", None) or {}).get("lsfg") or {}
        if not ls.get("found") or not ls.get("usable"):
            if ls.get("found") and not bool(ls.get("valid", True)):
                msg = ("已找到 Lossless Scaling 3.2.2，但组件校验未通过：\n"
                       f"{ls.get('valid_reason') or 'exe 或运行 DLL 不完整'}\n\n"
                       "请重新解压完整目录，再点“选择 LSFG 目录”。")
                self.log("启动 LSFG 前检查未通过：组件不完整。", "warn")
            elif ls.get("found"):
                msg = ("已找到 Lossless Scaling 3.2.2，但当前系统条件不满足：\n"
                       f"{'；'.join((ls.get('reasons') or [])[:2]) or '条件不满足'}\n\n"
                       "启动器会在启动游戏时自动退回关闭。")
                self.log("启动 LSFG 前检查未通过：系统条件不满足。", "warn")
            else:
                msg = ("还没找到可用的 Lossless Scaling 3.2.2。\n\n"
                       "点卡片里的“下载 LSFG 3.2.2”，解压后再点“选择 LSFG 目录”。")
                self.log("启动 LSFG 前检查未通过：未找到可用 exe。", "warn")
            try:
                messagebox.showinfo("Lossless Scaling", msg, parent=self)
            except Exception:
                pass
            return
        if getattr(self, "_lsfg_launch_busy", False):
            return
        self._lsfg_launch_busy = True
        btn = (getattr(self, "fg_buttons", {}) or {}).get("start")
        if btn is not None:
            try:
                btn.set_enabled(False)
                btn.label("启动中…")
            except Exception:
                pass
        try:
            self.fg_launch_state.configure(text="正在启动 LSFG 并确认主窗口…", fg=TXT3)
        except Exception:
            pass
        # Tk 变量只能在主线程读；先把值取出来，再交给后台线程。
        game_dir = ""
        try:
            raw = str(self.dir_var.get() or "").strip()
            game_dir = "" if raw == NO_GAME_TEXT else raw
        except Exception:
            pass
        try:
            mult = int(str(self.fg_mult_var.get()).replace("×", "").strip())
        except Exception:
            mult = 2

        def work():
            # ensure_lossless_game_profile 是新增函数，旧包/旧模块
            # 可能没有；这里必须 hasattr 防御，否则整次启动会 AttributeError。
            prof = getattr(fg, "ensure_lossless_game_profile", None)
            cfg_res = {"ok": True, "written": False,
                       "text": "当前 fg_support 没有 ensure_lossless_game_profile，"
                               f"跳过游戏档写入；请在 LSFG 里确认帧生成 {mult}×。"}
            if callable(prof):
                try:
                    cfg_res = prof(
                        game_exe=GAME_EXE_NAME, game_dir=game_dir, multiplier=mult,
                        capture_api="auto", auto_scale=True,
                        restart_if_running=True)
                except Exception as e:
                    cfg_res = {"ok": False, "written": False,
                               "text": f"准备 LSFG 游戏档失败：{e}；请手动确认 {mult}×。"}
            try:
                res = fg.launch_lossless(path=ls.get("exe") or ls.get("path"))
            except Exception as e:
                res = {"ok": False, "window": False, "text": f"启动 LSFG 失败：{e}"}
            if not isinstance(res, dict):
                res = {"ok": False, "window": False, "text": "启动 LSFG 返回异常"}
            res["config_result"] = cfg_res
            return res

        def done(res):
            self._lsfg_launch_busy = False
            if btn is not None:
                try:
                    btn.set_enabled(bool(ls.get("usable")))
                    btn.label("启动 LSFG")
                except Exception:
                    pass
            if not isinstance(res, dict):
                self._set_lsfg_launch_state("⚠ 启动任务失败，详见运行日志", RED)
                self.log("LSFG 启动任务失败。", "warn")
                return
            cr = res.get("config_result") or {}
            if cr:
                if cr.get("written"):
                    self.log(cr.get("text") or "LSFG 配置已写入。", "ok")
                    try:
                        self.fg_conf.configure(text=cr.get("text") or "", fg=GREEN)
                    except Exception:
                        pass
                elif cr.get("already"):
                    self.log(cr.get("text") or "LSFG 配置已是最新。", "dim")
                    try:
                        self.fg_conf.configure(text=cr.get("text") or "", fg=GREEN)
                    except Exception:
                        pass
                elif cr.get("deferred"):
                    self.log(cr.get("text") or "LSFG 正在运行，配置暂缓写入。", "warn")
                    try:
                        self.fg_conf.configure(
                            text=("LSFG 配置：运行中，退出后下次启动自动写入 "
                                  f"({cr.get('path') or ''})"), fg=GOLD)
                    except Exception:
                        pass
                else:
                    self.log(cr.get("text") or "LSFG 配置未写入。", "warn")
                    try:
                        self.fg_conf.configure(text=cr.get("text") or "", fg=GOLD)
                    except Exception:
                        pass
            text = res.get("text") or "LSFG 启动结果未知"
            self.log(text, "ok" if res.get("ok") and res.get("window") else "warn")
            if res.get("ok") and res.get("window"):
                pid = res.get("pid") or 0
                title = res.get("window_title") or "Lossless Scaling"
                hwnd = res.get("window_hwnd") or 0
                if res.get("activated") and not res.get("started"):
                    state = f"✓ 已恢复并置前：{title}（PID {pid} / HWND {hwnd}）"
                else:
                    state = f"✓ 主窗口已显示：{title}（PID {pid} / HWND {hwnd}）"
                self._set_lsfg_launch_state(state, GREEN)
            else:
                self._set_lsfg_launch_state(
                    "⚠ 未确认到 LSFG 主窗口；详见运行日志", RED)
                try:
                    messagebox.showwarning("Lossless Scaling", text, parent=self)
                except Exception:
                    pass
            self._refresh_fg(False)

        def runner():
            try:
                res = work()
            except Exception as e:
                LOG.write("ERR", "LSFG 启动线程失败\n" + traceback.format_exc())
                res = {"ok": False, "window": False,
                       "text": f"LSFG 启动线程失败：{e}"}
            self.ui(lambda r=res: done(r))

        try:
            threading.Thread(target=runner, daemon=True).start()
        except Exception:
            # 极端情况下退回同步，至少保证按钮状态恢复。
            self._lsfg_launch_busy = False
            if btn is not None:
                try:
                    btn.set_enabled(True)
                    btn.label("启动 LSFG")
                except Exception:
                    pass
            self.log("无法创建 LSFG 启动线程。", "err")

    def _set_lsfg_launch_state(self, text: str, color=TXT3):
        try:
            self.fg_launch_state.configure(text=text, fg=color)
        except Exception:
            pass

    def _w10_action(self, action: str):
        action = str(action or "")
        labels = {"hags": "开 HAGS", "hags_off": "关 HAGS",
                  "dvr": "关 Game DVR", "mpo_on": "关 MPO",
                  "mpo_off": "恢复 MPO"}
        if action == "hags":
            res = fg.set_hags(True)
        elif action == "hags_off":
            res = fg.set_hags(False)
        elif action == "dvr":
            res = fg.set_gamedvr(False)
        elif action == "mpo_on":
            res = fg.set_mpo(True)
        elif action == "mpo_off":
            res = fg.set_mpo(False)
        else:
            return
        # 不论成功失败都把“动作 / 前后状态 / 是否需要重启”落盘，重启后仍能追溯。
        try:
            tw = fg.normalize_win10(self.cfg.get("win10_tweaks"))
            before = res.get("before") or {}
            after = res.get("after") or {}
            tw["history"] = list(tw.get("history") or []) + [{
                "action": labels.get(action, action),
                "ok": bool(res.get("ok")),
                "reboot": bool(res.get("reboot")),
                "before": (before.get("text") or ""),
                "after": (after.get("text") or ""),
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }]
            if action in ("hags", "hags_off") and after.get("enabled") is not None:
                tw["hags_state"] = "on" if after.get("enabled") else "off"
                tw["hags_applied_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if action in ("mpo_on", "mpo_off"):
                tw["mpo_fix"] = bool(after.get("disabled"))
                tw["mpo_applied_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if action == "dvr":
                tw["gamedvr_off"] = after.get("enabled") is False
                tw["gamedvr_applied_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.cfg["win10_tweaks"] = fg.normalize_win10(tw)
            self.save_cfg(quiet=True)
        except Exception as exc:
            LOG.write("WARN", f"保存 Win10 操作记录失败：{exc}")
        self.log(res.get("text") or "操作完成", "ok" if res.get("ok") else "warn")
        try:
            messagebox.showinfo("Windows 10 专项", res.get("text") or "", parent=self)
        except Exception:
            pass
        # 只刷新 Win10 这几项；不重扫 LSFG，也不触发全盘扫描。
        self._refresh_win10_only(True)

    def _nvidia_perf_toggle(self):
        want = bool(self.nvidia_perf_var.get())
        if want:
            ok = messagebox.askyesno(
                "NVIDIA 性能档风险",
                "relay=2 + relay-copy 是 NVIDIA 分支的性能档，但日志已证实它会在"
                "部分机器/分支上触发 0xC0000005 访问冲突。\n\n"
                "默认建议保持关闭（relay=0 稳定档）。确定要为本次启用性能档吗？",
                parent=self)
            if not ok:
                self.nvidia_perf_var.set(False)
                return
        self.cfg["nvidia_perf_relay"] = want
        self.save_cfg(quiet=True)
        self.log("NVIDIA relay 性能档：" + ("开启（有 0xC0000005 风险）" if want else "关闭（稳定档）"),
                 "warn" if want else "ok")
        self._video_sync_ui()

    @staticmethod
    def _next_scale(value, previous=None) -> float:
        """把滑块值稳定下来到 30–100%，并跳过 50%（49 直接到 51）。

        FidelityFX 在 Series S 的 50% 会除零；UI 不允许停在 50，底层仍有
        62.5% 安全夹取。方向按上一个值判断，拖动时不会来回跳。
        """
        try:
            v = round(float(value), 2)
        except Exception:
            v = 0.51
        if abs(v - 0.50) < 0.005:
            try:
                p = float(previous)
            except Exception:
                p = 0.50
            return 0.49 if p > 0.50 else 0.51
        return max(0.30, min(1.00, v))

    @staticmethod
    def _scale_label_text(scale) -> str:
        """V2.1.2：设置多少就显示多少，不再把 62.5% 的保护值写进界面。"""
        try:
            pct = int(round(float(scale) * 100))
        except Exception:
            pct = 0
        return f"{pct}%"

    def _sync_scale_label(self):
        try:
            self.g_scale_lbl.configure(
                text=self._scale_label_text(self.g_scale_var.get()))
        except Exception:
            pass

    def _video_scale_moved(self, _v=None):
        if getattr(self, "_scale_guard", False):
            return
        try:
            raw = float(self.g_scale_var.get())
            prev = float(getattr(self, "_scale_last", raw))
            new = self._next_scale(raw, prev)
            self._scale_last = new
            if abs(new - raw) >= 0.005:
                self._scale_guard = True
                try:
                    self.g_scale_var.set(new)
                finally:
                    self._scale_guard = False
            self._sync_scale_label()
        except Exception:
            pass
        self._video_changed("render_scale")

    def _video_console_changed(self):
        self.cfg["console"] = str(self.var_console.get() or "series-x")
        # 用户手动选过就尊重；以后不再按游戏包自动改。
        self.cfg["console_auto"] = False
        self._video_save()

    @staticmethod
    def _looks_series_x_package(path) -> bool:
        """GTA6 的 Xbox 包按 Series X 跑；旧的 series-s 默认会把 GPU 预算/特性裁错。"""
        try:
            p = Path(path)
            if (p / "appxmanifest.xml").is_file() or (p / "MicrosoftGame.Config").is_file():
                return True
            text = str(p).lower()
            return ("gta6" in text or "gta" in text) and "xbox" in text
        except Exception:
            return False

    # V1.9.10 RTX 调优 / 组件下载
    def _rtx_collect(self) -> dict:
        if not all(hasattr(self, n) for n in
                   ("rtx_low_var", "rtx_room_var", "rtx_warm_var",
                    "rtx_preload_var", "rtx_fsr3_var")):
            return normalize_rtx_tune(self.cfg.get("rtx_tune"))
        # fg_mode 只由原生弹窗/配置决定，画质页每次保存不能把它打回 ask。
        # 否则用户选过 MFG 后，只要动一下纹理/预热，下次启动就退化成不插帧。
        base = normalize_rtx_tune(self.cfg.get("rtx_tune"))
        fsr3 = bool(self.rtx_fsr3_var.get())
        mode = str(base.get("fg_mode") or "ask")
        if fsr3:
            mode = "fsr3"
        elif mode == "fsr3":
            mode = "ask"
        room = self._rtx_room_rev.get(self.rtx_room_var.get(), 0)
        return normalize_rtx_tune({
            "low_memory": bool(self.rtx_low_var.get()),
            "texture_room": room,
            "warmup": bool(self.rtx_warm_var.get()),
            "preload": bool(self.rtx_preload_var.get()),
            "fsr3_fg": fsr3,
            "fg_mode": mode,
        })

    def _rtx_sync_ui(self):
        if not hasattr(self, "rtx_status"):
            return
        try:
            t = self._rtx_collect()
            layer = self._layer_meta()
            is_nv = str(layer.get("id") or "") == NVIDIA_LAYER_ID
            dlss = str(self.g.get("dlss") or "off")
            bits = []
            if not is_nv:
                bits.append("当前不是 RTX 调优版：这些项只保存，不会注入普通分支。")
            if t["low_memory"]:
                bits.append("省内存已开（VICTORY_BO_LOW_MEMORY=1，系统内存缓存 5 秒回收）")
            if t["texture_room"]:
                bits.append(f"纹理占比 {t['texture_room']}%（引擎钳制 50-97）")
            else:
                bits.append("纹理占比自动（普通 86 / 帧生成 80）")
            if t["warmup"]:
                try:
                    fg_now = int(self.g.get("framegen") or 0)
                except Exception:
                    fg_now = 0
                if dlss == "off" or fg_now < 2 or t["fsr3_fg"]:
                    bits.append("首启预热只在“DLSS 超分 + 帧生成（非强制 FSR3）”时生效；"
                                "当前 RTX 调优版不会自动重启")
                else:
                    bits.append("首次启动预热交给 RTX 调优引擎自判（新 exe 首次约 10 秒后重启一次）")
            else:
                bits.append("已关闭自动预热（VICTORY_WARMUP_RESTART=0）")
            if t["preload"]:
                bits.append("启动前预载：会先跑 victory preload，可能很慢")
            if t["fsr3_fg"]:
                if dlss == "off":
                    bits.append("FSR3 帧生成已勾，但 DLSS 超分为关闭：启动时会忽略")
                else:
                    bits.append("FSR3 帧生成 2×（--fg-type fsr）")
            if is_nv:
                try:
                    fm = core.normalize_frame_gen_mode(t.get("fg_mode"),
                                                       int(self.g.get("framegen") or 0))
                    if fm.startswith("xemfg_"):
                        bits.append(f"当前请求 {core.FRAME_GEN_LABELS.get(fm, fm)}"
                                    "（MFG_UNLOCKER=1 / --fg-type auto）")
                    elif fm == "off":
                        bits.append("当前请求：关闭帧生成")
                except Exception:
                    pass
            if is_nv:
                # 1.4.3 没有 dlssg_sm86：它走 MFG Unlocker。把旧开关明确置灰，
                # 避免用户以为勾了就能用；启动时也不会部署 winmm 代理。
                cb = getattr(self, "dlssg_sm86_cb", None)
                if cb is not None:
                    try:
                        cb.configure(state="disabled",
                                     text="RTX 调优版不使用 dlssg_sm86\n"
                                          "（RTX 20/30 走 MFG Unlocker 实验层，"
                                          "可能 0 输入帧/0xC0000409）")
                    except Exception:
                        pass
                if dlss == "ultraperformance":
                    bits.append("RTX 调优版没有“超性能”档：play 会按 performance 跑")
            else:
                cb = getattr(self, "dlssg_sm86_cb", None)
                if cb is not None:
                    try:
                        cb.configure(state="normal", text=getattr(
                            self, "_sm86_text", "RTX 20/30 帧生成兼容层"))
                    except Exception:
                        pass
            self.rtx_status.configure(
                text=" · ".join(bits), fg=(TXT3 if is_nv else GOLD))
        except Exception:
            pass

    def _rtx_tune_changed(self, key: str = ""):
        if key:
            # FSR3/预载会改到画质项（DLSS、预热），必须走统一互斥入口再落盘。
            self._video_changed_key = str(key)
            self._video_save()
            return
        try:
            # 改了就先进内存配置，启动立即生效；磁盘由“保存 RTX 调优设置”落盘。
            self.cfg["rtx_tune"] = self._rtx_collect()
        except Exception:
            pass
        self._rtx_sync_ui()

    def _save_rtx_tune(self):
        tune = self._rtx_collect()
        self.cfg["rtx_tune"] = tune
        try:
            self.cfg["rtx_compat"] = bool(self.rtx_compat_var.get())
        except Exception:
            pass
        self.save_cfg()
        try:
            g = normalize_graphics(self.g)
            core.write_f1_settings(
                self.data_root,
                core.f1_env_for_mode(str(tune.get("fg_mode") or "ask"),
                                     int(g.get("framegen") or 0),
                                     "1440"))
        except Exception as exc:
            LOG.write("WARN", f"保存 RTX 调优时写 F1 设置失败：{exc}")
        self._rtx_sync_ui()
        self.log("RTX 调优设置已保存：" + str(tune), "ok")

    def _open_rtx_dir(self):
        p = app_dir() / "bin" / "nvidia"
        try:
            if p.is_dir():
                os.startfile(str(p))
            else:
                messagebox.showinfo("没有 RTX 目录",
                                    "当前包内没有 bin\\nvidia，先确认安装的是 RTX 调优版。",
                                    parent=self)
        except Exception as exc:
            self.log("打开 RTX 目录失败：" + str(exc), "warn")

    # V1.9.14 XeMFG / XeSS runtime
    def _rtx_compat_changed(self):
        try:
            self.cfg["rtx_compat"] = bool(self.rtx_compat_var.get())
            self.cfg.setdefault("rtx_compat_migrated", 1)
            self.save_cfg()
            self.log(("已启用原版兼容档：series-x / 2560x1440 / NATIVE_1440P=1 / "
                      "DLSS 质量（官方默认档）/ fps 30；不写窗口缩放参数。") if self.cfg["rtx_compat"]
                     else "已关闭兼容档：恢复 RTX 调优档（可能重新出现画面不全/低帧）。",
                     "ok" if self.cfg["rtx_compat"] else "warn")
        except Exception as exc:
            self.log("切换兼容档失败：" + str(exc), "warn")
        self._rtx_sync_ui()
        self._refresh_xemfg_ui()

    def _mfg_dir(self) -> Path:
        return xess_runtime.discover_mfg_dir(app_dir() / "bin" / "nvidia")

    def _xemfg_status_path(self) -> Path:
        """引擎实际写 RTXMFG-Universal.status.json 的位置。

        1.4.3 把 HOME 放在 VICTORY_HOME（ascii_links\\<hash>），但
        %LOCALAPPDATA%\\victory 是它读 F1 的目录；状态文件优先读 HOME，
        再读 %LOCALAPPDATA%\\victory 和 bin\\nvidia，取最新存在的一份。
        """
        cands = [Path(self.data_root) / xess_runtime.STATUS_NAME,
                 Path(self.data_root) / "bin" / "nvidia" / xess_runtime.STATUS_NAME]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            cands.append(Path(local) / "victory" / xess_runtime.STATUS_NAME)
        # 打包后 app_dir() 是 PyInstaller 的临时解包目录，不是用户工作目录；
        # 引擎实际每秒写的是 new-chat\bin\nvidia\RTXMFG-Universal.status.json。
        try:
            cands.append(Path(self.root_dir) / "bin" / "nvidia" / xess_runtime.STATUS_NAME)
        except Exception:
            pass
        cands.append(app_dir() / "bin" / "nvidia" / xess_runtime.STATUS_NAME)
        hits = []
        for p in cands:
            try:
                if p.is_file():
                    hits.append((p.stat().st_mtime, p))
            except Exception:
                pass
        return sorted(hits)[-1][1] if hits else cands[0]

    def _open_mfg_dir(self):
        try:
            p = self._mfg_dir()
            os.startfile(str(p if p.is_dir() else p.parent))
        except Exception as exc:
            self.log("打开 XeMFG 目录失败：" + str(exc), "warn")

    def _payload_manifest_paths(self) -> list[Path]:
        """所有可能的清单位置；外部旧清单缺项时，仍能合并内置/源码清单。"""
        cands = [app_dir() / "assets" / "payload_manifest.json",
                 Path(getattr(sys, "_MEIPASS", "")) / "assets" / "payload_manifest.json",
                 Path(__file__).resolve().parent / "assets" / "payload_manifest.json",
                 Path.cwd() / "assets" / "payload_manifest.json"]
        out, seen = [], set()
        for p in cands:
            try:
                key = str(p.resolve()).lower()
            except Exception:
                key = str(p).lower()
            if key not in seen:
                seen.add(key)
                out.append(p)
        return out

    def _payload_manifest_path(self) -> Path:
        for p in self._payload_manifest_paths():
            if p.is_file():
                return p
        return self._payload_manifest_paths()[0]

    def _payload_manifest(self) -> dict:
        """合并多份清单；旧 assets 清单没有 xess-runtime 时不再弹“清单缺失”。"""
        merged = {"components": [], "version": ""}
        by_id = {}
        for p in self._payload_manifest_paths():
            try:
                data = load_json(p) or {}
            except Exception:
                continue
            if not merged.get("version") and data.get("version"):
                merged["version"] = data.get("version")
            for key, val in data.items():
                if key == "components":
                    continue
                if key not in merged:
                    merged[key] = val
            for c in (data.get("components") or []):
                cid = str((c or {}).get("id") or "")
                if not cid:
                    continue
                # 先出现的清单优先；后面的只补缺失组件。
                if cid not in by_id:
                    by_id[cid] = c
                    merged["components"].append(c)
        return merged

    def _component_entry(self, cid: str) -> dict:
        for c in (self._payload_manifest().get("components") or []):
            if str(c.get("id")) == cid:
                return c
        return {}

    def _refresh_xemfg_ui(self, st: dict | None = None):
        lbl = getattr(self, "xemfg_status", None)
        if lbl is None:
            return
        def work():
            try:
                mfg = self._mfg_dir()
                b = app_dir() / "bin" / "nvidia"
                r = xess_runtime.ready(mfg, b)
                m = xess_runtime.ready_mfg(mfg, bin_dir=b)
            except Exception as e:
                r = {"ok": False, "xefg": {"version": "", "error": str(e)},
                     "xell": {"version": "", "error": str(e)}}
                m = {"ok": False, "version": ""}
            self.ui(lambda: self._apply_xemfg_ui(r, m))
        threading.Thread(target=work, name="xemfg-ui", daemon=True).start()

    def _apply_xemfg_ui(self, r: dict, m: dict):
        lbl = getattr(self, "xemfg_status", None)
        if lbl is None:
            return
        if r.get("ok") and m.get("ok"):
            text = ("XeSS 运行库已就位（清单无需下载）；"
                    f"MFGUnlocker {m.get('version') or '1.7.2.19'}。"
                    " 启动游戏后点“XeMFG 自检”读引擎真实状态。")
            lbl.configure(text=text, fg=GREEN)
        elif r.get("ok") and not m.get("ok"):
            lbl.configure(text="XeSS 已就位，但 MFGUnlocker.dll 缺失；点“安装/修复 XeSS 运行库”"
                              "可只补装 MFG（不重复下载 XeSS）。", fg=GOLD)
        else:
            miss = []
            if not (r.get("xefg") or {}).get("ok"):
                miss.append("libxess_fg.dll")
            if not (r.get("xell") or {}).get("ok"):
                miss.append("libxell.dll")
            if not m.get("ok"):
                miss.append("MFGUnlocker.dll")
            lbl.configure(text="XeMFG 运行库缺：" + "、".join(miss) +
                              "（点“安装/修复 XeSS 运行库”补齐，不弹控制台）", fg=GOLD)

    def _install_xess_runtime(self, force: bool = False):
        if getattr(self, "_xess_install_busy", False):
            self.log("XeSS 运行库正在安装，不要重复点。", "warn")
            return
        self._xess_install_busy = True
        mfg = self._mfg_dir()
        manifest = self._payload_manifest()
        comp = self._component_entry("xess-runtime")
        if comp:
            # 旧版外部清单可能只有 id/file，缺 fallback_sdk 或哈希；缺一项就
            # 外部清单条目缺失时，用内置条目补齐，但保留外部清单
            # 提供的有效 URL/大小/哈希。
            merged = dict(XESS_COMPONENT)
            for key, value in comp.items():
                if value not in (None, "", [], {}):
                    merged[key] = value
            if len(str(merged.get("sha256") or "")) != 64:
                merged["sha256"] = XESS_COMPONENT["sha256"]
            try:
                if int(merged.get("size") or 0) <= 0:
                    merged["size"] = XESS_COMPONENT["size"]
            except Exception:
                merged["size"] = XESS_COMPONENT["size"]
            fb = dict(XESS_COMPONENT.get("fallback_sdk") or {})
            fb.update(comp.get("fallback_sdk") or {})
            merged["fallback_sdk"] = fb
            comp = merged
        local_xess_zip = None
        # 先看运行库是否已经就位；旧外部清单缺 xess-runtime 时不能因此拦下用户。
        # 只有确实缺文件、且没有任何可用清单/本地 zip 时才报错。
        try:
            probe = xess_runtime.ready(mfg, app_dir() / "bin" / "nvidia", comp or None)
            probe_mfg = xess_runtime.ready_mfg(mfg, comp or None,
                                               bin_dir=app_dir() / "bin" / "nvidia")
        except Exception:
            probe, probe_mfg = {"ok": False}, {"ok": False}
        if probe.get("ok") and probe_mfg.get("ok"):
            try:
                sync = xess_runtime.sync_engine_runtime(mfg)
                if sync.get("copied"):
                    self.log("XeSS 运行库已镜像到引擎目录：" +
                             "、".join(sync.get("copied") or []), "ok")
            except Exception:
                LOG.write("WARN", "XeSS 运行库镜像失败：" + traceback.format_exc())
            self._xess_install_busy = False
            self.log("XeSS 运行库已就位（清单无需下载），跳过安装。", "ok")
            self._refresh_xemfg_ui()
            return
        if not comp:
            # 发布目录里的旧 assets 清单可能没有 xess-runtime；单文件 EXE 的
            # _MEIPASS 也可能被上一个版本的外部清单抢先合并。此时扫描所有可能
            # 的 payload 目录，最后用内置回退条目，不把“点安装”直接变成
            # “清单缺失”死路。
            local_zip = None
            for root in (app_dir(), Path(getattr(sys, "_MEIPASS", "")),
                         Path(__file__).resolve().parent, self.root_dir,
                         Path(str(self.data_root or ""))):
                if not root:
                    continue
                for rel in (Path("payload") / "xess_runtime.zip",
                            Path("assets") / "payload" / "xess_runtime.zip"):
                    p = root / rel
                    try:
                        if p.is_file() and p.stat().st_size > 1024 * 1024:
                            local_zip = p
                            break
                    except Exception:
                        pass
                if local_zip is not None:
                    break
            comp = dict(XESS_COMPONENT)
            local_xess_zip = local_zip
            if local_zip is not None:
                try:
                    comp["sha256"] = sha256_file(local_zip)
                    comp["size"] = local_zip.stat().st_size
                    self.log(f"清单缺 xess-runtime；改用本地 {local_zip} 安装。", "warn")
                except Exception:
                    self.log("清单缺 xess-runtime；本地 XeSS 包校验失败，改用在线回退。", "warn")
            else:
                self.log("清单缺 xess-runtime；改用内置回退地址（Intel 官方 SDK）。", "warn")
            # 下载器按 id 从 manifest.components 找条目；把回退条目塞进副本，
            # 后续下载/解压/哈希校验仍走同一套流程。
            manifest = dict(manifest or {})
            comps = [c for c in (manifest.get("components") or [])
                     if str((c or {}).get("id")) != "xess-runtime"]
            comps.append(comp)
            manifest["components"] = comps
        try:
            self.xemfg_status.configure(text="正在准备 XeSS 运行库…", fg=TXT3)
        except Exception:
            pass

        def progress(p):
            try:
                pct = float(p.get("pct") or 0)
                stage = str(p.get("stage") or "")
                text = f"XeSS：{stage}"
                if p.get("file"):
                    text += f" {p['file']}"
                if p.get("recv"):
                    if p.get("total") and float(p.get("total") or 0) <= (64 << 20):
                        text += f" {human_size(p['recv'])} / {human_size(p['total'])}"
                    else:
                        text += f" 已下载 {human_size(p['recv'])}"
                def apply():
                    if hasattr(self, "comp_pb"):
                        self.comp_pb.configure(value=max(0, min(100, pct)))
                    if hasattr(self, "comp_stage"):
                        self.comp_stage.configure(text=text)
                self.ui(apply)
            except Exception:
                pass

        def work():
            try:
                if not force:
                    b = app_dir() / "bin" / "nvidia"
                    r = xess_runtime.ready(mfg, b, comp)
                    m = xess_runtime.ready_mfg(mfg, comp, bin_dir=b)
                    if r.get("ok") and m.get("ok"):
                        try:
                            sync = xess_runtime.sync_engine_runtime(mfg)
                            if sync.get("copied"):
                                self.ui(lambda: self.log(
                                    "XeSS 运行库已镜像到引擎目录：" +
                                    "、".join(sync.get("copied") or []), "ok"))
                        except Exception:
                            LOG.write("WARN", "XeSS 运行库镜像失败：" + traceback.format_exc())
                        self.ui(lambda: self._refresh_xemfg_ui())
                        self.ui(lambda: self.log("XeSS 运行库已就位，跳过下载。", "ok"))
                        return
                    if r.get("ok") and not m.get("ok"):
                        self.ui(lambda: self.comp_stage.configure(
                            text="XeSS 已就位，正在补装 MFGUnlocker…"))
                        self.ui(lambda: self.log(
                            "XeSS 已就位但 MFGUnlocker 缺失：只补装 MFG，不重复下载 XeSS。",
                            "info"))
                        mres = self._install_mfg_runtime(manifest, progress=progress)
                        dll = str(mres.get("dll") or "")
                        self.ui(lambda: self.comp_pb.configure(value=100))
                        self.ui(lambda: self.comp_stage.configure(
                            text="MFGUnlocker 补装完成"))
                        self.ui(lambda: self.log(
                            "MFGUnlocker 已补装：" + dll, "ok"))
                        self.ui(lambda: self._refresh_xemfg_ui())
                        self.ui(lambda: self._notify(
                            "MFGUnlocker 已安装",
                            "已补装 MFGUnlocker.dll。\n"
                            "关闭游戏后重新启动，再点“XeMFG 自检”读引擎真实状态。"))
                        return
                cache = (local_xess_zip if local_xess_zip is not None
                         else app_dir() / "payload" / "xess_runtime.zip")
                got = ""
                if cache.is_file() and sha256_file(cache).lower() == str(comp.get("sha256") or "").lower():
                    got = str(cache)
                if not got:
                    try:
                        res = dlman.download_with_fallback(
                            manifest, "xess-runtime", app_dir() / "payload",
                            [], progress=progress, cancel=None)
                        got = res.get("path") or ""
                    except Exception as e:
                        # 分包线路失败不是“整个安装失败”。先把日志里
                        # 的底层异常收进 logs，界面只显示“正在改用官方 SDK 整包”，
                        # 不出现“所有线路都失败”却仍在下载的矛盾提示。
                        LOG.write("WARN", "XeSS 分包下载不可用，切换官方 SDK 整包："
                                  + str(e))
                        self.ui(lambda: self.comp_stage.configure(
                            text="XeSS 分包线路暂不可用，正在改用官方 SDK 整包…"))
                        self.ui(lambda: self.log(
                            "XeSS 分包线路暂不可用；已切换到官方 SDK 整包，继续下载（进度见下）。",
                            "info"))
                        fb = (comp.get("fallback_sdk")
                              or XESS_COMPONENT.get("fallback_sdk") or {})
                        sdk = app_dir() / "payload" / "XeSS_SDK_3.0.2.zip"
                        res = dlman.download_file(
                            fb.get("urls") or [], sdk, progress=progress,
                            retries=4, timeout=30.0,
                            expected_size=int(fb.get("size") or 0),
                            sha256=str(fb.get("sha256") or ""),
                            low_speed_seconds=20.0, min_speed=48 * 1024)
                        got = res.get("path") or ""
                if not got:
                    raise xess_runtime.XeSSError("没有下载到 XeSS 安装包")
                res = xess_runtime.install_from_zip(got, mfg, comp,
                                                    progress=progress)
                try:
                    sync = xess_runtime.sync_engine_runtime(mfg)
                    if sync.get("copied"):
                        self.ui(lambda: self.log(
                            "XeSS 运行库已镜像到引擎目录：" +
                            "、".join(sync.get("copied") or []), "ok"))
                except Exception:
                    LOG.write("WARN", "XeSS 运行库镜像失败：" + traceback.format_exc())
                self.ui(lambda: self.comp_pb.configure(value=100))
                self.ui(lambda: self.comp_stage.configure(text="XeSS 运行库安装完成"))
                self.ui(lambda: self.log("XeSS 运行库安装完成：" + str(res.get("xess_dir")), "ok"))
                m2 = xess_runtime.ready_mfg(mfg, comp, bin_dir=app_dir() / "bin" / "nvidia")
                mfg_note = ""
                if not m2.get("ok"):
                    self.ui(lambda: self.comp_stage.configure(
                        text="XeSS 完成，正在补装 MFGUnlocker…"))
                    self.ui(lambda: self.log(
                        "XeSS 已安装但 MFGUnlocker 仍缺失：继续补装 MFG。", "info"))
                    mres = self._install_mfg_runtime(manifest, progress=progress)
                    mfg_note = " + MFGUnlocker：" + str(mres.get("dll") or "")
                self.ui(lambda: self._refresh_xemfg_ui())
                self.ui(lambda: self._notify(
                    "XeSS 运行库已安装",
                    "已写入 libxess_fg.dll 1.3.1.78 + libxell.dll 1.3.2.10"
                    + mfg_note + "。\n"
                    "关闭游戏后重新启动，再点“XeMFG 自检”读 xemfgState / xessProviderLoaded。"))
            except Exception as e:
                msg = str(e)
                self.ui(lambda: self.log("XeSS 运行库安装失败：" + msg, "err"))
                self.ui(lambda: self.xemfg_status.configure(text="安装失败：" + msg, fg=RED))
                self.ui(lambda: self._notify("XeSS 运行库安装失败", msg, bad=True))
            finally:
                self._xess_install_busy = False

        threading.Thread(target=work, name="xess-install", daemon=True).start()

    def _install_mfg_runtime(self, manifest, progress=None) -> dict:
        """单独下载并安装 MFGUnlocker.dll；XeSS 已就位时不再重复下 XeSS。"""
        mfg = self._mfg_dir()
        comp = dict(self._component_entry("mfg-unlocker") or MFG_COMPONENT)
        comp.setdefault("id", "mfg-unlocker")
        comp.setdefault("file", "payload/mfg_unlocker.zip")
        comp.setdefault("size", MFG_COMPONENT["size"])
        comp.setdefault("sha256", MFG_COMPONENT["sha256"])
        comp.setdefault("urls", list(MFG_COMPONENT["urls"]))
        comp.setdefault("root", "mfg-unlocker")
        comp.setdefault("files_sha256", dict(MFG_COMPONENT["files_sha256"]))
        manifest = dict(manifest or {})
        comps = [c for c in (manifest.get("components") or [])
                 if str((c or {}).get("id")) != "mfg-unlocker"]
        comps.append(comp)
        manifest["components"] = comps
        cache = app_dir() / "payload" / "mfg_unlocker.zip"
        got = ""
        try:
            if cache.is_file() and sha256_file(cache).lower() == \
                    str(comp.get("sha256") or "").lower():
                got = str(cache)
        except Exception:
            got = ""
        if not got:
            res = dlman.download_with_fallback(
                manifest, "mfg-unlocker", app_dir() / "payload",
                [], progress=progress, cancel=None)
            got = str(res.get("path") or "")
        if not got:
            raise xess_runtime.XeSSError("没有下载到 MFGUnlocker 安装包")
        res = xess_runtime.install_mfg_from_zip(got, mfg, comp, progress=progress)
        sync = xess_runtime.sync_engine_runtime(mfg)
        return {"ok": True, "install": res, "sync": sync,
                "dll": str(xess_runtime.find_mfg_dll(mfg) or "")}

    def _latest_game_log(self) -> Path:
        try:
            last = load_json(self.root_dir / "logs" / "last_launch.json") or {}
            p = Path(str(last.get("run_log") or ""))
            if p.is_file():
                return p
        except Exception:
            pass
        try:
            d = self.root_dir / "logs"
            logs = sorted(list(d.glob("victory_*.log")) + list(d.glob("leonida_*.log")),
                          key=lambda p: p.stat().st_mtime, reverse=True)
            return logs[0] if logs else Path("")
        except Exception:
            return Path("")

    def _last_fsr_presents(self) -> int | None:
        """从本次移植层日志里读 FSR3 真实出帧数；读不到返回 None。"""
        p = self._latest_game_log()
        try:
            if p.is_file():
                first = p.read_text(encoding="utf-8", errors="ignore").splitlines()[:1]
                if first and first[0].strip().lower().startswith("log:"):
                    real = Path(first[0].split(":", 1)[1].strip())
                    if real.is_file():
                        p = real
            if not p.is_file():
                return None
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return None
        hits = re.findall(r"FSR 3 frame generation:\s*([0-9]+)\s+presents with it on",
                          text)
        return int(hits[-1]) if hits else None

    def _session_missing_hint(self) -> str:
        """读本次日志尾部，返回“游戏 exe does not exist”的原始行。"""
        p = self._latest_game_log()
        try:
            if p.is_file():
                first = p.read_text(encoding="utf-8", errors="ignore").splitlines()[:1]
                if first and first[0].strip().lower().startswith("log:"):
                    real = Path(first[0].split(":", 1)[1].strip())
                    if real.is_file():
                        p = real
            if not p.is_file():
                return ""
            lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()[-120:]
        except Exception:
            return ""
        for line in reversed(lines):
            low = line.lower()
            if ("does not exist" in low or "不存在" in line) and (
                    "game_scarlett_master.exe" in low or "victory.exe" in low
                    or ".victory_prompt_sessions" in low):
                return line.strip()[:300]
        return ""

    def _kill_launch_tree_silent(self):
        """插帧自动降级时静默结束本次启动树，不弹“结束游戏”确认框。"""
        pids = []
        for v in (getattr(self, "_launch_wrapper_pid", 0),
                  getattr(self, "_launch_pid", 0),
                  (getattr(self, "_watch_state", {}) or {}).get("pid", 0),
                  getattr(self, "_game_pid", 0)):
            try:
                n = int(v or 0)
                if n > 0 and n not in pids:
                    pids.append(n)
            except Exception:
                pass
        for pid in pids:
            try:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = 0
                subprocess.run(["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=0x08000000,
                               startupinfo=si, timeout=8)
            except Exception:
                pass
        try:
            self._set_game_active(False)
        except Exception:
            pass

    def _fg_runtime_label(self, text: str, ok: bool = False):
        try:
            self.xemfg_status.configure(text="帧生成实测：" + text,
                                        fg=(GREEN if ok else GOLD))
        except Exception:
            pass

    def _fg_fallback(self, reason: str):
        """实测 0 出帧时只报告，不替用户改设置、不重启游戏。

        用户明确要求“LSFG 不用保底，只在用户自己选择打开时打开”。
        以前这里会自动 FSR3→LSFG、6x→2x，再 taskkill /F /T 重启，
        用户看到的就是“选了又自己变、游戏被莫名关掉”。
        现在只把真实情况写进日志，改哪一项由用户自己在画质页决定。
        """
        if getattr(self, "_fg_fallback_attempted", False):
            return
        self._fg_fallback_attempted = True
        self.log(f"帧生成实测未出帧（{reason}）。按要求不自动改设置、不重启游戏；"
                 "要换插帧方式请在“画质 / 帧生成”页手动选。", "warn")
        try:
            self.xemfg_status.configure(
                text="帧生成实测：未出帧（未自动改动）", fg=GOLD)
        except Exception:
            pass

    def _probe_fg_runtime(self, gen: int):
        """启动 30 秒后读真实状态；不能拿“写进参数”冒充“已出帧”。"""
        if getattr(self, "_closing", False):
            return
        if int(gen) != int(getattr(self, "_launch_gen", 0)):
            return
        if not getattr(self, "_window_seen", False):
            # 原版 1.4.3 的胜利窗口有时挂在 victory.exe 的 sgaWindowClass 上，
            # 旧 _pid_tree_has_window 认不到；只要启动树还活着，30 秒后仍然
            # 读真实状态，不能因为窗口检测失败就永远不判帧生成。
            alive = False
            for n in (getattr(self, "_launch_pid", 0),
                      getattr(self, "_game_pid", 0),
                      (getattr(self, "_watch_state", {}) or {}).get("pid", 0)):
                try:
                    if n and self._pid_alive(int(n)):
                        alive = True
                        break
                except Exception:
                    pass
            if alive:
                self._window_seen = True
            else:
                retry = int(getattr(self, "_fg_probe_retry", 0))
                if retry < 2:
                    self._fg_probe_retry = retry + 1
                    self.after(20000, lambda: self._probe_fg_runtime(gen))
                return
        mode = str(getattr(self, "_fg_launch_mode", "") or "")
        mult = int(getattr(self, "_fg_launch_multiplier", 0) or 0)
        if mode == "fsr3":
            n = self._last_fsr_presents()
            if n is None:
                retry = int(getattr(self, "_fg_probe_retry", 0))
                if retry < 1:
                    self._fg_probe_retry = retry + 1
                    self.after(20000, lambda: self._probe_fg_runtime(gen))
                else:
                    self._fg_runtime_label("FSR3 日志没有 present 统计，不能算成功")
                    self.log("FSR3 启动 50 秒仍没有 present 统计；不把它显示为已生效。", "warn")
                return
            if n > 0:
                self._fg_runtime_label(f"FSR3 已真正出帧：{n} presents with it on", True)
                self.log(f"FSR3 已真正出帧：{n} presents with it on。", "ok")
                return
            self._fg_runtime_label("FSR3 0 次出帧（present 链未启动）")
            self.log("FSR3 0 次出帧：引擎日志明确 present 链未启动；"
                     "按要求不自动回退 LSFG、不重启游戏，"
                     "需要时请在“画质 / 帧生成”页手动选外部插帧。", "warn")
            self._fg_fallback("FSR3 present 链未启动")
            return
        if mode == "mfg":
            st = {}
            stale = True
            try:
                p = self._xemfg_status_path()
                started = float(getattr(self, "_launch_started_at", 0) or 0)
                if p.is_file():
                    # 状态文件必须是本次启动树写的；现场 bin\nvidia 里还躺着
                    # 上一次 PID 62036 的 status，直接读会把“旧 0 输入”当成
                    # 本次结果并误触发 6x→2x。
                    st = load_json(p) or {}
                    st_pid = int(st.get("pid") or 0)
                    pids = set(getattr(self, "_launch_tree_pids", set()) or set())
                    pids.update({int(getattr(self, "_game_pid", 0) or 0),
                                 int(getattr(self, "_launch_pid", 0) or 0)})
                    # 移植层还没退出时，游戏 PID 存在 last_launch.json 里；
                    # 不能只靠 _game_pid（窗口轮询尚未接管时它是 0）。
                    try:
                        lj = load_json(Path(self.data_root) / "logs" / "last_launch.json") or {}
                        pids.add(int(lj.get("pid") or 0))
                    except Exception:
                        pass
                    pids.discard(0)
                    if st_pid and st_pid in pids:
                        stale = False
                    elif started > 0 and p.stat().st_mtime >= started - 5:
                        stale = False
                    else:
                        stale = True
            except Exception:
                pass
            if stale:
                self._fg_runtime_label("XeMFG 本次启动后没有新状态，不能判定；不自动降级")
                self.log("XeMFG 状态文件不是本次启动后写的；保留当前设置，"
                         "不拿旧状态冒充本次结果。", "warn")
                return
            inputs = int(st.get("xemfgInputFrames") or 0)
            frames = int(st.get("xemfgFrames") or 0)
            state = str(st.get("xemfgState") or "unknown")
            reason = str(st.get("xemfgReason") or "")
            if inputs > 0 or bool(st.get("xemfgGenerating")):
                self._fg_runtime_label(
                    f"XeMFG 输入 {inputs} 帧，生成 {frames} 帧（{state}）", True)
                self.log(f"XeMFG 已真正进输入：inputFrames={inputs}，"
                         f"xemfgFrames={frames}，state={state}。", "ok")
                return
            self._fg_runtime_label(f"XeMFG 未进输入：{state} / {reason or 'no_inputs'}"
                                   f"（inputFrames={inputs}）")
            self.log(f"XeMFG 未进输入：state={state}，reason={reason or 'no_inputs'}，"
                     f"inputFrames={inputs}；不能把 UI 上的 {mult}x 当成已生效。", "warn")
            if mult > 2:
                self._fg_fallback(f"XeMFG {mult}x 无输入")
            return

    def _run_xemfg_selfcheck(self, interactive: bool = True):
        def progress(p):
            try:
                def apply():
                    self.comp_pb.configure(value=max(0, min(100, float(p.get("pct") or 0))))
                    self.comp_stage.configure(text="自检：" + str(p.get("stage") or ""))
                self.ui(apply)
            except Exception:
                pass

        def work():
            try:
                mfg = self._mfg_dir()
                tune = normalize_rtx_tune(self.cfg.get("rtx_tune"))
                ext = fg.normalize_external(self.cfg.get("external_fg"))
                # 外部 LSFG 不请求 MFGUnlocker，不能再用 MFG 的日志头要求把
                # 自检判成 FAIL；内置 MFG 才检查 VICTORY_MFG_UNLOCKER=1。
                require_mfg = (str(tune.get("fg_mode") or "") in ("mfg", "ask")
                               and ext.get("mode") != "lsfg")
                internal_fg = (str(tune.get("fg_mode") or "") in ("mfg", "ask", "fsr3")
                               or (int(self.g.get("framegen") or 0) > 0
                                   and str(tune.get("fg_mode") or "") not in ("dlss", "off")))
                enabled = bool(require_mfg or internal_fg)
                out = self.root_dir / f"V{APP_VERSION}_selfcheck.json"
                r = xess_runtime.selfcheck(
                    mfg, app_dir() / "bin" / "nvidia",
                    status_json=self._xemfg_status_path(),
                    log_path=self._latest_game_log(), output_path=out,
                    enabled=enabled, require_mfg=require_mfg)
                lines = [f"自检结果：{r['level']}"]
                for item in r.get("items") or []:
                    lines.append(("PASS " if item.get("ok") else "FAIL ") +
                                 item.get("title", "") + "：" + item.get("evidence", ""))
                summary = "\n".join(lines)
                try:
                    lg = r.get("log") or {}
                    lp = str(lg.get("log_path") or self._latest_game_log() or "")
                    at = ""
                    if lp:
                        at = time.strftime("%H:%M:%S",
                                           time.localtime(Path(lp).stat().st_mtime))
                    lines.append(f"本次日志：{Path(lp).name if lp else '无'} {('（写入 ' + at + '）') if at else ''}")
                except Exception:
                    pass
                summary = "\n".join(lines)
                self.ui(lambda: self.log(summary.replace("\n", " | "),
                                          "ok" if r.get("ok") else "warn"))
                self.ui(lambda: self.xemfg_status.configure(
                    text=f"XeMFG 自检 {r['level']}，明细已写 {out.name}",
                    fg=GREEN if r.get("ok") else GOLD))
                if interactive:
                    self.ui(lambda: self._notify(
                        "XeMFG 自检 " + r["level"], summary + f"\n\n已写入：{out}"))
            except Exception as e:
                msg = str(e)
                self.ui(lambda: self.log("XeMFG 自检失败：" + msg, "err"))
                if interactive:
                    self.ui(lambda: self._notify("XeMFG 自检失败", msg, bad=True))

        threading.Thread(target=work, name="xemfg-selfcheck", daemon=True).start()

    def _amd_fsr_dir(self) -> Path:
        ext = getattr(self, "_amd_fsr_external_dir", None)
        if ext:
            p = Path(ext)
            if p.is_dir():
                return p
        for p in (app_dir() / "bin" / "nvidia" / "fidelityfx",
                  self.root_dir / "bin" / "nvidia" / "fidelityfx",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "victory" / "amd-fidelityfx",
                  self.root_dir / "amd-fidelityfx"):
            if p.is_dir() and (p / "amd_fidelityfx_loader_dx12.dll").is_file():
                return p
        return app_dir() / "bin" / "nvidia" / "fidelityfx"

    def _amd_fsr_complete(self, p: Path | None = None) -> bool:
        use_cache = p is None
        if use_cache and self._fsr_complete_cache is not None:
            return bool(self._fsr_complete_cache)
        p = Path(p or self._amd_fsr_dir())
        ok = True
        for name, want in AMD_FSR_FILES.items():
            f = p / name
            if not f.is_file():
                ok = False
                break
            try:
                if sha256_file(f).lower() != want:
                    ok = False
                    break
            except Exception:
                ok = False
                break
        if use_cache:
            self._fsr_complete_cache = ok
        return ok

    def _component_script(self, kind: str) -> Path:
        name = "get-amd-fsr.ps1" if kind == "amd" else "get-nvidia-sdks.ps1"
        # 单文件 exe 的 assets 在 sys._MEIPASS 里，不在 exe 旁边；asset()
        # 会先查打包解压目录，再退回源码/便携目录。
        return asset("scripts/" + name)

    def _component_target(self, kind: str) -> Path:
        if kind == "amd":
            return app_dir() / "bin" / "nvidia" / "fidelityfx"
        return self.root_dir / "nvidia-sdk"

    def _component_missing_for_plan(self, plan: dict) -> list[str]:
        """自动档需要、但本机缺的组件。只读缓存/目录，不跑 nvidia-smi。"""
        gpu = ""
        try:
            hw = plan.get("hwcheck_raw") or plan.get("hardware") or {}
            rows = (hw.get("rows") or (self.cfg.get("hw_result") or {}).get("rows") or [])
            for row in rows:
                if row and str(row[0]) in ("显卡", "GPU", "图形卡"):
                    gpu = str(row[1] or "")
                    break
            if not gpu:
                gpu = str(hw.get("gpu") or hw.get("name") or "")
        except Exception:
            gpu = ""
        up = gpu.upper()
        missing = []
        is_nv = ("NVIDIA" in up or "RTX" in up or "GTX" in up
                 or bool(plan.get("dlss_hw_supported")))
        if is_nv:
            # 不能只数 DLL：8 个文件都在但 sl.interposer.dll 不是官方哈希时，
            # _dlss_available() 仍是 False；旧逻辑会因此既不提示也不补装。
            try:
                if not self._dlss_available(deep=False):
                    missing.append("nvidia")
            except Exception:
                missing.append("nvidia")
        need_amd = ("AMD" in up or "RADEON" in up
                    or str(plan.get("fsr") or "off") != "off"
                    or bool((plan.get("rtx_tune") or {}).get("fsr3_fg")))
        if need_amd:
            try:
                if not self._amd_fsr_complete():
                    missing.append("amd")
            except Exception:
                missing.append("amd")
        return missing

    def _show_component_prompt(self, kinds: list[str], on_done=None):
        """模态双选：自动下载 / 稍后手动下载，选完回调 on_done。

        以前这里 wait_window 阻塞主线程，而调用点是在 after
        回调里（自动识别完成）。wait_window 期间 Tk 仍在处理 after，一旦
        再次触发同一条流程就会嵌套出第二层弹窗，两层 grab 叠在一起后
        主窗彻底点不动，只能任务管理器。改成回调式，且同一时刻只允许一个。
        """
        labels = {
            "nvidia": "NVIDIA DLSS / Streamline 组件（8 个 DLL，按需约 35 MB，安装后约 70 MB）",
            "amd": "AMD FSR3 组件（2 个 DLL，约 30 MB）",
        }
        existing = getattr(self, "_comp_prompt_dlg", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.lift()
                    existing.focus_force()
                    return
            except Exception:
                pass
            self._comp_prompt_dlg = None
        names = "\n".join("· " + labels.get(k, k) for k in kinds)
        dlg = tk.Toplevel(self)
        self._comp_prompt_dlg = dlg
        dlg.title("检测到缺少画质组件")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.transient(self)
        body = tk.Frame(dlg, bg=BG, padx=22, pady=18)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="自动识别需要以下组件，但本机没有：",
                 bg=BG, fg=TXT, font=font(13, True), anchor="w").pack(fill="x")
        tk.Label(body, text=names, bg=BG, fg=TXT2, font=font(10),
                 justify="left", anchor="w").pack(fill="x", pady=(8, 10))
        tk.Label(body, text="自动下载只取需要的运行时 DLL（NVIDIA 按需约 35 MB），"
                            "用国内加速源，并逐个校验 SHA-256 和厂商签名；"
                            "也可以稍后自己在“画质与性能”页下载。",
                 bg=BG, fg=TXT3, font=font(9), justify="left",
                 wraplength=520, anchor="w").pack(fill="x", pady=(0, 14))
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x")
        state = {"done": False}

        def choose(value):
            if state["done"]:
                return
            state["done"] = True
            try:
                dlg.grab_release()
            except Exception:
                pass
            try:
                dlg.destroy()
            except Exception:
                pass
            self._comp_prompt_dlg = None
            if on_done:
                try:
                    self.after(0, lambda v=value: on_done(v))
                except Exception:
                    LOG.write("WARN", "组件弹窗回调投递失败：" + traceback.format_exc())

        RButton(row, "自动下载", lambda: choose("download"), width=120, height=36,
                style="primary", f=font(10, True)).pack(side="left")
        RButton(row, "稍后手动下载", lambda: choose("later"), width=140, height=36,
                style="secondary", f=font(10)).pack(side="left", padx=(10, 0))
        dlg.protocol("WM_DELETE_WINDOW", lambda: choose("later"))
        dlg.bind("<Escape>", lambda _e: choose("later"))
        # 以前只 transient/lift，没有按父窗居中；在 2K/150% 缩放下
        # 会贴到屏幕左上/偏上。先按内容算好尺寸，再按父窗中心摆位。
        try:
            center_dialog(dlg, self)
        except Exception:
            pass
        try:
            show_modal(dlg, self, topmost=True)
        except Exception:
            LOG.write("WARN", "组件弹窗 show_modal 失败：" + traceback.format_exc())

    def _prompt_missing_components(self, plan: dict, on_done=None):
        try:
            kinds = self._component_missing_for_plan(plan)
        except Exception as exc:
            LOG.write("WARN", f"检查自动档组件失败：{exc}")
            if on_done:
                on_done("none")
            return
        if not kinds:
            if on_done:
                on_done("none")
            return

        def decided(choice: str):
            if choice == "download":
                self._comp_queue = list(kinds)
                self.log("缺少画质组件，开始自动下载：" + "、".join(kinds), "info")
                self._start_next_queued_component()
            else:
                self.log("缺少画质组件，已选择稍后手动下载；可在“画质与性能”页点下载。",
                         "warn")
            if on_done:
                on_done(choice)

        try:
            self._show_component_prompt(kinds, decided)
        except Exception as exc:
            LOG.write("WARN", f"组件提示弹窗失败：{exc}")
            if on_done:
                on_done("none")

    def _start_next_queued_component(self):
        queue = getattr(self, "_comp_queue", None) or []
        if not queue:
            return
        kind = queue.pop(0)
        self._comp_queue = queue
        self._start_component_download(kind)

    def _start_component_download(self, kind: str):
        if getattr(self, "_comp_proc", None) is not None:
            messagebox.showinfo("正在下载", "上一个组件还在下载，等它结束再点。", parent=self)
            return
        target = self._component_target(kind)
        target.mkdir(parents=True, exist_ok=True)
        progress = self.root_dir / "logs" / f"{kind}-progress.json"
        try:
            progress.parent.mkdir(parents=True, exist_ok=True)
            if progress.is_file():
                progress.unlink()
        except Exception:
            pass
        if kind in ("nvidia", "amd"):
            # AMD 也改成进程内下载，和 NVIDIA 共用断点续传、系统代理
            # 回退与低速换线；不再启动 PowerShell 脚本。NVIDIA 仍然只认官方
            # ZIP 的 SHA-256 白名单。
            self._comp_kind = kind
            self._comp_progress = progress
            self._comp_target = target
            self.comp_pb.configure(value=0)
            if kind == "nvidia":
                self.comp_stage.configure(text="正在下载 NVIDIA Streamline（国内加速源）…")
                try:
                    self.dlss_pb.configure(maximum=100, value=0)
                    self.dlss_stage.configure(text="正在连接 NVIDIA 下载源…", fg=GOLD)
                    self.dlss_pb.pack(fill="x", pady=(8, 0), before=self.dlss_row)
                    self.dlss_stage.pack(fill="x", pady=(3, 0), before=self.dlss_row)
                except Exception:
                    pass
                self._comp_proc = _ThreadJob(
                    lambda: nvidia_sdk_install.install(
                        target, progress, source=self._nvidia_source_key(),
                        log=lambda m: LOG.write("INFO", str(m))))
                self.log("NVIDIA DLSS 组件下载已启动（进程内下载，不再执行 PowerShell 脚本）", "info")
            else:
                self.comp_stage.configure(text="正在下载 AMD FSR3（断点续传）…")
                try:
                    self.fsr_pb.configure(maximum=100, value=0)
                    self.fsr_dl_lbl.configure(text="正在连接 AMD FSR3 下载源…", fg=GOLD)
                    row = self.fsr_dl_btn.master
                    self.fsr_pb.pack(fill="x", pady=(8, 0), before=row)
                    self.fsr_dl_lbl.pack(fill="x", pady=(3, 0), before=row)
                except Exception:
                    pass
                self._comp_proc = _ThreadJob(
                    lambda: amd_fsr_install.install(
                        target, progress,
                        log=lambda m: LOG.write("INFO", str(m))))
                self.log("AMD FSR3 组件下载已启动（进程内下载，断点续传）", "info")
            self.after(250, self._poll_component_download)
            return
        script = self._component_script(kind)
        if not script.is_file():
            messagebox.showerror("缺少下载脚本", f"找不到 {script.name}，安装包不完整。",
                                 parent=self)
            return
        target = self._component_target(kind)
        target.mkdir(parents=True, exist_ok=True)
        progress = self.root_dir / "logs" / f"{kind}-progress.json"
        try:
            progress.parent.mkdir(parents=True, exist_ok=True)
            if progress.is_file():
                progress.unlink()
        except Exception:
            pass
        self._comp_kind = kind
        self._comp_progress = progress
        self._comp_target = target
        self.comp_pb.configure(value=0)
        self.comp_stage.configure(text=("正在启动 AMD FSR3 下载…" if kind == "amd"
                                        else "正在启动 NVIDIA DLSS 下载…"))
        try:
            if kind == "amd":
                self.fsr_pb.configure(maximum=100, value=0)
                self.fsr_dl_lbl.configure(text="正在连接 AMD FSR3 下载源…", fg=GOLD)
                row = self.fsr_dl_btn.master
                self.fsr_pb.pack(fill="x", pady=(8, 0), before=row)
                self.fsr_dl_lbl.pack(fill="x", pady=(3, 0), before=row)
        except Exception:
            pass
        cmd = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
               "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
               "-File", str(script), "-ProgressFile", str(progress),
               "-To", str(target)]
        if kind == "amd":
            cmd += ["-Tag", "v2.4.0"]
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            proc = subprocess.Popen(
                cmd, cwd=str(app_dir()), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=0x08000000, startupinfo=si)
        except Exception as exc:
            self.comp_stage.configure(text="下载启动失败：" + str(exc))
            self.log("组件下载启动失败：" + str(exc), "err")
            return
        self._comp_proc = proc
        self.log(("AMD FSR3" if kind == "amd" else "NVIDIA DLSS")
                 + " 组件下载已启动（隐藏窗口，进度写 JSON）", "info")
        self.after(250, self._poll_component_download)

    def _poll_component_download(self):
        kind = getattr(self, "_comp_kind", "")
        proc = getattr(self, "_comp_proc", None)
        if not kind or proc is None:
            return
        p = download_progress.read_progress(getattr(self, "_comp_progress", ""))
        if p:
            pct = download_progress.percent(p)
            text = download_progress.describe(p)
            try:
                self.comp_pb.configure(value=pct)
                self.comp_stage.configure(text=text)
            except Exception:
                pass
            try:
                if kind == "nvidia":
                    self.dlss_pb.configure(maximum=100, value=pct)
                    self.dlss_stage.configure(text=text, fg=GOLD)
                    if pct < 100:
                        self.dlss_hint.configure(
                            text="正在下载 NVIDIA Streamline；断点会保留，"
                                 "失败后可直接重试，不会从头再下。", fg=GOLD)
                elif kind == "amd":
                    self.fsr_pb.configure(maximum=100, value=pct)
                    self.fsr_dl_lbl.configure(text=text, fg=GOLD)
            except Exception:
                pass
        rc = proc.poll()
        if rc is None:
            self.after(300, self._poll_component_download)
            return
        self._comp_proc = None
        self._dlss_downloading = False
        target = Path(getattr(self, "_comp_target", self._component_target(kind)))
        if kind == "amd":
            ok = self._amd_fsr_complete(target)
            detail = "AMD FSR3 两个 DLL 已校验 SHA-256" if ok else "DLL 缺失或 SHA-256 不匹配"
        else:
            sdk = target / "Streamline" / "bin" / "x64"
            try:
                n = nvscan.count_in_dir(sdk)
            except Exception:
                n = 0
            ok = n >= len(NVIDIA_SDK_DLLS)
            detail = f"NVIDIA Streamline DLL {n}/{len(NVIDIA_SDK_DLLS)}"
        if rc == 0 and ok:
            self.comp_pb.configure(value=100)
            self.comp_stage.configure(text="完成：" + detail, fg=TXT3)
            # 组件刚变化，缓存必须让位于真实目录；否则页面还显示“缺少”。
            self._dlss_count_cache = None
            self._dlss_avail_cache = None
            self._fsr_complete_cache = None
            self._fsr_avail_cache = None
            try:
                if kind == "nvidia":
                    self.dlss_pb.configure(maximum=100, value=100)
                    self.dlss_stage.configure(text="完成：NVIDIA Streamline 8 个 DLL 已校验", fg=GREEN)
                elif kind == "amd":
                    self.fsr_pb.configure(maximum=100, value=100)
                    self.fsr_dl_lbl.configure(text="完成：AMD FSR3 两个 DLL 已校验", fg=GREEN)
            except Exception:
                pass
            self.log(f"{kind} 组件下载完成：{detail}", "ok")
            try:
                self._refresh_dlss_sdk_ui()
            except Exception:
                pass
            if kind == "amd" and hasattr(self, "fsr_matrix"):
                try:
                    self.fsr_matrix.configure(
                        text="FSR3 帧生成：AMD 两个 DLL 已就位（RTX 调优引擎在 play 时启用，固定 2×）",
                        fg=GREEN)
                except Exception:
                    pass
                self._refresh_fsr_download_ui()
        else:
            self.comp_stage.configure(text=f"下载失败（退出码 {rc}）：{detail}", fg=RED)
            try:
                if kind == "nvidia":
                    self.dlss_stage.configure(text=f"下载失败：{detail}", fg=RED)
                elif kind == "amd":
                    self.fsr_dl_lbl.configure(text=f"下载失败：{detail}", fg=RED)
            except Exception:
                pass
            self.log(f"{kind} 组件下载失败：rc={rc} {detail}", "err")
        self._comp_kind = ""
        if getattr(self, "_comp_queue", None):
            self.after(450, self._start_next_queued_component)

    def _refresh_fsr_download_ui(self, ok: bool | None = None):
        """组件已就位时把“下载”按钮改成已就绪。

        SHA-256 校验可能读 30 MB，一律放到后台线程；UI 只接收布尔结果。
        """
        try:
            if getattr(self, "_comp_kind", "") != "amd":
                self.fsr_pb.pack_forget()
                self.fsr_dl_lbl.pack_forget()
        except Exception:
            pass
        if ok is None:
            cached = getattr(self, "_fsr_complete_cache", None)
            if cached is not None:
                return self._apply_fsr_download_ui(bool(cached))
            try:
                self.fsr_dl_btn.label("正在校验 FSR3 组件…")
                self.fsr_dl_btn.set_enabled(False)
                self.fsr_dl_lbl.configure(text="后台校验 SHA-256，不阻塞页面…", fg=TXT3)
            except Exception:
                pass

            def work():
                try:
                    return bool(self._amd_fsr_complete())
                except Exception:
                    return False

            def runner():
                res = work()
                self.ui(lambda: self._refresh_fsr_download_ui(res))

            threading.Thread(target=runner, name="fsr-hash", daemon=True).start()
            return
        self._fsr_complete_cache = bool(ok)
        self._apply_fsr_download_ui(bool(ok))

    def _apply_fsr_download_ui(self, ok: bool):
        try:
            if ok:
                self.fsr_dl_btn.label("FSR3 组件已就绪")
                self.fsr_dl_btn.theme("secondary")
                self.fsr_dl_btn.set_enabled(True)
                self.fsr_dl_lbl.configure(
                    text="AMD 两个 DLL 已就位且 SHA-256 正确；在 RTX 调优卡勾选 FSR3 帧生成才会启用。",
                    fg=GREEN)
                try:
                    self.fsr_pb.configure(maximum=100, value=100)
                except Exception:
                    pass
            else:
                self.fsr_dl_btn.label("下载 AMD FSR3 组件（约 30 MB）")
                self.fsr_dl_btn.theme("secondary")
                self.fsr_dl_btn.set_enabled(True)
                self.fsr_dl_lbl.configure(
                    text="下载 amd_fidelityfx_loader_dx12.dll 与 framegeneration dx12.dll；"
                         "只下一次，SHA-256 校验。", fg=TXT3)
                try:
                    if getattr(self, "_comp_kind", "") != "amd":
                        self.fsr_pb.configure(maximum=100, value=0)
                except Exception:
                    pass
        except Exception:
            pass

    def _download_amd_fsr(self):
        if self._amd_fsr_complete():
            self.comp_pb.configure(value=100)
            self.comp_stage.configure(text="AMD FSR3 组件已存在且 SHA-256 正确")
            try:
                self.fsr_pb.configure(maximum=100, value=100)
                self.fsr_dl_lbl.configure(text="AMD FSR3 组件已存在且 SHA-256 正确", fg=GREEN)
            except Exception:
                pass
            self.log("AMD FSR3 组件已完整，无需重复下载。", "ok")
            return
        self._start_component_download("amd")

    def _excl_ctx(self) -> dict:
        try:
            layer = str(self._layer_meta().get("id") or self.cfg.get("layer") or NVIDIA_LAYER_ID)
        except Exception:
            layer = str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
        series = ""
        try:
            # 只读已缓存的 hw_result，不在页面构建/互斥归一化时同步跑 nvidia-smi。
            series = nvidia_fg.series_from_hw(self.cfg.get("hw_result"))
            if not series:
                series = str(getattr(self, "_nvidia_series_cache", "") or "")
        except Exception:
            pass
        return {"layer": layer, "hw_series": series,
                "dlss_hint": self._dlss_launch_recommendation()}

    def _excl_state(self) -> dict:
        st = {}
        for key, (var, _cb) in (getattr(self, "g_checks", {}) or {}).items():
            try:
                st[key] = bool(var.get())
            except Exception:
                st[key] = False
        try:
            st["dlss"] = self._dlss_rev.get(self.dlss_vars["dlss"].get(), "off")
            st["framegen"] = int(self._fg_rev.get(self.dlss_vars["framegen"].get(), 0))
            st["native_1440p"] = bool(self.dlss_vars["native_1440p"].get())
            st["dlssg_sm86"] = bool(self.dlss_vars["dlssg_sm86"].get())
        except Exception:
            st.setdefault("dlss", "off")
            st.setdefault("framegen", 0)
        try:
            st["render_scale"] = float(self.g_scale_var.get())
        except Exception:
            st["render_scale"] = 0.5
        try:
            st["external_mode"] = {"关闭": "off", "AMD AFMF 2（驱动级）": "afmf",
                                   "Lossless Scaling（LSFG）": "lsfg"}.get(
                str(self.fg_mode_var.get()), "off")
        except Exception:
            st["external_mode"] = "off"
        for k, n in (("preload", "rtx_preload_var"), ("warmup", "rtx_warm_var"),
                     ("fsr3_fg", "rtx_fsr3_var")):
            try:
                st[k] = bool(getattr(self, n).get())
            except Exception:
                st[k] = bool(normalize_rtx_tune(self.cfg.get("rtx_tune")).get(k))
        return st

    def _excl_apply_action(self, uncheck: list, set_values: dict):
        """把纯规则结果写回控件；不在这里写盘，避免递归。"""
        mapping = {
            "dlss": (self.dlss_vars.get("dlss") if hasattr(self, "dlss_vars") else None,
                     lambda v: (self._dlss_rev or {}).get(v, "关闭")),
            "framegen": (self.dlss_vars.get("framegen") if hasattr(self, "dlss_vars") else None,
                         lambda v: (self._fg_rev or {}).get(int(v), "关闭")),
            "native_1440p": (self.dlss_vars.get("native_1440p")
                             if hasattr(self, "dlss_vars") else None, bool),
            "dlssg_sm86": (self.dlss_vars.get("dlssg_sm86")
                           if hasattr(self, "dlss_vars") else None, bool),
            "preload": (getattr(self, "rtx_preload_var", None), bool),
            "warmup": (getattr(self, "rtx_warm_var", None), bool),
            "fsr3_fg": (getattr(self, "rtx_fsr3_var", None), bool),
            "external_mode": (getattr(self, "fg_mode_var", None), None),
        }
        for key in list(uncheck or []):
            if key in (getattr(self, "g_checks", {}) or {}):
                try:
                    self.g_checks[key][0].set(False)
                except Exception:
                    pass
            elif key == "render_scale":
                try:
                    self.g_scale_var.set(1.0)
                except Exception:
                    pass
            elif key in mapping and mapping[key][0] is not None:
                try:
                    if key == "external_mode":
                        mapping[key][0].set("关闭")
                    else:
                        mapping[key][0].set(False)
                    # 互斥取消的项也要落到配置，否则保存/重载会复活，
                    # 用户看到的就是"刚关掉又自己打开"。
                    if key == "native_1440p":
                        try:
                            self.g["native_1440p"] = False
                        except Exception:
                            pass
                        try:
                            self.cfg.setdefault("graphics", {})["native_1440p"] = False
                        except Exception:
                            pass
                    elif key == "external_mode":
                        try:
                            self.cfg.setdefault("external_fg", {})["mode"] = "off"
                        except Exception:
                            pass
                except Exception:
                    pass
        for key, val in dict(set_values or {}).items():
            if key == "render_scale":
                try:
                    self.g_scale_var.set(max(0.50, min(1.00, float(val))))
                    self.g_scale_lbl.configure(
                        text=f"{int(float(self.g_scale_var.get()) * 100)}%")
                    # 互斥把缩放归 1.00 时必须同时写回配置。
                    # 以前只改界面变量，保存/重载后配置里还是旧的 0.85，
                    # 下一轮互斥又按 0.85 判定"缩放<1.0" → 把刚打开的原生档取消，
                    # 日志里就出现"先归 1.00、又因缩放取消原生 1440p"自相矛盾。
                    try:
                        self.g["render_scale"] = float(self.g_scale_var.get())
                    except Exception:
                        pass
                    try:
                        self.cfg.setdefault("graphics", {})["render_scale"] = \
                            float(self.g_scale_var.get())
                    except Exception:
                        pass
                except Exception:
                    pass
                continue
            if key in (getattr(self, "g_checks", {}) or {}):
                try:
                    self.g_checks[key][0].set(bool(val))
                except Exception:
                    pass
                continue
            item = mapping.get(key)
            if item is None or item[0] is None:
                continue
            try:
                if key == "external_mode":
                    labels = {"off": "关闭", "afmf": "AMD AFMF 2（驱动级）",
                              "lsfg": "Lossless Scaling（LSFG）"}
                    item[0].set(labels.get(str(val), "关闭"))
                elif key == "dlss":
                    # _dlss_rev 是“界面标签 -> 配置值”，这里必须反向查标签。
                    rev = {str(v): k for k, v in (self._dlss_rev or {}).items()}
                    item[0].set(rev.get(str(val), "关闭"))
                elif key == "framegen":
                    rev = {str(v): k for k, v in (self._fg_rev or {}).items()}
                    item[0].set(rev.get(str(int(val)), "关闭"))
                else:
                    item[0].set(bool(val))
            except Exception:
                pass
        # 预载置灰：勾了预载就把预热勾上并禁用，取消预载恢复可编辑。
        try:
            if hasattr(self, "rtx_warm_var") and hasattr(self, "rtx_warm_cb"):
                preload_on = bool(self.rtx_preload_var.get())
                if preload_on and not bool(self.rtx_warm_var.get()):
                    self.rtx_warm_var.set(True)
                self.rtx_warm_cb.configure(state=("disabled" if preload_on else "normal"))
        except Exception:
            pass

    def _apply_exclusivity(self, changed_key: str = "", initial: bool = False) -> str:
        """统一互斥入口：resolve 改单项，normalize 处理旧配置/批量加载。"""
        if getattr(self, "_exclusive_applying", False):
            return ""
        self._exclusive_applying = True
        hint = ""
        try:
            st = self._excl_state()
            ctx = self._excl_ctx()
            if changed_key:
                res = exclusivity.resolve(changed_key, st, ctx)
                self._excl_apply_action(res.get("uncheck") or [], res.get("set") or {})
                hint = str(res.get("hint") or "")
            elif initial:
                res = exclusivity.normalize(st, ctx)
                self._excl_apply_action(res.get("uncheck") or [], res.get("set") or {})
                hint = "；".join(res.get("hints") or [])
            else:
                hint = ""
            if hint:
                for name in ("g_audit_lbl", "rtx_status", "dlss_hint"):
                    lbl = getattr(self, name, None)
                    if lbl is not None:
                        try:
                            lbl.configure(text=hint, fg=GOLD)
                            break
                        except Exception:
                            continue
                self.log("互斥联动：" + hint, "warn")
        except Exception:
            LOG.write("WARN", "互斥联动失败：" + traceback.format_exc())
        finally:
            self._exclusive_applying = False
        return hint

    def _diag_log_dirs(self) -> list[Path]:
        out: list[Path] = []
        for raw in (self.cfg.get("game_dir"), self.data_root,
                    app_dir(), os.environ.get("LOCALAPPDATA", "")):
            try:
                if raw:
                    out.append(Path(str(raw)))
            except Exception:
                continue
        try:
            out.append(Path(str(self.cfg.get("game_dir") or "")) / "logs")
        except Exception:
            pass
        return out

    def _diag_log_meta(self, log) -> dict:
        try:
            p = Path(str(log))
            try:
                p = p.resolve()
            except Exception:
                pass
            mtime = float(p.stat().st_mtime)
            return {"path": str(p), "mtime": mtime}
        except Exception:
            return {"path": str(log or ""), "mtime": 0.0}

    def _diag_cleared(self, log) -> bool:
        saved = self.cfg.get("play_diag_cleared")
        if not isinstance(saved, dict):
            return False
        meta = self._diag_log_meta(log)
        try:
            return (str(saved.get("path") or "") == meta["path"]
                    and abs(float(saved.get("mtime") or 0) - meta["mtime"]) < 1.0)
        except Exception:
            return False

    def _show_cleared_diag(self, log=""):
        self._play_diag_busy = False
        self._play_diag = None
        try:
            name = Path(str(log or "")).name
            self.play_diag_lbl.configure(
                text=("已清除上次运行诊断；不会删除日志文件。"
                      + (f"\n日志：{name}" if name else "")
                      + "\n下次游戏产生新日志后会重新读取。"),
                fg=TXT3)
            self.play_diag_apply_btn.configure(state="disabled")
        except Exception:
            pass

    def _clear_play_diag(self):
        payload = getattr(self, "_play_diag", None) or {}
        path = str(payload.get("path") or "")
        if not path:
            try:
                messagebox.showinfo("清除记录", "当前没有可清除的诊断记录。", parent=self)
            except Exception:
                pass
            return
        mark = self._diag_log_meta(path)
        self.cfg["play_diag_cleared"] = dict(mark, at=time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            self.save_cfg(quiet=True)
        except Exception:
            pass
        self._show_cleared_diag(path)
        self.log("已清除上次运行诊断；日志文件保留不变，新日志会重新读取。", "ok")

    def _refresh_play_diag(self):
        if getattr(self, "_play_diag_busy", False):
            return
        self._play_diag_busy = True
        try:
            self.play_diag_lbl.configure(text="正在读取最近一次 play 日志…", fg=TXT3)
            self.play_diag_apply_btn.configure(state="disabled")
        except Exception:
            pass

        def work():
            try:
                log = play_log_diag.find_latest_log(self._diag_log_dirs())
                if not log:
                    self.ui(lambda: self._finish_play_diag(None, "没有找到 play 日志；"
                                                          "先启动一次游戏再回来看。"))
                    return
                if self._diag_cleared(log):
                    self.ui(lambda p=str(log): self._show_cleared_diag(p))
                    return
                info = play_log_diag.parse_log(log)
                layer = str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
                diag = play_log_diag.diagnose(info, hw=self.cfg.get("hw_result"),
                                              layer_id=layer)
                self.ui(lambda: self._finish_play_diag(
                    {"info": info, "diag": diag, "path": str(log)}, ""))
            except Exception as exc:
                msg = str(exc) or "日志诊断失败"
                self.ui(lambda: self._finish_play_diag(None, msg))

        threading.Thread(target=work, name="play-diag", daemon=True).start()

    def _diag_fps_color(self, info, severity=""):
        """上次运行诊断按实测帧率着色：≥15 绿、10–14 橙、<10 红。

        设备丢失/显存超预算不是“低帧”，即使日志里还残留 60 fps 的
        目标帧率，也必须标红，不能让用户在闪退后看到绿色。
        """
        try:
            if str(severity) == "critical":
                return RED
            if str(severity) == "unknown":
                return TXT3
            if (info or {}).get("device_removed") or (info or {}).get("vram_over_budget"):
                return RED
            fps = float((info or {}).get("fps") or 0)
        except Exception:
            fps = 0.0
        if fps >= 15:
            return GREEN
        if fps >= 10:
            return GOLD
        if fps > 0:
            return RED
        return RED if str(severity) == "critical" else (
            GOLD if str(severity) == "warn" else GREEN)

    def _finish_play_diag(self, payload, error: str):
        self._play_diag_busy = False
        if error:
            try:
                self.play_diag_lbl.configure(text="诊断不可用：" + error, fg=TXT3)
                self.play_diag_apply_btn.configure(state="disabled")
            except Exception:
                pass
            return
        if not payload:
            return
        self._play_diag = payload
        diag = payload.get("diag") or {}
        text = play_log_diag.summary_text(diag)
        sev = str(diag.get("severity") or "ok")
        path_name = Path(payload.get("path") or "").name.lower()
        if sev == "unknown" and not any(k in path_name for k in ("play", "crash")):
            text = "诊断不可用：只找到启动器/工具日志，先启动一次游戏再回来看。"
        color = self._diag_fps_color(payload.get("info") or {}, sev)
        try:
            self.play_diag_lbl.configure(
                text=text + f"\n日志：{Path(payload.get('path') or '').name}", fg=color)
            self.play_diag_apply_btn.configure(
                state=("normal" if diag.get("safe_plan") else "disabled"))
        except Exception:
            pass
        if sev == "critical":
            self.log("上次运行诊断严重：" + "；".join(diag.get("reasons") or []), "err")

    def _show_safe_reason(self):
        payload = getattr(self, "_play_diag", None) or {}
        diag = payload.get("diag") or {}
        if not diag:
            messagebox.showinfo("上次运行诊断", "还没有读到 play 日志。", parent=self)
            return
        lines = [play_log_diag.summary_text(diag)]
        if diag.get("evidence"):
            lines.append("\n证据：\n" + "\n".join("· " + str(x) for x in diag["evidence"]))
        lines.append("\n只读诊断，没有修改任何配置。")
        messagebox.showinfo("上次运行诊断", "\n".join(lines), parent=self)

    def _apply_safe_from_log(self):
        payload = getattr(self, "_play_diag", None) or {}
        diag = payload.get("diag") or {}
        plan = diag.get("safe_plan")
        if not plan:
            messagebox.showinfo("应用安全档", "上次日志没有达到需要降档的程度。",
                                parent=self)
            return
        diag_text = play_log_diag.summary_text(diag).split("\n建议安全档：", 1)[0]
        safe_console = str(plan.get("console") or "series-s")
        if safe_console not in ("series-x", "series-s"):
            safe_console = "series-s"
        safe_output = str(plan.get("output") or "1920x1080")
        safe_room = int(plan.get("texture_room") or 70)
        safe_budget = int(plan.get("texture_budget_mb") or 3072)
        safe_scale = float(plan.get("render_scale") or 0.67)
        is_nvidia = False
        try:
            is_nvidia = (str(self._launch_gpu_facts().get("vendor")
                            or "").upper() == "NVIDIA")
        except Exception:
            pass
        # 安全档也必须保留 NVIDIA 精简 list。旧版这里写死
        # skin_fix=True，最终下发 THIN=0，反而把 list 提交线程关掉；
        # 4GB 机器本来帧率就紧，不能再自己降一档。
        safe_thin = 1 if (is_nvidia or int(plan.get("thin") or 0) == 1) else 0
        safe_low_memory = bool(plan.get("low_memory",
                                        safe_budget <= 4096 or safe_room <= 65))
        detail = (diag_text +
                  f"\n\n安全档会改为：{safe_console} / {safe_output} / "
                  f"纹理 {safe_room}% / 预算 {safe_budget} MB / "
                  f"缩放 {int(safe_scale * 100)}% / 帧生成关闭 / THIN={safe_thin}。\n"
                  "NVIDIA 卡会保留 DLSS 性能档，不会把 DLSS 一起关掉。\n"
                  "只改本启动器配置，不改游戏存档和键位；下次启动生效。")
        if safe_console == "series-s" and self._looks_series_x_package(
                self.cfg.get("game_dir") or ""):
            detail += ("\nGTA6 Xbox 包在 4GB 级显存上按 Series S 预算启动，"
                       "优先保证加载阶段不再设备丢失。")
        if not messagebox.askyesno("应用安全档", detail, parent=self):
            return
        safe_dlss = "off"
        try:
            if is_nvidia:
                safe_dlss = self._dlss_launch_recommendation()
                if safe_dlss not in ("quality", "balanced", "performance"):
                    safe_dlss = "performance"
        except Exception:
            safe_dlss = "performance"
        g = normalize_graphics(self.cfg.get("graphics"))
        g.update({
            "output": safe_output,
            "native_1440p": False,
            "dlss": safe_dlss,
            "framegen": 0,
            "render_scale": safe_scale,
            "skin_fix": not bool(safe_thin),
        })
        tune = normalize_rtx_tune(self.cfg.get("rtx_tune"))
        tune.update({
            "texture_room": safe_room,
            "texture_budget_mb": safe_budget,
            "low_memory": safe_low_memory,
            "fsr3_fg": False,
            "fg_mode": "off",
        })
        ext = fg.normalize_external(self.cfg.get("external_fg"))
        ext["mode"] = "off"
        self._apply_auto_plan({
            "graphics": g, "rtx_tune": tune, "external_fg": ext,
            "console": safe_console, "rtx_compat": False, "fsr": "off",
            "fg_mode": "off", "framegen": 0,
        })
        self.log(f"已应用上次日志的安全档：{safe_console} / {safe_output} / "
                 f"纹理 {safe_room}% / {safe_budget} MB / "
                 f"缩放 {int(safe_scale * 100)}% / THIN={safe_thin}。", "ok")

    def _apply_exe_compat_plan(self, game=None) -> None:
        """移植层拒绝被改过的 exe 时，按游戏报错改走 1080p class。

        游戏原文：1440p output and DLSS need the unchanged file: restore it,
        or choose the 1080p class or DLSS off。补 D3D12Core 不会改变 exe
        校验，所以一键修复必须同时把控制台/输出/DLSS 切到它允许的组合：
        series-s + 1920x1080（引擎映射为 --res 1080to1440）+ DLSS off。
        """
        g = normalize_graphics(self.cfg.get("graphics"))
        g.update({
            "output": "1920x1080",
            "window_max": "1920x1080",
            "native_1440p": False,
            "dlss": "off",
            "framegen": 0,
            # 兼容层打开时 _video_collect 会把 framegen 自动抬回 2×；
            # 这里必须一并关掉，否则“DLSS off / 帧生成关闭”落不了盘。
            "dlssg_sm86": False,
        })
        self.g = dict(g)
        self.cfg["graphics"] = g
        self.cfg["console"] = "series-s"
        # 用户手动选过的主机档必须冻结，否则 GTA6 Xbox 包识别会把
        # series-s 又抬回 series-x，下次启动继续撞同一个 exe 校验。
        self.cfg["console_auto"] = False
        self.cfg["rtx_compat"] = False
        self.cfg["fsr"] = "off"
        self.cfg["fg_mode"] = "off"
        self.cfg["dlss_user_pick"] = 1
        self.cfg["dlss_auto_pick"] = 0
        try:
            self.var_console.set("series-s")
            self.g_vars["output"].set("1920x1080")
            self.g_vars["window_max"].set("1920x1080")
            self.dlss_vars["dlss"].set("关闭")
            self.dlss_vars["framegen"].set("关闭")
            self.dlss_vars["native_1440p"].set(False)
            self.dlss_vars["dlssg_sm86"].set(False)
            self.rtx_compat_var.set(False)
        except Exception:
            pass
        try:
            self.save_cfg(quiet=True)
        except Exception:
            LOG.write("WARN", "写 exe 兼容档失败：" + traceback.format_exc())
        self.log("已切到 exe 兼容档：series-s / 1920x1080（1080to1440）/ "
                 "DLSS off / 帧生成关闭。移植层拒绝的是被改过的 "
                 "game_scarlett_master.exe，补 DLL 不会改变校验；这是游戏"
                 "报错里明确允许的 1080p class。", "warn")

    def _probe_hw_once(self, game_dir, force: bool = False) -> dict:
        """本进程共用同一次硬件探测，不因切页/连点重复跑 PowerShell。

        缓存键带 game_dir + 游戏 exe 的 mtime；换游戏或换 exe 才重新探测。
        force=True 只留给用户显式“重新检测”，不能从页面刷新路径传进来。
        """
        base = str(game_dir or "")
        exe_mtime = 0.0
        try:
            if base:
                exe = Path(base) / GAME_EXE_NAME
                if exe.is_file():
                    exe_mtime = exe.stat().st_mtime
        except Exception:
            exe_mtime = 0.0
        key = f"{base}|{exe_mtime:.3f}"
        with self._hw_probe_lock:
            cached = getattr(self, "_hw_probe_cache", None)
            if (not force and cached and cached.get("key") == key
                    and isinstance(cached.get("hw"), dict)):
                return cached["hw"]
            hw = hwcheck.check(game_dir, fresh=True)
            self._hw_probe_cache = {"key": key, "hw": hw,
                                    "at": time.time()}
            return hw

    def _warm_hw_probe_once(self):
        """启动器打开时后台预热硬件探测；失败不影响首屏。"""
        try:
            if getattr(self, "_hw_probe_cache", None):
                return
            game_dir = Path(str(self.cfg.get("game_dir") or "").strip())
            base = game_dir if game_dir.is_dir() else None
            threading.Thread(target=lambda: self._probe_hw_once(base),
                             name="hw-warm", daemon=True).start()
        except Exception as exc:
            LOG.write("WARN", f"硬件预热探测失败：{exc}")


    def _last_log_for_plan(self) -> dict:
        payload = getattr(self, "_play_diag", None) or {}
        diag = payload.get("diag") or {}
        if diag:
            return diag
        try:
            log = play_log_diag.find_latest_log(self._diag_log_dirs())
            if not log or self._diag_cleared(log):
                return {}
            info = play_log_diag.parse_log(log)
            return play_log_diag.diagnose(
                info, hw=self.cfg.get("hw_result"),
                layer_id=str(self.cfg.get("layer") or NVIDIA_LAYER_ID))
        except Exception:
            return {}

    def _auto_detect_profile(self, apply: bool = True, profile: str = "auto"):
        """V1.9.18：读真实硬件并生成可解释的自动档；不静默改存档/键位。"""
        if apply and str(profile or "") == "performance":
            if not messagebox.askyesno(
                    "性能模式",
                    "会把画质压到最低、720P 上限，并强制开启预载+预热；\n"
                    "首次预载可能多花几分钟，但帧率优先。\n\n"
                    "已装的 NVIDIA/FSR 组件不会删除或重下。继续吗？",
                    parent=self):
                return
        if getattr(self, "_auto_profile_busy", False):
            return
        self._auto_profile_busy = True
        try:
            self.auto_hw_btn.configure(state="disabled")
            self.auto_hw_lbl.pack(fill="x", pady=(2, 4))
            self.auto_hw_lbl.configure(text="正在读取显卡、显存、内存、CPU…", fg=TXT3)
        except Exception:
            pass

        def work():
            try:
                game_dir = Path(str(self.cfg.get("game_dir") or "").strip())
                base = game_dir if game_dir.is_dir() else None
                hw = self._probe_hw_once(base)
                rows = hw.get("rows") or []
                # 只检测不修改：这里不写 self.cfg / config.json / F1。
                # 只有 apply=True 的 _apply_auto_plan 才落盘。
                best = hw.get("gpu_best") if isinstance(hw.get("gpu_best"), dict) else {}
                display = {
                    "width": int(best.get("width") or 0),
                    "height": int(best.get("height") or 0),
                    "refresh": int(best.get("refresh") or 0),
                }
                ext0 = self.cfg.get("external_fg") if isinstance(
                    self.cfg.get("external_fg"), dict) else {}
                lsfg = hardware_autoconfig.find_lsfg(
                    explicit=str((ext0 or {}).get("lossless_dir") or ""))
                hw_data = hardware_autoconfig.parse_hw_rows(
                    rows, gpu_best=best, display=display)
                hw_data["gpu_probe"] = hw.get("gpu_probe") or {}
                hw_data["gpu_best"] = best
                # 不再在每次自动识别时 _staged_scan_dlss / 全盘找 FSR：
                # 组件已经在的机器只读缓存；缺组件由用户点下载或“重新检查”。
                dlss_ok = self._dlss_available(deep=False)
                fsr_ok = self._fsr_available(deep=False)
                plan = hardware_autoconfig.build_plan(
                    hw_data, lsfg_exe=lsfg,
                    display_refresh=display.get("refresh") or 60,
                    dlss_available=dlss_ok,
                    fsr_available=fsr_ok,
                    last_log=self._last_log_for_plan(), display=display,
                    series_x_package=bool(base and self._looks_series_x_package(base)),
                    profile=profile)
                plan["hwcheck_raw"] = hw
                plan["profile"] = str(profile or "auto")
                plan["dlss_hw_supported"] = bool(
                    hardware_autoconfig.rtx_supports_dlss(hw_data))
                self.ui(lambda p=plan, a=apply: self._finish_auto_profile(p, a, ""))
            except Exception as exc:
                msg = str(exc) or "硬件检测失败"
                self.ui(lambda m=msg, a=apply: self._finish_auto_profile({}, a, m))

        threading.Thread(target=work, name="auto-hw", daemon=True).start()

    def _auto_detect_profile_only(self):
        self._auto_detect_profile(apply=False)

    def _finish_auto_profile(self, plan: dict, apply: bool, error: str):
        try:
            self.auto_hw_btn.configure(state="normal")
        except Exception:
            pass
        self._auto_profile_busy = False
        if error:
            try:
                self.auto_hw_lbl.pack(fill="x", pady=(2, 4))
                self.auto_hw_lbl.configure(text="识别失败：" + error, fg=RED)
            except Exception:
                pass
            self.log("自动识别电脑配置失败：" + error, "err")
            messagebox.showerror("自动识别失败", error, parent=self)
            return
        text = hardware_autoconfig.summary_text(plan)
        try:
            self.auto_hw_lbl.pack(fill="x", pady=(2, 4))
            self.auto_hw_lbl.configure(text=text, fg=GREEN if apply else TXT2)
        except Exception:
            pass
        self.log(("已应用自动配置：\n" if apply else "硬件检测结果：\n") + text,
                 "ok" if apply else "info")
        if apply:
            # 先把推荐档落盘，再异步提示缺组件。提示窗不再
            # wait_window 阻塞主线程，避免嵌套弹窗叠 grab 造成界面卡死。
            self._apply_auto_plan(plan)
            try:
                self._prompt_missing_components(plan)
            except Exception as exc:
                LOG.write("WARN", f"自动档组件提示失败：{exc}")
        else:
            messagebox.showinfo("电脑配置识别结果", text, parent=self)

    def _apply_auto_plan(self, plan: dict):
        """把自动档同步到控件、config.json 和 F1 设置，避免只改了显示。"""
        g = normalize_graphics(plan.get("graphics") or {})
        tune = normalize_rtx_tune(plan.get("rtx_tune") or {})
        # 用户明确要求：性能模式必须同时打开“预载着色器 + 预热着色器”。
        # 自动档/旧配置可能把 preload 带回 False，这里以性能模式为准。
        if str(plan.get("profile") or "").lower() == "performance":
            tune["preload"] = True
            tune["warmup"] = True
            self.cfg["last_profile"] = "performance"
        # NVIDIA 分支固定精简 list（THIN=1）。旧自动档把 base_graphics 的
        # skin_fix=True 原样带下来，最终环境里就是 THIN=0；这里做最后一道
        # 互斥，避免自动识别/旧配置把已经修好的性能项又改回去。
        try:
            _vendor = str((plan.get("hardware") or {}).get("vendor")
                          or self._launch_gpu_facts().get("vendor") or "").upper()
        except Exception:
            _vendor = ""
        if _vendor == "NVIDIA":
            g["skin_fix"] = False
        ext = fg.normalize_external(plan.get("external_fg") or {})
        # LSFG/AFMF 只能由用户手动选；自动档本身永远不会把它们点亮。
        # 但用户已经手动选过时，自动识别不能反过来把用户的选择抹成关闭。
        manual_ext = fg.normalize_external(self.cfg.get("external_fg"))
        if (self.cfg.get("fg_user_pick")
                and str(manual_ext.get("mode") or "off") in ("lsfg", "afmf")):
            ext = manual_ext
        else:
            self.cfg["fg_user_pick"] = 0
        # 只有用户点“自动识别并应用”才会走到这里；把本次同一份探测结果
        # 一起落盘，保证“推荐/启动/配置体检”看到的是同一张卡。
        hw_raw = plan.get("hwcheck_raw") or plan.get("hardware")
        if isinstance(hw_raw, dict) and hw_raw:
            self.cfg["hw_result"] = hw_raw
        self.g = g
        self.cfg["graphics"] = dict(g)
        # 自动档的 DLSS 是“按配置算出来的”，不是用户手选，也不是旧版
        # 默认值。单独打标记，避免下次启动被 __init__ 的 quality 迁移覆盖。
        self.cfg["dlss_auto_pick"] = 1
        self.cfg["dlss_user_pick"] = 0
        self.cfg["dlss_auto_profile"] = dict(plan.get("dlss_profile") or {})
        self.cfg["rtx_tune"] = dict(tune)
        self.cfg["external_fg"] = dict(ext)
        self.cfg["console"] = str(plan.get("console") or "series-s")
        self.cfg["rtx_compat"] = bool(plan.get("rtx_compat"))
        self.cfg["fsr"] = str(plan.get("fsr") or "off")
        try:
            self.cfg.pop("rtx_compat_migrated", None)
        except Exception:
            pass

        # 先同步可见控件，再走原有 _video_save，避免旧控件值把自动档覆盖回去。
        try:
            self.var_console.set(self.cfg["console"])
        except Exception:
            pass
        for key, var in (getattr(self, "g_vars", {}) or {}).items():
            try:
                if key == "fps":
                    var.set("不限制" if int(g.get("fps") or 0) == 0 else str(g.get("fps")))
                elif key == "window_max":
                    var.set("不限制" if g.get("window_max") == "none"
                            else str(g.get("window_max")))
                else:
                    var.set(str(g.get(key)))
            except Exception:
                pass
        try:
            self.auto_hw_lbl.configure(fg=GREEN)
        except Exception:
            pass
        try:
            new_scale = float(g.get("render_scale", 0.51))
            self.g_scale_var.set(new_scale)
            self._scale_last = new_scale
            self._sync_scale_label()
        except Exception:
            pass
        for key, (var, _cb) in (getattr(self, "g_checks", {}) or {}).items():
            try:
                var.set(bool(g.get(key)))
            except Exception:
                pass
        try:
            self.dlss_vars["dlss"].set(
                (self._dlss_rev and {v: k for k, v in self._dlss_rev.items()} or {})
                .get(str(g.get("dlss") or "off"), "关闭"))
            self.dlss_vars["framegen"].set(
                (self._fg_rev and {v: k for k, v in self._fg_rev.items()} or {})
                .get(int(g.get("framegen") or 0), "关闭"))
            self.dlss_vars["native_1440p"].set(bool(g.get("native_1440p")))
            self.dlss_vars["dlssg_sm86"].set(bool(g.get("dlssg_sm86")))
        except Exception:
            pass
        try:
            self.rtx_compat_var.set(bool(plan.get("rtx_compat")))
            self.rtx_low_var.set(bool(tune.get("low_memory")))
            room = int(tune.get("texture_room") or 0)
            label = next((k for k, v in self._rtx_room_rev.items() if v == room),
                         "自动（普通 86 / 帧生成 80）")
            self.rtx_room_var.set(label)
            self.rtx_warm_var.set(bool(tune.get("warmup")))
            self.rtx_preload_var.set(bool(tune.get("preload")))
            self.rtx_fsr3_var.set(bool(tune.get("fsr3_fg")))
        except Exception:
            pass
        try:
            labels = {"off": "关闭", "afmf": "AMD AFMF 2（驱动级）",
                      "lsfg": "Lossless Scaling（LSFG）"}
            self.fg_mode_var.set(labels.get(ext.get("mode"), "关闭"))
            self.fg_mult_var.set(f"{int(ext.get('multiplier') or 2)}×")
            self.fg_border_var.set(bool(ext.get("borderless", True)))
            self.fg_hotkey_var.set(bool(ext.get("auto_hotkey", False)))
        except Exception:
            pass
        try:
            self.fsr_var.set({"off": "关闭", "quality": "质量", "balanced": "平衡",
                              "performance": "性能"}.get(str(plan.get("fsr") or "off"), "关闭"))
        except Exception:
            pass
        try:
            self.nvidia_perf_var.set(False)
        except Exception:
            pass
        self._video_save()
        try:
            mode = str(plan.get("fg_mode") or "off")
            mult = int(plan.get("framegen") or 0)
            core.write_f1_settings(
                self.data_root,
                core.f1_env_for_mode(mode, mult,
                                     "1440" if g.get("output") == "2560x1440" else "1080"))
        except Exception as exc:
            LOG.write("WARN", f"自动配置写 F1 失败：{exc}")
        try:
            self._rtx_sync_ui()
        except Exception:
            pass
        try:
            prio = str((plan or {}).get("fg_priority") or "")
        except Exception:
            prio = ""
        tip = {
            "fsr3>lsfg": "插帧走 FSR3；LSFG 不参与自动兜底，需要时手动选。",
            "fsr3": "插帧走 FSR3；LSFG 不参与自动兜底，需要时手动选。",
            "lsfg": "插帧走 LSFG 2×（你手动选择的外部插帧）。",
            "dlss": "插帧走官方 DLSS Frame Generation。",
            "mfg": "插帧走官方多帧生成。",
        }.get(prio, "插帧按检测结果设置。")
        self.log("自动配置已保存；下次启动生效。" + tip, "ok")

    def _video_changed(self, key: str):
        self._video_changed_key = str(key or "")
        # 只有用户亲手动过 DLSS 下拉，才承认这次选择；否则下次
        # 启动仍按 off 处理，避免旧 config 里的 performance/balanced 复活。
        if str(key or "") == "dlss":
            self.cfg["dlss_user_pick"] = 1
            self.cfg["dlss_auto_pick"] = 0
        if str(key or "") == "fps":
            self.cfg["fps_user_pick"] = 1
        self._video_save()

    def _video_upscale_changed(self):
        """切换“1080P 渲染 → 2560×1440”：同步分辨率/缩放/原生 1440p 互斥项。"""
        try:
            val = self._upscale_rev.get(self.g_vars["upscale"].get(), "off")
        except Exception:
            val = "off"
        self.g["upscale"] = val
        if val == "render1080p":
            try:
                self.g_vars["output"].set("2560x1440")
                self.g_scale_var.set(0.75)
                self.g_scale_lbl.configure(text="75%")
                self.dlss_vars["native_1440p"].set(False)
            except Exception:
                pass
            self.g_hint.configure(
                text="1080P 渲染 → 2560×1440：内部 1920×1080，输出 2560×1440；"
                     "已自动关闭原生 1440p，避免两套放大链叠加。", fg=ACCENT)
        else:
            self.g_hint.configure(
                text="跟随输出分辨率：渲染比例由上面的滑块决定。", fg=TXT3)
        self._video_save()

    def _video_collect(self) -> dict:
        raw = dict(self.g)
        raw["output"] = self.g_vars["output"].get()
        try:
            raw["upscale"] = self._upscale_rev.get(
                self.g_vars["upscale"].get(), "off")
        except Exception:
            raw["upscale"] = str(self.g.get("upscale") or "off")
        wm = self.g_vars["window_max"].get()
        raw["window_max"] = "none" if wm == "不限制" else wm
        fv = self.g_vars["fps"].get()
        raw["fps"] = 0 if fv == "不限制" else int(fv)
        try:
            raw["render_scale"] = round(float(self.g_scale_var.get()), 2)
        except Exception:
            raw["render_scale"] = 0.5
        for k, (var, _cb) in self.g_checks.items():
            raw[k] = bool(var.get())
        try:
            raw["dlss"] = self._dlss_rev.get(self.dlss_vars["dlss"].get(), "off")
            raw["framegen"] = int(self._fg_rev.get(self.dlss_vars["framegen"].get(), 0))
            raw["native_1440p"] = bool(self.dlss_vars["native_1440p"].get())
            raw["dlssg_sm86"] = bool(self.dlss_vars["dlssg_sm86"].get())
            # 勾了兼容层但帧生成还是“关闭”等于没开；默认抬到 2×。
            if raw.get("dlssg_sm86") and int(raw.get("framegen") or 0) == 0:
                raw["framegen"] = 2
                try:
                    self.dlss_vars["framegen"].set("2×")
                except Exception:
                    pass
        except Exception:
            pass
        return normalize_graphics(raw)

    def _video_save(self, skip_apply: bool = False):
        key = str(getattr(self, "_video_changed_key", "") or "")
        self._video_changed_key = ""
        if not skip_apply:
            self._apply_exclusivity(key, initial=False)
        g = self._video_collect()
        self.g = g
        self.cfg["graphics"] = g
        lower_ready = bool(getattr(self, "_video_lower_built", False))
        if lower_ready:
            try:
                self.cfg["rtx_tune"] = self._rtx_collect()
            except Exception:
                pass
        self.cfg["console"] = str(self.var_console.get() or "series-s")
        if lower_ready:
            try:
                self.cfg["fsr"] = self._fsr_rev.get(self.fsr_var.get(), "off")
            except Exception:
                self.cfg["fsr"] = "off"
            try:
                self.cfg["external_fg"] = self._fg_collect()
            except Exception:
                pass
        self.save_cfg()
        self._video_sync_ui()
        if lower_ready:
            self._rtx_sync_ui()

    def _audit_graphics(self):
        """画质/性能组合底层体检：只读配置，套用安全值前不写盘。"""
        try:
            g = self._video_collect()
            ext = self._fg_collect()
            cfg = {
                "console": str(self.var_console.get() or "series-s"),
                "nvidia_perf_relay": bool(self.cfg.get("nvidia_perf_relay")),
                "layer": str(self.cfg.get("layer") or ""),
                "hw_result": self.cfg.get("hw_result"),
                "rtx_tune": self._rtx_collect(),
                "dlss_hint": self._dlss_launch_recommendation(),
            }
            try:
                cap = nvidia_fg.capability(self.root_dir, self.cfg.get("hw_result"))
            except Exception:
                cap = {}
            res = graphics_guard.audit(
                g, ext, cfg, cap,
                sdk_ok=(self._nvidia_sdk_count() >= len(NVIDIA_SDK_DLLS)))
            self._g_audit_result = res
            counts = res.get("counts") or {}
            txt = (f"体检完成：{counts.get('error', 0)} 个错误、"
                   f"{counts.get('warn', 0)} 个警告、{counts.get('info', 0)} 条提示")
            try:
                self.g_audit_lbl.configure(text=txt,
                                           fg=(RED if counts.get("error") else
                                               (GOLD if counts.get("warn") else GREEN)))
            except Exception:
                pass
            self.log(txt + ("；点“查看/修复”可套用安全值。" if res.get("issues") else "。"),
                     "err" if counts.get("error") else ("warn" if counts.get("warn") else "ok"))
            if res.get("issues"):
                self._show_graphics_audit(res, g, ext, cfg)
        except Exception:
            LOG.write("ERR", traceback.format_exc())
            self.log("画质设置体检失败，详见日志。", "err")

    def _show_graphics_audit(self, res, g, ext, cfg):
        dlg = tk.Toplevel(self)
        dlg.title("画质 / 性能设置冲突体检")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        center_dialog(dlg, self, 760, 560)
        counts = res.get("counts") or {}
        tk.Label(dlg, text="画质 / 性能设置冲突体检", bg=BG, fg=TXT,
                 font=font(15, True)).pack(anchor="w", padx=22, pady=(18, 4))
        tk.Label(dlg, text=f"{counts.get('error', 0)} 个错误 · {counts.get('warn', 0)} 个警告 · "
                          f"{counts.get('info', 0)} 条提示。下面每条都说明为什么冲突，"
                          "以及安全值会改哪一项；不会改存档、键位和游戏目录。",
                 bg=BG, fg=TXT2, font=font(9), justify="left", wraplength=710)\
            .pack(anchor="w", padx=22, pady=(0, 10))
        card = tk.Frame(dlg, bg=BG2, highlightthickness=1, highlightbackground=LINE)
        card.pack(fill="both", expand=True, padx=22, pady=(0, 10))
        for issue in (res.get("issues") or []):
            lv = issue.get("level")
            mark, col = ("✘", RED) if lv == "error" else (("!", GOLD) if lv == "warn" else ("·", TXT3))
            row = tk.Frame(card, bg=BG2)
            row.pack(fill="x", padx=14, pady=5)
            tk.Label(row, text=mark, bg=BG2, fg=col, font=font(11, True),
                     width=2).pack(side="left", anchor="n")
            body = tk.Frame(row, bg=BG2)
            body.pack(side="left", fill="x", expand=True)
            tk.Label(body, text=issue.get("message") or "", bg=BG2, fg=TXT,
                     font=font(9), anchor="w", justify="left", wraplength=650)\
                .pack(fill="x")
            if issue.get("why"):
                tk.Label(body, text="原因：" + issue["why"], bg=BG2, fg=TXT3,
                         font=font(8.5), anchor="w", justify="left", wraplength=650)\
                    .pack(fill="x", pady=(1, 0))
        tk.Label(dlg, text="说明：安全值只修正冲突项；帧生成/超分仍受显卡、驱动和 "
                          "Streamline 组件影响。0xC0000005 的最终诊断看启动日志和崩溃诊断包。",
                 bg=BG, fg=TXT3, font=font(8.5), justify="left", wraplength=710)\
            .pack(anchor="w", padx=22, pady=(0, 6))
        bottom = tk.Frame(dlg, bg=BG)
        bottom.pack(fill="x", padx=22, pady=(0, 16))

        def apply_safe():
            try:
                newg, newext, newcfg = graphics_guard.apply_safe(res, g, ext, cfg)
                self.g = normalize_graphics(newg)
                self.cfg["graphics"] = self.g
                self.cfg["external_fg"] = newext
                for key in ("nvidia_perf_relay",):
                    if key in newcfg:
                        self.cfg[key] = newcfg[key]
                # 同步可见控件，避免用户看到旧值但配置已经改了。
                try:
                    self.g_scale_var.set(float(self.g.get("render_scale", 0.5)))
                    self.g_scale_lbl.configure(text=f"{int(float(self.g.get('render_scale', 0.5)) * 100)}%")
                except Exception:
                    pass
                for key, (var, _cb) in (getattr(self, "g_checks", {}) or {}).items():
                    try:
                        var.set(bool(self.g.get(key)))
                    except Exception:
                        pass
                try:
                    rev = {v: k for k, v in (self._dlss_rev or {}).items()}
                    self.dlss_vars["dlss"].set(rev.get(str(self.g.get("dlss") or "off"), "关闭"))
                    frev = {v: k for k, v in (self._fg_rev or {}).items()}
                    self.dlss_vars["framegen"].set(frev.get(int(self.g.get("framegen") or 0), "关闭"))
                    self.dlss_vars["native_1440p"].set(bool(self.g.get("native_1440p")))
                    self.dlss_vars["dlssg_sm86"].set(bool(self.g.get("dlssg_sm86")))
                except Exception:
                    pass
                try:
                    self.nvidia_perf_var.set(bool(self.cfg.get("nvidia_perf_relay")))
                except Exception:
                    pass
                self._video_save()
                self.log("已套用画质/性能安全值。", "ok")
                try:
                    dlg.destroy()
                except Exception:
                    pass
            except Exception:
                LOG.write("ERR", traceback.format_exc())

        RButton(bottom, "一键套用安全值", apply_safe, width=176, height=40,
                style="primary", f=font(10, True)).pack(side="left")
        RButton(bottom, "暂不修改", dlg.destroy, width=116, height=40,
                style="ghost", f=font(9)).pack(side="left", padx=8)
        show_modal(dlg, self)

    def _video_sync_ui(self):
        """光追开时恒定环境光置灰；缩放标签标注 Series S 实际安全值。"""
        try:
            self._sync_scale_label()
            ray = bool(self.g_checks["ray_tracing"][0].get())
            amb_var, amb_cb = self.g_checks["constant_ambient"]
            amb_cb.configure(state=("disabled" if ray else "normal"),
                             fg=(TXT3 if ray else TXT2))
            if ray:
                amb_var.set(False)
            s = str(self.var_console.get() or "")
            scale = float(self.g_scale_var.get())
            if str(self.g.get("upscale") or "off") == "render1080p":
                self.g_hint.configure(
                    text="1080P 渲染 → 2560×1440：内部 1920×1080，输出 2560×1440；"
                         "原生 1440p 和渲染缩放已自动让路。", fg=ACCENT)
            elif ray:
                self.g_hint.configure(text="光追是实验项：帧数会大幅下降；"
                                          "恒定环境光在光追开启时不生效。", fg=GOLD)
            else:
                self.g_hint.configure(text="输出/窗口/帧率/缩放会直接传给 victory；"
                                          "非法值已在保存时自动回退。", fg=TXT3)
            hint = getattr(self, "dlss_hint", None)
            if hint is not None:
                cap = nvidia_fg.cached_capability(self.root_dir, self.cfg.get("hw_result"))
                if cap is None:
                    # 后台预热还没完成：先给中性提示，260ms 后再补真实判断，
                    # 不在切页主线程里同步等 nvidia-smi。
                    if getattr(self, "_video_cap_retry", None) is None:
                        self._video_cap_retry = self.after(260, self._video_sync_ui)
                    hint.configure(text="正在读取显卡与 DLSS 组件状态…", fg=TXT3)
                else:
                    self._video_cap_retry = None
                    self._sync_dlss_hint(hint, cap)
        except Exception:
            pass
        try:
            if getattr(self, "_video_lower_built", False):
                self._render_fg()
        except Exception:
            pass

    def _schedule_play_diag_once(self):
        """V2.1.2：运行诊断只在进画质页时跑一次；调滑块/改画质不再重跑。"""
        if getattr(self, "_play_diag_scheduled", False):
            return
        self._play_diag_scheduled = True
        try:
            self.after(260, self._refresh_play_diag)
        except Exception:
            pass

    def _sync_dlss_hint(self, hint, cap: dict):
        """把已缓存的 DLSS 能力写进提示/勾选框；不再触发硬件探测。"""
        if getattr(self, "_dlss_downloading", False):
            hint.configure(text="正在下载 NVIDIA Streamline；断点会保留，"
                                "失败后可直接重试，不会从头再下。", fg=GOLD)
            return
        try:
            layer = str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
            dlss = str(self.g.get("dlss") or "off")
            fgx = int(self.g.get("framegen") or 0)
            sm86 = bool(self.g.get("dlssg_sm86"))
            series = cap.get("series")
            if series:
                self._nvidia_series_cache = str(series)
            known_bad = series in ("ada", "blackwell")
            allowed = (not known_bad) and bool(cap.get("source_ok"))
            cb = getattr(self, "dlssg_sm86_cb", None)
            if cb is not None:
                cb.configure(state=("normal" if allowed else "disabled"),
                             fg=(TXT2 if allowed else TXT3))
            if sm86 and not allowed:
                sm86 = False
                try:
                    self.dlss_vars["dlssg_sm86"].set(False)
                except Exception:
                    pass
                self.g["dlssg_sm86"] = False
                self.cfg["graphics"] = dict(self.g)
            if layer != NVIDIA_LAYER_ID:
                hint.configure(text="当前分支不是 NVIDIA：这里的 DLSS/插帧不会下发，"
                                    "先到设置页确认当前用的是“RTX 调优版”。", fg=TXT3)
            elif dlss == "off" and fgx == 0:
                hint.configure(text="DLSS 与插帧都关着。RTX 20/30 可先选 DLSS 质量；"
                                    "要帧生成再勾兼容层。", fg=TXT3)
            else:
                sdk = self._nvidia_sdk_dir()
                if not (sdk / "sl.interposer.dll").is_file():
                    hint.configure(text="已选 DLSS/插帧，但还没下载 NVIDIA Streamline "
                                        "组件（按需约 35 MB，安装后约 70 MB）；启动前会拦住并提示。", fg=GOLD)
                elif sm86 and not series:
                    hint.configure(text="已勾选 RTX 20/30 帧生成兼容层；当前还没读到"
                                        "显卡型号，启动前会按 nvidia-smi 再校验一次。",
                                   fg=GOLD)
                elif sm86 and cap.get("usable"):
                    hint.configure(text="RTX 20/30 帧生成：dlssg_sm86 已就绪；启动时部署 "
                                        "winmm 代理。DLSS 超分仍走官方 Streamline，"
                                        "两者可同时开。", fg=GREEN)
                elif sm86:
                    hint.configure(text="已选 dlssg_sm86，但当前不可用：" +
                                        "；".join((cap.get("reasons") or [])[:2]),
                                   fg=GOLD)
                elif series in ("turing", "ampere"):
                    hint.configure(text=f"检测到 {cap.get('name') or 'RTX 20/30'}："
                                        "DLSS 超分可直接用；要帧生成请勾上面的"
                                        " dlssg_sm86 兼容层（实验，需 R580+ / HAGS）。",
                                   fg=TXT2)
                elif series in ("ada", "blackwell"):
                    hint.configure(text=f"检测到 {cap.get('name') or 'RTX 40/50'}："
                                        "官方帧生成可用，不需要 dlssg_sm86 兼容层。",
                                   fg=GREEN)
                else:
                    hint.configure(text=f"DLSS={dlss}，插帧={fgx}×；"
                                        "RTX 20/30 超分可用，帧生成按显卡选择兼容层。",
                                   fg=TXT3)
        except Exception:
            pass



    def _layer_meta(self, vid: str | None = None) -> dict:
        lid = (vid or self.cfg.get("layer") or NVIDIA_LAYER_ID).strip()
        if lid == NVIDIA_LAYER_ID:
            meta = dict(self.NVIDIA_META)
            exe = self._nvidia_exe()
            if exe:
                try:
                    meta["size"] = exe.stat().st_size
                except Exception:
                    pass
            return meta
        if lid == "fox":
            meta = dict(self.FOX_FALLBACK)
            exe = core.resolve_runtime_exe(self.root_dir, "fox")
            meta["exists"] = bool(exe and Path(exe).is_file())
            meta["bundled"] = bool(meta["exists"])
            return meta
        # 本地只有 fox 和 nvidia 两套运行时，别的 id 一律按名字显示。
        return {"id": lid, "name": lid.upper(), "bundled": False,
                "size": 0, "sha256": "", "notes": ""}

    def _layer_exe(self) -> Path | None:
        lid = str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
        # FOX 和 nvidia 都从当前 exe 的 bin 里找，不再固定 root_dir\bin。
        return core.resolve_runtime_exe(self.root_dir, lid)


    def _variant_details(self, v: dict):
        try:
            VariantDialog(self, v)
        except Exception as e:
            self.log(f"打开详情失败：{e}", "warn")

    def _refresh_layer_labels(self):
        meta = self._layer_meta()
        short = str(meta.get("name") or "RTX 调优版")
        txt = short + ("（内置）" if meta.get("bundled") else "")
        for lbl in (getattr(self, "repo_cur_lbl", None), getattr(self, "layer_lbl", None),
                    getattr(self, "set_layer_lbl", None)):
            try:
                if lbl is not None:
                    lbl.configure(text=txt)
            except Exception:
                pass
        try:
            label = short.split("·")[0].strip() or short
            self.btn_launch.label("▶  启动游戏" + ("" if meta.get("bundled") else f"（{label[:12]}）"))
        except Exception:
            pass

    def _switch_layer(self, vid: str, animate: bool = True):
        meta = self._layer_meta(vid)
        if vid not in ("fox", NVIDIA_LAYER_ID) or not self._layer_exe():
            messagebox.showwarning("没有这份运行时", "本地只带 RTX 调优版运行时。", parent=self)
            return False
        if vid == str(self.cfg.get("layer") or NVIDIA_LAYER_ID):
            self.log(f"当前已经在用「{meta.get('name')}」。", "dim")
            return True

        def apply():
            old = str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
            self.cfg["layer"] = vid
            try:
                save_json(app_dir() / "config.json", self.cfg)
            except Exception as e:
                self.cfg["layer"] = old          # 写失败回滚，保证下次还能启动
                self.log(f"切换分支写入配置失败，已回滚到 {old}：{e}", "err")
                return
            self.log(f"移植层已切换到「{meta.get('name')}」"
                     + ("（原版仍在 bin/victory.exe，随时可以切回）" if vid != "fox" else ""), "ok")
            self._refresh_layer_labels()
            try:
                self._video_sync_ui()
            except Exception:
                pass

        if animate:
            self._switch_anim(meta, apply)
        else:
            apply()
        return True

    def _switch_anim(self, meta: dict, action):
        """切换动画：盖一层进度，到一半时实际写配置，失败也不会留下坏状态。"""
        try:
            parent = getattr(self, "_page_holder", None) or self.pages.get("launch")
            old = getattr(self, "_switch_ov", None)
            if old is not None:
                try:
                    old.destroy()
                except Exception:
                    pass
            ov = tk.Frame(parent, bg=BG)
            ov.place(relx=0, rely=0, relwidth=1, relheight=1)
            self._switch_ov = ov
            tk.Label(ov, text="正在切换分支", bg=BG, fg=TXT3, font=font(9))\
                .pack(pady=(120, 4))
            tk.Label(ov, text=str(meta.get("name") or ""), bg=BG, fg=TXT,
                     font=font(15, True)).pack()
            tk.Label(ov, text="RTX 调优版已内置，切换后立即生效", bg=BG, fg=TXT3,
                     font=font(9)).pack(pady=(4, 14))
            bar = tk.Canvas(ov, width=420, height=8, bg=BG3, highlightthickness=0, bd=0)
            bar.pack()
            fill = bar.create_rectangle(0, 0, 0, 8, fill=ACCENT, outline="")
            state = {"i": 0, "done": False}

            def step():
                i = state["i"] + 1
                state["i"] = i
                pct = min(100, int(i * 100 / 14))
                try:
                    bar.coords(fill, 0, 0, 420 * pct / 100, 8)
                except Exception:
                    return
                if pct >= 45 and not state["done"]:
                    state["done"] = True
                    try:
                        action()
                    except Exception as e:
                        self.log(f"切换时出错：{e}", "err")
                if i < 15:
                    self.after(26, step)
                else:
                    try:
                        ov.destroy()
                    except Exception:
                        pass
                    self._switch_ov = None
                    self.log("切换完成。", "dim")

            self.after(26, step)
        except Exception:
            action()

    # 页面：配置体检

    def _pagefile_refresh_ui(self, on_plan=None):
        if getattr(self, "_pagefile_busy", False):
            return
        self._pagefile_busy = True

        def work():
            try:
                game = str(self.cfg.get("game_dir") or "")
                plan = pagefile_setup.plan_for(game)
            except Exception as exc:
                plan = {"error": str(exc), "needs_apply": False}
            self.ui(lambda p=plan: self._pagefile_refresh_done(p, on_plan))

        threading.Thread(target=work, name="pagefile-inspect", daemon=True).start()

    def _pagefile_refresh_done(self, plan: dict, on_plan=None):
        self._pagefile_show_plan(plan)
        if on_plan is not None:
            try:
                on_plan(plan)
            except Exception:
                LOG.write("WARN", "虚拟内存窗口原地更新失败：" + traceback.format_exc())

    def _pagefile_show_plan(self, plan: dict):
        self._pagefile_busy = False
        self._pagefile_plan = plan or {}
        if not hasattr(self, "pagefile_lbl"):
            return
        if plan.get("error"):
            self.pagefile_lbl.configure(text="虚拟内存检测失败：" + str(plan["error"]), fg=GOLD)
            try:
                self.pagefile_btn.set_enabled(True)
            except Exception:
                pass
            return
        text = pagefile_setup.summary_text(plan)
        if plan.get("needs_apply"):
            self.pagefile_lbl.configure(
                text=text + "；点“查看并设置”选择处理方式", fg=GOLD)
        elif plan.get("scenario") == "ok":
            self.pagefile_lbl.configure(text=text, fg=GREEN)
        else:
            self.pagefile_lbl.configure(text=text, fg=TXT3)
        try:
            self.pagefile_btn.set_enabled(True)
        except Exception:
            pass

    def _power_plan_boot_check(self):
        """笔记本且当前不是卓越性能时询问；台式机/已记住的机器不打扰。"""
        if getattr(self, "closing", False) or getattr(self, "_closing", False):
            return
        if getattr(self, "smoke", False) or os.name != "nt":
            return
        if not power_plan.is_laptop():
            return
        try:
            blocked = (not self.winfo_viewable()
                       or getattr(self, "_game_active", False))
        except Exception:
            blocked = False
        if blocked:
            n = int(getattr(self, "_power_plan_retry", 0))
            if n < 60:
                self._power_plan_retry = n + 1
                self.after(4000, self._power_plan_boot_check)
            return
        if getattr(self, "_power_plan_dlg", None) is not None:
            return
        st = power_plan.load_state(self.data_root)
        if st.get("changed"):
            # 上次没正常退出（任务管理器结束/崩溃）时，先把电源计划还回去，
            # 再按本次用户的选择重新问或重新开。
            power_plan.restore(self.data_root)
            st = power_plan.load_state(self.data_root)
        remember = str(st.get("remember") or "ask").lower()
        if remember in ("skip", "no"):
            return
        cur, cur_name = power_plan.active_scheme()
        if not cur or cur.lower() == power_plan.ULTIMATE:
            return
        if remember == "yes":
            # 用户勾过“记住”并选过开启：以后启动直接开，不再弹。
            def work():
                ok, msg = power_plan.apply_and_remember(self.data_root, True)
                self.ui(lambda: self.log(
                    f"电源计划：已自动开启卓越性能（{msg}）。" if ok
                    else f"电源计划自动开启失败：{msg}（不影响启动）。",
                    "ok" if ok else "warn"))
            threading.Thread(target=work, name="power-plan-auto", daemon=True).start()
            return
        self._power_plan_ask_dialog(cur_name or cur)

    def _power_plan_ask_dialog(self, current_name: str):
        dlg = tk.Toplevel(self)
        self._power_plan_dlg = dlg
        dlg.withdraw()
        dlg.overrideredirect(True)
        dlg.configure(bg="#39445a")
        edge = tk.Frame(dlg, bg="#39445a")
        edge.pack(fill="both", expand=True)
        inner = tk.Frame(edge, bg=BG2)
        inner.pack(fill="both", expand=True, padx=2, pady=2)
        tk.Frame(inner, bg=ACCENT, height=3).pack(fill="x")
        wdt, hgt = 620, 330
        self._center_popup(dlg, wdt, hgt)
        head = tk.Frame(inner, bg=BG2)
        head.pack(fill="x", padx=24, pady=(18, 6))
        tk.Label(head, text="笔记本电源计划", bg=BG2, fg=TXT,
                 font=font(16, True)).pack(side="left")
        close = tk.Label(head, text="×", bg=BG2, fg=TXT3, font=font(13),
                         padx=8, cursor="hand2")
        close.pack(side="right")
        text = (f"笔记本现在的电源计划为 {current_name}，是否为你开启卓越性能；"
                "开启卓越性能可能会增加发热功耗，启动器关闭后会为你自动关闭。")
        tk.Label(inner, text=text, bg=BG2, fg=TXT, font=font(11), justify="left",
                 anchor="w", wraplength=wdt - 54).pack(fill="x", padx=26, pady=(8, 10))
        tk.Label(inner, text="只改 Windows 电源方案，不改 BIOS/显卡功耗墙；"
                            "退出启动器（含托盘退出）时会恢复原方案。",
                 bg=BG2, fg=TXT3, font=font(9), justify="left", anchor="w",
                 wraplength=wdt - 54).pack(fill="x", padx=26, pady=(0, 8))
        remember_var = tk.BooleanVar(value=False)
        closed = {"done": False}

        def finish(choice: str):
            if closed["done"]:
                return
            closed["done"] = True
            rem = bool(remember_var.get())
            try:
                dlg.grab_release()
            except Exception:
                pass
            try:
                dlg.destroy()
            except Exception:
                pass
            self._power_plan_dlg = None
            if choice == "yes":
                def work():
                    ok, msg = power_plan.apply_and_remember(self.data_root, rem)
                    if not rem and ok:
                        # 没勾记住时保留 ask，下次启动还会问。
                        st = power_plan.load_state(self.data_root)
                        st["remember"] = "ask"
                        power_plan.save_state(self.data_root, st)
                    self.ui(lambda: self.log(
                        f"电源计划：已切到 {msg}，退出启动器时恢复。" if ok
                        else f"电源计划切换失败：{msg}（不影响启动）。",
                        "ok" if ok else "warn"))
                threading.Thread(target=work, name="power-plan-apply", daemon=True).start()
            else:
                power_plan.remember_choice(self.data_root, "skip" if rem else "ask")
                self.log("电源计划：保持当前方案。" + ("已记住不再询问。" if rem else ""),
                         "dim")

        close.bind("<Button-1>", lambda e: finish("no"))
        dlg.protocol("WM_DELETE_WINDOW", lambda: finish("no"))
        row = tk.Frame(inner, bg=BG2)
        row.pack(fill="x", padx=26, pady=(0, 8))
        RButton(row, "开启卓越性能", lambda: finish("yes"), width=170, height=42,
                style="primary", f=font(10, True)).pack(side="left")
        RButton(row, "保持当前", lambda: finish("no"), width=110, height=42,
                style="ghost", f=font(10)).pack(side="left", padx=(10, 0))
        tk.Checkbutton(row, text="记住我的选择", variable=remember_var,
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), highlightthickness=0,
                       bd=0).pack(side="right", padx=(8, 0))
        try:
            dlg.transient(self)
            dlg.attributes("-topmost", True)
            dlg.deiconify()
            dlg.update_idletasks()
            # deiconify 之后再钉一次：overrideredirect 窗口首帧会被 Windows
            # 放到默认位置，只在 withdraw 阶段摆位会闪一下甚至偏到左上角。
            self._center_popup(dlg, wdt, hgt)
            self._grab(dlg)
        except Exception:
            pass

    def _pagefile_boot_check(self):
        """启动后延迟检查：主窗可见、没有弹窗、游戏没在跑时才跑。"""
        if getattr(self, "smoke", False):
            return
        try:
            blocked = (not self.winfo_viewable()
                       or getattr(self, "_game_active", False))
        except Exception:
            blocked = False
        if blocked:
            n = int(getattr(self, "_pagefile_boot_retry", 0))
            if n < 12:
                self._pagefile_boot_retry = n + 1
                self.after(3000, self._pagefile_boot_check)
            return
        if getattr(self, "_pagefile_boot_busy", False):
            return
        self._pagefile_boot_busy = True

        def work():
            try:
                plan = pagefile_setup.plan_for(str(self.cfg.get("game_dir") or ""))
            except Exception as exc:
                plan = {"error": str(exc), "needs_apply": False}
            self.ui(lambda p=plan: self._pagefile_boot_done(p))

        threading.Thread(target=work, name="pagefile-boot", daemon=True).start()

    def _pagefile_boot_done(self, plan: dict):
        self._pagefile_boot_busy = False
        self._pagefile_plan = plan or {}
        if hasattr(self, "pagefile_lbl"):
            self._pagefile_show_plan(plan)
        if plan.get("error") or not plan.get("needs_apply"):
            return
        if not self._pagefile_should_prompt(plan):
            return
        self._pagefile_open_dialog(plan)

    def _pagefile_should_prompt(self, plan: dict) -> bool:
        sig = str(plan.get("prompt_signature") or "")
        rec = self.cfg.get("pagefile_prompt")
        if isinstance(rec, dict) and rec.get("sig") == sig and rec.get("choice"):
            return False
        # 旧版 pagefile_asked 只记“问过”，不记场景；升级后把当前场景静默
        # 记为 keep，避免用户刚升级就被同一个弹窗再骚扰一次。
        if self.cfg.get("pagefile_asked") and not isinstance(rec, dict):
            self.cfg["pagefile_prompt"] = {
                "sig": sig, "choice": "keep", "at": now_stamp(),
            }
            self.save_cfg(quiet=True)
            return False
        return True

    def _pagefile_remember(self, sig: str, choice: str):
        self.cfg["pagefile_prompt"] = {
            "sig": str(sig or ""), "choice": str(choice or "keep"),
            "at": now_stamp(),
        }
        self.cfg["pagefile_asked"] = True
        self.save_cfg(quiet=True)

    def _pagefile_open_dialog(self, plan: dict):
        dlg = getattr(self, "_pagefile_dlg", None)
        try:
            if dlg is not None and dlg.winfo_exists():
                dlg.lift()
                return
        except Exception:
            pass
        try:
            self._pagefile_dlg = PagefileDialog(
                self, plan, self._pagefile_choice, on_recheck=self._pagefile_manual)
        except Exception as exc:
            self.log("打开虚拟内存设置失败：" + str(exc), "err")
            messagebox.showinfo("虚拟内存", pagefile_setup.summary_text(plan), parent=self)

    def _pagefile_choice(self, plan: dict, choice: str):
        self._pagefile_dlg = None
        sig = str(plan.get("prompt_signature") or "")
        choice = str(choice or "keep")
        if choice == "keep":
            self._pagefile_remember(sig, "keep")
            self.log("用户选择保持虚拟内存现状；场景变化前不再提示。", "dim")
            return
        path = str(plan.get("path") or "")
        if not path:
            messagebox.showerror("虚拟内存", "没有可用的目标页面文件路径。", parent=self)
            return
        self._pagefile_pending = (sig, choice)
        self._pagefile_apply_path(path, choice)

    def _pagefile_manual(self, dlg=None):
        # 窗口内的“重新检测”走这里：保留同一个 Toplevel，只刷新内容，避免闪动。
        if dlg is not None and getattr(dlg, "winfo_exists", lambda: False)():
            self._pagefile_dlg = dlg
            self._pagefile_refresh_ui(on_plan=dlg.update_plan)
            return
        self._pagefile_dlg = None
        plan = getattr(self, "_pagefile_plan", None) or {}
        if not plan or plan.get("error") or not plan.get("scenario"):
            if hasattr(self, "pagefile_lbl"):
                self.pagefile_lbl.configure(text="正在重新检查页面文件…", fg=TXT3)
            self._pagefile_refresh_ui()
            return
        self._pagefile_open_dialog(plan)

    def _pagefile_apply_path(self, path: str, mode: str = "add"):
        if not path:
            messagebox.showerror("虚拟内存", "没有可用的目标页面文件路径。", parent=self)
            return
        if getattr(self, "_pagefile_busy", False):
            return
        self._pagefile_busy = True
        try:
            self.pagefile_lbl.configure(text="正在等待 UAC 并写入页面文件…", fg=TXT3)
            self.pagefile_btn.set_enabled(False)
        except Exception:
            pass

        def work():
            try:
                res = pagefile_setup.apply(path, mode=mode)
            except Exception as exc:
                res = {"ok": False, "error": str(exc)}
            self.ui(lambda r=res: self._pagefile_apply_done(r))

        threading.Thread(target=work, name="pagefile-apply", daemon=True).start()

    def _pagefile_apply_done(self, res: dict):
        self._pagefile_busy = False
        if not res.get("ok"):
            self._pagefile_pending = None
            msg = str(res.get("error") or "创建失败")
            self.log("写入虚拟内存失败：" + msg, "err")
            messagebox.showerror(
                "虚拟内存设置失败",
                msg + "\n\n如果脚本已写了一半，会自动按备份回滚；"
                      "可到“配置体检”页再试或手动检查。", parent=self)
            self._pagefile_refresh_ui()
            return
        pending = getattr(self, "_pagefile_pending", None)
        if isinstance(pending, tuple) and len(pending) == 2:
            self._pagefile_remember(str(pending[0]), str(pending[1]))
        self._pagefile_pending = None
        self.cfg["pagefile_done_at"] = now_stamp()
        self.cfg["pagefile_backup"] = str(res.get("backup") or "")
        self.save_cfg(quiet=True)
        mode = str(res.get("mode") or "add")
        labels = {"add": "写入所选盘页面文件", "extend": "扩到 20 GB",
                  "remove_hdd": "关闭其他机械盘页面文件并写入所选盘",
                  "replace_all": "重建页面文件"}
        self.log(f"虚拟内存设置成功（{labels.get(mode, mode)}）："
                 f"{res.get('target')}；需要重启生效。", "ok")
        if hasattr(self, "pagefile_lbl"):
            self.pagefile_lbl.configure(
                text=f"虚拟内存设置已写入：{res.get('target')}；重启后生效。",
                fg=GREEN)
        if messagebox.askyesno(
                "虚拟内存设置已写入",
                "设置已写入并通过注册表回读校验。\n\n"
                "必须重启电脑才会生效。\n\n现在重启吗？\n"
                "选“否”则稍后手动重启（设置已经保存，不会丢）。",
                parent=self):
            if messagebox.askyesno(
                    "确认重启",
                    "电脑将在 15 秒后重启。\n请先保存其他程序里未保存的内容。\n\n"
                    "确定现在重启？", parent=self):
                r = pagefile_setup.request_reboot(15)
                if r.get("ok"):
                    self.log("已发起 15 秒后重启。", "warn")
                else:
                    messagebox.showwarning(
                        "重启命令失败",
                        (r.get("error") or r.get("stderr") or "shutdown 返回非 0") +
                        "\n请手动重启电脑。", parent=self)
        else:
            self.log("虚拟内存已保存；用户选择稍后手动重启。", "dim")

    def _page_hw(self, f: tk.Frame):
        card = Card(f, "配置体检", "")
        card.pack(fill="x")
        self.hw_verdict = tk.Label(card.body, text="还没查过。点下面的“开始体检”。", bg=BG2,
                                   fg=TXT2, font=font(12, True), anchor="w", justify="left",
                                   wraplength=820)
        self.hw_verdict.pack(fill="x")
        self.hw_note = tk.Label(card.body, text="", bg=BG2, fg=TXT3, font=font(9),
                                anchor="w", justify="left", wraplength=820)
        self.hw_note.pack(fill="x", pady=(4, 0))
        row = tk.Frame(card.body, bg=BG2)
        row.pack(fill="x", pady=(12, 0))
        self.hw_btn = RButton(row, "开始体检", self.run_hw, width=150, height=42, style="primary",
                              f=font(11, True))
        self.hw_btn.pack(side="left")
        RButton(row, "一键修复环境", self.repair_environment, width=150, height=42,
                style="secondary", f=font(11)).pack(side="left", padx=10)
        RButton(row, "打开游戏目录", self.open_game_dir, width=150, height=42,
                style="ghost").pack(side="left")

        pf = Card(f, "虚拟内存（页面文件）")
        pf.pack(fill="x", pady=(10, 0))
        self.pagefile_lbl = tk.Label(
            pf.body, text="正在读取页面文件状态…", bg=BG2, fg=TXT3,
            font=font(9), anchor="w", justify="left", wraplength=820)
        self.pagefile_lbl.pack(fill="x")
        pf_row = tk.Frame(pf.body, bg=BG2)
        pf_row.pack(fill="x", pady=(8, 0))
        self.pagefile_btn = RButton(
            pf_row, "查看并设置虚拟内存", self._pagefile_manual,
            width=220, height=34, style="secondary", f=font(9))
        self.pagefile_btn.pack(side="left")
        tk.Label(pf.body,
                 text="优先写 NTFS 内置 SSD；机械盘条目只在用户选“关闭机械盘”时移除；"
                      "写前备份、注册表回读校验、失败回滚；重启后生效。",
                 bg=BG2, fg=TXT3, font=font(8), anchor="w", justify="left",
                 wraplength=820).pack(fill="x", pady=(4, 0))
        self.after(80, self._pagefile_refresh_ui)

        card2 = Card(f, "明细", "")
        card2.pack(fill="both", expand=True, pady=10)
        self.hw_body = tk.Frame(card2.body, bg=BG2)
        self.hw_body.pack(fill="both", expand=True)
        if self._hw_cache and self._hw_cache.get("rows"):
            cur = (self.dir_var.get() or "").strip() if hasattr(self, "dir_var") else ""
            old = str(self._hw_cache.get("game_dir") or "").strip()
            same = (not old or not cur or
                    os.path.normcase(os.path.abspath(old)) ==
                    os.path.normcase(os.path.abspath(cur)))
            if same:
                self.after(10, lambda: self._render_hw(self._hw_cache, persist=False))
            else:
                self.hw_note.configure(text="游戏目录已变化，上次体检结果不再适用，请点“重新体检”。")
                self._hw_placeholder()
        else:
            self._hw_placeholder()

    def _hw_placeholder(self):
        for w in self.hw_body.winfo_children():
            w.destroy()
        for name in ("是否有固态硬盘", "游戏所在的盘", "CPU", "显卡", "内存"):
            r = tk.Frame(self.hw_body, bg=BG2)
            r.pack(fill="x", pady=3)
            tk.Label(r, text=name, width=16, anchor="w", bg=BG2, fg=TXT3, font=font(9)).pack(side="left")
            tk.Label(r, text="待查", anchor="w", bg=BG2, fg=TXT3, font=font(9)).pack(side="left")

    def run_hw(self):
        game = self.dir_var.get().strip() if hasattr(self, "dir_var") else ""
        game = game.strip().strip('"').strip("'")
        self.hw_verdict.configure(text="正在查硬件与启动环境…", fg=TXT3)
        if hasattr(self, "hw_btn"):
            try:
                self.hw_btn.label("正在体检…")
                self.hw_btn.set_enabled(False)
            except Exception:
                pass

        def work():
            hw = hwcheck.check(Path(game) if game else None)
            env = envcheck.check(Path(game) if game else None, self.root_dir, self.data_root,
                                 runtime_exe=self._layer_exe())
            return {"hw": hw or {}, "env": env}

        self.run_bg(work, self._render_hw)

    def _render_hw(self, res, persist: bool = True):
        payload = res or {}
        hw = payload.get("hw") if isinstance(payload, dict) and "hw" in payload else payload
        env = payload.get("env") if isinstance(payload, dict) and "env" in payload else {}
        res = dict(hw or {})
        rows = list(res.get("rows") or [])
        env_rows = list((env or {}).get("rows") or [])
        if env_rows:
            rows.extend(("环境·" + str(n), str(v), str(st), str(note)) for n, v, st, note in env_rows)
            res["rows"] = rows
            res["env"] = env
            if env.get("level") == "bad":
                res["level"] = "bad"
            elif env.get("level") == "warn" and res.get("level") != "bad":
                res["level"] = "warn"
            if not res.get("verdict"):
                res["verdict"] = env.get("verdict", "")
            else:
                res["verdict"] = str(res.get("verdict")) + "　环境：" + str(env.get("verdict") or "")
        self._hw_cache = res or {}
        if not res:
            self.hw_verdict.configure(text="没拿到硬件信息（可能被安全软件挡了 PowerShell）。", fg=RED)
            if hasattr(self, "hw_btn"):
                try:
                    self.hw_btn.label("重新体检")
                    self.hw_btn.set_enabled(True)
                except Exception:
                    pass
            return
        try:
            if persist:
                self.cfg["hw_result"] = hw or {}
                self.cfg["env_result"] = env or {}
                self.cfg["hw_ver"] = 2
                self.cfg["hw_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                save_json(app_dir() / "config.json", self.cfg)
        except Exception:
            pass
        if hasattr(self, "hw_btn"):
            try:
                self.hw_btn.label("重新体检")
                self.hw_btn.set_enabled(True)
            except Exception:
                pass
        if hasattr(self, "hw_note"):
            self.hw_note.configure(
                text=("上次体检：" + str(self.cfg.get("hw_at") or "") +
                      "　结果已保存，下次打开不用重查；点“重新体检”才会重新检测。"))
        colors = {"ok": GREEN, "warn": GOLD, "bad": RED, "na": TXT3}
        vram = float(res.get("vram") or 0)
        if vram <= 4.6:
            vram_color = RED
        elif vram <= 6.6:
            vram_color = "#ff8a3d"
        elif vram <= 9.0:
            vram_color = "#ffd24a"
        else:
            vram_color = GREEN
        self.hw_verdict.configure(text=res.get("verdict", ""),
                                  fg=colors.get(res.get("level", "na"), TXT2))
        for w in self.hw_body.winfo_children():
            w.destroy()
        for name, value, state, note in res.get("rows", []):
            r = tk.Frame(self.hw_body, bg=BG2)
            r.pack(fill="x", pady=3)
            tk.Label(r, text=name, width=16, anchor="w", bg=BG2, fg=TXT3,
                     font=font(9)).pack(side="left")
            tk.Label(r, text=value, anchor="w", bg=BG2, fg=TXT2, font=font(9),
                     justify="left").pack(side="left")
            dot = tk.Canvas(r, width=10, height=10, bg=BG2, highlightthickness=0, bd=0)
            dot.pack(side="left", padx=(10, 4))
            dot_color = vram_color if (name == "显卡" and vram > 0) else colors.get(state, TXT3)
            dot.create_oval(1, 1, 9, 9, fill=dot_color, outline="")
            if note:
                tk.Label(r, text=note, anchor="w", bg=BG2, fg=colors.get(state, TXT3),
                         font=font(9)).pack(side="left")

    def repair_environment(self):
        game = self.dir_var.get().strip() if hasattr(self, "dir_var") else ""
        game = game.strip().strip('"').strip("'")
        if not messagebox.askyesno(
                "一键修复环境",
                "会做这些事：\n"
                "· 用内置 payload 补齐缺失/损坏的 victory/D3D12 运行库；\n"
                "· 创建缺失的 cache/logs/data/save_library 目录；\n"
                "· 回收超过 24 小时的 .pending-* 临时目录；\n"
                "· 不动存档、不动游戏本体、不删用户文件。\n\n继续？", parent=self):
            return
        self.hw_verdict.configure(text="正在修复启动环境…", fg=GOLD)

        def work():
            return envcheck.repair(Path(game) if game else None, self.root_dir, self.data_root,
                                   runtime_exe=self._layer_exe())

        def done(rep):
            self._refresh_env_after_repair()

        self.run_bg(work, done)

    def _refresh_env_after_repair(self):
        game = self.dir_var.get().strip() if hasattr(self, "dir_var") else ""
        game = game.strip().strip('"').strip("'")

        def work():
            hw = hwcheck.check(Path(game) if game else None)
            env = envcheck.check(Path(game) if game else None, self.root_dir, self.data_root,
                                 runtime_exe=self._layer_exe())
            return {"hw": hw or {}, "env": env}

        self.run_bg(work, self._render_hw, replace=True)

    # 页面：存档库

    def _page_save(self, f: tk.Frame):
        card = Card(f, "当前存档", f"data/{TITLE_IDS[0]}/saves")
        card.pack(fill="x")
        self.save_labels = {}
        for k, label in (("path", "位置"), ("files", "文件数"), ("size", "体积"), ("slots", "章节")):
            r = tk.Frame(card.body, bg=BG2)
            r.pack(fill="x", pady=2)
            tk.Label(r, text=label, width=8, anchor="w", bg=BG2, fg=TXT3, font=font(9)).pack(side="left")
            v = tk.Label(r, text="—", anchor="w", bg=BG2, fg=TXT2, font=font(9), justify="left")
            v.pack(side="left")
            self.save_labels[k] = v
        self.save_watch_note = tk.Label(
            card.body, text="自动检测：正在启动…", bg=BG2, fg=TXT3,
            font=font(8.5), anchor="w", justify="left")
        self.save_watch_note.pack(fill="x", pady=(4, 0))

        lib = Card(f, "多槽存档库", "每个槽独立保存进度；切槽前自动备份当前存档")
        lib.pack(fill="x", pady=(10, 0))
        top = tk.Frame(lib.body, bg=BG2)
        top.pack(fill="x")
        tk.Label(top, text="存档槽", bg=BG2, fg=TXT, font=font(10, True)).pack(side="left")
        self.save_lib_note = tk.Label(top, text="", bg=BG2, fg=TXT3, font=font(8))
        self.save_lib_note.pack(side="left", padx=10)
        RButton(top, "刷新", lambda: self._refresh_save(), width=76, height=28,
                style="ghost", f=font(8.5)).pack(side="right")
        RButton(top, "新建快照", self.save_slot_snapshot, width=110, height=28,
                style="secondary", f=font(8.5)).pack(side="right", padx=6)

        list_wrap = tk.Frame(lib.body, bg=BG2)
        list_wrap.pack(fill="x", pady=(8, 0))
        self.save_slot_list = tk.Listbox(
            list_wrap, height=7, bg="#121620", fg=TXT2, selectbackground=ACCENT,
            selectforeground="#ffffff", activestyle="none", bd=0, relief="flat",
            highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT,
            font=mono(9), exportselection=False)
        self.save_slot_list.pack(side="left", fill="both", expand=True)
        sb = DarkScrollbar(list_wrap, self.save_slot_list, width=10, bg=BG2)
        sb.pack(side="right", fill="y")
        self.save_slot_list.configure(yscrollcommand=sb.set)
        self.save_slot_rows = []
        self.save_slot_list.bind("<Double-Button-1>", lambda _e: self.save_slot_load())

        row = tk.Frame(lib.body, bg=BG2)
        row.pack(fill="x", pady=(10, 0))
        RButton(row, "载入选中槽", self.save_slot_load, width=132, height=36,
                style="primary", f=font(9, True)).pack(side="left")
        RButton(row, "导出 ZIP", self.save_slot_export, width=112, height=36,
                style="secondary", f=font(9)).pack(side="left", padx=8)
        RButton(row, "导入 ZIP", self.save_slot_import, width=112, height=36,
                style="secondary", f=font(9)).pack(side="left")
        RButton(row, "改备注", self.save_slot_rename, width=104, height=36,
                style="ghost", f=font(9)).pack(side="left", padx=8)
        RButton(row, "删除槽", self.save_slot_delete, width=96, height=36,
                style="danger", f=font(9)).pack(side="left")

        legacy = Card(f, "兼容旧存档", "注入前自动整目录备份；不会静默覆盖你的进度")
        legacy.pack(fill="x", pady=(10, 0))
        lrow = tk.Frame(legacy.body, bg=BG2)
        lrow.pack(fill="x")
        RButton(lrow, "从文件夹导入", self.import_save_folder, width=160, height=36,
                style="ghost", f=font(9)).pack(side="left")
        RButton(lrow, "备份当前存档", self.backup_save, width=150, height=36,
                style="ghost", f=font(9)).pack(side="left", padx=8)
        RButton(lrow, "存档搬家", self.save_move_data, width=132, height=36,
                style="secondary", f=font(9)).pack(side="left", padx=(0, 8))
        tk.Label(legacy.body, bg=BG2, fg=TXT3, font=font(8.5), justify="left", anchor="w",
                 wraplength=830,
                 text="旧版文件夹/zip 注入仍然保留；新流程建议用“导入 ZIP”进槽，"
                      "切槽时自动备份到 data/_backup/。游戏运行时不要切槽，先退出游戏再操作。").pack(fill="x", pady=(6, 0))
        self._ensure_save_watcher()
        self.after(80, self._refresh_save)

    # 存档库


























    def save_move_data(self):
        """存档搬家：复制 data/ + save_library/，成功后才切换 data_root。"""
        if not messagebox.askyesno(
                "存档搬家",
                "把当前 data/ 和 save_library/ 复制到新目录，然后切换启动器使用新目录？\n\n"
                "不会删除旧目录，旧目录会保留作备份；不会动游戏本体。",
                parent=self):
            return
        target = filedialog.askdirectory(title="选择新的存档/数据目录")
        if not target:
            return
        dst = Path(clean_path(target))
        src = Path(self.data_root)

        def work():
            return save_mover.move_data(src, dst)

        def done(info):
            new_root = Path(info["dst"])
            self.data_root = new_root
            self.cfg["data_root"] = str(new_root)
            save_json(app_dir() / "config.json", self.cfg)
            self._reset_save_state()
            self._stop_save_watcher()
            self._ensure_save_watcher()
            if hasattr(self, "data_path_lbl"):
                self.data_path_lbl.configure(text=self._data_path_text(), fg=TXT2)
            self._refresh_save()
            self.log(f"存档搬家完成：{info.get('files')} 个文件 → {new_root}"
                     f"（旧目录保留：{src}）", "ok")
            messagebox.showinfo("存档搬家完成",
                                f"已复制 {info.get('files')} 个文件并切换数据目录。\n"
                                f"旧目录保留：{src}", parent=self)

        self._run_save_bg(work, done, note="正在后台复制存档，请稍候…")

    # 页面：修改器

    def _trainer_engine(self):
        obj = getattr(self, "trainer", None)
        if obj is None:
            obj = trainer.Trainer(self._runtime_bin_root())
            self.trainer = obj
        return obj

    def _page_trainer(self, f: tk.Frame):
        self.trainer = trainer.Trainer(self._runtime_bin_root())
        self._trainer_sig = None
        self._trainer_auto_state = {}
        self._trainer_attaching = 0
        self.cfg.setdefault("trainer_auto_inject", True)

        # 这一块只管状态和一个「卸载修改器」按钮，另外就是自动加载的开关。
        card = Card(f, "Victory 修改器", "进剧情后自动挂载 · 一键唤出面板")
        card.pack(fill="x")
        head = tk.Frame(card.body, bg=BG2)
        head.pack(fill="x")
        self.trainer_state_lbl = tk.Label(
            head, text="正在检测游戏窗口…", bg=BG2, fg=TXT2, font=font(9.5),
            anchor="w", justify="left", wraplength=700)
        self.trainer_state_lbl.pack(side="left", fill="x", expand=True)
        self.trainer_targets_body = tk.Frame(card.body, bg=BG2)
        self.trainer_targets_body.pack(fill="x", pady=(10, 0))

        opt = tk.Frame(card.body, bg=BG2)
        opt.pack(fill="x", pady=(10, 0))
        self.trainer_auto_var = tk.BooleanVar(
            value=bool(self.cfg.get("trainer_auto_inject", True)))
        tk.Checkbutton(
            opt, text="游戏启动后自动加载修改器", variable=self.trainer_auto_var,
            command=self._trainer_save_auto,
            bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
            activeforeground=TXT, font=font(9.5), highlightthickness=0, bd=0,
            anchor="w").pack(side="left")
        self.trainer_auto_hint = tk.Label(
            opt, text="", bg=BG2, fg=TXT3, font=font(8.5))
        self.trainer_auto_hint.pack(side="left", padx=(12, 0))
        self._trainer_sync_auto_hint()

        # 呼出热键放到页面最上方的大卡：键帽要大，状态要一眼能看见。
        current_vk = trainer.read_hotkey()
        current_name = trainer.hotkey_label(current_vk)
        self.trainer_hotkey_var = tk.StringVar(value=current_name)
        hk_card = Card(f, "全局呼出热键")
        hk_card.pack(fill="x", pady=(0, 10), before=card)
        hk_row = tk.Frame(hk_card.body, bg=BG2)
        hk_row.pack(fill="x")
        cap_wrap = tk.Frame(hk_row, bg=BG3, highlightbackground=LINE,
                            highlightthickness=1,
                            width=int(220 * UI_SCALE), height=int(126 * UI_SCALE))
        cap_wrap.pack(side="left", padx=(0, 16))
        # 键帽框固定尺寸，Home/PageDown 只换文字，不能把卡片撑宽。
        cap_wrap.pack_propagate(False)
        self.trainer_hotkey_cap = cap_wrap
        tk.Label(cap_wrap, text="当前键", bg=BG3, fg=TXT3,
                 font=font(8)).pack(pady=(5, 0))
        self.trainer_hotkey_big = tk.Label(
            cap_wrap, text=current_name, bg=BG3, fg=ACCENT,
            font=font(24, True), anchor="center", justify="center")
        self.trainer_hotkey_big.pack(fill="both", expand=True, padx=6)
        tk.Label(cap_wrap, text="按一下即可呼出", bg=BG3, fg=TXT3,
                 font=font(8)).pack(pady=(0, 5))
        hk_right = tk.Frame(hk_row, bg=BG2)
        hk_right.pack(side="left", fill="both", expand=True)
        status_row = tk.Frame(hk_right, bg=BG2)
        status_row.pack(fill="x")
        self.trainer_hotkey_dot = tk.Label(
            status_row, text="●", bg=BG2, fg=TXT3, font=font(10))
        self.trainer_hotkey_dot.pack(side="left")
        self.trainer_hotkey_hint = tk.Label(
            status_row, text="", bg=BG2, fg=TXT3, font=font(9),
            anchor="w", justify="left", wraplength=560)
        self.trainer_hotkey_hint.pack(side="left", fill="x", expand=True, padx=(5, 0))
        btn_row = tk.Frame(hk_right, bg=BG2)
        btn_row.pack(fill="x", pady=(8, 0))
        # 用 Menubutton 自绘，避开 OptionMenu 在深色主题下的系统指示器。
        self.trainer_hotkey_menu = tk.Menubutton(
            btn_row, text="更换热键  ▾", bg=BG3, fg=TXT,
            activebackground=BG2, activeforeground=TXT, highlightthickness=0,
            bd=0, relief="flat", font=font(10, True), padx=14, pady=5,
            cursor="hand2")
        popup = tk.Menu(self.trainer_hotkey_menu, tearoff=0, bg=BG2, fg=TXT,
                        activebackground=ACCENT, activeforeground="#ffffff",
                        bd=0, relief="flat", font=font(9))
        for _vk, _name in trainer.HOTKEY_CHOICES:
            popup.add_command(label=_name,
                              command=lambda n=_name: self._trainer_hotkey_changed(n))
        self.trainer_hotkey_menu.configure(menu=popup)
        self.trainer_hotkey_menu.pack(side="left")
        RButton(btn_row, "重新检测占用", lambda: self._trainer_hotkey_check(trainer.read_hotkey()),
                width=118, height=32, style="ghost", f=font(8.5)).pack(
                    side="left", padx=8)
        self._trainer_hotkey_check(current_vk, initial=True)

        self.trainer_action_lbl = tk.Label(
            card.body, text="尚未执行操作。", bg=BG2, fg=TXT3, font=font(8.5),
            anchor="w", justify="left", wraplength=900)
        self.trainer_action_lbl.pack(fill="x", pady=(8, 0))
        self.trainer_hint_lbl = tk.Label(
            card.body, text="", bg=BG2, fg=TXT3, font=font(8.5), anchor="w",
            justify="left", wraplength=900)
        self.trainer_hint_lbl.pack(fill="x", pady=(4, 0))
        self._trainer_refresh_hotkey_texts()

        # 下面纯介绍，点不了，只占位置说明面板里有啥。
        feat_card = Card(f, "面板能做什么", "12 个分区 · 全部在游戏内面板里操作")
        feat_card.pack(fill="both", expand=True, pady=(10, 0))
        grid = tk.Frame(feat_card.body, bg=BG2)
        grid.pack(fill="both", expand=True)
        self._trainer_feature_grid(grid)
        tk.Label(
            feat_card.body,
            text="启动器只负责挂载与卸载；开关和数值都在游戏内面板调整，改完立即生效，"
                 "不用重启游戏。功能仅用于单机模式。",
            bg=BG2, fg=TXT3, font=font(8.5), anchor="w", justify="left",
            wraplength=900).pack(fill="x", pady=(8, 0))
        self.after(80, self._trainer_refresh)

    _TRAINER_FEATURES = (
        ("概览", "状态读数、补满、护甲、免伤"),
        ("身法", "自由穿行、隐形、抗失衡"),
        ("追缉", "清空警戒或写入等级上限"),
        ("资金", "直接写余额、交易增资"),
        ("定位", "标点瞬移、位置书签"),
        ("车库", "整备、点火、清洗、增压"),
        ("投放", "克隆或预设车型前方投放"),
        ("军械", "武器补弹、弹匣不消耗"),
        ("天时", "世界时刻、流速、天候"),
        ("成长", "档位、案底、羁绊点数"),
        ("扩展", "Lua 脚本自定义分区"),
        ("诊断", "交流群、PID、运行记录"),
    )

    def _trainer_feature_grid(self, parent):
        """功能介绍：4 列 × 3 行，序号徽标 + 标题 + 一句话说明，一屏看全。"""
        cols = 4
        for col in range(cols):
            parent.grid_columnconfigure(col, weight=1, uniform="trainer_feat")
        items = self._TRAINER_FEATURES
        rows = (len(items) + cols - 1) // cols
        for row in range(rows):
            parent.grid_rowconfigure(row, weight=0, uniform="trainer_feat_row")
        for index, (name, desc) in enumerate(items):
            box = tk.Frame(parent, bg=BG3, highlightthickness=1,
                           highlightbackground=LINE)
            box.grid(row=index // cols, column=index % cols, sticky="nsew",
                     padx=(0, 7) if index % cols < cols - 1 else (0, 0),
                     pady=(0, 6))
            head = tk.Frame(box, bg=BG3)
            head.pack(fill="x", padx=10, pady=(7, 0))
            tk.Label(head, text=f"{index + 1:02d}", bg=BG3,
                     fg=ACCENT if index % 2 == 0 else ACCENT2,
                     font=mono(9)).pack(side="left")
            tk.Label(head, text=name, bg=BG3, fg=TXT,
                     font=font(9.5, True)).pack(side="left", padx=(6, 0))
            tk.Label(box, text=desc, bg=BG3, fg=TXT3, font=font(8.5),
                     justify="left", anchor="nw", wraplength=175).pack(
                fill="both", expand=True, padx=10, pady=(3, 7))

    def _trainer_sync_auto_hint(self):
        lbl = getattr(self, "trainer_auto_hint", None)
        if lbl is None:
            return
        try:
            on = bool(self.trainer_auto_var.get())
        except Exception:
            on = True
        try:
            lbl.configure(text=("窗口出现即自动挂载，失败会退避重试" if on
                                else "已关闭：不会主动挂载，已挂载的仍可卸载"),
                          fg=TXT3 if on else GOLD)
        except Exception:
            pass

    def _trainer_save_auto(self):
        on = bool(self.trainer_auto_var.get())
        self.cfg["trainer_auto_inject"] = on
        try:
            self.save_cfg(quiet=True)
        except Exception:
            LOG.write("WARN", "保存自动加载设置失败：" + traceback.format_exc())
        self._trainer_sync_auto_hint()
        self._trainer_set_action(
            "已开启自动加载：检测到游戏窗口就挂载。" if on
            else "已关闭自动加载；需要时重新打开开关即可。", TXT3)
        self.after(100, lambda: self._trainer_refresh(force=True))

    def _trainer_hotkey_name(self) -> str:
        try:
            return self.trainer_hotkey_var.get()
        except Exception:
            return trainer.hotkey_label(trainer.read_hotkey())

    def _trainer_hotkey_check(self, vk: int, initial: bool = False):
        """探测占用状态并更新下拉框右侧说明。"""
        lbl = getattr(self, "trainer_hotkey_hint", None)
        if lbl is None:
            return
        name = trainer.hotkey_label(vk)
        free, why = trainer.hotkey_taken(vk)
        if not free:
            # RegisterHotKey 探测也会撞上启动器自己的解锁热键，单独说清楚。
            try:
                if name.upper() == str(self._unlock_key_value()).upper():
                    why = "已被启动器自己的解锁热键占用"
            except Exception:
                pass
        try:
            big = getattr(self, "trainer_hotkey_big", None)
            if big is not None:
                big.configure(text=name)
            dot = getattr(self, "trainer_hotkey_dot", None)
            if dot is not None:
                dot.configure(fg=(GREEN if free else GOLD))
            if free:
                lbl.configure(text=f"全局可用 · 游戏内/桌面按 {name} 都能呼出或收起",
                              fg=TXT3 if initial else GREEN)
            else:
                lbl.configure(text=f"被占用 · {name} {why}；仍会写入，游戏内用全局按键兜底",
                              fg=GOLD)
        except Exception:
            pass

    def _trainer_test_hotkey(self):
        """测试入口：对已挂载的游戏窗口发一次 Home/Esc，确认面板能开能关。"""
        try:
            engine = self._trainer_engine()
            targets = [t for t in engine.targets() if t.get("injected")]
        except Exception as exc:
            messagebox.showwarning("测试面板", f"检测游戏窗口失败：{exc}", parent=self)
            return
        if not targets:
            messagebox.showinfo(
                "测试面板",
                "还没有已挂载的游戏窗口。\n先启动游戏并进入单机剧情，等本页显示“已挂载”，再点这里。",
                parent=self)
            return
        item = targets[0]
        res = engine.toggle_menu(int(item["pid"]))
        self._trainer_set_action(
            ("测试面板：" + str(res.get("out") or "")) if res.get("ok")
            else ("测试面板失败：" + str(res.get("out") or "")),
            TXT3 if res.get("ok") else GOLD)

    def _trainer_hotkey_changed(self, name: str):
        vk = next((v for v, n in trainer.HOTKEY_CHOICES if n == name), None)
        if vk is None:
            return
        free, why = trainer.hotkey_taken(vk)
        ok, err = trainer.write_hotkey(vk)
        if not ok:
            lbl = getattr(self, "trainer_hotkey_hint", None)
            if lbl is not None:
                try:
                    lbl.configure(text=f"未注册 · 写入注册表失败：{err}", fg=RED)
                    dot = getattr(self, "trainer_hotkey_dot", None)
                    if dot is not None:
                        dot.configure(fg=RED)
                except Exception:
                    pass
            return
        self.cfg["trainer_hotkey"] = int(vk)
        try:
            self.save_cfg(quiet=True)
        except Exception:
            LOG.write("WARN", "保存呼出热键失败：" + traceback.format_exc())
        self.trainer_hotkey_var.set(name)
        try:
            self.trainer_hotkey_menu.configure(text="更换热键  ▾")
        except Exception:
            pass
        self._trainer_hotkey_check(vk)
        self._trainer_refresh_hotkey_texts()
        if free:
            self._trainer_set_action(f"呼出热键已改为 {name}，游戏内最迟 1 秒生效。", TXT3)
        else:
            self._trainer_set_action(f"已写入 {name}，但它{why}，建议换个键。", GOLD)

    def _trainer_refresh_hotkey_texts(self):
        """页面提示跟着当前热键走；一次性弹窗用同一份键名。"""
        name = self._trainer_hotkey_name()
        lbl = getattr(self, "trainer_hint_lbl", None)
        if lbl is None:
            return
        try:
            lbl.configure(
                text=f"挂载成功后只提示一次：游戏内或切到桌面，按 {name} 都能呼出面板；"
                     f"提示框里按回车即可关闭；面板内按 Esc 收起。")
        except Exception:
            pass

    def _trainer_set_action(self, text: str, color: str = TXT3):
        lbl = getattr(self, "trainer_action_lbl", None)
        if lbl is not None:
            try:
                lbl.configure(text=text, fg=color)
            except Exception:
                pass

    def _trainer_refresh(self, force: bool = False):
        """刷新目标列表；force=True 时强制重建，否则签名不变就不重绘。"""
        engine = self._trainer_engine()
        body = getattr(self, "trainer_targets_body", None)
        try:
            if body is None or not body.winfo_exists():
                return None
        except Exception:
            return None

        def set_state(text: str, color: str = TXT2):
            try:
                self.trainer_state_lbl.configure(text=text, fg=color)
            except Exception:
                pass

        base = engine.base_dir()
        files_lbl = getattr(self, "trainer_files_lbl", None)
        if files_lbl is not None:
            try:
                files_lbl.configure(
                    text=(f"内置目录：{base}" if base else
                          "内置目录缺失：bin\\trainer 下应有 victorymenu-cli.exe / "
                          "victorymenu.dll。"),
                    fg=TXT3 if base else RED)
            except Exception:
                pass
        if not base:
            self._trainer_sig = None
            waited = int(getattr(self, "_trainer_wait_payload", 0) or 0)
            if not payload_ready() and waited < 20:
                self._trainer_wait_payload = waited + 1
                set_state("正在释放内置修改器文件…（首次启动约几秒）", TXT2)
                if not getattr(self, "_trainer_wait_lbl", None) or \
                        not self._trainer_wait_lbl.winfo_exists():
                    self._trainer_wait_lbl = tk.Label(
                        body, text="释放完成后本页会自动刷新。",
                        bg=BG2, fg=TXT3, font=font(9), anchor="w")
                    self._trainer_wait_lbl.pack(fill="x", pady=(8, 0))
                self.after(600, self._trainer_refresh)
                return None
            set_state("内置修改器文件缺失，无法自动挂载。", RED)
            if not getattr(self, "_trainer_miss_lbl", None) or \
                    not self._trainer_miss_lbl.winfo_exists():
                self._trainer_miss_lbl = tk.Label(
                    body, text="先点“重新释放内置文件”，或检查杀毒软件是否隔离了 "
                               "bin\\trainer 下的文件。",
                    bg=BG2, fg=TXT3, font=font(9), anchor="w", justify="left",
                    wraplength=520)
                self._trainer_miss_lbl.pack(fill="x", pady=(8, 0))
            return None
        self._trainer_wait_payload = 0

        try:
            targets = engine.targets()
        except Exception as e:
            set_state(f"检测游戏窗口失败：{e}", RED)
            return None

        # 自动挂载状态只保留仍然存在的 PID，避免 F1 重启后旧状态卡住。
        pids = {int(item["pid"]) for item in targets}
        state = getattr(self, "_trainer_auto_state", None)
        if state is None:
            state = {}
            self._trainer_auto_state = state
        for pid in list(state):
            if pid not in pids:
                state.pop(pid, None)

        injected = sum(1 for item in targets if item.get("injected"))
        menu_open = sum(1 for item in targets if item.get("menu_open"))
        attaching = int(getattr(self, "_trainer_attaching", 0) or 0)
        if targets:
            text = f"已找到 {len(targets)} 个窗口 · 已挂载 {injected} 个"
            if menu_open:
                text += f" · 面板 {menu_open} 个"
            if attaching:
                text += f" · 正在挂载 PID {attaching}"
            set_state(text, GREEN if injected else TXT)
        else:
            set_state("正在等待游戏窗口出现…", TXT2)

        sig = tuple((int(item["pid"]), str(item.get("title") or ""),
                     bool(item.get("injected")), bool(item.get("menu_open")),
                     bool(state.get(int(item["pid"]))),
                     bool((state.get(int(item["pid"])) or {}).get("gave_up")))
                    for item in targets)
        if not force and sig == getattr(self, "_trainer_sig", None):
            return targets
        self._trainer_sig = sig

        for child in body.winfo_children():
            child.destroy()
        if not targets:
            tk.Label(body, text="先启动游戏并进入单机剧情；窗口出现后这里会自动识别。",
                     bg=BG2, fg=TXT3, font=font(9), anchor="w", justify="left",
                     wraplength=520).pack(fill="x", pady=(8, 0))
            return targets
        for item in targets:
            self._trainer_target_row(body, item)
        return targets

    def _trainer_target_row(self, parent, item: dict):
        box = tk.Frame(parent, bg=BG3, highlightbackground=LINE, highlightthickness=1)
        box.pack(fill="x", pady=(0, 8))
        inner = tk.Frame(box, bg=BG3)
        inner.pack(fill="x", padx=12, pady=10)
        left = tk.Frame(inner, bg=BG3)
        left.pack(side="left", fill="x", expand=True)
        title = str(item.get("title") or "VIctory")
        tk.Label(left, text=f"PID {item['pid']} · {title}", bg=BG3, fg=TXT,
                 font=font(9.5, True), anchor="w", justify="left",
                 wraplength=520).pack(fill="x")
        injected = bool(item.get("injected"))
        menu_open = bool(item.get("menu_open"))
        auto_state = (getattr(self, "_trainer_auto_state", {}) or {}).get(int(item["pid"]))
        if injected:
            status = "已挂载" + (" · 面板已打开" if menu_open
                                 else f" · 按 {self._trainer_hotkey_name()} 唤出面板")
            fgcolor = GREEN
        elif auto_state and auto_state.get("gave_up"):
            status = "自动挂载未成功，稍后会自动重试"
            fgcolor = RED
        elif auto_state:
            status = "等待自动挂载"
            fgcolor = GOLD
        else:
            status = "未挂载"
            fgcolor = TXT3
        tk.Label(left, text=f"{Path(str(item.get('path') or '')).name} · {status}",
                 bg=BG3, fg=fgcolor, font=font(8.5), anchor="w",
                 justify="left", wraplength=520).pack(fill="x", pady=(2, 0))
        if injected:
            pid = int(item["pid"])
            btns = tk.Frame(inner, bg=BG3)
            btns.pack(side="right")
            RButton(btns, "卸载修改器", lambda p=pid: self._trainer_detach(p),
                    width=112, height=30, style="danger", f=font(9)).pack(side="right")

    def _trainer_attach(self, pid: int, auto: bool = True):
        engine = self._trainer_engine()
        if not engine.available():
            self._trainer_set_action("内置修改器文件缺失，无法挂载。", RED)
            return
        if int(getattr(self, "_trainer_attaching", 0) or 0):
            self._trainer_set_action("已有挂载任务在进行，等它结束。", TXT3)
            return
        self._trainer_attaching = int(pid)
        self._trainer_set_action(f"正在挂载 PID {pid}… 首次挂载最多等 20 秒。", TXT2)
        self.after(80, lambda: self._trainer_refresh())

        def work():
            try:
                res = engine.attach(pid)
            except Exception as e:
                res = {"ok": False, "out": f"挂载异常：{e}", "pid": int(pid)}
            self.ui(lambda: self._trainer_done("挂载", res, auto=auto))

        threading.Thread(target=work, daemon=True).start()

    def _trainer_detach(self, pid: int):
        engine = self._trainer_engine()
        self._trainer_set_action(f"正在卸载 PID {pid} 的修改器…", TXT2)

        def work():
            try:
                res = engine.detach(pid)
            except Exception as e:
                res = {"ok": False, "out": f"卸载异常：{e}", "pid": int(pid)}
            self.ui(lambda: self._trainer_done("卸载", res))

        threading.Thread(target=work, daemon=True).start()

    def _trainer_done(self, action: str, res: dict, auto: bool = False):
        self._trainer_attaching = 0
        ok = bool(res.get("ok"))
        pid = int(res.get("pid") or 0)
        if ok and action == "挂载" and pid:
            (getattr(self, "_trainer_auto_state", {}) or {}).pop(pid, None)
        text = str(res.get("out") or "").strip() or (
            f"{action}成功。" if ok else f"{action}失败。")
        if ok and action == "挂载":
            text += f"（回到游戏按 {self._trainer_hotkey_name()} 唤出面板）"
            self._trainer_home_hint_once()
        if not ok and auto:
            text += "；稍后自动重试"
        self._trainer_set_action(text, GREEN if ok else RED)
        self.log(f"修改器{action}：{text}", "ok" if ok else "err")
        self.after(350, lambda: self._trainer_refresh(force=True))

    def _trainer_home_hint_once(self):
        """注入成功后的唤出提示只出现一次，标记写进配置。"""
        if self.cfg.get("trainer_home_hint_seen"):
            return
        self.cfg["trainer_home_hint_seen"] = True
        try:
            self.save_cfg(quiet=True)
        except Exception:
            LOG.write("WARN", "保存唤出提示标记失败：" + traceback.format_exc())
        self.after(150, self._show_trainer_home_hint)

    def _show_trainer_home_hint(self):
        try:
            if getattr(self, "_closing", False):
                return
        except Exception:
            pass
        if "--test-show" in sys.argv:
            # 自动截图/自动验收不需要这层一次性引导，避免遮挡页面证据。
            return
        dlg = tk.Toplevel(self)
        dlg.title("Victory 修改器已就绪")
        dlg.configure(bg=BG2)
        dlg.transient(self)
        dlg.attributes("-topmost", True)
        dlg.resizable(False, False)
        try:
            dlg.grab_set()
        except Exception:
            pass
        self._center_popup(dlg, 520, 250)
        key = self._trainer_hotkey_name()
        tk.Label(dlg, text=f"进入游戏后按 {key} 唤出面板", bg=BG2, fg=ACCENT2,
                 font=font(12, True), anchor="w").pack(fill="x", padx=22, pady=(18, 8))
        tk.Label(
            dlg,
            text=f"修改器已经在游戏里生效。\n"
                 f"· 按 {key} 打开或收起面板，面板内也可以按 Esc 收起；\n"
                 f"· 这个提示框直接按回车就能关掉。\n"
                 f"· 想换键：启动器「修改器」页的「呼出热键」。",
            bg=BG2, fg=TXT2, font=font(9.5), anchor="w", justify="left",
            wraplength=470).pack(fill="x", padx=22)
        row = tk.Frame(dlg, bg=BG2)
        row.pack(fill="x", padx=22, pady=(16, 0))

        def close(_event=None):
            try:
                dlg.grab_release()
            except Exception:
                pass
            dlg.destroy()

        RButton(row, "知道了（回车）", close, width=150, height=34,
                style="primary", f=font(9, True)).pack(side="right")
        tk.Label(row, text="回车 / Esc 关闭", bg=BG2, fg=TXT3,
                 font=font(8)).pack(side="left", pady=(10, 0))
        dlg.bind("<Return>", close)
        dlg.bind("<KP_Enter>", close)
        dlg.bind("<Escape>", close)
        dlg.protocol("WM_DELETE_WINDOW", close)
        try:
            dlg.focus_force()
        except Exception:
            pass

    def _trainer_auto_loop(self):
        """2.5 秒一轮：页面开着就刷新列表；开关打开时后台自动挂载。"""
        try:
            if getattr(self, "_closing", False):
                return
            auto = bool(self.cfg.get("trainer_auto_inject", True))
            page_open = (getattr(self, "current_page", None) == "trainer"
                         and hasattr(self, "trainer_targets_body"))
            if not page_open and not auto:
                return
            engine = self._trainer_engine()
            if not engine.available():
                return
            if page_open:
                targets = self._trainer_refresh()
            else:
                targets = engine.targets()
            if targets and auto:
                self._trainer_auto_consider(targets)
        except Exception:
            LOG.write("WARN", "修改器自动识别循环失败：" + traceback.format_exc())
        finally:
            if not getattr(self, "_closing", False):
                self.after(2500, self._trainer_auto_loop)

    def _trainer_auto_consider(self, targets):
        if not bool(self.cfg.get("trainer_auto_inject", True)):
            return
        if not targets or int(getattr(self, "_trainer_attaching", 0) or 0):
            return
        state = getattr(self, "_trainer_auto_state", None)
        if state is None:
            state = {}
            self._trainer_auto_state = state
        pids = {int(t["pid"]) for t in targets}
        for pid in list(state):
            if pid not in pids:
                state.pop(pid, None)

        game_pid = int(getattr(self, "_game_pid", 0) or 0)
        target = next((t for t in targets if int(t["pid"]) == game_pid), None)
        if target is None:
            target = max(targets, key=lambda v: int(v.get("area") or 0))
        pid = int(target["pid"])
        if target.get("injected"):
            state.pop(pid, None)
            return
        now = time.monotonic()
        st = state.get(pid)
        if st is None:
            state[pid] = {"first": now, "next": now + 0.8, "attempts": 0}
            self._trainer_set_action(f"已识别 PID {pid}，正在自动挂载…", TXT2)
            return
        if st.get("gave_up") or now < float(st.get("next") or 0):
            return
        attempts = int(st.get("attempts") or 0)
        if attempts >= 5:
            # 不再放弃：下一轮重新计数，窗口一直在就继续尝试。
            state[pid] = {"first": now, "next": now + 30.0, "attempts": 0}
            self._trainer_set_action(
                f"PID {pid} 连续 5 次未成功，30 秒后自动重试。", GOLD)
            self.log(f"修改器自动挂载：PID {pid} 连续失败 5 次，30 秒后重试。", "warn")
            return
        st["attempts"] = attempts + 1
        st["next"] = now + min(30.0, 8.0 * (attempts + 1))
        self._trainer_set_action(f"自动挂载 PID {pid}（第 {attempts + 1}/5 次）…", TXT2)
        self._trainer_attach(pid, auto=True)

    def _trainer_auto_after_window(self, pid):
        """游戏窗口出现时只记一条日志；实际的轮询在 _trainer_auto_loop。"""
        try:
            engine = self._trainer_engine()
            if engine.available():
                self.log("修改器：检测到游戏窗口，开始自动挂载。", "dim")
        except Exception:
            LOG.write("WARN", "修改器自动挂载提示失败：" + traceback.format_exc())

    # 页面：成就

    def _achievement_book(self):
        book = getattr(self, "_ach_book_obj", None)
        if book is None:
            roots = [self.root_dir / "logs"]
            try:
                go = str((self.info.exe.parent if getattr(self, "info", None) and self.info.exe else "") or "")
                if go:
                    roots.append(Path(go))
            except Exception:
                pass
            book = achievements.AchievementBook(self.data_root, tuple(roots))
            self._ach_book_obj = book
        return book

    def _page_achievements(self, f: tk.Frame):
        card = Card(f, "成就进度")
        card.pack(fill="x")
        head = tk.Frame(card.body, bg=BG2)
        head.pack(fill="x")
        self.ach_stats_lbl = tk.Label(head, text="正在读取本地成就…", bg=BG2, fg=TXT,
                                      font=font(13, True), anchor="w")
        self.ach_stats_lbl.pack(side="left")
        RButton(head, "刷新成就", self.refresh_achievements, width=120, height=32,
                style="secondary", f=font(9)).pack(side="right")
        self.ach_bar = tk.Canvas(card.body, height=8, bg=BG3, highlightthickness=0, bd=0)
        self.ach_bar.pack(fill="x", pady=(10, 0))
        self.ach_note = tk.Label(card.body, text="从 data/achievements.json 与 logs/*.log 读取，"
                                                   "支持 [CGBJ]/[VICTORY-NVIDIA] 等成就标记。",
                                 bg=BG2, fg=TXT3, font=font(8.5), anchor="w", justify="left",
                                 wraplength=830)
        self.ach_note.pack(fill="x", pady=(6, 0))

        card2 = Card(f, "成就列表", "已完成 / 进行中 / 未解锁")
        card2.pack(fill="both", expand=True, pady=10)
        self.ach_body = tk.Frame(card2.body, bg=BG2)
        self.ach_body.pack(fill="both", expand=True)
        self._ach_rows = []
        self.after(16, self._render_achievements)

    def refresh_achievements(self):
        self.ach_note.configure(text="正在扫描本地日志…", fg=TXT3)

        def work():
            return self._achievement_book().refresh()

        def done(new):
            self._render_achievements()
            self.log(f"成就扫描完成：新增/更新 {int(new or 0)} 条。", "ok" if new else "dim")

        self.run_bg(work, done)

    def _render_achievements(self):
        try:
            book = self._achievement_book()
            entries = book.entries()
            stats = book.stats(entries)
        except Exception as e:
            self.ach_stats_lbl.configure(text=f"成就目录读取失败：{e}", fg=RED)
            return
        self.ach_stats_lbl.configure(
            text=f"{stats['done']} / {stats['total']} 已完成　·　{stats['points']} / {stats['max_points']} 分　·　{stats['percent']}%",
            fg=GOLD if stats["done"] else TXT)
        try:
            w = max(1, self.ach_bar.winfo_width())
            self.ach_bar.delete("all")
            self.ach_bar.create_rectangle(0, 0, w, 8, fill=BG3, outline="")
            self.ach_bar.create_rectangle(0, 0, int(w * min(100, stats["percent"]) / 100), 8,
                                          fill=GOLD, outline="")
        except Exception:
            pass
        for w in self.ach_body.winfo_children():
            w.destroy()
        self._ach_rows = []
        # 已解锁优先，其次进行中，再按目录顺序。
        entries.sort(key=lambda e: (not e["unlocked"], e["percent"] <= 0, e["id"]))
        # 每行从 8 个控件压到 5 个（圆点并入名称、分数与百分比合并），
        # 每帧只建 4 条并让出 16ms；55 条也不会再让主线程连续卡顿。
        token = int(getattr(self, "_ach_render_token", 0) or 0) + 1
        self._ach_render_token = token

        def finish():
            if token != getattr(self, "_ach_render_token", 0):
                return
            try:
                if not self.ach_body.winfo_exists():
                    return
                if not entries:
                    tk.Label(self.ach_body,
                             text="还没有成就数据。先启动一次游戏，再点“刷新成就”。",
                             bg=BG2, fg=TXT3, font=font(9)).pack(anchor="w", pady=12)
                self.ach_note.configure(
                    text=("最后扫描：" + (stats.get("updated") or "尚未扫描") +
                          "　·　只读取本地日志，解锁判定为进度 100% 或显式 unlocked。"),
                    fg=TXT3)
            except Exception:
                pass

        def add_chunk(start: int):
            if token != getattr(self, "_ach_render_token", 0):
                return
            try:
                if not self.ach_body.winfo_exists():
                    return
            except Exception:
                return
            end = min(len(entries), start + 4)
            for e in entries[start:end]:
                done = bool(e["unlocked"])
                pct = int(e["percent"] or 0)
                row = tk.Frame(self.ach_body, bg=BG2, highlightthickness=1,
                               highlightbackground="#2a3142" if not done else "#5b4a22")
                row.pack(fill="x", pady=3)
                name = tk.Label(
                    row,
                    text=("● ★ " if done else ("● " if pct else "○ ")) + str(e["name"]),
                    bg=BG2, fg=GOLD if done else (TXT if pct else TXT2),
                    font=font(9.5, done), anchor="w", width=27)
                name.pack(side="left", padx=(8, 0))
                desc = tk.Label(row, text=str(e.get("description") or ""), bg=BG2, fg=TXT3,
                                font=font(8.5), anchor="w", justify="left", wraplength=410)
                desc.pack(side="left", fill="x", expand=True, padx=(4, 8))
                bar = tk.Canvas(row, width=110, height=8, bg=BG3,
                                highlightthickness=0, bd=0)
                bar.pack(side="right", padx=(0, 8))
                bar.create_rectangle(0, 0, int(110 * pct / 100), 8,
                                     fill=GOLD if done else ACCENT, outline="")
                tk.Label(row, text=f"{int(e.get('points') or 0)} 分  {100 if done else pct}%",
                         bg=BG2, fg=GOLD if done else TXT3, font=mono(8), width=11,
                         anchor="e").pack(side="right", padx=(0, 4))
                self._ach_rows.append((e, row))
            if end < len(entries):
                try:
                    self.after(16, lambda n=end: add_chunk(n))
                except Exception:
                    pass
            else:
                finish()

        if entries:
            add_chunk(0)
        else:
            finish()

    # 页面：键位

    def _page_keys(self, f: tk.Frame):
        # 整页交给 SmoothScrollHost 做竖向滚动，这里不再套 Canvas/横向条。
        card = Card(f, "启动器快捷键", "")
        card.pack(fill="x")
        hk = self.keys.get("hotkeys", {})
        self.hk_vars = {}
        grid = tk.Frame(card.body, bg=BG2)
        grid.pack(fill="x")
        for i, (k, label) in enumerate((("launch", "启动游戏"), ("check", "检测"),
                                        ("save", "注入存档"))):
            tk.Label(grid, text=label, bg=BG2, fg=TXT3, font=font(9), width=8, anchor="w")\
                .grid(row=0, column=i * 2, sticky="w")
            var = tk.StringVar(value=hk.get(k, core.DEFAULT_KEYS["hotkeys"][k]))
            self.hk_vars[k] = var
            cb = ttk.Combobox(grid, textvariable=var, values=core.HOTKEY_OPTIONS, width=8,
                              state="readonly")
            cb.grid(row=0, column=i * 2 + 1, sticky="w", padx=(0, 10))

        card2 = Card(f, "游戏键位映射", "")
        card2.pack(fill="x", pady=10)
        inner = tk.Frame(card2.body, bg=BG2)
        inner.pack(fill="both", expand=True)
        self.gk_vars = {}
        # 鼠标单独放实验性卡片；这里只留手柄/键盘映射。
        items = [(k, v) for k, v in core.DEFAULT_KEYS["game"].items()
                 if k not in ("开火", "瞄准")]
        for idx, (k, v) in enumerate(items):
            col, row = divmod(idx, 4)
            button = core.BUTTON_LABELS.get(core._ENGINE_ACTION.get(k), core._ENGINE_ACTION.get(k, ""))
            tk.Label(inner, text=f"{k} · {button}", bg=BG2, fg=TXT3, font=mono(8), width=17, anchor="w")\
                .grid(row=row, column=col * 2, sticky="w", pady=1)
            cur = self.keys.get("game", {}).get(k, v)
            var = tk.StringVar(value=VK_DISPLAY.get(cur, cur))
            self.gk_vars[k] = var
            cb = ttk.Combobox(inner, textvariable=var, width=10,
                              values=[VK_DISPLAY.get(x, x) for x in core.VK_OPTIONS],
                              state="readonly")
            cb.grid(row=row, column=col * 2 + 1, sticky="w", padx=(0, 12), pady=1)

        bottom = tk.Frame(card2.body, bg=BG2)
        bottom.pack(fill="x", pady=(10, 0))
        self.var_pass_keys = tk.BooleanVar(value=True)
        tk.Label(bottom, text="启动时强制同步：启动器键位 = 引擎输入 = 游戏内键帽贴图",
                 bg=BG2, fg=TXT2, font=font(9), anchor="w").pack(side="left")
        RButton(bottom, "保存键位", self.save_keys, width=120, height=34, style="primary")\
            .pack(side="right")
        RButton(bottom, "恢复默认", self.reset_keys, width=110, height=34, style="ghost")\
            .pack(side="right", padx=8)
        tk.Label(card2.body, bg=BG2, fg=TXT3, font=font(9), justify="left", anchor="w",
                 wraplength=830,
                 text="每行显示“动作 · 真实手柄输入”，右侧是你实际要按的键。"
                      "保存后由同一份绑定表同时生成引擎 keymap 和全部 16 个 HUD 键帽。"
                      "不允许重复键、死键或只替换一部分贴图；改键后重新启动游戏生效。").pack(fill="x", pady=(6, 0))

        # 鼠标/键盘单独一张卡：输入层已编进运行时，不再替换 exe
        m = self.cfg.setdefault("mouse", {})
        mouse_card = Card(f, "鼠标 / GTA 键位（已内置到所有分支）", "")
        mouse_card.pack(fill="x", pady=(10, 0))
        top = tk.Frame(mouse_card.body, bg=BG2)
        top.pack(fill="x")
        self.var_mouse_enabled = tk.BooleanVar(value=bool(m.get("enabled", True)))
        tk.Checkbutton(top, text="启用鼠标视角 / 菜单控制", variable=self.var_mouse_enabled,
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), highlightthickness=0, bd=0)\
            .pack(side="left")
        self.var_mouse_toggle = tk.BooleanVar(value=bool(m.get("toggle", True)))
        tk.Checkbutton(top, text="中键切换相机/菜单", variable=self.var_mouse_toggle,
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), highlightthickness=0, bd=0)\
            .pack(side="left", padx=16)
        self.var_mouse_kbm = tk.BooleanVar(value=bool(m.get("kbm_gta", True)))
        tk.Checkbutton(top, text="GTA 键位（WASD + 鼠标）", variable=self.var_mouse_kbm,
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), highlightthickness=0, bd=0)\
            .pack(side="left", padx=(0, 16))
        self.var_pc_keycaps = tk.BooleanVar(value=bool(m.get("pc_keycaps", True)))
        tk.Checkbutton(top, text="添加 PC 键帽（默认开启）", variable=self.var_pc_keycaps,
                       bg=BG2, fg=TXT2, selectcolor=BG3, activebackground=BG2,
                       activeforeground=TXT, font=font(9), highlightthickness=0, bd=0)\
            .pack(side="left")

        row2 = tk.Frame(mouse_card.body, bg=BG2)
        row2.pack(fill="x", pady=(6, 0))
        self.var_mouse_sens = tk.DoubleVar(value=float(m.get("sens", 0.080) or 0.080))
        self.mouse_sens_lbl = tk.Label(row2, text=f"相机灵敏度 {self.var_mouse_sens.get():.3f}",
                                       bg=BG2, fg=TXT3, font=mono(8))
        self.mouse_sens_lbl.pack(side="left")
        tk.Scale(row2, from_=0.005, to=5.0, resolution=0.005, orient="horizontal",
                 variable=self.var_mouse_sens, showvalue=0, length=180,
                 bg=ACCENT, fg=TXT, troughcolor="#ff7ab5", highlightthickness=0, bd=0,
                 sliderrelief="flat", activebackground="#ff5aa4",
                 command=lambda v: self.mouse_sens_lbl.configure(
                     text=f"相机灵敏度 {float(v):.3f}")).pack(side="left", padx=(6, 18))

        self.var_mouse_menu_sens = tk.DoubleVar(
            value=float(m.get("menu_sens", 0.200) or 0.200))
        self.mouse_menu_lbl = tk.Label(
            row2, text=f"菜单灵敏度 {self.var_mouse_menu_sens.get():.3f}",
            bg=BG2, fg=TXT3, font=mono(8))
        self.mouse_menu_lbl.pack(side="left")
        tk.Scale(row2, from_=0.02, to=5.0, resolution=0.01, orient="horizontal",
                 variable=self.var_mouse_menu_sens, showvalue=0, length=160,
                 bg=ACCENT, fg=TXT, troughcolor="#ff7ab5", highlightthickness=0, bd=0,
                 sliderrelief="flat", activebackground="#ff5aa4",
                 command=lambda v: self.mouse_menu_lbl.configure(
                     text=f"菜单灵敏度 {float(v):.3f}")).pack(side="left", padx=(6, 0))

        # 全局解锁鼠标：RegisterHotKey 实际注册到 Windows，不是 Tk 局部绑定。
        # F1-F12 逐个试注册；失败就是被系统/其它程序占用，不谎报“已启用”。
        unlock_row = tk.Frame(mouse_card.body, bg=BG2)
        unlock_row.pack(fill="x", pady=(8, 0))
        tk.Label(unlock_row, text="全局解锁鼠标锁定", bg=BG2, fg=TXT3,
                 font=font(9)).pack(side="left")
        self.var_unlock_hotkey = tk.StringVar(value=str(m.get("unlock_hotkey") or "F10"))
        unlock_cb = ttk.Combobox(unlock_row, textvariable=self.var_unlock_hotkey,
                                 values=global_hotkey.key_options(), width=7,
                                 state="readonly")
        unlock_cb.pack(side="left", padx=(8, 6))
        unlock_cb.bind("<<ComboboxSelected>>", lambda e: self._unlock_key_changed())
        self._wheel_guard(unlock_cb)
        self.global_hk_btn = RButton(unlock_row, "启用全局解锁",
                                     self._toggle_global_unlock, width=140, height=30,
                                     style="secondary", f=font(9))
        self.global_hk_btn.pack(side="left")
        self.global_hk_lbl = tk.Label(unlock_row, text="未启用", bg=BG2, fg=TXT3,
                                      font=font(8.5), anchor="w")
        self.global_hk_lbl.pack(side="left", padx=(10, 0))
        tk.Label(mouse_card.body,
                 text="按 F10：释放鼠标裁剪并显示光标，把启动器切到前台；游戏失去前台后"
                      "停止捕获/居中，短守护覆盖 WM_MOVE/WM_SIZE 的重新捕获，点游戏画面恢复。"
                      "F10 被其它程序占用时会改用低级键盘钩子；F5-F8 是启动器内快捷键，"
                      "不占用全局。",
                 bg=BG2, fg=TXT3, font=font(8), anchor="w", justify="left",
                 wraplength=900).pack(fill="x", pady=(3, 0))

        row = tk.Frame(mouse_card.body, bg=BG2)
        row.pack(fill="x")
        RButton(row, "保存鼠标/键位设置", self.save_mouse, width=170, height=34,
                style="primary", f=font(9, True)).pack(side="right")
        RButton(row, "恢复旧版误覆盖的原层", self.mouse_restore, width=178, height=34,
                style="ghost", f=font(9)).pack(side="left")
        self.after(200, self._restore_global_unlock)

    # 页面：设置

    def _toggle_warm_cfg(self):
        on = bool(self.var_warmcfg.get())
        self.cfg["warm_skip"] = not on
        save_json(app_dir() / "config.json", self.cfg)
        self.log("启动前着色器缓存确认：" + ("开" if on else "关（不再提醒）"), "dim")

    def _toggle_win10_cfg(self):
        on = bool(self.var_win10.get())
        self.cfg["win10_compat"] = "on" if on else "off"
        save_json(app_dir() / "config.json", self.cfg)
        self.log("Windows 10 兼容模式：" + ("开" if on else "关"), "dim")

    def _page_settings(self, f: tk.Frame):
        # 左栏放运行时/行为/维护，右栏放“记住的选择”，两栏高度比较匀。
        f.grid_rowconfigure(0, weight=1)
        f.grid_columnconfigure(0, weight=1, uniform="set")
        f.grid_columnconfigure(1, weight=1, uniform="set")
        left = tk.Frame(f, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        right = tk.Frame(f, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")

        card0 = Card(left, "当前运行时")
        card0.pack(fill="x")
        self.set_acc_lbl = tk.Label(card0.body, text="单机版：所有功能都在本机完成，不需要联网。",
                                    bg=BG2, fg=TXT2, font=font(9), anchor="w",
                                    justify="left", wraplength=440)
        self.set_acc_lbl.pack(fill="x")
        lrow = tk.Frame(card0.body, bg=BG2)
        lrow.pack(fill="x", pady=(6, 0))
        tk.Label(lrow, text="当前分支：", bg=BG2, fg=TXT3, font=font(9)).pack(side="left")
        self.set_layer_lbl = tk.Label(lrow, text="RTX 调优版", bg=BG2, fg=TXT2,
                                      font=font(9), anchor="w")
        self.set_layer_lbl.pack(side="left")

        card = Card(left, "行为", "")
        card.pack(fill="x")
        self.var_auto = tk.BooleanVar(value=bool(self.cfg.get("auto_detect", True)))
        tk.Checkbutton(card.body, text="打开启动器时自动检测一次游戏目录",
                       variable=self.var_auto, bg=BG2, fg=TXT2, selectcolor=BG3,
                       activebackground=BG2, activeforeground=TXT, font=font(9),
                       highlightthickness=0, bd=0).pack(anchor="w")
        self.var_warmcfg = tk.BooleanVar(value=not bool(self.cfg.get("warm_skip")))
        tk.Checkbutton(card.body, text="启动前先确认着色器缓存（取消勾选 = 不再提醒，直接进游戏）",
                       variable=self.var_warmcfg, command=self._toggle_warm_cfg,
                       bg=BG2, fg=TXT2, selectcolor=BG3,
                       activebackground=BG2, activeforeground=TXT, font=font(9),
                       highlightthickness=0, bd=0).pack(anchor="w", pady=(8, 0))
        self.var_win10 = tk.BooleanVar(
            value=(self.cfg.get("win10_compat") != "off"
                   and (self.cfg.get("win10_compat") == "on" or core.is_win10())))
        tk.Checkbutton(card.body, text="Windows 10 兼容模式（1080p 窗口 + 关闭全屏优化，减少黑屏/卡顿）",
                       variable=self.var_win10, command=self._toggle_win10_cfg,
                       bg=BG2, fg=TXT2, selectcolor=BG3,
                       activebackground=BG2, activeforeground=TXT, font=font(9),
                       highlightthickness=0, bd=0).pack(anchor="w", pady=(8, 0))

        card2 = Card(left, "维护", "")
        card2.pack(fill="x", pady=10)
        row1 = tk.Frame(card2.body, bg=BG2)
        row1.pack(fill="x")
        RButton(row1, "打开日志目录", lambda: self.open_path(app_dir() / "logs"), width=136,
                height=34, style="ghost").pack(side="left")
        RButton(row1, "打开存档目录", lambda: self.open_path(saves_root(self.data_root)),
                width=136, height=34, style="ghost").pack(side="left", padx=8)
        RButton(row1, "清空着色器缓存", self.clear_cache, width=154, height=34,
                style="danger").pack(side="right")
        row2 = tk.Frame(card2.body, bg=BG2)
        row2.pack(fill="x", pady=(8, 0))
        RButton(row2, "重新查找旧存档和配置", self.rescan_user_data, width=200,
                height=32, style="ghost", f=font(9)).pack(side="left")
        row3 = tk.Frame(card2.body, bg=BG2)
        row3.pack(fill="x", pady=(8, 0))
        RButton(row3, "导出诊断报告", self.export_diagnosis, width=132, height=32,
                style="ghost", f=font(9)).pack(side="left")
        RButton(row3, "运行库自检 / 修复", lambda: self.fix_runtime(), width=156,
                height=32, style="secondary", f=font(9)).pack(side="left", padx=8)
        self.data_path_lbl = tk.Label(card2.body, text=self._data_path_text(), bg=BG2, fg=TXT3,
                                     font=font(8.5), anchor="w", justify="left",
                                     wraplength=440)
        self.data_path_lbl.pack(fill="x", pady=(10, 0))

        # 「记住的选择」：V1.7.1 有一堆“记住我的选择”，但没有任何地方能取消，
        # 用户被记住的全屏/跳过提醒/关闭方式会一直生效。这里集中显示 + 一键忘记。
        card3 = Card(right, "记住的选择", "点「忘记」后，下次启动会重新询问")
        card3.pack(fill="both", expand=True)
        self.mem_lbl = tk.Label(card3.body, text=self._memory_text(), bg=BG2, fg=TXT2,
                                font=font(9), anchor="w", justify="left", wraplength=440)
        self.mem_lbl.pack(fill="x")
        mr = tk.Frame(card3.body, bg=BG2)
        mr.pack(fill="x", pady=(8, 0))
        RButton(mr, "忘记已记住的选择", self.forget_memory, width=178, height=32,
                style="danger", f=font(9)).pack(side="left")
        tk.Label(mr, text="存档 / 键位 / 游戏目录不受影响", bg=BG2, fg=TXT3,
                 font=font(8.5)).pack(side="left", padx=8)



    MEMORY_KEYS = ("fullscreen_mode", "warm_skip", "ssd_skip", "close_action")

    def _memory_text(self) -> str:
        """把“被记住的东西”说清楚，别让用户只看到几个开关。"""
        fs = {"fullscreen": "全屏", "windowed": "窗口"}.get(
            str(self.cfg.get("fullscreen_mode") or "ask").lower(), "每次询问")
        warm = "已关掉提醒" if self.cfg.get("warm_skip") else "每次询问"
        ssd = "已关掉提醒" if self.cfg.get("ssd_skip") else "每次询问"
        close = {"exit": "直接退出", "tray": "隐藏到托盘"}.get(
            str(self.cfg.get("close_action") or "").lower(), "每次询问")
        return (f"全屏：{fs}　·　没缓存时：{warm}\n"
                f"机械盘提示：{ssd}　·　点关闭：{close}")

    def _refresh_memory(self):
        lbl = getattr(self, "mem_lbl", None)
        if lbl is not None:
            try:
                lbl.configure(text=self._memory_text())
            except Exception:
                pass

    def forget_memory(self):
        """忘掉所有“下次不再问”的选择，并立刻反映到界面和配置里。"""
        if not messagebox.askyesno(
                "忘记已记住的选择",
                "会把下面这些重置成“每次询问”：\n\n"
                "· 启动时全屏 / 窗口\n"
                "· 没有着色器缓存时的提醒\n"
                "· 机械盘（HDD）提示\n"
                "· 点关闭时的行为\n\n"
                "存档、键位、游戏目录都不会动。继续？",
                parent=self):
            return
        self.cfg["fullscreen_mode"] = "ask"
        self.cfg["warm_skip"] = False
        self.cfg["ssd_skip"] = False
        self.cfg["close_action"] = ""
        try:
            if hasattr(self, "var_warmcfg"):
                self.var_warmcfg.set(True)
        except Exception:
            pass
        save_json(app_dir() / "config.json", self.cfg)
        try:
            self._mirror_data()
        except Exception:
            pass
        self._refresh_memory()
        self.log("已忘记记住的选择：全屏、缓存提醒、机械盘提示、关闭行为都回到“每次询问”。", "ok")

    def export_diagnosis(self) -> Optional[Path]:
        """把运行库、上次启动、日志摘要、系统信息打成一份 txt，省去“自己去看 logs”。"""
        import platform
        try:
            out_dir = self.root_dir / "logs"
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"diagnose_{now_stamp()}.txt"
            rt = self.rt_report(refresh=True)
            last = load_json(out_dir / "last_launch.json", {}) or {}
            diag = {}
            try:
                logp = getattr(self, "_last_run_log", None) or last.get("run_log")
                if logp:
                    diag = parse_victory_log(logp)
            except Exception:
                pass
            hw = getattr(self, "_hw_cache", {}) or {}
            lines = [
                f"{BRAND_NAME} {APP_VERSION} 诊断报告",
                f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                "",
                "== 系统 ==",
                f"OS：{platform.platform()}",
                f"Python：{sys.version.split()[0]}  frozen={bool(getattr(sys, 'frozen', False))}",
                f"DPI：{self.winfo_fpixels('1i'):.0f}  UI_SCALE={UI_SCALE}  FONT_SCALE={FONT_SCALE}",
                f"启动器目录：{app_dir()}",
                f"便携根目录：{self.root_dir}",
                f"用户数据目录：{self.data_root}",
                "",
                "== 运行库 ==",
                json.dumps({k: rt.get(k) for k in
                            ("ok", "summary", "exe", "core", "layers_dll",
                             "vcruntime", "msvcp140", "cache_writable", "data_writable",
                             "problems")}, ensure_ascii=False, indent=2),
                "",
                "== 最后一次启动 ==",
                json.dumps(last, ensure_ascii=False, indent=2) if last else "（没有记录）",
                "",
                "== 最后一次移植层日志判断 ==",
                f"分类：{diag.get('exit_category')}  判定：{diag.get('title')}",
                f"建议：{diag.get('advice')}",
                "原文：",
                (diag.get("excerpt") or diag.get("tail") or "（无）"),
                "",
                "== 硬件体检（如果有） ==",
                json.dumps(hw, ensure_ascii=False, indent=2) if hw else "（还没体检）",
            ]
            text = friendly_net_text("\n".join(str(x) for x in lines))
            # utf-8-sig：记事本直接双击不会把中文显示成乱码
            out.write_text(text, encoding="utf-8-sig")
            try:
                self.clipboard_clear()
                self.clipboard_append(str(out))
            except Exception:
                pass
            self.log(f"诊断报告已导出（路径已复制）：{out}", "ok")
            try:
                os.startfile(long_path(out_dir))
            except Exception:
                pass
            return out
        except Exception as exc:
            detail = traceback.format_exc()
            LOG.write("ERR", "导出诊断失败：" + detail)
            # 不再把整段 traceback 甩给用户；日志里保留完整堆栈，弹窗只给可读原因。
            messagebox.showerror(
                "导出诊断失败",
                f"无法写出诊断报告：{type(exc).__name__}: {exc}\n\n"
                f"完整堆栈已写入日志：{getattr(LOG, 'path', 'logs')}\n"
                "可以先把 logs 目录打包发我，或点“打开日志目录”查看。",
                parent=self,
            )
            return None

    def _data_path_text(self) -> str:
        # 只读缓存，不在 UI 线程扫描存档树；真实文件数由后台 overview 回填。
        view = getattr(self, "_save_last", None)
        if not view:
            return f"用户数据目录：{self.data_root}"
        try:
            files = int(view.get("files") or 0)
            suffix = f"（{files} 个存档文件）" if files else "（当前还没有存档）"
        except Exception:
            suffix = ""
        return f"用户数据目录：{self.data_root}{suffix}"

    def rescan_user_data(self):
        prev = str(self.data_root)
        self.data_path_lbl.configure(text=f"正在查找旧存档和配置…（当前 {prev}）", fg=GOLD)

        def work():
            return core.discover_user_data(self.root_dir)

        def done(info):
            if not info:
                self.data_path_lbl.configure(
                    text=f"{self._data_path_text()}；没有找到其他旧目录。", fg=TXT3)
                self.log("重新查找：没有找到其他旧存档目录。", "warn")
                return
            root = Path(info["root"])
            if str(root.resolve()) != prev:
                self.data_root = root
                self.cfg["data_root"] = str(root)
                # 旧配置/键位只在当前缺失时补进来，不覆盖用户已经改过的新设置。
                old_cfg = Path(info.get("cfg_dir") or root)
                for name in ("config.json", "keys.json"):
                    dst = app_dir() / name
                    src = Path(info.get("keys_file" if name == "keys.json" else "cfg_file")
                               or (old_cfg / name))
                    if not dst.is_file() and src.is_file():
                        shutil.copy2(src, dst)
                self._legacy = info
                save_json(app_dir() / "config.json", self.cfg)
                self._mirror_data()
                self._reset_save_state()
                if hasattr(self, "save_labels"):
                    self._refresh_save()
                self.log(f"已切换用户数据目录：{root}（{info.get('saves_files', 0)} 个存档文件）", "ok")
            else:
                self.log(f"用户数据目录没有变化：{root}", "info")
            self.data_path_lbl.configure(text=self._data_path_text(), fg=TXT2)

        self.run_bg(work, done)

    # Bug

    # 导航 / 日志

    def _prewarm_tick(self):
        """窗口不在前台时逐页预热，避免挂机后首次点导航卡顿。

        只在启动器没有焦点（用户切到别的窗口）或最小化时构建；用户正在
        操作启动器时不抢主线程。每页之间留 180ms，构建失败也只记日志。
        """
        self._prewarm_job = None
        if getattr(self, "_closing", False) or getattr(self, "smoke", False):
            return
        try:
            if self._auto_modal_busy() or self._game_session_active():
                self._prewarm_job = self.after(2000, self._prewarm_tick)
                return
        except Exception:
            pass
        try:
            focused = self.focus_displayof()
            active = bool(focused is not None and focused.winfo_toplevel() is self
                          and self.state() != "iconic")
        except Exception:
            active = False
        if active:
            try:
                self._prewarm_job = self.after(1500, self._prewarm_tick)
            except Exception:
                self._prewarm_job = None
            return
        order = getattr(self, "_prewarm_order", [])
        i = int(getattr(self, "_prewarm_i", 0) or 0)
        while i < len(order) and order[i] in getattr(self, "_built_pages", set()):
            i += 1
        self._prewarm_i = i
        if i >= len(order):
            return
        key = order[i]
        t0 = time.perf_counter()
        self._ensure_page(key)
        ms = (time.perf_counter() - t0) * 1000
        if ms >= 120:
            LOG.write("INFO", f"page_prewarm {key} {ms:.0f}ms")
        self._prewarm_i = i + 1
        try:
            self._prewarm_job = self.after(180, self._prewarm_tick)
        except Exception:
            self._prewarm_job = None

    def _ensure_page(self, key: str):
        """按需构建页面；重复调用只构建一次。"""
        page = self.pages[key]
        if key in getattr(self, "_built_pages", set()):
            return page
        builder = getattr(self, str(getattr(self, "_page_builders", {}).get(key, "")), None)
        if builder is None:
            return page
        t0 = time.perf_counter()
        try:
            builder(page)
        except Exception:
            LOG.write("ERR", f"构建页面 {key} 失败：\n" + traceback.format_exc())
            self.log(f"页面「{key}」构建失败，详情见 logs。", "warn")
        ms = (time.perf_counter() - t0) * 1000
        if ms >= 120:
            LOG.write("INFO", f"page_build {key} {ms:.0f}ms")
        self._built_pages.add(key)
        # 页面一建好就映射到视口上方（_park_y），Tk 会在后台按真实
        # 宽度把整页几何算完；切页时只 place 到 y=0，不再吃首次布局的
        # 200~600ms。旧实现把它 place 在 y=0 再压到当前页下面，所有页面
        # 同位置叠放，短页就会漏出旧页内容。
        try:
            active = getattr(self.scroll_host, "_active_page", None)
            if active is not page:
                page.place(x=0, y=getattr(self.scroll_host, "_park_y", -20000),
                           relwidth=1.0)
            # 只绑一次。旧实现每次 show_page 都 add="+" 一条，切页越多，
            # <Configure> 回调越多，最后每个页面尺寸变化要跑十几遍 refresh。
            page.bind("<Configure>", lambda _e: self.scroll_host._schedule_refresh())
        except Exception:
            pass
        return page

    def go(self, key: str, user: bool = False):
        for k, b in self.nav_buttons.items():
            try:
                b.theme("nav_on" if k == key else "nav")
            except Exception:
                # 按钮已经被销毁（页面重建/极端情况下窗口正在关）就跳过，别让切页跟着崩。
                pass
        # 引导层是页面内的覆盖层，用户点任何导航都视为离开引导，直接收起。
        guide = getattr(self, "_game_guide", None)
        if guide is not None:
            try:
                guide.destroy()
            except Exception:
                pass
            self._game_guide = None
        old = getattr(self, "current_page", None)
        page = self._ensure_page(key)
        t_show = time.perf_counter()
        try:
            # 只映射当前页（place），旧页 place_forget。旧实现每次
            # pack_forget()+pack() 会重算整页几何；全部 place 叠放又会让短页
            # 漏出旧页内容。单页映射兼顾切页速度和正确性。
            self.scroll_host.show_page(page)
        except Exception:
            if old and old in self.pages and old != key:
                try:
                    self.pages[old].pack_forget()
                except Exception:
                    pass
            page.pack(fill="both", expand=True)
        show_ms = (time.perf_counter() - t_show) * 1000
        if show_ms >= 120:
            LOG.write("INFO", f"page_show {key} {show_ms:.0f}ms")
        self.current_page = key
        self._page = key
        # 只在用户主动从别的页面点“画质与性能”时计数；启动/程序跳转不弹。
        if key != "video":
            self._hide_video_tip()
        elif user and old != "video":
            self.after(120, self._maybe_show_video_tip)
        try:
            self.scroll_host.set_hint(SCROLL_HINTS.get(key, ""))
        except Exception:
            pass
        try:
            # 画质页下半部分第一次向下滚时才构建；切到别的页立即撤销。
            if key == "video" and not getattr(self, "_video_lower_built", True):
                self.scroll_host.on_scroll = self._video_build_lower_from_scroll
            else:
                self.scroll_host.on_scroll = None
        except Exception:
            pass
        # V1.9.8-fix：refresh() 里带 update_idletasks，200+ 控件的页面会在
        # 点击回调里同步重算几何（设置页实测 279ms）。改为 idle 再算，
        # 点击先返回、界面先画出来；如果用户已经切走则不碰新页面。
        def _reset_scroll(k=key):
            if getattr(self, "_page", None) != k:
                return
            try:
                self.scroll_host.refresh()
                self.scroll_host.scroll_to_px(0, animate=False, present=False)
            except Exception:
                pass
        self.after_idle(_reset_scroll)
        if key == "launch":
            self.after(80, self._refresh_preheat_button)
        if key == "hw" and self._hw_cache is None:
            # 不自动体检：只有用户点“开始体检/重新体检”才跑 PowerShell。
            pass
        elif key == "save":
            self.after(60, self._refresh_save)
        elif key == "trainer":
            self.after(80, self._trainer_refresh)

    def _hide_video_tip(self):
        try:
            if getattr(self, "_video_tip_after", None):
                self.after_cancel(self._video_tip_after)
        except Exception:
            pass
        self._video_tip_after = None
        tip = getattr(self, "_video_tip", None)
        self._video_tip = None
        if tip is not None:
            try:
                tip.destroy()
            except Exception:
                pass

    def _maybe_show_video_tip(self):
        """画质页前 3 次进入时的浮层提示：不抢焦点、不 grab、4.8 秒自动消失。"""
        if getattr(self, "current_page", "") != "video":
            return
        tips = self.cfg.get("ui_tips")
        if not isinstance(tips, dict):
            tips = {}
            self.cfg["ui_tips"] = tips
        try:
            count = int(tips.get("video_scroll", 0) or 0)
        except Exception:
            count = 0
        if count >= 3:
            return
        tips["video_scroll"] = count + 1
        try:
            self.save_cfg(quiet=True)
        except Exception:
            pass
        self._hide_video_tip()
        holder = self._page_holder
        # 贴页面右上角：醒目但只占一小块，不挡导航/滚动条，也不抓输入焦点。
        tip = tk.Frame(holder, bg=BG3, highlightbackground=ACCENT, highlightthickness=2,
                       bd=0)
        tk.Frame(tip, bg=ACCENT, width=4).pack(side="left", fill="y")
        body = tk.Frame(tip, bg=BG3)
        body.pack(side="left", fill="both", expand=True, padx=(10, 10), pady=8)
        top = tk.Frame(body, bg=BG3)
        top.pack(fill="x")
        tk.Label(top, text="↓", bg=BG3, fg=ACCENT, font=font(16, True)).pack(side="left")
        tk.Label(top, text="本页下面还有功能", bg=BG3, fg=TXT, font=font(10, True)).pack(
            side="left", padx=(4, 0))
        close = tk.Label(top, text="×", bg=BG3, fg=TXT3, font=font(10, True),
                         cursor="hand2")
        close.pack(side="right")
        tk.Label(body, text="帧生成、LSFG 3.2.2、Win10 优化都在下方，继续向下滚动查看。",
                 bg=BG3, fg=TXT2, font=font(8.5), anchor="w", justify="left",
                 wraplength=330).pack(fill="x", pady=(3, 0))
        for widget in (tip, body, top, close):
            widget.bind("<Button-1>", lambda e: self._hide_video_tip())
        for child in body.winfo_children():
            try:
                child.bind("<Button-1>", lambda e: self._hide_video_tip())
            except Exception:
                pass
        tip.place(relx=0.985, y=10, anchor="ne")
        tip.lift()
        self._video_tip = tip
        self._video_tip_after = self.after(4800, self._hide_video_tip)

    def log(self, text: str, level: str = "info"):
        text = friendly_net_text(text)
        LOG.write("INFO" if level in ("info", "ok", "accent") else level.upper(), text)
        self.ui_q.put((text, level))

    def _ui_watchdog_loop(self):
        """独立线程看门狗：主线程 2 秒不跳就把所有线程栈落到 logs。"""
        last = -1
        while not getattr(self, "_closing", False):
            time.sleep(0.5)
            beat = int(getattr(self, "_ui_beat", 0))
            if beat != last:
                last = beat
                continue
            idle = time.time() - float(getattr(self, "_ui_beat_at", time.time()))
            if idle < 2.0:
                continue
            if time.time() - float(getattr(self, "_ui_stall_dump_at", 0.0)) < 15.0:
                continue
            self._ui_stall_dump_at = time.time()
            try:
                out_dir = app_dir() / "logs"
                out_dir.mkdir(parents=True, exist_ok=True)
                path = out_dir / f"ui_stall_{now_stamp()}_{os.getpid()}.log"
                lines = [f"UI stall {idle:.2f}s at {time.strftime('%Y-%m-%d %H:%M:%S')}",
                         f"pid={os.getpid()} version={APP_VERSION}", ""]
                frames = sys._current_frames()
                for tid, frame in frames.items():
                    lines.append(f"--- thread {tid} ---")
                    lines.extend(traceback.format_stack(frame))
                    lines.append("")
                path.write_text("\n".join(lines), encoding="utf-8")
            except Exception:
                pass

    def _grab_guard(self):
        """模态抓取看门狗。

        历史上出现过多次"弹窗之后整个界面点不动、右键也没反应、只能任务
        管理器"：某个 Toplevel 拿着 grab，但它已经销毁、被隐藏，或者被置顶
        的主窗整个盖住。这里每 1.5 秒检查一次，发现抢不到输入就把它拉回
        前台；真拉不回来就释放 grab，保证主窗一定能操作。
        """
        try:
            if getattr(self, "_closing", False):
                return
        except Exception:
            pass
        holder = None
        try:
            holder = self.grab_current()
        except Exception:
            holder = None
        if holder is not None and holder is not self:
            alive = True
            try:
                alive = bool(holder.winfo_exists()) and bool(holder.winfo_viewable())
            except Exception:
                alive = False
            if not alive:
                try:
                    holder.grab_release()
                except Exception:
                    pass
                try:
                    self.grab_release()
                except Exception:
                    pass
                LOG.write("WARN", "grab 看门狗：模态窗已不可见，已释放抓取")
            else:
                # 窗口还在，但焦点不在它身上：多半被置顶的主窗盖住了，
                # 此时用户点任何地方都会被 grab 吃掉。
                try:
                    focused = holder.focus_displayof()
                except Exception:
                    focused = None
                if focused is None:
                    try:
                        holder.lift()
                        holder.attributes("-topmost", True)
                        holder.focus_force()
                    except Exception:
                        try:
                            holder.grab_release()
                        except Exception:
                            pass
                        LOG.write("WARN", "grab 看门狗：拉不回前台，已释放抓取")
        try:
            self.after(1500, self._grab_guard)
        except Exception:
            pass

    def _pump(self):
        if getattr(self, "_closing", False):
            return
        # V1.9.0 看门狗心跳：主线程只要还在转，这个计数就一直在涨；
        # 卡死时后台线程靠它判断并 dump 栈，不依赖 after（after 也一起卡住）。
        self._ui_beat = int(getattr(self, "_ui_beat", 0)) + 1
        self._ui_beat_at = time.time()
        try:
            batch = []          # 一次刷新里把多条日志合成一次插入，扫盘时不卡顿
            last = ""
            while True:
                item = self.ui_q.get_nowait()
                if callable(item):
                    if batch:
                        self._insert_log_batch(batch, last)
                        batch, last = [], ""
                    _cb_started = time.perf_counter()
                    try:
                        item()
                    except Exception:
                        LOG.write("ERR", "UI 回调失败\n" + traceback.format_exc())
                    _cb_cost = time.perf_counter() - _cb_started
                    if _cb_cost >= 0.35:
                        # 模态框/同步扫盘是 UI stall 的两大来源；留下具体
                        # 回调耗时，下一次看门狗日志就能直接指到函数。
                        try:
                            LOG.write(
                                "WARN",
                                f"UI回调耗时 {_cb_cost:.2f}s："
                                f"{getattr(item, '__qualname__', repr(item))}")
                        except Exception:
                            pass
                    continue
                text, level = item
                batch.append((text, level))
                last = text
                if len(batch) >= 40:
                    self._insert_log_batch(batch, last)
                    batch, last = [], ""
        except queue.Empty:
            pass
        except Exception:
            LOG.write("ERR", traceback.format_exc())
        try:
            if batch:
                self._insert_log_batch(batch, last)
        except Exception:
            pass
        self.after(70, self._pump)

    def _insert_log_batch(self, batch: list, last: str):
        try:
            self.log_text.configure(state="normal")
            for text, level in batch:
                self.log_text.insert("end", f"{text}\n", (level,))
            if int(self.log_text.index("end-1c").split(".")[0]) > 220:
                self.log_text.delete("1.0", "60.0")
            if not getattr(self, "_drag_active", False):
                self.log_text.see("end")
            self.log_text.configure(state="disabled")
            self.log_tail.configure(text=last[:70])
        except Exception:
            LOG.write("ERR", "写日志面板失败\n" + traceback.format_exc())

    def ui(self, fn):
        self.ui_q.put(fn)

    def run_bg(self, work, done=None, replace=False, error=None):
        if self.worker and self.worker.is_alive() and not replace:
            self.log("上一个任务还在跑，等它结束。", "warn")
            return
        if self.worker and self.worker.is_alive():
            # 旧的全盘扫描可能还要跑 300 秒；新检测必须能取消旧任务，
            # 否则队列会被一个卡住的 Locator 永久堵死。
            # 具体取消由 detect() 设置新 Locator 完成，这里只负责换线程。
            self.log("已取消上一个扫描任务，开始新的任务。", "warn")
        self._job_seq += 1
        seq = self._job_seq

        def wrapper():
            try:
                result = work()
                if seq != self._job_seq:
                    return          # 旧任务晚返回，不能覆盖新结果
                if done:
                    self.ui(lambda: done(result))
            except Exception as e:
                LOG.write("ERR", traceback.format_exc())
                if seq == self._job_seq:
                    # 必须用默认参数把异常对象绑进闭包。except 块结束后 e 会被
                    # Python 清空，旧写法在 UI 线程执行时抛 NameError，实际的
                    # 失败原因反而丢失（日志里只剩“cannot access free variable e”）。
                    self.ui(lambda err=e: self.log(f"任务失败：{err}", "err"))
                    if error:
                        self.ui(lambda err=e: error(err))
                    elif done:
                        self.ui(lambda: done(None))
        self.worker = threading.Thread(target=wrapper, daemon=True)
        self.worker.start()

    def _modal_open(self, attr: str) -> bool:
        """某个弹窗属性还在屏幕上就返回 True。"""
        dlg = getattr(self, attr, None)
        if dlg is None:
            return False
        try:
            return bool(dlg.winfo_exists())
        except Exception:
            return False

    def _auto_modal_busy(self) -> bool:
        """已经有弹窗占着模态时，后面自动弹的提示先排队，别抢焦点。"""
        for attr in ("_first_run_dlg", "_close_dlg", "_game_guide"):
            if self._modal_open(attr):
                return True
        return False

    def _game_session_active(self) -> bool:
        return bool(getattr(self, "_game_active", False))


    def _set_game_active(self, active: bool, pid: int = 0):
        """记录游戏会话，按钮和日志都看这个状态。"""
        active = bool(active)
        was = self._game_session_active()
        old_pid = int(getattr(self, "_game_pid", 0) or 0)
        self._game_active = active
        self._game_pid = int(pid or 0) if active else 0
        # 进程启动只代表“加载中”，draws>50 连续两帧才算进入游戏世界。
        try:
            if active and self._game_pid > 0 and (not was or old_pid != self._game_pid):
                self._game_state_obj = game_state.GameState()
                self._game_play_active = False
                self._game_stats_pid = 0
                self._game_log_cache = ""
                self._game_state_tick_id = 0
                self._schedule_game_state_tick()
            elif was and not active:
                self._stop_game_state_tick()
                self._game_play_active = False
                self._lb_stop_stats()
        except Exception:
            LOG.write("WARN", "游戏状态切换失败：" + traceback.format_exc())
        try:
            if hasattr(self, "btn_end_game"):
                manager = None
                try:
                    manager = self.btn_end_game.winfo_manager()
                except Exception:
                    manager = None
                if active:
                    # 只有确认 PID 的游戏会话才把按钮插回“启动游戏”和
                    # “带日志启动”之间；平时保持隐藏，不占位。
                    if manager == "" and hasattr(self.btn_end_game, "pack"):
                        kwargs = {"side": "left", "padx": (8, 0)}
                        if hasattr(self, "btn_launch_v"):
                            kwargs["before"] = self.btn_launch_v
                        self.btn_end_game.pack(**kwargs)
                    self.btn_end_game.set_enabled(True)
                else:
                    if hasattr(self.btn_end_game, "pack_forget"):
                        self.btn_end_game.pack_forget()
                    self.btn_end_game.set_enabled(False)
            if hasattr(self, "btn_launch"):
                if active:
                    self.btn_launch.theme("success")
                    self.btn_launch.label("● 游戏正在运行")
                else:
                    self.btn_launch.theme("primary")
                    self.btn_launch.label("▶  启动游戏")
            if hasattr(self, "btn_end_game"):
                if active:
                    self.btn_end_game.theme("danger_bright")
                    self.btn_end_game.label("■ 结束游戏")
                else:
                    self.btn_end_game.theme("ghost")
                    self.btn_end_game.label("■ 结束游戏")
        except Exception:
            LOG.write("WARN", "更新游戏按钮状态失败：" + traceback.format_exc())
        if active:
            self._start_game_btn_anim()
        else:
            self._stop_game_btn_anim()
        if active and not was:
            self.log("游戏已启动。", "dim")
        elif not active and was:
            self.log("游戏已结束。", "dim")

    def _schedule_game_state_tick(self, delay: int = 500):
        try:
            self._game_state_tick_id = self.after(delay, self._game_state_tick)
        except Exception:
            self._game_state_tick_id = 0

    def _stop_game_state_tick(self):
        job = getattr(self, "_game_state_tick_id", 0)
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._game_state_tick_id = 0

    def _game_state_tick(self):
        self._game_state_tick_id = 0
        if getattr(self, "_closing", False) or not self._game_session_active():
            return
        st = getattr(self, "_game_state_obj", None)
        if st is None:
            return
        try:
            logp = getattr(self, "_game_log_cache", "")
            if not logp:
                p = self._latest_game_log()
                logp = str(p) if p else ""
                self._game_log_cache = logp
            draws, _mtime = game_state.latest_draws(logp) if logp else (0.0, 0.0)
            evt = st.feed(draws)
            if evt == "entered":
                self._game_play_active = True
                self.log("检测到游戏世界画面。", "dim")
                self._lb_start_stats(int(getattr(self, "_game_pid", 0) or 0))
            elif evt == "exited":
                self._game_play_active = False
                self._lb_stop_stats()
                try:
                    st.reset()
                except Exception:
                    pass
        except Exception as e:
            LOG.write("WARN", f"游戏状态采样失败：{e}")
        self._schedule_game_state_tick(500)

    def _stats_object(self) -> play_stats.PlayStats:
        """本机时长统计。单机版只有一份数据，不用按用户分开。"""
        obj = self.__dict__.get("_lb_stats_obj")
        if obj is None:
            obj = play_stats.PlayStats(self.data_root)
            obj.log = self.log
            self._lb_stats_obj = obj
        return obj

    def _lb_update_stats_labels(self):
        """刷新时长、启动时间、游戏进度、任务进度四个格子。"""
        labels = self.__dict__.get("_lb_stats_labels") or {}
        if not labels:
            return
        try:
            stats = self._stats_object()
        except Exception:
            stats = None
        try:
            labels["time"].configure(
                text=play_stats.format_hms(stats.total_seconds if stats else 0))
        except Exception:
            pass
        try:
            active = stats.active if stats else None
            if active:
                started = int(float(active.get("started_ts") or 0))
                labels["start"].configure(
                    text=time.strftime("%H:%M", time.localtime(started)) if started else "—")
                labels["start_note"].configure(
                    text="已玩 " + play_stats.format_hms(stats.session_seconds))
            else:
                ts = stats.last_played_ts if stats else 0
                labels["start"].configure(
                    text=time.strftime("%H:%M", time.localtime(ts)) if ts else "—")
                labels["start_note"].configure(
                    text="最近一次启动" if ts else "还没有启动过")
        except Exception:
            pass
        try:
            if self.__dict__.get("_lb_progress_available", False):
                labels["progress"].configure(text=f"{self._lb_progress_cache:.1f}%")
            else:
                labels["progress"].configure(text="—")
        except Exception:
            pass
        try:
            ach = self.__dict__.get("_lb_ach_cache") or {}
            if ach.get("available") and int(ach.get("total") or 0) > 0:
                labels["tasks"].configure(text=f"{float(ach.get('percent') or 0):.1f}%")
                labels["tasks_note"].configure(
                    text=f"{int(ach.get('done') or 0)}/{int(ach.get('total') or 0)} 个成就")
            else:
                labels["tasks"].configure(text="—")
        except Exception:
            pass

    def _lb_refresh_stats_bg(self):
        """后台读一次存档进度和成就完成度，别拖慢每秒计时。"""
        if getattr(self, "_closing", False):
            return
        job = self.__dict__.get("_lb_refresh_job")
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass
            self._lb_refresh_job = None

        def work():
            progress, has_progress = 0.0, False
            ach = {"points": 0, "done": 0, "total": 0, "percent": 0.0, "available": False}
            try:
                ov = self._save_lib().overview()
                active = ov.get("active") if isinstance(ov.get("active"), dict) else {}
                if active.get("progress") is not None:
                    progress = max(0.0, min(100.0, float(active.get("progress"))))
                    has_progress = True
            except Exception:
                pass
            try:
                entries = self._achievement_book().entries()
                total_points = sum(int(e.get("points") or 0) for e in entries)
                earned = sum(float(e.get("points") or 0) * float(e.get("percent") or 0) / 100.0
                             for e in entries)
                done = sum(1 for e in entries if e.get("unlocked"))
                pct = (earned / total_points * 100.0) if total_points else (
                    done / len(entries) * 100.0 if entries else 0.0)
                ach = {"points": int(round(earned)), "done": int(done),
                       "total": int(len(entries)), "percent": round(pct, 1),
                       "available": bool(entries)}
            except Exception:
                pass
            return progress, has_progress, ach

        def done(result):
            if getattr(self, "_closing", False):
                return
            try:
                self._lb_progress_cache, self._lb_progress_available, \
                    self._lb_ach_cache = result
                self._lb_update_stats_labels()
            except Exception:
                pass
            try:
                self._lb_refresh_job = self.after(30000, self._lb_refresh_stats_bg)
            except Exception:
                self._lb_refresh_job = None

        def runner():
            try:
                result = work()
            except Exception:
                result = (0.0, False, {"points": 0, "done": 0, "total": 0,
                                       "percent": 0.0, "available": False})
            try:
                self.ui(lambda: done(result))
            except Exception:
                pass

        threading.Thread(target=runner, name="play-stats-refresh", daemon=True).start()

    def _lb_tick(self):
        """每秒走一次；没检测到游戏世界画面就空转，不计时。"""
        self._lb_stats_job = None
        if getattr(self, "_closing", False) or not self._game_session_active():
            return
        if not bool(getattr(self, "_game_play_active", False)):
            try:
                self._lb_stats_job = self.after(1000, self._lb_tick)
            except Exception:
                self._lb_stats_job = None
            return
        try:
            self._stats_object().tick()
        except Exception as e:
            LOG.write("WARN", f"游戏时长 tick 失败：{e}")
        self._lb_update_stats_labels()
        try:
            self._lb_stats_job = self.after(1000, self._lb_tick)
        except Exception:
            self._lb_stats_job = None

    def _lb_start_stats(self, pid: int):
        if int(pid or 0) <= 0:
            return
        try:
            self._stats_object().start(pid)
            self._lb_update_stats_labels()
            if not self.__dict__.get("_lb_stats_job"):
                self._lb_stats_job = self.after(1000, self._lb_tick)
        except Exception as e:
            LOG.write("WARN", f"启动游戏时长统计失败：{e}")

    def _lb_stop_stats(self):
        # 窗口正在销毁时别再结算，getattr 会落到已经失效的 tkinter 上。
        if self.__dict__.get("_closing"):
            return
        job = self.__dict__.get("_lb_stats_job")
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass
            self._lb_stats_job = None
        try:
            self._stats_object().stop()
        except Exception as e:
            LOG.write("WARN", f"结算游戏时长失败：{e}")
        try:
            self._lb_update_stats_labels()
        except Exception:
            pass

    def _start_game_btn_anim(self):
        """运行态：启动键绿底循环省略号，结束键红色呼吸。"""
        self._stop_game_btn_anim()
        self._game_anim_tick = 0
        self._game_anim_job = None

        def tick():
            if not self._game_session_active() or getattr(self, "_closing", False):
                self._game_anim_job = None
                return
            self._game_anim_tick = (getattr(self, "_game_anim_tick", 0) + 1) % 3
            try:
                dots = "." * (self._game_anim_tick + 1)
                if hasattr(self, "btn_launch"):
                    self.btn_launch.theme("success")
                    self.btn_launch.label("● 游戏正在运行" + dots)
                if hasattr(self, "btn_end_game"):
                    self.btn_end_game.theme(
                        "danger_bright" if self._game_anim_tick % 2 == 0 else "danger")
            except Exception:
                pass
            try:
                self._game_anim_job = self.after(520, tick)
            except Exception:
                self._game_anim_job = None

        try:
            self._game_anim_job = self.after(520, tick)
        except Exception:
            self._game_anim_job = None

    def _stop_game_btn_anim(self):
        job = getattr(self, "_game_anim_job", None)
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._game_anim_job = None

    def _restore_running_state(self):
        """启动器重启后，按 last_launch.json 的 PID 恢复“运行中”外观。"""
        if getattr(self, "_closing", False) or self._game_session_active():
            return
        try:
            last = load_json(self.root_dir / "logs" / "last_launch.json") or {}
            pid = int(last.get("pid") or last.get("wrapper_pid") or 0)
        except Exception:
            pid = 0
        if pid <= 0 or not self._victory_pid_alive(pid):
            return
        self._game_restored_pid = pid
        self._set_game_active(True, pid)
        self.log(f"检测到上次启动的游戏仍在运行（PID={pid}），按钮已切到运行态。", "dim")
        # 启动器重启后没有进程对象，只能定时轻量确认；退出后自动恢复按钮。
        self.after(3000, self._poll_restored_game)

    def _poll_restored_game(self):
        pid = int(getattr(self, "_game_restored_pid", 0) or 0)
        if not pid or getattr(self, "_closing", False):
            return
        if not self._game_session_active():
            self._game_restored_pid = 0
            return
        if self._victory_pid_alive(pid):
            self.after(3000, self._poll_restored_game)
            return
        self._game_restored_pid = 0
        self._set_game_active(False)

    def _live_layer_names(self) -> tuple[str, ...]:
        """进程名里可能出现的移植层可执行文件。

        V2.4.9+：运行时目录里不止 victory.exe。leonida 分支的标题就跑在 leonida.exe
        里，如果这里只认 victory.exe，恢复/结束/活跃状态全都会误判成“游戏已退出”。
        当前分支的 exe 名动态取，另外把已知的两种名字都认上，兼容切分支后的残留。
        """
        names = {"victory.exe", "leonida.exe"}
        try:
            p = self._layer_exe()
            if p:
                names.add(Path(str(p)).name.lower())
        except Exception:
            pass
        return tuple(names)

    def _victory_pid_alive(self, pid: int) -> bool:
        """确认 PID 还是 victory.exe，避免 last_launch 的旧 PID 被系统共用后误杀。

        2.1.0 起优先用 QueryFullProcessImageNameW（ctypes，毫秒级）；
        旧版每次 tasklist.exe 要 40–120ms，结束游戏/刷新进程时明显卡界面。
        """
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD)]
            k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            h = k32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
            if h:
                try:
                    buf = ctypes.create_unicode_buffer(1024)
                    size = wintypes.DWORD(len(buf))
                    if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        low = str(buf.value or "").lower()
                        return (any(low.endswith(n) for n in self._live_layer_names())
                                or low.endswith("game_scarlett_master.exe"))
                finally:
                    k32.CloseHandle(h)
        except Exception:
            pass
        # 权限不足/旧系统保底；只在 ctypes 路径失败时走一次 tasklist。
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            out = subprocess.run(
                ["tasklist.exe", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=0x08000000,
                startupinfo=si, timeout=5).stdout.decode("mbcs", "ignore")
        except Exception:
            return False
        low = out.lower()
        # tasklist 的 CSV 里 exe 名带引号，这里按包含判断（原逻辑如此）。
        return (any(n in low for n in self._live_layer_names())
                or "game_scarlett_master.exe" in low)

    def _end_game(self):
        """结束游戏：只杀 victory 启动树，不弹 PowerShell/cmd 窗口。

        优先用 last_launch.json 的真实 pid；先验证 PID 仍属于 victory，
        避免旧 PID 被系统共用后误杀其它进程。
        """
        pids = []
        try:
            p = int(getattr(self, "_game_pid", 0) or 0)
            if p > 0:
                pids.append(p)
        except Exception:
            pass
        try:
            last = load_json(self.root_dir / "logs" / "last_launch.json") or {}
            for key in ("pid", "wrapper_pid"):
                try:
                    v = int(last.get(key) or 0)
                    if v > 0 and v not in pids:
                        pids.append(v)
                except Exception:
                    pass
        except Exception:
            pass
        pids = [p for p in pids if self._victory_pid_alive(p)]
        if not pids:
            messagebox.showinfo("没有运行中的游戏",
                                "没有找到本次游戏的 PID。\n"
                                "如果游戏还在，请在任务管理器结束 victory.exe。",
                                parent=self)
            return
        if not messagebox.askyesno("结束游戏", "结束本次启动的胜利进程树？\n"
                                   "未保存的游戏进度会丢失；启动器不会动存档。",
                                   parent=self):
            return
        killed = []
        failed = []
        for pid in pids:
            try:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = 0
                rc = subprocess.run(
                    ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, creationflags=0x08000000,
                    startupinfo=si, timeout=8).returncode
                if rc == 0:
                    killed.append(pid)
                else:
                    failed.append(pid)
            except Exception:
                failed.append(pid)
        if killed:
            self.log(f"已结束游戏进程树 PID={','.join(map(str, killed))}", "ok")
            self._set_game_active(False)
        if failed:
            self.log(f"结束失败 PID={','.join(map(str, failed))}；可能已退出或权限不足。", "warn")
            messagebox.showwarning("结束游戏",
                                   "部分进程未能结束（可能已自行退出，或需要管理员权限）。\n"
                                   "可到任务管理器确认 victory.exe。",
                                   parent=self)







    def _grab(self, dlg):
        try:
            if dlg.winfo_exists():
                dlg.grab_set()
                dlg.focus_force()
        except Exception:
            pass


    def _count_launch(self):
        """记一次启动次数，纯本地。"""
        self.cfg["launch_count"] = int(self.cfg.get("launch_count") or 0) + 1
        try:
            self.save_cfg(quiet=True)
        except Exception:
            pass

    def _bind_hotkeys(self):
        def safe(fn):
            def wrapped(*_a):
                fn()
            return wrapped

        def bind(varname, fn):
            key = self.hk_vars.get(varname)
            seq = f"<{key.get()}>" if key else None
            if seq:
                try:
                    self.bind_all(seq, lambda e, f=safe(fn): (f(), "break")[1])
                except Exception:
                    pass
        for name, fn in (("launch", lambda: self.launch()), ("check", lambda: self.detect()),
                         ("save", lambda: self.import_save_folder())):
            try:
                key = self.keys.get("hotkeys", {}).get(name, core.DEFAULT_KEYS["hotkeys"][name])
                self.bind_all(f"<{key}>", lambda e, f=safe(fn): (f(), "break")[1])
            except Exception:
                pass

    def copy(self, text: str):
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.log("已复制到剪贴板。", "ok")
        except Exception as e:
            self.log(f"复制失败：{e}", "err")

    def open_url(self, url: str):
        try:
            os.startfile(url)  # noqa: 只有 Windows 有
        except Exception:
            try:
                import webbrowser
                webbrowser.open(url)
            except Exception as e:
                self.log(f"打不开：{e}", "err")

    def open_path(self, p: Path):
        try:
            if not Path(p).exists():
                self.log(f"路径不存在：{p}", "warn")
                return
            os.startfile(str(p))
        except Exception as e:
            self.log(f"打不开：{e}", "err")

    def open_game_dir(self):
        if self.info.dir:
            self.open_path(self.info.dir)
        else:
            self.log("还没有找到游戏目录。", "warn")

    # 检测

    def fix_runtime(self, quiet: bool = False) -> bool:
        """把内置的 victory.exe + D3D12 两个 DLL 重新释放到 bin，再自检一次。

        这就是“D3D12 核心 缺（无）”的一键修复入口：不删用户文件、不动存档，
        只补齐运行库；补完立刻重新自检并把结果写日志。
        """
        src = payload_source_dir()
        install_root = self._runtime_install_root()
        LOG.write("INFO", f"运行库修复开始：src={src} dst={install_root / 'bin'}")
        if not src:
            if not quiet:
                messagebox.showerror(
                    "找不到内置运行库",
                    "这个 exe 里没有 payload_bin（可能是精简打包或被杀毒软件拆过）。\n"
                    "请用官方完整包，或把 bin 目录手动放到启动器旁边。",
                    parent=self)
            return False
        try:
            res = repair_runtime(install_root, src, force=True)
        except Exception as e:
            LOG.write("ERR", f"运行库修复异常：{e}")
            if not quiet:
                messagebox.showerror("运行库修复失败", str(e), parent=self)
            return False
        # 一键修复不能只把 610 写回去；按当前层的真实 SDK 版本精确补齐。
        try:
            target_exe = self._layer_exe() \
                or core.resolve_runtime_exe(self.root_dir) \
                or (install_root / "bin" / "victory.exe")
            drep = d3d12_runtime.provision(target_exe, self.root_dir,
                                           allow_download=True, log=self.log,
                                           require_core=(str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
                                                         != "fox"))
            if drep.get("needed") and not drep.get("ok"):
                res.setdefault("failed", []).append(("D3D12", drep.get("message") or "精确补齐失败"))
            elif drep.get("needed"):
                self.log("一键修复 D3D12：" + (drep.get("message") or ""), "ok")
        except Exception as e:
            res.setdefault("failed", []).append(("D3D12", str(e)))
        # 上面修的是启动器自己的 victory.exe；截图里的红字是
        # 游戏目录 D3D12\D3D12Core.dll 缺失，旧版一键修复根本没碰游戏 exe，
        # 所以点多少次都还是缺。这里必须按游戏 exe 的真实 SDK 版本再补一次，
        # 并且同时覆盖当前键帽 session（它是本次实际运行的根）。
        try:
            game_exe = Path(getattr(self.info, "exe", "") or "")
        except Exception:
            game_exe = Path("")
        game_targets = []
        if str(game_exe) and game_exe.is_file():
            game_targets.append(game_exe)
        try:
            active = getattr(self, "_active_prompt_session", None)
            if active:
                for cand in Path(active).glob("game_*.exe"):
                    if cand.is_file() and cand not in game_targets:
                        game_targets.append(cand)
        except Exception:
            pass
        for gexe in game_targets:
            try:
                grepp = d3d12_runtime.provision(
                    gexe, self.root_dir, allow_download=True, log=self.log,
                    require_core=True)
                if grepp.get("needed") and not grepp.get("ok"):
                    res.setdefault("failed", []).append(
                        ("游戏 D3D12", f"{gexe.parent}：{grepp.get('message') or '补齐失败'}"))
                elif grepp.get("needed"):
                    self.log(f"游戏目录 D3D12 已就绪：{grepp.get('path')} "
                             f"({grepp.get('version') or '已匹配'})", "ok")
            except Exception as e:
                res.setdefault("failed", []).append(("游戏 D3D12", f"{gexe.parent}：{e}"))
        rt = self.rt_report(refresh=True)
        try:
            self._apply_info(self.info)
        except Exception:
            pass
        if res.get("failed") or not rt.get("ok"):
            lines = [f"{k}：{v}" for k, v in (res.get("failed") or [])][:4]
            detail = "\n".join(lines) or rt.get("summary", "")
            LOG.write("ERR", f"运行库修复未完成：{detail}")
            if not quiet:
                messagebox.showerror(
                    "运行库还是不全",
                    f"{detail}\n\n目标目录：{self._runtime_bin_root()}\n"
                    "常见原因：安全软件拦截、目录只读、磁盘满了。\n"
                    "处理完可以再点一次“一键修复”。",
                    parent=self)
            return False
        LOG.write("INFO", f"运行库已就绪：补 {res.get('copied', 0)} 个，"
                          f"跳过 {res.get('skipped', 0)} 个")
        if not quiet:
            try:
                _gdir = Path(getattr(self.info, "dir", "") or "") \
                    if str(getattr(self.info, "dir", "") or "") else None
                rep = envcheck.repair(_gdir, self.root_dir, self.data_root,
                                      runtime_exe=self._layer_exe())
                after = rep.get("after") or {}
                LOG.write("INFO", f"环境修复完成：{rep.get('before')} -> {after.get('level')}，"
                                  f"{len(rep.get('actions') or [])} 步")
                self.log(f"环境深度修复：{after.get('verdict') or '完成'}", "ok")
            except Exception as e:
                LOG.write("WARN", f"环境深度修复失败：{e}")
        return True

    def _first_scan(self):
        # 首启正在后台释放 bin 时先等它，避免“东西都在却检测不到”。
        # 只提示一次，并按 700ms 轮询；超过 60 秒不再无限等待，转入正常
        # 扫描让环境检查给出明确结论（否则日志会被同一句话刷屏）。
        if not payload_ready():
            waits = int(getattr(self, "_first_scan_waits", 0) or 0) + 1
            self._first_scan_waits = waits
            if waits == 1 or waits % 10 == 0:
                self.log("正在准备内置运行库（首次启动只需一次）…", "dim")
                self._sync_launch_buttons()
            if waits < 90:
                self.after(700, self._first_scan)
                return
            LOG.write("WARN", "内置运行库释放超过 60 秒仍未完成，跳过等待进入扫描")
            self.log("内置运行库释放超过 60 秒，先按当前文件继续检测；"
                     "如提示缺文件请点“一键修复”。", "warn")
        self._first_scan_waits = 0
        try:
            old = self._legacy or {}
            if old.get("saves_files"):
                self.log(f"已找到旧用户数据：{self.data_root}（{old['saves_files']} 个存档文件），直接沿用。",
                         "ok")
            else:
                self.log(f"用户数据目录：{self.data_root}", "dim")
        except Exception:
            pass
        if self.cfg.get("auto_detect", True):
            # 启动时只做常规检测（有缓存目录基本瞬回）。深度扫盘会同时扫所有盘、
            # 上万次目录 IO，放启动路径上就是“打开就卡”。需要时点“深度扫描”。
            self._auto_deep = bool(self.cfg.get("auto_deep_scan", False))
            self.detect()
        else:
            self._detect_inflight = False
            self._detect_done = True
            self._detect_failed = False
            self._apply_info(core.GameInfo(note="未检测（可在设置里打开自动检测）"))

    def _apply_gpu_pref_bg(self):
        """把高性能 GPU 偏好挪到后台：写注册表不是启动必需。"""
        def work():
            try:
                return core.apply_high_perf_gpu(self.root_dir)
            except Exception as e:
                LOG.write("WARN", f"写 GPU 偏好失败：{e}")
                return []

        def done(targets):
            if targets:
                self.log(f"已写入高性能 GPU 偏好：{len(targets)} 个 exe（GpuPreference=2）。", "dim")

        self.run_bg(work, done)

    def _bg_scan_user_data(self):
        """如果启动时只给了 2 秒预算没扫完，等窗口出来后接着扫，不阻塞界面。"""
        if not getattr(self, "_need_data_rescan", False):
            return
        self._need_data_rescan = False

        def work():
            info = core.discover_user_data(self.root_dir, budget=8.0)
            try:
                info["cur_files"] = save_inventory(
                    saves_root(self.data_root, TITLE_IDS[0]))["files"]
            except Exception:
                info["cur_files"] = 0
            return info

        def done(info):
            try:
                if not info or not info.get("root"):
                    return
                root = Path(info["root"])
                if str(root.resolve()) == str(Path(self.data_root).resolve()):
                    return
                cur_files = int(info.get("cur_files") or 0)
                if cur_files == 0 and int(info.get("saves_files") or 0) > 0:
                    self.data_root = root
                    self.cfg["data_root"] = str(root)
                    save_json(app_dir() / "config.json", self.cfg)
                    self._mirror_data()
                    self._reset_save_state()
                    self.log(f"后台补扫：已切换到旧用户数据目录 {root}", "ok")
                    if getattr(self, "data_path_lbl", None) is not None:
                        self.data_path_lbl.configure(text=self._data_path_text(), fg=TXT2)
                    if hasattr(self, "save_labels"):
                        self._refresh_save()
            except Exception as e:
                LOG.write("WARN", f"后台补扫用户数据失败：{e}")

        self.run_bg(work, done)

    def choose_dir(self):
        p = filedialog.askdirectory(title="选择游戏目录（含 game_scarlett_master.exe 的那一层）")
        if p:
            p = core.normalize_path(p)
            # 手动选择必须先写进本次定位参数，不能只改界面变量；
            # Locator 会以 selected 为最高优先级，旧的 cfg["game_dir"] 不再覆盖它。
            self.dir_var.set(p)
            self._auto_deep = False
            self.log(f"手动选择游戏目录：{p}", "info")
            self.detect(selected=p)

    def detect(self, deep: bool = False, selected: Optional[str] = None):
        self.log("开始检测游戏目录…" if not deep else "开始深度扫盘…")
        self._detect_inflight = True
        self._detect_done = False
        self._detect_failed = False
        self._close_game_guide()
        if selected:
            self.log("本次只认手动选择的目录，不会回退到旧目录。", "dim")
        if self.worker and self.worker.is_alive():
            try:
                self.locator.cancel.set()
            except Exception:
                pass
            self.locator = core.Locator(self.cfg, lambda s: self.ui(lambda: self.log(s)))
        self.locator.cancel.clear()
        self.run_bg(lambda: self.locator.locate(deep=deep, selected=selected),
                    self._after_detect, replace=True)

    def deep_scan(self):
        self.locator.cancel.clear()
        self.detect(deep=True)

    def _after_detect(self, info):
        self._detect_inflight = False
        self._detect_done = True
        if info is None:
            self._detect_failed = True
            return
        self._detect_failed = False
        # 检测结果已经实现，先把扫描期间可能提前弹出的旧缺文件窗收掉。
        self._close_game_guide()
        self._apply_info(info)
        if info.ready:
            self._auto_deep = False
            self.log(f"找到：{info.dir}（{info.note}）", "ok")
        elif getattr(info, "selected", None):
            self._auto_deep = False
            self.log(info.note or "手动选择的目录不完整", "warn")
            self.after(250, lambda: self._maybe_show_game_guide(info))
        elif getattr(self, "_auto_deep", False):
            self._auto_deep = False
            self.log("常规检测没找到完整游戏，自动开始深度扫盘（最多 11 层）…", "warn")
            self.deep_scan()
        else:
            self.log(info.note or "没找到", "warn")
            self.after(250, lambda: self._maybe_show_game_guide(info))

    def _missing_game_kind(self, info) -> str:
        if info is None:
            return "body"
        if not bool(getattr(info, "has_body", False)) or not (getattr(info, "rpf_files", None) or []):
            return "body"
        if not getattr(info, "exe", None):
            return "exe"
        return ""

    def _nvidia_sdk_dir(self) -> Path:
        # 重新检查找到的完整组件目录优先；其次内置 1.4.3 分支自带目录；
        # 最后回落到启动器根目录的下载目录。
        ext = getattr(self, "_dlss_external_dir", None)
        if ext:
            try:
                if nvscan.count_in_dir(ext) >= len(NVIDIA_SDK_DLLS):
                    return Path(ext)
            except Exception:
                pass
        for p in (app_dir() / "bin" / "nvidia" / "nvidia-sdk" / "Streamline" / "bin" / "x64",
                  self.root_dir / "bin" / "nvidia" / "nvidia-sdk" / "Streamline" / "bin" / "x64",
                  self.root_dir / "nvidia-sdk" / "Streamline" / "bin" / "x64"):
            try:
                if nvscan.count_in_dir(p) >= len(NVIDIA_SDK_DLLS):
                    return p
            except Exception:
                continue
        return self.root_dir / "nvidia-sdk" / "Streamline" / "bin" / "x64"

    def _nvidia_sdk_count(self, refresh: bool = False) -> int:
        if not refresh and self._dlss_count_cache is not None:
            return int(self._dlss_count_cache)
        sdk = self._nvidia_sdk_dir()
        try:
            n = nvscan.count_in_dir(sdk)
        except Exception:
            n = 0
        self._dlss_count_cache = n
        return n

    def _known_nvidia_sdk_dirs(self) -> list[Path]:
        """V2.1.2：重检先查这些明确目录，已存在就不再全盘乱扫。"""
        out: list[Path] = []
        ext = getattr(self, "_dlss_external_dir", None)
        if ext:
            out.append(Path(ext))
        try:
            out.append(self._component_target("nvidia") / "Streamline" / "bin" / "x64")
        except Exception:
            pass
        out.extend([
            app_dir() / "nvidia-sdk" / "Streamline" / "bin" / "x64",
            self.root_dir / "nvidia-sdk" / "Streamline" / "bin" / "x64",
            self.root_dir / "bin" / "nvidia" / "nvidia-sdk" / "Streamline" / "bin" / "x64",
        ])
        try:
            out.append(self._nvidia_sdk_dir())
        except Exception:
            pass
        seen: set[str] = set()
        uniq: list[Path] = []
        for p in out:
            try:
                key = str(p).lower()
            except Exception:
                continue
            if key not in seen:
                seen.add(key)
                uniq.append(p)
        return uniq

    def _nvidia_scan_roots(self):
        roots = []
        # 上次命中的目录必须在最前面：按钮已经信任它，重检不能反而漏掉。
        ext = getattr(self, "_dlss_external_dir", None)
        if ext:
            roots.append(Path(ext))
        try:
            roots.append(self._component_target("nvidia"))
        except Exception:
            pass
        roots.extend([self.root_dir, self.data_root, app_dir(), Path(__file__).resolve().parent])
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
        raw = str(self.cfg.get("game_dir") or "").strip()
        if raw and raw != "未设置":
            roots.append(Path(raw))
        return roots

    def _recheck_nvidia_sdk(self):
        """后台全盘/多根扫描；兼容中文、空格、长路径。不阻塞 UI。"""
        if getattr(self, "_dlss_scanning", False):
            self.log("DLSS 组件正在扫描，请稍候。", "warn")
            return
        if getattr(self, "_dlss_downloading", False):
            self.log("正在下载 DLSS 组件，等下载结束再扫描。", "warn")
            return
        if self.worker and self.worker.is_alive():
            self.log("上一个任务还在跑，等它结束后再扫描 DLSS 组件。", "warn")
            return
        self._dlss_scanning = True
        rb = getattr(self, "dlss_recheck_btn", None)
        try:
            if rb is not None:
                rb.label("正在扫描…")
                rb.set_enabled(False)
            if getattr(self, "dlss_stage", None) is not None:
                self.dlss_stage.configure(text="正在扫描本机 DLSS 组件（后台执行，不卡界面）…", fg=GOLD)
                try:
                    self.dlss_stage.pack(fill="x", pady=(3, 0), before=self.dlss_row)
                except Exception:
                    pass
        except Exception:
            pass
        self.log("开始重新检查 DLSS 组件：先查固定/已知目录，未找到再全盘兜底。", "accent")

        def work():
            cancel = threading.Event()
            try:
                # 先查“按钮已经信任/下载目标/启动器常见目录”。
                # 这一步毫秒级，能修掉“按钮说已存在、重检说找不到”的矛盾。
                known_res = nvscan.scan_known_dirs(self._known_nvidia_sdk_dirs())
                if known_res.get("ok"):
                    return known_res
                LOG.write("INFO", "DLSS 已知目录未完整，继续固定路径扫描。")
                # 再固定路径：启动器/游戏目录/常见 SDK 目录。
                fast = nvscan.scan_nvidia_sdk(
                    roots=self._nvidia_scan_roots(),
                    game_dir=str(self.cfg.get("game_dir") or "") or None,
                    deep=False, timeout=8.0, cancel=cancel,
                    progress=lambda n, p: LOG.debug("DLSS 固定路径扫描 %s 个目录：%s", n, p))
                if fast.get("ok"):
                    fast["stage"] = "fixed"
                    return fast
                LOG.write("INFO", "DLSS 固定路径未找到，开始全盘兜底扫描（有上限/超时）。")
                deep = nvscan.scan_nvidia_sdk(
                    roots=self._nvidia_scan_roots(),
                    game_dir=str(self.cfg.get("game_dir") or "") or None,
                    deep=True, timeout=90.0, cancel=cancel,
                    progress=lambda n, p: LOG.debug("DLSS 全盘扫描 %s 个目录：%s", n, p))
                deep["stage"] = "full"
                # 全盘没找到完整目录时，至少把已知目录里最接近的结果带回去，
                # 不能让“已知目录有 7 个”被一张空结果盖掉。
                if not deep.get("ok") and int(known_res.get("count") or 0) >= int(deep.get("count") or 0):
                    known_res["stage"] = "known-partial"
                    return known_res
                return deep
            except Exception as e:
                return {"ok": False, "dir": "", "count": 0, "missing": list(NVIDIA_SDK_DLLS),
                        "candidates": [], "complete": [], "partial": [],
                        "scanned_dirs": 0, "errors": [{"error": str(e)}], "elapsed": 0,
                        "timeout": False, "stage": "error"}

        def done(res):
            self._dlss_scanning = False
            self._dlss_scan_result = res
            self._dlss_count_cache = None
            self._dlss_avail_cache = None
            try:
                if rb is not None:
                    rb.label("重新检查 DLSS 组件")
                    rb.set_enabled(True)
            except Exception:
                pass
            ok = bool(res.get("ok"))
            best = res.get("dir") or ""
            n = int(res.get("count") or 0)
            if ok and best:
                self._dlss_external_dir = best
                self._dlss_count_cache = None
                self._dlss_avail_cache = None
                msg = (f"组件完整：{best}（{n}/{len(NVIDIA_SDK_DLLS)}，"
                       f"扫描 {res.get('scanned_dirs', 0)} 个目录）")
                self._dlss_recheck_message = (msg, GREEN, time.time() + 8.0)
                self.log(f"DLSS {msg}", "ok")
                try:
                    self.dlss_stage.configure(text=msg, fg=GREEN)
                except Exception:
                    pass
                self._refresh_dlss_sdk_ui()
                try:
                    self._video_sync_ui()
                except Exception:
                    pass
                try:
                    self.after(8200, self._refresh_dlss_sdk_ui)
                except Exception:
                    pass
                return
            # 不完整：优先展示最接近完整的候选，说明缺什么/为什么无效。
            cand = res.get("candidates") or []
            hint = ""
            if best:
                hint = f"最接近的目录：{best}（{n}/{len(NVIDIA_SDK_DLLS)}）"
                miss = res.get("missing") or []
                if miss:
                    hint += f"；缺 {', '.join(miss[:4])}{'…' if len(miss) > 4 else ''}"
            elif res.get("timeout"):
                hint = "扫描超时，已保留已发现的候选；可稍后再点一次。"
            else:
                hint = "没有找到完整的 8 个 DLL；请点“下载 NVIDIA DLSS 组件”重新下载。"
            self.log(f"DLSS 组件未完整：{hint}", "warn")
            self._dlss_recheck_message = (hint, GOLD, time.time() + 8.0)
            try:
                self.dlss_stage.configure(text=hint, fg=GOLD)
            except Exception:
                pass
            self._refresh_dlss_sdk_ui()
            try:
                self.after(8200, self._refresh_dlss_sdk_ui)
            except Exception:
                pass

        self.run_bg(work, done, replace=False)
        try:
            if not (self.worker and self.worker.is_alive()):
                self._dlss_scanning = False
                if rb is not None:
                    rb.label("重新检查 DLSS 组件")
                    rb.set_enabled(True)
        except Exception:
            pass

    def _refresh_dlss_sdk_ui(self):
        btn = getattr(self, "dlss_btn", None)
        rb = getattr(self, "dlss_recheck_btn", None)
        pb = getattr(self, "dlss_pb", None)
        stage = getattr(self, "dlss_stage", None)
        if btn is None:
            return
        hold = getattr(self, "_dlss_recheck_message", None)
        hold_on = bool(hold and time.time() < float(hold[2] or 0))
        if hold_on and stage is not None:
            try:
                if not stage.winfo_ismapped():
                    stage.pack(fill="x", pady=(3, 0), before=self.dlss_row)
            except Exception:
                pass
        if not getattr(self, "_dlss_downloading", False) and not getattr(self, "_dlss_scanning", False) and not hold_on:
            # 空闲时收起进度条/阶段文字，让“下载”按钮留在首屏；
            # 真下载/扫描/刚重检时保留结果，避免用户只看到一闪而过。
            try:
                self.dlss_pb.pack_forget()
                self.dlss_stage.pack_forget()
            except Exception:
                pass
        if getattr(self, "_dlss_scanning", False):
            # 扫描线程在跑时不要把“正在扫描”覆盖成下载状态。
            try:
                if rb is not None:
                    rb.set_enabled(False)
            except Exception:
                pass
            return
        try:
            if rb is not None:
                rb.set_enabled(True)
        except Exception:
            pass
        n = self._nvidia_sdk_count()
        total = len(NVIDIA_SDK_DLLS)
        try:
            if hold_on:
                if stage is not None:
                    stage.configure(text=hold[0], fg=hold[1])
                if n >= total:
                    btn.label("英伟达组件已存在")
                    btn.theme("gold")
                    btn.set_enabled(False)
                else:
                    btn.label("下载 NVIDIA DLSS 组件（按需约 35 MB）")
                    btn.theme("secondary")
                    btn.set_enabled(True)
            elif n >= total:
                btn.label("英伟达组件已存在")
                btn.theme("gold")
                btn.set_enabled(False)
                if pb is not None:
                    pb.configure(maximum=100, value=100)
                if stage is not None:
                    stage.configure(text=f"英伟达组件已存在（{total}/{total}）", fg=GREEN)
            else:
                if not getattr(self, "_dlss_downloading", False):
                    btn.label("下载 NVIDIA DLSS 组件（按需约 35 MB）")
                    btn.theme("secondary")
                    btn.set_enabled(True)
                if pb is not None:
                    pb.configure(maximum=100, value=(n * 100.0 / total) if total else 0)
                if stage is not None:
                    stage.configure(text=(f"已存在 {n}/{total}；还差 {total - n} 个 DLL"
                                           if n else "尚未下载；下载完成后按钮会显示“英伟达组件已存在”"),
                                    fg=TXT3)
        except Exception:
            pass

    def _dlss_poll(self):
        if not getattr(self, "_dlss_downloading", False):
            return
        pb = getattr(self, "dlss_pb", None)
        stage = getattr(self, "dlss_stage", None)
        p = download_progress.read_progress(getattr(self, "_comp_progress", ""))
        try:
            if p:
                if pb is not None:
                    pb.configure(maximum=100, value=download_progress.percent(p))
                if stage is not None:
                    stage.configure(text=download_progress.describe(p), fg=GOLD)
            else:
                n = self._nvidia_sdk_count()
                if pb is not None:
                    pb.configure(maximum=100,
                                 value=(n * 100.0 / len(NVIDIA_SDK_DLLS)))
                if stage is not None:
                    stage.configure(text="正在连接 NVIDIA 下载源…", fg=GOLD)
        except Exception:
            pass
        try:
            proc = getattr(self, "_comp_proc", None)
            if proc is not None and proc.poll() is None:
                self.after(400, self._dlss_poll)
            else:
                self._dlss_downloading = False
                self._refresh_dlss_sdk_ui()
        except Exception:
            self._dlss_downloading = False

    def _nvidia_source_changed(self):
        try:
            label = str(self.nvidia_source_var.get() or "")
            key = nvidia_sdk_install.MIRROR_LABEL_TO_KEY.get(label, "auto")
            self.cfg["nvidia_download_source"] = key
            save_json(app_dir() / "config.json", self.cfg)
            self.log(f"NVIDIA 组件下载源已切换：{label}", "dim")
        except Exception:
            LOG.write("WARN", "保存 NVIDIA 下载源失败：" + traceback.format_exc())

    def _nvidia_source_key(self) -> str:
        try:
            label = str(self.nvidia_source_var.get() or "")
            return nvidia_sdk_install.MIRROR_LABEL_TO_KEY.get(label, "auto")
        except Exception:
            return str(self.cfg.get("nvidia_download_source") or "auto")

    def _download_nvidia_sdk(self):
        total = len(NVIDIA_SDK_DLLS)
        if self._nvidia_sdk_count() >= total:
            self._refresh_dlss_sdk_ui()
            self.log("英伟达组件已存在，不需要重复下载。", "dim")
            return
        if getattr(self, "_dlss_scanning", False):
            self.log("正在扫描 DLSS 组件，等扫描结束后再下载。", "warn")
            return
        if getattr(self, "_dlss_downloading", False):
            self.log("NVIDIA 组件正在下载，请等当前任务结束。", "warn")
            return
        self._dlss_downloading = True
        try:
            self.dlss_btn.label("正在下载…")
            self.dlss_btn.set_enabled(False)
            self.dlss_pb.configure(maximum=100, value=0)
            self.dlss_stage.configure(text="正在连接 NVIDIA 下载源（显示实时 MB/s）…", fg=GOLD)
        except Exception:
            pass
        self.log("开始按需下载 NVIDIA Streamline 的 8 个 DLL（约 35 MB，只取运行时文件，来自 NVIDIA 官方源/国内镜像）…", "accent")
        self._start_component_download("nvidia")

    def _open_path(self, path):
        try:
            p = Path(path)
            if p.is_file():
                os.startfile(long_path(p))
            elif p.is_dir():
                os.startfile(long_path(p))
        except Exception as e:
            self.log(f"打开目录失败：{e}", "warn")

    def _package_prompt(self, game, force_cb=None):
        """包不完整时的专门弹窗：列出缺的 DLL，能自动补就自动补。"""
        dlg = getattr(self, "_pkg_dialog", None)
        try:
            if dlg is not None and dlg.winfo_exists():
                dlg.lift()
                return
        except Exception:
            pass

        def work():
            try:
                return core.package_report(game.dir, game.exe,
                                           getattr(game, "rpf_files", None))
            except Exception as e:
                return {"error": str(e), "missing_dll": list(
                    getattr(game, "missing_dll", None) or [])}

        def done(rep):
            if self._closing:
                return
            # 1) 启动器自带 4 个最常丢的 DLL：能补就直接补到 exe 旁边。
            try:
                target = Path(rep.get("exe")).parent if rep.get("exe") else (
                    Path(game.exe).parent if game.exe else game.dir)
                fix = core.fix_bundled_dlls(target, rep.get("missing_dll"))
                if fix.get("copied"):
                    self.log("已用启动器内置文件补齐：" + "、".join(fix["copied"])
                             + " → " + str(target), "ok")
                    fresh = core.package_report(
                        rep.get("dir") or game.dir, rep.get("exe") or game.exe)
                    if not fresh.get("missing_dll"):
                        self.log("缺失 DLL 已补齐，重新检测后继续启动。", "ok")
                        self.after(150, lambda: self.launch())
                        return
            except Exception as e:
                LOG.write("WARN", f"内置 DLL 补齐失败：{e}")
            # 2) 再从子目录里找“放错层”的同名 DLL。
            try:
                fix = core.fix_relocatable_dlls(rep)
                if fix.get("copied"):
                    self.log("包完整性自动修复：已把 " + "、".join(fix["copied"])
                             + " 复制到游戏 exe 旁边。", "ok")
                    fresh = core.package_report(
                        rep.get("dir") or game.dir, rep.get("exe") or game.exe)
                    if not fresh.get("missing_dll"):
                        self.log("缺失 DLL 已补齐，重新检测后继续启动。", "ok")
                        self.after(150, lambda: self.launch())
                        return
                    rep = fresh
            except Exception as e:
                LOG.write("WARN", f"自动补 DLL 失败：{e}")
            # 关键：旧 1.9.8 在 missing_dll 为空时仍弹空缺失提示，
            # 把“路径/包检测误报”伪装成缺包。先做一次干净的完整性复核：
            # 有 exe、有 rpf、没有 nested、没有缺 DLL，就不该再拦启动。
            try:
                if not rep.get("missing_dll") and rep.get("ok"):
                    self.log("包完整性复核通过：exe、rpf 和必需 DLL 都在，继续启动。", "ok")
                    if force_cb:
                        force_cb()
                    else:
                        self.after(120, lambda: self.launch(force_package=True))
                    return
            except Exception:
                pass
            self._show_package_dialog(game, rep, force_cb)

        self.run_bg(work, done, replace=True)

    def _package_block(self, game, reason: str = "") -> bool:
        """启动失败时先判包完整性；缺 DLL 就弹补包窗，不再盲目重试。"""
        try:
            rep = core.package_report(game.dir, game.exe,
                                      getattr(game, "rpf_files", None))
        except Exception as e:
            LOG.write("WARN", f"包完整性复查失败：{e}")
            return False
        if rep.get("missing_dll"):
            self.log((reason + "；" if reason else "") + "包不完整，缺 "
                     + "、".join(rep["missing_dll"]) + "，停止重试。", "err")
            self._show_package_dialog(game, rep)
            return True
        return False

    def _show_package_dialog(self, game, rep, force_cb=None):
        missing = list((rep or {}).get("missing_dll") or [])
        archives = list((rep or {}).get("archives") or [])
        reasons = []
        if not (rep or {}).get("exe"):
            reasons.append("没有在所选目录找到游戏主程序（exe 可能在更深一层目录）")
        if not (rep or {}).get("has_rpf"):
            reasons.append("没有找到 .rpf 本体文件（可能选到了外层文件夹）")
        if (rep or {}).get("nested"):
            reasons.append(f"检测到游戏文件在子目录：{rep.get('nested')}")
        if not (rep or {}).get("dir"):
            reasons.append("游戏目录为空或不可读")
        path_only = not missing and bool(reasons)
        dlg = tk.Toplevel(self)
        self._pkg_dialog = dlg
        dlg.title("游戏包路径需要确认" if path_only else "游戏包不完整")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.protocol("WM_DELETE_WINDOW", lambda: self._close_pkg_dialog())
        w, h = 660, (540 if archives else (500 if path_only else 470))
        center_dialog(dlg, self, w, h)

        tk.Label(dlg, text="游戏文件路径不对，先确认目录" if path_only
                 else "游戏包不完整，启动会直接断点", bg=BG, fg=GOLD if path_only else RED,
                 font=font(15, True)).pack(anchor="w", padx=22, pady=(18, 4))
        tk.Label(dlg, text=("没有缺失 DLL；问题在目录定位。请核对下面的真实路径，"
                            "不要只选到外层文件夹。" if path_only else
                            "移植层日志已经写明：缺下面这些 DLL 时会在 System Init 触发 "
                            "0x80000003，换控制台/relay/未实现接口都没用。"),
                 bg=BG, fg=TXT2, font=font(9.5), justify="left", wraplength=610)\
            .pack(anchor="w", padx=22, pady=(0, 10))
        card = tk.Frame(dlg, bg=BG2, highlightthickness=1, highlightbackground=LINE)
        card.pack(fill="x", padx=22, pady=(0, 10))
        if missing:
            for name in missing:
                row = tk.Frame(card, bg=BG2)
                row.pack(fill="x", padx=14, pady=3)
                tk.Label(row, text="✘", bg=BG2, fg=RED, font=font(10, True)).pack(side="left")
                tk.Label(row, text=name, bg=BG2, fg=TXT, font=mono(9.5)).pack(
                    side="left", padx=(8, 0))
        elif reasons:
            for text in reasons:
                tk.Label(card, text="• " + text, bg=BG2, fg=GOLD, font=font(9),
                         anchor="w", justify="left", wraplength=590)\
                    .pack(fill="x", padx=14, pady=3)
            try:
                tk.Label(card, text="当前检测目录：" + str((rep or {}).get("dir") or game.dir),
                         bg=BG2, fg=TXT3, font=mono(8.5), anchor="w",
                         justify="left", wraplength=590).pack(fill="x", padx=14, pady=(3, 7))
            except Exception:
                pass
        else:
            tk.Label(card, text="包完整性检查未发现缺失 DLL；如果仍无法启动，"
                               "请点“重新检测包完整性”或查看日志。", bg=BG2,
                     fg=GREEN, font=font(9), justify="left", wraplength=590)\
                .pack(anchor="w", padx=14, pady=8)
        if archives:
            tk.Label(dlg, text=f"另外检测到 {len(archives)} 个分卷/压缩包（"
                              f"{Path(archives[0]).name} 等）：如果本体还没解压，"
                              "先解压到游戏目录；如果已经解压，直接选完整包目录补文件。",
                     bg=BG, fg=GOLD, font=font(9), justify="left", wraplength=610)\
                .pack(anchor="w", padx=22, pady=(0, 8))
        bundled = list((rep or {}).get("bundled_available") or [])
        if bundled:
            tk.Label(dlg, text="启动器已内置：" + "、".join(bundled)
                              + "，可以直接点“内置文件修复”。",
                     bg=BG, fg=GREEN, font=font(9), justify="left", wraplength=610)\
                .pack(anchor="w", padx=22, pady=(0, 6))
        tip = tk.Label(dlg, text="", bg=BG, fg=TXT3, font=font(9), wraplength=610,
                       justify="left")
        tip.pack(anchor="w", padx=22, pady=(0, 6))
        bottom = tk.Frame(dlg, bg=BG)
        bottom.pack(fill="x", side="bottom", padx=22, pady=(6, 16))

        def choose_source():
            src = filedialog.askdirectory(
                parent=dlg, title="选择包含这些 DLL 的完整游戏目录")
            if not src:
                return
            res = core.copy_missing_dlls(
                src, Path(game.exe).parent if game.exe else game.dir, missing)
            if res.get("copied"):
                tip.configure(text="已复制：" + "、".join(res["copied"])
                              + "。关闭窗口后重新点启动。", fg=GREEN)
                self.log("从完整包补齐：" + "、".join(res["copied"]), "ok")
            elif res.get("skipped"):
                tip.configure(text="目标目录里已有同名文件，未覆盖。", fg=GOLD)
            else:
                tip.configure(text="没有补到文件：" + "；".join(res.get("failed") or [])[:300],
                              fg=RED)

        def still_launch():
            self._close_pkg_dialog()
            if force_cb:
                try:
                    force_cb()
                except Exception:
                    LOG.write("ERR", traceback.format_exc())
                    self.after(100, lambda: self.launch(force_package=True))
            else:
                self.after(100, lambda: self.launch(force_package=True))

        def builtin_fix():
            target = Path(game.exe).parent if game.exe else game.dir
            res = core.fix_bundled_dlls(target, missing)
            if res.get("copied"):
                self.log("内置修复已复制：" + "、".join(res["copied"]), "ok")
                self._close_pkg_dialog()
                self.after(120, lambda: self.launch())
            else:
                tip.configure(text="内置修复没复制成功：" +
                              "；".join(res.get("failed") or [])[:300], fg=RED)

        def recheck_package():
            self._close_pkg_dialog()
            try:
                fresh = probe_dir(game.dir)
                self._apply_info(fresh)
                if fresh.ready:
                    self.log("重新检测：包已完整，可以启动。", "ok")
                else:
                    self.log("重新检测：" + (fresh.note or "仍不完整"), "warn")
            except Exception as e:
                self.log(f"重新检测失败：{e}", "err")

        def open_archive_dir():
            if archives:
                self._open_path(Path(archives[0]).parent)
            else:
                self._open_path(Path(game.dir))

        def extract_archive():
            self._extract_archives_with_7zip(archives, parent=dlg,
                                             on_done=recheck_package)

        if archives:
            arow = tk.Frame(dlg, bg=BG)
            arow.pack(fill="x", padx=22, pady=(0, 6))
            RButton(arow, "解压到…", extract_archive, width=104, height=34,
                    style="secondary", f=font(9)).pack(side="left")
            RButton(arow, "打开压缩包目录", open_archive_dir, width=140, height=34,
                    style="ghost", f=font(8.5)).pack(side="left", padx=6)
            RButton(arow, "重新检测", recheck_package, width=92, height=34,
                    style="ghost", f=font(8.5)).pack(side="left")

        RButton(bottom, "选完整包目录补文件" if missing else "重新检测包完整性",
                choose_source if missing else recheck_package,
                width=190, height=42, style="primary", f=font(10, True)).pack(side="left")
        if bundled:
            RButton(bottom, "内置文件修复", builtin_fix, width=140, height=42,
                    style="secondary", f=font(9.5)).pack(side="left", padx=8)
        RButton(bottom, "打开游戏目录", lambda: self._open_path(
            Path(game.exe).parent if game.exe else game.dir), width=140, height=42,
            style="secondary", f=font(9.5)).pack(side="left", padx=8)
        RButton(bottom, "仍然启动（不推荐）", still_launch, width=170, height=42,
                style="ghost", f=font(9)).pack(side="right")
        show_modal(dlg, master=self)

    def _extract_archives_with_7zip(self, archives, parent=None, on_done=None):
        """压缩包一键解压：目标由用户选，7z 用 -aos 不覆盖已有文件。"""
        if not archives:
            return
        out = filedialog.askdirectory(
            parent=parent or self, title="选择解压目标目录（建议选游戏根目录）")
        if not out:
            return
        seven = core.find_7zip()
        if not seven:
            messagebox.showwarning(
                "没有 7-Zip", "没找到 7-Zip/NanaZip。请先安装 7-Zip，"
                              "或手动右键压缩包解压到游戏目录。", parent=parent or self)
            return
        arc = Path(archives[0])
        # 分卷包从 .001/.part1 开始最稳；7z 也接受任意卷，但首卷命中率高。
        m = re.match(r"(.+\.7z)\.\d{3}$", arc.name, re.I)
        if m:
            first = arc.with_name(m.group(1) + ".001")
            if first.is_file():
                arc = first
        try:
            os.makedirs(out, exist_ok=True)
        except Exception as e:
            messagebox.showerror("目标目录不可写", str(e), parent=parent or self)
            return
        self.log("开始 7-Zip 解压：" + str(arc) + " → " + out, "info")

        def work():
            r = subprocess.run(
                [str(seven), "x", str(arc), "-o" + str(out), "-aos", "-y"],
                capture_output=True, text=True, timeout=3600,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            tail = ((r.stdout or "") + "\n" + (r.stderr or ""))[-1200:]
            return {"code": r.returncode, "tail": tail, "out": out}

        def done(res):
            if self._closing:
                return
            if res.get("code") == 0:
                self.log("解压完成：" + str(res.get("out")), "ok")
                if on_done:
                    try:
                        on_done()
                    except Exception:
                        LOG.write("ERR", traceback.format_exc())
            else:
                messagebox.showerror(
                    "解压失败", f"7-Zip 返回 {res.get('code')}："
                                f"{res.get('tail', '')[-500:]}", parent=parent or self)
        self.run_bg(work, done, replace=False)

    def _close_pkg_dialog(self):
        dlg = getattr(self, "_pkg_dialog", None)
        self._pkg_dialog = None
        try:
            if dlg is not None and dlg.winfo_exists():
                dlg.grab_release()
                dlg.destroy()
        except Exception:
            pass


    def _show_first_run_tip(self):
        """第一次启动的“进游戏按回车”提示；只弹一次，看完再走缺游戏引导。"""
        if self._closing:
            return
        old = getattr(self, "_first_run_dlg", None)
        try:
            if old is not None and old.winfo_exists():
                old.lift()
                return
        except Exception:
            pass
        if not bool(self.cfg.get("first_run_tip_190", True)):
            self.after(200, lambda: self._maybe_show_game_guide(getattr(self, "info", None)))
            return

        dlg = tk.Toplevel(self)
        self._first_run_dlg = dlg
        dlg.title("第一次进游戏必看")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        center_dialog(dlg, self, 640, 430)

        def done():
            self.cfg["first_run_tip_190"] = False
            try:
                self.save_cfg(quiet=True)
            except Exception:
                LOG.write("WARN", "首次启动提示标记写入失败：" + traceback.format_exc())
            try:
                dlg.grab_release()
            except Exception:
                pass
            try:
                dlg.destroy()
            except Exception:
                pass
            self._first_run_dlg = None
            self.after(250, lambda: self._maybe_show_game_guide(
                getattr(self, "info", None)))

        dlg.protocol("WM_DELETE_WINDOW", done)

        tk.Label(dlg, text="第一次进游戏，先看这一条", bg=BG, fg=TXT,
                 font=font(16, True)).pack(anchor="w", padx=24, pady=(20, 4))
        tk.Label(dlg, text="只在第一次启动显示；看完会自动记住，不再打扰。",
                 bg=BG, fg=TXT3, font=font(9)).pack(anchor="w", padx=24, pady=(0, 14))

        card = tk.Frame(dlg, bg=BG2, highlightthickness=1, highlightbackground=LINE)
        card.pack(fill="both", expand=True, padx=24, pady=(0, 14))

        row1 = tk.Frame(card, bg=BG2)
        row1.pack(fill="x", padx=18, pady=(18, 8))
        tk.Label(row1, text="1", bg=ACCENT, fg="#ffffff", font=font(12, True),
                 width=2).pack(side="left", padx=(0, 12))
        tk.Label(row1, text="进入游戏后，如果右下角出现英文提示，直接按一下空格键（Space）即可进入游戏。",
                 bg=BG2, fg=TXT, font=font(11), justify="left", anchor="w",
                 wraplength=520).pack(side="left", fill="x", expand=True)

        row2 = tk.Frame(card, bg=BG2)
        row2.pack(fill="x", padx=18, pady=(4, 8))
        tk.Label(row2, text="2", bg=BG3, fg=TXT2, font=font(12, True),
                 width=2).pack(side="left", padx=(0, 12))
        tk.Label(row2, text="英文一般是在问“按什么键继续/确认”，不用改设置，按 Space 就能过。",
                 bg=BG2, fg=TXT2, font=font(10), justify="left", anchor="w",
                 wraplength=520).pack(side="left", fill="x", expand=True)

        row3 = tk.Frame(card, bg=BG2)
        row3.pack(fill="x", padx=18, pady=(4, 18))
        tk.Label(row3, text="3", bg=BG3, fg=TXT2, font=font(12, True),
                 width=2).pack(side="left", padx=(0, 12))
        tk.Label(row3, text="其它按键和操作不熟：启动器左侧「键位设置」页有完整说明。",
                 bg=BG2, fg=GREEN, font=font(10), justify="left", anchor="w",
                 wraplength=520).pack(side="left", fill="x", expand=True)

        bottom = tk.Frame(dlg, bg=BG)
        bottom.pack(fill="x", side="bottom", padx=24, pady=(0, 18))
        RButton(bottom, "知道了，进游戏", done, width=176, height=42,
                style="primary", f=font(10, True)).pack(side="left")
        tk.Label(bottom, text="VICTORY · 1.9.0 首次启动提示", bg=BG, fg=TXT3,
                 font=font(8.5)).pack(side="right")

        show_modal(dlg, self, topmost=True, focus=True)

    def _close_game_guide(self):
        """收掉缺文件/缺 exe 引导；检测完成或结果变完整时用。"""
        timer = getattr(self, "_game_guide_timer", None)
        self._game_guide_timer = None
        if timer is not None:
            try:
                self.after_cancel(timer)
            except Exception:
                pass
        dlg = getattr(self, "_game_guide", None)
        self._game_guide = None
        self._game_guide_sig = ""
        self._game_guide_pending = None
        timer = getattr(self, "_game_guide_retry", None)
        self._game_guide_retry = None
        if timer is not None:
            try:
                self.after_cancel(timer)
            except Exception:
                pass
        if dlg is None:
            return
        try:
            if dlg.winfo_exists():
                dlg.grab_release()
                dlg.destroy()
        except Exception:
            pass

    def _maybe_show_game_guide(self, info=None, force: bool = False):
        """主界面显示后，同一缺失状态每个会话只自动弹一次。"""
        if self._closing or self.smoke or getattr(self, "_ui_locked", False):
            return
        # 扫描未完成/失败时不拿占位 self.info 判缺文件；等 _after_detect 再决定。
        if getattr(self, "_detect_inflight", False) \
                or not getattr(self, "_detect_done", False) \
                or getattr(self, "_detect_failed", False):
            return
        if self._auto_modal_busy():
            return
        # 首次提示是 1.9.0 的第一优先模态窗，没点掉之前不让缺游戏/缺包引导
        # 叠上来抢焦点。首次提示 done() 里会再调一次本函数。
        if bool(self.cfg.get("first_run_tip_190", True)):
            return
        if info is None:
            info = getattr(self, "info", None)
        kind = self._missing_game_kind(info)
        if not kind:
            self._game_guide_sig = ""
            return
        if getattr(self, "_game_guide", None) is not None:
            try:
                if self._game_guide.winfo_exists():
                    self._game_guide.lift()
                    return
            except Exception:
                self._game_guide = None
        sig = (f"{kind}|{getattr(info, 'dir', '')}|{getattr(info, 'exe', '')}|"
               f"{getattr(info, 'has_body', False)}|"
               f"{len(list(getattr(info, 'archives', None) or []))}|"
               f"{','.join(list(getattr(info, 'missing_dll', None) or []))}")
        if not force and sig == getattr(self, "_game_guide_sig", ""):
            return
        self._game_guide_sig = sig
        self._open_game_guide_dialog(kind, info, sig)

    def _open_game_guide_dialog(self, kind: str, info, sig: str):
        """实际创建引导窗；只允许当前缺失签名打开，避免延迟期间状态变了还弹旧窗。"""
        self._game_guide_timer = None
        if self._closing or getattr(self, "_no_auto_dialogs", lambda: False)() \
                or getattr(self, "_ui_locked", False):
            return
        if sig != getattr(self, "_game_guide_sig", ""):
            return
        # 首次提示已经占着模态时，不能后发先至抢 grab；否则它的按钮
        # 会被压在下面点不动。先记住这次引导，等对方关掉再补弹。
        if self._auto_modal_busy():
            self._game_guide_pending = (kind, info, sig)
            self._schedule_pending_game_guide()
            return
        self._game_guide_pending = None
        old = getattr(self, "_game_guide", None)
        try:
            if old is not None and old.winfo_exists():
                old.destroy()
        except Exception:
            pass
        try:
            self._game_guide = GameGuideOverlay(
                self, kind, lambda action, k=kind: self._on_game_guide_choice(action, k),
                info=info)
        except Exception:
            LOG.write("ERR", traceback.format_exc())
            self._game_guide = None

    def _schedule_pending_game_guide(self, delay: int = 320):
        """等当前模态关闭后重试；每轮只挂一个定时器。"""
        if getattr(self, "_game_guide_pending", None) is None:
            return
        old = getattr(self, "_game_guide_retry", None)
        if old is not None:
            return
        try:
            self._game_guide_retry = self.after(delay, self._retry_pending_game_guide)
        except Exception:
            self._game_guide_retry = None

    def _retry_pending_game_guide(self):
        self._game_guide_retry = None
        pending = getattr(self, "_game_guide_pending", None)
        if pending is None or self._closing:
            return
        if self._modal_open("_game_guide"):
            self._game_guide_pending = None
            return
        if self._auto_modal_busy():
            self._schedule_pending_game_guide(360)
            return
        kind, info, sig = pending
        self._game_guide_pending = None
        if sig == getattr(self, "_game_guide_sig", ""):
            self._open_game_guide_dialog(kind, info, sig)

    def _on_game_guide_choice(self, action: str, kind: str):
        self._game_guide = None
        if action == "download":
            self.open_url(GAME_BODY_QUARK_LINK if kind == "body" else GAME_EXE_LINK)
        elif action == "folder":
            archives = list(getattr(getattr(self, "info", None), "archives", None) or [])
            if archives:
                self._open_path(Path(archives[0]).parent)
        elif action == "browse":
            self.go("launch")
            self.after(120, self._focus_browse)
        elif action == "extract":
            archives = list(getattr(getattr(self, "info", None), "archives", None) or [])
            self._extract_archives_with_7zip(
                archives, on_done=self._recheck_game_after_extract)

    def _recheck_game_after_extract(self):
        """解压后重新探测：自动下钻/分层合并后若齐了，直接告诉用户可启动。"""
        raw = (self.dir_var.get() or "").strip()
        if not raw or raw == NO_GAME_TEXT:
            raw = str(getattr(getattr(self, "info", None), "selected", "") or "")
        try:
            fresh = probe_dir(raw) if raw else core.GameInfo(note="未找到游戏目录")
            self._apply_info(fresh)
            if fresh.ready:
                self.log("解压后检测：包已完整，可以启动。", "ok")
            else:
                self._maybe_show_game_guide(fresh, force=True)
        except Exception:
            LOG.write("ERR", traceback.format_exc())

    def _focus_browse(self):
        try:
            self.go("launch")
            self.dir_entry.focus_set()
            self.dir_entry.selection_range(0, tk.END)
            self.browse_btn.theme("gold")
            self.after(1200, lambda: self.browse_btn.theme("ghost"))
            self.log("请在启动页点“浏览”，选到 game_scarlett_master.exe 所在的那一层。", "info")
        except Exception:
            pass


    def _apply_info(self, info):
        self.info = info
        # 手动选择的目录即使不完整也要显示出来；自动检测的“只有 exe”
        # 候选不再写回 cfg，避免 D:\GamePP 这种错误目录被持久化。
        display = info.dir or getattr(info, "selected", None)
        if display:
            self.dir_var.set(str(display))
        else:
            self.dir_var.set(NO_GAME_TEXT)
        if info.dir and info.ready:
            self.cfg["game_dir"] = str(info.dir)
        self.save_cfg(quiet=True)
        ready = bool(info.dir and info.exe and info.has_body)
        # 不再因为目录不完整永久禁用启动按钮；点击时走缺失引导。
        self._sync_launch_buttons()

        def setrow(key, text, ok):
            lb = self.info_labels.get(key)
            if lb:
                lb.configure(text=text, fg=GREEN if ok else (GOLD if text.startswith("部分") else RED))

        setrow("state", info.note or "—",
               bool(info.ready) and not list(getattr(info, "missing_dll", None) or []))
        setrow("exe", str(info.exe) if info.exe else "缺", bool(info.exe))
        if info.has_body:
            names = "、".join(Path(x).name for x in info.rpf_files[:2])
            more = f" 等 {len(info.rpf_files)} 个" if len(info.rpf_files) > 2 else ""
            setrow("rpf", f"{len(info.rpf_files)} 个（{names}{more}）", True)
        else:
            setrow("rpf", "没找到任何 .rpf", False)

        rt = self.rt_report(refresh=True)
        exe_rt = rt.get("exe") or {}
        core_rt = rt.get("core") or {}
        kind = exe_rt.get("kind", "missing")
        if not rt.get("needs_agility_dll"):
            # 不带 D3D12SDK 导出的层（fox 等）走系统 D3D12，包内 Core 只是备用
            setrow("core", (f"{core_rt.get('version') or '未读出版本'}（{core_rt.get('human') or '无'}）"
                            "· 当前层不需要，留作备用") if core_rt.get("exists")
                   else "不需要（当前层走系统 D3D12）", True)
        elif core_rt.get("exists"):
            bit = "" if core_rt.get("is64") in (None, True) else " · 32位不匹配"
            setrow("core", f"{core_rt.get('version') or '版本未读到'}（{core_rt.get('human')}{bit}）",
                   bool(core_rt.get("version")))
        else:
            setrow("core", f"缺 D3D12Core.dll（{core_rt.get('path')}）", False)

        if kind == "sdk":
            setrow("agil", "带 D3D12SDK 导出（走包内 Agility）", True)
        elif kind == "fox":
            setrow("agil", "fox Rust 层（不导出 D3D12SDK 属正常，走系统 D3D12）", True)
        elif kind == "unknown":
            setrow("agil", "未识别层：无 D3D12SDK 导出，走系统 D3D12（可能黑屏）", False)
            self.info_labels["agil"].configure(fg=GOLD)
        else:
            setrow("agil", "缺 bin\\victory.exe", False)

        if hasattr(self, "rt_label"):
            text, color = self.rt_short(rt)
            self.rt_label.configure(text=text, fg=color)
            try:
                if rt.get("problems"):
                    self.rt_fix.pack(side="right", padx=(6, 0))
                else:
                    self.rt_fix.pack_forget()
            except Exception:
                pass

        self._refresh_chips()

    def _sync_launch_buttons(self):
        """按 _ui_locked 同步启动按钮的可用状态。

        启动器放进游戏目录时检测几乎瞬间完成，可能在界面还没解锁时
        就调用 _apply_info；解锁后必须再同步一次，避免按钮一直是灰的。
        """
        enabled = not getattr(self, "_ui_locked", False)
        for name in ("btn_launch", "btn_launch_v"):
            btn = getattr(self, name, None)
            if btn is None:
                continue
            try:
                btn.set_enabled(enabled)
            except Exception:
                pass

    def save_cfg(self, quiet: bool = False):
        # --smoke 只是自检能不能把界面建起来，界面控件是默认值，
        # 不能拿它覆盖用户真实配置。以前 smoke 会把 graphics 写回
        # balanced / 0.7 / framegen=2，看起来像"启动器自己改画质"。
        if getattr(self, "smoke", False) or getattr(self, "_smoke", False):
            return
        self.cfg["console"] = self.var_console.get()
        self.cfg["unimplemented"] = self.var_unimpl.get()
        self.cfg["relay"] = self.var_relay.get()
        self.cfg["log"] = self.var_loglevel.get()
        if hasattr(self, "g_vars"):
            try:
                self.cfg["graphics"] = self._video_collect()
            except Exception:
                self.cfg["graphics"] = normalize_graphics(self.cfg.get("graphics"))
        self.cfg["auto_detect"] = bool(self.var_auto.get()) if hasattr(self, "var_auto") else True
        # 下拉框连续变化时合并成一次落盘（320ms 去抖），避免每次选择都写盘+镜像
        if quiet:
            self._flush_cfg(quiet=True)
            return
        self._cfg_timer = getattr(self, "_cfg_timer", None)
        if self._cfg_timer is None:
            self._cfg_timer = self.after(320, self._flush_cfg)

    def _flush_cfg(self, quiet: bool = False):
        self._cfg_timer = None
        if save_json(app_dir() / "config.json", self.cfg) and not quiet:
            self.log("配置已保存。", "dim")
        self._mirror_data()

    # 启动

    def _env_missing(self, game, allow_package: bool = False) -> tuple[list[str], list[str]]:
        """返回（缺了就不能启动的，能启动但要提醒的）。

        起和真实运行需求对齐：只有“带 D3D12SDK 导出”的层才必须用
        包内 bin\\D3D12\\D3D12Core.dll；fox 层走系统 D3D12，缺它也能跑。
        旧版一律把它当致命项，结果 fox 用户每次都被拦一次。
        """
        fatal, soft = [], []
        # NVIDIA 分支：选了 DLSS/插帧却没 Streamline，启动会直接失败。
        if str(self.cfg.get("layer") or "") == NVIDIA_LAYER_ID:
            try:
                gf = normalize_graphics(self.cfg.get("graphics"))
                if gf.get("dlss") != "off" or int(gf.get("framegen") or 0) > 0:
                    sdk = self._nvidia_sdk_dir()
                    if not (sdk / "sl.interposer.dll").is_file():
                        fatal.append("缺 NVIDIA Streamline 组件（sl.interposer.dll 等 8 个 "
                                     "DLL）：先下载 DLSS 组件，或先把 DLSS/插帧改回“关闭”")
                if gf.get("dlssg_sm86") and str(self.cfg.get("layer") or "") != NVIDIA_LAYER_ID:
                    cap = nvidia_fg.capability(self.root_dir, self.cfg.get("hw_result"))
                    if not cap.get("series"):
                        soft.append("还没读到显卡型号：先跑一次“配置体检”，"
                                    "否则无法确认 dlssg_sm86 是否适用于这台机器")
                    elif cap.get("series") not in ("turing", "ampere"):
                        fatal.append("dlssg_sm86 只适用于 RTX 20/30；当前显卡是 " +
                                     (cap.get("name") or "未知型号") +
                                     "，请把兼容层关掉（40/50 用官方帧生成）")
                    elif not cap.get("source_ok"):
                        fatal.append("缺 dlssg_sm86 运行库（winmm.dll / dlssg_sm86.ini / "
                                     "dlssg_sm86 目录）：重新解压启动器完整包，或关掉兼容层")
                    elif cap.get("driver_ok") is False:
                        fatal.append("dlssg_sm86 要求 NVIDIA R580 以上；当前驱动 " +
                                     (cap.get("driver") or "未知") +
                                     "，先更新驱动，或关掉兼容层")
                    elif cap.get("hags") is False:
                        soft.append("HAGS 未开启：dlssg_sm86 帧生成不会生效；"
                                    "到画质页 Windows 10 专项开启并重启")
            except Exception:
                pass
        # 外部插帧 / HAGS 的启动前提醒；不满足只会回退，不拦启动。
        try:
            ext = fg.normalize_external(self.cfg.get("external_fg"))
            if ext.get("mode") == "afmf":
                cap = fg.afmf_capability()
                if not cap.get("usable"):
                    soft.append("AFMF 2 当前不可用，启动时会自动回退：" +
                                "；".join((cap.get("reasons") or [])[:2]))
                if not ext.get("borderless", True):
                    soft.append("AFMF 需要无边框全屏，但该选项被关掉了；外部插帧不会启用")
            elif ext.get("mode") == "lsfg":
                cap = fg.lsfg_capability()
                if not cap.get("usable"):
                    soft.append("Lossless Scaling 当前不可用，启动时会自动回退：" +
                                "；".join((cap.get("reasons") or [])[:2]))
                if not ext.get("borderless", True):
                    soft.append("LSFG 需要无边框全屏，但该选项被关掉了；外部插帧不会启用")
            if str(self.cfg.get("layer") or "") == NVIDIA_LAYER_ID:
                gf = normalize_graphics(self.cfg.get("graphics"))
                if int(gf.get("framegen") or 0) > 0:
                    hs = fg.hags_state()
                    if hs.get("enabled") is not True:
                        soft.append("HAGS 未确认开启：DLSS 帧生成要求“硬件加速 GPU 计划”；"
                                    "到画质页 Windows 10 专项开启并重启")
        except Exception:
            pass
        if os.name == "nt":
            try:
                build = int(getattr(sys.getwindowsversion(), "build", 0) or 0)
                if build and build < 19041:
                    fatal.append(f"系统版本太老（build {build}）：需要 Windows 10 2004 / "
                                 "build 19041 以上，DirectStorage/D3D12 才可用")
            except Exception:
                pass
            try:
                import ctypes
                if not ctypes.windll.kernel32.IsProcessorFeaturePresent(40):
                    fatal.append("CPU 不支持 AVX2：移植层会直接非法指令退出，无法启动")
            except Exception:
                pass
            try:
                root = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32"
                extra = Path(game.exe).parent if getattr(game, "exe", None) else None
                for dll in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll"):
                    if not (root / dll).is_file() and not (extra and (extra / dll).is_file()):
                        fatal.append(f"缺 VC++ 运行库：{dll}（装 Microsoft Visual C++ "
                                     "2015-2022 x64 运行库）")
            except Exception:
                pass
            try:
                import ctypes
                from ctypes import wintypes

                ram_gb = physically_installed_ram_gb()
                if not ram_gb:
                    class _MEMSTATUS(ctypes.Structure):
                        _fields_ = [("dwLength", wintypes.DWORD),
                                    ("dwMemoryLoad", wintypes.DWORD),
                                    ("ullTotalPhys", ctypes.c_ulonglong),
                                    ("ullAvailPhys", ctypes.c_ulonglong),
                                    ("ullTotalPageFile", ctypes.c_ulonglong),
                                    ("ullAvailPageFile", ctypes.c_ulonglong),
                                    ("ullTotalVirtual", ctypes.c_ulonglong),
                                    ("ullAvailVirtual", ctypes.c_ulonglong),
                                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
                    ms = _MEMSTATUS()
                    ms.dwLength = ctypes.sizeof(_MEMSTATUS)
                    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
                    ram_gb = ms.ullTotalPhys / (1024 ** 3)
                if ram_gb and ram_gb < 15.0:
                    fatal.append(f"物理内存只有 {ram_gb:.1f} GB：低于 16 GB 下限，"
                                 "进游戏会频繁换页/崩溃")
                elif ram_gb and ram_gb < 31.0:
                    soft.append(f"物理内存 {ram_gb:.1f} GB：建议 32 GB，"
                                "16 GB 会自动收紧纹理预算")
            except Exception:
                pass
            try:
                _mem = memory_status()
                _commit = float(_mem.get("avail_commit_gib") or 0)
                _avail = float(_mem.get("avail_phys_gib") or 0)
                if _mem:
                    self.log(f"内存预检：物理可用 {_avail:.1f} GiB，"
                             f"提交可用 {_commit:.1f} GiB，负载 {_mem.get('load_percent')}%",
                             "dim")
                # 现场日志：available_commit_mib=923 时仍在启动，随后 0x80000003。
                # 低于 2.5 GiB 提交空间直接拦，低于 4 GiB 给明确提醒。
                if _commit and _commit < 2.5:
                    fatal.append(f"可用提交内存只有 {_commit:.1f} GiB：低于 2.5 GiB，"
                                 "进游戏会在 XUser/纹理初始化处崩溃；请关闭后台程序或调大页面文件")
                elif _commit and _commit < 4.0:
                    soft.append(f"可用提交内存 {_commit:.1f} GiB：建议至少 4 GiB，"
                                "否则过场/进游戏可能卡死")
            except Exception as e:
                LOG.write("WARN", f"内存预检异常（继续）：{e}")
            try:
                if getattr(game, "dir", None):
                    free_gb = shutil.disk_usage(str(game.dir)).free / (1024 ** 3)
                    if free_gb < 5:
                        fatal.append(f"游戏盘只剩 {free_gb:.0f} GB：连缓存/存档写入都不够")
                    elif free_gb < 20:
                        soft.append(f"游戏盘只剩 {free_gb:.0f} GB：建议清出 20 GB 给缓存/着色器")
            except Exception:
                pass
        if not game.exe:
            fatal.append(f"游戏 exe：{GAME_EXE_NAME}")
        if not game.has_body:
            fatal.append("本体文件：没找到任何 .rpf（确认本体下全了）")
        elif not getattr(game, "rpf_headers_ok", True):
            fatal.append(getattr(game, "package_note", "")
                         or "RPF 文件头损坏（不是 9FPR），包可能被截断")
        elif not getattr(game, "package_size_ok", True):
            fatal.append(getattr(game, "package_note", "")
                         or "RPF 总量明显不足，本体没下全")
        elif getattr(game, "appdata_missing", False):
            fatal.append(getattr(game, "package_note", "")
                         or "缺 appdata0.rpf，启动会在 XUser 初始化后断点")
        try:
            if game.dir and game.exe:
                dllfix = core.ensure_game_dlls(game.dir, game.exe)
                game.missing_dll = list(dllfix.get("missing") or [])
                if dllfix.get("copied"):
                    self.log("环境预检自动补齐 DLL：" + "、".join(dllfix["copied"]), "ok")
        except Exception as e:
            self.log(f"环境预检补 DLL 失败：{e}", "warn")
        missing_dll = list(getattr(game, "missing_dll", None) or [])
        if missing_dll:
            text = ("游戏包缺 DLL：" + "、".join(missing_dll)
                    + "（缺这些时移植层会直接 0x80000003，换参数没用）")
            if allow_package:
                soft.append(text + "；用户已选择仍然尝试。")
            else:
                fatal.append(text)
        layer = self._layer_meta()
        layer_id = str(layer.get("id") or "fox")
        layer_exe = None
        d3d_dir = None
        if layer_id != "fox":
            try:
                layer_exe = self._layer_exe()
            except Exception:
                layer_exe = None
            if layer_exe and Path(layer_exe).is_file():
                try:
                    drep = d3d12_runtime.provision(
                        layer_exe, self.root_dir, allow_download=True,
                        require_core=(layer_id != "fox"),
                        log=lambda t, lv="dim": self.log(t, lv))
                    if drep.get("needed") and not drep.get("ok"):
                        soft.append("分支 D3D12：" + (drep.get("message") or "精确补齐失败"))
                    d3d_dir = (Path(drep["path"]) if drep.get("path")
                               else Path(layer_exe).parent / "D3D12")
                except Exception as e:
                    soft.append(f"分支 D3D12 补齐失败（{e}）")
                    d3d_dir = Path(layer_exe).parent / "D3D12"
            else:
                soft.append(f"分支「{layer.get('name')}」的运行时文件缺失，启动前需要重新安装")
        rt = self.rt_report(refresh=True, layer_id=layer_id,
                            exe_path=layer_exe, d3d_dir=d3d_dir,
                            require_core=(layer_id != "fox"))
        for p in rt.get("problems") or []:
            if p.get("level") == "fatal":
                fatal.append(p.get("text") or "运行库缺失")
            else:
                soft.append(p.get("text") or "运行库异常")
        # victory.toml 不是启动硬条件：已有就沿用原位置，没有会在启动流程里
        # 写入当前配置根；不能因为 root 与 exe 目录不同就误报“还没生成”。
        try:
            toml_path = core.find_existing_toml(self.root_dir, data_root=self.data_root)
            if not toml_path and getattr(game, "dir", None):
                for cand in (Path(game.dir) / "victory.toml",
                             Path(game.dir).parent / "victory.toml"):
                    if cand.is_file() and cand.stat().st_size > 0:
                        toml_path = cand
                        break
            if toml_path:
                self.log(f"victory.toml 已找到：{toml_path}", "dim")
            else:
                self.log("victory.toml 尚未生成；启动时会按当前配置根写入，不作为缺项。", "dim")
        except Exception:
            pass
        return fatal, soft

    def _ssd_gate(self, cont, media: str, drive: str):
        """游戏不在固态就提醒一句，只提醒、不拦；右下角可勾不再提醒。"""
        if media != "HDD" or self.cfg.get("ssd_skip"):
            cont()
            return
        dlg = tk.Toplevel(self)
        dlg.overrideredirect(True)
        dlg.configure(bg="#2c3445")
        wdt, hgt = 520, 236
        self._center_popup(dlg, wdt, hgt)
        try:
            dlg.attributes("-topmost", True)
            dlg.grab_set()
        except Exception:
            pass
        self._warm_dialog = dlg
        inner = tk.Frame(dlg, bg=BG2)
        inner.pack(fill="both", expand=True, padx=2, pady=2)
        head = tk.Frame(inner, bg=BG2)
        head.pack(fill="x", padx=18, pady=(16, 4))
        tk.Label(head, text="游戏不在固态硬盘", bg=BG2, fg=TXT, font=font(13, True)).pack(side="left")
        tk.Label(head, text="可以不换，照样能进", bg=BG2, fg=TXT3, font=font(9)).pack(side="left", padx=10)
        close = tk.Label(head, text="×", bg=BG2, fg=TXT3, font=font(12), padx=8, cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: (dlg.grab_release(), dlg.destroy()))

        tk.Label(inner, bg=BG2, fg=GOLD, font=font(10), justify="left", anchor="w",
                 wraplength=460,
                 text=f"游戏在 {drive}: 这块机械盘上。贴图流式加载和过场会明显慢，"
                      "换成固态会好很多。").pack(fill="x", padx=18, pady=(8, 10))

        bottom = tk.Frame(inner, bg=BG2)
        bottom.pack(fill="x", side="bottom", padx=18, pady=(6, 16))
        var_skip = tk.BooleanVar(value=False)
        tk.Checkbutton(bottom, text="不再提醒", variable=var_skip, bg=BG2, fg=TXT3,
                       selectcolor=BG3, activebackground=BG2, activeforeground=TXT,
                       font=font(9), highlightthickness=0, bd=0).pack(side="right")

        def go_on():
            if var_skip.get():
                self.cfg["ssd_skip"] = True
                save_json(app_dir() / "config.json", self.cfg)
                self._mirror_data()
            try:
                dlg.grab_release()
                dlg.destroy()
            except Exception:
                pass
            self._warm_dialog = None
            cont()

        RButton(bottom, "仍然启动", go_on, width=130, height=38, style="primary",
                f=font(10, True)).pack(side="left")
        RButton(bottom, "取消", lambda: (dlg.grab_release(), dlg.destroy()), width=90,
                height=38, style="ghost").pack(side="left", padx=8)
        self.log(f"提醒：游戏所在 {drive}: 是机械盘，加载会慢。", "warn")
        self.after(80, lambda: (dlg.lift(), dlg.focus_force()))

    def _texture_preflight(self, game):
        """纹理校验修复：游戏 exe/本体换过但旧着色器缓存还在时，先隔离旧缓存。

        不是删用户数据：整个 shaders/pipelines 目录改名到 cache/stale_<时间>，
        随时能挪回来。这样紫红贴图/旧 PSO 不会继续命中。
        """
        g = normalize_graphics(self.cfg.get("graphics"))
        if not bool(g.get("texture_verify")) or not game.exe:
            return
        try:
            exe = Path(game.exe)
            st = exe.stat()
            body = []
            for n in list(getattr(game, "rpf_files", []) or []):
                try:
                    p = Path(game.dir) / n
                    body.append([str(n), int(p.stat().st_size), int(p.stat().st_mtime)])
                except Exception:
                    body.append([str(n), 0, 0])
            stamp = {"exe": [str(exe), int(st.st_size), int(st.st_mtime)], "rpf": body}
            layer = str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
            base = runtime_cache_root(self.root_dir)
            bases = [base]
            lb = runtime_cache_root(self.root_dir, layer)
            if lb != base:
                bases.append(lb)
            for cache in bases:
                if not cache.is_dir():
                    continue
                sf = cache / ".texture_stamp.json"
                old = load_json(sf, {}) or {}
                if old and old != stamp:
                    dest = cache / f"stale_{now_stamp()}"
                    moved = []
                    for sub in ("shaders", "pipelines", "pipeline-descriptions", ".warm.json"):
                        src = cache / sub
                        if not src.exists():
                            continue
                        try:
                            dest.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(src), str(dest / sub))
                            moved.append(sub)
                        except Exception as e:
                            self.log(f"纹理校验：旧缓存 {sub} 隔离失败：{e}", "warn")
                    if moved:
                        self.log("纹理校验：游戏文件变过，旧缓存已隔离到 "
                                 f"{dest}（{', '.join(moved)}）。", "warn")
                save_json(sf, stamp)
        except Exception as e:
            self.log(f"纹理校验跳过（不影响启动）：{e}", "dim")

    def launch(self, verbose: bool = False, preheat: bool = False,
               force_package: bool = False):
        try:
            if self._game_session_active():
                messagebox.showinfo("游戏正在运行",
                                    "本次游戏已经在运行。\n"
                                    "要重新启动，请先点“结束游戏”或从游戏内退出。",
                                    parent=self)
                return
            if not payload_ready():
                self.log("正在释放内置运行库，稍等再启动…", "dim")
                if not wait_payload(30.0):
                    messagebox.showwarning("运行库还没准备好",
                                           "内置运行库仍在解压（首次启动较慢），请稍后再点启动。",
                                           parent=self)
                    return
            self.save_cfg(quiet=True)
            raw = (self.dir_var.get() or "").strip()
            if raw == NO_GAME_TEXT:
                raw = ""
            # 启动路径不能同步跑完整 probe（大目录最多 25 秒，界面
            # 看起来就是“点启动后卡死”）。先 quick 探测；不完整再共用后台
            # 已经检测到的 self.info，而不是在 UI 线程里重扫。
            game = probe_dir(raw, quick=True) if raw else core.GameInfo(note="未找到游戏目录")
            if raw and not game.ready:
                cached = getattr(self, "info", None)
                try:
                    if (cached and getattr(cached, "dir", None) and cached.ready and
                            core.normalize_path(str(cached.dir)).lower()
                            == core.normalize_path(raw).lower()):
                        game = cached
                except Exception:
                    pass
            self._apply_info(game)
            if (game.exe and game.dir and getattr(game, "exe_misplaced", False)):
                res = core.copy_exe_to_game(game.exe, game.dir)
                if res.get("ok"):
                    game.exe = Path(res["path"])
                    game.exe_misplaced = False
                    self.log(f"已把游戏 exe 放回本体目录：{game.exe}", "ok")
                    try:
                        rep = core.package_report(game.dir, game.exe,
                                                  getattr(game, "rpf_files", None))
                        game.missing_dll = list(rep.get("missing_dll") or [])
                    except Exception:
                        pass
                else:
                    self.log(f"游戏 exe 放回失败：{res.get('error')}", "warn")
            if not game.dir:
                self._maybe_show_game_guide(game, force=True)
                return
            # V1.9.8-fix：四件套先自动补/复核，再谈“缺 DLL 弹窗”。
            # 旧版把顺序反过来：明明能补也要先弹一次窗。
            try:
                dllfix = core.ensure_game_dlls(game.dir, game.exe, search_game=True)
                game.missing_dll = list(dllfix.get("missing") or [])
                if dllfix.get("copied"):
                    self.log("启动前已自动补齐 DLL：" + "、".join(dllfix["copied"])
                             + " → " + str(dllfix.get("target") or ""), "ok")
                if dllfix.get("failed") and not dllfix.get("missing"):
                    self.log("DLL 复核提示：" + "；".join(dllfix["failed"]), "warn")
            except Exception as e:
                LOG.write("WARN", f"启动前自动补 DLL 失败：{e}")
            if not game.exe or not game.has_body:
                self._maybe_show_game_guide(game, force=True)
                return
            if not game.rpf_headers_ok or not game.package_size_ok or game.appdata_missing:
                self._maybe_show_game_guide(game, force=True)
                return
            if getattr(game, "missing_dll", None) and not force_package:
                self._package_prompt(game)
                return
            fatal, soft = self._env_missing(game, allow_package=bool(force_package))
            if fatal or soft:
                # 先检测再告诉用户。弹窗把缺的环境、硬件、磁盘
                # 一次性列清楚，不再用一个 messagebox 只报一两句。
                self._show_preflight_dialog(
                    game, fatal, soft,
                    (lambda: self._after_preflight(game, preheat)) if not fatal else None)
                return
            self.log("启动前环境检查通过：系统/AVX2/VC++ 运行库/内存/磁盘/包完整性均正常。",
                     "ok")
            self._after_preflight(game, preheat)
        except Exception:
            LOG.write("ERR", traceback.format_exc())
            messagebox.showerror("启动失败", traceback.format_exc(limit=3), parent=self)

    def _show_preflight_dialog(self, game, fatal, soft, cont):
        """启动前环境检查报告：先把查出来的情况告诉用户，再决定是否继续。"""
        if getattr(self, "_preflight_dlg", None) is not None:
            try:
                if self._preflight_dlg.winfo_exists():
                    self._preflight_dlg.lift()
                    return
            except Exception:
                pass
        dlg = tk.Toplevel(self)
        self._preflight_dlg = dlg
        dlg.title("启动前环境检查")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.protocol("WM_DELETE_WINDOW", lambda: self._close_preflight())
        center_dialog(dlg, self, 760, 620)

        tk.Label(dlg, text="启动前环境检查", bg=BG, fg=TXT,
                 font=font(15, True)).pack(anchor="w", padx=22, pady=(16, 2))
        head_lbl = tk.Label(
            dlg, text=("不能启动：发现 " + str(len(fatal)) + " 项硬性缺失" if fatal
                       else ("可以启动，但有 " + str(len(soft)) + " 条提醒" if soft
                             else "检查通过：没有缺项")),
            bg=BG, fg=(RED if fatal else (GOLD if soft else GREEN)),
            font=font(9.5, True))
        head_lbl.pack(anchor="w", padx=22, pady=(0, 2))
        tk.Label(dlg, text="先查清楚缺什么，再决定能不能启动；不会在缺环境时硬拉游戏。",
                 bg=BG, fg=TXT3, font=font(9)).pack(anchor="w", padx=22, pady=(0, 10))

        if fatal:
            box = tk.Frame(dlg, bg="#2a1418", highlightthickness=1,
                           highlightbackground="#5b2230")
            box.pack(fill="x", padx=22, pady=(0, 8))
            tk.Label(box, text="不能启动", bg="#2a1418", fg=RED,
                     font=font(10, True)).pack(anchor="w", padx=12, pady=(8, 2))
            for line in fatal:
                tk.Label(box, text="· " + str(line), bg="#2a1418", fg="#ffb3bf",
                         font=font(9), justify="left", wraplength=700).pack(
                             anchor="w", padx=12, pady=1)
            tk.Frame(box, bg="#2a1418", height=6).pack()
        if soft:
            box2 = tk.Frame(dlg, bg="#221d12", highlightthickness=1,
                            highlightbackground="#5a4a1f")
            box2.pack(fill="x", padx=22, pady=(0, 8))
            tk.Label(box2, text="要注意", bg="#221d12", fg=GOLD,
                     font=font(10, True)).pack(anchor="w", padx=12, pady=(8, 2))
            for line in soft:
                tk.Label(box2, text="· " + str(line), bg="#221d12", fg="#ffe0a3",
                         font=font(9), justify="left", wraplength=700).pack(
                             anchor="w", padx=12, pady=1)
            tk.Frame(box2, bg="#221d12", height=6).pack()

        tk.Label(dlg, text="硬件 / 系统明细（正在读取…）", bg=BG, fg=TXT3,
                 font=font(9)).pack(anchor="w", padx=22)
        txt = tk.Text(dlg, height=13, bg=BG2, fg=TXT2, bd=0, relief="flat",
                      font=mono(9), wrap="word", padx=12, pady=10,
                      insertbackground=TXT)
        txt.pack(fill="both", expand=True, padx=22, pady=(4, 8))
        txt.insert("1.0", "正在读取 CPU / 显卡 / 内存 / 磁盘信息…\n")
        txt.configure(state="disabled")

        def fill(rep):
            if not dlg.winfo_exists():
                return
            try:
                rows = list((rep or {}).get("rows") or [])
                lines = []
                mark = {"ok": "✔", "warn": "!", "bad": "✘", "na": "·"}
                for name, value, state, extra in rows:
                    lines.append(f"{mark.get(state, '·')} {name}：{value}"
                                 + (f"　（{extra}）" if extra else ""))
                if not rows:
                    lines.append("· 硬件信息读取失败（不影响继续，但建议稍后重试）")
                verdict = str((rep or {}).get("verdict") or "")
                if verdict:
                    lines.append("")
                    lines.append("结论：" + verdict)
                txt.configure(state="normal")
                txt.delete("1.0", "end")
                txt.insert("1.0", "\n".join(lines))
                txt.configure(state="disabled")
            except Exception:
                pass

        def work():
            try:
                return hwcheck.check(game.dir) if getattr(game, "dir", None) else hwcheck.check()
            except Exception:
                return {}

        self.run_bg(work, fill, replace=True)

        bottom = tk.Frame(dlg, bg=BG)
        bottom.pack(fill="x", padx=22, pady=(0, 16))
        if not fatal:
            RButton(bottom, "仍然启动", lambda: (self._close_preflight(), cont and cont()),
                    width=130, height=40, style="primary",
                    f=font(10, True)).pack(side="left")
        RButton(bottom, "一键修复运行库", lambda: (self._close_preflight(),
                                                   self.fix_runtime()),
                width=170, height=40, style="secondary",
                f=font(9.5)).pack(side="left", padx=(8 if not fatal else 0, 0))
        if (str(self.cfg.get("layer") or "") == NVIDIA_LAYER_ID
                and not (self._nvidia_sdk_dir() / "sl.interposer.dll").is_file()):
            RButton(bottom, "下载 DLSS 组件", lambda: (self._close_preflight(),
                                                       self._download_nvidia_sdk()),
                    width=140, height=40, style="secondary",
                    f=font(9.5)).pack(side="left", padx=8)
        RButton(bottom, "关闭", self._close_preflight, width=100, height=40,
                style="ghost", f=font(9)).pack(side="right")
        show_modal(dlg, master=self)

    def _close_preflight(self):
        dlg = getattr(self, "_preflight_dlg", None)
        self._preflight_dlg = None
        try:
            if dlg is not None and dlg.winfo_exists():
                dlg.grab_release()
                dlg.destroy()
        except Exception:
            pass

    def _after_preflight(self, game, preheat: bool = False):
        if not self._maybe_ask_mfg():
            self.log("已取消启动（帧生成选择被关闭）。", "warn")
            return
        self._texture_preflight(game)
        # 全屏选择改成回调式：弹窗选完再继续，不再嵌套 wait_window。
        # 这里返回后由 _launch_after_choice 接手盘符/SSD/缓存流程。
        self._ask_fullscreen(game, preheat)

    def _maybe_ask_mfg(self) -> bool:
        """只有 NVIDIA + fg_mode=ask 才弹；选过一次就记住，不再骚扰。"""
        if str(self.cfg.get("layer") or "") != NVIDIA_LAYER_ID:
            return True
        tune = normalize_rtx_tune(self.cfg.get("rtx_tune"))
        if str(tune.get("fg_mode") or "ask") != "ask":
            return True
        if getattr(self, "_mfg_choice_open", False):
            return False
        try:
            mfg = self._mfg_dir()
            ready = xess_runtime.ready(mfg, app_dir() / "bin" / "nvidia")
        except Exception:
            ready = {"ok": False}
        dlg = MfgDialog(self, compat=bool(self.cfg.get("rtx_compat", True)),
                        xess_ready=bool(ready.get("ok")))
        self._mfg_choice_open = True
        try:
            self.log("启动前帧生成选择：等待用户选 MFG / FSR3 / 关闭。", "dim")
            choice = dlg.show()
        finally:
            self._mfg_choice_open = False
        if choice not in ("mfg", "fsr3", "off"):
            return False
        tune["fg_mode"] = choice
        tune["fsr3_fg"] = (choice == "fsr3")
        tune["preload"] = False if choice in ("mfg", "fsr3") else tune.get("preload", False)
        self.cfg["rtx_tune"] = tune
        self.save_cfg(quiet=True)
        self.log({"mfg": "已选择：XeMFG（VICTORY_MFG_UNLOCKER=1）",
                  "fsr3": "已选择：AMD FSR3 帧生成（固定 2×）",
                  "off": "已选择：关闭帧生成（最稳）"}[choice], "ok")
        try:
            self._rtx_sync_ui()
        except Exception:
            pass
        return True

    def _launch_if_cached(self, game):
        """有缓存就直接启动；缓存检查放到后台，不再在 UI 线程 stat 5 万文件。"""
        cached = getattr(self, "_preheat_state", None)
        if cached and time.time() - float(cached.get("at") or 0) < 90:
            self._continue_launch_with_cache(game, cached.get("st") or {})
            return
        self.log("正在后台确认着色器缓存（不阻塞窗口）…", "dim")

        def work():
            try:
                self._quarantine_unbounded_cache("启动前检查")
            except Exception:
                pass
            try:
                return self._shader_cache_root()[1]
            except Exception:
                return {}

        def done(st):
            if self._closing:
                return
            self._preheat_state = {"at": time.time(), "st": st or {}}
            self._continue_launch_with_cache(game, st or {})

        # 不用 run_bg：run_bg 是单 worker，全盘扫描/硬件体检在跑时
        # replace=False 会直接 return，导致“点了启动但永远不启动”。
        # 缓存确认用独立 daemon 线程，和 UI 其他后台任务互不阻塞。
        if getattr(self, "_cache_check_thread", None) is not None \
                and self._cache_check_thread.is_alive():
            self.log("着色器缓存确认还在后台进行，请稍等。", "dim")
            return

        def runner():
            st = work()
            try:
                self.ui(lambda: done(st))
            except Exception:
                LOG.write("WARN", "缓存确认结果回主线程失败：" + traceback.format_exc())

        t = threading.Thread(target=runner, name="victory-cache-check", daemon=True)
        self._cache_check_thread = t
        t.start()

    def _continue_launch_with_cache(self, game, st: dict):
        files = int((st or {}).get("files") or 0)
        fresh = bool((st or {}).get("fresh"))
        layer = str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
        # 预热/预载只属于 RTX 调优版；FOX 不自动预热。
        if layer != NVIDIA_LAYER_ID:
            self.log("当前分支不自动预热着色器，直接启动。", "dim")
            self._launch_now(game)
            return
        # 第一次用 RTX 调优版必须先问用户：预热有收益但有耗时；
        # 选择写入 rtx_tune，之后可在“画质与性能”页随时改，启动流程严格照办。
        if not bool(self.cfg.get("rtx_warm_intro")):
            self._first_rtx_warm_prompt(game)
            return
        tune = normalize_rtx_tune(self.cfg.get("rtx_tune"))
        if not (tune.get("warmup") or tune.get("preload")):
            self.log("RTX 调优版：预热/预载已关闭，跳过预热直接启动。", "dim")
            self._launch_now(game)
            return
        # 缓存已经 fresh 也不能绕过“启动前预载”。旧逻辑在这里
        # 直接启动，用户开了预载却看不到进度、二十分钟不出窗口。
        if tune.get("preload"):
            self.log(f"RTX 调优版：启动前预载已开启（缓存 {files:,} 个，"
                     f"{'已完整' if fresh else '不完整'}），先预载再启动。", "warn")
        else:
            self.log("RTX 调优版：预热已开启，先预热再启动（预热未通过不会进游戏）。", "warn")
        self._preheat_then_launch(game, launch_after=True)

    def _first_rtx_warm_prompt(self, game):
        """RTX 调优版首次启动询问：预热利弊 + 画质页可改。"""
        if getattr(self, "_rtx_warm_prompt", None) is not None:
            try:
                if self._rtx_warm_prompt.winfo_exists():
                    self._rtx_warm_prompt.lift()
                    return
            except Exception:
                pass
        dlg = tk.Toplevel(self)
        self._rtx_warm_prompt = dlg
        dlg.title("RTX 调优版 · 首次启动设置")
        dlg.configure(bg=BG)
        dlg.resizable(False, False)
        dlg.protocol("WM_DELETE_WINDOW", lambda: self._close_rtx_warm_prompt())
        center_dialog(dlg, self, 660, 390)

        tk.Label(dlg, text="RTX 调优版 · 首次启动设置", bg=BG, fg=TXT,
                 font=font(15, True)).pack(anchor="w", padx=22, pady=(18, 4))
        tk.Label(dlg, text="第一次用 RTX 调优版，请选择启动方式；之后可在“画质与性能”页随时修改。",
                 bg=BG, fg=TXT3, font=font(9)).pack(anchor="w", padx=22, pady=(0, 10))
        box = tk.Frame(dlg, bg=BG2, highlightthickness=1, highlightbackground=LINE)
        box.pack(fill="both", expand=True, padx=22, pady=(0, 10))
        tk.Label(box, text="先预热着色器（推荐）", bg=BG2, fg=GREEN,
                 font=font(10.5, True)).pack(anchor="w", padx=14, pady=(12, 2))
        tk.Label(box, text="优点：首次进入游戏前把着色器编译进缓存，进游戏后更稳、少卡顿、少掉帧。\n"
                          "代价：第一次需要等待一段时间（取决于 CPU/磁盘），期间不能进游戏。",
                 bg=BG2, fg=TXT2, font=font(9), justify="left", anchor="w",
                 wraplength=600).pack(fill="x", padx=14, pady=(0, 8))
        tk.Label(box, text="直接启动", bg=BG2, fg=GOLD,
                 font=font(10.5, True)).pack(anchor="w", padx=14, pady=(2, 2))
        tk.Label(box, text="优点：马上进游戏，不等待。\n"
                          "代价：前几分钟可能边玩边编译着色器，出现卡顿/掉帧；之后会逐步好转。",
                 bg=BG2, fg=TXT2, font=font(9), justify="left", anchor="w",
                 wraplength=600).pack(fill="x", padx=14, pady=(0, 12))
        tk.Label(dlg, text="提示：“画质与性能”页的“启动前预热”和“启动前预加载”两个开关决定以后是否自动预热；关闭后启动器不会再偷偷预热。",
                 bg=BG, fg=TXT3, font=font(8.5), justify="left", anchor="w",
                 wraplength=610).pack(fill="x", padx=22, pady=(0, 10))

        bottom = tk.Frame(dlg, bg=BG)
        bottom.pack(fill="x", padx=22, pady=(0, 16))

        def finish(warm: bool):
            tune = normalize_rtx_tune(self.cfg.get("rtx_tune"))
            tune["warmup"] = bool(warm)
            if not warm:
                tune["preload"] = False
            self.cfg["rtx_tune"] = tune
            self.cfg["rtx_warm_intro"] = True
            try:
                save_json(app_dir() / "config.json", self.cfg)
                self._mirror_data()
            except Exception:
                LOG.write("WARN", "首次 RTX 预热选择保存失败：" + traceback.format_exc())
            self._close_rtx_warm_prompt()
            if warm:
                self.log("已选择：RTX 调优版先预热再启动。以后可在画质与性能页关闭。", "ok")
                self._preheat_then_launch(game, launch_after=True)
            else:
                self.log("已选择：RTX 调优版直接启动，不预热/不预载。以后可在画质与性能页开启。", "ok")
                self._launch_now(game)

        RButton(bottom, "预热并启动（推荐）", lambda: finish(True), width=190, height=42,
                style="primary", f=font(10, True)).pack(side="left")
        RButton(bottom, "直接启动（不预热）", lambda: finish(False), width=180, height=42,
                style="secondary", f=font(10)).pack(side="left", padx=8)
        RButton(bottom, "取消", self._close_rtx_warm_prompt, width=90, height=42,
                style="ghost", f=font(9)).pack(side="right")
        show_modal(dlg, master=self, topmost=True, focus=True)

    def _close_rtx_warm_prompt(self):
        dlg = getattr(self, "_rtx_warm_prompt", None)
        self._rtx_warm_prompt = None
        try:
            if dlg is not None and dlg.winfo_exists():
                dlg.grab_release()
                dlg.destroy()
        except Exception:
            pass

    def _no_shader_dialog(self, game):
        """着色器缓存不完整时的启动确认，右下角带“暂不提醒”。"""
        if getattr(self, "_shader_prompt", None) is not None:
            try:
                self._shader_prompt.lift()
            except Exception:
                pass
            return
        dlg = tk.Toplevel(self)
        self._shader_prompt = dlg
        dlg.overrideredirect(True)
        dlg.configure(bg="#39445a")
        try:
            dlg.transient(self)
            dlg.attributes("-topmost", True)
            dlg.grab_set()
        except Exception:
            pass
        wdt, hgt = 560, 286
        self._center_popup(dlg, wdt, hgt)
        inner = tk.Frame(dlg, bg=BG2)
        inner.pack(fill="both", expand=True, padx=2, pady=2)
        tk.Frame(inner, bg=ACCENT, height=4).pack(fill="x")
        head = tk.Frame(inner, bg=BG2)
        head.pack(fill="x", padx=22, pady=(16, 4))
        tk.Label(head, text="着色器缓存不完整", bg=BG2, fg=GOLD,
                 font=font(15, True)).pack(side="left")
        close = tk.Label(head, text="×", bg=BG2, fg=TXT3, font=font(12), padx=8, cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self._close_shader_prompt())
        tk.Label(inner, text="现在进游戏会边玩边编译着色器，前几分钟可能明显卡顿。\n"
                            "建议先预热全部着色器再启动；也可以直接启动。",
                 bg=BG2, fg=TXT2, font=font(10), justify="left", anchor="w",
                 wraplength=500).pack(fill="x", padx=22, pady=(8, 12))
        bottom = tk.Frame(inner, bg=BG2)
        bottom.pack(fill="x", side="bottom", padx=22, pady=(4, 16))
        var_skip = tk.BooleanVar(value=False)
        tk.Checkbutton(bottom, text="暂不提醒", variable=var_skip, bg=BG2, fg=TXT3,
                       selectcolor=BG3, activebackground=BG2, activeforeground=TXT,
                       font=font(9), bd=0, highlightthickness=0).pack(side="right")

        def go_preheat():
            self._close_shader_prompt()
            self._preheat_then_launch(game, launch_after=True)

        def go_direct():
            if var_skip.get():
                self.cfg["warm_skip"] = True
                save_json(app_dir() / "config.json", self.cfg)
                try:
                    self._mirror_data()
                except Exception:
                    pass
                self.log("已记住：没有着色器缓存时不再提醒，直接启动。", "dim")
            self._close_shader_prompt()
            self._launch_now(game)

        RButton(bottom, "预热并启动", go_preheat, width=150, height=40,
                style="primary", f=font(10, True)).pack(side="left")
        RButton(bottom, "直接启动", go_direct, width=120, height=40,
                style="secondary", f=font(10)).pack(side="left", padx=8)
        self.log("没有着色器缓存，等待用户选择：先预热或直接启动。", "warn")
        self.after(60, lambda: (dlg.lift(), dlg.focus_force()))

    def _close_shader_prompt(self):
        dlg = getattr(self, "_shader_prompt", None)
        self._shader_prompt = None
        try:
            dlg.grab_release()
            dlg.destroy()
        except Exception:
            pass

    def _ask_fullscreen(self, game=None, preheat: bool = False) -> bool:
        """启动前弹全屏/窗口选择；选完再继续启动，不阻塞主事件循环。

        配置里 fullscreen_mode = fullscreen/windowed 时直接沿用；ask 才弹窗。
        返回 False 表示已有弹窗还开着（本次点击不重复发起启动）。
        """
        mode = str(self.cfg.get("fullscreen_mode") or "ask").strip().lower()
        if mode in ("fullscreen", "windowed"):
            self._launch_fullscreen = (mode == "fullscreen")
            self._launch_after_choice(game, preheat)
            return True
        if self._fs_prompt is not None:
            try:
                self._fs_prompt.lift()
                self._fs_prompt.focus_force()
            except Exception:
                pass
            return False

        dlg = tk.Toplevel(self)
        self._fs_prompt = dlg
        LOG.write("INFO", "全屏选择弹窗：已创建。")
        dlg.overrideredirect(True)
        dlg.configure(bg="#39445a")
        wdt, hgt = 560, 300
        inner = tk.Frame(dlg, bg=BG2)
        inner.pack(fill="both", expand=True, padx=2, pady=2)
        tk.Frame(inner, bg=ACCENT, height=4).pack(fill="x")
        head = tk.Frame(inner, bg=BG2)
        head.pack(fill="x", padx=22, pady=(16, 4))
        tk.Label(head, text="是否全屏启动", bg=BG2, fg=TXT, font=font(15, True)).pack(side="left")
        close = tk.Label(head, text="×", bg=BG2, fg=TXT3, font=font(12), padx=8, cursor="hand2")
        close.pack(side="right")
        body = tk.Label(
            inner,
            text="全屏启动会隐藏标题栏并铺满当前显示器；\n"
                 "窗口启动保留可拖动窗口，切出去看攻略更方便。",
            bg=BG2, fg=TXT2, font=font(10), justify="left", anchor="w",
            wraplength=500)
        body.pack(fill="x", padx=22, pady=(8, 12))
        bottom = tk.Frame(inner, bg=BG2)
        bottom.pack(fill="x", side="bottom", padx=22, pady=(4, 16))
        remember = tk.BooleanVar(value=False)
        tk.Checkbutton(
            bottom, text="记住这个选择（以后不再问）", variable=remember,
            bg=BG2, fg=TXT3, selectcolor=BG3, activebackground=BG2,
            activeforeground=TXT, font=font(9), bd=0, highlightthickness=0
        ).pack(side="right")

        def close_dialog():
            self._fs_prompt = None
            try:
                dlg.grab_release()
                dlg.destroy()
            except Exception:
                pass

        def pick(which):
            LOG.write("INFO", f"全屏选择弹窗：用户选择 {which}。")
            if remember.get():
                self.cfg["fullscreen_mode"] = which
                try:
                    save_json(app_dir() / "config.json", self.cfg)
                    self.log("已记住：以后启动" + ("全屏。" if which == "fullscreen" else "使用窗口。"), "dim")
                except Exception:
                    LOG.write("ERR", traceback.format_exc())
            close_dialog()
            self._launch_fullscreen = (which == "fullscreen")
            if game is not None:
                self.after(80, lambda: self._launch_after_choice(game, preheat))

        def cancel():
            LOG.write("INFO", "全屏选择弹窗：用户关闭/取消。")
            close_dialog()
            self.log("取消了启动（全屏选择被关闭）。", "warn")

        close.bind("<Button-1>", lambda e: cancel())
        RButton(bottom, "全屏启动", lambda: pick("fullscreen"), width=140, height=40,
                style="primary", f=font(10, True)).pack(side="left")
        RButton(bottom, "窗口启动", lambda: pick("windowed"), width=130, height=40,
                style="secondary", f=font(10)).pack(side="left", padx=8)
        dlg.bind("<Escape>", lambda e: cancel())
        dlg.protocol("WM_DELETE_WINDOW", cancel)
        dlg.update_idletasks()
        self._center_popup(dlg, wdt, hgt)
        show_modal(dlg, master=self, topmost=True, focus=True)
        return True

    def _launch_after_choice(self, game, preheat: bool):
        """全屏/窗口选择完成后继续原来的启动流程。"""
        try:
            if not game or not getattr(game, "dir", None):
                return
            try:
                drive = Path(game.dir).drive.rstrip(":").upper() or ""
            except Exception:
                drive = ""
            media = hwcheck.media_of_path(game.dir) if drive else ""
            if preheat:
                cont = lambda: self._preheat_then_launch(game)
            else:
                cont = lambda: self._launch_if_cached(game)
            self._ssd_gate(cont, media, drive)
        except Exception:
            LOG.write("ERR", traceback.format_exc())
            messagebox.showerror("启动失败", traceback.format_exc(limit=3), parent=self)

    def _refresh_preheat_button(self, force: bool = False):
        """着色器已经预热好就把独立预热按钮藏起来。

        V1.9.8-fix：不能在 UI 线程里递归 stat 5 万+ 缓存文件。这里先用上次
        结果，超过 60 秒就丢给后台线程；回调只做 pack/forget。
        """
        cached = getattr(self, "_preheat_state", None)
        if cached and not force and time.time() - float(cached.get("at") or 0) < 60:
            self._apply_preheat_state(cached.get("st") or {})
            return
        if getattr(self, "_preheat_probe_running", False):
            return
        self._preheat_probe_running = True

        def work():
            try:
                _root, st = self._shader_cache_root(force=force)
            except Exception:
                st = {}
            self.ui(lambda: self._apply_preheat_state(st))

        threading.Thread(target=work, name="preheat-probe", daemon=True).start()

    def _apply_preheat_state(self, st: dict):
        self._preheat_probe_running = False
        self._preheat_state = {"at": time.time(), "st": st or {}}
        fresh = bool((st or {}).get("fresh")) and int((st or {}).get("files") or 0) > 0
        btn = getattr(self, "btn_preheat", None)
        if btn is None:
            return
        try:
            if fresh:
                btn.pack_forget()
            elif not btn.winfo_ismapped():
                btn.pack(side="left", padx=(10, 0), before=self.btn_launch_v)
        except Exception:
            pass

    def _preheat_only(self):
        """启动页的独立按钮：只预热，不启动游戏。"""
        self.save_cfg(quiet=True)
        raw = (self.dir_var.get() or "").strip()
        if raw == NO_GAME_TEXT:
            raw = ""
        game = probe_dir(raw) if raw else core.GameInfo(note="未找到游戏目录")
        if not game.dir:
            messagebox.showwarning("没有游戏目录", "先选游戏目录，才能预热着色器。", parent=self)
            return
        self._preheat_then_launch(game, launch_after=False)

    def _launch_gpu_facts(self) -> dict:
        """启动链用的显卡事实：优先结构化 gpu_best，其次旧 hw_result 行。"""
        hw = self.cfg.get("hw_result") if isinstance(self.cfg.get("hw_result"), dict) else {}
        best = hw.get("gpu_best") if isinstance(hw.get("gpu_best"), dict) else {}
        vendor = str(best.get("vendor") or "").strip().upper()
        name = str(best.get("name") or "").strip()
        try:
            vram = float(best.get("vram_gb") or 0)
        except Exception:
            vram = 0.0
        if not vendor:
            try:
                parsed = hardware_autoconfig.parse_hw_rows(hw.get("rows") or [])
            except Exception:
                parsed = {}
            vendor = str(parsed.get("vendor") or "").strip().upper()
            name = name or str(parsed.get("gpu") or "")
            try:
                vram = vram or float(parsed.get("vram_gb") or 0)
            except Exception:
                pass
        if not vram:
            try:
                vram = float(hw.get("vram") or 0)
            except Exception:
                vram = 0.0
        return {"vendor": vendor, "name": name, "vram_gb": vram}

    def _dlss_launch_recommendation(self) -> str:
        """启动保底用：按本机型号/显存/输出分辨率取 DLSS 档，而不是固定 quality。"""
        try:
            hw = dict(self._launch_gpu_facts())
            name = str(hw.get("name") or "")
            hw["gpu"] = name
            hw["laptop"] = ("laptop" in name.lower()
                            or "移动版" in name or "笔记本" in name)
            profile = hardware_autoconfig.nvidia_dlss_profile(
                hw, output=str((self.cfg.get("graphics") or {}).get("output") or ""))
            mode = str(profile.get("mode") or "").lower()
            if mode in ("quality", "balanced", "performance"):
                return mode
        except Exception:
            pass
        return "balanced"

    def _dlss_available(self, deep: bool = False) -> bool:
        """DLSS 超分是否真的能加载：DLL 齐 + 官方 SHA-256 白名单。

        deep=True 时才做“固定路径→全盘”的分级扫描；启动路径只查已知目录，
        避免每次启动都扫盘。deep=False 的结果在本进程缓存，切页不重复校验。
        """
        if not deep and self._dlss_avail_cache is not None:
            return bool(self._dlss_avail_cache)
        try:
            if self._nvidia_sdk_count() < len(NVIDIA_SDK_DLLS):
                if deep:
                    self._staged_scan_dlss()
                    self._dlss_count_cache = None
                if self._nvidia_sdk_count() < len(NVIDIA_SDK_DLLS):
                    if not deep:
                        self._dlss_avail_cache = False
                    return False
            ok = bool(core.streamline_known_ok(
                self._nvidia_sdk_dir() / "sl.interposer.dll"))
            if not deep:
                self._dlss_avail_cache = ok
            return ok
        except Exception:
            if not deep:
                self._dlss_avail_cache = False
            return False

    def _staged_scan_dlss(self, game_dir: str = "") -> bool:
        """DLSS 组件分级扫描：固定/已知目录优先，找不到再全盘。

        返回是否找到“8 个 DLL 都存在”的目录；是否命中官方哈希仍由
        _dlss_available() 二次确认。扫描在后台线程调用。
        """
        if getattr(self, "_dlss_stage_scan_busy", False):
            return False
        self._dlss_stage_scan_busy = True
        try:
            roots = self._nvidia_scan_roots()
            gd = game_dir or str(self.cfg.get("game_dir") or "") or None
            fast = nvscan.scan_nvidia_sdk(
                roots=roots, game_dir=gd, deep=False, timeout=8.0,
                progress=lambda n, p: LOG.debug("DLSS 固定路径扫描 %s：%s", n, p))
            best = fast if fast.get("ok") else None
            if not best:
                LOG.write("INFO", "DLSS 固定路径未找到，开始全盘兜底扫描（有上限/超时）。")
                try:
                    self.ui(lambda: self.auto_hw_lbl.configure(
                        text="固定路径未找到，正在全盘查找 DLSS 组件…", fg=GOLD))
                except Exception:
                    pass
                best = nvscan.scan_nvidia_sdk(
                    roots=roots, game_dir=gd, deep=True, timeout=45.0,
                    progress=lambda n, p: LOG.debug("DLSS 全盘扫描 %s：%s", n, p))
            if best and best.get("ok") and best.get("dir"):
                self._dlss_external_dir = str(best.get("dir"))
                self._dlss_count_cache = None
                self._dlss_avail_cache = None
                LOG.write("INFO", f"DLSS 分级扫描命中：{best.get('dir')}")
                return True
            return False
        except Exception as exc:
            LOG.write("WARN", f"DLSS 分级扫描失败：{exc}")
            return False
        finally:
            self._dlss_stage_scan_busy = False

    def _fsr_available(self, deep: bool = False) -> bool:
        """FSR 超分是否可用；只认 fg 的真实能力判定，不按 DLL 数量猜。

        deep=True 时先查固定路径，找不到再全盘找 FidelityFX 两件套。
        deep=False 的结果在本进程缓存，自动识别不反复哈希两个 DLL。
        """
        if not deep and self._fsr_avail_cache is not None:
            return bool(self._fsr_avail_cache)
        try:
            if self._amd_fsr_complete():
                if not deep:
                    self._fsr_avail_cache = True
                return True
            if deep:
                found = self._staged_scan_fsr()
                if found and self._amd_fsr_complete(found):
                    self._amd_fsr_external_dir = str(found)
                    self._fsr_avail_cache = True
                    return True
            game_exe = getattr(getattr(self, "info", None), "exe", None) or self._layer_exe()
            cap = fg.fsr_capability(game_exe, self.root_dir, "quality")
            ok = bool((cap or {}).get("usable")) or bool(self._amd_fsr_complete())
            if not deep:
                self._fsr_avail_cache = ok
            return ok
        except Exception:
            if not deep:
                self._fsr_avail_cache = False
            return False

    def _staged_scan_fsr(self) -> Path | None:
        """FSR 组件分级扫描：固定路径优先，未找到再全盘保底。"""
        if getattr(self, "_fsr_stage_scan_busy", False):
            return None
        self._fsr_stage_scan_busy = True
        try:
            import fsr_scan
            roots = [self.root_dir, Path(str(self.data_root or "")),
                     app_dir(), Path(__file__).resolve().parent]
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                roots.append(Path(meipass))
            gd = str(self.cfg.get("game_dir") or "") or None
            # 固定/已知目录优先，通常几十毫秒；只有未命中才提示并全盘。
            fast = fsr_scan.find_fsr(
                roots=roots, game_dir=gd, deep=False, timeout=8.0,
                progress=lambda n, p: LOG.debug("FSR 固定路径扫描 %s：%s", n, p))
            if fast.get("ok") and fast.get("dir"):
                LOG.write("INFO", f"FSR 固定路径命中：{fast.get('dir')}")
                return Path(str(fast["dir"]))
            try:
                self.ui(lambda: self.auto_hw_lbl.configure(
                    text="固定路径未找到，正在全盘查找 FSR 组件…", fg=GOLD))
            except Exception:
                pass
            res = fsr_scan.find_fsr(
                roots=roots, game_dir=gd, deep=True, timeout=30.0,
                progress=lambda n, p: LOG.debug("FSR 全盘扫描 %s：%s", n, p))
            if res.get("ok") and res.get("dir"):
                LOG.write("INFO", f"FSR 分级扫描命中：{res.get('dir')}")
                return Path(str(res["dir"]))
            return None
        except Exception as exc:
            LOG.write("WARN", f"FSR 分级扫描失败：{exc}")
            return None
        finally:
            self._fsr_stage_scan_busy = False

    def _launch_now(self, game, retry: int = 0):
        """启动入口：耗时的准备链全部放后台，UI 线程只负责收结果/弹窗。

        旧版 _launch_now 在 UI 线程里同步做 D3D12 下载、DLL 复核、
        data.rpf 会话硬链接、键位修补、TOML 写入和 Popen；这些步骤任何
        一步卡住，窗口点关闭都不会响应。V1.9.9 把整条准备链搬到 daemon
        线程，UI 线程保持 70ms 日志泵和窗口事件循环可用。
        """
        if getattr(self, "_launch_in_worker", False):
            return
        if getattr(self, "_launch_busy", False):
            self.log("上一次启动准备还在后台进行，先等它结束。", "warn")
            return
        # 自动重试必须让用户知道。所有重试点都走这个入口，
        # 在这里统一提示一次，不用在 5 个 fail() 分支里各写一遍。
        if int(retry or 0) == 0:
            self._retry_notified = False
            # 用户手动发起的新一轮启动：清空崩溃去重表，允许针对新签名重试。
            self._fail_sigs = {}
            self._victory_safe_once = False
            self._safe_profile_active = False
        elif not getattr(self, "_retry_notified", False):
            self._retry_notified = True
            try:
                self._notify_retry(int(retry))
            except Exception:
                LOG.write("WARN", "重试提示失败：" + traceback.format_exc())
        try:
            snap = {
                "console": str(self.var_console.get() or ""),
                "relay": str(self.var_relay.get() or "off"),
                "unimpl": str(self.var_unimpl.get() or "trap"),
            }
        except Exception:
            snap = {"console": "", "relay": "off", "unimpl": "trap"}
        self._launch_busy = True
        self.log("启动准备已转入后台线程，窗口保持可操作（可随时关闭）。", "dim")

        def work():
            self._launch_in_worker = True
            try:
                self._launch_now_impl(game, retry, snap)
            except Exception:
                LOG.write("ERR", "后台启动准备异常\n" + traceback.format_exc())
                self._launch_msg("showerror", "启动失败", traceback.format_exc(limit=3))
            finally:
                self._launch_in_worker = False
                self._launch_busy = False

        t = threading.Thread(target=work, name="victory-launch", daemon=True)
        self._launch_thread = t
        t.start()

    def _launch_msg(self, kind: str, title: str, text: str):
        """从启动后台线程安全地弹原生对话框；不在 worker 里碰 Tk。"""
        def show():
            if getattr(self, "_closing", False):
                return
            try:
                fn = getattr(messagebox, kind, None) or messagebox.showerror
                fn(title, text, parent=self)
            except Exception:
                LOG.write("WARN", "启动错误弹窗失败：" + traceback.format_exc())
        try:
            self.ui(show)
        except Exception:
            LOG.write("WARN", "启动错误弹窗入队失败：" + traceback.format_exc())

    def _notify(self, title: str, detail: str = "", bad: bool = False):
        """组件装完或失败时的提示：先记日志，再弹一个信息框。"""
        text = str(detail or "").strip()
        try:
            self.log(f"{title}：{text}" if text else str(title), "bad" if bad else "ok")
        except Exception:
            pass
        try:
            fn = messagebox.showerror if bad else messagebox.showinfo
            fn(str(title), text or str(title), parent=self)
        except Exception:
            LOG.write("WARN", "提示框弹出失败：" + traceback.format_exc())

    def _notify_retry(self, retry: int):
        """第一次启动没出窗口时，明确告诉用户“正在自动再试一次”。

        以前重试是静默的：用户只看到窗口闪一下又起来，不知道为什么，
        还会怀疑“我明明选了窗口化，怎么变全屏了”。这里用非阻塞提示窗，
        4 秒自动关，不打断重试线程。
        """
        nxt = int(retry) + 1
        self.log(f"第 {retry} 次启动没出现游戏窗口，正在自动尝试第 {nxt} 次。", "warn")

        def show():
            if getattr(self, "_closing", False):
                return
            try:
                top = tk.Toplevel(self)
                top.title("正在尝试再次启动")
                top.configure(bg=BG2)
                top.attributes("-topmost", True)
                top.resizable(False, False)
                tk.Label(top, text=f"正在尝试第 {nxt} 次启动", bg=BG2, fg=TXT,
                         font=font(12, True)).pack(padx=24, pady=(18, 6))
                tk.Label(top,
                         text="上一次启动没有出现游戏窗口，启动器正在自动换一组"
                              "稳定性参数再试一次。\n不需要你操作；如果这次仍失败，"
                              "会弹出具体原因。\n你的显示模式（窗口化/全屏）和键位设置"
                              "不会被这次重试改动。",
                         bg=BG2, fg=TXT2, font=font(9), justify="left",
                         wraplength=400).pack(padx=24, pady=(0, 18))
                center_dialog(top, self)
                top.after(4200, top.destroy)
            except Exception:
                LOG.write("WARN", "重试提示窗失败：" + traceback.format_exc())

        try:
            self.ui(show)
        except Exception:
            LOG.write("WARN", "重试提示窗入队失败：" + traceback.format_exc())

    def _launch_set_console(self, console: str):
        try:
            self.ui(lambda c=console: (not getattr(self, "_closing", False))
                    and self.var_console.set(c))
        except Exception:
            pass

    def _launch_now_impl(self, game, retry: int = 0, snap: dict | None = None):
        """实际拉起游戏（必须在后台线程执行）。retry 为第几次重试（0=首次）。"""
        snap = snap or {}
        if getattr(self, "_closing", False):
            return
        # 每次启动/重试都按“用户当前选择”重新决定全屏。
        # 以前 retry=1 直接进这里、不经过 _ask_fullscreen，而 _launch_fullscreen
        # 还留着上一次 AFMF/LSFG 分支强制写入的 True —— 用户选窗口化，第一次
        # 失败后自动重试就变成全屏。这里在整条准备链最前面复位一次。
        try:
            fs_mode = str(self.cfg.get("fullscreen_mode") or "ask").lower()
        except Exception:
            fs_mode = "ask"
        if fs_mode == "windowed":
            self._launch_fullscreen = False
        elif fs_mode == "fullscreen":
            self._launch_fullscreen = True
        # "ask" 时保留 _ask_fullscreen 本次刚问出来的结果，不覆盖。
        # 新一次启动/重试前先清掉旧的游戏会话状态；新的 PID 在 Popen 成功后登记。
        self._game_active = False
        self._game_pid = 0
        # 启动前位数硬闸门。64 位 victory.exe 使用 Rust object
        # 的 PeFile64，只接受 PE32+；如果目标是 32 位 PE32，引擎会直接打印
        # unsupported image: expected PE32+, found Pe32 并退出。这里在
        # 做 D3D12 补齐、键帽会话、TOML 写入之前先拦住，避免白跑整条准备链，
        # 也避免把 Rust 原文当成“未知崩溃”弹给用户。
        try:
            _gate_exe = Path(str(getattr(game, "exe", "") or ""))
            if _gate_exe.is_file():
                _arch_problem = core.game_exe_arch_problem(_gate_exe)
                if _arch_problem:
                    self.log("启动前位数闸门：游戏主程序不是 AMD64/PE32+，已阻止启动。",
                             "err")
                    self.log(f"目标：{_gate_exe}", "dim")
                    self._launch_msg("showerror", "游戏主程序位数不匹配", _arch_problem)
                    return
                _arch = core.pe_arch(_gate_exe)
                self.log(f"启动前位数检查：{_gate_exe.name} = "
                         f"{_arch.get('pe_kind') or 'PE32+'} / "
                         f"{_arch.get('arch') or 'x64'}，通过。", "dim")
        except Exception as _gate_err:
            # 闸门自身异常不能挡住启动；但必须留日志，方便定位。
            LOG.write("WARN", f"启动前位数闸门异常：{_gate_err}")
        # 多实例识别：旧 1.8.3 / 旧启动器残留的 victory.exe 会拿着另一套
        # victory-image.dll 和旧缓存，和本次启动抢同一个游戏目录。
        # 不擅自结束用户进程，但把 PID/名称写进日志和诊断包；0xC0000005
        # 时这是必须能看到的证据。
        try:
            gname = Path(getattr(game, "exe", "") or "").name.lower()
            layer_name = Path(str(self._layer_exe() or "")).name.lower()
            rows = self._proc_entries()
            others = [(pid, ppid, name) for pid, ppid, name in rows
                      if name in (gname, "victory.exe", "leonida.exe", layer_name)
                      and pid != os.getpid()]
            self._launch_other_instances = others
            if others:
                self.log("检测到已有游戏/移植层进程仍在运行："
                         + "、".join(f"{name}(PID {pid})" for pid, _pp, name in others[:6])
                         + "；如果本次启动闪退，先结束这些旧实例再试。", "warn")
            else:
                self.log("启动前多实例检查：没有旧 victory/游戏进程。", "dim")
        except Exception:
            self._launch_other_instances = []
        try:
            if not retry:
                self._retry_done = False
                self._break_retry = False
                self._nvidia_stable_retry = False
                self._nvidia_disable_sm86_once = False
            # victory-image 旧模块隔离。bin 里出现多份
            # victory-image-.dll 时，保留上次日志实际加载的那份（否则最新），
            # 其余移到 data_root\repairs 备份；只移动、不删除。
            try:
                keep = ""
                last_log = getattr(self, "_last_run_log", None)
                if last_log:
                    keep = str((parse_victory_log(last_log) or {}).get("image_module") or "")
                moved = victory_compat.quarantine_stale_image_modules(
                    getattr(game, "dir", ""), self.data_root, keep)
                if moved:
                    self.log("victory-image 预检：发现多份旧模块，已备份隔离 "
                             + "、".join(moved[:4]), "warn")
            except Exception:
                LOG.write("WARN", "victory-image 旧模块隔离失败："
                          + traceback.format_exc())
            bin_dir = self._runtime_bin_root()
            exe = self._layer_exe() or core.resolve_runtime_exe(self.root_dir) \
                or (bin_dir / "victory.exe")
            # 分支优先；分支文件丢了就明确报错，不让界面显示“使用中”却启动不了
            layer = self._layer_meta()
            layer_id = str(layer.get("id") or "fox")
            # 分支自带的表现/显存参数必须实际注入；旧版只认 3 个键，导致
            # Scarlett 原包 start.bat 里的 texture/queue 配置全部丢失。
            layer_raw = layer.get("env") if isinstance(layer.get("env"), dict) else {}
            layer_env = safe_layer_env(layer_raw) if layer_id != "fox" else {}
            nvidia_layer = layer_id == NVIDIA_LAYER_ID
            # 按运行时引擎分支，而不是按分支 id。leonida 分支后面所有
            # victory 专属链（F1 设置文件、graphics_env、relay 强制同步、
            # data.rpf 键帽修补）都要按 engine 跳过，否则会写错文件/拦错启动。
            engine = layer_engine(layer, exe)
            if engine == ENGINE_LEONIDA:
                self.log(f"运行时 Leonida：{Path(exe).name}（mandy/Leonida Continued）；"
                         "参数按 run --console … --execute，画质由游戏内 F1 菜单管理。",
                         "info")
            self._launch_is_nvidia = nvidia_layer
            rtx_compat = bool(self.cfg.get("rtx_compat", True)) and nvidia_layer
            # 先确认“这张卡能不能超分”，再决定 original 1440p 档。
            # 3fps 日志就是 NVIDIA 分支 + 12 GB AMD + 无 DLSS + NATIVE_1440P=1。
            gpu_facts = self._launch_gpu_facts()
            gpu_vendor = str(gpu_facts.get("vendor") or "").upper()
            dlss_ok = self._dlss_available() if nvidia_layer else False
            fsr_ok = self._fsr_available() if nvidia_layer else False
            upscale_ok = bool(dlss_ok or fsr_ok)
            self._launch_upscale_ok = upscale_ok
            if nvidia_layer and gpu_vendor and gpu_vendor != "NVIDIA":
                if rtx_compat:
                    self.log(f"显卡是 {gpu_facts.get('name') or gpu_vendor}，"
                             "但当前是 NVIDIA 分支的 original 兼容档；记录里这条链"
                             "只按 NVIDIA 超分验证过。本次改用通用 1080p 安全链，"
                             "不再套 NATIVE_1440P=1。", "warn")
                    rtx_compat = False
            if nvidia_layer and rtx_compat and not dlss_ok:
                self.log("original 兼容档需要 DLSS，但 Streamline DLL 不完整或"
                         "sl.interposer.dll 不在白名单；不再用 1440p 原分辨率硬跑，"
                         "本次改走通用链。", "warn")
                rtx_compat = False
            self._launch_rtx_compat = rtx_compat
            if nvidia_layer:
                # 这些是分支 start.bat 验证过的档，safe_layer_env 可能因旧白名单
                # 漏键而丢值；这里用启动器内置的权威版本补齐。
                layer_env.update(NVIDIA_LAYER_ENV)
                # 旧分支元数据可能仍带 WATER_LIGHT=1 / THIN=0：前者让 README
                # 的 30 fps 掉到 25 且船边海面发黑，后者关闭精简 list。
                # 不允许旧清单把这两个已证实的坏默认重新带回来。
                layer_env.pop("VICTORY_WATER_LIGHT", None)
                layer_env["VICTORY_THIN"] = "1"
            if layer_id != "fox":
                # 离线/清单未加载时也要保留分支关键 env；只补缺失键，
                # 不覆盖清单里更新的值。
                for k, v in KNOWN_LAYER_ENV.get(layer_id, {}).items():
                    layer_env.setdefault(k, v)
            if layer_id != "fox":
                layer_exe = self._layer_exe()
                if layer_exe and Path(layer_exe).is_file():
                    exe = Path(layer_exe)
                    self.log(f"使用分支「{layer.get('name')}」：{exe}", "info")
                    # 分支目录里是可执行文件本身（victory.exe 或 leonida.exe）；
                    # 带 D3D12SDK 导出的运行时还要同目录的 .\D3D12\ 两个 DLL，
                    # 少了就会报 0x887E0003 / RootSignature 失败。
                    try:
                        rep = d3d12_runtime.provision(
                            exe, self.root_dir, allow_download=True,
                            require_core=(layer_id != "fox"),
                            log=lambda t, lv="dim": self.log(t, lv))
                        if rep.get("needed") and rep.get("ok"):
                            self.log("D3D12 精确匹配：" + (rep.get("message") or ""), "dim")
                        elif rep.get("needed"):
                            self.log("D3D12 精确补齐未完成：" + (rep.get("message") or ""), "err")
                    except Exception as e:
                        self.log(f"补齐分支 D3D12 失败（继续尝试启动）：{e}", "warn")
                else:
                    # 原版 FOX 层已移除，不再拿它当保底。
                    # 分支 exe 不在就直接说明，不让界面显示“使用中”却启动不了。
                    want = "leonida.exe" if engine == ENGINE_LEONIDA else "victory.exe"
                    self.log(f"分支「{layer.get('name')}」的 {want} 不存在；"
                             "当前版本只内置 RTX 调优版。", "err")
                    self._launch_msg(
                        "showerror", "分支文件缺失",
                        f"分支「{layer.get('name')}」的 {want} 找不到。\n\n"
                        "当前版本只内置 RTX 调优版运行时。\n"
                        "请重新解压启动器，确认 bin\\nvidia\\victory.exe 存在后重试。")
                    return
            # 每次启动都做 D3D12 运行时硬门禁。旧版只在“配置体检”里
            # 看报告，实际启动仍可能把版本不匹配的 D3D12Core 塞进进程，
            # 表现就是 exit 1/5 或全黑。这里发现 fatal 直接拦住并给出确切路径。
            try:
                try:
                    dinfo = d3d12_runtime.sdk_info(exe)
                    d3d_dir = (d3d12_runtime.safe_sdk_path(exe, dinfo.get("path"))
                               if dinfo.get("exports")
                               else Path(exe).parent / "D3D12")
                except Exception:
                    d3d_dir = Path(exe).parent / "D3D12"
                rt = runtime_layer_report(self.root_dir, exe_path=exe,
                                          d3d_dir=d3d_dir, layer_label=layer_id,
                                          require_core=(layer_id != "fox"))
                if not rt.get("ok"):
                    problems = rt.get("problems") or []
                    lines = [f"· {p.get('text')}" for p in problems
                             if p.get("level") == "fatal"][:5]
                    msg = ("D3D12 / 运行库检查未通过，已阻止启动，避免黑屏或 01/05 退出。\n\n"
                           + "\n".join(lines or [str(rt.get("summary") or "")])
                           + f"\n\nD3D12Core：{rt.get('core', {}).get('path') or '无'}"
                             f"（{rt.get('core', {}).get('version') or '未识别'}）"
                           + f"\n日志：{getattr(self, '_last_run_log', '')}")
                    self.log("D3D12 硬门禁未通过：" + (rt.get("summary") or ""), "err")
                    self._launch_msg("showerror", "D3D12 / 运行库检查未通过", msg)
                    return
                    return
                warn = int(rt.get("warn") or 0)
                if warn:
                    self.log(f"D3D12 检查通过但有 {warn} 项提醒：{rt.get('summary')}", "warn")
                else:
                    self.log(f"D3D12 检查通过：{rt.get('summary')}；"
                             f"Core={rt.get('core', {}).get('version') or '系统 D3D12'}。", "dim")
            except Exception as e:
                # 检查自身异常不阻断启动，但必须留日志，不能再静默。
                self.log(f"D3D12 硬门禁检查异常（继续启动）：{e}", "warn")
                LOG.write("WARN", "D3D12 hard gate: " + traceback.format_exc())
            # 空档案会导致游戏在 XUser 初始化后解引用空指针，先播种再启动。
            # 0x80000003 重试时补齐缺失的种子文件（不覆盖已有存档）。
            _pst = profile_status(self.data_root)
            if _pst.get("state") == "missing_seed":
                msg = ("种子档案缺失，已阻止启动，避免再次 0x80000003。\n\n"
                       f"缺少：{_pst.get('seed')}\n"
                       "请重新解压完整启动器包（assets/seed_profile.zip），"
                       "或点「环境检测 → 一键修复」后再试。")
                self.log("种子档案缺失，已阻止启动", "err")
                self._launch_msg("showerror", "启动器包不完整", msg)
                return
            prepare_default_profile(self.data_root)
            _pst2 = profile_status(self.data_root)
            if _pst2.get("state") != "real":
                msg = ("档案播种失败，已阻止启动，避免游戏在空档案上崩溃。\n\n"
                       f"存档目录：{_pst2.get('saves')}\n"
                       f"状态：{_pst2.get('text')}\n"
                       "请检查目录是否只读/被占用，或用管理员身份重试。")
                self.log("档案播种失败，已阻止启动：" + str(_pst2.get("text")), "err")
                self._launch_msg("showerror", "空档案未修复", msg)
                return
            # 键盘键帽不再走 ReShade 覆盖层，改为参考项目的 data.rpf
            # Scaleform 图标修补；在游戏同卷建硬链接会话，失败自动回退原目录。
            game_launch_dir = Path(game.dir)
            game_launch_exe = Path(game.exe)
            # 游戏自己的 D3D12\D3D12Core.dll 必须按游戏 exe 的
            # SDK 版本补齐，不能只补启动器 bin。截图的红字就是游戏目录缺
            # core；旧版一键修复只动 bin，点多少次都不会好。
            try:
                gd3d = d3d12_runtime.provision(
                    game_launch_exe, self.root_dir, allow_download=True,
                    log=lambda t, lv="dim": self.log(t, lv), require_core=True)
                if gd3d.get("needed") and gd3d.get("ok"):
                    self.log("游戏 D3D12 已就绪：" + (gd3d.get("message") or ""), "dim")
                elif gd3d.get("needed"):
                    self.log("游戏 D3D12 补齐失败：" + (gd3d.get("message") or ""), "warn")
            except Exception as e:
                LOG.write("WARN", f"游戏 D3D12 补齐异常：{e}")
            # 会话建立前先补一次；建立后再复核一次。两次都只补缺失/坏文件，
            # 不覆盖已经是有效 x64 PE 的用户 DLL。
            try:
                dlls = core.ensure_game_dlls(game_launch_dir, game_launch_exe)
                if dlls.get("copied"):
                    self.log("启动前补齐 DLL（原目录）：" + "、".join(dlls["copied"]), "ok")
                if dlls.get("missing"):
                    self._launch_msg(
                        "showerror", "缺少游戏 DLL",
                        "启动器内置文件也补不齐：" + "、".join(dlls["missing"])
                        + "\n\n请重新解压完整游戏包，或把缺失文件放到：\n"
                        + str(game_launch_dir))
                    return
            except Exception as e:
                LOG.write("WARN", f"原目录 DLL 复核失败：{e}")
            # 必须在建立 data.rpf 硬链接会话之前清掉旧 ReShade；
            # 否则 session 目录还会硬链接 dxgi.dll，游戏内照样注入。
            # 旧版把 ReShade 放在游戏根目录的 bin\nvidia 里，根目录清理必须
            # 同时覆盖 bin / bin\nvidia，否则老残留还会在游戏里出现。
            clean_targets = [Path(game.dir)]
            for sub in ("bin", Path("bin") / "nvidia", "nvidia"):
                p = Path(game.dir) / sub
                if p.is_dir() and p not in clean_targets:
                    clean_targets.append(p)
            for target in clean_targets:
                try:
                    clean_note = nvidia_fg.remove_victory_reshade(
                        target, self.root_dir, force_all=True)
                    if clean_note:
                        self.log(clean_note, "dim")
                except Exception as e:
                    LOG.write("WARN", f"清理旧 ReShade 提示层失败（{target}）：{e}")
            previous_prompt_session = getattr(self, "_active_prompt_session", None)
            self._active_prompt_session = None
            # Leonida 自己画键帽（内置键帽/LEONIDA_PC_GLYPHS），键位是它自己的
            # KBM 表，既不读 victory 的 keymap 文件，也不需要改 data.rpf。
            # 对它做键帽修补只会把启动目录换成硬链接会话，失败时还会拦下启动。
            launch_keys, keys_file = {}, ""
            hud_expected = False
            if engine != ENGINE_LEONIDA:
                # 同一份 launch_keys 先写引擎文件，再修补 HUD；任何一步失败都停止启动。
                launch_keys = self._game_keys()
                key_errors = core.validate_game_keys(launch_keys)
                if key_errors:
                    self._launch_msg("showerror", "键位校验未通过", "\n".join(key_errors))
                    return
                keys_file = self.write_keys_file(launch_keys)
                if not keys_file:
                    self._launch_msg("showerror", "键位文件写入失败",
                                     "引擎 keymap 没有写成，已停止启动，避免贴图和输入使用两套键位。")
                    return
                hud_expected = (game_launch_dir / "data.rpf").is_file()
            pc_keycaps = bool((self.cfg.get("mouse") or {}).get("pc_keycaps", True))
            if hud_expected and not pc_keycaps:
                self.log("PC 键帽已关闭：保留原版手柄键帽，不修补 data.rpf。", "dim")
            if hud_expected and pc_keycaps:
                try:
                    session = game_key_prompts.prepare_session(
                        game_launch_dir, self.data_root, launch_keys,
                        game_launch_exe, self.log, protect=previous_prompt_session)
                    if session:
                        glyphs = int(session.get("glyphs") or 0)
                        texts = int(session.get("texts") or 0)
                        available = int(session.get("available") or glyphs)
                        missing = list(session.get("missing_actions") or [])
                        if available <= 0:
                            raise RuntimeError("这个 data.rpf 没有可替换的共享按钮图标。")
                        if available != len(core.HUD_ICON_ACTIONS) or missing:
                            raise RuntimeError(f"键帽必须完整替换 {len(core.HUD_ICON_ACTIONS)} 个原始图标，"
                                               f"实际 {glyphs}/{available}，缺少 {missing}。")
                        game_launch_dir = Path(session["game_dir"])
                        game_launch_exe = Path(session["game_exe"])
                        self._active_prompt_session = Path(session["session"])
                        miss_desc = ("；该版本共享库缺少 " + "、".join(missing)) if missing else ""
                        self.log(f"键盘提示：已切到修补会话，{glyphs}/{available} 个可用键帽、"
                                 f"{texts} 条文字提示{miss_desc}。", "ok")
                    elif hud_expected:
                        raise RuntimeError("prepare_session 没有返回修补会话；"
                                           "原因见上方日志（data.rpf/键位/同卷可写）。")
                except Exception as e:
                    self.log(f"键盘提示修补失败：{e}", "err")
                    LOG.write("WARN", "键盘提示修补失败：" + traceback.format_exc())
                    # 用户要求 HUD 彻底替换，不能再“warn 一下然后静默回退”；
                    # 有 data.rpf 时必须让用户知道这次没替换。
                    if hud_expected:
                        self._launch_msg(
                            "showerror", "键盘键帽修补失败",
                            f"这次没有把键盘提示写进游戏，已停止启动。\n\n{e}\n\n"
                            f"游戏目录：{game_launch_dir}\n"
                            "请确认 data.rpf 完整、游戏目录可写且 16 个原始图标均能识别；"
                            "本次不会回退到未修补贴图。")
                        return
                    self.log("键盘提示不适用（没有 data.rpf 或键位为空），继续启动。", "warn")
            # 会话目录可能因为硬链接失败/杀软拦截而少了 DLL；启动前最后复核。
            # 如果 D3D12 目录是在 session 建立后才补的，session 里
            # 还没有这个硬链接；必须按 session 的 exe 再补一次，否则游戏仍
            # 会报 0x887E0003/缺 D3D12Core。
            try:
                if Path(game_launch_exe).is_file():
                    sd3d = d3d12_runtime.provision(
                        game_launch_exe, self.root_dir, allow_download=True,
                        log=lambda t, lv="dim": self.log(t, lv), require_core=True)
                    if sd3d.get("needed") and sd3d.get("ok"):
                        self.log("会话 D3D12 已就绪：" + (sd3d.get("message") or ""), "dim")
                    elif sd3d.get("needed"):
                        self.log("会话 D3D12 补齐失败：" + (sd3d.get("message") or ""), "warn")
            except Exception as e:
                LOG.write("WARN", f"会话 D3D12 补齐异常：{e}")
            try:
                sdll = core.ensure_game_dlls(game_launch_dir, game_launch_exe,
                                             search_game=False)
                if sdll.get("copied"):
                    self.log("启动前补齐 DLL（会话目录）：" + "、".join(sdll["copied"]), "ok")
                if sdll.get("missing"):
                    self._launch_msg(
                        "showerror", "启动会话缺少 DLL",
                        "会话目录里补不齐：" + "、".join(sdll["missing"])
                        + "\n\n已停止启动，避免 0x80000003。\n会话目录："
                        + str(game_launch_dir))
                    return
            except Exception as e:
                LOG.write("WARN", f"会话目录 DLL 复核失败：{e}")
            # 双显卡机器上，Windows 可能按“省电”把启动器/victory 分到核显；
            # 这里在启动前给整条流程的 exe 写高性能 GPU 偏好，保留 AutoHDR 等旧值。
            try:
                gpu_targets = core.apply_high_perf_gpu(self.root_dir, game_launch_dir)
                if gpu_targets:
                    self.log(f"已写入高性能 GPU 偏好：{len(gpu_targets)} 个 exe"
                             "（GpuPreference=2，保留原有 AutoHDR 等设置）。", "dim")
            except Exception as e:
                self.log(f"写 GPU 偏好失败（不影响启动）：{e}", "warn")
            # Win10 兼容模式：只影响本机 HKCU，不改系统全局设置；Win11 自动关闭。
            compat_setting = str(self.cfg.get("win10_compat") or "auto").lower()
            compat = (compat_setting == "on" or
                      (compat_setting != "off" and core.is_win10()))
            if compat:
                # Win10 兼容只对 FOX/旧层强制窗口；RTX 调优版保留
                # 用户的全屏选择，由引擎 VICTORY_FULLSCREEN 处理。
                if not nvidia_layer:
                    self._launch_fullscreen = False
                    self.log("Windows 10 兼容模式（FOX/旧层）：1080p 窗口启动，"
                             "关闭全屏优化。", "dim")
                else:
                    self.log("Windows 10 兼容模式（RTX 调优版）：保留用户的全屏选择；"
                             "若黑屏可按 F10 切回启动器再改窗口。", "dim")
            try:
                w10_targets = core.apply_win10_compat(
                    ([sys.executable] if getattr(sys, "frozen", False) else [])
                    + [exe, game_launch_exe], enabled=compat)
                if w10_targets:
                    self.log(f"已写 Win10 全屏优化兼容标记：{len(w10_targets)} 个 exe。", "dim")
            except Exception as e:
                self.log(f"写 Win10 兼容标记失败（不影响启动）：{e}", "warn")
            try:
                # session 是本次真实运行根。它如果在写 toml 前消失，
                # 不能再拿原始根悄悄顶替（否则键帽补丁实际没生效）。
                if not Path(game_launch_dir).exists():
                    if self._active_prompt_session is not None:
                        self._launch_msg(
                            "showerror", "启动会话目录不见了",
                            f"键帽修补会话：{game_launch_dir}\n\n"
                            "会话在启动前被删除/被杀软拦截；本次已停止，避免启动一个"
                            "没有键帽补丁的游戏。请重试，并检查安全软件是否隔离了会话目录。")
                        self.log(f"键帽会话目录不存在，已停止启动：{game_launch_dir}", "err")
                        return
                    self.log(f"启动目录不存在，回退原始根：{game_launch_dir} → {game.dir}", "warn")
                    game_launch_dir = Path(game.dir)
                    game_launch_exe = Path(game.exe)
                toml_root = core.toml_target_root(self.root_dir, data_root=self.data_root)
                toml_path = write_toml(toml_root, game_launch_dir, data_root=self.data_root,
                                       fallback_dir=Path(game.dir), log=self.log)
            except Exception as e:
                self._launch_msg(
                    "showerror", "配置写不进去",
                    f"目标：{core.toml_target_root(self.root_dir, data_root=self.data_root) / 'victory.toml'}\n\n{e}\n\n"
                    "victory 拿不到配置就会直接退出（exit 2/1）。\n"
                    "把启动器放到可写目录（不要放 Program Files），或关闭拦截它的安全软件。")
                self.log(f"victory.toml 写入失败：{e}", "err")
                return
            attempt = int(retry or 0)
            raw_console = str(snap.get("console") or "").strip().lower()
            # 分支 catalog 可指定它自带的控制台模式；用户手动选过则尊重用户。
            layer_console = str((layer_raw or {}).get("console") or "").strip().lower()
            if not layer_console:
                layer_console = KNOWN_LAYER_CONSOLE.get(layer_id, "")
            auto_console = bool(self.cfg.get("console_auto", True))
            if auto_console and layer_console in ("series-x", "series-s") \
                    and raw_console in ("", "series-s"):
                raw_console = layer_console
            # GTA6 Xbox 包不是 Series S 包：默认 series-s 会把主机预算/GPU 特性
            # 裁成低档，典型现象是 01/05 退出或黑屏。能识别包时自动用 Series X。
            if auto_console and raw_console in ("", "series-s") \
                    and self._looks_series_x_package(game_launch_dir):
                raw_console = "series-x"
                self.log("识别到 GTA6 Xbox 包：自动使用 --console series-x（不再套 Series S 预算）。",
                         "dim")
            if nvidia_layer and not upscale_ok and raw_console != "series-s":
                self.log("没有可用的 DLSS/FSR 超分：本次按 Series S + 1080p 启动，"
                         "避免 12 GB 卡在 1440p 原生分辨率下被纹理预算拖到个位数帧率。",
                         "warn")
                raw_console = "series-s"
            # victory 只接受 series-x / series-s。日志里 scarlett、xbox-series-x
            # 被原样传给 --console 时，进程会立刻以 2 退出（参数错误），
            # 用户看到的就是“游戏打不开”。这里把中英文别名全部映射掉。
            console_map = {
                "scarlett": "series-s", "series-s": "series-s",
                "xbox-series-s": "series-s", "xbox series s": "series-s",
                "series s": "series-s", "xss": "series-s",
                "series-x": "series-x", "xbox-series-x": "series-x",
                "xbox series x": "series-x", "series x": "series-x",
                "xsx": "series-x", "anaconda": "series-x",
            }
            console = console_map.get(raw_console)
            if not console:
                console = "series-x" if auto_console else "series-s"
                self.log(f"控制台值“{raw_console or '空'}”不是 victory 支持的 series-x/series-s，"
                         f"已回退 {console}。", "warn")
            # 旧配置/手动选择仍可能让 4GB 卡套 Series X 预算。
            # 这是启动前最后一道硬保险：只要确认是 <6GB 的 N 卡且仍要
            # series-x，就按实际显存降回 series-s 并收紧纹理预算，避免
            # 加载动画阶段再次 0x887A0005（设备丢失），而不是等崩溃后再提示。
            try:
                _vram_gb = float(self._launch_gpu_facts().get("vram_gb") or 0)
            except Exception:
                _vram_gb = 0.0
            if nvidia_layer and console == "series-x" and 0 < _vram_gb < 6.0:
                console = "series-s"
                _safe_budget = hardware_autoconfig._safe_texture_budget(_vram_gb)
                _safe_room = hardware_autoconfig._safe_texture_room(_vram_gb)
                _tune = normalize_rtx_tune(self.cfg.get("rtx_tune"))
                _tune.update({
                    "texture_room": _safe_room,
                    "texture_budget_mb": _safe_budget,
                    "low_memory": True,
                })
                self.cfg["rtx_tune"] = _tune
                self.cfg["console"] = "series-s"
                self.log(f"显存只有 {_vram_gb:.1f} GB，仍选了 series-x："
                         f"启动前自动降为 series-s，纹理预算 {_safe_budget} MB / "
                         f"{_safe_room}%，避免加载阶段显存超预算后设备丢失。", "warn")
            self._launch_set_console(console)
            self.cfg["console"] = console
            if attempt and not nvidia_layer:
                # 第一次 exit 1 且没崩溃栈时，换另一种控制台模式再试一次。
                console = "series-x" if console == "series-s" else "series-s"
                self._launch_set_console(console)
                self.log(f"第 {attempt} 次重试：改用 --console {console}。", "warn")
            elif attempt:
                # NVIDIA 崩溃重试只切稳定 relay/关兼容层，不把控制台也换掉，
                # 否则一次重试同时变两个变量，无法判断是哪一项救回来的。
                self.log(f"第 {attempt} 次 NVIDIA 稳定重试：保持 --console {console}。",
                         "warn")
            # 中文/空格路径统一走 compat_path()。能取到 8.3 短路径时，
            # 传给 victory 的 exe/游戏目录/TOML 全用纯 ASCII，避免 Rust 按
            # 窄字符打开文件时“看不到游戏资源”；取不到短路径则原样传 Unicode。
            launch_dir = compat_path(game_launch_dir)
            self._launch_dir = str(game_launch_dir)
            self._launch_original_dir = str(getattr(game, "dir", "") or "")
            launch_game = compat_path(game_launch_exe)
            launch_layer = compat_path(exe)
            # cwd 必须是本次实际启动的 exe 目录：分支的 D3D12/相对资源在
            # repo_branches/<id>/ 下，固定用根 bin 会加载错目录的运行时。
            launch_bin = compat_path(Path(exe).parent)
            launch_cfg = compat_path(toml_path)
            env = os.environ.copy()
            cache_dir = runtime_cache_root(
                self.root_dir, None if str(self.cfg.get("layer") or NVIDIA_LAYER_ID) == "fox"
                else str(self.cfg.get("layer") or NVIDIA_LAYER_ID))
            env.update({
                "VICTORY_GAME_DIR": str(launch_dir),
                "VICTORY_CACHE_DIR": str(compat_path(cache_dir)),
                "VICTORY_DATA_DIR": str(compat_path(self.data_root / "data")),
                "VICTORY_CONFIG": str(launch_cfg),
                # 诊断日志永远至少 info：用户出问题时能拿到实际的崩溃行，
                # 而不是只有启动器自己的“退出码 1”。
                "VICTORY_LOG": "info",
                # 1.4.3 自带的 F3 性能面板/帧率线不在本启动器交付范围内：
                # 面板默认关、FPS 线强制 0，避免用户看到与启动器不同的数值。
                "VICTORY_PANEL": "0",
                "VICTORY_FPS_LINE": "0",
            })
            # 父进程/旧配置可能残留 VICTORY_ADAPTER；本次只由 graphics_env
            # 按配置体检选出的显卡重新写入，避免把上一次的卡名带进来。
            env.pop("VICTORY_ADAPTER", None)
            if nvidia_layer:
                # 不信任父进程环境：旧启动器/旧 bat 可能把 WATER_LIGHT=1、
                # THIN=0 留在当前进程里。NVIDIA 分支在合并任何来源之前先归位。
                env.pop("VICTORY_WATER_LIGHT", None)
                env["VICTORY_THIN"] = "1"
            # FSR 3.1 超分：只下发真实存在的 FidelityFX 组件，不把缺 DLL 的
            # “开关”当成已生效。FSR3 FG 需要游戏交换链，不做假注入。
            fsr_mode = str(self.cfg.get("fsr") or "off").strip().lower()
            fsr_turn_on = (layer_id not in ("fox", NVIDIA_LAYER_ID)
                           or (nvidia_layer and gpu_vendor == "AMD" and fsr_ok))
            if fsr_turn_on and fsr_mode in ("quality", "balanced", "performance"):
                try:
                    fcap = fg.fsr_capability(game_launch_exe, self.root_dir, fsr_mode)
                    if fcap.get("usable") or (nvidia_layer and fsr_ok):
                        env["VICTORY_FSR_4K"] = fsr_mode
                        env["VICTORY_FIDELITYFX_DIR"] = str(compat_path(self._amd_fsr_dir()))
                        self.log("FSR 超分：已下发 VICTORY_FSR_4K=" + fsr_mode
                                 + "（FidelityFX loader + upscaler 已验证）。", "dim")
                    else:
                        self.log("FSR 超分请求被忽略：" +
                                 "；".join((fcap.get("reasons") or ["缺组件"])[:2]), "warn")
                except Exception as e:
                    self.log(f"FSR 能力检测失败，未下发：{e}", "warn")
            if layer_id != "fox" and not rtx_compat:
                # 分支各自一份着色器缓存，避免和原版/别家分支互相污染
                env["VICTORY_CACHE_DIR"] = str(compat_path(
                    runtime_cache_root(self.root_dir, layer_id)))
                env.update(layer_env)
                raw = env.get("VICTORY_FSR_4K")
                if raw is not None:
                    raw = str(raw).strip()
                    # victory 只接受 quality / balanced / performance / 0。
                    # 旧清单把 7900XTX 写成 "1"，7900XTX 分支会在
                    # 参数校验阶段直接 exit 1（日志原文：expected quality,
                    # balanced, performance or 0）。这里统一保底，不能再把
                    # 非法值原样塞进子进程环境。
                    low = raw.lower()
                    if low in ("1", "true", "yes", "on", "4k"):
                        raw = "quality"
                    if raw not in ("quality", "balanced", "performance", "0"):
                        self.log(f"分支 {layer_id} 的 VICTORY_FSR_4K={raw!r} 非法，"
                                 "已改为 quality。", "warn")
                        raw = "quality"
                    env["VICTORY_FSR_4K"] = raw

            # 这组是实验性的极限性能开关，默认不再注入。已在实机复现：
            # 同样的游戏与缓存，手动默认环境可稳定跑到 200+ 帧；注入整组
            # FOX_ENV 后游戏窗口在 6 秒左右自行关闭。V1.6 默认走稳定档，
            # 只有 config.json 显式打开 experimental_perf 才启用。
            perf = bool(self.cfg.get("experimental_perf", False))
            for k, v in FOX_ENV.items():
                if perf:
                    env.setdefault(k, v)
                elif k not in layer_env:
                    # 稳定档只清理“FOX 默认实验项”，不能把分支自己 start.bat
                    # 里的 VICTORY_TEXTURE_NO_WAIT / INDIRECT_WINDOW 等键删掉；
                    # 分支显式值优先，否则 Scarlett 仍会黑屏/换页。
                    env.pop(k, None)
            # V1.7.6 画质页：只覆盖用户勾选的键；relay 强制项在后面仍最高优先级。
            gcfg = dict(self.cfg.get("graphics") or {})
            # victory-image profile 构建的 int3 定点补丁。先对当前
            # 映像缓存里已存在的目标 DLL 打补丁；缓存尚未生成时静默跳过，
            # 等崩溃分支按日志里的真实 module_path 再打一次。
            try:
                cache_root = core.runtime_cache_root(self.root_dir)
                for _prefix in image_compat.PROFILE_PATCHES:
                    _pr = image_compat.ensure_profile_patch(
                        cache_root, _prefix, log=lambda t, lv="dim": self.log(t, lv))
                    if _pr.get("status") == "patched":
                        self.log(f"victory-image 定点补丁已写入：{_pr.get('path')}", "ok")
                    elif _pr.get("status") == "refused":
                        self.log("victory-image 定点补丁未写入：" +
                                 str(_pr.get("error") or ""), "warn")
            except Exception:
                LOG.write("WARN", "victory-image 定点补丁预检失败：" + traceback.format_exc())
            # victory-image 0x80000003 启动前预检。只在本次启动副本
            # 上修正输出比例/native_1440p，不写回 config.json，也不改游戏文件。
            try:
                sw0, sh0 = victory_compat.screen_size()
                if getattr(self, "_victory_safe_once", False):
                    vchanges = victory_compat.apply_safe_profile(
                        gcfg, sw0, sh0, str(console or ""))
                    self._victory_safe_once = False
                    # 兼容档稍后会用 RTX_COMPAT_DEFAULT 重置 graphics；必须
                    # 记住“这次是安全档”，否则 native_1440p/DLSS 又被盖回去。
                    self._safe_profile_active = True
                    if vchanges:
                        self.log("victory-image 首次断点稳定档：" + "；".join(
                            f"{c['key']} {c['old']}→{c['new']}" for c in vchanges), "warn")
                elif getattr(self, "_safe_profile_active", False):
                    # 第二次及以后的重试仍从原始 config 复制 gcfg；必须再次
                    # 套安全档，否则只有第一次重试是真的安全档。
                    vchanges = victory_compat.apply_safe_profile(
                        gcfg, sw0, sh0, str(console or ""))
                    if vchanges:
                        self.log("victory-image 保持安全档：" + "；".join(
                            f"{c['key']} {c['old']}→{c['new']}" for c in vchanges), "warn")
                else:
                    vchanges = victory_compat.preflight(
                        gcfg, sw0, sh0, str(console or ""))
                    if vchanges:
                        self.log("victory-image 预检已修正：" + "；".join(
                            f"{c['key']} {c['old']}→{c['new']}" for c in vchanges), "warn")
            except Exception:
                LOG.write("WARN", "victory-image 预检失败：" + traceback.format_exc())
            if nvidia_layer and not upscale_ok:
                # 只改本次启动副本，不写回 config.json；用户可在画质页点
                # “应用安全档”把它保存下来。V2.2.0：输出必须跟随显示器
                # 比例，21:9 不再硬塞 1920x1080（victory-image 断点触发点）。
                safe_out = victory_compat.safe_fallback_output()
                gcfg["output"] = safe_out
                gcfg["native_1440p"] = False
                gcfg["upscale"] = "off"
                gcfg["dlss"] = "off"
                gcfg["framegen"] = 0
                try:
                    gcfg["render_scale"] = min(
                        float(gcfg.get("render_scale") or 0.67), 0.67)
                except Exception:
                    gcfg["render_scale"] = 0.67
                self.log(f"本次启动画质：{safe_out} / native_1440p=0 / DLSS=off / "
                         "帧生成=0 / 缩放≤0.67（未改保存的配置）。", "warn")
            if nvidia_layer and gpu_vendor == "AMD" and not dlss_ok:
                # AMD 卡上 --dlss 只会得到 “no adapter”，不能让菜单/参数再请求 DLSS。
                gcfg["dlss"] = "off"
                gcfg["native_1440p"] = bool(gcfg.get("native_1440p")) and upscale_ok
            if compat and not rtx_compat:
                # Win10 上 1440p/4K + DWM 全屏优化最容易出现交换链黑屏和掉帧；
                # 只在本机启动副本里降到 1080p 档窗口，不改用户保存的画质设置。
                safe_out = victory_compat.safe_fallback_output()
                if str(gcfg.get("output") or "") not in ("1280x720", "1664x936",
                                                         safe_out):
                    gcfg["output"] = safe_out
                gcfg["window_max"] = safe_out
                gcfg["ray_tracing"] = False
                try:
                    gcfg["render_scale"] = min(float(gcfg.get("render_scale") or 0.5), 0.67)
                except Exception:
                    gcfg["render_scale"] = 0.5
                self.log(f"Win10 兼容画质：{safe_out}、窗口上限 {safe_out}、关闭光追。", "dim")

            # 把用户的全屏选择实际交给引擎（1.4.3 lifecycle 支持
            # VICTORY_FULLSCREEN=1 + VICTORY_FULLSCREEN_RES）。旧版只改启动器
            # 自己的状态，NVIDIA 分支的窗口创建根本收不到全屏指令。
            if bool(getattr(self, "_launch_fullscreen", False)) and not rtx_compat:
                env["VICTORY_FULLSCREEN"] = "1"
                try:
                    sw, sh = int(self.winfo_screenwidth()), int(self.winfo_screenheight())
                    # 全屏尺寸必须取“启动器所在/用户选中那块屏”的
                    # rcMonitor，不能用 Tk 的虚拟屏总尺寸；多屏不同 DPI 下
                    # winfo_screenwidth 会把所有屏加起来，导致全屏比例又错。
                    try:
                        import ctypes
                        from ctypes import wintypes

                        class _MI(ctypes.Structure):
                            _fields_ = [("cbSize", wintypes.DWORD),
                                        ("rcMonitor", wintypes.RECT),
                                        ("rcWork", wintypes.RECT),
                                        ("dwFlags", wintypes.DWORD)]

                        u = ctypes.windll.user32
                        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
                        u.MonitorFromWindow.restype = wintypes.HANDLE
                        mon = u.MonitorFromWindow(
                            wintypes.HWND(int(getattr(self, "_hwnd", 0) or 0)), 2)
                        mi = _MI()
                        mi.cbSize = ctypes.sizeof(_MI)
                        if mon and u.GetMonitorInfoW(mon, ctypes.byref(mi)):
                            r = mi.rcMonitor
                            mw, mh = int(r.right - r.left), int(r.bottom - r.top)
                            if mw > 0 and mh > 0:
                                sw, sh = mw, mh
                    except Exception:
                        pass
                    if sw > 0 and sh > 0:
                        env["VICTORY_FULLSCREEN_RES"] = f"{sw}x{sh}"
                        # 21:9 显示器（2560×1080）选 2560×1440 时，旧版只把
                        # 全屏矩形设成 2560×1080，渲染链仍是 16:9 1440p，
                        # 画面被拉伸/上下裁切。长宽比不一致就按显示器原生
                        # 输出覆盖，并同步改本次 gcfg，保证 --res / MENU_RES
                        # 也按 1080 高档走，而不是只改 env 留下半套参数。
                        try:
                            ow, oh = [int(v) for v in str(gcfg.get("output") or "0x0").lower().split("x", 1)]
                        except Exception:
                            ow, oh = 0, 0
                        if ow > 0 and oh > 0:
                            sel_aspect = ow / oh
                            scr_aspect = sw / sh
                            if abs(sel_aspect - scr_aspect) > 0.02:
                                native_out = f"{sw}x{sh}"
                                env["VICTORY_OUTPUT"] = native_out
                                # 比例不一致时不能再带着 1080P 放大链，
                                # 否则 env 仍是 2560×1440 的输出目标。
                                env.pop("VICTORY_RENDER_1080P", None)
                                env.pop("VICTORY_NATIVE_1440P", None)
                                gcfg["output"] = native_out
                                gcfg["native_1440p"] = False
                                # 1080P 渲染档在 21:9 屏上不能被 1440p 原生
                                # 档覆盖；保留 render1080p，由引擎按 1080 高档
                                # 输出到 2560×1080。
                                if str(gcfg.get("upscale") or "off") == "render1080p":
                                    gcfg["upscale"] = "off"
                                self.log(f"全屏比例修正：输出 {ow}x{oh}（{sel_aspect:.2f}:1）"
                                         f"与显示器 {sw}x{sh}（{scr_aspect:.2f}:1）不一致，"
                                         f"本次按显示器原生比例输出 {native_out}，"
                                         f"并同步 --res/MENU_RES。", "warn")
                        try:
                            self.cfg["graphics"] = dict(gcfg)
                        except Exception:
                            pass
                except Exception:
                    pass
                self.log("已向游戏下发全屏请求：VICTORY_FULLSCREEN=1"
                         + (f"（{env.get('VICTORY_FULLSCREEN_RES')}）"
                            if env.get("VICTORY_FULLSCREEN_RES") else ""), "dim")
            else:
                env.pop("VICTORY_FULLSCREEN", None)
                env.pop("VICTORY_FULLSCREEN_RES", None)

            # V1.9.1 外部插帧：先判定，再决定基帧/全屏/是否拉起 LSFG
            ext_cfg = fg.normalize_external(self.cfg.get("external_fg"))
            ext_mode = str(ext_cfg.get("mode") or "off")
            safe_mode = bool(getattr(self, "_safe_mode_once", False))
            self._safe_mode_once = False
            # V1.9.18 硬保护：RTX 20/30 没有官方 DLSS-G。旧配置里的
            # MFG 4×/6× 会让 MFGUnlocker 注入并出现 xemfgInputFrames=0，
            # 现场已多次以 0xC0000409 结束。这里不依赖用户是否点了自动档，
            # 启动前就降为“无内置帧生成”，并把可用的 LSFG 2× 接上。
            rtx_tune_pre = normalize_rtx_tune(self.cfg.get("rtx_tune"))
            fg_mode_pre = str(rtx_tune_pre.get("fg_mode") or "ask")
            fg_source = "config"
            f1_values = {}
            try:
                hw_rows = (self.cfg.get("hw_result") or {}).get("rows") or []
                hw = hardware_autoconfig.parse_hw_rows(hw_rows)
                if (not safe_mode and hw.get("vendor") == "NVIDIA"
                        and int(hw.get("series") or 0) in (20, 30)
                        and str(fg_mode_pre).lower() in ("mfg", "ask")
                        and int(gcfg.get("framegen") or 0) > 0):
                    old_x = int(gcfg.get("framegen") or 0)
                    # FSR 优先。旧配置的 MFG 4×/6× 一律迁到内置
                    # FSR3 2×（不注入 MFGUnlocker）；LSFG 仅在用户手动选。
                    gcfg["framegen"] = 2
                    if int(gcfg.get("fps") or 0) <= 0 or int(gcfg.get("fps") or 0) > 60:
                        gcfg["fps"] = 60
                    fg_mode_pre = "fsr3"
                    try:
                        rtx_tune_pre["fg_mode"] = "fsr3"
                        rtx_tune_pre["fsr3_fg"] = True
                    except Exception:
                        pass
                    self.cfg["graphics"] = dict(gcfg)
                    self.cfg["rtx_tune"] = dict(rtx_tune_pre)
                    self.log(f"RTX {int(hw.get('series'))} 系硬保护：内置 MFG "
                             f"{old_x}× 会加载 MFGUnlocker（可能 0 输入帧/"
                             f"0xC0000409），已改为内置 FSR3 2×（FSR 优先）。",
                             "warn")
                    self.log("LSFG 不参与自动兜底；若需要外部插帧，请在"
                             "“画质 / 帧生成”页手动选择。", "warn")
            except Exception as e:
                LOG.write("WARN", f"RTX 20/30 帧生成硬保护失败：{e}")
            if safe_mode:
                ext_mode = "off"
                gcfg["dlss"] = "off"
                gcfg["framegen"] = 0
                self.log("安全模式：关闭 DLSS/FSR/外部插帧/实验性能项，只留原生启动路径。",
                         "warn")
            self._external_fg_active = "off"
            self._external_fg_hotkey = bool(ext_cfg.get("auto_hotkey"))
            self._external_fg_multiplier = int(ext_cfg.get("multiplier") or 2)
            ext_fps_note = ""
            if ext_mode != "off" and nvidia_layer \
                    and int(gcfg.get("framegen") or 0) > 0:
                # 用户明确选了外部插帧，就尊重这个选择。
                # 以前这里是把 ext_mode 直接关掉，等于"选了 LSFG 也不生效"；
                # 而 DLSS-G 在 30 系上本来就不支持（引擎日志：
                # Disabling DLSS-G since it is not supported on current hardware），
                # 没有理由让它顶掉外部插帧。只改本次运行的 gcfg，不落盘。
                self.log(f"游戏内帧生成(framegen={gcfg.get('framegen')})与外部插帧同时开着；"
                         f"按你的选择保留外部插帧（{ext_mode}），"
                         "本次把游戏内帧生成置 0，避免两套插帧叠加。", "warn")
                gcfg["framegen"] = 0
            if ext_mode != "off" and not ext_cfg.get("borderless", True):
                self.log("外部插帧要求无边框全屏，但画质页把“无边框全屏”关掉了；"
                         "本次不启用外部插帧。", "warn")
                ext_mode = "off"
            disp = fg.display_info() if ext_mode != "off" else {}
            # 用户选了窗口化就必须保持窗口化。以前 AFMF/LSFG 分支
            # 无条件写 _launch_fullscreen = True，第一次启动失败后自动重试又
            # 不重读 fullscreen_mode，于是第二次变成全屏 —— 用户看到的就是
            # "选窗口化却变全屏"。外部插帧确实偏爱无边框全屏，但不能替用户改。
            user_windowed = (str(self.cfg.get("fullscreen_mode") or "").lower()
                             == "windowed")
            if ext_mode == "afmf":
                cap = fg.afmf_capability()
                if not cap.get("usable"):
                    self.log("AFMF 2 条件不满足：" +
                             "；".join((cap.get("reasons") or [])[:3]) +
                             "；本次自动回退为不插帧。", "warn")
                    ext_mode = "off"
                else:
                    # Win10 兼容档在上一段把 _launch_fullscreen 关了；AFMF 必须
                    # 无边框全屏；但你明确选窗口化时不改你的选择，只提示。
                    if not user_windowed:
                        self._launch_fullscreen = True
                    else:
                        self.log("你选了窗口化，保持窗口启动；AFMF 在窗口模式下"
                                 "可能不出帧，要稳就把显示模式改成“无边框全屏”。",
                                 "warn")
                    base, note = fg.recommended_fps(disp.get("refresh", 60), 2, "afmf",
                                                    engine_fps=fg.TITLE_FPS)
                    gcfg["fps"] = base
                    ext_fps_note = note
                    self.log(f"AFMF 2：已切无边框全屏，基帧锁 {base} fps（{note}）；"
                             "进游戏按 ALT+R 看驱动叠加层确认 AFMF 是否真的生效。", "ok")
                    if compat:
                        self.log("Win10 兼容模式仍把输出压到 1080p；要原生分辨率，"
                                 "请到设置把 Win10 兼容改成 off（黑屏风险自担）。", "dim")
            elif ext_mode == "lsfg":
                # 启动流程只走快速路径/缓存，不在这里等全盘扫描。
                cap = fg.lsfg_capability(fast_only=True)
                if not cap.get("usable"):
                    self.log("Lossless Scaling 条件不满足：" +
                             "；".join((cap.get("reasons") or [])[:3]) +
                             "；本次自动回退为不插帧。", "warn")
                    ext_mode = "off"
                else:
                    if not user_windowed:
                        self._launch_fullscreen = True
                    else:
                        self.log("你选了窗口化，保持窗口启动；LSFG 在窗口模式下"
                                 "可能捕获不到画面，要稳就把显示模式改成“无边框全屏”。",
                                 "warn")
                    prev_fps = gcfg.get("fps")
                    base, note = fg.recommended_fps(disp.get("refresh", 60),
                                                    self._external_fg_multiplier, "lsfg",
                                                    engine_fps=fg.TITLE_FPS)
                    gcfg["fps"] = base
                    ext_fps_note = note
                    try:
                        game_name = (Path(game.exe).name if getattr(game, "exe", None)
                                     else GAME_EXE_NAME)
                        game_dir = str(getattr(game, "dir", "") or "")
                    except Exception:
                        game_name, game_dir = GAME_EXE_NAME, ""
                    prof = getattr(fg, "ensure_lossless_game_profile", None)
                    cfg_res = {"ok": True, "written": False,
                               "text": "当前模块没有 ensure_lossless_game_profile，"
                                       f"跳过游戏档写入；请在 LSFG 里确认帧生成 "
                                       f"{self._external_fg_multiplier}×。"}
                    if callable(prof):
                        try:
                            cfg_res = prof(
                                game_exe=game_name, game_dir=game_dir,
                                multiplier=self._external_fg_multiplier,
                                capture_api="auto", auto_scale=True,
                                restart_if_running=True)
                        except Exception as e:
                            cfg_res = {"ok": False, "written": False,
                                       "text": f"准备 LSFG 游戏档失败：{e}；"
                                               f"请在 LSFG 里手动确认 "
                                               f"{self._external_fg_multiplier}×。"}
                    if cfg_res.get("written"):
                        self.log(cfg_res.get("text") or "LSFG 配置已自动写入。", "ok")
                    elif cfg_res.get("already"):
                        self.log(cfg_res.get("text") or "LSFG 配置已是最新。", "dim")
                    elif cfg_res.get("deferred"):
                        self.log(cfg_res.get("text") or "LSFG 正在运行，配置暂缓写入。", "warn")
                    elif cfg_res.get("text"):
                        self.log(cfg_res.get("text"), "warn")
                    start = fg.launch_lossless(
                        path=cap.get("exe") or cap.get("path"), confirm_timeout=6.0)
                    if not start.get("window"):
                        # 不能只拉起进程就按 LSFG 档锁 30/60 基帧；否则游戏会又卡又没插帧。
                        gcfg["fps"] = prev_fps
                        ext_mode = "off"
                        self.log(start.get("text") or "LSFG 启动失败", "warn")
                        self.log("LSFG 主窗口未确认，本次不锁基帧、不启用外部插帧；"
                                 "先点画质页的“启动 LSFG”确认窗口能打开。", "warn")
                    else:
                        self.log(start.get("text") or "LSFG 已启动", "ok")
                        self.log(f"LSFG：无边框全屏 + 基帧 {base} fps（{note}）。"
                                 f"启动器已把 {self._external_fg_multiplier}× / LSFG3 / "
                                 f"{cfg_res.get('capture_api') or 'DXGI'} 写进游戏档；"
                                 "激活用 Ctrl+Alt+S（或你在 LSFG 里设的键）。",
                                 "ok")
            self._external_fg_active = ext_mode
            if rtx_compat:
                # 原版 21.5 fps 的真实头是 series-x，不是计划初稿里的 series-s。
                # 这里在生成环境前锁定控制台，避免 UI 里的旧值把兼容档带偏。
                console = str(RTX_COMPAT_DEFAULT.get("console") or "series-x")
            # F1 原生菜单是用户在游戏里实际改的那一份，启动前先读它。
            # 旧代码只读 config 的 framegen，F1 选 6x 后仍会发 --framegen 2，
            # 再被 --set VICTORY_MENU_FRAMEGEN=2 覆盖，现场就成了“6x 只是显示”。
            try:
                f1_values = core.read_f1_settings(self.data_root)
                f1_mode = core.mode_from_f1_settings(f1_values)
                if f1_mode:
                    fg_source = "f1"
                    if f1_mode == "off":
                        fg_mode_pre = "off"
                        rtx_tune_pre["fsr3_fg"] = False
                        gcfg["framegen"] = 0
                    elif f1_mode == "fsr3_2x":
                        fg_mode_pre = "fsr3"
                        rtx_tune_pre["fsr3_fg"] = True
                        gcfg["framegen"] = 2
                    else:
                        n = int(core.frame_gen_spec(f1_mode)["x"])
                        forced_fsr = False
                        if int(n) > 0:
                            try:
                                hw = hardware_autoconfig.parse_hw_rows(
                                    (self.cfg.get("hw_result") or {}).get("rows") or [])
                                if (hw.get("vendor") == "NVIDIA"
                                        and int(hw.get("series") or 0) in (20, 30)):
                                    self.log(f"F1 选了 {n}×，但 RTX {int(hw['series'])} 系"
                                             "没有官方多帧生成；本次不加载 MFGUnlocker，"
                                             "改为内置 FSR3 2×（FSR 优先）。", "warn")
                                    n = 2
                                    f1_mode = "fsr3_2x"
                                    forced_fsr = True
                                    rtx_tune_pre["fg_mode"] = "fsr3"
                            except Exception:
                                pass
                        if forced_fsr:
                            fg_mode_pre = "fsr3"
                            rtx_tune_pre["fsr3_fg"] = True
                            gcfg["framegen"] = 2
                        else:
                            fg_mode_pre = "off" if int(n) <= 0 else "mfg"
                            rtx_tune_pre["fsr3_fg"] = False
                            gcfg["framegen"] = max(0, min(6, int(n)))
                    self.log(f"F1 设置接管：{core.FRAME_GEN_LABELS.get(f1_mode, f1_mode)}"
                             f"（MENU_FRAMEGEN={gcfg['framegen']}）。", "ok")
            except Exception as e:
                LOG.write("WARN", f"读取 F1 victory-settings 失败：{e}")
            # 没有 F1 文件时，config 的 fg_mode 就是唯一真源；不能让
            # graphics.framegen=6 继续显示成 6x，而 CLI 实际只发 2x。
            if fg_source == "config":
                try:
                    if fg_mode_pre == "fsr3":
                        gcfg["framegen"] = 2
                        rtx_tune_pre["fsr3_fg"] = True
                    elif fg_mode_pre == "mfg":
                        gcfg["framegen"] = max(2, min(6, int(gcfg.get("framegen") or 4)))
                        rtx_tune_pre["fsr3_fg"] = False
                    elif fg_mode_pre == "off":
                        gcfg["framegen"] = 0
                        rtx_tune_pre["fsr3_fg"] = False
                except Exception:
                    pass
            # 没有 DLSS/FSR 超分时，任何 F1 残留的 FSR3/MFG 都只会 0 presents；
            # 3fps 日志就是 F1 把 MENU_DLSS/MENU_FRAMEGEN 带进了无超分链。
            if nvidia_layer and not upscale_ok:
                if str(fg_mode_pre).lower() not in ("off", ""):
                    self.log("没有可用的 DLSS/FSR 超分：F1/config 的帧生成 "
                             f"{fg_mode_pre} 本次强制关闭，避免 0 presents 与额外开销。",
                             "warn")
                fg_mode_pre = "off"
                gcfg["framegen"] = 0
                rtx_tune_pre["fsr3_fg"] = False
                rtx_tune_pre["fg_mode"] = "off"
            # 把最终值写回 config 的本次内存副本，后面 13823 再 normalize 时不会丢。
            self.cfg["rtx_tune"] = dict(rtx_tune_pre)
            self.cfg["graphics"] = dict(gcfg)
            self._fg_launch_mode = str(fg_mode_pre)
            self._fg_launch_multiplier = int(gcfg.get("framegen") or 0)
            self._fg_launch_source = fg_source
            self._fg_fallback_attempted = bool(getattr(self, "_fg_fallback_attempted", False)) if retry else False
            try:
                self.g["framegen"] = int(gcfg.get("framegen") or 0)
                self.g["dlss"] = str(gcfg.get("dlss") or "off")
            except Exception:
                pass
            # F1 文件里的 MENU_CONSOLE / MENU_RES 是引擎的第一真源
            # （play.rs:292 先读保存值，再看 --series-s / --res）。旧文件残留
            # series-s + 1080to1440 时，兼容档的 series-x 会被反压回 series-s，
            # run.rs:169 对 1440p 输出直接报 “1440p output needs the Series X
            # profile” 并以退出码 1 结束。启动前把这两项与本次参数对齐，
            # 对齐失败就明确拦下，不让用户再吃一次 exit 1。
            menu_res = core.menu_res_for_launch(gcfg, compat=rtx_compat)
            # Leonida 没有这条规则：run.rs 里 --console 只决定设备/内存档，输出分辨率
            # 由它自己的动态分辨率和桌面分辨率决定，play.ps1 -SeriesS 就是配 1080p 用。
            # 照抄 victory 的 “1440p 必须 Series X” 会把用户选的 series-s 悄悄改掉。
            if engine != ENGINE_LEONIDA:
                fixed_console = core.console_for_output(console, gcfg, compat=rtx_compat)
                if fixed_console != console:
                    self.log(f"控制台 {console} + {menu_res} 输出是引擎拒绝的组合"
                             f"（run.rs:169 要求 Series X）：本次改用 {fixed_console}，"
                             "并写回配置。", "warn")
                    console = fixed_console
                    self.cfg["console"] = console
                    self._launch_set_console(console)
                    # 后台线程不能碰 Tk 变量批量收集，这里只把唯一改动项落盘；
                    # 界面变量已同步成 series-x，之后任何 save_cfg 都不会再写回旧值。
                    try:
                        if save_json(app_dir() / "config.json", self.cfg):
                            self.log(f"已把 config.console 写回 {console}。", "dim")
                    except Exception as e:
                        LOG.write("WARN", f"写回 config.console 失败：{e}")
            # F1 文件也写成同一组值；引擎重启后读到的 MENU/MFG 不再和 CLI 冲突。
            # Leonida 的 F1 菜单写它自己的 leonida-settings.txt（放在运行时目录），
            # 不读 victory-settings.txt；对它写/对齐这个文件没有意义，而且对齐
            # 失败会直接拦下启动，所以整段跳过。
            try:
                if engine == ENGINE_LEONIDA:
                    f1_ok, f1_why = True, ""
                else:
                    core.write_f1_settings(
                        self.data_root,
                        core.f1_env_for_mode(fg_mode_pre, int(gcfg.get("framegen") or 0),
                                             menu_res, console))
                    f1_ok, f1_why = core.sync_f1_console(self.data_root, console, menu_res)
            except Exception as e:
                f1_ok, f1_why = False, str(e)
            if not f1_ok:
                self.log(f"F1 设置对齐失败：{f1_why}", "err")
                self._launch_msg(
                    "showerror", "设置文件对不上，已停止启动",
                    f"{f1_why}\n\n"
                    "引擎会先读 victory-settings.txt 里的 MENU_CONSOLE / MENU_RES；"
                    "旧值会把本次启动改成 Series S + 1440p，然后在初始化前以退出码 1 退出。\n\n"
                    f"目标文件：{core.f1_settings_home(self.data_root) / 'victory-settings.txt'}\n"
                    "请解除只读/杀软锁定后重试。")
                return
            if engine != ENGINE_LEONIDA:
                self.log(f"F1 设置已对齐：MENU_CONSOLE={console} / MENU_RES={menu_res}"
                         "（不再被旧档案反压）。", "dim")
            if fg_mode_pre == "mfg":
                # XeMFG 运行库必须同时存在 %LOCALAPPDATA%\victory\mfg-unlocker，
                # 否则引擎报 runtime_not_found、inputFrames 永远 0。
                try:
                    sync = xess_runtime.sync_engine_runtime(self._mfg_dir())
                    if sync.get("copied"):
                        self.log("XeSS 运行库已镜像到引擎实际目录：" +
                                 "、".join(sync.get("copied") or []), "ok")
                    elif not sync.get("ok"):
                        self.log("XeSS 运行库镜像失败：" + str(sync.get("error")), "warn")
                except Exception as e:
                    LOG.write("WARN", f"XeSS 运行库镜像失败：{e}")
            # HAGS 是 1.4.3 帧生成的硬门槛（play-gta6-framegen.ps1:56-65）。
            # 没开就直接告诉用户怎么开，而不是等游戏里 FSR/DLSS-G 无声失败。
            if rtx_compat and str(fg_mode_pre) != "off":
                try:
                    if core.hags_enabled() is False:
                        self.log("硬件加速 GPU 计划（HAGS）未开启：1.4.3 的帧生成"
                                 "必须开它，否则 FSR3/DLSS-G 都不会出帧。"
                                 "设置 → 系统 → 显示 → 图形 → 更改默认图形设置 → "
                                 "硬件加速 GPU 计划 → 开 → 重启电脑。", "warn")
                        if not getattr(self, "_hags_warned", False):
                            self._hags_warned = True
                            messagebox.showwarning(
                                "帧生成需要开启 HAGS",
                                "检测到「硬件加速 GPU 计划」未开启。\n\n"
                                "1.4.3 的帧生成（FSR3 / DLSS-G）必须先开启它，"
                                "否则游戏里不会出帧。\n\n"
                                "打开方式：设置 → 系统 → 显示 → 图形 → "
                                "更改默认图形设置 → 硬件加速 GPU 计划 → 打开，"
                                "然后重启电脑。\n\n本次仍会启动，但帧生成预计不生效。",
                                parent=self)
                except Exception as exc:
                    LOG.write("WARN", f"HAGS 检测失败：{exc}")
            if engine == ENGINE_LEONIDA:
                # Leonida 的画质/超分/帧生成由它自己的 F1 菜单和 play.ps1 的 env
                # 决定，不读 victory 画质页那套键。这里只下发实际对应的两项：
                # 无边框全屏（LEONIDA_FULLSCREEN=1，和 play-nvidia.ps1 -Fullscreen
                # 是同一个键，见 docs/switches.md）与日志级别。
                genv = {}
                env["LEONIDA_FULLSCREEN"] = ("1" if getattr(self, "_launch_fullscreen", True)
                                             else "0")
                env["LEONIDA_LOG"] = "info"
            else:
                genv = graphics_env(gcfg, console, layer_env,
                                    layer_id=layer_id, compat=rtx_compat,
                                    custom_window=bool(self.cfg.get("rtx_custom_window", False)),
                                    fg_mode=fg_mode_pre,
                                    dlss_hint=self._dlss_launch_recommendation(),
                                    adapter_name=(str(gpu_facts.get("name") or "").strip()
                                                  if nvidia_layer and gpu_vendor == "NVIDIA"
                                                  else ""),
                                    safe_profile=bool(getattr(
                                        self, "_safe_profile_active", False)))
            # 兼容档固定写 FRAME_INTERVAL_US=1000（1000 fps）；外部 LSFG/AFMF
            # 必须改成真实基帧，否则引擎仍按 1000 fps 提交，外部插帧没有稳定输入。
            if (rtx_compat and self._external_fg_active != "off"
                    and int(gcfg.get("fps") or 0) > 0):
                base_fps = max(1, int(gcfg.get("fps") or 0))
                genv["VICTORY_FRAME_INTERVAL_US"] = str(int(round(1000000 / base_fps)))
                self.log(f"外部插帧兼容档基帧：{base_fps} fps "
                         f"(FRAME_INTERVAL_US={genv['VICTORY_FRAME_INTERVAL_US']})。",
                         "dim")
            for k, v in genv.items():
                env[k] = str(v)
            if int(gcfg.get("framegen") or 0) <= 0:
                # 父进程/旧版本可能残留 DLL 路径；关闭内置帧生成时必须清掉，
                # 否则引擎仍会 LoadLibrary MFGUnlocker（0xC0000409 的来源之一）。
                env.pop("VICTORY_MFG_UNLOCKER_DLL", None)
                env["VICTORY_MFG_UNLOCKER"] = "0"
            if rtx_compat:
                # 即使父进程/旧版本留下了这些键，也必须在兼容档清干净。
                # NATIVE_1440P 是原版 21.5 fps 头的必需项，不在这里清。
                for k in ("VICTORY_RENDER_SCALE", "VICTORY_RENDER_1080P",
                          "VICTORY_OUTPUT",
                          "VICTORY_WINDOW_MAX", "VICTORY_FULLSCREEN_RES",
                          "VICTORY_FULLSCREEN", "VICTORY_FFX_SCALE",
                          "VICTORY_FRAME_INTERVAL_MS", "VICTORY_TITLE_FPS",
                          "VICTORY_BO_LOW_MEMORY"):
                    env.pop(k, None)
            if not nvidia_layer:
                # FOX/AMD 不认识这些键，避免把无效参数塞进子进程。
                for k in core.DLSS_ENV_KEYS:
                    env.pop(k, None)
            else:
                if not rtx_compat:
                    # VICTORY_THIN 保持 play.rs 的默认 "1"：list/thin.rs 只认
                    # 精确的 "1"，写 "0" 会把精简 list 关掉，和官方路径不一致。
                    # 1080P 渲染只在 series-x 且确实是 1080 档时下发；
                    # 原版兼容档不走这个分支。
                    out = str(gcfg.get("output") or "").lower()
                    if str(gcfg.get("upscale") or "off") == "render1080p":
                        # 内部 1080P、输出 2560×1440。只保留这一条放大链。
                        env.pop("VICTORY_FFX_SCALE", None)
                        env.pop("VICTORY_RENDER_SCALE", None)
                        env.pop("VICTORY_NATIVE_1440P", None)
                        env["VICTORY_OUTPUT"] = "2560x1440"
                        env["VICTORY_RENDER_1080P"] = "1"
                    elif console == "series-x" and out in ("1920x1080", "1664x936", "1280x720"):
                        env.pop("VICTORY_FFX_SCALE", None)
                        env.pop("VICTORY_RENDER_SCALE", None)
                        env["VICTORY_RENDER_1080P"] = "1"
                # 1.4.3 的 play 会保留 VICTORY_STREAMLINE_DIR；必须指向实际
                # 有 8 个 DLL 的目录（包内 bin\nvidia\nvidia-sdk 或已下载目录）。
                sdk = self._nvidia_sdk_dir()
                if sdk.is_dir() and self._nvidia_sdk_count() >= len(NVIDIA_SDK_DLLS):
                    env["VICTORY_STREAMLINE_DIR"] = str(compat_path(sdk))
                else:
                    # 旧 victory.toml / 父进程里可能留着开发机路径
                    # （日志里的 C:\dev\sdk\streamline-sdk-v2.14.16\bin\x64）。
                    # 组件不完整时不要把这个路径继续传给引擎；固定到启动器
                    # 自己的目录，日志能明确看到“缺组件”，而不是跑到别人的 SDK。
                    env["VICTORY_STREAMLINE_DIR"] = str(compat_path(sdk))
                    self.log("NVIDIA Streamline 组件不完整：VICTORY_STREAMLINE_DIR "
                             f"已改指 {sdk}，不再沿用旧开发机路径。", "warn")
                amd = self._amd_fsr_dir()
                if amd.is_dir() and self._amd_fsr_complete():
                    env["VICTORY_FIDELITYFX_DIR"] = str(compat_path(amd))
                else:
                    env.pop("VICTORY_FIDELITYFX_DIR", None)
                # 用户明确要求不显示 1.4.3 的游戏内 FPS 线；play 的默认是
                # VICTORY_FPS_LINE=1，所以必须显式写 0，且启动器不再新增 FPS 面板。
                env["VICTORY_FPS_LINE"] = "0"
                # 1.4.3 把日志/预热标记放在 VICTORY_HOME；固定到启动器数据目录，
                # 保持便携，不污染 %LOCALAPPDATA%。
                env["VICTORY_HOME"] = str(compat_path(self.data_root))
            if ext_mode != "off":
                # 外部插帧只接管显示，不进游戏进程；VICTORY_THIN 保持 play.rs
                # 的默认 "1" 与官方一致，不再为了“画面优先”把它写成 0。
                self.log("外部插帧档：LSFG 负责插帧；游戏内参数保持官方默认"
                         "（VICTORY_THIN=1，精简 list 开启）。", "dim")
            # 8 GB 显卡不要再沿用 Scarlett 原包 start.bat 的 9500 MB 纹理预算：
            # 预算超过物理显存时 D3D12 会持续换页/分配失败，典型现象就是
            # “日志有 draw、有声音，但画面全黑”。按显存的 72% 收紧，最低 2 GB。
            try:
                vram_gb = float((self.cfg.get("hw_result") or {}).get("vram") or 0)
                if not vram_gb:
                    vram_gb = float(gpu_facts.get("vram_gb") or 0)
                if vram_gb <= 0 and str(layer_id) == "scarlett-fox":
                    # 没跑过“配置体检”时不能直接放过：Scarlett 原包面向
                    # RTX 3070 8 GB，9500 MB 预算已经超过物理显存。按 8 GB
                    # 保守收紧，先保证不黑屏；用户跑过体检后再按真实显存算。
                    vram_gb = 8.0
                    self.log("未读到显存：按 Scarlett 原包目标 8 GB 保守收紧纹理预算。", "warn")
                tune_cfg = normalize_rtx_tune(self.cfg.get("rtx_tune"))
                explicit_budget = int(tune_cfg.get("texture_budget_mb") or 0)
                if explicit_budget > 0:
                    # 用户点过“应用安全档”：8192 MB 是固定值，不再让引擎
                    # 按 12 GB × 自动比例给到 10099 MB。
                    budget = max(2048, min(16384, explicit_budget))
                    old = env.get("VICTORY_TEXTURE_BUDGET_MB")
                    env["VICTORY_TEXTURE_BUDGET_MB"] = str(budget)
                    if str(tune_cfg.get("texture_room") or 0) not in ("", "0"):
                        env["VICTORY_TEXTURE_ROOM_PERCENT"] = str(
                            int(tune_cfg.get("texture_room")))
                    self.log(f"应用安全档纹理预算 {old or '未设置'} → {budget} MB"
                             f"（占比 {tune_cfg.get('texture_room') or '自动'}%）。", "warn")
                elif vram_gb >= 9.0 and nvidia_layer and not upscale_ok:
                    # 3fps 日志：12 GB 卡 + 无超分，引擎自动预算 10099 MB，
                    # 实际 10533 MB in use、92.4% 线、no room。这里按 8 GB
                    # 上限收紧，并给引擎留 18% 余量。
                    budget = min(8192, max(4096, int(vram_gb * 1024 * 0.68)))
                    old = env.get("VICTORY_TEXTURE_BUDGET_MB")
                    env["VICTORY_TEXTURE_BUDGET_MB"] = str(budget)
                    env["VICTORY_TEXTURE_ROOM_PERCENT"] = "82"
                    self.log(f"显存 {vram_gb:.1f} GB 且无 DLSS/FSR：纹理预算 "
                             f"{old or '引擎自动'} → {budget} MB、占比 82%，"
                             "避免纹理队列 no room。", "warn")
                elif vram_gb > 0 and vram_gb <= 8.6 and (
                        str(layer_id) == "scarlett-fox"
                        or "VICTORY_TEXTURE_BUDGET_MB" in env):
                    budget = max(2048, min(6000, int(vram_gb * 1024 * 0.72)))
                    old = env.get("VICTORY_TEXTURE_BUDGET_MB")
                    env["VICTORY_TEXTURE_BUDGET_MB"] = str(budget)
                    self.log(f"显存 {vram_gb:.1f} GB：纹理预算 "
                             f"{old or '未设置'} → {budget} MB，避免黑屏/换页。", "warn")
            except Exception:
                pass
            if genv:
                self.log("画质参数：" + ", ".join(f"{k}={v}" for k, v in sorted(genv.items())), "dim")
            relay = str(snap.get("relay") or "off").strip().lower()
            nvidia_stable = bool(retry) or bool(getattr(self, "_nvidia_stable_retry", False)) \
                or safe_mode
            if nvidia_layer and not rtx_compat:
                # 默认稳定档；relay=2 只在用户明确勾选性能档、且本次不是重试时启用。
                perf_relay = (bool(self.cfg.get("nvidia_perf_relay")) and not nvidia_stable)
                if perf_relay:
                    env["VICTORY_RELAY"] = "2"
                    env["VICTORY_RELAY_COPY"] = "1"
                    env["VICTORY_WIDE_BACK"] = "1"
                    env["VICTORY_LATE_WAIT"] = "3"
                    relay = "relay2"
                    self.log("NVIDIA 分支：用户启用 relay=2 + relay-copy 性能档"
                             "（有 0xC0000005 风险）。", "warn")
                else:
                    env["VICTORY_RELAY"] = "0"
                    env["VICTORY_RELAY_COPY"] = "0"
                    env["VICTORY_WIDE_BACK"] = "1"
                    env["VICTORY_LATE_WAIT"] = "0"
                    relay = "off"
                    self.log("NVIDIA 分支：relay=0 稳定档（同步回读）。"
                             + ("本次为崩溃后的稳定重试。" if nvidia_stable else ""),
                             "warn" if nvidia_stable else "dim")
            elif nvidia_layer and rtx_compat:
                # 官方 play-ext3-err.txt 实测 relay=1 + ASYNC_SUBMIT=1，日志为
                # "copied back by a thread of its own ... exact=true"（INFO）。
                # 以前这里写 2，引擎降级成 WARN "needs the relay and lists cut
                # at their waits"，提交退回主线程，每帧 0.4 ms → 4.0 ms。
                #
                # 更关键：host.rs:2888 写明 relay=1 会把 late 开到 stage 3
                # （present 自成一个 flight，提交线程立刻返回）。以前这里显式写
                # VICTORY_LATE_WAIT=0，等于把 stage 3 关掉，present 又变成同步
                # 等待 —— 这才是"不如官方流畅"的实际来源。
                # 这两键不要再写，交给 relay=1 的默认。
                env["VICTORY_RELAY"] = "1"
                env["VICTORY_RELAY_COPY"] = "1"
                for k in ("VICTORY_LATE_WAIT", "VICTORY_WIDE_BACK"):
                    env.pop(k, None)
                relay = "relay1"
                self.log("原版兼容档：relay=1（官方运行日志实测值），"
                         "late-wait 取 relay 默认 stage 3，present 异步。", "dim")
            elif engine == ENGINE_LEONIDA:
                # Leonida 的 play.ps1 自己就是 relay=2 + wide_back=1（作者实测档），
                # 它的 relay 只作用于自己的回读线程。不能再套 victory 分支
                # “relay=2 会 0xC0000005”的历史结论，否则等于把它降回同步回读。
                relay = str(env.get("VICTORY_RELAY") or "auto")
                self.log(f"Leonida 分支：保持它自带的 relay={relay}，不强制同步回读。",
                         "dim")
            elif relay not in ("off", "gpu", "relay2", "combo"):
                relay = "off"
            # 日志已证实 relay=2（gpu）会在部分分支窗口出现后
            # 0xC0000005；FOX/AMD 仍默认同步 relay=0。
            if not nvidia_layer and engine != ENGINE_LEONIDA:
                if relay != "off":
                    self.log(f"relay={relay} 会启用异步回读，已知触发 0xC0000005；"
                             "本次强制改为同步 relay=0。", "warn")
                    relay = "off"
                # 关键：V1.6 这里只是 pop 掉 VICTORY_RELAY，但 victory 源码的
                # shadow.rs 明确写着“缺省即开启 relay（stage 2）”。所以旧的
                # “稳定档 relay=off”根本没有生效，日志里仍然是 VICTORY_RELAY=1，
                # 异步回读线程会绕过提交锁写标题内存。V1.7 必须显式写 0，
                # 不能依赖“不设置环境变量”。同时把 late-wait/wide-back 归零，
                # 回到同步回读路径，排除该线程造成的生命周期/堆竞争。
                for k in ("VICTORY_RELAY", "VICTORY_LATE_WAIT", "VICTORY_WIDE_BACK"):
                    env.pop(k, None)
                if relay == "gpu":
                    env["VICTORY_RELAY"] = "2"
                    env["VICTORY_LATE_WAIT"] = "3"
                    env["VICTORY_WIDE_BACK"] = "1"
                elif relay == "relay2":
                    env["VICTORY_RELAY"] = "2"
                else:
                    env["VICTORY_RELAY"] = "0"
                    env["VICTORY_LATE_WAIT"] = "0"
                    env["VICTORY_WIDE_BACK"] = "0"
                if attempt:
                    # 旧版这里把 relay 拨回 1，等于重试时又把已知会崩的异步路径打开。
                    # 1.7.5 保持 relay=0，只换控制台/未实现接口策略。
                    env["VICTORY_RELAY"] = "0"
                    env["VICTORY_LATE_WAIT"] = "0"
                    env["VICTORY_WIDE_BACK"] = "0"
                    self.log(f"第 {attempt} 次重试：保持同步 relay=0。", "warn")
            self._nvidia_relay = str(env.get("VICTORY_RELAY", "") or "")
            m = self.cfg.get("mouse", {}) or {}
            env.update(mouse_launch_env(m, self.log))
            # 启动前已用 launch_keys 写好 keys_file；这里只下发同一路径，不重新算一套。
            # 旧 VICTORY_PROMPTS 文本会覆盖修补结果，必须清除。
            env.pop("VICTORY_PROMPTS", None)
            if keys_file:
                # Leonida 不读这个键（它的键位是内置 KBM 表），所以上面跳过修补时
                # keys_file 为空，这里也不再塞一个不存在的路径。
                env["VICTORY_KEYMAP_FILE"] = str(keys_file)

            if nvidia_layer:
                # 1.4.3 不再使用 1.9.x 的 dlssg_sm86/winmm 代理：它的 RTX 20/30
                # 帧生成走 MFG Unlocker。这里显式撤掉旧代理，避免 1.4.3 的
                # 进程误加载 winmm 代理后黑屏；不覆盖第三方同名 DLL。
                runtime_dir = Path(launch_layer).parent
                try:
                    if rtx_compat:
                        self.log("原版兼容档：保留 MFGUnlocker.dll / RTXMFG-XeSS，"
                                 "不清 AppData 的 XeMFG 组件；只撤旧 winmm 代理。", "dim")
                    ok, note = nvidia_fg.deploy(runtime_dir, self.root_dir, False)
                    self.log("RTX 调优版不使用 dlssg_sm86/winmm 代理：" + (note or "已撤掉旧代理"),
                             "dim")
                except Exception as exc:
                    self.log("清理旧 dlssg_sm86 代理失败（不影响 play）：" + str(exc), "warn")
                tune = normalize_rtx_tune(self.cfg.get("rtx_tune"))
                # 0x80000003 断点重试时，纹理预算从 80% 降到 60%，
                # 并保留预热；主修复是原生输出/关闭 1080p 放大链，这里只降低
                # 1440p 首帧初始化的显存峰值。
                if attempt and getattr(self, "_break_retry", False):
                    tune["texture_room"] = 60
                    tune["warmup"] = True
                # 删掉 tune.update(RTX_COMPAT_TUNE)。normalize 的默认
                # 已等于兼容基线，无条件 update 会把用户手选的 80/86 压回旧值。
                tune["fg_mode"] = str(tune.get("fg_mode") or "ask")
                if tune.get("fsr3_fg") and not self._amd_fsr_complete():
                    tune["fsr3_fg"] = False
                    self.log("FSR3 帧生成已勾选，但 AMD 两个 DLL 缺失或 SHA-256 不对；"
                             "本次不启用 --fg-type fsr（避免 RTX 调优引擎自己弹 PowerShell）。", "warn")
                if safe_mode:
                    tune["preload"] = False
                    tune["fsr3_fg"] = False
                    tune["warmup"] = False
                    self.log("安全模式：本次关闭预载/FSR3/预热。", "warn")
                gcfg_play = dict(gcfg)
                fg_keep = int(gcfg.get("framegen") or 0)
                if rtx_compat:
                    gcfg_play.update(dict(RTX_COMPAT_DEFAULT))
                    # 兼容档默认 native_1440p=True / DLSS=quality，
                    # 会把安全档完全盖掉。安全档重试时把 apply_safe_profile()
                    # 的结果放到兼容默认值之后，保证 --dlss off / native=0
                    # 实际进入命令行和 env。
                    if getattr(self, "_safe_profile_active", False):
                        gcfg_play.update(
                            victory_compat.safe_graphics_overrides(gcfg))
                    # RTX_COMPAT_DEFAULT 自带 framegen=4；F1 选 6x 时不能让它
                    # 覆盖成 --framegen 4，否则 UI/env 是 6、CLI 仍是 4。
                    gcfg_play["framegen"] = fg_keep
                    if (self._external_fg_active != "off"
                            and int(gcfg.get("fps") or 0) > 0):
                        # 外部插帧的基帧不能被兼容档的 1000 覆盖。
                        gcfg_play["fps"] = int(gcfg.get("fps") or 0)
                if (not rtx_compat) and tune.get("fsr3_fg"):
                    if str(gcfg_play.get("dlss") or "off").lower() == "off":
                        best_dlss = self._dlss_launch_recommendation()
                        gcfg_play["dlss"] = best_dlss
                        self.log(f"FSR3 帧生成需要 DLSS 超分配合：按本机配置把本次 "
                                 f"--dlss 抬到 {best_dlss}（只影响本次启动，"
                                 "不改你的保存设置）。", "warn")
                    env["VICTORY_FSR_FRAMEGEN"] = "1"
                    # 1.4.3 play.rs:359 的 FSR 分支要求 FRAMEGEN=0；同时给
                    # FRAMEGEN=1 会让引擎先走 DLSS-G，3080 上直接 no adapter（6）。
                    env["VICTORY_FRAMEGEN"] = "0"
                    env["VICTORY_FRAMEGEN_X"] = "0"
                    if env.get("VICTORY_FIDELITYFX_DIR"):
                        env["VICTORY_FIDELITYFX_DIR"] = str(compat_path(self._amd_fsr_dir()))
                    self.log("FSR3 帧生成：VICTORY_FSR_FRAMEGEN=1、VICTORY_FRAMEGEN=0"
                             "（避免误走 DLSS-G）、play --framegen 2 --fg-type fsr。", "ok")
                play_args = rtx_play_args(gcfg_play, tune, console,
                                          fg_mode=str(tune.get("fg_mode") or ""),
                                          compat=rtx_compat,
                                          fps=(int(gcfg.get("fps") or 0)
                                               if self._external_fg_active != "off" else None),
                                          dlss_hint=self._dlss_launch_recommendation())
                # 1.4.3 的异步提交默认开着；实测 relay=0 时 DLSS/FSR 一进游戏
                # 就 0x80000003（游戏自己的 int3），relay=2 才稳定。这里不能
                # 沿用旧分支的 relay=0 稳定性覆盖。
                # 1.4.3 的异步提交默认开着；relay=0 时 DLSS/FSR 一进游戏
                # 就 0x80000003（游戏自己的 int3）。官方运行日志跑的是
                # relay=1（异步成立）；relay=2 会让引擎降级成同步准备。
                env.update(rtx_runtime_env())
                self.log("RTX 调优版使用 relay=1（官方运行日志实测值，异步提交成立）。", "dim")
                if attempt and getattr(self, "_break_retry", False):
                    # 旧构建的 victory-image 在 1080p 输出/放大链里会 int3；
                    # 稳定重试必须彻底摘掉 1080p 渲染键，不能只改窗口大小。
                    env.pop("VICTORY_RENDER_1080P", None)
                    env.pop("VICTORY_STALE_TEXTURES", None)
                    env["VICTORY_TEXTURE_ROOM_PERCENT"] = "60"
                    self.log("victory-image 断点重试：已锁定原生输出、关闭 "
                             "VICTORY_RENDER_1080P，并清理旧纹理策略。", "warn")
                if rtx_compat:
                    fps_txt = (f"{int(gcfg.get('fps') or 0)}" if
                              self._external_fg_active != "off" else "30")
                    self.log("原版兼容档：series-x / 1440 / NATIVE_1440P=1 / DLSS 质量（官方默认档）/ "
                             "TEXTURE_ROOM=自动（开 FG 时 80）/ "
                             f"fps {fps_txt}；不追加 "
                             "--framegen，不写 RENDER_SCALE/1080P/OUTPUT/WINDOW_MAX。", "ok")
                # 1.4.3 的 play 会在启动时重建 SETTINGS；把启动器当前环境
                # 里 VICTORY_ 的值用 --set 再写一遍，避免 play 静默改回默认。
                skip = {"VICTORY_TEXTURE_ROOM_PERCENT", "VICTORY_BO_LOW_MEMORY",
                        "VICTORY_WARMUP_RESTART", "VICTORY_WINDOW_MAX", "VICTORY_FPS_LINE",
                        # play 参数会自己写这些；旧启动器 env 若在后面覆盖，
                        # 会把 ultraperformance 原样塞回 1.4.3（它只认 5 档）。
                        "VICTORY_DLSS", "VICTORY_DLSS_MODE", "VICTORY_FRAMEGEN",
                        "VICTORY_FRAMEGEN_X", "VICTORY_FRAMEGEN_HUDLESS",
                        "VICTORY_MENU_FRAMEGEN", "VICTORY_MENU_FG_TYPE",
                        "VICTORY_MFG_UNLOCKER", "VICTORY_FSR_FRAMEGEN",
                        "VICTORY_FRAME_INTERVAL_MS", "VICTORY_TITLE_FPS",
                        "VICTORY_FSR_4K"}
                extra_sets = []
                for k, v in sorted(env.items()):
                    if (str(k).startswith("VICTORY_") and str(v) != ""
                            and k not in skip):
                        extra_sets += ["--set", f"{k}={v}"]
                # 帧生成三键必须显式 --set。play 的 prepare() 会清空
                # 父进程 env（除 KEPT），FSR_FRAMEGEN 又不在 play.rs 的 SETTINGS
                # 常量里，只靠 env 传不进去；F1 里的历史 0 还会在 args 之后
                # 后写覆盖，所以 write_f1_settings(purge=True) 与这里必须成对。
                fg_final = core.frame_gen_env(str(fg_mode_pre),
                                              int(gcfg.get("framegen") or 0))
                for k in ("VICTORY_MENU_FG_TYPE", "VICTORY_MENU_FRAMEGEN",
                          "VICTORY_FSR_FRAMEGEN", "VICTORY_FRAMEGEN",
                          "VICTORY_FRAMEGEN_X"):
                    extra_sets += ["--set", f"{k}={fg_final[k]}"]
                dlss_now = str(gcfg.get("dlss") or "off").strip().lower()
                if rtx_compat and dlss_now not in ("", "off", "0", "none"):
                    extra_sets += ["--set", f"VICTORY_DLSS=1", "--set",
                                   f"VICTORY_DLSS_MODE={dlss_now}"]
                # Win10 的游戏进程里 WinVerifyTrust 对 NVIDIA 官方签名
                # 的 sl.interposer.dll 返回 0x8，导致 DLSS/FSR 全关。只对已知
                # NVIDIA SHA-256 放行，不打开“任意 DLL 都行”的口子。
                try:
                    sl_dll = self._nvidia_sdk_dir() / "sl.interposer.dll"
                    if core.streamline_known_ok(sl_dll):
                        extra_sets += ["--set", "VICTORY_SL_UNSIGNED_OK=1"]
                        self.log("Streamline 签名白名单：sl.interposer.dll 命中 NVIDIA "
                                 "官方 SHA-256，允许在 Win10 的签名误判下继续加载。", "warn")
                except Exception as exc:
                    LOG.write("WARN", f"Streamline 签名白名单检查失败：{exc}")
                extra_sets += ["--set", "VICTORY_FPS_LINE=0"]
                args = ([str(launch_layer), "play", str(launch_game)]
                        + play_args[1:] + extra_sets)
                self.log("RTX 调优版启动模式：victory.exe play（不走 run/--execute）；"
                         "D3D12 请求 1.614，FPS 线强制关闭。", "dim")
            else:
                args = [str(launch_layer), "run", str(launch_game), "--console", console]
                unimpl = snap.get("unimpl")
                if unimpl not in ("trap", "zero"):
                    unimpl = "trap"  # 旧配置里的 ignore/stub 不再被 fox 接受
                if attempt and getattr(self, "_break_retry", False):
                    # 0x80000003 是移植层 assert/Breakpad：先把未实现接口改成 zero，
                    # 让缺失的 XUser/存档接口直接返回 0 继续跑，不再触发断点。
                    unimpl = "zero"
                    self.log("上次是 0x80000003 断点：改用 --unimplemented zero 重试。", "warn")
                elif attempt >= 2:
                    # 第二次重试：连未实现接口策略一起切换（trap 更像报错退出，zero 更像跳过继续）。
                    unimpl = "zero" if unimpl == "trap" else "trap"
                    self.log(f"第 {attempt} 次重试：改用 --unimplemented {unimpl}。", "warn")
                if unimpl != "trap":
                    args += ["--unimplemented", unimpl]
                args.append("--execute")
            if safe_mode:
                for k in list(core.DLSS_ENV_KEYS) + ["VICTORY_FSR_4K",
                                                     "VICTORY_FIDELITYFX_DIR",
                                                     "VICTORY_RELAY"]:
                    env.pop(k, None)
                env["VICTORY_LOG"] = "info"

            flags = 0x08000000 if os.name == "nt" else 0   # 不弹黑框
            if getattr(self, "_closing", False):
                self.log("窗口已关闭，取消本次 Popen；没有启动游戏。", "warn")
                return
            self.log("启动：" + " ".join(args), "accent")
            try:
                gname = Path(game.exe).name.lower()
                layer_name = Path(str(exe)).name.lower()
                self._game_preexisting = {pid for pid, _pp, name in self._proc_entries()
                                          if name in (gname, "victory.exe", layer_name)}
            except Exception:
                self._game_preexisting = set()

            # 关键修复：以前把 victory 的 stdout/stderr 全丢进 DEVNULL，
            # 游戏里的断点、XUser 空指针、D3D12 设备丢失全都没落盘，用户只能
            # 看到“退出码 2147483651”。现在每次启动单独存一份完整移植层日志。
            run_log = self.root_dir / "logs" / (
                ("leonida_" if engine == ENGINE_LEONIDA else "victory_")
                + time.strftime("%Y%m%d_%H%M%S")
                + f"_{int(time.time() * 1000) % 1000:03d}.log")
            self._last_run_log = run_log
            log_fh = None
            try:
                run_log.parent.mkdir(parents=True, exist_ok=True)
                log_fh = open(run_log, "wb", buffering=0)
            except Exception:
                LOG.write("WARN", "无法创建移植层日志：" + traceback.format_exc())

            try:
                proc = subprocess.Popen(
                    args, cwd=str(launch_bin), env=env, creationflags=flags,
                    # stdin 必须接管：否则猛按键盘/某些机器的控制台会等输入，
                    # 进程看起来“启动了但永远不出窗口”。
                    stdin=subprocess.DEVNULL,
                    stdout=log_fh if log_fh else subprocess.DEVNULL,
                    stderr=subprocess.STDOUT if log_fh else subprocess.DEVNULL)
            finally:
                if log_fh:
                    log_fh.close()   # 子进程已继承句柄，父进程这端可以关
            try:
                self._last_launch_game = game
                self._launch_started_at = time.time()
            except Exception:
                pass
            self._fg_probe_retry = 0
            self._launch_wrapper_pid = proc.pid
            self._launch_pid = proc.pid
            self._launch_tree_pids = {int(proc.pid)}
            self._launch_gen = int(getattr(self, "_launch_gen", 0)) + 1
            self._launch_attempt = attempt
            self._window_seen = False
            self._window_boosted = set()
            self._lsfg_hotkey_sent = False
            self._afmf_noted = False
            try:
                launch_manifest(
                    self.root_dir / "logs" / "last_launch.json", self.root_dir, game, exe,
                    args, env, console, relay,
                    extra={"attempt": attempt, "pid": proc.pid, "run_log": str(run_log),
                           "launch_dir": str(game_launch_dir),
                           "engine": engine,
                           "layer_exe": Path(str(exe)).name,
                           "original_game_dir": str(getattr(game, "dir", "") or ""),
                           "session": str(self._active_prompt_session or ""),
                           "session_key": (Path(self._active_prompt_session).name
                                           if getattr(self, "_active_prompt_session", None) else ""),
                           "fg_mode": getattr(self, "_fg_launch_mode", ""),
                           "fg_multiplier": getattr(self, "_fg_launch_multiplier", 0),
                           "fg_source": getattr(self, "_fg_launch_source", ""),
                           "fg_fallback": bool(getattr(self, "_fg_fallback_attempted", False)),
                           "fullscreen": bool(getattr(self, "_launch_fullscreen", True)),
                           "nvidia_relay": env.get("VICTORY_RELAY"),
                           "nvidia_stable_retry": bool(
                               getattr(self, "_nvidia_stable_retry", False)),
                           "dlssg_sm86_disabled_once": bool(
                               getattr(self, "_nvidia_disable_sm86_once", False)),
                           "external_fg": getattr(self, "_external_fg_active", "off"),
                           "external_fg_multiplier": getattr(
                               self, "_external_fg_multiplier", 2),
                           "xfg_note": ext_fps_note})
            except Exception:
                LOG.write("WARN", "写 last_launch.json 失败：" + traceback.format_exc())
            self.log(f"移植层已启动，PID={proc.pid}。完整日志：{run_log}", "ok")
            self._count_launch()

            def finish_launch():
                if getattr(self, "_closing", False):
                    return
                # 游戏进程已拉起：启动器窗口不再抢焦点。
                self._set_game_active(True, proc.pid)
                self._watch_process(proc, game)
                self._schedule_no_window_note(proc, attempt)
                # 30 秒后读真实帧生成状态；窗口没出来时 _probe 自己会顺延。
                try:
                    gen = int(getattr(self, "_launch_gen", 0))
                    self.after(30000, lambda g=gen: self._probe_fg_runtime(g))
                except Exception:
                    LOG.write("WARN", "安排帧生成探针失败：" + traceback.format_exc())

            self.ui(finish_launch)
        except Exception:
            self.ui(lambda: (not getattr(self, "_closing", False)) and self._set_game_active(False))
            LOG.write("ERR", traceback.format_exc())
            self._launch_msg("showerror", "启动失败", traceback.format_exc(limit=3))

    # 启动前：着色器缓存确认

    def _cache_layer(self):
        """fox 用缓存根；其它分支各自一层，和实际启动 env 保持一致。"""
        layer = str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
        return None if layer == "fox" else layer

    def _shader_cache_root(self, force: bool = False):
        """着色器缓存可能在用户数据目录，也可能在游戏目录；选实际有文件的那个。"""
        layer = self._cache_layer()
        best_root, best = self.root_dir, core.shader_cache_state(
            self.root_dir, force=force, layer=layer)
        for r in (getattr(self, "data_root", None), self.root_dir):
            if not r:
                continue
            try:
                st = core.shader_cache_state(Path(r), force=force, layer=layer)
            except Exception:
                continue
            if int(st.get("files") or 0) > int(best.get("files") or 0):
                best_root, best = Path(r), st
        return best_root, best

    def _quarantine_unbounded_cache(self, why: str = "", force: bool = False) -> bool:
        """旧版预热没带 VICTORY_VIEW_LIMIT，缓存里的 shader 不会夹 view index。

        这类缓存在 1,000,000 槽上限的主机上会在 victory-image.dll 里
        0x80000003。不能继续用，先整体移到 cache\\shaders_unbounded_ 备份，
        让新的预热按主机上限重新翻译；不删除用户文件。

        0xC0000005 / victory-image 崩溃时传 force=True，
        即使无法确认 view_limit 也先隔离旧缓存，避免 1.8.3 旧缓存继续被加载。
        """
        try:
            # 只做轻量探针：旧实现为了判断“要不要隔离”会 stat 整棵 shader 树，
            # 在 F 盘/机械盘上 UI 线程直接卡 2.3 秒（ui_stall 日志已抓到）。
            layer = self._cache_layer()
            _root, st = self.root_dir, None
            for r in (getattr(self, "data_root", None), self.root_dir):
                if not r:
                    continue
                probe = core.probe_shader_cache(Path(r), layer=layer)
                if int(probe.get("files") or 0) > 0:
                    _root, st = Path(r), probe
                    break
            if st is None:
                return False
        except Exception:
            return False
        try:
            if int(st.get("files") or 0) <= 0:
                return False
            if not force and int(st.get("view_limit") or 0) > 0:
                return False
            cache = Path(str(st.get("path") or ""))
            shaders = cache / "shaders"
            if not shaders.is_dir():
                return False
            stamp = time.strftime("%Y%m%d_%H%M%S")
            dest = cache / (f"shaders_unbounded_{stamp}" if not force
                            else f"shaders_quarantine_{stamp}")
            shutil.move(str(shaders), str(dest))
            warm = cache / ".warm.json"
            if warm.is_file():
                shutil.move(str(warm), str(cache / f".warm_quarantine_{stamp}.json"))
            self.log("旧着色器缓存已隔离到 "
                     f"{dest.name}；重新预热会重新翻译，避免 0x80000003/0xC0000005。"
                     + (f"（{why}）" if why else ""), "warn")
            try:
                self._refresh_preheat_button(force=True)
            except Exception:
                pass
            return True
        except Exception as e:
            LOG.write("WARN", "隔离旧着色器缓存失败：" + str(e))
            return False

    def _quarantine_image_cache(self, why: str = "",
                                module_path: str = "") -> bool:
        """隔离 victory-image 的映像缓存（移动不删除）。

        旧实现只处理目录名同时含 1080p/1440 的
        1080p-to-1440p-sdr；现场实际的加载路径是
        cache\\nvidia\\images\\upscaler-dlaa\\victory-image-.dll，所以
        每次重试都重新加载同一批 DLL。现在按日志里的真实 module_path
        精确选中父目录；没有路径时清掉 images 下所有含 victory-image
        DLL 的子目录。
        """
        try:
            cache = runtime_cache_root(self.root_dir, self._cache_layer())
            moved = victory_compat.quarantine_image_cache(
                cache, module_path=module_path)
            if moved:
                self.log("victory-image 映像缓存已备份隔离："
                         + "；".join(moved[:6])
                         + (f"（{why}）" if why else ""), "warn")
                return True
            self.log("victory-image 映像缓存没有可隔离的目录"
                     + (f"（{why}）" if why else ""), "dim")
            return False
        except Exception as e:
            LOG.write("WARN", "隔离 victory-image 映像缓存失败：" + str(e))
            return False

    def _preheat_then_launch(self, game, launch_after=True):
        """先预热再启动：优先 victory.exe shaders；压缩 RPF 自动解包后写入缓存。"""
        self._quarantine_unbounded_cache("预热前检查")
        if self._warm_dialog is not None:
            try:
                self._warm_dialog.lift()
            except Exception:
                pass
            return
        self._preheat_launch_after = bool(launch_after)
        cache_root, st = self._shader_cache_root()
        cache_root = Path(cache_root)
        cache_dir = runtime_cache_root(cache_root, self._cache_layer())
        # 见过缓存目录被用户手动删掉、预热还在跑、进度永远 0% 的情况。
        # 预热前必须把目录实际建出来，不然后台进程没有落盘的地方。
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            messagebox.showerror(
                "缓存目录不可写",
                f"预热缓存目录：{cache_dir}\n\n{e}\n\n"
                "请把启动器放到可写目录，或检查磁盘权限。",
                parent=self)
            return
        if not game or not getattr(game, "dir", None):
            messagebox.showerror("没有游戏目录", "预热需要先选中游戏目录。", parent=self)
            return
        if not getattr(game, "ready", False):
            messagebox.showerror(
                "游戏目录不完整",
                f"当前目录：{getattr(game, 'dir', None) or '未选择'}\n\n"
                f"{getattr(game, 'note', '') or '缺游戏 exe 或 .rpf'}\n\n"
                "请重新选择 game_scarlett_master.exe 所在的完整游戏目录。",
                parent=self)
            return
        if not payload_ready():
            self.log("正在准备内置运行库，预热会稍等…", "dim")
            if not wait_payload(30.0):
                messagebox.showwarning("运行库还没准备好",
                                       "内置运行库仍在解压（首次启动较慢），请稍后再点预热。",
                                       parent=self)
                return
        if core.is_drive_root(game.dir):
            messagebox.showerror(
                "游戏目录是盘符根",
                f"当前是 {game.dir}，不是 GTA6 的游戏文件夹。\n\n"
                "victory 会去扫描整个分区，进度会一直不动。请选到 "
                "game_scarlett_master.exe 所在的那一层。",
                parent=self)
            return
        exe = core.find_victory_exe(self.root_dir, getattr(game, "dir", None))
        self._preheat_root = cache_root
        self._preheat_exe = exe
        dlg = tk.Toplevel(self)
        dlg.overrideredirect(True)
        dlg.configure(bg="#2c3445")
        wdt, hgt = 600, 300
        self._center_popup(dlg, wdt, hgt)
        try:
            dlg.transient(self)
            dlg.attributes("-topmost", True)
            dlg.grab_set()
        except Exception:
            pass
        self._warm_dialog = dlg
        self._warm_cont = None
        self._preheat_game = game
        self._preheat_cancel = threading.Event()

        inner = tk.Frame(dlg, bg=BG2)
        inner.pack(fill="both", expand=True, padx=2, pady=2)
        head = tk.Frame(inner, bg=BG2)
        head.pack(fill="x", padx=22, pady=(16, 4))
        tk.Label(head, text=("先预热再启动" if launch_after else "着色器预热"),
                 bg=BG2, fg=TXT, font=font(15, True)).pack(side="left")
        badge = tk.Label(head, text=(f"{st['files']:,} 个已缓存" if st.get("fresh")
                                     else f"{st['files']:,} 个，缓存不完整"),
                         bg=("#12301f" if st.get("fresh") else "#3a2210"),
                         fg=(GREEN if st.get("fresh") else GOLD), font=font(9), padx=10, pady=3)
        badge.pack(side="left", padx=10)
        close = tk.Label(head, text="×", bg=BG2, fg=TXT3, font=font(12), padx=8, cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self._preheat_abort())
        body = tk.Frame(inner, bg=BG2)
        body.pack(fill="both", expand=True, padx=22, pady=(8, 0))
        self._preheat_stage = tk.Label(
            body, text=(f"游戏目录：{game.dir}\n"
                        "原生预热：优先 shaders 写入缓存；压缩 shaders.rpf 自动解包。\n"
                        "按 CPU 核心数的一半并发；解包/翻译大包可能较久，可手动取消。\n" +
                        ("预热完整通过后才会自动启动游戏。" if launch_after
                         else "预热完整通过后关闭此窗口，不会启动游戏。")),
            bg=BG2, fg=(TXT2 if exe else RED), font=font(9),
            justify="left", anchor="w", wraplength=540)
        self._preheat_stage.pack(fill="x")
        pw = tk.Frame(body, bg=LINE, padx=1, pady=1)
        pw.pack(fill="x", pady=(16, 0))
        pin = tk.Frame(pw, bg=BG3)
        pin.pack(fill="x")
        self._preheat_pb = ttk.Progressbar(pin, style="Warm.Horizontal.TProgressbar", maximum=100)
        self._preheat_pb.pack(fill="x")
        row = tk.Frame(body, bg=BG2)
        row.pack(fill="x", pady=(6, 0))
        self._preheat_pct = tk.Label(row, text="0%", bg=BG2, fg=TXT3, font=font(9, True))
        self._preheat_pct.pack(side="right")
        self._preheat_detail = tk.Label(row, text="", bg=BG2, fg=TXT3, font=font(8), anchor="w")
        self._preheat_detail.pack(side="left", fill="x", expand=True)
        bottom = tk.Frame(inner, bg=BG2)
        bottom.pack(fill="x", side="bottom", padx=22, pady=(10, 16))
        self._preheat_retry = RButton(bottom, "重试预热", lambda: self._preheat_retry_run(),
                                     width=130, height=38, style="primary", f=font(10, True))
        RButton(bottom, "取消", self._preheat_abort, width=90, height=38,
                style="ghost", f=font(10)).pack(side="right")
        dlg.protocol("WM_DELETE_WINDOW", self._preheat_abort)
        # 窗口可能在这条 after 执行前就被“取消”销毁（.!toplevel4 的
        # bad window path name 就是这么来的）；先判存在，再记下 id 以便注销。
        def _focus_warm():
            self._warm_focus_after = None
            try:
                if dlg.winfo_exists():
                    dlg.lift()
                    dlg.focus_force()
            except Exception:
                pass
        self._warm_focus_after = self.after(60, _focus_warm)
        # 把"预热前 / 预热后 / 本次扫描"三个说法分开记下来。
        # 现场困惑就是 23,301（预热前磁盘）被当成"预热 25,667 却只有 23,000"。
        try:
            self._preheat_before_files = int(st.get("files") or 0)
        except Exception:
            self._preheat_before_files = 0
        self.log(f"{'先预热再启动' if launch_after else '着色器预热'}：已有缓存 "
                 f"{st['files']:,} 个 / {human_size(st['bytes'])}；原生翻译器 {exe or '没找到'}。", "dim")
        if not exe:
            try:
                self._preheat_pb.stop()
            except Exception:
                pass
            self._preheat_pct.configure(text="—", fg=RED)
            self._preheat_stage.configure(fg=RED, text="没找到 bin\\victory.exe，无法原生预热；不会启动游戏。")
            self._preheat_retry.pack(side="left")
            return
        self._preheat_run()

    def _preheat_run(self):
        st = getattr(self, "_preheat_stage", None)
        if st is None:
            return
        self._preheat_retry.pack_forget()
        self._preheat_pb["value"] = 0
        try:
            self._preheat_pb.configure(mode="indeterminate")
            self._preheat_pb.start(12)
        except Exception:
            pass
        self._preheat_pct.configure(text="扫描中", fg=TXT)
        self._preheat_stage.configure(fg=TXT2, text="原生预热中：正在扫描并翻译全部着色器…")
        cancel = getattr(self, "_preheat_cancel", None) or threading.Event()
        self._preheat_cancel = cancel

        def prog(done, total, name):
            cancel_evt = getattr(self, "_preheat_cancel", None)
            if self._warm_dialog is None or (cancel_evt is not None and cancel_evt.is_set()):
                return
            if not total or total <= 0:
                # 移植层运行中不报总数：保持不确定进度条，只显示真实写入数量，
                # 不再假装 0/26000 的百分比。
                def paint_unknown():
                    try:
                        if self._warm_dialog is None:
                            return
                        if str(self._preheat_pb.cget("mode")) != "indeterminate":
                            self._preheat_pb.configure(mode="indeterminate")
                            self._preheat_pb.start(12)
                        self._preheat_pct.configure(text=f"{done:,} 个" if done else "扫描中", fg=TXT)
                        self._preheat_detail.configure(text=f"{name[:80]}")
                    except Exception:
                        pass
                self.ui(paint_unknown)
                return
            try:
                self._preheat_pb.stop()
                self._preheat_pb.configure(mode="determinate")
            except Exception:
                pass
            pct = min(99.0, done / total * 100)

            def paint_known():
                try:
                    if self._warm_dialog is None:
                        return
                    self._preheat_pb.configure(value=pct)
                    self._preheat_pct.configure(text=f"{pct:.1f}%", fg=TXT)
                    self._preheat_detail.configure(
                        text=f"{done:,} / {total:,} 个着色器  {name[:40]}")
                except Exception:
                    pass
            self.ui(paint_known)

        def work():
            game = getattr(self, "_preheat_game", None)
            g = normalize_graphics(self.cfg.get("graphics"))
            extra = {}
            if g.get("pipeline_book"):
                extra["VICTORY_PIPELINE_BOOK"] = "1"
            root_dir = getattr(self, "_preheat_root", self.root_dir)
            game_dir = getattr(game, "dir", None)
            exe_path = getattr(self, "_preheat_exe", None)
            res = core.warm_cache(
                root_dir, progress=prog, cancel=cancel,
                game_dir=game_dir, exe_path=exe_path,
                extra_env=extra, layer=self._cache_layer())
            # 管线预热（warm）整段移除。
            # 官方 preload 的第二步要按标题历史上创建过的每一条 PSO 现编，
            # 实测 1,000 / 83,556 条就走了 161 秒且没有稳定下来迹象；用户明确要求
            # 不要编译管线。现在只做 translate（shaders），把着色器写进缓存。
            return res

        def done(res):
            if cancel.is_set() or self._warm_dialog is None:
                return
            if not res or not res.get("verified"):
                n = (res or {}).get("failed", 0)
                try:
                    self._preheat_pb.stop()
                    self._preheat_pb.configure(mode="determinate")
                except Exception:
                    pass
                msg = (res or {}).get("error") or f"预热未完成（失败 {n} 个），不会启动游戏。可以点重试。"
                tail = (res or {}).get("log_tail") or []
                cmd = (res or {}).get("cmdline") or ""
                rpf = (res or {}).get("shaders_rpf") or ""
                src = (res or {}).get("source") or {}
                if cmd:
                    msg += f"\n\n实际命令：{cmd}"
                if rpf:
                    msg += f"\nshaders.rpf：{rpf}"
                if isinstance(src, dict) and src:
                    msg += (f"\n源预检：{src.get('header','?')}，"
                            f"顶层 DXBC {int(src.get('raw_dxbc',0) or 0):,}，"
                            f"SGD5 记录 {int(src.get('sgd5_records',0) or 0):,}，"
                            f"解包 {int(src.get('sgd5_unpacked',0) or 0):,}，"
                            f"zlib 候选 {int(src.get('zlib_candidates',0) or 0):,}，"
                            f"有效流 {int(src.get('zlib_streams', src.get('zlib_blocks',0)) or 0):,}，"
                            f"解出容器 {int(src.get('containers',0) or 0):,}")
                    if src.get("data_start"):
                        msg += (f"\n数据区：{int(src.get('data_start',0)):,}"
                                f"（TOC {int(src.get('toc_end',0) or 0):,} 字节）")
                exp = int((res or {}).get("expected_containers", 0) or 0)
                need = int((res or {}).get("min_required", 0) or 0)
                if exp or need:
                    msg += f"\n预热门槛：源 {exp:,} 个容器，至少写入 {need:,} 个。"
                if tail:
                    msg += "\n\n最后输出：\n" + "\n".join(str(x) for x in tail[-8:])
                diag = (res or {}).get("diagnostics")
                if diag:
                    msg += f"\n\n诊断文件：{diag}"
                self._preheat_stage.configure(fg=RED, text=msg)
                self._preheat_pct.configure(text="—", fg=RED)
                self._preheat_retry.pack(side="left")
                self.log("原生预热未通过：" + str(msg), "err")
                return
            total = int(res.get("native_total") or res.get("files") or 0)
            translated = int(res.get("translated") or res.get("files") or 0)
            unsupported = int(res.get("unsupported") or 0)
            ps = preheat_status(int(res.get("files") or 0), total,
                                unsupported, True, int(res.get("min_required") or 0))
            try:
                self._preheat_pb.stop()
                self._preheat_pb.configure(mode="determinate")
            except Exception:
                pass
            self._preheat_pb["value"] = 100
            self._preheat_pct.configure(text="100%", fg=GREEN)
            extra = (f"；{unsupported:,} 个当前翻译器不支持，游戏内也无法预热"
                     if unsupported else "")
            before = int(getattr(self, "_preheat_before_files", 0) or 0)
            after = int(res["files"] or 0)
            grew = max(0, after - before)
            self._preheat_stage.configure(
                fg=GREEN, text=f"原生预热完成：扫描 {total:,} 个着色器，"
                               f"{translated:,} 个已编译进缓存{extra}。"
                               + ("正在启动游戏…" if getattr(self, "_preheat_launch_after", True)
                                  else "预热完成，可以关闭窗口。"))
            self._preheat_detail.configure(
                text=ps.get("text", "") + f"，{human_size(res['bytes'])}，耗时 {res['sec']}s")
            self.log(f"原生预热通过：扫描 {total:,}，编译 {translated:,}，"
                     f"不支持 {unsupported:,}；缓存 {before:,} → {after:,}"
                     f"（本次新增 {grew:,} 个，其余命中已有缓存）。", "ok")
            self._preheat_launch_after_id = self.after(900, self._preheat_launch)

        threading.Thread(target=lambda: self._warm_job(done, work), daemon=True).start()

    def _preheat_retry_run(self):
        self._preheat_run()

    def _preheat_empty_launch(self):
        """兼容旧调用：空缓存也走原生预热，不再直接启动。"""
        self._preheat_run()

    def _preheat_launch(self):
        self._preheat_launch_after_id = None
        # 用户在这 900ms 里点了取消：窗口已经销毁，不能再把游戏拉起来。
        if getattr(self, "_warm_dialog", None) is None:
            return
        game = getattr(self, "_preheat_game", None)
        dlg = self._warm_dialog
        self._warm_dialog = None
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    try:
                        dlg.grab_release()
                    except Exception:
                        pass
                    dlg.destroy()
            except Exception:
                pass
        # 预热一旦真实通过，启动按钮旁的“着色器预热”立即消失。
        # 不能等 60 秒后台探测；否则用户会以为还要再点一次。
        self._hide_preheat_button()
        if game:
            if getattr(self, "_preheat_launch_after", True):
                if self._preload_enabled():
                    self._run_preload_stage(game)
                else:
                    self._launch_now(game)
            else:
                self._refresh_preheat_button(force=True)
                self.log("着色器预热完成，没有启动游戏。", "ok")

    def _hide_preheat_button(self):
        btn = getattr(self, "btn_preheat", None)
        if btn is None:
            return
        try:
            btn.pack_forget()
        except Exception:
            pass

    def _preload_enabled(self) -> bool:
        if str(self.cfg.get("layer") or NVIDIA_LAYER_ID) != NVIDIA_LAYER_ID:
            return False
        try:
            return bool(normalize_rtx_tune(self.cfg.get("rtx_tune")).get("preload"))
        except Exception:
            return False

    def _run_preload_stage(self, game):
        """独立预载阶段：victory.exe preload 子进程 + 可取消进度窗。

        的实际原因修复：旧版把 --preload 交给 play，引擎在内部预载，
        启动器没有进度、窗口二十分钟不出来。现在预载是独立阶段，输出被接管。
        """
        if getattr(self, "_preload_dialog", None) is not None:
            try:
                self._preload_dialog.lift()
            except Exception:
                pass
            return
        exe = core.find_victory_exe(self.root_dir, getattr(game, "dir", None))
        if not exe:
            self.log("没找到 victory.exe，跳过预载，直接启动。", "warn")
            self._launch_now(game)
            return
        layer = str(self.cfg.get("layer") or NVIDIA_LAYER_ID)
        try:
            cache_root, _ = self._shader_cache_root()
            cache_dir = runtime_cache_root(cache_root, self._cache_layer())
        except Exception:
            cache_dir = None
        dlg = tk.Toplevel(self)
        dlg.overrideredirect(True)
        dlg.configure(bg="#2c3445")
        self._center_popup(dlg, 660, 360)
        try:
            dlg.transient(self)
            dlg.attributes("-topmost", True)
        except Exception:
            pass
        self._preload_dialog = dlg
        self._preload_game = game
        self._preload_cancel_evt = threading.Event()
        self._preload_t0 = time.time()
        self._preload_state = core.new_preload_state()
        self._preload_exe = exe
        self._preload_layer = layer
        self._preload_cache_dir = cache_dir

        inner = tk.Frame(dlg, bg=BG2)
        inner.pack(fill="both", expand=True, padx=2, pady=2)
        head = tk.Frame(inner, bg=BG2)
        head.pack(fill="x", padx=22, pady=(16, 4))
        tk.Label(head, text="正在预载着色器（RTX 调优版）", bg=BG2, fg=TXT,
                 font=font(15, True)).pack(side="left")
        self._preload_badge = tk.Label(head, text="准备中", bg="#3a2210", fg=GOLD,
                                       font=font(9), padx=10, pady=3)
        self._preload_badge.pack(side="left", padx=10)
        close = tk.Label(head, text="×", bg=BG2, fg=TXT3, font=font(12),
                         padx=8, cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self._preload_abort())

        body = tk.Frame(inner, bg=BG2)
        body.pack(fill="both", expand=True, padx=22, pady=(8, 0))
        self._preload_stage_lbl = tk.Label(
            body, text=("翻译着色器 → 写入着色器缓存\n"
                        "只跑 engine 的 shaders 阶段，不编译管线；已写入的缓存会保留，可以取消。"),
            bg=BG2, fg=TXT2, font=font(9), justify="left", anchor="w",
            wraplength=600)
        self._preload_stage_lbl.pack(fill="x")

        pw = tk.Frame(body, bg=LINE, padx=1, pady=1)
        pw.pack(fill="x", pady=(16, 0))
        pin = tk.Frame(pw, bg=BG3)
        pin.pack(fill="x")
        self._preload_pb = ttk.Progressbar(
            pin, style="Warm.Horizontal.TProgressbar", maximum=100)
        self._preload_pb.pack(fill="x")

        row = tk.Frame(body, bg=BG2)
        row.pack(fill="x", pady=(6, 0))
        self._preload_pct = tk.Label(row, text="0%", bg=BG2, fg=TXT3,
                                     font=font(9, True))
        self._preload_pct.pack(side="right")
        self._preload_detail = tk.Label(row, text="等待引擎输出…", bg=BG2, fg=TXT3,
                                        font=font(8), anchor="w")
        self._preload_detail.pack(side="left", fill="x", expand=True)
        self._preload_elapsed = tk.Label(body, text="已耗时 0 秒 · 并发 0",
                                         bg=BG2, fg=TXT3, font=mono(8), anchor="w")
        self._preload_elapsed.pack(fill="x", pady=(6, 0))
        self._preload_cache_lbl = tk.Label(
            body, text=f"缓存：{cache_dir or '默认缓存目录'}", bg=BG2, fg=TXT3,
            font=mono(8), anchor="w", wraplength=600)
        self._preload_cache_lbl.pack(fill="x", pady=(2, 0))

        bottom = tk.Frame(inner, bg=BG2)
        bottom.pack(fill="x", side="bottom", padx=22, pady=(10, 16))
        self._preload_retry_btn = RButton(bottom, "重试预载",
                                          self._preload_run, width=120, height=38,
                                          style="primary", f=font(10, True))
        self._preload_cancel_btn = RButton(bottom, "取消", self._preload_abort,
                                           width=90, height=38, style="ghost",
                                           f=font(10))
        self._preload_cancel_btn.pack(side="right")
        dlg.protocol("WM_DELETE_WINDOW", self._preload_abort)
        self.after(80, lambda: (dlg.lift(), dlg.focus_force()))
        self.log(f"预载阶段：{exe}；缓存 {cache_dir or '默认'}；并发 "
                 f"{self._preload_jobs()}。", "dim")
        self._preload_run()

    def _preload_jobs(self) -> int:
        try:
            jobs = int(self.cfg.get("preload_jobs") or 0)
        except Exception:
            jobs = 0
        if jobs > 0:
            return max(1, min(32, jobs))
        cpu = int(os.cpu_count() or 4)
        return max(2, min(8, cpu * 2 // 3))

    def _preload_paint(self, st: dict):
        dlg = getattr(self, "_preload_dialog", None)
        if dlg is None:
            return
        try:
            if not dlg.winfo_exists():
                return
        except Exception:
            return
        stage = str((st or {}).get("stage_label") or "准备中")
        done = int((st or {}).get("done") or 0)
        total = int((st or {}).get("total") or 0)
        self._preload_badge.configure(text=stage)
        if total > 0:
            pct = max(0.0, min(100.0, float((st or {}).get("overall") or 0) * 100))
            try:
                self._preload_pb.stop()
                self._preload_pb.configure(mode="determinate")
            except Exception:
                pass
            self._preload_pb["value"] = pct
            self._preload_pct.configure(text=f"{pct:.1f}%", fg=TXT)
            self._preload_detail.configure(text=f"{done:,} / {total:,}  {stage}")
        else:
            try:
                if str(self._preload_pb.cget("mode")) != "indeterminate":
                    self._preload_pb.configure(mode="indeterminate")
                    self._preload_pb.start(12)
            except Exception:
                pass
            self._preload_pct.configure(text=f"{done:,} 个" if done else "扫描中", fg=TXT)
            self._preload_detail.configure(text=f"{stage} · {done:,} 个已处理")
        msg = str((st or {}).get("msg") or "")
        if msg:
            self._preload_stage_lbl.configure(text=msg[:600])

    def _preload_tick(self):
        dlg = getattr(self, "_preload_dialog", None)
        if dlg is None:
            return
        try:
            if not dlg.winfo_exists():
                return
        except Exception:
            return
        try:
            self._preload_elapsed.configure(
                text=f"已耗时 {int(time.time() - self._preload_t0)} 秒 · 并发 {self._preload_jobs()}")
        except Exception:
            pass
        self.after(500, self._preload_tick)

    def _preload_run(self):
        dlg = getattr(self, "_preload_dialog", None)
        if dlg is None:
            return
        self._preload_retry_btn.pack_forget()
        try:
            self._preload_pb.stop()
            self._preload_pb.configure(mode="indeterminate")
            self._preload_pb.start(12)
        except Exception:
            pass
        self._preload_pct.configure(text="扫描中", fg=TXT)
        self._preload_detail.configure(text="启动引擎预载进程…")
        self._preload_cancel_btn.set_enabled(True)
        self._preload_cancel_evt = threading.Event()
        cancel = self._preload_cancel_evt
        game = getattr(self, "_preload_game", None)
        exe = getattr(self, "_preload_exe", None)
        layer = getattr(self, "_preload_layer", "fox")
        cache_dir = getattr(self, "_preload_cache_dir", None)
        self.after(500, self._preload_tick)

        def progress(st):
            self.ui(lambda: self._preload_paint(st))

        def work():
            return core.run_preload(
                self.root_dir, getattr(game, "dir", None), exe_path=exe,
                cache_root=cache_dir, progress=progress, cancel=cancel,
                jobs=self._preload_jobs(), layer=layer)

        def done(res):
            if cancel.is_set():
                # 预载取消不能把用户卡在“游戏没启动”的死路；
                # 已写入的缓存保留，直接走正常启动（原生预热已经完成）。
                self._preload_close()
                self.log("预载已取消；已写入缓存保留，继续启动游戏。", "warn")
                self.after(150, lambda: self._launch_now(game))
                return
            if not res or not res.get("verified"):
                probe = (res or {}).get("probe") or {}
                if probe and not probe.get("supported"):
                    # 1.4.3 的某些分支没有独立 preload；这不是失败，不能弹
                    # “重试/取消”死路。原生预热已通过，直接启动。
                    self._preload_close()
                    self.log("当前引擎不支持独立 preload，已自动回退到直接启动；"
                             "原生预热结果仍然有效。", "warn")
                    self.after(150, lambda: self._launch_now(game))
                    return
                try:
                    self._preload_pb.stop()
                    self._preload_pb.configure(mode="determinate")
                except Exception:
                    pass
                msg = (res or {}).get("error") or "预载未完成"
                tail = (res or {}).get("log_tail") or []
                if tail:
                    msg += "\n\n最后输出：\n" + "\n".join(str(x) for x in tail[-8:])
                self._preload_stage_lbl.configure(fg=RED, text=msg[:1200])
                self._preload_pct.configure(text="—", fg=RED)
                self._preload_retry_btn.pack(side="left")
                self.log("预载未通过：" + msg, "err")
                return
            try:
                self._preload_pb.stop()
                self._preload_pb.configure(mode="determinate")
            except Exception:
                pass
            self._preload_pb["value"] = 100
            self._preload_pct.configure(text="100%", fg=GREEN)
            self._preload_stage_lbl.configure(
                fg=GREEN,
                text=f"预载完成：{int(res.get('files') or 0):,} 个缓存文件 / "
                     f"{human_size(int(res.get('bytes') or 0))}，"
                     f"耗时 {res.get('sec')}s。正在启动游戏…")
            self.log(f"预载通过：退出码 0，缓存 {int(res.get('files') or 0):,} 个，"
                     f"{human_size(int(res.get('bytes') or 0))}，{res.get('sec')}s。", "ok")
            self.after(700, lambda: (self._preload_close(),
                                     self._launch_now(game)))

        threading.Thread(target=lambda: self._warm_job(done, work), daemon=True).start()

    def _preload_close(self):
        dlg = getattr(self, "_preload_dialog", None)
        self._preload_dialog = None
        try:
            if dlg is not None and dlg.winfo_exists():
                dlg.destroy()
        except Exception:
            pass

    def _preload_abort(self):
        try:
            self._preload_cancel_evt.set()
        except Exception:
            pass
        try:
            self._preload_cancel_btn.set_enabled(False)
            self._preload_stage_lbl.configure(text="正在取消预载并结束本次进程树…")
            self._preload_pct.configure(text="取消中", fg=GOLD)
        except Exception:
            pass
        self.log("正在取消预载…", "warn")


    def _preheat_abort(self):
        try:
            self._preheat_cancel.set()
        except Exception:
            pass
        try:
            self._preheat_pb.stop()
        except Exception:
            pass
        # 取消掉所有还挂在队列里的窗口操作：聚焦、进度动画、900ms 自动启动。
        for attr in ("_warm_focus_after", "_preheat_launch_after_id"):
            aid = getattr(self, attr, None)
            if aid:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        dlg = getattr(self, "_warm_dialog", None)
        self._warm_dialog = None
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    try:
                        dlg.grab_release()
                    except Exception:
                        pass
                    dlg.destroy()
            except Exception:
                pass
        self.log("已取消预热，游戏没有启动。", "warn")

    def _warm_gate(self, cont):
        """兼容旧调用：先确认缓存，缓存不完整时由 cont 走原生预热。"""
        self.log("先预热再启动：正在确认着色器缓存（不会直接跳过）。", "dim")
        cont()
        return
        if self.cfg.get("warm_skip"):
            self.log("已勾选“不再提醒”，跳过着色器缓存确认，直接启动。", "dim")
            cont()
            return

        self._warm_cache_root, st = self._shader_cache_root()
        dlg = tk.Toplevel(self)
        dlg.overrideredirect(True)
        dlg.configure(bg="#2c3445")
        wdt, hgt = 640, 302
        self._center_popup(dlg, wdt, hgt)
        dlg.transient(self)
        try:
            dlg.attributes("-topmost", True)
        except Exception:
            pass
        try:
            dlg.grab_set()
        except Exception:
            pass
        self._warm_dialog = dlg
        self.after(100, lambda: (dlg.lift(), dlg.focus_force()))

        inner = tk.Frame(dlg, bg=BG2)
        inner.pack(fill="both", expand=True, padx=2, pady=2)

        head = tk.Frame(inner, bg=BG2)
        head.pack(fill="x", padx=22, pady=(18, 4))
        tk.Label(head, text="着色器缓存检查", bg=BG2, fg=TXT, font=font(15, True)).pack(side="left")
        close = tk.Label(head, text="×", bg=BG2, fg=TXT3, font=font(12), padx=8, cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self._warm_cancel())
        close.bind("<Enter>", lambda e: close.configure(fg=RED))
        close.bind("<Leave>", lambda e: close.configure(fg=TXT3))
        badge = tk.Label(head, text="未预热" if not st["fresh"] else "已预热",
                         bg=("#3a2210" if not st["fresh"] else "#12301f"),
                         fg=(GOLD if not st["fresh"] else GREEN), font=font(9), padx=10, pady=3)
        badge.pack(side="right", padx=(0, 6))

        body = tk.Frame(inner, bg=BG2)
        body.pack(fill="both", expand=True, padx=22, pady=(6, 0))
        info = (f"缓存目录：{st['path']}\n"
                f"文件：{st['files']} 个 · {human_size(st['bytes'])}"
                + (f" · 上次预热 {st['warm_at']}" if st["warm_at"] else ""))
        tk.Label(body, text=info, bg=BG2, fg=TXT2, font=mono(8), justify="left",
                 anchor="w", wraplength=560).pack(fill="x")

        warn_text = ("确认：把已有缓存读进内存（只做预读，不在启动器里重新编译；"
                     "进度按真实着色器/管线缓存体积走）。\n"
                     "否：直接进游戏，第一次进世界要吃贴图/着色器，头几分钟可能明显卡顿。"
                     if st["files"] else
                     "现在还没有着色器缓存：第一次进游戏会边玩边编译，"
                     "头几分钟卡是正常的，等它自己编完就好。")
        warn = tk.Label(body, text=warn_text, bg=BG2, fg=(GOLD if not st["fresh"] else TXT3),
                        font=font(10), justify="left", anchor="w", wraplength=560)
        warn.pack(fill="x", pady=(12, 0))

        prog_wrap = tk.Frame(body, bg=LINE, padx=1, pady=1)
        prog_wrap.pack(fill="x", pady=(14, 0))
        prog_in = tk.Frame(prog_wrap, bg=BG3)
        prog_in.pack(fill="x")
        self._warm_pb = ttk.Progressbar(prog_in, style="Warm.Horizontal.TProgressbar", maximum=100)
        self._warm_pb.pack(fill="x", padx=0, pady=0)
        row = tk.Frame(body, bg=BG2)
        row.pack(fill="x", pady=(6, 0))
        self._warm_pct = tk.Label(row, text="0%", bg=BG2, fg=TXT3, font=font(9, True))
        self._warm_pct.pack(side="right")
        self._warm_stage = tk.Label(row, text="还没开始", bg=BG2, fg=TXT3, font=font(8), anchor="w")
        self._warm_stage.pack(side="left", fill="x", expand=True)

        bottom = tk.Frame(inner, bg=BG2)
        bottom.pack(fill="x", side="bottom", padx=22, pady=(10, 18))
        self.var_warm_skip = tk.BooleanVar(value=False)
        chk = tk.Checkbutton(bottom, text="不再提醒", variable=self.var_warm_skip, bg=BG2,
                             fg=TXT3, selectcolor=BG3, activebackground=BG2,
                             activeforeground=TXT, font=font(9), bd=0, highlightthickness=0)
        chk.pack(side="right")
        self._warm_yes = RButton(bottom, "是，加载缓存" if st["files"] else "知道了，先进游戏",
                                 self._warm_confirm, width=160, height=42,
                                 style="primary", f=font(10, True))
        self._warm_yes.pack(side="left")
        self._warm_no = RButton(bottom, "否，直接进入游戏", self._warm_skip_it, width=180,
                                height=42, style="secondary", f=font(10))
        self._warm_no.pack(side="left", padx=10)
        dlg.protocol("WM_DELETE_WINDOW", self._warm_cancel)

        self._warm_cont = cont
        self._warm_state = st
        self.log(f"着色器缓存：{st['files']} 个文件 / {human_size(st['bytes'])}，"
                 + ("已预热过" if st["fresh"] else "还没预热"), "dim")

    def _warm_maybe_remember(self):
        if self.var_warm_skip.get():
            self.cfg["warm_skip"] = True
            save_json(app_dir() / "config.json", self.cfg)
            self.log("已记住：以后启动不再提醒着色器缓存。", "dim")

    def _warm_skip_it(self):
        self._warm_maybe_remember()
        dlg, cont = self._warm_dialog, self._warm_cont
        self._warm_dialog = None
        try:
            dlg.grab_release()
            dlg.destroy()
        except Exception:
            pass
        self.log("选择直接进游戏：头几分钟卡顿属正常。", "warn")
        if cont:
            cont()

    def _warm_confirm(self):
        self._warm_maybe_remember()
        self._warm_yes.set_enabled(False)
        self._warm_no.set_enabled(False)
        st = getattr(self, "_warm_state", {}) or {}
        if not st.get("files"):
            # 空缓存不能“2 秒预热完成”：没有着色器可读，只是空转。
            self._warm_pb["value"] = 0
            self._warm_pct.configure(text="—", fg=TXT3)
            self._warm_stage.configure(
                text="缓存为空：没有可预热的着色器。先完整进一次游戏，让 fox 生成缓存后再预热。")
            self.log("着色器缓存为空，本次不执行预热，直接进入游戏。", "warn")
            self.after(1400, self._warm_finish)
            return
        self._warm_pb["value"] = 0
        self._warm_pct.configure(text="0%", fg=TXT)
        self._warm_stage.configure(text="开始读取缓存…")
        cancel = threading.Event()

        def prog(done, total, name):
            pct = (done / total * 100) if total else 100
            self.ui(lambda: (self._warm_pb.configure(value=pct),
                             self._warm_pct.configure(text=f"{pct:.0f}%"),
                             self._warm_stage.configure(
                                 text=f"{pct:.0f}%  {human_size(done)} / {human_size(total)}  {name[:40]}")))

        def work():
            return core.warm_cache(getattr(self, "_warm_cache_root", self.root_dir),
                                   progress=prog, cancel=cancel,
                                   layer=self._cache_layer())

        def done(res):
            if res and res.get("empty"):
                self._warm_pct.configure(text="—", fg=TXT3)
                self._warm_stage.configure(text="缓存为空，没有完成预热。先搬一次游戏生成缓存。")
                self.log("着色器缓存为空，预热未执行。", "warn")
                self.after(700, self._warm_finish)
                return
            if not res:
                self._warm_stage.configure(text="预热失败（不影响启动）。")
            else:
                self._warm_stage.configure(
                    text=f"完成：{res['files']} 个文件 / {human_size(res['bytes'])}，用时 {res['sec']}s")
                self._warm_pb["value"] = 100
                self._warm_pct.configure(text="100%", fg=GREEN)
            self.log(f"着色器缓存预热完成：{res or '失败'}", "ok" if res else "warn")
            self.after(700, self._warm_finish)

        self.log("开始预热着色器缓存…", "dim")
        threading.Thread(target=lambda: self._warm_job(done, work), daemon=True).start()

    def _warm_job(self, done, work):
        try:
            res = work()
        except Exception:
            LOG.write("ERR", traceback.format_exc())
            res = None
        self.ui(lambda: done(res))

    def _warm_finish(self):
        dlg, cont = self._warm_dialog, self._warm_cont
        self._warm_dialog = None
        try:
            dlg.grab_release()
            dlg.destroy()
        except Exception:
            pass
        if cont:
            cont()

    def _warm_cancel(self):
        dlg, cont = self._warm_dialog, self._warm_cont
        self._warm_dialog = None
        self._warm_cont = None
        try:
            dlg.grab_release()
            dlg.destroy()
        except Exception:
            pass
        self.log("取消了启动。", "warn")

    def _fullscreen_game_window(self, pid, state):
        """把标题的 sgaWindowClass 窗口改成无边框全屏。

        移植层按工作区把 3840×2160 缩成 1834×1032 的带标题栏窗口，
        用户看到的是“窗口化”。这里等窗口可见后去掉 WS_CAPTION /
        WS_THICKFRAME，直接铺满所在显示器；D3D12 交换链会跟着
        WM_SIZE 拉伸，不需要改标题的渲染分辨率。
        """
        if os.name != "nt" or not pid or state.get("fullscreen_done"):
            return
        tries = state.get("fs_tries", 0) + 1
        state["fs_tries"] = tries
        if tries > 45:          # 约 90 秒还没窗口就不再打扰
            state["fullscreen_done"] = True
            return
        try:
            import ctypes
            from ctypes import wintypes

            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", RECT),
                            ("rcWork", RECT), ("dwFlags", ctypes.c_ulong)]

            u = ctypes.windll.user32
            u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
            u.GetWindowRect.restype = wintypes.BOOL
            wins = []
            cb_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def _cb(hwnd, _lp):
                p = wintypes.DWORD()
                u.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
                if p.value != pid or not u.IsWindowVisible(hwnd):
                    return True
                name = ctypes.create_unicode_buffer(128)
                u.GetClassNameW(hwnd, name, 128)
                title = ctypes.create_unicode_buffer(512)
                u.GetWindowTextW(hwnd, title, 512)
                low = title.value.lower()
                # 启动器自己的 Tk 窗口/弹幕浮层不能当成游戏窗口。
                if name.value.lower().startswith("tk") or low.startswith("victory") \
                        or "弹幕" in low or "overlay" in low:
                    return True
                rc = RECT()
                if not u.GetWindowRect(hwnd, ctypes.byref(rc)):
                    return True
                area = max(0, rc.right - rc.left) * max(0, rc.bottom - rc.top)
                # sga 优先；NVIDIA 分支的窗口类名不保证是 sga，按面积保底。
                priority = 1 if name.value.lower().startswith("sga") else 0
                wins.append((priority, area, hwnd, name.value or "?", title.value or ""))
                return True

            u.EnumWindows(cb_t(_cb), 0)
            if not wins:
                return
            wins.sort(key=lambda x: (x[0], x[1]), reverse=True)
            hwnd, cls, title = wins[0][2], wins[0][3], wins[0][4]

            u.MonitorFromWindow.restype = wintypes.HMONITOR
            hmon = u.MonitorFromWindow(hwnd, 2)   # MONITOR_DEFAULTTONEAREST
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(mi)
            if not hmon or not u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                return
            u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.GetWindowLongPtrW.restype = ctypes.c_longlong
            u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_longlong]
            u.SetWindowLongPtrW.restype = ctypes.c_longlong
            style = u.GetWindowLongPtrW(hwnd, -16)  # GWL_STYLE
            # 引擎已经按 VICTORY_FULLSCREEN 做成 WS_POPUP 且铺满显示器时，不再
            # 重复改样式/尺寸，只记录真实窗口类，便于现场核对。
            if style & 0x80000000:
                rc = RECT()
                if u.GetWindowRect(hwnd, ctypes.byref(rc)):
                    r0 = mi.rcMonitor
                    if (rc.left, rc.top, rc.right, rc.bottom) == (
                            r0.left, r0.top, r0.right, r0.bottom):
                        state["fullscreen_done"] = True
                        self.log(f"引擎已完成全屏：class={cls} title={title!r} "
                                 f"{rc.right - rc.left}x{rc.bottom - rc.top}", "ok")
                        return
            style &= ~(0x00C00000 | 0x00040000 | 0x00080000 |
                       0x00020000 | 0x00010000)     # CAPTION/THICKFRAME/SYSMENU/MIN/MAX
            style |= 0x80000000                     # WS_POPUP
            u.SetWindowLongPtrW(hwnd, -16, ctypes.c_longlong(style))
            r = mi.rcMonitor
            u.SetWindowPos(hwnd, 0, r.left, r.top, r.right - r.left, r.bottom - r.top,
                           0x0060)                   # FRAMECHANGED | SHOWWINDOW
            u.ShowWindow(hwnd, 5)                    # SW_SHOW
            u.SetForegroundWindow(hwnd)
            state["fullscreen_done"] = True
            self.log(f"游戏窗口已切换为无边框全屏：class={cls} title={title!r} "
                     f"{r.right - r.left}x{r.bottom - r.top}", "ok")
        except Exception as e:
            state["fullscreen_done"] = True
            self.log(f"切换全屏失败（不影响启动）：{e}", "warn")

    def _after_game_window(self, pid):
        """窗口出现后只做三件真实的事：进程提权、LSFG 激活、AFMF 确认提示。"""
        try:
            if pid and pid not in getattr(self, "_window_boosted", set()):
                if not hasattr(self, "_window_boosted"):
                    self._window_boosted = set()
                self._window_boosted.add(pid)
                tw = fg.normalize_win10(self.cfg.get("win10_tweaks"))
                if tw.get("boost", True):
                    res = fg.boost_process(pid)
                    if res.get("ok"):
                        self.log(f"游戏进程 PID={pid}：高优先级"
                                 f"{'、关闭 Power Throttling' if res.get('throttle') else ''}"
                                 "已生效（只影响本次进程）。", "ok")
                    else:
                        self.log(f"进程提权未生效（{res.get('error') or '权限不足'}），"
                                 "不影响启动。", "dim")
            mode = str(getattr(self, "_external_fg_active", "off"))
            if mode == "lsfg" and not getattr(self, "_lsfg_hotkey_sent", False):
                self._lsfg_hotkey_sent = True
                if getattr(self, "_external_fg_hotkey", False):
                    self.after(1200, self._send_lsfg_hotkey)
                else:
                    self.log("LSFG 已随游戏拉起：窗口出现后按 Ctrl+Alt+S（或你在 LSFG "
                             "里设的快捷键）激活；没画面就切到游戏窗口再按一次。", "dim")
            if mode == "afmf" and not getattr(self, "_afmf_noted", False):
                self._afmf_noted = True
                self.log("AFMF 2 已按条件启动：进游戏按 ALT+R 打开驱动叠加层，"
                         "确认 AFMF 状态是 On；显示 Off 说明驱动开关/VSync 还没配对。",
                         "dim")
            self._trainer_auto_after_window(pid)
        except Exception as e:
            LOG.write("WARN", f"窗口后处理失败：{e}")

    def _send_lsfg_hotkey(self):
        res = fg.send_lossless_hotkey()
        self.log(res.get("text") or "LSFG 快捷键发送结果未知",
                 "ok" if res.get("ok") else "warn")

    def _save_pending_sessions(self):
        try:
            pending = getattr(self, "_pending_session_cleanup", {}) or {}
            save_json(app_dir() / "pending_sessions.json",
                      [str(p) for p in pending.keys()])
        except Exception:
            LOG.write("WARN", "保存键帽会话回收队列失败：" + traceback.format_exc())

    def _restore_pending_sessions(self):
        """重启启动器后继续回收上次没删掉的键帽会话，别把 session- 永久留在磁盘。"""
        if getattr(self, "_closing", False):
            return
        try:
            raw = load_json(app_dir() / "pending_sessions.json", [])
            if not isinstance(raw, list):
                return
            pending = getattr(self, "_pending_session_cleanup", None)
            if pending is None:
                pending = self._pending_session_cleanup = {}
            for item in raw:
                p = Path(str(item))
                if not p.is_dir() or not p.name.startswith("session-"):
                    continue
                if p not in pending:
                    pending[p] = time.monotonic() + 5.0
                    self.after(5000, lambda q=p: self._reap_prompt_session(q))
            self._save_pending_sessions()
        except Exception:
            LOG.write("WARN", "恢复键帽会话回收队列失败：" + traceback.format_exc())

    def _cleanup_prompt_session(self, path=None):
        """登记本次 data.rpf 修补会话的回收；实际删除延迟 90 秒并判活。

        F1 菜单会拉起新的 victory.exe 子进程，父 wrapper 退出并不
        代表会话没人用了。旧版在这里直接 rmtree，13:57 的 PID 13208 紧接着
        就报 game_scarlett_master.exe does not exist。这里只登记，等确认进程树
        没有存活进程后再删。
        """
        path = path if path is not None else getattr(self, "_active_prompt_session", None)
        if path and path == getattr(self, "_active_prompt_session", None):
            self._active_prompt_session = None
        # 无论是正常结束还是失败重试，游戏进程/会话都先退出“游戏运行中”状态。
        self._set_game_active(False)
        if not path:
            return
        try:
            p = Path(path)
            if not p.name.startswith("session-"):
                return
            pending = getattr(self, "_pending_session_cleanup", None)
            if pending is None:
                pending = {}
                self._pending_session_cleanup = pending
            if p not in pending:
                pending[p] = time.monotonic() + 90.0
                self._save_pending_sessions()
                try:
                    self.after(90000, lambda: self._reap_prompt_session(p))
                except Exception:
                    LOG.write("WARN", "登记键帽会话回收定时器失败：" + traceback.format_exc())
            self.log("键盘提示：会话已登记回收，90 秒后确认无进程引用再删除。", "dim")
        except Exception:
            LOG.write("WARN", "登记键帽会话回收失败：" + traceback.format_exc())

    def _session_in_use(self) -> bool:
        """按本次启动树的 PID + 创建时间判活，不能只看 PID。

        Windows 会快速共用 PID；旧版只用 _pid_alive(pid)，一个无关的新进程
        拿到旧 PID 就会让键帽会话永远“仍被引用”，90 秒一轮无限顺延。
        """
        pids = set()
        try:
            pids.update(int(x) for x in (getattr(self, "_launch_tree_pids", set()) or set()))
        except Exception:
            pass
        for attr in ("_launch_wrapper_pid",):
            try:
                v = int(getattr(self, attr, 0) or 0)
                if v:
                    pids.add(v)
            except Exception:
                pass
        try:
            v = int((getattr(self, "_watch_state", {}) or {}).get("pid") or 0)
            if v:
                pids.add(v)
        except Exception:
            pass
        launch_ts = float(getattr(self, "_launch_started_at", 0) or 0)
        for root in list(pids):
            if root and self._pid_alive_since(root, launch_ts):
                return True
            try:
                for child in self._pid_tree_pids(root):
                    if child and self._pid_alive_since(child, launch_ts):
                        return True
            except Exception:
                pass
        return False

    @staticmethod
    def _pid_create_unix(pid: int) -> float:
        """进程创建时间（Unix 秒）；读不到返回 0。"""
        if os.name != "nt" or not pid:
            return 0.0
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.GetProcessTimes.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME)]
            k32.GetProcessTimes.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            h = k32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return 0.0
            try:
                c = wintypes.FILETIME()
                e = wintypes.FILETIME()
                k = wintypes.FILETIME()
                u = wintypes.FILETIME()
                if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e),
                                           ctypes.byref(k), ctypes.byref(u)):
                    return 0.0
                ticks = (int(c.dwHighDateTime) << 32) | int(c.dwLowDateTime)
                return (ticks - 116444736000000000) / 10_000_000.0
            finally:
                k32.CloseHandle(h)
        except Exception:
            return 0.0

    @classmethod
    def _pid_alive_since(cls, pid: int, launch_ts: float) -> bool:
        if not cls._pid_alive(pid):
            return False
        if not launch_ts:
            return True
        created = cls._pid_create_unix(pid)
        # 创建时间早于本次启动 5 秒以上：PID 被共用，不能再当成本次会话。
        return (not created) or created >= launch_ts - 5.0

    def _reap_prompt_session(self, p: Path, attempt: int = 0):
        if getattr(self, "_closing", False):
            return
        pending = getattr(self, "_pending_session_cleanup", {}) or {}
        due = pending.get(p)
        if due is None:
            return
        now = time.monotonic()
        if now < due:
            try:
                self.after(max(1000, int((due - now) * 1000) + 100),
                           lambda: self._reap_prompt_session(p, attempt))
            except Exception:
                pass
            return
        if self._session_in_use():
            if attempt >= 4:
                # 4 轮 × 90 秒还在引用：保留会话，停止自动重试，避免每 90 秒
                # 写一条“回收顺延”日志刷屏。下次启动会继续尝试。
                self.log("键盘提示：会话连续 4 次仍被引用，已停止自动回收；"
                         "保留到下次启动再试（不会删除正在使用的会话）。", "warn")
                pending.pop(p, None)
                self._save_pending_sessions()
                return
            pending[p] = now + 90.0
            self._save_pending_sessions()
            if attempt == 0:
                self.log("键盘提示：会话仍被游戏/F1 子进程引用，回收顺延 90 秒。", "dim")
            try:
                self.after(90000, lambda: self._reap_prompt_session(p, attempt + 1))
            except Exception:
                pass
            return
        try:
            if Path(p).name.startswith("session-"):
                shutil.rmtree(long_path(Path(p)), ignore_errors=True)
                self.log("键盘提示：本次修补会话已无进程引用，回收完成。", "dim")
        except Exception:
            LOG.write("WARN", "回收键帽会话失败：" + traceback.format_exc())
        pending.pop(p, None)
        self._save_pending_sessions()

    def _close_black_screen(self):
        """旧弹窗已删除；保留空实现兼容旧调用，不再创建任何浮层。"""
        return

    def _schedule_no_window_note(self, proc, attempt):
        """15 秒没出窗口：只写状态栏/日志，不弹 modal、不自动杀进程。"""
        gen = int(getattr(self, "_launch_gen", 0))
        self.after(15000, lambda: self._note_no_window(proc, attempt, gen))

    def _note_no_window(self, proc, attempt, gen):
        if getattr(self, "_closing", False):
            return
        if int(getattr(self, "_launch_gen", 0)) != gen:
            return
        state = getattr(self, "_watch_state", {}) or {}
        if state.get("window_seen"):
            return
        try:
            if proc.poll() is not None:
                return
        except Exception:
            return
        pid = int(getattr(proc, "pid", 0) or 0)
        try:
            if pid and self._pid_tree_has_window(pid):
                return
        except Exception:
            pass
        log = str(getattr(self, "_last_run_log", "") or "")
        text = ("启动 15 秒仍未检测到游戏窗口；可能仍在初始化/预载。"
                "仅记录，不弹窗、不杀进程。" + (f" 日志：{log}" if log else ""))
        self.log(text, "warn")
        try:
            if getattr(self, "status_lbl", None) is not None:
                self.status_lbl.configure(text="游戏初始化中（15 秒未出窗口，仅记录）",
                                         fg=GOLD)
        except Exception:
            pass

    def _watch_process(self, proc, game):
        """监控移植层和它拉起的游戏进程，并在失败时给出“为什么失败”。

        的错误在于：标题本体就跑在 victory.exe 里（代码里早就写了），
        移植层退出后却还去扫一个“独立游戏进程”，扫不到就报
        “未检测到游戏进程”，把正常生命周期当成故障。

        现在的判定顺序：
        1. 这次启动有没有真的出过窗口（按 PID 枚举可见窗口）；
        2. 出过窗口 → 之后退出只是“游戏结束”，只报退出码；
        3. 没出过窗口 → 读移植层日志归类实际原因，能重试才有策略地重试（最多 2 次），
           不能重试就直接给可执行建议，不再让人自己去翻 logs。
        """
        gen = int(getattr(self, "_launch_gen", 0))
        game_exe = Path(getattr(game, "exe", "") or "")
        game_name = game_exe.name.lower()
        before = set(getattr(self, "_game_preexisting", set()) or set())
        try:
            before.add(int(getattr(self, "_launch_wrapper_pid", 0) or 0))
        except Exception:
            pass
        state = {"pid": 0, "handle": None, "grace": 15.0,
                 "fs_tries": 0, "fullscreen_done": False, "window_seen": False,
                 "fullscreen": bool(getattr(self, "_launch_fullscreen", True))}
        self._watch_state = state

        def close_handle():
            h = state.get("handle")
            if h:
                try:
                    import ctypes
                    from ctypes import wintypes
                    k32 = ctypes.windll.kernel32
                    k32.CloseHandle.argtypes = [wintypes.HANDLE]
                    k32.CloseHandle(h)
                except Exception:
                    pass
                state["handle"] = None

        def still_current() -> bool:
            return (not getattr(self, "_closing", False)
                    and int(getattr(self, "_launch_gen", 0)) == gen)

        def fail(code, diag, attempt):
            """没出过窗口就退出：给诊断，而不是让人自己去翻目录。"""
            # 先判包完整性：缺 DLL 时 0x80000003 不是“未实现接口”，重试没用。
            if self._package_block(game, f"启动退出 {self._exit_label(code)}"):
                return
            if int(code) == 0:
                # 退出码 0 是正常结束，不是失败；尤其不能因此重试两次再弹“启动失败”。
                # 没抓到窗口只说明窗口在子进程/窗口枚举时机上没命中，不代表启动失败。
                detail = str((diag or {}).get("title") or "").strip()
                self.log("移植层已正常退出（退出码 0），未再判定为启动失败、不重试。"
                         + (f"日志判断：{detail}" if detail else "")
                         + (f" 日志：{getattr(self, '_last_run_log', '')}"
                            if getattr(self, "_last_run_log", None) else ""), "warn")
                return
            cat = str((diag or {}).get("exit_category") or "")
            # 同一崩溃签名只自动重试一次。旧版同参数连试 3 次，
            # 每次 15 秒 + 700ms，用户只看到“启动器卡住”。
            sig = victory_compat.crash_signature(code, diag)
            seen = getattr(self, "_fail_sigs", None)
            if not isinstance(seen, dict):
                seen = {}
                self._fail_sigs = seen
            repeat = seen.get(sig, 0) >= 1
            seen[sig] = seen.get(sig, 0) + 1
            if repeat:
                self.log(f"相同崩溃签名已出现过（{self._exit_label(code)} / {cat or '未知'}），"
                         "停止自动重试，直接给诊断。", "warn")
            av = self._is_access_violation(code)
            if self._is_stack_overrun(code):
                self._write_crash_diag(code, diag, "before_window")
                self._disable_internal_fg_for_crash()
                if attempt < 1 and not repeat and not getattr(self, "_closing", False):
                    self.log("启动阶段 0xC0000409：已导出诊断包、关闭内部插帧，"
                             "稳定档重试一次。", "warn")
                    self._cleanup_prompt_session()
                    self.after(900, lambda a=attempt + 1: self._launch_now(game, retry=a))
                    return
            nvidia = bool(getattr(self, "_launch_is_nvidia", False))
            if av and nvidia and attempt < 1 and not repeat \
                    and not getattr(self, "_closing", False):
                self._nvidia_stable_retry = True
                # victory-image.dll 的访问冲突可能来自 1.8.3 旧着色器缓存；
                # 先隔离（移动不删除），再切 relay=0 + 临时关闭 sm86 重试。
                try:
                    self._quarantine_unbounded_cache("0xC0000005 访问冲突", force=True)
                except Exception:
                    LOG.write("WARN", "隔离旧缓存失败：" + traceback.format_exc())
                self.log("NVIDIA 分支访问冲突（0xC0000005）：切 relay=0 稳定档、"
                         "临时关闭 dlssg_sm86，再试一次。", "warn")
                self._cleanup_prompt_session()
                self.after(900, lambda a=attempt + 1: self._launch_now(game, retry=a))
                return
            # Windows 会把 0x80000003 显示成 2147483651（STATUS_BREAKPOINT）。
            breakpoint = int(code) in (2147483651, 0x80000003)
            if breakpoint:
                self._break_retry = True
                self._victory_safe_once = True
                # 先按日志里的真实 module_path / build 指纹做定点
                # CC→90，不先移走缓存。补丁成功才自动重试一次；字节不符/
                # 找不到模块才回退到旧的缓存隔离。
                patched = False
                try:
                    _mp = str((diag or {}).get("image_module_path") or "")
                    _build = (str((diag or {}).get("image_build") or "")
                              or str((diag or {}).get("build") or "")
                              or str((diag or {}).get("image_module") or "")
                              or _mp)
                    if _mp or _build:
                        _pres = image_compat.ensure_profile_patch(
                            core.runtime_cache_root(self.root_dir), _build, _mp,
                            log=lambda t, lv="dim": self.log(t, lv))
                        if _pres.get("status") == "patched":
                            patched = True
                            self.log("victory-image 断点已按 build 指纹定点补丁："
                                     f"{_pres.get('path')}；本次自动重试。", "ok")
                        elif _pres.get("status") == "refused":
                            self.log("victory-image 定点补丁拒绝写入：" +
                                     str(_pres.get("error") or ""), "warn")
                except Exception:
                    LOG.write("WARN", "victory-image 定点补丁失败：" + traceback.format_exc())
                if patched and attempt < 2 and not repeat \
                        and not getattr(self, "_closing", False):
                    self._cleanup_prompt_session()
                    self.after(900, lambda a=attempt + 1: self._launch_now(game, retry=a))
                    return
                self._quarantine_unbounded_cache("0x80000003 断点")
                self._quarantine_image_cache(
                    "0x80000003 断点",
                    str((diag or {}).get("image_module_path") or ""))
            retryable = breakpoint or (int(code) in (1, 5)
                                       and cat in ("", "unknown", "import", "crash"))
            if retryable and attempt < 2 and not repeat \
                    and not getattr(self, "_closing", False):
                self.log(f"第 {attempt + 1} 次启动没出窗口（{self._exit_label(code)}）"
                         + ("，判定为存档/未实现接口断点，补档案并切 zero 策略重试。"
                            if breakpoint else "，按策略换参数重试。"), "warn")
                self._cleanup_prompt_session()
                self.after(700, lambda a=attempt + 1: self._launch_now(game, retry=a))
                return
            self._show_launch_failure(game, proc.pid, code, diag, attempt)

        def poll():
            if not still_current():
                close_handle()
                return
            # 已经接管游戏进程：直接读它的真实退出码
            if state.get("handle"):
                try:
                    import ctypes
                    from ctypes import wintypes
                    k32 = ctypes.windll.kernel32
                    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE,
                                                       ctypes.POINTER(wintypes.DWORD)]
                    code = wintypes.DWORD()
                    if k32.GetExitCodeProcess(state["handle"], ctypes.byref(code)):
                        if code.value != 259:  # STILL_ACTIVE
                            self.log(f"游戏进程结束：{self._exit_label(code.value)}",
                                     "ok" if code.value == 0 else "err")
                            if self._is_stack_overrun(code.value) and not getattr(
                                    self, "_closing", False):
                                try:
                                    logp = getattr(self, "_last_run_log", None)
                                    diag = parse_victory_log(logp) if logp else {}
                                except Exception:
                                    diag = {}
                                self._write_crash_diag(code.value, diag, "game_process")
                                self._disable_internal_fg_for_crash()
                                attempt0 = int(getattr(self, "_launch_attempt", 0) or 0)
                                if attempt0 < 1:
                                    self.log("游戏进程 0xC0000409：已导出诊断包、"
                                             "关闭内部插帧，稳定档重试一次。", "warn")
                                    self._cleanup_prompt_session()
                                    self.after(900, lambda a=attempt0 + 1:
                                               self._launch_now(game, retry=a))
                                    close_handle()
                                    return
                            close_handle()
                            self._cleanup_prompt_session()
                            return
                except Exception:
                    LOG.write("ERR", traceback.format_exc())
                self.after(1500, poll)
                return

            # 句柄拿不到时退回进程存在性监控，至少不会把移植层退出码算到游戏头上
            if state.get("pid") and not state.get("handle"):
                if self._pid_alive(state["pid"]):
                    self.after(1500, poll)
                    return
                self.log("游戏进程已退出（退出码不可读）。", "warn")
                state["pid"] = 0
                self._cleanup_prompt_session()
                return

            pid = int(getattr(proc, "pid", 0) or 0)
            code = proc.poll()
            if code is None:
                # 只要出现过可见窗口，就说明这次启动是成功的；之后退出不再算失败
                if not state["window_seen"] and pid and self._pid_tree_has_window(pid):
                    state["window_seen"] = True
                    self._window_seen = True
                    self._close_black_screen()
                    self.log("游戏窗口已出现，启动成功。", "ok")
                    self._after_game_window(pid)
                if state.get("fullscreen"):
                    self._fullscreen_game_window(pid, state)
                self.after(1500, poll)
                return

            if pid and not state["window_seen"] and self._pid_tree_has_window(pid):
                state["window_seen"] = True
                self._window_seen = True
                self._close_black_screen()
                self._after_game_window(pid)

            adopt = self._find_game_pid(game_name, before)
            if adopt:
                handle = self._open_exit_handle(adopt)
                state["pid"] = adopt
                state["handle"] = handle or None
                try:
                    self._launch_tree_pids.add(int(adopt))
                except Exception:
                    pass
                self.log(f"移植层已退出（{self._exit_label(code)}），"
                         f"游戏进程 PID={adopt} 仍在运行，继续监控。",
                         "dim" if handle else "warn")
                self._after_game_window(adopt)
                self.after(1500, poll)
                return

            # F1 菜单切帧生成会让 victory.exe 自己再拉起一个
            # victory.exe（命令行仍指向原 session），它不是 game_scarlett_master.exe。
            # 先按父 PID 接住它，避免父 wrapper 退出后把仍在使用的 session 删掉。
            successor = self._find_new_pid("victory.exe", before, parent_pid=pid)
            if successor:
                handle = self._open_exit_handle(successor)
                state["pid"] = successor
                state["handle"] = handle or None
                try:
                    self._launch_tree_pids.add(int(successor))
                except Exception:
                    pass
                self.log(f"F1 重启子进程 PID={successor} 已接管，"
                         "会话保留并继续监控。", "ok")
                self._after_game_window(successor)
                self.after(1500, poll)
                return

            if state["grace"] > 0:
                state["grace"] -= 1.5
                self.after(1500, poll)
                return

            diag = {}
            try:
                logp = getattr(self, "_last_run_log", None)
                diag = parse_victory_log(logp) if logp else {}
            except Exception:
                LOG.write("ERR", "解析移植层日志失败：" + traceback.format_exc())

            if state["window_seen"]:
                # 分支日志里出现“窗口已出现，约 10 秒后 0xC0000005”，
                # 旧逻辑把出过窗口就当成功，直接不重试。这里对崩溃码补一次
                # 稳定参数重试（relay=0 + zero），仍失败才弹诊断。
                crash = (int(code) in (-1073741819, 2147483651, 0x80000003)
                         or self._is_access_violation(code)
                         or self._is_stack_overrun(code))
                attempt0 = int(getattr(self, "_launch_attempt", 0) or 0)
                if crash and attempt0 < 1 and not getattr(self, "_closing", False):
                    if self._package_block(game, "窗口出现后崩溃"):
                        return
                    if self._is_stack_overrun(code):
                        # 0xC0000409 是 Windows fail-fast（栈缓冲区异常）类，
                        # 不是“窗口出现=成功”。先落诊断包，再切无注入档重试：
                        # 关闭内部 MFG/FSR3/dlssg_sm86，保留外部 LSFG。
                        self._write_crash_diag(code, diag, "window_seen")
                        self._disable_internal_fg_for_crash()
                        try:
                            self._quarantine_unbounded_cache("窗口后 0xC0000409", force=True)
                        except Exception:
                            LOG.write("WARN", "窗口后隔离旧缓存失败：" + traceback.format_exc())
                        self.log(f"窗口出现后 fail-fast（{self._exit_label(code)}）："
                                 "已导出诊断包、关闭内部 MFG/FSR3（保留外部 LSFG），"
                                 "隔离旧着色器缓存后重试一次。", "warn")
                    elif int(code) in (2147483651, 0x80000003):
                        self._break_retry = True
                        self._victory_safe_once = True
                        self._quarantine_unbounded_cache("窗口后 0x80000003")
                        self._quarantine_image_cache(
                            "窗口后 0x80000003",
                            str((diag or {}).get("image_module_path") or ""))
                    if (self._is_access_violation(code)
                            and getattr(self, "_launch_is_nvidia", False)):
                        self._nvidia_stable_retry = True
                        try:
                            self._quarantine_unbounded_cache("窗口后 0xC0000005", force=True)
                        except Exception:
                            LOG.write("WARN", "窗口后隔离旧缓存失败：" + traceback.format_exc())
                        self.log("NVIDIA 窗口后访问冲突（0xC0000005）："
                                 "切 relay=0 稳定档、临时关闭 dlssg_sm86，再试一次。",
                                 "warn")
                    elif not self._is_stack_overrun(code):
                        self.log(f"窗口出现后崩溃（{self._exit_label(code)}），"
                                 "保持 relay=0 再重试一次。", "warn")
                    self._cleanup_prompt_session()
                    self.after(900, lambda a=attempt0 + 1: self._launch_now(game, retry=a))
                    return
                # 现场故障 b236631ca939：父 wrapper 已退出、F1 子进程要 exe 时
                # 会话已不在。这里必须把“实际的错”落到日志，不能只说“已结束”。
                hint = self._session_missing_hint()
                if hint:
                    self.log("检测到 F1 子进程启动时会话已不存在：" + hint +
                             "；请查看本次日志确认目标 exe 路径。", "warn")
                self.log(f"游戏已结束：{self._exit_label(code)}。", "ok" if code == 0 else "warn")
                if diag.get("title"):
                    label = ("日志关键词（不是根因）" if self._is_stack_overrun(code)
                             else "日志判断")
                    self.log(f"{label}：{diag.get('title')}", "dim")
                self._cleanup_prompt_session()
                return
            fail(code, diag, int(getattr(self, "_launch_attempt", 0) or 0))
            self._cleanup_prompt_session()

        self.after(1800, poll)

    @staticmethod
    def _pid_tree_pids(root_pid: int) -> set:
        """返回 root_pid 及其所有后代的 PID；用于窗口/进程树判定。"""
        try:
            root_pid = int(root_pid or 0)
        except Exception:
            return set()
        if not root_pid:
            return set()
        rows = App._proc_entries()
        children = {}
        known = {root_pid}
        for pid, ppid, _name in rows:
            children.setdefault(int(ppid), []).append(int(pid))
            known.add(int(pid))
        seen = {root_pid}
        stack = [root_pid]
        while stack:
            cur = stack.pop()
            for child in children.get(cur, []):
                if child not in seen:
                    seen.add(child)
                    stack.append(child)
        return seen

    @classmethod
    def _pid_tree_has_window(cls, root_pid: int) -> bool:
        """root_pid 或其任一子进程是否有 ≥320×240 的可见顶层窗口。"""
        if not root_pid or os.name != "nt":
            return False
        pids = cls._pid_tree_pids(root_pid)
        if not pids:
            return False
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            found = [False]
            WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def cb(hwnd, _lp):
                try:
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    p = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
                    if int(p.value) not in pids:
                        return True
                    r = wintypes.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(r))
                    if (r.right - r.left) >= 320 and (r.bottom - r.top) >= 240:
                        found[0] = True
                        return False
                except Exception:
                    pass
                return True

            user32.EnumWindows(WNDENUMPROC(cb), 0)
            return bool(found[0])
        except Exception:
            # 枚举失败时退回单 PID 检查，不把真实窗口误判成“没出画面”。
            try:
                return bool(cls._pid_has_window(root_pid))
            except Exception:
                return False

    @staticmethod
    def _pid_has_window(pid: int) -> bool:
        """这个 PID 有没有 ≥320×240 的可见顶层窗口（用来判定“真的出画面了”）。"""
        if not pid or os.name != "nt":
            return False
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            found = [False]
            WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def cb(hwnd, _lp):
                try:
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    p = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
                    if int(p.value) != int(pid):
                        return True
                    r = wintypes.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(r))
                    if (r.right - r.left) >= 320 and (r.bottom - r.top) >= 240:
                        found[0] = True
                        return False
                except Exception:
                    pass
                return True

            user32.EnumWindows(WNDENUMPROC(cb), 0)
            return bool(found[0])
        except Exception:
            return False

    def _quick_package_ready(self, game) -> bool:
        """不扫全盘，快速确认本次游戏目录是否真的缺包。

        只看三件事：exe 存在、至少有一个 .rpf、exe 旁 4 个必需 DLL 都在。
        用于压住“日志说 package is incomplete，但界面明明显示 12 个 rpf”
        这种自相矛盾的误报，避免在 UI 线程做重量级 package_report。
        """
        try:
            exe = Path(str(getattr(game, "exe", "") or ""))
            gd = Path(str(getattr(game, "dir", "") or ""))
            if not exe.is_file():
                return False
            rpfs = []
            for p in (getattr(game, "rpf_files", None) or []):
                try:
                    if Path(p).is_file():
                        rpfs.append(Path(p))
                except Exception:
                    continue
            if not rpfs and gd.is_dir():
                rpfs = [p for p in gd.glob("*.rpf") if p.is_file()]
            if not rpfs:
                return False
            for name in core.PACKAGE_DLL_REQUIRED:
                if not (exe.parent / name).is_file():
                    return False
            return True
        except Exception:
            return False

    def _log_game_dir_mismatch(self, game, diag) -> str:
        """日志里 “not in E:\\GTA6” 的目录和本次运行目录不一致时给出证据。"""
        try:
            text = " ".join(str((diag or {}).get(k) or "") for k in
                            ("excerpt", "tail", "text", "exception"))
            m = re.search(r"not in\s+([A-Za-z]:\\[^,;\r\n]+)", text, re.I)
            if not m:
                return ""
            log_dir = m.group(1).strip().strip('"')
            game_dir = str(getattr(game, "dir", "") or "").strip()
            if not log_dir or not game_dir:
                return ""
            norm = lambda p: os.path.normcase(os.path.normpath(p)).rstrip("\\/")
            if norm(log_dir) != norm(game_dir):
                return ("日志里的游戏目录是 " + log_dir +
                        "，本次运行目录是 " + game_dir +
                        "；这条 missing dlls 不是本次目录的结论")
        except Exception:
            pass
        return ""

    def _show_launch_failure(self, game, pid, code, diag, attempt):
        """启动失败的收口：逐项体检实际原因 + 建议 + 可执行动作。"""
        diag = diag or {}
        self._launch_pid = int(pid or 0) or int(getattr(self, "_launch_pid", 0) or 0)
        title = diag.get("title") or "启动没有完成"
        advice = diag.get("advice") or ""
        package_note = ""
        # 先压住“包完整却被判缺 DLL”的自相矛盾。日志分类器只看
        # 文本，不能证明文件真的缺失；这里用本次 game 对象再核一遍。
        _cat = str(diag.get("exit_category") or "")
        if _cat in ("package", "mixed_dll", "system_dll", "runtime_dll", "dll_unknown"):
            mismatch = self._log_game_dir_mismatch(game, diag)
            if mismatch:
                package_note = mismatch
                diag["package_verified"] = False
                diag["exit_category"] = "stale_log_dir"
                diag["title"] = "日志来自另一个游戏目录（不是缺 DLL）"
                diag["advice"] = (mismatch + "；这条 missing dlls 不能用来判断"
                                  "本次目录缺包，先确认目录或清掉旧日志，不要补 DLL。")
                title = diag["title"]
                advice = diag["advice"]
            elif self._quick_package_ready(game):
                package_note = ("包完整性复核通过：exe、rpf 和 exe 旁 4 个必需 DLL 都在；"
                                "日志里的 missing dlls 是移植层导入检查误报，不要补包")
                diag["package_verified"] = True
                if diag.get("image_breakpoint"):
                    diag["exit_category"] = "image_breakpoint"
                    diag["title"] = "victory-image 断点（0x80000003）"
                    diag["advice"] = ("包是完整的；崩溃点是 victory-image 自己的 int3，"
                                      "不是缺 DLL。按下面的栈帧和输出档继续定位。")
                else:
                    diag["exit_category"] = "crash"
                    diag["title"] = "启动失败（包完整性已复核）"
                    diag["advice"] = ("包是完整的；先按退出码/栈帧定位，"
                                      "不要再重下 12 个 rpf 或复制系统 DLL。")
                title = diag["title"]
                advice = diag["advice"]
        if self._is_stack_overrun(code):
            title = "Windows fail-fast：0xC0000409 栈缓冲区异常"
            advice = ("这不是一句“本机问题”能解释的：0xC0000409 可能是引擎 abort、"
                      "MFGUnlocker/Streamline 注入、dlssg_sm86/winmm 代理或驱动 fail-fast。"
                      "启动器已导出诊断包并关闭内部 MFG/FSR3；先按安全档启动，"
                      "把诊断包里的 faulting module/WER 信息发出来再定位。")
            try:
                self._write_crash_diag(code, diag, "launch_failure")
            except Exception:
                LOG.write("WARN", "0xC0000409 诊断包失败：" + traceback.format_exc())
        excerpt = (diag.get("excerpt") or diag.get("tail") or "").strip()
        fix = {}
        try:
            fix = core.diagnose_launch_failure(
                code, game, self.root_dir, diag,
                extra={"cfg": self.cfg,
                       "session": getattr(self, "_active_prompt_session", ""),
                       "launch_dir": getattr(self, "_launch_dir", ""),
                       "original_game_dir": getattr(self, "_launch_original_dir", "")})
            if fix.get("causes"):
                title = str(fix.get("title") or title)
                if len(title) > 86:
                    title = title[:84] + "…"
                advice = str(fix.get("advice") or advice)
                lines = []
                for c in fix["causes"]:
                    if c.get("level") == "fatal":
                        lines.append("· [硬伤] " + c["text"]
                                     + (f"\n    → {c['hint']}" if c.get("hint") else ""))
                for c in fix["causes"]:
                    if c.get("level") != "fatal":
                        lines.append("· [可疑] " + c["text"]
                                     + (f"\n    → {c['hint']}" if c.get("hint") else ""))
                excerpt = "\n".join(lines) + ("\n\n--- 移植层日志 ---\n" + excerpt if excerpt else "")
                diag["diagnosis"] = fix
        except Exception as e:
            LOG.write("WARN", f"启动失败逐项体检异常：{e}")
        # victory-image 断点的建议必须保留模块+偏移，不能被通用体检的
        # “RPF 可疑”一类短句覆盖；有 fatal 硬伤时才让硬伤优先。
        if str(diag.get("exit_category")) == "image_breakpoint":
            try:
                _fatal = any(c.get("level") == "fatal"
                             for c in ((diag.get("diagnosis") or {}).get("causes") or []))
            except Exception:
                _fatal = False
            if not _fatal and diag.get("advice"):
                advice = str(diag["advice"])
        # 包复核结论要压过日志文本分类，但遇到实际硬伤时仍保留
        # 硬伤标题。image_breakpoint 也保留自己的崩溃标题。
        if package_note:
            advice = package_note + (("；" + advice) if advice else "")
            try:
                _has_fatal = any(c.get("level") == "fatal"
                                 for c in ((diag.get("diagnosis") or {}).get("causes") or []))
            except Exception:
                _has_fatal = False
            if not _has_fatal and str(diag.get("exit_category")) == "crash":
                title = "包完整性复核通过（不是缺 DLL）"
        # 先判断游戏是不是明确拒绝了被改过的 exe。这个错误补
        # D3D12Core 没有任何用；必须按游戏原文改走 1080p class + DLSS off。
        # 首次命中直接自动切档并重试一次，避免用户再点“修复”后还是同一屏。
        _all_diag = " ".join(str(diag.get(k) or "") for k in
                             ("excerpt", "tail", "text", "exception")).lower()
        exe_locked = any(str(c.get("code") or "") == "exe_not_retail"
                         for c in (fix.get("causes") or [])) \
            or "unchanged retail executable" in _all_diag \
            or "not the unchanged retail" in _all_diag \
            or ("fps patch" in _all_diag and "1080p" in _all_diag)
        if exe_locked and not getattr(self, "_exe_compat_retry_done", False):
            self._exe_compat_retry_done = True
            try:
                self._apply_exe_compat_plan(game)
            except Exception:
                LOG.write("WARN", "自动切 exe 兼容档失败：" + traceback.format_exc())
            self.log("移植层拒绝 1440p/DLSS：已自动切到 Series S + 1080p class + "
                     "DLSS off，并重试一次。补 D3D12Core 不会改变 exe 校验，"
                     "所以这一步不是“修 DLL”，是换游戏允许的输出档。", "warn")
            self.after(700, lambda: self._launch_now(game, retry=0))
            return
        # 0xC0000005 自动留现场（用户不用再点按钮），之后弹窗里仍可重新导出。
        if self._is_access_violation(code):
            try:
                self._last_crash_bundle = self._write_crash_bundle(game, code, diag, attempt)
            except Exception:
                LOG.write("WARN", "自动写崩溃诊断包失败：" + traceback.format_exc())
        self.log(f"启动失败：{self._exit_label(code)}；{title}", "err")
        if advice:
            self.log(f"建议：{advice}", "warn")
        if excerpt:
            self.log("移植层日志原文：\n" + excerpt, "err")

        dlg = tk.Toplevel(self)
        dlg.overrideredirect(True)
        dlg.configure(bg="#4a3340")
        wdt, hgt = 660, 486
        self._center_popup(dlg, wdt, hgt)
        try:
            dlg.transient(self)
            dlg.attributes("-topmost", True)
        except Exception:
            pass
        inner = tk.Frame(dlg, bg=BG2)
        inner.pack(fill="both", expand=True, padx=2, pady=2)
        tk.Frame(inner, bg=RED, height=4).pack(fill="x")

        head = tk.Frame(inner, bg=BG2)
        head.pack(fill="x", padx=22, pady=(14, 2))
        tk.Label(head, text=title, bg=BG2, fg=RED, font=font(15, True)).pack(side="left")
        tk.Label(head, text=self._exit_label(code), bg=BG2, fg=TXT3,
                 font=font(9)).pack(side="right")

        body = tk.Frame(inner, bg=BG2)
        body.pack(fill="both", expand=True, padx=22, pady=(6, 0))
        tk.Label(body, text=(advice or "移植层没有给出明确原因，下面的原文可以先发给作者。"),
                 bg=BG2, fg=TXT2, font=font(10), justify="left", anchor="w",
                 wraplength=600).pack(fill="x")
        box = tk.Frame(body, bg=BG3, highlightthickness=1, highlightbackground=LINE)
        box.pack(fill="both", expand=True, pady=(10, 0))
        txt = tk.Text(box, bg=BG3, fg=TXT, bd=0, highlightthickness=0, wrap="word",
                      font=mono(9), padx=10, pady=8, height=9)
        txt.pack(side="left", fill="both", expand=True)
        sb = DarkScrollbar(box, txt, width=10, bg=BG3)
        sb.pack(side="right", fill="y")
        txt.configure(yscrollcommand=sb.set)
        txt.insert("1.0", excerpt or "（本次日志没有可用内容，可能是进程在初始化阶段就退出了）")
        txt.configure(state="disabled")

        bottom = tk.Frame(inner, bg=BG2)
        bottom.pack(fill="x", padx=22, pady=(12, 16))

        def copy_all():
            try:
                self.clipboard_clear()
                self.clipboard_append(
                    f"{BRAND_NAME} {APP_VERSION} 启动失败\n"
                    f"退出码：{self._exit_label(code)}\n"
                    f"异常码：{diag.get('exception_code') or '—'}\n"
                    f"判定：{title}\n建议：{advice}\n"
                    f"日志：{getattr(self, '_last_run_log', '')}\n"
                    f"栈帧：\n{diag.get('frames') or '—'}\n\n{excerpt}")
                self.log("诊断信息已复制到剪贴板。", "ok")
            except Exception:
                pass

        def open_logs():
            try:
                os.startfile(long_path(self.root_dir / "logs"))
            except Exception as e:
                self.log(f"打开 logs 失败：{e}", "warn")

        def retry_now():
            try:
                dlg.destroy()
            except Exception:
                pass
            if getattr(self, "_launch_is_nvidia", False):
                self._nvidia_stable_retry = True
            self._launch_now(game, retry=min(attempt + 1, 2))

        def safe_retry_now():
            try:
                dlg.destroy()
            except Exception:
                pass
            self._safe_mode_once = True
            self._launch_now(game, retry=0)

        def compat_retry_now():
            try:
                dlg.destroy()
            except Exception:
                pass
            self._apply_exe_compat_plan(game)
            self._launch_now(game, retry=0)

        def repair_now():
            try:
                dlg.destroy()
            except Exception:
                pass
            if self.fix_runtime():
                self.log("运行库/D3D12 已补齐，正在重试启动。", "ok")
                self._launch_now(game, retry=0)
            else:
                self.log("运行库没有补全，先看上面的失败原因，不要继续重试。", "err")

        def bundle_now():
            path = self._write_crash_bundle(game, code, diag, attempt)
            if path:
                self.log(f"诊断包已导出：{path}", "ok")
                try:
                    os.startfile(path)
                except Exception:
                    pass
            else:
                self.log("诊断包没写出来：检查 logs/驱动/目录权限。", "warn")

        nvidia_av = (getattr(self, "_launch_is_nvidia", False)
                     and self._is_access_violation(code))
        if nvidia_av:
            RButton(bottom, "导出诊断包（含栈）", bundle_now, width=154, height=38,
                    style="primary", f=font(9.5, True)).pack(side="left")
            RButton(bottom, "稳定重试", retry_now, width=88, height=38,
                    style="secondary", f=font(9.5)).pack(side="left", padx=8)
            RButton(bottom, "安全模式", safe_retry_now, width=104, height=38,
                    style="ghost", f=font(9.5)).pack(side="left")
            RButton(bottom, "打开日志", open_logs, width=94, height=38,
                    style="ghost", f=font(9.5)).pack(side="left", padx=8)
        elif exe_locked:
            # 这个分支的“修复”不是补 DLL：游戏已经明确说 exe 被改过，
            # 1440p/DLSS 永远过不了校验；主按钮直接切它允许的 1080p class。
            RButton(bottom, "改 1080p 兼容档并重试", compat_retry_now,
                    width=190, height=38, style="primary",
                    f=font(9.5, True)).pack(side="left")
            RButton(bottom, "补运行库并重试", repair_now, width=132, height=38,
                    style="secondary", f=font(9.5)).pack(side="left", padx=8)
            RButton(bottom, "打开日志", open_logs, width=84, height=38,
                    style="ghost", f=font(9.5)).pack(side="left")
            RButton(bottom, "复制诊断", copy_all, width=84, height=38,
                    style="ghost", f=font(9.5)).pack(side="left", padx=8)
        else:
            RButton(bottom, "修复并重试", repair_now,
                    width=122, height=38, style="primary", f=font(9.5, True)).pack(side="left")
            RButton(bottom, "重试", retry_now, width=76, height=38,
                    style="secondary", f=font(9.5)).pack(side="left", padx=8)
            RButton(bottom, "安全模式", safe_retry_now, width=92, height=38,
                    style="ghost", f=font(9.5)).pack(side="left")
            RButton(bottom, "打开日志", open_logs, width=82, height=38,
                    style="ghost", f=font(9.5)).pack(side="left", padx=8)
            RButton(bottom, "复制诊断", copy_all, width=82, height=38,
                    style="ghost", f=font(9.5)).pack(side="left")
        RButton(bottom, "关闭", dlg.destroy, width=70, height=38,
                style="ghost", f=font(9.5)).pack(side="right")
        try:
            dlg.after(80, lambda: (dlg.lift(), dlg.focus_force()))
        except Exception:
            pass

    def _image_dll_report(self, game=None) -> list:
        """收集 victory-image.dll 的真实大小/哈希/版本，区分 1.8.3 旧模块。"""
        rows = []
        roots = [self.root_dir, self.root_dir / "bin"]
        try:
            if game is not None:
                roots.append(Path(game.dir))
                if getattr(game, "exe", None):
                    roots.append(Path(game.exe).parent)
        except Exception:
            pass
        seen = set()
        for root in roots:
            try:
                for p in Path(root).glob("victory-image*.dll"):
                    if not p.is_file():
                        continue
                    key = str(p).lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    try:
                        size = p.stat().st_size
                        rows.append({"path": str(p), "size": size,
                                     "sha256": sha256_file(p),
                                     "version": core.dll_version(p)})
                    except Exception as e:
                        rows.append({"path": str(p), "error": str(e)})
            except Exception:
                continue
        return rows

    def _write_crash_bundle(self, game, code, diag, attempt) -> str | None:
        """把崩溃现场收成一个目录：日志、异常栈、manifest、脱敏配置。"""
        try:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            pid = int(getattr(self, "_launch_pid", 0) or 0)
            out = self.root_dir / "crash_bundles" / f"{stamp}_pid{pid or 'unknown'}"
            out.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            self.log(f"创建诊断包目录失败：{e}", "warn")
            return None
        try:
            run_log = getattr(self, "_last_run_log", None)
            if run_log and Path(run_log).is_file():
                shutil.copy2(long_path(run_log), long_path(out / "victory_run.log"))
            latest = self.root_dir / "logs" / "latest.log"
            if latest.is_file():
                shutil.copy2(long_path(latest), long_path(out / "logs_latest.log"))
            for name in ("launch_manifest.json",):
                src = self.root_dir / "launcher_data" / name
                if src.is_file():
                    shutil.copy2(long_path(src), long_path(out / name))
            last_launch = self.root_dir / "logs" / "last_launch.json"
            if last_launch.is_file():
                shutil.copy2(long_path(last_launch), long_path(out / "last_launch.json"))
            # 多实例/旧模块证据：同一时间是否还有 victory.exe，以及哪一版
            # victory-image.dll 被加载。用户给的首帧 read 0xffffffffffffffff
            # 就是这类模块的访问冲突，必须把哈希带进诊断包。
            try:
                rows = self._proc_entries()
                lines = [f"{pid}\t{ppid}\t{name}" for pid, ppid, name in rows]
                (out / "processes.txt").write_text(
                    "\n".join(lines) + "\n", encoding="utf-8")
                (out / "image_modules.json").write_text(
                    json.dumps(self._image_dll_report(game), ensure_ascii=False, indent=2),
                    encoding="utf-8")
            except Exception:
                LOG.write("WARN", "收集进程/镜像模块证据失败：" + traceback.format_exc())
            clean = {}
            if isinstance(diag, dict):
                clean = {k: v for k, v in diag.items()
                         if k not in ("text", "excerpt", "tail")}
            (out / "diag.json").write_text(
                json.dumps({"version": APP_VERSION, "code": self._exit_label(code),
                            "code_raw": int(code), "attempt": attempt,
                            "nvidia": bool(getattr(self, "_launch_is_nvidia", False)),
                            "relay": getattr(self, "_nvidia_relay", ""),
                            "other_instances": getattr(self, "_launch_other_instances", []),
                            "diag": clean}, ensure_ascii=False, indent=2),
                encoding="utf-8")
            excerpt = (diag or {}).get("excerpt") if isinstance(diag, dict) else ""
            (out / "stack.txt").write_text(str(excerpt or ""), encoding="utf-8")
            cfg = self.cfg
            def scrub(obj):
                if isinstance(obj, dict):
                    return {k: scrub(v) for k, v in obj.items()
                            if not any(s in str(k).lower() for s in
                                       ("password", "token", "secret", "cookie",
                                        "license", "machine", "account", "key"))}
                if isinstance(obj, list):
                    return [scrub(x) for x in obj]
                return obj
            (out / "config_redacted.json").write_text(
                json.dumps(scrub(cfg), ensure_ascii=False, indent=2), encoding="utf-8")
            sysinfo = (f"{BRAND_NAME} {APP_VERSION}\n"
                       f"code={code} ({self._exit_label(code)})\n"
                       f"nvidia={getattr(self, '_launch_is_nvidia', False)} "
                       f"relay={getattr(self, '_nvidia_relay', '')}\n"
                       f"game={getattr(game, 'name', '')}\n"
                       f"dir={getattr(game, 'dir', '')}\n"
                       f"python={sys.version}\n")
            (out / "system.txt").write_text(sysinfo, encoding="utf-8")
            return str(out)
        except Exception as e:
            self.log(f"写诊断包失败：{e}", "warn")
            return None

    def _crash_evidence(self, limit: int = 20) -> str:
        """从本次 victory 日志里摘出异常行、寄存器和调用栈（只读尾部，自动认编码）。"""
        path = getattr(self, "_last_run_log", None)
        if not path:
            return ""
        diag = parse_victory_log(path)
        if diag.get("excerpt"):
            return diag["excerpt"]
        lines = (diag.get("text") or "").splitlines()
        return "\n".join(lines[-limit:]) if lines else ""

    @staticmethod
    def _is_stack_overrun(code) -> bool:
        """0xC0000409 / STATUS_STACK_BUFFER_OVERRUN；也可能是 fail-fast abort。"""
        try:
            return (int(code) & 0xFFFFFFFF) == 0xC0000409
        except Exception:
            return False

    def _disable_internal_fg_for_crash(self):
        """崩溃后只保留外部插帧；内部 MFG/FSR3/dlssg_sm86 全部关掉。"""
        try:
            g = normalize_graphics(self.cfg.get("graphics"))
            g["framegen"] = 0
            g["dlssg_sm86"] = False
            self.cfg["graphics"] = g
            tune = normalize_rtx_tune(self.cfg.get("rtx_tune"))
            tune["fg_mode"] = "off"
            tune["fsr3_fg"] = False
            self.cfg["rtx_tune"] = tune
            self.cfg["rtx_compat"] = False
            ext = fg.normalize_external(self.cfg.get("external_fg"))
            # 崩溃后不再自动把 LSFG 打开；LSFG 只保留用户原先
            # 手动选择的状态。自动保底会让用户看到“设置自己变了”。
            self.cfg["external_fg"] = ext
            core.write_f1_settings(self.data_root, core.f1_env_for_mode("off", 0, "1440"))
            save_json(self.cfg_path, self.cfg)
            try:
                self.save_cfg(quiet=True)
            except Exception:
                pass
            try:
                self.g = g
            except Exception:
                pass
            self.log("崩溃保护：内部帧生成已关闭"
                     + ("；外部 LSFG 保留你原先手动选择的 2×。"
                        if ext.get("mode") == "lsfg" else "。"), "dim")
        except Exception:
            LOG.write("ERR", "崩溃保护写配置失败：" + traceback.format_exc())

    def _write_crash_diag(self, code, diag, where: str = "") -> str:
        """导出可追溯的 0xC0000409 诊断包；不伪造异常栈。"""
        stamp = now_stamp()
        out = self.root_dir / f"V{APP_VERSION}_crash_{stamp}.json"
        data = {
            "version": APP_VERSION,
            "at": stamp,
            "where": where,
            "exit": classify_exit_code(code),
            "diag": diag or {},
            "last_run_log": str(getattr(self, "_last_run_log", "") or ""),
            "config": self.cfg,
            "fg_status": {},
            "wer_dumps": [],
            "crash_logs": [],
            "note": ("Windows fail-fast 常没有用户态异常栈；这里记录退出码、"
                     "现场配置、WER/CrashDumps 和引擎崩溃日志，供后续用 WinDbg/Procdump 复现。"),
        }
        try:
            st = self._xemfg_status_path()
            if Path(st).is_file():
                data["fg_status"] = load_json(Path(st), {})
        except Exception:
            pass
        # WER / CrashDumps 只列最近 2 小时、名字含 victory 的条目，避免扫爆盘。
        try:
            import time
            cutoff = time.time() - 7200
            roots = [
                Path(os.environ.get("LOCALAPPDATA", "")) / "CrashDumps",
                Path(os.environ.get("ProgramData", r"C:\ProgramData")) /
                "Microsoft" / "Windows" / "WER" / "ReportArchive",
                Path(os.environ.get("ProgramData", r"C:\ProgramData")) /
                "Microsoft" / "Windows" / "WER" / "ReportQueue",
            ]
            for root in roots:
                if not root.is_dir():
                    continue
                for p in root.rglob("*victory*"):
                    try:
                        if p.is_file() and p.stat().st_mtime >= cutoff:
                            data["wer_dumps"].append(
                                {"path": str(p), "size": p.stat().st_size,
                                 "mtime": time.strftime(
                                     "%Y-%m-%d %H:%M:%S", time.localtime(p.stat().st_mtime))})
                    except Exception:
                        continue
                    if len(data["wer_dumps"]) >= 40:
                        break
        except Exception:
            pass
        try:
            for p in [
                Path(os.environ.get("LOCALAPPDATA", "")) / "victory" / "data" /
                "7952987A" / "crashes.log",
                *list((Path(os.environ.get("LOCALAPPDATA", "")) / "victory" / "data" /
                       "7952987A" / "temp").glob("*.crash.log"))[-5:],
            ]:
                if p.is_file():
                    data["crash_logs"].append(
                        {"path": str(p), "tail": p.read_text(
                            encoding="utf-8", errors="replace")[-4000:]})
        except Exception:
            pass
        try:
            save_json(out, data)
            self.log(f"0xC0000409 诊断包：{out}", "warn")
        except Exception:
            LOG.write("ERR", "写 0xC0000409 诊断包失败：" + traceback.format_exc())
        return str(out)

    @staticmethod
    def _is_access_violation(code) -> bool:
        try:
            return (int(code) & 0xFFFFFFFF) == 0xC0000005
        except Exception:
            return False

    @staticmethod
    def _exit_label(code) -> str:
        """退出码统一成“有符号十进制 + 十六进制 + 常见含义”，别再只丢一个 1。"""
        return classify_exit_code(code)["text"]

    def _open_exit_handle(self, pid: int):
        """打开游戏进程句柄；进程退出后仍能用 GetExitCodeProcess 读到真实退出码。

        没设 restype，ctypes 默认按 c_int 返回 —— x64 下句柄被截成 32 位，
        CloseHandle 关的是野句柄，进程监控实际上是“碰巧能用”。这里统一声明原型。
        """
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            # SYNCHRONIZE | PROCESS_QUERY_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION
            h = k32.OpenProcess(0x00100000 | 0x0400 | 0x1000, False, int(pid))
            return h or None
        except Exception:
            return None

    @staticmethod
    def _proc_entries():
        """返回当前进程快照 [(pid, ppid, exe 名小写)]，不依赖 psutil。"""
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]

            k32 = ctypes.windll.kernel32
            k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32FirstW.restype = wintypes.BOOL
            k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32NextW.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL

            snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
            try:
                snap_i = int(snap)
            except Exception:
                snap_i = 0
            if not snap_i or snap_i == -1 or (snap_i & 0xFFFFFFFFFFFFFFFF) == 0xFFFFFFFFFFFFFFFF:
                return []
            rows = []
            try:
                ent = PROCESSENTRY32W()
                ent.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                if k32.Process32FirstW(snap, ctypes.byref(ent)):
                    while True:
                        rows.append((int(ent.th32ProcessID), int(ent.th32ParentProcessID),
                                     str(ent.szExeFile).lower()))
                        if not k32.Process32NextW(snap, ctypes.byref(ent)):
                            break
            finally:
                k32.CloseHandle(snap)
            return rows
        except Exception:
            return []

    @staticmethod
    def _terminate_pid(pid: int) -> bool:
        """结束本次启动的进程树；只用于“黑屏 15 秒后安全模式重试”。"""
        try:
            if not pid:
                return False
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(int(pid))],
                           capture_output=True, text=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return True
        except Exception:
            return False

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        try:
            return any(int(row[0]) == int(pid) for row in App._proc_entries())
        except Exception:
            return False

    def _find_game_pid(self, game_name: str, before: set) -> int:
        """找本次启动新出现的游戏进程；优先父进程是移植层，其次按同名新 PID。"""
        if not game_name:
            return 0
        rows = self._proc_entries()
        cands = [(pid, ppid) for pid, ppid, name in rows
                 if name == game_name and pid not in before]
        if not cands:
            return 0
        wrapper = getattr(self, "_launch_wrapper_pid", 0)
        if wrapper:
            for pid, ppid in cands:
                if ppid == wrapper:
                    return pid
        return cands[0][0]

    def _find_new_pid(self, name: str, before: set, parent_pid: int = 0) -> int:
        """找本次启动新出现的同名进程；优先父 PID 精确匹配。

        F1 菜单切帧生成后，victory.exe 会自己再拉起一个 victory.exe，命令行
        仍指向原 session。旧逻辑只找 game_scarlett_master.exe，完全漏掉它。
        Windows 进程表即使父进程已退出仍保留原 PPID，所以 parent_pid 匹配
        足以锁定 PID 13208 这类子进程。
        """
        name = str(name or "").strip().lower()
        if not name:
            return 0
        rows = self._proc_entries()
        cands = [(pid, ppid) for pid, ppid, exe in rows
                 if exe == name and pid not in before
                 and pid != os.getpid()]
        if not cands:
            return 0
        if parent_pid:
            for pid, ppid in cands:
                if int(ppid) == int(parent_pid):
                    return int(pid)
        return int(cands[0][0])

    def destroy(self):
        self._closing = True
        self._stop_save_watcher()
        try:
            LOG.flush()
        except Exception:
            pass
        try:
            super().destroy()
        except Exception:
            pass

    def report_callback_exception(self, exc, val, tb):
        """Tk 回调里抛异常时，至少写进日志并在界面上说一声。

        遇到这类异常只是往 stderr 打一行（打包成无控制台后完全看不到），
        用户只会觉得“点了没反应”。这里统一收口。
        """
        text = "".join(traceback.format_exception(exc, val, tb))
        LOG.write("ERR", "界面回调异常：\n" + text)
        try:
            self.log("界面回调异常（已写入日志）：" + str(val).replace("\n", " ")[:200], "err")
        except Exception:
            pass


    # 更新











    # 存档

    def _save_dir(self) -> Path:
        return saves_root(self.data_root, TITLE_IDS[0])

    def _save_lib(self):
        lib = getattr(self, "_save_lib_obj", None)
        if lib is not None:
            return lib
        with self._save_lib_lock:
            lib = getattr(self, "_save_lib_obj", None)
            if lib is None:
                # 默认槽可能复制整个存档目录，不能在 UI 线程构造时做；
                # 交给 overview() 在后台补建。
                lib = save_library.SaveLibrary(self.data_root, TITLE_IDS[0],
                                               ensure_default=False)
                self._save_lib_obj = lib
        return lib

    def _reset_save_state(self):
        """用户数据根变了：停旧监听、丢旧库和缓存，下一次刷新按新根重建。"""
        self._stop_save_watcher()
        with self._save_lib_lock:
            self._save_lib_obj = None
        self._save_last = None
        self._save_dirty = False

    def _save_note(self, text: str, colour=None):
        note = getattr(self, "save_lib_note", None)
        if note is None:
            return
        try:
            note.configure(text=str(text), fg=colour or TXT3)
        except tk.TclError:
            pass

    def _run_save_bg(self, work, done=None, error=None, note: str = ""):
        """存档专用后台任务：不与全盘扫描抢 run_bg 的唯一 worker。

        同一时间只允许一个写操作（切槽/导入/注入/删除），避免两个线程
        同时改 active 目录。读操作走 _refresh_save 自己的线程。
        """
        if not self._save_op_lock.acquire(blocking=False):
            self._save_note("另一个存档操作还在进行，请等它完成。", GOLD)
            return False
        if note:
            self._save_note(note, GOLD)

        def fail(exc):
            self._save_note(f"操作失败：{exc}", RED)
            self.log(f"存档操作失败：{exc}", "err")
            if error is not None:
                error(exc)
            else:
                messagebox.showerror("存档操作失败", str(exc), parent=self)

        def runner():
            try:
                result = work()
            except Exception as exc:
                LOG.write("ERR", "存档后台任务失败\n" + traceback.format_exc())
                self.ui(lambda exc=exc: fail(exc))
                return
            finally:
                self._save_op_lock.release()
            if done is not None:
                self.ui(lambda: done(result))

        threading.Thread(target=runner, daemon=True, name="save-op").start()
        return True

    def _refresh_save(self, auto: bool = False):
        """后台扫描 + 解析，UI 线程只更新控件。

        旧实现直接在 Tk 回调里 os.walk 所有槽并解析每个 SAVE；存档一多
        就整窗卡住。现在同一时间只允许一个快照任务，期间的新请求合并成
        一次补刷，且旧结果不会覆盖新结果。
        """
        if not hasattr(self, "save_labels"):
            return
        if getattr(self, "_closing", False):
            return
        with self._save_refresh_lock:
            if self._save_refresh_busy:
                self._save_refresh_pending = True
                return
            self._save_refresh_busy = True
            self._save_refresh_seq += 1
            seq = self._save_refresh_seq
        if auto:
            self._save_note("检测到存档变动，正在刷新…", GOLD)
        elif not self._save_last:
            self._save_note("正在后台读取存档…", GOLD)

        def fail(exc):
            try:
                if seq == self._save_refresh_seq:
                    self._save_note(f"存档库读取失败：{exc}", RED)
                    self.log(f"存档库读取失败：{exc}", "err")
            finally:
                self._finish_save_refresh(seq)

        def runner():
            try:
                view = self._save_lib().overview()
            except Exception as exc:
                LOG.write("ERR", "存档页刷新失败\n" + traceback.format_exc())
                self.ui(lambda exc=exc: fail(exc))
                return
            self.ui(lambda: self._apply_save_overview(view, seq))

        threading.Thread(target=runner, daemon=True, name="save-refresh").start()

    def _finish_save_refresh(self, seq: int):
        with self._save_refresh_lock:
            if seq == self._save_refresh_seq:
                self._save_refresh_busy = False
            pending = self._save_refresh_pending
            self._save_refresh_pending = False
        if pending and not getattr(self, "_closing", False):
            self.after(20, self._refresh_save)

    def _apply_save_overview(self, view: dict, seq: int):
        try:
            if seq != self._save_refresh_seq or getattr(self, "_closing", False):
                return
            view = view or {}
            self._save_last = view
            files = int(view.get("files") or 0)
            total = int(view.get("bytes") or 0)
            d = self._save_dir()
            labels = self.save_labels
            labels["path"].configure(text=str(d), fg=TXT2)
            labels["files"].configure(text=f"{files} 个（{human_size(total)}）",
                                       fg=GREEN if files else RED)
            labels["size"].configure(text=human_size(total), fg=TXT2)
            if hasattr(self, "data_path_lbl"):
                suffix = f"（{files} 个存档文件）" if files else "（当前还没有存档）"
                try:
                    self.data_path_lbl.configure(
                        text=f"用户数据目录：{self.data_root}{suffix}", fg=TXT2)
                except Exception:
                    pass
            slots = list(view.get("slots") or [])
            cur = next((s for s in slots if s.get("selected")), None)
            # “章节”显示当前活动存档，不是槽里的旧快照；游戏刚写入时
            # 这里必须跟着变，否则用户看到的是上一次启动前的进度。
            latest = view.get("active") or (cur or {}).get("latest") or {}
            chapter = str(latest.get("title") or "").strip() or (cur or {}).get("label") or "（空）"
            pct = latest.get("progress")
            if pct is not None:
                chapter += f" · {float(pct):.1f}%"
            labels["slots"].configure(text=chapter, fg=TXT2)
            prev_slot = None
            try:
                idx = self.save_slot_list.curselection()
                if idx:
                    prev_slot = self.save_slot_rows[int(idx[0])].get("slot")
            except Exception:
                prev_slot = None
            self._render_save_slots(slots, keep_slot=prev_slot)
            if hasattr(self, "save_watch_note"):
                self.save_watch_note.configure(
                    text=f"自动检测：已开启 · 上次刷新 {time.strftime('%H:%M:%S')}", fg=TXT3)
        finally:
            self._finish_save_refresh(seq)

    def _render_save_slots(self, slots=None, keep_slot=None):
        widget = getattr(self, "save_slot_list", None)
        if widget is None:
            return
        if slots is None:
            # 兼容旧调用：不回到 UI 线程同步扫描；有缓存先画缓存。
            if self._save_last:
                slots = list(self._save_last.get("slots") or [])
            else:
                self._save_note("正在后台读取存档…", GOLD)
                self._refresh_save()
                return
        self.save_slot_rows = slots
        widget.delete(0, "end")
        for s in slots:
            latest = s.get("latest") or {}
            name = str(s.get("label") or "存档")
            if s.get("selected"):
                name = "● " + name
            chapter = str(latest.get("title") or "").strip()
            pct = latest.get("progress")
            if pct is not None:
                chapter = f"{chapter} {float(pct):.0f}%" if chapter else f"{float(pct):.0f}%"
            when = ""
            try:
                if latest.get("stamp"):
                    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(latest["stamp"])))
            except Exception:
                when = ""
            line = f"{name:<18}  {chapter or '—':<20}  {when:<16}  {human_size(int(s.get('size') or 0))}"
            widget.insert("end", line)
            if s.get("selected"):
                widget.itemconfig("end", foreground=GOLD)
        if keep_slot:
            try:
                for i, s in enumerate(slots):
                    if s.get("slot") == keep_slot:
                        widget.selection_clear(0, "end")
                        widget.selection_set(i)
                        widget.activate(i)
                        widget.see(i)
                        break
            except Exception:
                pass
        if hasattr(self, "save_lib_note"):
            self.save_lib_note.configure(
                text=f"{len(slots)} 个槽 · 双击载入 · 当前：{next((s.get('label') for s in slots if s.get('selected')), '—')}",
                fg=TXT3)

    def _ensure_save_watcher(self):
        if getattr(self, "_save_watcher", None) is not None:
            return
        try:
            from save_watch import SaveChangeWatcher
            watcher = SaveChangeWatcher(self.data_root, TITLE_IDS[0],
                                        self._on_save_changed, interval=2.0)
            watcher.start()
            self._save_watcher = watcher
        except Exception as exc:
            LOG.write("ERR", "启动存档自动检测失败\n" + traceback.format_exc())
            if hasattr(self, "save_watch_note"):
                self.save_watch_note.configure(text=f"自动检测启动失败：{exc}", fg=RED)

    def _stop_save_watcher(self):
        watcher = getattr(self, "_save_watcher", None)
        if watcher is not None:
            try:
                watcher.stop()
            except Exception:
                pass
        self._save_watcher = None

    def _on_save_changed(self, signature):
        """监听线程回调：只投递 UI 任务，不在这里碰 Tk。

        监听器从主界面构建起就常驻；离开存档页也会记 dirty，回到页面时
        go('save') 的刷新不会再被“只在存档页才刷新”的旧逻辑漏掉。
        """
        self._save_dirty = True
        if getattr(self, "_page", None) == "save":
            self.ui(lambda: self._refresh_save(auto=True))


    def _save_slot_selected(self):
        widget = getattr(self, "save_slot_list", None)
        if widget is None or not self.save_slot_rows:
            return None
        try:
            idx = widget.curselection()
            if not idx:
                return None
            return self.save_slot_rows[int(idx[0])]
        except Exception:
            return None

    def save_slot_load(self):
        row = self._save_slot_selected()
        if not row:
            messagebox.showinfo("存档库", "先选中一个存档槽。", parent=self)
            return
        if not messagebox.askyesno(
                "载入存档槽",
                f"把「{row.get('label')}」载入为当前存档？\n\n"
                "当前存档会先自动备份到 data/_backup/，失败会回滚。\n"
                "如果游戏正在运行，请先退出游戏。", parent=self):
            return

        def work():
            return self._save_lib().switch(row["slot"])

        def done(res):
            self._refresh_save()
            self.log(f"已载入存档槽：{row.get('label')}（备份：{res.get('backup') or '无'}）", "ok")
            messagebox.showinfo("存档已载入", "当前存档已切换。下次启动游戏即可继续这个进度。",
                                parent=self)

        self._run_save_bg(work, done, note="正在后台载入存档槽…")

    def _save_lib_error(self, title: str, exc):
        self._refresh_save()
        self._save_note(f"{title}：{exc}", RED)
        self.log(f"{title}：{exc}", "err")
        messagebox.showerror(title, str(exc), parent=self)

    def save_slot_snapshot(self):
        name = simpledialog.askstring("新建快照", "给这个存档槽起个备注（可留空）：", parent=self)
        if name is None:
            return

        def work():
            return self._save_lib().snapshot(name or "")

        def done(sid):
            self._refresh_save()
            self.log(f"已新建存档快照：{sid[:8]}…", "ok")

        self._run_save_bg(work, done, note="正在后台复制当前存档…")

    def save_slot_import(self):
        p = filedialog.askopenfilename(title="导入存档 ZIP", filetypes=[("存档 ZIP", "*.zip")])
        if not p:
            return
        last = [0.0]

        def progress(stage, done, total):
            now = time.monotonic()
            if done < total and now - last[0] < 0.2:
                return
            last[0] = now
            pct = f" {done * 100 // total}%" if total else ""
            self.ui(lambda: self._save_note(f"{stage}{pct}（{done}/{total} 字节）", GOLD))

        def work():
            return self._save_lib().import_zip(Path(p), Path(p).stem, progress=progress)

        def done(sid):
            self._refresh_save()
            self.log(f"存档 ZIP 已导入为新槽：{Path(p).name}", "ok")
            messagebox.showinfo("导入完成", "已作为新槽导入；需要时点“载入选中槽”应用。", parent=self)

        self._run_save_bg(work, done, error=lambda e: self._save_lib_error("导入失败", e),
                          note="正在后台校验并导入 ZIP…")

    def save_slot_export(self):
        row = self._save_slot_selected()
        if not row:
            messagebox.showinfo("存档库", "先选中一个存档槽。", parent=self)
            return
        safe = re.sub(r'[\\/:*?"<>|]+', "_", str(row.get("label") or "存档"))[:40]
        p = filedialog.asksaveasfilename(title="导出存档槽", defaultextension=".zip",
                                         initialfile=f"{safe}.zip",
                                         filetypes=[("存档 ZIP", "*.zip")])
        if not p:
            return

        def work():
            return self._save_lib().export(row["slot"], Path(p))

        def done(path):
            self._refresh_save()
            self.log(f"存档槽已导出：{path}", "ok")
            messagebox.showinfo("导出完成", str(path), parent=self)

        self._run_save_bg(work, done, error=lambda e: self._save_lib_error("导出失败", e),
                          note="正在后台打包 ZIP…")

    def save_slot_rename(self):
        row = self._save_slot_selected()
        if not row:
            messagebox.showinfo("存档库", "先选中一个存档槽。", parent=self)
            return
        name = simpledialog.askstring("修改备注", "新的备注：", initialvalue=str(row.get("label") or ""),
                                      parent=self)
        if name is None:
            return
        try:
            self._save_lib().rename(row["slot"], name)
            self._refresh_save()
        except Exception as e:
            self._save_lib_error("改备注失败", e)

    def save_slot_delete(self):
        row = self._save_slot_selected()
        if not row:
            messagebox.showinfo("存档库", "先选中一个存档槽。", parent=self)
            return
        if row.get("slot") == save_library.DEFAULT:
            messagebox.showwarning("不能删除", "默认槽是本机快照，不能删除。可以新建/导入其它槽。",
                                   parent=self)
            return
        if not messagebox.askyesno("删除存档槽",
                                   f"删除「{row.get('label')}」？\n\n只删这个槽的副本，"
                                   "当前正在使用的存档不会动。", parent=self):
            return

        def work():
            return self._save_lib().delete(row["slot"])

        def done(_res):
            self._refresh_save()
            self.log(f"已删除存档槽：{row.get('label')}", "dim")

        self._run_save_bg(work, done, note="正在后台删除存档槽…")

    def _do_inject(self, source: Path, label: str, cleanup: Path | None = None):
        def work():
            return inject_save(source, self.root_dir, TITLE_IDS[0], lambda s: self.log(s))

        def finish_cleanup():
            if cleanup is not None:
                shutil.rmtree(cleanup, ignore_errors=True)

        def done(res):
            finish_cleanup()
            self._refresh_save()
            if not res:
                return
            self.log(f"{label} 注入完成：{res['files']} 个文件，{human_size(res['bytes'])}", "ok")
            messagebox.showinfo("注入完成",
                                f"{res['files']} 个文件，{human_size(res['bytes'])}。\n"
                                f"旧存档备份：{res['backup'] or '（之前是空的，没备份）'}", parent=self)

        def fail(exc):
            finish_cleanup()
            self._save_lib_error("注入失败", exc)

        started = self._run_save_bg(work, done, error=fail, note="正在后台注入存档…")
        if not started:
            finish_cleanup()
        return started

    def import_save_folder(self):
        p = filedialog.askdirectory(title="选择存档文件夹（里面是 0009… 那种存档位目录）")
        if not p:
            return
        src = Path(p)

        def work():
            inv = save_inventory(src)
            return {"files": inv["files"], "bytes": inv["bytes"], "src": str(src)}

        def done(res):
            if not res or not res.get("files"):
                messagebox.showwarning("空文件夹", "这个目录里没找到存档文件。", parent=self)
                return
            if not messagebox.askyesno("确认注入",
                                       f"把 {src.name} 里的 {res['files']} 个文件注入到存档目录？\n"
                                       "现有存档会先整目录备份。", parent=self):
                return
            self._do_inject(src, "文件夹")

        self._run_save_bg(work, done, error=lambda e: self._save_lib_error("读取文件夹失败", e),
                          note="正在后台统计文件夹…")

    def import_save_zip(self):
        p = filedialog.askopenfilename(title="选择存档 zip", filetypes=[("zip", "*.zip")])
        if not p:
            return
        tmp = Path(tempfile.mkdtemp(prefix="victory_save_"))

        def work():
            try:
                core.safe_extract_zip(Path(p), tmp)
                src = core.find_saves_payload(tmp)
                inv = save_inventory(src)
                if not inv["files"]:
                    raise RuntimeError("zip 里没有存档文件")
                return {"tmp": str(tmp), "src": str(src),
                        "files": inv["files"], "bytes": inv["bytes"]}
            except Exception:
                shutil.rmtree(tmp, ignore_errors=True)
                raise

        def done(res):
            if not res:
                return
            src = Path(res["src"])
            if not messagebox.askyesno("确认注入",
                                       f"从 zip 解出 {res['files']} 个文件"
                                       f"（{human_size(res['bytes'])}），注入到当前存档？\n"
                                       "现有存档会先整目录备份。", parent=self):
                shutil.rmtree(tmp, ignore_errors=True)
                self._save_note("已取消 zip 导入。", TXT3)
                return
            self._do_inject(src, "zip", cleanup=tmp)

        def fail(exc):
            shutil.rmtree(tmp, ignore_errors=True)
            self._save_lib_error("导入失败", exc)

        started = self._run_save_bg(work, done, error=fail,
                                    note="正在后台解压并检查 ZIP…")
        if not started:
            shutil.rmtree(tmp, ignore_errors=True)

    def backup_save(self):
        src = self._save_dir()

        def work():
            if not save_inventory(src)["files"]:
                raise RuntimeError("当前存档目录是空的，没东西可备份。")
            dst = self.data_root / "data" / "_backup" / f"{TITLE_IDS[0]}-{now_stamp()}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(long_path(src), long_path(dst))
            return dst

        def done(dst):
            self.log(f"已备份到 {dst}", "ok")
            messagebox.showinfo("备份完成", str(dst), parent=self)

        self._run_save_bg(work, done, error=lambda e: self._save_lib_error("备份失败", e),
                          note="正在后台备份当前存档…")

    def export_save(self):
        src = self._save_dir()
        p = filedialog.asksaveasfilename(title="导出存档", defaultextension=".zip",
                                         initialfile=f"saves-{now_stamp()}.zip",
                                         filetypes=[("存档 ZIP", "*.zip")])
        if not p:
            return

        def work():
            if not save_inventory(src)["files"]:
                raise RuntimeError("当前存档目录是空的。")
            zip_dir(src, Path(p))
            return Path(p)

        def done(path):
            self.log(f"已导出 {path}（{human_size(Path(path).stat().st_size)}）", "ok")
            messagebox.showinfo("导出完成", str(path), parent=self)

        self._run_save_bg(work, done, error=lambda e: self._save_lib_error("导出失败", e),
                          note="正在后台打包当前存档…")

    # 键位

    def _game_keys(self) -> dict:
        """返回唯一真源规范化后的完整键位；开火/瞄准固定使用鼠标。"""
        game, _notes = core.normalize_game_keys(self.keys.get("game"), legacy=False)
        return game

    def write_keys_file(self, game_keys=None) -> Optional[Path]:
        try:
            game = dict(game_keys or self._game_keys())
            errors = core.validate_game_keys(game)
            if errors:
                raise ValueError("键位校验失败：" + "；".join(errors))
            d = app_dir() / "keys"
            d.mkdir(parents=True, exist_ok=True)
            p = d / "victory_keys.txt"
            lines = ["# Victory 键位清单（人类可读；引擎不读这个文件）",
                     "# 动作\t真实手柄输入\t实际按键"]
            for k, spec in core.GAME_BINDINGS.items():
                lines.append(f"{k}\t{spec['engine']}\t{game[k]}")
            m = self.cfg.get("mouse", {}) or {}
            lines.append("MOUSE_RIGHT=" + ("1" if m.get("enabled") else "0"))
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            # 引擎只读这个数值 keymap；它与上面的界面清单来自同一份 game。
            ep = d / "victory-keymap.txt"
            ep.write_text(core.engine_keymap_text(game, bool(m.get("enabled"))), encoding="utf-8")
            return ep
        except Exception:
            LOG.write("ERR", traceback.format_exc())
            return None

    def write_prompts_file(self, game_keys=None) -> tuple[Optional[Path], list[str]]:
        """写出 HUD 实际使用的绑定审计清单，不再生成旧的同宽字形替换表。"""
        try:
            game = dict(game_keys or self._game_keys())
            d = app_dir() / "keys"
            d.mkdir(parents=True, exist_ok=True)
            p = d / "victory_hud_bindings.txt"
            bindings = game_key_prompts.normalize_bindings(game)
            lines = ["# HUD 动作\t游戏内键帽\t启动器动作\t真实手柄输入"]
            for action, spec in core.GAME_BINDINGS.items():
                if "hud" not in spec:
                    continue
                token = ("INPUT_" + spec["hud"]).encode()
                cap = bindings.get(token, b"").decode("ascii", "replace")
                lines.append(f"{spec['hud']}\t{cap}\t{action}\t{spec['engine']}")
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return p, []
        except Exception:
            LOG.write("ERR", traceback.format_exc())
            return None, []

    def save_keys(self):
        game = self._game_keys()
        game.update({k: VK_DISPLAY_REV.get(v.get(), v.get()) for k, v in self.gk_vars.items()})
        errors = core.validate_game_keys(game)
        if errors:
            messagebox.showerror("键位没有保存", "\n".join(errors) +
                                 "\n\n请给每个动作设置一个不同且引擎能接收的键。", parent=self)
            return
        self.keys["hotkeys"] = {k: v.get() for k, v in self.hk_vars.items()}
        self.keys["game"] = game
        self.keys["pass_env"] = True
        self.keys["schema"] = 38
        if save_json(app_dir() / "keymap.json", self.keys):
            p = self.write_keys_file(game)
            prompts, warnings = self.write_prompts_file(game)
            if not p or not prompts:
                messagebox.showerror("键位文件写入失败", "已停止把这套键位用于启动；请查看日志。",
                                     parent=self)
                return
            self.log(f"键位已保存：引擎映射 {p}；HUD 绑定 {prompts}；24 动作 / 16 图标一致。", "ok")
            for warning in warnings:
                self.log(warning, "warn")
            self._rebind()
            self.save_mouse(quiet=True)

    def save_mouse(self, quiet: bool = False):
        m = self.cfg.setdefault("mouse", {})
        m["enabled"] = bool(self.var_mouse_enabled.get())
        m["toggle"] = bool(self.var_mouse_toggle.get())
        try:
            m["sens"] = round(min(5.0, max(0.005, float(self.var_mouse_sens.get()))), 3)
        except Exception:
            m["sens"] = 0.080
        try:
            m["menu_sens"] = round(min(5.0, max(0.02, float(self.var_mouse_menu_sens.get()))), 3)
        except Exception:
            m["menu_sens"] = 0.200
        m["kbm_gta"] = bool(self.var_mouse_kbm.get())
        m["pc_keycaps"] = bool(getattr(self, "var_pc_keycaps", None).get()
                               if getattr(self, "var_pc_keycaps", None) is not None else True)
        m["unlock_hotkey"] = str(self.var_unlock_hotkey.get() or "F10")
        obj = getattr(self, "_global_hk_obj", None)
        if obj is not None:
            m["global_unlock"] = bool(obj.active)
        else:
            m.setdefault("global_unlock", False)
        # 新输入层还有两个默认值，写进配置便于以后排障/远程改。
        m.setdefault("hide", True)
        m.setdefault("rate", True)
        save_json(app_dir() / "config.json", self.cfg)
        self._mirror_data()
        if not quiet:
            self.log(f"鼠标/键位设置已保存：鼠标 {'开' if m['enabled'] else '关'}，"
                     f"GTA 键位 {'开' if m['kbm_gta'] else '关'}，"
                     f"PC 键帽 {'开' if m['pc_keycaps'] else '关'}，"
                     f"相机 {m['sens']:.3f} / 菜单 {m['menu_sens']:.3f}。", "ok")

    # 全局解锁鼠标锁定
    def _unlock_key_value(self) -> str:
        var = getattr(self, "var_unlock_hotkey", None)
        if var is not None:
            try:
                return str(var.get() or "F10")
            except Exception:
                pass
        return str((self.cfg.get("mouse") or {}).get("unlock_hotkey") or "F10")

    def _global_hk_obj_get(self):
        obj = getattr(self, "_global_hk_obj", None)
        if obj is None:
            obj = global_hotkey.GlobalHotkey(self._global_unlock_cb)
            self._global_hk_obj = obj
        return obj

    def _global_unlock_cb(self):
        if getattr(self, "_closing", False):
            return
        try:
            self.ui(self._do_global_unlock)
        except Exception:
            pass

    def _do_global_unlock(self):
        if getattr(self, "_closing", False):
            return
        try:
            # 先释放光标/裁剪，再把启动器切到前台；游戏失去前台后会停止
            # captured_mouse_delta 的居中/回写，拖动启动器就不会被不断重置。
            pid = int(getattr(self, "_game_pid", 0) or 0)
            game_hwnd = mouse_unlock.find_window(pid) if pid else 0
            self.log(f"F10 解锁目标：game_pid={pid} hwnd={game_hwnd}", "dim")
            res = mouse_unlock.release_mouse()
            try:
                self.deiconify()
                self.attributes("-topmost", True)
                self.lift()
                self.focus_force()
                mouse_unlock.force_foreground(self.winfo_toplevel().winfo_id())
                self.after(8000, lambda: self._drop_unlock_topmost())
            except Exception:
                pass
            mouse_unlock.start_hold(
                self.winfo_toplevel().winfo_id(), game_hwnd=game_hwnd, seconds=8.0,
                stop_event=getattr(self, "_unlock_stop", None))
            self.log("全局解锁鼠标：" + res.get("text", "已执行")
                     + ("；已切回启动器，点游戏画面即可恢复。" if game_hwnd else ""), "ok")
            if hasattr(self, "global_hk_lbl"):
                self.global_hk_lbl.configure(
                    text=("已解锁：" + ("光标可见" if res.get("cursor_visible") else "光标仍隐藏")
                          + ("；点游戏恢复" if game_hwnd else "")),
                    fg=GREEN)
        except Exception as exc:
            self.log("全局解锁鼠标失败：" + str(exc), "err")

    def _drop_unlock_topmost(self):
        try:
            self.attributes("-topmost", False)
        except Exception:
            pass

    def _unlock_key_changed(self):
        m = self.cfg.setdefault("mouse", {})
        key = str(self.var_unlock_hotkey.get() or "F10")
        m["unlock_hotkey"] = key
        save_json(app_dir() / "config.json", self.cfg)
        if self._global_hk_obj_get().active:
            self._apply_global_unlock(True, quiet=True)

    def _toggle_global_unlock(self):
        if self._global_hk_obj_get().active:
            self._apply_global_unlock(False)
        else:
            self._apply_global_unlock(True)

    def _apply_global_unlock(self, enable: bool, quiet: bool = False):
        m = self.cfg.setdefault("mouse", {})
        key = self._unlock_key_value()
        m["unlock_hotkey"] = key
        obj = self._global_hk_obj_get()
        if not enable:
            obj.unregister()
            m["global_unlock"] = False
            m["unlock_migrated_1912"] = True
            save_json(app_dir() / "config.json", self.cfg)
            try:
                self.global_hk_btn.label("启用全局解锁")
                self.global_hk_btn.theme("secondary")
                self.global_hk_lbl.configure(text="未启用", fg=TXT3)
            except Exception:
                pass
            if not quiet:
                self.log("全局解锁鼠标热键已停用。", "dim")
            return
        # 启动器自己的 F5-F8 也是按键；如果用户选同一个键，聚焦启动器时会
        # 同时触发两个动作。这是真实冲突，不允许静默注册。
        used = {str(v).upper() for v in (self.cfg.get("hotkeys") or {}).values()}
        if key.upper() in used:
            m["global_unlock"] = False
            save_json(app_dir() / "config.json", self.cfg)
            msg = f"{key} 已是启动器内快捷键（启动/更新/存档/检测），请换一个 F1-F12"
            try:
                self.global_hk_lbl.configure(text=msg, fg=GOLD)
                self.global_hk_btn.label("启用全局解锁")
                self.global_hk_btn.theme("secondary")
            except Exception:
                pass
            self.log(msg, "warn")
            return
        ok, note = obj.register(key, self._global_unlock_cb)
        m["global_unlock"] = bool(ok)
        save_json(app_dir() / "config.json", self.cfg)
        try:
            if ok:
                self.global_hk_btn.label("停用全局解锁")
                self.global_hk_btn.theme("gold")
                self.global_hk_lbl.configure(text=f"已注册 {key}（全局）", fg=GREEN)
            else:
                self.global_hk_btn.label("启用全局解锁")
                self.global_hk_btn.theme("secondary")
                self.global_hk_lbl.configure(text=note, fg=RED)
        except Exception:
            pass
        self.log(note, "ok" if ok else "warn")

    def _restore_global_unlock(self):
        m = self.cfg.get("mouse") or {}
        # 旧配置没有 global_unlock 字段（现场 E:\启动器\config.json 就是），
        # 按默认开启处理，否则用户从没打开过键位页时 F10 永远不会注册。
        # 旧版默认写的是 false；V1.9.12 首次迁移时纠正一次，之后用户点“停用”
        # 写的 false 会保留（unlock_migrated_1912=true）。
        if not m.get("global_unlock"):
            if m.get("unlock_migrated_1912"):
                return
            m["global_unlock"] = True
            m["unlock_migrated_1912"] = True
            self.cfg.setdefault("mouse", m)
            save_json(app_dir() / "config.json", self.cfg)
        else:
            m.setdefault("unlock_migrated_1912", True)
        if os.environ.get("VICTORY_NO_GLOBAL_HOTKEY") == "1":
            return
        try:
            key = str(m.get("unlock_hotkey") or "F10")
            var = getattr(self, "var_unlock_hotkey", None)
            if var is not None:
                var.set(key)
        except Exception:
            pass
        self._apply_global_unlock(True, quiet=True)

    def mouse_install(self):
        """1.9.1 不再替换层；保留此方法只做兼容提示，避免旧配置/快捷键调用崩。"""
        messagebox.showinfo(
            "不需要再安装鼠标层",
            "鼠标输入已编进运行时，直接勾选“启用鼠标视角”并保存即可。\n"
            "不会再复制 victory.exe，因此不会出现点一下鼠标适配就黑屏。",
            parent=self)

    def mouse_restore(self):
        """修复旧版“安装鼠标版层”留下的覆盖：恢复 bin 下最近一次备份。"""
        bin_dir = self._runtime_bin_root()
        try:
            baks = sorted(bin_dir.glob("victory.exe.bak-*"), key=lambda p: p.stat().st_mtime,
                          reverse=True)
            if not baks:
                messagebox.showinfo("没有旧备份",
                                    "bin 下没有 victory.exe.bak-*。\n"
                                    "V1.9.1 的启动器不会覆盖层，当前 bin/victory.exe 就是原版。",
                                    parent=self)
                return
            dst = bin_dir / "victory.exe"
            if dst.is_file():
                shutil.copy2(dst, dst.with_name(f"victory.exe.bak-{now_stamp()}"))
            shutil.copy2(baks[0], dst)
            self.log(f"已恢复旧版误覆盖的原层：{baks[0].name}", "ok")
            messagebox.showinfo("恢复完成",
                                "已恢复最近一次备份的 victory.exe。\n"
                                "之后不要再点旧版的“安装鼠标版层”。", parent=self)
        except Exception as e:
            LOG.write("ERR", traceback.format_exc())
            messagebox.showerror("恢复失败", str(e), parent=self)

    def _rebind(self):
        for name in ("launch", "check", "save"):
            key = self.keys.get("hotkeys", {}).get(name, core.DEFAULT_KEYS["hotkeys"][name])
            try:
                self.bind_all(f"<{key}>", lambda e: None)
            except Exception:
                pass
        self._bind_hotkeys()

    def reset_keys(self):
        if not messagebox.askyesno("恢复默认", "把所有键位恢复成默认？", parent=self):
            return
        self.keys = json.loads(json.dumps(core.DEFAULT_KEYS))
        for k, v in self.hk_vars.items():
            v.set(self.keys["hotkeys"][k])
        for k, v in self.gk_vars.items():
            v.set(VK_DISPLAY.get(self.keys["game"][k], self.keys["game"][k]))
        self.save_keys()

    # 设置

    def clear_cache(self):
        cache = runtime_cache_root(self.root_dir, self._cache_layer())
        if not cache.exists():
            messagebox.showinfo("没有缓存", "cache 目录不存在。", parent=self)
            return
        size = sum(p.stat().st_size for p in cache.rglob("*") if p.is_file()) if cache.exists() else 0
        if not messagebox.askyesno("清空缓存",
                                   f"要删掉 {cache}\n（{human_size(size)}，着色器预热结果）？\n"
                                   "下次进游戏会重新编译，会卡一阵。", parent=self):
            return
        try:
            shutil.rmtree(long_path(cache), ignore_errors=True)
            self.log(f"已清空缓存（{human_size(size)}）", "ok")
        except Exception as e:
            messagebox.showerror("清空失败", str(e), parent=self)

    # 收尾

    def _smoke_done(self):
        print("SMOKE OK")
        try:
            d = app_dir() / "logs"
            d.mkdir(parents=True, exist_ok=True)
            (d / "smoke_result.txt").write_text(
                f"SMOKE OK\nversion={APP_VERSION}\ntime={time.strftime('%Y-%m-%d %H:%M:%S')}\n",
                encoding="utf-8")
        except Exception:
            LOG.write("WARN", "写 smoke_result 失败：" + traceback.format_exc())
        self.destroy()

    def _snap(self, path):
        try:
            import time as _t
            from PIL import ImageGrab
            self.lift()
            try:
                self.attributes("-topmost", True)
            except Exception:
                pass
            self.update()
            _t.sleep(0.45)
            self.update()
            x, y = self.winfo_rootx(), self.winfo_rooty()
            w, h = self.winfo_width(), self.winfo_height()
            ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(path)
            print(f"SNAP OK {path}")
        except Exception:
            LOG.write("ERR", traceback.format_exc())
        self.after(150, self.destroy)


_PAYLOAD_READY = threading.Event()
_PAYLOAD_LOCK = threading.Lock()
_PAYLOAD_STARTED = [False]


def _payload_extract():
    try:
        src_root = payload_source_dir()
        if not src_root:
            LOG.write("WARN", "没有内置 payload_bin，跳过释放运行库。")
            return
        res = repair_runtime(app_dir(), src_root)
        if res.get("manifest_hit"):
            LOG.write("INFO", "内置运行库已是最新（清单命中），跳过释放。")
        elif res.get("failed"):
            LOG.write("ERR", "释放内置运行库有失败项：" +
                      "；".join(f"{k}:{v}" for k, v in res["failed"]))
        else:
            LOG.write("INFO", f"内置运行库就绪：补 {res.get('copied', 0)}，"
                              f"跳过 {res.get('skipped', 0)}。")
    except Exception:
        LOG.write("WARN", "释放内置游戏层失败：" + traceback.format_exc())
    finally:
        _PAYLOAD_READY.set()


def prepare_portable_payload(wait: bool = True) -> None:
    """单文件版首次/修复启动时，把内嵌的 bin 层释放到 exe 同目录。

    默认后台释放，窗口先出来，不再让首启白屏等 100MB 解压；
    实际要读 bin 的地方（环境检测/启动/自检）先 wait_payload()。
    """
    with _PAYLOAD_LOCK:
        if _PAYLOAD_STARTED[0]:
            if wait:
                _PAYLOAD_READY.wait(30.0)
            return
        _PAYLOAD_STARTED[0] = True
    if wait:
        _payload_extract()
        return
    threading.Thread(target=_payload_extract, daemon=True).start()


def payload_ready() -> bool:
    # 没有启动过释放线程（源码运行、测试、旧版调用路径）时不存在“等待中”，
    # 必须立即返回 True。旧实现只看 Event，会让首扫永远循环在“正在准备
    # 内置运行库”，日志被同一句刷满，界面也一直停在准备状态。
    if not _PAYLOAD_STARTED[0]:
        return True
    return _PAYLOAD_READY.is_set()


def wait_payload(timeout: float = 30.0) -> bool:
    # 与 payload_ready() 同一说法：没有启动过释放线程时不存在等待，
    # 立即返回 True，避免源码运行/测试路径白等 30 秒。
    if not _PAYLOAD_STARTED[0]:
        return True
    return _PAYLOAD_READY.wait(timeout)


def _profile_has_real_settings(saves: Path) -> bool:
    """saves/<user>/<guid>/SettingsProfileSettings~hash 是否存在。

    真实档案的 SettingsProfileSettings 是目录（带 ~hash），不是单文件；
    只扫 saves 一层会永远判空，进而把种子补进真实档案。
    """
    try:
        saves = Path(saves)
        if not saves.is_dir():
            return False
        # 兼容旧测试/旧档案：SettingsProfileSettings 直接放在 saves 下
        if any(saves.glob("SettingsProfileSettings*")):
            return True
        for user_dir in saves.iterdir():
            if not user_dir.is_dir():
                continue
            if any(user_dir.glob("SettingsProfileSettings*")):
                return True
            for guid_dir in user_dir.iterdir():
                if not guid_dir.is_dir():
                    continue
                try:
                    if any(guid_dir.glob("SettingsProfileSettings*")):
                        return True
                except Exception:
                    continue
    except Exception:
        return False
    return False


def profile_status(data_root: Path) -> dict:
    """返回档案状态，供启动前硬门禁判断，避免把“种子缺失”当“已修好”。"""
    try:
        root = Path(data_root) / "data"
        saves = root / TITLE_IDS[0] / "saves"
        if getattr(sys, "frozen", False):
            src = Path(getattr(sys, "_MEIPASS", "")) / "assets" / "seed_profile.zip"
        else:
            src = Path(__file__).resolve().parent / "assets" / "seed_profile.zip"
        # 先看真实档案：老玩家本地已有 SettingsProfileSettings 时，种子包缺失
        # 也不该把启动挡下来，只有空档案才真的需要种子。
        if _profile_has_real_settings(saves):
            return {"state": "real", "ok": True, "saves": str(saves),
                    "seed": str(src), "text": "已检测到真实档案"}
        if not src.is_file():
            return {"state": "missing_seed", "ok": False, "saves": str(saves),
                    "seed": str(src), "text": "种子档案 seed_profile.zip 缺失"}
        return {"state": "empty", "ok": True, "saves": str(saves),
                "seed": str(src), "text": "空档案或半套种子"}
    except Exception as e:
        return {"state": "error", "ok": False, "saves": "", "seed": "",
                "text": f"档案状态检查失败：{e}"}


def prepare_default_profile(data_root: Path, repair: bool = False) -> bool:
    """空用户目录/半套种子时播种一份能通过 XUser 初始化的 7952987A 档案。

    实机崩溃链：XUserAddAsync 成功 -> 游戏读玩家档案 -> 空档案返回空指针
    -> 读 +0x68 触发 0xc0000005 -> 游戏 Breakpad 断点 -> 退出码 0x80000003。

    V1.9.8-fix：旧版“saves 里有任意文件就完全不补”会把半套种子（比如只有
    1~3 个文件）留到游戏里继续断点；旧版 repair=True 又会给真实玩家档案硬塞
    11 个种子，导致标题退出码 1。现在按 SettingsProfileSettings 判定：
      · 有它 = 真实玩家档案，任何模式下都不补种；
      · 没有它 = 空/半套种子，首次启动也补齐缺失文件；
      · 已有文件永不覆盖。
    """
    try:
        title = TITLE_IDS[0]
        root = Path(data_root) / "data"
        saves = root / title / "saves"
        if getattr(sys, "frozen", False):
            src = Path(getattr(sys, "_MEIPASS", "")) / "assets" / "seed_profile.zip"
        else:
            src = Path(__file__).resolve().parent / "assets" / "seed_profile.zip"
        # 真实玩家档案一定带 SettingsProfileSettings，可能在
        # saves/用户/GUID/SettingsProfileSettings~hash/ 里，先判它再谈播种。
        if _profile_has_real_settings(saves):
            return False
        if not src.is_file():
            LOG.write("WARN", f"种子档案缺失：{src}；空档案机器无法自愈")
            return False
        with zipfile.ZipFile(src) as z:
            entries = [i for i in z.infolist() if not i.is_dir()]
            names = {Path(i.filename).name.lower() for i in entries}
            added = 0
            for info in entries:
                rel = Path(info.filename)
                if rel.is_absolute() or ".." in rel.parts:
                    LOG.write("WARN", f"种子档案含非法路径，已跳过：{info.filename}")
                    continue
                dest = root / rel
                if dest.exists():
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as fsrc, open(dest, "wb") as fdst:
                    shutil.copyfileobj(fsrc, fdst)
                added += 1
        LOG.write("INFO", f"缺失档案已补齐：{added} 个文件 -> {saves}（种子 {len(names)} 项）")
        return added > 0
    except Exception:
        LOG.write("WARN", "播种默认档案失败：" + traceback.format_exc())
        return False


def selftest() -> int:
    """不弹窗的自检：运行库三元组、PE 解析、配置往返、日志分类。

    返回 0 表示这条链是健康的；1 表示有致命项（缺 exe / 缺 D3D12 核心 /
    PE 读不出来）。打包后可以直接在干净目录跑一遍验证 payload 释放。
    """
    try:
        # cmd/管道默认是 GBK，中文摘要会乱码；统一成 UTF-8 输出
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    root = portable_root()
    info = core.Locator(load_json(app_dir() / "config.json", DEFAULT_CFG),
                        lambda s: None).locate(deep=False)
    bin_exe = core.resolve_runtime_exe(root) or (root / "bin" / "victory.exe")
    core_dll = bin_exe.parent / "D3D12" / "D3D12Core.dll"
    rt = runtime_layer_report(root, exe_path=bin_exe)
    pe = pe_info(bin_exe) if bin_exe.is_file() else {}
    cfg_path = app_dir() / "config.json"
    cfg_before = load_json(cfg_path, {"probe": 0})
    cfg_roundtrip = save_json(cfg_path.with_name("config.selftest.json"), cfg_before) \
        and load_json(cfg_path.with_name("config.selftest.json"), {}) == cfg_before
    try:
        cfg_path.with_name("config.selftest.json").unlink()
    except Exception:
        pass
    checks = {
        "bin_exe": bin_exe.is_file(),
        "bin_exe_is_pe": bool(pe.get("ok")),
        "core_dll_or_not_needed": (not rt.get("needs_agility_dll")) or core_dll.is_file(),
        "core_version_readable": (not core_dll.is_file()) or bool(rt["core"].get("version")),
        "vcruntime": bool(rt.get("vcruntime")),
        "cache_writable": bool(rt.get("cache_writable")),
        "config_roundtrip": bool(cfg_roundtrip),
        "payload_source": str(payload_source_dir() or ""),
    }
    # 键帽修补、存档库、成就、环境检测四个模块必须能起来。
    try:
        checks["prompt_bindings"] = (not core.validate_game_keys(core.DEFAULT_KEYS.get("game") or {})
                                      and len(game_key_prompts.normalize_bindings(
                                          core.DEFAULT_KEYS.get("game") or {})) >= 16)
        checks["prompt_font_api"] = hasattr(game_key_prompts, "create_copy")
        checks["save_library_api"] = hasattr(save_library, "SaveLibrary")
        checks["achievement_catalog"] = len(achievements.AchievementBook(root).catalog) >= 50
        env = envcheck.check(None, root, app_dir())
        checks["envcheck_rows"] = len(env.get("rows") or []) >= 5
    except Exception as e:
        checks["v196_modules"] = f"ERROR: {e}"[:160]
    try:
        if bin_exe.is_file():
            probe = core.probe_shader_cli(bin_exe, timeout=5.0)
        else:
            probe = {}
        checks["shader_cli_translate"] = bool(probe.get("translate"))
    except Exception:
        checks["shader_cli_translate"] = False
    result = {
        "app_version": APP_VERSION,
        "app_dir": str(app_dir()),
        "portable_root": str(root),
        "game_dir": str(info.dir) if info.dir else None,
        "exe": str(info.exe) if info.exe else None,
        "has_body": info.has_body,
        "missing": info.missing,
        "bin_exe": bin_exe.is_file(),
        "bin_exe_size": bin_exe.stat().st_size if bin_exe.is_file() else 0,
        "core_dll": core_dll.is_file(),
        "core_version": dll_version(core_dll) if core_dll.is_file() else "",
        "agility_exports": has_agility_exports(bin_exe) if bin_exe.is_file() else False,
        "layer_kind": rt.get("exe", {}).get("kind"),
        "runtime_ok": rt.get("ok"),
        "runtime_summary": rt.get("summary"),
        "problems": rt.get("problems"),
        "checks": checks,
        "layer": str(load_json(cfg_path, {}).get("layer") or NVIDIA_LAYER_ID),
        "repo_dir": str(root / "repo_branches"),
        "saves": save_inventory(saves_root(root)),
        "python": sys.version.split()[0],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    essential = (checks["bin_exe"] and checks["bin_exe_is_pe"]
                 and checks["core_dll_or_not_needed"] and checks["vcruntime"])
    return 0 if essential else 1


def main() -> int:
    if "--selftest" in sys.argv:
        prepare_portable_payload(wait=True)
        return selftest()
    prepare_portable_payload(wait=False)
    smoke = "--smoke" in sys.argv
    if smoke:
        # --smoke 只验证界面能不能建起来，不能读写用户真实配置。
        # 以前它用控件默认值建窗、退出时把默认值落盘，看起来像“启动器自己改画质”。
        # 这里把 app_dir 整体指到临时目录，读写都在那里，进程退出即弃。
        try:
            import tempfile
            core._APP_DIR = Path(tempfile.mkdtemp(prefix="victory_smoke_"))
        except Exception:
            pass
    if os.name == "nt":
        try:
            import ctypes
            ctypes.WinDLL("shell32").SetCurrentProcessExplicitAppUserModelID(
                ctypes.c_wchar_p("Victory.Launcher.1"))
        except Exception:
            pass
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            k32.CreateMutexW.restype = wintypes.HANDLE
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR,
                                        wintypes.LPCWSTR, wintypes.UINT]
            u32.MessageBoxW.restype = ctypes.c_int

            def _force_foreground(hwnd, show: bool = True) -> None:
                """最小化在托盘里的窗口也能拉起来：先恢复，再借前台线程输入权。"""
                try:
                    if show:
                        u32.ShowWindow(hwnd, 9)          # SW_RESTORE
                        u32.ShowWindow(hwnd, 5)          # SW_SHOW
                    fg = u32.GetForegroundWindow()
                    cur = u32.GetWindowThreadProcessId(fg, None)
                    tgt = u32.GetWindowThreadProcessId(hwnd, None)
                    attached = False
                    if cur and tgt and cur != tgt:
                        attached = bool(u32.AttachThreadInput(cur, tgt, True))
                    u32.SetForegroundWindow(hwnd)
                    u32.BringWindowToTop(hwnd)
                    if attached:
                        u32.AttachThreadInput(cur, tgt, False)
                except Exception:
                    pass

            def activate_existing() -> bool:
                """把已经运行的窗口拉回前台（标题随版本号变，按前缀 + 窗口类匹配）。"""
                try:
                    u32.FindWindowW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
                    u32.FindWindowW.restype = wintypes.HWND
                    u32.EnumWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
                    u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, ctypes.c_int]
                    u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
                    u32.GetWindowThreadProcessId.restype = wintypes.DWORD
                    u32.GetForegroundWindow.restype = wintypes.HWND
                    u32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
                    u32.IsWindowVisible.argtypes = [wintypes.HWND]
                    u32.IsWindowVisible.restype = wintypes.BOOL
                    found = []

                    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
                    def cb(h, _l):
                        # 托盘隐藏/最小化的窗口 IsWindowVisible=False，旧版在这里
                        # 直接跳过，导致“明明已经在运行，却永远拉不起来”。
                        buf = ctypes.create_unicode_buffer(512)
                        u32.GetWindowTextW(h, buf, 512)
                        title = buf.value
                        low = title.lower()
                        if not low.startswith("victory"):
                            return True
                        # 弹幕浮层/诊断浮层也是 Tk 顶层，不能把调色板当主窗口。
                        if any(w in low for w in ("弹幕", "overlay", "浮层", " dm")):
                            return True
                        cls = ctypes.create_unicode_buffer(256)
                        u32.GetClassNameW(h, cls, 256)
                        # Tk 顶层窗口类是 TkTopLevel；标题形如 "VIctory 启动器 V1.9.8"
                        if "Tk" in cls.value or low.startswith("victory"):
                            visible = bool(u32.IsWindowVisible(h))
                            found.append((h, visible, title))
                        return True

                    u32.EnumWindows(cb, 0)
                    if not found:
                        return False
                    # 只挑可见窗口；全隐藏（托盘）时才允许 ShowWindow 拉起来。
                    visible_found = [it for it in found if it[1]]
                    pool = visible_found or found
                    hwnd = pool[0][0]
                    for h, _vis, title in pool:
                        if APP_VERSION in title:
                            hwnd = h
                            break
                    # 只有“一个可见窗口都没有”（托盘隐藏）时才允许 ShowWindow。
                    _force_foreground(hwnd, show=not visible_found)
                    return True
                except Exception:
                    return False

            scope = (os.environ.get("VICTORY_INSTANCE_SCOPE") or "").strip()
            suffix = ("_" + scope) if scope else ""
            ctypes.set_last_error(0)
            h = k32.CreateMutexW(None, False,
                                 "Local\\VictoryLauncher_SingleInstance_v4" + suffix)
            if ctypes.get_last_error() == 183:
                # 不再预先过滤 IsWindowVisible：托盘隐藏的窗口也要能拉起来。
                shown = activate_existing()
                if not shown:
                    # deiconify + 前台聚焦需要一点时间，给一次短暂重试机会。
                    time.sleep(0.45)
                    shown = activate_existing()
                if not shown:
                    u32.MessageBoxW(
                        None, "VIctory 启动器已经在运行。\n\n"
                              "已尝试把它切到前台。若没有出现，请在任务栏或右下角"
                              "托盘里找到“VIctory 启动器”图标，右键选择“显示启动器”。",
                        "VIctory 启动器", 0x00000040)
                return 0
            globals()["_VICTORY_MUTEX"] = h
            # 再申请一个 Global 互斥锁。Local\ 只在当前用户会话有效，
            # 管理员/普通权限各开一个实例时仍会同时写同一份 config.json；
            # Global 创建失败（无权限）就退回 Local，不阻塞启动。
            try:
                ctypes.set_last_error(0)
                hg = k32.CreateMutexW(None, False,
                                      "Global\\VictoryLauncher_SingleInstance_v5" + suffix)
                if ctypes.get_last_error() == 183:
                    if not activate_existing():
                        time.sleep(0.45)
                        activate_existing()
                    u32.MessageBoxW(
                        None, "VIctory 启动器已经在另一个 Windows 用户会话"
                              "或管理员权限下运行。\n\n"
                              "请先关闭那个会话里的启动器，避免同时写 config.json。",
                        "VIctory 启动器", 0x00000040)
                    return 0
                globals()["_VICTORY_MUTEX_GLOBAL"] = hg
            except Exception:
                pass
        except Exception:
            pass
    try:
        if os.name == "nt":
            try:
                import ctypes
                # 优先 Per-Monitor V2，125%/150% 下 GetCursorPos /
                # GetWindowRect / SetWindowPos 才在同一物理坐标系，拖动不漂。
                try:
                    if not ctypes.windll.user32.SetProcessDpiAwarenessContext(-4):
                        raise RuntimeError("SetProcessDpiAwarenessContext failed")
                except Exception:
                    try:
                        ctypes.windll.shcore.SetProcessDpiAwareness(2)
                    except Exception:
                        ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                try:
                    import ctypes
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass
        app = App(smoke=smoke)
        if "--test-show" in sys.argv:
            # 内部测试钩子：直接把主窗口显示出来，便于验证单实例/托盘唤醒；
            # 正常用户不会传这个参数。
            app.after(120, app.deiconify)
        for a in sys.argv:
            if a.startswith("--page="):
                name = a.split("=", 1)[1]
                app.after(160, lambda n=name: app.go(n))
            if a.startswith("--snap="):
                target = a.split("=", 1)[1]
                delay = 9000 if "--page=hw" in sys.argv else 3200
                app.after(delay, lambda p=target: app._snap(p))
            if a.startswith("--snap-page="):
                # 内部截图钩子：等首屏稳定后再切页面，避免 _enter_launcher
                # 在 3 秒内把 --page 又切回“启动游戏”。
                target_page = a.split("=", 1)[1]
                app.after(1800, lambda n=target_page: app.go(n))
        if "--run-hw" in sys.argv:
            # 仅用于自动验收：等启动扫描任务结束后跑一次硬件+环境深度体检。
            app.after(3800, app.run_hw)
        if "--auto-launch" in sys.argv:
            # 仅内部真实验收：首屏稳定后直接走和按钮相同的 _launch_now，
            # 不绕过任何环境检查/预热/全屏/鼠标下发。
            def _auto_launch():
                info = getattr(app, "info", None)
                if info is None or not getattr(info, "exe", None):
                    app.after(1000, _auto_launch)
                    return
                app._launch_now(info)
            app.after(4000, _auto_launch)
        if "--warm-demo" in sys.argv:
            app.after(600, lambda: app._warm_gate(lambda: app.log("DEMO：确认后继续启动", "ok")))
            app.after(7000, app.destroy) if "--warm-demo-keep" not in sys.argv else None
        for a in sys.argv:
            if a.startswith("--snap-dialog="):
                target = a.split("=", 1)[1]

                def _snap_dlg(p=target):
                    d = getattr(app, "_warm_dialog", None)
                    if d is None:
                        print("NO DIALOG")
                        app.destroy()
                        return
                    try:
                        import time as _t
                        from PIL import ImageGrab
                        app.deiconify()
                        app.lift()
                        app.attributes("-topmost", True)
                        d.lift()
                        d.attributes("-topmost", True)
                        d.update()
                        _t.sleep(0.4)
                        d.update()
                        x, y = d.winfo_rootx(), d.winfo_rooty()
                        w, h = d.winfo_width(), d.winfo_height()
                        ImageGrab.grab(bbox=(x - 8, y - 8, x + w + 8, y + h + 8)).save(p)
                        print(f"SNAP OK {p}")
                    except Exception:
                        LOG.write("ERR", traceback.format_exc())
                    app.after(120, app.destroy)

                app.after(2200, _snap_dlg)
        app.mainloop()
    except Exception:
        LOG.write("ERR", traceback.format_exc())
        try:
            messagebox.showerror("启动器崩溃", traceback.format_exc(limit=4))
        except Exception:
            print(traceback.format_exc())
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


