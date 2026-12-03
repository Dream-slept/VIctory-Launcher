# coding: utf8
"""V1.9.44：AMD FidelityFX/FSR 组件分级扫描。

规则与 DLSS 一致：先查启动器/游戏目录的固定候选，找不到再做有上限的全盘
保底。只认两个官方 DLL 的 SHA-256，避免把同名但损坏/旧版的 DLL 当成可用。
扫描在后台线程执行，不阻塞 Tk 主线程。
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

FSR_FILES = {
    "amd_fidelityfx_loader_dx12.dll":
        "e2191d3c0828be45eb8affd4e3ec0378f2293adc345b772a7170edcf3b021ecb",
    "amd_fidelityfx_framegeneration_dx12.dll":
        "e6843252f58b0341a0d80f6a20bc0d840643ee95bc48c22cac08745344577bb6",
}

_SKIP_NAMES = {
    "windows", "$recycle.bin", "system volume information", "recovery",
    "winsxs", "system32", "syswow64", "node_modules", ".git", ".svn",
    "__pycache__", "temp", "tmp", "cache", "caches", "logs",
}
_MAX_DEPTH = 8
_MAX_DIRS = 45000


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


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(_long_path(path), "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def dir_complete(path: str | Path) -> bool:
    """目录里两个 FSR DLL 都存在且哈希精确匹配。"""
    try:
        d = Path(path)
    except Exception:
        return False
    for name, want in FSR_FILES.items():
        p = d / name
        try:
            if not p.is_file() or _sha256(p) != want:
                return False
        except Exception:
            return False
    return True


def _candidates(roots: Iterable[str | Path], game_dir: Optional[str | Path]) -> list[Path]:
    bases: list[Path] = []
    for x in roots:
        if x:
            bases.append(Path(x))
    if game_dir:
        bases.append(Path(game_dir))
    out: list[Path] = []
    seen = set()

    def add(p: Path):
        try:
            key = os.path.normcase(str(p.resolve()))
        except Exception:
            key = os.path.normcase(str(p))
        if key not in seen:
            seen.add(key)
            out.append(p)

    for b in bases:
        add(b / "fidelityfx")
        add(b / "amd-fidelityfx")
        add(b / "bin" / "nvidia" / "fidelityfx")
        add(b / "bin" / "amd-fidelityfx")
        add(b / "FidelityFX")
        add(b / "bin" / "FidelityFX")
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


def find_fsr(roots: Optional[Iterable[str | Path]] = None,
             game_dir: Optional[str | Path] = None,
             deep: bool = True,
             timeout: float = 45.0,
             cancel: Optional[object] = None,
             progress: Optional[Callable[[int, str], None]] = None,
             max_dirs: int = _MAX_DIRS) -> dict:
    """按“固定候选 → 全盘保底”查找 FSR 组件目录。

    返回 {ok, dir, scanned_dirs, elapsed, timeout, stage}；不抛磁盘异常。
    """
    t0 = time.time()
    roots = list(roots or [])
    scanned = 0

    def stopped() -> bool:
        return bool(cancel is not None and getattr(cancel, "is_set", lambda: False)()) \
            or (time.time() - t0) > timeout

    # 第一步：固定候选，命中就不再扫盘。
    for p in _candidates(roots, game_dir):
        if stopped():
            break
        if p.is_dir() and dir_complete(p):
            return {"ok": True, "dir": str(p), "scanned_dirs": 1,
                    "elapsed": round(time.time() - t0, 2), "timeout": False,
                    "stage": "fixed"}

    if not deep:
        return {"ok": False, "dir": "", "scanned_dirs": 0,
                "elapsed": round(time.time() - t0, 2), "timeout": stopped(),
                "stage": "fixed"}

    # 第二步：固定盘 BFS。只在目录里确实出现两个目标文件名时才做哈希。
    queue: list[tuple[Path, int]] = [(Path(d), 0) for d in _fixed_drives()]
    seen: set[str] = set()
    while queue and not stopped() and scanned < max_dirs:
        d, depth = queue.pop(0)
        try:
            key = os.path.normcase(str(d.resolve()))
        except Exception:
            key = os.path.normcase(str(d))
        if key in seen:
            continue
        seen.add(key)
        if depth > 0 and d.name.lower() in _SKIP_NAMES:
            continue
        scanned += 1
        if progress and scanned % 200 == 0:
            progress(scanned, str(d))
        try:
            with os.scandir(_long_path(d)) as it:
                names = {}
                subdirs = []
                for e in it:
                    try:
                        if e.is_file(follow_symlinks=False):
                            low = e.name.lower()
                            if low in FSR_FILES:
                                names[low] = e.path
                        elif e.is_dir(follow_symlinks=False):
                            n = e.name.lower()
                            if n not in _SKIP_NAMES and not n.startswith("."):
                                subdirs.append((Path(e.path), depth + 1))
                    except Exception:
                        continue
            if len(names) == len(FSR_FILES) and dir_complete(d):
                return {"ok": True, "dir": str(d), "scanned_dirs": scanned,
                        "elapsed": round(time.time() - t0, 2), "timeout": False,
                        "stage": "full"}
            if depth < _MAX_DEPTH:
                queue.extend(subdirs)
        except Exception:
            continue

    return {"ok": False, "dir": "", "scanned_dirs": scanned,
            "elapsed": round(time.time() - t0, 2), "timeout": stopped(),
            "stage": "full"}
