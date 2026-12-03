# coding: utf8
"""V1.9.18 硬件自动档。

目标不是“猜一个最高倍率”，而是把显卡代际、显存、内存和可用插帧组件
组合成一套可解释、可回退的启动参数：

· NVIDIA RTX 20/30：官方没有 DLSS Frame Generation；有 FSR3 组件时用内置
  FSR3 2×，否则保持原生。LSFG 不参与自动档，也不做保底。
· NVIDIA RTX 40：官方 DLSS-G 2×，按具体型号确认是否具备 DLSS-G。
· NVIDIA RTX 50：官方多帧生成，但倍率按具体型号/显存/移动版分档：
  5090/5080 取 6×，5070 Ti/5070 取 5×，16GB 的 5060 Ti 取 4×，
  8GB 5060 Ti/5060 取 3×，5050 取 2×；移动版按功耗/散热留余量。
· NVIDIA DLSS 建议不是固定 quality：按具体型号、显存、输出分辨率和
  是否移动版选 quality/balanced/performance，避免低端卡被强塞质量档。
· AMD / Intel：自动档不启用 LSFG；没有可用的内置帧生成时保持原生。
  LSFG 只作为用户在外部插帧里主动勾选的选项，不自动保底。

这里只产生配置，不启动游戏；UI 负责把结果落到 config.json。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Iterable

import hardware_identity

_GPU_GB = re.compile(r"(\d+(?:\.\d+)?)\s*GB", re.I)
_RTX_SERIES = re.compile(r"RTX\s?(20|30|40|50)\d{2}", re.I)
_GTX_SERIES = re.compile(r"GTX\s?(10|16)\d{2}", re.I)
_RX_SERIES = re.compile(r"RX\s?(5|6|7|9)\d{3}", re.I)
_MODEL = re.compile(r"((?:RTX|GTX|RX)\s?\d{3,4}(?:\s?(?:Ti|SUPER|XT|XTX|GRE))?)", re.I)
_CPU_CORES = re.compile(r"(\d+)\s*核", re.I)
_CPU_THREADS = re.compile(r"(\d+)\s*线程", re.I)

# 50 系按具体 SKU 给桌面/移动两列倍率；顺序不能乱：5070 Ti 必须排在 5070
# 前面，5060 Ti 必须排在 5060 前面。5060 Ti 的 8GB 版本在下面单独修正。
_FG_50_TIERS = (
    ("5090", 6, 6),
    ("5080", 6, 6),
    ("5070TI", 5, 4),
    ("5070", 5, 4),
    ("5060TI", 4, 3),
    ("5060", 3, 3),
    ("5050", 2, 2),
)

# DLSS 分数只用于“建议档”，不是把显卡重新分三六九等：分数越高，
# 越有资格在 1440p 用质量档；低分卡优先保基帧，避免插帧放大卡顿。
_NVIDIA_DLSS_SCORE_RULES = (
    ("5090", 100), ("5080", 94), ("5070TI", 86), ("5070", 80),
    ("5060TI", 60), ("5060", 52), ("5050", 36),
    ("4090", 92), ("4080", 86), ("4070TI", 78), ("4070", 72),
    ("4060TI", 58), ("4060", 46),
    ("3090", 84), ("3080TI", 82), ("3080", 76), ("3070TI", 68),
    ("3070", 64), ("3060TI", 56), ("3060", 52), ("3050", 32),
    ("2080TI", 72), ("2080SUPER", 66), ("2080", 62),
    ("2070SUPER", 58), ("2070", 52), ("2060SUPER", 46), ("2060", 40),
)
_DLSS_LABELS = {
    "quality": "质量",
    "balanced": "平衡",
    "performance": "性能",
}
_DLSS_ORDER = ("quality", "balanced", "performance")


def _dlss_resolution(output: str, hw: dict) -> str:
    """把输出/显示器高度稳定下来成 4K、1440p、1080p 三档。"""
    out = _text(output).lower().replace(" ", "")
    if out == "3840x2160":
        return "4K"
    if out == "2560x1440":
        return "1440p"
    if out in ("1920x1080", "1664x936", "1280x720"):
        return "1080p"
    try:
        height = int(hw.get("display_height") or 0)
    except Exception:
        height = 0
    if height >= 2160:
        return "4K"
    if height >= 1440:
        return "1440p"
    return "1080p"


def _dlss_step(mode: str, steps: int = 1) -> str:
    """把 DLSS 档位向性能侧移动 N 档，最低停性能档（1.4.3 不认 ultra）。"""
    try:
        i = _DLSS_ORDER.index(str(mode or "balanced").lower())
    except ValueError:
        i = 1
    i = max(0, min(len(_DLSS_ORDER) - 1, i + max(0, int(steps))))
    return _DLSS_ORDER[i]


def nvidia_dlss_profile(hw: dict, *, fg_profile: dict | None = None,
                        output: str = "", console: str = "series-s") -> dict:
    """按型号、显存、输出分辨率和移动版给 DLSS 建议档。

    旧版对每张 N 卡都写 DLSS=quality；5050/8GB 在 1080p 也照抄质量档，
    结果基帧不够，5×/6× 插帧反而更容易卡。这里用型号分数先分档，再按
    4K、8GB、移动版逐项降档，保证“建议”是可解释的配置结果。
    """
    hw = dict(hw or {})
    vendor = _text(hw.get("vendor")).upper()
    if vendor != "NVIDIA":
        return {}
    gpu = _text(hw.get("gpu") or hw.get("name") or hw.get("model") or "")
    model = _model_number(gpu) or _model_number(_text(hw.get("model_number")))
    compact = re.sub(r"\s+", "", model.upper())
    try:
        vram = float(hw.get("vram_gb") or 0)
    except Exception:
        vram = 0.0
    laptop = bool(hw.get("laptop"))
    score = 0
    for token, value in _NVIDIA_DLSS_SCORE_RULES:
        if token in compact:
            score = value
            break
    if score and "5060TI" in compact and vram >= 12:
        score += 6          # 16GB 版比 8GB 版多一档显存余量
    if not score:
        tier = _text(hw.get("tier")) or _tier(gpu, vendor)
        score = {"high": 80, "mid": 60, "entry": 40}.get(tier, 50)
    resolution = _dlss_resolution(output, hw)
    mode = "quality" if score >= 70 else ("balanced" if score >= 50 else "performance")
    reasons: list[str] = []
    if resolution == "4K" and score < 90:
        stepped = _dlss_step(mode, 1)
        if stepped != mode:
            mode = stepped
            reasons.append("4K 输出降一档")
    if vram and vram < 8 and mode != "performance":
        mode = "performance"
        reasons.append("显存不足 8GB")
    elif vram and vram <= 8 and mode == "quality":
        mode = "balanced"
        reasons.append("8GB 显存封顶平衡档")
    if laptop and score < 90:
        stepped = _dlss_step(mode, 1)
        if stepped != mode:
            mode = stepped
            reasons.append("移动版降一档")
    label = _DLSS_LABELS.get(mode, mode)
    vram_txt = f"{vram:g}GB" if vram else "显存未知"
    reason_txt = "；".join(reasons) if reasons else "按算力/显存匹配"
    return {
        "mode": mode,
        "label": label,
        "score": score,
        "resolution": resolution,
        "laptop": laptop,
        "model": model,
        "note": (f"{model or 'RTX'}（{vram_txt}/{resolution}"
                 f"{' 移动版' if laptop else ''}）：DLSS {label}，{reason_txt}。"),
    }



def _model_number(name: str) -> str:
    m = _MODEL.search(_text(name))
    return re.sub(r"\s+", " ", m.group(1).upper()).strip() if m else ""


def _tier(name: str, vendor: str = "") -> str:
    """按具体型号给档位，不再只看显存。"""
    n = _text(name).upper()
    if vendor == "NVIDIA" or "RTX" in n or "GTX" in n:
        if re.search(r"(4090|4080|5090|5080|3090|3080\s?TI|3080)", n):
            return "high"
        if re.search(r"(4070|5070|3070|2080|3060\s?TI)", n):
            return "mid"
        if re.search(r"(4060|5060|3060|2070|2060|3050|1650|1660)", n):
            return "entry"
        m = re.search(r"RTX\s?(20|30|40|50)(\d{2})", n)
        if m:
            gen, num = int(m.group(1)), int(m.group(2))
            if gen >= 40:
                return "high" if num >= 70 else "mid"
            return "high" if num >= 80 else ("mid" if num >= 60 else "entry")
    if vendor == "AMD" or "RX" in n:
        if re.search(r"(9070|7900|7800|6950|6900)", n):
            return "high"
        if re.search(r"(9060|7700|7600|6800|6700|6600)", n):
            return "mid"
        if re.search(r"(6500|6400|5500|5300)", n):
            return "entry"
    if vendor == "Intel":
        return "mid" if re.search(r"ARC\s?[AB]\d", n) else "entry"
    return "unknown"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _gb(value: Any) -> float:
    m = _GPU_GB.search(_text(value))
    try:
        return float(m.group(1)) if m else 0.0
    except Exception:
        return 0.0


def _row(rows: Iterable[Any], *needles: str, exclude: tuple[str, ...] = ()) -> list:
    exact = _row_exact(rows, *needles)
    if exact:
        return exact
    for row in rows or []:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        name = _text(row[0]).lower()
        if exclude and any(x.lower() in name for x in exclude):
            continue
        if any(n.lower() in name for n in needles):
            return list(row)
    return []


def _row_exact(rows: Iterable[Any], *needles: str) -> list:
    """优先找名称完全相等的行，避免“CPU 指令集”抢在“CPU”前面。"""
    want = {n.strip().lower() for n in needles}
    for row in rows or []:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        if _text(row[0]).strip().lower() in want:
            return list(row)
    return []


def parse_hw_rows(rows: Iterable[Any], gpu_best: dict | None = None,
                  display: dict | None = None) -> dict:
    """把 hwcheck.check() 的 rows 转成稳定字段；缺项保留 0/空。

    优先用 hwcheck 的四路探测结果 gpu_best，不再只取第一条
    “显卡”文本行；display 用来记录桌面分辨率/刷新率，参与推荐分档。
    """
    cpu_row = _row(rows, "CPU", "处理器", exclude=("指令集", "架构", "核心"))
    gpu_row = _row(rows, "显卡", "GPU", exclude=("虚拟显示",))
    ram_row = _row(rows, "内存", "RAM")
    os_row = _row(rows, "系统", "OS")

    cpu = _text(cpu_row[1]) if cpu_row else ""
    gpu_raw = _text(gpu_row[1]) if gpu_row else ""
    gpu_note = _text(gpu_row[3]) if len(gpu_row) > 3 else ""
    ram = _gb(ram_row[1]) if ram_row else 0.0
    vram = _gb(gpu_note) or _gb(gpu_raw)
    system = _text(os_row[1]) if os_row else ""

    best = gpu_best if isinstance(gpu_best, dict) else {}
    if best.get("name"):
        gpu_raw = _text(best.get("name"))
        if best.get("vram_gb"):
            vram = float(best.get("vram_gb") or 0)
    # 先归一厂商/商标/频率，再识别型号与家族。
    cpu = hardware_identity.normalize_cpu(cpu)
    gpu_raw = hardware_identity.normalize_gpu(gpu_raw)
    vendor = _text(best.get("vendor")).upper() if best else ""
    low = (gpu_raw + " " + gpu_note).lower()
    if not vendor:
        vendor = hardware_identity.gpu_vendor(gpu_raw)
    if not vendor:
        if any(k in low for k in ("nvidia", "geforce", "rtx", "gtx", "quadro")):
            vendor = "NVIDIA"
        elif any(k in low for k in ("amd", "radeon", "rx ")):
            vendor = "AMD"
        elif any(k in low for k in ("intel", "arc")):
            vendor = "Intel"

    series = 0
    tier = _tier(gpu_raw, vendor)
    model_number = _model_number(gpu_raw)
    if vendor == "NVIDIA":
        m = _RTX_SERIES.search(gpu_raw)
        if m:
            series = int(m.group(1))
        else:
            m = _GTX_SERIES.search(gpu_raw)
            if m:
                series = int(m.group(1))
                tier = "GTX" if tier == "unknown" else tier
        if series in (20, 30, 40, 50) and tier == "unknown":
            tier = f"RTX {series}"
    elif vendor == "AMD":
        m = _RX_SERIES.search(gpu_raw)
        if m:
            series = int(m.group(1)) * 1000
    elif vendor == "Intel":
        tier = tier if tier != "unknown" else "Arc"

    laptop = "laptop" in low or "移动版" in low
    disp = display if isinstance(display, dict) else {}
    return {
        "cpu": cpu,
        "cpu_cores": int(_CPU_CORES.search(cpu).group(1)) if _CPU_CORES.search(cpu) else 0,
        "cpu_threads": int(_CPU_THREADS.search(cpu).group(1)) if _CPU_THREADS.search(cpu) else 0,
        "cpu_family": hardware_identity.cpu_family(cpu),
        "cpu_known": hardware_identity.cpu_known(cpu),
        "gpu": gpu_raw,
        "gpu_note": gpu_note,
        "gpu_family": hardware_identity.gpu_family(gpu_raw),
        "gpu_kind": hardware_identity.gpu_kind(gpu_raw),
        "gpu_known": hardware_identity.gpu_known(gpu_raw),
        "vendor": vendor,
        "model_number": model_number,
        "series": series,
        "tier": tier,
        "vram_gb": round(vram, 1),
        "ram_gb": round(ram, 1),
        "system": system,
        "laptop": laptop,
        "display_width": int(disp.get("width") or 0),
        "display_height": int(disp.get("height") or 0),
        "display_refresh": int(disp.get("refresh") or 0),
    }


def find_lsfg(explicit: str = "", roots: Iterable[str | Path] | None = None) -> str:
    """返回 LosslessScaling.exe；只做存在性检查，不启动它。"""
    candidates: list[Path] = []
    if explicit:
        p = Path(str(explicit))
        candidates += [p / "LosslessScaling.exe", p]
    for base in (roots or []):
        try:
            b = Path(str(base))
            candidates += [b / "LosslessScaling.exe",
                           b / "Lossless Scaling 3.2.2" / "LosslessScaling.exe"]
        except Exception:
            continue
    for p in candidates:
        try:
            if p.is_file() and p.name.lower() == "losslessscaling.exe":
                return str(p)
        except Exception:
            continue
    # 常见安装位置；不递归扫整盘，避免点按钮时卡住 UI。
    known = [
        Path(r"E:\启动器\Lossless Scaling 3.2.2\LosslessScaling.exe"),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Lossless Scaling" / "LosslessScaling.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Lossless Scaling" / "LosslessScaling.exe",
    ]
    for p in known:
        try:
            if p.is_file():
                return str(p)
        except Exception:
            continue
    return ""


def _effective_ram_gb(hw: dict) -> int:
    """16GB 机器常被 WMI 读成 15.8GiB；15.5~16.5 统一按 16GB 处理。

    这样 16GB 不再误开省内存；8GB / 12GB 仍按实际档位降级。
    """
    try:
        raw = float(hw.get("ram_gb") or 0)
    except Exception:
        return 0
    if 15.5 <= raw < 16.5:
        return 16
    return max(0, int(round(raw)))


def _pick_output(hw: dict, *, display: dict | None = None,
                 max_height: int = 0, profile: str = "auto") -> str:
    """按显示器比例从引擎白名单里挑输出，不把 1440p 塞进 1080p 屏。

    只使用 victory_launcher.GRAPHICS_OUTPUTS 里真实存在的档位；没有比例
    匹配的档位时退回 1920×1080（16:9 letterbox），由全屏逻辑补黑边。
    """
    disp = display if isinstance(display, dict) else {
        "width": int(hw.get("display_width") or 0),
        "height": int(hw.get("display_height") or 0),
    }
    try:
        dw = int(disp.get("width") or 0)
        dh = int(disp.get("height") or 0)
    except Exception:
        dw = dh = 0
    if dw <= 0 or dh <= 0:
        dw, dh = 1920, 1080
    candidates = [(1280, 720), (1664, 936), (1920, 1080),
                  (2560, 1080), (2560, 1440), (3440, 1440), (3840, 2160)]
    if profile == "performance":
        max_height = 720
    if not max_height:
        vram = float(hw.get("vram_gb") or 0)
        laptop = bool(hw.get("laptop"))
        tier = _text(hw.get("tier")) or _tier(hw.get("gpu") or "", "")
        if dh >= 2160 and vram >= 16 and not laptop and tier == "high":
            max_height = 2160
        elif dh >= 1440 and vram >= 10 and not laptop and tier in ("high", "mid"):
            max_height = 1440
        else:
            max_height = 1080
    target = dw / dh
    ok = []
    for w, h in candidates:
        if w > dw or h > dh or h > max_height:
            continue
        if abs((w / h) / target - 1.0) <= 0.02:
            ok.append((w, h))
    if ok:
        # 同比例取面积最大的，避免 1080p 屏被 1280×720 抢走。
        w, h = max(ok, key=lambda x: x[0] * x[1])
        return f"{w}x{h}"
    # 没有同比例档：16:9 letterbox，仍不得超过屏幕/上限。
    if dh < 720 or dw < 1280:
        return "1280x720"
    return "1920x1080"


def _base_graphics(hw: dict) -> dict:
    vram = float(hw.get("vram_gb") or 0)
    ram = float(hw.get("ram_gb") or 0)
    vendor = str(hw.get("vendor") or "").upper()
    high = vram >= 10 and not hw.get("laptop")
    medium = vram >= 8
    return {
        "output": "2560x1440" if high else "1920x1080",
        "window_max": "none",
        "fps": 60,
        "render_scale": 0.70 if high else (0.65 if medium else 0.55),
        "ray_tracing": False,
        "constant_ambient": True,
        "texture_fix": True,
        "texture_verify": True,
        # 皮肤修复会下发 VICTORY_THIN=0；NVIDIA 分支必须保留精简 list
        # （THIN=1），否则自动档自己就把 list 提交线程关掉，帧率反而更低。
        "skin_fix": vendor != "NVIDIA",
        "port_constants": False,
        "port_cbv": False,
        "join_parts": True,
        "pipeline_book": True,
        "native_1440p": False,
        "dlssg_sm86": False,
        "dlss": "off",
        "framegen": 0,
    }


def rtx_supports_dlss(hw: dict) -> bool:
    """RTX 40/50 系硬件原生支持 DLSS 超分/帧生成。

    这里判断的是“显卡是否该走 DLSS 路线”，不是“本机 DLL 是否已经齐”。
    组件缺失由 UI 弹“检测到缺少画质组件”并补装，不能在自动档里静默改成
    DLSS=off，否则 40/50 系用户会看到一张没有 DLSS 的推荐配置。
    """
    hw = dict(hw or {})
    if _text(hw.get("vendor")).upper() != "NVIDIA":
        return False
    try:
        series = int(hw.get("series") or 0)
    except Exception:
        series = 0
    if series not in (40, 50):
        m = _RTX_SERIES.search(_text(hw.get("gpu") or ""))
        if m:
            series = int(m.group(1))
    return series in (40, 50)


def nvidia_fg_profile(hw: dict) -> dict | None:
    """按 NVIDIA 具体型号给出官方帧生成档位。

    旧版只按“50 系=4×、40 系=2×”一刀切；同代 5050 与 5090 的余量
    完全不同。这里按具体 SKU 查表：5090/5080=6×、5070 Ti/5070=5×，
    低阶 50 系按显存细分；移动版用单独一列，返回 None 表示不是 40/50 系。
    """
    hw = dict(hw or {})
    vendor = _text(hw.get("vendor")).upper()
    if vendor != "NVIDIA":
        return None
    try:
        series = int(hw.get("series") or 0)
    except Exception:
        series = 0
    gpu = _text(hw.get("gpu") or hw.get("name") or hw.get("model") or "")
    if series not in (40, 50):
        m = _RTX_SERIES.search(gpu)
        if m:
            series = int(m.group(1))
    if series not in (40, 50):
        return None
    model = _model_number(gpu) or _model_number(_text(hw.get("model_number")))
    compact = re.sub(r"\s+", "", model.upper())
    try:
        vram = float(hw.get("vram_gb") or 0)
    except Exception:
        vram = 0.0
    laptop = bool(hw.get("laptop"))
    tier = _text(hw.get("tier")) or _tier(gpu, vendor)

    if series == 40:
        # 40 系官方 DLSS-G 上限就是 2×；列出型号只是为了把“是否有
        # DLSS-G”落到具体芯片，避免把 4050 移动版之类误当 50 系。
        label = re.sub(r"\bTI\b", "Ti", model) or "RTX 40 系"
        return {
            "series": 40,
            "model": model,
            "label": label,
            "laptop": laptop,
            "mode": "dlss",
            "multiplier": 2,
            "note": f"{label}{' 移动版' if laptop else ''}：DLSS-G 2×"
                    "（40 系官方上限 2×，按型号确认后启用）。",
        }

    # 50 系：按具体 SKU 查表；5060 Ti 再用显存修正 8GB/16GB 两个版本。
    label = re.sub(r"\bTI\b", "Ti", model) or "RTX 50 系"
    multiplier = 0
    for token, desktop, mobile in _FG_50_TIERS:
        if token in compact:
            multiplier = mobile if laptop else desktop
            if token == "5060TI" and vram < 12:
                multiplier = 3       # 8GB 版和 5060 同档，别按 16GB 版算
            break
    if not multiplier:
        # 没有具体型号时按档位保底，仍不回到“50 系一律 4×/5×/6×”。
        fallback = 4 if tier == "high" else (3 if tier == "mid" else 2)
        multiplier = max(2, fallback - (1 if laptop and fallback > 2 else 0))
    note = (f"{label}{' 移动版' if laptop else ''}"
            f"（{vram:.0f}GB）：MFG {multiplier}×；按具体型号/显存/移动版分档。")
    return {
        "series": 50,
        "model": model,
        "label": label,
        "laptop": laptop,
        "mode": "mfg",
        "multiplier": multiplier,
        "note": note,
    }


def build_plan(hw: dict, *, lsfg_exe: str = "", display_refresh: int = 60,
               dlss_available: bool | None = None,
               fsr_available: bool | None = None,
               last_log: dict | None = None,
               display: dict | None = None,
               series_x_package: bool = False,
               profile: str = "auto") -> dict:
    """按硬件生成一套保守、可解释的配置。

    dlss_available / fsr_available 是硬条件：UI 传真实探测值；旧调用方
    不传时按显卡厂商推定（仅兼容测试/离线），不会凭空开启超分。
    series_x_package=True 表示识别到 GTA6 Xbox 包：主机档按 Series X，
    避免 8GB 笔记本被误套 Series S 预算，和实际启动参数保持一致。
    """
    hw = dict(hw or {})
    vendor = _text(hw.get("vendor")).upper()
    series = int(hw.get("series") or 0)
    vram = float(hw.get("vram_gb") or 0)
    ram = float(hw.get("ram_gb") or 0)
    laptop = bool(hw.get("laptop"))
    tier = _text(hw.get("tier")) or _tier(hw.get("gpu") or "", vendor)
    cpu_cores = int(hw.get("cpu_cores") or 0)
    disp = display if isinstance(display, dict) else {
        "width": int(hw.get("display_width") or 0),
        "height": int(hw.get("display_height") or 0),
        "refresh": int(hw.get("display_refresh") or 0),
    }
    if dlss_available is None:
        dlss_available = vendor == "NVIDIA"
    if fsr_available is None:
        # 20/30 的旧调用方默认按“有 FSR3”处理；40/50 走官方 DLSS-G，
        # 不把 FSR 当成已生效。UI 仍必须传入真实探测值。
        fsr_available = (vendor == "AMD"
                         or (vendor == "NVIDIA" and series in (20, 30)))
    # 40/50 系即使 DLL 还没装，也应按硬件推荐 DLSS；缺组件交给 UI 弹窗，
    # 不能把“本机缺文件”误判成“这张卡不该用 DLSS”。
    dlss_hw_supported = rtx_supports_dlss(hw)
    dlss_plan = bool(dlss_available or (vendor == "NVIDIA" and dlss_hw_supported))
    fg_profile = nvidia_fg_profile(hw)
    upscale = bool(dlss_plan or fsr_available)
    lsfg_exe = str(lsfg_exe or find_lsfg())
    ram_eff = _effective_ram_gb(hw)
    display_refresh = int(disp.get("refresh") or display_refresh or 0)
    base = _base_graphics(hw)
    base["output"] = _pick_output(hw, display=disp)
    notes: list[str] = []
    if disp.get("width") and disp.get("height"):
        notes.append(
            f"显示器 {int(disp['width'])}×{int(disp['height'])}"
            f"（{int(disp['width']) / max(1, int(disp['height'])):.2f}:1），"
            f"输出按同比例白名单选 {base['output']}。")

    # 控制台与纹理预算：只有“具体型号够档 + 显存够 + 确实有超分”才给
    # Series X / 1440p；12 GB 无超分（3fps 日志）一律 Series S + 1080p。
    # GTA6 Xbox 包本身按 Series X 打包，不能再给 series-s 预算。
    high_ok = bool(vram >= 12 and tier == "high" and upscale and not laptop)
    console = ("series-x" if (high_ok or _safe_console_for_vram(vram, series_x_package)
                             == "series-x") else "series-s")
    if series_x_package:
        if console == "series-x":
            notes.append("检测到 GTA6 Xbox 包：主机档按 Series X，不再套 Series S 预算。")
        else:
            notes.append("检测到 GTA6 Xbox 包，但显存不足 6GB：按 Series S 预算启动，"
                         "避免加载阶段显存超限导致 D3D12 设备丢失。")
    room = 80 if upscale else (82 if vram >= 9 else (86 if vram >= 8 else 80))
    if vram >= 12 and upscale:
        room = 80
    if vram and vram < 8:
        room = 70
    if vram and vram < 4.5:
        room = 60
    if ram_eff and ram_eff < 16:
        room = min(room, 80)
    if 16 <= ram_eff < 24:
        room = min(room, 80)
    low_memory = bool(vram < 8 or (ram_eff and ram_eff < 16))
    dlss_profile: dict = {}
    if vendor == "NVIDIA" and dlss_plan:
        dlss_profile = nvidia_dlss_profile(
            hw, fg_profile=fg_profile, output=str(base.get("output") or ""),
            console=console)
    base["dlss"] = (str(dlss_profile.get("mode") or "off")
                    if (vendor == "NVIDIA" and dlss_plan) else "off")
    if dlss_profile:
        note = str(dlss_profile.get("note") or "").strip()
        if note:
            notes.append(note)
    texture_budget_mb = 0
    if not upscale and vram >= 9:
        texture_budget_mb = 8192
    if upscale and vram and vram < 8:
        texture_budget_mb = _safe_texture_budget(vram)
        notes.append(
            f"显存仅 {vram:g} GB：显式收紧纹理预算到 {texture_budget_mb} MB、"
            f"占用线 {room}%，避免加载阶段超过 D3D12 预算被驱动移除。")
    if not upscale and vram:
        base["output"] = _pick_output(hw, display=disp, max_height=1080)
        base["native_1440p"] = False
        base["render_scale"] = 0.67
        if not texture_budget_mb:
            texture_budget_mb = _safe_texture_budget(vram)
        room = _safe_texture_room(vram)
        notes.append(
            f"没有可用的 DLSS/FSR 超分：按 1080p + 纹理 {room}% + "
            f"{texture_budget_mb} MB 预算，避免显存超限出现 no room。")

    # 默认：内部 FSR3 优先；LSFG 不参与自动档，也不在失败时保底。
    # 用户要 LSFG 必须在“外部插帧”里自己选；这里只保留它的安装位置，
    # 方便手选时立即找到 LosslessScaling.exe。
    external = {
        "mode": "off",
        "multiplier": 2,
        "borderless": True,
        "auto_hotkey": False,
        "lossless_dir": str(Path(lsfg_exe).parent) if lsfg_exe else "",
        "fallback": "off",
    }
    fg_mode = "off"
    fsr3_fg = False
    rtx_compat = False
    fg_priority = "native"

    if vendor == "NVIDIA":
        if fg_profile:
            # 按具体型号/显存/移动版给倍率；5090/5080=6×、
            # 5070 Ti/5070=5×、5060 Ti 16GB=4×、8GB/5060=3×、5050=2×。
            base["framegen"] = int(fg_profile["multiplier"])
            fg_mode = str(fg_profile["mode"])
            fg_priority = "mfg" if int(fg_profile.get("series") or 0) >= 50 else "dlss"
            notes.append(str(fg_profile["note"]))
        elif series in (20, 30):
            # 20/30 没有官方 DLSS-G：有 FSR3 组件时才走内置 FSR3 2×。
            # LSFG 只允许用户手动选，自动档不接、失败也不回退。
            if fsr_available:
                base["framegen"] = 2
                fg_mode = "fsr3"
                fsr3_fg = True
                rtx_compat = True
                base["fps"] = 60
                fg_priority = "fsr3"
                notes.append(
                    f"RTX {series} 系没有官方 DLSS-G：使用内置 FSR3 2×；"
                    "LSFG 不参与自动兜底，需要时请在“外部插帧”里手动选择。")
            else:
                base["framegen"] = 0
                fg_mode = "off"
                fsr3_fg = False
                fg_priority = "native"
                notes.append(
                    f"RTX {series} 系没有官方 DLSS-G，且未检测到可用 FSR3 组件："
                    "自动档保持原生，不自动启用 LSFG；需要 LSFG 请手动选择。")
        else:
            if fsr_available:
                base["framegen"] = 2
                fg_mode = "fsr3"
                fsr3_fg = True
                fg_priority = "fsr3"
                notes.append("未识别到 RTX 20/30/40/50：使用内置 FSR3 2×；"
                             "LSFG 不参与自动兜底，需要时请手动选择。")
            else:
                base["framegen"] = 0
                fg_mode = "off"
                fsr3_fg = False
                fg_priority = "native"
                notes.append("未识别到 RTX 20/30/40/50，且没有可用 FSR3："
                             "自动档保持原生，不自动启用 LSFG。")
    elif vendor == "AMD":
        # FSR3 帧生成在这个移植里明确要求 DLSS 超分；AMD 没有 DLSS，
        # 自动档不能硬开 FSR3，也不能替用户自动接 LSFG。
        base["framegen"] = 0
        fg_mode = "off"
        fsr3_fg = False
        fg_priority = "native"
        notes.append("AMD：FSR3 帧生成需要 DLSS 超分，A 卡无法满足；"
                     "自动档保持原生，不自动启用 LSFG。需要外部插帧请手动选择。")
    elif vendor == "Intel":
        base["framegen"] = 0
        fg_mode = "off"
        fsr3_fg = False
        fg_priority = "native"
        notes.append("Intel Arc：FSR3 需要 DLSS 超分，Arc 无法满足；"
                     "自动档保持原生，不自动启用 LSFG。需要外部插帧请手动选择。")
    else:
        fg_priority = "native"
        notes.append("没有读到独立显卡型号：仅设置安全画质，插帧保持关闭。")

    # 外部插帧不能再叠加内部 MFG/FSR，避免两套 present 链互相抢。
    if external["mode"] != "off":
        base["framegen"] = 0
        fsr3_fg = False
        fg_mode = "off"

    # 兼容档在 NVIDIA 20/30 上启用；但必须先有 DLSS，否则 original
    # 1440p 只是原生硬跑（3fps 日志的实际原因），自动档直接降为通用链。
    if not (vendor == "NVIDIA" and series in (20, 30) and dlss_available):
        rtx_compat = False
    if not dlss_available and not dlss_hw_supported:
        base["dlss"] = "off"

    base["native_1440p"] = bool(console == "series-x" and rtx_compat and dlss_available)
    if not rtx_compat:
        base["native_1440p"] = False
    tune = {
        "low_memory": low_memory,
        "texture_room": room,
        "texture_budget_mb": texture_budget_mb,
        "warmup": True,
        "preload": bool(rtx_compat is False),
        "fsr3_fg": fsr3_fg,
        "fg_mode": fg_mode,
    }
    if low_memory:
        if ram_eff and ram_eff < 16:
            notes.append("物理内存 <16GB：自动开启 RTX 调优“省内存模式”"
                         "（VICTORY_BO_LOW_MEMORY=1）。")
        elif vram and vram < 8:
            notes.append("显存 <8GB：自动开启 RTX 调优“省内存模式”"
                         "（VICTORY_BO_LOW_MEMORY=1）。")
    if external["mode"] != "off":
        tune["preload"] = True
        tune["fsr3_fg"] = False
    if dlss_hw_supported and not dlss_available:
        notes.append(f"RTX 40/50 系硬件支持 DLSS：自动档按 "
                     f"DLSS={base.get('dlss') or 'off'} 推荐；"
                     "本机组件不完整，会弹“检测到缺少画质组件”提示补装，"
                     "不会静默改成 DLSS=off。")
    if not dlss_available and not dlss_hw_supported:
        # 内置帧生成全部依赖 DLSS 超分；没有 DLSS 不能只留一个“帧生成开关”。
        base["framegen"] = 0
        fg_mode = "off"
        fsr3_fg = False
        tune["fsr3_fg"] = False
        tune["fg_mode"] = "off"
    if not fsr_available and vendor != "NVIDIA":
        notes.append("没有检测到可用的 FSR 超分组件：不把 fsr 当作已生效。")

    confidence = "high" if hw.get("model_number") and vram else (
        "medium" if vendor and vram else "low")

    # 上一次实机日志已经判 critical（3fps / no room）时，安全档直接覆盖；
    # 但这是“自动识别”页生成的结果，仍要用户点“应用”才落盘。
    log_sev = str((last_log or {}).get("severity") or "").lower()
    log_safe = (last_log or {}).get("safe_plan") if isinstance(last_log, dict) else None
    if log_sev == "critical":
        console = _safe_console_for_vram(vram, series_x_package)
        base["output"] = _pick_output(hw, display=disp, max_height=1080)
        base["native_1440p"] = False
        if series_x_package and console == "series-x":
            # GTA6 Xbox 包在 8GB 级显卡上不能套 Series S 预算；critical 只降
            # 分辨率/纹理/缩放，控制台仍按包要求的 Series X。
            notes.append("上次运行日志判为 critical：GTA6 Xbox 包仍保留 Series X，"
                         "只降分辨率、纹理和缩放。")
        elif series_x_package:
            notes.append("上次运行日志判为 critical：GTA6 Xbox 包在 4GB 级显存上"
                         "退回 Series S 预算，优先保证加载阶段不设备丢失。")
        # 严重日志说明基帧已经不够，但 4060 这类 40/50 系不能因此把 DLSS
        # 直接判死：关闭 DLSS 只会让基帧更低。保留性能档先把基帧拉起来，
        # 帧生成仍然关闭，避免在 7 fps 的基帧上继续放大延迟。
        if vendor == "NVIDIA" and (dlss_available or dlss_profile):
            base["dlss"] = "performance"
            notes.append("上次运行日志判为 critical：DLSS 保留性能档、"
                         "先关帧生成，优先把基帧拉到 ≥15 fps；"
                         "原因见“上次运行诊断”。")
        else:
            base["dlss"] = "off"
            notes.append("上次运行日志判为 critical：自动档改用 1080p 安全档；"
                         "原因见“上次运行诊断”。")
        base["framegen"] = 0
        base["render_scale"] = 0.67
        room = _safe_texture_room(vram)
        texture_budget_mb = _safe_texture_budget(vram)
        if vram and vram < 8:
            notes.append(
                f"上次运行日志判为 critical，且显存仅 {vram:g} GB："
                f"纹理预算收紧到 {texture_budget_mb} MB、占用线 {room}%。")
        rtx_compat = False
        fg_mode = "off"
        fsr3_fg = False
        fg_priority = "native"
        external["mode"] = "off"
        external["auto_hotkey"] = False
        tune.update({"texture_room": room, "texture_budget_mb": texture_budget_mb,
                     "fsr3_fg": False, "fg_mode": "off", "preload": True})

    if str(profile or "auto").lower() == "performance":
        # 一键性能模式：720p 上限、30% 渲染、帧率不限制、全低、优化全开、能插帧就插。
        # 按现场要求把渲染缩放从 62.5% 降到 30%（Series S 已允许 30%），
        # fps=0 表示不限帧，不再套用“刷新率/插帧倍率”的基帧计算。
        base["output"] = _pick_output(hw, display=disp, max_height=720,
                                      profile="performance")
        base.update({
            "window_max": "none",
            "render_scale": 0.30,
            "fps": 0,
            "ray_tracing": False,
            "constant_ambient": True,
            "texture_fix": True,
            "texture_verify": True,
            "join_parts": True,
            "pipeline_book": True,
            "native_1440p": False,
            "dlss": "ultraperformance" if (vendor == "NVIDIA" and dlss_plan) else "off",
        })
        console = "series-s"
        low_memory = True
        room = 60
        texture_budget_mb = _safe_texture_budget(vram)
        tune.update({
            "low_memory": True, "texture_room": 60,
            "texture_budget_mb": texture_budget_mb,
            "warmup": True, "preload": True,
            "fsr3_fg": bool(fsr3_fg), "fg_mode": fg_mode,
        })
        if not upscale:
            base["framegen"] = 0
            fg_mode = "off"
            tune["fsr3_fg"] = False
            tune["fg_mode"] = "off"
        notes.append("性能模式：720p 上限 / 30% 渲染 / 帧率不限制 / 全低 / 优化全开 / "
                     "预载+预热开启 / 自动插帧。")

    # 基帧按刷新率与插帧倍率算：99Hz + 2× → 49fps，不再固定 60 把屏刷爆。
    # 性能模式已明确设为 fps=0（不限制），不参与这段计算。
    if str(profile or "auto").lower() != "performance":
        try:
            mult = int(base.get("framegen") or 0) or (2 if external.get("mode") != "off" else 1)
            if display_refresh > 0:
                if mult > 1:
                    base["fps"] = max(30, min(60, display_refresh // mult))
                elif tier == "high" and display_refresh >= 120:
                    base["fps"] = 90
                else:
                    base["fps"] = max(30, min(60, display_refresh))
                notes.append(
                    f"{display_refresh}Hz 屏 + {mult}× → 基帧 {int(base['fps'])}fps。")
        except Exception:
            pass

    # 外部 LSFG 不需要 THIN=1；保持 THIN=0 修皮肤/头发，画面优先。
    plan = {
        "graphics": base,
        "rtx_tune": tune,
        "external_fg": external,
        "console": console,
        "rtx_compat": rtx_compat,
        "fsr": "quality" if (fsr_available and log_sev != "critical") else "off",
        "framegen": int(base.get("framegen") or 0),
        "fg_mode": fg_mode,
        "nvidia_fg": dict(fg_profile or {}),
        "dlss_profile": dict(dlss_profile or {}),
        "fg_priority": fg_priority,
        "hardware": hw,
        "lsfg_exe": lsfg_exe,
        "dlss_hw_supported": dlss_hw_supported,
        "dlss_missing": bool(dlss_hw_supported and not dlss_available),
        "notes": notes,
        "explain": list(notes),
        "detection_confidence": confidence,
        "gpu_probe": hw.get("gpu_probe") or {},
        "target": {
            "native_min": 15,
            "after_fg_min": 30,
            "preferred_native": 60 if external["mode"] != "off" else 0,
        },
    }
    return plan


def _safe_texture_budget(vram_gb: float, default: int = 8192) -> int:
    """按物理显存给纹理预算；4GB 卡不能套 8192MB。"""
    try:
        vram = float(vram_gb or 0)
    except Exception:
        vram = 0.0
    if vram >= 8.0:
        return 8192
    if vram >= 6.0:
        return 6144
    if vram >= 5.5:
        return 5120
    if vram >= 3.0:
        return 3072
    if vram > 0:
        return 2048
    return int(default)


def _safe_texture_room(vram_gb: float) -> int:
    try:
        vram = float(vram_gb or 0)
    except Exception:
        vram = 0.0
    if vram >= 8.0:
        return 82
    if vram >= 6.0:
        return 75
    if vram >= 4.5:
        return 70
    return 60


def _safe_console_for_vram(vram_gb: float, series_x_package: bool) -> str:
    """GTA6 Xbox 包默认 Series X；4GB 级显存必须退回 Series S 预算。"""
    try:
        vram = float(vram_gb or 0)
    except Exception:
        vram = 0.0
    return "series-x" if (series_x_package and (not vram or vram >= 6.0)) else "series-s"


def summary_text(plan: dict) -> str:
    hw = plan.get("hardware") or {}
    name = hw.get("gpu") or "未识别显卡"
    vram = hw.get("vram_gb") or 0
    ram = hw.get("ram_gb") or 0
    cpu = hw.get("cpu") or "未识别 CPU"
    ext = plan.get("external_fg") or {}
    if ext.get("mode") == "lsfg":
        fg = f"LSFG {ext.get('multiplier', 2)}×（外部）"
    elif plan.get("framegen"):
        fg = f"内置 {plan.get('framegen')}×（{plan.get('fg_mode')}）"
    else:
        fg = "关闭"
    prio = plan.get("fg_priority") or ""
    prio_txt = {
        "fsr3>lsfg": "插帧优先级：FSR3；LSFG 不自动兜底，需手动选择",
        "fsr3": "插帧优先级：FSR3；LSFG 不自动兜底，需手动选择",
        "dlss": "插帧优先级：官方 DLSS Frame Generation",
        "mfg": "插帧优先级：官方多帧生成",
        "lsfg": "插帧优先级：LSFG（FSR3 在此硬件不可行）",
    }.get(prio)
    extra = f"\n{prio_txt}。" if prio_txt else ""
    return (f"{name} · {vram:g} GB 显存 / {ram:g} GB 内存 · {cpu}\n"
            f"建议：Series {plan.get('console','series-s').replace('series-', '').upper()}，"
            f"DLSS={((plan.get('graphics') or {}).get('dlss') or 'off')}，插帧={fg}。"
            + extra + "\n"
            f"目标：世界原生 ≥15 fps，插帧后 ≥30 fps；未达标先降分辨率/纹理占比。\n"
            + "；".join(plan.get("notes") or []))


def plan_for_rows(rows: Iterable[Any], *, lsfg_exe: str = "",
                  display_refresh: int = 60, gpu_best: dict | None = None,
                  display: dict | None = None,
                  dlss_available: bool | None = None,
                  fsr_available: bool | None = None,
                  last_log: dict | None = None,
                  series_x_package: bool = False) -> dict:
    hw = parse_hw_rows(rows, gpu_best=gpu_best, display=display)
    return build_plan(hw, lsfg_exe=lsfg_exe,
                      display_refresh=display_refresh,
                      dlss_available=dlss_available,
                      fsr_available=fsr_available,
                      last_log=last_log, display=display,
                      series_x_package=series_x_package)
