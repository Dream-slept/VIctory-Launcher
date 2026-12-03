#!/usr/bin/env python3
# coding: utf8
"""游戏画质/性能设置组合体检（V1.9.9）。

只做纯规则判断，不读磁盘、不启动游戏；UI 只负责展示与套用。
每条冲突都带 level/code/message/fix，fix 里的键明确归属 graphics / external / cfg。
"""
from __future__ import annotations

from typing import Any, Optional

LEVEL_ORDER = {"info": 0, "warn": 1, "error": 2}
_DLSS_MODES = ("quality", "balanced", "performance")


def _dlss_dependency_mode(cfg: Optional[dict] = None) -> str:
    """帧生成依赖 DLSS 时用配置推荐档；没有上下文时用 balanced，不写死 quality。"""
    hint = str((cfg or {}).get("dlss_hint") or "").strip().lower()
    return hint if hint in _DLSS_MODES else "balanced"


def _int(v, default=0) -> int:
    try:
        return int(v)
    except Exception:
        return default


def _float(v, default=0.0) -> float:
    try:
        return float(v)
    except Exception:
        return default


def _series(hardware: Optional[dict]) -> str:
    if not hardware:
        return ""
    return str(hardware.get("series") or "").lower()


def audit(graphics: Optional[dict], external: Optional[dict] = None,
          cfg: Optional[dict] = None, hardware: Optional[dict] = None,
          sdk_ok: Optional[bool] = None) -> dict:
    g = dict(graphics or {})
    ext = dict(external or {})
    c = dict(cfg or {})
    issues: list[dict] = []

    def add(code: str, level: str, message: str, fix: Optional[dict] = None,
            why: str = "") -> None:
        issues.append({"code": code, "level": level, "message": message,
                       "why": why, "fix": fix or {}})

    dlss = str(g.get("dlss") or "off").lower()
    fg = _int(g.get("framegen"), 0)
    sm86 = bool(g.get("dlssg_sm86"))
    native = bool(g.get("native_1440p"))
    scale = _float(g.get("render_scale"), 0.5)
    ray = bool(g.get("ray_tracing"))
    ambient = bool(g.get("constant_ambient"))
    console = str(c.get("console") or g.get("console") or "").lower()
    ext_mode = str(ext.get("mode") or "off").lower()
    perf_relay = bool(c.get("nvidia_perf_relay"))

    # 1) 兼容层与帧生成：勾了 sm86 但帧生成 0，兼容层不会生效。
    if sm86 and fg == 0:
        add("sm86_no_fg", "warn",
            "已勾选 dlssg_sm86 兼容层，但帧生成是关闭的；兼容层不会生效。",
            {"graphics": {"framegen": 2}},
            "兼容层只替换帧生成实现，必须先有帧生成请求。")

    # 2) 40/50 系不需要 sm86；误开会有额外代理/注入风险。
    series = _series(hardware)
    if sm86 and series in ("ada", "blackwell"):
        add("sm86_wrong_gpu", "error",
            f"当前显卡属于 {series}，官方帧生成可用，不应再开 dlssg_sm86 兼容层。",
            {"graphics": {"dlssg_sm86": False}},
            "兼容层用于 RTX 20/30；40/50 系走官方路径更稳。")

    # 3) 帧生成必须带 DLSS 超分；DLSS 关着开插帧，移植层会回退/黑屏。
    if fg > 0 and dlss == "off":
        dep_mode = _dlss_dependency_mode(c)
        add("fg_without_dlss", "warn",
            "帧生成已开，但 DLSS 模式是关闭；多数分支会把帧生成回退或直接黑屏。",
            {"graphics": {"dlss": dep_mode}},
            f"帧生成依赖 DLSS 的运动矢量/深度；按本机配置先开 {dep_mode} 档。")

    # 4) 原生 1440p 与渲染缩放互斥。
    if native and abs(scale - 1.0) > 0.001:
        add("native_scale", "warn",
            f"已选 Series X 原生 1440p，但渲染缩放是 {int(scale * 100)}%；两者语义冲突。",
            {"graphics": {"render_scale": 1.0}},
            "原生模式要求内部渲染分辨率等于输出，缩放会覆盖它。")

    # 5) V2.1.2：Series S 的 30–100% 是用户真实选择，不再强制 62.5%。
    #    50% 由滑块/配置层跳过，guard 不再用 62.5% 覆盖 30–49%。

    # 6) 外部插帧与内置帧生成同时开，会两套 present 钩子互相抢。
    if ext_mode in ("afmf", "lsfg") and fg > 0:
        add("double_framegen", "warn",
            f"外部插帧（{ext_mode.upper()}）与内置帧生成（{fg}×）同时开着，可能双重插帧/画面撕裂。",
            {"graphics": {"framegen": 0}},
            "二选一：要么用 NVIDIA 内置帧生成，要么用 AFMF/LSFG。")

    # 7) 光追与恒定环境光互斥（UI 已经置灰，但配置可能被手改）。
    if ray and ambient:
        add("ray_ambient", "warn",
            "光追开启时恒定环境光不生效，旧配置残留会让人误以为修复失效。",
            {"graphics": {"constant_ambient": False}},
            "移植层在光追路径忽略恒定环境光。")

    # 8) NVIDIA 异步 relay 是 0xC0000005 的已知风险项。
    if perf_relay:
        add("perf_relay_crash", "error",
            "NVIDIA 异步 relay 性能档已开启；这是 0xC0000005 访问冲突的已知风险项。",
            {"cfg": {"nvidia_perf_relay": False}},
            "稳定档 relay=0；只有确认稳定且需要极限帧数时才开。")

    # 9) 选了 DLSS/插帧但没有完整 SDK，启动会被拦。
    if (dlss != "off" or fg > 0) and sdk_ok is False:
        add("sdk_missing", "error",
            "已请求 DLSS/插帧，但没有检测到完整的 8 个 Streamline DLL。",
            {},
            "先点“下载 NVIDIA DLSS 组件”或“重新检查 DLSS 组件”。")

    # 10) 两个实验渲染端口同时开会叠加额外同步开销，非必要不建议同开。
    if bool(g.get("port_constants")) and bool(g.get("port_cbv")):
        add("port_both", "info",
            "渲染端口 1 和端口 5 同时开启，属于实验组合；若出现卡顿先关一个。",
            {"graphics": {"port_cbv": False}},
            "两个端口都改变 GPU 读缓冲路径，叠加后收益不稳定。")

    # 11) V1.9.13 共用互斥表里的三条“UI 会自动取消、旧配置仍可能残留”的项。
    tune = dict(c.get("rtx_tune") or {})
    layer = str(c.get("layer") or "")
    if bool(g.get("skin_fix")) and layer == "nvidia":
        add("skin_rtx", "error",
            "RTX 调优版固定 VICTORY_THIN=1，人物皮肤修复会写 THIN=0 并被覆盖。",
            {"graphics": {"skin_fix": False}},
            "RTX 档必须保持 THIN=1；皮肤修复只在 FOX/普通分支可用。")
    if bool(tune.get("fsr3_fg")) and dlss == "off":
        dep_mode = _dlss_dependency_mode(c)
        add("fsr3_without_dlss", "warn",
            "FSR3 帧生成已勾，但 DLSS 超分是关闭；1.4.3 的 FSR3 走 DLSS 交换链。",
            {"graphics": {"dlss": dep_mode}},
            f"FSR3 不做假开关：按本机配置先开 {dep_mode} 档，再下发 --framegen 2 --fg-type fsr。")
    # 同一组帧生成值禁止混用。现场 13:57 就是 F1=6x、CLI=2x fsr、
    # MFG_UNLOCKER=0 三套值同时存在，运行时只能停在 no_inputs。
    if layer == "nvidia":
        fg_mode = str(tune.get("fg_mode") or "ask").lower()
        if fg_mode == "mfg" and fg < 2:
            add("mfg_no_multiplier", "error",
                "已选 XeMFG，但 graphics.framegen 小于 2；没有倍率就不会有插帧输入。",
                {"graphics": {"framegen": 4}},
                "XeMFG 必须同时写 MENU_FRAMEGEN / FRAMEGEN_X / --framegen。")
        if fg_mode == "mfg" and bool(tune.get("fsr3_fg")):
            add("mfg_fsr3_mixed", "error",
                "XeMFG 与 FSR3 同时勾选；两套帧生成会互相覆盖。",
                {"rtx_tune": {"fsr3_fg": False}},
                "二选一：XeMFG 走 MFG_UNLOCKER=1/auto，FSR3 走 MFG_UNLOCKER=0/fsr。")
        if fg_mode == "fsr3" and fg not in (0, 2):
            add("fsr3_bad_multiplier", "warn",
                f"FSR3 固定 2×，当前 graphics.framegen={fg}；启动会按 2× 下发。",
                {"graphics": {"framegen": 2}},
                "FSR3 帧生成只有 2×，不能把 6× 当成 FSR3。")
    if bool(tune.get("preload")) and not bool(tune.get("warmup")):
        add("preload_without_warmup", "warn",
            "启动前预载已开，但预热关了；预载本身包含预热阶段。",
            {},
            "预载会独立跑 victory preload，预热开关应同步打开，避免两套流程互相跳过。")

    issues.sort(key=lambda x: (-LEVEL_ORDER.get(x["level"], 0), x["code"]))
    level = "ok"
    if any(i["level"] == "error" for i in issues):
        level = "error"
    elif any(i["level"] == "warn" for i in issues):
        level = "warn"
    elif issues:
        level = "info"
    return {"ok": not any(i["level"] in ("error", "warn") for i in issues),
            "level": level, "issues": issues,
            "counts": {k: sum(1 for i in issues if i["level"] == k)
                       for k in ("error", "warn", "info")},
            "graphics": g, "external": ext, "cfg": c, "hardware_series": series}


def apply_safe(result: dict, graphics: dict, external: Optional[dict] = None,
               cfg: Optional[dict] = None) -> tuple[dict, dict, dict]:
    """把体检结果里的 fix 套用成新值；只改明确给出的键。"""
    g = dict(graphics or result.get("graphics") or {})
    ext = dict(external or result.get("external") or {})
    c = dict(cfg or result.get("cfg") or {})
    for issue in (result.get("issues") or []):
        fix = issue.get("fix") or {}
        g.update(fix.get("graphics") or {})
        ext.update(fix.get("external") or {})
        c.update(fix.get("cfg") or {})
    return g, ext, c
