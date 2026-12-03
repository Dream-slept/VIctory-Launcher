# coding: utf8
"""V1.7.10 本机状态目录：优先便携目录，遇到权限/拦截时自动降级。

运行状态和启动标识共用这里。只做“当前用户可写”的目录选择，
不修改目录 ACL、不要求管理员权限，也不把状态写到用户看不到的临时位置。
"""
from __future__ import annotations

import os
import tempfile
import threading
import time
from pathlib import Path
from typing import List

NAMESPACE = "VictoryLauncher"
_PROBE_CACHE = {}
_PROBE_TTL = 20.0
# 某些 Windows 安全软件/文件保护驱动会在 ACL 拒绝时卡住文件创建调用。
# 启动阶段不能被它拖死，实测落盘探测放到后台线程，最多等 2 秒。
_PROBE_TIMEOUT = 2.0


def _norm(path: Path) -> str:
    try:
        return os.path.normcase(os.path.abspath(str(path)))
    except Exception:
        return str(path)


def _dedupe(paths: List[Path]) -> List[Path]:
    out: List[Path] = []
    seen = set()
    for p in paths:
        if not p:
            continue
        key = _norm(p)
        if key in seen:
            continue
        seen.add(key)
        out.append(Path(p))
    return out


def state_dir_candidates(app_dir: Path) -> List[Path]:
    """所有候选目录，顺序为：便携目录 → LocalAppData → AppData → Temp。

    只返回路径，不创建目录；读取旧状态时可以把不可写目录也纳入扫描。
    """
    portable = Path(app_dir)
    roots: List[Path] = [portable]
    local = str(os.environ.get("LOCALAPPDATA") or "").strip()
    roaming = str(os.environ.get("APPDATA") or "").strip()
    if local:
        roots.append(Path(local) / NAMESPACE / "state")
    if roaming:
        roots.append(Path(roaming) / NAMESPACE / "state")
    try:
        roots.append(Path(tempfile.gettempdir()) / NAMESPACE / "state")
    except Exception:
        pass
    return _dedupe(roots)


def _probe_once(path: Path) -> bool:
    ok = False
    fd = -1
    tmp_name = ""
    try:
        path.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".victory_probe.", suffix=".tmp",
                                        dir=str(path))
        os.close(fd)
        fd = -1
        ok = True
    except Exception:
        ok = False
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except Exception:
                pass
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except Exception:
                pass
    return ok


def probe_writable(path: Path) -> bool:
    """实际创建并删除临时文件，确认这个目录当前真的可写。

    os.access 在 Windows 上对 ACL/受控文件夹访问并不可靠，必须实际落盘。
    文件系统过滤驱动可能在拒绝访问时阻塞创建调用，因此探测放到 daemon
    线程并限时等待；超时按不可写处理，不让启动界面卡死。
    """
    key = _norm(path)
    now = time.time()
    cached = _PROBE_CACHE.get(key)
    if cached and now - cached[0] < _PROBE_TTL:
        return bool(cached[1])
    result: List[bool] = []

    def worker():
        try:
            result.append(_probe_once(Path(path)))
        except Exception:
            result.append(False)

    worker_thread = threading.Thread(target=worker, name="victory-state-probe", daemon=True)
    worker_thread.start()
    worker_thread.join(_PROBE_TIMEOUT)
    ok = bool(result[0]) if result else False
    _PROBE_CACHE[key] = (now, ok)
    return ok


def runtime_state_dir(app_dir: Path) -> Path:
    """返回本次进程应使用的可写状态目录。

    便携目录优先；不可写时依次降级。即使所有候选都探测失败，也返回
    Temp 下的最终候选，让调用方保留“稍后重试”的机会，而不是抛异常打断启动。
    """
    candidates = state_dir_candidates(app_dir)
    for p in candidates:
        if probe_writable(p):
            return p
    return candidates[-1] if candidates else Path(tempfile.gettempdir()) / NAMESPACE / "state"
