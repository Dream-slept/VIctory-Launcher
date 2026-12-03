# coding: utf8
"""V2.4.0 游戏状态：draws/frame > 50 且连续两帧才算进入游戏。

只用于计时和 FPS 门控；XeMFG 自检仍沿用 xess_runtime 的 500 draws 世界阈值，
两者不能混用。
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

DRAWS_ENTER = 50.0
ENTER_TICKS = 2
EXIT_TICKS = 3
NO_DRAW_LIMIT_SEC = 10.0
WARMUP_SEC = 30.0

WAITING = "waiting"
IN_GAME = "in_game"
STOPPED = "stopped"

_DRAWS_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*draws/frame", re.I)
_FPS_RE = re.compile(
    r"([0-9]+(?:\.[0-9]+)?)\s*fps\b.*?([0-9]+(?:\.[0-9]+)?)\s*ms/frame", re.I)


class GameState:
    def __init__(self, enter_draws: float = DRAWS_ENTER):
        self.enter_draws = float(enter_draws)
        self.state = WAITING
        self.since = time.time()
        self.entered_at = 0.0
        self.stopped_at = 0.0
        self.above = 0
        self.below = 0
        self.last_draws = 0.0
        self.last_draw_ts = 0.0
        self.enter_events = 0
        self.exit_events = 0

    def feed(self, draws, now: float | None = None) -> str | None:
        """喂一帧 draws；返回 entered/exited/None。"""
        now = float(now or time.time())
        try:
            d = max(0.0, float(draws or 0))
        except Exception:
            d = 0.0
        if d > 0:
            self.last_draws = d
            self.last_draw_ts = now
        if self.state == WAITING:
            if d > self.enter_draws:
                self.above += 1
                if self.above >= ENTER_TICKS:
                    self.state = IN_GAME
                    self.since = now
                    self.entered_at = now
                    self.below = 0
                    self.enter_events += 1
                    return "entered"
            else:
                self.above = 0
            return None
        if self.state == IN_GAME:
            if d > self.enter_draws:
                self.below = 0
                self.above += 1
                return None
            self.below += 1
            no_draw = self.last_draw_ts and (now - self.last_draw_ts) >= NO_DRAW_LIMIT_SEC
            if self.below >= EXIT_TICKS or no_draw:
                self.state = STOPPED
                self.since = now
                self.stopped_at = now
                self.exit_events += 1
                return "exited"
        return None

    def start_timer(self):
        """draws 确认后立即开始计时；不回溯加载期。"""
        now = time.time()
        self.entered_at = now
        self.since = now
        self.state = IN_GAME
        self.below = 0
        return now

    def reset(self):
        self.state = WAITING
        self.since = time.time()
        self.entered_at = 0.0
        self.stopped_at = 0.0
        self.above = 0
        self.below = 0
        self.last_draws = 0.0
        self.last_draw_ts = 0.0

    @property
    def in_game(self) -> bool:
        return self.state == IN_GAME

    def play_seconds(self, now: float | None = None) -> float:
        if not self.entered_at:
            return 0.0
        end = float(now or (self.stopped_at or time.time()))
        return max(0.0, end - self.entered_at)

    def eligible_seconds(self, now: float | None = None,
                         warmup: float = WARMUP_SEC) -> float:
        return max(0.0, self.play_seconds(now) - max(0.0, float(warmup or 0)))

    def warmup_left(self, now: float | None = None,
                    warmup: float = WARMUP_SEC) -> float:
        return max(0.0, float(warmup or 0) - self.play_seconds(now))

    def fps_eligible(self, now: float | None = None) -> bool:
        return bool(self.entered_at) and self.play_seconds(now) >= WARMUP_SEC


def parse_draws_line(line: str) -> float:
    m = _DRAWS_RE.search(str(line or ""))
    try:
        return float(m.group(1)) if m else 0.0
    except Exception:
        return 0.0


def latest_draws(log_path, tail_bytes: int = 256 * 1024) -> tuple[float, float]:
    """从日志尾部读最后一条 draws/frame；返回 (draws, mtime)。"""
    p = Path(str(log_path or ""))
    try:
        if not p.is_file():
            return 0.0, 0.0
        st = p.stat()
        with open(p, "rb") as f:
            if st.st_size > tail_bytes:
                f.seek(-tail_bytes, os.SEEK_END)
                f.readline()  # 丢掉半行
            raw = f.read()
        draws = 0.0
        for line in reversed(raw.decode("utf-8", "replace").splitlines()):
            m = _DRAWS_RE.search(line)
            if m:
                try:
                    draws = float(m.group(1))
                    return draws, float(st.st_mtime)
                except Exception:
                    continue
        return 0.0, float(st.st_mtime)
    except Exception:
        return 0.0, 0.0


def latest_fps(log_path, tail_bytes: int = 256 * 1024) -> float:
    p = Path(str(log_path or ""))
    try:
        if not p.is_file():
            return 0.0
        st = p.stat()
        with open(p, "rb") as f:
            if st.st_size > tail_bytes:
                f.seek(-tail_bytes, os.SEEK_END)
                f.readline()
            raw = f.read()
        for line in reversed(raw.decode("utf-8", "replace").splitlines()):
            m = _FPS_RE.search(line)
            if m:
                return max(0.0, float(m.group(1)))
    except Exception:
        pass
    return 0.0
