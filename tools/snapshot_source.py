#!/usr/bin/env python3
"""生成源码基线哈希清单：python tools/snapshot_source.py --root SOURCE --out x.sha256"""
import argparse
import hashlib
from pathlib import Path

SKIP_DIRS = {"__pycache__", "build", "build_portable", "dist", "logs", "data",
             "cache", "crash_bundles", ".git", ".pytest_cache", "TRAINER_BUILD",
             "TRAINER_BUILD2", "TRAINER_BUILD_TEST"}
SUFFIXES = {".py", ".pyw", ".spec", ".json", ".ps1", ".md", ".txt",
            ".zip", ".dll", ".exe", ".ico", ".png"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    root = Path(args.root).resolve()
    out = Path(args.out).resolve()
    rows = []
    for p in root.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        try:
            h = hashlib.sha256(p.read_bytes()).hexdigest()
        except Exception:
            continue
        rows.append((p.relative_to(root).as_posix(), h))
    rows.sort()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(f"{h}  {rel}\n" for rel, h in rows), encoding="utf-8")
    print(f"snapshot: {len(rows)} files -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
