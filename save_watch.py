#!/usr/bin/env python3
# coding: utf8
"""存档目录变动监听（V1.9.39）。

只做“便宜”的目录签名：文件数、总字节、最新 mtime、mtime 合计。
不读文件内容、不解析 SAVE、不在 UI 线程跑。

稳定判定：连续两次采样到同一个新签名才回调，避免游戏正在写盘时
把半截目录当成一次变动，导致界面反复刷新。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable

from save_library import tree_signature


class SaveChangeWatcher(threading.Thread):
    def __init__(self, data_root: Path, title: str,
                 on_change: Callable[[tuple], None],
                 interval: float = 3.0,
                 settle_ticks: int = 1,
                 name: str = "save-watch"):
        super().__init__(name=name, daemon=True)
        self.data_root = Path(data_root)
        self.title = str(title or "").upper()
        self.active = self.data_root / "data" / self.title / "saves"
        self.selected_file = self.data_root / "save_library" / "selected.txt"
        self.on_change = on_change
        self.interval = max(0.2, float(interval))
        self.settle_ticks = max(1, int(settle_ticks))
        self._stop = threading.Event()

    def signature(self) -> tuple:
        sig = tree_signature(self.active)
        # tree_signature 只看总量；同大小覆盖、同秒新档会漏。这里补文件级指纹。
        detail = []
        try:
            for p in sorted(self.active.rglob("*"))[:4000]:
                if p.is_file():
                    st = p.stat()
                    detail.append((p.relative_to(self.active).as_posix(),
                                   int(st.st_mtime_ns), int(st.st_size)))
        except Exception:
            detail = []
        try:
            st = self.selected_file.stat()
            sel = (int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            sel = (0, 0)
        return tuple(sig) + (tuple(detail),) + sel

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        try:
            stable = self.signature()
        except Exception:
            stable = (0, 0, 0, 0, 0, 0)
        pending = None
        hits = 0
        while not self._stop.wait(self.interval):
            try:
                sig = self.signature()
            except Exception:
                continue
            if sig == stable:
                pending = None
                hits = 0
                continue
            if sig == pending:
                hits += 1
            else:
                pending = sig
                hits = 1
            if hits < self.settle_ticks:
                continue
            stable = sig
            pending = None
            hits = 0
            try:
                self.on_change(sig)
            except Exception:
                # 监听线程不能因为一次 UI 投递失败就退出。
                pass
