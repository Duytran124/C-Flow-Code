// Sân khấu animation cho Debug: biến là các khối, giá trị "bay" từ khối này sang khối khác khi dòng code chạy.
(function () {
  const KEYWORDS = new Set(["int", "long", "short", "char", "bool", "double", "float", "unsigned", "signed", "auto", "const", "for", "while", "if", "else", "return", "cin", "cout", "endl", "std", "string", "vector", "size", "push_back", "pop_back", "begin", "end", "true", "false", "sizeof", "min", "max", "swap", "abs"]);
  const MAX_SCALARS = 24, MAX_ARRAYS = 6, MAX_CELLS = 24;
  const api = {enabled: true, getLine: () => "", getSpeed: () => 600, prev: null, timers: []};
  const reduced = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));

  function typeClass(t) {
    t = String(t || "");
    if (/bool/.test(t)) return "t-bool";
    if (/char|string/.test(t)) return "t-text";
    if (/float|double/.test(t)) return "t-real";
    return "t-int";
  }
  const REF_NUM = /^@0x[0-9a-fA-F]+:\s*(-?\d+(\.\d+)?|true|false)$/;  // auto [x, y] = ... : kiểu dài dòng nhưng giá trị là số
  const isScalar = (v) => v && !v.ds && !v.arrayLike && !(v.children && v.children.length) && (REF_NUM.test(String(v.value || "")) || /^(const\s+)?(unsigned\s+|signed\s+)?(short|int|long|float|double|char|bool|size_t|int\d+_t|uint\d+_t|std::string|string)/.test(String(v.type || "")));
  const isArr = (v) => v && !v.ds && v.arrayLike && Array.isArray(v.children) && v.children.length > 0 && v.children.length <= 200 &&
    v.children.every((c) => !(c.children && c.children.length));
  const shortVal = (s) => { s = String(s == null ? "" : s); return s.length > 9 ? s.slice(0, 8) + "…" : s; };

  // ----- v58: mảng 2 chiều -> lưới ô -----
  const MAX_GRIDS = 4;
  const isGrid = (v) => v && v.grid && Array.isArray(v.grid.rows) && v.grid.rows.length > 0;
  const isDef = (x) => x === "" || x === "0" || x === "false" || x === "\\0" || x === "0.0";

  // Biến tham chiếu / structured binding (auto [x, y]) GDB in dạng "@0x7ffc...: 1": chỉ lấy giá trị.
  const REF_RE = /^@0x[0-9a-fA-F]+:\s*/;
  const deref = (v) => (typeof v.value === "string" && REF_RE.test(v.value) ? Object.assign({}, v, {value: v.value.replace(REF_RE, "")}) : v);

  function collect(frame) {
    const scalars = [], arrays = [], grids = [];
    ((frame && frame.variables) || []).forEach((v) => {
      if (isGrid(v)) { if (grids.length < MAX_GRIDS) grids.push(v); }
      else if (isArr(v)) { if (arrays.length < MAX_ARRAYS) arrays.push(v); }
      else if (isScalar(v) && scalars.length < MAX_SCALARS) scalars.push(deref(v));
    });
    return {scalars, arrays, grids};
  }

  // Tính giá trị chỉ số như a[x+dx[k]][y]: biến đơn + phần tử mảng 1 chiều + - * / % và ngoặc.
  function envOf(frame) {
    const s = {}, a = {};
    ((frame && frame.variables) || []).forEach((v) => {
      if (v.uninitialized) return;
      if (isArr(v)) a[v.name] = v.children.map((c) => c.value);
      else if (isScalar(v)) {
        const val = deref(v).value;
        if (val !== "" && Number.isFinite(Number(val))) s[v.name] = Number(val);
        else if (/^(true|false)$/.test(String(val))) s[v.name] = val === "true" ? 1 : 0;
      }
    });
    return {s, a};
  }

  function evalExpr(src, env) {
    const clean = String(src).replace(/\s+/g, "");
    const toks = clean.match(/\d+|[A-Za-z_]\w*|[-+*\/%()\[\]]/g);
    if (!toks || toks.join("") !== clean) return null;
    let p = 0;
    const fail = () => { throw new Error("x"); };
    function primary() {
      const t = toks[p++];
      if (t === undefined) fail();
      if (t === "(") { const v = add(); if (toks[p++] !== ")") fail(); return v; }
      if (t === "-") return -primary();
      if (t === "+") return primary();
      if (/^\d/.test(t)) return Number(t);
      if (/^[A-Za-z_]/.test(t)) {
        if (toks[p] === "[") {
          p++;
          const i = add();
          if (toks[p++] !== "]") fail();
          const arr = env.a[t];
          if (!arr || !(i in arr) || !Number.isFinite(Number(arr[i]))) fail();
          return Number(arr[i]);
        }
        if (t in env.s) return env.s[t];
      }
      return fail();
    }
    function mul() {
      let v = primary();
      while (toks[p] === "*" || toks[p] === "/" || toks[p] === "%") {
        const op = toks[p++], r = primary();
        if (op === "*") v *= r; else if (!r) fail(); else v = op === "/" ? Math.trunc(v / r) : v % r;
      }
      return v;
    }
    function add() {
      let v = mul();
      while (toks[p] === "+" || toks[p] === "-") { const op = toks[p++], r = mul(); v = op === "+" ? v + r : v - r; }
      return v;
    }
    try { const v = add(); return p === toks.length && Number.isInteger(v) ? v : null; } catch (e) { return null; }
  }

  // Các chỗ trong 1 dòng code chạm tới lưới: name[e1][e2] -> {name, r, c, write}
  function gridAccesses(text, names, env) {
    text = String(text || "").replace(/\/\/.*$/, "");
    const out = [];
    const re = /\b([A-Za-z_]\w*)\s*\[/g;
    let m;
    while ((m = re.exec(text))) {
      if (!names.has(m[1])) continue;
      let pos = m.index + m[0].length - 1;
      const idx = [];
      for (let k = 0; k < 2; k++) {
        while (text[pos] === " ") pos++;
        if (text[pos] !== "[") break;
        let depth = 0, end = -1;
        for (let q = pos; q < text.length; q++) {
          if (text[q] === "[") depth++;
          else if (text[q] === "]" && --depth === 0) { end = q; break; }
        }
        if (end < 0) break;
        idx.push(text.slice(pos + 1, end));
        pos = end + 1;
      }
      if (idx.length !== 2) continue;
      const r = evalExpr(idx[0], env), c = evalExpr(idx[1], env);
      if (r === null || c === null || r < 0 || c < 0) continue;
      const before = text.slice(0, m.index), after = text.slice(pos);
      const write = /^\s*(?:[-+*\/%&|^]|<<|>>)?=(?!=)/.test(after) || /^\s*(\+\+|--)/.test(after) || /(\+\+|--)\s*$/.test(before) ||
        (/>>\s*(?:\w+\s*>>\s*)*$/.test(before) && /\b(cin|scanf|getline)\b/.test(before)) || (/&\s*$/.test(before) && /\bscanf\b/.test(before));
      out.push({name: m[1], r, c, write});
    }
    return out;
  }

  const gridMap = (frame) => { const o = {}; collect(frame).grids.forEach((g) => { o[g.name] = g.grid; }); return o; };

  // Ô nào đã được GHI ở các bước trước (đọc từ dòng code + so sánh giá trị giữa 2 bước liên tiếp) -> tô xanh.
  const MEMO = new WeakMap();
  function writesOf(f, next, getLine) {
    const gm = gridMap(f), names = new Set(Object.keys(gm));
    const list = [];
    if (!names.size) return list;
    // Nhập dữ liệu (cin >> a[i][j]) chỉ là "đưa dữ liệu vào", chưa phải ô đã được xử lý -> không tô xanh.
    if (/\b(cin|scanf|getline|gets)\b/.test(getLine(f.line) || "")) return list;
    // Câu lệnh làm việc thật (gán, +=, ++...) -> ô đã xử lý xong. Dòng chỉ "xét điều kiện" (if/while/for) thì ô chỉ được xem, chưa tính là xong.
    const text = String(getLine(f.line) || "");
    const isCond = /^\s*(if|while|for|switch|else\s+if)\b/.test(text);
    gridAccesses(text, names, envOf(f)).forEach((x) => { if (x.write || !isCond) list.push([x.name, x.r, x.c]); });
    const nm = gridMap(next);
    names.forEach((n) => {
      const a = gm[n], b = nm[n];
      if (!b || a.r !== b.r || a.c !== b.c) return;
      a.rows.forEach((row, r) => row.forEach((val, c) => { if (b.rows[r] && b.rows[r][c] !== val) list.push([n, r, c]); }));
    });
    return list;
  }
  function doneSets(hist, cur) {
    const res = {};
    for (let j = 0; j < hist.length; j++) {
      const f = hist[j], nxt = j + 1 < hist.length ? hist[j + 1] : cur;
      let memo = MEMO.get(f);
      if (!memo || memo.next !== nxt || memo.getLine !== api.getLine) { memo = {next: nxt, getLine: api.getLine, list: writesOf(f, nxt, api.getLine)}; MEMO.set(f, memo); }
      memo.list.forEach(([n, r, c]) => { (res[n] || (res[n] = new Set())).add(r + "," + c); });
    }
    return res;
  }

  function gridHtml(g, ext, cur, done) {
    const rows = Math.min(ext.rows, g.grid.rows.length), cols = Math.min(ext.cols, (g.grid.rows[0] || []).length);
    let h = `<div class="stg-grid" data-grid="${esc(g.name)}"><span class="stg-name">${esc(g.name)}<small> ${g.grid.r}×${g.grid.c}</small></span><div class="stg-gscroll"><table class="stg-gt"><tr><th></th>`;
    for (let c = 0; c < cols; c++) h += `<th>${c}</th>`;
    h += "</tr>";
    for (let r = 0; r < rows; r++) {
      h += `<tr><th>${r}</th>`;
      for (let c = 0; c < cols; c++) {
        const val = (g.grid.rows[r] && g.grid.rows[r][c]) || "";
        const key = r + "," + c;
        const isCur = cur[g.name] && cur[g.name].has(key), isDone = done[g.name] && done[g.name].has(key);
        const cls = "stg-g" + (isCur ? " cur" : isDone ? " done" : "") + (isDef(val) ? " def" : "");
        h += `<td class="${cls}" data-r="${r}" data-c="${c}">${esc(shortGridVal(val))}</td>`;
      }
      h += "</tr>";
    }
    const more = (g.grid.r > rows ? ` … +${g.grid.r - rows} hàng` : "") + (g.grid.c > cols ? ` … +${g.grid.c - cols} cột` : "");
    return h + `</table></div>${more ? `<div class="stg-gmore">${more}</div>` : ""}</div>`;
  }
  const shortGridVal = (s) => { s = String(s == null ? "" : s); return s === "\\0" ? "·" : s === "false" ? "F" : s === "true" ? "T" : (s.length > 5 ? s.slice(0, 4) + "…" : s); };

  // Vùng cần vẽ: bao hết ô khác 0 của mọi lưới + ô đang chạm/đã ghi, thêm 1 hàng/cột viền cho dễ thấy.
  function gridExtent(grids, cur, done) {
    let R = 0, C = 0, maxR = 0, maxC = 0;
    grids.forEach((g) => {
      maxR = Math.max(maxR, g.grid.rows.length); maxC = Math.max(maxC, (g.grid.rows[0] || []).length);
      g.grid.rows.forEach((row, r) => row.forEach((val, c) => { if (!isDef(val)) { R = Math.max(R, r + 1); C = Math.max(C, c + 1); } }));
      [cur[g.name], done[g.name]].forEach((set) => set && set.forEach((k) => {
        const [r, c] = k.split(",").map(Number);
        if (r < maxR && c < maxC) { R = Math.max(R, r + 1); C = Math.max(C, c + 1); }
      }));
    });
    return {rows: Math.min(maxR, Math.max(R + 1, Math.min(5, maxR))), cols: Math.min(maxC, Math.max(C + 1, Math.min(5, maxC)))};
  }

  // ----- v61: cây gọi hàm đệ quy (dựng từ call stack của các bước đã đi qua) -----
  const MAX_TREE_NODES = 120;
  function buildTree(hist, cur) {
    const nodes = [];
    let path = [];
    const feed = (f) => {
      const chain = ((f && f.stack) || []).map((x) => x.function).reverse();
      const n = chain.length;
      if (!n) return;
      while (path.length > n) nodes[path.pop()].done = true;
      // Lời gọi mới ở cùng độ sâu (anh em: fib(1) xong rồi tới fib(0)): đóng nút cũ, mở nút mới.
      if (path.length === n && f.callArgs !== undefined) nodes[path.pop()].done = true;
      while (path.length < n) {
        const idx = path.length;
        const node = {id: nodes.length, fn: chain[idx], args: idx === n - 1 && f.callArgs ? f.callArgs : null, kids: [], done: false, parent: idx ? path[idx - 1] : -1};
        nodes.push(node);
        if (node.parent >= 0) nodes[node.parent].kids.push(node.id);
        path.push(node.id);
      }
    };
    hist.forEach(feed);
    feed(cur);
    if (cur && cur.finished) path.forEach((i) => { nodes[i].done = true; });
    return {nodes, active: path.length ? path[path.length - 1] : -1};
  }

  function treeHtml(frame) {
    if (!frame || !(frame.stack || []).length) return "";
    const {nodes, active} = buildTree(api.hist || [], frame);
    if (!nodes.some((nd) => nd.parent >= 0 && nodes[nd.parent].fn === nd.fn)) return "";  // chỉ vẽ khi có đệ quy
    let shown = 0;
    const label = (nd) => esc(nd.fn + "(" + (nd.args || []).map((x) => String(x.value).replace(REF_RE, "").slice(0, 8)).join(", ") + ")");
    const walk = (id) => {
      if (shown >= MAX_TREE_NODES) return "";
      shown++;
      const nd = nodes[id];
      const cls = "rt-n" + (id === active ? " cur" : nd.done ? " done" : "");
      const kids = nd.kids.map(walk).join("");
      return `<li><span class="${cls}">${label(nd)}</span>${kids ? `<ul>${kids}</ul>` : ""}</li>`;
    };
    const body = walk(0);
    const more = nodes.length > shown ? `<div class="stg-gmore">… còn ${nodes.length - shown} lời gọi nữa</div>` : "";
    return `<div class="stg-tree"><span class="stg-name">Cây gọi hàm<small> ${nodes.length} lời gọi</small></span><div class="stg-gscroll"><ul class="rt">${body}</ul></div>${more}<div class="stg-glegend"><i class="cur"></i> đang chạy <i class="done"></i> đã trả về xong · viền xanh dương: đang chờ hàm con (bấm “Vào hàm” để cây hiện ra)</div></div>`;
  }

  function gridState(frame) {
    const {grids} = collect(frame);
    if (!grids.length) return null;
    const names = new Set(grids.map((g) => g.name));
    const cur = {};
    // Ô vàng = ô mà dòng VỪA CHẠY (ở bước trước) đã chạm tới, tính chỉ số theo giá trị biến lúc đó.
    const hist = api.hist || [], ran = hist.length ? hist[hist.length - 1] : frame;
    gridAccesses(api.getLine(ran.line), names, envOf(ran)).forEach((x) => { (cur[x.name] || (cur[x.name] = new Set())).add(x.r + "," + x.c); });
    const done = doneSets(api.hist || [], frame);
    return {grids, cur, done, ext: gridExtent(grids, cur, done)};
  }

  function render(frame, hold) {
    const stage = $("anim-stage"), panel = $("anim-stage-panel");
    if (!stage || !panel) return;
    const {scalars, arrays, grids} = collect(frame);
    const treeStr = treeHtml(frame);
    panel.hidden = scalars.length + arrays.length + grids.length === 0 && !treeStr;
    if (panel.hidden) { stage.textContent = ""; return; }
    let html = '<div class="stg-vars">';
    scalars.forEach((v) => {
      const shown = hold && hold.vars && v.name in hold.vars ? hold.vars[v.name] : v.value;
      html += `<div class="stg-var ${typeClass(v.type)}${v.uninitialized ? " stg-un" : ""}" data-var="${esc(v.name)}" title="${esc(v.type || "")}"><span class="stg-name">${esc(v.name)}</span><span class="stg-val">${v.uninitialized ? "?" : esc(shortVal(shown))}</span></div>`;
    });
    html += "</div>";
    arrays.forEach((a) => {
      const holdCells = hold && hold.arrs && hold.arrs[a.name];
      const total = a.children.length, shown = Math.min(total, MAX_CELLS);
      html += `<div class="stg-arr" data-arr="${esc(a.name)}"><span class="stg-name">${esc(a.name)}</span><div class="stg-cells">`;
      for (let i = 0; i < shown; i++) {
        const val = holdCells && i in holdCells ? holdCells[i] : (a.children[i].value);
        const hidden = holdCells && holdCells.hideFrom !== undefined && i >= holdCells.hideFrom;
        html += `<div class="stg-cell${hidden ? " stg-hidden" : ""}" data-i="${i}"><b>${esc(shortVal(val))}</b><small>${i}</small></div>`;
      }
      if (total > shown) html += `<div class="stg-more">… +${total - shown}</div>`;
      html += "</div></div>";
    });
    const gs = gridState(frame);
    if (gs) {
      gs.grids.forEach((g) => { html += gridHtml(g, gs.ext, gs.cur, gs.done); });
      html += '<div class="stg-glegend"><i class="cur"></i> vàng: dòng code vừa chạm tới ô này <i class="done"></i> xanh: ô đã xử lý xong</div>';
    }
    stage.innerHTML = html + treeStr + '<div class="stg-layer" id="stg-layer"></div>';
  }

  // ----- Phân tích dòng code vừa chạy: biến nào là "đích", biến nào là "nguồn" -----
  function parseLine(text) {
    text = String(text || "").replace(/\/\/.*$/, "");
    const info = {text, input: /\b(cin\s*>>|scanf|getline|gets)\b/.test(text), operands: []};
    const eq = text.match(/(^|[^=!<>])(\+|-|\*|\/|%|<<|>>|&|\||\^)?=(?!=)/);
    let rhs = text;
    if (eq) {
      const at = text.indexOf(eq[0]) + eq[0].length;
      rhs = text.slice(at);
      info.compound = Boolean(eq[2]);
    } else {
      const call = text.match(/\(([^()]*(?:\([^()]*\)[^()]*)*)\)/);
      rhs = call ? call[1] : text;
    }
    rhs = rhs.replace(/;.*$/, "");
    const re = /\b([A-Za-z_]\w*)\b(?:\s*\[([^\]]*)\])?/g;
    let m;
    while ((m = re.exec(rhs))) {
      if (KEYWORDS.has(m[1])) continue;
      info.operands.push({name: m[1], index: m[2] === undefined ? null : m[2].trim()});
    }
    return info;
  }

  function evalIndex(expr, vals) {
    if (expr === null || expr === undefined || expr === "") return null;
    const m = expr.match(/^\s*([A-Za-z_]\w*|\d+)\s*(?:([+-])\s*([A-Za-z_]\w*|\d+))?\s*$/);
    if (!m) return null;
    const val = (t) => (/^\d+$/.test(t) ? Number(t) : (t in vals ? Number(vals[t]) : NaN));
    let r = val(m[1]);
    if (m[2]) r = m[2] === "+" ? r + val(m[3]) : r - val(m[3]);
    return Number.isInteger(r) ? r : null;
  }

  function rectIn(el, base) {
    const r = el.getBoundingClientRect();
    return {x: r.left - base.left, y: r.top - base.top, w: r.width, h: r.height};
  }

  function ghost(layer, text, from, to, opts) {
    const g = document.createElement("div");
    g.className = "stg-ghost" + (opts.cls ? " " + opts.cls : "");
    g.textContent = shortVal(text);
    layer.appendChild(g);
    const gw = 42, gh = 32;
    const fx = from.x + from.w / 2 - gw / 2, fy = from.y + from.h / 2 - gh / 2;
    const tx = to.x + to.w / 2 - gw / 2, ty = to.y + to.h / 2 - gh / 2;
    const lift = opts.lift || 0;
    const frames = [
      {transform: `translate(${fx}px,${fy}px) scale(.6)`, opacity: 0.2},
      {transform: `translate(${fx}px,${fy + lift * 0.3}px) scale(1.05)`, opacity: 1, offset: 0.15},
      {transform: `translate(${(fx + tx) / 2}px,${(fy + ty) / 2 + lift}px) scale(1.1)`, opacity: 1, offset: 0.55},
      {transform: `translate(${tx}px,${ty}px) scale(.85)`, opacity: 0.9},
    ];
    const anim = g.animate(frames, {duration: opts.duration, delay: opts.delay || 0, easing: "ease-in-out", fill: "both"});
    anim.onfinish = () => g.remove();
    return anim;
  }

  function pop(el) {
    if (!el) return;
    el.classList.remove("stg-pop");
    void el.offsetWidth;
    el.classList.add("stg-pop");
  }

  api.reset = function () { api.prev = null; api.hist = []; api.timers.forEach(clearTimeout); api.timers = []; };

  api.update = function (frame, opts) {
    opts = opts || {};
    api.hist = opts.hist || [];
    api.timers.forEach(clearTimeout);
    api.timers = [];
    const prev = api.prev;
    api.prev = frame;
    const can = api.enabled && !reduced() && prev && !opts.jump;
    if (!can) { render(frame); return; }

    const a = collect(prev), b = collect(frame);
    const prevVars = {};
    a.scalars.forEach((v) => { prevVars[v.name] = v.value; });
    const prevArr = {};
    a.arrays.forEach((v) => { prevArr[v.name] = v.children.map((c) => c.value); });

    // Tìm chỗ thay đổi.
    const scalarChanges = b.scalars.filter((v) => v.name in prevVars && prevVars[v.name] !== v.value && !v.uninitialized);
    const newScalars = b.scalars.filter((v) => !(v.name in prevVars));
    const arrChanges = [];
    b.arrays.forEach((v) => {
      const old = prevArr[v.name];
      if (!old) return;
      const cur = v.children.map((c) => c.value);
      const idx = [];
      for (let i = 0; i < Math.min(old.length, cur.length, MAX_CELLS); i++) if (old[i] !== cur[i]) idx.push(i);
      if (idx.length || old.length !== cur.length) arrChanges.push({name: v.name, old, cur, idx});
    });

    const hold = {vars: {}, arrs: {}};
    scalarChanges.forEach((v) => { hold.vars[v.name] = prevVars[v.name]; });
    arrChanges.forEach((c) => {
      const h = {};
      c.idx.forEach((i) => { h[i] = c.old[i]; });
      if (c.cur.length > c.old.length) h.hideFrom = c.old.length;
      hold.arrs[c.name] = h;
    });
    render(frame, hold);

    const stage = $("anim-stage"), layer = $("stg-layer");
    if (!stage || !layer) return;
    // Ô lưới đổi giá trị -> nảy lên một cái.
    const pg = gridMap(prev), cg = gridMap(frame);
    Object.keys(cg).forEach((n) => {
      const o = pg[n], c = cg[n];
      if (!o || o.r !== c.r || o.c !== c.c) return;
      c.rows.forEach((row, r) => row.forEach((val, cc) => {
        if (o.rows[r] && o.rows[r][cc] !== val) pop(stage.querySelector(`.stg-grid[data-grid="${CSS.escape(n)}"] td[data-r="${r}"][data-c="${cc}"]`));
      }));
    });
    const base = stage.getBoundingClientRect();
    const speed = api.getSpeed();
    const fast = speed < 200;
    const dur = Math.max(300, Math.min(700, speed * 0.7));
    if (fast) {
      render(frame);
      scalarChanges.forEach((v) => pop(stage.querySelector(`.stg-var[data-var="${CSS.escape(v.name)}"]`)));
      return;
    }

    // Dòng vừa thực thi: tiến -> dòng của frame trước; lùi -> dòng của frame hiện tại.
    const execLine = opts.back ? frame.line : prev.line;
    const info = parseLine(api.getLine(execLine));
    const prevVals = Object.assign({}, prevVars);
    const targets = new Set([...scalarChanges.map((v) => v.name), ...arrChanges.map((c) => c.name)]);

    const anchorFor = (op) => {
      if (op.index !== null) {
        const arr = stage.querySelector(`.stg-arr[data-arr="${CSS.escape(op.name)}"]`);
        if (arr) {
          const i = evalIndex(op.index, prevVals);
          const cell = i !== null ? arr.querySelector(`.stg-cell[data-i="${i}"]`) : null;
          return {el: cell || arr, text: cell ? (prevArr[op.name] || [])[i] : ""};
        }
        return null;
      }
      const el = stage.querySelector(`.stg-var[data-var="${CSS.escape(op.name)}"]`);
      if (el) return {el, text: prevVals[op.name]};
      return null;
    };

    let ghosts = 0;
    const fly = (src, dstEl, finalText, setter, delay) => {
      const to = rectIn(dstEl, base);
      let from;
      if (src) from = rectIn(src.el, base);
      else from = {x: to.x + to.w / 2 - 6, y: Math.max(-4, to.y - 70), w: 12, h: 12}; // rơi từ trên xuống
      const text = src && src.text !== "" && src.text !== undefined ? src.text : finalText;
      const sign = opts.back ? 1 : 1;
      const f = opts.back ? to : from, t = opts.back ? from : to;
      ghost(layer, opts.back ? finalText : text, f, t, {duration: dur, delay: delay || 0, lift: sign * -18});
      ghosts++;
      api.timers.push(setTimeout(() => { setter(); pop(dstEl); }, (delay || 0) + dur * 0.8));
    };

    // 1) Biến đơn thay đổi.
    scalarChanges.forEach((v) => {
      const el = stage.querySelector(`.stg-var[data-var="${CSS.escape(v.name)}"]`);
      if (!el) return;
      const srcs = [];
      info.operands.forEach((op) => {
        if (srcs.length >= 2 || (op.name === v.name && !info.compound) || (op.index === null && targets.has(op.name) && op.name !== v.name && false)) return;
        if (op.name === v.name) return;
        const anchor = anchorFor(op);
        if (anchor && !(anchor.el.classList.contains("stg-arr") && targets.has(op.name))) srcs.push(anchor);
      });
      const setter = () => { const s = el.querySelector(".stg-val"); if (s) s.textContent = shortVal(v.value); };
      if (info.input && !srcs.length) {
        fly({el: stage, text: "⌨"}, el, v.value, setter);
        return;
      }
      if (srcs.length) srcs.forEach((s, i) => fly(s, el, v.value, setter, i * 90));
      else {
        const d = Number(v.value) - Number(prevVars[v.name]);
        if (Number.isFinite(d) && d !== 0) {
          const to = rectIn(el, base);
          ghost(layer, (d > 0 ? "+" : "") + d, to, {x: to.x, y: to.y - 34, w: to.w, h: to.h}, {duration: dur, cls: "stg-delta", lift: -6});
        }
        api.timers.push(setTimeout(() => { setter(); pop(el); }, dur * 0.35));
      }
    });

    // 2) Mảng / vector thay đổi.
    arrChanges.forEach((c) => {
      const arrEl = stage.querySelector(`.stg-arr[data-arr="${CSS.escape(c.name)}"]`);
      if (!arrEl) return;
      const cell = (i) => arrEl.querySelector(`.stg-cell[data-i="${i}"]`);
      const setCell = (i, val) => { const e = cell(i); if (e) { e.querySelector("b").textContent = shortVal(val); pop(e); } };
      // swap: đúng hai ô đổi chỗ cho nhau
      if (c.idx.length === 2 && c.old[c.idx[0]] === c.cur[c.idx[1]] && c.old[c.idx[1]] === c.cur[c.idx[0]] && c.cur.length === c.old.length) {
        const [i, j] = c.idx, ci = cell(i), cj = cell(j);
        if (ci && cj) {
          ghost(layer, c.old[i], rectIn(ci, base), rectIn(cj, base), {duration: dur, lift: -30, cls: "stg-swap"});
          ghost(layer, c.old[j], rectIn(cj, base), rectIn(ci, base), {duration: dur, lift: 30, cls: "stg-swap"});
          ghosts += 2;
          api.timers.push(setTimeout(() => { setCell(i, c.cur[i]); setCell(j, c.cur[j]); }, dur * 0.8));
          return;
        }
      }
      if (c.cur.length > c.old.length) {
        // thêm phần tử (push_back): ô mới lớn dần, kèm giá trị bay vào
        const src = info.operands.map(anchorFor).find((x) => x && !(x.el.classList.contains("stg-arr")));
        for (let i = c.old.length; i < Math.min(c.cur.length, MAX_CELLS); i++) {
          const e = cell(i);
          if (!e) continue;
          e.classList.add("stg-hidden");
          const delay = (i - c.old.length) * 80;
          if (src) { ghost(layer, src.text !== undefined ? src.text : c.cur[i], rectIn(src.el, base), rectIn(e, base), {duration: dur, delay}); }
          api.timers.push(setTimeout(() => { e.classList.remove("stg-hidden"); e.querySelector("b").textContent = shortVal(c.cur[i]); e.classList.add("stg-grow"); }, delay + dur * (src ? 0.8 : 0.1)));
        }
        return;
      }
      c.idx.forEach((i, k) => {
        const e = cell(i);
        if (!e) return;
        const src = info.operands.map(anchorFor).find((x) => x && x.el !== e && (!x.el.classList.contains("stg-arr")));
        if (src) fly(src, e, c.cur[i], () => setCell(i, c.cur[i]), k * 80);
        else if (info.input) fly({el: stage, text: "⌨"}, e, c.cur[i], () => setCell(i, c.cur[i]), k * 80);
        else api.timers.push(setTimeout(() => setCell(i, c.cur[i]), dur * 0.3));
      });
    });

    // 3) Biến mới khai báo: hiện ra dần.
    newScalars.forEach((v) => {
      const el = stage.querySelector(`.stg-var[data-var="${CSS.escape(v.name)}"]`);
      if (el) el.classList.add("stg-new");
    });
  };

  window.cppflowAnim = api;
})();
