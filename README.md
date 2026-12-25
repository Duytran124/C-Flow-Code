# C++ Flow — Local MVP

C++ Flow is a local website for entering C++ code, providing stdin, compiling/running it in a Docker container, and viewing stdout/stderr/compiler errors. The GDB debugger can stop at source lines, show the current frame's variables/call stack, and step through real C++ execution.

## Features in this MVP
- Browser-based C++ editor (textarea; Monaco can be added later)
- Standard input panel
- Run button and output/error display
- Three feature tabs prepared: Normal Code, Graph, Tree
- C++ execution delegated to a Docker container with resource limits and no network
- Local-only FastAPI backend
- Separate GDB debug image, source-level stepping, variables/call stack panel
- Debug speed choices: 50 ms, 500 ms, 2000 ms, plus pause and single-step controls

## Requirements
- Python 3.10+
- Docker Desktop installed and running (Linux containers)
- Internet for the first Docker image pull (`gcc:14`)

## Windows setup

1. Extract this folder.
2. Open PowerShell in the `cpp-flow` folder.
3. Create and activate a Python virtual environment:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If PowerShell blocks activation, use `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` and then run Uvicorn with `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000`.

4. Confirm Docker is running:

```powershell
docker version
```

5. Build the separate debugger image (one-time setup; it installs GDB inside Docker):

```powershell
docker build -f Dockerfile.debug -t cpp-flow-debug:local .
```

6. Start the website:

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

7. Open http://127.0.0.1:8000 in your browser.

On first setup, Docker may need to download `gcc:14` and install GDB into the separate `cpp-flow-debug:local` image. The normal “Chạy C++” feature continues to use the existing `gcc:14` runner; the debugger uses the separate image.

## Important safety notes
- For the local setup the backend binds only to `127.0.0.1`; do not expose it to your LAN or the public internet unless you deploy it deliberately as described above.
- C++ is compiled and executed inside a container with networking disabled, memory/CPU/PID limits, a read-only root filesystem, and a temporary filesystem for compilation.
- This is a development MVP, not a hardened multi-user service. Keep Docker Desktop and the host OS updated.
- Do not add mounts of your home folder, credentials, or project directories to the execution container.
- The debugger uses GDB source-level stepping. Optimized/complex STL values can be incomplete, and some programs with unusual runtime behavior may not be easy to inspect. The debugger container needs ptrace permission and uses a more permissive seccomp profile than the normal runner, so keep the app bound to localhost and use it only for code you trust.
- Automatic algorithm recognition and graph/tree drawing are not implemented yet.

## Execution modes

The backend chooses how to run C++ with the `CPPFLOW_EXEC_MODE` environment variable:

| Value | Behaviour |
|---|---|
| `auto` (default) | Use Docker when Docker is reachable, otherwise run `g++`/`gdb` directly |
| `docker` | Always use Docker (the local setup described above) |
| `direct` | Always run `g++`/`gdb` directly inside the machine/container running the web app (Linux only, needs `g++`, `gdb`, `prlimit`) |

`direct` mode is weaker isolation than Docker. It applies `prlimit` limits (CPU, memory, output size, process count), a wall-clock timeout, kills the whole process group, hands the program a clean environment (no server env vars), and caps concurrent runs/debug sessions. Other environment variables: `CPPFLOW_MAX_CONCURRENT_RUNS` (default 2), `CPPFLOW_MAX_DEBUG_SESSIONS` (default 3), `CPPFLOW_RATE_LIMIT_PER_MIN` (default 30 runs/debug-starts per IP, 0 disables). `CPPFLOW_PCH_DIR` points to a precompiled `<bits/stdc++.h>` (built in the `Dockerfile`) that makes code starting with `#include <bits/stdc++.h>` compile several times faster; it only helps when that include is the first one in the file. `CPPFLOW_PCH_RUN_DIR` is the same idea for the "Chạy C++" button (its compiler flags differ from the debugger's, so it needs its own build). In `direct` mode, successful compiles are cached by source hash (`CPPFLOW_COMPILE_CACHE_ENTRIES`, default 40, 0 disables; each entry is SHA-256 verified before reuse), so re-running the same code with different input skips g++. In Docker mode, `CPPFLOW_RUN_IMAGE` selects the image (`runner.ps1` builds and sets `cpp-flow-debug:local`, which contains both precompiled headers). `/api/run` also returns `runMs` (the program's own CPU time, user+sys, which stays accurate on a slow or CPU-throttled host), `wallMs` (wall time of the run step), `compileMs` and `cached`, next to `durationMs` (the total including compile). The page shows `runMs` as the run time. The UI has two views (Chạy / Debug) switched from the toolbar; the "Mẫu code" select loads the default, graph or tree example. The status pill in the page header shows which mode is active (Docker or direct) and refreshes every 15 seconds.

## Deploying publicly (e.g. Render, free web service)

1. Push this folder to a GitHub repository (without `.venv`).
2. On Render: New → Web Service → connect the repo → Language/Runtime **Docker** → Instance type **Free**. The root `Dockerfile` installs `g++`/`gdb` and starts the app in `direct` mode as a non-root user.
3. Keep exactly **one worker** (debug sessions live in process memory). Keep unrelated secrets out of this service's environment; the runner token below is hidden from user code on Linux (`PR_SET_DUMPABLE`).
4. Free instances sleep after a period without traffic and are small; compiling large headers such as `<bits/stdc++.h>` may be slow or run out of memory. GDB may be refused by some container runtimes (ptrace); the UI then shows a message and "Chạy C++" still works.

Anyone with the link can run C++ on that server. Treat it as a public demo, not a hardened judge system.

## Optional: use Docker on your own PC when it is on (hybrid)

The public site can hand code execution over to a **runner** on your PC (Docker) through an ngrok tunnel, and fall back to direct mode on the server when the runner is off.

**Public site (Render → Environment):**
- `CPPFLOW_REMOTE_RUNNER_URL` = `https://your-domain.ngrok-free.app` (no trailing slash)
- `CPPFLOW_REMOTE_RUNNER_TOKEN` = a long random string, e.g. `python -c "import secrets; print(secrets.token_urlsafe(32))"`
- optional `CPPFLOW_REMOTE_DEBUG=0` keeps the step debugger on the server and only moves "Chạy C++" to your PC.

**Your PC (Docker Desktop running):**
1. `.\runner.ps1` — starts the runner on port 8001 with Docker mode and asks for the same token.
2. In another terminal: `ngrok http 8001` (use a reserved/static ngrok domain so the URL does not change).

The runner rejects any `/api/*` call without the correct `X-Runner-Token`. The header pill on the site shows `Docker (máy chạy từ xa)` while the runner is reachable and `Chạy trực tiếp (máy Docker đang tắt)` otherwise. If the runner disappears mid debug session, the user sees a message and restarts the debug; new runs use the fallback automatically.

Security: your PC runs strangers' code in Docker (no network, memory/CPU/PID limits). The debugger container needs ptrace and a looser seccomp profile than the normal runner, so consider `CPPFLOW_REMOTE_DEBUG=0`. Use a strong token and stop the runner when you do not want to serve traffic.

## Project structure

```text
cpp-flow/
├── app/
│   ├── main.py
│   ├── runner.py
│   ├── debugger.py
│   ├── sandbox.py
│   └── remote.py
├── static/
│   ├── index.html
│   ├── app.css
│   └── app.js
├── Dockerfile          (public deploy, direct mode)
├── Dockerfile.debug    (local debugger image for Docker mode)
├── runner.ps1          (start the Docker runner on your PC)
├── requirements.txt
└── README.md
```

## Troubleshooting
- `Docker is not available`: launch Docker Desktop and wait until it says the engine is running.
- Image pull error: run `docker pull gcc:14` and retry.
- Debugger says image is missing: from the project folder, run `docker build -f Dockerfile.debug -t cpp-flow-debug:local .` and wait for it to finish.
- Debugger cannot start: confirm Docker Desktop is using Linux containers and rebuild the debug image if needed.
- `docker` permission/connection error: check Docker Desktop settings and current user permissions.
- Compile errors appear in the error panel.
- Infinite loops are stopped by a timeout.

## Debug (v8)

- Biến chỉ hiện khi đã tới dòng khai báo (dùng GDB Python); biến vừa tới dòng khai báo hiện "(chưa khởi tạo)".
- Ẩn biến do trình biên dịch tạo (`__for_range`, ...), rút gọn tên kiểu (`vector<int>` thay vì `std::vector<int, std::allocator<int> >`).
- vector lồng nhau (`vector<vector<int>>`) hiện dạng bảng; vector rỗng hiện `[]`.
- "Vào hàm" không chui vào ruột thư viện chuẩn; không dừng 2 lần ở dấu `}` kết thúc hàm.
- Lỗi runtime (segfault...) hiện thông báo ngay tại dòng gây lỗi.

### Debug (v9)

- Vòng lặp viết trên một dòng (`for (...) cin >> a[i];`) giờ dừng ở mỗi vòng lặp thay vì chạy hết một lần.
- Dòng chỉ khai báo không khởi tạo (`int n;`, `int a[N], cnt[N];`) không có mã máy nên GDB bỏ qua; web tạo "điểm dừng ảo" để vẫn hiện ra.
- Mảng rất lớn (`int a[1000005]`) đọc nhanh (trước đây mỗi bước mất ~14 giây) và mảng toàn cục lớn không còn bị mất khỏi danh sách biến.

## Chia sẻ code (v10)

Nút **Chia sẻ** nén code + input rồi đặt vào phần sau dấu `#` của link. Không lưu gì trên máy chủ nên link không hết hạn; người nhận mở link là thấy đúng code và input. Giới hạn ~12.000 ký tự URL.

## Tìm lỗi bằng random test (v11)

Chế độ **Tìm lỗi** nhận 3 chương trình: code của bạn, code đúng (vét cạn) và generator (đọc seed từ `argv[1]`, in ra một test). Web chạy seed 1, 2, 3, … và dừng ở test đầu tiên mà code của bạn sai / lỗi / quá giờ, kèm nút "Debug với input này".
API: `POST /api/stress` `{mine, brute, gen, tests}`. Giới hạn: tối đa 1000 test, chạy đủ số test: web chia thành nhiều đợt, mỗi đợt tối đa ~15 giây (`CPPFLOW_STRESS_BUDGET`), mỗi chương trình tối đa 2 giây. Ở chế độ Docker, cả đợt chạy trong một container; qua runner từ xa, web Render tự chuyển lời gọi sang máy của bạn.

## Soi chỗ lệch v15
Trong chế độ "Tìm lỗi", panel **Soi chỗ lệch** chạy từng dòng cả 2 code (GDB, `app/diverge.py`, `POST /api/diverge`) với một input nhỏ,
ghi lịch sử giá trị mọi biến rồi báo biến trùng tên nào bắt đầu khác nhau sớm nhất và ở dòng nào.
Giới hạn: ~6000 bước, 12 giây theo dõi mỗi code, input ≤ 20.000 ký tự.

## Giải thích crash v16
Ở chế độ Chạy, sau khi chạy xong có nút **Giải thích vì sao lỗi** (hoặc **Kiểm tra lỗi ngầm** nếu chạy thành công).
`app/crash.py` + `POST /api/crash` biên dịch lại với `-D_GLIBCXX_ASSERTIONS -fsanitize=bounds,null,integer-divide-by-zero,return`,
chạy dưới GDB, tìm dòng gây lỗi của code người dùng rồi phân loại: vượt biên mảng/vector/string, con trỏ null, chia 0, tràn stack,
cấp phát quá lớn, thiếu return, ngoại lệ không bắt, lỗi heap. Giao diện vẽ hình SVG minh họa.
Có thêm bộ PCH `/opt/pch-crash` (biến môi trường `CPPFLOW_PCH_CRASH_DIR`) để biên dịch nhanh.
(v17) "Kiểm tra lỗi ngầm" giờ cũng báo **tràn số nguyên có dấu** (`-fsanitize=signed-integer-overflow`, chỉ báo cáo rồi chạy tiếp):
GDB dừng ở lần tràn đầu tiên để lấy dòng và giá trị biến, rồi chạy tiếp.

## Phát lại như video v18
Ở chế độ Debug, mọi bước đều được ghi lại (tối đa 1500 bước). Thanh phát lại cho phép lùi/tiến, kéo thanh tua, phát tự động,
nút **Ghi cả chương trình** (chạy nhanh hết chương trình để ghi), **Chia sẻ link** (dữ liệu nén trong phần `#` của URL, không lưu gì trên máy chủ)
và **Tải file .html** (một file duy nhất chứa cả web + bản ghi, mở offline bằng trình duyệt). Người xem chỉ thấy chế độ phát lại,
có nút "Tự thử với code này" để nạp code vào web.

## Diễn đàn v20
Tab **Diễn đàn**: đăng code, like/unlike, bình luận và ghi chú theo từng dòng (`app/forum.py`, `/api/forum/*`).
- Lưu trữ: đặt biến môi trường `DATABASE_URL` (Postgres, ví dụ Neon) để dữ liệu lưu lâu dài. Không đặt thì dùng SQLite tạm (mất khi deploy lại).
- Không cần đăng nhập: trình duyệt có mã ẩn ngẫu nhiên; máy chủ chỉ lưu bản băm. Chủ bài tự xóa được bài/bình luận của mình.
- An toàn: nội dung luôn hiển thị dạng văn bản, tiêu đề/mô tả/tên/bình luận không được chứa link, có giới hạn tốc độ, bài bị 3 người báo cáo tự ẩn.
- Quản trị (tùy chọn): đặt `FORUM_ADMIN_TOKEN`, bấm nút "Quản trị" trong Diễn đàn và nhập mã để xóa mọi bài.

## Quản trị viên và báo cáo v21
- Báo cáo có lý do (spam, lừa đảo, code độc hại, không phù hợp, khác). Đủ 3 người báo cáo thì nội dung bị ẩn tạm và vào **Hàng đợi báo cáo**.
- Quản trị viên (biến `FORUM_ADMIN_TOKEN`) bấm "Quản trị" trong Diễn đàn, nhập mã, rồi xem hàng đợi: **Giữ lại** (hiện lại và không bị tự ẩn nữa) hoặc **Xóa**.
- Cột mới (`review`, `reason`) tự được thêm vào database cũ, không cần chạy lệnh.

## v22 – sửa nhỏ cho Google
- `/`, `/robots.txt`, `/sitemap.xml` nhận cả HEAD (trước đây HEAD bị 405).
- Thêm favicon `/favicon.svg` và `/favicon.ico` (trước đây 404).
- Thêm JSON-LD WebSite (name "C++ Flow") để Google hiện đúng tên site.
- Thêm favicon.png 192x192 (Google đọc PNG ổn định hơn SVG); /favicon.ico trả PNG.

## v24 – giao diện kiểu VS Code
- Thanh icon bên trái (Chạy/Debug/Tìm lỗi/Diễn đàn), tab main.cpp, thanh trạng thái màu xanh dưới cùng.
- Bảng màu xám trung tính, font hệ thống (Segoe UI / Consolas), bỏ gradient, bóng đổ, bo góc lớn; màu code theo Dark+.
- Không đổi chữ, tiêu đề, robots/sitemap, JSON-LD (giữ nguyên cho Google).
- v25: gắn ?v=<thời gian sửa file> vào app.css/app.js để trình duyệt luôn tải bản mới.

## v26 – chống quá tải
- Cổng vào cho việc nặng (/api/run, stress, diverge, crash, debug/start): tối đa `CPPFLOW_MAX_QUEUE`(6) + số lượt chạy đồng thời đang xử lý; thừa thì từ chối NGAY với lời nhắn thân thiện (trang chủ, Diễn đàn vẫn nhanh).
- Mỗi người (IP) tối đa `CPPFLOW_MAX_HEAVY_PER_IP`(2) việc nặng cùng lúc; mỗi người chỉ giữ 1 phiên debug (mở phiên mới thì đóng phiên cũ).
- Phiên debug bỏ trống quá `CPPFLOW_DEBUG_IDLE_SECONDS`(300) giây thì tự đóng để nhả RAM.
- `/api/health` có thêm mục `load`.

## v27 – tối ưu & chống hết RAM
- `app/memguard.py`: đọc giới hạn RAM (cgroup / biến CPPFLOW_MEM_LIMIT_MB / Render = 512 MB). Khi RAM trống thấp hơn `CPPFLOW_MEM_NEED_RUN_MB`(230) hoặc `CPPFLOW_MEM_NEED_DEBUG_MB`(260) thì từ chối việc nặng MỚI (tránh bị OOM-kill). Tắt bằng CPPFLOW_MEMGUARD=0.
- Máy <= 768 MB: tự chỉ chạy 1 việc nặng một lúc và tối đa 2 phiên debug.
- Nén gzip (JS 111 KB -> 31 KB, CSS 34 -> 7 KB) và cache 1 năm cho file tĩnh có `?v=`.
- `/api/health` có thêm `load.mem`.

## v28 – Debug nhanh hơn
- Liệt kê biến toàn cục bằng Python API của GDB (vài ms) thay cho `-symbol-info-variables` (~1,1 giây); vẫn dự phòng bằng lệnh cũ nếu lỗi.
- Debug dùng chung bộ nhớ đệm biên dịch: cùng code thì lần debug sau bỏ qua bước biên dịch.
- `unbuf.so` chỉ biên dịch MỘT lần cho cả tiến trình web.

## v29 – Nhiều máy chạy phụ (multi-runner)

Web chính có thể đẩy việc sang một hoặc nhiều máy phụ khi đang bận.

- Máy phụ = 1 Render free khác (cùng repo, Docker). Đặt `CPPFLOW_RUNNER_TOKEN=<chuỗi bí mật dài>` trên máy phụ.
- Web chính đặt `CPPFLOW_REMOTE_RUNNER_URL=https://may-phu.onrender.com` (nhiều máy: ngăn cách bằng dấu phẩy, có thể kèm runner Docker trên PC qua ngrok) và `CPPFLOW_REMOTE_RUNNER_TOKEN=<cùng chuỗi>`.
- Máy phụ kiểu `direct` chỉ dùng khi web chính bận; web chính chết/phụ chết đều không ảnh hưởng nhau.
- Phiên debug "dính" 1 máy (tiền tố `r0_`, `r1_`). Máy chết giữa chừng -> báo bấm Bắt đầu debug lại.
- Xem `/api/health` -> `runners` để biết máy phụ có `ok:true` không.

## v30 – Chịu tải + giải thích lỗi tiếng Việt

- Cache kết quả `/api/run` (cùng code + input thì trả ngay, `CPPFLOW_RUN_CACHE`=300 mục; bỏ qua code dùng time/random...).
- Giao diện tự thử lại tối đa 4 lần khi server báo bận.
- Giải thích lỗi biên dịch g++ bằng tiếng Việt (`static/compile-vi.js`, chạy trên trình duyệt).
- Gợi ý đặt `CPPFLOW_MAX_QUEUE=2` trên mọi máy.

## v31 – Vẽ cấu trúc dữ liệu khi debug

- Khung "Cấu trúc dữ liệu" tự hiện khi code có `stack/queue/priority_queue/deque/list/set/map/unordered_*` hoặc struct/class tự trỏ tới chính nó.
- Danh sách liên kết (đơn/đôi), cây nhị phân, đồ thị nhỏ (tối đa 40 nút) vẽ bằng SVG; con trỏ như `head`, `cur`, `p` hiện thành nhãn trên nút.
- Lấy dữ liệu bằng script Python trong GDB (`cppflow_structs`), chỉ chạy khi code có cấu trúc phù hợp nên không làm chậm chương trình thường.

## v32 – Đếm lượt xem

- Mỗi lần mở web gọi `POST /api/hit` (bỏ qua bot/UptimeRobot). Người xem được nhận diện ẩn danh bằng hash(ngày + IP + trình duyệt), không lưu IP.
- Trang quản trị `/stats` (nhập `FORUM_ADMIN_TOKEN`): hôm nay, 7 ngày, 30 ngày, tổng và biểu đồ theo ngày.
- Tổng lượt xem hiện ở thanh dưới cùng của web.
- Lưu cùng database với diễn đàn: có `DATABASE_URL` (Neon) thì lưu lâu dài, không thì mất khi web khởi động lại.

## v33 – Vẽ đồ thị khi debug

- Nhận dạng: `vector<int> adj[N]`, `vector<pair<int,int>> adj[N]` (có trọng số), `vector<vector<int>>`, ma trận kề `int g[N][N]` (tên như adj/mat/graph/g/a/cost/dist), danh sách cạnh `vector<pair<int,int>> edges`.
- Đọc thẳng bộ nhớ qua GDB nên mảng 100005 phần tử vẫn nhanh; chỉ vẽ tối đa 30 đỉnh / 90 cạnh.
- Tự nhận có hướng/vô hướng, hiện trọng số; đỉnh được tô màu khi mảng `vis/used...` khác 0; số `num/low/dist...` hiện dưới đỉnh; biến `u, v, cur...` hiện thành nhãn trên đỉnh.

## v34 – Debug nhanh với mảng nhiều vector

- Mảng gồm nhiều vector (`vector<int> adj[N]`, `vector<vector<int>>`) không còn liệt kê từng phần tử ở khung "Mảng & vector" (mỗi bước mất ~1 giây). Hình đồ thị ở khung "Cấu trúc dữ liệu" thay thế.
- Đo trên code tìm khớp/cầu với `edge[100005]`: 1,24 giây -> 0,09 giây mỗi bước.

## v35 – Cài web thành ứng dụng (PWA)

- `static/manifest.webmanifest` + biểu tượng trong `static/icons/` + service worker `static/sw.js` (phục vụ ở `/sw.js`, tự đổi phiên bản mỗi lần deploy).
- Nút "⬇ Cài ứng dụng" trên thanh trên cùng (Chrome/Edge trên máy tính và Android); iPhone/iPad hiện hướng dẫn "Thêm vào Màn hình chính".
- Mở lại khi mất mạng thì hiện giao diện đã lưu; chạy/debug code vẫn cần internet.

## v36 – Người đang online + thống kê trong khung Quản trị

- Mỗi tab gửi `POST /api/ping` mỗi 30 giây; quá 75 giây không thấy thì coi là đã thoát. Thanh dưới cùng hiện "● N online".
- Diễn đàn → Quản trị → tab "Thống kê & đang online": số người online (mã, IP che bớt, thiết bị, đang ở chế độ nào, đã ở bao lâu), lượt xem hôm nay/7 ngày/30 ngày/tổng, biểu đồ 14 ngày, số lệnh đang chạy và trạng thái máy phụ. Tự làm mới 10 giây.
- Danh sách online nằm trong RAM nên reset khi web khởi động lại.

## v37 — Nút Lùi bước + Animation cho Debug
- Nút **← Lùi bước** (quay lại trạng thái bước trước, dùng lịch sử đã ghi).
- Khung **Sân khấu**: biến là các ô vuông, mảng là hàng ô; giá trị "bay" giữa các ô khi dòng code chạy
  (gán, swap, push_back, +1/-1...). Node mới của list/tree/stack/queue có hiệu ứng nảy ra.
- Checkbox **Animation** để bật/tắt; tự tắt chip bay khi auto-play rất nhanh hoặc khi máy bật "giảm chuyển động".
- File mới: static/anim.js. Sửa: app/main.py, static/index.html, static/app.js, static/app.css.

## v38 — Bỏ khung "Biến hiện tại" và "Mảng & vector"
- Hai khung ẩn đi (Sân khấu thay thế: tối đa 24 biến, 6 mảng, 24 ô/mảng). Dữ liệu vẫn lấy để vẽ Sân khấu/đồ thị.
- Sửa: static/index.html, static/app.css, static/anim.js, README.md

## v39
- Mỗi người giữ tối đa 2 phiên debug cùng lúc (`CPPFLOW_DEBUG_PER_OWNER`, mặc định 2); vượt quá thì đóng phiên cũ nhất.
- Bản ghi (link chia sẻ / tải .html) giờ mang theo cả đồ thị/cấu trúc dữ liệu; file .html tải về chứa luôn anim.js và hoạt động khi offline.
- Ô Input hiện ngay trong chế độ Debug (đồng bộ với ô Input của chế độ Chạy).

## v40
- Ô Input trong Debug tô màu theo cin: xanh = đã đọc, vàng = sắp đọc ở dòng đang dừng (tính từ các bước đã ghi nên tiến/lùi/tua đều đúng).
- Không còn giới hạn số phiên debug mỗi người (mặc định `CPPFLOW_DEBUG_PER_OWNER=0` = không giới hạn). Phiên bỏ không dùng 5 phút (`CPPFLOW_DEBUG_IDLE_SECONDS`) vẫn tự đóng để nhả RAM.

## v41
- Sửa lỗi "phiên debug thứ 3 báo lỗi dù có máy phụ": khi mở debug, máy chính tính "bận" theo ngưỡng RAM của DEBUG (260 MB) chứ không phải của chạy thường (230 MB), nên hết chỗ cho debug là tự nhờ máy phụ thay vì từ chối.

## v42
- Sửa "Máy chủ đang có quá nhiều phiên debug" dù còn máy phụ: mỗi máy nhỏ chỉ giữ tối đa 2 phiên debug (`CPPFLOW_MAX_DEBUG_SESSIONS`). Trước đây máy chính đầy 2 phiên không tính là "bận" nên không nhờ máy phụ, và lỗi "đầy phiên" bị trả mã 400 nên không được chuyển máy. Giờ máy chính tính cả số phiên khi quyết định nhờ máy phụ, và "đầy phiên" trả 503 (bận) để tự đổi máy.

## v43
- Chương trình debug chạy xong thì server nhả gdb ngay (các bước đã lưu ở trình duyệt nên vẫn tua/lùi được).
- Thời gian chờ phiên bỏ không mặc định 150 giây (trước là 300). Đổi bằng `CPPFLOW_DEBUG_IDLE_SECONDS`.

## v44
- Lỗi bất ngờ khi mở debug trả JSON rõ ràng (kèm tên lỗi) và ghi log, thay vì "Internal Server Error" trơn.
- Runner trả HTTP 500 khi mở debug thì web chính thử runner khác.

## v45
- `/api/health` hiện thêm số phiên debug của máy chính (`load.debug`) và của từng máy phụ (`runners[].debug` = "đang dùng/giới hạn", `freeMb`) để dễ biết máy nào đầy.

## v46
- `/api/health` hiện `version` của máy chính và của từng máy phụ (`runners[].version`) để biết máy nào chưa cập nhật.

## v47
- Mở phiên debug mới: ưu tiên máy phụ có ÍT phiên debug nhất (trải đều), máy chính chỉ nhận khi không còn máy phụ nào. Mỗi máy free chỉ có 0,1 CPU nên ít phiên trên 1 máy thì mỗi phiên chạy nhanh hơn.

## v48
- `/api/health` → `load.debugTrace`: 10 lần mở debug gần nhất chạy ở đâu và vì sao (để chẩn đoán khi không sang máy phụ).
- Sửa lỗi nhiều người bấm debug cùng lúc làm 1 máy vượt giới hạn số phiên (giờ giữ chỗ trước khi tạo phiên).

## v49
- Máy phụ chỉ bị coi là hỏng sau 3 lần lỗi liên tiếp (trước đây 1 lần chậm là bị loại ngay) và health chờ 10 giây thay vì 3. Khi có nhiều người cùng debug, máy phụ 0,1 CPU trả lời chậm nên hay bị "tắt nhầm", làm web chính tưởng không còn máy phụ nào.
- Thêm tools/loaddebug.py để mô phỏng N người cùng debug.

## v50
- Mở debug gặp "máy đang đông" (HTTP 503) thì trình duyệt tự thử lại tối đa 4 lần (chờ 4/6/8/10 giây) và báo "Đang xếp hàng", thay vì bắt bấm lại.
- tools/loaddebug.py mặc định mô phỏng đúng việc tự thử lại (thêm `--no-retry` để tắt).

## v51
- Mỗi bước debug nhẹ hơn: chỉ đọc tối đa 30 phần tử đầu của mỗi mảng/vector (Sân khấu chỉ vẽ 24 ô). Đo trên bài Dijkstra: 206 → 66 lệnh GDB mỗi bước, thời gian CPU mỗi bước giảm hơn một nửa (22 → 9 ms trên máy tui).

## v52
- Sửa lỗi `fork/vfork: Resource temporarily unavailable` khi nhiều phiên debug cùng chạy: giới hạn số tiến trình (nproc) của GDB và biên dịch là 128 nhưng hệ điều hành tính chung cho MỌI phiên cùng tài khoản. Nới thành 1024 (đổi bằng `CPPFLOW_GDB_NPROC`).
- Lỗi "hết chỗ tạo tiến trình" giờ báo "bận" (503) để trình duyệt tự thử lại / đổi máy, thay vì báo lỗi debug.

## v53
- Sửa lỗi máy phụ bị "khóa" tới 20 giây sau khi báo bận một lần: trước đó mỗi máy phụ trả "bận" (đang nhận đủ yêu cầu mở debug cùng lúc) thì web chính coi nó đầy tới lần health kế tiếp, nên các lần tự thử lại đều bị đẩy về máy chính. Giờ chỉ tạm nghỉ 3 giây (`BUSY_COOLDOWN`). Health máy phụ kiểm tra mỗi 10 giây (trước 20).

## v54
- Mở debug gặp "máy đang đông" thì trình duyệt tự thử lại tối đa 8 lần (chờ 4/6/8/10/10/10/10/10 giây, tổng khoảng 68 giây) thay vì 4 lần (khoảng 28 giây). `tools/loaddebug.py` cũng vậy.

## v55 — Bước debug đi thẳng tới máy phụ (tùy chọn, mặc định TẮT)
Mặc định mọi bước debug đi trình duyệt → máy chính → máy phụ. Bật tính năng này thì sau khi mở phiên, các bước/dừng đi thẳng trình duyệt → máy phụ (máy chính nhẹ hơn, bớt 1 chặng mạng).
- Máy CHÍNH: đặt `CPPFLOW_DIRECT_STEPS=1`.
- MỖI máy phụ: đặt `CPPFLOW_CORS_ORIGINS=https://c-flow-code.onrender.com` (địa chỉ web chính, không có dấu `/` cuối).
- Chỉ bước/dừng của một phiên (mã phiên uuid) được miễn mật khẩu runner; mở phiên mới và mọi API khác vẫn cần mật khẩu.
- Nếu trình duyệt không gọi thẳng được (CORS, mạng...), lần đầu thất bại sẽ tự quay về đường qua máy chính.

## v56 — Soạn code kiểu Code::Blocks
- Enter: giữ thụt đầu dòng; sau `{` thụt thêm 4 khoảng; Enter giữa `{|}` tách thành 3 dòng; sau `case x:` cũng thụt. Sau `for/if/while/else` thì KHÔNG thụt sẵn (hợp kiểu viết `{` xuống dòng riêng).
- Tự đóng `(` `[` `{` `"` `'`; gõ ký tự đóng thì nhảy qua; Backspace xóa cả cặp rỗng; `}` đầu dòng tự lùi 1 cấp; bôi đen rồi gõ `(` `{` `[` `"` sẽ bao quanh đoạn chọn.
- Dùng sự kiện beforeinput (chạy cả trên điện thoại), giữ được Ctrl+Z, bỏ qua khi đang dùng bộ gõ.

## v57
- Bỏ việc tự thụt sau `for/if/while/else` (làm lệch dấu `{` ở dòng kế tiếp).

## v58 — Mảng 2 chiều thành lưới ô (Debug)
- `int a[N][M]`, `bool visited[N][M]`, `char g[N][M]`, `vector<vector<T>>` (các hàng đều nhau), `array<array<T,M>,N>` được đọc thành lưới (tối đa 20×20 ô đầu, mỗi hàng 1 lệnh GDB) và vẽ ở Sân khấu, có số hàng/cột. Mảng lớn hơn 1000 trước đây hiện thành chuỗi `{0 <repeats…>}`.
- Ô **vàng**: dòng code sắp chạy chạm tới ô đó (đọc hoặc ghi), tính chỉ số kể cả `a[x+dx[k]][y]`. Ô **xanh**: đã được ghi/xử lý ở các bước trước (dòng `if/while/for` chỉ xét điều kiện thì chưa tính; `cin >>` chỉ nhập dữ liệu nên không tô xanh). Ô đổi giá trị thì nảy lên.
- Biến của `auto [x, y] = ...` (GDB in `@0x…: 1`) được nhận là biến số.
- `vector<vector<int>>` có hàng dài ngắn khác nhau (danh sách kề) vẫn vẽ bằng hình đồ thị như cũ.

## v59
- Debug tô vàng dòng **vừa chạy xong** (không phải dòng sắp chạy), nên khớp với giá trị biến đang hiện; ô lưới vàng cũng theo dòng vừa chạy. Bước đầu tiên (chưa chạy gì) vẫn tô dòng bắt đầu.
- Tốc độ Phát lại đổi thành Nhanh 50 ms / Vừa 500 ms / Chậm 2000 ms, giống ô Tốc độ của Tiếp tục.

## v60
- Ô INPUT tô theo dòng vừa chạy: vàng = token vừa được cin đọc, xanh = token đã đọc từ trước; không còn tô vàng trước khi tới dòng cin.

## v61 — Phím tắt trong trình soạn code
- Tab: thụt tới mốc 4 khoảng; bôi đen nhiều dòng rồi Tab: thụt cả các dòng. Shift+Tab: lùi (dòng hiện tại hoặc các dòng đang bôi đen).
- Ctrl+/ (Cmd+/): bật/tắt comment `//` cho dòng hiện tại hoặc các dòng đang bôi đen.
- Ctrl+D: nhân đôi dòng (hoặc các dòng đang bôi đen). Tất cả hoàn tác được bằng Ctrl+Z.

## v62 — Cây đệ quy, tự lưu code, thư viện bài mẫu, sửa lỗi Vào hàm trong đệ quy
- **Cây gọi hàm đệ quy** (Sân khấu): dựng từ call stack; nút vàng = đang chạy, xanh = đã trả về. Backend gắn `callArgs` (tham số) vào bước vừa vào hàm mới. Bấm **Vào hàm** / **Ghi cả chương trình** để cây hiện ra.
- **Sửa lỗi Vào hàm trong đệ quy**: trước đây `fib(n-1) + fib(n-2)` bị nhảy qua lời gọi thứ hai vì cơ chế "hàm đang hủy biến cục bộ" nhầm lời gọi mới (cùng tên, cùng độ sâu) với hàm đang kết thúc (`lingering` / `repeated_brace` trong `debugger.py`).
- **Tự lưu code + input** vào trình duyệt (localStorage `cf-code`, `cf-stdin`); mở link chia sẻ `#...` thì không khôi phục.
- **Bài mẫu**: nút "Bài mẫu" (28 bài, `static/samples.js`, mỗi bài đã biên dịch và chạy thử), tìm kiếm không dấu, link mở thẳng `?bai=<id>`.
- Chú thích lưới: "vàng: dòng code vừa chạm tới ô này".

## v63
- Bài mẫu: thêm Dijkstra, Kruskal, Kosaraju (mục Đồ thị), tổng 31 bài.

## v64 — Hỏi AI (Cloudflare Workers AI), phần 1: đề bài dạng chữ
Bật bằng 2 biến môi trường ở **máy chính**: `CPPFLOW_AI_ACCOUNT_ID`, `CPPFLOW_AI_TOKEN` (chưa đặt thì nút tự ẩn). Không đưa token vào code hay GitHub.
- Nút **Hỏi AI**: dán đề bài; ở chế độ Chạy có "Gợi ý chỗ sai" / "Xem lời giải", ở Debug có "Giải thích bước này" (gửi kèm dòng vừa chạy, biến, call stack).
- Giới hạn mỗi ngày (cấp lại 0h UTC = 7h sáng VN): `CPPFLOW_AI_DAILY_PER_USER` (15), `CPPFLOW_AI_DAILY_PER_IP` (300), `CPPFLOW_AI_DAILY_TOTAL` (400). Câu hỏi giống hệt lấy từ cache, không tốn lượt.
- Model: `CPPFLOW_AI_MODEL` (mặc định `@cf/google/gemma-4-26b-a4b-it`), dự phòng `CPPFLOW_AI_FALLBACK_MODEL`.
- Kiểm tra lỗi cài đặt: `/api/health` → `load.ai` (`enabled`, `lastError`).
- Chưa có: đề bằng ảnh / link (phần 2).

## v65 — Khung Hỏi AI hiện công thức dạng chữ thường
Công thức kiểu LaTeX (`$n \times m$`) được đổi thành `n × m`; AI cũng được dặn không dùng LaTeX. Code giữ nguyên.

## v66 — Hỏi AI phần 2: đề bài từ ảnh hoặc link
- Chọn tối đa 3 ảnh hoặc Ctrl+V: AI chép thành chữ (tốn 1 lượt), bạn sửa rồi mới hỏi.
- Dán link: máy chủ tải trang và lấy chữ (không tốn lượt AI). Trang cần đăng nhập, PDF hoặc chặn bot thì không đọc được.
- `app/linkfetch.py` chặn địa chỉ nội bộ (SSRF).

## v67 — Thêm Mistral
Đặt `CPPFLOW_MISTRAL_KEY` (máy chính): Cloudflare chạy trước, hết lượt hoặc lỗi thì chuyển sang Mistral. Thử riêng Mistral: đặt tạm `CPPFLOW_AI_FIRST=mistral`. Giới hạn mặc định tăng thành 50 câu/người, 2000 câu cả web. `/api/health` có `ai.mistral` ("ok" hoặc lỗi).

## v68 — Robot AI 3D
Robot bay lơ lửng (static/robot.js), bấm vào để hỏi theo đề bài, miệng mấp máy khi trả lời. Có nút ẩn. Dùng three.js r149 (MIT) để sẵn trong static/vendor.

## v69 — Robot nhỏ hơn, biết chơi
Thu nhỏ (88px, điện thoại 66px). Cười, nhảy, bay, nói chuyện, đọc to (nếu máy có giọng tiếng Việt). Các trò này không tốn lượt AI.

## v70 — Chấm test ví dụ
Nút "Chấm test": nhập tối đa 8 cặp input/output, chạy lần lượt qua /api/run, không tốn lượt AI. Test lưu trong trình duyệt. Sai thì có nút Debug với input đó và Hỏi AI.
