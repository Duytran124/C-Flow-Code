import hashlib
import json
import hmac
import os
import re
import threading
import time
from collections import OrderedDict, defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from typing import Annotated
from pydantic import BaseModel, Field, StringConstraints

from app import memguard, remote, sandbox
from app.runner import run_cpp, DockerUnavailable, RunnerError
from app.stress import run_stress
from app.diverge import run_diverge
from app.crash import run_crash
from app import ai, linkfetch, forum, stats
from app.debugger import (
    DebuggerError,
    DebuggerBusy,
    sessions_full as _debug_sessions_full,
    session_count as _debug_session_count,
    DockerUnavailable as DebugDockerUnavailable,
    start_debug,
    step_debug,
    stop_debug,
)

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"

app = FastAPI(title="C++ Flow", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def static_cache(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/static/") and response.status_code == 200:
        if request.query_params.get("v"):  # địa chỉ có số phiên bản: đổi file thì đổi số, nên cho lưu rất lâu
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
    return response


# CORS (chỉ bật khi đặt CPPFLOW_CORS_ORIGINS, ví dụ trên MÁY PHỤ): cho phép trình duyệt từ web chính gọi thẳng các bước debug.
_CORS_ORIGINS = [o.strip().rstrip("/") for o in os.environ.get("CPPFLOW_CORS_ORIGINS", "").split(",") if o.strip()]
if _CORS_ORIGINS:
    from fastapi.middleware.cors import CORSMiddleware
    app.add_middleware(CORSMiddleware, allow_origins=_CORS_ORIGINS, allow_methods=["POST", "OPTIONS"],
                       allow_headers=["content-type"], max_age=600)
app.add_middleware(GZipMiddleware, minimum_size=800)  # nén HTML/CSS/JS/JSON: tải nhanh hơn, tốn ít băng thông

# Vai trò "runner": nếu đặt CPPFLOW_RUNNER_TOKEN thì mọi lời gọi /api/* (trừ /api/health)
# phải kèm header X-Runner-Token đúng. Dùng cho máy chạy Docker mà web công khai gọi tới.
RUNNER_TOKEN = os.environ.get("CPPFLOW_RUNNER_TOKEN", "").strip()
_DIRECT_STEP_PATH = re.compile(r"^/api/debug/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/(step|stop)$")

# Vai trò "web công khai": nếu có mật khẩu runner trong biến môi trường, không cho code người dùng
# (cùng user, chế độ trực tiếp) đọc được nó qua /proc.
if remote.TOKEN or RUNNER_TOKEN:
    sandbox.protect_process()


@app.middleware("http")
async def require_runner_token(request: Request, call_next):
    path = request.url.path
    # Khi bật CORS cho trình duyệt gọi thẳng máy phụ: miễn mật khẩu cho bước/dừng của một phiên (mã phiên 122 bit là bí mật)
    # và cho yêu cầu OPTIONS dò đường. Mở phiên mới (/api/debug/start) và mọi API khác VẪN cần mật khẩu.
    exempt = bool(_CORS_ORIGINS) and (request.method == "OPTIONS" or _DIRECT_STEP_PATH.match(path) is not None)
    if RUNNER_TOKEN and path.startswith("/api/") and path != "/api/health" and not exempt:
        supplied = request.headers.get("x-runner-token", "")
        if not hmac.compare_digest(supplied.encode("utf-8"), RUNNER_TOKEN.encode("utf-8")):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        request.state.trusted = True  # đã xác thực: là web công khai của chính bạn
    return await call_next(request)


# Giới hạn số lần Chạy / Bắt đầu debug mỗi phút cho mỗi địa chỉ IP (0 = tắt).
RATE_LIMIT_PER_MINUTE = int(os.environ.get("CPPFLOW_RATE_LIMIT_PER_MIN", "30"))
_RATE_HITS: dict[str, deque[float]] = defaultdict(deque)
_RATE_LOCK = threading.Lock()


def _client_key(request: Request) -> str:
    # Sau proxy của nền tảng hosting, mục CUỐI của X-Forwarded-For là địa chỉ do proxy tin cậy
    # ghi lại (mục đầu có thể bị người dùng tự đặt giả).
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def _rate_limited(request: Request) -> bool:
    # Lời gọi đã xác thực từ web công khai: web đó đã tự giới hạn theo từng người dùng.
    if getattr(request.state, "trusted", False):
        return False
    if RATE_LIMIT_PER_MINUTE <= 0:
        return False
    now = time.monotonic()
    key = _client_key(request)
    with _RATE_LOCK:
        hits = _RATE_HITS[key]
        while hits and now - hits[0] > 60:
            hits.popleft()
        if len(hits) >= RATE_LIMIT_PER_MINUTE:
            return True
        hits.append(now)
        if len(_RATE_HITS) > 5000:  # tránh phình bộ nhớ: bỏ các IP đã im lặng
            for stale in [k for k, v in _RATE_HITS.items() if not v or now - v[-1] > 60]:
                _RATE_HITS.pop(stale, None)
        return False


RATE_LIMIT_MESSAGE = "Bạn thao tác quá nhanh. Hãy đợi một chút rồi thử lại."


# --- Chống quá tải: cổng vào cho các việc NẶNG (biên dịch / chạy / debug) -------------------------
# Máy free rất yếu. Nếu để mọi yêu cầu cùng chen vào, các luồng xử lý bị chiếm hết và CẢ WEB (kể cả
# trang chủ) đứng im. Ở đây ta chỉ cho tối đa HEAVY_CAP việc nặng "đang ở trong hệ thống"
# (đang chạy + đang xếp hàng); yêu cầu thừa bị từ chối NGAY với lời nhắn thân thiện, nên trang chủ,
# Diễn đàn và Google vẫn vào bình thường. Mỗi người (IP) cũng chỉ được MAX_HEAVY_PER_IP việc cùng lúc.
HEAVY_PATHS = {"/api/run", "/api/stress", "/api/diverge", "/api/crash", "/api/debug/start"}
MAX_QUEUE = int(os.environ.get("CPPFLOW_MAX_QUEUE", "6"))
HEAVY_CAP = max(1, sandbox.MAX_CONCURRENT_RUNS) + max(0, MAX_QUEUE)
MAX_HEAVY_PER_IP = int(os.environ.get("CPPFLOW_MAX_HEAVY_PER_IP", "2"))
MEM_NEED_RUN_MB = float(os.environ.get("CPPFLOW_MEM_NEED_RUN_MB", "230"))      # RAM trống tối thiểu để nhận thêm 1 lượt biên dịch/chạy
MEM_NEED_DEBUG_MB = float(os.environ.get("CPPFLOW_MEM_NEED_DEBUG_MB", "260"))  # ... để mở thêm 1 phiên debug
_HEAVY = {"inflight": 0, "rejected": 0}
_HEAVY_BY_IP: dict[str, int] = defaultdict(int)  # chỉ được đọc/ghi trong vòng lặp sự kiện (không cần khóa)


def _busy_response(path: str, message: str):
    headers = {"Retry-After": "10"}
    if path == "/api/debug/start":
        return JSONResponse({"detail": message}, status_code=503, headers=headers)
    if path == "/api/run":
        body = {"status": "error", "kind": "busy", "stdout": "", "stderr": message, "exitCode": None, "durationMs": 0}
    else:
        body = {"status": "error", "kind": "busy", "message": message}
    return JSONResponse(body, headers=headers)


APP_VERSION = "v70"  # hiện ở /api/health để biết máy nào đang chạy bản nào


_DEBUG_TRACE: "deque[str]" = deque(maxlen=10)  # vì sao các lần mở debug gần đây chạy ở máy nào (hiện ở /api/health)


def _trace(message: str) -> None:
    _DEBUG_TRACE.append(time.strftime("%H:%M:%S ") + message)


def _log_error(where: str, exc: BaseException) -> None:
    import traceback
    print(f"[cppflow] lỗi ở {where}: {type(exc).__name__}: {exc}\n{traceback.format_exc()}", flush=True)


def _local_busy() -> bool:
    """Máy chính đang bận? (có người khác đang chạy trước, hoặc sắp hết RAM) -> được phép nhờ runner phụ."""
    return _HEAVY["inflight"] > max(1, sandbox.MAX_CONCURRENT_RUNS) or not memguard.enough_for(MEM_NEED_RUN_MB)


remote.set_local_busy(_local_busy)


def _local_guard(path: str, need: float):
    """Trước khi chạy NGAY TRÊN máy này (không có runner): còn đủ RAM không? Không đủ thì báo bận thay vì liều."""
    if memguard.enough_for(need):
        return None
    _HEAVY["rejected"] += 1
    return _busy_response(path, "Máy chủ đang gần hết bộ nhớ vì nhiều người dùng cùng lúc. Bạn thử lại sau ít giây nhé.")


@app.middleware("http")
async def heavy_admission(request: Request, call_next):
    path = request.url.path
    if request.method != "POST" or path not in HEAVY_PATHS:
        return await call_next(request)
    trusted = bool(RUNNER_TOKEN) and hmac.compare_digest(
        request.headers.get("x-runner-token", "").encode("utf-8"), RUNNER_TOKEN.encode("utf-8"))
    ip = None if trusted else _client_key(request)  # web công khai của bạn gọi runner: đã giới hạn từng người ở phía web
    if ip is not None and MAX_HEAVY_PER_IP > 0 and _HEAVY_BY_IP[ip] >= MAX_HEAVY_PER_IP:
        _HEAVY["rejected"] += 1
        return _busy_response(path, "Bạn đang có yêu cầu chạy khác chưa xong. Hãy đợi nó xong rồi thử lại nhé.")
    need = MEM_NEED_DEBUG_MB if path == "/api/debug/start" else MEM_NEED_RUN_MB
    if path == "/api/debug/start" and ip is not None and DEBUG_PER_OWNER > 0 and len(_DEBUG_OWNER.get(ip, ())) >= DEBUG_PER_OWNER:
        need -= 150  # người này đang giữ 1 phiên cũ sẽ bị đóng khi mở phiên mới, nên được tính bù RAM
    remote_ok = remote.any_ok()  # có runner khác gánh bớt thì máy này không cần giữ chặt như khi chạy một mình
    if not remote_ok and not memguard.enough_for(need):  # sắp hết RAM: từ chối việc nặng MỚI để web không bị hệ điều hành "giết"
        _HEAVY["rejected"] += 1
        return _busy_response(path, "Máy chủ đang gần hết bộ nhớ vì nhiều người dùng cùng lúc. Bạn thử lại sau ít giây nhé.")
    if _HEAVY["inflight"] >= HEAVY_CAP + remote.extra_capacity():
        _HEAVY["rejected"] += 1
        return _busy_response(
            path, f"Web đang rất đông ({_HEAVY['inflight']} yêu cầu đang xử lý). Bạn thử lại sau ít giây nhé.")
    _HEAVY["inflight"] += 1
    if ip is not None:
        _HEAVY_BY_IP[ip] += 1
    try:
        return await call_next(request)
    finally:
        _HEAVY["inflight"] -= 1
        if ip is not None:
            _HEAVY_BY_IP[ip] -= 1
            if _HEAVY_BY_IP[ip] <= 0:
                _HEAVY_BY_IP.pop(ip, None)


class RunRequest(BaseModel):
    code: str = Field(min_length=1, max_length=100_000)
    input: str = Field(default="", max_length=20_000)
    mode: str = Field(default="normal", pattern="^(normal|graph|tree)$")


class DebugRequest(BaseModel):
    code: str = Field(min_length=1, max_length=100_000)
    input: str = Field(default="", max_length=20_000)


class StressRequest(BaseModel):
    mine: str = Field(max_length=100_000)
    brute: str = Field(max_length=100_000)
    gen: str = Field(max_length=100_000)
    tests: int = Field(default=200, ge=1, le=1000)
    start: int = Field(default=1, ge=1, le=1_000_000)


class DivergeRequest(BaseModel):
    mine: str = Field(max_length=100_000)
    brute: str = Field(max_length=100_000)
    input: str = Field(default="", max_length=20_000)


class ForumPostRequest(BaseModel):
    title: str = Field(max_length=500)
    description: str = Field(default="", max_length=5000)
    code: str = Field(max_length=60_000)
    input: str = Field(default="", max_length=20_000)
    author: str = Field(default="", max_length=200)


class ForumReportRequest(BaseModel):
    reason: str = Field(default="other", max_length=30)


class ForumResolveRequest(BaseModel):
    action: str = Field(max_length=20)


class ForumVoteRequest(BaseModel):
    value: int


class ForumCommentRequest(BaseModel):
    body: str = Field(max_length=5000)
    line: int | None = None
    author: str = Field(default="", max_length=200)


class CrashRequest(BaseModel):
    code: str = Field(max_length=100_000)
    input: str = Field(default="", max_length=20_000)


class StepRequest(BaseModel):
    into: bool = False


def _remote_session_call(session_id: str, action: str, payload: dict):
    """Chuyển bước debug / dừng debug tới runner nơi phiên này đang chạy."""
    real_id = remote.real_session_id(session_id)
    if real_id is None:
        raise HTTPException(status_code=404, detail="Phiên debug không tồn tại.")
    try:
        status, data = remote.post(
            f"/api/debug/{real_id}/{action}", payload, remote.STEP_TIMEOUT,
            runner=remote.session_runner(session_id),
        )
    except remote.RemoteUnavailable as exc:
        raise HTTPException(
            status_code=502,
            detail="Máy chạy Docker đã ngắt kết nối. Hãy bấm Bắt đầu debug để chạy lại.",
        ) from exc
    if status == 200:
        return remote.tag_session(data)
    detail = data.get("detail") if isinstance(data, dict) else None
    raise HTTPException(status_code=status, detail=str(detail or "Lỗi từ máy chạy Docker."))


def _public_base(request: Request) -> str:
    configured = os.environ.get("CPPFLOW_PUBLIC_URL", "").strip().rstrip("/")
    if configured:
        return configured
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
    base = f"{proto}://{host}"
    return base if re.fullmatch(r"https?://[A-Za-z0-9.\-:]+", base) else ""


@app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
def robots(request: Request):
    body = f"User-agent: *\nAllow: /\nDisallow: /api/\nSitemap: {_public_base(request)}/sitemap.xml\n"
    return Response(body, media_type="text/plain")


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap(request: Request):
    body = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f'  <url><loc>{_public_base(request)}/</loc><changefreq>weekly</changefreq><priority>1.0</priority></url>\n</urlset>\n')
    return Response(body, media_type="application/xml")


FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48"><rect width="48" height="48" rx="10" fill="#2563eb"/>'
           '<text x="24" y="33" font-family="Arial,sans-serif" font-size="28" font-weight="700" text-anchor="middle" fill="#fff">C</text></svg>')


@app.api_route("/favicon.svg", methods=["GET", "HEAD"], include_in_schema=False)
def favicon_svg():
    return Response(FAVICON, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


@app.api_route("/favicon.png", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
def favicon_png():
    return Response((STATIC / "favicon.png").read_bytes(), media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"})


def _asset_version() -> str:
    return str(int(max((STATIC / n).stat().st_mtime for n in ("app.css", "app.js", "compile-vi.js", "anim.js", "samples.js", "robot.js", "tests.js", "favicon.png", "sw.js", "manifest.webmanifest"))))


@app.api_route("/manifest.webmanifest", methods=["GET", "HEAD"], include_in_schema=False)
def web_manifest():
    return Response((STATIC / "manifest.webmanifest").read_bytes(), media_type="application/manifest+json",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.api_route("/sw.js", methods=["GET", "HEAD"], include_in_schema=False)
def service_worker():
    # Mỗi lần web cập nhật file, số phiên bản đổi -> trình duyệt tải service worker mới và dọn cache cũ.
    body = (STATIC / "sw.js").read_text(encoding="utf-8").replace("__VER__", _asset_version())
    return Response(body, media_type="text/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.api_route("/", methods=["GET", "HEAD"])
def index(request: Request):
    html = (STATIC / "index.html").read_text(encoding="utf-8").replace("__BASE_URL__", _public_base(request))
    token = os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip()
    meta = f'<meta name="google-site-verification" content="{token}" />' if re.fullmatch(r"[\w-]{10,100}", token) else ""
    html = html.replace("__VERIFICATION__", meta)
    # Gắn số phiên bản vào file CSS/JS: file đổi thì địa chỉ đổi, trình duyệt buộc phải tải bản mới.
    ver = str(int(max((STATIC / n).stat().st_mtime for n in ("app.css", "app.js", "compile-vi.js", "anim.js", "samples.js", "robot.js", "tests.js", "favicon.png"))))
    html = html.replace('/static/app.css"', f'/static/app.css?v={ver}"').replace('/static/app.js"', f'/static/app.js?v={ver}"').replace('/static/compile-vi.js"', f'/static/compile-vi.js?v={ver}"').replace('/static/anim.js"', f'/static/anim.js?v={ver}"').replace('/static/samples.js"', f'/static/samples.js?v={ver}"').replace('/static/robot.js"', f'/static/robot.js?v={ver}"').replace('/static/tests.js"', f'/static/tests.js?v={ver}"')
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


def _load() -> dict:
    return {"heavy": _HEAVY["inflight"], "cap": HEAVY_CAP, "rejected": _HEAVY["rejected"],
            "busy": _HEAVY["inflight"] >= HEAVY_CAP, "mem": memguard.snapshot().as_dict(),
            "debug": {"sessions": _debug_session_count(), "cap": sandbox.MAX_DEBUG_SESSIONS},
            "debugTrace": list(_DEBUG_TRACE),
            "ai": {"enabled": ai.enabled(), "mistral": (ai.MISTRAL_STATE[0] or "có key, chưa dùng tới") if ai.MISTRAL_KEY else "chưa có key", "lastError": ai.LAST_ERROR[0].replace(ai.ACCOUNT_ID or "\0", "***")[:200]}}


@app.get("/api/health")
def health():
    if remote.enabled() and remote.docker_available():
        return {
            "ok": True, "service": "cpp-flow", "version": APP_VERSION, "runner": "docker", "remote": True,
            "ready": True, "debugger": "gdb-docker", "load": _load(), "runners": remote.status(),
        }
    info = sandbox.describe()
    return {
        "ok": True,
        "service": "cpp-flow",
        "version": APP_VERSION,
        "runner": info["mode"],
        "remote": False,
        "remoteConfigured": remote.enabled(),
        "ready": info["ready"],
        "debugger": f"gdb-{info['mode']}",
        "load": _load(),
        "runners": remote.status(),
    }


# ---- Cache kết quả /api/run: cùng code + cùng input thì không chạy lại (giảm tải khi nhiều người thử cùng ví dụ) ----
RUN_CACHE_MAX = int(os.environ.get("CPPFLOW_RUN_CACHE", "300"))
_RUN_CACHE: "OrderedDict[str, dict]" = OrderedDict()
_RUN_CACHE_LOCK = threading.Lock()
_NONDETERMINISTIC = re.compile(r"\b(time|clock|chrono|random_device|gettimeofday|getpid|system_clock|steady_clock|rand_s|getenv)\b")


def _run_cache_key(code: str, stdin: str):
    if RUN_CACHE_MAX <= 0 or len(code) > 20000 or len(stdin) > 20000 or _NONDETERMINISTIC.search(code):
        return None
    return hashlib.sha256((code + "\x00" + stdin).encode("utf-8", "replace")).hexdigest()


def _run_cache_get(key):
    if key is None:
        return None
    with _RUN_CACHE_LOCK:
        hit = _RUN_CACHE.get(key)
        if hit is not None:
            _RUN_CACHE.move_to_end(key)
            return dict(hit)
    return None


def _run_cache_put(key, data):
    # Chỉ lưu kết quả "chắc chắn": biên dịch lỗi, chạy xong hoặc crash. Không lưu timeout/bận/lỗi hệ thống.
    if key is None or not isinstance(data, dict) or data.get("kind") not in ("ok", "runtime", "compile"):
        return
    with _RUN_CACHE_LOCK:
        _RUN_CACHE[key] = dict(data)
        _RUN_CACHE.move_to_end(key)
        while len(_RUN_CACHE) > RUN_CACHE_MAX:
            _RUN_CACHE.popitem(last=False)


@app.post("/api/run")
def run(request: RunRequest, http_request: Request):
    if _rate_limited(http_request):
        return {
            "status": "error", "kind": "rate_limit", "stdout": "",
            "stderr": RATE_LIMIT_MESSAGE, "exitCode": None, "durationMs": 0,
        }
    cache_key = _run_cache_key(request.code, request.input)
    cached = _run_cache_get(cache_key)
    if cached is not None:
        cached["resultCached"] = True
        return cached
    if remote.enabled() and remote.available():
        try:
            status, data = remote.post("/api/run", request.model_dump(), remote.RUN_TIMEOUT)
            # kind "environment" = Docker trên runner đang tắt: chuyển sang chạy trực tiếp.
            if status == 200 and isinstance(data, dict) and data.get("kind") not in ("environment", "busy"):
                data["via"] = "remote"
                _run_cache_put(cache_key, data)
                return data
        except remote.RemoteUnavailable:
            pass  # runner tắt hoặc lỗi: dự phòng bằng chạy trực tiếp ngay trên máy chủ này
    try:
        busy = _local_guard("/api/run", MEM_NEED_RUN_MB)
        if busy is not None:
            return busy
        result = run_cpp(request.code, request.input)
        _run_cache_put(cache_key, result)
        return result
    except DockerUnavailable as exc:
        return {
            "status": "error", "kind": "environment", "stdout": "",
            "stderr": str(exc), "exitCode": None, "durationMs": 0,
        }
    except RunnerError as exc:
        return {
            "status": "error", "kind": "runner", "stdout": "",
            "stderr": str(exc), "exitCode": None, "durationMs": 0,
        }


# ---- v64: Hỏi AI (Cloudflare Workers AI) ----
class AIRequest(BaseModel):
    mode: str = Field(pattern="^(hint|solution|debug|chat)$")
    client: str = Field(default="", max_length=64)
    problem: str = Field(min_length=10, max_length=6000)
    code: str = Field(min_length=1, max_length=20000)
    stdin: str = Field(default="", max_length=2000)
    output: str = Field(default="", max_length=2000)
    error: str = Field(default="", max_length=3000)
    debug: str = Field(default="", max_length=4000)
    question: str = Field(default="", max_length=400)


@app.get("/api/ai/status")
def ai_status(request: Request, client: str = ""):
    if not ai.enabled():
        return {"enabled": False}
    return {"enabled": True, "left": ai.left(client[:64], _client_key(request)), "max": ai.PER_CLIENT}


@app.post("/api/ai/ask")
def ai_ask(payload: AIRequest, request: Request):
    if not ai.enabled():
        return JSONResponse({"status": "error", "message": "Web chưa bật AI."}, status_code=503)
    ip = _client_key(request)
    client = payload.client or ip
    prompt = ai.build_prompt(payload.mode, payload.problem, payload.code, payload.stdin, payload.output,
                             payload.error, payload.debug, payload.question)
    try:
        answer, cached = ai.ask(client, ip, prompt)
    except ai.AIError as exc:
        return JSONResponse({"status": "error", "message": str(exc), "left": ai.left(client, ip)}, status_code=exc.status)
    return {"status": "ok", "answer": answer, "cached": cached, "left": ai.left(client, ip)}


# ---- v66: đề bài từ ảnh hoặc link ----
class AIImageRequest(BaseModel):
    client: str = Field(default="", max_length=64)
    images: list[Annotated[str, StringConstraints(max_length=1_400_000, pattern=r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/]+={0,2}$")]] = Field(min_length=1, max_length=3)


@app.middleware("http")
async def limit_image_body(request: Request, call_next):
    if request.url.path == "/api/ai/image" and request.method == "POST":
        size = request.headers.get("content-length", "")
        if not size.isdigit() or int(size) > 4_300_000:  # chặn trước khi đọc vào RAM (máy chỉ có 512MB)
            return JSONResponse({"status": "error", "message": "Ảnh quá lớn."}, status_code=413)
    return await call_next(request)


@app.post("/api/ai/image")
def ai_image(payload: AIImageRequest, request: Request):
    if not ai.enabled():
        return JSONResponse({"status": "error", "message": "Web chưa bật AI."}, status_code=503)
    ip = _client_key(request)
    client = payload.client or ip
    try:
        text, _ = ai.read_images(client, ip, payload.images)
    except ai.AIError as exc:
        return JSONResponse({"status": "error", "message": str(exc), "left": ai.left(client, ip)}, status_code=exc.status)
    return {"status": "ok", "text": text[:6000], "cut": len(text) > 6000, "left": ai.left(client, ip)}


class LinkRequest(BaseModel):
    url: str = Field(min_length=8, max_length=500)


_LINK_HITS: dict[str, list[float]] = {}
_LINK_SLOTS = threading.BoundedSemaphore(3)


@app.post("/api/problem/link")
def problem_link(payload: LinkRequest, request: Request):
    if not ai.enabled():
        return JSONResponse({"status": "error", "message": "Web chưa bật AI."}, status_code=503)
    now, ip = time.monotonic(), _client_key(request)
    if len(_LINK_HITS) > 2000:
        _LINK_HITS.clear()
    hits = [t for t in _LINK_HITS.get(ip, []) if now - t < 600]
    if len(hits) >= 60:  # cả lớp chung 1 IP nên để rộng
        return JSONResponse({"status": "error", "message": "Lấy đề từ link nhiều quá. Đợi vài phút nhé."}, status_code=429)
    _LINK_HITS[ip] = hits + [now]
    if not _LINK_SLOTS.acquire(timeout=10):
        return JSONResponse({"status": "error", "message": "Đang có nhiều bạn lấy đề. Bấm lại sau vài giây nhé."}, status_code=503)
    try:
        text, cut = linkfetch.fetch_problem(payload.url)
    except linkfetch.LinkError as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=422)
    finally:
        _LINK_SLOTS.release()
    return {"status": "ok", "text": text, "cut": cut}


# ---- Đếm lượt xem (ẩn danh) ----
@app.post("/api/hit")
def stats_hit(request: Request, peek: int = 0):
    if not peek:
        stats.record(_client_key(request), request.headers.get("user-agent", ""))
    return {"views": stats.total_views()}


@app.post("/api/ping")
def stats_ping(request: Request, payload: dict | None = None):
    payload = payload or {}
    n = stats.ping(str(payload.get("tab", "")), _client_key(request), request.headers.get("user-agent", ""),
                   str(payload.get("view", "run")))
    return {"online": n}


@app.get("/api/stats")
def stats_report(request: Request, days: int = 30):
    if not forum.is_admin(request.headers.get("x-admin-token", "")):
        return JSONResponse({"status": "error", "message": "Cần mã quản trị."}, status_code=403)
    try:
        data = stats.report(max(1, min(days, 90)))
        data["load"] = {"heavy": _HEAVY["inflight"], "cap": HEAVY_CAP + remote.extra_capacity(),
                        "rejected": _HEAVY.get("rejected", 0), "runners": remote.status()}
        return data
    except Exception as exc:
        print(f"[stats] lỗi báo cáo: {type(exc).__name__}: {exc}", flush=True)
        return JSONResponse({"status": "error", "message": "Không đọc được thống kê."}, status_code=503)


@app.get("/stats", include_in_schema=False)
def stats_page():
    return HTMLResponse((STATIC / "stats.html").read_text(encoding="utf-8"),
                        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@app.post("/api/stress")
def stress(request: StressRequest, http_request: Request):
    if _rate_limited(http_request):
        return {"status": "error", "kind": "rate_limit", "message": RATE_LIMIT_MESSAGE}
    if remote.enabled() and remote.available():
        try:
            status, data = remote.post("/api/stress", request.model_dump(), remote.RUN_TIMEOUT)
            if status == 200 and isinstance(data, dict) and data.get("kind") not in ("environment", "busy"):
                data["via"] = "remote"
                return data
        except remote.RemoteUnavailable:
            pass  # runner tắt: dự phòng chạy trực tiếp trên máy chủ này
    try:
        busy = _local_guard("/api/stress", MEM_NEED_RUN_MB)
        if busy is not None:
            return busy
        return run_stress(request.mine, request.brute, request.gen, request.tests, request.start)
    except DockerUnavailable as exc:
        return {"status": "error", "kind": "environment", "message": str(exc)}
    except RunnerError as exc:
        return {"status": "error", "kind": "runner", "message": str(exc)}


@app.post("/api/diverge")
def diverge(request: DivergeRequest, http_request: Request):
    if _rate_limited(http_request):
        return {"status": "error", "kind": "rate_limit", "message": RATE_LIMIT_MESSAGE}
    if remote.enabled() and remote.available():
        try:
            status, data = remote.post("/api/diverge", request.model_dump(), remote.RUN_TIMEOUT)
            if status == 200 and isinstance(data, dict) and data.get("kind") not in ("environment", "busy"):
                data["via"] = "remote"
                return data
        except remote.RemoteUnavailable:
            pass
    try:
        busy = _local_guard("/api/diverge", MEM_NEED_RUN_MB)
        if busy is not None:
            return busy
        return run_diverge(request.mine, request.brute, request.input)
    except DockerUnavailable as exc:
        return {"status": "error", "kind": "environment", "message": str(exc)}
    except RunnerError as exc:
        return {"status": "error", "kind": "runner", "message": str(exc)}


def _forum_call(request: Request, fn):
    """Gọi một hàm diễn đàn, đổi lỗi thành JSON dễ hiểu."""
    try:
        owner = forum.owner_hash(request.headers.get("x-forum-key", ""))
        admin = forum.is_admin(request.headers.get("x-admin-token", ""))
        return fn(owner, admin, _client_key(request))
    except forum.ForumError as exc:
        return JSONResponse({"status": "error", "message": exc.message}, status_code=exc.status)
    except ImportError:
        return JSONResponse({"status": "error", "message": "Máy chủ thiếu thư viện psycopg. Hãy thêm vào requirements.txt."}, status_code=503)
    except Exception as exc:  # lỗi database / mạng tới database
        print(f"[forum] lỗi: {type(exc).__name__}: {exc}", flush=True)
        return JSONResponse({"status": "error", "message": "Không kết nối được cơ sở dữ liệu diễn đàn. Hãy thử lại sau ít giây."}, status_code=503)


@app.get("/api/forum/status")
def forum_status():
    return {"enabled": True, "storage": forum.storage_kind(), "adminEnabled": bool(forum.ADMIN_TOKEN)}


@app.get("/api/forum/posts")
def forum_posts(request: Request, sort: str = "new", q: str = "", page: int = 1):
    return _forum_call(request, lambda owner, admin, who: forum.list_posts(owner, admin, sort, q, page))


@app.get("/api/forum/posts/{post_id}")
def forum_post(post_id: int, request: Request):
    return _forum_call(request, lambda owner, admin, who: forum.get_post(post_id, owner, admin))


@app.post("/api/forum/posts")
def forum_create(body: ForumPostRequest, request: Request):
    def work(owner, admin, who):
        post_id = forum.create_post(owner, who, body.title, body.description, body.code, body.input, body.author)
        return {"status": "ok", "id": post_id}
    return _forum_call(request, work)


@app.post("/api/forum/posts/{post_id}/vote")
def forum_vote(post_id: int, body: ForumVoteRequest, request: Request):
    return _forum_call(request, lambda owner, admin, who: forum.vote(owner, who, post_id, body.value))


@app.post("/api/forum/posts/{post_id}/comments")
def forum_comment(post_id: int, body: ForumCommentRequest, request: Request):
    return _forum_call(request, lambda owner, admin, who: forum.add_comment(owner, who, post_id, body.body, body.line, body.author))


@app.post("/api/forum/{kind}/{item_id}/report")
def forum_report(kind: str, item_id: int, request: Request, body: ForumReportRequest | None = None):
    if kind not in ("post", "comment"):
        raise HTTPException(status_code=404)
    reason = body.reason if body else "other"
    return _forum_call(request, lambda owner, admin, who: forum.report(kind, item_id, owner, who, reason))


def _forum_admin_only(request: Request, fn):
    def work(owner, admin, who):
        forum.admin_rate(who)
        if not admin:
            raise forum.ForumError("Mã quản trị không đúng hoặc chưa được cấu hình.", 403)
        return fn()
    return _forum_call(request, work)


@app.get("/api/forum/admin/check")
def forum_admin_check(request: Request):
    return _forum_admin_only(request, lambda: {"status": "ok"})


@app.get("/api/forum/admin/queue")
def forum_admin_queue(request: Request):
    return _forum_admin_only(request, forum.admin_queue)


@app.post("/api/forum/admin/{kind}/{item_id}/resolve")
def forum_admin_resolve(kind: str, item_id: int, body: ForumResolveRequest, request: Request):
    if kind not in ("post", "comment"):
        raise HTTPException(status_code=404)
    def run():
        forum.admin_resolve(kind, item_id, body.action)
        return {"status": "ok"}
    return _forum_admin_only(request, run)


@app.delete("/api/forum/{kind}/{item_id}")
def forum_delete(kind: str, item_id: int, request: Request):
    if kind not in ("post", "comment"):
        raise HTTPException(status_code=404)
    def work(owner, admin, who):
        forum.delete_item(kind, item_id, owner, admin)
        return {"status": "ok"}
    return _forum_call(request, work)


@app.post("/api/crash")
def crash(request: CrashRequest, http_request: Request):
    if _rate_limited(http_request):
        return {"status": "error", "kind": "rate_limit", "message": RATE_LIMIT_MESSAGE}
    if remote.enabled() and remote.available():
        try:
            status, data = remote.post("/api/crash", request.model_dump(), remote.RUN_TIMEOUT)
            if status == 200 and isinstance(data, dict) and data.get("kind") not in ("environment", "busy"):
                data["via"] = "remote"
                return data
        except remote.RemoteUnavailable:
            pass
    try:
        busy = _local_guard("/api/crash", MEM_NEED_RUN_MB)
        if busy is not None:
            return busy
        return run_crash(request.code, request.input)
    except DockerUnavailable as exc:
        return {"status": "error", "kind": "environment", "message": str(exc)}
    except RunnerError as exc:
        return {"status": "error", "kind": "runner", "message": str(exc)}


DEBUG_PER_OWNER = max(0, int(os.environ.get("CPPFLOW_DEBUG_PER_OWNER", "0")))  # 0 = không giới hạn; >0 = số phiên debug tối đa mỗi người
_DEBUG_OWNER: dict[str, list] = {}
_DEBUG_OWNER_LOCK = threading.Lock()


@app.post("/api/debug/start")
def debug_start(request: DebugRequest, http_request: Request):
    if _rate_limited(http_request):
        raise HTTPException(status_code=429, detail=RATE_LIMIT_MESSAGE)
    # Debug cần nhiều RAM hơn chạy thường: máy chính chưa đủ RAM cho 1 phiên debug nữa thì coi là "bận" để nhờ máy phụ.
    # Mỗi máy free chỉ có 0,1 CPU nên càng nhiều phiên trên 1 máy càng chậm: ưu tiên máy phụ ÍT phiên debug nhất,
    # máy chính chỉ nhận khi không còn máy phụ nào.
    if remote.enabled() and remote.DEBUG_ENABLED:
        if not remote.available(True, debug=True):
            _trace("không có máy phụ nào nhận được: " + json.dumps(remote.status(), ensure_ascii=False)[:300])
        else:
            try:
                status, data = remote.post(
                    "/api/debug/start", {"code": request.code, "input": request.input},
                    remote.START_TIMEOUT,
                )
                if status == 200 and isinstance(data, dict) and "sessionId" in data:
                    _trace(f"đã gửi sang máy phụ {data['sessionId'][:3]}")
                    return remote.tag_session(data)
                if status == 400 and isinstance(data, dict):  # ví dụ lỗi biên dịch: báo thẳng cho người dùng
                    raise HTTPException(status_code=400, detail=str(data.get("detail", "Lỗi debug.")))
                _trace(f"máy phụ trả HTTP {status}: {str(data)[:160]}")  # rồi dự phòng chạy trực tiếp
            except remote.RemoteUnavailable as exc:
                _trace(f"máy phụ không dùng được: {exc}")
    owner = None if getattr(http_request.state, "trusted", False) else _client_key(http_request)
    if owner is not None:  # mỗi người giữ tối đa DEBUG_PER_OWNER phiên: vượt quá thì đóng phiên CŨ NHẤT (giải phóng RAM)
        previous = None
        with _DEBUG_OWNER_LOCK:
            lst = _DEBUG_OWNER.get(owner, [])
            if DEBUG_PER_OWNER > 0 and len(lst) >= DEBUG_PER_OWNER:
                previous = lst.pop(0)
            _DEBUG_OWNER[owner] = lst
        if previous:
            try:
                debug_stop(previous)
            except Exception:
                pass
    try:
        busy = _local_guard("/api/debug/start", MEM_NEED_DEBUG_MB)
        if busy is not None:
            return busy
        snapshot = start_debug(request.code, request.input)
        _trace("chạy ngay trên máy chính")
        if owner is not None and isinstance(snapshot, dict) and snapshot.get("sessionId"):
            with _DEBUG_OWNER_LOCK:
                if len(_DEBUG_OWNER) > 5000:
                    _DEBUG_OWNER.clear()
                _DEBUG_OWNER.setdefault(owner, []).append(snapshot["sessionId"])
        return snapshot
    except DebugDockerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except DebuggerBusy as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "10"}) from exc
    except DebuggerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # lỗi bất ngờ: trả JSON rõ ràng thay vì "Internal Server Error" trơn, và ghi log để tra
        _log_error("debug/start", exc)
        raise HTTPException(status_code=500, detail=f"Máy chủ gặp lỗi khi mở debug ({type(exc).__name__}). Thử lại sau ít giây nhé.") from exc


@app.post("/api/debug/{session_id}/step")
def debug_step(session_id: str, request: StepRequest = StepRequest()):
    if remote.is_remote_session(session_id):
        return _remote_session_call(session_id, "step", {"into": request.into})
    try:
        return step_debug(session_id, into=request.into)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DebuggerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/debug/{session_id}/stop")
def debug_stop(session_id: str):
    with _DEBUG_OWNER_LOCK:  # phiên đã đóng thì bỏ khỏi danh sách của chủ phiên
        for key in list(_DEBUG_OWNER):
            if session_id in _DEBUG_OWNER[key]:
                _DEBUG_OWNER[key].remove(session_id)
            if not _DEBUG_OWNER[key]:
                _DEBUG_OWNER.pop(key, None)
    if remote.is_remote_session(session_id):
        try:
            return _remote_session_call(session_id, "stop", {})
        except HTTPException:
            return {"ok": True, "stopped": False}  # runner đã tắt: phiên coi như đã đóng
    return stop_debug(session_id)
