# coding: utf8
"""AMD FidelityFX FSR3 两个 DLL 的进程内下载器（V2.1.3）。

以前走 get-amd-fsr.ps1：PowerShell 启动慢、每条线路只重试 2 次、失败就删
.part，网络一抖就从头下。这里共用 download_manager 的断点续传、系统代理
回退和低速换线，仍然只接受构建时验证过的 SHA-256。
"""
from __future__ import annotations

import time
from pathlib import Path

import download_manager as dlman

FILES = {
    "amd_fidelityfx_loader_dx12.dll":
        "e2191d3c0828be45eb8affd4e3ec0378f2293adc345b772a7170edcf3b021ecb",
    "amd_fidelityfx_framegeneration_dx12.dll":
        "e6843252f58b0341a0d80f6a20bc0d840643ee95bc48c22cac08745344577bb6",
}
TAG = "v2.4.0"
BASE = ("https://raw.githubusercontent.com/GPUOpen-LibrariesAndSDKs/"
        f"FidelityFX-SDK/{TAG}/Kits/FidelityFX")
MIRRORS = ("https://gh-proxy.com/", "https://gh-proxy.org/",
           "https://ghfast.top/", "")


def _urls(name: str) -> list[str]:
    direct = f"{BASE}/signedbin/{name}"
    return [(m + direct) if m else direct for m in MIRRORS]


def _sha_ok(path: Path, want: str) -> bool:
    try:
        return dlman.sha256_file(path) == want.lower()
    except Exception:
        return False


def _write(progress: Path | None, pct: float, stage: str,
           recv: int = 0, total: int = 0) -> None:
    if not progress:
        return
    # 共用 NVIDIA 的进度写入器：字段、速度采样和原子替换完全一致。
    try:
        import nvidia_sdk_install as nv
        nv._write_progress(progress, pct, stage, recv=recv, total=total)
    except Exception:
        pass


def complete(target: Path) -> bool:
    for name, want in FILES.items():
        p = Path(target) / name
        if not p.is_file() or not _sha_ok(p, want):
            return False
    return True


def install(target: Path, progress_file: Path | None = None, log=None) -> None:
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    if complete(target):
        _write(progress_file, 100, "AMD FSR3 组件已存在且 SHA-256 正确")
        return
    import nvidia_sdk_install as nv
    count = len(FILES)
    for idx, (name, want) in enumerate(FILES.items()):
        dest = target / name
        if dest.is_file() and _sha_ok(dest, want):
            continue
        base_pct = 100.0 * idx / count

        def cb(d, _base=base_pct, _name=name):
            pct = _base + (float(d.get("pct") or 0) * (100.0 / count) / 100.0)
            _write(progress_file, pct, f"下载 AMD FSR3 {_name}",
                   int(d.get("recv") or 0), int(d.get("total") or 0))

        if log:
            log(f"AMD FSR3 下载 {name}（{idx + 1}/{count}，断点续传）")
        _write(progress_file, base_pct, f"连接 AMD FSR3 下载源：{name}")
        dlman.download_file(_urls(name), dest, progress=cb, retries=4,
                            timeout=30.0, sha256=want,
                            low_speed_seconds=18.0, min_speed=40 * 1024)
        # SHA 已由下载器校验；再加一层 Windows Authenticode，和旧脚本一致。
        if not nv._authenticode_ok(dest):
            dest.unlink(missing_ok=True)
            raise RuntimeError(f"{name} 未通过 AMD 数字签名校验，已删除")
    # 授权文本不影响功能；失败只写日志，不让整个组件安装失败。
    lic = target / "amd-fidelityfx-license.md"
    if not lic.is_file():
        try:
            dlman.download_file([f"{BASE}/docs/license.md"], lic, retries=2,
                                timeout=20.0)
        except Exception as exc:
            if log:
                log(f"AMD 授权文本下载失败（不影响使用）：{exc}")
    _write(progress_file, 100, "完成")
    if log:
        log("AMD FSR3 两个 DLL 已下载并通过 SHA-256/签名校验")


if __name__ == "__main__":  # 手动排障入口
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("target")
    ap.add_argument("--progress", default="")
    a = ap.parse_args()
    install(Path(a.target), Path(a.progress) if a.progress else None,
            log=lambda m: print(time.strftime("%H:%M:%S"), m))
