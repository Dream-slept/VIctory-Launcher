# coding: utf8
"""V2.4.6 CPU/GPU 型号归一。

WMI 给 “Intel(R) Core(TM) i5-12400F CPU @ 2.50GHz”，DXGI 给
“NVIDIA GeForce RTX 4060”，hwcheck 又可能只拿到 “查不到”。这里把
厂商前缀、商标、频率、移动版后缀统一，再按家族规则判断型号是否可用，
避免穷举所有 SKU。
"""
from __future__ import annotations

import re

_BAD = {"", "未知", "unknown", "none", "n/a", "na", "null", "查不到",
        "未知显卡", "未知 cpu", "未知cpu", "microsoft basic display adapter",
        "microsoft basic render driver"}

_CPU_PATTERNS = (
    r"\bintel\b.*\b(core|xeon|pentium|celeron)\b",
    r"\b(core)\s*(i[3579]|ultra\s*[579])[-\s]?\d{3,5}",
    r"\bryzen\s*(3|5|7|9|threadripper)\b",
    r"\bamd\s+ryzen\b",
    r"\bathlon\b",
    r"\bapple\s+m\d\b",
)
_GPU_PATTERNS = (
    r"\bnvidia\b.*\b(geforce|rtx|gtx|quadro|tesla)\b",
    r"\b(rtx|gtx)\s*\d{3,4}\b",
    r"\bamd\b.*\b(radeon|rx)\b",
    r"\b(rx)\s*\d{3,4}\b",
    r"\bintel\b.*\b(arc|iris|uhd|hd graphics)\b",
    r"\barc\s*[ab]\d{3}\b",
)
_INTEGRATED = (
    r"\b(intel|amd)\b.*\b(uhd|hd graphics|iris|vega\s*\d+|radeon\s*(graphics|7\d{3}m|6\d{3}m))\b",
    r"\barc\s*(graphics)\b",
)


def clean(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())


def _strip_marks(text: str) -> str:
    t = clean(text)
    t = t.replace("(R)", " ").replace("(TM)", " ").replace("(r)", " ").replace("(tm)", " ")
    t = re.sub(r"\bCPU\b", " ", t, flags=re.I)
    t = re.sub(r"@\s*[\d.]+\s*GHz", " ", t, flags=re.I)
    t = re.sub(r"\b\d+\s*[- ]?Core Processor\b", " ", t, flags=re.I)
    return clean(t)


def normalize_cpu(name) -> str:
    t = _strip_marks(name)
    t = re.sub(r"\bGen\b", "", t, flags=re.I).strip()
    # “12th Gen Intel Core i5-12400F” -> “Intel Core i5-12400F”
    m = re.search(r"(?:(\d{1,2})(?:st|nd|rd|th)\s+Gen\s+)?Intel\s+Core\s+"
                  r"(i[3579]|Ultra\s*[579])[-\s]?(\d{3,5}[A-Z]*)", t, re.I)
    if m:
        model = m.group(2)
        model = ("i" + model[1:]) if re.match(r"i[3579]", model, re.I) else model.title()
        return clean(f"Intel Core {model} {m.group(3).upper()}")
    m = re.search(r"Intel\s+Core\s+(i[3579])[-\s]?(\d{3,5}[A-Z]*)", t, re.I)
    if m:
        return clean(f"Intel Core {m.group(1).lower()}-{m.group(2).upper()}")
    m = re.search(r"AMD\s+Ryzen\s+(3|5|7|9)\s+(\d{4}[A-Z0-9]*)", t, re.I)
    if m:
        return clean(f"AMD Ryzen {m.group(1)} {m.group(2).upper()}")
    m = re.search(r"Ryzen\s+(3|5|7|9)\s+(\d{4}[A-Z0-9]*)", t, re.I)
    if m:
        return clean(f"AMD Ryzen {m.group(1)} {m.group(2).upper()}")
    t = re.sub(r"\b(Processor|with Radeon Graphics)\b", " ", t, flags=re.I)
    return clean(t)


def normalize_gpu(name) -> str:
    t = _strip_marks(name)
    t = re.sub(r"\b(Graphics|GPU|Video Controller|Display Adapter)\b", " ", t, flags=re.I)
    t = re.sub(r"\bLaptop\s+GPU\b", "Laptop", t, flags=re.I)
    # Intel 核显/Arc
    m = re.search(r"Intel\s+(?:Arc\s*)?([AB]\d{3})\b", t, re.I)
    if m:
        return clean(f"Intel Arc {m.group(1).upper()}")
    m = re.search(r"Intel\s+(UHD|HD|Iris(?:\s+Xe)?)\s*(?:Graphics\s*)?(\d{3,4})?", t, re.I)
    if m:
        fam = m.group(1).replace("hd", "HD").replace("uhd", "UHD")
        fam = "Iris Xe" if fam.lower() == "iris xe" else fam
        tail = f" {m.group(2)}" if m.group(2) else ""
        return clean(f"Intel {fam}{tail}")
    # NVIDIA
    m = re.search(r"(?:NVIDIA\s+)?(?:GeForce\s+)?(RTX|GTX)\s*(\d{3,4})\s*"
                  r"(Ti|SUPER|Ti\s*SUPER)?", t, re.I)
    if m:
        suffix = f" {m.group(3).title()}" if m.group(3) else ""
        return clean(f"NVIDIA GeForce {m.group(1).upper()} {m.group(2)}{suffix}")
    if re.search(r"\b(Quadro|RTX\s*A)\b", t, re.I):
        return clean(re.sub(r"^NVIDIA\s+", "", t, flags=re.I).replace("NVIDIA ", "NVIDIA "))
    # AMD
    m = re.search(r"(?:AMD\s+)?(?:Radeon\s+)?(RX)\s*(\d{3,4})\s*(XTX|XT|GRE)?", t, re.I)
    if m:
        suffix = f" {m.group(3).upper()}" if m.group(3) else ""
        return clean(f"AMD Radeon {m.group(1).upper()} {m.group(2)}{suffix}")
    m = re.search(r"Radeon\s+(\d{3}M|Graphics)", t, re.I)
    if m:
        return clean(f"AMD Radeon {m.group(1)}")
    t = re.sub(r"\bNVIDIA\b", "NVIDIA", t, flags=re.I)
    t = re.sub(r"\bAMD\b", "AMD", t, flags=re.I)
    return clean(t)


def valid(value) -> bool:
    return clean(value).lower() not in _BAD


def cpu_known(name) -> bool:
    t = normalize_cpu(name).lower()
    if not valid(t):
        return False
    return any(re.search(p, t, re.I) for p in _CPU_PATTERNS)


def gpu_known(name) -> bool:
    t = normalize_gpu(name).lower()
    if not valid(t):
        return False
    return any(re.search(p, t, re.I) for p in _GPU_PATTERNS)


def gpu_vendor(name) -> str:
    t = normalize_gpu(name).lower()
    if "nvidia" in t or re.search(r"\b(rtx|gtx)\b", t):
        return "NVIDIA"
    if "amd" in t or re.search(r"\b(rx|radeon)\b", t):
        return "AMD"
    if "intel" in t or re.search(r"\b(arc|iris|uhd)\b", t):
        return "Intel"
    return ""


def gpu_kind(name) -> str:
    t = normalize_gpu(name).lower()
    if not valid(t):
        return "unknown"
    if any(re.search(p, t, re.I) for p in _INTEGRATED):
        return "integrated"
    if gpu_known(t):
        return "discrete"
    return "unknown"


def cpu_family(name) -> str:
    t = normalize_cpu(name).lower()
    if "intel" in t:
        m = re.search(r"\b(i[3579]|ultra\s*[579])[-\s]?(\d{3,5})", t)
        if m:
            return f"Intel {m.group(1).upper()} {m.group(2)[:2]}xx"
        return "Intel"
    if "ryzen" in t:
        m = re.search(r"ryzen\s*(3|5|7|9)\s+(\d)", t)
        if m:
            return f"AMD Ryzen {m.group(1)} {m.group(2)}xxx"
        return "AMD Ryzen"
    return ""


def gpu_family(name) -> str:
    t = normalize_gpu(name)
    m = re.search(r"(RTX|GTX)\s*(\d{3,4})", t, re.I)
    if m:
        return f"{m.group(1).upper()} {m.group(2)[:2]}xx"
    m = re.search(r"RX\s*(\d{3,4})", t, re.I)
    if m:
        return f"RX {m.group(1)[:2]}xx"
    m = re.search(r"Arc\s*([AB])(\d{3})", t, re.I)
    if m:
        return f"Arc {m.group(1).upper()}{m.group(2)[0]}xx"
    return ""


def estimate_gpu(name) -> dict:
    """未收录型号的保守估算；只用于展示，不写死成“已知”。"""
    t = normalize_gpu(name).lower()
    vendor = gpu_vendor(t)
    kind = gpu_kind(t)
    tier = "unknown"
    if kind == "integrated":
        tier = "entry"
    elif re.search(r"\b(rtx\s*[45]0[789]0|rx\s*9[0-9]{3}|rx\s*79[0-9]{2})", t):
        tier = "high"
    elif re.search(r"\b(rtx\s*[45]0[56]0|rx\s*[67][678]0{2}|arc\s*b\d{3})", t):
        tier = "mid"
    elif vendor:
        tier = "entry"
    return {"vendor": vendor, "kind": kind, "tier": tier,
            "known": gpu_known(t), "family": gpu_family(t)}
