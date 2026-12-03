#!/usr/bin/env python3
# coding: utf8
"""成就目录与本地进度：参考并移植 series-relay-launcher 的 AchievementJournal。

思路来源（CC BY-NC 4.0）：
  Pumo-Ayla / series-relay-launcher
  https://github.com/Pumo-Ayla/series-relay-launcher
  感谢璞墨Ayla大佬的开源；本启动器借鉴了其代码思路。

支持引擎/分支写出的这些标记：
  [CGBJ achievement] local-progress {"achievementId":"...","percentComplete":73}
  [VICTORY-NVIDIA achievement] unlocked achievementId=...
  [BELOBUG achievement] / [XCL achievement] / [ANYXBOXX-ZCY achievement]
另外兼容启动器自己 logs 下的宽松 JSON/键值行，方便用户反馈时直接定位。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

SOURCES = ("CGBJ", "BELOBUG", "XCL", "ANYXBOXX-ZCY", "VICTORY-NVIDIA", "VICTORY")
_MARK = re.compile(r"\[(?:" + "|".join(re.escape(s) for s in SOURCES) + r") achievement\]\s+(.*)$")
_PROGRESS_JSON = re.compile(r"\{(?:[^{}]|\{[^{}]*\})*\}")
_UNLOCK = re.compile(r"unlocked\s+achievementId\s*=\s*([A-Za-z0-9_.\-]+)", re.I)
_ID = re.compile(r"achievementId\s*[=:]\s*[\"']?([A-Za-z0-9_.\-]+)", re.I)
_PERCENT = re.compile(r"percentComplete\s*[=:]\s*(\d{1,3})", re.I)
_STAMP = re.compile(r"\A(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))")


def _asset(name: str) -> Path:
    bases = [Path(getattr(sys, "_MEIPASS", "") or ""), Path(__file__).resolve().parent,
             Path(__file__).resolve().parent / "assets"]
    for base in bases:
        if not base or not str(base):
            continue
        for p in (base / name, base / "assets" / name):
            if p.is_file():
                return p
    raise FileNotFoundError(name)


def _parse_time(line: str) -> float | None:
    m = _STAMP.match(line)
    if not m:
        return None
    try:
        return datetime.fromisoformat(m.group(1).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


class AchievementBook:
    def __init__(self, data_root: Path, extra_roots: tuple[Path, ...] = ()):
        self.data_root = Path(data_root)
        self.extra_roots = tuple(Path(p) for p in extra_roots if p)
        self.state_path = self.data_root / "achievements.json"
        self.catalog = self._load_catalog()
        self.state = self._load_state()
        self.last_new = 0

    # 目录
    @staticmethod
    def _load_catalog() -> list[dict]:
        path = _asset("GtaViAchievements.tsv")
        out = []
        for row in path.read_text(encoding="utf-8-sig").splitlines():
            if not row.strip():
                continue
            cols = row.split("\t")
            if len(cols) != 12:
                continue
            try:
                points = int(cols[1])
            except ValueError:
                points = 0
            out.append({
                "id": cols[0], "points": points,
                "names": cols[2:7], "descriptions": cols[7:12],
                "name": cols[2], "description": cols[7],
            })
        return out

    # 状态
    def _load_state(self) -> dict:
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        return {
            "progress": {str(k): max(0, min(100, int(v))) for k, v in (raw.get("progress") or {}).items()},
            "unlocked": {str(k): float(v) for k, v in (raw.get("unlocked") or {}).items() if v},
            "files": raw.get("files") if isinstance(raw.get("files"), dict) else {},
            "updated": str(raw.get("updated") or ""),
        }

    def _save(self) -> None:
        self.state["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        temp = self.state_path.with_name(self.state_path.name + ".tmp")
        temp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, self.state_path)

    # 日志
    def _log_files(self) -> list[Path]:
        roots = [self.data_root / "logs", self.data_root, Path.cwd() / "logs"]
        roots.extend(self.extra_roots)
        found = []
        seen = set()
        for root in roots:
            try:
                if root.is_file() and root.suffix.lower() == ".log":
                    cands = [root]
                elif root.is_dir():
                    cands = []
                    for p in list(root.glob("*.log"))[:120]:
                        cands.append(p)
                    for p in list(root.glob("runs/*/achievements.log"))[:120]:
                        cands.append(p)
                    ach = root / "achievements.log"
                    if ach.is_file():
                        cands.append(ach)
                else:
                    continue
            except Exception:
                continue
            for p in cands:
                try:
                    key = str(p.resolve()).lower()
                except Exception:
                    key = str(p).lower()
                if key in seen:
                    continue
                seen.add(key)
                found.append(p)
        return found

    @staticmethod
    def _lines(path: Path) -> list[str]:
        try:
            if path.stat().st_size > 64 << 20:
                return []
            return path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            return []

    def _record(self, line: str) -> tuple[str, int] | None:
        message = ""
        m = _MARK.search(line)
        if m:
            message = m.group(1).strip()
        elif "achievement" in line.lower():
            message = line
        else:
            return None
        percent = None
        if message.startswith("local-progress "):
            payload = message[len("local-progress "):].strip()
        elif message.startswith("unlocked achievementId="):
            return (message[len("unlocked achievementId="):].split()[0], 100)
        else:
            payload = message
        try:
            obj = json.loads(payload)
            if isinstance(obj, dict) and obj.get("achievementId") is not None:
                percent = int(obj.get("percentComplete", obj.get("percent", 0)))
                return (str(obj["achievementId"]), max(0, min(100, percent)))
        except Exception:
            pass
        idm = _ID.search(message)
        pm = _PERCENT.search(message)
        if idm:
            if pm:
                percent = int(pm.group(1))
            elif "unlock" in message.lower():
                percent = 100
            if percent is not None:
                return (idm.group(1), max(0, min(100, percent)))
        return None

    def refresh(self) -> int:
        new = 0
        for path in self._log_files():
            key = str(path)
            try:
                st = path.stat()
            except Exception:
                continue
            old = self.state["files"].get(key) or {}
            if old.get("size") == st.st_size and old.get("mtime") == int(st.st_mtime):
                continue
            events = 0
            for line in self._lines(path):
                got = self._record(line)
                if not got:
                    continue
                events += 1
                aid, percent = got
                old_pct = int(self.state["progress"].get(aid) or 0)
                if percent > old_pct:
                    self.state["progress"][aid] = percent
                    if old_pct < 100:
                        new += 1
                if percent >= 100:
                    old_t = self.state["unlocked"].get(aid)
                    stamp = _parse_time(line)
                    if stamp is None:
                        try:
                            stamp = path.stat().st_mtime
                        except Exception:
                            stamp = time.time()
                    if not old_t or stamp < float(old_t):
                        self.state["unlocked"][aid] = float(stamp)
                        if not old_t:
                            new += 1
            self.state["files"][key] = {"size": st.st_size, "mtime": int(st.st_mtime),
                                        "events": events}
        self.last_new = new
        self._save()
        return new

    # 展示
    def _entry(self, aid: str) -> dict:
        for e in self.catalog:
            if e["id"] == aid:
                return e
        return {"id": aid, "points": 0, "names": [aid] * 5, "descriptions": ["本地成就"] * 5,
                "name": aid, "description": "本地成就"}

    def entries(self) -> list[dict]:
        rows = []
        known = {e["id"] for e in self.catalog}
        for e in self.catalog:
            aid = e["id"]
            pct = int(self.state["progress"].get(aid) or 0)
            unlocked = aid in self.state["unlocked"] or pct >= 100
            rows.append({**e, "percent": 100 if unlocked else pct,
                         "unlocked": unlocked, "at": self.state["unlocked"].get(aid)})
        for aid, pct in self.state["progress"].items():
            if aid in known:
                continue
            rows.append({**self._entry(aid), "percent": pct, "unlocked": pct >= 100,
                         "at": self.state["unlocked"].get(aid)})
        return rows

    def stats(self, entries: list[dict] | None = None) -> dict:
        entries = list(entries) if entries is not None else self.entries()
        total = len(entries)
        done = sum(1 for e in entries if e["unlocked"])
        points = sum(int(e["points"]) for e in entries if e["unlocked"])
        total_points = sum(int(e["points"]) for e in entries)
        pct = (points / total_points * 100) if total_points else (done / total * 100 if total else 0)
        return {"total": total, "done": done, "points": points, "max_points": total_points,
                "percent": round(pct, 1), "updated": self.state.get("updated") or ""}
