#!/usr/bin/env python3
"""发布包自检：python tools/verify_release.py --dir <release_dir> --version 6.6.6"""
import argparse
import hashlib
import json
from pathlib import Path

FORBIDDEN = {"config.json", "keys.json", "keymap.json",
             "danmaku_seen.json", "notices_pending.json", "pending_sessions.json"}
FORBIDDEN_DIRS = {"data", "logs", "cache", "crash_bundles", "dist", "build"}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def pick_exe(d: Path, want: str) -> Path | None:
    if want:
        p = d / want
        return p if p.is_file() else None
    cands = sorted(p for p in d.glob("VIctory*.exe") if p.is_file())
    return cands[0] if len(cands) == 1 else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True, help="发布目录")
    ap.add_argument("--version", default="", help="version.json 里的版本号")
    ap.add_argument("--exe", default="", help="指定 exe 文件名，默认取目录里唯一的 VIctory 开头 exe")
    ap.add_argument("--sha256", default="", help="和这个哈希比对，留空只打印")
    args = ap.parse_args()
    d = Path(args.dir)
    errors = []
    if not d.is_dir():
        print(f"FAIL: not a directory: {d}")
        return 1
    for p in d.iterdir():
        if p.name in FORBIDDEN or p.suffix.lower() == ".log":
            errors.append(f"运行态文件不应发布: {p.name}")
        if p.is_dir() and p.name in FORBIDDEN_DIRS:
            errors.append(f"运行态目录不应发布: {p.name}/")
    exe = pick_exe(d, args.exe)
    if exe is None:
        errors.append("没有找到唯一的启动器 exe，可用 --exe 指定")
    if args.version:
        try:
            ver = json.loads((d / "version.json").read_text(encoding="utf-8"))
            if str(ver.get("version")) != args.version:
                errors.append(f"version.json 版本不是 {args.version}")
        except Exception as e:
            errors.append(f"version.json 读取失败: {e}")
    if exe is not None:
        digest = sha256(exe)
        print(f"exe: {exe.name}  {exe.stat().st_size} bytes")
        print(f"sha256: {digest}")
        if args.sha256 and digest.lower() != args.sha256.strip().lower():
            errors.append("sha256 与给定值不一致")
    if errors:
        for e in errors:
            print("FAIL:", e)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
