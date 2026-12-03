# coding: utf8
"""D3D12 Agility 精确版本管理。

核心事实：victory.exe 的 D3D12SDKVersion 导出（例如 610）必须和同目录
D3D12Core.dll 的次版本号完全一致；D3D12SDKPath 决定去哪个子目录找。
旧启动器永远复制 bin/D3D12 的 610，遇到 618/620 分支就会创建设备失败
（黑屏/exit 1/0x887E0003）。本模块按 exe 的真实导出值选/补运行时。
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import victory_launcher as core

NUGET_INDEX = "https://api.nuget.org/v3-flatcontainer/microsoft.direct3d.d3d12/index.json"
NUGET_PKG = ("https://api.nuget.org/v3-flatcontainer/microsoft.direct3d.d3d12/"
             "{ver}/microsoft.direct3d.d3d12.{ver}.nupkg")
KNOWN_VERSIONS = (600, 602, 606, 608, 610, 611, 613, 614, 615, 616, 618, 619, 620)
_MIN_VER = (1, 600)


def sdk_info(exe) -> dict:
    exe = Path(exe)
    if not exe.is_file():
        return {"exports": False, "sdk": 0, "path": "", "error": "exe 不存在"}
    info = core.pe_info(exe)
    names = set(info.get("names") or [])
    sdk = int(info.get("sdk_version") or 0)
    raw_path = str(info.get("sdk_path") or "").strip()
    return {"exports": bool("D3D12SDKVersion" in names and "D3D12SDKPath" in names),
            "sdk": sdk, "path": raw_path, "error": ""}


def safe_sdk_path(exe, raw: str) -> Path:
    """把 D3D12SDKPath 变成 exe 同目录下的安全相对目录。"""
    text = (raw or "").strip().strip('"').replace("/", "\\")
    if text.startswith(".\\"):
        text = text[2:]
    if not text:
        text = "D3D12"
    if os.path.isabs(text) or ".." in text.split("\\"):
        return Path(exe).parent / "D3D12"
    parts = [p for p in text.split("\\") if p and p not in (".",)]
    if not parts:
        parts = ["D3D12"]
    return Path(exe).parent.joinpath(*parts)


def _core_matches(path: Path, sdk: int) -> bool:
    if not path.is_file() or path.stat().st_size < 1024 * 1024:
        return False
    try:
        if core.dll_version(path):
            return core.version_tuple(core.dll_version(path))[1] == sdk
        return False
    except Exception:
        return False


def candidates(root, sdk: int) -> list:
    """在包内找和 sdk 匹配的 D3D12Core.dll；按目录优先级返回。"""
    root = Path(root)
    out = []
    roots = [root / "assets" / "d3d12", root / "payload_bin" / "d3d12",
             root / "bin" / "d3d12", root / "bin" / "D3D12"]
    # 实际运行库可能在 exe 同目录（launcher_py / LocalAppData），不能只看 root。
    try:
        runtime_bin = core.runtime_bin_root(root)
        roots[:0] = [runtime_bin / "D3D12", runtime_bin / "d3d12",
                     runtime_bin / "nvidia" / "D3D12"]
    except Exception:
        pass
    # PyInstaller 单文件：assets 在 _MEIPASS，不在 exe 所在的可写根目录。
    try:
        import sys
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots[:0] = [Path(meipass) / "assets" / "d3d12",
                         Path(meipass) / "payload_bin" / "d3d12"]
    except Exception:
        pass
    for base in roots:
        if not base.is_dir():
            continue
        try:
            for dirpath, dirnames, filenames in os.walk(base):
                if "D3D12Core.dll" in filenames:
                    p = Path(dirpath) / "D3D12Core.dll"
                    if _core_matches(p, sdk):
                        out.append(p)
                if len(out) >= 6:
                    break
        except Exception:
            continue
    return out


def _find_layers(root, sdk: int) -> Path | None:
    """找同版本的 d3d12SDKLayers.dll；优先和匹配 core 同目录的副本。"""
    for core_path in candidates(root, sdk):
        p = core_path.parent / "d3d12SDKLayers.dll"
        try:
            if p.is_file() and p.stat().st_size > 512 * 1024:
                return p
        except Exception:
            continue
    # 没匹配 core 时，退一步找任意带 x64 layers 的目录（只在版本未知时用）。
    root = Path(root)
    for base in (core.runtime_bin_root(root) / "D3D12", root / "bin" / "D3D12"):
        p = base / "d3d12SDKLayers.dll"
        try:
            if p.is_file() and p.stat().st_size > 512 * 1024:
                return p
        except Exception:
            continue
    return None


def inventory(root) -> list:
    """列出包内已有的 Agility 版本，给 UI/构建脚本看。"""
    root = Path(root)
    seen = {}
    for base in (root / "assets" / "d3d12", root / "bin" / "d3d12",
                 root / "bin" / "D3D12"):
        if not base.is_dir():
            continue
        try:
            for dirpath, _dirs, files in os.walk(base):
                if "D3D12Core.dll" not in files:
                    continue
                p = Path(dirpath) / "D3D12Core.dll"
                try:
                    ver = core.dll_version(p)
                    seen.setdefault(core.version_tuple(ver)[1], (ver, str(p)))
                except Exception:
                    pass
        except Exception:
            pass
    return [{"sdk": k, "version": v[0], "path": v[1]}
            for k, v in sorted(seen.items())]


def _verify_signature(path: Path) -> tuple[bool, str]:
    try:
        ps = (f"$s=(Get-AuthenticodeSignature -LiteralPath "
              f"'{(str(path).replace(chr(39), chr(39)*2))}').Status;"
              "Write-Output $s")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                            "-Command", ps], capture_output=True, text=True,
                           timeout=25, creationflags=0x08000000)
        status = (r.stdout or "").strip()
        return (status.lower() == "valid", status or "未返回状态")
    except Exception as e:
        return (False, str(e))


def _nuget_version(sdk: int, timeout: int = 15) -> str:
    req = urllib.request.Request(NUGET_INDEX, headers={"User-Agent": "VIctory-launcher"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read().decode("utf-8", "replace")
    import json
    versions = json.loads(data).get("versions") or []
    matches = [v for v in versions if str(v).startswith(f"1.{sdk}.")]
    if not matches:
        raise RuntimeError(f"NuGet 没有 1.{sdk}.x 的 D3D12 包")
    # 1.610.2 这种稳定版；排除预览/rc
    stable = [v for v in matches if "-" not in v]
    return (stable or matches)[-1]


def download(sdk: int, dest_dir: Path, log=None, timeout: int = 40) -> dict:
    """从 NuGet 下载并解出 x64 D3D12Core/d3d12SDKLayers，返回本地目录。"""
    log = log or (lambda *a: None)
    ver = _nuget_version(sdk, timeout=min(timeout, 20))
    url = NUGET_PKG.format(ver=ver)
    log(f"下载 D3D12 Agility {ver}：{url}", "dim")
    req = urllib.request.Request(url, headers={"User-Agent": "VIctory-launcher"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        blob = r.read()
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        wanted = {}
        for n in z.namelist():
            base = n.rsplit("/", 1)[-1].lower()
            if base in ("d3d12core.dll", "d3d12sdklayers.dll") and "x64" in n.lower():
                wanted.setdefault(base, n)
        if "d3d12core.dll" not in wanted:
            raise RuntimeError("NuGet 包里没有 x64 D3D12Core.dll")
        for base, member in wanted.items():
            out = dest_dir / ("D3D12Core.dll" if base == "d3d12core.dll"
                              else "d3d12SDKLayers.dll")
            with z.open(member) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
    ok, status = _verify_signature(dest_dir / "D3D12Core.dll")
    if not ok:
        raise RuntimeError(f"D3D12Core.dll 数字签名无效（{status}）")
    return {"version": ver, "dir": str(dest_dir)}


def _copy_runtime_pair(src_dir: Path, target: Path, sdk: int = 0,
                       copy_core: bool = True) -> tuple[list[str], list[str]]:
    """把 core/layers 原子复制到 target；同版本同尺寸不覆盖。返回（已复制，失败）。"""
    copied, failed = [], []
    target.mkdir(parents=True, exist_ok=True)
    for name in ("D3D12Core.dll", "d3d12SDKLayers.dll"):
        if name == "D3D12Core.dll" and not copy_core:
            continue
        s = Path(src_dir) / name
        d = target / name
        if not s.is_file():
            continue
        try:
            if d.is_file() and d.stat().st_size == s.stat().st_size:
                # layers 没有导出可比对；同尺寸视为已是同一份，保留用户原文件。
                if name != "D3D12Core.dll" or not sdk or _core_matches(d, sdk):
                    continue
            if d.exists():
                try:
                    shutil.copy2(core.long_path(d), core.long_path(
                        d.with_name(d.name + f".victory_backup_{core.now_stamp()}")))
                except Exception:
                    pass
            core._atomic_copy_file(s, d)
            copied.append(name)
        except Exception as e:
            failed.append(f"{name}: {e}")
    return copied, failed


def _download_pair(sdk: int, log=None, timeout: int = 40) -> Path | None:
    tmp = Path(tempfile.mkdtemp(prefix=f"d3d12_{sdk or 'sys'}_"))
    got = download(sdk, tmp, log=log, timeout=timeout)
    log(f"D3D12 {got['version']} 已下载并通过签名校验", "ok")
    return tmp


def provision(exe, root, allow_download: bool = True, log=None,
              timeout: int = 40, require_core: bool = False) -> dict:
    """确保 exe 旁边的 D3D12Core 与它的 D3D12SDKVersion 精确匹配。

    · 无 SDK 导出（fox 等）：默认 needed=False；分支明确 require_core 时，
      仍补齐 exe 同目录的 D3D12Core/layers（Scarlett 原包要求同目录齐全）。
    · 已有匹配 core：不覆盖 core；缺失的 layers 从同版本副本补齐（不再直接
      返回“无需改动”而把 layers 漏掉）。
    · 不匹配：从包内 assets/bin 找；找不到再按需从 NuGet 下载并验签。
    """
    log = log or (lambda *a: None)
    exe = Path(exe)
    info = sdk_info(exe)
    if not info["exports"]:
        if not require_core:
            return {"ok": True, "needed": False, "sdk": 0, "path": "",
                    "layers": False, "message": "该层没有 D3D12SDK 导出，走系统 D3D12"}
        # 分支（NVIDIA/Scarlett）目录没有导出时，仍按同目录 D3D12 运行库检查。
        target = Path(exe).parent / "D3D12"
        core_path = target / "D3D12Core.dll"
        if not core_path.is_file() or core_path.stat().st_size < 1024 * 1024:
            src_dir = None
            try:
                rb = core.runtime_bin_root(root) / "D3D12"
                if (rb / "D3D12Core.dll").is_file():
                    src_dir = rb
            except Exception:
                pass
            if src_dir is None:
                for cand in (Path(root) / "bin" / "D3D12",
                             Path(root) / "payload_bin" / "D3D12"):
                    if (cand / "D3D12Core.dll").is_file():
                        src_dir = cand
                        break
            if src_dir is None and allow_download:
                try:
                    src_dir = _download_pair(610, log=log, timeout=timeout)
                except Exception as e:
                    return {"ok": False, "needed": True, "sdk": 0,
                            "path": str(target), "layers": False,
                            "message": f"该分支要求同目录 D3D12Core，但包内没有且下载失败：{e}"}
            if src_dir is None:
                return {"ok": False, "needed": True, "sdk": 0,
                        "path": str(target), "layers": False,
                        "message": "该分支要求同目录 D3D12Core，但包内没有副本"}
            copied, failed = _copy_runtime_pair(src_dir, target, 0)
            ok = core_path.is_file() and core_path.stat().st_size > 1024 * 1024
            return {"ok": ok, "needed": True, "sdk": 0, "path": str(target),
                    "layers": (target / "d3d12SDKLayers.dll").is_file(),
                    "copy": bool(copied), "copied": copied, "failed": failed,
                    "message": ("已补齐分支 D3D12 同目录 core/layers"
                                if ok else "复制后仍缺 D3D12Core.dll")}
        layers = target / "d3d12SDKLayers.dll"
        layers_ok = layers.is_file() and layers.stat().st_size > 512 * 1024
        copied = []
        if not layers_ok:
            src = _find_layers(root, 0)
            if src:
                copied, failed = _copy_runtime_pair(src.parent, target, 0, copy_core=False)
                layers_ok = layers.is_file()
            elif allow_download:
                try:
                    src_dir = _download_pair(610, log=log, timeout=timeout)
                    copied, failed = _copy_runtime_pair(src_dir, target, 0, copy_core=False)
                    layers_ok = layers.is_file()
                except Exception as e:
                    log(f"layers 自动补齐失败（不影响启动）：{e}", "dim")
        return {"ok": True, "needed": True, "sdk": 0, "path": str(target),
                "version": core.dll_version(core_path),
                "layers": bool(layers_ok), "copy": bool(copied),
                "copied": copied,
                "message": ("分支 D3D12Core 已就绪；layers 已补齐"
                            if layers_ok else
                            "分支 D3D12Core 已就绪；layers 可选，未找到同版本副本")}
    sdk = int(info["sdk"] or 0)
    if sdk <= 0:
        return {"ok": False, "needed": True, "sdk": 0, "path": info["path"],
                "layers": False,
                "message": "有 D3D12SDK 导出但读不出 SDKVersion（exe 可能损坏）"}
    target = safe_sdk_path(exe, info["path"])
    core_path = target / "D3D12Core.dll"
    layers_path = target / "d3d12SDKLayers.dll"
    if _core_matches(core_path, sdk):
        layers_ok = layers_path.is_file() and layers_path.stat().st_size > 512 * 1024
        copied: list[str] = []
        failed: list[str] = []
        if not layers_ok:
            src = _find_layers(root, sdk)
            if src:
                copied, failed = _copy_runtime_pair(src.parent, target, sdk, copy_core=False)
                layers_ok = layers_path.is_file()
            elif allow_download:
                try:
                    src_dir = _download_pair(sdk, log=log, timeout=timeout)
                    copied, failed = _copy_runtime_pair(src_dir, target, sdk, copy_core=False)
                    layers_ok = layers_path.is_file()
                except Exception as e:
                    log(f"layers 自动补齐失败（不影响启动）：{e}", "dim")
        return {"ok": True, "needed": True, "sdk": sdk, "path": str(target),
                "version": core.dll_version(core_path), "copy": bool(copied),
                "layers": bool(layers_ok), "copied": copied, "failed": failed,
                "downloaded": False,
                "message": ("D3D12Core 已匹配；layers 已补齐"
                            if layers_ok else
                            "D3D12Core 已匹配；layers 是可选调试层，未找到同版本副本")}
    found = candidates(root, sdk)
    src = found[0] if found else None
    downloaded = False
    if not src and allow_download:
        try:
            src_dir = _download_pair(sdk, log=log, timeout=timeout)
            src = src_dir / "D3D12Core.dll"
            downloaded = True
        except Exception as e:
            return {"ok": False, "needed": True, "sdk": sdk, "path": str(target),
                    "layers": False,
                    "message": f"缺匹配的 D3D12Core 1.{sdk}.x，自动下载失败：{e}"}
    if not src or not _core_matches(src, sdk):
        return {"ok": False, "needed": True, "sdk": sdk, "path": str(target),
                "layers": False,
                "message": f"找不到 D3D12Core 1.{sdk}.x（包内没有，下载也未成功）"}
    copied, failed = _copy_runtime_pair(src.parent, target, sdk)
    ok = _core_matches(core_path, sdk)
    layers_ok = layers_path.is_file() and layers_path.stat().st_size > 512 * 1024
    return {"ok": ok, "needed": True, "sdk": sdk, "path": str(target),
            "version": core.dll_version(core_path) if ok else "",
            "layers": bool(layers_ok), "copy": True, "downloaded": downloaded,
            "copied": copied, "failed": failed,
            "message": ("已补齐 D3D12Core 1." + str(sdk) + ".x"
                        + ("（NuGet 下载）" if downloaded else "（包内副本）")
                        + ("，layers 已就绪" if layers_ok else "；layers 可选未补齐")) if ok
            else "复制后版本仍不匹配"}
