# coding: utf8
"""V2.3.0 存档搬家：复制 data/ 和 save_library/，不碰游戏本体。"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

MARKER = ".victory_data_root.json"
MOVABLE = ("data", "save_library")


class SaveMoveError(RuntimeError):
    pass


def _count(root: Path) -> int:
    try:
        return sum(1 for p in root.rglob("*") if p.is_file())
    except Exception:
        return 0


def validate_target(src: Path, dst: Path) -> dict:
    src, dst = Path(src).resolve(), Path(dst).resolve()
    if src == dst:
        raise SaveMoveError("目标目录不能和当前数据目录相同")
    if not src.is_dir():
        raise SaveMoveError("当前数据目录不存在")
    if not any((src / name).is_dir() for name in MOVABLE):
        raise SaveMoveError("当前数据目录里没有 data/ 或 save_library/")
    if dst.exists():
        if not dst.is_dir():
            raise SaveMoveError("目标路径不是文件夹")
        has_content = any(dst.iterdir())
        marker = dst / MARKER
        if has_content and not marker.is_file():
            raise SaveMoveError("目标目录不是空目录，也没有 Victory 数据标记；"
                                "为避免覆盖用户文件，已拒绝")
        if marker.is_file():
            try:
                info = json.loads(marker.read_text(encoding="utf-8"))
                if str(info.get("app") or "") != "victory-launcher":
                    raise SaveMoveError("目标目录的数据标记不属于 Victory 启动器")
            except SaveMoveError:
                raise
            except Exception:
                raise SaveMoveError("目标目录数据标记损坏")
    return {"src": str(src), "dst": str(dst)}


def move_data(src, dst, dry_run: bool = False) -> dict:
    """复制存档并写标记；成功后才由调用方切换 cfg['data_root']。"""
    info = validate_target(Path(src), Path(dst))
    s, d = Path(info["src"]), Path(info["dst"])
    files = sum(_count(s / name) for name in MOVABLE if (s / name).is_dir())
    if dry_run:
        return {**info, "files": files, "moved": False}
    d.mkdir(parents=True, exist_ok=True)
    copied = []
    try:
        for name in MOVABLE:
            source = s / name
            if not source.is_dir():
                continue
            target = d / name
            if target.exists():
                # 空目标目录允许；非空已被 validate_target 拦住。
                if any(target.iterdir()):
                    raise SaveMoveError(f"目标已有 {name}/，拒绝覆盖")
            shutil.copytree(source, target, dirs_exist_ok=False)
            copied.append(name)
    except Exception as e:
        raise SaveMoveError("复制存档失败：" + str(e)) from e
    marker = {
        "app": "victory-launcher",
        "schema": 1,
        "from": str(s),
        "moved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "folders": copied,
        "files": files,
    }
    tmp = d / (MARKER + ".tmp")
    tmp.write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, d / MARKER)
    return {**info, "files": files, "moved": True, "folders": copied,
            "marker": str(d / MARKER)}
