#!/usr/bin/env python3
"""Mô phỏng N người cùng bấm Debug rồi bước vài lần. Chạy trên máy BẠN (không cần cài gì thêm).

    python loaddebug.py https://c-flow-code.onrender.com 34
    python loaddebug.py https://c-flow-code.onrender.com 34 12     # 12 bước mỗi người

LƯU Ý: tất cả "người" đều đến từ 1 IP nên web sẽ chặn theo từng IP. Trước khi chạy, trên máy CHÍNH tạm đặt
CPPFLOW_MAX_HEAVY_PER_IP=100 và CPPFLOW_RATE_LIMIT_PER_MIN=0, test xong NHỚ XÓA 2 biến đó.
Chạy lúc vắng người: script làm web thật bận trong vài chục giây.
"""
import json, statistics, sys, threading, time, urllib.request, urllib.error

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
N = int(sys.argv[2]) if len(sys.argv) > 2 else 10
STEPS = int(sys.argv[3]) if len(sys.argv) > 3 else 8
RETRY = "--no-retry" not in sys.argv  # mặc định mô phỏng đúng trình duyệt (tự thử lại tối đa 8 lần)

CODE = r'''#include <iostream>
#include <vector>
using namespace std;
int main() {
    int n; cin >> n;
    vector<int> a(n);
    for (int i = 0; i < n; i++) a[i] = i * 2;
    int s = 0;
    for (int i = 0; i < n; i++) s += a[i];
    cout << s << endl;
    return 0;
}
'''
INPUT = "6\n"
results = []
lock = threading.Lock()


def call(path, body, timeout=90):
    req = urllib.request.Request(BASE + path, json.dumps(body).encode(), {"content-type": "application/json"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace")), time.time() - t
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            data = json.loads(raw)
        except Exception:
            data = {"detail": raw[:120]}
        return e.code, data, time.time() - t
    except Exception as e:
        return 0, {"detail": f"{type(e).__name__}: {e}"}, time.time() - t


def person(i, go):
    go.wait()
    r = {"i": i, "start": None, "steps": [], "where": "?", "error": ""}
    t_begin = time.time()
    for attempt in range(9 if RETRY else 1):  # giống trình duyệt: bận (503) thì chờ vài giây rồi thử lại
        status, data, dt = call("/api/debug/start", {"code": CODE, "input": INPUT})
        if status != 503 or attempt >= 8 or not RETRY:
            break
        time.sleep(min(10, 4 + attempt * 2))
    r["start"] = time.time() - t_begin
    r["tries"] = attempt + 1
    sid = data.get("sessionId") if isinstance(data, dict) else None
    if status != 200 or not sid:
        r["error"] = f"HTTP {status}: {str(data.get('detail') or data.get('message') or data)[:90]}"
    else:
        r["where"] = sid.split("_")[0] if sid[:1] == "r" and "_" in sid[:5] else "chính"
        for _ in range(STEPS):
            st, d, dt = call(f"/api/debug/{sid}/step", {"into": True})
            if st != 200:
                r["error"] = f"bước lỗi HTTP {st}: {str(d.get('detail') or d)[:80]}"
                break
            r["steps"].append(dt)
            if isinstance(d, dict) and d.get("finished"):
                break
        call(f"/api/debug/{sid}/stop", {}, timeout=20)
    with lock:
        results.append(r)


go = threading.Event()
threads = [threading.Thread(target=person, args=(i, go)) for i in range(N)]
for t in threads:
    t.start()
print(f"Đang cho {N} 'người' cùng bấm Debug vào {BASE} (mỗi người {STEPS} bước)...")
t0 = time.time()
go.set()
for t in threads:
    t.join()
total = time.time() - t0

ok = [r for r in results if not r["error"]]
bad = [r for r in results if r["error"]]
print(f"\nXong sau {total:.0f}s. Thành công: {len(ok)}/{N}   Lỗi/bận: {len(bad)}")
if ok:
    st = [r["start"] for r in ok]
    allsteps = [x for r in ok for x in r["steps"]]
    print(f"Số người phải thử lại ít nhất 1 lần: {sum(1 for r in ok if r.get('tries', 1) > 1)}")
    print(f"Mở debug (gồm cả thời gian chờ thử lại): trung bình {statistics.mean(st):.1f}s, chậm nhất {max(st):.1f}s")
    if allsteps:
        allsteps.sort()
        print(f"Mỗi bước: trung bình {statistics.mean(allsteps):.2f}s, 90% dưới {allsteps[int(len(allsteps) * 0.9) - 1]:.2f}s, chậm nhất {max(allsteps):.2f}s")
    where = {}
    for r in ok:
        where[r["where"]] = where.get(r["where"], 0) + 1
    print("Phiên chạy ở máy:", ", ".join(f"{k}: {v}" for k, v in sorted(where.items())))
if bad:
    kinds = {}
    for r in bad:
        kinds[r["error"]] = kinds.get(r["error"], 0) + 1
    print("Các lỗi:")
    for k, v in kinds.items():
        print(f"  {v} lần  {k}")
