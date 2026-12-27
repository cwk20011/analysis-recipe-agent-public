"""로컬 추론 중 시스템 전체의 여유 물리 메모리를 주기적으로 관찰한다."""
from __future__ import annotations

import ctypes
import sys
import threading
from pathlib import Path
from typing import Callable


def physical_memory() -> tuple[int, int] | None:
    """(전체, 사용 가능 바이트). 지원하지 않는 환경에서는 None."""
    try:
        if sys.platform == "win32":
            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                            ("total_physical", ctypes.c_uint64), ("available_physical", ctypes.c_uint64),
                            ("total_pagefile", ctypes.c_uint64), ("available_pagefile", ctypes.c_uint64),
                            ("total_virtual", ctypes.c_uint64), ("available_virtual", ctypes.c_uint64),
                            ("available_extended_virtual", ctypes.c_uint64)]
            info = MemoryStatus()
            info.length = ctypes.sizeof(info)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
                return None
            return info.total_physical, info.available_physical
        if sys.platform.startswith("linux"):
            values = {}
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
                key, _, rest = line.partition(":")
                if key in {"MemTotal", "MemAvailable"}:
                    values[key] = int(rest.strip().split()[0]) * 1024
            if "MemTotal" in values and "MemAvailable" in values:
                return values["MemTotal"], values["MemAvailable"]
    except (OSError, ValueError, AttributeError, IndexError):
        return None
    return None


class PhysicalMemoryMonitor:
    def __init__(self, reader: Callable[[], tuple[int, int] | None] = physical_memory, interval: float = 0.5):
        self.reader = reader
        self.interval = interval
        self.samples: list[tuple[int, int]] = []
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None

    def _sample(self) -> None:
        try:
            value = self.reader()
            if value is not None and 0 <= value[1] <= value[0]:
                self.samples.append(value)
        except Exception:
            # 모니터링 오류는 판정 결과나 모델 호출을 중단하지 않는다.
            pass

    def start(self) -> None:
        self._sample()

        def sample_until_stopped() -> None:
            while not self.stop_event.wait(self.interval):
                self._sample()

        self.thread = threading.Thread(target=sample_until_stopped, daemon=True)
        self.thread.start()

    def finish(self) -> dict | None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)
        self._sample()
        if not self.samples:
            return None
        return {"scope": "system_physical", "total_bytes": self.samples[0][0],
                "available_before_bytes": self.samples[0][1],
                "minimum_available_bytes": min(value[1] for value in self.samples),
                "available_after_bytes": self.samples[-1][1],
                "sample_count": len(self.samples), "interval_seconds": self.interval}
