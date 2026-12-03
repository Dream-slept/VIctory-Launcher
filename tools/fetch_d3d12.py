# coding: utf8
"""预取 D3D12 Agility 多版本到 assets/d3d12/<sdk>/，供 PyInstaller 打包。

用法：
  python tools/fetch_d3d12.py            # 全部
  python tools/fetch_d3d12.py 610 620    # 指定次版本
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import d3d12_runtime  # noqa: E402

# 每个次版本选一个稳定 NuGet 版本（不是硬编码全部补丁，只保证同 minor）。
VERSIONS = {
    600: "1.600.10", 602: "1.602.4", 606: "1.606.4", 608: "1.608.3",
    610: "1.610.5", 611: "1.611.2", 613: "1.613.3", 614: "1.614.1",
    615: "1.615.1", 616: "1.616.1", 618: "1.618.5", 619: "1.619.6",
    620: "1.620.2",
}


def main(argv):
    wanted = [int(x) for x in argv[1:]] if len(argv) > 1 else list(VERSIONS)
    out_root = ROOT / "assets" / "d3d12"
    out_root.mkdir(parents=True, exist_ok=True)
    failed = []
    for sdk in wanted:
        ver = VERSIONS.get(sdk)
        if not ver:
            failed.append((sdk, "没有预置版本号"))
            continue
        dst = out_root / str(sdk)
        core = dst / "D3D12Core.dll"
        if core.is_file():
            try:
                if d3d12_runtime.core.version_tuple(
                        d3d12_runtime.core.dll_version(core))[1] == sdk:
                    print(f"[skip] {sdk} {d3d12_runtime.core.dll_version(core)}")
                    continue
            except Exception:
                pass
        tmp = out_root / f".tmp_{sdk}"
        try:
            got = d3d12_runtime.download(sdk, tmp, log=lambda t, lv="": print(t))
            if d3d12_runtime.core.version_tuple(
                    d3d12_runtime.core.dll_version(tmp / "D3D12Core.dll"))[1] != sdk:
                raise RuntimeError("下载到的 D3D12Core 次版本不匹配")
            dst.mkdir(parents=True, exist_ok=True)
            for name in ("D3D12Core.dll", "d3d12SDKLayers.dll"):
                shutil.copy2(tmp / name, dst / name)
            print(f"[ok] {sdk} -> {got['version']} {dst}")
        except Exception as e:
            failed.append((sdk, str(e)))
            print(f"[fail] {sdk}: {e}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if failed:
        print("FAILED:", failed)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
