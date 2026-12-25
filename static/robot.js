// v68: robot 3D biết bay lơ lửng; bấm vào để hỏi AI theo đề bài. Dùng window.cfAI (khai báo trong app.js).
(function cfRobot() {
  let started = false;
  const start = () => { if (!started && window.cfAI && window.cfAI.enabled) { started = true; build(); } };
  document.addEventListener("cf-ai-ready", start);
  start();

  function build() {
    const el = (tag, cls, text) => { const n = document.createElement(tag); n.className = cls; if (text) n.textContent = text; return n; };
    const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } };
    const root = el("div", "robot"), body = el("button", "robot-body"), hide = el("button", "robot-hide", "×");
    const show = el("button", "robot-show", "Gọi robot");
    const bubble = el("div", "robot-bubble"), say = el("div", "robot-say"), form = el("form", "robot-form");
    const input = el("input", "robot-input"), send = el("button", "robot-send", "Hỏi");
    const tools = el("div", "robot-tools"), openProblem = el("button", "robot-link", "Dán đề bài"), close = el("button", "robot-link", "Đóng");
    body.type = hide.type = show.type = openProblem.type = close.type = "button";
    body.setAttribute("aria-label", "Hỏi robot AI"); hide.setAttribute("aria-label", "Ẩn robot"); hide.title = "Ẩn robot";
    bubble.setAttribute("role", "dialog"); bubble.setAttribute("aria-label", "Trò chuyện với robot"); say.setAttribute("aria-live", "polite");
    input.maxLength = 400; input.placeholder = "Hỏi tui về bài này đi..."; input.setAttribute("aria-label", "Câu hỏi cho robot"); input.autocomplete = "off";
    form.append(input, send); tools.append(openProblem, close); // trò chơi với robot: không tốn lượt AI
    const play = el("div", "robot-play");
    const LINES = ["Hihi, nhột quá à!", "Code lỗi hả? Bình tĩnh, mình đọc từng dòng nha.", "Nhớ thử với n = 1 đó, hay sai lắm!",
      "Mảng 2 chiều thì coi chừng ra ngoài biên nha.", "Bạn giỏi lắm, ráng thêm chút nữa!", "Ngồi lâu rồi đó, uống miếng nước đi.", "Số to quá thì nhớ dùng long long nha."];
    [["laugh", "Cười"], ["jump", "Nhảy"], ["fly", "Bay"], ["chat", "Nói chuyện"]].forEach(([name, label]) => {
      const b = el("button", "robot-chip", label);
      b.type = "button";
      b.addEventListener("click", () => act(name));
      play.append(b);
    });
    const voiceButton = el("button", "robot-chip", "Đọc to: tắt");
    voiceButton.type = "button"; voiceButton.hidden = true;
    play.append(voiceButton);
    bubble.append(say, play, form, tools);
    root.append(body, hide); bubble.hidden = true;
    document.body.append(root, bubble, show);

    const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const state = {open: false, hover: false, talking: false, thinking: false, away: store("cf-robot-off") === "1"};
    let acting = null, turn = 0, line = 0, x = 0, y = 0, clock = 0, typing = 0, model = null, mouseX = 0, mouseY = 0;

    // đọc to bằng giọng tiếng Việt có sẵn trong máy (không phải máy nào cũng có)
    const voices = window.speechSynthesis;
    let voice = null, loud = false;
    const findVoice = () => { voice = voices.getVoices().find((v) => /^vi/i.test(v.lang)) || null; voiceButton.hidden = !voice; };
    if (voices) { findVoice(); voices.addEventListener("voiceschanged", findVoice); }
    const hush = () => { if (voices) voices.cancel(); };
    voiceButton.addEventListener("click", () => { loud = !loud; voiceButton.textContent = `Đọc to: ${loud ? "bật" : "tắt"}`; if (!loud) hush(); });
    function readAloud() {
      if (!loud || !voice) return;
      hush();
      const copy = say.cloneNode(true);
      copy.querySelectorAll("pre").forEach((n) => n.remove()); // không đọc code
      const u = new SpeechSynthesisUtterance(copy.textContent.slice(0, 600));
      u.voice = voice; u.lang = voice.lang; u.pitch = 1.5;
      voices.speak(u);
    }
    const LENGTH = {laugh: 1.6, jump: 1.2, fly: 3.2};
    function act(name) {
      if (name === "chat") { speak(LINES[line++ % LINES.length]); return; }
      if (name === "laugh") speak("Hahaha, vui quá!");
      acting = {name, start: performance.now() / 1000};
    }
    // độ lệch vị trí khi đang nhảy / bay
    function offset(now) {
      if (!acting || calm) return [0, 0];
      const p = (now - acting.start) / LENGTH[acting.name];
      if (p >= 1) return [0, 0];
      if (acting.name === "jump") return [0, -Math.abs(Math.sin(p * Math.PI * 2)) * 55 * (p < 0.5 ? 1 : 0.55)];
      if (acting.name === "fly") return [Math.sin(p * Math.PI * 2) * 90, -Math.sin(p * Math.PI) * Math.min(220, innerHeight * 0.35)];
      return [0, 0];
    }

    function greet() {
      say.textContent = window.cfAI.hasProblem()
        ? "Chào bạn! Bạn đang kẹt chỗ nào trong bài này?"
        : "Chào bạn! Dán đề bài trước để tui trả lời đúng trọng tâm nhé.";
    }
    function setOpen(open) {
      state.open = open; bubble.hidden = !open;
      if (open) { if (!say.textContent) greet(); openProblem.hidden = false; place(); if (matchMedia("(pointer: fine)").matches) input.focus({preventScroll: true}); }
      else { stopTyping(); hush(); }
    }
    function stopTyping() { if (typing) clearInterval(typing); typing = 0; state.talking = false; }
    // chữ hiện dần, miệng robot mấp máy theo
    function speak(html) {
      stopTyping();
      say.innerHTML = html;
      say.scrollTop = 0;
      readAloud();
      if (calm) return;
      const walker = document.createTreeWalker(say, NodeFilter.SHOW_TEXT), parts = [];
      while (walker.nextNode()) parts.push([walker.currentNode, walker.currentNode.data]);
      parts.forEach(([node]) => { node.data = ""; });
      const total = parts.reduce((n, p) => n + p[1].length, 0), step = Math.max(2, Math.ceil(total / 250));
      let part = 0, at = 0;
      state.talking = true;
      typing = setInterval(() => {
        at += step;
        while (part < parts.length && at >= parts[part][1].length) { parts[part][0].data = parts[part][1]; at -= parts[part][1].length; part++; }
        if (part >= parts.length) { stopTyping(); return; }
        parts[part][0].data = parts[part][1].slice(0, at);
      }, 30);
      say.onclick = () => { if (!typing) return; parts.forEach(([node, text]) => { node.data = text; }); stopTyping(); };
    }

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const text = input.value.trim();
      if (!text || state.thinking) return;
      stopTyping();
      state.thinking = true; send.disabled = true;
      say.textContent = "Để tui nghĩ chút nha... (10–30 giây)";
      const reply = await window.cfAI.ask(text);
      state.thinking = false; send.disabled = false;
      if (reply.ok) { input.value = ""; speak(reply.html); } else say.textContent = reply.message;
    });
    openProblem.addEventListener("click", () => { setOpen(false); window.cfAI.openPanel(); });
    close.addEventListener("click", () => setOpen(false));
    // bấm lần đầu: mở khung hỏi và chào; bấm tiếp: cười, nhảy, bay, nói (đóng bằng nút Đóng hoặc Esc)
    body.addEventListener("click", () => {
      if (!state.open) { setOpen(true); act("jump"); }
      else act(["laugh", "fly", "chat", "jump"][turn++ % 4]);
    });
    body.addEventListener("pointerenter", () => { state.hover = true; });
    body.addEventListener("pointerleave", () => { state.hover = false; });
    hide.addEventListener("click", () => { state.away = true; store("cf-robot-off", "1"); setOpen(false); });
    show.addEventListener("click", () => { state.away = false; store("cf-robot-off", "0"); });
    bubble.addEventListener("keydown", (event) => { if (event.key === "Escape") setOpen(false); });
    addEventListener("pointermove", (event) => { mouseX = event.clientX; mouseY = event.clientY; }, {passive: true});

    // vị trí: máy tính thì đi qua lại ở góc dưới bên trái vùng code; điện thoại thì đứng góc phải, chỉ nhấp nhô
    function place() {
      const narrow = innerWidth < 900, w = root.offsetWidth || 88, h = root.offsetHeight || 102;
      let left, bottom;
      if (narrow) { left = innerWidth - w - 6; bottom = 64 + (calm ? 0 : Math.sin(clock * 1.4) * 6); }
      else {
        const span = Math.max(0, Math.min(innerWidth * 0.42, 620) - 80);
        left = 80 + (calm ? 0 : (Math.sin(clock * 0.22) * 0.5 + 0.5) * span);
        bottom = 36 + (calm ? 0 : (Math.sin(clock * 0.9) * 0.5 + 0.5) * 46);
      }
      x = left; y = innerHeight - bottom - h;
      const [dx, dy] = offset(performance.now() / 1000);
      const rx = Math.max(0, Math.min(innerWidth - w, x + dx)), ry = Math.max(0, y + dy);
      root.style.transform = `translate(${Math.round(rx)}px, ${Math.round(ry)}px)`;
      if (!bubble.hidden) {
        const bw = bubble.offsetWidth, bh = bubble.offsetHeight;
        const bx = Math.max(8, Math.min(innerWidth - bw - 8, x + w / 2 - bw / 2));
        const by = Math.max(8, y - bh - 4);
        bubble.style.transform = `translate(${Math.round(bx)}px, ${Math.round(by)}px)`;
      }
    }

    let last = 0, walk = 0;
    function frame(now) {
      requestAnimationFrame(frame);
      if (now - last < 33) return; // ~30 khung/giây cho nhẹ máy
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      const forum = document.getElementById("forum"), work = document.getElementById("workspace");
      const elsewhere = (forum && !forum.hidden) || (work && work.dataset.view === "stress");
      const panel = document.getElementById("ai-panel");
      const tests = document.getElementById("test-panel");
      const covering = innerWidth < 900 && !state.open && ((panel && !panel.hidden) || (tests && !tests.hidden)); // điện thoại: đừng che nút trong khung
      root.hidden = state.away || elsewhere || covering;
      show.hidden = !state.away || elsewhere;
      if (root.hidden) { bubble.hidden = true; return; }
      bubble.hidden = !state.open;
      if (!state.open && !state.hover) walk += dt; // đang rê chuột hoặc đang hỏi thì đứng yên cho dễ bấm
      clock = walk;
      place();
      if (model) model.draw(now / 1000, state, (mouseX - x - 44) / innerWidth, (mouseY - y - 40) / innerHeight, acting && now / 1000 - acting.start < LENGTH[acting.name] ? acting : null);
    }
    requestAnimationFrame(frame);

    const script = document.createElement("script");
    script.src = "/static/vendor/three.min.js?v=149";
    script.onload = () => { try { model = makeModel(body); } catch (e) { body.textContent = "🤖"; } };
    script.onerror = () => { body.textContent = "🤖"; };
    document.head.appendChild(script);
  }

  function makeModel(host) {
    const T = window.THREE;
    const renderer = new T.WebGLRenderer({antialias: true, alpha: true});
    renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
    renderer.setSize(130, 150, false);
    renderer.outputEncoding = T.sRGBEncoding;
    host.appendChild(renderer.domElement);
    const scene = new T.Scene(), camera = new T.PerspectiveCamera(30, 130 / 150, 0.1, 50);
    camera.position.set(0, 0.1, 7.4);
    scene.add(new T.HemisphereLight(0xffffff, 0x445577, 0.85));
    const sun = new T.DirectionalLight(0xffffff, 0.55);
    sun.position.set(2, 3, 4);
    scene.add(sun);

    const white = new T.MeshStandardMaterial({color: 0xf3f6ff, roughness: 0.35});
    const blue = new T.MeshStandardMaterial({color: 0x4aa8ff, roughness: 0.4});
    const glow = new T.MeshStandardMaterial({color: 0xffd86b, emissive: 0xffb300, emissiveIntensity: 0.6});
    const ball = (r, material, parent, px, py, pz, sx = 1, sy = 1, sz = 1) => {
      const mesh = new T.Mesh(new T.SphereGeometry(r, 32, 24), material);
      mesh.position.set(px, py, pz); mesh.scale.set(sx, sy, sz); parent.add(mesh); return mesh;
    };

    const robot = new T.Group(), head = new T.Group();
    scene.add(robot); robot.add(head);
    head.position.y = 0.45;
    ball(1, white, head, 0, 0, 0, 1.18, 0.98, 1.02);
    ball(0.26, blue, head, -1.17, 0, 0, 0.6, 1, 1);
    ball(0.26, blue, head, 1.17, 0, 0, 0.6, 1, 1);
    const stick = new T.Mesh(new T.CylinderGeometry(0.035, 0.035, 0.36, 12), blue);
    stick.position.set(0, 1.1, 0); head.add(stick);
    const tip = ball(0.14, glow, head, 0, 1.33, 0);

    // mặt là một màn hình cong, vẽ bằng canvas 2D
    const paper = document.createElement("canvas");
    paper.width = 256; paper.height = 180;
    const g = paper.getContext("2d");
    const texture = new T.CanvasTexture(paper);
    texture.encoding = T.sRGBEncoding;
    const face = new T.Mesh(new T.SphereGeometry(1.012, 40, 30, Math.PI / 2 - 0.82, 1.64, Math.PI / 2 - 0.57, 1.18),
      new T.MeshBasicMaterial({map: texture, transparent: true}));
    face.scale.set(1.18, 0.98, 1.02);
    head.add(face);

    const torso = ball(0.55, white, robot, 0, -0.92, 0, 1, 1.05, 0.9);
    ball(0.16, blue, torso, 0, 0.03, 0.5, 1, 1, 0.5);
    const arm = (side) => {
      const pivot = new T.Group();
      pivot.position.set(side * 0.56, -0.72, 0);
      ball(0.15, blue, pivot, side * 0.14, -0.22, 0, 1, 1.9, 1);
      robot.add(pivot); return pivot;
    };
    const left = arm(-1), right = arm(1);
    const ring = new T.Mesh(new T.TorusGeometry(0.34, 0.06, 12, 36), new T.MeshBasicMaterial({color: 0x6fe3ff, transparent: true, opacity: 0.75}));
    ring.rotation.x = Math.PI / 2; ring.position.y = -1.65; robot.add(ring);

    let drawn = "";
    function drawFace(blink, mouth, thinking, happy) {
      const key = `${blink}|${mouth}|${thinking}|${happy}`;
      if (key === drawn) return;
      drawn = key;
      g.clearRect(0, 0, 256, 180);
      g.fillStyle = "#14203a";
      g.beginPath();
      g.moveTo(62, 6); g.arcTo(250, 6, 250, 174, 58); g.arcTo(250, 174, 6, 174, 58); g.arcTo(6, 174, 6, 6, 58); g.arcTo(6, 6, 250, 6, 58);
      g.fill();
      g.fillStyle = g.strokeStyle = "#7ff0ff"; g.lineWidth = 9; g.lineCap = "round";
      [78, 178].forEach((ex) => {
        if (happy) { g.beginPath(); g.arc(ex, 80, 20, Math.PI * 1.1, Math.PI * 1.9); g.stroke(); return; }
        g.beginPath();
        g.ellipse(ex + (thinking ? 9 : 0), thinking ? 64 : 72, 18, blink ? 3 : 25, 0, 0, Math.PI * 2);
        g.fill();
        if (!blink) { g.fillStyle = "#fff"; g.beginPath(); g.arc(ex + 7 + (thinking ? 9 : 0), thinking ? 54 : 62, 6, 0, Math.PI * 2); g.fill(); g.fillStyle = "#7ff0ff"; }
      });
      g.fillStyle = "rgba(255,120,170,.75)";
      [46, 210].forEach((cx) => { g.beginPath(); g.ellipse(cx, 116, 19, 11, 0, 0, Math.PI * 2); g.fill(); });
      g.fillStyle = "#7ff0ff";
      if (mouth > 0) { g.beginPath(); g.ellipse(128, 128, 13 + mouth * 3, 5 + mouth * 7, 0, 0, Math.PI * 2); g.fill(); }
      else if (thinking) { g.beginPath(); g.arc(128, 128, 8, 0, Math.PI * 2); g.stroke(); }
      else { g.beginPath(); g.arc(128, 116, 22, Math.PI * 0.2, Math.PI * 0.8); g.stroke(); }
      texture.needsUpdate = true;
    }

    return {
      draw(t, state, lookX, lookY, acting) {
        const laughing = acting && acting.name === "laugh", flying = acting && acting.name === "fly";
        const spin = flying ? Math.min(1, (t - acting.start) / 3.2) : 0;
        robot.rotation.y = spin * Math.PI * 4;
        robot.rotation.z = laughing ? Math.sin(t * 22) * 0.12 : 0;
        const clamp = (v) => Math.max(-0.45, Math.min(0.45, v));
        robot.position.y = Math.sin(t * 2) * 0.06;
        head.rotation.y += (clamp(lookX) - head.rotation.y) * 0.15;
        head.rotation.x += (clamp(lookY) * 0.6 - head.rotation.x) * 0.15;
        head.rotation.z = state.thinking ? Math.sin(t * 2.5) * 0.14 : 0;
        left.rotation.z = -0.15 - Math.abs(Math.sin(t * 2)) * 0.12;
        right.rotation.z = state.hover ? 2.2 + Math.sin(t * 9) * 0.35 : 0.15 + Math.abs(Math.sin(t * 2)) * 0.12;
        tip.scale.setScalar(state.thinking ? 1 + Math.abs(Math.sin(t * 7)) * 0.45 : 1);
        ring.scale.setScalar(flying ? 1.5 + Math.sin(t * 20) * 0.3 : 1 + Math.sin(t * 4) * 0.1);
        if (flying || (acting && acting.name === "jump")) { left.rotation.z = -2.2; right.rotation.z = 2.2; }
        const mouth = laughing ? 3 : state.talking ? [1, 3, 2, 0, 2, 3, 1, 2][Math.floor(t * 11) % 8] : 0;
        drawFace(t % 4 < 0.14, mouth, state.thinking, (laughing || flying || state.hover) && !state.thinking && (laughing || !state.talking));
        renderer.render(scene, camera);
      },
    };
  }
})();
