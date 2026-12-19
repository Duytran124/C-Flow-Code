"""Đếm lượt xem web: ẩn danh (không lưu IP), gộp theo ngày.

- Mỗi lượt mở trang gọi /api/hit một lần. Người xem được nhận diện bằng hash(ngày + IP + trình duyệt)
  nên chỉ biết "bao nhiêu người khác nhau mỗi ngày", không truy ngược được ai.
- Dữ liệu lưu cùng database với diễn đàn (Neon nếu có DATABASE_URL, nếu không thì SQLite tạm thời).
- Ghi gộp: cộng dồn trong RAM rồi ghi vào database mỗi 30 giây để không làm chậm web.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import re
import threading
import time

from app import forum

FLUSH_SECONDS = int(os.environ.get("CPPFLOW_STATS_FLUSH", "30"))
MAX_PENDING = 20000
_BOT = re.compile(r"bot|crawl|spider|slurp|uptime|monitor|preview|facebookexternalhit|headless|curl|wget|python-requests", re.I)
_SALT = (os.environ.get("FORUM_ADMIN_TOKEN") or os.environ.get("CPPFLOW_STATS_SALT") or "cppflow").encode()

_LOCK = threading.Lock()
_PENDING: dict[tuple[str, str], int] = {}
_READY = False
_THREAD_STARTED = False
_TOTAL_CACHE = {"at": 0.0, "value": 0}


def _today() -> str:
    # Giờ Việt Nam (UTC+7) để "hôm nay" khớp với người dùng.
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=7)).strftime("%Y-%m-%d")


def _visitor(day: str, ip: str, ua: str) -> str:
    return hmac.new(_SALT, f"{day}|{ip}|{ua}".encode("utf-8", "replace"), hashlib.sha256).hexdigest()[:16]


def _ensure() -> None:
    global _READY
    if _READY:
        return
    with forum._db() as run:
        run("""CREATE TABLE IF NOT EXISTS pageviews (
            day TEXT NOT NULL, visitor TEXT NOT NULL, views INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, visitor))""")
    _READY = True


def _flush() -> None:
    with _LOCK:
        batch = dict(_PENDING)
        _PENDING.clear()
    if not batch:
        return
    try:
        _ensure()
        with forum._db() as run:
            for (day, visitor), n in batch.items():
                run("INSERT INTO pageviews (day, visitor, views) VALUES (?, ?, ?) "
                    "ON CONFLICT (day, visitor) DO UPDATE SET views = pageviews.views + excluded.views", (day, visitor, n))
        _TOTAL_CACHE["at"] = 0.0  # tổng đã đổi: lần hỏi sau đọc lại từ database
    except Exception as exc:
        print(f"[stats] không ghi được lượt xem: {type(exc).__name__}: {exc}", flush=True)
        with _LOCK:  # giữ lại để thử lần sau (không để phình vô hạn)
            if len(_PENDING) < MAX_PENDING:
                for k, n in batch.items():
                    _PENDING[k] = _PENDING.get(k, 0) + n


def _loop() -> None:
    while True:
        time.sleep(FLUSH_SECONDS)
        _flush()


def _start() -> None:
    global _THREAD_STARTED
    if not _THREAD_STARTED:
        _THREAD_STARTED = True
        threading.Thread(target=_loop, daemon=True).start()


def record(ip: str, ua: str) -> None:
    if not ua or _BOT.search(ua):
        return
    day = _today()
    key = (day, _visitor(day, ip, ua))
    _start()
    with _LOCK:
        if key not in _PENDING and len(_PENDING) >= MAX_PENDING:
            return
        _PENDING[key] = _PENDING.get(key, 0) + 1


def total_views() -> int:
    """Tổng lượt xem từ trước tới nay (lưu tạm 60 giây để không truy vấn liên tục)."""
    now = time.time()
    if now - _TOTAL_CACHE["at"] < 60:
        return _TOTAL_CACHE["value"] + sum(_PENDING.values())
    try:
        _ensure()
        with forum._db() as run:
            rows = run("SELECT COALESCE(SUM(views), 0) AS n FROM pageviews")
        _TOTAL_CACHE.update(at=now, value=int(rows[0]["n"]))
    except Exception as exc:
        print(f"[stats] không đọc được tổng: {type(exc).__name__}: {exc}", flush=True)
    return _TOTAL_CACHE["value"] + sum(_PENDING.values())


def report(days: int = 30) -> dict:
    _flush()
    _ensure()
    start = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=7) - dt.timedelta(days=days - 1)).strftime("%Y-%m-%d")
    with forum._db() as run:
        rows = run("SELECT day, SUM(views) AS views, COUNT(*) AS visitors FROM pageviews WHERE day >= ? GROUP BY day ORDER BY day", (start,))
        tot = run("SELECT COALESCE(SUM(views), 0) AS views FROM pageviews")
    by_day = {r["day"]: (int(r["views"]), int(r["visitors"])) for r in rows}
    out = []
    for i in range(days):
        d = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=7) - dt.timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        v = by_day.get(d, (0, 0))
        out.append({"day": d, "views": v[0], "visitors": v[1]})
    today = out[-1]
    return {
        "storage": forum.storage_kind(),
        "today": today,
        "last7": {"views": sum(x["views"] for x in out[-7:]), "visitors": sum(x["visitors"] for x in out[-7:])},
        "last30": {"views": sum(x["views"] for x in out), "visitors": sum(x["visitors"] for x in out)},
        "totalViews": int(tot[0]["views"]),
        "online": online_report(),
        "days": out,
    }


# ---- Ai đang online: mỗi tab đang mở gửi "nhịp tim" 30 giây/lần; quá 75 giây không thấy thì coi như đã thoát ----
ONLINE_TTL = 75
MAX_TABS = 5000
MAX_TABS_PER_VISITOR = 12
_VIEWS = {"run", "debug", "stress", "forum"}
_PRESENCE: dict[str, dict] = {}
_PEAK = {"online": 0, "at": 0.0}
_STARTED = time.time()
_PRESENCE_LOCK = threading.Lock()


def _device(ua: str) -> str:
    return "Điện thoại" if re.search(r"mobile|android|iphone|ipad", ua, re.I) else "Máy tính"


def _mask_ip(ip: str) -> str:
    if ":" in ip:  # IPv6
        return ":".join(ip.split(":")[:3]) + ":*"
    parts = ip.split(".")
    return ".".join(parts[:2] + ["*", "*"]) if len(parts) == 4 else "?"


def _sweep(now: float) -> None:
    for k in [k for k, v in _PRESENCE.items() if now - v["last"] > ONLINE_TTL]:
        _PRESENCE.pop(k, None)


def ping(tab: str, ip: str, ua: str, view: str) -> int:
    """Ghi nhận một tab đang online. Trả về số người đang online."""
    now = time.time()
    if ua and not _BOT.search(ua) and re.fullmatch(r"[\w-]{6,40}", tab or ""):
        vis = _visitor(_today(), ip, ua)
        with _PRESENCE_LOCK:
            _sweep(now)
            cur = _PRESENCE.get(tab)
            mine = sum(1 for v in _PRESENCE.values() if v["vid"] == vis)
            if cur is None and (len(_PRESENCE) >= MAX_TABS or mine >= MAX_TABS_PER_VISITOR):
                pass
            else:
                _PRESENCE[tab] = {"vid": vis, "ip": _mask_ip(ip), "device": _device(ua),
                                  "view": view if view in _VIEWS else "run",
                                  "first": cur["first"] if cur else now, "last": now}
            n = len({v["vid"] for v in _PRESENCE.values()})
            if n > _PEAK["online"]:
                _PEAK.update(online=n, at=now)
            return n
    return online_count()


def online_count() -> int:
    with _PRESENCE_LOCK:
        _sweep(time.time())
        return len({v["vid"] for v in _PRESENCE.values()})


def online_report() -> dict:
    now = time.time()
    with _PRESENCE_LOCK:
        _sweep(now)
        people: dict[str, dict] = {}
        for v in _PRESENCE.values():
            p = people.setdefault(v["vid"], {"id": v["vid"][:6], "ip": v["ip"], "device": v["device"], "views": set(),
                                             "tabs": 0, "seconds": 0})
            p["views"].add(v["view"])
            p["tabs"] += 1
            p["seconds"] = max(p["seconds"], int(now - v["first"]))
        rows = sorted(people.values(), key=lambda r: r["seconds"])
        for r in rows:
            r["views"] = sorted(r["views"])
        return {"count": len(rows), "tabs": len(_PRESENCE), "peak": _PEAK["online"],
                "peakAt": _PEAK["at"], "since": _STARTED, "list": rows[:50]}
