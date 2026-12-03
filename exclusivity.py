# coding: utf8
"""V1.9.13 画质/性能互斥唯一真值表。

纯规则模块：不读磁盘、不启动游戏、不依赖 tkinter。UI 和
graphics_guard 的“检查冲突”按钮都从这里取 hard/soft/dependency 结论，
避免同一组开关出现两套互相矛盾的判断。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Tuple

# 规则只对源码能证明的组合下手；实验组合不冒充“互斥”。
HARD = "hard"
SOFT = "soft"
DEPENDENCY = "dependency"

LABELS = {
    "ray_tracing": "光追",
    "constant_ambient": "恒定环境光",
    "skin_fix": "人物皮肤/脸部修复",
    "native_1440p": "原生 1440p",
    "render_scale": "渲染缩放",
    "framegen": "内置帧生成",
    "fsr3_fg": "FSR3 帧生成",
    "dlssg_sm86": "RTX 20/30 帧生成兼容层",
    "port_constants": "渲染端口 1",
    "port_cbv": "渲染端口 5",
    "preload": "启动前预载",
    "warmup": "启动前预热",
    "external_mode": "外部插帧",
    "dlss": "DLSS 超分",
}

_DLSS_MODES = ("quality", "balanced", "performance")


def _dlss_dependency_mode(ctx: Dict[str, Any] | None = None) -> str:
    """FSR3 依赖 DLSS 时用推荐档，不把每张卡都抬到 quality。

    UI 通过 ctx["dlss_hint"] 传硬件自动档算出的档位；独立调用/旧测试没有
    上下文时用 balanced 作为中性保底，至少不强行给低端卡质量档。
    """
    hint = str((ctx or {}).get("dlss_hint") or "").strip().lower()
    return hint if hint in _DLSS_MODES else "balanced"


def _as_bool(v: Any) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def _as_float(v: Any, default: float = 1.0) -> float:
    try:
        return float(v)
    except Exception:
        return default


def _as_int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except Exception:
        return default


def _name(key: str) -> str:
    return LABELS.get(key, key)


def _hint(kind: str, changed: str, other: str, why: str) -> str:
    if kind == HARD:
        return f"{_name(changed)}与{_name(other)}不兼容：{why}。已自动取消{_name(other)}。"
    if kind == DEPENDENCY:
        return f"{_name(changed)}需要{_name(other)}配合：{why}。已自动补齐。"
    return f"{_name(changed)}与{_name(other)}是实验组合：{why}。不自动取消，卡顿先关一个。"


def _hard(state: Dict[str, Any], ctx: Dict[str, Any]) -> List[Tuple[str, str, str, str]]:
    """返回 (A, B, 原因, 自动取消谁) 的硬冲突列表。"""
    out: List[Tuple[str, str, str, str]] = []
    if _as_bool(state.get("ray_tracing")) and _as_bool(state.get("constant_ambient")):
        out.append(("ray_tracing", "constant_ambient",
                    "光追路径会直接忽略恒定环境光，两个替代光同时开只有一个生效",
                    "constant_ambient"))
    if _as_bool(state.get("skin_fix")) and str(ctx.get("layer") or "") == "nvidia":
        out.append(("skin_fix", "RTX 调优版",
                    "RTX 档必须 VICTORY_THIN=1，皮肤修复会写 THIN=0 并被静默覆盖",
                    "skin_fix"))
    if _as_bool(state.get("native_1440p")) and _as_float(state.get("render_scale"), 1.0) < 1.0:
        out.append(("native_1440p", "render_scale",
                    "原生 1440p 要求内部渲染等于输出，缩放会覆盖原生档",
                    "render_scale"))
    ext = str(state.get("external_mode") or "off").lower()
    builtin = _as_int(state.get("framegen")) > 0 or _as_bool(state.get("fsr3_fg"))
    if ext not in ("off", "none", "") and builtin:
        out.append(("external_mode", "framegen",
                    "外部插帧和内置帧生成两套 present 钩子会互相抢帧",
                    "framegen"))
    if _as_bool(state.get("dlssg_sm86")) and str(ctx.get("hw_series") or "") in ("ada", "blackwell"):
        out.append(("dlssg_sm86", "Ada/Blackwell 显卡",
                    "40/50 系官方帧生成可用，兼容层只用于 20/30 系",
                    "dlssg_sm86"))
    return out


def _soft(state: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    out = []
    if _as_bool(state.get("port_constants")) and _as_bool(state.get("port_cbv")):
        out.append(("port_constants", "port_cbv",
                    "两个实验渲染端口都改 GPU 读缓冲，叠加收益不稳定，不是硬崩溃"))
    return out


def resolve(changed_key: str, state: Dict[str, Any],
            ctx: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """用户改了 changed_key 后，返回需要自动取消/补齐的键和提示。

    调用方只应用返回的 uncheck/set，不自行猜规则；同一状态重复调用结果稳定。
    """
    ctx = ctx or {}
    state = dict(state or {})
    changed_key = str(changed_key or "")
    uncheck: List[str] = []
    set_values: Dict[str, Any] = {}
    hints: List[str] = []
    code = ""

    def cancel(key: str):
        if key and key not in uncheck:
            uncheck.append(key)

    # 1) 光追 / 恒定环境光：勾一个就取消另一个。
    if changed_key == "ray_tracing" and _as_bool(state.get("ray_tracing")) \
            and _as_bool(state.get("constant_ambient")):
        cancel("constant_ambient")
        code = "ray_ambient"
        hints.append(_hint(HARD, "ray_tracing", "constant_ambient",
                           "光追路径直接忽略环境光"))
    if changed_key == "constant_ambient" and _as_bool(state.get("constant_ambient")) \
            and _as_bool(state.get("ray_tracing")):
        cancel("ray_tracing")
        code = "ray_ambient"
        hints.append(_hint(HARD, "constant_ambient", "ray_tracing",
                           "光追路径直接忽略环境光"))

    # 2) 皮肤修复 / RTX 调优版。
    if str(ctx.get("layer") or "") == "nvidia" and _as_bool(state.get("skin_fix")):
        cancel("skin_fix")
        code = "skin_rtx"
        hints.append(_hint(HARD, "skin_fix", "RTX 调优版",
                           "RTX 档固定 THIN=1，THIN=0 会被启动器覆盖"))

    # 3) 原生 1440p / 渲染缩放。
    if changed_key == "native_1440p" and _as_bool(state.get("native_1440p")) \
            and _as_float(state.get("render_scale"), 1.0) < 1.0:
        set_values["render_scale"] = 1.0
        code = "native_scale"
        hints.append(_hint(HARD, "native_1440p", "render_scale",
                           "原生档要求内部渲染等于输出；已把缩放归 1.00"))
    if changed_key == "render_scale" and _as_float(state.get("render_scale"), 1.0) < 1.0 \
            and _as_bool(state.get("native_1440p")):
        cancel("native_1440p")
        code = "native_scale"
        hints.append(_hint(HARD, "render_scale", "native_1440p",
                           "缩放会覆盖原生 1440p；已取消原生档"))

    # 4) 内置帧生成 / 外部插帧。
    ext = str(state.get("external_mode") or "off").lower()
    builtin = _as_int(state.get("framegen")) > 0 or _as_bool(state.get("fsr3_fg"))
    if changed_key in ("framegen", "fsr3_fg") and builtin and ext not in ("off", "none", ""):
        set_values["external_mode"] = "off"
        code = "double_framegen"
        hints.append(_hint(HARD, "framegen", "external_mode",
                           "两套 present 钩子互相抢帧；已关闭外部插帧"))
    if changed_key == "external_mode" and ext not in ("off", "none", "") and builtin:
        if _as_int(state.get("framegen")) > 0:
            set_values["framegen"] = 0
        if _as_bool(state.get("fsr3_fg")):
            cancel("fsr3_fg")
        code = "double_framegen"
        hints.append(_hint(HARD, "external_mode", "framegen",
                           "外部插帧与内置帧生成冲突；已关闭内置帧生成"))

    # 5) 40/50 系 / sm86。
    if changed_key == "dlssg_sm86" and _as_bool(state.get("dlssg_sm86")) \
            and str(ctx.get("hw_series") or "") in ("ada", "blackwell"):
        cancel("dlssg_sm86")
        code = "sm86_wrong_gpu"
        hints.append(_hint(HARD, "dlssg_sm86", "Ada/Blackwell 显卡",
                           "官方帧生成更稳，兼容层只用于 20/30 系"))

    # 6) FSR3 依赖 DLSS 超分。
    if changed_key == "fsr3_fg" and _as_bool(state.get("fsr3_fg")) \
            and str(state.get("dlss") or "off").lower() == "off":
        dep_mode = _dlss_dependency_mode(ctx)
        set_values["dlss"] = dep_mode
        code = "fsr3_needs_dlss"
        hints.append(_hint(DEPENDENCY, "fsr3_fg", "dlss",
                           f"FSR3 帧生成走 DLSS 超分后的交换链；已把 DLSS 抬到 {dep_mode}"))
    if changed_key == "dlss" and str(state.get("dlss") or "off").lower() == "off" \
            and _as_bool(state.get("fsr3_fg")):
        cancel("fsr3_fg")
        code = "fsr3_needs_dlss"
        hints.append(_hint(DEPENDENCY, "dlss", "fsr3_fg",
                           "DLSS 关闭后 FSR3 帧生成不会生效；已取消 FSR3"))

    # 7) sm86 依赖帧生成。
    if changed_key == "dlssg_sm86" and _as_bool(state.get("dlssg_sm86")) \
            and _as_int(state.get("framegen")) == 0:
        set_values["framegen"] = 2
        code = "sm86_needs_framegen"
        hints.append(_hint(DEPENDENCY, "dlssg_sm86", "framegen",
                           "兼容层只替换帧生成实现；已把帧生成抬到 2×"))
    if changed_key == "framegen" and _as_int(state.get("framegen")) == 0 \
            and _as_bool(state.get("dlssg_sm86")):
        cancel("dlssg_sm86")
        code = "sm86_needs_framegen"
        hints.append(_hint(DEPENDENCY, "framegen", "dlssg_sm86",
                           "没有帧生成时兼容层不生效；已取消兼容层"))

    # 8) 预载包含预热。
    if changed_key == "preload" and _as_bool(state.get("preload")) \
            and not _as_bool(state.get("warmup")):
        set_values["warmup"] = True
        code = "preload_needs_warmup"
        hints.append(_hint(DEPENDENCY, "preload", "warmup",
                           "预载本身包含预热；已自动勾上预热"))

    # 9) 软冲突只提示，不改开关。
    for a, b, why in _soft(state):
        if changed_key in (a, b):
            code = code or "port_experiment"
            hints.append(_hint(SOFT, a, b, why))

    # 10) 用户改回 DLSS 时，如果 FSR3 还在，保持依赖；改回 off 已在上一条取消。
    return {"uncheck": uncheck, "set": set_values, "hint": "；".join(hints),
            "code": code}


def normalize(state: Dict[str, Any], ctx: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """加载旧配置时归一化；返回 {state, uncheck, set, hints, codes}。"""
    ctx = ctx or {}
    st = dict(state or {})
    uncheck: List[str] = []
    set_values: Dict[str, Any] = {}
    hints: List[str] = []
    codes: List[str] = []

    # 硬冲突按固定顺序归一，避免“先取消谁”随加载顺序变化。
    if _as_bool(st.get("ray_tracing")) and _as_bool(st.get("constant_ambient")):
        uncheck.append("constant_ambient")
        hints.append("已按兼容规则取消恒定环境光（光追开启）。")
        codes.append("ray_ambient")
    if str(ctx.get("layer") or "") == "nvidia" and _as_bool(st.get("skin_fix")):
        uncheck.append("skin_fix")
        hints.append("已按兼容规则取消人物皮肤修复（RTX 档固定 THIN=1）。")
        codes.append("skin_rtx")
    if _as_bool(st.get("native_1440p")) and _as_float(st.get("render_scale"), 1.0) < 1.0:
        set_values["render_scale"] = 1.0
        hints.append("原生 1440p 要求 100% 渲染；渲染缩放已归 1.00。")
        codes.append("native_scale")
    ext = str(st.get("external_mode") or "off").lower()
    builtin = _as_int(st.get("framegen")) > 0 or _as_bool(st.get("fsr3_fg"))
    if ext not in ("off", "none", "") and builtin:
        set_values["framegen"] = 0
        if _as_bool(st.get("fsr3_fg")):
            uncheck.append("fsr3_fg")
        hints.append("外部插帧与内置帧生成同时开；已关闭内置帧生成。")
        codes.append("double_framegen")
    if _as_bool(st.get("dlssg_sm86")) and str(ctx.get("hw_series") or "") in ("ada", "blackwell"):
        uncheck.append("dlssg_sm86")
        hints.append("40/50 系不需要 sm86 兼容层；已取消。")
        codes.append("sm86_wrong_gpu")
    if _as_bool(st.get("fsr3_fg")) and str(st.get("dlss") or "off").lower() == "off":
        dep_mode = _dlss_dependency_mode(ctx)
        set_values["dlss"] = dep_mode
        hints.append(f"FSR3 需要 DLSS 超分；DLSS 已抬到 {dep_mode}。")
        codes.append("fsr3_needs_dlss")
    if _as_bool(st.get("preload")) and not _as_bool(st.get("warmup")):
        set_values["warmup"] = True
        hints.append("预载包含预热；已勾上预热。")
        codes.append("preload_needs_warmup")
    return {"state": st, "uncheck": uncheck, "set": set_values,
            "hints": hints, "codes": codes}


def audit_issues(state: Dict[str, Any], ctx: Dict[str, Any] | None = None) -> List[Dict[str, Any]]:
    """给 graphics_guard / UI 共用的问题列表（不自动改）。"""
    ctx = ctx or {}
    issues = []
    for a, b, why, who in _hard(state, ctx):
        issues.append({"code": "exclusive_" + a + "_" + b, "level": "error",
                       "message": f"{_name(a)} 与 {_name(b)} 不能同时开启",
                       "why": why, "fix": {"uncheck": [who]}})
    for a, b, why in _soft(state):
        issues.append({"code": "experimental_" + a + "_" + b, "level": "warn",
                       "message": f"{_name(a)} 与 {_name(b)} 是实验组合",
                       "why": why, "fix": {}})
    return issues
