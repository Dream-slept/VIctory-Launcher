"""RTX 20/30 的 DLSS-G 兼容层（sdli1995/dlssg_for_sm86 0.4.2）。

官方 Streamline 的 DLSS 超分本来就支持 Turing/Ampere；这里补的是官方只给
RTX 40/50 的帧生成。做法是把项目自带的 winmm.dll 代理、INI 和 dlssg_sm86
运行库放到 victory.exe 同目录，由 Windows 的静态导入直接加载，不做注入。

所有写入都只碰 victory.exe 所在目录，并且用标记文件记录自己放进去的文件；
关掉开关时只删标记里的文件，不误删用户/ReShade 的 DLL。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import hashlib
import time
import threading
from pathlib import Path

RUNTIME_DIR = "dlssg_sm86_runtime"
PROXY = "winmm.dll"
INI = "dlssg_sm86.ini"
LIB = "dlssg_sm86"
MARKER = ".victory_dlssg_sm86.json"
REQUIRED = (PROXY, INI, LIB)
OTHER_PROXIES = ("version.dll", "dbghelp.dll", "dinput8.dll")

_SERIES = re.compile(r"RTX\s?(20|30|40|50)\d{2}", re.I)
_DRIVER_CACHE = {"at": 0.0, "value": ""}
_SMI_NAME_CACHE = {"at": 0.0, "value": []}
_CAP_CACHE = {"at": 0.0, "key": "", "value": None}
_CAP_LOCK = threading.Lock()


def _no_window() -> int:
    return 0x08000000 if os.name == "nt" else 0


def _run(cmd: list[str], timeout: float = 8.0) -> str:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=_no_window())
        return (p.stdout or "").strip()
    except Exception:
        return ""


def _smi() -> str:
    exe = shutil.which("nvidia-smi")
    if not exe:
        for p in (r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
                  r"C:\Windows\System32\nvidia-smi.exe"):
            if Path(p).is_file():
                exe = p
                break
    return exe or ""


def _driver() -> str:
    import time
    now = time.monotonic()
    if now - float(_DRIVER_CACHE.get("at") or 0) < 60 and _DRIVER_CACHE.get("value"):
        return str(_DRIVER_CACHE["value"])
    exe = _smi()
    if not exe:
        return ""
    out = _run([exe, "--query-gpu=driver_version", "--format=csv,noheader"])
    drv = out.splitlines()[0].strip() if out else ""
    _DRIVER_CACHE.update({"at": now, "value": drv})
    return drv


def _smi_names() -> list[str]:
    """hwcheck 的 WMI 显卡查询失败时，用 nvidia-smi 保底。"""
    import time
    now = time.monotonic()
    if now - float(_SMI_NAME_CACHE.get("at") or 0) < 60:
        return list(_SMI_NAME_CACHE.get("value") or [])
    exe = _smi()
    if not exe:
        return []
    out = _run([exe, "--query-gpu=name", "--format=csv,noheader"])
    names = [line.strip() for line in out.splitlines() if line.strip()]
    _SMI_NAME_CACHE.update({"at": now, "value": names})
    return names


def _gpu_names(hw_raw) -> list[str]:
    if not isinstance(hw_raw, dict):
        return []
    gpus = hw_raw.get("gpu")
    if isinstance(gpus, dict):
        gpus = [gpus]
    if not isinstance(gpus, list):
        return []
    out = []
    for g in gpus:
        if isinstance(g, dict):
            name = str(g.get("Name") or "").strip()
            if name:
                out.append(name)
        elif g:
            out.append(str(g))
    return out


def gpu_info(hw_raw=None) -> dict:
    names = _gpu_names(hw_raw)
    if not names:
        names = _smi_names()
    name = names[0] if names else ""
    series = ""
    for n in names:
        m = _SERIES.search(n)
        if m:
            series = {"20": "turing", "30": "ampere", "40": "ada", "50": "blackwell"}[m.group(1)]
            name = n
            break
    drv = _driver()
    major = 0
    if drv:
        try:
            major = int(float(drv.split(".")[0]))
        except Exception:
            major = 0
    return {"name": name, "series": series, "driver": drv,
            "driver_ok": (major >= 580) if major else None}


def series_from_hw(hw_raw) -> str:
    """只从已缓存的硬件结果解析显卡代际，不跑 nvidia-smi。

    画质页首开时只需要 series 做互斥判断；为它同步启动子进程会白等 100~200ms。
    """
    for n in _gpu_names(hw_raw):
        m = _SERIES.search(n)
        if m:
            return {"20": "turing", "30": "ampere", "40": "ada", "50": "blackwell"}[m.group(1)]
    return ""


def source(dir_root: Path) -> Path:
    return Path(dir_root) / "bin" / "nvidia" / RUNTIME_DIR


def source_ok(dir_root: Path) -> bool:
    src = source(dir_root)
    return ((src / PROXY).is_file() and (src / INI).is_file()
            and (src / LIB / "backend" / "sm86_backend.dll").is_file()
            and (src / LIB / "kernels" / "fg_kernels.dll").is_file()
            and (src / LIB / "runtime" / "nvngx_dlssg.dll").is_file())


def capability(dir_root: Path, hw_raw=None, refresh: bool = False) -> dict:
    # 这个函数会同步跑 nvidia-smi（约 0.1~0.2s）。画质页每次同步 UI 都调用一次
    # 会把首开拖慢；缓存相同硬件结果/目录下的结论，组件下载后再 refresh。
    try:
        key = str(Path(dir_root).resolve()) + "|" + repr(hw_raw.get("gpu_best") if isinstance(hw_raw, dict) else "")
    except Exception:
        key = str(dir_root) + "|" + repr(hw_raw)
    now = time.monotonic()
    cached = _CAP_CACHE.get("value")
    if (not refresh and cached is not None and _CAP_CACHE.get("key") == key
            and now - float(_CAP_CACHE.get("at") or 0) < 180.0):
        return dict(cached)
    info = gpu_info(hw_raw)
    series = info.get("series")
    s_ok = source_ok(dir_root)
    hags = None
    try:
        import fg_support
        hags = fg_support.hags_state().get("enabled")
    except Exception:
        hags = None
    reasons = []
    if series not in ("turing", "ampere"):
        if series in ("ada", "blackwell"):
            reasons.append("RTX 40/50 自带官方帧生成，不需要 dlssg_sm86")
        else:
            reasons.append("没有识别到 RTX 20/30 显卡")
    if not s_ok:
        reasons.append("启动器缺少 dlssg_sm86 运行库文件")
    if info.get("driver_ok") is False:
        reasons.append(f"NVIDIA 驱动 {info.get('driver') or '未知'} 低于 R580")
    if hags is False:
        reasons.append("HAGS（硬件加速 GPU 计划）未开启")
    usable = (series in ("turing", "ampere") and s_ok
              and info.get("driver_ok") is not False and hags is not False)
    result = {"usable": usable, "reasons": reasons, "source_ok": s_ok,
              "hags": hags, **info}
    with _CAP_LOCK:
        _CAP_CACHE.update({"at": now, "key": key, "value": dict(result)})
    return result


def cached_capability(dir_root: Path, hw_raw=None) -> dict | None:
    """不阻塞地取已预热的结论；没有就返回 None，由调用方稍后再试。"""
    try:
        key = str(Path(dir_root).resolve()) + "|" + repr(hw_raw.get("gpu_best") if isinstance(hw_raw, dict) else "")
    except Exception:
        key = str(dir_root) + "|" + repr(hw_raw)
    value = _CAP_CACHE.get("value")
    if (value is not None and _CAP_CACHE.get("key") == key
            and time.monotonic() - float(_CAP_CACHE.get("at") or 0) < 180.0):
        return dict(value)
    return None


def warm_capability(dir_root: Path, hw_raw=None) -> None:
    """启动时后台预热，避免第一次打开画质页同步等 nvidia-smi。"""
    def work():
        try:
            capability(dir_root, hw_raw, refresh=True)
        except Exception:
            pass
    try:
        threading.Thread(target=work, name="nvidia-cap-warm", daemon=True).start()
    except Exception:
        pass


def _marker(bin_dir: Path) -> dict:
    try:
        raw = json.loads((bin_dir / MARKER).read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def audit(bin_dir: Path, dir_root: Path | None = None) -> dict:
    """检查 winmm 代理现场：自己上次放的残留、未知 DLL、半套文件。

    · 有 marker：按 marker 管理，报告完整/半套；
    · 无 marker 且 winmm 与运行库同哈希：判定为上次残留，启动前清掉；
    · 无 marker 且哈希不同：不删除用户文件，只警告。
    """
    bin_dir = Path(bin_dir)
    mark = _marker(bin_dir)
    proxy = bin_dir / PROXY
    ini = bin_dir / INI
    lib = bin_dir / LIB
    present = {"proxy": proxy.is_file(), "ini": ini.is_file(), "lib": lib.is_dir()}
    if mark:
        names = mark.get("files") if isinstance(mark.get("files"), list) else []
        complete = (proxy.is_file() and ini.is_file() and lib.is_dir()
                    and (lib / "backend" / "sm86_backend.dll").is_file())
        return {"ok": complete, "managed": True, "status": "managed",
                "present": present, "marker": mark,
                "text": ("兼容层现场完整" if complete else
                         "兼容层现场不完整（marker 在，文件缺）"),
                "names": names}
    if not any(present.values()):
        return {"ok": True, "managed": False, "status": "clean", "present": present,
                "text": "没有代理残留"}
    src = source(dir_root) if dir_root is not None else None
    same = False
    if src and (src / PROXY).is_file() and proxy.is_file():
        try:
            same = _sha(proxy) == _sha(src / PROXY)
        except Exception:
            same = False
    if same:
        # 只清理本模块已知的三个名字；不碰用户自己的 winmm.dll。
        _remove(proxy)
        _remove(ini)
        _remove(lib)
        _remove(bin_dir / MARKER)
        return {"ok": True, "managed": False, "status": "removed_residual",
                "present": present, "text": "已清理上次遗留的 dlssg_sm86 代理"}
    return {"ok": False, "managed": False, "status": "unknown_proxy",
            "present": present,
            "text": (f"检测到未知 {PROXY}，可能与 DLSS-G/其它代理冲突；"
                     "启动器不会删除它，请确认来源后再启动")}


def _remove(path: Path) -> None:
    try:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    except Exception:
        pass


def cleanup(bin_dir: Path) -> None:
    """只删除本模块标记过的文件，未标记的 DLL 一律不动。"""
    bin_dir = Path(bin_dir)
    mark = _marker(bin_dir)
    names = mark.get("files") if isinstance(mark.get("files"), list) else []
    for n in names:
        if not isinstance(n, str) or "/" in n or "\\" in n or n in ("", ".", ".."):
            continue
        if n == LIB:
            _remove(bin_dir / LIB)
        else:
            _remove(bin_dir / n)
    _remove(bin_dir / MARKER)


def _copy_tree_atomic(src: Path, dst: Path) -> None:
    tmp = dst.with_name(dst.name + ".new")
    old = dst.with_name(dst.name + ".old")
    _remove(tmp)
    _remove(old)
    shutil.copytree(src, tmp)
    if dst.exists():
        os.replace(dst, old)
    try:
        os.replace(tmp, dst)
    except Exception:
        if old.exists() and not dst.exists():
            os.replace(old, dst)
        raise
    _remove(old)


def _copy_file_atomic(src: Path, dst: Path) -> None:
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        tmp.unlink()
    except Exception:
        pass
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def deploy(bin_dir: Path, dir_root: Path, enabled: bool) -> tuple[bool, str]:
    """在 victory.exe 同目录启用/关闭 dlssg_sm86。返回 (成功, 说明)。"""
    bin_dir = Path(bin_dir)
    dir_root = Path(dir_root)
    if not enabled:
        cleanup(bin_dir)
        return True, "已关闭 RTX 20/30 帧生成兼容层"
    if not source_ok(dir_root):
        cleanup(bin_dir)
        return False, f"缺少运行库：{source(dir_root)}"
    src = source(dir_root)
    try:
        bin_dir.mkdir(parents=True, exist_ok=True)
        # 先清掉自己上次放的代理，避免叠加两个代理。
        cleanup(bin_dir)
        # 先写标记再复制：中途失败时 cleanup 能准确回收半成品，
        # 同时只碰这三个名字，不碰 ReShade 的 dxgi.dll 或用户 DLL。
        (bin_dir / MARKER).write_text(json.dumps(
            {"version": "0.4.2", "files": [PROXY, INI, LIB]}, ensure_ascii=False),
            encoding="utf-8")
        _copy_file_atomic(src / PROXY, bin_dir / PROXY)
        _copy_file_atomic(src / INI, bin_dir / INI)
        _copy_tree_atomic(src / LIB, bin_dir / LIB)
        # 复制完再验一次，避免半套代理被 Windows 静态导入加载。
        checks = (bin_dir / PROXY, bin_dir / INI,
                  bin_dir / LIB / "backend" / "sm86_backend.dll",
                  bin_dir / LIB / "kernels" / "fg_kernels.dll",
                  bin_dir / LIB / "runtime" / "nvngx_dlssg.dll")
        for p in checks:
            if not p.is_file() or p.stat().st_size <= 0:
                raise RuntimeError(f"兼容层文件缺失/为空：{p}")
        return True, "已启用 RTX 20/30 帧生成兼容层（winmm 代理）"
    except Exception as e:
        cleanup(bin_dir)
        return False, f"部署失败：{e}"


def status_text(dir_root: Path, hw_raw=None) -> str:
    c = capability(dir_root, hw_raw)
    if c.get("usable"):
        return "RTX 20/30 可用：DLSS-G 兼容层就绪"
    if not c.get("series"):
        return "未识别到 RTX 20/30：该选项只对 Turing/Ampere 生效"
    if c.get("series") in ("ada", "blackwell"):
        return "RTX 40/50 已有官方帧生成，不需要兼容层"
    return "不可用：" + "；".join((c.get("reasons") or [])[:2])


def cleanup_pc_prompts(game_dir: Path, root_dir: Path | None = None) -> str:
    """兼容旧调用；V1.9.8 起内部走完整的 ReShade 清理。"""
    return remove_victory_reshade(game_dir, root_dir)


PROMPT_ADDON = "CoolFoxControls.addon64"
PROMPT_PROXY = "dxgi.dll"
PROMPT_INI = "ReShade.ini"
PROMPT_MARKER = ".victory_pc_prompts.json"
PROMPT_SHADERS = ("CoolFoxPcPrompts.fx", "CoolFoxPcPromptsCN.fx")
PROMPT_SHADER_DIR = Path("reshade-shaders") / "Shaders"
PROMPT_SHADER_GLOB = r".\reshade-shaders\Shaders\**"


def _sha(path: Path) -> str:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest().upper()
    except Exception:
        return ""


def _reshade_ini_is_victory(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8-sig", errors="ignore").lower()
    except Exception:
        return False
    return any(key in text for key in
               ("coolfoxpcprompts", "coolfoxcontrol", "reshade-shaders\\shaders\\coolfox"))


def _looks_like_reshade(path: Path) -> bool:
    """不靠文件名，读 DLL 里的特征串判断是不是 ReShade 代理。"""
    try:
        if not path.is_file():
            return False
        with open(path, "rb") as f:
            for _ in range(4):
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                low = chunk.lower()
                if b"reshade" in low or b"crosire" in low:
                    return True
    except Exception:
        pass
    return False


def remove_victory_reshade(game_dir: Path, root_dir: Path | None = None,
                           force_all: bool = False) -> str:
    """V1.9.8：移除游戏目录里的 ReShade 覆盖层。

    默认只清启动器自己的 dxgi/ReShade.ini/Add-on/着色器；
    force_all=True 时，只要发现 ReShade 痕迹，就连第三方整套一起备份后删除。
    返回一句可直接写进启动日志的说明。
    """
    game_dir = Path(game_dir)
    marker = game_dir / PROMPT_MARKER
    marker_had = marker.is_file()
    marker_files: list[str] = []
    if marker.is_file():
        try:
            raw = json.loads(marker.read_text(encoding="utf-8"))
            if isinstance(raw.get("files"), list):
                marker_files = [x for x in raw["files"] if isinstance(x, str)]
        except Exception:
            pass
    src_dir = (Path(root_dir) / "bin" / "nvidia") if root_dir else None
    addon = game_dir / PROMPT_ADDON
    ini = game_dir / PROMPT_INI
    proxy = game_dir / PROMPT_PROXY
    log_file = game_dir / "ReShade.log"
    shader_dir = game_dir / PROMPT_SHADER_DIR
    shader_root = game_dir / "reshade-shaders"
    shaders = [shader_dir / name for name in PROMPT_SHADERS]
    victory_context = bool(marker.is_file() or addon.is_file()
                           or any(p.is_file() for p in shaders)
                           or (ini.is_file() and _reshade_ini_is_victory(ini)))
    reshade_context = bool(victory_context or ini.is_file() or log_file.is_file()
                           or shader_dir.is_dir() or shader_root.is_dir()
                           or _looks_like_reshade(proxy))
    force = bool(force_all and reshade_context)
    marker_has_proxy = any(
        name.replace("\\", "/").split(":", 1)[0].casefold() == PROMPT_PROXY.casefold()
        for name in marker_files)
    proxy_owned = bool(proxy.is_file() and (
        marker_has_proxy
        or victory_context
        or (src_dir and (src_dir / PROMPT_PROXY).is_file()
            and _sha(proxy) == _sha(src_dir / PROMPT_PROXY))))
    third_party_had = bool(proxy.is_file() and not proxy_owned)

    held: list[Path] = []

    def add(path: Path):
        try:
            if path.is_file() and path not in held:
                held.append(path)
        except Exception:
            pass

    # marker 记录过的文件（旧版 1.9.5 部署清单）。
    for name in marker_files:
        name = name.replace("\\", "/").split(":", 1)[0]
        if not name or name.startswith("/") or ".." in name.split("/"):
            continue
        if name in (PROMPT_MARKER,) or name.endswith(":overlay-off"):
            continue
        add(game_dir / name)
    # 清楚的 CoolFox / ReShade 组件；即使 marker 丢了也能识别。
    add(addon)
    for shader in shaders:
        add(shader)
    if force:
        # 第三方 ReShade：把整套常见文件都纳入备份清理。
        add(proxy)
        add(proxy.with_name(proxy.name + ".victory-bak"))
        add(ini)
        add(log_file)
        add(game_dir / "ReShade64.dll")
        add(game_dir / "ReShade32.dll")
        add(game_dir / "ReShadePreset.ini")
        for pattern in ("CoolFox*.fx", "ReShade*.fx"):
            for p in game_dir.glob(pattern):
                add(p)
        if shader_root.is_dir():
            for p in shader_root.rglob("*"):
                add(p)
    elif proxy_owned:
        add(proxy)
        add(proxy.with_name(proxy.name + ".victory-bak"))
        add(log_file)
    if ini.is_file() and (victory_context or PROMPT_INI in marker_files):
        add(ini)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    if root_dir:
        backup_root = Path(root_dir) / "logs" / ("reshade_removed_" + stamp)
    else:
        backup_root = game_dir.parent / (".victory_reshade_backup_" + stamp)
    removed = 0
    failed = 0
    backup_path = ""
    if held:
        try:
            backup_root.mkdir(parents=True, exist_ok=True)
            backup_path = str(backup_root)
        except Exception:
            backup_root = None
    for path in held:
        try:
            if not path.is_file():
                continue
            if backup_root is not None:
                rel = path.relative_to(game_dir)
                dest = backup_root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
            path.unlink()
            removed += 1
        except Exception:
            failed += 1

    # 旧的 ReShade.ini 保留会让人误以为还在用；只有在确认是 Victory 现场时才删。
    if ini.is_file() and (victory_context or PROMPT_INI in marker_files) and ini not in held:
        try:
            if backup_root is not None:
                shutil.copy2(ini, backup_root / PROMPT_INI)
            ini.unlink()
            removed += 1
        except Exception:
            failed += 1
    try:
        for folder in (shader_dir, shader_root):
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
    except Exception:
        pass
    try:
        if marker.is_file():
            marker.unlink()
    except Exception:
        pass
    if backup_root is not None and backup_root.is_dir() and not any(backup_root.rglob("*")):
        try:
            backup_root.rmdir()
        except Exception:
            pass

    note = ""
    if removed:
        note = (f"已强制移除游戏目录内 ReShade（{removed} 个文件"
                if force else f"已清理旧版 ReShade（{removed} 个文件")
        if force and third_party_had:
            note += "，含第三方"
        if backup_path:
            note += f"，备份在 {backup_path}"
        note += "）。"
    elif marker_had:
        note = "旧 ReShade 标记已清理。"
    if third_party_had and not force:
        note += (" 检测到非 Victory 安装的 ReShade（" + str(proxy) +
                 "），未自动删除；如仍弹出请手动处理该文件。")
    if failed:
        note += f" 有 {failed} 个文件被占用/删除失败，请关闭游戏后重试。"
    return note.strip()


def _ensure_reshade_effect_path(ini_path: Path) -> bool:
    """保证 ReShade.ini 的 [GENERAL] 含 EffectSearchPaths，不重写用户配置。

    ReShade 只有在该路径下发现 .fx 才会编译并注册 technique；只放文件但不写
    搜索路径时 find_technique 永远返回 0，提示层看起来完全没生效。
    """
    try:
        text = ini_path.read_text(encoding="utf-8-sig")
    except Exception:
        text = ""
    lines = text.splitlines()
    general = next((i for i, line in enumerate(lines)
                    if line.strip().lower() == "[general]"), None)
    effect_line = None
    section = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped.lower()
        elif section == "[general]" and "=" in stripped:
            if stripped.split("=", 1)[0].strip().lower() == "effectsearchpaths":
                effect_line = i
                break
    if effect_line is not None:
        value = lines[effect_line].split("=", 1)[1]
        if "reshade-shaders\\shaders" in value.lower() or "reshade-shaders/shaders" in value.lower():
            return False
        lines[effect_line] = f"{lines[effect_line].rstrip(',')},{PROMPT_SHADER_GLOB}"
    elif general is None:
        lines.extend(["", "[GENERAL]", f"EffectSearchPaths={PROMPT_SHADER_GLOB}"])
    else:
        lines.insert(general + 1, f"EffectSearchPaths={PROMPT_SHADER_GLOB}")
    ini_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return True


def _ensure_reshade_overlay_off(ini_path: Path) -> bool:
    """关闭 ReShade 自己的 OSD，并显式声明 Add-on 目录。

    用户要求游戏里不能再出现 ReShade 的 FPS/帧时间/预设名统计；这些键默认
    可能为 1。只改这些显示开关，保留用户的主题、字体和其它设置。
    """
    try:
        text = ini_path.read_text(encoding="utf-8-sig")
    except Exception:
        text = ""
    lines = text.splitlines()
    changed = False

    def set_key(section_name: str, key: str, value: str) -> None:
        nonlocal changed, lines
        header = next((i for i, line in enumerate(lines)
                       if line.strip().lower() == section_name.lower()), None)
        if header is None:
            if lines and lines[-1].strip():
                lines.append("")
            lines.extend([section_name, f"{key}={value}"])
            changed = True
            return
        end = next((i for i in range(header + 1, len(lines))
                    if lines[i].strip().startswith("[") and lines[i].strip().endswith("]")),
                   len(lines))
        for i in range(header + 1, end):
            stripped = lines[i].strip()
            if "=" in stripped and stripped.split("=", 1)[0].strip().lower() == key.lower():
                if lines[i].split("=", 1)[1].strip() != value:
                    lines[i] = f"{key}={value}"
                    changed = True
                return
        lines.insert(end, f"{key}={value}")
        changed = True

    for key in ("ShowFPS", "ShowFrameTime", "ShowClock", "ShowPresetName",
                "ShowEffects", "ShowTechniques", "ShowStatistics", "ShowDebug",
                "ShowInput"):
        set_key("[OVERLAY]", key, "0")
    set_key("[ADDON]", "AddonPath", ".")
    if changed:
        ini_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return changed


def deploy_pc_prompts(game_dir: Path, root_dir: Path) -> tuple[bool, str]:
    """把键盘提示 Add-on 自动放到游戏目录；已有不同 dxgi.dll 先备份。

    用户不需要手动拷贴图/文件。只补缺失或不同版本；ReShade.ini 已存在时保留
    用户设置，不覆盖。返回 (是否就绪, 说明)。
    """
    game_dir = Path(game_dir)
    src_dir = Path(root_dir) / "bin" / "nvidia"
    src = {name: src_dir / name for name in (PROMPT_ADDON, PROMPT_PROXY, PROMPT_INI, *PROMPT_SHADERS)}
    if not game_dir.is_dir():
        return False, f"游戏目录不存在：{game_dir}"
    if not src[PROMPT_ADDON].is_file() or not src[PROMPT_PROXY].is_file():
        return False, "启动器缺少键盘提示 Add-on 组件"
    if not all(src[name].is_file() for name in PROMPT_SHADERS):
        return False, "启动器缺少键盘提示着色器"
    try:
        game_dir.mkdir(parents=True, exist_ok=True)
        deployed = []
        for name in (PROMPT_ADDON, PROMPT_PROXY):
            dst = game_dir / name
            if dst.is_file() and _sha(dst) == _sha(src[name]):
                continue
            if dst.is_file():
                bak = dst.with_name(dst.name + ".victory-bak")
                if not bak.exists():
                    shutil.copy2(dst, bak)
            _copy_file_atomic(src[name], dst)
            if _sha(dst) != _sha(src[name]):
                raise RuntimeError(f"{name} 校验失败")
            deployed.append(name)
        shader_dir = game_dir / PROMPT_SHADER_DIR
        shader_dir.mkdir(parents=True, exist_ok=True)
        for name in PROMPT_SHADERS:
            dst = shader_dir / name
            if dst.is_file() and _sha(dst) == _sha(src[name]):
                continue
            if dst.is_file():
                bak = dst.with_name(dst.name + ".victory-bak")
                if not bak.exists():
                    shutil.copy2(dst, bak)
            _copy_file_atomic(src[name], dst)
            if _sha(dst) != _sha(src[name]):
                raise RuntimeError(f"{name} 校验失败")
            deployed.append(str(PROMPT_SHADER_DIR / name))
        # ReShade 首次启动会补全；已有配置保留用户的主题/分辨率，只补效果搜索路径。
        ini = game_dir / PROMPT_INI
        if not ini.is_file() and src[PROMPT_INI].is_file():
            _copy_file_atomic(src[PROMPT_INI], ini)
            deployed.append(PROMPT_INI)
        if ini.is_file() and _ensure_reshade_effect_path(ini):
            deployed.append(PROMPT_INI)
        if ini.is_file() and _ensure_reshade_overlay_off(ini):
            deployed.append(PROMPT_INI + ":overlay-off")
        (game_dir / PROMPT_MARKER).write_text(json.dumps(
            {"version": "1.9.5", "files": deployed, "source": str(src_dir)},
            ensure_ascii=False), encoding="utf-8")
        return True, "键盘提示已自动接入（无需手动替换贴图）"
    except Exception as e:
        return False, f"键盘提示自动接入失败：{e}"
