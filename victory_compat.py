"""V2.2.0 victory-image 兼容预检。

现场 0x80000003（STATUS_BREAKPOINT）不是“随机崩溃”：旧构建的
victory-image 在输出档和显示器/主机能力不匹配时会自己 int3。这里只改
“本次启动副本”的画质参数，不碰用户保存的配置，也不改游戏文件：

· 输出比例必须和显示器比例一致；不一致时按显示器原生比例输出。
· 4K 屏不再强制 3840x2160。V2.4.0 的 sh >= 1440 and out_h < sh
  会把用户选的 2560x1440 强行拉成 4K，随后 4K+DLAA 在
  victory-image+0x2219650 断点；4K 屏安全上限改为 2560x1440。
· 1440p 屏仍然禁止 1080p 输出/放大档；1080p 屏才回 1920x1080。
· Xbox Series S 输出上限 1440p；4K+DLAA 预检也压到 1440p。
· 首次崩溃后的稳定重试使用 1440p 安全输出，并关闭 DLSS/帧生成/放大链。

本模块不导入 tkinter，启动准备线程可以安全调用。
"""
from __future__ import annotations

import ctypes
import os
import re
import shutil
import time
from pathlib import Path

BREAKPOINT = 0x80000003
BREAKPOINT_SIGNED = -2147483645


def _aspect(width: int, height: int) -> float:
    try:
        if width > 0 and height > 0:
            return float(width) / float(height)
    except Exception:
        pass
    return 16.0 / 9.0


def screen_size() -> tuple[int, int]:
    """返回主显示器像素尺寸；取不到时退回 1920x1080。"""
    try:
        if os.name == "nt":
            u = ctypes.windll.user32
            w = int(u.GetSystemMetrics(0))
            h = int(u.GetSystemMetrics(1))
            if w > 0 and h > 0:
                return w, h
    except Exception:
        pass
    return 1920, 1080


def _parse_res(value) -> tuple[int, int]:
    m = re.search(r"(\d{3,5})\s*[xX*×]\s*(\d{3,5})", str(value or ""))
    if not m:
        return 0, 0
    return int(m.group(1)), int(m.group(2))


def _safe_1440_output(width: int, height: int) -> str:
    """按显示器比例生成 1440p 档；16:9 就是 2560x1440。"""
    sw, sh = (int(width), int(height)) if width and height else screen_size()
    a = _aspect(sw, sh)
    out_h = 1440
    out_w = max(1280, int(round(out_h * a / 2.0) * 2))
    return f"{out_w}x{out_h}"


def safe_fallback_output(width: int = 0, height: int = 0) -> str:
    """给“DLSS 不可用/安全档”选一个不会和显示器比例打架的输出。

    1440p 屏回原生 1440p；4K 屏回 2560x1440，不再回 3840x2160。
    在 4K 屏上把 1440p 强制拉成原生 4K，正好把较轻的 1440p
    输出推进 4K+DLAA 的 victory-image int3 路径。1080p 屏才回
    1920x1080；21:9 按原生比例算 1440p 宽度。
    """
    sw, sh = (int(width), int(height)) if width and height else screen_size()
    a = _aspect(sw, sh)
    if sh >= 2160:
        if a >= 2.3:
            return "3440x1440"
        return _safe_1440_output(sw, sh)
    if abs(a - 16.0 / 9.0) <= 0.03:
        if sh >= 1440:
            return f"{sw}x{sh}"
        return "1920x1080"
    if abs(a - 16.0 / 10.0) <= 0.03:
        if sh >= 1440:
            return f"{sw}x{sh}"
        return "1920x1200"
    if a >= 2.0:
        # 21:9 / 32:9：1440p 带鱼屏保留原生；4K 带鱼屏回 1440p 档。
        if sh >= 1440:
            return f"{sw}x{sh}"
        out_h = 1080
        out_w = max(1280, int(round(out_h * a / 2.0) * 2))
        return f"{out_w}x{out_h}"
    if sh >= 1080:
        return "1920x1080"
    return f"{sw}x{sh}"


def preflight(gcfg: dict, width: int = 0, height: int = 0,
              console: str = "") -> list[dict]:
    """就地修正本次启动画质副本，返回可写入日志的改动列表。"""
    changes: list[dict] = []
    if not isinstance(gcfg, dict):
        return changes
    sw, sh = (int(width), int(height)) if width and height else screen_size()
    scr_a = _aspect(sw, sh)
    out_w, out_h = _parse_res(gcfg.get("output"))
    out_a = _aspect(out_w, out_h) if out_w and out_h else scr_a

    def change(key, new, why):
        old = gcfg.get(key)
        if str(old) == str(new):
            return False
        gcfg[key] = new
        changes.append({"key": key, "old": old, "new": new, "why": why})
        return True

    forced_native = False

    # 1) 输出比例必须跟随显示器。2560x1440 选在 2560x1080 屏上、
    #    1920x1080 选在 21:9 屏上，都是旧构建 UI 池断言的直接触发点。
    if not out_w or not out_h or abs(out_a - scr_a) > 0.03:
        forced_native = change(
            "output", safe_fallback_output(sw, sh),
            f"输出比例 {out_a:.2f}:1 与显示器 {scr_a:.2f}:1 不一致") or forced_native
    else:
        # 1b) 1440p 屏：禁止 1080p 输出/放大档。4K 屏：不再强制原生 4K，
        #     只把 1080p 及以下抬到 1440p；用户选的 2560x1440 原样保留。
        if 1440 <= sh < 2160 and 0 < out_h < sh:
            forced_native = change(
                "output", safe_fallback_output(sw, sh),
                f"输出高度 {out_h} 低于 1440p 屏原生 {sh}；"
                "避免 1080p 放大档断点") or forced_native
        elif sh >= 2160 and 0 < out_h < 1440:
            forced_native = change(
                "output", safe_fallback_output(sw, sh),
                f"4K 屏检测到 {out_w}x{out_h} 低输出；抬到 1440p 安全档，"
                "避免 4K 强制原生+DLAA 断点") or forced_native

    # 1c) Xbox Series S 的输出上限是 1440p。日志里 “console Xbox Series S”
    #     却报 3840x2160 时，引擎会把 swapchain 夹到 1080p，display mode
    #     仍写 4K，DLAA 按 4K 建资源时在 victory-image 里 int3。
    if str(console or "").strip().lower() in (
            "series-s", "series s", "xbox series s", "xss"):
        out_w, out_h = _parse_res(gcfg.get("output"))
        if out_h > 1440:
            forced_native = change(
                "output", safe_fallback_output(sw, sh),
                "Xbox Series S 输出上限 1440p；避免 4K display mode 与 "
                "1080p swapchain 不一致") or forced_native
            change("native_1440p", False,
                   "Series S 不启用 4K 原生输出")

    # 1d) 4K + DLAA 是最新日志的断点组合（mode=dlaa preset=13，
    #     display mode 3840x2160）。DLAA 不做放大，保留 4K 没有收益，
    #     直接把本次启动输出压到 1440p；只有用户明确选 4K 才保留。
    if sh >= 2160 and str(gcfg.get("dlss") or "").strip().lower() == "dlaa":
        out_w, out_h = _parse_res(gcfg.get("output"))
        if out_h > 1440:
            forced_native = change(
                "output", safe_fallback_output(sw, sh),
                "4K+DLAA 预检：压到 2560x1440 安全档，"
                "避开 victory-image+0x2219650") or forced_native

    # 1e) 输出和窗口上限必须同档。现场日志出现 display mode 3840x2160，
    #     但实际 swapchain/window 是 1920x1080：输出被抬到 4K，窗口上限
    #     仍是默认 1920x1080，引擎就拿着半套 4K 参数进 DLAA。
    out_w, out_h = _parse_res(gcfg.get("output"))
    wm_w, wm_h = _parse_res(gcfg.get("window_max"))
    if (out_w and out_h and wm_w and wm_h
            and (wm_w < out_w or wm_h < out_h)):
        change("window_max", f"{out_w}x{out_h}",
               f"窗口上限 {wm_w}x{wm_h} 小于输出 {out_w}x{out_h}；"
               "避免 4K display mode 配 1080p swapchain")

    # 2) native_1440p 只对 16:9 + 真实 1440p 及以上有意义。
    native = bool(gcfg.get("native_1440p"))
    out_w, out_h = _parse_res(gcfg.get("output"))
    if native and (out_h < 1440 or abs(_aspect(out_w, out_h) - 16.0 / 9.0) > 0.03):
        change("native_1440p", False,
               f"native_1440p 与 {gcfg.get('output')} 不匹配")
    if native and sh < 1440:
        change("native_1440p", False,
               f"显示器高度 {sh} 不足 1440p，关闭 native_1440p")

    # 3) 1080P 放大档不能配 1440p/21:9 输出；保留参数只会让引擎半套参数。
    #    1440p 及以上显示器一律关闭，避免再次加载 1080p-to-1440p 的映像缓存。
    if str(gcfg.get("upscale") or "off") == "render1080p":
        out_w, out_h = _parse_res(gcfg.get("output"))
        if out_h > 1080 or sh >= 1440 or (
                out_w and out_h and abs(_aspect(out_w, out_h) - scr_a) > 0.03):
            change("upscale", "off",
                   "render1080p 与当前输出比例/高度不匹配"
                   if sh < 1440 else
                   f"显示器高度 {sh}，关闭 1080p 放大链")
            forced_native = True

    # 被强制回原生输出时，0.67 渲染缩放仍会生成 1080p 内部映像；一并归 1.0。
    if forced_native:
        change("upscale", "off", "原生输出不使用 1080p 放大链")
        change("render_scale", 1.0, "原生输出不再做 0.67 缩放")
    return changes


def apply_safe_profile(gcfg: dict, width: int = 0, height: int = 0,
                       console: str = "") -> list[dict]:
    """首次 0x80000003 后的稳定档：不依赖 DLSS/帧生成，输出跟随屏幕比例。"""
    changes = preflight(gcfg, width, height, console)
    sw, sh = (int(width), int(height)) if width and height else screen_size()
    target = safe_fallback_output(sw, sh)
    for key, value, why in (
            ("output", target, "首次 victory-image 断点后的稳定输出"),
            ("native_1440p", False, "首次 victory-image 断点后关闭 native_1440p"),
            ("upscale", "off", "首次 victory-image 断点后关闭 1080p 放大链"),
            ("dlss", "off", "首次 victory-image 断点后关闭 DLSS"),
            ("framegen", 0, "首次 victory-image 断点后关闭帧生成"),
            ("window_max", target, "窗口上限与稳定输出一致")):
        old = gcfg.get(key)
        if str(old) != str(value):
            gcfg[key] = value
            changes.append({"key": key, "old": old, "new": value, "why": why})
    # 稳定档不再依赖 0.67 缩放后的 1080p 映像；直接用原生输出。
    try:
        gcfg["render_scale"] = 1.0
    except Exception:
        pass
    return changes


def image_modules(game_dir) -> list[Path]:
    """游戏 bin 目录里的 victory-image-.dll，按修改时间从新到旧。"""
    if not str(game_dir or "").strip():
        return []
    root = Path(str(game_dir))
    found: list[Path] = []
    for folder in (root / "bin", root):
        try:
            if not folder.is_dir():
                continue
            found.extend(p for p in folder.glob("victory-image-*.dll") if p.is_file())
        except Exception:
            continue
    uniq = {}
    for p in found:
        try:
            uniq[str(p).lower()] = p
        except Exception:
            pass
    return sorted(uniq.values(), key=lambda p: (p.stat().st_mtime, p.name.lower()),
                  reverse=True)


def stale_image_modules(game_dir, keep: str = "") -> list[Path]:
    """只把“同名 DLL 出现在多个目录”视为旧模块。

    旧实现把 bin 里所有不同哈希名的 victory-image DLL 都当成
    “多份旧模块”，只留一份。现场日志证明 upscaler-dlaa 正常就会同时映射
    6 个不同哈希名的 DLL；它们是不同组件，不是旧版本。删掉其中 5 个会
    直接把移植层弄坏。这里改为按文件名分组，只有同一个文件名在多个
    目录各有一份时才隔离多余副本。
    """
    mods = image_modules(game_dir)
    if len(mods) <= 1:
        return []
    keep_low = str(keep or "").strip().lower()
    groups: dict[str, list[Path]] = {}
    for p in mods:
        groups.setdefault(p.name.lower(), []).append(p)
    stale: list[Path] = []
    for _name, group in groups.items():
        if len(group) <= 1:
            continue
        keep_p = next((p for p in group if p.name.lower() == keep_low), group[0])
        stale.extend(p for p in group if p != keep_p)
    return stale


def quarantine_stale_image_modules(game_dir, backup_root, keep: str = "") -> list[str]:
    """把多余 victory-image DLL 移到启动器数据目录备份，不删除。

    只在 bin 里确实存在多份时动作；保留日志/TOML 指向的那份，否则保留最新。
    """
    stale = stale_image_modules(game_dir, keep)
    if not stale:
        return []
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dest = Path(str(backup_root)) / "repairs" / f"victory_image_{stamp}"
    moved: list[str] = []
    for src in stale:
        try:
            dest.mkdir(parents=True, exist_ok=True)
            target = dest / src.name
            if target.exists():
                target = dest / f"{src.stem}_{stamp}{src.suffix}"
            shutil.move(str(src), str(target))
            moved.append(f"{src.name} -> {target}")
        except Exception:
            continue
    return moved


def image_cache_dirs(cache_root) -> list[Path]:
    """返回 cache\\<layer>\\images 下所有实际含 victory-image DLL 的目录。"""
    if not str(cache_root or "").strip():
        return []
    images = Path(str(cache_root)) / "images"
    if not images.is_dir():
        return []
    found: list[Path] = []
    try:
        children = sorted(images.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    for d in children:
        try:
            if not d.is_dir():
                continue
            if any(d.rglob("victory-image-*.dll")):
                found.append(d)
        except OSError:
            continue
    return found


def quarantine_image_cache(cache_root, backup_root=None, module_path: str = "",
                           stamp: str = "") -> list[str]:
    """把 victory-image 的映像缓存整体移走（移动不删除）。

    现场实际加载路径是
    cache\\nvidia\\images\\upscaler-dlaa\\victory-image-.dll，旧代码只
    处理 1080p-to-1440p-sdr，所以每次重试都重新加载同一批 DLL。
    这里按日志里的真实 module_path 精确选中父目录；没有路径时清掉
    images 下所有含 victory-image DLL 的子目录。返回 源 -> 备份 列表。
    """
    cache = Path(str(cache_root or ""))
    dirs = image_cache_dirs(cache)
    if not dirs:
        return []
    chosen: list[Path] = []
    if str(module_path or "").strip():
        try:
            mp = Path(str(module_path)).resolve()
            for d in dirs:
                try:
                    dr = d.resolve()
                except OSError:
                    continue
                if mp == dr or dr in mp.parents:
                    chosen = [d]
                    break
        except OSError:
            chosen = []
    if not chosen:
        chosen = dirs
    stamp = stamp or time.strftime("%Y%m%d_%H%M%S")
    backup = (Path(str(backup_root)) if str(backup_root or "").strip()
              else cache / f"images_quarantine_{stamp}")
    moved: list[str] = []
    for src in chosen:
        dest = backup / src.name
        if dest.exists():
            dest = backup / f"{src.name}_{stamp}"
        try:
            backup.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            moved.append(f"{src} -> {dest}")
        except Exception:
            continue
    if moved:
        try:
            (backup / "restore.txt").write_text(
                "移动不删除。需要恢复时，把下面每行箭头右边的目录移回左边：\n"
                + "\n".join(moved) + "\n", encoding="utf-8")
        except Exception:
            pass
    return moved


def crash_signature(code, diag: dict) -> tuple:
    """崩溃去重签名；必须带 RVA，否则不同断点会被当成同一个崩溃。"""
    d = diag if isinstance(diag, dict) else {}
    return (
        int(code),
        str(d.get("exit_category") or ""),
        str(d.get("exception_code") or ""),
        str(d.get("crash_module") or ""),
        str(d.get("image_module") or ""),
        str(d.get("image_offset") or d.get("crash_offset") or ""),
    )


def safe_graphics_overrides(gcfg: dict) -> dict:
    """安全档实际需要盖过兼容档默认值的键。"""
    keys = ("output", "window_max", "native_1440p", "dlss", "framegen",
            "render_scale")
    return {k: gcfg[k] for k in keys if k in gcfg}


def classify_crash(diag: dict) -> str:
    """把 victory-image 的已知断点从通用 crash 里分出来。"""
    if not isinstance(diag, dict):
        return ""
    code = str(diag.get("exception_code") or "").upper()
    module = str(diag.get("image_module") or "").lower()
    text = (str(diag.get("excerpt") or "") + "\n" + str(diag.get("tail") or "")).lower()
    if code in ("0X80000003", "-2147483645") and (module or "victory-image" in text):
        return "image_breakpoint"
    if "xmemvirtualalloc" in text or ("6.5" in text and "virtualalloc" in text):
        return "image_xmem"
    if diag.get("image_stale_module"):
        return "image_stale"
    return ""


def advice_for(kind: str) -> str:
    return {
        "image_breakpoint": (
            "崩溃点是 victory-image 自己的 int3，不是缺 DLL；"
            "启动器会按 profile build 指纹对 +0x2237178 做 int3 定点补丁，"
            "补丁成功才自动重试一次；字节不符/构建未登记时拒绝写入，"
            "再回退缓存隔离。仍复现就导出本次 victory_*.log 和诊断包，"
            "按模块+偏移定位，不要继续换分辨率或补 DLL。"),
        "image_xmem": (
            "victory-image 预留 6.5 GB 地址失败：关闭后台占内存的程序，"
            "把页面文件设到系统盘并重启；启动器已降低本次输出/缩放。"),
        "image_stale": (
            "同一个 victory-image DLL 出现在多个目录，旧副本可能被错加载；"
            "启动器会保留日志指向/最新的一份，其余移到数据目录备份。"),
    }.get(kind, "")
