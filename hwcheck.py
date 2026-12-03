#!/usr/bin/env python3
# coding: utf8
"""配置体检：固态盘 / CPU / 显卡 / 内存 / 游戏盘剩余空间。

只用标准库 + Windows 自带的 PowerShell（CIM）查询，不装第三方包。
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

import hardware_identity

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { $OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$cpu = Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors, MaxClockSpeed, Architecture, AddressWidth, L3CacheSize, VirtualizationFirmwareEnabled, VMMonitorModeExtensions, SecondLevelAddressTranslationExtensions
$gpuMem = @()
$gpuReg = @()
foreach ($k in (Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}' -ErrorAction SilentlyContinue)) {
  $p = Get-ItemProperty $k.PSPath -ErrorAction SilentlyContinue
  $q = $p.'HardwareInformation.qwMemorySize'
  if ($p.DriverDesc) {
    $gpuReg += [pscustomobject]@{
      Name = $p.DriverDesc; PNPDeviceID = $p.MatchingDeviceId; VramBytes = $q;
      DriverVersion = $p.DriverVersion; DriverDate = $p.DriverDate;
      Status = $p.DeviceStatus; ConfigManagerErrorCode = $p.ConfigManagerErrorCode;
      AdapterCompatibility = $p.ProviderName
    }
  }
  if ($q -gt 0) {
    $gpuMem += [pscustomobject]@{ id = $p.MatchingDeviceId; name = $p.DriverDesc; mem = $q }
  }
}
$gpuList = @()
foreach ($g in (Get-CimInstance Win32_VideoController)) {
  $mem = 0
  foreach ($m in $gpuMem) {
    if ($m.id -and $g.PNPDeviceID -like "$($m.id)*") { $mem = $m.mem; break }
  }
  if ($mem -le 0) {
    foreach ($m in $gpuMem) {
      if ($m.name -and $m.name -eq $g.Name) { $mem = $m.mem; break }
    }
  }
  $gpuList += [pscustomobject]@{
    Name = $g.Name; AdapterRAM = $g.AdapterRAM; DriverVersion = $g.DriverVersion;
    DriverDate = $g.DriverDate; AdapterCompatibility = $g.AdapterCompatibility;
    PNPDeviceID = $g.PNPDeviceID; VideoProcessor = $g.VideoProcessor;
    Status = $g.Status; ConfigManagerErrorCode = $g.ConfigManagerErrorCode; VramBytes = $mem;
    CurrentHorizontalResolution = $g.CurrentHorizontalResolution;
    CurrentVerticalResolution = $g.CurrentVerticalResolution;
    CurrentRefreshRate = $g.CurrentRefreshRate;
    VideoModeDescription = $g.VideoModeDescription
  }
}
$mem = Get-CimInstance Win32_PhysicalMemory | Select-Object Capacity, Speed, Manufacturer, PartNumber
$disks = Get-CimInstance -Namespace root\Microsoft\Windows\Storage -ClassName MSFT_PhysicalDisk |
         Select-Object DeviceId, FriendlyName, MediaType, BusType, Size
$map = @()
foreach ($d in (Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3")) {
  $letter = $d.DeviceID.Substring(0,1)
  $part = $null
  try { $part = Get-Partition -DriveLetter $letter -ErrorAction Stop } catch { $part = $null }
  if (-not $part) {
    try {
      $vol = Get-Volume -DriveLetter $letter -ErrorAction Stop
      if ($vol.UniqueId) { $part = Get-Partition -UniqueId $vol.UniqueId -ErrorAction Stop }
    } catch { $part = $null }
  }
  $diskNo = -1
  if ($part) { $diskNo = [int]$part.DiskNumber }
  $map += [pscustomobject]@{ letter = $letter; disk = $diskNo;
                             size = $d.Size; free = $d.FreeSpace;
                             volume = $d.VolumeSerialNumber; label = $d.VolumeName }
}
$sys = Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer, Model, PCSystemType, HypervisorPresent, TotalPhysicalMemory
$os = Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber, OSArchitecture
$vram = 0
foreach ($m in $gpuMem) { if ($m.mem -gt $vram) { $vram = $m.mem } }
function FV($p) { try { if (Test-Path -LiteralPath $p) { (Get-Item -LiteralPath $p).VersionInfo.FileVersion } else { "" } } catch { "" } }
$sys32 = Join-Path $env:WINDIR 'System32'
$files = [pscustomobject]@{
  d3d12 = (FV (Join-Path $sys32 'd3d12.dll'));
  d3d12core = (FV (Join-Path $sys32 'D3D12Core.dll'));
  dxgi = (FV (Join-Path $sys32 'dxgi.dll'));
  vcruntime = (FV (Join-Path $sys32 'vcruntime140.dll'));
  msvcp = (FV (Join-Path $sys32 'msvcp140.dll'));
}
$longPaths = 0
try { $longPaths = [int](Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' -Name LongPathsEnabled -ErrorAction Stop).LongPathsEnabled } catch { $longPaths = 0 }
[pscustomobject]@{ cpu = $cpu; gpu = $gpuList; gpu_reg = $gpuReg; mem = $mem; disks = $disks; map = $map; sys = $sys; os = $os; vram = $vram; files = $files; long_paths = $longPaths } |
  ConvertTo-Json -Depth 6 -Compress
"""


_PS_CACHE: dict = {"t": 0.0, "data": None}


def _decode(raw: bytes) -> str:
    """PowerShell 可能吐 UTF-8（已改编码）、GBK（老系统/被策略改回）、带 BOM。"""
    if not raw:
        return ""
    raw = raw.replace(b"\x00", b"")
    for enc in ("utf-8-sig", "utf-8", "gbk", "cp936", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return ""


def _run_ps(timeout: float = 30.0, use_cache: bool = True,
            fresh: bool = False) -> dict:
    """跑一次 CIM 查询。带 120 秒缓存：体检页和磁盘类型判断共用同一次结果。"""
    if os.name != "nt":
        return {}
    import time as _t
    if fresh:
        _PS_CACHE["data"] = None
        _PS_CACHE["t"] = 0.0
    if use_cache and _PS_CACHE["data"] is not None and _t.time() - _PS_CACHE["t"] < 120:
        return _PS_CACHE["data"]
    out = {}
    for exe in ("powershell.exe", "pwsh.exe"):
        try:
            cp = subprocess.run(
                [exe, "-NoLogo", "-NoProfile", "-NonInteractive",
                 "-ExecutionPolicy", "Bypass", "-Command", PS_SCRIPT],
                capture_output=True, timeout=timeout,
                creationflags=_CREATE_NO_WINDOW,
            )
        except FileNotFoundError:
            continue            # 只有 PowerShell 7 的机器走 pwsh
        except Exception:
            break
        text = _decode(cp.stdout or b"")
        start = text.find("{")
        if start >= 0:
            body = text[start:]
            try:
                out = json.loads(body)
                break
            except Exception:
                # 末尾可能混进警告文本：截到最后一个右花括号再试一次
                end = body.rfind("}")
                if end > 0:
                    try:
                        out = json.loads(body[:end + 1])
                        break
                    except Exception:
                        pass
        break
    if isinstance(out, dict) and out:
        _PS_CACHE["data"] = out
        _PS_CACHE["t"] = _t.time()
    return out if isinstance(out, dict) else {}


def invalidate_cache() -> None:
    _PS_CACHE["data"] = None
    _PS_CACHE["t"] = 0.0
    _MEDIA_CACHE.clear()


def _as_list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _num(v, default=0) -> float:
    try:
        return float(v)
    except Exception:
        return default


GPU_STRONG = re.compile(r"(rtx\s?40|rtx\s?50|rtx\s?30[6-9]0|rtx\s?30[89]0\s?ti|rx\s?7[0-9]{3}|rx\s?9[0-9]{3})", re.I)
GPU_OK = re.compile(r"(rtx\s?20|rtx\s?30|rtx\s?40|rtx\s?50|gtx\s?16|gtx\s?10[6-8]0|rx\s?[5-9][0-9]{3}|arc\s?[ab])", re.I)
GPU_WEAK = re.compile(r"(uhd|hd\s?graphics|iris|vega\s?\d|gt\s?1030|gt\s?730|mx\d)", re.I)

IGPU_NAME = re.compile(r"(uhd|hd\s?graphics|iris|radeon\s?graphics|vega\s?\d|"
                       r"radeon\s?7[468]0m|780m|760m|740m|renoir|cezanne|rembrandt|"
                       r"phoenix|meteor\s?lake|arrow\s?lake|lunar\s?lake)", re.I)
DGPU_NAME = re.compile(r"(rtx|gtx|geforce|quadro|radeon\s?(rx|pro|vii)|firepro|"
                       r"instinct|arc\s?a\d|arc\s?b\d|dgpu)", re.I)


def _gpu_kind(g: dict) -> str:
    """用 PNP 厂商 + 型号判断独显/核显，避免只认枚举顺序。
    Intel 的 Arc 是独显；Intel UHD/Iris 是核显；AMD 的 RX/Radeon Pro 是独显，
    Radeon Graphics/Vega 集显是核显；NVIDIA 消费卡全部按独显。
    """
    name = str(g.get("Name", "") or "")
    pnp = str(g.get("PNPDeviceID", "") or "").upper()
    if re.search(r"arc\s?[ab]\d", name, re.I):
        return "dgpu"
    if "VEN_10DE" in pnp:
        return "dgpu"
    if "VEN_1002" in pnp:
        if re.search(r"(rx\s?\d|radeon\s?(pro|vii)|firepro|instinct)", name, re.I):
            return "dgpu"
        return "igpu"
    if "VEN_8086" in pnp:
        return "igpu"
    if IGPU_NAME.search(name):
        return "igpu"
    if DGPU_NAME.search(name):
        return "dgpu"
    return "other"


def _gpu_score(g: dict) -> tuple:
    kind = str(g.get("kind") or _gpu_kind(g))
    name = str(g.get("Name") or g.get("name") or "")
    vram = (_num(g.get("VramBytes")) or _num(g.get("AdapterRAM"))
            or _num(g.get("vram_gb")) * 1024 ** 3)
    strong = 1 if GPU_STRONG.search(name) else 0
    ok = 1 if GPU_OK.search(name) else 0
    # 有当前桌面分辨率的卡优先于“存在但没在输出”的卡（尤其双显卡）。
    active = 1 if _num(g.get("width")) > 0 else 0
    return (1 if kind == "dgpu" else 0, active, strong, ok, vram,
            1 if kind == "igpu" else 0)


# 虚拟显示/串流/远程桌面/模拟器：它们不是游戏实际渲染的卡。
VIRT_GPU = re.compile(
    r"(idd|indirect display|remote|basic display|basic render|mirror|virtual|"
    r"parsec|spacedesk|vmware|virtualbox|qemu|citrix|hyper-v|"
    r"gameviewer|向日葵|oray|todesk|wujie|无界|sunlogin|rustdesk|anydesk|"
    r"microsoft basic|displaylink|usb display|luminon|meta quest|oculus)", re.I)


def _gpu_vendor(name: str, pnp: str = "") -> str:
    return hardware_identity.gpu_vendor(name) or (
        "NVIDIA" if "ven_10de" in str(pnp).lower() else
        "AMD" if "ven_1002" in str(pnp).lower() else
        "Intel" if "ven_8086" in str(pnp).lower() else "")


def _vram_bytes(v) -> float:
    try:
        n = float(v or 0)
    except Exception:
        return 0.0
    if n <= 0:
        return 0.0
    # 注册表 qwMemorySize 是字节；极少数驱动给 KB/MB。大于 1TB 视为坏值。
    if 0 < n < 1024 ** 2:
        n *= 1024
    elif n > 1024 ** 4 * 4:
        return 0.0
    return n


def _gpu_candidate(raw: dict, source: str) -> dict:
    name = str(raw.get("Name") or raw.get("name") or "").strip()
    pnp = str(raw.get("PNPDeviceID") or raw.get("pnp") or "").strip()
    vram = _vram_bytes(raw.get("VramBytes") or raw.get("vram") or raw.get("AdapterRAM"))
    return {
        "name": name,
        "pnp": pnp,
        "vendor": _gpu_vendor(name, pnp),
        "vram_gb": round(vram / 1024 ** 3, 1) if vram else 0.0,
        "driver": _file_ver(raw.get("DriverVersion") or raw.get("driver")),
        "status": str(raw.get("Status") or raw.get("status") or ""),
        "error_code": int(_num(raw.get("ConfigManagerErrorCode")
                              or raw.get("error_code"), 0)),
        "width": int(_num(raw.get("CurrentHorizontalResolution") or raw.get("width"), 0)),
        "height": int(_num(raw.get("CurrentVerticalResolution") or raw.get("height"), 0)),
        "refresh": int(_num(raw.get("CurrentRefreshRate") or raw.get("refresh"), 0)),
        "source": source,
        "sources": [source],
        "virtual": bool(VIRT_GPU.search(name) or re.search(r"^(ROOT|SWD)\\DISPLAY", pnp, re.I)),
    }


def _run_nvidia_smi() -> list[dict]:
    if os.name != "nt":
        return []
    try:
        cp = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
             "--format=csv,noheader,nounits"],
            capture_output=True, timeout=6, creationflags=_CREATE_NO_WINDOW)
        text = _decode(cp.stdout or b"")
    except Exception:
        return []
    out = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2 or not parts[0]:
            continue
        try:
            mb = float(parts[1])
        except Exception:
            mb = 0.0
        out.append({
            "Name": parts[0], "VramBytes": mb * 1024 ** 2,
            "DriverVersion": parts[2] if len(parts) > 2 else "",
            "Status": "OK", "source": "nvidia-smi",
        })
    return out


def _run_dxdiag() -> list[dict]:
    """最后保底：dxdiag 文本。只在 WMI/注册表都没有真实卡时跑，避免每次开页面都慢。"""
    if os.name != "nt":
        return []
    import tempfile
    try:
        fd, name = tempfile.mkstemp(prefix="victory-dxdiag-", suffix=".txt")
        os.close(fd)
        p = Path(name)
        subprocess.run(["dxdiag", "/t", str(p), "/whql:off"],
                       capture_output=True, timeout=25,
                       creationflags=_CREATE_NO_WINDOW)
        text = ""
        if p.is_file():
            text = _decode(p.read_bytes())
        try:
            p.unlink()
        except Exception:
            pass
    except Exception:
        return []
    cards = []
    # dxdiag 的 “Card name / Dedicated Memory / Driver Version” 三段一组；
    # 也有中文本地化，字段名同时兼容。
    for m in re.finditer(r"(?:Card name|显示卡名称|显卡名称)\s*:\s*([^\r\n]+)"
                         r"([\s\S]{0,1200}?)(?=(?:Card name|显示卡名称|显卡名称)\s*:|\Z)",
                         text, re.I):
        block = m.group(0)
        name = m.group(1).strip()
        mem = re.search(r"(?:Dedicated Memory|专用内存|显存)\s*:\s*([\d.,]+)\s*([KMGT]?B)",
                        block, re.I)
        drv = re.search(r"(?:Driver Version|驱动程序版本)\s*:\s*([^\r\n]+)", block, re.I)
        vram = 0.0
        if mem:
            try:
                num = float(mem.group(1).replace(",", ""))
                unit = mem.group(2).upper()
                vram = num * {"B": 1, "KB": 1024, "MB": 1024 ** 2,
                              "GB": 1024 ** 3, "TB": 1024 ** 4}.get(unit, 1)
            except Exception:
                vram = 0.0
        cards.append({"Name": name, "VramBytes": vram,
                      "DriverVersion": drv.group(1).strip() if drv else "",
                      "Status": "OK", "source": "dxdiag"})
    return cards


def _merge_gpu_candidates(items: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for item in items:
        if not item.get("name"):
            continue
        key = re.sub(r"[^a-z0-9]+", "",
                     hardware_identity.normalize_gpu(item["name"]).lower())
        hit = next((x for x in merged if x["_key"] == key), None)
        if hit is None:
            item["_key"] = key
            merged.append(item)
            continue
        if item.get("virtual") and not hit.get("virtual"):
            hit["sources"].extend(item.get("sources") or [item.get("source")])
            continue
        hit["vram_gb"] = max(float(hit.get("vram_gb") or 0),
                             float(item.get("vram_gb") or 0))
        if not hit.get("driver"):
            hit["driver"] = item.get("driver") or ""
        if not hit.get("pnp"):
            hit["pnp"] = item.get("pnp") or ""
        if item.get("width") and not hit.get("width"):
            hit["width"] = item["width"]
            hit["height"] = item["height"]
            hit["refresh"] = item["refresh"]
        for s in (item.get("sources") or [item.get("source")]):
            if s and s not in hit["sources"]:
                hit["sources"].append(s)
    for x in merged:
        x.pop("_key", None)
    return merged


def probe_gpus(data: dict, allow_dxdiag: bool = True) -> dict:
    """四路探测：WMI → 显示类注册表 → nvidia-smi → dxdiag。"""
    probe = {"sources": [], "errors": [], "excluded": [],
             "nvidia_smi": False, "dxdiag": False}
    items: list[dict] = []
    for src, raw_list in (("wmi", data.get("gpu")),
                          ("registry", data.get("gpu_reg"))):
        raw_list = _as_list(raw_list)
        if raw_list:
            probe["sources"].append(src)
        for raw in raw_list:
            if isinstance(raw, dict):
                items.append(_gpu_candidate(raw, src))
    # nvidia-smi 用来补足 WMI 的显存错值/漏卡；它不是显示设备枚举，不能单独
    # 证明卡在工作，所以只并入已有 NVIDIA 项或没有真实卡时新增。
    smi = _run_nvidia_smi()
    if smi:
        probe["nvidia_smi"] = True
        # Intel 核显 + 无 NVIDIA 项的机器，旧条件会跳过 nvidia-smi，
        # 独显永远补不进来。这里只要 nvidia-smi 有卡就并入，由 _merge 去重。
        items.extend(_gpu_candidate(x, "nvidia-smi") for x in smi)
        probe["sources"].append("nvidia-smi")
    real = [x for x in items if not x["virtual"]]
    # 只有核显时也跑一次 dxdiag，补 WMI 漏掉的独显；已经有独显则不跑，
    # 避免每次打开配置页都等 25 秒。
    only_igpu = bool(real) and all(
        _gpu_kind({"Name": x.get("name"), "PNPDeviceID": x.get("pnp")}) == "igpu"
        for x in real)
    if allow_dxdiag and (not real or only_igpu):
        dx = _run_dxdiag()
        if dx:
            probe["dxdiag"] = True
            items.extend(_gpu_candidate(x, "dxdiag") for x in dx)
            probe["sources"].append("dxdiag")
            real = [x for x in items if not x["virtual"]]
    merged = _merge_gpu_candidates(items)
    for x in merged:
        x["kind"] = _gpu_kind({"Name": x.get("name"), "PNPDeviceID": x.get("pnp")})
    real = [x for x in merged if not x["virtual"]]
    virt = [x for x in merged if x["virtual"]]
    probe["excluded"] = [{"name": x["name"], "source": x.get("source")} for x in virt]
    if not real:
        probe["errors"].append("WMI/注册表/nvidia-smi/dxdiag 都没有返回真实显示设备")
    real.sort(key=_gpu_score, reverse=True)
    best = real[0] if real else {}
    return {"gpu_best": best, "gpu_candidates": real,
            "gpu_probe": probe}


_MEDIA_CACHE: dict = {}


def media_of_path(game_dir) -> str:
    """游戏目录所在那块盘是 SSD / HDD / 未知（查不到就返回空串，不瞎判）。"""
    try:
        drive = Path(game_dir).drive.rstrip(":").upper()[:1]
    except Exception:
        return ""
    if not drive:
        return ""
    if drive in _MEDIA_CACHE:
        return _MEDIA_CACHE[drive]
    data = _run_ps()
    disks = _as_list(data.get("disks"))
    kinds = {}
    for d in disks:
        media = int(_num(d.get("MediaType"), 0))
        bus = int(_num(d.get("BusType"), 0))
        if media in (4, 5) or bus == 17:
            kinds[int(_num(d.get("DeviceId"), -1))] = "SSD"
        elif media == 3:
            kinds[int(_num(d.get("DeviceId"), -1))] = "HDD"
        else:
            kinds[int(_num(d.get("DeviceId"), -1))] = ""
    kind = ""
    for m in _as_list(data.get("map")):
        if str(m.get("letter", "")).upper() == drive:
            dnum = int(_num(m.get("disk"), -1))
            kind = kinds.get(dnum, "") if dnum >= 0 else ""
            break
    _MEDIA_CACHE[drive] = kind
    return kind


def _cpu_features() -> dict:
    """Windows 原生 API 查指令集；查不到返回 unknown，不能当成不支持。"""
    out = {"arch": platform.machine() or "", "avx": None, "avx2": None,
           "avx512": None, "bits": 64 if sys.maxsize > 2 ** 32 else 32}
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.IsProcessorFeaturePresent.argtypes = [ctypes.c_uint]
            k32.IsProcessorFeaturePresent.restype = ctypes.c_bool
            out["avx"] = bool(k32.IsProcessorFeaturePresent(39))
            out["avx2"] = bool(k32.IsProcessorFeaturePresent(40))
            out["avx512"] = bool(k32.IsProcessorFeaturePresent(41))
        except Exception:
            pass
    return out


def _path_profile(game_dir: Optional[Path]) -> dict:
    if not game_dir:
        return {}
    p = str(game_dir)
    return {"path": p, "length": len(p),
            "non_ascii": any(ord(ch) > 127 for ch in p),
            "space": " " in p,
            "cloud": bool(re.search(r"(onedrive|dropbox|坚果云|百度网盘|iCloud)", p, re.I)),
            "exists": os.path.isdir(p)}


def _vm_kind(sysinfo: dict) -> str:
    name = (str(sysinfo.get("Manufacturer", "")) + " " +
            str(sysinfo.get("Model", ""))).lower()
    for key, label in (
        ("vmware", "VMware 虚拟机"), ("virtualbox", "VirtualBox 虚拟机"),
        ("qemu", "QEMU 虚拟机"), ("kvm", "KVM 虚拟机"),
        ("parallels", "Parallels 虚拟机"), ("xen", "Xen 虚拟机"),
        ("virtual machine", "Hyper-V/虚拟化平台"), ("hyper-v", "Hyper-V/虚拟化平台"),
        ("alibaba", "阿里云主机"), ("aliyun", "阿里云主机"),
        ("huawei cloud", "华为云主机"), ("tencent cloud", "腾讯云主机"),
        ("cloud", "云主机"),
    ):
        if key in name:
            return label
    if name.strip() == "microsoft corporation virtual machine":
        return "Hyper-V/虚拟化平台"
    if bool(sysinfo.get("HypervisorPresent")) and "virtual" in name:
        return "虚拟化平台"
    return ""


def _file_ver(v) -> str:
    s = str(v or "").strip()
    return s[:80]


def _complete_game_hint(game_dir: Optional[Path]) -> tuple[Path | None, bool]:
    """判断所选目录是否已经是“完整游戏已就位”，用于磁盘分档。

    用户已经把 208 GB 本体下完、只是剩余空间低于 220 GB 时，不能再报
    “装 208 GB 本体不够”。这里只做轻量标记检查，不递归扫 200GB 内容。
    """
    if not game_dir:
        return None, False
    try:
        import envcheck
        root = envcheck._resolve_game_root(Path(game_dir))
        cfg = root / "MicrosoftGame.Config"
        if not cfg.is_file():
            return root, False
        # 真实包至少 8 个 rpf；不强制 12 个，允许个别更新包少文件但已可启动。
        n = 0
        for p in root.glob("*.rpf"):
            try:
                if p.is_file():
                    n += 1
            except Exception:
                pass
        return root, n >= 8
    except Exception:
        return None, False


def disk_policy(free_gb: float, complete: bool) -> tuple[str, str, bool]:
    """磁盘余量分档；True 表示应加入 critical（只用于未检测到完整本体时）。"""
    free = float(free_gb or 0.0)
    if complete:
        # 完整游戏已就位：低于 200GB 不能再按“装不下 208GB 本体”判死。
        if free >= 200:
            return "ok", "", False
        if free >= 20:
            return "ok", "完整游戏已检测到；剩余空间只影响缓存/补丁，不再判定体不足", False
        if free >= 8:
            return "warn", "完整游戏已检测到，但缓存/补丁空间偏紧（不足 20GB）", False
        return "warn", "完整游戏已检测到，但剩余空间不足 8GB，建议清理缓存后再启动", False
    if free >= 220:
        return "ok", "", False
    if free >= 110:
        return "warn", "未检测到完整本体；若还要解压 208 GB 包，建议留 220 GB 以上", False
    return "bad", "剩余空间不足 110 GB，装 208 GB 本体不够", True


def check(game_dir: Optional[Path] = None, fresh: bool = False) -> dict:
    """返回 {rows:[(名称, 值, 状态, 说明)], verdict, level, drive}。状态：ok / warn / bad / na

    1.9.1 起把“未知/查不到”与“确定不达标”分开：查不到只标 na/warn，
    只有确定的硬门槛（老系统、32 位、无 AVX2、无 D3D12、内存/空间严重不足）
    才判 bad，避免云主机/虚拟机/新驱动机器被误杀。
    """
    data = _run_ps(fresh=fresh)
    rows: list[tuple[str, str, str, str]] = []
    issues: list[str] = []
    critical: list[str] = []

    # 系统版本 / 架构
    osi = data.get("os") or {}
    if isinstance(osi, list):
        osi = osi[0] if osi else {}
    build = int(_num(osi.get("BuildNumber"), 0))
    cap = str(osi.get("Caption", "")).strip()
    osarch = str(osi.get("OSArchitecture", "")).strip()
    feat = _cpu_features()
    if build:
        if build >= 22000:
            os_name, os_state, os_note = "Windows 11", "ok", ""
        elif build >= 19041:
            os_name, os_state, os_note = "Windows 10（较新版本）", "ok", ""
        elif build >= 10240:
            os_name, os_state = "Windows 10（老版本）", "warn"
            os_note = f"build {build} 偏旧，建议升到 22H2 或 Win11，老版本 D3D12 驱动栈容易黑屏"
        else:
            os_name, os_state, os_note = (cap or f"build {build}"), "bad", "Win7 / XP 老系统跑不了这个移植层"
        if os_state == "bad":
            critical.append("系统")
            issues.append("系统太老（Win7/XP 跑不了这个移植层）")
        elif os_state == "warn":
            issues.append(f"Windows 版本偏旧（build {build}）")
        rows.insert(0, ("系统", f"{os_name}（build {build}）", os_state, os_note))
    elif cap:
        rows.insert(0, ("系统", cap, "na", "没拿到 build；先按当前系统试，建议 Win10 22H2 / Win11"))
    else:
        rows.insert(0, ("系统", "查不到", "na", "CIM 没返回系统信息，稍后重试"))

    bits = feat.get("bits", 0)
    arch_raw = str(feat.get("arch") or "").upper()
    arch_cn = {"AMD64": "x64", "X86_64": "x64", "ARM64": "ARM64", "X86": "x86"}.get(arch_raw, arch_raw or "未知")
    arch_txt = f"{arch_cn} · {bits} 位"
    if bits != 64:
        rows.append(("系统架构", arch_txt, "bad", "必须 64 位 Windows；32 位进程/系统装不了这个移植层"))
        critical.append("系统架构")
    else:
        rows.append(("系统架构", arch_txt, "ok", ""))

    # CPU 指令集（硬门槛，但查不到时不能判死）
    avx2 = feat.get("avx2")
    if avx2 is True:
        rows.append(("CPU 指令集", "AVX2 可用" + (" · AVX-512" if feat.get("avx512") else ""),
                     "ok", ""))
    elif avx2 is False:
        rows.append(("CPU 指令集", "没有 AVX2", "bad",
                     "这个移植层编译时用了 AVX2；换支持 AVX2 的 CPU 才能启动"))
        critical.append("CPU 指令集")
        issues.append("CPU 没有 AVX2，启动会直接失败")
    else:
        rows.append(("CPU 指令集", "AVX2 检测不可用（非 Windows/API 受限）", "na",
                     "查不到不代表没有；以实际启动日志为准"))

    # 系统组件（D3D12 / VC++）
    files = data.get("files") or {}
    if not isinstance(files, dict):
        files = {}
    d3d12 = _file_ver(files.get("d3d12"))
    d3d12core = _file_ver(files.get("d3d12core"))
    dxgi = _file_ver(files.get("dxgi"))
    if d3d12:
        rows.append(("D3D12 运行库", f"d3d12.dll {d3d12}" +
                     (f" · D3D12Core {d3d12core}" if d3d12core else ""),
                     "ok", "" if d3d12core else "系统只有 d3d12.dll，D3D12Core 由启动器随包补齐"))
    else:
        rows.append(("D3D12 运行库", "系统没有 d3d12.dll", "bad",
                     "Win10/11 正常都有；缺失说明系统组件损坏或被精简，先修复系统"))
        critical.append("D3D12 运行库")
    vcr = _file_ver(files.get("vcruntime"))
    msvcp = _file_ver(files.get("msvcp"))
    if vcr and msvcp:
        rows.append(("VC++ 运行库", f"vcruntime140 {vcr} · msvcp140 {msvcp}", "ok", ""))
    else:
        rows.append(("VC++ 运行库", "缺少 vcruntime140 / msvcp140", "warn",
                     "启动器会内置补齐；若仍报 0xc000007b，先装 VC++ 2015-2022 x64"))

    # 磁盘
    disks = _as_list(data.get("disks"))
    disk_kind = {}
    for d in disks:
        media = int(_num(d.get("MediaType"), 0))
        bus = int(_num(d.get("BusType"), 0))
        if media in (4, 5) or bus == 17:          # SSD / SCM / NVMe
            kind = "SSD"
        elif media == 3:
            kind = "HDD"
        else:
            kind = "未知"
        disk_kind[int(_num(d.get("DeviceId"), -1))] = kind
    ssd = [d for d in disks if disk_kind.get(int(_num(d.get("DeviceId"), -1))) == "SSD"]
    hdd = [d for d in disks if disk_kind.get(int(_num(d.get("DeviceId"), -1))) == "HDD"]

    if disks:
        txt = (f"共 {len(disks)} 块：SSD {len(ssd)} 块、HDD {len(hdd)} 块"
               if ssd or hdd else f"共 {len(disks)} 块（类型未识别）")
        if ssd:
            rows.append(("是否有固态硬盘", txt, "ok", ""))
        elif hdd:
            rows.append(("是否有固态硬盘", txt, "warn",
                         "没有 SSD：能启动，但贴图流式加载/过场会明显慢"))
            issues.append("整机没有固态硬盘，贴图流式加载会非常慢")
        else:
            rows.append(("是否有固态硬盘", txt, "na",
                         "类型没识别（可能是虚拟盘/RAID/驱动不报），不按机械盘判死"))
    else:
        rows.append(("是否有固态硬盘", "查不到（CIM 无返回）", "na", "这次没查到，稍后再试"))

    drive = None
    usage = None
    if game_dir:
        try:
            gp = Path(game_dir)
            drive = gp.drive.rstrip(":")[:1].upper() or None
            usage = shutil.disk_usage(str(gp))
        except Exception:
            usage = None
    if drive and usage:
        mp = [m for m in _as_list(data.get("map")) if str(m.get("letter", "")).upper() == drive]
        dnum = int(_num(mp[0].get("disk"), -1)) if mp else -1
        kind = disk_kind.get(dnum, "未知") if dnum >= 0 else "未知"
        kind_cn = {"SSD": "SSD 固态", "HDD": "HDD 机械盘"}.get(kind, "类型未知")
        if mp and dnum >= 0:
            rows.append((f"游戏所在的 {drive}: 盘", f"磁盘 #{dnum} · {kind_cn}",
                         "ok" if kind == "SSD" else "warn",
                         "" if kind == "SSD" else ("不是固态，加载会慢" if kind == "HDD"
                                                   else "类型没识别出来，不影响启动")))
        else:
            rows.append((f"游戏所在的 {drive}: 盘", f"分区映射未识别 · {kind_cn}",
                         "warn", "盘符映射读取失败，但容量按游戏路径直接读取"))
        if kind == "HDD":
            issues.append("游戏放在机械盘上，贴图加载和过场会明显卡")
        total = _num(usage.total) if usage else _num(mp[0].get("size")) if mp else 0
        free = _num(usage.free) if usage else _num(mp[0].get("free")) if mp else 0
        complete_root, complete = _complete_game_hint(Path(game_dir) if game_dir else None)
        state, note, is_critical = disk_policy(free / 1024**3, complete)
        if is_critical:
            critical.append("剩余空间")
            issues.append(f"{drive}: 只剩 {free / 1024**3:.0f} GB，装 208 GB 本体不够")
        elif complete and free < 20 * 1024 ** 3:
            issues.append(f"{drive}: 只剩 {free / 1024**3:.0f} GB，缓存/补丁空间偏紧")
        rows.append((f"{drive}: 剩余空间",
                     f"{free / 1024**3:.0f} GB 可用 / {total / 1024**3:.0f} GB"
                     + ("（完整包已就位）" if complete else ""),
                     state, note))
    elif drive and not usage:
        rows.append((f"{drive}: 剩余空间", "读取失败", "na",
                     "系统 API 和分区表都没拿到，稍后重试"))
    else:
        rows.append(("游戏所在盘", "还没选游戏目录，无法判断", "na", "先检测/选择游戏目录"))

    # CPU
    cpu = _as_list(data.get("cpu"))
    if cpu:
        c0 = cpu[0]
        name = str(c0.get("Name", "?")).strip()
        cores = int(_num(c0.get("NumberOfCores"), 0))
        threads = int(_num(c0.get("NumberOfLogicalProcessors"), 0))
        clock = int(_num(c0.get("MaxClockSpeed"), 0))
        arch_bits = int(_num(c0.get("AddressWidth"), 0))
        if cores >= 6:
            state = "ok"
        elif cores >= 4:
            state, note = "warn", "核数偏少，进城/过场容易掉帧"
        else:
            state, note = "warn", "CPU 核数很少，可能能进但帧率/加载很吃力"
            issues.append(f"CPU 只有 {cores} 核，移植层要求偏高")
        cpu_txt = f"{name}（{cores} 核 {threads} 线程" + (f" · {clock} MHz" if clock else "") + "）"
        if arch_bits and arch_bits != 64:
            state, note = "bad", "CPU/系统是 32 位，无法运行"
            critical.append("CPU")
        rows.append(("CPU", cpu_txt, state, note if state != "ok" else ""))
        if c0.get("VirtualizationFirmwareEnabled") is False and c0.get("VMMonitorModeExtensions") is False:
            rows.append(("虚拟化支持", "BIOS 未开启 VT-x/SVM", "warn",
                         "不影响本移植层直接运行；但 Hyper-V/模拟器/部分反作弊会需要"))
    else:
        rows.append(("CPU", "查不到", "na", "CIM 没返回 CPU 信息，稍后重试"))

    # 显卡：四路探测（WMI / 显示类注册表 / nvidia-smi / dxdiag）
    # 虚拟显卡与真实卡分开记录，不能拿 IDD/串流/远程桌面当游戏显卡。
    gpu_vram = 0.0
    probe = probe_gpus(data)
    all_gpu = list(probe.get("gpu_candidates") or [])
    gpu_best = dict(probe.get("gpu_best") or {})
    if all_gpu:
        has_dgpu = any(g.get("kind") == "dgpu" for g in all_gpu)
        for idx, g in enumerate(all_gpu):
            name = str(g.get("name") or "?").strip()
            kind = str(g.get("kind") or "other")
            vram_gb = float(g.get("vram_gb") or 0)
            if kind == "dgpu":
                row_name = "显卡（独显）" if idx == 0 else f"显卡（独显 {idx + 1}）"
            elif kind == "igpu":
                row_name = "显卡（核显）"
            else:
                row_name = "显卡"
            vram_txt = f" · {vram_gb:.0f} GB" if vram_gb else ""
            driver = _file_ver(g.get("driver"))
            drv_txt = f" · 驱动 {driver}" if driver else ""
            src_txt = "/".join(g.get("sources") or [g.get("source") or ""]).strip("/")
            err_code = int(_num(g.get("error_code"), 0))
            if kind == "igpu":
                if has_dgpu:
                    state, note = "ok", "核显（有独显，不参与游戏渲染）"
                else:
                    state, note = "warn", "只检测到核显：能启动的概率低，先确认游戏设置里选高性能 GPU"
            elif GPU_STRONG.search(name):
                state, note = "ok", "足够" + vram_txt
            elif GPU_OK.search(name):
                state, note = "warn", "能跑" + vram_txt
            elif GPU_WEAK.search(name):
                state, note = "warn", "入门卡，帧率会很低" + vram_txt
            else:
                state, note = "warn", "型号没在名单里，按未知性能处理" + vram_txt
            if err_code:
                state, note = "warn", f"设备管理器错误码 {err_code}，驱动/设备可能没正常工作"
                issues.append(f"显卡 {name} 设备状态异常（错误码 {err_code}）")
            if not driver:
                note = (note + " · 驱动版本没读到").strip(" ·")
            if src_txt:
                note = (note + f" · 来源 {src_txt}").strip(" ·")
            rows.append((row_name, name + drv_txt, state, note))
            if str(g.get("pnp") or "") == str(gpu_best.get("pnp") or "") \
                    and kind == "dgpu":
                gpu_vram = vram_gb
        if not has_dgpu:
            issues.append("只检测到核显：启动链要设高性能 GPU，否则会跑核显")
            gpu_vram = 0.0
            gpu_best = gpu_best if gpu_best.get("kind") == "igpu" else (all_gpu[0] if all_gpu else {})
        if probe.get("excluded"):
            rows.append(("虚拟显示设备",
                         "、".join(x.get("name") or "?" for x in probe["excluded"][:4]),
                         "na", "已排除，不参与显卡性能判定"))
    else:
        rows.append(("显卡", "没有检测到可用显示设备", "na",
                     "WMI/注册表/nvidia-smi/dxdiag 都没返回真实显卡；"
                     "先装显卡驱动，或确认不是远程桌面/虚拟机"))

    # 内存
    mem = _as_list(data.get("mem"))
    sysinfo = data.get("sys") or {}
    if isinstance(sysinfo, list):
        sysinfo = sysinfo[0] if sysinfo else {}
    if mem:
        total = sum(_num(m.get("Capacity")) for m in mem) / 1024 ** 3
        speeds = [int(_num(m.get("Speed"))) for m in mem if _num(m.get("Speed"))]
        if total >= 16:
            state, note = "ok", ""
        elif total >= 12:
            state, note = "warn", "12 GB 不建议游玩，16 GB 以上才稳"
        else:
            state, note = "bad", "8 GB 玩不了，至少 16 GB"
            critical.append("内存")
            issues.append(note)
        rows.append(("内存", f"{total:.0f} GB" + (f" · {max(speeds)} MHz" if speeds else ""),
                     state, note))
    else:
        total = _num(sysinfo.get("TotalPhysicalMemory")) / 1024 ** 3
        if total:
            rows.append(("内存", f"{total:.0f} GB（系统总计）", "ok" if total >= 16 else "warn",
                         "" if total >= 16 else "不到 16 GB，可能爆内存"))
        else:
            rows.append(("内存", "查不到", "na", "CIM 没返回内存条信息，稍后重试"))

    # 运行平台 / 路径（这些只影响体验，不直接判死）
    vm = _vm_kind(sysinfo)
    pcsys = int(_num(sysinfo.get("PCSystemType"), 0))
    env_bits = []
    if vm:
        env_bits.append(vm + "（显卡/磁盘可能被虚拟化，性能仅供参考）")
    if pcsys == 2:
        env_bits.append("笔记本（插电并开高性能模式再测）")
    if sysinfo.get("HypervisorPresent") and not vm:
        env_bits.append("Hyper-V/内核隔离已开启")
    rows.append(("运行平台", " · ".join(env_bits) or "物理机/未识别", "warn" if vm else "ok",
                 "虚拟化环境不按物理机性能判死" if vm else ""))
    if vm:
        issues.append(vm + "：如果出现 D3D12 设备丢失，优先到物理机测试")

    pp = _path_profile(game_dir)
    if pp:
        path_notes = []
        if pp["length"] > 180:
            path_notes.append(f"路径长度 {pp['length']}，超过 180 字符")
        if pp["non_ascii"]:
            path_notes.append("路径含中文/非 ASCII")
        if pp["cloud"]:
            path_notes.append("路径在同步网盘里")
        if not pp["exists"]:
            path_notes.append("目录当前不存在")
        if pp["space"]:
            path_notes.append("路径含空格")
        state = "warn" if (pp["length"] > 180 or pp["cloud"] or not pp["exists"]) else "ok"
        note = "；".join(path_notes)
        if state == "warn":
            issues.append("游戏路径：" + note)
        rows.append(("游戏路径", f"{pp['path'][:90]}" + ("…" if len(pp['path']) > 90 else ""),
                     state, note))
        if data.get("long_paths") in (0, "0", None):
            rows.append(("长路径支持", "注册表未开启 LongPathsEnabled", "warn",
                         "路径过长时解压/补 DLL 可能失败；建议把游戏放到 D:\\GTA6 这种短路径"))

    # 结论
    bad = [r[0] for r in rows if r[2] == "bad"]
    warn = [r[0] for r in rows if r[2] == "warn"]
    if bad:
        if all("剩余空间" in b for b in bad):
            verdict = "空间不够：本体 208 GB + 缓存，先把目标盘腾出来再下"
        elif all(b == "内存" for b in bad):
            verdict = "内存不够：8 GB 玩不了，至少 16 GB"
        elif all(b == "系统" for b in bad):
            verdict = "系统不支持：Win7 / XP 玩不了，换 Windows 10 / 11 再来"
        else:
            verdict = "不达标：" + "、".join(bad)
        level = "bad"
    elif warn:
        verdict, level = "能玩，但要注意：" + "、".join(warn), "warn"
    elif any(r[2] == "na" for r in rows):
        verdict, level = "大体没问题（有项没查到，可稍后再检一次）", "warn"
    else:
        verdict, level = "达标：固态 + 内存 + 独显都够，可以放心进", "ok"
    return {"rows": rows, "verdict": verdict, "level": level, "issues": issues,
            "vram": gpu_vram, "game_dir": str(game_dir or ""), "raw": data,
            "gpu_best": gpu_best, "gpu_candidates": all_gpu,
            "gpu_probe": probe, "critical": critical}
