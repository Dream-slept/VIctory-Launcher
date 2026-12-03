"""Windows 笔记本电源计划：检测、询问、切换与退出恢复。

只在“确认是笔记本（有电池 + 有盖子）”时介入；台式机一律不弹窗、不改设置。
所有 powercfg 调用都有超时，失败只记日志，不阻断启动器。
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"  # 卓越性能
HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"      # 高性能
BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"  # 平衡

_GUID_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                      r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


class _POWER_CAPABILITIES(ctypes.Structure):
    _fields_ = [
        ("PowerButtonPresent", ctypes.c_ubyte),
        ("SleepButtonPresent", ctypes.c_ubyte),
        ("LidPresent", ctypes.c_ubyte),
        ("SystemSleepStates", ctypes.c_ubyte),
        ("BatteryPresent", ctypes.c_ubyte),
        ("UpsPresent", ctypes.c_ubyte),
        ("ThermalControl", ctypes.c_ubyte),
        ("ProcessorThrottle", ctypes.c_ubyte),
        ("ProcessorMinThrottle", ctypes.c_ubyte),
        ("ProcessorMaxThrottle", ctypes.c_ubyte),
        ("Reserved1", ctypes.c_ubyte),
        ("Reserved2", ctypes.c_ubyte),
    ]


def _run(args: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=timeout,
        creationflags=_CREATE_NO_WINDOW,
    )


def _decode(raw: bytes) -> str:
    for enc in ("mbcs", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "ignore")


def is_laptop() -> bool:
    """有电池且报告了盖子，才当笔记本。虚拟机/台式机不弹。"""
    if os.name != "nt":
        return False
    try:
        status = _SYSTEM_POWER_STATUS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return False
        # 128 = 无电池，255 = 未知；这两种都不算笔记本。
        if status.BatteryFlag in (128, 255):
            return False
        caps = _POWER_CAPABILITIES()
        # GetPwrCapabilities 在 kernel32，Win8+ 可用。
        if hasattr(ctypes.windll.kernel32, "GetPwrCapabilities"):
            if not ctypes.windll.kernel32.GetPwrCapabilities(ctypes.byref(caps)):
                return False
            return bool(caps.LidPresent or caps.BatteryPresent)
        return True
    except Exception:
        return False


def active_scheme() -> tuple[str, str]:
    """返回 (GUID, 名称)；读不到时返回空串。"""
    if os.name != "nt":
        return "", ""
    try:
        cp = _run(["powercfg", "/getactivescheme"], timeout=4.0)
        text = _decode(cp.stdout or b"")
        m = _GUID_RE.search(text)
        if not m:
            return "", ""
        name = ""
        tail = text[m.end():].strip()
        pm = re.search(r"[（(]([^）)]+)[）)]", tail)
        if pm:
            name = pm.group(1).strip()
        return m.group(1).lower(), name
    except Exception:
        return "", ""


def list_schemes() -> dict[str, str]:
    out: dict[str, str] = {}
    if os.name != "nt":
        return out
    try:
        text = _decode(_run(["powercfg", "/list"], timeout=5.0).stdout or b"")
        for line in text.splitlines():
            m = _GUID_RE.search(line)
            if not m:
                continue
            name = line[m.end():].strip(" \t-:：")
            pm = re.search(r"[（(]([^）)]+)[）)]", name)
            out[m.group(1).lower()] = (pm.group(1).strip() if pm else name)
    except Exception:
        pass
    return out


def ensure_high_performance() -> tuple[bool, str, str]:
    """切到卓越性能；不存在则尝试创建，再退高性能。返回 (ok, guid, 说明)。"""
    if os.name != "nt":
        return False, "", "非 Windows"
    schemes = list_schemes()
    guid = ULTIMATE if ULTIMATE in schemes else ""
    if not guid:
        # 卓越性能默认隐藏，需要从模板复制。普通权限可能失败，失败就退高性能。
        try:
            cp = _run(["powercfg", "-duplicatescheme", ULTIMATE], timeout=6.0)
            text = _decode((cp.stdout or b"") + (cp.stderr or b""))
            m = _GUID_RE.search(text)
            if m:
                guid = m.group(1).lower()
        except Exception:
            pass
    if not guid:
        if HIGH in schemes:
            guid = HIGH
        else:
            return False, "", "系统里没有卓越性能/高性能方案"
    try:
        cp = _run(["powercfg", "/setactive", guid], timeout=5.0)
        if cp.returncode != 0:
            return False, "", f"powercfg 切换失败（退出码 {cp.returncode}）"
    except Exception as e:
        return False, "", f"powercfg 切换失败：{e}"
    now, name = active_scheme()
    if now != guid:
        return False, "", f"切换后仍是 {name or now or '未知方案'}"
    return True, guid, name or ("卓越性能" if guid == ULTIMATE else "高性能")


def state_path(data_root: Path | str) -> Path:
    return Path(data_root) / "power_plan_state.json"


def load_state(data_root: Path | str) -> dict:
    try:
        raw = json.loads(state_path(data_root).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_state(data_root: Path | str, state: dict) -> None:
    try:
        p = state_path(data_root)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)
    except Exception:
        pass


def remember_choice(data_root: Path | str, choice: str) -> None:
    """记住用户选择：yes=每次自动开，no=不再询问；ask=继续问。"""
    st = load_state(data_root)
    st["remember"] = str(choice or "ask")
    st["remember_at"] = time.time()
    save_state(data_root, st)


def should_ask(data_root: Path | str) -> bool:
    st = load_state(data_root)
    return str(st.get("remember") or "ask") != "skip"


def apply_and_remember(data_root: Path | str, remember: bool) -> tuple[bool, str]:
    """记录旧方案并切到卓越性能；remember=True 时下次不再询问。"""
    prev, _prev_name = active_scheme()
    ok, guid, msg = ensure_high_performance()
    if not ok:
        return False, msg
    st = load_state(data_root)
    # 只在第一次切换时保存旧方案，避免用户手动换过之后退出又跳回更老的方案。
    if not st.get("changed"):
        st["previous"] = prev
        st["changed"] = True
    st["target"] = guid
    st["remember"] = "yes" if remember else str(st.get("remember") or "ask")
    st["changed_at"] = time.time()
    save_state(data_root, st)
    return True, msg


def restore(data_root: Path | str) -> tuple[bool, str]:
    """启动器退出时恢复进入前的电源方案。没有改过就什么都不做。"""
    st = load_state(data_root)
    if not st.get("changed"):
        return False, ""
    prev = str(st.get("previous") or "").strip().lower()
    if not prev:
        st["changed"] = False
        save_state(data_root, st)
        return False, ""
    if prev == BALANCED:
        name = "平衡"
    elif prev == HIGH:
        name = "高性能"
    elif prev == ULTIMATE:
        name = "卓越性能"
    else:
        name = list_schemes().get(prev, prev)
    try:
        cp = _run(["powercfg", "/setactive", prev], timeout=4.0)
        ok = cp.returncode == 0
    except Exception:
        ok = False
    if ok:
        st["changed"] = False
        st["restored_at"] = time.time()
        save_state(data_root, st)
        return True, name
    return False, name


def summary() -> str:
    if not is_laptop():
        return "非笔记本（不干预电源计划）"
    guid, name = active_scheme()
    return f"{name or '未知'}（{guid or '—'}）"
