// 6번 페이지: 펜 패드 — 태블릿 펜을 PC의 펜 입력으로(와콤 펜 태블릿처럼 PC 모니터를 보며 그린다)
// 패드 전체가 고른 모니터 전체에 대응한다(절대 좌표). 필압·기울기·옆 버튼을 보낸다. 손바닥(손가락 터치)은 무시.
// 보내는 방식: 움직임을 모았다가 요청 하나씩(앞 요청이 끝나면 바로 다음 묶음). 펜이 닿아 있는 동안은 0.12초마다 신호.
// 배경: 고른 모니터의 화면을 받자마자 다음 장을 받아 깐다(바뀐 게 없으면 서버가 204). 그림은 메모리(blob URL)에만.
// 펜 입력은 PC가 집 네트워크(공유기로 구분)에 있을 때만 켜진다. 등록은 PC 화면에서만.
(function () {
  const KEY = "dd_pen";
  const saved = (() => { try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (_) { return {}; } })();
  const S = {
    mon: Number.isInteger(saved.mon) ? saved.mon : 0,
    touch: !!saved.touch,          // 손가락도 입력(펜이 없는 태블릿용, 필압 없음)
    scr: saved.scr !== false,      // PC 화면을 배경으로 보기(기본 켬)
    fast: !!saved.fast,            // 화면 '빠름'(절반 해상도·빠른 축소) / '선명'(원래 해상도)
    frame: { url: "", sig: null, gen: 0, fails: 0, shown: [] },
    st: null,                      // /api/pen 상태
    active: false,
    q: [], inflight: false, rtt: 0, lastPush: 0, last: null, lastReal: 0,
    pid: null, con: false, rng: false, off: false, err: "",
    ink: [], raf: 0, hover: null, hb: 0,
  };
  const save = () => localStorage.setItem(KEY, JSON.stringify({ mon: S.mon, touch: S.touch, scr: S.scr, fast: S.fast }));
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const F_RANGE = 1, F_CONTACT = 2, F_BARREL = 4, F_ERASER = 8;

  function mount(sec) {
    sec.innerHTML = `
      <div class="pn">
        <section class="card pn-bar">
          <h2>펜 패드</h2>
          <span class="pn-state" id="pnState">확인 중…</span>
          <div class="pn-seg" id="pnMon" role="group" aria-label="모니터"></div>
          <label class="pn-chk"><input type="checkbox" id="pnScr"> PC 화면 보기</label>
          <div class="pn-seg" id="pnRes" role="group" aria-label="화면 품질"><button type="button" data-fast="0">선명</button><button type="button" data-fast="1">빠름</button></div>
          <span class="pn-fps" id="pnFps"></span>
          <label class="pn-chk"><input type="checkbox" id="pnTouch"> 손가락도 입력</label>
          <span class="sp"></span>
          <button type="button" class="pn-btn" id="pnFull">전체 화면</button>
          <button type="button" class="pn-btn pri" id="pnHome" hidden>이 네트워크를 집으로 등록</button>
          <button type="button" class="pn-btn pri" id="pnPower" hidden></button>
        </section>
        <div class="pn-pad noswipe" id="pnPad">
          <div class="pn-area" id="pnArea"><img id="pnImg" alt="" draggable="false" hidden><canvas id="pnInk"></canvas><div class="pn-msg" id="pnMsg"></div></div>
        </div>
      </div>`;
    $("pnTouch").checked = S.touch;
    $("pnTouch").onchange = (e) => { S.touch = e.target.checked; save(); };
    $("pnScr").checked = S.scr;
    $("pnScr").onchange = (e) => { S.scr = e.target.checked; save(); if (!S.scr) clearFrame(); paint(); };
    sec.querySelectorAll("#pnRes button").forEach(b => b.onclick = () => { S.fast = b.dataset.fast === "1"; save(); S.frame.sig = null; paint(); });
    $("pnFull").onclick = toggleFull;
    $("pnPower").onclick = power;
    $("pnHome").onclick = registerHome;
    const pad = $("pnPad");
    pad.addEventListener("pointerdown", onDown);
    pad.addEventListener("pointermove", onMove);
    pad.addEventListener("pointerup", onUp);
    pad.addEventListener("pointercancel", onUp);
    pad.addEventListener("pointerleave", onLeave);
    pad.addEventListener("lostpointercapture", (e) => { if (e.pointerId === S.pid && S.con) onUp(e); });   // up 없이 캡처만 잃어도 떼기
    pad.addEventListener("contextmenu", (e) => e.preventDefault());
    new ResizeObserver(fitArea).observe(pad);
    document.addEventListener("fullscreenchange", () => { $("pnFull").textContent = document.fullscreenElement ? "전체 화면 끝" : "전체 화면"; });
  }

  // ---------- 패드 영역: 고른 모니터와 같은 가로세로 비율로 ----------
  function curMon() {
    const ms = S.st?.monitors || [];
    return ms[S.mon] || ms[0] || { width: 16, height: 9 };
  }
  function fitArea() {
    const pad = $("pnPad"), area = $("pnArea"); if (!pad || !area) return;
    const m = curMon(), ar = m.width / m.height;
    const W = pad.clientWidth, H = pad.clientHeight;
    let w = W, h = W / ar;
    if (h > H) { h = H; w = H * ar; }
    area.style.width = Math.floor(w) + "px"; area.style.height = Math.floor(h) + "px";
    const c = $("pnInk"), dpr = window.devicePixelRatio || 1;
    c.width = Math.floor(w * dpr); c.height = Math.floor(h * dpr);
    drawInk();
  }

  // ---------- 입력 ----------
  const allow = (e) => e.pointerType === "pen" || (S.touch && e.pointerType === "touch" && e.isPrimary);
  function point(e, f) {
    const r = $("pnArea").getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    const y = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
    const pen = e.pointerType === "pen";
    const p = f & F_CONTACT ? (pen ? e.pressure : 0.5) : 0;
    return [+x.toFixed(5), +y.toFixed(5), +p.toFixed(3), pen ? Math.round(e.tiltX || 0) : 0, pen ? Math.round(e.tiltY || 0) : 0, f];
  }
  function flags(e) {
    const b = e.buttons || 0;
    return (S.rng ? F_RANGE : 0) | (S.con ? F_CONTACT : 0) | (b & 2 ? F_BARREL : 0) | (b & 32 || e.button === 5 ? F_ERASER : 0);
  }
  function push(ev) {
    if (S.off) return;   // 꺼져 있는 동안의 움직임은 쌓지 않는다(다시 켤 때 옛 획이 PC에 재생되지 않게)
    S.q.push(ev); S.last = ev; S.lastPush = performance.now();
    if (S.q.length > 512) S.q.splice(0, S.q.length - 512);   // 연결이 막혀 쌓이면 오래된 것부터 버림
    flush();
  }
  function onDown(e) {
    if (!allow(e) || (S.con && e.pointerId !== S.pid)) return;
    e.preventDefault(); S.lastReal = performance.now();
    try { $("pnPad").setPointerCapture(e.pointerId); } catch (_) {}
    S.pid = e.pointerId; S.con = true; S.rng = true;
    const ev = point(e, flags(e)); push(ev); ink(ev, true);
  }
  function onMove(e) {
    if (!allow(e) || (S.con && e.pointerId !== S.pid)) return;
    if (!S.con && e.pointerType === "touch") return;   // 손가락은 떠 있는 상태가 없다
    S.rng = true; S.lastReal = performance.now();
    const list = e.getCoalescedEvents ? e.getCoalescedEvents() : [];
    for (const c of (list.length ? list : [e])) { const ev = point(c, flags(e)); push(ev); if (S.con) ink(ev); }
    S.hover = S.last; if (!S.raf) S.raf = requestAnimationFrame(drawInk);   // 펜 끝 위치 점(닿아 있을 때도)
  }
  function onUp(e) {
    if (e.pointerId !== S.pid || !S.con) return;
    S.con = false;
    push(point(e, flags(e)));
    if (e.pointerType === "touch" || e.type === "pointercancel") leave();
    S.pid = null;
  }
  function onLeave(e) {
    if (S.con || !allow(e)) return;
    leave();
  }
  function leave() {
    if (!S.rng && !S.con) return;
    S.rng = false; S.con = false; S.hover = null;
    push(S.last ? [S.last[0], S.last[1], 0, 0, 0, 0] : [0.5, 0.5, 0, 0, 0, 0]);
    drawInk();
  }
  // 펜을 대고 가만히 있으면 움직임 이벤트가 오지 않는다 → 서버가 '끊김'으로 보고 떼지 않게 신호를 이어 보낸다.
  // 띄운 채(호버) 1.5초 동안 아무 움직임이 없으면 펜이 멀어진 것으로 본다(범위를 벗어날 때 이벤트가 안 오는 기기 대비).
  function heartbeat() {
    if (!S.active || !S.last) return;
    const now = performance.now();
    if (S.con) { if (now - S.lastPush > 120) push([...S.last.slice(0, 5), S.last[5] | F_RANGE | F_CONTACT]); }
    else if (S.rng && now - S.lastReal > 1500) leave();
  }

  async function flush() {
    if (S.inflight || !S.q.length || S.off) return;
    const ev = S.q.splice(0, 128);
    S.inflight = true;
    const t0 = performance.now();
    const r = await api("/api/pen/input", { mon: S.mon, ev });
    S.inflight = false;
    S.rtt = Math.round(performance.now() - t0);
    if (r.status === 403 && r.data.off) { S.off = true; S.q = []; if (S.st) S.st.on = false; paint(); return; }
    S.err = r.ok ? (r.data.failed ? r.data.error || "" : "") : (r.data.error || "보내지 못했습니다");
    paintState();
    if (S.q.length) flush();
  }

  // ---------- 패드 위 표시(PC 화면이 주 화면이고, 이건 감각 확인용) ----------
  function ink(ev, start) {
    if (!start && S.ink.length) {
      const prev = S.ink[S.ink.length - 1];
      S.ink.push({ x0: prev.x1, y0: prev.y1, x1: ev[0], y1: ev[1], p: ev[2], t: performance.now() });
    } else S.ink.push({ x0: ev[0], y0: ev[1], x1: ev[0], y1: ev[1], p: ev[2], t: performance.now(), start: true });
    if (!S.raf) S.raf = requestAnimationFrame(drawInk);
  }
  function drawInk() {
    S.raf = 0;
    const c = $("pnInk"); if (!c) return;
    const g = c.getContext("2d"), W = c.width, H = c.height, now = performance.now(), LIFE = 1200;
    g.clearRect(0, 0, W, H);
    S.ink = S.ink.filter(s => now - s.t < LIFE);
    g.lineCap = "round";
    for (const s of S.ink) {
      g.strokeStyle = `rgba(125,211,252,${(1 - (now - s.t) / LIFE).toFixed(3)})`;
      g.lineWidth = (1 + s.p * 5) * (window.devicePixelRatio || 1);
      g.beginPath(); g.moveTo(s.x0 * W, s.y0 * H); g.lineTo(s.x1 * W, s.y1 * H); g.stroke();
    }
    if (S.hover) {   // 펜 끝 위치(화면 그림 위에서도 보이게 흰 점 + 어두운 테두리)
      const d = window.devicePixelRatio || 1;
      g.lineWidth = 2 * d; g.strokeStyle = "rgba(0,0,0,.75)"; g.fillStyle = "rgba(255,255,255,.9)";
      g.beginPath(); g.arc(S.hover[0] * W, S.hover[1] * H, 5 * d, 0, 7); g.fill(); g.stroke();
    }
    if (S.ink.length) S.raf = requestAnimationFrame(drawInk);
  }

  // ---------- 상태 ----------
  function paintState() {
    const st = S.st, el2 = $("pnState"); if (!el2) return;
    let t, cls = "";
    if (!st) { t = "서버 확인 중…"; }
    else if (!st.supported) { t = st.error || "이 PC에서는 쓸 수 없습니다"; cls = "bad"; }
    else if (!st.on) { t = away(st) ? "꺼짐 · 집 네트워크 아님" : "꺼짐"; cls = "off"; }
    else if (S.err) { t = S.err; cls = "bad"; }
    else if (S.con || S.rng) { t = `PC에 전달 중 · ${S.rtt}ms`; cls = "live"; }
    else t = "켜짐 · 펜을 대 보세요";
    el2.textContent = t; el2.className = "pn-state " + cls;
  }
  const away = (st) => !!(st && st.home_only && st.at_home === false);
  function paint() {
    const st = S.st;
    paintState();
    const ms = st?.monitors || [];
    const seg = $("pnMon");
    const sig = JSON.stringify([ms, S.mon]);
    if (seg && seg.dataset.sig !== sig) {
      seg.dataset.sig = sig;
      seg.hidden = ms.length < 2;
      seg.replaceChildren(...ms.map((m, i) => {
        const b = el("button", i === S.mon ? "on" : "", `모니터 ${i + 1}${m.primary ? "(주)" : ""}`);
        b.type = "button"; b.title = `${m.width}×${m.height}`;
        b.onclick = () => { leave(); S.mon = i; save(); clearFrame(); paint(); fitArea(); };
        return b;
      }));
      fitArea();
    }
    document.querySelectorAll("#pnRes button").forEach(b => b.classList.toggle("on", (b.dataset.fast === "1") === S.fast));
    const res = $("pnRes"); if (res) res.hidden = !S.scr;
    const pw = $("pnPower");
    if (pw) {
      pw.hidden = !(st?.local && st?.supported) || (away(st) && !st.on);
      pw.textContent = st?.on ? "펜 입력 끄기" : "펜 입력 켜기";
      pw.classList.toggle("pri", !st?.on);
    }
    const hb = $("pnHome");
    if (hb) hb.hidden = !(st?.local && st?.supported && away(st) && st.network_known);
    const msg = $("pnMsg");
    if (msg) {
      let t = "";
      if (st && !st.supported) t = st.error || "이 PC에서는 쓸 수 없습니다";
      else if (st && !st.on && away(st)) t = st.local
        ? (st.network_known
          ? "펜 입력은 집 네트워크로 등록한 곳에서만 켜집니다. 지금 네트워크가 집이면 위의 '이 네트워크를 집으로 등록'을 누르세요."
          : "지금 네트워크를 알아내지 못했습니다(공유기에 연결되어 있지 않거나 VPN 사용 중). 펜 입력은 집 네트워크에서만 켜집니다.")
        : "펜 입력은 집 네트워크에서만 켜집니다. 지금 PC가 집 네트워크가 아니어서 꺼 두었습니다.";
      else if (st && !st.on) t = st.local
        ? "펜 입력이 꺼져 있습니다. 위의 '펜 입력 켜기'를 누르면 태블릿에서 이 PC에 펜으로 입력할 수 있습니다."
        : "펜 입력이 꺼져 있습니다. PC에서 대시보드(localhost:8000)의 펜 패드 페이지에서 켜거나, config.json에 \"pen\": {\"enabled\": true}를 넣으세요.";
      else if (st && !S.frame.url && !S.ink.length && !S.con) t = S.scr ? "PC 화면을 불러오는 중…" : "이 칸 전체가 PC 모니터 전체에 대응합니다. PC 화면을 보면서 펜을 대세요.";
      msg.textContent = t;
      msg.classList.toggle("warn", !!(st && !st.on));
    }
  }
  async function power() {
    const r = await api("/api/pen/power", { on: !S.st?.on });
    if (r.ok) { S.st = r.data; S.off = !r.data.on; S.q = []; S.err = ""; paint(); }
    else toast(r.data.error || "바꾸지 못했습니다", true);
  }
  async function registerHome() {
    const r = await api("/api/pen/home", { action: "add" });
    if (r.ok) { S.st = r.data; S.off = !r.data.on; S.q = []; S.err = ""; paint(); toast(r.data.saved === false ? "집으로 등록했습니다(이번 실행에서만)" : "이 네트워크를 집으로 등록했습니다"); }
    else toast(r.data.error || "등록하지 못했습니다", true);
  }
  function toggleFull() {
    if (document.fullscreenElement) document.exitFullscreen?.();
    else document.documentElement.requestFullscreen?.().catch(() => toast("전체 화면을 쓸 수 없습니다", true));
  }

  // ---------- PC 화면 배경 ----------
  function clearFrame() {
    const img = $("pnImg");
    if (img) { img.hidden = true; img.removeAttribute("src"); }
    if (S.frame.url) URL.revokeObjectURL(S.frame.url);
    S.frame.url = ""; S.frame.sig = null;
  }
  async function fetchFrame() {
    const area = $("pnArea"), img = $("pnImg"); if (!area || !img) return;
    const mon = S.mon, gen = S.frame.gen, fast = S.fast;
    // 받는 사이에 모니터를 바꾸거나 페이지를 떠나거나 화면 보기를 껐으면 그 그림은 버린다(다른 모니터 그림이 잠깐 보이지 않게)
    const stale = () => gen !== S.frame.gen || mon !== S.mon || fast !== S.fast || !S.scr || !S.active;
    const m = curMon(), dpr = S.fast ? 1 : (window.devicePixelRatio || 1);   // 빠름: 태블릿 화면 크기 그대로(절반 해상도)
    const w = Math.max(160, Math.min(m.width || 2560, Math.round(area.clientWidth * dpr)));
    const q = `?mon=${mon}&w=${w}&q=${S.fast ? 60 : 70}${S.fast ? "&fast=1" : ""}` + (S.frame.sig != null ? `&since=${S.frame.sig}` : "");
    const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), 5000);
    let url = "";
    try {
      const r = await fetch("/api/pen/screen" + q, { headers: token() ? { "X-API-Token": token() } : {}, cache: "no-store", signal: ctl.signal });
      if (stale()) return;
      if (r.status === 204) { S.frame.fails = 0; S.frame.shown.push(performance.now()); return "same"; }   // 바뀐 게 없어도 최신 확인
      if (!r.ok) { S.frame.fails++; return; }
      const sig = r.headers.get("X-Shot-Sig");
      const blob = await r.blob();
      if (stale()) return;
      url = URL.createObjectURL(blob);
      const pre = new Image(); pre.src = url;
      await pre.decode();   // 다 풀린 뒤에 바꿔 끼우면 옛 주소를 바로 해제해도 깜빡이지 않는다
      if (stale()) return;
      const old = S.frame.url;
      img.src = url; img.hidden = false;
      S.frame.url = url; url = "";
      if (old) URL.revokeObjectURL(old);
      S.frame.sig = sig != null ? +sig : null; S.frame.fails = 0;
      S.frame.shown.push(performance.now());
      if ($("pnMsg")?.textContent) paint();
    } catch (_) { S.frame.fails++; }
    finally { clearTimeout(t); if (url) URL.revokeObjectURL(url); }   // 쓰지 않은 그림 주소는 해제
  }
  function paintFps() {
    const now = performance.now(), f = S.frame.shown;
    while (f.length && now - f[0] > 2000) f.shift();
    const e = $("pnFps"); if (!e) return;
    const on = S.scr && S.st?.on && S.frame.url;
    e.textContent = on ? `화면 갱신 ${Math.round(f.length / 2)}회/초` : "";
  }
  async function frameLoop(gen) {
    while (S.active && S.frame.gen === gen) {
      if (!S.scr || !S.st?.on || document.hidden) {
        if (S.frame.url && !S.st?.on) clearFrame();   // 펜 입력이 꺼지면 마지막 PC 화면도 지운다
        S.frame.shown.length = 0; paintFps();   // 쉬는 동안 옛 갱신 횟수가 남지 않게
        await sleep(400); continue;
      }
      // 앞 장이 끝나면 바로 다음 장(최대 초당 약 12장). 화면이 그대로면(204) 조금 쉬어 PC 부담을 줄인다.
      const t0 = performance.now();
      const res = await fetchFrame();
      paintFps();
      const wait = S.frame.fails ? Math.min(3000, 400 * S.frame.fails) : Math.max(res === "same" ? 120 : 0, 80 - (performance.now() - t0));
      if (wait > 0) await sleep(wait);
    }
  }

  const loop = DD.loop(async () => {
    const r = await api("/api/pen");
    if (r.ok) {
      const was = S.st?.on;
      S.st = r.data;
      if (r.data.on && S.off) { S.off = false; S.q = []; }
      else if (!r.data.on) { S.off = true; S.q = []; }
      if (S.mon >= (r.data.monitors || []).length) S.mon = 0;
      if (was !== r.data.on) S.err = "";
      paint();
    } else { S.err = r.data.error || "서버에 연결할 수 없습니다"; paintState(); }
    return 3000;
  }, 3000);

  document.addEventListener("visibilitychange", () => { if (document.hidden && S.active) leave(); });

  DD.register({ id: "pen", title: "펜 패드", mount,
    start() { document.body.classList.add("pen-on"); S.active = true; S.hb = setInterval(heartbeat, 60); loop.start(); frameLoop(++S.frame.gen); },
    stop() { document.body.classList.remove("pen-on"); leave(); S.active = false; S.frame.gen++; clearFrame(); clearInterval(S.hb); loop.stop(); } });
})();
