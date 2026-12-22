"""Source-level C++ debugger sessions backed by GDB/MI inside an isolated Docker container."""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from app import compile_cache, sandbox

DEBUG_IMAGE = "cpp-flow-debug:local"
MAX_SOURCE_BYTES = 100_000
MAX_INPUT_BYTES = 20_000
COMPILE_TIMEOUT_SECONDS = 30
COMMAND_TIMEOUT_SECONDS = 30
SESSION_TTL_SECONDS = int(os.environ.get("CPPFLOW_DEBUG_IDLE_SECONDS", "150"))  # phiên không hoạt động quá lâu sẽ bị đóng để nhả RAM
MAX_ARRAY_ITEMS = 30  # Sân khấu chỉ vẽ tối đa 24 ô mỗi mảng; đọc ít phần tử hơn thì mỗi bước nhẹ hơn nhiều
MAX_OUTPUT_BYTES = 20_000
USER_SOURCE_NAME = "main.cpp"

# Giới hạn tài nguyên cho tiến trình GDB (và chương trình được debug) ở chế độ chạy trực tiếp.
GDB_CPU_SECONDS = 300
GDB_MEM_MB = 1536
# RLIMIT_NPROC tính theo TỪNG TÀI KHOẢN hệ điều hành (mọi phiên debug + biên dịch cộng chung), không phải theo từng phiên.
# Đặt 128 thì chỉ vài phiên cùng lúc đã hết ("fork: Resource temporarily unavailable"), nên nới ra.
PROC_LIMIT = int(os.environ.get("CPPFLOW_GDB_NPROC", "1024"))
COMPILE_MEM_MB = 2048

# Thư viện nhỏ nạp vào chương trình khi debug để stdout không bị đệm (buffer),
# nhờ đó output hiện ra ngay sau từng bước thay vì chỉ hiện lúc chương trình kết thúc.
UNBUFFER_SOURCE = (
    "#include <stdio.h>\n"
    "__attribute__((constructor)) static void cpp_flow_unbuffer(void) {\n"
    "    setvbuf(stdout, NULL, _IONBF, 0);\n"
    "}\n"
)

# Script Python chạy bên trong GDB: cho biết mỗi biến cục bộ được khai báo ở dòng nào,
# để web biết biến nào "chưa được khai báo" tại dòng hiện tại (GDB vẫn liệt kê chúng
# kèm giá trị rác).
GDB_HELPER_SOURCE = """\
import gdb, json

def cppflow_dump(path):
    out = {"vars": []}
    try:
        block = gdb.selected_frame().block()
        while block is not None and not block.is_global and not block.is_static:
            for sym in block:
                if sym.is_variable or sym.is_argument:
                    out["vars"].append([sym.name, sym.line, bool(sym.is_argument)])
            if block.function is not None:
                break
            block = block.superblock
    except Exception as exc:
        out["error"] = str(exc)
    with open(path, "w") as handle:
        handle.write(json.dumps(out))


def cppflow_globals(path):
    names = []
    ok = False
    try:
        symtab = gdb.selected_frame().find_sal().symtab
        for blk in (symtab.global_block(), symtab.static_block()):
            for sym in blk:
                if sym.is_variable and sym.symtab is not None and sym.symtab.filename.replace("\\\\", "/").rsplit("/", 1)[-1] == "main.cpp":
                    names.append(sym.name.split("[")[0])
        ok = True
    except Exception:
        ok = False
    with open(path, "w") as handle:
        handle.write(json.dumps({"ok": ok, "names": names}))


def cppflow_line_entries(path):
    out = []
    try:
        frame = gdb.selected_frame()
        sal = frame.find_sal()
        addrs = sorted(set(int(e.pc) for e in sal.symtab.linetable().line(sal.line) or []))
        out = addrs
    except Exception:
        out = []
    with open(path, "w") as handle:
        handle.write(json.dumps(out))
"""

# Phần vẽ cấu trúc dữ liệu (danh sách liên kết, cây, stack/queue/map/set): chạy trong GDB.
GDB_HELPER_DS_SOURCE = r'''
import re

DS_MAX_NODES = 40
DS_MAX_ITEMS = 60
_CONT = re.compile(r"^std::(__cxx11::)?(stack|queue|priority_queue|deque|list|forward_list|set|multiset|map|multimap|unordered_map|unordered_set|unordered_multimap|unordered_multiset)<")


def _short(v, limit=40):
    try:
        s = str(v)
    except Exception:
        s = "?"
    s = " ".join(s.split())
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _container(val, tname):
    m = _CONT.match(tname)
    kind = m.group(2)
    viz = gdb.default_visualizer(val)
    items, truncated = [], False
    if viz is not None and hasattr(viz, "children"):
        kids = []
        for i, (_, child) in enumerate(viz.children()):
            if i >= DS_MAX_ITEMS * 2:
                truncated = True
                break
            kids.append(child)
        hint = viz.display_hint() if hasattr(viz, "display_hint") else None
        if hint == "map":
            for i in range(0, len(kids) - 1, 2):
                items.append([_short(kids[i]), _short(kids[i + 1])])
            if len(items) > DS_MAX_ITEMS:
                items, truncated = items[:DS_MAX_ITEMS], True
        else:
            items = [_short(c) for c in kids]
            if len(items) > DS_MAX_ITEMS:
                items, truncated = items[:DS_MAX_ITEMS], True
    return {"kind": "container", "container": kind, "items": items, "truncated": truncated}


def _self_fields(stype):
    name = stype.strip_typedefs().tag or stype.strip_typedefs().name
    out, plain = [], []
    for f in stype.strip_typedefs().fields():
        if f.is_base_class:
            continue
        ft = f.type.strip_typedefs()
        if ft.code == gdb.TYPE_CODE_PTR:
            tt = ft.target().strip_typedefs()
            if tt.code == gdb.TYPE_CODE_STRUCT and (tt.tag or tt.name) == name:
                out.append(f.name)
                continue
        plain.append(f)
    return out, plain


def _graph(ptr_val, label):
    """Duyệt các nút nối với nhau bằng con trỏ cùng kiểu (danh sách liên kết, cây, đồ thị nhỏ)."""
    stype = ptr_val.type.strip_typedefs().target()
    selfs, plain = _self_fields(stype)
    if not selfs:
        return None
    root = int(ptr_val)
    out = {"kind": "graph", "fields": selfs, "root": ("0x%x" % root) if root else None, "nodes": [], "truncated": False}
    if root == 0:
        return out
    seen, queue = set(), [ptr_val]
    while queue:
        p = queue.pop(0)
        a = int(p)
        if a == 0 or a in seen:
            continue
        if len(seen) >= DS_MAX_NODES:
            out["truncated"] = True
            break
        seen.add(a)
        try:
            obj = p.dereference()
        except gdb.MemoryError:
            out["nodes"].append({"id": "0x%x" % a, "label": ["(không đọc được)"], "edges": {}, "bad": True})
            continue
        lab = []
        for f in plain[:4]:
            try:
                lab.append([f.name, _short(obj[f.name], 18)])
            except Exception:
                pass
        edges = {}
        for sf in selfs:
            try:
                child = obj[sf]
                ca = int(child)
                edges[sf] = ("0x%x" % ca) if ca else None
                if ca and ca not in seen:
                    queue.append(child)
            except Exception:
                edges[sf] = None
        out["nodes"].append({"id": "0x%x" % a, "label": lab, "edges": edges})
    return out

# ---------------- Đồ thị: danh sách kề / ma trận kề / danh sách cạnh ----------------
import struct as _struct

NET_MAX_V = 30
NET_MAX_E = 90
_INT_FMT = {1: "b", 2: "h", 4: "i", 8: "q"}


def _is_intlike(t):
    t = t.strip_typedefs()
    return t.code in (gdb.TYPE_CODE_INT, gdb.TYPE_CODE_BOOL, gdb.TYPE_CODE_ENUM) and t.sizeof in _INT_FMT


def _mem(addr, size):
    return bytes(gdb.selected_inferior().read_memory(addr, size))


def _vec_kind(t):
    """Nhận dạng std::vector<int-like> hoặc std::vector<pair<int,int>>: trả về (loại, kích thước phần tử, fmt)."""
    t = t.strip_typedefs()
    name = str(t)
    if not name.startswith("std::vector<") or t.sizeof != 24:
        return None
    try:
        et = t.template_argument(0).strip_typedefs()
    except Exception:
        return None
    if _is_intlike(et) and et.code != gdb.TYPE_CODE_BOOL:
        return ("int", et.sizeof, _INT_FMT[et.sizeof])
    en = str(et)
    if en.startswith("std::pair<") and et.sizeof == 8:
        try:
            a, b = et.template_argument(0).strip_typedefs(), et.template_argument(1).strip_typedefs()
            if _is_intlike(a) and _is_intlike(b) and a.sizeof == 4 and b.sizeof == 4:
                return ("pair", 8, "ii")
        except Exception:
            pass
    return None


def _read_vec(raw, kind, limit=400):
    """raw = 24 byte (start, finish, cap). Trả về list phần tử (số hoặc (to,w)) hoặc None nếu bộ nhớ rác."""
    start, finish, cap = _struct.unpack("<QQQ", raw)
    if start == 0 and finish == 0:
        return []
    esize = kind[1]
    if start == 0 or finish < start or (finish - start) % esize or (finish - start) // esize > limit or cap < finish:
        return None
    if finish == start:
        return []
    data = _mem(start, finish - start)
    n = (finish - start) // esize
    if kind[0] == "pair":
        return [_struct.unpack_from("<ii", data, i * 8) for i in range(n)]
    return list(_struct.unpack("<" + kind[2] * n, data))


def _net_from_adj(rows, size, name, directed_hint=None):
    """rows: {đỉnh: [đích hoặc (đích,trọng số)]}"""
    edges, weighted = [], False
    for u, lst in rows.items():
        for e in lst:
            if isinstance(e, tuple):
                v, w = e
                weighted = True
            else:
                v, w = e, None
            if 0 <= v < size:
                edges.append((u, v, w))
    if not edges:
        return {"kind": "net", "name": name, "vertices": [], "edges": [], "n": size, "directed": False, "weighted": False, "truncated": False}
    return _finish_net(edges, size, name, weighted)


def _finish_net(edges, size, name, weighted):
    have = {}
    for u, v, w in edges:
        have.setdefault((u, v), []).append(w)
    directed = any(u != v and (v, u) not in have for (u, v) in have)
    out, seen = [], set()
    for u, v, w in edges:
        key = (u, v) if directed else (min(u, v), max(u, v))
        if key in seen and not weighted:
            continue
        seen.add(key)
        out.append((key[0], key[1], w))
    verts = sorted({x for e in out for x in e[:2]})
    truncated = False
    if len(verts) > NET_MAX_V:
        verts, truncated = verts[:NET_MAX_V], True
        vs = set(verts)
        out = [e for e in out if e[0] in vs and e[1] in vs]
    if len(out) > NET_MAX_E:
        out, truncated = out[:NET_MAX_E], True
    return {"kind": "net", "name": name, "vertices": verts, "edges": [list(e) for e in out], "n": size,
            "directed": directed, "weighted": weighted, "truncated": truncated}


def _array_ints(val, t):
    """Mảng/vector số nguyên 1 chiều -> list (tối đa 200000 phần tử)."""
    t = t.strip_typedefs()
    if t.code == gdb.TYPE_CODE_ARRAY:
        et = t.target().strip_typedefs()
        lo, hi = t.range()
        n = hi - lo + 1
        if _is_intlike(et) and 0 < n <= 200000:
            data = _mem(int(val.address), n * et.sizeof)
            return list(_struct.unpack("<" + str(n) + _INT_FMT[et.sizeof], data)) if et.code != gdb.TYPE_CODE_BOOL else [int(b != 0) for b in data[:n]]
    return None


def _net_candidate(name, val, t, nm_hint=None):
    t = t.strip_typedefs()
    # int g[N][N] (ma trận kề)
    if t.code == gdb.TYPE_CODE_ARRAY and t.target().strip_typedefs().code == gdb.TYPE_CODE_ARRAY:
        inner = t.target().strip_typedefs()
        et = inner.target().strip_typedefs()
        lo, hi = t.range()
        ilo, ihi = inner.range()
        r, c = hi - lo + 1, ihi - ilo + 1
        if r == c and 2 <= r <= 60 and _is_intlike(et) and re.search(r"adj|mat|graph|^g|^a$|edge|canh|^ke|cost|dist|^w|^d$|road|grid", name, re.I):
            data = _mem(int(val.address), r * c * et.sizeof)
            vals = _struct.unpack("<" + str(r * c) + _INT_FMT[et.sizeof], data)
            edges, weighted = [], False
            for i in range(r):
                for j in range(c):
                    x = vals[i * c + j]
                    if x != 0 and abs(x) < 10 ** 9:
                        edges.append((i, j, None if x == 1 else x))
                        weighted = weighted or x != 1
            if edges and len(edges) <= 400:
                return _finish_net(edges, r, name, weighted)
        return None
    # vector<int> adj[N] / vector<pair<int,int>> adj[N]
    if t.code == gdb.TYPE_CODE_ARRAY:
        et = t.target().strip_typedefs()
        kind = _vec_kind(et)
        lo, hi = t.range()
        n = hi - lo + 1
        if kind and 1 <= n <= 300000:
            raw = _mem(int(val.address), n * 24)
            rows = {}
            for u in range(n):
                r = raw[u * 24:(u + 1) * 24]
                if r == b"\0" * 24:
                    continue
                lst = _read_vec(r, kind)
                if lst is None:
                    return None
                if lst:
                    rows[u] = lst
                    if len(rows) > 5000:
                        return None
            return _net_from_adj(rows, n, name)
        return None
    # vector<vector<int>> adj  /  vector<pair<int,int>> edges
    tn = str(t)
    if tn.startswith("std::vector<"):
        try:
            et = t.template_argument(0).strip_typedefs()
        except Exception:
            return None
        ik = _vec_kind(et)
        if ik:
            impl = val["_M_impl"]
            start, finish = int(impl["_M_start"]), int(impl["_M_finish"])
            n = (finish - start) // 24 if start else 0
            if 0 < n <= 300000 and (finish - start) % 24 == 0:
                raw = _mem(start, n * 24)
                rows = {}
                for u in range(n):
                    r = raw[u * 24:(u + 1) * 24]
                    if r == b"\0" * 24:
                        continue
                    lst = _read_vec(r, ik)
                    if lst is None:
                        return None
                    if lst:
                        rows[u] = lst
                return _net_from_adj(rows, n, name)
            return None
        # danh sách cạnh: vector<pair<int,int>> tên giống edge/canh
        pk = _vec_kind(t)
        if pk and pk[0] == "pair" and re.search(r"edge|canh|road|link|graph|^e$|^g$", name, re.I):
            impl = val["_M_impl"]
            start, finish = int(impl["_M_start"]), int(impl["_M_finish"])
            n = (finish - start) // 8 if start else 0
            if 1 <= n <= 400:
                data = _mem(start, n * 8)
                pairs = [_struct.unpack_from("<ii", data, i * 8) for i in range(n)]
                size = max(max(a, b) for a, b in pairs) + 1
                if 0 <= min(min(a, b) for a, b in pairs) and size <= 100000:
                    return _finish_net([(a, b, None) for a, b in pairs], size, name, False)
    return None


def _net_annotations(net, vals, skip):
    """Mảng cùng kích thước với mảng kề (num, low, vis, dist...) -> nhãn gắn lên từng đỉnh."""
    ann, n = {}, net["n"]
    vs = net["vertices"]
    for name, val, t in vals:
        if name == skip or len(ann) >= 4:
            continue
        try:
            t2 = t.strip_typedefs()
            arr = None
            if t2.code == gdb.TYPE_CODE_ARRAY:
                lo, hi = t2.range()
                if hi - lo + 1 == n:
                    arr = _array_ints(val, t2)
            elif str(t2).startswith("std::vector<") and _vec_kind(t2) and _vec_kind(t2)[0] == "int":
                impl = val["_M_impl"]
                start, finish = int(impl["_M_start"]), int(impl["_M_finish"])
                es = _vec_kind(t2)[1]
                if start and (finish - start) // es == n:
                    arr = list(_struct.unpack("<" + str(n) + _vec_kind(t2)[2], _mem(start, n * es)))
            if arr is None:
                continue
            m = {str(v): arr[v] for v in vs if v < len(arr)}
            if any(x != 0 for x in m.values()):
                ann[name] = m
        except Exception:
            continue
    return ann


def cppflow_structs(path):
    res = {}
    try:
        frame = gdb.selected_frame()
        names = []
        block = frame.block()
        while block is not None and not block.is_global and not block.is_static:
            for sym in block:
                if sym.is_variable or sym.is_argument:
                    names.append(sym)
            if block.function is not None:
                break
            block = block.superblock
        try:
            symtab = frame.find_sal().symtab
            for blk in (symtab.global_block(), symtab.static_block()):
                for sym in blk:
                    if sym.is_variable and sym.symtab is not None and sym.symtab.filename.replace("\\", "/").rsplit("/", 1)[-1] == "main.cpp":
                        names.append(sym)
        except Exception:
            pass
        vals, ptrs = [], {}
        for sym in names:
            try:
                val = sym.value(frame)
                t = val.type.strip_typedefs()
            except Exception:
                continue
            vals.append((sym.name, val, t))
            if t.code == gdb.TYPE_CODE_PTR and t.target().strip_typedefs().code == gdb.TYPE_CODE_STRUCT:
                try:
                    ptrs.setdefault(t.target().strip_typedefs().tag or "", []).append((sym.name, int(val)))
                except Exception:
                    pass
        for name, val, t in vals:
            if name in res:
                continue
            try:
                net = _net_candidate(name, val, t)
                if net is not None:
                    if net["vertices"]:
                        net["ann"] = _net_annotations(net, vals, name)
                        res[name] = net
                    continue
            except Exception:
                pass
            try:
                tname = str(t)
                if _CONT.match(tname):
                    res[name] = _container(val, tname)
                elif t.code == gdb.TYPE_CODE_PTR and t.target().strip_typedefs().code == gdb.TYPE_CODE_STRUCT:
                    g = _graph(val, name)
                    if g:
                        tag = t.target().strip_typedefs().tag or ""
                        g["tags"] = {"0x%x" % a: [] for _, a in ptrs.get(tag, []) if a}
                        for pn, a in ptrs.get(tag, []):
                            if a:
                                g["tags"]["0x%x" % a].append(pn)
                        res[name] = g
                elif t.code == gdb.TYPE_CODE_STRUCT and not t.name == "" :
                    # lớp bọc: có thành viên là con trỏ tới nút tự trỏ (class LinkedList { Node* head; })
                    for f in t.fields():
                        if f.is_base_class:
                            continue
                        ft = f.type.strip_typedefs()
                        if ft.code == gdb.TYPE_CODE_PTR and ft.target().strip_typedefs().code == gdb.TYPE_CODE_STRUCT:
                            g = _graph(val[f.name], name)
                            if g:
                                g["owner"] = f.name
                                res[name] = g
                                break
            except Exception:
                continue
    except Exception as exc:
        res = {"__error__": str(exc)}
    with open(path, "w") as handle:
        handle.write(json.dumps(res))
'''

_DS_HINT = re.compile(
    r"\b(stack|queue|priority_queue|deque|list|forward_list|set|multiset|map|multimap|unordered_map|unordered_set|unordered_multimap|unordered_multiset)\s*<"
    r"|\bvector\s*<\s*(?:vector|pair)\b"                      # vector<vector<int>> g; vector<pair<int,int>> adj[N]
    r"|\bvector\s*<[^;()]*>\s+\w+\s*\["                        # vector<int> adj[N];
    r"|\b(?:int|long|long long|bool|char|short)\s+\w+\s*\[[^\]]+\]\s*\[[^\]]+\]"  # int g[N][N];
)


def _has_self_pointer_struct(code: str) -> bool:
    """Có struct/class nào chứa con trỏ trỏ tới chính nó (nút của danh sách liên kết/cây)?"""
    for m in re.finditer(r"\b(?:struct|class)\s+(\w+)[^;{]*\{", code):
        name = m.group(1)
        depth, i = 1, m.end()
        while i < len(code) and depth:
            depth += {"{": 1, "}": -1}.get(code[i], 0)
            i += 1
        if re.search(r"\b" + re.escape(name) + r"\s*\*", code[m.end():i]):
            return True
    return False


_NOISE_TEMPLATE_ARGS = ("allocator", "less", "char_traits", "hash", "equal_to")


def _is_single_line_loop(text: str) -> bool:
    """`for (...) cin >> a[i];` hay `while (...) x++;` : vòng lặp có thân nằm cùng dòng."""
    code = text.split("//", 1)[0].strip()
    match = re.match(r"(for|while)\s*\(", code)
    if not match:
        return False
    depth = 0
    for pos in range(match.end() - 1, len(code)):
        if code[pos] == "(":
            depth += 1
        elif code[pos] == ")":
            depth -= 1
            if depth == 0:
                rest = code[pos + 1:].strip()
                return bool(rest) and rest not in ("{", ";") and not rest.startswith("{")
    return False


_DECL_ONLY_RE = re.compile(
    r"^\s*(?:const\s+|static\s+|unsigned\s+|signed\s+|long\s+|short\s+|volatile\s+)*"
    r"[A-Za-z_][\w:]*(?:\s*<[^;=()]*>)?[\s*&]+"
    r"[A-Za-z_]\w*(?:\s*\[[^\]]*\])*"
    r"(?:\s*,\s*[*&]?\s*[A-Za-z_]\w*(?:\s*\[[^\]]*\])*)*\s*;\s*(?://.*)?$"
)


def _is_declaration_only(text: str) -> bool:
    """Dòng khai báo biến không có giá trị khởi tạo, vd `int a[N], cnt[N];`."""
    stripped = text.strip()
    if not stripped or "=" in stripped or "(" in stripped:
        return False
    if re.match(r"(return|using|typedef|goto|break|continue|else|delete|throw)\b", stripped):
        return False
    return bool(_DECL_ONLY_RE.match(stripped))


def _pretty_type(type_name: str) -> str:
    """Rút gọn tên kiểu dài dòng của GDB (std::vector<int, std::allocator<int> > -> vector<int>)."""
    if not type_name:
        return type_name
    text = type_name
    for noise in _NOISE_TEMPLATE_ARGS:
        marker = f", std::{noise}<"
        while True:
            start = text.find(marker)
            if start == -1:
                break
            depth = 0
            end = None
            for pos in range(start + len(marker) - 1, len(text)):
                if text[pos] == "<":
                    depth += 1
                elif text[pos] == ">":
                    depth -= 1
                    if depth == 0:
                        end = pos + 1
                        break
            if end is None:
                break
            text = text[:start] + text[end:]
    text = re.sub(r"\s+>", ">", text)
    text = text.replace("std::__cxx11::basic_string<char>", "string")
    text = text.replace("std::__cxx11::", "").replace("std::", "")
    text = re.sub(r"\bbasic_string<char>", "string", text)
    text = re.sub(r"\s+>", ">", text)
    return text


# ---- v58: mảng 2 chiều -> lưới ô (Sân khấu vẽ ô vuông, tô vàng/xanh theo dòng code) ----
GRID_MAX = 20  # đọc tối đa 20 hàng x 20 cột đầu; mỗi hàng chỉ tốn 1 lệnh GDB
_SCALAR_ELEM = r"(?:unsigned\s+|signed\s+)?(?:short|int|long|long long|char|bool|float|double|size_t|int\d+_t|uint\d+_t)"


def _grid_shape(var_type: str) -> dict[str, Any] | None:
    """Nhận ra int a[N][M], vector<vector<T>>, array<array<T,M>,N> với T là kiểu số/ký tự/bool."""
    pretty = _pretty_type(var_type or "").strip()
    m = re.fullmatch(rf"({_SCALAR_ELEM})\s*\[(\d+)\]\[(\d+)\]", pretty)
    if m:
        return {"kind": "carr", "char": "char" in m.group(1), "rows": int(m.group(2)), "cols": int(m.group(3))}
    m = re.fullmatch(rf"vector<vector<({_SCALAR_ELEM})>>", pretty)
    if m:
        return {"kind": "vec", "char": "char" in m.group(1), "rows": None, "cols": None}
    m = re.fullmatch(rf"array<array<({_SCALAR_ELEM}),\s*(\d+)>,\s*(\d+)>", pretty)
    if m:
        return {"kind": "std", "char": "char" in m.group(1), "rows": int(m.group(3)), "cols": int(m.group(2))}
    return None


def _char_text(ch: str) -> str:
    if ch == "\x00":
        return "\\0"
    if ch == "\n":
        return "\\n"
    if ch == "\t":
        return "\\t"
    return ch


def _unescape_gdb_char(body: str) -> str:
    m = re.fullmatch(r"\\([0-7]{1,3})", body)
    if m:
        return chr(int(m.group(1), 8) & 0xFF)
    if len(body) == 2 and body[0] == "\\":
        return {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v", "e": "\x1b"}.get(body[1], body[1])
    return body


def _parse_char_array(text: str) -> list[str] | None:
    """Hàng char: "#..#\\000\\000", '\\000' <repeats 995 times> -> ['#','.','.','#','\\0',...]."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n and len(out) < 400:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                if text[i] == "\\":
                    m = re.match(r"\\[0-7]{1,3}", text[i:])
                    if m:
                        out.append(_char_text(_unescape_gdb_char(m.group(0))))
                        i += len(m.group(0))
                    else:
                        out.append(_char_text(_unescape_gdb_char(text[i:i + 2])))
                        i += 2
                else:
                    out.append(text[i])
                    i += 1
            i += 1
        elif c == "'":
            m = re.match(r"'(\\[0-7]{1,3}|\\.|[^'\\])'(?: <repeats (\d+) times>)?", text[i:])
            if not m:
                return out or None
            out.extend([_char_text(_unescape_gdb_char(m.group(1)))] * min(int(m.group(2) or 1), 64))
            i += len(m.group(0))
        elif text.startswith("...", i):
            break
        else:
            i += 1
    return out


def _parse_scalar_row(text: str) -> list[str] | None:
    """Hàng số/bool: {0, 1, 2, 0 <repeats 1002 times>} (cả vector, std::array) -> ['0','1','2','0',...]."""
    t = (text or "").strip()
    m = re.match(r"std::vector of length \d+, capacity \d+ = (.*)$", t, re.S)
    if m:
        t = m.group(1)
    m = re.fullmatch(r"\{_M_elems = (\{.*\})\}", t, re.S)
    if m:
        t = m.group(1)
    if not (t.startswith("{") and t.endswith("}")):
        return None
    body = t[1:-1]
    if "{" in body or "}" in body or '"' in body:
        return None
    out: list[str] = []
    for token in body.split(", "):
        token = token.strip()
        if not token:
            continue
        if token.endswith("..."):
            break
        rep = re.fullmatch(r"(.*?) <repeats (\d+) times>", token)
        count = 1
        if rep:
            token, count = rep.group(1), min(int(rep.group(2)), 64)
        ch = re.fullmatch(r"-?\d+ ('(?:\\.|[^'\\])*')", token)  # vector<char>: 120 'x'
        if ch:
            token = _char_text(_unescape_gdb_char(ch.group(1)[1:-1]))
        out.extend([token] * count)
        if len(out) >= 400:
            break
    return out


class DebuggerBusy(RuntimeError):
    """Máy này đã đủ số phiên debug: không phải lỗi của code người dùng, nên báo "bận" (HTTP 503) để web chính đổi sang máy khác."""


_PENDING = [0]  # số phiên đang được tạo (chưa vào _SESSIONS)


def session_count() -> int:
    with _SESSIONS_LOCK:
        return len(_SESSIONS) + _PENDING[0]


def sessions_full() -> bool:
    return sandbox.resolve_mode(need_gdb=True) == "direct" and session_count() >= sandbox.MAX_DEBUG_SESSIONS


class DebuggerError(RuntimeError):
    pass


class DockerUnavailable(DebuggerError):
    pass


def _decode_mi_string(value: str) -> str:
    try:
        return json.loads('"' + value + '"')
    except Exception:
        return value.replace(r"\n", "\n").replace(r'\"', '"').replace(r"\\", "\\")


def _mi_fields(fragment: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for match in re.finditer(r'([A-Za-z_][A-Za-z0-9_-]*)="((?:\\.|[^"\\])*)"', fragment):
        fields[match.group(1)] = _decode_mi_string(match.group(2))
    return fields


def _mi_attr(fragment: str, key: str) -> str | None:
    """Read a quoted MI attribute without confusing escaped quotes/commas."""
    match = re.search(
        rf'(?:^|,){re.escape(key)}="((?:\\.|[^"\\])*)"', fragment
    )
    return _decode_mi_string(match.group(1)) if match else None


def _mi_top_level_records(text: str) -> list[str]:
    """Split comma-separated GDB/MI records, respecting nested braces and strings."""
    records: list[str] = []
    depth = 0
    start: int | None = None
    in_string = False
    escaped = False
    for pos, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            if depth == 0:
                start = pos + 1
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                records.append(text[start:pos])
                start = None
    return records


def _mi_bracket_content(text: str, key: str) -> str | None:
    """Extract key=[...] while respecting nested arrays and quoted strings."""
    match = re.search(rf'(?:^|,){re.escape(key)}=\[', text)
    if not match:
        return None
    start = match.end()
    depth = 1
    in_string = False
    escaped = False
    for pos in range(start, len(text)):
        char = text[pos]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return text[start:pos]
    return None


_UNBUF_LOCK = threading.Lock()
_UNBUF_SO: bytes | None = None   # nội dung unbuf.so đã biên dịch (giữ trong RAM của web, code người dùng không sửa được)
_UNBUF_FAILED = False


def _install_unbuf(work: Path) -> None:
    """Đưa unbuf.so vào thư mục phiên. Biên dịch lần đầu rồi giữ lại; lỗi thì bỏ qua (tùy chọn)."""
    global _UNBUF_SO, _UNBUF_FAILED
    with _UNBUF_LOCK:
        if _UNBUF_SO is None and not _UNBUF_FAILED:
            sandbox.run_limited(
                ["gcc", "-shared", "-fPIC", "-O0", "unbuf.c", "-o", "unbuf.so"],
                cwd=work, timeout=10, cpu=10, mem_mb=512,
                stdout_path=work / "unbuf.txt",
            )
            if (work / "unbuf.so").exists():
                _UNBUF_SO = (work / "unbuf.so").read_bytes()
            else:
                _UNBUF_FAILED = True
            return
        data = _UNBUF_SO
    if data:
        (work / "unbuf.so").write_bytes(data)


class DebugSession:
    def __init__(self, code: str, stdin: str):
        if len(code.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise DebuggerError("Mã nguồn vượt quá giới hạn 100 KB.")
        if len(stdin.encode("utf-8")) > MAX_INPUT_BYTES:
            raise DebuggerError("Input vượt quá giới hạn 20 KB.")
        self._mode = sandbox.resolve_mode(need_gdb=True)
        if self._mode is None:
            raise DockerUnavailable("Chế độ chạy trực tiếp cần Linux có g++, gdb và prlimit.")
        if self._mode == "docker" and shutil.which("docker") is None:
            raise DockerUnavailable("Không tìm thấy Docker CLI. Hãy mở Docker Desktop rồi thử lại.")

        self._want_ds = bool(_DS_HINT.search(code)) or _has_self_pointer_struct(code)
        self.id = str(uuid.uuid4())
        self.created_at = time.time()
        self.last_activity = self.created_at
        self._lock = threading.RLock()
        self._lines: queue.Queue[str] = queue.Queue()
        self._token = 0
        self._stop_event: str | None = None
        self._finished = False
        self._stopped = False
        self._stdout = ""
        self._stderr = ""
        self._last_error = ""
        self._last_good_snapshot: dict[str, Any] | None = None
        # Danh sách biến toàn cục không đổi giữa các bước; truy vấn GDB tốn ~0,8 giây
        # nên chỉ làm một lần cho mỗi phiên.
        self._global_symbol_cache: set[str] | None = None
        # Biến (độ sâu stack, hàm, tên) đã đi qua dòng khai báo -> đã có giá trị thật.
        self._confirmed: set[tuple[int, str, str]] = set()
        self._pending_uninit: set[tuple[int, str, str]] = set()
        self._last_pos: tuple[str, str] | None = None
        self._last_fn_end = False
        self._last_depth = 0
        self._snap_was_end = False
        self._prev_stack_len = 0  # v61: phát hiện bước vừa vào hàm mới để lấy tham số cho cây gọi hàm
        self._snap_depth = 0
        self._queued: list[dict[str, Any]] = []
        self._source_code = code
        self._temp_dir = tempfile.mkdtemp(prefix="cpp-flow-debug-")
        work = Path(self._temp_dir)
        # Trong Docker thư mục này được gắn vào /work; chạy trực tiếp thì dùng chính đường dẫn thật.
        self._wd = "/work" if self._mode == "docker" else self._temp_dir
        wd = self._wd
        (work / "main.cpp").write_text(code, encoding="utf-8")
        (work / "input.txt").write_text(stdin, encoding="utf-8")
        (work / "unbuf.c").write_text(UNBUFFER_SOURCE, encoding="utf-8")
        (work / "cppflow_helper.py").write_text(GDB_HELPER_SOURCE + GDB_HELPER_DS_SOURCE, encoding="utf-8")

        try:
            if self._mode == "direct":
                self._compile_direct(work)
                gdb_cmd = sandbox.limited(
                    ["gdb", "--quiet", "--nx", "--interpreter=mi2", f"{wd}/main"],
                    cpu=GDB_CPU_SECONDS, mem_mb=GDB_MEM_MB, fsize_mb=2, nproc=PROC_LIMIT,
                )
                self._proc = subprocess.Popen(
                    gdb_cmd, cwd=self._temp_dir, env=sandbox.clean_env(self._temp_dir),
                    start_new_session=True,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                    errors="replace", bufsize=1,
                )
            else:
                # Biên dịch code người dùng; sau đó biên dịch thư viện unbuf.so
                # (nếu thư viện lỗi thì bỏ qua, không làm hỏng phiên debug).
                compile_script = (
                    "g++ -std=c++20 -g3 -O0 -fno-omit-frame-pointer -Wall -Wextra "
                    "-I/opt/pch /work/main.cpp -o /work/main "
                    "&& { gcc -shared -fPIC -O0 /work/unbuf.c -o /work/unbuf.so "
                    "2>/dev/null || true; }"
                )
                compile_cmd = [
                    "docker", "run", "--rm", "--network", "none",
                    "--memory", "1g", "--memory-swap", "1g", "--cpus", "1",
                    "--pids-limit", "64", "--read-only",
                    "--security-opt", "no-new-privileges",
                    "--tmpfs", "/tmp:rw,exec,nosuid,size=96m",
                    "-v", f"{self._temp_dir}:/work:rw", "-w", "/work",
                    DEBUG_IMAGE, "bash", "-c", compile_script,
                ]
                compiled = subprocess.run(
                    compile_cmd, capture_output=True, text=True,
                    timeout=COMPILE_TIMEOUT_SECONDS, encoding="utf-8", errors="replace",
                )
                self._stderr = compiled.stderr[-20_000:]
                if compiled.returncode != 0:
                    detail = self._stderr or compiled.stdout[-20_000:] or "Biên dịch thất bại, hãy kiểm tra code C++."
                    lowered = detail.lower()
                    if "cannot connect to the docker daemon" in lowered or "is the docker daemon running" in lowered or "dockerdesktoplinuxengine" in lowered:
                        raise DockerUnavailable("Không kết nối được Docker Engine. Hãy mở Docker Desktop và đợi engine chạy xong.")
                    if "pull access denied" in lowered or "unable to find image" in lowered or "manifest unknown" in lowered:
                        raise DebuggerError("Chưa có image debugger. Mở PowerShell trong thư mục cpp-flow và chạy: docker build -f Dockerfile.debug -t cpp-flow-debug:local .")
                    raise DebuggerError(detail)

                run_cmd = [
                    "docker", "run", "--rm", "-i", "--network", "none",
                    "--memory", "1g", "--memory-swap", "1g", "--cpus", "1",
                    "--pids-limit", "64", "--read-only",
                    "--security-opt", "no-new-privileges",
                    "--security-opt", "seccomp=unconfined", "--cap-drop", "ALL",
                    "--cap-add", "SYS_PTRACE",
                    "--tmpfs", "/tmp:rw,exec,nosuid,size=96m",
                    "-v", f"{self._temp_dir}:/work:rw", "-w", "/work",
                    DEBUG_IMAGE, "gdb", "--quiet", "--nx", "--interpreter=mi2", "/work/main",
                ]
                self._proc = subprocess.Popen(
                    run_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1,
                )
            self._reader = threading.Thread(target=self._read_output, daemon=True)
            self._reader.start()
            self._mi_command("-gdb-set pagination off")
            self._mi_command("-gdb-set confirm off")
            self._mi_command("-enable-pretty-printing")
            if self._mode == "direct":
                # Trong container hạn chế, GDB không được phép tắt ASLR; tránh lời cảnh báo thừa.
                self._mi_command("-gdb-set disable-randomization off")
            # Mảng toàn cục lớn (vd int a[1000005]) vượt giới hạn 64KB mặc định của GDB
            # nên bị bỏ sót khỏi danh sách biến.
            try:
                self._mi_command("-gdb-set max-value-size unlimited")
            except DebuggerError:
                raise
            except Exception:
                pass
            # Khi "Vào hàm", không chui vào ruột thư viện chuẩn (vector, string, ...):
            # nếu không thì một dòng như `vector<int> v(3);` sẽ bị dừng nhiều lần.
            for skip_cmd in ("skip -rfu ^std::", "skip -rfu ^__gnu_cxx::", "skip -rfu ^__cxx11::"):
                try:
                    self._mi_command(f'-interpreter-exec console "{skip_cmd}"')
                except DebuggerError:
                    raise
                except Exception:
                    pass
            try:
                self._mi_command(f'-interpreter-exec console "source {wd}/cppflow_helper.py"')
            except DebuggerError:
                raise
            except Exception:
                pass
            if (work / "unbuf.so").exists():
                self._mi_command(f"-gdb-set environment LD_PRELOAD {wd}/unbuf.so")
            breakpoint_result, _ = self._mi_command("-break-insert main")

            if "^error" in breakpoint_result or "^done" not in breakpoint_result:
                raise DebuggerError(
                    "GDB không đặt được breakpoint tại main: " + breakpoint_result[-1000:]
                )
            # Output của chương trình được ghi vào file để đọc lại sau mỗi bước.
            # (Nếu để chung stdout với GDB thì output lẫn vào luồng MI và bị mất.)
            result, stop = self._mi_command(
                '-interpreter-exec console '
                f'"run < {wd}/input.txt > {wd}/output.txt 2>&1"',
                wait_stop=True
            )

            if "^error" in result:
                hint = ""
                if "ptrace" in result.lower() or "operation not permitted" in result.lower():
                    hint = (" (Máy chủ này không cho phép debug bằng GDB. "
                            "Bạn vẫn có thể dùng nút Chạy C++.)")
                if "resource temporarily unavailable" in result.lower():
                    # Máy hết chỗ tạo tiến trình: lỗi tạm của MÁY, không phải của code người dùng -> báo "bận" để thử lại/đổi máy.
                    raise DebuggerBusy("Máy chủ đang quá tải, hãy thử lại sau ít giây.")
                raise DebuggerError(
                    "GDB không thể bắt đầu chương trình: " + result[-1000:] + hint
                )

            # Lưu sự kiện dừng để initial_snapshot() đọc được dòng và frame.
            self._stop_event = stop
            self._stopped = stop is not None

            self._update_status()
        except subprocess.TimeoutExpired as exc:
            self.close()
            raise DebuggerError("Biên dịch quá thời gian cho phép (30 giây).") from exc
        except FileNotFoundError as exc:
            self.close()
            raise DockerUnavailable("Không chạy được Docker. Hãy kiểm tra Docker Desktop.") from exc
        except Exception:
            self.close()
            raise

    def _compile_direct(self, work: Path) -> None:
        """Biên dịch trực tiếp (không Docker) với giới hạn tài nguyên.

        Cùng một code thì lần debug sau dùng lại file đã biên dịch (bộ nhớ đệm), và thư viện unbuf.so
        chỉ biên dịch MỘT lần cho cả tiến trình web: nhờ vậy "Bắt đầu debug" nhanh hơn nhiều.
        """
        flags = ["-std=c++20", "-g3", "-O0", "-fno-omit-frame-pointer", "-Wall", "-Wextra",
                 *sandbox.pch_include_args()]
        key = compile_cache.make_key(self._source_code.encode("utf-8"), ["debug", *flags])
        try:
            with sandbox.run_slot():
                cached = compile_cache.get(key)
                if cached is not None:
                    binary, output = cached
                    (work / "main").write_bytes(binary)
                    os.chmod(work / "main", 0o755)
                    self._stderr = output
                else:
                    status, timed_out = sandbox.run_limited(
                        ["g++", *flags, "main.cpp", "-o", "main"],
                        cwd=work, timeout=COMPILE_TIMEOUT_SECONDS,
                        cpu=COMPILE_TIMEOUT_SECONDS, mem_mb=COMPILE_MEM_MB,
                        stdout_path=work / "compile.txt", nproc=PROC_LIMIT,
                    )
                    output = sandbox.read_text(work / "compile.txt", 20_000)
                    if timed_out:
                        raise DebuggerError("Biên dịch quá thời gian cho phép (30 giây).")
                    self._stderr = output
                    if status != 0:
                        raise DebuggerError(output.strip() or "Biên dịch thất bại, hãy kiểm tra code C++.")
                    try:
                        compile_cache.put(key, (work / "main").read_bytes(), output)
                    except OSError:
                        pass
                _install_unbuf(work)
        except sandbox.Busy as exc:
            raise DebuggerError(str(exc)) from exc

    def _read_output(self) -> None:
        assert self._proc.stdout is not None
        for raw in self._proc.stdout:
            line = raw.rstrip("\r\n")
            if line.startswith("@\""):
                try:
                    self._stdout += json.loads(line[1:])
                except Exception:
                    self._stdout += line[2:]
            self._lines.put(line)
        self._lines.put("__GDB_EOF__")

    def _mi_command(self, command: str, wait_stop: bool = False) -> tuple[str, str | None]:
        if self._proc.poll() is not None:
            raise DebuggerError("Tiến trình GDB đã dừng bất ngờ.")
        self._token += 1
        token = self._token
        assert self._proc.stdin is not None
        self._proc.stdin.write(f"{token}{command}\n")
        self._proc.stdin.flush()
        result = ""
        deadline = time.monotonic() + COMMAND_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            try:
                line = self._lines.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                break
            if line == "__GDB_EOF__":
                raise DebuggerError("GDB đã kết thúc trước khi trả kết quả.")
            if line.startswith("*stopped,"):
                self._stop_event = line
                self._stopped = True
            if re.match(rf"^{token}\^", line):
                result = line
                break
        if not result:
            raise DebuggerError("GDB phản hồi quá chậm. Hãy dừng phiên debug và thử lại.")
        if wait_stop and "^running" in result:
            stop = self._wait_for_stop()
            return result, stop
        if wait_stop and self._stop_event:
            stop, self._stop_event = self._stop_event, None
            return result, stop
        return result, None

    def _wait_for_stop(self) -> str:
        deadline = time.monotonic() + COMMAND_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if self._stop_event:
                stop, self._stop_event = self._stop_event, None
                self._stopped = True
                return stop
            try:
                line = self._lines.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                break
            if line == "__GDB_EOF__":
                raise DebuggerError("GDB đã kết thúc trước khi chương trình dừng.")
            if line.startswith("*stopped,"):
                self._stopped = True
                return line
        # Interrupt a source step that appears to be stuck inside a long-running call.
        try:
            self._token += 1
            token = self._token
            assert self._proc.stdin is not None
            self._proc.stdin.write(f"{token}-exec-interrupt --all\n")
            self._proc.stdin.flush()
            interrupt_deadline = time.monotonic() + 2
            while time.monotonic() < interrupt_deadline:
                line = self._lines.get(timeout=0.2)
                if line.startswith("*stopped,"):
                    self._stopped = True
                    self._stop_event = line
                    return line
        except Exception:
            pass
        raise DebuggerError("Bước thực thi mất quá nhiều thời gian. Hãy thử Tiến bước hoặc Dừng.")

    def _update_status(self) -> None:
        if self._stop_event and ('reason="exited-normally"' in self._stop_event or 'reason="exited"' in self._stop_event):
            self._finished = True
        if self._stop_event and 'reason="exited-signalled"' in self._stop_event:
            self._finished = True
            self._last_error = "Chương trình kết thúc do tín hiệu: " + self._stop_event

    def _read_program_output(self) -> str:
        """Đọc output (stdout + stderr) mà chương trình đã ghi ra cho tới hiện tại."""
        try:
            with open(Path(self._temp_dir) / "output.txt", "rb") as handle:
                data = handle.read(MAX_OUTPUT_BYTES + 1)
        except OSError:
            return self._stdout
        text = data[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")
        if len(data) > MAX_OUTPUT_BYTES:
            text += "\n...[output bị cắt bớt]"
        return text

    @staticmethod
    def _frame_fields(event: str) -> dict[str, str]:
        """Đọc func/file/fullname/line của frame trong dòng *stopped.

        Không dùng regex `frame=\\{[^}]*\\}` vì `args=[{name=...}]` chứa dấu `}`
        làm frame bị cắt cụt (mất file/line) với hàm có tham số.
        """
        start = event.find("frame={")
        if start == -1:
            return {}
        text = event[start + len("frame={"):]
        fields: dict[str, str] = {}
        for key in ("func", "file", "fullname", "line", "addr"):
            value = _mi_attr(text, key)
            if value is not None:
                fields[key] = value
        return fields

    @staticmethod
    def _is_exit_event(event: str | None) -> bool:
        return bool(event) and 'reason="exited' in event

    def _is_user_frame(self, event: str) -> bool:
        fields = self._frame_fields(event)
        name = (fields.get("fullname") or fields.get("file") or "").replace("\\", "/")
        if name.rsplit("/", 1)[-1] != USER_SOURCE_NAME:
            return False
        # Hàm khởi tạo/hủy do trình biên dịch tự sinh nằm ở dòng `struct X {...};`:
        # không phải code người dùng viết nên bỏ qua.
        line = fields.get("line", "")
        if line.isdigit():
            lines = self._source_code.splitlines()
            idx = int(line) - 1
            if 0 <= idx < len(lines) and re.match(r"\s*(struct|class)\b", lines[idx]):
                return False
        return True

    def _stack_has_user_frame(self) -> bool:
        result, _ = self._mi_command("-stack-list-frames")
        return any(
            (_mi_fields(item.group(1)).get("file") or "").rsplit("/", 1)[-1] == USER_SOURCE_NAME
            for item in re.finditer(r"frame=\{([^}]*)\}", result)
        )

    def _leave_non_user_code(self, stop: str | None) -> str | None:
        """Nếu bước vừa rồi rơi vào code không phải của người dùng (STL, libc...),
        tự động thoát ra để debugger luôn dừng ở một dòng trong main.cpp."""
        for _ in range(8):
            if not stop or self._is_exit_event(stop) or self._is_user_frame(stop):
                return stop
            if 'reason="signal-received"' in stop:
                return stop  # giữ nguyên vị trí lỗi để người dùng thấy
            command = "-exec-finish" if self._stack_has_user_frame() else "-exec-continue"
            self._stop_event = None
            result, new_stop = self._mi_command(command, wait_stop=True)
            if "^error" in result or new_stop is None:
                return stop
            stop = new_stop
            self._stopped = True
        return stop

    def _single_line_loop_active(self) -> bool:
        if not self._last_pos or not self._last_pos[1].isdigit():
            return False
        lines = self._source_code.splitlines()
        idx = int(self._last_pos[1]) - 1
        return 0 <= idx < len(lines) and _is_single_line_loop(lines[idx])

    def _step_single_line_loop(self, into: bool) -> tuple[str, str | None]:
        """`for (...) thân;` trên một dòng: `next` của GDB chạy hết cả vòng lặp vì mọi lần
        lặp đều cùng một dòng. Ở đây đi từng lệnh máy (bước qua các lời gọi hàm) và dừng
        khi nhảy ngược về thân vòng lặp (mỗi vòng một lần) hoặc khi sang dòng khác."""
        start = self._frame_fields(self._stop_event or "")
        start_line = start.get("line") or (self._last_pos[1] if self._last_pos else "")
        start_func = start.get("func") or (self._last_pos[0] if self._last_pos else "")
        prev_addr = int(start["addr"], 16) if start.get("addr") else None
        result, stop = "", None
        for _ in range(20000):
            command = "-exec-next-instruction"
            if into and prev_addr is not None:
                dis, _ = self._mi_command(f"-data-disassemble -s {hex(prev_addr)} -e {hex(prev_addr + 16)} -- 0")
                if re.search(r'inst="call', dis):
                    command = "-exec-step-instruction"
            result, stop = self._mi_command(command, wait_stop=True)
            if "^error" in result or not stop or 'reason="end-stepping-range"' not in stop:
                return result, stop
            fields = self._frame_fields(stop)
            if fields.get("line") != start_line or fields.get("func") != start_func:
                return result, stop
            addr = int(fields["addr"], 16) if fields.get("addr") else None
            if addr is not None and prev_addr is not None and addr < prev_addr:
                return result, stop  # nhảy ngược: bắt đầu vòng lặp mới
            prev_addr = addr
        return result, stop

    def _stack_depth(self) -> int:
        try:
            result, _ = self._mi_command("-stack-info-depth")
            return int(_mi_attr(result, "depth") or 0)
        except Exception:
            return 0

    def _is_function_end(self, stop: str | None) -> bool:
        """Dòng `}` đóng một hàm (nằm sát lề trái)."""
        fields = self._frame_fields(stop or "")
        if not fields.get("line", "").isdigit():
            return False
        lines = self._source_code.splitlines()
        idx = int(fields["line"]) - 1
        return 0 <= idx < len(lines) and lines[idx].startswith("}")

    def _snapshot(self, stop_line: str | None = None) -> dict[str, Any]:
        event = stop_line or self._stop_event or ""

        if 'reason="exited-normally"' in event or 'reason="exited"' in event:
            self._finished = True

        if 'reason="exited-signalled"' in event:
            self._finished = True
            self._last_error = "Chương trình kết thúc do tín hiệu hoặc lỗi runtime."

        if self._finished and self._last_good_snapshot is not None:
            finished_view = dict(self._last_good_snapshot)
            finished_view.update({
                "stdout": self._read_program_output(),
                "finished": True,
                "reason": (
                    "exited-normally"
                    if not self._last_error
                    else "exited-signalled"
                ),
                "error": self._last_error,
            })
            return finished_view

        frame = self._frame_fields(event)

        line_number = (
            int(frame["line"])
            if frame.get("line", "").isdigit()
            else None
        )

        variables: list[dict[str, Any]] = []
        stack: list[dict[str, Any]] = []
        seen_names: set[str] = set()

        if not self._finished:

            # ---------------------------------------------------------
            # Helpers nội bộ: đọc dữ liệu GDB/MI và quản lý biến.
            # ---------------------------------------------------------

            def add_variable(name: str, value: str = "") -> None:
                name = name.strip()
                if not name or name in seen_names:
                    return

                variables.append({
                    "name": name,
                    "value": value,
                    "type": "",
                    "children": [],
                    "expandable": False,
                })
                seen_names.add(name)

            def evaluate(expression: str) -> str | None:
                result, _ = self._mi_command(
                    f"-data-evaluate-expression {expression}"
                )

                if "^error" in result or "^done" not in result:
                    return None

                match = re.search(
                    r'\bvalue="((?:\\.|[^"\\])*)"',
                    result,
                )

                if not match:
                    return None

                return _decode_mi_string(match.group(1))
 
            def read_children(
                var_name: str,
                count: int,
                depth: int = 0,
                expr: str | None = None,
                fast: bool = False,
            ) -> list[dict[str, Any]]:
                """Đọc tối đa 100 phần tử đầu để snapshot không quá nặng."""
                if depth >= 2 or count <= 0:
                    return []

                limit = min(count, MAX_ARRAY_ITEMS if depth == 0 else 50)

                if fast and expr:
                    # Mảng rất lớn (vd int a[1000005]): -var-list-children của GDB
                    # tạo biến con cho CẢ mảng nên mất vài giây. Đọc thẳng từng phần tử.
                    quick: list[dict[str, Any]] = []
                    for index in range(limit):
                        element = evaluate(f"{expr}[{index}]")
                        if element is None:
                            break
                        quick.append({
                            "name": f"[{index}]",
                            "value": element,
                            "type": "",
                            "children": [],
                            "expandable": False,
                            "numChildren": 0,
                        })
                    return quick

                # Khoảng [from, to) của GDB/MI không gồm chỉ số `to`,
                # nên phải truyền `limit` (không phải `limit - 1`).
                result, _ = self._mi_command(
                    f"-var-list-children --all-values "
                    f"{var_name} 0 {limit}"
                )

                if "^error" in result or "^done" not in result:
                    print(f"[DEBUG ARRAY READ] {var_name!r} {result[-300:]}", flush=True)
                    return []

                content = _mi_bracket_content(result, "children")
                if content is None:
                    return []

                children: list[dict[str, Any]] = []

                for record in _mi_top_level_records(content)[:limit]:
                    child_name = _mi_attr(record, "name")
                    child_exp = _mi_attr(record, "exp")
                    child_value = _mi_attr(record, "value") or ""
                    child_type = _mi_attr(record, "type") or ""
                    count_text = _mi_attr(record, "numchild") or "0"

                    try:
                        child_count = int(count_text)
                    except (ValueError, TypeError):
                        child_count = 0

                    if not child_name or "<error" in child_name:
                        continue

                    child_expr: str | None = None
                    index_match = re.fullmatch(r"\[(\d+)\]", child_exp or "")
                    if expr and index_match:
                        child_expr = f"{expr}[{index_match.group(1)}]"
                    if not child_value and child_expr:
                        # Phần tử là struct/pair...: GDB để trống giá trị khi liệt kê con.
                        child_value = evaluate(child_expr) or ""

                    sub_children: list[dict[str, Any]] = []
                    sub_total = child_count
                    is_nested_array = (
                        "vector<" in child_type
                        or "std::array<" in child_type
                        or (child_type.endswith("]") and "[" in child_type)
                    )
                    if depth == 0 and is_nested_array and not child_type.startswith("std::vector<bool"):
                        sub_children = read_children(
                            child_name,
                            child_count if child_count > 0 else 50,
                            depth + 1,
                            child_expr,
                        )
                        if child_count <= 0:
                            sub_total = len(sub_children)
                        if sub_children:
                            shown = ", ".join(c["value"] for c in sub_children)
                            child_value = "[" + shown + (", …" if sub_total > len(sub_children) else "") + "]"
                        elif "vector<" in child_type and child_count <= 0:
                            child_value = "[]"

                    children.append({
                        "name": child_exp or child_name,
                        "value": child_value,
                        "type": _pretty_type(child_type),
                        "children": sub_children,
                        "expandable": sub_total > 0,
                        "numChildren": sub_total,
                        "varObject": child_name,
                    })

                return children

            # ---------------------------------------------------------
            # 1. Biến cục bộ và tham số của frame hiện tại.
            # ---------------------------------------------------------
            try:
                # Luôn chọn frame 0 trước khi đọc locals. Nếu GDB đang giữ
                # frame khác, danh sách biến có thể rỗng hoặc không đúng scope.
                frame_result, _ = self._mi_command("-stack-select-frame 0")
                if "^error" in frame_result:
                    print(f"[DEBUG FRAME SELECT] {frame_result[-500:]}", flush=True)

                result, _ = self._mi_command(
                    "-stack-list-variables --all-values"
                )
                content = _mi_bracket_content(result, "variables")
                parsed_locals: list[tuple[str, str]] = []

                if content is not None:
                    for record in _mi_top_level_records(content):
                        name = _mi_attr(record, "name")
                        value = _mi_attr(record, "value")
                        if name:
                            parsed_locals.append((name, value or ""))

                # Một số phiên bản GDB trả variables=[] khi yêu cầu values,
                # dù frame vẫn có biến. Thử lại chế độ chỉ lấy tên biến.
                if not parsed_locals:
                    names_result, _ = self._mi_command(
                        "-stack-list-variables --no-values"
                    )
                    names_content = _mi_bracket_content(names_result, "variables")
                    if names_content is not None:
                        for record in _mi_top_level_records(names_content):
                            name = _mi_attr(record, "name")
                            if name:
                                parsed_locals.append((name, ""))

                # Hỏi GDB (Python) xem mỗi biến khai báo ở dòng nào.
                decl: dict[str, tuple[int, bool]] = {}
                try:
                    decl_path = Path(self._temp_dir) / "decl.json"
                    decl_path.unlink(missing_ok=True)
                    self._mi_command(
                        f'-interpreter-exec console "python cppflow_dump(\'{self._wd}/decl.json\')"'
                    )
                    if decl_path.exists():
                        info = json.loads(decl_path.read_text(encoding="utf-8"))
                        for dname, dline, is_arg in info.get("vars", []):
                            decl.setdefault(dname, (int(dline), bool(is_arg)))
                except Exception as exc:
                    print(f"[DEBUG DECL] {exc}", flush=True)
                    decl = {}

                depth_result, _ = self._mi_command("-stack-info-depth")
                try:
                    stack_depth = int(_mi_attr(depth_result, "depth") or 0)
                except (ValueError, TypeError):
                    stack_depth = 0
                self._snap_depth = stack_depth
                func_name = frame.get("func", "")
                # Frame đã thoát (độ sâu lớn hơn hiện tại) thì quên đi.
                self._confirmed = {k for k in self._confirmed if k[0] <= stack_depth}
                self._pending_uninit = {k for k in self._pending_uninit if k[0] <= stack_depth}
                # Biến đã ra khỏi scope (không còn trong danh sách) cũng quên đi.
                if decl:
                    self._pending_uninit = {
                        k for k in self._pending_uninit
                        if not (k[0] == stack_depth and k[1] == func_name and k[2] not in decl)
                    }
                    self._confirmed = {
                        k for k in self._confirmed
                        if not (k[0] == stack_depth and k[1] == func_name and k[2] not in decl)
                    }

                for name, value in parsed_locals:
                    # Biến do trình biên dịch tự tạo (__for_range, __for_begin, ...).
                    if name.startswith("__"):
                        continue
                    info_line = decl.get(name)
                    if info_line is not None and line_number is not None:
                        decl_line, is_arg = info_line
                        key = (stack_depth, func_name, name)
                        if not is_arg:
                            if decl_line > line_number:
                                continue  # chưa tới dòng khai báo
                            if decl_line < line_number:
                                self._confirmed.add(key)
                            elif key not in self._confirmed and key not in self._pending_uninit:
                                # Lần đầu dừng ở dòng khai báo: biến chưa có giá trị.
                                # (Từ lần dừng thứ hai trên cùng dòng, ví dụ vòng for, là đã có.)
                                self._pending_uninit.add(key)
                                add_variable(name, "")
                                variables[-1]["uninitialized"] = True
                                continue
                            else:
                                self._confirmed.add(key)
                    add_variable(name, value)

            except Exception as exc:
                print(f"[DEBUG LOCALS] {exc}", flush=True)

            # ---------------------------------------------------------
            # 2. Thu thập biến toàn cục từ symbol của GDB.
            # ---------------------------------------------------------
            symbol_names: set[str] = set()

            try:
                if self._global_symbol_cache is not None:
                    symbol_names |= self._global_symbol_cache
                    result = ""
                else:
                    result = ""
                    fast_ok = False
                    try:  # đường nhanh (vài ms); lỗi thì dùng -symbol-info-variables như cũ
                        gpath = Path(self._temp_dir) / "globals.json"
                        gpath.unlink(missing_ok=True)
                        self._mi_command(
                            f'-interpreter-exec console "python cppflow_globals(\'{self._wd}/globals.json\')"'
                        )
                        if gpath.exists():
                            ginfo = json.loads(gpath.read_text(encoding="utf-8"))
                            if ginfo.get("ok"):
                                for gname in ginfo.get("names", []):
                                    if re.fullmatch(r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*", gname):
                                        symbol_names.add(gname)
                                fast_ok = True
                    except Exception as exc:
                        print(f"[DEBUG GLOBALS FAST] {exc}", flush=True)
                    if not fast_ok:
                        result, _ = self._mi_command("-symbol-info-variables")

                if result and "^error" not in result:
                    # Phân tích từng nhóm symbols=[...].
                    # GDB trả filename="...",fullname="...",symbols=[...]
                    # nên cho phép các trường khác (fullname) nằm giữa.
                    for match in re.finditer(
                        r'filename="((?:\\.|[^"\\])*)"'
                        r'(?:\s*,\s*[A-Za-z_-]+="(?:\\.|[^"\\])*")*'
                        r'\s*,\s*symbols=\[',
                        result,
                    ):
                        filename = _decode_mi_string(
                            match.group(1)
                        ).replace("\\", "/")

                        # Chỉ lấy symbol từ file mã nguồn đang debug.
                        if filename.rsplit("/", 1)[-1] != "main.cpp":
                            continue

                        start = match.end() - 1
                        depth = 0
                        in_string = False
                        escaped = False
                        end = None

                        for pos in range(start, len(result)):
                            char = result[pos]

                            if in_string:
                                if escaped:
                                    escaped = False
                                elif char == "\\":
                                    escaped = True
                                elif char == '"':
                                    in_string = False
                                continue

                            if char == '"':
                                in_string = True
                            elif char == "[":
                                depth += 1
                            elif char == "]":
                                depth -= 1
                                if depth == 0:
                                    end = pos
                                    break

                        if end is None:
                            continue

                        symbols_content = result[start + 1:end]

                        # Các phiên bản GDB có thể bọc symbol trong một
                        # record có field name hoặc thêm lớp {symbols=[...]}.
                        # Đọc tất cả record name="..." trong riêng nhóm file này,
                        # thay vì phụ thuộc vào đúng một cấp lồng nhau.
                        for name_match in re.finditer(
                            r'\bname="((?:\\.|[^"\\])*)"',
                            symbols_content,
                        ):
                            name = _decode_mi_string(name_match.group(1))
                            if name and re.fullmatch(
                                r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*",
                                name,
                            ):
                                symbol_names.add(name)

            except Exception as exc:
                print(f"[DEBUG GLOBAL SYMBOLS] {exc}", flush=True)

            if self._global_symbol_cache is None:
                self._global_symbol_cache = set(symbol_names)

            # Bổ sung từ source nếu symbol GDB không lấy đủ.
            # Đây chỉ là fallback cho khai báo toàn cục đơn giản.
            try:
                depth = 0
                top_level_lines: list[str] = []

                for source_line in self._source_code.splitlines():
                    cleaned = source_line.strip()

                    if (
                        depth == 0
                        and cleaned
                        and not cleaned.startswith(
                            ("#", "//", "/*", "*")
                        )
                    ):
                        top_level_lines.append(cleaned)

                    # Theo dõi dấu ngoặc để bỏ qua nội dung hàm/class.
                    in_string = False
                    in_char = False
                    escaped = False

                    for char in source_line:
                        if escaped:
                            escaped = False
                            continue

                        if char == "\\" and (in_string or in_char):
                            escaped = True
                        elif char == '"' and not in_char:
                            in_string = not in_string
                        elif char == "'" and not in_string:
                            in_char = not in_char
                        elif not in_string and not in_char:
                            if char == "{":
                                depth += 1
                            elif char == "}":
                                depth = max(0, depth - 1)

                for declaration in top_level_lines:
                    if not declaration.endswith(";"):
                        continue

                    if any(token in declaration for token in (
                        "using ",
                        "namespace ",
                        "typedef ",
                        "return ",
                    )):
                        continue

                    before = declaration[:-1].strip()

                    if "(" in before or ")" in before:
                        continue

                    # Nhận dạng khai báo biến đơn giản, kể cả mảng.
                    match = re.match(
                        r"(?:const\s+|static\s+|constexpr\s+|"
                        r"volatile\s+|unsigned\s+|signed\s+|"
                        r"long\s+|short\s+|int\s+|char\s+|"
                        r"bool\s+|float\s+|double\s+|auto\s+|"
                        r"std::[\w:]+(?:\s*<[^;]+>)?\s+|"
                        r"[A-Za-z_]\w*(?:\s*<[^;]+>)?\s+)+"
                        r"(.+)$",
                        before,
                    )

                    if not match:
                        continue

                    for part in match.group(1).split(","):
                        item = re.match(
                            r"\s*([A-Za-z_]\w*)\s*"
                            r"(?:\[[^\]]*\])?\s*(?:=.*)?$",
                            part,
                        )

                        if item:
                            symbol_names.add(item.group(1))

            except Exception as exc:
                print(f"[DEBUG SOURCE GLOBALS] {exc}", flush=True)

            # Đưa biến toàn cục vào danh sách; tránh trùng biến cục bộ.
            for name in sorted(symbol_names):
                if name in seen_names:
                    continue

                value = evaluate(name)
                if value is not None:
                    add_variable(name, value)

            # ---------------------------------------------------------
            # 3. Lấy kiểu và phần tử con cho mảng/vector.
            # ---------------------------------------------------------
            grids_read = 0

            def read_grid(expr: str, shape: dict[str, Any]) -> dict[str, Any] | None:
                rows_total = shape["rows"]
                cols_total = shape["cols"] or 0
                if shape["kind"] == "vec":
                    size_text = evaluate(f"{expr}.size()")
                    try:
                        rows_total = int(size_text) if size_text is not None else 0
                    except (ValueError, TypeError):
                        return None
                    if rows_total <= 0 or rows_total > 10_000_000:
                        return None
                rows: list[list[str]] = []
                for index in range(min(rows_total, GRID_MAX)):
                    text = evaluate(f"{expr}[{index}]")
                    if text is None:
                        return None
                    if shape["kind"] == "vec":
                        length = re.match(r"std::vector of length (\d+)", text)
                        row_len = int(length.group(1)) if length else 0
                        if index == 0:
                            cols_total = row_len
                        elif row_len != cols_total:
                            return None  # các hàng dài ngắn khác nhau: là danh sách kề (đồ thị), không phải lưới
                    row = _parse_char_array(text) if (shape["char"] and shape["kind"] == "carr") else _parse_scalar_row(text)
                    if row is None:
                        return None
                    rows.append(row[:GRID_MAX])
                if not rows or cols_total <= 0:
                    return None
                width = min(cols_total, GRID_MAX)
                pad = "\\0" if shape["char"] else ""
                rows = [(r + [pad] * width)[:width] for r in rows]
                return {"r": rows_total, "c": cols_total, "rows": rows}

            for variable in variables:
                expression = variable["name"]
                created_var: str | None = None

                try:
                    # Không JSON-quote tên biến C++.
                    created, _ = self._mi_command(
                        f"-var-create - * {expression}"
                    )

                    if "^error" in created or "^done" not in created:
                        continue

                    var_name = _mi_attr(created, "name")
                    created_var = var_name
                    var_type = _mi_attr(created, "type") or ""
                    count_text = _mi_attr(created, "numchild") or "0"

                    try:
                        count = int(count_text)
                    except (ValueError, TypeError):
                        count = 0

                    variable["type"] = _pretty_type(var_type)
                    variable["numChildren"] = count
                    variable["expandable"] = count > 0
                    variable["arrayLike"] = (
                        "[" in var_type
                        or "std::vector<" in var_type
                        or var_type.startswith("vector<")
                        or "std::array<" in var_type
                    )

                    if variable.get("uninitialized"):
                        variable["value"] = ""
                        variable["children"] = []
                        variable["expandable"] = False
                        variable["numChildren"] = 0
                        continue

                    # v58: mảng 2 chiều -> lưới ô (mỗi hàng 1 lệnh GDB, không liệt kê từng ô).
                    shape = _grid_shape(var_type) if grids_read < 4 else None
                    if shape:
                        grid = read_grid(expression, shape)
                        if grid:
                            grids_read += 1
                            variable["grid"] = grid
                            variable["arrayLike"] = False
                            variable["expandable"] = False
                            variable["numChildren"] = 0
                            variable["children"] = []
                            variable["value"] = f"[lưới {grid['r']}×{grid['c']}]"
                            continue

                    # Mảng gồm nhiều vector (vector<int> adj[N], vector<vector<int>>): liệt kê từng phần tử rất chậm
                    # (GDB phải "in đẹp" từng vector, ~1 giây mỗi bước) nên không in; hình vẽ nằm ở khung "Cấu trúc dữ liệu".
                    nested_vectors = var_type.count("vector<") >= 2 or (
                        var_type.startswith("std::vector<") and var_type.rstrip().endswith("]")
                    )
                    if nested_vectors:
                        variable["arrayLike"] = False
                        variable["expandable"] = False
                        variable["numChildren"] = 0
                        variable["children"] = []
                        variable["value"] = "(nhiều vector — xem hình ở khung Cấu trúc dữ liệu)"
                        continue

                    is_vector = (
                        "vector<" in var_type
                        or "std::array<" in var_type
                    )

                    if not var_name or (count <= 0 and not is_vector):
                        continue

                    # Với vector, pretty-printer của GDB thường báo numchild=0
                    # cho tới khi liệt kê phần tử, nên vẫn thử đọc các phần tử đầu.
                    children = read_children(
                        var_name,
                        count if count > 0 else MAX_ARRAY_ITEMS,
                        0,
                        expression,
                        fast=(
                            "[" in var_type
                            and "vector<" not in var_type
                            and "array<" not in var_type
                            and count > 1000
                        ),
                    )
                    variable["children"] = children

                    if is_vector:
                        size_value = evaluate(f"{expression}.size()")
                        try:
                            vector_size = (
                                int(size_value)
                                if size_value is not None
                                else len(children)
                            )
                        except (ValueError, TypeError):
                            vector_size = len(children)

                        if vector_size < 0 or vector_size > 10_000_000:
                            # Vector chưa được khởi tạo (kích thước rác): không hiển thị phần tử.
                            children = []
                            variable["children"] = children
                            vector_size = 0
                        elif not any(
                            str(child.get("name", "")).startswith("[")
                            for child in children
                        ):
                            # Pretty-printer không trả về [0], [1], ...:
                            # đọc từng phần tử qua operator[].
                            vector_children = []
                            for index in range(min(vector_size, MAX_ARRAY_ITEMS)):
                                element_value = evaluate(f"{expression}[{index}]")
                                if element_value is not None:
                                    vector_children.append({
                                        "name": f"[{index}]",
                                        "value": element_value,
                                        "type": "",
                                        "children": [],
                                        "expandable": False,
                                    })
                            children = vector_children
                            variable["children"] = children

                        count = vector_size
                        variable["numChildren"] = vector_size
                        variable["expandable"] = vector_size > 0
                        variable["arrayLike"] = True

                    if is_vector and count == 0:
                        variable["value"] = "[]"
                    else:
                        container_match = re.match(
                            r"^std::\w+ with (\d+) elements?(?: = )?(.*)$",
                            str(variable.get("value", "")),
                        )
                        if container_match:
                            variable["value"] = container_match.group(2) or "{}"

                    if children and variable.get("arrayLike"):
                        values = [child["value"] for child in children]
                        variable["value"] = (
                            "[" + ", ".join(values)
                            + (", …" if count > len(children) else "")
                            + "]"
                        )

                    if count > len(children):
                        variable["childrenTruncated"] = True

                except Exception as exc:
                    print(
                        f"[DEBUG VAR TREE] "
                        f"{expression}: {exc}",
                        flush=True,
                    )
                finally:
                    # Xóa biến tạm của GDB để không tích lũy qua mỗi bước.
                    if created_var:
                        try:
                            self._mi_command(f"-var-delete {created_var}")
                        except Exception:
                            pass

            # ---------------------------------------------------------
            # 4. Call stack.
            # ---------------------------------------------------------
            try:
                result, _ = self._mi_command(
                    "-stack-list-frames"
                )

                for item in re.finditer(
                    r"frame=\{([^}]*)\}",
                    result,
                ):
                    fields = _mi_fields(item.group(1))

                    stack.append({
                        "function": fields.get("func", "?"),
                        "file": fields.get("file", ""),
                        "line": (
                            int(fields["line"])
                            if fields.get("line", "").isdigit()
                            else None
                        ),
                    })

            except Exception as exc:
                print(f"[DEBUG STACK] {exc}", flush=True)

        # v61: vừa vào một hàm mới (stack dài thêm) -> lấy tham số để web vẽ cây gọi hàm đệ quy fib(5), fib(4)...
        call_args = None
        if stack and not self._finished and self._stopped:
            # Lời gọi mới: stack dài thêm, hoặc vừa ở dấu } mà độ sâu không giảm (đệ quy: fib(1) xong rồi sang fib(0) cùng độ sâu).
            if len(stack) > self._prev_stack_len or (len(stack) == self._prev_stack_len and self._snap_was_end):
                call_args = []
                try:
                    res, _ = self._mi_command("-stack-list-arguments --simple-values 0 0")
                    call_args = [
                        {"name": m.group(1), "value": m.group(2)}
                        for m in re.finditer(r'name="([^"]*)"(?:,type="[^"]*")?,value="((?:[^"\\]|\\.)*)"', res or "")
                    ][:4]
                except Exception:
                    call_args = []
            self._prev_stack_len = len(stack)
            self._snap_was_end = self._is_function_end(event)

        # Cấu trúc dữ liệu (danh sách liên kết, cây, stack/queue/map/set) để web vẽ hình.
        if self._want_ds and variables and not self._finished and self._stopped:
            try:
                ds_path = Path(self._temp_dir) / "ds.json"
                ds_path.unlink(missing_ok=True)
                self._mi_command(
                    f'-interpreter-exec console "python cppflow_structs(\'{self._wd}/ds.json\')"'
                )
                if ds_path.exists():
                    ds_info = json.loads(ds_path.read_text(encoding="utf-8"))
                    for var in variables:
                        info = ds_info.get(var.get("name"))
                        if info and not var.get("uninitialized"):
                            grid = var.get("grid")
                            if grid and grid.get("c", 0) >= 2:
                                continue  # vector<vector<int>> các hàng đều nhau là lưới: vẽ lưới, khỏi vẽ đồ thị
                            var["ds"] = info
                            if grid:
                                del var["grid"]
                                var["value"] = "(nhiều vector — xem hình ở khung Cấu trúc dữ liệu)"
            except Exception as exc:
                print(f"[DEBUG DS] {exc}", flush=True)

        reason_match = re.search(
            r'reason="([^"]+)"',
            event,
        )
        reason = (
            reason_match.group(1)
            if reason_match
            else ("đang dừng" if self._stopped else "sẵn sàng")
        )

        error_text = self._last_error
        if not self._finished and 'reason="signal-received"' in event:
            signal_name = _mi_attr(event, "signal-name") or ""
            meaning = _mi_attr(event, "signal-meaning") or "lỗi runtime"
            error_text = (
                f"Chương trình bị lỗi: {meaning} ({signal_name}) tại dòng {line_number}. "
                "Bấm Tiến bước để kết thúc chương trình."
            )

        snapshot = {
            "sessionId": self.id,
            "line": line_number,
            "function": frame.get("func", ""),
            "file": frame.get("file", "main.cpp"),
            "variables": variables,
            "stack": stack,
            "stdout": self._read_program_output(),
            "finished": self._finished,
            "reason": reason,
            "error": error_text,
        }
        if call_args is not None:
            snapshot["callArgs"] = call_args

        if not self._finished and line_number is not None:
            self._last_good_snapshot = dict(snapshot)

        return snapshot

    def step(self, into: bool = False) -> dict[str, Any]:
        with self._lock:
            self.last_activity = time.time()
            if self._finished:
                return self._snapshot()
            if self._queued:
                return self._queued.pop(0)
            if not self._stopped:
                raise DebuggerError("Chương trình chưa ở trạng thái dừng an toàn.")
            command = "-exec-step" if into else "-exec-next"
            self._stop_event = None
            if self._single_line_loop_active():
                result, stop = self._step_single_line_loop(into)
            else:
                result, stop = self._mi_command(command, wait_stop=True)
            if "^error" in result:
                # GDB can return this when a source-level step is requested at
                # the end of main (there is no further source range to step to).
                # Treat it as a completed program rather than exposing an MI error.
                if "Cannot find bounds of current function" in result:
                    self._finished = True
                    self._stopped = True
                    self._stop_event = None
                    self._last_error = ""
                    self._finished = True
                    if self._last_good_snapshot is not None:
                        finished_view = dict(self._last_good_snapshot)
                        finished_view.update({"stdout": self._read_program_output(), "finished": True, "reason": "exited-normally", "error": ""})
                        return finished_view
                    return self._snapshot(None)
                raise DebuggerError(result[-1000:])
            # Tránh dừng lại trong ruột STL/libc: thoát ra tới dòng kế tiếp của main.cpp.
            stop = self._leave_non_user_code(stop)
            # Dòng "}" của hàm có thể bị dừng 2 lần (lần 2 là lúc hủy biến cục bộ,
            # lúc đó vector/string đã bị giải phóng nên giá trị là rác). Bỏ qua lần lặp lại.
            src_lines = self._source_code.splitlines()
            for _ in range(3):
                fields = self._frame_fields(stop or "")
                line_text = ""
                if fields.get("line", "").isdigit():
                    idx = int(fields["line"]) - 1
                    if 0 <= idx < len(src_lines):
                        line_text = src_lines[idx].strip()
                pos = (fields.get("func", ""), fields.get("line", ""))
                if not stop or self._is_exit_event(stop) or 'reason="signal-received"' in stop:
                    break
                # v62: đệ quy: dấu } của lời gọi KHÁC (độ sâu khác) không phải là lần dừng lặp lại.
                repeated_brace = (
                    line_text == "}" and pos == self._last_pos
                    and (self._snap_depth == 0 or self._stack_depth() == self._snap_depth)
                )
                # Vừa ở dấu } kết thúc hàm mà vẫn còn trong hàm đó (đang hủy biến cục bộ).
                lingering = (
                    self._last_fn_end
                    and pos[0] == self._last_pos[0]
                    # v62: đệ quy fib(n-2) cũng cùng tên hàm + cùng độ sâu nhưng là lời gọi MỚI (không nằm ở dấu }) -> không được bỏ qua.
                    and self._is_function_end(stop)
                    and self._stack_depth() == self._last_depth
                ) if self._last_pos else False
                if not (repeated_brace or lingering):
                    break
                self._stop_event = None
                result2, stop2 = self._mi_command("-exec-next", wait_stop=True)
                if "^error" in result2 or stop2 is None:
                    break
                stop = self._leave_non_user_code(stop2)
            fields = self._frame_fields(stop or "")
            previous_pos = self._last_pos
            previous_depth = self._snap_depth
            self._last_pos = (fields.get("func", ""), fields.get("line", ""))
            self._last_fn_end = self._is_function_end(stop)
            self._last_depth = self._stack_depth() if self._last_fn_end else 0
            self._stop_event = stop

            # Dòng chỉ khai báo biến không khởi tạo (`int n;`, `int a[N], b[N];`) không có
            # mã máy nên GDB không bao giờ dừng ở đó. Tạo "điểm dừng ảo" cho các dòng này.
            skipped: list[int] = []
            if (stop and not self._is_exit_event(stop) and previous_pos
                    and previous_pos[0] == self._last_pos[0]
                    and previous_pos[1].isdigit() and self._last_pos[1].isdigit()):
                first, last = int(previous_pos[1]), int(self._last_pos[1])
                for number in range(first + 1, last):
                    if 0 < number <= len(src_lines) and _is_declaration_only(src_lines[number - 1]):
                        skipped.append(number)
                if skipped and self._stack_depth() != previous_depth:
                    skipped = []
            snapshots = []
            for number in skipped:
                fake = stop.replace(f'line="{self._last_pos[1]}"', f'line="{number}"', 1)
                fake_snapshot = self._snapshot(fake)
                if fake_snapshot.get("stack"):
                    top = fake_snapshot["stack"][0]
                    if isinstance(top, dict) and "line" in top:
                        top["line"] = type(top["line"])(number)
                snapshots.append(fake_snapshot)
            real = self._snapshot(stop)
            self._stopped = True
            if real.get("finished") or real.get("error"):
                return real
            snapshots.append(real)
            self._queued = snapshots[1:]
            return snapshots[0]

    def close(self) -> None:
        proc = getattr(self, "_proc", None)
        if proc is not None:
            try:
                if proc.poll() is None and proc.stdin:
                    proc.stdin.write("-gdb-exit\n")
                    proc.stdin.flush()
                    proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=1)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        if proc is not None and getattr(self, "_mode", "docker") == "direct":
            # Đảm bảo không còn tiến trình mồ côi (chương trình đang debug và con của nó).
            sandbox.kill_group(proc)
        path = getattr(self, "_temp_dir", None)
        if path:
            shutil.rmtree(path, ignore_errors=True)

    def initial_snapshot(self) -> dict[str, Any]:
        with self._lock:
            self.last_activity = time.time()
            event, self._stop_event = self._stop_event, None
            result = self._snapshot(event)
            fields = self._frame_fields(event or "")
            self._last_pos = (fields.get("func", ""), fields.get("line", ""))
            self._last_fn_end = self._is_function_end(event)
            self._last_depth = self._stack_depth() if self._last_fn_end else 0
            self._stop_event = event
            return result


_SESSIONS: dict[str, DebugSession] = {}
_SESSIONS_LOCK = threading.RLock()


def _cleanup_expired() -> None:
    cutoff = time.time() - SESSION_TTL_SECONDS
    expired: list[DebugSession] = []
    with _SESSIONS_LOCK:
        for session_id, session in list(_SESSIONS.items()):
            if session.last_activity < cutoff:
                expired.append(_SESSIONS.pop(session_id))
    for session in expired:
        session.close()


def start_debug(code: str, stdin: str) -> dict[str, Any]:
    _cleanup_expired()
    if sandbox.resolve_mode(need_gdb=True) == "direct":
        with _SESSIONS_LOCK:  # giữ chỗ ngay trong lúc kiểm tra để nhiều người bấm cùng lúc không vượt giới hạn
            active = len(_SESSIONS) + _PENDING[0]
            if active >= sandbox.MAX_DEBUG_SESSIONS:
                raise DebuggerBusy(
                    "Máy chủ đang có quá nhiều phiên debug. Hãy thử lại sau ít phút."
                )
            _PENDING[0] += 1
        reserved = True
    else:
        reserved = False
    try:
        session = DebugSession(code, stdin)
    finally:
        if reserved:
            with _SESSIONS_LOCK:
                _PENDING[0] -= 1
    with _SESSIONS_LOCK:
        _SESSIONS[session.id] = session
    snapshot = session.initial_snapshot()
    if snapshot.get("finished"):
        # Keep the finished snapshot readable until the user stops or TTL expires.
        pass
    return snapshot


def step_debug(session_id: str, into: bool = False) -> dict[str, Any]:
    _cleanup_expired()
    with _SESSIONS_LOCK:
        session = _SESSIONS.get(session_id)
    if not session:
        raise KeyError("Phiên debug không tồn tại hoặc đã hết hạn. Hãy bấm Bắt đầu debug lại.")
    snapshot = session.step(into=into)
    if isinstance(snapshot, dict) and snapshot.get("finished"):
        # Chương trình đã chạy xong: nhả gdb ngay để máy nhận người khác (các bước đã lưu ở trình duyệt nên vẫn tua/lùi được).
        with _SESSIONS_LOCK:
            _SESSIONS.pop(session_id, None)
        try:
            session.close()
        except Exception:
            pass
    return snapshot


def stop_debug(session_id: str) -> dict[str, Any]:
    with _SESSIONS_LOCK:
        session = _SESSIONS.pop(session_id, None)
    if session:
        session.close()
    return {"ok": True, "stopped": bool(session)}
