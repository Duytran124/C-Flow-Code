"""Theo dõi RAM để web KHÔNG bị hệ điều hành "giết" khi hết bộ nhớ.

Trên máy free (ví dụ Render 512 MB) mỗi lần biên dịch với <bits/stdc++.h> tốn ~200 MB và mỗi phiên debug
~150 MB. Chỉ cần vài việc cùng lúc là hết RAM, nền tảng giết cả web và khởi động lại (mọi người bị văng).
Module này cho biết còn bao nhiêu RAM để web từ chối việc nặng MỚI trước khi quá muộn.

Thứ tự tìm giới hạn RAM: biến CPPFLOW_MEM_LIMIT_MB -> cgroup v2 -> cgroup v1 -> Render (mặc định 512 MB)
-> không biết (chỉ canh MemAvailable của máy).
"""
from __future__ import annotations

import os
import threading
import time

_CACHE_SECONDS = 0.5
_LOCK = threading.Lock()
_CACHE: tuple[float, "Snapshot | None"] = (0.0, None)
_PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


class Snapshot:
    __slots__ = ("limit_mb", "used_mb", "free_mb", "source")

    def __init__(self, limit_mb: float | None, used_mb: float, free_mb: float, source: str):
        self.limit_mb, self.used_mb, self.free_mb, self.source = limit_mb, used_mb, free_mb, source

    def as_dict(self) -> dict:
        return {"limitMb": None if self.limit_mb is None else round(self.limit_mb),
                "usedMb": round(self.used_mb), "freeMb": round(self.free_mb), "source": self.source}


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return None


def _host_total_mb() -> float | None:
    for line in (_read("/proc/meminfo") or "").splitlines():
        if line.startswith("MemTotal:"):
            return int(line.split()[1]) / 1024
    return None


def _host_available_mb() -> float | None:
    for line in (_read("/proc/meminfo") or "").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024
    return None


def _stat_value(text: str | None, key: str) -> int:
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == key:
            return int(parts[1])
    return 0


def _process_rss_mb() -> float:
    """Tổng RSS của mọi tiến trình thấy được (trong container chỉ có tiến trình của chính web này)."""
    total = 0
    try:
        for name in os.listdir("/proc"):
            if name.isdigit():
                text = _read(f"/proc/{name}/statm")
                if text:
                    total += int(text.split()[1])
    except OSError:
        pass
    return total * _PAGE / (1024 * 1024)


def _compute() -> Snapshot:
    host_total = _host_total_mb()
    explicit = os.environ.get("CPPFLOW_MEM_LIMIT_MB", "").strip()
    limit: float | None = None
    source = "host"
    cg_used: float | None = None

    v2_max = _read("/sys/fs/cgroup/memory.max")
    v2_cur = _read("/sys/fs/cgroup/memory.current")
    v1_max = _read("/sys/fs/cgroup/memory/memory.limit_in_bytes")
    v1_cur = _read("/sys/fs/cgroup/memory/memory.usage_in_bytes")
    if v2_max and v2_max.isdigit() and v2_cur and v2_cur.isdigit():
        limit, source = int(v2_max) / 1048576, "cgroup"
        inactive = _stat_value(_read("/sys/fs/cgroup/memory.stat"), "inactive_file")
        cg_used = max(0.0, (int(v2_cur) - inactive) / 1048576)
    elif v1_max and v1_max.isdigit() and v1_cur and v1_cur.isdigit() and int(v1_max) < (1 << 50):
        limit, source = int(v1_max) / 1048576, "cgroup"
        inactive = _stat_value(_read("/sys/fs/cgroup/memory/memory.stat"), "total_inactive_file")
        cg_used = max(0.0, (int(v1_cur) - inactive) / 1048576)

    if explicit.isdigit() and int(explicit) > 0:
        limit, source = float(explicit), "env"
        cg_used = None  # giới hạn do người dùng đặt: tự đo bằng RSS cho chắc
    elif limit is None and os.environ.get("RENDER"):
        limit, source = 512.0, "render"
    if limit is not None and host_total is not None and limit > host_total * 1.05 and source == "cgroup":
        limit = None  # cgroup "không giới hạn" (số rất lớn)

    if limit is None:
        avail = _host_available_mb()
        used = (host_total - avail) if (host_total and avail is not None) else _process_rss_mb()
        return Snapshot(None, used, avail if avail is not None else 1e9, "host")
    used = cg_used if cg_used is not None else _process_rss_mb()
    return Snapshot(limit, used, max(0.0, limit - used), source)


def snapshot() -> Snapshot:
    global _CACHE
    now = time.monotonic()
    with _LOCK:
        at, snap = _CACHE
        if snap is not None and now - at < _CACHE_SECONDS:
            return snap
    snap = _compute()
    with _LOCK:
        _CACHE = (now, snap)
    return snap


def limit_mb() -> float | None:
    return snapshot().limit_mb


def free_mb() -> float:
    return snapshot().free_mb


def enough_for(need_mb: float) -> bool:
    """Còn đủ RAM để nhận thêm một việc nặng cần khoảng need_mb không?"""
    if os.environ.get("CPPFLOW_MEMGUARD", "1") == "0":
        return True
    return free_mb() >= need_mb
