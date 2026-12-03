#!/usr/bin/env python3
# coding: utf8
"""启动环境深度体检与安全修复。

参考并移植 series-relay-launcher 的 ComponentLibrary / ComponentSettings /
GameImport 思路（CC BY-NC 4.0）：
  Pumo-Ayla / series-relay-launcher
  https://github.com/Pumo-Ayla/series-relay-launcher
  感谢璞墨Ayla大佬的开源；本启动器借鉴了其代码思路。

和只查“文件在不在”的旧体检不同，这里按组检查：
  游戏本体组：MicrosoftGame.Config、声明 EXE、PE 头、AMD64、9FPR RPF；
  运行库组：victory.exe、D3D12Core/d3d12SDKLayers、VC 运行库；
  数据组：缓存/存档目录可写、磁盘余量、长路径；
  组件组：bin/nvidia 的键帽着色器/Add-on 是否完整（仅提示，不再部署黑屏层）。
修复只做“补缺失、建目录、回收过期临时目录”，不删存档、不覆盖用户文件。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

import victory_launcher as core

REQUIRED_RPF = core.RPF_NAMES
RPF_HEAD = core.RPF_MAGIC


def _read_head(path: Path, size: int) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(size)
    except Exception:
        return b""


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".victory_wt_", dir=str(path))
        os.close(fd)
        os.unlink(name)
        return True
    except Exception:
        return False


def _disk_free(path: Path) -> tuple[float, float]:
    try:
        usage = shutil.disk_usage(str(path))
        return usage.free / (1 << 30), usage.total / (1 << 30)
    except Exception:
        return 0.0, 0.0


def _find_declared_exe(game_dir: Path) -> Path | None:
    cfg = game_dir / "MicrosoftGame.Config"
    if cfg.is_file():
        try:
            # MicrosoftGame.Config 可能是 UTF-8 BOM / UTF-16；errors=ignore 足够定位。
            text = cfg.read_text(encoding="utf-8", errors="ignore")
            for m in re.finditer(r"Executable[^>]*?Name\s*=\s*\"([^\"]+\.exe)\"", text, re.I):
                p = game_dir / m.group(1)
                if p.is_file():
                    return p
            for m in re.finditer(r"\"([^\"]+\.exe)\"", text, re.I):
                p = game_dir / m.group(1)
                if p.is_file():
                    return p
        except Exception:
            pass
    for name in ("game_scarlett_master.exe", "game_anaconda_master.exe"):
        p = game_dir / name
        if p.is_file():
            return p
    try:
        for p in game_dir.glob("*.exe"):
            if p.stat().st_size > 50 << 20:
                return p
    except Exception:
        pass
    return None


def _layout_score(d: Path) -> tuple[int, int]:
    """给候选游戏根打分；只读目录名和少量 stat，不做全盘递归内容扫描。"""
    score = 0
    rpf = 0
    try:
        if (d / "MicrosoftGame.Config").is_file():
            score += 120
        for name in ("game_scarlett_master.exe", "game_anaconda_master.exe"):
            if (d / name).is_file():
                score += 90
        for p in d.glob("*.rpf"):
            if p.is_file():
                rpf += 1
        score += min(rpf, 16) * 8
        for name in REQUIRED_RPF:
            if (d / name).is_file():
                score += 6
    except Exception:
        pass
    return score, rpf


def _resolve_game_root(game_dir: Path, max_depth: int = 3, max_dirs: int = 600) -> Path:
    """自动下钻找实际的游戏根，兼容“外层文件夹套一层/两层”的解压方式。

    真实用户经常把 GTA6.Xbox...CYBERLEEK 放在 E:\\gta6 下，启动器只选到
    E:\\gta6；旧逻辑只在顶层找 MicrosoftGame.Config，于是误报缺声明、RPF 0。
    """
    try:
        if not game_dir or not game_dir.is_dir():
            return game_dir
        base_score, base_rpf = _layout_score(game_dir)
        # 只有“声明 + 主 exe + 至少一个 RPF”三层都像完整游戏根时才提前返回。
        # 旧逻辑单凭 MicrosoftGame.Config 就 +120 提前返回，把外层包装目录
        # 当成游戏根，随后误报“RPF 0 个/主程序缺失”。
        base_exe = _find_declared_exe(game_dir)
        if base_score >= 210 and base_rpf > 0 and base_exe:
            return game_dir
        best = (base_score, -1, game_dir)
        queue = [(game_dir, 0)]
        seen = set()
        n = 0
        while queue and n < max_dirs:
            cur, depth = queue.pop(0)
            try:
                key = str(cur).lower()
            except Exception:
                key = str(cur)
            if key in seen:
                continue
            seen.add(key)
            n += 1
            try:
                entries = list(os.scandir(cur))
            except Exception:
                continue
            for e in entries:
                try:
                    if not e.is_dir(follow_symlinks=False):
                        continue
                    name = e.name.lower()
                    if name.startswith(".") or name in ("windows", "system32", "winsxs",
                                                        "$recycle.bin", "recovery"):
                        continue
                    sub = Path(e.path)
                    sc, rpf = _layout_score(sub)
                    # 允许“只有 exe/只有 rpf”的层继续往下找，但优先完整层。
                    if sc > best[0]:
                        best = (sc, -depth, sub)
                    if depth + 1 < max_depth and sc < 120:
                        queue.append((sub, depth + 1))
                except Exception:
                    continue
        return best[2] if best[0] > 0 else game_dir
    except Exception:
        return game_dir


def _check_game(game_dir: Path) -> tuple[list, list]:
    rows, problems = [], []
    if not game_dir or not game_dir.is_dir():
        return [("游戏本体", "未选择游戏目录", "bad", "先选择含 game_scarlett_master.exe 的目录")], \
            [{"code": "game_dir", "text": "游戏目录不存在或未选择"}]
    # 不把“外层目录”当游戏根：自动下钻到实际含声明/exe/rpf 的那层。
    game_root = _resolve_game_root(game_dir)
    cfg = game_root / "MicrosoftGame.Config"
    exe = _find_declared_exe(game_root)
    nested = str(game_root) != str(game_dir)
    decl_note = "" if not nested else f"已自动定位到 {game_root}"
    rows.append(("游戏目录", str(game_root), "ok" if nested or cfg.is_file() else "warn",
                 decl_note or ("自动识别" if game_root != game_dir else "")))
    rows.append(("游戏声明", "MicrosoftGame.Config 存在" if cfg.is_file() else "缺少 MicrosoftGame.Config",
                 "ok" if cfg.is_file() else "bad", "" if cfg.is_file() else "重新解压完整游戏包"))
    if exe:
        # 不只看 machine==0x8664，还要把 PE32/PE32+ 说清楚。
        # 64 位 victory.exe 的 Rust object 只接受 PE32+，32 位 exe 会报
        # unsupported image: expected PE32+, found Pe32，不能再归类成
        # 含糊的“不是有效 AMD64 PE”。
        arch = core.pe_arch(exe)
        ok = core.is_amd64_pe(exe)
        if ok:
            arch_text = "AMD64 / PE32+"
        elif arch.get("ok"):
            arch_text = (f"{arch.get('pe_kind') or 'PE'} / "
                         f"{arch.get('arch') or '未知'}"
                         f"（machine=0x{int(arch.get('machine') or 0):04X}）")
        else:
            arch_text = "不是有效 PE（缺 MZ/PE 头或被截断）"
        rows.append(("游戏主程序", f"{exe.name} · {arch_text}",
                     "ok" if ok else "bad",
                     "" if ok else "必须是 64 位 AMD64/PE32+；32 位 exe 会让 victory.exe 直接退出"))
        if not ok:
            if arch.get("ok") and arch.get("is64") is False:
                problems.append({"code": "game_exe",
                                 "text": (f"游戏主程序是 32 位 PE32（{arch.get('arch') or 'x86'}），"
                                          "64 位 victory.exe 只接受 AMD64/PE32+；"
                                          "请换 64 位 game_scarlett_master.exe")})
            else:
                problems.append({"code": "game_exe",
                                 "text": f"游戏主程序不是有效 AMD64 PE32+：{arch_text}"})
    else:
        rows.append(("游戏主程序", "未找到声明或主 EXE", "bad", "游戏包不完整"))
        problems.append({"code": "game_exe_missing", "text": "找不到游戏主程序"})

    rpfs = []
    try:
        rpfs = [p for p in game_root.glob("*.rpf") if p.is_file()]
    except Exception:
        pass
    missing = [name for name in REQUIRED_RPF if not (game_root / name).is_file()]
    bad_head = []
    total = 0
    for p in rpfs[:64]:
        try:
            total += p.stat().st_size
        except Exception:
            pass
        if _read_head(p, 4) != RPF_HEAD:
            bad_head.append(p.name)
    appdata_missing = False
    try:
        if cfg.is_file():
            text = cfg.read_text(encoding="utf-8", errors="ignore").lower()
            if "appdata0.rpf" in text and not (game_root / "appdata0.rpf").is_file():
                appdata_missing = True
    except Exception:
        pass
    size_ok = total >= core.RPF_MIN_BYTES
    state = "ok" if not missing and rpfs and not bad_head and size_ok else (
        "bad" if missing or bad_head or appdata_missing else "warn")
    note = ""
    if missing:
        note = "缺 " + "、".join(missing)
    elif bad_head:
        note = "文件头不是 9FPR：" + "、".join(bad_head[:3])
    elif appdata_missing:
        note = "MicrosoftGame.Config 引用了 appdata0.rpf，但文件不存在"
    elif not size_ok:
        note = f"RPF 总量 {total / (1024 ** 3):.1f} GB，低于 {core.RPF_MIN_BYTES / (1024 ** 3):.0f} GB"
    rows.append(("游戏 RPF", f"{len(rpfs)} 个 · {total / (1024 ** 3):.1f} GB",
                 state, note or ("RPF 头正常" if not bad_head else "")))
    if missing:
        problems.append({"code": "game_rpf", "text": "缺少必要 RPF：" + "、".join(missing)})
    if bad_head:
        problems.append({"code": "game_rpf_head", "text": "RPF 文件头损坏：" + "、".join(bad_head[:3])})
    if appdata_missing:
        problems.append({"code": "game_appdata", "text": "缺 appdata0.rpf（0x80000003 已知触发点）"})
    if not size_ok and rpfs:
        problems.append({"code": "game_size", "text": note})
    return rows, problems


def _check_runtime(root: Path, runtime_exe: Path | None) -> tuple[list, list, dict]:
    rows, problems = [], []
    try:
        exe = Path(runtime_exe) if runtime_exe else core.resolve_runtime_exe(root)
        need_core = False
        try:
            kind, agility = core.layer_kind(exe)
            need_core = bool(agility) or exe.parent.name.lower() == "nvidia"
        except Exception:
            need_core = False
        rep = core.runtime_layer_report(root, exe_path=exe, require_core=need_core)
    except Exception as e:
        rep = {"ok": False, "summary": f"运行库检查异常：{e}", "problems": []}
    ok = bool(rep.get("ok"))
    rows.append(("运行库", rep.get("summary") or ("就绪" if ok else "缺文件"),
                 "ok" if ok else "bad", ""))
    for prob in (rep.get("problems") or [])[:4]:
        level = "bad" if str(prob.get("level")) in ("fatal", "bad") else "warn"
        rows.append(("运行库明细", str(prob.get("text") or ""), level,
                     "可在设置里点“运行库自检 / 修复”"))
        problems.append({"code": prob.get("code") or "runtime",
                         "text": str(prob.get("text") or "")})
    return rows, problems, rep


def _check_dirs(root: Path, data_root: Path) -> tuple[list, list]:
    rows, problems = [], []
    cache_dir = core.runtime_cache_root(root)
    for label, path in (("缓存目录", cache_dir), ("存档目录", data_root / "data")):
        good = _writable(path)
        rows.append((label, str(path), "ok" if good else "bad",
                     "" if good else "被只读/安全软件拦截"))
        if not good:
            problems.append({"code": "dir_write", "text": f"{label}不可写：{path}"})
    free, total = _disk_free(root)
    state = "ok" if free >= 8 else "warn" if free >= 3 else "bad"
    rows.append(("磁盘余量", f"{free:.1f} GB 可用 / {total:.1f} GB", state,
                 "建议至少 8 GB，缓存/存档/更新都需要空间"))
    if free < 3:
        problems.append({"code": "disk", "text": f"启动器所在盘只剩 {free:.1f} GB"})
    long_ok = True
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            long_ok = bool(winreg.QueryValueEx(key, "LongPathsEnabled")[0])
    except Exception:
        long_ok = False
    rows.append(("长路径", "已启用" if long_ok else "未启用", "ok" if long_ok else "warn",
                 "" if long_ok else "路径过深时可能打不开缓存/存档"))
    return rows, problems


def _component_path(root: Path, rel: str, runtime_exe: Path | None = None) -> Path:
    """把组件清单里的 bin/... 映射到当前真实运行层。

    NVIDIA 层的 victory.exe 在 bin/nvidia，而清单写的是 bin/victory.exe；
    只按 root/rel 查会误报。优先当前运行库 bin，其次 exe 所在层，最后才回退
    root/rel，保证基础层和 NVIDIA 层都能查对。
    """
    raw = str(rel or "").replace("\\", "/")
    if not raw.startswith("bin/"):
        return Path(root) / raw
    tail = raw[4:]
    candidates = []
    try:
        candidates.append(Path(core.runtime_bin_root(root)) / tail)
    except Exception:
        pass
    if runtime_exe:
        try:
            candidates.append(Path(runtime_exe).parent / tail)
        except Exception:
            pass
    candidates.append(Path(root) / raw)
    for p in candidates:
        try:
            if p.is_file():
                return p
        except Exception:
            continue
    return candidates[0] if candidates else Path(root) / raw


def _check_components(root: Path, runtime_exe: Path | None = None) -> tuple[list, list]:
    """组件按必需/当前层/可选分组，可选组件缺失不报“更新不完整”。

    旧清单没有 required 标记时按组名回退：runtime 必需，其余可选。
    """
    rows, problems = [], []
    manifest = None
    for base in (Path(getattr(sys, "_MEIPASS", "") or ""), Path(__file__).resolve().parent,
                 Path(__file__).resolve().parent / "assets"):
        p = base / "components_manifest.json"
        if p.is_file():
            manifest = p
            break
    nvidia = core.runtime_bin_root(root) / "nvidia"
    expected = [nvidia / "CoolFoxControls.addon64", nvidia / "CoolFoxPcPrompts.fx",
                nvidia / "CoolFoxPcPromptsCN.fx"]
    present = sum(1 for p in expected if p.is_file() and p.stat().st_size > 0)
    rows.append(("组件组", "键帽组件为备份文件（可选，不参与完整性判定）",
                 "na", f"当前存在 {present}/{len(expected)} 个；新 data.rpf 修补不依赖"))
    if not manifest:
        rows.append(("组件清单", "清单缺失（不影响启动）", "na", ""))
        return rows, problems
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        groups = data.get("groups") if isinstance(data, dict) else None
        required_total = required_present = 0
        optional_total = version_diff = 0
        required_missing = []
        if isinstance(groups, list):
            for group in groups:
                gname = str(group.get("name") or "").lower()
                group_required = group.get("required")
                if not isinstance(group_required, bool):
                    group_required = gname == "runtime"
                for item in (group.get("files") or []):
                    rel = str(item.get("path") or "").replace("\\", "/")
                    if not rel:
                        continue
                    req = item.get("required")
                    if not isinstance(req, bool):
                        req = group_required
                    p = _component_path(root, rel, runtime_exe)
                    exists = p.is_file() and p.stat().st_size > 0
                    if req:
                        required_total += 1
                        if exists:
                            required_present += 1
                        else:
                            required_missing.append(rel)
                    else:
                        optional_total += 1
                    try:
                        if exists and int(item.get("size") or 0) > 0 \
                                and p.stat().st_size != int(item.get("size") or 0):
                            version_diff += 1
                    except Exception:
                        pass
        if required_missing:
            rows.append(("组件清单", f"运行库缺 {len(required_missing)} 个",
                         "bad", "必需：" + "、".join(required_missing[:3])))
            problems.append({"code": "components_required",
                             "text": "缺少必需运行库：" + "、".join(required_missing[:3])})
        else:
            note = "版本差异，不计缺失" if version_diff else "可选组件缺失不影响启动"
            rows.append(("组件清单",
                         f"运行库 {required_present}/{required_total} 齐全；"
                         f"附加组件 {optional_total} 项可选",
                         "ok", note))
    except Exception:
        rows.append(("组件清单", "读取失败（不影响启动）", "na", ""))
    return rows, problems


def check(game_dir: Path | None, root: Path, data_root: Path,
          runtime_exe: Path | None = None) -> dict:
    root = Path(root)
    data_root = Path(data_root)
    game_dir = Path(game_dir) if game_dir else None
    rows, problems = [], []
    try:
        import platform
        rows.append(("系统", f"{platform.system()} {platform.release()} · {platform.version()}",
                     "ok" if sys.platform == "win32" else "warn", ""))
    except Exception:
        pass
    g_rows, g_problems = _check_game(game_dir) if game_dir else (
        [("游戏本体", "未选择", "warn", "先选择游戏目录")], [])
    r_rows, r_problems, rep = _check_runtime(root, runtime_exe)
    d_rows, d_problems = _check_dirs(root, data_root)
    c_rows, c_problems = _check_components(root, runtime_exe)
    rows.extend(g_rows + r_rows + d_rows + c_rows)
    problems.extend(g_problems + r_problems + d_problems + c_problems)
    level = "bad" if any(p for p in problems if p.get("code") in ("game_exe", "game_rpf", "runtime")) else (
        "warn" if problems else "ok")
    verdict = ("环境看起来正常。" if level == "ok" else
               "有需要处理的项目，点“一键修复环境”会补目录/运行库并回收过期临时文件。" if level == "warn" else
               "游戏/运行库有硬伤，先按下面的明细修复，否则可能启动失败或黑屏。")
    return {"ok": level == "ok", "level": level, "verdict": verdict, "rows": rows,
            "problems": problems, "runtime": rep, "game_dir": str(game_dir or ""),
            "at": time.strftime("%Y-%m-%d %H:%M:%S")}


def repair(game_dir: Path | None, root: Path, data_root: Path,
           runtime_exe: Path | None = None) -> dict:
    """只做可逆、可解释的修复；返回每一步的真实结果。"""
    root = Path(root)
    data_root = Path(data_root)
    game_dir = Path(game_dir) if game_dir else None
    actions = []
    before = check(game_dir, root, data_root, runtime_exe)
    # 1) 运行库：从内置 payload 原子补齐，失败保留原文件。
    try:
        if not (before.get("runtime") or {}).get("ok"):
            src = core.payload_source_dir()
            if src:
                try:
                    install_root = Path(core.runtime_bin_root(root)).parent
                except Exception:
                    install_root = root
                res = core.repair_runtime(install_root, src, force=True)
                actions.append(("补齐运行库", bool(res.get("ok")),
                                f"补 {res.get('copied', 0)} 个，跳过 {res.get('skipped', 0)} 个"))
            else:
                actions.append(("补齐运行库", False, "找不到内置 payload_bin"))
    except Exception as e:
        actions.append(("补齐运行库", False, str(e)))
    # 2) 游戏自己的 D3D12\D3D12Core.dll。截图里的红字是游戏目录缺 core，
    # 而旧版一键修复只补了启动器 bin，所以点多少次都还在。
    if game_dir:
        try:
            gexe = _find_declared_exe(game_dir)
            if gexe:
                import d3d12_runtime as dr
                drep = dr.provision(gexe, root, allow_download=True,
                                    require_core=True)
                actions.append(("补齐游戏 D3D12", bool(drep.get("ok")),
                                f"{drep.get('path') or gexe.parent}："
                                f"{drep.get('message') or '已处理'}"))
            else:
                actions.append(("补齐游戏 D3D12", False, "没有定位到游戏主 exe"))
        except Exception as e:
            actions.append(("补齐游戏 D3D12", False, str(e)))
    # 3) 目录：只创建，不删除。
    cache_dir = core.runtime_cache_root(root)
    for label, p in (("缓存", cache_dir), ("日志", root / "logs"),
                     ("存档", data_root / "data"),
                     ("存档槽", data_root / "save_library")):
        try:
            p.mkdir(parents=True, exist_ok=True)
            actions.append(("创建" + label + "目录", p.is_dir(), str(p)))
        except Exception as e:
            actions.append(("创建" + label + "目录", False, str(e)))
    # 4) 回收过期临时目录（只碰自己的命名，且超过 24 小时）。
    cutoff = time.time() - 86400
    for parent in (data_root / "save_library", cache_dir, game_dir.parent if game_dir else None):
        if not parent or not parent.is_dir():
            continue
        try:
            for p in parent.glob(".pending-*"):
                if p.is_dir() and p.stat().st_mtime < cutoff:
                    shutil.rmtree(p, ignore_errors=True)
                    actions.append(("回收临时目录", True, str(p)))
        except Exception:
            pass
    try:
        import game_key_prompts as prompts
        if game_dir:
            prompts.cleanup_sessions(game_dir.parent / prompts.SESSION_DIR_NAME,
                                     keep=prompts.MAX_SESSION_KEEP, min_age_s=1800)
        else:
            prompts.cleanup_sessions(cache_dir / "prompt_sessions",
                                     keep=prompts.MAX_SESSION_KEEP, min_age_s=1800)
        actions.append(("回收键帽会话", True,
                        f"保留最近 {prompts.MAX_SESSION_KEEP} 个；30 分钟内不删"))
    except Exception:
        pass
    after = check(game_dir, root, data_root, runtime_exe)
    report = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "actions": actions,
              "before": before.get("level"), "after": after, "ok": after.get("ok")}
    try:
        logs = root / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / f"envcheck_{time.strftime('%Y%m%d_%H%M%S')}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return report
