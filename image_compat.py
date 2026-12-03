# coding: utf8
"""V2.4.6 victory-image profile build 定点补丁。

现场 b99f876b74d4a77f 构建的 victory-image 在 +0x2237178 执行 int3，
异常码 0x80000003。重建缓存会得到同一个 BLAKE3 构建，所以这里只对
登记过的构建/RVA 做 1 字节 CC -> 90，并保留原文件备份与 sidecar。

安全边界：
· 文件名必须匹配 build 前缀；
· PE 必须是 AMD64；
· RVA 必须落在可执行节内；
· 目标字节必须等于登记的 expect，否则拒绝写入；
· 已经是 replace 时重复执行也安全返回，不重复备份。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import time
from pathlib import Path

PROFILE_PATCHES = {
    "b99f876b74d4a77f": {
        "label": "GXDK profile 930.048.020",
        # 现场日志/截图确认的异常偏移；实际文件偏移由 PE 节表映射。
        "rva": 0x2237178,
        "expect": b"\xCC",
        "replace": b"\x90",
    },
}

PATCH_STATE_NAME = "victory_image_patch.json"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _pe_info(data: bytes) -> dict:
    """解析 DOS/NT/节表，返回 machine、节列表；失败返回 error。"""
    try:
        if len(data) < 0x40 or data[:2] != b"MZ":
            return {"ok": False, "error": "缺少 MZ 头"}
        e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
        if e_lfanew <= 0 or e_lfanew + 24 > len(data):
            return {"ok": False, "error": "PE 头偏移越界"}
        if data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
            return {"ok": False, "error": "缺少 PE 签名"}
        coff = e_lfanew + 4
        machine, nsections = struct.unpack_from("<HH", data, coff)
        size_opt = struct.unpack_from("<H", data, coff + 16)[0]
        opt = coff + 20
        if opt + size_opt > len(data):
            return {"ok": False, "error": "可选头越界"}
        magic = struct.unpack_from("<H", data, opt)[0]
        sections = []
        sec = opt + size_opt
        for i in range(int(nsections)):
            off = sec + i * 40
            if off + 40 > len(data):
                return {"ok": False, "error": "节表越界"}
            name = data[off:off + 8].split(b"\0", 1)[0].decode("ascii", "ignore")
            vsize, va, rawsize, rawptr = struct.unpack_from("<IIII", data, off + 8)
            chars = struct.unpack_from("<I", data, off + 36)[0]
            sections.append({"name": name, "vsize": int(vsize), "va": int(va),
                             "rawsize": int(rawsize), "rawptr": int(rawptr),
                             "chars": int(chars)})
        return {"ok": True, "machine": int(machine), "magic": int(magic),
                "sections": sections}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def rva_to_file_offset(data: bytes, rva: int) -> int:
    """把 RVA 映射到文件偏移；只接受可执行节，失败抛 ValueError。"""
    info = _pe_info(data)
    if not info.get("ok"):
        raise ValueError("不是有效 PE：" + str(info.get("error") or "未知"))
    if int(info.get("machine") or 0) != 0x8664:
        raise ValueError(f"不是 AMD64 PE：machine=0x{int(info.get('machine') or 0):04X}")
    for sec in info.get("sections") or []:
        if not (int(sec["chars"]) & 0x20000000):
            continue
        start = int(sec["va"])
        span = max(int(sec["vsize"]), int(sec["rawsize"]))
        if start <= int(rva) < start + span:
            delta = int(rva) - start
            if delta >= int(sec["rawsize"]):
                raise ValueError("RVA 落在节的未初始化尾部，文件里没有对应字节")
            off = int(sec["rawptr"]) + delta
            if off < 0 or off >= len(data):
                raise ValueError("映射后的文件偏移越界")
            return off
    raise ValueError(f"RVA 0x{int(rva):X} 不在任何可执行节内")


def build_prefix(value: str) -> str:
    """从文件名/日志/build 字符串里提取 16 位构建前缀。"""
    text = str(value or "").lower()
    for token in PROFILE_PATCHES:
        if token in text:
            return token
    # 文件名 victory-image-<prefix>.dll
    stem = Path(text).name
    if stem.startswith("victory-image-"):
        rest = stem[len("victory-image-"):]
        return rest.split(".", 1)[0]
    return ""


def find_image_module(cache_root, build: str = "", module_path: str = "") -> Path | None:
    """定位与 build 匹配的 victory-image DLL；优先日志里的真实模块路径。"""
    prefix = build_prefix(build) or str(build or "").lower()
    if not prefix:
        return None
    if str(module_path or "").strip():
        p = Path(str(module_path))
        try:
            if p.is_file() and prefix in p.name.lower():
                return p
        except Exception:
            pass
    root = Path(str(cache_root or ""))
    if not root.is_dir():
        return None
    hits = []
    try:
        for p in root.rglob("victory-image-*.dll"):
            try:
                if p.is_file() and prefix in p.name.lower():
                    hits.append(p)
            except Exception:
                continue
    except Exception:
        return None
    if not hits:
        return None
    return max(hits, key=lambda p: (p.stat().st_mtime, str(p).lower()))


def _write_state(module: Path, state: dict):
    try:
        (Path(module).parent / PATCH_STATE_NAME).write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def patch_profile_image(module_path, build: str = "", log=None) -> dict:
    """对单个 DLL 做定点补丁，返回 status: already/patched/refused/error。"""
    def note(text, level="info"):
        if callable(log):
            try:
                log(text, level)
            except TypeError:
                try:
                    log(text)
                except Exception:
                    pass
            except Exception:
                pass

    p = Path(str(module_path or ""))
    prefix = build_prefix(build) or build_prefix(p.name)
    spec = PROFILE_PATCHES.get(prefix)
    if not spec:
        return {"ok": False, "status": "refused", "error": f"未登记的构建：{prefix or build}"}
    if not p.is_file():
        return {"ok": False, "status": "refused", "error": f"文件不存在：{p}"}
    if prefix not in p.name.lower():
        return {"ok": False, "status": "refused",
                "error": f"文件名与构建指纹不符：{p.name}"}
    try:
        data = p.read_bytes()
        off = rva_to_file_offset(data, int(spec["rva"]))
        before = data[off:off + len(spec["expect"])]
        if before == spec["replace"]:
            state = {"status": "already", "build": prefix, "module": str(p),
                     "rva": hex(int(spec["rva"])), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
            _write_state(p, state)
            note(f"victory-image 补丁已存在：{p.name} +0x{int(spec['rva']):X}", "dim")
            return {"ok": True, "status": "already", "path": str(p),
                    "offset": off, "state": state}
        if before != spec["expect"]:
            got = before.hex().upper() or "空"
            return {"ok": False, "status": "refused",
                    "error": (f"目标字节与登记不符：+0x{int(spec['rva']):X} 实际 {got}，"
                              f"期望 {spec['expect'].hex().upper()}；拒绝写入"),
                    "path": str(p), "offset": off}
        before_sha = hashlib.sha256(data).hexdigest()
        backup_dir = p.parent / ".victory_patch_backup"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"{p.name}.{before_sha[:12]}.orig"
        if not backup.is_file():
            shutil.copy2(p, backup)
        patched = bytearray(data)
        patched[off:off + len(spec["replace"])] = spec["replace"]
        tmp = p.with_name(p.name + ".v246.tmp")
        tmp.write_bytes(bytes(patched))
        os.replace(tmp, p)
        after_sha = _sha256_file(p)
        state = {
            "status": "patched", "build": prefix, "label": spec.get("label", ""),
            "module": str(p), "rva": hex(int(spec["rva"])), "offset": int(off),
            "before": spec["expect"].hex().upper(),
            "after": spec["replace"].hex().upper(),
            "before_sha256": before_sha, "after_sha256": after_sha,
            "backup": str(backup), "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _write_state(p, state)
        note(f"victory-image 已打补丁：{p.name} +0x{int(spec['rva']):X} "
             f"{state['before']}→{state['after']}", "ok")
        return {"ok": True, "status": "patched", "path": str(p),
                "offset": off, "state": state}
    except Exception as exc:
        return {"ok": False, "status": "error", "path": str(p), "error": str(exc)}


def ensure_profile_patch(cache_root, build: str = "", module_path: str = "",
                         log=None) -> dict:
    """在映像缓存里找目标 DLL 并打补丁；找不到返回 not_found。"""
    prefix = build_prefix(build) or str(build or "")
    if not prefix:
        return {"ok": False, "status": "not_found", "error": "没有 build 指纹"}
    mod = find_image_module(cache_root, prefix, module_path)
    if mod is None:
        return {"ok": False, "status": "not_found",
                "error": f"缓存里没有 victory-image-{prefix}*.dll"}
    return patch_profile_image(mod, prefix, log=log)


def image_patch_state(module_path) -> dict:
    p = Path(str(module_path or ""))
    if not p.is_file():
        return {}
    try:
        state = json.loads((p.parent / PATCH_STATE_NAME).read_text(encoding="utf-8"))
        if isinstance(state, dict) and Path(str(state.get("module") or "")).name == p.name:
            return state
    except Exception:
        pass
    return {}
