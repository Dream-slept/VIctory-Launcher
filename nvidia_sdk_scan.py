#!/usr/bin/env python3
# coding: utf8
"""NVIDIA Streamline/DLSS 组件扫描器（V1.9.9）。

设计目标：
· 不依赖固定目录，兼容用户把 nvidia-sdk 放在游戏目录、旧目录、AppData 的情况；
· 中文、空格、括号、emoji、UNC、超长路径都能扫；
· 不把 .part / 32 位 / 0 字节 / 假 PE 当成完整组件；
· 后台可取消，有扫描目录上限和硬超时，不阻塞 Tk 主线程。
"""
from __future__ import annotations

import os
import struct
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

NVIDIA_SDK_DLLS = (
    "sl.interposer.dll", "sl.common.dll", "sl.dlss.dll", "sl.dlss_g.dll",
    "sl.reflex.dll", "sl.pcl.dll", "nvngx_dlss.dll", "nvngx_dlssg.dll",
)
DLL_LOWER = {n.lower(): n for n in NVIDIA_SDK_DLLS}
MIN_DLL_SIZE = 64 * 1024          # 真实组件都远大于此；0 字节/半包直接排除
MAX_SCAN_DIRS = 60000
SKIP_DIRS = {
    "windows", "winsxs", "system32", "syswow64", "$recycle.bin", "recovery",
    "node_modules", ".git", ".svn", "__pycache__", "programdata\\microsoft",
    "appdata\\local\\temp", "appdata\\local\\packages",
}
# 中文系统/常见用户目录名不做大小写折叠，只用于快速跳过明显无关的系统树。
SCAN_HINT_NAMES = {
    "nvidia", "nvidia-sdk", "streamline", "bin", "x64", "victory", "victory-nvidia",
    "启动器", "游戏", "gta", "gta6", "vicitory",
}


def _long_path(p: str | Path) -> str:
    s = str(p)
    if os.name != "nt" or s.startswith("\\\\?\\"):
        return s
    s = os.path.abspath(os.path.expanduser(s))
    if len(s) < 240:
        return s
    if s.startswith("\\\\"):
        return "\\\\?\\UNC\\" + s[2:]
    return "\\\\?\\" + s


def _norm(p: str | Path) -> str:
    try:
        return os.path.normcase(os.path.abspath(os.path.expanduser(str(p))))
    except Exception:
        return os.path.normcase(str(p))


def pe_machine(path: str | Path) -> int:
    """返回 PE machine；0 表示不是有效 PE/读失败。"""
    try:
        with open(_long_path(path), "rb") as f:
            head = f.read(0x40)
            if head[:2] != b"MZ":
                return 0
            off = struct.unpack_from("<I", head, 0x3C)[0]
            f.seek(off)
            pe = f.read(6)
            if len(pe) < 6 or pe[:4] != b"PE\0\0":
                return 0
            return struct.unpack_from("<H", pe, 4)[0]
    except Exception:
        return 0


def is_x64_dll(path: str | Path, min_size: int = MIN_DLL_SIZE) -> bool:
    try:
        p = Path(path)
        if not p.is_file():
            return False
        if p.name.lower().endswith((".part", ".tmp", ".download")):
            return False
        if p.stat().st_size < min_size:
            return False
        return pe_machine(p) == 0x8664
    except Exception:
        return False


def _safe_scandir(path: str | Path):
    try:
        return os.scandir(_long_path(path))
    except Exception:
        return None


def dir_status(sdk_dir: str | Path) -> dict:
    """检查一个 bin/x64 目录；大小写不敏感，返回真实文件名。"""
    d = Path(sdk_dir)
    found, missing, invalid = [], [], []
    try:
        names = {}
        it = _safe_scandir(d)
        if it is None:
            return {"dir": str(d), "count": 0, "found": [], "missing": list(NVIDIA_SDK_DLLS),
                    "invalid": [], "ok": False, "reason": "目录不可读"}
        with it:
            for e in it:
                try:
                    if e.is_file():
                        names[e.name.lower()] = e.name
                except Exception:
                    continue
        for low, want in DLL_LOWER.items():
            name = names.get(low)
            if not name:
                missing.append(want)
                continue
            p = d / name
            if is_x64_dll(p):
                found.append(str(p))
            else:
                missing.append(want)
                invalid.append(str(p))
        return {"dir": str(d), "count": len(found), "found": found,
                "missing": missing, "invalid": invalid, "ok": len(found) == len(NVIDIA_SDK_DLLS),
                "reason": "" if len(found) == len(NVIDIA_SDK_DLLS) else
                (f"缺 {len(missing)} 个 DLL" if missing else "DLL 不是 x64 或已损坏")}
    except Exception as e:
        return {"dir": str(d), "count": 0, "found": [], "missing": list(NVIDIA_SDK_DLLS),
                "invalid": [], "ok": False, "reason": str(e)}


def _candidate_paths(roots: Iterable[str | Path]) -> list[Path]:
    """由根目录派生常见的 SDK 路径（只做字符串拼接，不访问磁盘）。"""
    out = []
    for root in roots:
        if not root:
            continue
        r = Path(root)
        out.extend([
            r / "nvidia-sdk" / "Streamline" / "bin" / "x64",
            r / "nvidia-sdk" / "bin" / "x64",
            r / "Streamline" / "bin" / "x64",
            r / "bin" / "nvidia",
            r / "bin" / "x64",
        ])
    return out


def _fixed_drives() -> list[str]:
    if os.name != "nt":
        return []
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [f"{chr(65 + i)}:\\" for i in range(26) if mask & (1 << i)]
    except Exception:
        return []


def scan_known_dirs(paths: Iterable[str | Path]) -> dict:
    """V2.1.2：只查明确已知目录，毫秒级返回，不再靠全盘扫描猜。

    每个 path 既检查自身（通常是 ...\\Streamline\\bin\\x64），也检查由它派生
    的常见 nvidia-sdk 布局。全部目录都不可读时返回 ok=False，但不抛异常。
    """
    t0 = time.time()
    queue: list[Path] = []
    for raw in paths:
        if not raw:
            continue
        p = Path(raw)
        queue.append(p)
        queue.extend(_candidate_paths([p]))
    candidates: list[dict] = []
    errors: list[dict] = []
    seen: set[str] = set()
    scanned = 0
    for d in queue:
        key = _norm(d)
        if key in seen:
            continue
        seen.add(key)
        try:
            if not d.is_dir():
                continue
            scanned += 1
            st = dir_status(d)
            if st.get("count") or st.get("missing") != list(NVIDIA_SDK_DLLS):
                candidates.append(st)
        except Exception as e:
            errors.append({"dir": str(d), "error": str(e)})
    complete = sorted([c for c in candidates if c.get("ok")],
                      key=lambda c: (len(str(c["dir"])), str(c["dir"]).lower()))
    partial = sorted([c for c in candidates if not c.get("ok")],
                     key=lambda c: (-int(c.get("count") or 0), c["dir"].lower()))
    best = complete[0] if complete else (partial[0] if partial else None)
    miss = best.get("missing") if best else None
    return {"ok": bool(complete), "dir": best.get("dir") if best else "",
            "count": int(best.get("count") or 0) if best else 0,
            "missing": list(miss) if miss is not None else list(NVIDIA_SDK_DLLS),
            "candidates": candidates, "complete": complete, "partial": partial,
            "scanned_dirs": scanned, "errors": errors[-30:],
            "elapsed": round(time.time() - t0, 4), "timeout": False,
            "stage": "known"}


def scan_nvidia_sdk(roots: Optional[Iterable[str | Path]] = None,
                    game_dir: Optional[str | Path] = None,
                    deep: bool = True,
                    timeout: float = 60.0,
                    cancel: Optional[object] = None,
                    progress: Optional[Callable[[int, str], None]] = None,
                    max_dirs: int = MAX_SCAN_DIRS) -> dict:
    """扫描 NVIDIA SDK。

    roots: 额外根（启动器根、data_root、app_dir、_MEIPASS 等）
    game_dir: 游戏目录
    deep: False 只查已知路径；True 增加固定盘有界扫描
    cancel: threading.Event 兼容对象（有 is_set()）
    返回候选、最佳目录、缺失详情；不抛出磁盘异常。
    """
    t0 = time.time()

    def stopped() -> bool:
        return bool(cancel is not None and getattr(cancel, "is_set", lambda: False)()) \
            or (time.time() - t0) > timeout

    base_roots = []
    for x in (roots or []):
        if x:
            base_roots.append(Path(x))
    if game_dir:
        base_roots.append(Path(game_dir))
    env = os.environ.get("VICTORY_NVIDIA_SDK") or os.environ.get("NVIDIA_SDK_DIR")
    if env:
        base_roots.append(Path(env))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        base_roots.extend([Path(local) / "victory", Path(local) / "Victory",
                           Path(local) / "NVIDIA"])
    appdata = os.environ.get("APPDATA")
    if appdata:
        base_roots.append(Path(appdata) / "victory")

    seen_dirs: set[str] = set()
    candidates: list[dict] = []
    errors: list[dict] = []
    scanned = 0
    queue: list[tuple[Path, int]] = []
    for root in base_roots:
        queue.append((root, 0))
        for c in _candidate_paths([root]):
            queue.append((c, 99))       # 已知候选直接查，不受深度限制

    # 固定盘：只从盘符根开始，跳过系统目录；深度受限，避免全盘 I/O 失控。
    if deep:
        for drv in _fixed_drives():
            queue.append((Path(drv), 0))

    while queue:
        if stopped() or scanned >= max_dirs:
            break
        d, depth = queue.pop(0)
        key = _norm(d)
        if key in seen_dirs:
            continue
        seen_dirs.add(key)
        if depth < 99 and any(part.lower() in SKIP_DIRS for part in Path(d).parts):
            continue
        # 只对“可能是组件目录”的路径做状态检查；已知候选也检查。
        base = Path(d).name.lower()
        if base in ("x64", "nvidia") or "streamline" in str(d).lower() or depth >= 99:
            try:
                st = dir_status(d)
                scanned += 1
                if progress and (scanned % 25 == 0 or st.get("ok")):
                    progress(scanned, str(d))
                if st.get("count") or st.get("missing") != list(NVIDIA_SDK_DLLS):
                    candidates.append(st)
            except Exception as e:
                errors.append({"dir": str(d), "error": str(e)})
        if depth >= 8:
            continue
        it = _safe_scandir(d)
        if it is None:
            if depth < 3:
                errors.append({"dir": str(d), "error": "不可读/权限不足"})
            continue
        try:
            with it:
                for e in it:
                    try:
                        if not e.is_dir(follow_symlinks=False):
                            continue
                        name = e.name.lower()
                        if name in SKIP_DIRS or name.startswith("."):
                            continue
                        # 只有“固定盘根目录”才限制下钻到常见目录；用户给的
                        # 根/游戏目录必须允许进入它的子目录（常见是
                        # 游戏包（完整）\nvidia-sdk\...，不能因为文件夹叫
                        # “游戏 (X)”就跳过）。
                        try:
                            drive_root = (len(Path(d).parts) <= 1 and bool(Path(d).anchor))
                        except Exception:
                            drive_root = False
                        if drive_root and name not in SCAN_HINT_NAMES \
                                and name not in ("users", "program files", "program files (x86)",
                                                 "programdata", "games", "steamlibrary",
                                                 "epic games", "xboxgames", "gog games"):
                            continue
                        queue.append((Path(e.path), depth + 1))
                    except Exception as ex:
                        errors.append({"dir": getattr(e, "path", str(d)), "error": str(ex)})
        except Exception as e:
            errors.append({"dir": str(d), "error": str(e)})

    # 去重，完整优先；同一路径只留一条。
    uniq = {}
    for c in candidates:
        uniq[_norm(c["dir"])] = c
    candidates = list(uniq.values())
    complete = sorted([c for c in candidates if c.get("ok")],
                      key=lambda c: (len(str(c["dir"])), str(c["dir"]).lower()))
    partial = sorted([c for c in candidates if not c.get("ok")],
                     key=lambda c: (-int(c.get("count") or 0), c["dir"].lower()))
    best = complete[0] if complete else (partial[0] if partial else None)
    miss = best.get("missing") if best else None
    return {"ok": bool(complete), "dir": best.get("dir") if best else "",
            "count": int(best.get("count") or 0) if best else 0,
            # 完整时 missing 是空列表，不能用 or 回退成“全部 DLL”。
            "missing": list(miss) if miss is not None else list(NVIDIA_SDK_DLLS),
            "candidates": candidates, "complete": complete, "partial": partial,
            "scanned_dirs": scanned, "errors": errors[-30:],
            "elapsed": round(time.time() - t0, 2), "timeout": stopped()}


def count_in_dir(sdk_dir: str | Path) -> int:
    return int(dir_status(sdk_dir).get("count") or 0)
