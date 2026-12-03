# coding: utf8
"""V1.9.42 页面文件（虚拟内存）检查、分层提示与写入。

· 用户可以在界面上自选任意内置固定 NTFS 盘（包括机械盘）；
· 机械盘/介质未知盘会明确提示“速度较慢，可能更卡”，但不阻止选择；
· SSD 仍作为推荐默认；写入前备份、写入后回读，失败回滚。
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

PAGEFILE_MB = 20480
MIN_FREE_GB = 22.0
EXPAND_RESERVE_GB = 2.0
RAM_LIMIT_GB = 16.5
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_IDLE_PRIORITY_CLASS = 0x00000040 if os.name == "nt" else 0
_DRIVE_RE = re.compile(r"^([A-Za-z]):")


def _asset_script() -> Path:
    name = Path("assets") / "scripts" / "pagefile_set.ps1"
    meipass = getattr(sys, "_MEIPASS", None)
    candidates = []
    if meipass:
        candidates.append(Path(meipass) / name)
    here = Path(__file__).resolve().parent
    candidates += [here / name, here.parent / name]
    for p in candidates:
        if p.is_file():
            return p
    return candidates[0] if candidates else name


def ram_gb() -> float:
    if os.name != "nt":
        return 0.0
    # 先读“物理安装内存”：32GB 机器常因核显/硬件保留只报 29.7GB，
    # 虚拟内存判断和界面应按用户实际安装的 32GB 来算。
    try:
        kb = ctypes.c_ulonglong(0)
        fn = ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory
        fn.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
        fn.restype = ctypes.c_ulong
        if fn(ctypes.byref(kb)) and kb.value:
            return round(float(kb.value) / 1024 ** 2, 1)
    except Exception:
        pass
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]
    try:
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return 0.0
        return round(st.ullTotalPhys / 1024 ** 3, 1)
    except Exception:
        return 0.0


def _decode(raw: bytes) -> str:
    if not raw:
        return ""
    raw = raw.replace(b"\x00", b"")
    for enc in ("utf-8-sig", "utf-8", "gbk", "cp936", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return ""


def _parse_json(text: str) -> dict:
    start = text.find("{")
    if start < 0:
        return {"ok": False, "error": "脚本没有返回 JSON：" + text[-500:]}
    body = text[start:]
    try:
        return json.loads(body)
    except Exception:
        end = body.rfind("}")
        if end > 0:
            try:
                return json.loads(body[:end + 1])
            except Exception:
                pass
    return {"ok": False, "error": "脚本 JSON 解析失败：" + body[-500:]}


def _run_ps(args: list[str], timeout: float = 40.0, idle: bool = False) -> dict:
    script = _asset_script()
    if not script.is_file():
        return {"ok": False, "error": f"缺少脚本：{script}"}
    exe = "powershell.exe" if os.name == "nt" else "pwsh"
    cmd = [exe, "-NoLogo", "-NoProfile", "-NonInteractive",
           "-ExecutionPolicy", "Bypass", "-File", str(script)] + args
    flags = _CREATE_NO_WINDOW | (_IDLE_PRIORITY_CLASS if idle else 0)
    try:
        cp = subprocess.run(cmd, capture_output=True, timeout=timeout,
                            creationflags=flags)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return _parse_json(_decode(cp.stdout or b""))


def _norm_drive(value: object) -> str:
    m = _DRIVE_RE.match(str(value or "").strip())
    return (m.group(1).upper() + ":") if m else ""


def _norm_media(value: object) -> str:
    s = str(value or "").strip().upper()
    if "SSD" in s:
        return "SSD"
    if "HDD" in s or "HARD" in s:
        return "HDD"
    if s in ("FIXED HARD DISK MEDIA", "FIXED"):
        return "HDD"
    return "Unknown"


def _volumes(info: dict) -> list[dict]:
    vols = [v for v in (info.get("volumes") or []) if isinstance(v, dict)]
    if vols:
        return vols
    # 兼容旧脚本：只有 candidates 时按候选补一份。
    out = []
    for c in info.get("candidates") or []:
        if isinstance(c, dict):
            c = dict(c)
            if not c.get("media"):
                # 旧脚本/旧测试只有 eligible 标记：合格候选按 SSD 处理，
                # 不合格候选保持 Unknown，避免把机械盘误选成目标。
                c["media"] = "SSD" if c.get("eligible") else "Unknown"
            out.append(c)
    return out


def _volume_map(info: dict) -> dict[str, dict]:
    return {_norm_drive(v.get("drive") or v.get("root")): v
            for v in _volumes(info) if _norm_drive(v.get("drive") or v.get("root"))}


def _entries(info: dict) -> list[dict]:
    """把脚本 settings / paging_files / usage 合成带盘符和介质的列表。"""
    vmap = _volume_map(info)
    out: list[dict] = []
    seen: set[str] = set()

    def add(name: object, initial: object = 0, maximum: object = 0,
            allocated: object = 0, system_managed: bool = False):
        drive = _norm_drive(name)
        key = (str(name or "").strip().lower(), drive)
        if not drive or key[0] in seen:
            return
        seen.add(key)
        v = vmap.get(drive) or {}
        try:
            im = max(0, int(float(initial or 0)))
        except Exception:
            im = 0
        try:
            mx = max(0, int(float(maximum or 0)))
        except Exception:
            mx = 0
        try:
            al = max(0, int(float(allocated or 0)))
        except Exception:
            al = 0
        out.append({
            "name": str(name or ""), "drive": drive,
            "initial_mb": im, "maximum_mb": mx, "allocated_mb": al,
            "total_mb": max(al, mx, im),
            "fixed": bool(im > 0 and im == mx),
            "system_managed": bool(system_managed or (im == 0 and mx == 0)),
            "media": _norm_media(v.get("media")),
            "bus": str(v.get("bus") or ""),
            "internal": bool(v.get("internal", True)),
        })

    for s in info.get("settings") or []:
        if not isinstance(s, dict):
            continue
        add(s.get("name"), s.get("initial_mb"), s.get("maximum_mb"),
            s.get("allocated_mb") or s.get("actual_mb") or 0,
            bool(s.get("system_managed")))

    for u in info.get("usage") or []:
        if not isinstance(u, dict):
            continue
        name = u.get("name")
        # usage 只补 allocated，不覆盖已有配置；未知条目单独补进来。
        drive = _norm_drive(name)
        if drive and drive not in {e["drive"] for e in out}:
            add(name, 0, 0, u.get("allocated_mb") or u.get("allocated_base_mb") or 0,
                True)
        else:
            for e in out:
                if e["drive"] == drive:
                    e["allocated_mb"] = max(
                        e["allocated_mb"],
                        int(float(u.get("allocated_mb") or
                                  u.get("allocated_base_mb") or 0) or 0))
                    e["total_mb"] = max(e["total_mb"], e["allocated_mb"])
                    break

    for line in info.get("paging_files") or []:
        p = str(line or "").strip().split()
        if not p:
            continue
        im = int(float(p[1])) if len(p) > 1 else 0
        mx = int(float(p[2])) if len(p) > 2 else 0
        add(p[0], im, mx, 0, im == 0 and mx == 0)
    return out


def _ssd_entries(info: dict) -> list[dict]:
    # 外置 USB SSD 上的页面文件不算“内置 SSD 已满足”，否则会把
    # 移动盘误判成合格目标；legacy 测试没有 internal 字段时按内置处理。
    return [e for e in _entries(info)
            if e.get("media") == "SSD" and e.get("internal") is not False]


def _hdd_entries(info: dict) -> list[dict]:
    return [e for e in _entries(info) if e.get("media") == "HDD"]


def _unknown_entries(info: dict) -> list[dict]:
    return [e for e in _entries(info)
            if e.get("media") not in ("SSD", "HDD")]


def ssd_total_mb(info: dict) -> int:
    return sum(int(e.get("total_mb") or 0) for e in _ssd_entries(info))


def ssd_fixed_20gb(info: dict) -> bool:
    """SSD 上是否已有至少 20 GB 的页面文件（固定或系统分配都算）。

    用户关心的是“够不够 20 GB”，不是必须恰好 20480 MB；30 GB 也满足。
    """
    return ssd_total_mb(info) >= PAGEFILE_MB


def current_fixed_20gb(info: dict) -> bool:
    """兼容旧调用：任意盘上存在固定 20 GB 条目。"""
    if info.get("existing_fixed_20gb"):
        return True
    for s in info.get("settings") or []:
        try:
            if int(s.get("initial_mb") or 0) == PAGEFILE_MB \
                    and int(s.get("maximum_mb") or 0) == PAGEFILE_MB:
                return True
        except Exception:
            continue
    return False


def _selectable_volume(v: dict) -> bool:
    """V2.4.2：允许用户选择的固定卷（内置、NTFS、非 USB、空间够）。

    机械盘和介质未知盘也可以选，界面会提示更慢；只拦移动盘/非 NTFS/
    空间不足的卷，避免写入必然失败的目标。
    """
    if str(v.get("filesystem") or "").upper() != "NTFS":
        return False
    if str(v.get("bus") or "").upper() == "USB" or v.get("internal") is False:
        return False
    try:
        return float(v.get("free_gb") or 0) >= MIN_FREE_GB
    except Exception:
        return False


def _media_label(media: str) -> str:
    return {"SSD": "固态", "HDD": "机械盘"}.get(str(media or "").upper(),
                                              "介质未知")


def _volume_warning(media: str) -> str:
    m = str(media or "").upper()
    if m == "HDD":
        return "机械盘：速度较慢，可能更卡；只建议在 SSD 空间不足时选择。"
    if m != "SSD":
        return "介质未知：速度可能较慢，请确认这是内置固定盘后再选择。"
    return ""


def selectable_volumes(info: dict) -> list[dict]:
    """返回界面可选的固定卷，SSD 在前，其余按剩余空间降序。"""
    out = []
    for v in _volumes(info):
        if not _selectable_volume(v):
            continue
        media = _norm_media(v.get("media"))
        item = dict(v)
        item["drive"] = _norm_drive(v.get("drive") or v.get("root"))
        item["media"] = media
        item["media_label"] = _media_label(media)
        item["recommended"] = media == "SSD"
        item["warning"] = _volume_warning(media)
        item["label"] = (f"{item['drive']}  {item['media_label']}  "
                         f"剩余 {float(v.get('free_gb') or 0):.0f} GB")
        if item["drive"]:
            out.append(item)
    out.sort(key=lambda x: (0 if x.get("recommended") else 1,
                            -float(x.get("free_gb") or 0),
                            str(x.get("drive") or "")))
    return out


def select_volume(info: dict, drive: str) -> dict:
    want = _norm_drive(drive)
    for v in selectable_volumes(info):
        if v.get("drive") == want:
            return v
    return {}


def _eligible_volume(v: dict) -> bool:
    # SSD 推荐目标：保留旧语义，供默认选择和旧测试使用。
    if v.get("eligible") is True and "filesystem" not in v and "free_gb" not in v:
        return True
    if _norm_media(v.get("media")) != "SSD":
        return False
    return _selectable_volume(v)


def _expandable_volume(v: dict, need_mb: int) -> bool:
    if _norm_media(v.get("media")) != "SSD":
        return False
    if str(v.get("filesystem") or "").upper() != "NTFS":
        return False
    if str(v.get("bus") or "").upper() == "USB" or v.get("internal") is False:
        return False
    reserve_gb = max(EXPAND_RESERVE_GB, need_mb / 1024.0 + EXPAND_RESERVE_GB)
    try:
        return float(v.get("free_gb") or 0) >= reserve_gb
    except Exception:
        return False


def choose_target(info: dict, game_dir: str = "",
                  for_expand: bool = False, prefer_existing: bool = False,
                  drive: str = "") -> dict:
    """按“用户指定盘 → 现有 SSD 页面文件 → 游戏盘 → 系统盘 → 其他盘”选目标。"""
    if drive:
        picked = select_volume(info, drive)
        if picked:
            return picked
    candidates = [c for c in _volumes(info) if isinstance(c, dict)]
    ssd = [c for c in candidates if _norm_media(c.get("media")) == "SSD"]
    vmap = {_norm_drive(c.get("drive") or c.get("root")): c for c in ssd}
    if prefer_existing:
        entries = sorted(_ssd_entries(info),
                         key=lambda e: (bool(e.get("fixed")), int(e.get("total_mb") or 0)),
                         reverse=True)
        for e in entries:
            v = vmap.get(e.get("drive"))
            if (v and str(v.get("filesystem") or "").upper() == "NTFS"
                    and v.get("internal") is not False):
                return v
    need_mb = max(0, PAGEFILE_MB - ssd_total_mb(info)) if for_expand else PAGEFILE_MB
    eligible = [c for c in ssd
                if (_expandable_volume(c, need_mb) if for_expand
                    else _eligible_volume(c))]
    game_drive = _norm_drive(game_dir)
    if for_expand:
        for e in _ssd_entries(info):
            for c in eligible:
                if _norm_drive(c.get("drive") or c.get("root")) == e.get("drive"):
                    return c
    if game_drive:
        for c in eligible:
            if _norm_drive(c.get("drive") or c.get("root")) == game_drive:
                return c
    sys_drive = _norm_drive(info.get("system_drive"))
    if not sys_drive:
        for c in eligible:
            if c.get("is_system"):
                sys_drive = _norm_drive(c.get("drive") or c.get("root"))
                break
    for c in eligible:
        if _norm_drive(c.get("drive") or c.get("root")) == sys_drive:
            return c
    if eligible:
        return eligible[0]
    if ssd:
        return ssd[0]
    selectable = selectable_volumes(info)
    if selectable:
        return selectable[0]
    return candidates[0] if candidates else {}


def inspect(target: str = "") -> dict:
    args = ["-Action", "inspect"]
    if target:
        args += ["-Target", str(target)]
    data = _run_ps(args, idle=True)
    data.setdefault("ram_gb", ram_gb())
    data["eligible_ram"] = bool(float(data.get("ram_gb") or 0) <= RAM_LIMIT_GB)
    data.setdefault("volumes", [])
    data.setdefault("usage", [])
    data["ssd_total_mb"] = ssd_total_mb(data)
    data["ssd_fixed_20gb"] = ssd_fixed_20gb(data)
    data["hdd_pagefiles"] = _hdd_entries(data)
    data["unknown_pagefiles"] = _unknown_entries(data)
    return data


def _options_for(scenario: str, can_remove: bool) -> list[dict]:
    add = {"id": "add", "label": "写入所选盘",
           "desc": "保留其他盘的页面文件，让所选盘达到 20 GB；"
                   "机械盘会更慢、可能更卡。"}
    remove = {"id": "remove_hdd", "label": "关闭其他机械盘再写入（推荐）",
              "desc": "先移除其他机械盘/外置盘页面文件，再让所选盘达到 20 GB。"}
    extend = {"id": "extend", "label": "加到 20GB（推荐）",
              "desc": "保留现有页面文件并扩到固定 20 GB。"}
    keep = {"id": "keep", "label": "不做改变",
            "desc": "保持现状；可能仍会在内存紧张时卡顿。"}
    hdd_add = {"id": "add", "label": "在所选机械盘创建 20GB（较慢）",
               "desc": "机械盘速度较慢，可能更卡；只在没有可用 SSD 时建议。"}
    if scenario == "on_hdd":
        return ([add, remove] if can_remove else [add]) + [keep]
    if scenario == "ok_with_hdd":
        return ([remove] if can_remove else []) + [keep]
    if scenario == "hdd_only":
        return [hdd_add, keep]
    if scenario in ("ssd_low", "none"):
        return [extend if scenario == "ssd_low" else {
            "id": "add", "label": "在所选盘创建 20GB（推荐）",
            "desc": "新建固定 20 GB 页面文件；需要管理员权限和重启。"}, keep]
    return []


def prompt_signature(plan: dict) -> str:
    hdd = ",".join(sorted(f"{e.get('drive')}:{e.get('total_mb')}"
                          for e in plan.get("hdd_entries") or []))
    unknown = ",".join(sorted(f"{e.get('drive')}:{e.get('total_mb')}"
                              for e in plan.get("unknown_entries") or []))
    target = _norm_drive((plan.get("target") or {}).get("drive"))
    return (f"{plan.get('scenario')}|{plan.get('ssd_total_mb')}|"
            f"{target}|{hdd}|{unknown}")


def plan_for(game_dir: str = "", drive: str = "") -> dict:
    """返回场景矩阵 + 目标盘 + 可用选项，只读。

    drive 非空时优先用用户选择的盘（含机械盘），场景与选项仍按整机状态计算。
    """
    game_root = Path(str(game_dir or "")).drive + "\\" if game_dir else ""
    probe_target = str(Path(game_root) / "pagefile.sys") if game_root else ""
    info = inspect(probe_target)
    ram = float(info.get("ram_gb") or 0)
    ssd_entries = _ssd_entries(info)
    hdd_entries = _hdd_entries(info)
    unknown_entries = _unknown_entries(info)
    ssd_fixed = bool(info.get("ssd_fixed_20gb"))
    ssd_total = int(info.get("ssd_total_mb") or 0)
    has_ssd_volume = any(_norm_media(v.get("media")) == "SSD"
                         for v in _volumes(info))
    selectable = selectable_volumes(info)
    has_selectable = bool(selectable)
    has_eligible_ssd = any(_eligible_volume(v) for v in _volumes(info))
    expandable = any(_expandable_volume(
        v, max(0, PAGEFILE_MB - ssd_total)) for v in _volumes(info))
    scenario = ""
    reason = ""
    if not has_selectable:
        scenario = "no_disk"
        reason = ("没有找到可写入的固定盘（需要内置、NTFS、非 USB、"
                  f"剩余空间至少 {MIN_FREE_GB:.0f} GB）")
    elif not has_ssd_volume:
        scenario = "hdd_only"
        reason = "没有检测到 SSD，只能写入机械盘；机械盘速度较慢，可能更卡"
    elif hdd_entries and not ssd_fixed:
        scenario = "on_hdd"
        reason = "页面文件在机械盘上，SSD 上没有完整的 20 GB 固定页面文件"
    elif hdd_entries and ssd_fixed:
        scenario = "ok_with_hdd"
        reason = "SSD 已有 20 GB 固定页面文件，但机械盘仍保留页面文件"
    elif unknown_entries and not hdd_entries and not ssd_fixed:
        scenario = "unknown"
        reason = "检测到介质无法确认的页面文件；不会自动移除"
    elif ssd_fixed and not hdd_entries:
        scenario = "ok"
        reason = ""
    elif ssd_entries and not ssd_fixed:
        scenario = "ssd_low"
        reason = f"SSD 页面文件合计约 {ssd_total / 1024:.1f} GB，不足 20 GB"
    elif not ssd_entries and not hdd_entries:
        scenario = "none"
        reason = "未检测到页面文件"
    else:
        scenario = "unknown"
        reason = "检测到无法确认介质的页面文件"

    # 有确认的机械盘页面文件才允许自动移除；未知介质不自动删。
    can_remove = bool(hdd_entries)
    if scenario == "unknown" and unknown_entries:
        scenario = "on_hdd"
        reason = ("检测到介质无法确认的页面文件；不会自动移除，"
                  "可只在 SSD 上新增 20 GB")
        can_remove = False

    target = choose_target(info, game_dir,
                           for_expand=(scenario in ("ssd_low", "on_hdd")),
                           prefer_existing=(scenario in ("ok", "ok_with_hdd")),
                           drive=drive)
    needs = scenario in ("on_hdd", "ok_with_hdd", "ssd_low", "hdd_only")
    if scenario == "none":
        needs = bool(ram and ram <= RAM_LIMIT_GB)
    if scenario == "no_disk":
        needs = False
    options = _options_for(scenario, can_remove)
    status = ""
    if ssd_fixed:
        status = "SSD 已有至少 20 GB 页面文件"
    elif ssd_entries:
        status = f"SSD 页面文件合计约 {ssd_total / 1024:.1f} GB"
    elif info.get("automatic_managed"):
        status = "系统自动管理（未固定）"
    elif _entries(info):
        bits = [f"{e.get('name')} {e.get('initial_mb')}-{e.get('maximum_mb')} MB"
                for e in _entries(info)]
        status = "当前：" + "；".join(bits)
    else:
        status = "未检测到页面文件"

    plan = {
        "info": info, "ram_gb": ram, "eligible_ram": ram <= RAM_LIMIT_GB,
        "target": target, "needs_apply": needs, "should_prompt": needs,
        "fixed_20gb": ssd_fixed, "ssd_fixed_20gb": ssd_fixed,
        "status": status, "reason": reason, "scenario": scenario,
        "options": options, "can_remove_hdd": can_remove,
        "ssd_total_mb": ssd_total, "hdd_entries": hdd_entries,
        "unknown_entries": unknown_entries,
        "volumes": selectable,
        "target_drive": _norm_drive(target.get("drive")),
        "target_warning": _volume_warning(_norm_media(target.get("media"))),
        "unknown_only": bool(unknown_entries and not hdd_entries),
        "path": str(Path(str(target.get("root") or "")) / "pagefile.sys")
        if target.get("root") else "",
    }
    plan["prompt_signature"] = prompt_signature(plan)
    return plan


def _result_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
    p = base / "VictoryLauncher" / "pagefile"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _ps_quote(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _run_elevated(args: list[str], result_file: Path, timeout: float = 240.0) -> dict:
    """用 UAC 拉起短命 PowerShell；结果通过 ResultFile 回传。"""
    script = _asset_script()
    if not script.is_file():
        return {"ok": False, "error": f"缺少脚本：{script}"}
    result_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        if result_file.exists():
            result_file.unlink()
    except Exception:
        pass
    arg_list = ", ".join(_ps_quote(a) for a in args)
    wrapper = result_file.with_suffix(".launch.ps1")
    text = (
        "$ErrorActionPreference='Stop'\n"
        f"$p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -PassThru "
        f"-ArgumentList @('-NoLogo','-NoProfile','-NonInteractive',"
        f"'-ExecutionPolicy','Bypass','-File',{_ps_quote(str(script))},{arg_list})\n"
        "exit $p.ExitCode\n"
    )
    try:
        wrapper.write_text(text, encoding="utf-8-sig")
    except Exception as exc:
        return {"ok": False, "error": f"写提权脚本失败：{exc}"}
    try:
        cp = subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-File", str(wrapper)],
            capture_output=True, timeout=timeout, creationflags=_CREATE_NO_WINDOW)
    except Exception as exc:
        return {"ok": False, "error": f"提权启动失败/被取消：{exc}"}
    for _ in range(24):
        if result_file.is_file():
            break
        time.sleep(0.25)
    if result_file.is_file():
        data = _parse_json(_decode(result_file.read_bytes()))
        data.setdefault("exit_code", int(cp.returncode))
        return data
    return {"ok": False, "error": "提权脚本没有写回结果（可能取消了 UAC）",
            "stderr": _decode(cp.stderr or b"")[-800:]}


_APPLY_MODES = ("add", "extend", "remove_hdd", "replace_all")


def apply(target_path: str, backup_dir: Optional[str] = None,
          dry_run: bool = False, mode: str = "add") -> dict:
    target_path = str(target_path or "").strip()
    if target_path:
        try:
            target_path = str(Path(target_path))
        except Exception:
            pass
    mode = str(mode or "add").strip().lower()
    if mode not in _APPLY_MODES:
        return {"ok": False, "error": f"未知写入模式：{mode}"}
    if not target_path:
        return {"ok": False, "error": "没有目标页面文件路径"}
    root = Path(target_path).parent
    if not root.exists():
        return {"ok": False, "error": f"目标盘不存在：{root}"}
    bdir = Path(backup_dir) if backup_dir else _result_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = bdir / f"pagefile-backup-{stamp}.json"
    result = bdir / f"pagefile-result-{stamp}.json"
    args = ["-Action", "apply", "-Target", target_path,
            "-InitialMB", str(PAGEFILE_MB), "-MaxMB", str(PAGEFILE_MB),
            "-Mode", mode,
            "-BackupFile", str(backup), "-ResultFile", str(result)]
    if dry_run:
        args.append("-DryRun")
        # DryRun 不需要提权，避免测试弹 UAC。
        res = _run_ps(args, timeout=40)
        res["backup"] = str(backup) if backup.exists() else ""
        return res
    return _run_elevated(args, result)


def rollback(backup_file: str) -> dict:
    if not backup_file or not Path(backup_file).is_file():
        return {"ok": False, "error": "备份文件不存在"}
    result = _result_dir() / f"pagefile-rollback-{time.strftime('%Y%m%d-%H%M%S')}.json"
    return _run_elevated(["-Action", "rollback", "-BackupFile", str(backup_file),
                          "-ResultFile", str(result)], result)


def request_reboot(delay: int = 15) -> dict:
    """UI 二次确认后调用；这里只执行，不再弹窗。"""
    try:
        cp = subprocess.run(["shutdown.exe", "/r", "/t", str(max(5, int(delay))),
                             "/c", "Victory 启动器：应用虚拟内存设置后重启"],
                            capture_output=True, timeout=15,
                            creationflags=_CREATE_NO_WINDOW)
        return {"ok": cp.returncode == 0, "code": int(cp.returncode),
                "stderr": _decode(cp.stderr or b"")[-400:]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def summary_text(plan: dict) -> str:
    target = plan.get("target") or {}
    lines = []
    scen = str(plan.get("scenario") or "")
    if scen == "ok":
        lines.append("虚拟内存：SSD 已有至少 20 GB 页面文件，满足")
    elif scen == "ok_with_hdd":
        lines.append("虚拟内存：SSD 已有至少 20 GB，但机械盘仍保留页面文件")
    elif scen == "on_hdd":
        if plan.get("unknown_only"):
            lines.append("虚拟内存：检测到介质无法确认的页面文件，SSD 上没有完整的 20 GB")
        else:
            lines.append("虚拟内存：机械盘上有页面文件，SSD 上没有完整的 20 GB")
    elif scen == "ssd_low":
        lines.append(f"虚拟内存：SSD 页面文件约 "
                     f"{float(plan.get('ssd_total_mb') or 0) / 1024:.1f} GB，不足 20 GB")
    elif scen == "none":
        lines.append("虚拟内存：未检测到页面文件")
    elif scen == "hdd_only":
        lines.append("虚拟内存：没有 SSD，可在机械盘创建；机械盘速度较慢，可能更卡")
    elif scen == "no_disk":
        lines.append("虚拟内存：" + str(plan.get("reason") or "没有可写入的固定盘"))
    elif plan.get("reason"):
        lines.append("虚拟内存：" + str(plan.get("reason")))
    else:
        lines.append("虚拟内存：" + str(plan.get("status") or "无需修改"))

    if target.get("drive"):
        warn = str(plan.get("target_warning") or
                   _volume_warning(_norm_media(target.get("media"))))
        lines.append(f"目标盘 {target.get('drive')}（{target.get('media') or '介质未知'}，"
                     f"剩余 {target.get('free_gb')} GB）")
        if warn:
            lines.append(warn)
    if scen in ("on_hdd", "ssd_low", "none", "unknown", "hdd_only"):
        lines.append("可到“配置体检”页选择处理方式；写入需要管理员权限，重启后生效")
    return "；".join(lines)
