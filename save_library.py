#!/usr/bin/env python3
# coding: utf8
"""多槽存档库：参考并移植 series-relay-launcher 的 LocalSaveLibrary/XclSaveLibrary。

思路来源（CC BY-NC 4.0）：
  Pumo-Ayla / series-relay-launcher
  https://github.com/Pumo-Ayla/series-relay-launcher
  感谢璞墨Ayla大佬的开源；本启动器借鉴了其代码思路。

实现要点：
  · 每个槽独立目录，槽内只保存 <title>/saves；默认槽是本机快照；
  · 导入 ZIP 先进 .pending-<uuid> 暂存，校验 manifest/编号 blob/存档头后才原子提交；
  · 导出只打包 manifest 和编号 blob，不带缓存/设置/临时文件；
  · 解析 SARC 容器、Save Game Header(296 字节, magic 6)、ASAV v2 进度；
  · 切槽前自动备份当前存档，失败回滚，不丢进度。
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import stat
import struct
import threading
import time
import uuid
import zipfile
from functools import wraps
from pathlib import Path

DEFAULT = "default"
TITLE_RE = re.compile(r"\A[0-9A-Fa-f]{8}\Z")
VERSION_RE = re.compile(r"\Av[1-9][0-9]*\Z")
CONTAINER_RE = re.compile(r"\ASARC[0-9]+~[0-9a-fA-F]{16}\Z", re.I)
BLOB_RE = re.compile(r"\A(?:manifest|[0-9]+)\Z")
SAVE_PART_RE = re.compile(
    r"\A[0-9A-Fa-f]{16}/[0-9a-fA-F-]{36}/[A-Za-z0-9_%.~\-]+~[0-9a-fA-F]{16}/v[1-9][0-9]*/(?:manifest|[0-9]+)\Z")
MAX_ENTRIES = 32768
MAX_ENTRY = 256 << 20
MAX_TOTAL = 512 << 20


class SaveError(RuntimeError):
    pass


def _locked(method):
    """公共读写方法统一走实例锁，避免切槽时刷新读到半截目录。"""
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


def _check_local(path: Path) -> None:
    try:
        if getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise SaveError("存档目录里出现了链接/重解析点，已拒绝处理。")
    except FileNotFoundError:
        return


def _copy_tree(src: Path, dst: Path) -> None:
    _check_local(src)
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        _check_local(item)
        if item.is_dir():
            _copy_tree(item, dst / item.name)
        elif item.is_file():
            shutil.copy2(item, dst / item.name)


def _tree_size(root: Path) -> tuple[int, int]:
    files = size = 0
    if not root.is_dir():
        return 0, 0
    for base, dirs, names in os.walk(root):
        for name in names:
            files += 1
            try:
                size += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
    return files, size


def _fs_path(path: Path) -> str:
    """Windows 长路径前缀；只在本模块内部做 stat/scandir 时使用。"""
    text = str(path)
    if os.name == "nt" and not text.startswith("\\\\?\\") and len(text) >= 240:
        return "\\\\?\\" + text
    return text


def tree_signature(root: Path) -> tuple[int, int, int, int]:
    """目录签名：文件数、总字节、最新 mtime、mtime 合计。

    不读文件内容；不跟随链接/重解析点。四个值一起比对，既能发现新增/
    删除，也能发现同尺寸覆盖写（mtime_ns 变化）。UI 刷新和自动监听共用。
    """
    files = size = newest = total_mtime = 0
    if not root.is_dir():
        return 0, 0, 0, 0
    stack = [_fs_path(root)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            st = entry.stat(follow_symlinks=False)
                            files += 1
                            size += st.st_size
                            newest = max(newest, st.st_mtime_ns)
                            total_mtime += st.st_mtime_ns
                    except OSError:
                        continue
        except OSError:
            continue
    return files, size, newest, total_mtime


def _file_stamp(path: Path) -> int:
    try:
        return int(path.stat().st_mtime_ns)
    except OSError:
        return 0


class SaveLibrary:
    def __init__(self, data_root: Path, title_id: str, ensure_default: bool = True):
        title_id = str(title_id or "").upper()
        if not TITLE_RE.match(title_id):
            raise SaveError("TitleId 不合法")
        self.data_root = Path(data_root)
        self.title = title_id
        self.root = self.data_root / "save_library"
        self.active = self.data_root / "data" / title_id / "saves"
        self.root.mkdir(parents=True, exist_ok=True)
        self.active.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._info_cache: dict[str, tuple[tuple, dict]] = {}
        if ensure_default:
            self.ensure_default()

    # 基础路径
    def slot_dir(self, slot: str) -> Path:
        return self.root / (DEFAULT if slot == DEFAULT else slot)

    def slot_saves(self, slot: str) -> Path:
        return self.slot_dir(slot) / self.title / "saves"

    def _is_slot(self, name: str) -> bool:
        return name == DEFAULT or bool(re.fullmatch(r"[0-9a-fA-F]{32}", name))

    def _invalidate(self, slot: str | None = None) -> None:
        with self._lock:
            if slot is None:
                self._info_cache.clear()
            else:
                self._info_cache.pop(slot, None)

    def ensure_default(self) -> bool:
        """建立默认槽（本机快照）。返回是否本次真的复制了存档。

        可能复制整个存档目录，所以 UI 必须在后台线程调用；构造器默认仍会
        调用（兼容命令行/测试），UI 侧传 ensure_default=False 后由
        overview() 在后台补建。
        """
        with self._lock:
            slot = self.slot_dir(DEFAULT)
            saves = self.slot_saves(DEFAULT)
            marker = slot / ".initialized"
            if marker.is_file():
                return False
            try:
                slot.mkdir(parents=True, exist_ok=True)
                saves.mkdir(parents=True, exist_ok=True)
                has_active = any(self.active.rglob("*")) if self.active.is_dir() else False
                has_default = any(saves.rglob("*"))
                copied = False
                if has_active and not has_default:
                    stage = self.root / (".pending-" + uuid.uuid4().hex)
                    try:
                        dest = stage / self.title / "saves"
                        dest.mkdir(parents=True)
                        _copy_tree(self.active, dest)
                        # 默认槽此时只有空目录；用完整快照目录原子替换。
                        try:
                            saves.rmdir()
                        except OSError:
                            pass
                        os.replace(dest, saves)
                        (stage / "name.txt").write_text("本机默认存档", encoding="utf-8")
                        (stage / ".initialized").write_text(
                            time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
                        if not slot.is_dir():
                            os.replace(stage, slot)
                        else:
                            for name in ("name.txt", ".initialized"):
                                os.replace(stage / name, slot / name)
                        copied = True
                    finally:
                        shutil.rmtree(stage, ignore_errors=True)
                (slot / "name.txt").write_text("本机默认存档", encoding="utf-8")
                marker.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
                self._invalidate(DEFAULT)
                return copied
            except Exception:
                # 默认槽失败不能影响游戏本体；下次打开再试。
                return False

    # 选择
    @property
    def selected(self) -> str:
        try:
            name = (self.root / "selected.txt").read_text(encoding="utf-8").strip()
        except Exception:
            name = DEFAULT
        if not self._is_slot(name) or not self.slot_saves(name).is_dir():
            return DEFAULT
        return name

    @_locked
    def select(self, slot: str) -> None:
        if not self._is_slot(slot) or not self.slot_saves(slot).is_dir():
            raise SaveError("槽不存在")
        temp = self.root / (".selected." + uuid.uuid4().hex + ".tmp")
        temp.write_text(slot, encoding="utf-8")
        os.replace(temp, self.root / "selected.txt")

    # 存档解析
    @staticmethod
    def _manifest(version: Path) -> list[str]:
        path = version / "manifest"
        _check_local(version)
        _check_local(path)
        names = []
        with path.open("rb") as f:
            data = f.read()
        if len(data) > 1024 * 1024:
            raise SaveError("manifest 过大")
        pos = 0
        while pos < len(data):
            if pos + 4 > len(data):
                raise SaveError("manifest 截断")
            size = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            if size < 0 or pos + size > len(data):
                raise SaveError("manifest 长度非法")
            names.append(data[pos:pos + size].decode("utf-8", "replace"))
            pos += size
        if len(names) < 2:
            raise SaveError("manifest 不完整")
        return names

    @staticmethod
    def _version(container: Path) -> Path | None:
        candidates = [p for p in container.iterdir()
                      if p.is_dir() and VERSION_RE.match(p.name) and (p / "manifest").is_file()]
        if not candidates:
            return None
        return sorted(candidates, key=lambda p: (len(p.name), p.name), reverse=True)[0]

    @staticmethod
    def _read_story(container: Path, version: Path, names: list[str]) -> dict:
        try:
            header_at = names.index("Save Game Header", 2)
            data_at = names.index("Save Game Data", 2)
        except ValueError:
            raise SaveError("存档缺 Header/Data")
        header = version / str(header_at - 2)
        data = version / str(data_at - 2)
        _check_local(header)
        _check_local(data)
        with header.open("rb") as f:
            if f.seek(0, os.SEEK_END) != 296:
                raise SaveError("存档头不是 296 字节")
            f.seek(0)
            if struct.unpack("<I", f.read(4))[0] != 6:
                raise SaveError("未知存档头")
            f.seek(16)
            stamp = struct.unpack("<q", f.read(8))[0]
            f.seek(36)
            title = f.read(256).decode("utf-16-le", "ignore").split("\0")[0].strip()
        progress = None
        with data.open("rb") as f:
            size = f.seek(0, os.SEEK_END)
            if size >= 4:
                f.seek(0)
                if struct.unpack("<I", f.read(4))[0] == 0x56415341 and size >= 0x180:
                    head = [struct.unpack("<I", f.read(4))[0] for _ in range(5)]
                    if head == [2, 1, 3, 0x180, 0x170]:
                        f.seek(0x158)
                        value = struct.unpack("<f", f.read(4))[0]
                        if 0 <= value <= 100:
                            progress = value
        if stamp < 0:
            stamp = 0
        # 常见是 Unix 秒；个别版本可能是 FILETIME，做一个合理区间保底。
        if stamp > 10**15:
            stamp = int(stamp / 10_000_000 - 11644473600)
        return {"title": title, "container": container.name,
                "stamp": int(stamp), "progress": progress,
                "mtime_ns": _file_stamp(header)}

    def _containers(self, saves: Path):
        if not saves.is_dir():
            return
        _check_local(saves)
        for user in saves.iterdir():
            if not user.is_dir():
                continue
            for service in user.iterdir():
                if not service.is_dir():
                    continue
                for container in service.iterdir():
                    if container.is_dir() and CONTAINER_RE.match(container.name):
                        yield container

    def _stories_at(self, saves: Path) -> list[dict]:
        result = []
        for container in self._containers(saves):
            try:
                version = self._version(container)
                if version is None:
                    continue
                result.append(self._read_story(container, version, self._manifest(version)))
            except Exception:
                continue
        # 头 stamp 相同（同一秒）时用 header mtime 和容器名保底，避免旧档压新档。
        return sorted(result, key=lambda s: (-int(s.get("stamp") or 0),
                                             -int(s.get("mtime_ns") or 0),
                                             s.get("container") or ""))

    def _fingerprint(self, saves: Path) -> tuple:
        """缓存指纹包含存档容器与头文件 mtime/size，不能只看总大小。"""
        rows = []
        try:
            for container in self._containers(saves):
                version = self._version(container)
                if version is None:
                    continue
                rows.append((container.relative_to(saves).as_posix(),
                             version.name,
                             tuple(sorted((f.name, _file_stamp(f), f.stat().st_size)
                                          for f in version.iterdir() if f.is_file()))))
        except Exception:
            pass
        return tuple(sorted(rows))

    def stories(self, slot: str) -> list[dict]:
        with self._lock:
            return self._stories_at(self.slot_saves(slot))

    def inventory(self, slot: str) -> dict:
        files, size, _newest, _total = tree_signature(self.slot_saves(slot))
        return {"files": files, "size": size}

    def info(self, slot: str) -> dict:
        with self._lock:
            saves = self.slot_saves(slot)
            files, size, newest, total_mtime = tree_signature(saves)
            label_path = self.slot_dir(slot) / "name.txt"
            imported = (self.slot_dir(slot) / "imported.flag").is_file()
            snapshot = (self.slot_dir(slot) / "snapshot.flag").is_file()
            try:
                label = label_path.read_text(encoding="utf-8").strip()
            except Exception:
                label = ""
            selected = slot == self.selected
            key = (files, size, newest, total_mtime, self._fingerprint(saves),
                   _file_stamp(label_path), imported, snapshot, selected)
            hit = self._info_cache.get(slot)
            if hit and hit[0] == key:
                cached = dict(hit[1])
                cached["stories"] = list(hit[1].get("stories") or [])
                cached["latest"] = dict(hit[1].get("latest") or {})
                return cached
            stories = self._stories_at(saves)
            latest = stories[0] if stories else {}
            if slot == DEFAULT:
                label = label or "本机默认存档"
            elif not label:
                label = "导入存档" if imported else ("手动快照" if snapshot else "旧版存档")
            data = {"slot": slot, "label": label, "files": files, "size": size,
                    "stories": stories, "latest": latest, "imported": imported,
                    "selected": selected}
            self._info_cache[slot] = (key, data)
            out = dict(data)
            out["stories"] = list(stories)
            out["latest"] = dict(latest)
            return out

    def slots(self) -> list[dict]:
        with self._lock:
            out = []
            for p in sorted(self.root.iterdir(), key=lambda x: (x.name != DEFAULT, x.name)):
                if p.is_dir() and self._is_slot(p.name) and self.slot_saves(p.name).is_dir():
                    out.append(self.info(p.name))
            return out

    def overview(self) -> dict:
        """UI 一次拿齐：当前活动存档统计 + 当前章节 + 所有槽。

        在同一个锁里做，切槽/导入时不会读到半截状态。可能补建默认槽，
        因此必须在后台线程调用（UI 的 _refresh_save 已这样做）。
        """
        with self._lock:
            try:
                self.ensure_default()
            except Exception:
                pass
            files, size, _newest, _total = tree_signature(self.active)
            active_stories = self._stories_at(self.active)
            active_latest = active_stories[0] if active_stories else {}
            return {"files": files, "bytes": size,
                    "active": active_latest,
                    "active_stories": active_stories,
                    "slots": self.slots()}

    # 槽操作
    @_locked
    def snapshot(self, label: str = "") -> str:
        sid = uuid.uuid4().hex
        stage = self.root / (".pending-" + uuid.uuid4().hex)
        try:
            stage.mkdir(parents=True)
            dest = stage / self.title / "saves"
            dest.mkdir(parents=True)
            _copy_tree(self.active, dest)
            if label.strip():
                (stage / "name.txt").write_text(label.strip()[:80], encoding="utf-8")
            (stage / "imported.flag").write_text("", encoding="utf-8")
            (stage / "snapshot.flag").write_text("", encoding="utf-8")
            os.replace(stage, self.slot_dir(sid))
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        self.select(sid)
        self._invalidate()
        return sid

    @_locked
    def switch(self, slot: str) -> dict:
        if not self._is_slot(slot) or not self.slot_saves(slot).is_dir():
            raise SaveError("槽不存在")
        backup_root = self.data_root / "_backup"
        backup_root.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = backup_root / f"{self.title}-{stamp}-switch"
        stage = self.active.parent / (".pending-" + uuid.uuid4().hex)
        moved = False
        try:
            if any(self.active.rglob("*")):
                shutil.copytree(self.active, backup)
            _copy_tree(self.slot_saves(slot), stage)
            if self.active.exists():
                old = self.active.with_name(self.active.name + ".old-" + uuid.uuid4().hex)
                os.replace(self.active, old)
                moved = True
            else:
                old = None
            os.replace(stage, self.active)
            if moved and old is not None:
                shutil.rmtree(old, ignore_errors=True)
            self.select(slot)
            self._invalidate()
            return {"ok": True, "backup": str(backup) if backup.exists() else "",
                    "slot": slot}
        except Exception as e:
            shutil.rmtree(stage, ignore_errors=True)
            if moved and old is not None and not self.active.exists():
                try:
                    os.replace(old, self.active)
                except Exception:
                    pass
            raise SaveError(f"切换失败，已保留原存档：{e}")

    @_locked
    def rename(self, slot: str, label: str) -> None:
        if not self._is_slot(slot):
            raise SaveError("槽不存在")
        text = (label or "").strip()
        if len(text) > 80 or any(c in text for c in "\r\n"):
            raise SaveError("备注太长或含换行")
        path = self.slot_dir(slot) / "name.txt"
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, path)
        self._invalidate(slot)

    @_locked
    def delete(self, slot: str) -> None:
        if slot == DEFAULT:
            raise SaveError("默认槽不能删除")
        if not self._is_slot(slot):
            raise SaveError("槽不存在")
        if self.selected == slot:
            self.select(DEFAULT)
        shutil.rmtree(self.slot_dir(slot), ignore_errors=True)
        self._invalidate(slot)

    # 导入/导出
    def _safe_segment(self, part: str) -> bool:
        return (0 < len(part) <= 255 and not part.endswith((".", " "))
                and not any(c in part for c in '<>:"/\\|?*')
                and not re.match(r"\A(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?\Z", part, re.I))

    @_locked
    def export(self, slot: str, target: Path) -> Path:
        saves = self.slot_saves(slot)
        target = Path(target)
        temp = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
        any_file = False
        try:
            with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for container in self._containers(saves):
                    version = self._version(container)
                    if version is None:
                        continue
                    names = self._manifest(version)
                    for name in ["manifest"] + [str(i) for i in range(len(names) - 2)]:
                        path = version / name
                        if not path.is_file():
                            raise SaveError("存档缺编号 blob：" + str(path))
                        rel = path.relative_to(saves).as_posix()
                        zf.write(path, self.title + "/saves/" + rel)
                        any_file = True
                if not any_file:
                    raise SaveError("当前槽没有可导出的存档")
            os.replace(temp, target)
            return target
        finally:
            try:
                if temp.exists():
                    temp.unlink()
            except Exception:
                pass

    @_locked
    def import_zip(self, archive: Path, label: str = "", progress=None) -> str:
        """导入 ZIP 到新槽。progress(stage, done, total) 在后台线程调用。"""
        archive = Path(archive)
        sid = uuid.uuid4().hex
        stage = self.root / (".pending-" + uuid.uuid4().hex)
        total = 0
        done = 0
        last_ping = 0.0

        def ping(stage_text: str, force: bool = False) -> None:
            nonlocal last_ping
            if progress is None:
                return
            now = time.monotonic()
            if not force and now - last_ping < 0.15:
                return
            last_ping = now
            try:
                progress(stage_text, done, total)
            except Exception:
                pass

        try:
            stage.mkdir(parents=True)
            dest_root = stage / self.title / "saves"
            dest_root.mkdir(parents=True)
            with zipfile.ZipFile(archive) as zf:
                infos = zf.infolist()
                if len(infos) > MAX_ENTRIES:
                    raise SaveError("无效的存档包：条目过多")
                total = sum(int(e.file_size) for e in infos if not e.filename.endswith("/"))
                ping("正在解压", force=True)
                for entry in infos:
                    name = entry.filename.replace("\\", "/")
                    if name.endswith("/"):
                        continue
                    mode = (entry.external_attr >> 16) & 0xFFFF
                    if mode and stat.S_ISLNK(mode):
                        raise SaveError("无效的存档包：含符号链接")
                    if name.upper().startswith(self.title + "/"):
                        name = name[len(self.title) + 1:]
                    if name.lower().startswith("saves/"):
                        name = name[6:]
                    if not SAVE_PART_RE.match(name) or not all(self._safe_segment(p) for p in name.split("/")):
                        raise SaveError("无效的存档包：路径不符合存档结构")
                    if entry.file_size > MAX_ENTRY or total > MAX_TOTAL:
                        raise SaveError("无效的存档包：体积超限")
                    out = dest_root / Path(name)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        raw = zf.open(entry)
                    except Exception as exc:
                        raise SaveError(f"无效的存档包：无法读取 {name}（{exc}）") from exc
                    try:
                        with raw as src, out.open("xb") as dst:
                            shutil.copyfileobj(src, dst, 1024 * 1024)
                    except FileExistsError as exc:
                        raise SaveError("无效的存档包：条目重复 " + name) from exc
                    if out.stat().st_size != entry.file_size:
                        raise SaveError("无效的存档包：条目被截断")
                    done += int(entry.file_size)
                    ping("正在解压")
            ping("正在校验存档", force=True)
            containers = list(self._containers(dest_root))
            if not containers:
                raise SaveError("存档包里没有可识别的存档容器")
            for container in containers:
                version = self._version(container)
                if version is None:
                    raise SaveError("存档容器缺少 manifest")
                names = self._manifest(version)
                for i in range(len(names) - 2):
                    if not (version / str(i)).is_file():
                        raise SaveError("存档缺少编号 blob")
                if CONTAINER_RE.match(container.name):
                    self._read_story(container, version, names)
            (stage / "name.txt").write_text((label or archive.stem)[:80], encoding="utf-8")
            (stage / "imported.flag").write_text("", encoding="utf-8")
            os.replace(stage, self.slot_dir(sid))
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        self.select(sid)
        self._invalidate()
        if progress is not None:
            try:
                progress("导入完成", done, total)
            except Exception:
                pass
        return sid
