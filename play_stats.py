# coding: utf8
"""本机游戏时长统计，纯本地文件，不联网。

计时规则：
只在确认进到游戏世界画面之后才计时，加载画面和菜单不算；
每次 tick 最多补 5 秒，系统休眠回来不会冒出一大截；
启动器被强杀时，下次启动按最后一次落盘的秒数结算，关掉那段不补算。

数据落在 data_root/logs/playtime.json。旧版按独立目录存过，
这里统一认 _local；找不到就挑时长最多的那份接着用。
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path

TICK_CAP_SEC = 5.0
SAVE_EVERY_SEC = 5.0
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


def pid_alive(pid: int) -> bool:
    """进程还在不在；拿不到句柄就当已经退出。"""
    try:
        pid = int(pid or 0)
    except Exception:
        return False
    if pid <= 0:
        return False
    if not sys.platform.startswith("win"):
        try:
            os.kill(pid, 0)
            return True
        except Exception:
            return False
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return False
        try:
            code = ctypes.c_ulong(0)
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return int(code.value) == _STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    except Exception:
        return False


def format_hms(seconds: int) -> str:
    """秒数转成人话，太短的不显示成 0 小时。"""
    seconds = max(0, int(seconds or 0))
    if seconds < 60:
        return "不到 1 分钟" if seconds else "还没有记录"
    if seconds < 3600:
        return f"{seconds // 60} 分钟"
    if seconds < 86400:
        return f"{seconds // 3600} 小时 {(seconds % 3600) // 60} 分"
    return f"{seconds // 86400} 天 {(seconds % 86400) // 3600} 小时"


def _now_s() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class PlayStats:
    def __init__(self, data_root, log=None):
        self.root = Path(data_root)
        self.path = self.root / "logs" / "playtime.json"
        self.log = log
        self._lock = threading.RLock()
        self._data = self._load()
        self._last_save = 0.0
        self._acc = self._pick_account()

    def _load(self) -> dict:
        try:
            if self.path.is_file():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    raw.setdefault("version", 1)
                    if not isinstance(raw.get("accounts"), dict):
                        raw["accounts"] = {}
                    return raw
        except Exception as e:
            if self.log:
                try:
                    self.log(f"读取游戏时长失败：{e}")
                except Exception:
                    pass
        return {"version": 1, "accounts": {}}

    def _pick_account(self) -> dict:
        """优先 _local；只有旧版目录时，挑总时长最多的那份迁过来。"""
        accounts = self._data.setdefault("accounts", {})
        acc = accounts.get("_local")
        if not isinstance(acc, dict):
            best_key, best_total = "", -1.0
            for key, item in accounts.items():
                if not isinstance(item, dict):
                    continue
                total = float(item.get("total_seconds") or 0)
                if total > best_total:
                    best_key, best_total = str(key), total
            if best_key:
                acc = accounts.pop(best_key)
            else:
                acc = {}
            accounts.clear()
            accounts["_local"] = acc
        acc.setdefault("total_seconds", 0)
        acc.setdefault("sessions", [])
        if not isinstance(acc.get("sessions"), list):
            acc["sessions"] = []
        if acc.get("active") is not None and not isinstance(acc["active"], dict):
            acc["active"] = None
        return acc

    def _save(self, force: bool = False):
        now = time.time()
        if not force and now - self._last_save < SAVE_EVERY_SEC:
            return
        self._last_save = now
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception as e:
            if self.log:
                try:
                    self.log(f"保存游戏时长失败：{e}")
                except Exception:
                    pass

    @property
    def total_seconds(self) -> int:
        with self._lock:
            total = float(self._acc.get("total_seconds") or 0)
            active = self._acc.get("active")
            if isinstance(active, dict):
                total += max(0.0, float(active.get("seconds") or 0))
            return max(0, int(total))

    @property
    def session_seconds(self) -> int:
        with self._lock:
            active = self._acc.get("active")
            return max(0, int(float((active or {}).get("seconds") or 0)))

    @property
    def active(self) -> dict | None:
        with self._lock:
            a = self._acc.get("active")
            return dict(a) if isinstance(a, dict) else None

    @property
    def started_ts(self) -> int:
        """本次会话开始的时刻；没在玩就是 0。"""
        with self._lock:
            active = self._acc.get("active")
            if isinstance(active, dict):
                return int(float(active.get("started_ts") or 0))
            return 0

    def start(self, pid: int) -> str:
        """确认进游戏世界画面时调用，返回会话 id。"""
        with self._lock:
            pid = int(pid or 0)
            active = self._acc.get("active")
            if isinstance(active, dict):
                if int(active.get("pid") or 0) == pid:
                    now = time.time()
                    last = float(active.get("last_tick_ts") or now)
                    if now - last > 60:
                        active["last_tick_ts"] = now - 60
                    self._save(force=True)
                    return str(active.get("session_id") or "")
                self._finish(time.time())
            now = time.time()
            sid = uuid.uuid4().hex
            self._acc["active"] = {
                "pid": pid,
                "session_id": sid,
                "started_at": _now_s(),
                "started_ts": now,
                "last_tick_ts": now,
                "last_tick_at": _now_s(),
                "seconds": 0.0,
            }
            self._save(force=True)
            return sid

    def tick(self) -> int:
        """每秒叫一次；进程没了就顺手结算。"""
        with self._lock:
            active = self._acc.get("active")
            if not isinstance(active, dict):
                return self.total_seconds
            now = time.time()
            if not pid_alive(int(active.get("pid") or 0)):
                self._finish(now)
                return self.total_seconds
            last = float(active.get("last_tick_ts") or now)
            if now > last:
                delta = min(TICK_CAP_SEC, now - last)
                if delta > 0:
                    active["seconds"] = round(float(active.get("seconds") or 0) + delta, 3)
                active["last_tick_ts"] = now
                active["last_tick_at"] = _now_s()
                self._save()
            return self.total_seconds

    def pause(self):
        """菜单、加载画面：把上次计时点推到当前，这段不算。"""
        with self._lock:
            active = self._acc.get("active")
            if isinstance(active, dict):
                active["last_tick_ts"] = time.time()
                active["last_tick_at"] = _now_s()
                self._save(force=True)

    def _finish(self, now: float) -> dict | None:
        active = self._acc.get("active")
        if not isinstance(active, dict):
            return None
        seconds = max(0.0, float(active.get("seconds") or 0))
        self._acc["total_seconds"] = round(
            float(self._acc.get("total_seconds") or 0) + seconds, 3)
        ended_ts = int(now)
        self._acc["last_played_ts"] = ended_ts
        self._acc["last_played_at"] = _now_s()
        session = {
            "session_id": str(active.get("session_id") or uuid.uuid4().hex),
            "started_at": str(active.get("started_at") or ""),
            "started_ts": float(active.get("started_ts") or 0),
            "ended_at": str(active.get("last_tick_at") or _now_s()),
            "ended_ts": ended_ts,
            "seconds": round(seconds, 1),
            "total_seconds": int(float(self._acc.get("total_seconds") or 0)),
        }
        self._acc["active"] = None
        self._acc["sessions"].append(session)
        self._acc["sessions"] = self._acc["sessions"][-200:]
        self._save(force=True)
        return session

    def stop(self) -> dict | None:
        """游戏结束或点“结束游戏”时调用。"""
        with self._lock:
            return self._finish(time.time())

    def recover(self, running_pid: int = 0) -> bool:
        """启动器重启：游戏还在就接着算，不在就按最后一次 tick 结算。"""
        with self._lock:
            active = self._acc.get("active")
            if not isinstance(active, dict):
                return False
            pid = int(active.get("pid") or 0)
            if running_pid and pid == int(running_pid):
                now = time.time()
                last = float(active.get("last_tick_ts") or now)
                if now - last > 60:
                    active["last_tick_ts"] = now - 60
                self._save(force=True)
                return True
            self._finish(time.time())
            return False

    @property
    def last_played_ts(self) -> int:
        """最近一次玩的时间；正在玩就返回当前时间。"""
        with self._lock:
            if isinstance(self._acc.get("active"), dict):
                return int(time.time())
            try:
                ts = int(self._acc.get("last_played_ts") or 0)
            except Exception:
                ts = 0
            if ts > 0:
                return ts
            for s in reversed(self._acc.get("sessions") or []):
                if isinstance(s, dict) and int(s.get("ended_ts") or 0) > 0:
                    return int(s.get("ended_ts") or 0)
            return 0
