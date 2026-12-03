#!/usr/bin/env python3
# coding: utf8
"""游戏内键盘键帽/文字提示：按会话修补 data.rpf 的 Scaleform 按钮电影。

思路与算法参考并移植自：
  Pumo-Ayla / series-relay-launcher
  https://github.com/Pumo-Ayla/series-relay-launcher
  感谢璞墨Ayla大佬的开源；本启动器借鉴了其代码思路。
参考项目以 CC BY-NC 4.0 许可发布；本模块仅用于非商业的互操作/本地化，
不修改也不移除原项目的版权声明。

为什么不继续用 ReShade 覆盖层：
  · ReShade 的 Draw 只能画在 backbuffer 上，隐式拷贝/清除会让其它区域变黑；
  · 中文版共享按钮电影的文件指纹与英文版不同，固定 icons.delta 会直接跳过；
  · 覆盖层拿不到标题自己的 Scaleform 布局，图标位置/缩放永远对不齐。
本模块直接替换 data.rpf 里的 9FPR 压缩资源，游戏自己绘制正确的键帽。

安全策略：
  · 不原地改游戏目录的 data.rpf；每次启动在游戏同卷建一个硬链接会话，
    只把修补后的 data.rpf 放进去，其余文件硬链接，退出后自动清理；
  · 修补失败/资源不兼容时返回 None，由启动器回退原目录并明确写日志，
    不会留下半套修改；
  · 补丁按“源 data.rpf 大小 + mtime + 键位表”缓存，后续启动秒开。
"""
from __future__ import annotations

import hashlib
import json
import math
import mmap
import os
import re
import shutil
import struct
import time
import uuid
import zlib
from functools import lru_cache
from pathlib import Path

import key_bindings as kb

GAME_EXE_NAMES = ("game_scarlett_master.exe", "game_anaconda_master.exe",
                  "game_scarlett.exe", "game_anaconda.exe")
CACHE_DIR_NAME = ".victory_prompt_cache"
SESSION_DIR_NAME = ".victory_prompt_sessions"
MAX_SESSION_KEEP = 6

_ZLIB = re.compile(rb"\x78[\x01\x5e\x9c\xda]")
_TOKEN = re.compile(rb"~(INPUT_[A-Z0-9_]+)(?:\|[^~\x00]{1,128})?~")
_BASE = 0x50000000

# 原始图标编号 -> HUD 动作 -> 启动器动作，全部来自唯一绑定真源。
# 30–39 已直接从 data.rpf 的原始 GFX 矢量图核实为 A/B/X/Y/LB/LT/RB/RT/MENU/VIEW。
_BUTTON_ACTION = {icon: kb.GAME_BINDINGS[action]["hud"]
                  for icon, action in kb.HUD_ICON_ACTIONS.items()}
_EXPORT = b"platform_xbsx.input_icons.Main_Button_"
_TEXT_LEGENDS = {b"[Enter]": "[↵]".encode(), b"[Space]": "[␣]".encode()}

_ACTION_SOURCE = {spec["hud"]: (action, None)
                  for action, spec in kb.GAME_BINDINGS.items() if "hud" in spec}
_DEFAULT_ACTION_LABELS = {action: spec["key"] for action, spec in kb.GAME_BINDINGS.items()}
_TEXT_ACTIONS = kb.TEXT_TOKEN_ACTIONS

_SHORT_KEYS = {
    "Mouse1": "LMB", "Mouse2": "RMB", "Mouse3": "MMB", "Mouse4": "M4", "Mouse5": "M5",
    "WheelUp": "WhUp", "WheelDown": "WhDn", "Backspace": "Bksp",
    "LeftShift": "LShift", "RightShift": "RShift", "Shift": "Shift",
    "LeftCtrl": "LCtrl", "RightCtrl": "RCtrl", "Ctrl": "Ctrl",
    "CapsLock": "Caps", "Escape": "Esc", "Esc": "Esc", "Tab": "Tab",
    # 方向键：Scaleform 文本只认 ASCII，箭头符号会被 normalize_bindings 过滤掉，
    # 所以这里必须给英文名，否则 HUD 上这四个键帽会整块消失。
    "Up": "Up", "Down": "Down", "Left": "Left", "Right": "Right",
    "PageUp": "PgUp", "PageDown": "PgDn", "Insert": "Ins", "Delete": "Del",
    "Home": "Home", "End": "End", "Space": "Space", "Enter": "Enter",
}


def _log(log, message: str, level: str = "dim") -> None:
    if log is None:
        return
    try:
        log(message, level)
    except Exception:
        pass


def _tags(movie, pos):
    while pos + 2 <= len(movie):
        start = pos
        kind, size = divmod(struct.unpack_from("<H", movie, pos)[0], 64)
        pos += 2
        if size == 63:
            size, = struct.unpack_from("<I", movie, pos)
            pos += 4
        if pos + size > len(movie):
            raise ValueError("Invalid input icon movie tag.")
        yield kind, movie[pos:pos + size], movie[start:pos + size]
        pos += size
        if not kind:
            break


def _tag(kind, body):
    head = struct.pack("<H", kind << 6 | min(63, len(body)))
    return head + (struct.pack("<I", len(body)) if len(body) >= 63 else b"") + body


@lru_cache(maxsize=128)
def _letter_paths(label):
    # 用 Windows 字体一次性取闭合轮廓；同一键帽只算一次。
    import ctypes as ct
    from ctypes import wintypes as wt
    gdi = ct.WinDLL("gdi32", use_last_error=True)

    def api(name, result, *args):
        fn = getattr(gdi, name)
        fn.argtypes, fn.restype = args, result
        return fn

    handle = wt.HANDLE
    dc = api("CreateCompatibleDC", handle, handle)(None)
    font = api("CreateFontW", handle, *([ct.c_int] * 5), *([wt.DWORD] * 8), wt.LPCWSTR)(
        -36, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 0, 0, "Segoe UI")
    select = api("SelectObject", handle, handle, handle)
    prior = select(dc, font)
    try:
        if not (api("SetBkMode", ct.c_int, handle, ct.c_int)(dc, 1)
                and api("BeginPath", wt.BOOL, handle)(dc)
                and api("TextOutW", wt.BOOL, handle, ct.c_int, ct.c_int, wt.LPCWSTR, ct.c_int)(
                    dc, 0, 0, label, len(label))
                and api("EndPath", wt.BOOL, handle)(dc)
                and api("FlattenPath", wt.BOOL, handle)(dc)):
            raise OSError("Could not draw the keyboard prompt.")
        get_path = api("GetPath", ct.c_int, handle, ct.POINTER(wt.POINT),
                       ct.POINTER(ct.c_ubyte), ct.c_int)
        count = get_path(dc, None, None, 0)
        if not 3 <= count <= 8192:
            raise ValueError("Missing keycap font outline: " + label)
        points, types = (wt.POINT * count)(), (ct.c_ubyte * count)()
        if get_path(dc, points, types, count) != count:
            raise OSError("Could not read the keycap outline.")
        contours = []
        for pt, kind in zip(points, types):
            if kind & 6 == 6:
                contours.append([])
            if contours:
                contours[-1].append((pt.x, pt.y))
        if not contours:
            raise ValueError("Empty keycap outline: " + label)
        return contours
    finally:
        select(dc, prior)
        api("DeleteObject", wt.BOOL, handle)(font)
        api("DeleteDC", wt.BOOL, handle)(dc)


def _keycap_paths(label):
    if label == "Enter":
        return [[(875, 375), (985, 375), (985, 735), (520, 735), (654, 869),
                 (575, 948), (309, 682), (575, 416), (654, 495), (520, 629), (875, 629)]]
    if label == "Space":
        return [[(263, 493), (373, 493), (373, 680), (907, 680),
                 (907, 493), (1017, 493), (1017, 790), (263, 790)]]
    short = {
        "Backspace": "Bksp", "LeftShift": "LShift", "RightShift": "RShift",
        "LeftCtrl": "LCtrl", "RightCtrl": "RCtrl", "Capital": "Caps", "Left": "←", "Up": "↑",
        "Right": "→", "Down": "↓", "Mouse 4": "M4", "Mouse 5": "M5",
        "Wheel Up": "Wh↑", "Wheel Down": "Wh↓", "Multiply": "Num×", "Divide": "Num÷",
        "Decimal": "Num.", "Add": "Num+", "Subtract": "Num−", "OemPlus": "+",
        "OemMinus": "−", "OemComma": ",", "OemPeriod": ".",
        "PageUp": "PgUp", "PageDown": "PgDn", "NumLock": "NumLk",
    }
    name = "N" + label[-1] if re.fullmatch(r"NumPad[0-9]", label) else short.get(label, label)
    paths = _letter_paths(name)
    xs, ys = zip(*(point for polygon in paths for point in polygon))
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    # 长键名也塞进圆形面：按高度与外接圆双重约束缩放。
    scale = min(630 / max(1, height), 1000 / max(1, math.hypot(width, height)))
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    return [[(round(640 + (x - cx) * scale), round(640 + (y - cy) * scale))
             for x, y in polygon] for polygon in paths]


def _vector_shape(shape_id, color, paths):
    # DefineShape3 + 单色填充；所有坐标落在电影自带的 64px 键帽单元里。
    bits = []

    def put(value, width):
        bits.append(format(value & ((1 << width) - 1), f"0{width}b"))

    def finish():
        stream = "".join(bits)
        bits.clear()
        return int(stream.ljust((len(stream) + 7) // 8 * 8, "0"), 2).to_bytes(
            (len(stream) + 7) // 8, "big")

    def signed_width(*values):
        return max((v if v >= 0 else ~v).bit_length() + 1 for v in values)

    put(12, 5)
    for value in (0, 1280, 0, 1280):
        put(value, 12)
    header = struct.pack("<H", shape_id) + finish() + bytes((1, 0, *color, 255, 0, 0x10))
    for points in paths:
        if len(points) < 3:
            continue
        x, y = points[0]
        put(5, 6)  # MoveTo + FillStyle1
        width = signed_width(x, y)
        put(width, 5)
        put(x, width)
        put(y, width)
        put(1, 1)
        for point in points[1:] + points[:1]:
            if len(point) == 4:
                cx, cy, nx, ny = point
                deltas = (cx - x, cy - y, nx - cx, ny - cy)
                width = max(2, signed_width(*deltas))
                put(2, 2)  # CurvedEdgeRecord
                put(width - 2, 4)
                for delta in deltas:
                    put(delta, width)
                x, y = nx, ny
                continue
            nx, ny = point
            dx, dy = nx - x, ny - y
            if dx or dy:
                width = max(2, signed_width(dx, dy))
                put(3, 2)
                put(width - 2, 4)
                put(1, 1)
                put(dx, width)
                put(dy, width)
            x, y = nx, ny
    put(0, 6)
    return _tag(32, header + finish())


def _cap_outline(radius):
    def polar(angle, distance):
        return round(640 + distance * math.cos(angle)), round(640 + distance * math.sin(angle))

    path = [polar(0, radius)]
    for i in range(8):
        mid = (i + .5) * math.pi / 4
        control = polar(mid, radius / math.cos(math.pi / 8))
        path.append(control + polar((i + 1) * math.pi / 4, radius))
    return [path]


def replace_button_glyphs(movie, bindings):
    if not movie.startswith(b"GFX") or _EXPORT not in movie:
        return None
    start = 12 + (5 + 4 * (movie[8] >> 3) + 7) // 8
    tags = list(_tags(movie, start))
    symbols = {}
    child_actions = {}
    for kind, data, _ in tags:
        if kind != 56:
            continue
        pos = 2
        for _ in range(struct.unpack_from("<H", data)[0]):
            child, = struct.unpack_from("<H", data, pos)
            end = data.index(0, pos + 2)
            name = data[pos + 2:end]
            pos = end + 1
            if name.startswith(_EXPORT):
                try:
                    action = _BUTTON_ACTION.get(int(name[len(_EXPORT):]))
                except ValueError:
                    action = None
                cap = bindings.get(("INPUT_" + action).encode()) if action else None
                if cap:
                    symbols[child] = cap[1:-1].decode("ascii")
                    child_actions[child] = action
    if not symbols:
        return None
    shapes, sprites, shared = {}, {}, {}
    available = set()
    for kind, data, _ in tags:
        if kind != 39:
            continue
        sprite, = struct.unpack_from("<H", data)
        if sprite not in symbols:
            continue
        available.add(child_actions[sprite])
        placed = list(_tags(data, 4))
        if any(k != 26 or p[:1] != b"\x06" for k, p, _ in placed[:-1]) or placed[-1][0] != 0:
            raise ValueError("Unsupported input icon sprite layout.")
        ids = [struct.unpack_from("<H", p, 3)[0] for _, p, _ in placed[:-1]]
        if len(ids) < 3 or any(i in shapes for i in ids):
            raise ValueError("Unsupported input icon shape dictionary.")
        shapes.update(dict.fromkeys(ids, b""))
        layers = []
        for i, key in enumerate(("outer", "inner", "label:" + symbols[sprite])):
            if key not in shared:
                paths = _cap_outline(618 if i == 0 else 578) if i < 2 else _keycap_paths(symbols[sprite])
                color = (250, 250, 250) if i == 1 else (20, 20, 24)
                shapes[ids[i]] = _vector_shape(ids[i], color, paths)
                shared[key] = ids[i]
            layers.append(_tag(26, struct.pack("<BHHB", 6, i + 1, shared[key], 0)))
        sprites[sprite] = _tag(39, data[:4] + b"".join(layers) + _tag(0, b""))
    if sprites.keys() != symbols.keys():
        raise ValueError("Incomplete input icon library.")
    body = bytearray(movie[:start])
    for kind, data, raw in tags:
        lookup = shapes if kind == 32 else sprites if kind == 39 else {}
        body.extend(lookup.get(int.from_bytes(data[:2], "little"), raw))
    if len(body) > len(movie):
        raise ValueError("Keyboard glyphs exceed the input icon movie capacity.")
    missing = sorted(set(_BUTTON_ACTION.values()) - available)
    meta = {
        "glyphs": len(sprites),
        "available": len(available),
        "missing_actions": missing,
    }
    return bytes(body).ljust(len(movie), b"\0"), meta


def replace_labels(resource, bindings):
    if len(resource) < 0x60 or resource[16:21] != b"0DRPz":
        return None
    table = struct.unpack_from("<Q", resource, 0x38)[0] - _BASE
    count = struct.unpack_from("<I", resource, 0x48)[0]
    if count != 4 or not 0x50 <= table <= len(resource) - 16 * count:
        return None
    fields = list(struct.iter_unpack("<IIQ", resource[table:table + 16 * count]))
    if [f[0] for f in fields] != [0xa8478889, 0x99331089, 0x101, 0x10]:
        return None
    _, size, pointer = fields[-1]
    start = pointer - _BASE
    if size == 0 or start < 0x50 or start + size > len(resource):
        return None
    pool = bytearray(resource[start:start + size])
    offset = changes = 0

    def key_legend(match):
        cap = bindings.get(match[1], match[0])
        return _TEXT_LEGENDS.get(cap, cap)

    for entry in bytes(pool).split(b"\0")[:-1]:
        if b"~INPUT_" in entry:
            updated = _TOKEN.sub(key_legend, entry)
            if updated != entry and len(updated) <= len(entry):
                # 保持其它字符串的地址和所有索引偏移不变。
                pool[offset:offset + len(entry)] = updated.ljust(len(entry), b"\0")
                changes += 1
        offset += len(entry) + 1
    if changes:
        return resource[:start] + pool + resource[start + size:], changes
    return None


def replacements(archive, bindings):
    if archive[:4] != b"9FPR":
        return
    # RPF9：0x04 是加密 TOC 的结束偏移，不是数据区起点。数据区从
    # align16(64 + toc_end) 开始；从 toc_end 直接扫会把加密 TOC 当候选，
    # 既慢又可能命中随机 zlib 头。与 shader_source 用同一套定位方式。
    toc_end = int.from_bytes(archive[4:8], "little")
    start = ((64 + toc_end + 15) // 16) * 16
    if not 64 <= start < len(archive):
        return
    occupied = start
    for header in _ZLIB.finditer(archive, start):
        pos = header.start()
        if pos % 16 or pos < occupied:
            continue
        try:
            # GFX 的 input_icons 导出名不一定在压缩流最前面的 112 字节里；
            # 旧版只解 112 字节，遇到中文版会把整个资源误判成“不是键帽电影”，
            # 于是 prepare_session 返回 0 个可替换图标、启动被中止。
            prefix = zlib.decompressobj().decompress(archive[pos:pos + 1024], 4096)
            glyph_movie = prefix.startswith(b"GFX") and b"input_icons" in prefix
            if not glyph_movie and prefix[16:21] != b"0DRPz":
                continue
            decoder = zlib.decompressobj()
            data = archive[pos:pos + 2 * 1024 * 1024]
            resource = decoder.decompress(data, 16 * 1024 * 1024)
            if not decoder.eof:
                continue
        except zlib.error:
            continue
        length = len(data) - len(decoder.unused_data)
        occupied = pos + length
        result = replace_button_glyphs(resource, bindings) if glyph_movie else replace_labels(resource, bindings)
        if result:
            if glyph_movie:
                updated, meta = result
                changes = int(meta.get("glyphs") or 0)
            else:
                updated, changes = result
                meta = None
            # 不同语言的字符串池压缩块大小不同；不越过下一条记录。
            for memory in (8, 4, 3, 5, 6, 2):
                encoder = zlib.compressobj(9, zlib.DEFLATED, 15, memory)
                compressed = encoder.compress(updated) + encoder.flush()
                if len(compressed) <= length:
                    yield pos, compressed.ljust(length, b"\0"), changes, glyph_movie, meta
                    break
            else:
                if glyph_movie:
                    raise ValueError("The mapped HUD icon library does not fit this title archive.")


def create_copy(source: Path, destination: Path, bindings: dict[bytes, bytes]):
    """只在共享按钮库真的替换成功时才产出副本；返回文字/图标/可用数/缺失动作。"""
    source = Path(source)
    destination = Path(destination)
    with source.open("rb") as stream:
        if source.stat().st_size < 8:
            return 0, 0, 0, []
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as archive:
            patches = list(replacements(archive, bindings))
        glyphs = sum(n for _, _, n, is_movie, _ in patches if is_movie)
        if not glyphs:
            return 0, 0, 0, []
        with destination.open("xb") as output:
            shutil.copyfileobj(stream, output, 1024 * 1024)
            for pos, data, _, _, _ in patches:
                output.seek(pos)
                output.write(data)
    texts = sum(n for _, _, n, is_movie, _ in patches if not is_movie)
    available = sum(int((meta or {}).get("available") or n)
                    for _, _, n, is_movie, meta in patches if is_movie)
    missing = sorted({a for _, _, _, is_movie, meta in patches if is_movie
                      for a in ((meta or {}).get("missing_actions") or [])})
    return texts, glyphs, available, missing


def _keycap_label(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    if value.lower().startswith("mouse"):
        return _SHORT_KEYS.get(value, _SHORT_KEYS.get(value.replace("Mouse", "Mouse"), value))
    return _SHORT_KEYS.get(value, value)


def normalize_bindings(raw: dict) -> dict[bytes, bytes]:
    """从唯一真源生成 INPUT_ -> [Key]；与启动器和引擎 keymap 使用同一键名。"""
    if not isinstance(raw, dict):
        raw = {}
    raw, _notes = kb.normalize_game_keys(raw, legacy=False)
    result: dict[bytes, bytes] = {}
    for action, (source, fixed) in _ACTION_SOURCE.items():
        label = fixed if source == "__fixed__" else _keycap_label(raw.get(source) or "")
        if not label or len(label.encode("ascii", "ignore")) != len(label):
            continue
        result[("INPUT_" + action).encode()] = ("[" + label[:6] + "]").encode()
    for token, source in _TEXT_ACTIONS.items():
        label = _keycap_label(raw.get(source) or "")
        if label and len(label.encode("ascii", "ignore")) == len(label):
            result[token.encode()] = ("[" + label[:6] + "]").encode()
    return result


def find_game_exe(game_dir: Path) -> Path | None:
    game_dir = Path(game_dir)
    for name in GAME_EXE_NAMES:
        p = game_dir / name
        if p.is_file():
            return p
    try:
        for p in game_dir.iterdir():
            if p.is_file() and p.suffix.lower() == ".exe" and "scarlett" in p.name.lower():
                return p
    except Exception:
        pass
    return None


def _same_volume(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.splitdrive(str(Path(a).resolve()))[0]) == \
            os.path.normcase(os.path.splitdrive(str(Path(b).resolve()))[0])
    except Exception:
        return False


def _writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / (".victory_wt_" + uuid.uuid4().hex)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False


def _long_path(path) -> str:
    r"""给 Win32 文件 API 加 \\?\ 前缀，绕过 260 字符 MAX_PATH。

    键盘提示会话会硬链接整个游戏目录；GTA6 的 SRL/Launcher 存档目录本身
    就可能超过 200 字符，再拼上 session- 后必炸 WinError 206。统一在
    os.link/os.makedirs/os.scandir 这一层用扩展长度路径，不改用户目录结构。
    """
    p = os.path.abspath(str(path))
    if os.name != "nt":
        return p
    if p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p.lstrip("\\")
    return "\\\\?\\" + p


def _link_tree(src: Path, dst: Path) -> None:
    os.makedirs(_long_path(dst), exist_ok=True)
    try:
        entries = os.scandir(_long_path(src))
    except OSError as e:
        raise RuntimeError(f"无法读取游戏目录 {src}：{e}") from e
    with entries:
        for entry in entries:
            target = os.path.join(str(dst), entry.name)
            if entry.is_symlink():
                raise ValueError("Game folder contains a symbolic link: " + str(entry.path))
            if entry.is_dir(follow_symlinks=False):
                _link_tree(Path(entry.path), Path(target))
            elif entry.is_file(follow_symlinks=False):
                os.link(entry.path, _long_path(target))


def _session_root(game_dir: Path, data_root: Path) -> Path:
    # 硬链接要求同卷；优先游戏所在卷，避免 130 GB 的游戏被实际复制。
    candidates = [Path(game_dir).parent / SESSION_DIR_NAME, Path(data_root) / "cache" / "prompt_sessions"]
    for cand in candidates:
        if _same_volume(cand, game_dir) and _writable_dir(cand):
            return cand
    raise RuntimeError("找不到与游戏同卷的可写目录，无法建立提示修补会话（不会复制游戏本体）。")


def _patch_cache_dir(game_dir: Path, data_root: Path) -> Path:
    for cand in (Path(game_dir).parent / CACHE_DIR_NAME,
                 Path(data_root) / "cache" / "prompt_patch"):
        if _same_volume(cand, game_dir) and _writable_dir(cand):
            return cand
    raise RuntimeError("找不到与游戏同卷的补丁缓存目录。")


def _bindings_digest(bindings: dict[bytes, bytes]) -> str:
    payload = b"\0".join(k + b"=" + v for k, v in sorted(bindings.items()))
    return hashlib.sha256(payload).hexdigest()[:24]


def _cache_key(source: Path, bindings: dict[bytes, bytes]) -> str:
    st = source.stat()
    raw = f"{source.resolve()}|{st.st_size}|{int(st.st_mtime)}|{_bindings_digest(bindings)}|v1940".encode()
    return hashlib.sha256(raw).hexdigest()[:32]


def build_patched_data(source: Path, cache_dir: Path, bindings: dict[bytes, bytes],
                       log=None) -> tuple[Path, int, int, int, list]:
    source = Path(source)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = _cache_key(source, bindings)
    target = Path(cache_dir) / (key + ".data.rpf")
    meta_path = Path(cache_dir) / (key + ".json")
    if target.is_file() and target.stat().st_size == source.stat().st_size:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
        glyphs = int(meta.get("glyphs") or 0)
        if glyphs > 0:
            available = int(meta.get("available") or glyphs)
            missing = list(meta.get("missing_actions") or [])
            _log(log, f"键盘提示：复用已修补的 data.rpf 缓存（{glyphs}/{available} 个键帽）", "dim")
            return target, int(meta.get("texts") or 0), glyphs, available, missing
    temp = target.with_name(target.name + f".{uuid.uuid4().hex}.tmp")
    _log(log, "键盘提示：正在按当前键位修补 data.rpf（首次约 1 秒）…", "dim")
    try:
        texts, glyphs, available, missing = create_copy(source, temp, bindings)
        if not glyphs:
            raise RuntimeError("data.rpf 中没有找到可替换的共享按钮图标（版本可能不兼容）。")
        if temp.stat().st_size != source.stat().st_size:
            raise RuntimeError("修补后的 data.rpf 大小异常。")
        os.replace(temp, target)
        meta_path.write_text(json.dumps({
            "source": str(source), "size": source.stat().st_size,
            "mtime": int(source.stat().st_mtime), "bindings": _bindings_digest(bindings),
            "texts": int(texts), "glyphs": int(glyphs), "available": int(available),
            "missing_actions": list(missing), "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }, ensure_ascii=False), encoding="utf-8")
        extra = ("；该版本共享库缺少 " + "、".join(missing)) if missing else ""
        _log(log, f"键盘提示：已修补 {glyphs}/{available} 个可用按钮图标、{texts} 条文字提示{extra}。", "ok")
        return target, texts, glyphs, available, missing
    finally:
        try:
            if temp.exists():
                temp.unlink()
        except Exception:
            pass


def _same_path(a, b) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except Exception:
        return os.path.normcase(str(a)) == os.path.normcase(str(b))


def _reuse_session(session: Path, game_dir: Path, patched: Path, exe_name: str,
                   digest: str) -> dict | None:
    """V1.9.17：同一 data.rpf + 键位表共用同一 session，F1 重启不会拿到过期路径。"""
    meta_path = session / ".victory_session.json"
    exe = session / exe_name
    if not (session.is_dir() and meta_path.is_file() and exe.is_file()):
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(meta, dict):
        return None
    if not _same_path(meta.get("source"), game_dir):
        return None
    if not _same_path(meta.get("patched"), patched):
        return None
    if str(meta.get("bindings") or "") != digest:
        return None
    try:
        texts = int(meta.get("texts") or 0)
        glyphs = int(meta.get("glyphs") or 0)
        available = max(int(meta.get("available") or 0), glyphs)
        missing = list(meta.get("missing_actions") or [])
    except Exception:
        return None
    return {
        "game_dir": session,
        "game_exe": exe,
        "patched": patched,
        "texts": texts,
        "glyphs": glyphs,
        "available": available,
        "missing_actions": missing,
        "session": session,
        "source": game_dir,
        "reused": True,
    }


def prepare_session(game_dir: Path, data_root: Path, keymap: dict,
                    game_exe: Path | None = None, log=None,
                    protect: Path | None = None) -> dict | None:
    """建立硬链接会话并放入修补后的 data.rpf。失败返回 None，不阻断游戏启动。

    session 名由“源 data.rpf + 键位表”的补丁缓存键派生，而不是每次
    随机 UUID；同一份游戏内容共用同一目录，F1 菜单里保存的旧路径在二次拉起时
    仍然有效。protect 指定的活动会话不会被 cleanup 删除。
    """
    game_dir = Path(game_dir)
    data_root = Path(data_root)
    data_rpf = game_dir / "data.rpf"
    if not data_rpf.is_file():
        _log(log, "键盘提示：游戏目录没有 data.rpf，跳过图标修补。", "warn")
        return None
    exe = Path(game_exe) if game_exe else find_game_exe(game_dir)
    if not exe or not exe.is_file():
        _log(log, "键盘提示：没有找到游戏主程序，跳过图标修补。", "warn")
        return None
    bindings = normalize_bindings(keymap)
    if not bindings:
        _log(log, "键盘提示：键位表为空，跳过图标修补。", "warn")
        return None
    try:
        size = data_rpf.stat().st_size
        if size < 8:
            raise RuntimeError("data.rpf 大小异常（小于 8 字节）")
        with data_rpf.open("rb") as fh:
            if fh.read(4) != b"9FPR":
                raise RuntimeError("data.rpf 头部不是 9FPR，可能不是完整本体或版本不兼容")
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(f"data.rpf 无法读取：{e}")

    cache_dir = _patch_cache_dir(game_dir, data_root)
    patched, texts, glyphs, available, missing = build_patched_data(
        data_rpf, cache_dir, bindings, log)
    available = max(int(available or 0), int(glyphs or 0))
    expected = len(kb.HUD_ICON_ACTIONS)
    expected_tokens = {("INPUT_" + spec["hud"]).encode()
                       for spec in kb.GAME_BINDINGS.values() if "hud" in spec}
    absent_tokens = sorted(x.decode() for x in expected_tokens - set(bindings))
    if absent_tokens or int(glyphs) != expected or available != expected or missing:
        raise RuntimeError(
            f"键盘提示必须完整替换 {expected}/{expected} 个原始图标；"
            f"实际 {int(glyphs)}/{available}，缺少动作：{missing}，缺少绑定：{absent_tokens}")
    digest = _bindings_digest(bindings)
    root = _session_root(game_dir, data_root)
    cleanup_sessions(root, keep=MAX_SESSION_KEEP, protect=protect, min_age_s=600)

    # patched 文件名就是 _cache_key：源 data.rpf + mtime + 键位表 + 补丁版本。
    session_key = str(patched.name).split(".", 1)[0][:16] or uuid.uuid4().hex[:12]
    session = root / ("session-" + session_key)
    reused = _reuse_session(session, game_dir, patched, exe.name, digest)
    if reused is not None:
        _log(log, f"键盘提示：复用修补会话 {session.name}（{reused['glyphs']}/{reused['available']} 个键帽）。", "dim")
        return reused

    # 旧目录内容与当前 data.rpf/键位不一致：不原地覆盖可能仍在被 F1 子进程
    # 使用的目录，改用同前缀的新目录；旧目录交给 cleanup 按年龄回收。
    if session.exists():
        session = root / ("session-" + session_key + "-" + uuid.uuid4().hex[:6])
    try:
        session.mkdir(parents=True, exist_ok=False)
        for item in game_dir.iterdir():
            target = session / item.name
            if item.name.lower() == "data.rpf":
                os.link(patched, target)
            elif item.is_dir():
                _link_tree(item, target)
            elif item.is_file():
                os.link(item, target)
        (session / ".victory_session.json").write_text(json.dumps({
            "source": str(game_dir.resolve()), "patched": str(Path(patched).resolve()),
            "bindings": digest, "glyphs": glyphs,
            "available": available, "missing_actions": missing, "texts": texts,
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }, ensure_ascii=False), encoding="utf-8")
        return {
            "game_dir": session,
            "game_exe": session / exe.name,
            "patched": patched,
            "texts": texts,
            "glyphs": glyphs,
            "available": available,
            "missing_actions": missing,
            "session": session,
            "source": game_dir,
            "reused": False,
        }
    except Exception:
        try:
            shutil.rmtree(_long_path(session), ignore_errors=True)
        except Exception:
            pass
        raise


def cleanup_sessions(root: Path, keep: int = MAX_SESSION_KEEP,
                     protect: Path | None = None, min_age_s: int = 600) -> None:
    """只删自己的 session-；活动会话与年轻会话不删。

    keep 是“最多保留几个”，不是“立刻删到只剩几个”。min_age_s 给 F1 二次
    拉起留窗口：13:57 的 PID 13208 仍然引用旧 session，3 秒内删目录必炸。
    """
    root = Path(root)
    try:
        sessions = sorted((p for p in root.iterdir()
                           if p.is_dir() and p.name.startswith("session-")),
                          key=lambda p: p.stat().st_mtime, reverse=True)
        protected = set()
        if protect:
            try:
                protected.add(os.path.normcase(str(Path(protect).resolve())))
            except Exception:
                protected.add(os.path.normcase(str(protect)))
        now = time.time()
        eligible = []
        for p in sessions:
            try:
                key = os.path.normcase(str(p.resolve()))
                if key in protected:
                    continue
                if now - p.stat().st_mtime < max(0, int(min_age_s)):
                    continue
                eligible.append(p)
            except Exception:
                continue
        for old in eligible[max(0, int(keep)):]:
            shutil.rmtree(_long_path(old), ignore_errors=True)
    except Exception:
        pass


def cleanup_cache(data_root: Path, keep_days: int = 30) -> None:
    cutoff = time.time() - keep_days * 86400
    try:
        for path in (Path(data_root) / "cache" / "prompt_patch").glob("*"):
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
    except Exception:
        pass
