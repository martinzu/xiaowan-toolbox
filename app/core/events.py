"""纯 Python 轻量化信号/事件分发器（替代 PySide6 Signal，零外部依赖）。"""

from __future__ import annotations

import threading
from typing import Any, Callable


class Signal:
    """线程安全的轻量信号。支持 `.connect(fn)` / `.disconnect(fn)` / `.emit(*args)`。"""

    def __init__(self) -> None:
        self._listeners: list[Callable[..., Any]] = []
        self._lock = threading.RLock()

    def connect(self, fn: Callable[..., Any]) -> None:
        with self._lock:
            if fn not in self._listeners:
                self._listeners.append(fn)

    def disconnect(self, fn: Callable[..., Any]) -> None:
        with self._lock:
            try:
                self._listeners.remove(fn)
            except ValueError:
                pass

    def emit(self, *args: Any, **kwargs: Any) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for fn in listeners:
            try:
                fn(*args, **kwargs)
            except Exception:
                # 单个监听者异常不阻断其它监听者或工作线程
                pass
