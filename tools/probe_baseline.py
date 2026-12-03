# coding: utf8
"""P0 基线取证：PE 导出、D3D12 Core 版本、四 DLL 哈希。

不修改游戏/启动器文件，只读。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import victory_launcher as core  # noqa: E402


def one(path: Path) -> dict:
    info = core.pe_info(path) if path.is_file() else {}
    return {
        "path": str(path),
        "exists": path.is_file(),
        "size": path.stat().st_size if path.is_file() else 0,
        "sha256": core.sha256_file(path) if path.is_file() else "",
        "machine": info.get("machine"),
        "is64": info.get("is64"),
        "subsystem": info.get("subsystem"),
        "exports": sorted(info.get("names") or []),
        "sdk_version": info.get("sdk_version"),
        "file_version": core.dll_version(path) if path.is_file() else "",
    }


def main() -> int:
    out = {"root": str(ROOT)}
    out["bin_victory"] = one(ROOT / "bin" / "victory.exe")
    out["bin_d3d12_core"] = one(ROOT / "bin" / "D3D12" / "D3D12Core.dll")
    out["bin_d3d12_layers"] = one(ROOT / "bin" / "D3D12" / "d3d12SDKLayers.dll")
    out["game_dlls"] = [one(p) for p in sorted((ROOT / "assets" / "game_dlls").glob("*.dll"))]
    out["spec"] = (ROOT / "victory_v198.spec").read_text(encoding="utf-8", errors="replace")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
