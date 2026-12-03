# coding: utf8
"""读取下载脚本写出的 progress.json，供 Tk 进度条显示。"""
from __future__ import annotations

import json
from pathlib import Path


def read_progress(path) -> dict:
    try:
        p = Path(path)
        if not p.is_file():
            return {}
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return {}
        out = dict(data)
        for k in ("pct", "recv", "total", "speed"):
            try:
                out[k] = float(out.get(k) or 0)
            except Exception:
                out[k] = 0.0
        out["done"] = bool(out.get("done") or out.get("ok"))
        out["ok"] = bool(out.get("ok"))
        out["state"] = str(out.get("state") or ("done" if out["done"] and out["ok"]
                                                else "error" if out["done"] else "downloading"))
        out["stage"] = str(out.get("stage") or "")
        out["msg"] = str(out.get("msg") or "")
        out["file"] = str(out.get("file") or "")
        return out
    except Exception:
        return {}


def human_speed(bps: float) -> str:
    n = float(bps or 0)
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if n < 1024 or unit == "GB/s":
            return f"{n:.1f} {unit}"
        n /= 1024.0
    return "0 B/s"


def describe(p: dict) -> str:
    if not p:
        return "等待下载脚本…"
    pct = max(0.0, min(100.0, float(p.get("pct") or 0)))
    recv = float(p.get("recv") or 0)
    total = float(p.get("total") or 0)
    stage = p.get("stage") or "下载中"
    # 大文件（NVIDIA Streamline 官方 zip 约 263 MB）只显示已下载量，
    # 不再显示“203.4/263.2 MB”。263 MB 是压缩包大小，装完只有约 70 MB，
    # 双数字并排会让用户误以为下载源/体积错了；百分比已经足够表达进度。
    if total > 0 and total <= (64 << 20):
        size = f"{recv / 1048576:.1f}/{total / 1048576:.1f} MB"
    elif recv > 0:
        size = f"已下载 {recv / 1048576:.1f} MB"
    else:
        size = ""
    bps = float(p.get("speed") or 0)
    bits = [stage, f"{pct:.0f}%", size]
    if bps > 0:
        bits.append(human_speed(bps))
    elif pct < 100 and "下载" in str(stage):
        # 刚连上/第一个采样窗口还没到，显示“统计中”，不要谎报 0 B/s。
        bits.append("速度统计中…")
    return "  ".join(x for x in bits if x)


def percent(p: dict) -> float:
    try:
        return max(0.0, min(100.0, float((p or {}).get("pct") or 0)))
    except Exception:
        return 0.0


def speed_text(p: dict) -> str:
    try:
        bps = float((p or {}).get("speed") or 0)
    except Exception:
        bps = 0.0
    return human_speed(bps) if bps > 0 else "速度统计中…"

