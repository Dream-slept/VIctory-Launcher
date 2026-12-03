# coding: utf8
"""V1.9.41 / V2.1.1 实机 play 日志诊断。

只读日志，不启动游戏、不改配置。目标是把“3 fps、贴图队列打满、
管线一直现编译、DLSS 实际没开、D3D12 设备丢失、退出码异常”从日志里
提取成可解释字段，并给出一套保守安全档；UI 负责让用户确认后再落盘。

的鲁棒性约定：
· 日志可以是 UTF-8/UTF-16/GBK，允许空文件、截断、被占用、权限拒绝；
· 缺日志/读不到不等于“正常”，统一归到 unknown（无法判定）；
· fps > 15 且没有硬错误时，不把结果标题写成“注意”；
· 单条日志解析失败不能拖垮整页诊断。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Iterable, Optional

_MAX_HEAD = 1024 * 1024
_MAX_TAIL = 3 * 1024 * 1024
_MAX_SCAN_DIRS = 4000


def _decode(raw: bytes) -> str:
    """尽量还原日志编码；UTF-16 必须先于“去 NUL”处理。"""
    if not raw:
        return ""
    # BOM 明确的先走标准 codec
    if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        for enc in ("utf-32", "utf-32-le", "utf-32-be"):
            try:
                return raw.decode(enc)
            except Exception:
                continue
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        for enc in ("utf-16", "utf-16-le", "utf-16-be"):
            try:
                return raw.decode(enc)
            except Exception:
                continue
    # 无 BOM 的 UTF-16：ASCII 文本会出现大量 0 字节，按零的奇偶位置猜端序
    if len(raw) >= 4:
        sample = raw[:4096]
        zeros_even = sample[0::2].count(0)
        zeros_odd = sample[1::2].count(0)
        pairs = max(1, len(sample) // 2)
        if zeros_even > pairs * 0.25 and zeros_odd < pairs * 0.05:
            try:
                return raw.decode("utf-16-le")
            except Exception:
                pass
        if zeros_odd > pairs * 0.25 and zeros_even < pairs * 0.05:
            try:
                return raw.decode("utf-16-be")
            except Exception:
                pass
    for enc in ("utf-8-sig", "utf-8", "gbk", "cp936", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    # 最后保底：去掉控制 NUL，至少保留可读 ASCII/中文片段
    return raw.replace(b"\x00", b"").decode("utf-8", errors="replace")


def read_log_info(path: Path | str, max_bytes: int = 4 * 1024 * 1024) -> dict:
    """读取日志并返回 text/error/编码/是否截断，不抛异常。"""
    p = Path(path)
    out: dict[str, Any] = {"path": str(p), "text": "", "error": "",
                           "exists": False, "size": 0, "truncated": False,
                           "encoding": ""}
    try:
        st = p.stat()
        out["exists"] = True
        out["size"] = int(st.st_size)
    except FileNotFoundError:
        out["error"] = "日志文件不存在"
        return out
    except PermissionError:
        out["error"] = "没有权限读取日志（可能被游戏/杀软占用）"
        return out
    except Exception as exc:
        out["error"] = f"读取日志属性失败：{type(exc).__name__}: {exc}"
        return out
    if out["size"] <= 0:
        out["error"] = "日志文件为空（游戏可能还没开始写）"
        return out
    try:
        with p.open("rb") as f:
            if out["size"] <= max_bytes:
                raw = f.read()
            else:
                out["truncated"] = True
                head = f.read(min(_MAX_HEAD, max_bytes))
                f.seek(max(0, out["size"] - min(_MAX_TAIL, max_bytes - len(head))))
                raw = head + b"\n" + f.read()
    except PermissionError:
        out["error"] = "没有权限读取日志（可能被游戏/杀软占用）"
        return out
    except OSError as exc:
        out["error"] = f"读取日志失败：{exc}"
        return out
    except Exception as exc:
        out["error"] = f"读取日志失败：{type(exc).__name__}: {exc}"
        return out
    if not raw:
        out["error"] = "日志文件为空（游戏可能还没开始写）"
        return out
    text = _decode(raw)
    if not text.strip():
        out["error"] = "日志内容无法解码（可能是二进制/损坏文件）"
        return out
    if "\ufffd" in text and text.count("\ufffd") > max(8, len(text) // 20):
        out["error"] = "日志编码损坏，只能读取到部分内容"
    out["text"] = text
    if raw.startswith(b"\xef\xbb\xbf"):
        out["encoding"] = "utf-8-sig"
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        out["encoding"] = "utf-16"
    return out


def _read_text(path: Path | str, max_bytes: int = 4 * 1024 * 1024) -> str:
    return str(read_log_info(path, max_bytes=max_bytes).get("text") or "")


def _first(patterns: Iterable[str], text: str, flags: int = 0) -> Optional[re.Match]:
    for pat in patterns:
        m = re.search(pat, text, flags)
        if m:
            return m
    return None


def _last(patterns: Iterable[str], text: str, flags: int = 0) -> Optional[re.Match]:
    found = None
    for pat in patterns:
        for m in re.finditer(pat, text, flags):
            found = m
    return found


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).replace(",", "").strip())
    except Exception:
        return default


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(str(value).replace(",", "").strip()))
    except Exception:
        return default


def find_logs(search_dirs: Iterable[str | Path], limit: int = 3) -> list[Path]:
    """在目录里递归最多 3 层找 play/victory/launcher 日志，按 mtime 倒序。

    不递归整个磁盘：每个根最多访问 _MAX_SCAN_DIRS 个目录，跳过 .git、
    node_modules、System Volume Information 这类明显无关目录。
    """
    found: list[Path] = []
    seen: set[str] = set()
    skip = {".git", "node_modules", "__pycache__", "system volume information",
            "$recycle.bin", "windows", "program files", "program files (x86)"}
    for raw in search_dirs or []:
        try:
            root = Path(str(raw))
        except Exception:
            continue
        if not root or str(root) in seen:
            continue
        seen.add(str(root))
        try:
            if not root.exists() or not root.is_dir():
                continue
        except Exception:
            continue
        visited = 0
        for cur, dirs, files in os.walk(root, topdown=True, onerror=lambda e: None):
            visited += 1
            if visited > _MAX_SCAN_DIRS:
                break
            rel_parts = Path(cur).relative_to(root).parts if Path(cur) != root else ()
            depth = len(rel_parts)
            dirs[:] = [d for d in dirs
                       if d.lower() not in skip and not d.startswith(".")]
            if depth >= 3:
                dirs[:] = []
            for name in files:
                low = name.lower()
                if not low.endswith((".log", ".txt")):
                    continue
                # .txt 里只有 play/crash 才可能是日志；victory_file_list_final2.txt、
                # victory-settings.txt 这类文件列表/配置不能参与诊断。
                if low.endswith(".txt") and not any(
                        k in low for k in ("play", "crash")):
                    continue
                # victory-settings.txt 是启动器/引擎配置，不是 play 日志；
                # 把它当“最近日志”只会得到“无法判定”，反而误导用户。
                if "settings" in low or "config" in low:
                    continue
                # 修改器/热键的 victorymenu-.log 也不是 play 日志。
                if "victorymenu" in low or "trainer" in low:
                    continue
                # victory_build_.log 是打包/构建日志，不是游戏运行日志。
                if "build" in low:
                    continue
                if not any(k in low for k in ("play", "victory", "launcher", "crash")):
                    continue
                p = Path(cur) / name
                try:
                    if p.is_file():
                        found.append(p)
                except Exception:
                    continue
    # 去重 + 按 mtime 倒序；损坏文件也能进候选，由 parse_log 给原因。
    uniq: dict[str, Path] = {}
    for p in found:
        try:
            key = str(p.resolve())
        except Exception:
            key = str(p)
        uniq.setdefault(key, p)
    def _mt(p: Path) -> float:
        try:
            return float(p.stat().st_mtime)
        except Exception:
            return 0.0
    def _rank(p: Path) -> tuple[int, float]:
        name = p.name.lower()
        # play/victory 日志优先；launcher/crash 只作为没有 play 日志时的保底。
        primary = 0 if ("play" in name or "victory" in name) else 1
        return primary, -_mt(p)
    return sorted(uniq.values(), key=_rank)[:max(1, int(limit))]


def find_latest_log(search_dirs: Iterable[str | Path]) -> Optional[Path]:
    """兼容旧调用：返回最近一份日志。"""
    logs = find_logs(search_dirs, limit=1)
    return logs[0] if logs else None


def _header_fields(text: str) -> dict:
    out: dict[str, Any] = {}
    m = _first((r"adapter=(.*?)\s+own_memory_mb=(\d+)",), text)
    if m:
        out["adapter"] = m.group(1).strip()
        out["vram_mb"] = _int(m.group(2))
    if "adapter" not in out:
        m = _first((r"adapter=([^\s]+)",), text)
        if m:
            out["adapter"] = m.group(1).strip()
    for key, pat in (
        ("resolution", r"VICTORY_MENU_RES=(\d+)"),
        ("native_1440p", r"VICTORY_NATIVE_1440P=([01])"),
        # 同一个键在 args 里可能先出现一次、最终 env 又一次；以最后一次为准。
        ("menu_dlss", r"VICTORY_MENU_DLSS=([A-Za-z0-9_-]+)"),
        ("thin", r"VICTORY_THIN=([01])"),
        ("thin_threads", r"VICTORY_THIN_THREADS=(\d+)"),
        ("texture_budget_env", r"VICTORY_TEXTURE_BUDGET_MB=(\d+)"),
        ("texture_room_env", r"VICTORY_TEXTURE_ROOM_PERCENT=(\d+)"),
        ("menu_file", r"VICTORY_MENU_FILE=([^\s]+)"),
        ("streamline_dir", r"VICTORY_STREAMLINE_DIR=([^\s]+)"),
        ("windows_build", r"(?:Windows|Win10|Win11)[^\n]{0,40}?(?:build\s*)?(\d{5})"),
    ):
        m = _last((pat,), text)
        if m:
            val = m.group(1)
            if key in ("native_1440p", "thin", "thin_threads", "resolution",
                       "texture_budget_env", "texture_room_env", "windows_build"):
                out[key] = _int(val)
            else:
                out[key] = val.strip()
    if not out.get("streamline_dir"):
        m = _first((r"Streamline:[^\n]*?folder=([^\s]+)",), text, re.I)
        if m:
            out["streamline_dir"] = m.group(1).strip()
    m = _first((r"VICTORY_MENU_PLAY=([^\s]+)",), text)
    if m:
        out["layer"] = "nvidia" if "\\bin\\nvidia\\" in m.group(1).lower() \
            or "/bin/nvidia/" in m.group(1).lower() else ""
    out["dlss_active"] = not bool(re.search(
        r"DLSS and frame generation stay off|DLSS.{0,40}(disabled|unavailable)|"
        r"no sl\.interposer\.dll", text, re.I))
    if str(out.get("menu_dlss") or "").lower() in ("off", "0", "none"):
        out["dlss_active"] = False
    out["dlss_requested"] = bool(
        re.search(r"VICTORY_DLSS=([1-9]\d*)", text)
        or re.search(r"--dlss\s+(dlaa|quality|balanced|performance|ultraperformance)",
                     text, re.I))
    return out


def _exception_text(text: str) -> str:
    m = _first((
        r"exception code[^0-9A-Fa-f]{0,12}(0x[0-9A-Fa-f]{8})",
        r"exception_code[\"'\s:=]+(0x[0-9A-Fa-f]{8})",
        r"(?:EXCEPTION_|STATUS_)[A-Z0-9_]+",
    ), text, re.I)
    return m.group(0).strip() if m else ""


def _crash_module(text: str) -> str:
    m = _first((
        r"Faulting module name:\s*([^\s,]+)",
        r"faulting module[^:]*:\s*([^\s,]+)",
        r"crash(?:ed)? in\s+([^\s,]+\.dll)",
        r"module[=:]\s*([^\s,]+\.(?:dll|exe))",
    ), text, re.I)
    return m.group(1).strip() if m else ""


def parse_log(path: Path | str, max_bytes: int = 4 * 1024 * 1024) -> dict:
    """把一份 play 日志转成稳定字段；缺项保留 None/0，不抛异常。"""
    p = Path(path)
    read = read_log_info(p, max_bytes=max_bytes)
    text = str(read.get("text") or "")
    info: dict[str, Any] = {
        "path": str(p),
        "exists": bool(read.get("exists")),
        "error": str(read.get("error") or ""),
        "read_error": str(read.get("error") or ""),
        "has_text": bool(text),
        "encoding": str(read.get("encoding") or ""),
        "size": int(read.get("size") or 0),
        "truncated": bool(read.get("truncated")),
    }
    if not text:
        info["incomplete"] = True
        return info
    info.update(_header_fields(text))

    m = _last((r"(\d+(?:\.\d+)?)\s*fps,\s*(\d+(?:\.\d+)?)\s*ms/frame",), text)
    if m:
        info["fps"] = _num(m.group(1))
        info["ms_per_frame"] = _num(m.group(2))

    m = _last((r"frame times:\s*(\d+)\s*frames,\s*median\s+(\d+(?:\.\d+)?)\s*ms",), text)
    if m:
        info["frame_median_ms"] = _num(m.group(2))

    # texture queue 的多行块。只取最后一块。
    blocks = list(re.finditer(
        r"the texture queue's room:[ \t]*"
        r"(\d+)[ \t]*MB in use[ \t]*-[ \t]*(\d+)[ \t]*MB free in texture blocks[ \t]*"
        r"\+[ \t]*(\d+)[ \t]*MB kept for card copies(?: of title buffers)?[ \t]*"
        r"\+[ \t]*(\d+)[ \t]*MB kept for render targets[ \t]*"
        r"=[ \t]*(\d+)[ \t]*MB against a line of[ \t]*(\d+)[ \t]*MB[ \t]*"
        r"\((\d+(?:\.\d+)?)[ \t]*%[ \t]*of a budget of[ \t]*(\d+)[ \t]*MB\)[ \t]*:[ \t]*([^\n]*)",
        text, re.I))
    if blocks:
        b = blocks[-1]
        info.update({
            "texture_used_mb": _int(b.group(1)),
            "texture_free_mb": _int(b.group(2)),
            "texture_card_copies_mb": _int(b.group(3)),
            "texture_render_targets_mb": _int(b.group(4)),
            "texture_total_mb": _int(b.group(5)),
            "texture_line_mb": _int(b.group(6)),
            "texture_percent": _num(b.group(7)),
            "texture_budget_mb": _int(b.group(8)),
            "no_room": "no room" in (b.group(9) or "").lower(),
        })
    if not info.get("texture_budget_mb") and info.get("texture_budget_env"):
        info["texture_budget_mb"] = info["texture_budget_env"]

    m = _last((r"textures picked by index:\s*(\d+)\s*uploaded so far\s*"
               r"\((\d+(?:\.\d+)?)\s*MB\),\s*(\d+)\s*waiting",), text)
    if m:
        info["textures_uploaded"] = _int(m.group(1))
        info["textures_uploaded_mb"] = _num(m.group(2))
        info["textures_waiting"] = _int(m.group(3))

    m = _last((r"pipelines known from earlier runs\s+pipelines=(\d+)\s+shaders=(\d+)",), text)
    if m:
        info["pipelines_known"] = _int(m.group(1))
        info["shaders_known"] = _int(m.group(2))

    m = _last((r"(\d+)\s+draws without a host pipeline|"
               r"dropped\s+(\d+)\s+without a host pipeline",), text)
    if m:
        info["pipeline_dropped"] = _int(m.group(1) or m.group(2))
    m = _last((r"without a host pipeline\s*\((\d+)\s+being made\)",), text)
    if m:
        info["pipeline_making"] = _int(m.group(1))

    # 加载阶段设备丢失（0x887A0005）不是普通低帧：显存/纹理预算把
    # D3D12 设备顶掉时，游戏会在 loading 动画里直接闪退。旧诊断只看 fps，
    # 会把这种日志误判成绿色 60 fps。
    m = _last((
        r"the card has\s*(\d+)\s*MB in use of a budget of\s*(\d+)\s*MB",
    ), text)
    if m:
        info["vram_used_mb"] = _int(m.group(1))
        info["vram_budget_mb"] = _int(m.group(2))
        info["vram_over_budget"] = info["vram_used_mb"] > info["vram_budget_mb"]
    m = _last((
        r"(\d+)\s+buffers turned down so far",
    ), text)
    if m:
        info["buffers_refused"] = _int(m.group(1))
    info["device_removed"] = bool(re.search(
        r"0x887A0005|GetDeviceRemovedReason|the host device went|device removed",
        text, re.I))
    if info["device_removed"]:
        info["crash_stage"] = "loading" if re.search(
            r"loading|preload|streaming|movie", text, re.I) else "runtime"

    # 移植层拒绝 1440p/DLSS：game_scarlett_master.exe 被改过（典型是 FPS
    # 补丁/非零售构建）。这不是缺 DLL，也不是加载动画崩溃；补运行库不会
    # 让校验通过，必须按游戏提示改走 1080p class + DLSS off。
    info["exe_not_retail"] = bool(re.search(
        r"unchanged retail executable|not the unchanged retail|"
        r"another build, or changed in place|for example by an FPS patch",
        text, re.I))
    if info["exe_not_retail"]:
        info["crash_stage"] = "exe_integrity"

    info["exception_code"] = _exception_text(text)
    info["crash_module"] = _crash_module(text)
    m = _last((r"(?:exit(?:ed)?\s*code|exit_code|process exited with code)"
               r"\D{0,12}(-?\d+)",), text, re.I)
    if m:
        info["exit_code"] = _int(m.group(1))
    info["d3d12_error"] = bool(re.search(
        r"D3D12|DXGI_ERROR|CreateDevice|device removed|0x887A", text, re.I))
    info["out_of_memory"] = bool(re.search(
        r"out of memory|E_OUTOFMEMORY|0x8007000E|"
        r"not enough memory|内存不足|显存不足", text, re.I))
    info["pagefile_issue"] = bool(re.search(
        r"pagefile|page file|虚拟内存|commit limit|commit charge", text, re.I))
    m = _last((r"driver(?: version)?[=:\s]+([0-9]{3}\.[0-9.]+)",), text, re.I)
    if m:
        info["driver_version"] = m.group(1)
    info["missing_dll"] = bool(re.search(
        r"DLL load failed|cannot find .*\.dll|找不到.*\.dll|"
        r"procedure entry point|0xc0000135", text, re.I))
    info["access_denied"] = bool(re.search(
        r"Access is denied|拒绝访问|0x80070005|permission denied", text, re.I))
    info["path_too_long"] = bool(re.search(
        r"path too long|filename too long|路径过长|0x800700CE", text, re.I))
    info["disk_full"] = bool(re.search(
        r"disk full|not enough space|磁盘空间不足|0x80070070", text, re.I))
    info["anticheat_block"] = bool(re.search(
        r"anti[- ]?cheat|BattlEye|Easy Anti-Cheat|EAC|反作弊", text, re.I))
    info["fsr_error"] = bool(re.search(
        r"FSR3?.{0,60}(failed|error|not supported|unavailable)|"
        r"frame generation.{0,40}(failed|error)|"
        r"line of submissions did not start", text, re.I))
    info["shader_compile"] = bool(re.search(
        r"shader.{0,40}(compil|created)|pipeline.{0,30}compil", text, re.I))
    info["fatal_error"] = bool(re.search(
        r"fatal error|unhandled exception|application crashed|crash dump|"
        r"0xC0000409|0xC0000005", text, re.I))

    m = _last((r"threads of the title waited[^\n]*?(\d+(?:\.\d+)?)\s*ms at presents",), text)
    if m:
        info["present_wait_ms"] = _num(m.group(1))

    m = _last((r"the card[^.\n]{0,40}?(\d+(?:\.\d+)?)\s*%\s*busy",), text, re.I)
    if m:
        info["gpu_busy_percent"] = _num(m.group(1))

    m = _last((r"list calls translated by threads of ours per frame \(VICTORY_THIN\):\s*"
               r"([\d,]+)\s*in\s*(\d+(?:\.\d+)?)\s*ms",), text)
    if m:
        info["thin_calls"] = _int(m.group(1))
        info["thin_ms"] = _num(m.group(2))

    adapter = str(info.get("adapter") or "").lower()
    if "nvidia" in adapter or "geforce" in adapter or "rtx" in adapter:
        info["vendor"] = "NVIDIA"
    elif "amd" in adapter or "radeon" in adapter:
        info["vendor"] = "AMD"
    elif "intel" in adapter or "arc" in adapter:
        info["vendor"] = "Intel"
    else:
        info["vendor"] = ""
    info["layer"] = str(info.get("layer") or "")
    if not info.get("layer") and "nvidia" in str(info.get("path") or "").lower():
        info["layer"] = "nvidia"
    # 有内容但既没有 fps 也没有任何硬错误：只能算“不完整”，不能算正常。
    if not info.get("fps") and not any(info.get(k) for k in (
            "device_removed", "vram_over_budget", "exe_not_retail",
            "out_of_memory", "missing_dll", "access_denied", "disk_full",
            "d3d12_error", "fatal_error", "fsr_error")):
        info["incomplete"] = True
    return info


def _severity(info: dict) -> str:
    info = info or {}
    if not info.get("exists"):
        return "unknown"
    if info.get("read_error") and not info.get("has_text"):
        return "unknown"
    if info.get("device_removed") or info.get("vram_over_budget") \
            or info.get("exe_not_retail") or info.get("out_of_memory"):
        return "critical"
    if info.get("access_denied") or info.get("path_too_long") \
            or info.get("disk_full") or info.get("missing_dll") \
            or info.get("anticheat_block") or info.get("fsr_error") \
            or info.get("fatal_error"):
        return "error"
    fps = _num(info.get("fps"))
    if info.get("no_room") and _num(info.get("texture_percent")) >= 92:
        return "critical"
    if fps and fps < 15:
        return "warn"
    if info.get("pipeline_dropped", 0) >= 500 or info.get("textures_waiting", 0) >= 10000:
        # 15 fps 以上仍然标“可优化”，但不由 summary_text 写成“注意”。
        return "warn" if not fps else "ok"
    if info.get("incomplete"):
        return "unknown"
    return "ok"


def _safe_budget_for_vram(vram_mb: int) -> tuple[int, int, str]:
    """按实际适配器显存给纹理预算/占用线/主机档，避免 4GB 卡套 8GB 预算。"""
    vram = max(0, int(vram_mb or 0))
    if vram >= 8000:
        return 8192, 82, "series-x"
    if vram >= 6000:
        return 6144, 75, "series-x"
    if vram >= 4500:
        return 4096, 70, "series-s"
    if vram >= 3000:
        return 3072, 60, "series-s"
    return 2048, 55, "series-s"


def diagnose(info: dict, hw: Optional[dict] = None, layer_id: str = "") -> dict:
    """生成可读原因和安全档；不修改任何配置。"""
    info = dict(info or {})
    reasons: list[str] = []
    evidence: list[str] = []
    hints: list[str] = []
    fps = _num(info.get("fps"))
    vram_mb = _int(info.get("vram_mb"))
    layer = str(layer_id or info.get("layer") or "").lower()
    vendor = str(info.get("vendor") or "").upper()

    if not info.get("exists"):
        reasons.append("没有找到 play 日志：无法判断上次实际帧数/显存/管线状态")
        hints.append("先带日志启动一次游戏，再回到本页点“重新读取日志”。")
    elif info.get("read_error"):
        reasons.append(str(info.get("read_error")))
        hints.append("关闭占用日志的编辑器/杀软后重试；仍失败就看日志目录权限。")

    crash_like = bool(info.get("device_removed") or info.get("vram_over_budget")
                      or info.get("buffers_refused"))
    if fps:
        if crash_like:
            reasons.append(
                f"崩溃前平均 {fps:g} fps（{_num(info.get('ms_per_frame')):g} ms/帧）："
                "这是设备丢失前的累计值，不代表稳定可玩")
        elif fps < 15:
            reasons.append(f"上次运行 {fps:g} fps（{_num(info.get('ms_per_frame')):g} ms/帧），"
                           "低于 15 fps 的可玩底线")
        else:
            reasons.append(f"上次运行 {fps:g} fps（{_num(info.get('ms_per_frame')):g} ms/帧）")
    if info.get("device_removed"):
        reasons.append(
            "GPU 设备被驱动移除（0x887A0005）：加载阶段 D3D12 设备丢失，"
            "不是普通低帧；常见原因是显存/纹理预算超限或 TDR")
        hints.append("先降到 1080p / Series S 安全档，再逐步加回纹理与插帧。")
    if info.get("vram_over_budget"):
        reasons.append(
            f"显存超预算：已用 {_int(info.get('vram_used_mb'))} MB / 驱动预算 "
            f"{_int(info.get('vram_budget_mb'))} MB；纹理队列已经打满")
    if info.get("buffers_refused"):
        reasons.append(f"加载阶段已有 {_int(info.get('buffers_refused'))} 个显存 buffer 被拒绝")
    if info.get("no_room"):
        reasons.append(
            f"纹理队列打满：已用 {_int(info.get('texture_used_mb'))} MB，"
            f"占用线 {_int(info.get('texture_percent'))}% / 预算 "
            f"{_int(info.get('texture_budget_mb'))} MB，日志明确 no room")
    if info.get("textures_waiting"):
        reasons.append(f"纹理等待 {_int(info.get('textures_waiting'))} 个")
    if info.get("pipeline_dropped") or info.get("pipeline_making"):
        reasons.append(
            f"管线未就绪：每帧丢弃 {_int(info.get('pipeline_dropped'))} 个 draw，"
            f"{_int(info.get('pipeline_making'))} 个正在编译")
    if info.get("pipelines_known") == 0:
        reasons.append("启动时管线缓存 pipelines=0，首次运行/缓存未命中")
    if str(info.get("menu_dlss") or "").lower() in ("off", "0", "none") and (
            info.get("dlss_requested") or (layer == "nvidia" and vendor == "AMD")):
        reasons.append("命令行请求了 DLSS，但最终 MENU_DLSS=off，实际没有超分")
        hints.append("检查 F1 MENU_DLSS、sl.interposer.dll 与驱动；缺组件先在画质页下载。")
    if info.get("fsr_error"):
        reasons.append("日志里 FSR3/帧生成初始化失败；这版可能报 line of submissions did not start")
        hints.append("先关 FSR3 帧生成，改用 DLSS 或外部 LSFG；不要同时开两套帧生成。")
    if vendor and layer and vendor.lower() != layer:
        reasons.append(f"分支/显卡不匹配：{layer} 分支跑在 {vendor} 卡上")
    if info.get("exe_not_retail"):
        reasons.append(
            "移植层拒绝 1440p/DLSS：game_scarlett_master.exe 不是未修改的 "
            "1.0.2.1 零售版（被 FPS 补丁/其他构建改过）；补 DLL 不会让校验通过，"
            "按游戏要求改走 Series S / 1080p class + DLSS off，或恢复原版 exe")
        evidence.append("exe integrity: not the unchanged retail 1.0.2.1 executable")
    if _int(info.get("thin")) == 1 and _num(info.get("thin_ms")) >= 200:
        reasons.append(
            f"THIN=1，单帧 list thin {_num(info.get('thin_ms')):g} ms（全线程累计）")
    if info.get("out_of_memory"):
        reasons.append("日志出现 out of memory / E_OUTOFMEMORY：显存或提交内存不足")
        hints.append("降低纹理预算/渲染缩放，检查虚拟内存与后台占用。")
    if info.get("missing_dll"):
        reasons.append("日志出现 DLL 缺失/入口点错误：组件不完整或被杀软隔离")
        hints.append("重新下载对应组件，并把启动器目录加入杀软白名单。")
    if info.get("access_denied"):
        reasons.append("日志出现拒绝访问：游戏/启动器没有目标目录权限")
        hints.append("不要放在 Program Files/系统盘根目录；用普通用户目录重试。")
    if info.get("path_too_long"):
        reasons.append("日志出现路径过长：中文/深层目录导致文件打不开")
        hints.append("把游戏移到较短路径（例如 D:\\GTA6），不要用超长中文目录。")
    if info.get("disk_full"):
        reasons.append("日志出现磁盘空间不足：缓存/着色器/存档写不进去")
        hints.append("清理游戏所在盘，至少留 10 GB。")
    if info.get("anticheat_block"):
        reasons.append("日志出现反作弊拦截：注入/覆盖文件被拒绝")
        hints.append("关闭外部插帧/覆盖层，恢复原版文件后再试。")
    if info.get("exception_code") or info.get("crash_module"):
        reasons.append(
            "崩溃信息：" + " ".join(x for x in (
                f"exception={info.get('exception_code')}" if info.get("exception_code") else "",
                f"module={info.get('crash_module')}" if info.get("crash_module") else "") if x))
    if info.get("exit_code") not in (None, 0):
        reasons.append(f"游戏进程退出码 {info.get('exit_code')}（非 0）")

    # 日志里的实际适配器与配置体检的显卡不一致：游戏没有选中独显，
    # 继续按 4060 的 8GB 预算启动会反复设备丢失。
    hw = dict(hw or {})
    actual_adapter = str(info.get("adapter") or "").strip()
    hw_gpu = str(hw.get("gpu") or "").strip()
    best = hw.get("gpu_best") if isinstance(hw.get("gpu_best"), dict) else {}
    hw_gpu = hw_gpu or str((best or {}).get("name") or "").strip()
    if actual_adapter and hw_gpu:
        a, b = actual_adapter.lower(), hw_gpu.lower()
        if a not in b and b not in a:
            reasons.append(
                f"实际运行显卡是 {actual_adapter}（{vram_mb} MB），"
                f"不是配置体检的 {hw_gpu}：游戏没有选中独显，"
                "启动器将在下次启动显式指定 VICTORY_ADAPTER")

    if info.get("texture_budget_mb"):
        evidence.append(
            f"texture={_int(info.get('texture_total_mb'))}/line="
            f"{_int(info.get('texture_line_mb'))}MB budget={_int(info.get('texture_budget_mb'))}MB")
    if info.get("vram_over_budget"):
        evidence.append(
            f"vram={_int(info.get('vram_used_mb'))}/budget={_int(info.get('vram_budget_mb'))}MB")
    if info.get("adapter"):
        evidence.append(f"adapter={info.get('adapter')} vram={vram_mb}MB")
    if info.get("streamline_dir"):
        evidence.append(f"streamline={info.get('streamline_dir')}")
    if info.get("read_error"):
        evidence.append(f"read_error={info.get('read_error')}")

    severity = _severity(info)
    if severity == "ok" and reasons:
        # 有“可优化”项但 fps>=15：不升成“注意”，只在正文列出。
        severity = "ok"
    label = {"critical": "严重", "error": "错误", "warn": "注意",
             "ok": "正常", "unknown": "无法判定"}.get(severity, "无法判定")
    if severity == "warn" and fps and fps >= 15:
        label = "可优化"

    safe_plan = None
    if severity in ("critical", "error") or info.get("no_room"):
        budget, room, safe_console = _safe_budget_for_vram(vram_mb)
        if vendor != "NVIDIA":
            safe_console = "series-s"
        safe_plan = {
            "console": safe_console,
            "output": "1920x1080",
            "texture_room": room,
            "texture_budget_mb": budget,
            # 安全档用 67%：高于 Series S 的 62.5% 下限，不会触发 FidelityFX
            # 50% 除零；实际低于 62.5% 的配置由 graphics_env 再夹一次。
            "render_scale": 0.67,
            "native_1440p": False,
            "dlss": "performance" if vendor == "NVIDIA" else "off",
            "fsr": "off",
            "framegen": 0,
            # 安全档优先保帧率：NVIDIA 分支保留精简 list（THIN=1）。
            # 旧版这里写 0，等于把 list 提交线程关掉，4GB 卡更容易掉帧。
            "thin": 1,
            "low_memory": bool((not vram_mb) or vram_mb < 8000),
        }
    return {
        "severity": severity,
        "severity_label": label,
        "fps": fps if fps else None,
        "reasons": reasons,
        "evidence": evidence,
        "hints": hints,
        "safe_plan": safe_plan,
        "path": str(info.get("path") or ""),
    }


def summary_text(result: dict) -> str:
    sev = str((result or {}).get("severity_label") or
              {"critical": "严重", "error": "错误", "warn": "注意",
               "ok": "正常", "unknown": "无法判定"}.get(
                  str((result or {}).get("severity") or ""), "无法判定"))
    lines = [f"上次运行诊断：{sev}"] + [
        f"· {x}" for x in ((result or {}).get("reasons") or [])]
    if result.get("hints"):
        lines.append("下一步：")
        lines.extend(f"· {x}" for x in result.get("hints") or [])
    if result.get("safe_plan"):
        sp = result["safe_plan"]
        lines.append(
            f"建议安全档：{sp.get('console')} + {sp.get('output')} + "
            f"纹理 {sp.get('texture_room')}% + 预算 {sp.get('texture_budget_mb')}MB + "
            f"缩放 {int(float(sp.get('render_scale', 0.67)) * 100)}% + "
            f"THIN={int(sp.get('thin', 1))}")
    return "\n".join(lines)
