# coding: utf8
"""Victory 键盘、虚拟手柄与 HUD 键帽的唯一绑定真源。

每个动作只对应一个引擎输入；HUD 图标编号直接指向这里的动作。
启动器界面、engine_keymap_text() 与 game_key_prompts 全部从本模块取数据。
"""
from __future__ import annotations

# 动作: 默认键盘键、引擎动作、HUD 动作名、原始手柄图标编号。
# 30–39 的按钮身份已从游戏原始 data.rpf 的 GFX 矢量图逐一渲染核实：
# 30=A, 31=B, 32=X, 33=Y, 34=LB, 35=LT, 36=RB, 37=RT,
# 38=MENU, 39=VIEW。不要再按动作名称猜测按钮。
GAME_BINDINGS = {
    "前进": {"key": "W", "engine": "LS_UP"},
    "后退": {"key": "S", "engine": "LS_DOWN"},
    "左移": {"key": "A", "engine": "LS_LEFT"},
    "右移": {"key": "D", "engine": "LS_RIGHT"},
    "上看": {"key": "I", "engine": "RS_UP"},
    "下看": {"key": "K", "engine": "RS_DOWN"},
    "左看": {"key": "J", "engine": "RS_LEFT"},
    "右看": {"key": "L", "engine": "RS_RIGHT"},
    "菜单上": {"key": "Up", "engine": "UP", "hud": "GAME_MENU_UP", "icon": 4},
    "菜单下": {"key": "Down", "engine": "DOWN", "hud": "GAME_MENU_DOWN", "icon": 5},
    "菜单左": {"key": "Left", "engine": "LEFT", "hud": "GAME_MENU_LEFT", "icon": 6},
    "菜单右": {"key": "Right", "engine": "RIGHT", "hud": "GAME_MENU_RIGHT", "icon": 7},
    "跳跃": {"key": "Space", "engine": "A", "hud": "FRONTEND_ACCEPT", "icon": 30},
    "取消": {"key": "Ctrl", "engine": "B", "hud": "FRONTEND_CANCEL", "icon": 31},
    "换弹": {"key": "R", "engine": "X", "hud": "RELOAD", "icon": 32},
    "交互": {"key": "F", "engine": "Y", "hud": "CONTEXT_Y", "icon": 33},
    "切枪": {"key": "Q", "engine": "LB", "hud": "SELECT_WEAPON", "icon": 34},
    "掩护": {"key": "E", "engine": "RB", "hud": "COVER", "icon": 36},
    "冲刺": {"key": "Shift", "engine": "L3", "hud": "SPRINT", "icon": 16},
    "回望": {"key": "H", "engine": "R3", "hud": "LOOK_BEHIND", "icon": 25},
    "瞄准": {"key": "Mouse2", "engine": "LT", "hud": "AIM", "icon": 35},
    "开火": {"key": "Mouse1", "engine": "RT", "hud": "ATTACK", "icon": 37},
    "暂停": {"key": "Esc", "engine": "MENU", "hud": "FRONTEND_PAUSE", "icon": 38},
    "地图": {"key": "Tab", "engine": "VIEW", "hud": "MAP", "icon": 39},
}

HUD_ICON_ACTIONS = {spec["icon"]: action for action, spec in GAME_BINDINGS.items()
                    if "icon" in spec}
TEXT_TOKEN_ACTIONS = {
    "INPUT_ENTER": "跳跃",
    "INPUT_SPACE": "跳跃",
    "INPUT_ACCEPT": "跳跃",
    "INPUT_CANCEL": "取消",
    "INPUT_PAUSE": "暂停",
    "INPUT_MAP": "地图",
    "INPUT_RELOAD": "换弹",
}

BUTTON_LABELS = {
    "LS_UP": "左摇杆↑", "LS_DOWN": "左摇杆↓", "LS_LEFT": "左摇杆←", "LS_RIGHT": "左摇杆→",
    "RS_UP": "右摇杆↑", "RS_DOWN": "右摇杆↓", "RS_LEFT": "右摇杆←", "RS_RIGHT": "右摇杆→",
    "UP": "十字键↑", "DOWN": "十字键↓", "LEFT": "十字键←", "RIGHT": "十字键→",
    "L3": "L3", "R3": "R3", "LT": "LT", "RT": "RT", "LB": "LB", "RB": "RB",
    "A": "A", "B": "B", "X": "X", "Y": "Y", "MENU": "Menu", "VIEW": "View",
}

# gameinput.rs 的 LETTER_POSITIONS；V1.9.37 已补入 R 的真实扫描码 0x13。
# 其它表外 A–Z 仍会在 pad_key() 返回 0，不能仅靠改 keymap 绕过。
PAD_LETTERS = ["Q", "W", "E", "R", "Y", "I", "A", "S", "D", "F", "H", "J", "K",
               "L", "Z", "X", "C"]
# 普通动作只允许引擎确实能收到的键盘键；鼠标左右键由瞄准/开火固定使用。
VK_OPTIONS = ["W", "A", "S", "D", "I", "J", "K", "L", "Q", "E", "R", "F", "H",
              "Y", "Z", "X", "C", "Space", "Shift", "Ctrl", "Tab", "Esc", "Enter",
              "Up", "Down", "Left", "Right"]

if len(GAME_BINDINGS) != 24:
    raise RuntimeError("GAME_BINDINGS 必须恰好包含 24 个动作")
if len(set(spec["engine"] for spec in GAME_BINDINGS.values())) != len(GAME_BINDINGS):
    raise RuntimeError("一个引擎输入不能同时承载多个动作")
if len(HUD_ICON_ACTIONS) != 16:
    raise RuntimeError("HUD 必须恰好覆盖 16 个原始图标")


def default_game_keys() -> dict[str, str]:
    return {action: spec["key"] for action, spec in GAME_BINDINGS.items()}


def normalize_game_keys(raw: dict | None, legacy: bool = False) -> tuple[dict[str, str], list[str]]:
    """迁移旧配置、剔除死键，并保证加载后的键不重复。

    返回 (完整键位表, 修正说明)。保存图形界面时不用本函数吞掉冲突，
    而使用 validate_game_keys() 把冲突明确展示给用户。
    """
    raw = raw if isinstance(raw, dict) else {}
    keys = default_game_keys()
    notes: list[str] = []
    for action in GAME_BINDINGS:
        value = str(raw.get(action) or "").strip()
        if value:
            keys[action] = value
    if legacy:
        # 只迁移历史版本曾经发布过的默认值；其它有效自定义键保留。
        historical = {
            "换弹": ({"C", "X"}, "R"),
            "交互": ({"E"}, "F"),
            "切枪": ({"Y"}, "Q"),
            "掩护": ({"Q"}, "E"),
            "地图": ({"M"}, "Tab"),
        }
        for action, (old_values, new_value) in historical.items():
            if keys.get(action) in old_values:
                notes.append(f"{action}: {keys[action]} → {new_value}")
                keys[action] = new_value
        if "上下文" in raw:
            notes.append("已合并旧的“上下文”和“交互”：两者都使用真实 Y 按钮，只保留“交互”")
    for action, spec in GAME_BINDINGS.items():
        valid = keys[action] in (("Mouse1", "Mouse2") if action in ("瞄准", "开火") else VK_OPTIONS)
        if action in ("瞄准", "开火") and keys[action] != spec["key"]:
            valid = False
        if not valid:
            notes.append(f"{action}: 无效键 {keys[action]} → {spec['key']}")
            keys[action] = spec["key"]
    used: dict[str, str] = {}
    for action, spec in GAME_BINDINGS.items():
        key = keys[action]
        if key not in used:
            used[key] = action
            continue
        replacement = spec["key"]
        if replacement in used:
            pool = ["Mouse1", "Mouse2"] if action in ("瞄准", "开火") else VK_OPTIONS
            replacement = next((k for k in pool if k not in used), replacement)
        notes.append(f"{action}: 与{used[key]}重复使用 {key}，改为 {replacement}")
        keys[action] = replacement
        used[replacement] = action
    return keys, notes


def validate_game_keys(raw: dict | None) -> list[str]:
    """返回会阻断保存/启动的错误；空列表表示键盘、引擎与 HUD 可一一对应。"""
    raw = raw if isinstance(raw, dict) else {}
    errors: list[str] = []
    used: dict[str, str] = {}
    for action, spec in GAME_BINDINGS.items():
        key = str(raw.get(action) or "").strip()
        if not key:
            errors.append(f"{action} 没有绑定按键")
            continue
        if action in ("瞄准", "开火"):
            if key != spec["key"]:
                errors.append(f"{action} 固定使用 {spec['key']}，不能改成 {key}")
        elif key not in VK_OPTIONS:
            errors.append(f"{action} 的 {key} 不在引擎可接收的按键范围内")
        if key in used:
            errors.append(f"{used[key]} 和 {action} 同时使用 {key}，会一键触发多个动作")
        else:
            used[key] = action
    return errors
