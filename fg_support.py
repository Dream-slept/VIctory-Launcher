# coding: utf8
"""V1.9.1 插帧 / Windows 10 底层支持。

设计原则：只做“本机真的能验证、真的能生效”的事。

· AFMF 2：驱动级插帧，启动器无法代替 AMD Software 打开开关，也无法把
  窗口变成“独占全屏”。这里只做硬件/驱动/显示模式条件判定、基帧上限、
  冲突拦截和可执行提示；界面会明确写出“必须 ALT+R 在驱动里确认”。
· Lossless Scaling（LSFG）：外部程序，启动器能定位、拉起、检查进程，
  但倍数/捕获 API 必须用户在 LSFG 里设置；不会伪造“已开启”。
· Win10：HAGS、MPO、GameDVR、UBR/Agility 校验、进程优先级与
  Power Throttling 都是真实系统接口；写 HKLM 需要管理员，失败会原样返回。

本模块不依赖 tkinter，可在后台线程调用。所有检测结果带缓存，避免每次
打开画质页都拉起 PowerShell。
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import winreg
from pathlib import Path
from typing import Any, Optional

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_LOCK = threading.RLock()
_CACHE: dict[str, tuple[float, Any]] = {}
_DEFAULT_TTL = 300.0

# Lossless Scaling 3.2.2 夸克下载入口（用户指定，原样使用）
LSFG_DOWNLOAD_URL = "https://pan.quark.cn/s/6d04584bf6df"
_LOSSLESS_PREFERRED: list[Path] = []
_LOSSLESS_CACHE_DIR: Optional[Path] = None
_LOSSLESS_SCAN_LOCK = threading.Lock()
_LOSSLESS_SCAN_CANCEL = threading.Event()
_LOSSLESS_SCAN_PROGRESS: Optional[Any] = None
_LOSSLESS_LAST_PROGRESS: dict[str, Any] = {}

# AFMF 2.1 官方门槛（amd.com/products/software/adrenalin/afmf.html）
AFMF_MIN_DRIVER = (25, 3, 1)
# Lossless Scaling 官方要求 Windows 10 2004（build 19041）
LSFG_MIN_BUILD = 19041
# Agility SDK 1.610 起支持 SM 6.6；1.610.2 是当前包内版本
AGILITY_MIN = (1, 610, 0, 0)


# 基础


def _cached(key: str, ttl: float, fn):
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = fn()
    with _LOCK:
        _CACHE[key] = (now, value)
    return value


def _drop_cache(prefix: str = "") -> None:
    with _LOCK:
        for k in list(_CACHE):
            if not prefix or k.startswith(prefix):
                _CACHE.pop(k, None)


def _run_powershell_json(script: str, timeout: float = 20.0) -> dict:
    """跑一段 PowerShell 并解析 JSON；避开控制台代码页导致的乱码。

    旧写法直接读 stdout，在中文 Win10 上会把“专业版”解码成乱码。
    这里让 PowerShell 自己用 UTF-8 写临时文件，Python 再读文件。
    """
    import tempfile

    exe = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
    fd, out_path = tempfile.mkstemp(prefix="victory_fg_", suffix=".json")
    os.close(fd)
    env = os.environ.copy()
    env["FG_SCRIPT"] = script
    env["FG_JSON"] = out_path
    wrapper = (
        "$ProgressPreference='SilentlyContinue';"
        "$out = & ([scriptblock]::Create($env:FG_SCRIPT)) | Out-String;"
        "[IO.File]::WriteAllText($env:FG_JSON, $out, "
        "(New-Object System.Text.UTF8Encoding($false)))"
    )
    try:
        subprocess.run(
            [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
             "Bypass", "-Command", wrapper],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=CREATE_NO_WINDOW, env=env)
        text = Path(out_path).read_text(encoding="utf-8", errors="replace").strip()
        start = text.find("{")
        if start < 0:
            return {}
        return json.loads(text[start:])
    except Exception:
        return {}
    finally:
        try:
            os.unlink(out_path)
        except Exception:
            pass


def _file_version(path: Path) -> str:
    """读 VS_FIXEDFILEINFO 的 x.y.z.w；失败返回空串。"""
    try:
        import ctypes
        from ctypes import wintypes

        ver = ctypes.WinDLL("version", use_last_error=True)
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
        ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                            wintypes.DWORD, ctypes.c_void_p]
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
        raw = str(text or "").strip().lstrip("Vv").split("-", 1)[0]
        parts = [int(x) for x in raw.replace(",", ".").split(".")[:4]]
        while len(parts) < 4:
            parts.append(0)
        return tuple(parts)
    except Exception:
        return (0, 0, 0, 0)


def _int(v, default: int = 0) -> int:
    try:
        return int(v)
    except Exception:
        try:
            return int(float(v))
        except Exception:
            return default


# 系统 / GPU


def _query_system() -> dict:
    script = r"""
$os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
$gpus = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue |
  Select-Object Name,DriverVersion,DriverDate,AdapterCompatibility,AdapterRAM,
    PNPDeviceID,CurrentHorizontalResolution,CurrentVerticalResolution,CurrentRefreshRate)
[pscustomobject]@{
  build = $os.BuildNumber; caption = $os.Caption; version = $os.Version;
  arch = $os.OSArchitecture; gpus = $gpus
} | ConvertTo-Json -Depth 6 -Compress
"""
    data = _run_powershell_json(script)
    gpus = data.get("gpus") or []
    if isinstance(gpus, dict):
        gpus = [gpus]
    out_gpus = []
    for g in gpus:
        if not isinstance(g, dict):
            continue
        name = str(g.get("Name") or "").strip()
        if not name:
            continue
        out_gpus.append({
            "name": name,
            "vendor": str(g.get("AdapterCompatibility") or "").strip(),
            "driver": str(g.get("DriverVersion") or "").strip(),
            "driver_date": str(g.get("DriverDate") or "").strip(),
            "vram_bytes": _int(g.get("AdapterRAM")),
            "pnp": str(g.get("PNPDeviceID") or "").strip(),
            "width": _int(g.get("CurrentHorizontalResolution")),
            "height": _int(g.get("CurrentVerticalResolution")),
            "refresh": _int(g.get("CurrentRefreshRate")),
        })
    build = _int(data.get("build")) or _windows_build()
    ubr = _read_reg_dword(r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "UBR", 0)
    return {
        "build": build,
        "ubr": ubr,
        "caption": str(data.get("caption") or "").strip(),
        "version": str(data.get("version") or "").strip(),
        "arch": str(data.get("arch") or "").strip(),
        "gpus": out_gpus,
    }


def _windows_build() -> int:
    try:
        return int(getattr(sys.getwindowsversion(), "build", 0) or 0)
    except Exception:
        return 0


def system_info(force: bool = False) -> dict:
    if force:
        _drop_cache("system")
    return _cached("system", _DEFAULT_TTL, _query_system)


def _read_reg_dword(path: str, name: str, default: int = 0) -> int:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ) as k:
            v, _t = winreg.QueryValueEx(k, name)
            return _int(v, default)
    except Exception:
        return default


_VIRTUAL_GPU = re.compile(
    r"(idddriver|virtual|basic display|remote|parsec|spacedesk|usb display|"
    r"displaylink|microsoft basic|wujie)", re.I)


def _gpu_kind(g: dict) -> str:
    name = str(g.get("name") or "")
    pnp = str(g.get("pnp") or "").upper()
    if _VIRTUAL_GPU.search(name):
        return "virtual"
    if "VEN_10DE" in pnp or "VEN_1002" in pnp or "VEN_8086" in pnp:
        return "pci"
    return "other"


def primary_gpu() -> dict:
    """选一张实际参与渲染的卡：优先非虚拟、独显、显存大。"""
    gpus = [g for g in (system_info().get("gpus") or []) if _gpu_kind(g) != "virtual"]
    if not gpus:
        return {}

    def score(g):
        name = str(g.get("name") or "").lower()
        compat = str(g.get("vendor") or "").lower()
        discrete = 1 if re.search(
            r"(geforce|radeon\s?(rx|pro|vii)|quadro|rtx|gtx|arc\s?[ab]\d|"
            r"instinct|firepro)", name) else 0
        vendor_pri = 3 if ("nvidia" in compat or "amd" in compat) else (
            2 if "intel" in compat else 1)
        return (discrete, vendor_pri, _int(g.get("vram_bytes")), _int(g.get("refresh")))

    g = max(gpus, key=score)
    g["kind"] = _gpu_kind(g)
    g["vendor_key"] = _vendor_key(g)
    g["family"] = gpu_family(g)
    return g


def _vendor_key(g: dict) -> str:
    text = (str(g.get("vendor") or "") + " " + str(g.get("name") or "")).lower()
    if "nvidia" in text or "geforce" in text or "quadro" in text or "rtx" in text:
        return "nvidia"
    if "amd" in text or "radeon" in text or "ati " in text:
        return "amd"
    if "intel" in text or "arc " in text or "iris" in text or "uhd" in text:
        return "intel"
    return "other"


def gpu_family(g: dict) -> str:
    """粗略但够用的 AMD 代际判定；只用于 AFMF 条件，不参与跑分。"""
    name = str(g.get("name") or "").lower()
    if re.search(r"rx\s?9\d{3}", name):
        return "rdna4"
    if re.search(r"rx\s?7\d{3}", name):
        return "rdna3"
    if re.search(r"(radeon\s?7\d{2}m|780m|760m|740m)", name):
        return "rdna3-igpu"
    if re.search(r"(radeon\s?8\d{2}m|890m|880m|860m)", name):
        return "rdna3.5-igpu"
    if re.search(r"rx\s?6\d{3}", name):
        return "rdna2"
    if re.search(r"rx\s?5\d{3}", name):
        return "rdna1"
    if "vega" in name or re.search(r"rx\s?(4\d{3}|5\d{2})", name):
        return "gcn"
    return "unknown"


def display_info() -> dict:
    """主显示器分辨率/刷新率；CIM 没给就用当前桌面尺寸。"""
    g = primary_gpu()
    width = _int(g.get("width")) or _desktop_size()[0]
    height = _int(g.get("height")) or _desktop_size()[1]
    refresh = _int(g.get("refresh")) or 60
    if not (30 <= refresh <= 500):
        refresh = 60
    return {"width": width, "height": height, "refresh": refresh}


def _desktop_size() -> tuple[int, int]:
    try:
        u = ctypes.windll.user32
        return int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080


# 驱动 / HAGS / Win10 开关


def _uninstall_entries() -> list[dict]:
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
         winreg.KEY_READ | winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
         winreg.KEY_READ),
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall",
         winreg.KEY_READ),
    ]
    out = []
    for root, path, access in roots:
        try:
            with winreg.OpenKey(root, path, 0, access) as k:
                for i in range(min(winreg.QueryInfoKey(k)[0], 2000)):
                    try:
                        sub = winreg.EnumKey(k, i)
                        with winreg.OpenKey(k, sub) as sk:
                            def q(name):
                                try:
                                    return str(winreg.QueryValueEx(sk, name)[0])
                                except Exception:
                                    return ""
                            name = q("DisplayName")
                            if not name:
                                continue
                            out.append({
                                "name": name,
                                "version": q("DisplayVersion"),
                                "location": q("InstallLocation"),
                                "icon": q("DisplayIcon"),
                            })
                    except Exception:
                        continue
        except Exception:
            continue
    return out


def adrenalin_version() -> tuple[str, str]:
    """返回 (Adrenalin 版本, 来源)。读不到返回 ('', '')，不猜。"""
    entries = _uninstall_entries()
    best = ""
    for e in entries:
        name = e["name"].lower()
        if "amd software" in name and ("adrenalin" in name or " adrenaline" in name):
            v = e.get("version") or ""
            if v and version_tuple(v) > version_tuple(best):
                best = v
    if best:
        return best, "卸载项"
    for p in (Path(r"C:\Program Files\AMD\CNext\CNext\amdsoftware.exe"),
              Path(r"C:\Program Files\AMD\CNext\CNext\RadeonSoftware.exe"),
              Path(r"C:\Program Files\AMD\CNext\CNext\AMDSoftwareInstaller.exe")):
        if p.is_file():
            v = _file_version(p)
            if v:
                return v, str(p)
    return "", ""


def hags_state() -> dict:
    """HAGS（硬件加速 GPU 计划）。None 表示注册表没写，走驱动默认。"""
    path = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
    value = None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ) as k:
            value = _int(winreg.QueryValueEx(k, "HwSchMode")[0])
    except FileNotFoundError:
        value = None
    except Exception:
        value = None
    enabled = None if value is None else (value == 2)
    return {
        "supported": _windows_build() >= 17763,
        "value": value,
        "enabled": enabled,
        "needs_reboot": False,
        "text": ("已开启" if enabled is True else
                 "已关闭" if enabled is False else "未设置（驱动默认）"),
    }


def set_hags(enabled: bool) -> dict:
    """写 HKLM HwSchMode。需要管理员；成功后必须重启才生效。"""
    before = hags_state()
    path = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "HwSchMode", 0, winreg.REG_DWORD,
                              2 if enabled else 1)
        _drop_cache("hags")
        after = hags_state()
        return {"ok": True, "reboot": True,
                "before": before, "after": after,
                "changed": before.get("value") != after.get("value"),
                "text": f"HwSchMode 已设为 {2 if enabled else 1}，重启后生效。"}
    except PermissionError:
        return {"ok": False, "reboot": False, "before": before, "after": before,
                "text": "写 HKLM 被拒绝：需要以管理员身份运行启动器。"}
    except Exception as e:
        return {"ok": False, "reboot": False, "before": before, "after": before,
                "text": f"写入失败：{e}"}


def mpo_state() -> dict:
    path = r"SOFTWARE\Microsoft\Windows\Dwm"
    value = None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ) as k:
            value = _int(winreg.QueryValueEx(k, "OverlayTestMode")[0])
    except Exception:
        value = None
    disabled = (value == 5)
    return {"value": value, "disabled": disabled,
            "current": "off" if disabled else "on",
            "text": "已关闭 MPO（闪烁修复生效）" if disabled else "MPO 默认开启"}


def set_mpo(disable: bool) -> dict:
    """关闭 MPO：OverlayTestMode=5。用于 Win10 无边框+插帧的闪烁/黑屏。"""
    before = mpo_state()
    path = r"SOFTWARE\Microsoft\Windows\Dwm"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                            winreg.KEY_SET_VALUE) as k:
            if disable:
                winreg.SetValueEx(k, "OverlayTestMode", 0, winreg.REG_DWORD, 5)
            else:
                try:
                    winreg.DeleteValue(k, "OverlayTestMode")
                except FileNotFoundError:
                    pass
        _drop_cache("mpo")
        after = mpo_state()
        return {"ok": True, "reboot": True,
                "before": before, "after": after,
                "changed": before.get("value") != after.get("value"),
                "text": ("已关闭 MPO，注销/重启后生效。" if disable
                         else "已恢复 MPO 默认，注销/重启后生效。")}
    except PermissionError:
        return {"ok": False, "reboot": False, "before": before, "after": before,
                "text": "写 HKLM 被拒绝：需要以管理员身份运行启动器。"}
    except Exception as e:
        return {"ok": False, "reboot": False, "before": before, "after": before,
                "text": f"写入失败：{e}"}


def gamedvr_state() -> dict:
    enabled = True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"System\GameConfigStore", 0, winreg.KEY_READ) as k:
            enabled = bool(_int(winreg.QueryValueEx(k, "GameDVR_Enabled")[0], 1))
    except Exception:
        pass
    return {"enabled": enabled, "current": "on" if enabled else "off",
            "text": "录制开启" if enabled else "录制已关闭"}


def set_gamedvr(enabled: bool) -> dict:
    """关闭 Game DVR 后台录制。只写 HKCU，不需要管理员，不需要重启。"""
    before = gamedvr_state()
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"System\GameConfigStore",
                                0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "GameDVR_Enabled", 0, winreg.REG_DWORD,
                              1 if enabled else 0)
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\GameDVR",
                                0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "AppCaptureEnabled", 0, winreg.REG_DWORD,
                              1 if enabled else 0)
            winreg.SetValueEx(k, "HistoricalCaptureEnabled", 0, winreg.REG_DWORD,
                              1 if enabled else 0)
        _drop_cache("dvr")
        after = gamedvr_state()
        return {"ok": True, "reboot": False,
                "before": before, "after": after,
                "changed": before.get("enabled") != after.get("enabled"),
                "text": "Game DVR 录制已开启。" if enabled else "Game DVR 后台录制已关闭。"}
    except Exception as e:
        return {"ok": False, "reboot": False, "before": before, "after": before,
                "text": f"写入失败：{e}"}


# 进程提权（真实 Win32，只影响本次游戏进程）


def boost_process(pid: int) -> dict:
    """高优先级 + 关闭 Power Throttling。

    Win10 会在后台/省电策略下给进程打 EcoQoS，表现为“帧数无故掉一半”。
    这里对本次游戏进程关闭 EXECUTION_SPEED 节流，并把优先级提到 High。
    只改这一个进程，不是系统全局，退出即恢复。
    """
    res = {"ok": False, "priority": False, "throttle": False, "error": ""}
    if os.name != "nt" or not pid:
        res["error"] = "非 Windows 或 PID 无效"
        return res
    try:
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.SetPriorityClass.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        # PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION
        h = k32.OpenProcess(0x0200 | 0x1000, False, int(pid))
        if not h:
            res["error"] = f"OpenProcess 失败（错误 {ctypes.get_last_error()}）"
            return res
        try:
            if k32.SetPriorityClass(h, 0x00000080):   # HIGH_PRIORITY_CLASS
                res["priority"] = True

            class _STATE(ctypes.Structure):
                _fields_ = [("Version", ctypes.c_ulong),
                            ("ControlMask", ctypes.c_ulong),
                            ("StateMask", ctypes.c_ulong)]

            # PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 1；StateMask=0 表示不节流
            state = _STATE(1, 0x1, 0x0)
            try:
                fn = k32.SetProcessInformation
                fn.argtypes = [wintypes.HANDLE, ctypes.c_int,
                               ctypes.c_void_p, wintypes.DWORD]
                fn.restype = wintypes.BOOL
                # ProcessPowerThrottling = 4
                if fn(h, 4, ctypes.byref(state), ctypes.sizeof(state)):
                    res["throttle"] = True
            except Exception:
                pass
        finally:
            k32.CloseHandle(h)
        res["ok"] = bool(res["priority"] or res["throttle"])
        return res
    except Exception as e:
        res["error"] = str(e)
        return res


# Lossless Scaling


def _steam_roots() -> list[Path]:
    roots = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam",
                            0, winreg.KEY_READ) as k:
            p = str(winreg.QueryValueEx(k, "SteamPath")[0] or "")
            if p:
                roots.append(Path(p))
    except Exception:
        pass
    for p in (Path(r"C:\Program Files (x86)\Steam"), Path(r"C:\Program Files\Steam")):
        if p.is_dir():
            roots.append(p)
    out, seen = [], set()
    for p in roots:
        key = os.path.normcase(os.path.abspath(str(p)))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _steam_libraries() -> list[Path]:
    libs = []
    for root in _steam_roots():
        libs.append(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if not vdf.is_file():
            continue
        try:
            text = vdf.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for line in text.splitlines():
            m = re.search(r'"path"\s+"([^"]+)"', line, re.I)
            if not m:
                # 旧版 libraryfolders.vdf 是 "\"1\" \"D:\\\\Steam\""；
                # 但不能把 "apps" 段里的 "\"431960\" \"826555680\"" 当成路径。
                m = re.search(r'"\d+"\s+"([^"]+)"', line)
            if not m:
                continue
            raw = m.group(1).replace("\\\\", "\\")
            if not re.match(r"^(?:[A-Za-z]:[\\/]|/)", raw):
                continue
            p = Path(raw)
            if p not in libs:
                libs.append(p)
    return libs


def find_lossless(force: bool = False, allow_scan: bool = True,
                  fast_only: bool = False, progress=None) -> dict:
    """找 LosslessScaling.exe。

    · 快速路径：手动目录、桌面/下载、Steam/卸载项/常见目录；
    · 快速路径没命中且 allow_scan=True：所有本地盘全树扫描；
    · fast_only=True：启动游戏时用，不因为全盘扫描卡住启动按钮。
    """
    if force:
        _drop_cache("lossless")
        _clear_disk_cache()

    if not force:
        # 只有“命中过 LSFG”的缓存才可以直接共用。旧的 found=false 扫描
        # 结果不能让新解压/新拷贝的目录继续被判定为“没找到”。
        hit = _memory_cache()
        if hit and hit.get("found"):
            return hit
        hit = _read_disk_cache()
        if hit and hit.get("found"):
            return hit

    quick = _quick_lossless()
    if quick.get("found"):
        _remember(quick)
        return quick
    checked = list(quick.get("checked") or [])
    if fast_only or not allow_scan:
        miss = _miss("快速路径未找到 LosslessScaling.exe", checked=checked)
        miss["fast_only"] = bool(fast_only)
        return miss

    # 只允许一个全盘扫描；画质页的重复刷新直接共用当前/上次结果。
    if not _LOSSLESS_SCAN_LOCK.acquire(blocking=False):
        miss = _miss("已有全盘扫描正在进行", checked=checked)
        miss["scanning"] = True
        return miss
    try:
        _LOSSLESS_SCAN_CANCEL.clear()
        global _LOSSLESS_SCAN_PROGRESS
        _LOSSLESS_SCAN_PROGRESS = progress
        result = _full_scan_lossless(progress=progress)
        if result.get("found") or not result.get("cancelled"):
            _remember(result)
        return result
    finally:
        _LOSSLESS_SCAN_PROGRESS = None
        _LOSSLESS_SCAN_LOCK.release()


def set_lossless_search_dirs(dirs) -> None:
    """UI 把用户选定/上次命中的目录注进来，优先于自动扫描。"""
    out = []
    for raw in dirs or []:
        try:
            p = Path(os.path.expandvars(os.path.expanduser(str(raw)))).resolve()
        except Exception:
            continue
        if p.is_dir() and p not in out:
            out.append(p)
    with _LOCK:
        _LOSSLESS_PREFERRED[:] = out


def lossless_from_dir(path) -> dict | None:
    """手动选择目录：先看目录本身，再看它下面一层常见文件夹。"""
    try:
        base = Path(os.path.expandvars(os.path.expanduser(str(path)))).resolve()
    except Exception:
        return None
    info = _inspect_lossless(base, "手动选择")
    if info:
        return info
    invalid_hit = None
    try:
        for child in base.iterdir():
            if child.is_dir() and ("lossless" in child.name.lower()
                                   or (child / "LosslessScaling.exe").is_file()):
                info = _inspect_lossless(child, "手动选择")
                if info:
                    if info.get("valid"):
                        return info
                    invalid_hit = invalid_hit or info
    except Exception:
        pass
    return invalid_hit


def set_scan_cache_dir(path) -> None:
    """指定 cache/lossless_scan.json 的目录；不猜用户目录。"""
    global _LOSSLESS_CACHE_DIR
    try:
        p = Path(path)
        p.mkdir(parents=True, exist_ok=True)
        _LOSSLESS_CACHE_DIR = p
    except Exception:
        _LOSSLESS_CACHE_DIR = None


def cancel_lossless_scan() -> None:
    _LOSSLESS_SCAN_CANCEL.set()


def lossless_scan_progress() -> dict:
    with _LOCK:
        return dict(_LOSSLESS_LAST_PROGRESS)


# 内部：路径、版本、候选


def _extended_path(path) -> str:
    s = str(path)
    if os.name == "nt" and not s.startswith("\\\\?\\") and len(s) >= 240:
        return "\\\\?\\" + s
    return s


def _strip_extended(path) -> str:
    s = str(path)
    return s[4:] if s.startswith("\\\\?\\") else s


def _version_from_name(name: str) -> str:
    m = re.search(r"(\d+\.\d+(?:\.\d+){0,2})", str(name or ""))
    return m.group(1) if m else ""


def _pe_header_info(path: Path) -> dict:
    """只读 PE 头，不加载 exe；用于区分“实际的程序”和下载残留/文本文档。"""
    info = {"ok": False, "machine": 0, "magic": 0, "reason": ""}
    try:
        size = path.stat().st_size
        if size < 16384:
            info["reason"] = f"文件只有 {size} 字节，明显不是完整 exe"
            return info
        with open(path, "rb") as f:
            head = f.read(4096)
            if len(head) < 64 or head[:2] != b"MZ":
                info["reason"] = "缺少 MZ 头，不是 Windows PE 程序"
                return info
            e_lfanew = int.from_bytes(head[0x3C:0x40], "little")
            if e_lfanew < 0x40 or e_lfanew > 0x100000:
                info["reason"] = "PE 头偏移异常"
                return info
            if e_lfanew + 28 > len(head):
                f.seek(e_lfanew)
                pe = f.read(28)
                if len(pe) < 28:
                    info["reason"] = "PE 头被截断"
                    return info
            else:
                pe = head[e_lfanew:e_lfanew + 28]
            if pe[:4] != b"PE\0\0":
                info["reason"] = "缺少 PE\0\0 签名"
                return info
            machine = int.from_bytes(pe[4:6], "little")
            magic = int.from_bytes(pe[24:26], "little")
            sections = int.from_bytes(pe[6:8], "little")
            if machine not in (0x014C, 0x8664, 0xAA64):
                info["reason"] = f"未知 PE 架构 0x{machine:04X}"
                return info
            if magic not in (0x010B, 0x20B):
                info["reason"] = f"未知可选头 Magic 0x{magic:03X}"
                return info
            if sections <= 0 or sections > 96:
                info["reason"] = f"PE 段数异常：{sections}"
                return info
            info.update({"ok": True, "machine": machine, "magic": magic,
                         "sections": sections, "size": size})
            return info
    except Exception as e:
        info["reason"] = f"读取 PE 头失败：{e}"
        return info


def validate_lossless_exe(path) -> tuple[bool, str, dict]:
    """Lossless Scaling 3.2.2 是 .NET 启动器：主 exe 只有 157KB 左右，
    实际的功能在 Lossless.dll / LosslessScaling.dll 与 .NET 运行库。
    以前用“exe >= 1MB”判断，会把官方完整包误判成没解压完整。
    """
    p = Path(path)
    meta = {"size": 0, "pe": {}, "deps": {}, "sidecar_bytes": 0}
    try:
        if p.suffix.lower() != ".exe" or not p.is_file():
            return False, "不是 LosslessScaling.exe", meta
        size = int(p.stat().st_size)
        meta["size"] = size
        pe = _pe_header_info(p)
        meta["pe"] = pe
        if not pe.get("ok"):
            return False, pe.get("reason") or "不是有效的 Windows PE 程序", meta
        d = p.parent
        dep_names = ("Lossless.dll", "LosslessScaling.dll", "hostfxr.dll",
                     "coreclr.dll", "LosslessScaling.deps.json",
                     "LosslessScaling.runtimeconfig.json")
        for name in dep_names:
            q = d / name
            try:
                if q.is_file():
                    meta["deps"][name] = int(q.stat().st_size)
            except Exception:
                pass
        meta["sidecar_bytes"] = sum(meta["deps"].values())
        # 官方 3.2.2 的 exe 本体 157696 字节；Lossless.dll 约 7.5MB。
        # 判断依据是“PE 完整 + 旁边有运行组件”，不是硬性 1MB。
        has_core = (meta["deps"].get("Lossless.dll", 0) >= 102400 or
                    meta["deps"].get("LosslessScaling.dll", 0) >= 51200)
        if size < 1048576 and not has_core:
            return False, ("LosslessScaling.exe 小于 1MB，且旁边缺少 "
                           "Lossless.dll/LosslessScaling.dll；可能只下到了启动壳"), meta
        if not has_core:
            return False, "缺少 Lossless.dll/LosslessScaling.dll 运行组件", meta
        return True, "", meta
    except Exception as e:
        return False, f"校验失败：{e}", meta


def is_valid_lossless(path) -> bool:
    return bool(validate_lossless_exe(path)[0])


def _reg_candidates(dir_path: Path) -> list[Path]:
    """只认同目录的注册文件；不接收任意路径。"""
    try:
        files = [p for p in dir_path.iterdir()
                 if p.is_file() and p.suffix.lower() == ".reg"]
    except Exception:
        return []
    exact = []
    for p in files:
        if p.name.lower() in ("注册.reg", "register.reg"):
            exact.append(p)
    if exact:
        return exact
    return files if len(files) == 1 else []


def _pick_reg(dir_path: Path) -> str:
    cands = _reg_candidates(dir_path)
    if not cands:
        return ""
    # 注册.reg 优先，其次 register.reg；同名多份时取路径最短的稳定项。
    cands.sort(key=lambda p: (0 if p.name.lower() == "注册.reg" else
                              1 if p.name.lower() == "register.reg" else 2,
                              len(str(p))))
    return str(cands[0])


def _inspect_lossless(dir_path: Path, source: str) -> dict | None:
    exe_name = "LosslessScaling.exe"
    d = Path(_strip_extended(dir_path))
    exe = d / exe_name
    try:
        if not exe.is_file():
            return None
        size = exe.stat().st_size
    except Exception:
        return None
    valid, valid_reason, meta = validate_lossless_exe(exe)
    return {
        "found": True, "path": str(exe), "exe": str(exe), "dir": str(d),
        "reg": _pick_reg(d), "version": _file_version(exe) or _version_from_name(d.name),
        "source": source, "download_url": LSFG_DOWNLOAD_URL,
        "size": size, "valid": valid, "valid_reason": valid_reason,
        "pe": meta.get("pe") or {}, "deps": meta.get("deps") or {},
        "sidecar_bytes": int(meta.get("sidecar_bytes") or 0),
    }


def _candidate_key(info: dict) -> tuple:
    name = Path(info.get("dir") or "").name.lower()
    exact = 1 if name == "lossless scaling 3.2.2" else 0
    # 先保证“完整可启动”的目录胜出，再比版本和路径；避免先扫到一个
    # 半解压的同名目录，导致完整目录被遮住。
    return (1 if info.get("valid") else 0, exact,
            version_tuple(info.get("version") or "0"), info.get("path") or "")


def _miss(reason: str = "", checked=None, scanned_dirs: int = 0,
          elapsed: float = 0.0, near=None) -> dict:
    return {
        "found": False, "path": "", "exe": "", "dir": "", "reg": "",
        "version": "", "source": "", "download_url": LSFG_DOWNLOAD_URL,
        "checked": list(checked or [])[:200], "reasons": [reason] if reason else [],
        "scanned_dirs": int(scanned_dirs), "elapsed": round(float(elapsed), 2),
        "near": list(near or [])[:12], "candidates": [],
    }


def _remember(info: dict) -> None:
    ttl = 24 * 3600 if info.get("found") else 6 * 3600
    with _LOCK:
        _CACHE["lossless"] = (time.time(), info)
    _write_disk_cache(info)


def _memory_cache() -> dict | None:
    with _LOCK:
        hit = _CACHE.get("lossless")
    if not hit:
        return None
    age = time.time() - float(hit[0] or 0)
    ttl = 24 * 3600 if (hit[1] or {}).get("found") else 6 * 3600
    if age > ttl:
        return None
    info = dict(hit[1] or {})
    if info.get("found"):
        try:
            exe = Path(info.get("exe") or info.get("path") or "")
            if not exe.is_file():
                with _LOCK:
                    _CACHE.pop("lossless", None)
                return None
        except Exception:
            return None
    return info


def _disk_cache_path() -> Path | None:
    if _LOSSLESS_CACHE_DIR is None:
        return None
    return _LOSSLESS_CACHE_DIR / "lossless_scan.json"


def _read_disk_cache() -> dict | None:
    p = _disk_cache_path()
    if not p or not p.is_file():
        return None
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        at = float(raw.get("at") or 0)
        info = raw.get("result") if isinstance(raw.get("result"), dict) else None
        if not info:
            return None
        age = time.time() - at
        ttl = 24 * 3600 if info.get("found") else 6 * 3600
        if age > ttl:
            return None
        if info.get("found"):
            exe = Path(info.get("exe") or info.get("path") or "")
            if not exe.is_file():
                return None
        with _LOCK:
            _CACHE["lossless"] = (at, info)
        return dict(info)
    except Exception:
        return None


def _write_disk_cache(info: dict) -> None:
    p = _disk_cache_path()
    if not p:
        return
    try:
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps({"at": time.time(), "result": info},
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
    except Exception:
        pass


def _clear_disk_cache() -> None:
    p = _disk_cache_path()
    if p:
        try:
            p.unlink()
        except Exception:
            pass


# 内部：快速路径


def _quick_bases() -> list[Path]:
    bases = []
    with _LOCK:
        bases.extend(_LOSSLESS_PREFERRED)
    try:
        bases.append(Path(sys.argv[0]).resolve().parent)
    except Exception:
        pass
    try:
        bases.append(Path.cwd())
    except Exception:
        pass
    try:
        home = Path.home()
        for name in ("Desktop", "Downloads", "Documents"):
            p = home / name
            if p.is_dir():
                bases.append(p)
        for name in ("OneDrive/Desktop", "OneDrive/Downloads", "OneDrive/Documents"):
            p = home / name
            if p.is_dir():
                bases.append(p)
    except Exception:
        pass
    pub = os.environ.get("PUBLIC")
    if pub:
        p = Path(pub) / "Desktop"
        if p.is_dir():
            bases.append(p)
    for lib in _steam_libraries():
        for name in ("Lossless Scaling", "LosslessScaling"):
            p = lib / "steamapps" / "common" / name
            if p.is_dir():
                bases.append(p)
    for base in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
                 Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
                 Path(os.environ.get("LOCALAPPDATA", ""))
                 if os.environ.get("LOCALAPPDATA") else None):
        if base and base.is_dir():
            for name in ("Lossless Scaling", "LosslessScaling"):
                p = base / name
                if p.is_dir():
                    bases.append(p)
            p = base / "Programs" / "Lossless Scaling"
            if p.is_dir():
                bases.append(p)
    # 去重，保持顺序
    out = []
    seen = set()
    for p in bases:
        try:
            key = os.path.normcase(os.path.abspath(str(p)))
        except Exception:
            continue
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _quick_lossless() -> dict:
    checked: list[str] = []
    invalid_hit: dict | None = None
    for base in _quick_bases():
        checked.append(str(base))
        # 先看 base 本身，再看常见子目录；桌面/下载只下钻一层。
        cands = [base]
        try:
            for child in base.iterdir():
                if child.is_dir() and "lossless" in child.name.lower():
                    cands.append(child)
        except Exception:
            pass
        for d in cands:
            info = _inspect_lossless(d, "快速路径")
            if info:
                if info.get("valid"):
                    return info
                invalid_hit = invalid_hit or info
    # 卸载项的 DisplayIcon / InstallLocation 单独查一次。
    for e in _uninstall_entries():
        if "lossless scaling" not in e["name"].lower():
            continue
        for raw in (e.get("location") or "", e.get("icon") or ""):
            raw = str(raw).strip().strip('"').split(",")[0].strip()
            if not raw:
                continue
            p = Path(raw)
            if p.suffix.lower() == ".exe":
                p = p.parent
            checked.append(str(p))
            info = _inspect_lossless(p, "卸载项")
            if info:
                if info.get("valid"):
                    return info
                invalid_hit = invalid_hit or info
    if invalid_hit:
        return invalid_hit
    return _miss("快速路径未找到", checked=checked)


# 内部：全盘扫描


def _local_drive_roots() -> list[Path]:
    if os.name != "nt":
        return [Path("/")]
    roots = []
    try:
        k32 = ctypes.windll.kernel32
        k32.GetLogicalDrives.restype = ctypes.c_uint
        mask = int(k32.GetLogicalDrives())
        k32.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
        k32.GetDriveTypeW.restype = ctypes.c_uint
        for i in range(26):
            if not (mask & (1 << i)):
                continue
            letter = chr(ord("A") + i)
            root = f"{letter}:\\"
            typ = int(k32.GetDriveTypeW(root))
            # 2=可移动，3=固定，6=RAM 盘；网络盘/无介质光驱不扫，避免卡死。
            if typ in (2, 3, 6):
                roots.append(Path(root))
    except Exception:
        pass
    return roots


def _skip_dir_name(name: str, path: Path) -> bool:
    low = str(name or "").lower()
    if low in {
        "$recycle.bin", "system volume information", "winsxs", "servicing",
        "assembly", "package cache", "node_modules", ".git", "__pycache__",
    }:
        return True
    # 只跳 AppData\Local\Temp，不误伤用户自己的 Temp 文件夹。
    if low == "temp" and "appdata\\local" in str(path).lower():
        return True
    return False


def _is_reparse(entry) -> bool:
    if os.name != "nt":
        return False
    try:
        attrs = int(entry.stat(follow_symlinks=False).st_file_attributes)
        return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except Exception:
        return False


def _full_scan_lossless(progress=None) -> dict:
    global _LOSSLESS_LAST_PROGRESS
    started = time.monotonic()
    roots = _local_drive_roots()
    scanned = 0
    candidates: list[dict] = []
    near: list[dict] = []
    checked: list[str] = []
    callback = progress or _LOSSLESS_SCAN_PROGRESS

    def emit(current: str = "", force: bool = False):
        if not callback:
            return
        if not force and scanned % 2000 != 0:
            return
        data = {"phase": "scan", "roots": [str(x) for x in roots],
                "current": current, "scanned_dirs": scanned,
                "elapsed": round(time.monotonic() - started, 1),
                "candidates": len(candidates)}
        with _LOCK:
            _LOSSLESS_LAST_PROGRESS.clear()
            _LOSSLESS_LAST_PROGRESS.update(data)
        try:
            callback(dict(data))
        except Exception:
            pass

    emit("", force=True)
    for root in roots:
        if _LOSSLESS_SCAN_CANCEL.is_set():
            break
        checked.append(str(root))
        stack = [root]
        while stack:
            if _LOSSLESS_SCAN_CANCEL.is_set():
                break
            cur = stack.pop()
            scanned += 1
            has_exe = ""
            name_match = "lossless" in cur.name.lower()
            try:
                with os.scandir(_extended_path(cur)) as it:
                    for entry in it:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if _is_reparse(entry):
                                    continue
                                child = Path(_strip_extended(entry.path))
                                if _skip_dir_name(entry.name, child):
                                    continue
                                stack.append(child)
                            elif entry.is_file(follow_symlinks=False):
                                if entry.name.lower() == "losslessscaling.exe":
                                    has_exe = _strip_extended(entry.path)
                        except Exception:
                            continue
            except (PermissionError, OSError):
                # 单个目录无权限/被占用，不影响继续扫其他目录。
                pass
            if has_exe:
                info = _inspect_lossless(Path(has_exe).parent, "全盘扫描")
                if info:
                    candidates.append(info)
            elif name_match:
                try:
                    fs = [p.name.lower() for p in cur.iterdir() if p.is_file()]
                    if any(n.endswith((".zip", ".7z")) and "lossless" in n for n in fs):
                        near.append({"dir": str(cur), "reason": "压缩包未解压"})
                    elif cur.name.lower().startswith(("lossless scaling", "losslessscaling")):
                        near.append({"dir": str(cur), "reason": "目录存在但缺少 exe"})
                except Exception:
                    pass
            emit(str(cur))

    candidates.sort(key=_candidate_key, reverse=True)
    elapsed = time.monotonic() - started
    if candidates:
        best = dict(candidates[0])
        best["candidates"] = candidates[:8]
        best["scanned_dirs"] = scanned
        best["elapsed"] = round(elapsed, 2)
        best["checked"] = checked
        return best
    out = _miss("全盘扫描未找到 LosslessScaling.exe", checked=checked,
                scanned_dirs=scanned, elapsed=elapsed, near=near)
    out["roots"] = [str(x) for x in roots]
    out["cancelled"] = bool(_LOSSLESS_SCAN_CANCEL.is_set())
    return out


# 注册 .reg


def _reg_text(path: Path) -> str:
    raw = path.read_bytes()[:4096]
    # 不能先试 utf-16：普通的 ASCII .reg（如本机这份 120 字节文件）长度
    # 常常是偶数，utf-16 会“成功”解出一串乱码，导致文件头永远校验失败。
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except Exception:
            pass
    if raw[:3] == b"\xef\xbb\xbf":
        try:
            return raw.decode("utf-8-sig")
        except Exception:
            pass
    sample = raw[:2048]
    zeros = sample[1::2].count(0)
    if len(sample) > 64 and zeros > len(sample) / 4:
        try:
            return raw.decode("utf-16-le")
        except Exception:
            pass
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "ignore")


def validate_reg(path) -> tuple[bool, str]:
    try:
        p = Path(path)
        if p.suffix.lower() != ".reg" or not p.is_file():
            return False, "不是 .reg 文件"
        if p.stat().st_size > 262144:
            return False, "注册文件超过 256 KB，拒绝自动导入"
        head = _reg_text(p).lstrip("\ufeff \t\r\n")
        if not (head.startswith("Windows Registry Editor Version 5.00")
                or head.startswith("REGEDIT4")):
            return False, "文件头不是标准 .reg 格式"
        return True, ""
    except Exception as e:
        return False, f"读取失败：{e}"


def import_lossless_reg(path, admin: bool = False) -> dict:
    p = Path(path)
    ok, why = validate_reg(p)
    if not ok:
        return {"ok": False, "needs_admin": False, "text": why, "returncode": -1}
    reg_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "reg.exe"
    if admin and os.name == "nt":
        try:
            r = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", str(reg_exe), f'import "{p}"', None, 1)
            if int(r) > 32:
                return {"ok": False, "needs_admin": False, "admin_started": True,
                        "text": "已发起管理员 UAC；请在系统弹窗里确认，导入结果以注册表为准。"}
            return {"ok": False, "needs_admin": True,
                    "text": f"UAC 启动失败（ShellExecute={int(r)}）"}
        except Exception as e:
            return {"ok": False, "needs_admin": True, "text": f"UAC 启动失败：{e}"}
    try:
        proc = subprocess.run([str(reg_exe), "import", str(p)],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=15,
                              creationflags=CREATE_NO_WINDOW)
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        if proc.returncode == 0:
            return {"ok": True, "needs_admin": False, "text": "注册表已导入",
                    "returncode": 0, "output": out}
        low = out.lower()
        needs = ("access is denied" in low or "拒绝访问" in out or
                 "requires elevation" in low or proc.returncode == 5)
        return {"ok": False, "needs_admin": needs, "returncode": proc.returncode,
                "text": ("需要管理员权限" if needs else "自动导入失败") +
                        (f"：{out}" if out else ""),
                "output": out}
    except Exception as e:
        return {"ok": False, "needs_admin": False, "text": f"调用 reg.exe 失败：{e}"}


# 启动 Lossless Scaling


def _process_path(pid: int) -> str:
    if os.name != "nt" or not pid:
        return ""
    try:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD)]
        k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        h = k32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(2048)
            size = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value
        finally:
            k32.CloseHandle(h)
    except Exception:
        pass
    return ""


def _visible_window_for_pid(pid: int) -> int:
    """返回该进程第一个可见顶层窗口句柄；没有返回 0。"""
    if os.name != "nt" or not pid:
        return 0
    try:
        u = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(hwnd, _lparam):
            try:
                if not u.IsWindowVisible(hwnd):
                    return True
                owner = ctypes.c_ulong()
                u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                if int(owner.value) == int(pid):
                    found.append(int(hwnd))
                    return False
            except Exception:
                pass
            return True

        u.EnumWindows(_cb, 0)
        return found[0] if found else 0
    except Exception:
        return 0


def _lossless_ini_paths() -> list[Path]:
    """LSFG 3.2.2 的 config.ini 只读候选；不递归扫盘。"""
    out: list[Path] = []
    seen = set()
    roots = []
    try:
        info = find_lossless(allow_scan=False, fast_only=True)
        exe = info.get("exe") or info.get("path") or ""
        if exe:
            roots.append(Path(exe).parent)
    except Exception:
        pass
    for env in ("APPDATA", "LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base:
            roots.append(Path(base) / "Lossless Scaling")
    for root in roots:
        try:
            p = root / "config.ini"
            key = os.path.normcase(str(p))
            if key in seen:
                continue
            seen.add(key)
            out.append(p)
        except Exception:
            continue
    return out


def ensure_lossless_game_profile(game_exe: str = "", game_dir: str = "",
                                 multiplier: int = 2, capture_api: str = "auto",
                                 auto_scale: bool = True,
                                 restart_if_running: bool = False,
                                 write: bool = True,
                                 ini_path: str = "") -> dict:
    """为 LSFG 准备游戏档，但不写它没有公开的结构。

    LSFG 3.2.2 的 config.ini 只有 [rendering]/[capture]/[lsfg]/[fps_counter]
    四段全局键，没有 per-game profile 文件；倍数、捕获 API、缩放类型都
    存在它自己的界面状态里。所以这里只做两件可验证的事：

    1. 把 [lsfg] base_framerate_threshold 调到一个能接受 15–30 fps 基帧的值
       （低于默认 10 会让 LSFG 认为源帧率过低而不生成）；
    2. 返回 written=False + 明确的界面操作说明，让用户/UI 在 LSFG 里确认 2×。

    任何失败都返回 ok=False 的说明，不抛异常，不影响游戏启动。
    """
    mult = max(1, min(4, int(multiplier or 2)))
    info: dict = {
        "ok": True, "written": False, "already": False, "deferred": False,
        "multiplier": mult, "capture_api": str(capture_api or "auto"),
        "auto_scale": bool(auto_scale), "game_exe": str(game_exe or ""),
        "game_dir": str(game_dir or ""), "ini": "",
        "text": "",
    }
    try:
        if lossless_pid() and not restart_if_running and not ini_path:
            info["deferred"] = True
            info["text"] = ("LSFG 正在运行，配置暂缓写入；本次按已运行的 LSFG 档位继续。"
                            f"请在 LSFG 里确认帧生成 {mult}×。")
            return info
    except Exception:
        pass

    target = Path(ini_path) if ini_path else next(
        (p for p in _lossless_ini_paths() if p.is_file()), None)
    if target is None or not target.is_file():
        info["text"] = (f"没找到 LSFG 的 config.ini；不改它的配置。"
                        f"请在 LSFG 界面里把帧生成设为 {mult}×（捕获 API 用 Auto）。")
        return info
    info["ini"] = str(target)

    try:
        raw = target.read_text(encoding="utf-8", errors="ignore")
    except Exception as e:
        info["ok"] = False
        info["text"] = f"读取 LSFG config.ini 失败：{e}；请在 LSFG 里手动设 {mult}×。"
        return info

    # 只在 [lsfg] 段内改 base_framerate_threshold；不新增段、不碰其他键。
    lines = raw.splitlines()
    section = ""
    idx = -1
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip().lower()
            continue
        if section == "lsfg" and s.split("=")[0].strip().lower() == "base_framerate_threshold":
            idx = i
            break

    if idx < 0:
        info["text"] = (f"LSFG config.ini 没有 [lsfg] base_framerate_threshold，"
                        f"按原样使用；请在 LSFG 界面里确认帧生成 {mult}×。")
        return info

    old_line = lines[idx]
    try:
        old_val = float(old_line.split("=", 1)[1].strip())
    except Exception:
        old_val = -1.0
    # 5120p 兼容档世界约 15–22 fps；阈值必须低于它，否则 LSFG 不生成。
    want = 5
    if old_val == want:
        info["already"] = True
        info["text"] = (f"LSFG 已就绪：base_framerate_threshold={want}，"
                        f"请在 LSFG 界面里确认帧生成 {mult}×。")
        return info

    lines[idx] = f"base_framerate_threshold = {want}"
    if not write:
        info["text"] = (f"只检测：LSFG base_framerate_threshold 当前 {old_val:g}，"
                        f"建议 {want}（未写入）。")
        return info
    backup = target.with_suffix(".ini.victory.bak")
    try:
        if not backup.is_file():
            backup.write_text(raw, encoding="utf-8")
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        info["written"] = True
        info["text"] = (f"已把 LSFG base_framerate_threshold 从 {old_val:g} 调到 {want}"
                        f"（备份 {backup.name}）；请在 LSFG 界面里确认帧生成 {mult}×。")
    except Exception as e:
        info["ok"] = False
        info["text"] = f"写入 LSFG config.ini 失败：{e}；请在 LSFG 里手动设 {mult}×。"
    return info


def launch_lossless(path=None, confirm_timeout: float = 0.0) -> dict:
    """拉起 Lossless Scaling；已运行则共用。

    path 必须是检测到的 LosslessScaling.exe；不接收任意命令。
    confirm_timeout>0 时额外等待主窗口出现，并在 window 字段返回是否确认。
    """
    wait_s = max(0.0, float(confirm_timeout or 0.0))
    target = Path(path) if path else None
    # 显式路径优先校验：路径不存在时不能因为另一个 LSFG 实例正在运行
    # 就返回成功，否则 UI 会以为用户指定的目录/版本已经可用。
    if target is not None and not target.is_file():
        return {"ok": False, "pid": 0, "started": False, "window": False,
                "text": f"指定的 LosslessScaling.exe 不存在：{target}"}
    pid = lossless_pid()
    if pid:
        actual = _process_path(pid)
        if target and actual:
            try:
                if os.path.normcase(os.path.abspath(actual)) != os.path.normcase(
                        os.path.abspath(str(target))):
                    return {"ok": True, "pid": pid, "started": False,
                            "window": bool(_visible_window_for_pid(pid)),
                            "text": f"Lossless Scaling 已在运行（PID {pid}），但路径不同："
                                    f"{actual}；本次不会静默换版本，请先关闭旧实例。"}
            except Exception:
                pass
        hwnd = _visible_window_for_pid(pid)
        if wait_s > 0 and not hwnd:
            deadline = time.time() + wait_s
            while time.time() < deadline and not hwnd:
                time.sleep(0.25)
                hwnd = _visible_window_for_pid(pid)
        return {"ok": True, "pid": pid, "started": False,
                "window": bool(hwnd),
                "text": f"Lossless Scaling 已在运行（PID {pid}）。"}

    if target is None:
        info = find_lossless(allow_scan=False, fast_only=True)
        target = Path(info.get("exe") or info.get("path") or "")
    if not target or not target.is_file():
        return {"ok": False, "pid": 0, "started": False, "window": False,
                "text": "没有找到可用的 LosslessScaling.exe；请先下载/解压并选择目录。"}
    valid, reason, _meta = validate_lossless_exe(target)
    if not valid:
        return {"ok": False, "pid": 0, "started": False, "window": False,
                "text": f"LSFG 组件校验未通过：{reason}；请重新解压完整目录。"}
    try:
        proc = subprocess.Popen([str(target)], cwd=str(target.parent),
                                creationflags=0x00000008)  # DETACHED_PROCESS
    except Exception as e:
        return {"ok": False, "pid": 0, "started": False, "window": False,
                "text": f"启动失败：{e}"}
    deadline = time.time() + max(wait_s, 1.4)
    pid2 = 0
    hwnd = 0
    while time.time() < deadline:
        time.sleep(0.35)
        pid2 = lossless_pid() or pid2
        if pid2:
            hwnd = _visible_window_for_pid(pid2)
            if hwnd or wait_s <= 0:
                break
    if pid2:
        return {"ok": True, "pid": pid2, "started": True, "window": bool(hwnd),
                "text": f"已启动 Lossless Scaling（PID {pid2}）。",
                "exe": str(target)}
    return {"ok": True, "pid": proc.pid, "started": True, "window": bool(hwnd),
            "text": "已拉起 Lossless Scaling，但还没枚举到进程；先继续启动游戏，"
                    "窗口出现后再激活。", "exe": str(target)}


def _process_names() -> list[tuple[int, str]]:
    """Toolhelp 枚举进程，返回 [(pid, exe_name_lower)]；失败返回 []。"""
    if os.name != "nt":
        return []
    try:
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260),
            ]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.Process32FirstW.argtypes = [wintypes.HANDLE,
                                        ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32FirstW.restype = wintypes.BOOL
        k32.Process32NextW.argtypes = [wintypes.HANDLE,
                                       ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32NextW.restype = wintypes.BOOL
        h = k32.CreateToolhelp32Snapshot(0x00000002, 0)
        if not h or int(h) == -1:
            return []
        out = []
        try:
            e = PROCESSENTRY32W()
            e.dwSize = ctypes.sizeof(e)
            ok = k32.Process32FirstW(h, ctypes.byref(e))
            while ok:
                out.append((int(e.th32ProcessID), str(e.szExeFile).lower()))
                ok = k32.Process32NextW(h, ctypes.byref(e))
        finally:
            k32.CloseHandle(h)
        return out
    except Exception:
        return []


def lossless_pid() -> int:
    for pid, name in _process_names():
        if name == "losslessscaling.exe":
            return pid
    return 0


def send_lossless_hotkey() -> dict:
    """发送默认 Ctrl+Alt+S（LSFG 的 Scale 快捷键）。

    只在用户勾选“自动发送快捷键”时调用；用户改过快捷键就会失效，
    所以界面必须写清楚这是“默认快捷键”，不是保证生效。
    """
    if os.name != "nt":
        return {"ok": False, "text": "非 Windows"}
    try:
        u = ctypes.windll.user32
        u.keybd_event(0x11, 0, 0, 0)   # Ctrl
        u.keybd_event(0x12, 0, 0, 0)   # Alt
        u.keybd_event(0x53, 0, 0, 0)   # S
        time.sleep(0.12)
        u.keybd_event(0x53, 0, 2, 0)
        u.keybd_event(0x12, 0, 2, 0)
        u.keybd_event(0x11, 0, 2, 0)
        return {"ok": True, "text": "已发送 Ctrl+Alt+S（LSFG 默认激活快捷键）。"}
    except Exception as e:
        return {"ok": False, "text": f"发送快捷键失败：{e}"}


# 插帧能力判定


def afmf_capability(force: bool = False) -> dict:
    if force:
        _drop_cache("afmf")
    return _cached("afmf", _DEFAULT_TTL, _calc_afmf)


FSR_MODES = ("off", "quality", "balanced", "performance")


def fsr_capability(exe=None, root=None, requested: str = "off") -> dict:
    """FSR 3.1 超分 / FSR3 帧生成的真实能力。

    事实边界：
      · FidelityFX 超分：游戏包带 amd_fidelityfx_loader_xbox.dll 和
        amd_fidelityfx_upscaler_xbox.dll 时可走 VICTORY_FSR_4K；
      · FSR3 帧生成：需要游戏在交换链里集成 FG，外部 DLL 不能“硬开”；
        本移植层上游没有该接口，所以 capacity=False，不做假开关。
    """
    root = Path(root) if root else Path(".")
    exe = Path(exe) if exe else (root / "bin" / "victory.exe")
    parent = exe.parent
    loader = parent / "amd_fidelityfx_loader_xbox.dll"
    upscaler = parent / "amd_fidelityfx_upscaler_xbox.dll"
    req = str(requested or "off").strip().lower()
    if req in ("1", "true", "yes", "on", "4k"):
        req = "quality"
    if req not in FSR_MODES:
        req = "off"
    out = {
        "requested": req, "usable": False, "effective": False,
        "loader": str(loader), "upscaler": str(upscaler),
        "loader_ok": loader.is_file(), "upscaler_ok": upscaler.is_file(),
        "level": "na", "reasons": [], "conditions": [],
        "fg": {
            "supported": False, "level": "na",
            "reason": "FSR3 帧生成需要游戏交换链集成，上游没有暴露该接口；"
                      "外部 DLL 强行注入只会黑屏/被反作弊拦截，本启动器不做假开关。",
        },
    }
    if not out["loader_ok"]:
        out["reasons"].append("缺 amd_fidelityfx_loader_xbox.dll（四件套之一）")
    if out["loader_ok"] and not out["upscaler_ok"]:
        out["reasons"].append("缺 amd_fidelityfx_upscaler_xbox.dll；"
                              "只有 loader 不能完成 FSR 超分")
    out["usable"] = bool(out["loader_ok"] and out["upscaler_ok"])
    out["level"] = "ok" if out["usable"] else ("warn" if out["loader_ok"] else "na")
    out["effective"] = bool(out["usable"] and req != "off")
    out["conditions"] = [
        "仅 AMD FidelityFX 超分路径；不是 FSR3 帧生成",
        "请求值：VICTORY_FSR_4K=quality/balanced/performance",
        "组件：loader + upscaler 必须在 exe 同目录（游戏包自带）",
        "确认：启动日志出现 FSR/FidelityFX 初始化；没有就回退原生",
    ]
    if out["usable"] and req == "off":
        out["reasons"].append("组件可用，但当前未请求 FSR 超分")
    return out


def _calc_afmf() -> dict:
    si = system_info()
    g = primary_gpu()
    out = {
        "usable": False, "level": "na", "vendor": "", "family": "",
        "driver": "", "driver_source": "", "driver_ok": None,
        "exclusive_only": False, "conditions": [], "reasons": [],
        "pros": ["驱动级，不改游戏文件", "RX 7000/9000 无边框全屏可用",
                 "ALT+R 能看到实际插帧状态"],
        "cons": ["必须 AMD Software 里手动开 AFMF", "VSync 必须关",
                 "基础帧低于 40 时延迟明显", "RX 6000 只支持独占全屏"],
    }
    if not g:
        out["reasons"].append("没有检测到可用显卡")
        return out
    out["vendor"] = g.get("vendor_key", "")
    out["family"] = g.get("family", "")
    if out["vendor"] != "amd":
        out["reasons"].append("不是 AMD 显卡：AFMF 是 Radeon 驱动专属")
        return out
    family = out["family"]
    if family in ("rdna1", "gcn", "unknown"):
        out["reasons"].append(f"显卡代际 {family} 不在 AFMF 支持列表（RX 6000/7000+）")
        return out
    driver, source = adrenalin_version()
    out["driver"], out["driver_source"] = driver, source
    if driver:
        out["driver_ok"] = version_tuple(driver) >= AFMF_MIN_DRIVER
        if not out["driver_ok"]:
            out["reasons"].append(
                f"Adrenalin {driver} 低于 25.3.1；AFMF 2.1 需要 25.3.1+")
    else:
        out["driver_ok"] = None
        out["reasons"].append("没读到 Adrenalin 版本（不能确认 ≥25.3.1，以 ALT+R 为准）")
    if family == "rdna2":
        out["exclusive_only"] = True
        out["reasons"].append(
            "RX 6000 的 AFMF 只在“独占全屏”生效；本移植层只创建窗口/无边框，"
            "无法进入独占全屏，所以在本启动器里不可用")
        out["level"] = "bad"
        return out
    out["usable"] = bool(out["driver_ok"] is not False)
    out["level"] = "ok" if out["usable"] and out["driver_ok"] else "warn"
    out["conditions"] = [
        "显示模式：无边框全屏（启动器会接管窗口）",
        "VSync：游戏用 Present(0) 已经不等垂直同步；驱动里也要关 VSync",
        "驱动：AMD Software 25.3.1+，手动打开 AFMF / HYPR-RX",
        "确认：进游戏按 ALT+R，看驱动叠加层是否显示 AFMF 生效",
    ]
    if family in ("rdna3-igpu", "rdna3.5-igpu"):
        out["level"] = "warn"
        out["reasons"].append("核显 AFMF 可用但带宽有限，基础帧低时收益差")
    if family == "rdna4":
        out["reasons"].append("RDNA4 是否开放 AFMF 取决于驱动版本，以 ALT+R 为准")
    return out


def lsfg_capability(force: bool = False, allow_scan: bool = True,
                    fast_only: bool = False, progress=None) -> dict:
    if force:
        _drop_cache("lsfg")
    if not force:
        with _LOCK:
            hit = _CACHE.get("lsfg")
        if hit and time.time() - hit[0] < _DEFAULT_TTL:
            return hit[1]
    value = _calc_lsfg(allow_scan=allow_scan, fast_only=fast_only, progress=progress)
    with _LOCK:
        _CACHE["lsfg"] = (time.time(), value)
    return value


def _calc_lsfg(allow_scan: bool = True, fast_only: bool = False, progress=None) -> dict:
    si = system_info()
    info = find_lossless(allow_scan=allow_scan, fast_only=fast_only, progress=progress)
    build = _int(si.get("build"))
    out = {
        "usable": False, "level": "na", "found": bool(info.get("found")),
        "valid": bool(info.get("valid", True)),
        "valid_reason": info.get("valid_reason", ""),
        "path": info.get("path", ""), "exe": info.get("exe", ""),
        "dir": info.get("dir", ""), "reg": info.get("reg", ""),
        "version": info.get("version", ""), "source": info.get("source", ""),
        "scanning": bool(info.get("scanning")), "scanned_dirs": int(info.get("scanned_dirs") or 0),
        "elapsed": info.get("elapsed") or 0, "download_url": LSFG_DOWNLOAD_URL,
        "conditions": [], "reasons": list(info.get("reasons") or []),
        "pros": ["任意 GPU 可用，不挑硬件", "不改游戏，任何窗口都能插",
                 "2×/3×/4× 可选，LSFG 3.x 延迟比 2.x 低"],
        "cons": ["付费软件，启动器不能代替授权", "多一层捕获/合成，延迟增加",
                 "基础帧低于 30 会明显拖影/鬼影", "独占全屏不支持"],
    }
    if build and build < LSFG_MIN_BUILD:
        out["reasons"].append(
            f"Windows build {build} 低于 2004（19041）；LSFG 3.x 不支持")
        return out
    if not info.get("found"):
        if not out["reasons"]:
            out["reasons"].append("没有找到 LosslessScaling.exe（可下载/选择目录）")
        return out
    if not info.get("valid", True):
        out["reasons"].append(info.get("valid_reason") or
                              "LosslessScaling.exe 校验未通过，可能没解压完整")
        return out
    out["usable"] = True
    out["level"] = "ok"
    out["conditions"] = [
        "显示模式：窗口/无边框全屏（不能独占全屏）",
        "先在 Lossless Scaling 里选好 LSFG 倍数（2×/3×/4×），启动器按同倍数算基帧",
        "基础帧 ≥30，建议 40+、1080p 60 最稳；把游戏帧率锁在刷新率÷倍数",
        "Win10 捕获 API 选 WGC（DXGI 捕获在部分 Win10 版本不稳）",
        "GPU 要留余量；同一张卡既跑游戏又跑 LSFG，基础帧会掉一点",
    ]
    if build and build < 22000:
        out["conditions"].append(
            "Win10 专属：先在 LSFG 里把 Capture API 设为 WGC；DXGI 仅作排障备选")
    return out


# Victory 的 title 自己固定 30 fps（官方 apps/victory/src/play.rs 的 --fps 注释：
# "30: the title's own rate"）。外部插帧只能在引擎输出之上做倍数；
# 按显示器刷新率反推（240÷2=120）会让引擎根本喂不满，输入输出整段错位。
TITLE_FPS = 30


def recommended_fps(refresh: int, multiplier: int = 2, mode: str = "lsfg",
                    engine_fps: int = TITLE_FPS) -> tuple[int, str]:
    """算插帧基帧；返回 (fps, 说明)。

    engine_fps > 0 时以引擎真实帧率为准，不再拿刷新率÷倍数反推。
    engine_fps=0 才退回旧公式（用于没有游戏上下文的独立测算）。
    """
    refresh = max(30, min(500, _int(refresh, 60)))
    mult = max(2, min(20, _int(multiplier, 2)))
    if mode == "afmf":
        mult = 2
    eng = _int(engine_fps, 0)
    if eng > 0:
        fps = max(15, min(refresh, eng))
        out_fps = fps * mult
        note = f"{fps} fps 基帧 × {mult}× ≈ {out_fps} fps（显示器 {refresh}Hz）"
        if out_fps > refresh:
            note += f"；已超过刷新率，建议改 {max(2, refresh // fps)}×"
        elif out_fps == refresh:
            note += "；正好贴满刷新率"
        return fps, note
    target = refresh / mult
    fps = int(target)
    note = ""
    if fps < 30:
        fps = 30
        note = (f"{refresh}Hz 下 {mult}× 的目标只有 {target:.1f} fps，低于 30；"
                "已按 30 锁，实际会超过刷新率，插帧收益很差")
    elif mode == "lsfg":
        note = (f"{refresh}Hz ÷ {mult}× = {fps} fps；"
                "LSFG 里也要把倍数设成同一个值")
    else:
        note = f"{refresh}Hz ÷ 2 = {fps} fps（AFMF 按 2× 估算）"
    return fps, note


def win10_report(agility_dir: Optional[Path] = None) -> dict:
    si = system_info()
    build = _int(si.get("build"))
    ubr = _int(si.get("ubr"))
    hags = hags_state()
    mpo = mpo_state()
    dvr = gamedvr_state()
    agility = {"path": "", "version": "", "ok": False}
    if agility_dir:
        p = Path(agility_dir) / "D3D12Core.dll"
        agility["path"] = str(p)
        if p.is_file():
            v = _file_version(p)
            agility["version"] = v
            agility["ok"] = version_tuple(v)[:2] >= AGILITY_MIN[:2]
    ubr_ok = None
    if build == 19045:
        ubr_ok = ubr >= 3393
    return {
        "build": build, "ubr": ubr, "caption": si.get("caption", ""),
        "is_win10": bool(build and build < 22000),
        "ubr_ok": ubr_ok,
        "hags": hags, "mpo": mpo, "dvr": dvr, "agility": agility,
        "text": (f"Win10 build {build}.{ubr}" if build and build < 22000
                 else f"Windows build {build}.{ubr}"),
    }


# 配置归一化


def normalize_external(raw) -> dict:
    out = {"mode": "off", "multiplier": 2, "borderless": True,
           "auto_hotkey": False, "lossless_dir": "", "lossless_reg": "",
           "lossless_reg_mtime": 0.0}
    if not isinstance(raw, dict):
        return out
    mode = str(raw.get("mode") or "off").strip().lower()
    if mode in ("off", "afmf", "lsfg"):
        out["mode"] = mode
    try:
        mult = int(raw.get("multiplier"))
        if 2 <= mult <= 4:
            out["multiplier"] = mult
    except Exception:
        pass
    for k in ("borderless", "auto_hotkey"):
        if k in raw:
            out[k] = bool(raw.get(k))
    for k in ("lossless_dir", "lossless_reg"):
        if k in raw:
            out[k] = str(raw.get(k) or "").strip()
    try:
        out["lossless_reg_mtime"] = float(raw.get("lossless_reg_mtime") or 0)
    except Exception:
        out["lossless_reg_mtime"] = 0.0
    return out


def normalize_win10(raw) -> dict:
    out = {"boost": True, "gamedvr_off": False, "mpo_fix": False,
           "hags_state": "", "hags_applied_at": "",
           "mpo_applied_at": "", "gamedvr_applied_at": "",
           "history": []}
    if not isinstance(raw, dict):
        return out
    for k in ("boost", "gamedvr_off", "mpo_fix"):
        if k in raw:
            out[k] = bool(raw.get(k))
    for k in ("hags_state", "hags_applied_at", "mpo_applied_at",
              "gamedvr_applied_at"):
        if k in raw:
            out[k] = str(raw.get(k) or "")
    hist = raw.get("history")
    if isinstance(hist, list):
        out["history"] = [dict(x) for x in hist[-20:] if isinstance(x, dict)]
    return out


def status_snapshot(agility_dir: Optional[Path] = None, progress=None,
                    force: bool = False) -> dict:
    """给 UI 用的一份短状态；所有子调用都有缓存；force 跳过 lsfg 缓存。"""
    si = system_info()
    g = primary_gpu()
    disp = display_info()
    return {
        "system": si,
        "gpu": g,
        "display": disp,
        "afmf": afmf_capability(),
        "lsfg": lsfg_capability(force=force, allow_scan=True, progress=progress),
        "win10": win10_report(agility_dir),
        "lossless_pid": lossless_pid(),
    }
