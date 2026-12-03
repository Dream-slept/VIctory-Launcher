# coding: utf8
"""V1.9.14 XeMFG / XeSS runtime 安装与自检。

现场事实（2026-11-29）：
  · MFGUnlocker.dll 1.7.2.19 已在
    %LOCALAPPDATA%\\Victory\\ascii_links\\<hash>\\mfg-unlocker 加载；
  · 它同级的 RTXMFG-XeSS 目录不存在，缺 libxess_fg.dll / libxell.dll；
  · RTXMFG-Universal.status.json 因此写 xemfgReason="runtime_not_found"。

本模块只做文件/版本/状态读取，不 hook 引擎、不改 victory.exe、不弹控制台。
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

XESS_VERSION = "3.0.2"
XEFG_VERSION = "1.3.1.78"
XELL_VERSION = "1.3.2.10"
MFG_VERSION = "1.7.2.19"
XEFG_NAME = "libxess_fg.dll"
XELL_NAME = "libxell.dll"
MFG_NAME = "MFGUnlocker.dll"
XESS_DIR_NAME = "RTXMFG-XeSS"
STATUS_NAME = "RTXMFG-Universal.status.json"


class XeSSError(RuntimeError):
    pass


def _localappdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))


def sha256_file(path, cancel=None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            if cancel is not None and cancel.is_set():
                raise XeSSError("用户取消")
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest().lower()


def file_version(path) -> str:
    """读取 Windows 文件版本；取不到就返回空串，不按文件名猜。"""
    p = str(path)
    if os.name != "nt" or not os.path.isfile(p):
        return ""
    try:
        size = ctypes.windll.version.GetFileVersionInfoSizeW(p, None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not ctypes.windll.version.GetFileVersionInfoW(p, 0, size, buf):
            return ""
        rv = ctypes.c_void_p()
        ln = ctypes.c_uint()
        if not ctypes.windll.version.VerQueryValueW(
                buf, "\\", ctypes.byref(rv), ctypes.byref(ln)):
            return ""
        fixed = ctypes.cast(rv, ctypes.POINTER(ctypes.c_uint32 * 4)).contents
        ms, ls = int(fixed[2]), int(fixed[3])
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:
        return ""


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def _version_tuple(value):
    return tuple(int(n) for n in re.findall(r"\d+", str(value or ""))[:4])


def _version_at_least(have: str, need: str) -> bool:
    """DLL 版本按“不低于清单最低版本”判定；读不到版本时交给非空大小保底。"""
    if not need:
        return True
    if not have:
        return True
    h, n = _version_tuple(have), _version_tuple(need)
    if not h or not n:
        return True
    return h >= n


def discover_mfg_dir(bin_dir) -> Path:
    """按状态 JSON、引擎目录、ascii_links、bin\nvidia 顺序定位 mfg-unlocker。"""
    bin_dir = Path(bin_dir) if bin_dir else None
    candidates = []
    if bin_dir:
        status = _read_json(bin_dir / STATUS_NAME, {})
        raw = str(status.get("xemfgRuntimeSearch") or "").strip()
        if raw:
            p = Path(raw)
            if p.name.upper() == XESS_DIR_NAME.upper():
                p = p.parent
            candidates.append(p)
    candidates.append(engine_mfg_dir())
    if bin_dir:
        candidates.extend([bin_dir / XESS_DIR_NAME, bin_dir])
    base = _localappdata() / "Victory" / "ascii_links"
    try:
        for p in base.glob("*/mfg-unlocker"):
            if p.is_dir():
                dll = p / MFG_NAME
                candidates.append((dll.stat().st_mtime if dll.is_file() else 0, p))
    except Exception:
        pass
    # 先把带排序键的 ascii 候选拆开，再按顺序返回第一个含 DLL 或目录存在者。
    ordered = []
    ascii_hits = []
    for item in candidates:
        if isinstance(item, tuple):
            ascii_hits.append(item)
        else:
            ordered.append(item)
    for _mtime, p in sorted(ascii_hits, reverse=True):
        ordered.append(p)
    for p in ordered:
        try:
            if (p / MFG_NAME).is_file() or p.is_dir():
                return p
        except Exception:
            pass
    return base / "0000000000000000" / "mfg-unlocker"


def engine_mfg_dir() -> Path:
    """1.4.3/MFGUnlocker 实际搜索运行库的目录。

    引擎日志的 xemfgRuntimeSearch 固定是
    %LOCALAPPDATA%\\victory\\mfg-unlocker\\RTXMFG-XeSS，而旧安装器只装到
    Victory\\ascii_links\\<hash>\\mfg-unlocker；不镜像过去就会
    xemfgRuntime="" / runtime_not_found，XeMFG 永远不会进输入。
    """
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        return Path(local) / "victory" / "mfg-unlocker"
    return Path(os.environ.get("APPDATA") or ".") / "victory" / "mfg-unlocker"


def sync_engine_runtime(mfg_dir) -> dict:
    """把已安装的 MFGUnlocker + RTXMFG-XeSS 镜像到引擎实际搜索目录。"""
    src = Path(mfg_dir)
    dst = engine_mfg_dir()
    copied = []
    skipped = []
    try:
        dst.mkdir(parents=True, exist_ok=True)
        mfg_src = find_mfg_dll(src) or (src / MFG_NAME)
        pairs = [(mfg_src, dst / MFG_NAME)]
        xsrc = src / XESS_DIR_NAME
        xdst = dst / XESS_DIR_NAME
        if xsrc.is_dir():
            xdst.mkdir(parents=True, exist_ok=True)
            for p in xsrc.iterdir():
                if p.is_file():
                    pairs.append((p, xdst / p.name))
        for s, d in pairs:
            if not s.is_file():
                continue
            if d.is_file() and d.stat().st_size == s.stat().st_size:
                skipped.append(s.name)
                continue
            tmp = d.with_name(d.name + ".v1917.tmp")
            shutil.copy2(s, tmp)
            os.replace(tmp, d)
            copied.append(s.name)
        return {"ok": True, "src": str(src), "dst": str(dst),
                "copied": copied, "skipped": skipped}
    except Exception as e:
        return {"ok": False, "src": str(src), "dst": str(dst),
                "copied": copied, "skipped": skipped, "error": str(e)}


def find_mfg_dll(mfg_dir, bin_dir=None) -> Path | None:
    """统一查找 MFGUnlocker.dll。

    真实安装包会把 DLL 放在 mfg-unlocker 根目录，也可能被用户/旧安装器
    解到 mfg-unlocker\\RTXMFG-XeSS；引擎镜像目录和 bin\\nvidia 同样要查。
    """
    roots = []
    for raw in (mfg_dir, engine_mfg_dir(), bin_dir):
        if not raw:
            continue
        p = Path(raw)
        if p not in roots:
            roots.append(p)
    for root in roots:
        for cand in (root / MFG_NAME, root / XESS_DIR_NAME / MFG_NAME,
                     root / "mfg-unlocker" / MFG_NAME):
            try:
                if cand.is_file():
                    return cand
            except Exception:
                continue
    return None


def xess_paths(mfg_dir, bin_dir) -> dict:
    mfg = Path(mfg_dir)
    b = Path(bin_dir) if bin_dir else None
    return {
        "mfg_dir": mfg,
        "xess_dir": mfg / XESS_DIR_NAME,
        "fallback_dir": b,
        "status_json": (b / STATUS_NAME) if b else None,
        "mfg_dll": find_mfg_dll(mfg, b) or (mfg / MFG_NAME),
    }


def _check_file(path, name, version="", manifest=None) -> dict:
    p = Path(path)
    item = {"name": name, "path": str(p), "exists": p.is_file(),
            "bytes": 0, "version": "", "sha256": "", "ok": False,
            "error": ""}
    if not p.is_file():
        item["error"] = "文件不存在"
        return item
    item["bytes"] = p.stat().st_size
    if item["bytes"] <= 0:
        item["error"] = "文件为空"
        return item
    item["version"] = file_version(p)
    if version and item["version"] and not _version_at_least(item["version"], version):
        item["error"] = f"版本过低：{item['version']} < {version}"
        return item
    if manifest:
        want = str((manifest or {}).get(name) or "").lower()
        if want:
            got = sha256_file(p)
            item["sha256"] = got
            if got != want:
                item["error"] = f"SHA256 不符：{got[:12]}… != {want[:12]}…"
                return item
    item["ok"] = True
    return item


def _ready_at(xess_dir, manifest=None) -> dict:
    xess_dir = Path(xess_dir)
    fg = _check_file(xess_dir / XEFG_NAME, XEFG_NAME, XEFG_VERSION,
                     (manifest or {}).get("files_sha256") or manifest)
    ell = _check_file(xess_dir / XELL_NAME, XELL_NAME, XELL_VERSION,
                      (manifest or {}).get("files_sha256") or manifest)
    return {"ok": bool(fg.get("ok") and ell.get("ok")),
            "xess_dir": str(xess_dir), "xefg": fg, "xell": ell}


def ready(mfg_dir, bin_dir, manifest=None) -> dict:
    """在安装目录、引擎镜像目录、bin\nvidia 回退目录中找第一个完整 XeSS。"""
    candidate_dirs = [Path(mfg_dir) / XESS_DIR_NAME,
                      engine_mfg_dir() / XESS_DIR_NAME]
    if bin_dir:
        candidate_dirs.extend([Path(bin_dir) / XESS_DIR_NAME, Path(bin_dir)])
    first = None
    for d in candidate_dirs:
        try:
            if not (Path(d) / XEFG_NAME).is_file() and not (Path(d) / XELL_NAME).is_file():
                continue
            result = _ready_at(d, manifest)
            if first is None:
                first = result
            if result.get("ok"):
                result["fallback_dir"] = str(Path(bin_dir) if bin_dir else "")
                result["searched"] = [str(x) for x in candidate_dirs]
                return result
        except Exception:
            continue
    if first is None:
        first = _ready_at(Path(mfg_dir) / XESS_DIR_NAME, manifest)
    first["fallback_dir"] = str(Path(bin_dir) if bin_dir else "")
    first["searched"] = [str(x) for x in candidate_dirs]
    return first


def inventory(mfg_dir, bin_dir) -> dict:
    paths = xess_paths(mfg_dir, bin_dir)
    items = []
    for p in (paths["mfg_dll"], paths["xess_dir"] / XEFG_NAME,
              paths["xess_dir"] / XELL_NAME):
        if p.is_file():
            items.append({"path": str(p), "bytes": p.stat().st_size,
                          "version": file_version(p),
                          "sha256": sha256_file(p),
                          "mtime": datetime.fromtimestamp(
                              p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")})
        else:
            items.append({"path": str(p), "exists": False})
    return {"mfg_dir": str(paths["mfg_dir"]), "files": items}


def install_from_zip(zip_path, mfg_dir, manifest=None,
                     progress: Optional[Callable[[dict], None]] = None,
                     cancel=None) -> dict:
    """只安装两个 DLL + 许可证；staging -> 校验 -> 备份 -> 原子替换。"""
    zpath = Path(zip_path)
    mfg = Path(mfg_dir)
    xess = mfg / XESS_DIR_NAME
    if not zpath.is_file():
        raise XeSSError(f"安装包不存在：{zpath}")
    mfg.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        picked = {}
        for n in names:
            base = Path(n).name.lower()
            if base in (XEFG_NAME, XELL_NAME, "license.txt", "notice", "notice.txt"):
                picked[n] = Path(n).name
        if XEFG_NAME not in [v.lower() for v in picked.values()] \
                or XELL_NAME not in [v.lower() for v in picked.values()]:
            raise XeSSError("安装包缺少 libxess_fg.dll 或 libxell.dll")
        staging = Path(tempfile.mkdtemp(prefix=".xess_staging_", dir=str(mfg)))
        try:
            total = len(picked)
            for i, (n, outname) in enumerate(picked.items(), 1):
                if cancel is not None and cancel.is_set():
                    raise XeSSError("用户取消")
                if progress:
                    progress({"stage": "解压", "done": i, "total": total,
                              "file": outname, "pct": i / max(1, total) * 100})
                z.extract(n, staging)
            src = staging
            # SDK 可能把文件放在 bin/；向下一层找。
            for child in staging.iterdir():
                if child.is_dir() and (child / XEFG_NAME).is_file():
                    src = child
                    break
            files = {
                XEFG_NAME: src / XEFG_NAME,
                XELL_NAME: src / XELL_NAME,
            }
            lic = None
            for c in src.iterdir():
                if c.is_file() and c.name.lower() in ("license.txt", "notice", "notice.txt"):
                    lic = c
                    break
            for name, p in files.items():
                if not p.is_file():
                    raise XeSSError(f"安装包缺少 {name}")
                if file_version(p) and not _version_at_least(
                        file_version(p), XEFG_VERSION if name == XEFG_NAME else XELL_VERSION):
                    raise XeSSError(f"{name} 版本过低：{file_version(p)}")
                if manifest:
                    want = str((manifest.get("files_sha256") or {}).get(name)
                               or manifest.get(name) or "").lower()
                    if want and sha256_file(p) != want:
                        raise XeSSError(f"{name} SHA256 不符")
            xess.mkdir(parents=True, exist_ok=True)
            backup = xess / ".victory-bak"
            backup.mkdir(exist_ok=True)
            replaced = []
            for name, p in files.items():
                dst = xess / name
                if dst.exists():
                    shutil.copy2(dst, backup / (name + "." + datetime.now().strftime("%Y%m%d%H%M%S") + ".bak"))
                tmp = xess / (name + ".new")
                shutil.copy2(p, tmp)
                os.replace(tmp, dst)
                replaced.append(str(dst))
            if lic:
                shutil.copy2(lic, xess / lic.name)
            _write_json(xess / ".victory_xess.json", {
                "installed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "sdk": XESS_VERSION, "xefg": XEFG_VERSION, "xell": XELL_VERSION,
                "files": replaced, "source_zip": str(zpath),
                "sha256": {name: sha256_file(xess / name) for name in files},
            })
            if progress:
                progress({"stage": "完成", "done": 2, "total": 2, "pct": 100})
            return {"ok": True, "xess_dir": str(xess), "files": replaced}
        finally:
            shutil.rmtree(staging, ignore_errors=True)


def ready_mfg(mfg_dir, manifest=None, bin_dir=None) -> dict:
    """在安装目录、RTXMFG-XeSS 子目录、引擎目录、bin\nvidia 查找 MFGUnlocker。"""
    found = find_mfg_dll(mfg_dir, bin_dir)
    if found is not None:
        item = _check_file(found, MFG_NAME, MFG_VERSION,
                           (manifest or {}).get("files_sha256") or manifest)
        if item.get("ok"):
            return item
    candidates = [Path(mfg_dir) / MFG_NAME, Path(mfg_dir) / XESS_DIR_NAME / MFG_NAME,
                  engine_mfg_dir() / MFG_NAME,
                  engine_mfg_dir() / XESS_DIR_NAME / MFG_NAME]
    if bin_dir:
        candidates.extend([Path(bin_dir) / MFG_NAME,
                           Path(bin_dir) / XESS_DIR_NAME / MFG_NAME])
    first = None
    for dll in candidates:
        item = _check_file(dll, MFG_NAME, MFG_VERSION,
                           (manifest or {}).get("files_sha256") or manifest)
        if first is None or (item.get("ok") and not first.get("ok")):
            first = item
        if item.get("ok"):
            return item
    return first or _check_file(candidates[0], MFG_NAME, MFG_VERSION,
                                (manifest or {}).get("files_sha256") or manifest)


def install_mfg_from_zip(zip_path, mfg_dir, manifest=None,
                         progress: Optional[Callable[[dict], None]] = None,
                         cancel=None) -> dict:
    """安装 MFGUnlocker.dll；先 staging 校验，再备份替换。"""
    zpath = Path(zip_path)
    mfg = Path(mfg_dir)
    if not zpath.is_file():
        raise XeSSError(f"安装包不存在：{zpath}")
    mfg.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        picked = {}
        for n in z.namelist():
            base = Path(n).name
            if base.lower() == MFG_NAME.lower() or base.lower() in ("license", "license.txt", "notice.md", "notice.txt"):
                picked[n] = base
        if MFG_NAME.lower() not in [v.lower() for v in picked.values()]:
            raise XeSSError("安装包缺少 MFGUnlocker.dll")
        staging = Path(tempfile.mkdtemp(prefix=".mfg_staging_", dir=str(mfg)))
        try:
            for i, (n, outname) in enumerate(picked.items(), 1):
                if cancel is not None and cancel.is_set():
                    raise XeSSError("用户取消")
                if progress:
                    progress({"stage": "解压", "done": i, "total": len(picked),
                              "file": outname, "pct": i / len(picked) * 100})
                z.extract(n, staging)
            src = staging
            for child in staging.iterdir():
                if child.is_dir() and (child / MFG_NAME).is_file():
                    src = child
                    break
            dll = src / MFG_NAME
            if not dll.is_file():
                raise XeSSError("安装包缺少 MFGUnlocker.dll")
            if file_version(dll) and not _version_at_least(file_version(dll), MFG_VERSION):
                raise XeSSError(f"MFGUnlocker.dll 版本过低：{file_version(dll)}")
            if manifest:
                want = str((manifest.get("files_sha256") or {}).get(MFG_NAME)
                           or manifest.get(MFG_NAME) or "").lower()
                if want and sha256_file(dll) != want:
                    raise XeSSError("MFGUnlocker.dll SHA256 不符")
            dst = mfg / MFG_NAME
            backup = mfg / ".victory-bak"
            backup.mkdir(exist_ok=True)
            if dst.exists():
                shutil.copy2(dst, backup / (MFG_NAME + "." +
                             datetime.now().strftime("%Y%m%d%H%M%S") + ".bak"))
            tmp = mfg / (MFG_NAME + ".new")
            shutil.copy2(dll, tmp)
            os.replace(tmp, dst)
            for n, outname in picked.items():
                base = Path(n).name
                if base.lower() != MFG_NAME.lower():
                    shutil.copy2(Path(staging) / n if (Path(staging) / n).is_file()
                                 else src / base, mfg / base)
            if progress:
                progress({"stage": "完成", "done": len(picked), "total": len(picked), "pct": 100})
            return {"ok": True, "mfg_dir": str(mfg), "dll": str(dst),
                    "version": file_version(dst)}
        finally:
            shutil.rmtree(staging, ignore_errors=True)


def verify_status(status_json, mfg_dir, bin_dir, enabled: bool = True) -> dict:
    """读引擎真实状态；缺文件时不能靠“已复制”冒充成功。"""
    paths = xess_paths(mfg_dir, bin_dir)
    status = _read_json(status_json or paths["status_json"], {})
    runtime = str(status.get("xemfgRuntime") or "")
    reason = str(status.get("xemfgReason") or "")
    state = str(status.get("xemfgState") or "")
    checks = []
    if not status:
        checks.append({"ok": False, "name": "状态文件", "evidence": f"读不到 {status_json or paths['status_json']}"})
    else:
        checks.append({"ok": True, "name": "状态文件", "evidence": str(status_json or paths["status_json"])})
    ok_runtime = bool(runtime)
    checks.append({"ok": ok_runtime, "name": "xemfgRuntime",
                   "evidence": runtime or "为空"})
    ok_reason = reason != "runtime_not_found"
    checks.append({"ok": ok_reason, "name": "xemfgReason",
                   "evidence": reason or "空"})
    if enabled:
        flags = {k: bool(status.get(k)) for k in
                 ("xessProviderLoaded", "xessPortReady", "xessInitialized")}
        for k, v in flags.items():
            checks.append({"ok": v, "name": k, "evidence": str(v)})
        checks.append({"ok": state != "off", "name": "xemfgState", "evidence": state or "空"})
    failed = [c for c in checks if not c["ok"]]
    if not ok_runtime or not ok_reason:
        level = "FAIL"
    elif enabled and failed:
        # 运行库已经装好、引擎也读到了 runtime，但 OptiScaler/游戏内的
        # XeSS FG 端口尚未装载（例如 RTX 3080 没有 DLSS-G，或游戏还没
        # 进入可注入场景）。这是“环境未满足”，不是“文件缺失”，必须
        # 如实降为 WARN，不能拿 runtime_not_found 或 PASS 糊弄。
        level = "WARN"
    elif not enabled and failed:
        level = "WARN"
    else:
        level = "PASS"
    return {"ok": level != "FAIL", "level": level, "status": status,
            "checks": checks, "runtime": runtime, "reason": reason,
            "state": state}


_FPS_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*fps(?:,\s*([0-9]+(?:\.[0-9]+)?)\s*ms/frame)?", re.I)
_DRAWS_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*draws/frame", re.I)
_HEAD_FORBIDDEN = ("VICTORY_RENDER_SCALE", "VICTORY_RENDER_1080P",
                   "VICTORY_OUTPUT", "VICTORY_WINDOW_MAX",
                   "VICTORY_FULLSCREEN_RES", "VICTORY_BO_LOW_MEMORY=1",
                   "VICTORY_MENU_RES=1080to1440")
_HEAD_REQUIRED = ("console=series-x", "VICTORY_MENU_RES=1440",
                  "VICTORY_NATIVE_1440P=1", "VICTORY_DLSS_MODE=performance",
                  "VICTORY_FRAME_INTERVAL_US=1000",
                  "VICTORY_TEXTURE_ROOM_PERCENT=95", "VICTORY_THIN=0",
                  "VICTORY_CARD_AWAKE=1", "VICTORY_TEXTURE_CATCHUP=0",
                  "VICTORY_WATER_LIGHT=1", "VICTORY_MFG_UNLOCKER=1")


def check_log(log_path, require_mfg: bool = True) -> dict:
    p = Path(log_path) if log_path else None
    # victory_.log 第一行可能只是 "Log: <真实日志>" 的指针；必须跟过去，
    # 否则会把包装日志当成引擎日志，误判所有兼容键都缺失。
    if p and p.is_file():
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                first = f.readline().strip()
            if first.lower().startswith("log:"):
                real = Path(first.split(":", 1)[1].strip())
                if real.is_file():
                    p = real
        except Exception:
            pass
    if not p or not p.is_file():
        return {"ok": False, "header_ok": False, "fps_ok": False,
                "error": f"日志不存在：{p}", "fps": 0.0, "fps_last": 0.0,
                "fps_max": 0.0, "fps_samples": 0,
                "missing": list(_HEAD_REQUIRED), "forbidden": []}
    header = ""
    fps_samples = []
    ms_samples = []
    draw_samples = []
    samples = []
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                if i == 0:
                    header = line.strip()
                m = _FPS_RE.search(line)
                dm = _DRAWS_RE.search(line)
                draws = float(dm.group(1)) if dm else 0.0
                if m:
                    try:
                        fps = float(m.group(1))
                        ms = float(m.group(2)) if m.group(2) else 0.0
                        fps_samples.append(fps)
                        if ms:
                            ms_samples.append(ms)
                        draw_samples.append(draws)
                        samples.append({"fps": fps, "ms": ms, "draws": draws})
                    except Exception:
                        pass
    except Exception as e:
        return {"ok": False, "header_ok": False, "fps_ok": False,
                "error": str(e), "fps": 0.0, "fps_last": 0.0,
                "fps_max": 0.0, "fps_samples": 0,
                "missing": list(_HEAD_REQUIRED), "forbidden": []}
    required = list(_HEAD_REQUIRED)
    if not require_mfg:
        # 外部 LSFG/AFMF 会按真实基帧（如 60）改写 FRAME_INTERVAL_US；
        # 此时不能再用内置兼容档的 1000 fps 头硬判失败。
        required = [k for k in required
                    if not k.startswith("VICTORY_MFG_UNLOCKER")
                    and not k.startswith("VICTORY_FRAME_INTERVAL_US")]
    missing = [k for k in required if k not in header]
    forbidden = [k for k in _HEAD_FORBIDDEN if k in header]
    # 旧版把“加载界面/刚进菜单”的 2.2 fps 当游戏内性能。
    # 这里把 draws/frame 当阶段标记：世界场景通常 >=500 draws/frame，
    # 菜单/加载往往只有个位数。只有世界阶段的样本才能判原生帧率。
    fps_last = fps_samples[-1] if fps_samples else 0.0
    fps_max = max(fps_samples) if fps_samples else 0.0
    world = [s for s in samples if float(s.get("draws") or 0) >= 500]
    draws_known = any(float(s.get("draws") or 0) > 0 for s in samples)
    # 老日志可能没有 draws/frame：没有阶段线索时按最后一帧判定；
    # 新日志有 draws 且只有个位数，明确是菜单/加载，不能冒充世界场景。
    fps_verified = bool(world) or (bool(samples) and not draws_known)
    fps_world = (world[-1] if world else (samples[-1] if samples else {}))
    fps_measured = float(fps_world.get("fps") or 0)
    draws_last = float(samples[-1].get("draws") or 0) if samples else 0.0
    fps_ok = (fps_measured >= 15) if fps_verified else True
    stage = ("world" if fps_verified
             else ("menu_or_loading" if samples else "no_sample"))
    return {"ok": bool(not missing and not forbidden and fps_ok),
            "header_ok": not missing and not forbidden,
            "fps_ok": fps_ok, "fps": fps_measured, "fps_last": fps_last,
            "fps_max": fps_max, "fps_samples": len(fps_samples),
            "fps_verified": fps_verified, "draws_last": draws_last,
            "stage": stage,
            "ms": ms_samples[-1] if ms_samples else 0.0,
            "header": header, "missing": missing, "forbidden": forbidden,
            "require_mfg": bool(require_mfg), "log_path": str(p)}


def selfcheck(mfg_dir, bin_dir, status_json=None, log_path=None,
              output_path=None, enabled: bool = True, require_mfg: bool = True) -> dict:
    """六项合并：MFGUnlocker / XeSS 文件 / 引擎状态 / 日志头 / fps。"""
    paths = xess_paths(mfg_dir, bin_dir)
    mfg = _check_file(paths["mfg_dll"], MFG_NAME, MFG_VERSION)
    rt = ready(mfg_dir, bin_dir)
    st = verify_status(status_json or paths["status_json"], mfg_dir, bin_dir,
                       enabled=enabled)
    lg = check_log(log_path, require_mfg=require_mfg)
    items = [
        {"id": "mfg_unlocker", "ok": mfg["ok"], "title": "MFGUnlocker.dll 1.7.2.19",
         "evidence": f"{mfg['path']} · {mfg['version'] or '未知版本'}"},
        {"id": "xefg", "ok": rt["xefg"]["ok"], "title": "libxess_fg.dll 1.3.1.78",
         "evidence": f"{rt['xefg']['path']} · {rt['xefg']['version'] or '缺失'}"},
        {"id": "xell", "ok": rt["xell"]["ok"], "title": "libxell.dll 1.3.2.10",
         "evidence": f"{rt['xell']['path']} · {rt['xell']['version'] or '缺失'}"},
        {"id": "xemfg_status", "ok": (st["level"] != "FAIL") or (not enabled),
         "title": ("XeMFG 引擎状态" if enabled else "XeMFG 未请求（官方 DLSS/外部 LSFG）"),
         "evidence": f"level={st['level']} runtime={st['runtime'] or '空'} "
                     f"reason={st['reason'] or '空'} state={st['state'] or '空'}"},
        {"id": "log_header", "ok": lg["header_ok"], "title": "原版兼容日志头",
         "evidence": ("缺失=" + ",".join(lg.get("missing") or []) +
                      " 禁止项=" + ",".join(lg.get("forbidden") or []))},
        {"id": "fps", "ok": lg["fps_ok"],
         "title": ("游戏内 fps ≥ 15" if lg.get("fps_verified")
                   else "游戏内 fps（日志只有菜单/加载，未验证）"),
         "evidence": (f"世界样本={lg.get('fps_verified', False)} "
                      f"fps={lg.get('fps', 0):.1f} "
                      f"最后={lg.get('fps_last', 0):.1f} "
                      f"峰值={lg.get('fps_max', 0):.1f} "
                      f"样本={lg.get('fps_samples', 0)} "
                      f"draws/frame={lg.get('draws_last', 0):.1f} "
                      f"ms/frame={lg.get('ms', 0):.1f}"
                      + ("（本次日志还没有帧率行，跳过判定）"
                         if not lg.get("fps_samples") else ""))},
    ]
    level = "FAIL"
    if not enabled:
        # 外部 LSFG 不请求 XeMFG，旧状态文件/原版兼容头不应把自检判成 FAIL。
        level = "WARN" if all(x["ok"] for x in items) else "FAIL"
    elif not lg.get("fps_verified"):
        # 没有世界阶段样本：只有文件/日志头全过才 WARN；任何一项失败仍是 FAIL，
        # 旧代码在这个分支不给 level 赋值会直接 UnboundLocalError。
        level = "WARN" if all(x["ok"] for x in items) else "FAIL"
    elif st["level"] == "WARN" and lg["ok"] and rt["ok"] and mfg["ok"]:
        level = "WARN"
    elif all(x["ok"] for x in items):
        level = "PASS"
    else:
        level = "FAIL"
    result = {
        "version": "1.9.28",
        "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "level": level, "ok": level != "FAIL",
        "items": items,
        "xess": rt, "status": st, "log": lg,
        "mfg_dir": str(paths["mfg_dir"]), "xess_dir": str(paths["xess_dir"]),
        "status_json": str(status_json or paths["status_json"] or ""),
        "log_path": str(log_path or ""),
        "require_mfg": bool(require_mfg),
    }
    if output_path:
        _write_json(output_path, result)
    return result
