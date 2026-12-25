// v70: chấm code bằng test ví dụ của đề. Chỉ gọi /api/run (như nút Chạy), không tốn lượt AI.
(function cfTests() {
  const toggle = $("test-toggle"), panel = $("test-panel"), list = $("test-list"), run = $("test-run"), summary = $("test-summary");
  if (!toggle || !panel) return;
  const MAX = 8;
  let tests = [];
  try { tests = JSON.parse(localStorage.getItem("cf-tests") || "[]").slice(0, MAX).map((t) => ({input: String(t.input || ""), expected: String(t.expected || "")})); } catch (e) { tests = []; }
  if (!tests.length) tests = [{input: "", expected: ""}];
  const save = () => { try { localStorage.setItem("cf-tests", JSON.stringify(tests)); } catch (e) { /* trình duyệt chặn lưu */ } };
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  const button = (cls, text, onClick) => { const b = el("button", cls, text); b.type = "button"; b.addEventListener("click", onClick); return b; };
  // bỏ qua dấu cách cuối dòng và dòng trống ở cuối
  const clean = (text) => String(text).replace(/\r/g, "").split("\n").map((l) => l.trimEnd()).join("\n").replace(/\n+$/, "");
  let rows = [], running = false, version = 0;

  function stale() {
    version++;
    if (running) return;
    rows.forEach((r) => { r.result.textContent = ""; r.state.textContent = ""; r.box.classList.remove("pass", "fail"); });
    summary.textContent = "";
  }
  function useInput(input) {
    $("stdin").value = input;
    $("stdin").dispatchEvent(new Event("input", {bubbles: true}));
  }
  function render() {
    list.textContent = "";
    rows = tests.map((test, i) => {
      const box = el("div", "test-case"), head = el("div", "test-head"), state = el("span", "test-state"), result = el("div", "test-result");
      head.append(el("strong", "", `Test ${i + 1}`), state);
      if (tests.length > 1) head.append(button("text-button", "Xóa", () => { if (running) return; tests.splice(i, 1); save(); render(); summary.textContent = ""; }));
      const area = (key, label) => {
        const wrap = el("label", "test-field", label), t = el("textarea", "ai-input");
        t.rows = 3; t.spellcheck = false; t.maxLength = 20000; t.value = test[key];
        t.addEventListener("input", () => { test[key] = t.value; save(); stale(); });
        wrap.append(t); return wrap;
      };
      const grid = el("div", "test-grid");
      grid.append(area("input", "Input"), area("expected", "Output mong đợi"));
      box.append(head, grid, result);
      list.append(box);
      return {box, state, result};
    });
    $("test-add").hidden = tests.length >= MAX;
  }

  // máy chủ bận hoặc cả lớp chung mạng bấm dồn: đợi rồi tự thử lại
  async function runOnce(code, input) {
    for (let attempt = 0; ; attempt++) {
      const response = await fetch("/api/run", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({code, input})});
      const data = await response.json();
      if (!["busy", "rate_limit"].includes(data.kind) || attempt >= 6) return data;
      summary.textContent = "Máy chủ đang đông, đang đợi để thử lại…";
      await new Promise((r) => setTimeout(r, (data.kind === "rate_limit" ? 12 : 4 + attempt * 2) * 1000));
    }
  }

  function showFail(row, test, got, note) {
    row.box.classList.add("fail"); row.state.textContent = "❌ " + note;
    const compare = el("div", "test-grid");
    [["Mong đợi", test.expected], ["Code của bạn in ra", got]].forEach(([title, text]) => {
      const column = el("div", "test-field", title);
      column.append(el("pre", "test-output", text.slice(0, 3000) || "(không in gì)"));
      compare.append(column);
    });
    const actions = el("div", "test-actions");
    actions.append(button("share-button", "Debug với input này", () => { useInput(test.input); setView("debug"); }));
    if (window.cfAI && window.cfAI.enabled) actions.append(button("share-button", "Hỏi AI vì sao sai", () => {
      useInput(test.input);
      setView("run");
      window.cfAI.openPanel();
      $("ai-question").value = `Test sai. Input: ${test.input.slice(0, 120)} | Mong đợi: ${test.expected.slice(0, 80)} | Ra: ${got.slice(0, 80)}. Vì sao?`.slice(0, 400);
    }));
    row.result.append(compare, actions);
  }

  async function grade() {
    if (running) return;
    const code = $("code").value;
    if (!code.trim()) { summary.textContent = "Ô code đang trống."; return; }
    if (!tests.some((t) => t.expected.trim())) { summary.textContent = "Bạn điền input và output mong đợi trước nhé."; return; }
    stale();
    running = true; run.disabled = true;
    const started = version;
    let passed = 0, total = 0;
    try {
      for (let i = 0; i < tests.length; i++) {
        const test = {...tests[i]}, row = rows[i];
        if (!test.expected.trim()) { row.state.textContent = "bỏ qua (chưa có output)"; continue; }
        summary.textContent = `Đang chấm test ${i + 1}/${tests.length}…`;
        row.state.textContent = "đang chạy…";
        const data = await runOnce(code, test.input);
        const got = String(data.stdout || "");
        if (data.status !== "success") {
          const note = {compile: "Lỗi biên dịch", compile_timeout: "Biên dịch quá lâu", timeout: "Chạy quá thời gian", runtime: "Lỗi khi chạy", busy: "Máy chủ đang bận, bấm Chấm lại sau", rate_limit: "Bấm nhiều quá, đợi một phút"}[data.kind] || "Có lỗi";
          if (["busy", "rate_limit"].includes(data.kind)) { row.state.textContent = note; summary.textContent = note + "."; return; }
          total++;
          showFail(row, test, got, note);
          if (data.stderr) row.result.prepend(el("pre", "test-output", data.stderr.slice(0, 2000)));
          if (data.kind === "compile") { summary.textContent = "Code chưa biên dịch được, sửa lỗi rồi chấm lại."; return; }
          continue;
        }
        total++;
        if (clean(got) === clean(test.expected)) { passed++; row.box.classList.add("pass"); row.state.textContent = "✅ Đúng"; }
        else showFail(row, test, got, "Sai");
      }
      summary.textContent = passed === total ? `Đúng ${passed}/${total} test. Đúng test ví dụ chưa chắc đúng hết, nhớ thử trường hợp đặc biệt.` : `Đúng ${passed}/${total} test.`;
      if (version !== started) summary.textContent += " (Code hoặc test vừa đổi, bấm Chấm lại.)";
    } catch (e) {
      summary.textContent = "Không kết nối được máy chủ. Bạn thử lại nhé.";
    } finally {
      running = false; run.disabled = false;
    }
  }

  toggle.addEventListener("click", () => {
    panel.hidden = !panel.hidden;
    if (panel.hidden) return;
    $("ai-panel").hidden = true;
    if (window.innerWidth < 900) panel.scrollIntoView({block: "start", behavior: "smooth"}); else panel.parentElement.scrollTop = 0;
  });
  $("ai-toggle").addEventListener("click", () => { if (!$("ai-panel").hidden) panel.hidden = true; });
  $("test-close").addEventListener("click", () => { panel.hidden = true; });
  $("test-add").addEventListener("click", () => { if (running || tests.length >= MAX) return; tests.push({input: "", expected: ""}); save(); render(); summary.textContent = ""; });
  run.addEventListener("click", grade);
  $("code").addEventListener("input", stale);
  render();
})();
