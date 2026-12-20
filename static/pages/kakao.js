// 5번 페이지: 카카오톡 채팅창 1·2·3·4분할 보기
// PC에 열려 있는 카톡 채팅창의 화면을 따서 칸마다 보여 준다. 방은 이름 검색 또는 최근 방으로 골라 PC에서 연다.
// 화면은 바뀌었을 때만 받는다(서버가 같은 화면이면 204). 그림은 메모리(blob URL)에만 둔다.
(function () {
  const KEY = "dd_kakao";
  const saved = (() => { try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (_) { return {}; } })();
  const S = {
    n: [1, 2, 3, 4].includes(saved.n) ? saved.n : 2,   // 1분할: 한 방을 칸 폭 전체로(대화 글씨가 2분할의 두 배쯤)
    slots: Array.isArray(saved.slots) ? saved.slots.slice(0, 4) : [],   // 칸별 방 이름(창 번호는 다시 열면 바뀌므로 이름으로 기억). "" = 사용자가 비운 칸(자동 채우기 안 함)
    fit: Array.isArray(saved.fit) ? saved.fit.slice(0, 4) : [],         // 칸별 '창 전체 보기'
    zoom: [1, 1.35, 1.7].includes(saved.zoom) ? saved.zoom : 1,         // 글씨 크기(그림 확대 배율)
    pan: Array.isArray(saved.pan) ? saved.pan.slice(0, 4) : [],         // 칸별 좌우 위치(0 = 왼쪽 끝, 1 = 오른쪽 끝)
    wins: [], recent: [], running: true, available: true, reason: "", keepVisible: false,
    ctl: [],                 // 칸별 조작 모드(누르기 = 카톡 클릭, 위아래 끌기 = 스크롤). 새로 열면 꺼진 상태
    wq: [],                  // 칸별 보낼 휠 {n, u, v, busy}
    control: false,          // 서버가 조작을 허락하는지(kakao.allow_control)
    minFail: [],             // 칸별 {id, text}: 최소화된 창을 숨긴 채 복원해 보여 주지 못함(안내를 띄우고 계속 다시 시도)
    view: [],                // 칸별 {id, sig, url, at, state}
    pickFor: null, opening: false, listErr: "",
    lastList: 0, lastFull: 0,   // 마지막으로 창 목록·모든 칸 화면을 받은 시각(0이면 다음 주기에 바로)
    hotUntil: [],            // 칸별: 이 시각까지는 자주 받는다(누르기·스크롤 직후)
    pulling: [], again: [],  // 칸별 화면 받기 진행 중 / 끝나면 한 번 더
    seq: [0, 0, 0, 0],       // 칸별 요청 번호: 늦게 온 옛 응답이 새 그림을 덮지 않게
  };
  while (S.slots.length < 4) S.slots.push(null);
  const save = () => localStorage.setItem(KEY, JSON.stringify({ n: S.n, slots: S.slots, fit: S.fit, zoom: S.zoom, pan: S.pan }));
  const ZOOMS = [[1, "보통"], [1.35, "크게"], [1.7, "아주 크게"]];
  const SHOT_MAX_W = 2400;
  // 글씨 크기를 PC 카톡 창 크기와 상관없이 일정하게: PC 화면 1픽셀을 태블릿 몇 CSS 픽셀로 그릴지(글씨 크기 버튼이 곱해짐).
  // PC에서 숨겨 둔 방은 서버가 창 크기를 칸에 맞춰 바꿔 찍으므로 잘리지 않는다. PC에 띄운 창은 이 배율로 확대·축소(넓으면 좌우로 끌기)
  const BASE_SCALE = 1.25;
  const VIEWER = Math.random().toString(36).slice(2, 10);   // 이 화면(탭) 구분: 같은 방을 두 기기가 보면 먼저 보던 쪽이 창 크기를 정한다
  const scaleOf = () => BASE_SCALE * S.zoom;
  const picW = (i, img) => { const b = S.view[i]?.box; return b && b[2] > b[0] ? b[2] - b[0] : (img?.naturalWidth || 0); };   // 그림의 PC 픽셀 폭
  const picH = (i, img) => { const b = S.view[i]?.box; return b && b[3] > b[1] ? b[3] - b[1] : (img?.naturalHeight || 0); };   // 서버 /api/kakao/shot의 w 상한(카톡 창은 보통 이보다 좁아 더 받을 것도 없다)
  const ICON_FRONT = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 21h8M12 18v3"/></svg>`;
  const ICON_HAND = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 11V5a1.5 1.5 0 0 1 3 0v5M12 10V4a1.5 1.5 0 0 1 3 0v6M15 10V6a1.5 1.5 0 0 1 3 0v7a7 7 0 0 1-7 7h-.5a6 6 0 0 1-4.6-2.2L3.3 14.6a1.5 1.5 0 0 1 2.3-1.9L9 15V11"/></svg>`;
  const ICON_KB = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10"/></svg>`;
  const WHEEL_PX = 28;   // 조작 모드에서 이만큼 끌 때마다 휠 한 칸
  const FULL_MS = 1500, HOT_MS = 400, HOT_HOLD_MS = 5000;   // 평소 주기 / 조작 중인 칸 주기 / 마지막 조작 뒤 빠른 주기 유지
  const ICON_X = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>`;

  function mount(sec) {
    sec.innerHTML = `
      <div class="kk">
        <section class="card kk-bar">
          <h2>카카오톡</h2>
          <div class="kk-seg" role="group" aria-label="분할">
            <button type="button" data-n="1">1칸</button><button type="button" data-n="2">2분할</button><button type="button" data-n="3">3분할</button><button type="button" data-n="4">4분할</button>
          </div>
          <div class="kk-seg kk-zoom" role="group" aria-label="글씨 크기">${ZOOMS.map(([z, t]) => `<button type="button" data-z="${z}">${t}</button>`).join("")}</div>
          <span class="kk-note" id="kkNote"></span>
          <span class="sp"></span>
          <button type="button" class="kk-btn pri" id="kkOpenBtn">방 열기</button>
        </section>
        <div class="kk-grid" id="kkGrid"></div>
        <div class="kk-pick" id="kkPick" hidden></div>
      </div>`;
    sec.querySelectorAll(".kk-seg button[data-n]").forEach(b => b.onclick = () => { S.n = +b.dataset.n; save(); layout(); loop.now(); });
    sec.querySelectorAll(".kk-zoom button").forEach(b => b.onclick = () => {
      S.zoom = +b.dataset.z; save();
      document.querySelectorAll(".kk-zoom button").forEach(x => x.classList.toggle("on", +x.dataset.z === S.zoom));
      for (let i = 0; i < S.n; i++) applyZoom(i);
      loop.now();
    });
    $("kkOpenBtn").onclick = () => openPicker(firstEmpty());
    addEventListener("resize", () => { for (let i = 0; i < S.n; i++) applyZoom(i); });   // 화면 회전: 같은 배율로 다시 맞춤
    layout();
  }

  // ---------- 칸 배치 ----------
  function layout() {
    document.querySelectorAll(".kk-seg button[data-n]").forEach(b => b.classList.toggle("on", +b.dataset.n === S.n));
    document.querySelectorAll(".kk-zoom button").forEach(b => b.classList.toggle("on", +b.dataset.z === S.zoom));
    const grid = $("kkGrid"); if (!grid) return;
    grid.className = "kk-grid n" + S.n;
    const kids = [];
    for (let i = 0; i < S.n; i++) {
      const slot = el("section", "card kk-slot"); slot.dataset.i = i;
      const h = el("div", "kk-h");
      const name = el("button", "kk-name", ""); name.type = "button"; name.id = "kkName" + i;
      name.onclick = () => openPicker(i);
      const front = el("button", "kk-ib"); front.type = "button"; front.innerHTML = ICON_FRONT; front.title = "PC 화면 앞으로 가져오기"; front.id = "kkFront" + i;
      front.onclick = () => bringFront(i);
      const ctl = el("button", "kk-ib kk-tog"); ctl.type = "button"; ctl.innerHTML = ICON_HAND; ctl.id = "kkCtl" + i;
      ctl.title = "조작 모드: 누르면 카톡에서 클릭, 위아래로 끌면 스크롤";
      ctl.onclick = () => { S.ctl[i] = !S.ctl[i]; applyZoom(i); paintSlot(i); if (S.ctl[i]) toast("조작 모드 · 누르면 클릭, 위아래로 끌면 스크롤"); };
      const kb = el("button", "kk-ib kk-tog"); kb.type = "button"; kb.innerHTML = ICON_KB; kb.id = "kkKb" + i;
      kb.title = "PC 키보드를 이 방에 연결 · PC에서 친 글자와 Enter가 이 방으로";
      kb.onclick = () => toggleKb(i);
      const clr = el("button", "kk-ib"); clr.type = "button"; clr.innerHTML = ICON_X; clr.title = "이 칸 비우기";
      clr.onclick = () => { S.slots[i] = ""; S.ctl[i] = false; save(); resetView(i); paintSlot(i); };
      h.append(name, ctl, kb, front, clr);
      const view = el("div", "kk-view" + (S.fit[i] ? " fit" : "")); view.id = "kkView" + i;
      bindView(view, i);
      slot.append(h, view);
      kids.push(slot);
    }
    grid.replaceChildren(...kids);
    for (let i = 0; i < S.n; i++) paintSlot(i);
  }

  // ---------- 글씨 크기: 그림을 키우고, 잘린 좌우는 손가락(마우스)으로 끌어서 본다 ----------
  const panOf = (i) => (isNum(S.pan[i]) ? S.pan[i] : 0.5);
  function zoomOf(i, view, img) {   // 그림 폭 / 칸 폭(1보다 크면 좌우가 잘려 끌어서 봄, 작으면 가운데)
    const pw = picW(i, img), ph = picH(i, img); if (!pw || !view.clientWidth) return 1;
    // 칸에 꽉 차게(자르지 않고): 숨긴 방은 서버가 창을 이 칸 크기·정해진 글씨 크기에 맞춰 찍으므로 그대로 꽉 차고,
    // PC에 띄워 둔 방(크기를 바꾸지 않음)이나 카톡 최소 폭에 걸린 방은 칸에 맞춰 늘이거나 줄인다. 방마다 칸이 비거나 잘리지 않게
    const byH = ph && view.clientHeight ? (view.clientHeight * pw / ph) / view.clientWidth : 1;
    const fill = Math.min(1, byH);
    if (S.zoom > 1) return Math.max(fill, (pw * scaleOf()) / view.clientWidth);   // '크게·아주 크게': 그 배율로, 잘린 곳은 끌어서 본다
    return fill;
  }
  function applyZoom(i) {
    const view = $("kkView" + i); if (!view) return;
    const img = view.querySelector("img");
    const z = !S.fit[i] && img ? zoomOf(i, view, img) : 1;
    const zoomed = z > 1.02 && !S.fit[i];
    view.classList.toggle("fit", !!S.fit[i]);
    view.classList.toggle("zoomed", zoomed);
    view.classList.toggle("ctl", !!S.ctl[i]);
    view.classList.toggle("noswipe", zoomed || !!S.ctl[i]);   // 확대·조작 중에는 이 칸에서 끌어도 페이지가 넘어가지 않게(위 막대에서 넘김)
    if (!img) { view.classList.remove("zoomed", "noswipe", "ctl"); return; }   // 안내 문구만 있을 때는 평소처럼 밀어서 넘김
    view.dataset.z = z;
    img.style.width = S.fit[i] ? "" : z * 100 + "%";
    img.style.left = S.fit[i] ? "" : zoomed ? -(z - 1) * panOf(i) * 100 + "%" : (1 - z) / 2 * 100 + "%";
  }
  // 그림 위 화면 좌표 → 그림 안 (u, v)(0–1). 창 전체 보기(object-fit: contain)는 실제 그려진 부분 기준. 그림 밖이면 null
  function uvOf(i, x, y) {   // 계산은 kakao_geom.js(node로 시험)
    const img = $("kkView" + i)?.querySelector("img"); if (!img || !img.naturalWidth) return null;
    return KakaoGeom.uvIn(img.getBoundingClientRect(), img.naturalWidth, img.naturalHeight, !!S.fit[i], x, y);
  }
  // 조작 중인 칸(조작 모드·키보드 연결·방금 누름)은 HOT_MS마다, 나머지는 FULL_MS마다 화면을 받는다
  const hot = (i) => !!S.ctl[i] || !!winOf(S.slots[i])?.keyboard || Date.now() < (S.hotUntil[i] || 0);
  const warm = (i) => { S.hotUntil[i] = Date.now() + HOT_HOLD_MS; };
  async function pull(i) {   // 칸 하나의 화면 받기를 한 번에 하나씩(진행 중에 또 불리면 끝난 뒤 한 번 더)
    if (S.pulling[i]) { S.again[i] = true; return; }
    S.pulling[i] = true;
    try { do { S.again[i] = false; await fetchShot(i); } while (S.again[i]); }
    finally { S.pulling[i] = false; }
  }
  const soon = (i) => { warm(i); setTimeout(() => pull(i), 150); };   // 누른 결과를 빨리 보이게(이후는 빠른 주기가 이어받음)
  async function sendClick(i, x, y) {
    const w = winOf(S.slots[i]); const p = uvOf(i, x, y); if (!w || !p) return;
    const box = S.view[i]?.id === w.id ? S.view[i].box : null;   // 보던 그림의 위치: 서버 그림과 다르면 누르지 않음
    const r = await api("/api/kakao/input", { id: w.id, kind: "click", u: p.u, v: p.v, ...(box ? { box } : {}) });
    if (!r.ok) toast(r.data.error || "누르지 못했습니다", true);
    soon(i);
  }
  function queueWheel(i, n, x, y) {   // 끌기 중 휠 칸 수를 모아 한 번에 하나씩 보낸다
    const p = uvOf(i, x, y) || { u: 0.5, v: 0.5 };
    const q = S.wq[i] || (S.wq[i] = { n: 0, busy: false });
    q.n += n; q.u = p.u; q.v = p.v;
    flushWheel(i);
  }
  async function flushWheel(i) {
    const q = S.wq[i]; if (!q || q.busy || !q.n) return;
    const w = winOf(S.slots[i]); if (!w) { q.n = 0; return; }
    const n = Math.max(-10, Math.min(10, q.n)); q.n -= n; q.busy = true;
    const r = await api("/api/kakao/input", { id: w.id, kind: "wheel", u: q.u, v: q.v, n });
    q.busy = false;
    if (!r.ok) { q.n = 0; toast(r.data.error || "스크롤하지 못했습니다", true); return; }
    warm(i); pull(i);   // 끄는 동안에도 한 칸 갈 때마다 화면을 받아 손가락을 따라오게
    if (q.n) flushWheel(i); else soon(i);
  }
  async function toggleKb(i) {
    const w = winOf(S.slots[i]); if (!w) return;
    const on = !w.keyboard;
    const r = await api("/api/kakao/keyboard", { id: w.id, on });
    if (!r.ok) { toast(r.data.error || "연결하지 못했습니다", true); return; }
    S.wins.forEach(x => { x.keyboard = on && x.id === w.id; });
    toast(on ? "PC 키보드를 이 방에 연결했습니다 · PC에서 친 글자와 Enter가 이 방으로 갑니다(PC에서 다른 창을 누르면 끊김)" : "키보드 연결을 끊었습니다");
    for (let j = 0; j < S.n; j++) { resetView(j); paintSlot(j); }   // 입력칸까지 보이는 그림으로 바뀐다
    S.lastList = 0; loop.now();
  }

  function bindView(view, i) {
    let d = null;
    view.addEventListener("pointerdown", (e) => {
      if (!view.querySelector("img") || e.button > 0) return;
      d = { id: e.pointerId, x: e.clientX, y: e.clientY, pan: panOf(i), moved: false, axis: null, sent: 0 };
      if (view.classList.contains("zoomed") || S.ctl[i]) view.setPointerCapture?.(e.pointerId);
    });
    view.addEventListener("pointermove", (e) => {
      if (!d) return;
      if (e.pointerId !== d.id || (e.pointerType === "mouse" && !(e.buttons & 1))) { d = null; return; }   // 남은 끌기 상태로 움직이지 않게
      const dx = e.clientX - d.x, dy = e.clientY - d.y;
      if (!d.moved && Math.hypot(dx, dy) < 8) return;
      if (!d.moved) { d.moved = true; d.axis = Math.abs(dy) > Math.abs(dx) ? "y" : "x"; }
      if (S.ctl[i] && d.axis === "y") {   // 조작 모드 위아래 끌기 = 카톡 스크롤(손가락을 내리면 위쪽 대화)
        const want = Math.trunc(dy / WHEEL_PX);
        if (want !== d.sent) { queueWheel(i, want - d.sent, d.x, d.y); d.sent = want; }
        return;
      }
      if (!view.classList.contains("zoomed")) return;
      S.pan[i] = Math.max(0, Math.min(1, d.pan - dx / (view.clientWidth * ((+view.dataset.z || 1) - 1))));
      applyZoom(i);
    });
    const end = (e) => {
      if (!d) return;
      const tap = !d.moved && Math.hypot(e.clientX - d.x, e.clientY - d.y) < 8 && e.type === "pointerup";
      if (d.moved && d.axis === "x") save();
      d = null;
      if (!tap) return;
      if (S.ctl[i]) sendClick(i, e.clientX, e.clientY);                // 조작 모드: 카톡에서 그 자리를 클릭
      else { S.fit[i] = !S.fit[i]; save(); applyZoom(i); }            // 보기 모드: 창 전체 보기와 바뀜
    };
    view.addEventListener("pointerup", end);
    view.addEventListener("pointercancel", end);
    view.addEventListener("lostpointercapture", () => { if (d?.moved && d.axis === "x") save(); d = null; });
    view.addEventListener("wheel", (e) => {   // PC 브라우저에서 시험할 때: 마우스 휠도 조작 모드면 카톡으로
      if (!S.ctl[i] || !view.querySelector("img")) return;
      e.preventDefault();
      queueWheel(i, e.deltaY < 0 ? 1 : -1, e.clientX, e.clientY);
    }, { passive: false });
  }

  const winOf = (title) => title ? S.wins.find(w => w.title === title) || null : null;
  const firstEmpty = () => { for (let i = 0; i < S.n; i++) if (!S.slots[i]) return i; return null; };

  // 빈 칸은 아직 어느 칸에도 없는 열린 창으로 자동 채움
  function autofill() {
    let changed = false;
    for (let i = 0; i < S.n; i++) {
      if (S.slots[i] !== null && S.slots[i] !== undefined) continue;   // 방이 있거나 사용자가 비운 칸
      const w = S.wins.find(w => !S.slots.slice(0, S.n).includes(w.title) && !w.minimized);   // 최소화된 창은 사용자가 고를 때만(저절로 숨긴 채 복원하지 않게)
      if (w) { S.slots[i] = w.title; changed = true; }
    }
    if (changed) save();
  }

  function resetView(i) {
    const v = S.view[i]; if (v?.url) URL.revokeObjectURL(v.url);
    S.view[i] = null; S.seq[i]++;
  }
  function setSlot(i, title) {   // 칸에 다른 방을 넣으면 좌우 위치·전체 보기는 처음 상태로
    if (S.slots[i] !== title) { S.pan[i] = null; S.fit[i] = false; }
    S.slots[i] = title; save(); resetView(i);
  }

  function msg(i, text, btnLabel, onBtn) {
    const view = $("kkView" + i); if (!view) return;
    const sig = text + "|" + (btnLabel || "");
    if (view.dataset.msg === sig && view.querySelector(".kk-msg")) return;   // 같은 안내면 다시 그리지 않음(누르는 중인 버튼 보호)
    view.dataset.msg = sig;
    const m = el("div", "kk-msg"); m.append(el("div", null, text));
    if (btnLabel) { const b = el("button", "kk-btn", btnLabel); b.type = "button"; b.onclick = onBtn; m.append(b); }
    view.replaceChildren(m);
    view.classList.remove("zoomed", "noswipe");
  }

  function paintSlot(i) {
    const title = S.slots[i], name = $("kkName" + i), front = $("kkFront" + i);
    if (!name) return;
    name.textContent = title || "방 고르기"; name.classList.toggle("empty", !title);
    name.title = title ? title + " · 눌러서 다른 방 고르기" : "이 칸에 보여 줄 방 고르기";
    const w = winOf(title); front.hidden = !w;
    const ctl = $("kkCtl" + i), kb = $("kkKb" + i), can = !!w && S.control && (!w.minimized || S.keepVisible);
    if (ctl) { ctl.hidden = !can; ctl.classList.toggle("on", !!S.ctl[i] && can); }
    if (kb) { kb.hidden = !can; kb.classList.toggle("on", !!w?.keyboard); }
    name.closest(".kk-slot")?.classList.toggle("kb", !!w?.keyboard);
    if (!S.available) return msg(i, S.reason || "카카오톡 보기를 사용할 수 없습니다");
    if (S.listErr) return msg(i, S.listErr);
    if (!S.running) return msg(i, "PC에서 카카오톡이 실행 중이 아닙니다");
    if (!title) return msg(i, "이 칸에 보여 줄 채팅방을 고르세요", "방 고르기", () => openPicker(i));
    if (!w) { resetView(i); return msg(i, "PC에서 이 방이 닫혀 있습니다", "PC에서 열기", () => openRoom(title, i)); }
    // 서버가 최소화된 창을 투명하게 숨긴 채 복원해 보여 준다(kakao.keep_minimized_visible). 끄면 예전처럼 안내만
    if (w.minimized && (!S.keepVisible || S.minFail[i]?.id === w.id)) {
      resetView(i);
      return msg(i, (S.keepVisible && S.minFail[i]?.text) || "PC에서 최소화되어 있어 화면을 딸 수 없습니다", "PC에서 복원", () => bringFront(i));
    }
    const v = S.view[i];
    if (v?.url && v.id === w.id) {
      const view = $("kkView" + i);
      let img = view.querySelector("img");
      if (!img) { img = el("img"); img.draggable = false; img.onload = () => applyZoom(i); view.replaceChildren(img); view.dataset.msg = ""; }
      img.alt = title + " 채팅창";
      if (img.src !== v.url) img.src = v.url;
      applyZoom(i);
    } else {
      msg(i, "화면 받는 중…");
    }
  }

  // ---------- 서버 ----------
  async function loadList() {
    const r = await api("/api/kakao");
    if (!r.ok) { S.listErr = r.data.error || "불러오지 못했습니다"; return; }
    S.listErr = "";
    S.available = r.data.available !== false; S.running = !!r.data.running; S.reason = r.data.reason || "";
    S.wins = r.data.windows || []; S.recent = r.data.recent || []; S.keepVisible = !!r.data.keep_visible; S.control = !!r.data.control;
    autofill();
    const open = S.wins.length;
    $("kkNote").textContent = !S.available ? (S.reason || "") : !S.running ? "PC 카톡 꺼짐"
      : `열린 채팅창 ${open}개 · 누르면 전체/최근 대화` + (document.querySelector(".kk-view.zoomed") ? " · 좌우로 끌어 옮기기" : "");
    if (S.pickFor !== null) paintPicker();
  }

  async function fetchShot(i) {
    const w = winOf(S.slots[i]); if (!w || (w.minimized && !S.keepVisible)) return;
    const f = S.minFail[i];
    if (w.minimized && f?.id === w.id && Date.now() - f.at < 5000) return;   // 옮기지 못한 창은 5초 쉬고 다시
    const view = $("kkView" + i); if (!view) return;
    const prev = S.view[i]?.id === w.id ? S.view[i] : null;
    const sc = scaleOf();
    const pw = prev?.box ? prev.box[2] - prev.box[0] : 0;
    const css = Math.max(view.clientWidth, S.fit[i] ? 0 : pw * sc);   // 그려질 폭만큼 받아야 글씨가 흐리지 않다
    const px = Math.min(SHOT_MAX_W, Math.round(css * (window.devicePixelRatio || 1)));   // 1칸·확대면 서버 한도를 넘을 수 있다
    // PC에서 숨겨 둔 방이면 이 칸에 맞는 대화 목록 크기(PC 픽셀)로 창을 바꿔 찍어 달라고 한다(PC에 띄운 창은 서버가 건드리지 않음)
    const fw = Math.round(view.clientWidth / sc), fh = Math.round(view.clientHeight / sc);
    const same = prev?.sig != null && prev.px >= px;   // 지난번보다 큰 그림이 필요하면 같은 화면이어도 다시 받음
    const q = `?w=${px}` + (fw > 0 && fh > 0 ? `&fw=${fw}&fh=${fh}&v=${VIEWER}` : "") + (same ? `&since=${prev.sig}` : "");
    const my = ++S.seq[i];
    const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 8000);
    try {
      const r = await fetch(`/api/kakao/shot/${w.id}${q}`, { headers: token() ? { "X-API-Token": token() } : {}, cache: "no-store", signal: ctl.signal });
      if (my !== S.seq[i] || S.slots[i] !== w.title) return;   // 더 새 요청이 있거나 칸의 방이 바뀌었으면 버림
      if (r.status === 204) { if (prev) prev.at = Date.now(); return; }
      if (r.status === 200) {
        const blob = await r.blob();
        if (my !== S.seq[i] || S.slots[i] !== w.title) return;
        const old = S.view[i]; if (old?.url) URL.revokeObjectURL(old.url);
        const bx = (r.headers.get("X-Shot-Box") || "").split(",").map(Number);
        S.view[i] = { id: w.id, sig: +r.headers.get("X-Shot-Sig"), url: URL.createObjectURL(blob), at: Date.now(), px,
                      box: bx.length === 4 && bx.every(Number.isFinite) ? bx : (prev?.box || null) };
        S.minFail[i] = null;
        paintSlot(i);
        return;
      }
      if (r.status === 401) { msg(i, "토큰이 필요합니다 · 왼쪽 아래 '토큰 입력 필요'를 눌러 입력하세요"); $("tokenFab").hidden = false; return; }
      if (r.status === 409) {   // 최소화된 창을 보여 주지 못함 → 서버가 준 안내(다음 주기에 다시 시도)
        let d = {}; try { d = await r.json(); } catch (_) {}
        if (my !== S.seq[i]) return;
        S.minFail[i] = { id: w.id, text: d.error || "", at: Date.now() }; resetView(i); paintSlot(i);
      }
      if (r.status === 404 || r.status === 409) { S.lastList = 0; return; }  // 닫힘·최소화 → 다음 주기에 목록부터 다시
      let d = {}; try { d = await r.json(); } catch (_) {}
      msg(i, d.error || "화면을 받지 못했습니다");
    } catch (_) {
      /* 일시적인 연결 끊김: 다음 주기에 다시 */
    } finally { clearTimeout(t); }
  }

  async function refreshShots(all) { await Promise.all(Array.from({ length: S.n }, (_, i) => (all || hot(i)) ? pull(i) : null)); }

  async function bringFront(i) {
    const w = winOf(S.slots[i]); if (!w) return;
    const r = await api("/api/kakao/focus", { id: w.id });
    toast(r.ok ? "PC에서 이 채팅창을 앞으로 가져왔습니다" : (r.data.error || "가져오지 못했습니다"), !r.ok);
    S.lastList = 0; loop.now();
  }

  async function openRoom(name, slot) {
    name = (name || "").trim(); if (!name || S.opening) return;
    S.opening = true; paintPicker();
    const r = await api("/api/kakao/open", { name });
    S.opening = false;
    if (!r.ok) { toast(r.data.error || "열지 못했습니다", true); paintPicker(); return; }
    const target = slot ?? firstEmpty() ?? S.n - 1;
    // 같은 방이 다른 칸에 있으면 그 칸은 비운다(한 방을 두 칸에 보여 주지 않음)
    S.slots = S.slots.map((t, j) => (t === r.data.title && j !== target ? "" : t));
    setSlot(target, r.data.title);
    closePicker();
    toast(r.data.already ? `'${r.data.title}' 방을 보여 줍니다` : `PC에서 '${r.data.title}' 방을 열었습니다`);
    S.lastList = 0; loop.now();
  }

  // ---------- 방 고르기 ----------
  function openPicker(slot) {
    S.pickFor = slot === null ? -1 : slot;
    $("kkPick").hidden = false;
    paintPicker(true);
    loadList();
  }
  function closePicker() { S.pickFor = null; const p = $("kkPick"); if (p) { p.hidden = true; p.replaceChildren(); } }

  function paintPicker(focus = false) {
    const host = $("kkPick"); if (!host || S.pickFor === null) return;
    const slot = S.pickFor >= 0 ? S.pickFor : null;
    let panel = host.querySelector(".kk-panel");
    if (!panel || +panel.dataset.slot !== S.pickFor) {   // 처음 한 번만 만든다: 입력 중인 글자·한글 조합을 지키려고 목록만 다시 그림
      panel = el("div", "kk-panel"); panel.dataset.slot = S.pickFor;
      const h = el("h3"); h.append(el("span", null, slot !== null ? `${slot + 1}번 칸에 보여 줄 방` : "PC에서 채팅방 열기"), el("span", "sp"));
      const x = el("button", "kk-ib"); x.type = "button"; x.innerHTML = ICON_X; x.title = "닫기"; x.onclick = closePicker; h.append(x);
      const form = el("form", "kk-form");
      const input = el("input"); input.type = "search"; input.placeholder = "방 이름(일부만 써도 됨)"; input.maxLength = 80; input.enterKeyHint = "go";
      const go = el("button", "kk-btn pri", "열기"); go.type = "submit"; go.id = "kkGo";
      form.append(input, go);
      form.onsubmit = (e) => { e.preventDefault(); openRoom(input.value, slot); };
      const lists = el("div"); lists.id = "kkLists"; lists.style.cssText = "display:flex;flex-direction:column;gap:14px";
      panel.append(h, form, lists,
        el("div", "kk-warn", "방을 열면 PC 카톡에서 그 채팅창이 열리고, 열린 방의 메시지는 읽음으로 처리됩니다. 메시지 보내기 기능은 없습니다."));
      host.replaceChildren(panel);
      host.onclick = (e) => { if (e.target === host) closePicker(); };
      if (focus && !matchMedia("(pointer: coarse)").matches) input.focus();  // 태블릿에서는 키보드를 바로 띄우지 않음
    }
    const go = $("kkGo"); go.textContent = S.opening ? "여는 중…" : "열기"; go.disabled = S.opening;

    const chips = (list, cls, onPick) => {
      const box = el("div", "kk-chips");
      for (const it of list) {
        const t = typeof it === "string" ? it : it.title;
        const b = el("button", "kk-chip " + cls(it), t); b.type = "button"; b.title = t; b.disabled = S.opening;
        b.onclick = () => onPick(it); box.append(b);
      }
      return box;
    };
    const cur = slot !== null ? S.slots[slot] : null;
    const out = [el("div", "kk-sub", "PC에 열려 있는 채팅창")];
    if (S.wins.length) out.push(chips(S.wins, w => "open" + (w.minimized ? " min" : "") + (w.title === cur ? " cur" : ""), (w) => {
      if (slot === null) { openRoom(w.title, null); return; }
      S.slots = S.slots.map((t, j) => (t === w.title && j !== slot ? "" : t));
      setSlot(slot, w.title); closePicker(); S.lastList = 0; loop.now();
    }));
    else out.push(el("div", "kk-empty", S.running ? "열린 채팅창이 없습니다" : "PC에서 카카오톡이 실행 중이 아닙니다"));
    const openTitles = new Set(S.wins.map(w => w.title));
    const rec = S.recent.filter(t => !openTitles.has(t));
    out.push(el("div", "kk-sub", "최근 방 · 누르면 PC에서 엽니다"));
    out.push(rec.length ? chips(rec, () => "", (t) => openRoom(t, slot)) : el("div", "kk-empty", "아직 없습니다 · PC에서 열었던 방 이름이 여기에 쌓입니다(이 PC에만 저장)"));
    const sig = JSON.stringify([S.wins.map(w => [w.title, w.minimized]), rec, cur, S.opening, S.running]);
    const lists = $("kkLists");
    if (lists.dataset.sig !== sig) { lists.dataset.sig = sig; lists.replaceChildren(...out); }
  }

  // ---------- 폴링 ----------
  // 1.5초마다 모든 칸 화면(바뀐 칸만 그림이 옴), 조작 중인 칸은 0.4초마다, 3초마다 창 목록
  const loop = DD.loop(async () => {
    const now = Date.now();
    if (now - S.lastList >= 2 * FULL_MS - 100 || !S.wins.length) { S.lastList = now; await loadList(); }
    for (let i = 0; i < S.n; i++) paintSlot(i);
    const all = now - S.lastFull >= FULL_MS - 100;
    if (all) S.lastFull = now;
    await refreshShots(all);
    return Array.from({ length: S.n }, (_, i) => i).some(hot) ? HOT_MS : FULL_MS;
  }, FULL_MS);

  DD.register({ id: "kakao", title: "카카오톡", mount,
    start() { S.lastList = 0; S.lastFull = 0; loop.start(); },
    stop() { loop.stop(); closePicker(); } });
})();
