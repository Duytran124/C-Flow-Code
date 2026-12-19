// Sân khấu animation cho Debug: biến là các khối, giá trị "bay" từ khối này sang khối khác khi dòng code chạy.
(function () {
  const KEYWORDS = new Set(["int", "long", "short", "char", "bool", "double", "float", "unsigned", "signed", "auto", "const", "for", "while", "if", "else", "return", "cin", "cout", "endl", "std", "string", "vector", "size", "push_back", "pop_back", "begin", "end", "true", "false", "sizeof", "min", "max", "swap", "abs"]);
  const MAX_SCALARS = 12, MAX_ARRAYS = 4, MAX_CELLS = 20;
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
  const isScalar = (v) => v && !v.ds && !v.arrayLike && !(v.children && v.children.length) && /^(const\s+)?(unsigned\s+|signed\s+)?(short|int|long|float|double|char|bool|size_t|int\d+_t|uint\d+_t|std::string|string)/.test(String(v.type || ""));
  const isArr = (v) => v && !v.ds && v.arrayLike && Array.isArray(v.children) && v.children.length > 0 && v.children.length <= 200 &&
    v.children.every((c) => !(c.children && c.children.length));
  const shortVal = (s) => { s = String(s == null ? "" : s); return s.length > 9 ? s.slice(0, 8) + "…" : s; };

  function collect(frame) {
    const scalars = [], arrays = [];
    ((frame && frame.variables) || []).forEach((v) => {
      if (isArr(v)) { if (arrays.length < MAX_ARRAYS) arrays.push(v); }
      else if (isScalar(v) && scalars.length < MAX_SCALARS) scalars.push(v);
    });
    return {scalars, arrays};
  }

  function render(frame, hold) {
    const stage = $("anim-stage"), panel = $("anim-stage-panel");
    if (!stage || !panel) return;
    const {scalars, arrays} = collect(frame);
    panel.hidden = scalars.length + arrays.length === 0;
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
    stage.innerHTML = html + '<div class="stg-layer" id="stg-layer"></div>';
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

  api.reset = function () { api.prev = null; api.timers.forEach(clearTimeout); api.timers = []; };

  api.update = function (frame, opts) {
    opts = opts || {};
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
