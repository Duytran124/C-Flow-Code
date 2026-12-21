"""Chuyển việc chạy code sang một hoặc NHIỀU "runner" đặt ở nơi khác.

Runner có 2 loại (web tự nhận biết qua /api/health của runner):
  - "docker": máy cá nhân chạy Docker (ví dụ qua ngrok). Mạnh và cô lập tốt hơn, nên LUÔN được ưu tiên khi đang bật.
  - "direct": một web C-Flow-Code khác (ví dụ Render thứ hai) chạy trực tiếp. Chỉ dùng để GIÚP khi máy chính đang bận.
Nếu không runner nào dùng được thì web chính tự chạy như bình thường, nên runner phụ chết cũng không sao.

Cấu hình trên web chính (biến môi trường):
  CPPFLOW_REMOTE_RUNNER_URL    địa chỉ https của runner; có thể ghi NHIỀU địa chỉ, cách nhau bằng dấu phẩy hoặc khoảng trắng
  CPPFLOW_REMOTE_RUNNER_TOKEN  mật khẩu dùng chung với MỌI runner (đặt giá trị dài, ngẫu nhiên)
  CPPFLOW_REMOTE_ALLOW_DIRECT  đặt 0 nếu KHÔNG muốn dùng runner loại "direct" (mặc định 1)
Trên mỗi runner phụ đặt CPPFLOW_RUNNER_TOKEN = cùng mật khẩu ở trên (nên API của nó chỉ web chính gọi được).
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable

_RAW_URLS = os.environ.get("CPPFLOW_REMOTE_RUNNER_URL", "")
URLS: list[str] = []
for _part in re.split(r"[\s,;]+", _RAW_URLS.strip()):
    _part = _part.strip().rstrip("/")
    if _part and _part not in URLS:
        URLS.append(_part)
URL = URLS[0] if URLS else ""  # giữ lại cho mã cũ
TOKEN = os.environ.get("CPPFLOW_REMOTE_RUNNER_TOKEN", "").strip()

# Đặt CPPFLOW_REMOTE_DEBUG=0 để chỉ chuyển nút "Chạy C++" sang runner, còn debug vẫn chạy trên web công khai.
# (Container debug trên runner dùng quyền ptrace và seccomp lỏng hơn container chạy thường.)
DEBUG_ENABLED = os.environ.get("CPPFLOW_REMOTE_DEBUG", "1").strip() != "0"
DIRECT_STEPS = os.environ.get("CPPFLOW_DIRECT_STEPS", "0").strip() == "1"  # bật: trình duyệt gọi thẳng máy phụ cho bước debug
ALLOW_DIRECT = os.environ.get("CPPFLOW_REMOTE_ALLOW_DIRECT", "1").strip() != "0"

HEALTH_TIMEOUT = 10             # máy phụ 0,1 CPU đang biên dịch có thể trả lời health chậm, đừng vội coi là hỏng
RUN_TIMEOUT = 75
START_TIMEOUT = 75
STEP_TIMEOUT = 45
HEALTH_INTERVAL_DOCKER = 8      # giây giữa các lần kiểm tra runner Docker
HEALTH_INTERVAL_DIRECT = 10     # runner phụ: kiểm tra thưa hơn (việc kiểm tra cũng giữ cho nó không ngủ)
BUSY_COOLDOWN = 3.0             # giây: runner báo bận thì đừng gửi tiếp trong khoảng này
FAILS_BEFORE_DOWN = 3          # số lần lỗi liên tiếp trước khi coi runner là hỏng
RETRY_WITHIN_SECONDS = 5        # chỉ thử runner khác nếu lỗi kết nối xảy ra NHANH (tránh chờ gấp đôi)
MAX_RESPONSE_BYTES = 2_000_000

_SESSION_RE = re.compile(r"^r(\d*)_(.*)$")
_UUID = re.compile(r"^[0-9a-fA-F-]{36}$")
_LOCK = threading.Lock()
_TL = threading.local()


class RemoteUnavailable(RuntimeError):
    """Runner từ xa không dùng được (tắt, sai mật khẩu, lỗi mạng...)."""


class _Runner:
    def __init__(self, index: int, url: str):
        self.index = index
        self.url = url
        self.ok = False
        self.kind = ""           # "docker" | "direct"
        self.heavy = 0
        self.inflight = 0        # số việc web chính đang gửi tới runner này (đếm tức thời)
        self.cap = 8
        self.free_mb: float | None = None
        self.version = ""
        self.busy_until = 0.0    # runner vừa báo "bận" thì tạm nghỉ vài giây (không phải 20 giây chờ health)
        self.fails = 0           # số lần lỗi liên tiếp (chỉ coi là hỏng khi lỗi nhiều lần liên tiếp)
        self.dbg_n = 0           # số phiên debug đang có trên runner (web chính cộng thêm ngay khi gửi đi, health sẽ chỉnh lại)
        self.dbg_cap = 99
        self.dbg = ""            # "số phiên debug/giới hạn" của runner, để dễ chẩn đoán
        self.checked = 0.0

    def load(self) -> int:
        return max(self.heavy, self.inflight)

    def ratio(self) -> float:
        return self.load() / max(1, self.cap)

    def has_room(self) -> bool:
        return (self.ok and self.load() < self.cap and time.monotonic() >= self.busy_until
                and (self.free_mb is None or self.free_mb >= 150))

    def usable_kind(self) -> bool:
        return self.kind == "docker" or (self.kind == "direct" and ALLOW_DIRECT)

    def info(self) -> dict:
        return {"index": self.index, "kind": self.kind or "?", "ok": self.ok, "heavy": self.heavy, "cap": self.cap, "debug": self.dbg or "?", "version": self.version or "?",
                "freeMb": None if self.free_mb is None else int(self.free_mb)}


RUNNERS: list[_Runner] = [_Runner(i, u) for i, u in enumerate(URLS)]
_LOCAL_BUSY: Callable[[], bool] = lambda: False
_THREAD_STARTED = False


def enabled() -> bool:
    return bool(RUNNERS and TOKEN)


def set_local_busy(fn: Callable[[], bool]) -> None:
    """Web chính cho biết "máy mình đang bận" để quyết định có nhờ runner phụ (direct) không."""
    global _LOCAL_BUSY
    _LOCAL_BUSY = fn


def _log(message: str) -> None:
    # Không bao giờ ghi mật khẩu ra log.
    print(f"[remote-runner] {message}", file=sys.stderr, flush=True)


def _request(runner: _Runner, method: str, path: str, payload: Any, timeout: float) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        runner.url + path,
        data=data,
        method=method,
        headers={
            "Content-Type": "application/json",
            "X-Runner-Token": TOKEN,
            # Bỏ qua trang cảnh báo của ngrok (gói miễn phí) cho các lời gọi API.
            "ngrok-skip-browser-warning": "1",
            "User-Agent": "cpp-flow-proxy/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read(MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read(MAX_RESPONSE_BYTES)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RemoteUnavailable(f"không kết nối được runner: {exc}") from exc
    try:
        return status, json.loads(raw)
    except ValueError as exc:
        # Ví dụ trang HTML "tunnel offline" của ngrok.
        raise RemoteUnavailable(f"runner trả về dữ liệu không phải JSON (HTTP {status})") from exc


def _check(runner: _Runner) -> None:
    """Hỏi /api/health của một runner và cập nhật trạng thái (chạy trong luồng nền, không chặn người dùng)."""
    try:
        status, data = _request(runner, "GET", "/api/health", None, HEALTH_TIMEOUT)
        good = status == 200 and isinstance(data, dict) and bool(data.get("ok")) and bool(data.get("ready"))
        kind = data.get("runner") if isinstance(data, dict) else ""
        if good and kind in ("docker", "direct"):
            load = data.get("load") if isinstance(data.get("load"), dict) else {}
            mem = load.get("mem") if isinstance(load.get("mem"), dict) else {}
            with _LOCK:
                runner.ok, runner.kind = True, kind
                runner.fails = 0
                runner.heavy = int(load.get("heavy", 0) or 0)
                runner.cap = max(1, int(load.get("cap", 8) or 8))
                runner.free_mb = float(mem["freeMb"]) if mem.get("freeMb") is not None else None
                dbg = load.get("debug") if isinstance(load.get("debug"), dict) else None
                if dbg:
                    runner.dbg_n = int(dbg.get("sessions", 0) or 0)
                    runner.dbg_cap = max(1, int(dbg.get("cap", 99) or 99))
                runner.version = str(data.get("version", "cũ (<v46)"))
                runner.dbg = f"{dbg.get('sessions')}/{dbg.get('cap')}" if dbg else "?"
                runner.checked = time.monotonic()
            return
    except (RemoteUnavailable, ValueError, TypeError):
        pass
    with _LOCK:
        runner.fails += 1
        if runner.fails >= FAILS_BEFORE_DOWN or not runner.ok:
            runner.ok = False
        runner.checked = time.monotonic()


def _loop() -> None:
    while True:
        for runner in RUNNERS:
            interval = HEALTH_INTERVAL_DOCKER if runner.kind != "direct" else HEALTH_INTERVAL_DIRECT
            if time.monotonic() - runner.checked >= interval:
                _check(runner)
        time.sleep(2)


def _ensure_thread() -> None:
    global _THREAD_STARTED
    if _THREAD_STARTED or not enabled():
        return
    with _LOCK:
        if _THREAD_STARTED:
            return
        _THREAD_STARTED = True
    threading.Thread(target=_loop, name="remote-health", daemon=True).start()


def _candidates(local_busy: bool, debug: bool = False) -> list[_Runner]:
    """Runner nên thử, theo thứ tự ưu tiên: Docker (mọi lúc), rồi runner phụ direct (chỉ khi máy chính bận)."""
    if debug:  # mở phiên debug: trải đều, runner ÍT phiên debug nhất trước (mỗi phiên có CPU riêng thì chạy nhanh hơn)
        with _LOCK:
            pool = [r for r in RUNNERS if r.has_room() and r.dbg_n < r.dbg_cap and r.usable_kind()]
            return sorted(pool, key=lambda r: (r.dbg_n, r.ratio()))
    with _LOCK:
        docker = sorted((r for r in RUNNERS if r.has_room() and r.kind == "docker"), key=lambda r: r.ratio())
        direct = sorted((r for r in RUNNERS if r.has_room() and r.kind == "direct" and ALLOW_DIRECT), key=lambda r: r.ratio())
    return docker + (direct if local_busy else [])


def available(local_busy: bool | None = None, debug: bool = False) -> bool:
    """Có runner dùng được cho việc này không? (Docker mọi lúc; runner phụ chỉ khi máy chính đang bận.)"""
    if not enabled():
        return False
    _ensure_thread()
    busy = _LOCAL_BUSY() if local_busy is None else local_busy
    _TL.debug = debug
    _TL.force_busy = local_busy  # post() dùng đúng cách đánh giá "máy chính bận" này (vd: debug cần nhiều RAM hơn chạy thường)
    chosen = _candidates(busy, debug)
    _TL.selected = chosen[0].index if chosen else None
    return bool(chosen)


def docker_available() -> bool:
    """Chỉ tính runner Docker (dùng để hiện nhãn "chạy bằng Docker" ở thanh trạng thái)."""
    if not enabled():
        return False
    _ensure_thread()
    with _LOCK:
        return any(r.ok and r.kind == "docker" for r in RUNNERS)


def any_ok() -> bool:
    """Có bất kỳ runner nào đang sống và còn chỗ không (để cổng vào web chính nới giới hạn)."""
    if not enabled():
        return False
    _ensure_thread()
    with _LOCK:
        return any(r.ok and r.usable_kind() and (r.kind == "docker" or r.has_room()) for r in RUNNERS)


def extra_capacity() -> int:
    """Số việc nặng có thể "gửi đi" thêm nhờ các runner đang sống."""
    if not enabled():
        return 0
    with _LOCK:
        return sum(r.cap for r in RUNNERS if r.ok and r.usable_kind())


def status() -> list[dict]:
    with _LOCK:
        return [r.info() for r in RUNNERS]


def _mark_down(runner: _Runner) -> None:
    with _LOCK:
        runner.fails += 1
        if runner.fails >= FAILS_BEFORE_DOWN:  # một lần chậm/lỗi lẻ tẻ thì chưa coi là hỏng (tránh "tắt nhầm" máy phụ đang bận)
            runner.ok = False
        runner.checked = time.monotonic()


def post(path: str, payload: Any, timeout: float, runner: int | None = None) -> tuple[int, Any]:
    """POST tới runner. Ném RemoteUnavailable nếu không runner nào dùng được.

    runner=None: chọn runner đã được available() chọn (hoặc chọn lại), nếu lỗi kết nối nhanh thì thử runner kế tiếp.
    runner=N: chỉ dùng đúng runner N (dành cho phiên debug đã gắn với một runner).
    """
    if runner is not None:
        order = [RUNNERS[runner]] if 0 <= runner < len(RUNNERS) else []
    else:
        selected = getattr(_TL, "selected", None)
        forced = getattr(_TL, "force_busy", None)
        chosen = _candidates(_LOCAL_BUSY() if forced is None else forced, bool(getattr(_TL, "debug", False)))
        if selected is not None:  # ưu tiên đúng runner mà available() vừa chọn
            chosen.sort(key=lambda r: r.index != selected)
        order = chosen
    if not order:
        raise RemoteUnavailable("không có runner nào sẵn sàng")
    last: Exception | None = None
    busy_reply: tuple[int, Any] | None = None
    for item in order:
        started = time.monotonic()
        with _LOCK:
            item.inflight += 1
        try:
            status_code, data = _request(item, "POST", path, payload, timeout)
        except RemoteUnavailable as exc:
            _mark_down(item)
            last = exc
            if runner is not None or time.monotonic() - started > RETRY_WITHIN_SECONDS:
                raise
            continue
        finally:
            with _LOCK:
                item.inflight -= 1
        is_busy = isinstance(data, dict) and (
            data.get("kind") == "busy" or (status_code == 503 and "detail" in data))  # runner còn sống nhưng đang đầy
        if is_busy:
            with _LOCK:
                item.busy_until = time.monotonic() + BUSY_COOLDOWN  # tạm nghỉ vài giây rồi thử lại, không khóa tới lần health sau
            busy_reply = (status_code, data)
            if runner is not None:
                return busy_reply
            continue
        if status_code == 500 and runner is None:  # runner gặp lỗi bất ngờ: thử runner khác, không đánh dấu hỏng
            last = RemoteUnavailable("runner trả lỗi 500")
            continue
        if status_code in (401, 403, 502, 503, 504):
            if status_code in (401, 403):
                _log("runner từ chối mật khẩu (HTTP %d): kiểm tra CPPFLOW_REMOTE_RUNNER_TOKEN" % status_code)
            _mark_down(item)
            last = RemoteUnavailable(f"runner không sẵn sàng (HTTP {status_code})")
            if runner is not None or time.monotonic() - started > RETRY_WITHIN_SECONDS:
                raise last
            continue
        _TL.last = item.index
        with _LOCK:
            item.fails = 0
        if path == "/api/debug/start" and status_code == 200:
            with _LOCK:
                item.dbg_n += 1
        return status_code, data
    if busy_reply is not None:
        return busy_reply  # mọi runner đều đang đầy: trả lời "bận" để web chính tự quyết (thường là chạy trên máy mình)
    raise last or RemoteUnavailable("không runner nào trả lời")


def tag_session(data: Any) -> Any:
    """Gắn tiền tố "r<số runner>_" vào sessionId để các bước sau biết phiên debug này nằm trên runner nào."""
    if isinstance(data, dict) and isinstance(data.get("sessionId"), str):
        sid = data["sessionId"]
        idx = getattr(_TL, "last", 0)
        data["sessionId"] = f"r{idx}_{sid}"
        if DIRECT_STEPS and 0 <= idx < len(RUNNERS):
            # Trình duyệt có thể gọi thẳng máy phụ cho các bước sau (nhẹ cho máy chính); thất bại thì tự quay về đường cũ.
            data["direct"] = {"url": RUNNERS[idx].url.rstrip("/"), "sessionId": sid}
    return data


def is_remote_session(session_id: str) -> bool:
    return _SESSION_RE.match(session_id) is not None


def session_runner(session_id: str) -> int:
    match = _SESSION_RE.match(session_id)
    return int(match.group(1)) if match and match.group(1) else 0


def real_session_id(session_id: str) -> str | None:
    """sessionId thật trên runner; None nếu sai định dạng (chặn ký tự lạ đưa vào đường dẫn URL)."""
    match = _SESSION_RE.match(session_id)
    real = match.group(2) if match else ""
    return real if _UUID.match(real) else None
