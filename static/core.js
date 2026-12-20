"use strict";
// 공통: DOM·숫자 도우미, 토큰·api()·토스트, 시트(오버레이), 토큰 입력, 태블릿 연결 QR, 페이지 등록(DD).
// 모든 페이지 스크립트보다 먼저 읽는다(index.html 순서: core.js → pages/system.js → 다른 페이지 → pager.js).
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const svgEl = (tag, attrs = {}) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const k in attrs) e.setAttribute(k, attrs[k]); return e; };
const isNum = (v) => typeof v === "number" && isFinite(v);
const clamp01 = (v) => Math.max(0, Math.min(1, v));
const fmt = (v, unit = "", d = 0) => isNum(v) ? v.toFixed(d) + unit : "N/A";
const fmtMB = (mb) => !isNum(mb) ? "N/A" : mb >= 1024 ? (mb / 1024).toFixed(1) + " GB" : mb.toFixed(0) + " MB";
function fmtRate(bps) {
  if (!isNum(bps)) return "N/A";
  const kb = bps / 1024;
  if (kb < 1000) return kb.toFixed(kb < 10 ? 1 : 0) + " KB/s";
  const mb = kb / 1024; return mb.toFixed(mb < 10 ? 1 : 0) + " MB/s";
}
// ---------- 토큰(LAN 모드) ----------
const qs = new URLSearchParams(location.search);
if (qs.get("token")) { localStorage.setItem("dd_token", qs.get("token")); history.replaceState(null, "", location.pathname); }
const token = () => localStorage.getItem("dd_token") || "";

async function api(path, body) {
  // v3: LAN 모드에서는 개인 정보 조회(일정·할 일·창 기록·Claude 세션)에도 토큰이 필요해 GET에도 붙인다
  const opt = body === undefined ? (token() ? { headers: { "X-API-Token": token() } } : {}) : { method: "POST", headers: { "Content-Type": "application/json", "X-API-Token": token() }, body: JSON.stringify(body) };
  const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 7000);
  try {
    // 이 PC는 새 TCP 연결의 일부가 OS 수준에서 리셋된다(NOTES 9-7). GET만 한 번 재시도한다.
    // POST(재생/일시정지 토글 등)는 중복 실행될 수 있어 재시도하지 않는다.
    let r;
    for (let i = 0; ; i++) {
      try { r = await fetch(path, { ...opt, signal: ctl.signal, cache: "no-store" }); break; }
      catch (e) { if (body !== undefined || i >= 1 || ctl.signal.aborted) throw e; await new Promise(res => setTimeout(res, 150)); }
    }
    let data = {}; try { data = await r.json(); } catch (_) {}
    // 토큰 창은 사용자가 무언가를 바꾸려 할 때(POST)만 연다. GET(2–4번 페이지 폴링)의 401은 페이지 안 안내로만 보여 준다.
    // 그러지 않으면 보기 전용 태블릿에서 몇 초마다 토큰 창이 다시 열려 다른 상세 창을 덮는다.
    if (r.status === 401) {
      if (body !== undefined) openToken();
      else { data.error = "토큰이 필요합니다 · 왼쪽 아래 '토큰 입력 필요'를 눌러 입력하세요"; $("tokenFab").hidden = false; }
    } else if (r.ok && body === undefined && /^\/api\/(reentry|schedule|tasks|claude|kakao|pen|deck)/.test(path)) $("tokenFab").hidden = true;
    return { ok: r.ok && data.ok !== false, status: r.status, data };
  } catch (e) {
    return { ok: false, status: 0, data: { error: "서버에 연결할 수 없습니다" } };
  } finally { clearTimeout(t); }
}

let toastTimer;
function toast(msg, bad = false) {
  const t = $("toast"); t.textContent = msg; t.className = "show" + (bad ? " bad" : "");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.className = "", 2600);
}

// ---------- 오버레이 ----------
let drawer = null; // {type, ...}
const sheet = $("sheet"), overlay = $("overlay");
function openSheet(type, wide = false) { drawer = { type }; sheet.className = "sheet" + (wide ? " wide" : ""); overlay.classList.add("open"); }
function closeSheet() { drawer = null; overlay.classList.remove("open"); sheet.replaceChildren(); }
overlay.addEventListener("click", (e) => { if (e.target === overlay) closeSheet(); });
function head(title, badgeText, extra) {
  const h = el("div", "sheethead"); h.appendChild(el("h2", null, title));
  if (badgeText) h.appendChild(el("span", "badge", badgeText));
  if (extra) h.appendChild(extra);
  const x = el("button", "iconbtn"); x.setAttribute("aria-label", "닫기"); x.textContent = "✕"; x.style.fontSize = "20px"; x.onclick = closeSheet;
  h.appendChild(x); return h;
}
function kv(pairs) {
  const dl = el("dl", "kv");
  for (const [k, v] of pairs) { dl.appendChild(el("dt", null, k)); const dd = el("dd", null, v == null || v === "" ? "N/A" : String(v)); if (v == null || v === "") dd.className = "na"; dl.appendChild(dd); }
  return dl;
}

// ---------- 토큰 입력 ----------
function openToken() {
  if (drawer?.type === "token") return;
  openSheet("token");
  const body = el("div", "sheetbody");
  const msg = el("p", "sub", "다른 기기(태블릿 등)에서 LAN으로 볼 때는 제어와 일정·Claude·창 기록 조회에 API 토큰이 필요합니다. "
    + "가장 쉬운 방법은 PC에서 http://localhost:" + (location.port || 80) + " 을 열고 상단의 '태블릿 연결' QR을 태블릿 카메라로 찍는 것입니다. "
    + "또는 config.json의 api_token 값을 아래에 붙여 넣으세요. 한 번 저장하면 이 브라우저에 기억됩니다.");
  msg.style.whiteSpace = "normal"; body.appendChild(msg);
  const inp = el("input", "tok"); inp.type = "password"; inp.placeholder = "API 토큰"; inp.value = token();
  inp.autocomplete = "off";
  const actions = el("div", "actions");
  const save = el("button", "btn", "저장하고 확인");
  save.onclick = async () => {
    localStorage.setItem("dd_token", inp.value.trim());
    save.disabled = true;
    const r = await api("/api/auth");
    save.disabled = false;
    if (r.ok && r.data.token_ok) { closeSheet(); toast("토큰이 확인되었습니다 · 새로 불러옵니다"); setTimeout(() => location.reload(), 700); }
    else toast(r.status === 0 ? "서버에 연결할 수 없습니다" : "토큰이 맞지 않습니다", true);
  };
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") save.click(); });
  actions.appendChild(save); body.append(inp, actions);
  body.appendChild(el("div", "note", `이 PC(노트북)에서는 http://localhost:${location.port || 80} 으로 열면 토큰 없이 쓸 수 있습니다.`));
  sheet.replaceChildren(head("API 토큰"), body);
}

// ---------- 태블릿 연결 (이 PC 화면에서만: 주소+토큰 QR) ----------
async function openPair() {
  if (drawer?.type === "pair") return;
  openSheet("pair");
  const me = drawer; // 닫았다 다시 연 뒤 늦게 온 응답은 버린다
  const body = el("div", "sheetbody");
  body.appendChild(el("div", "note", "QR을 불러오는 중…"));
  sheet.replaceChildren(head("태블릿 연결"), body);
  const r = await api("/api/pair");
  if (drawer !== me) return;
  if (!r.ok) { body.replaceChildren(el("div", "note warn", r.data?.error || "QR을 만들지 못했습니다.")); return; }
  const d = r.data;
  const box = el("div", "pairqr"); box.innerHTML = d.svg; // 서버가 만든 SVG(경로 좌표만 들어 있음)
  const steps = el("div", "note",
    "1. 태블릿 카메라(또는 QR 스캐너)로 이 QR을 찍습니다.\n"
    + "2. 뜨는 링크를 열면 토큰까지 저장되어 바로 연결됩니다.\n"
    + "3. 열린 화면을 홈 화면에 추가하거나 북마크해 두세요(주소에 토큰은 남지 않습니다).");
  body.replaceChildren(box, el("div", "pairaddr num", d.address), steps);
  if (d.others?.length) body.appendChild(el("div", "note", "다른 연결로 접속할 때: " + d.others.join(", ")));
  body.appendChild(el("div", "note", "PC 주소가 바뀌어 태블릿이 연결되지 않으면 여기서 QR을 다시 찍으면 됩니다."));
}
$("pairBtn").onclick = openPair;

// 위 막대의 토큰 배지·왼쪽 아래 버튼
$("lanBadge").onclick = openToken;
$("tokenBadge").onclick = openToken;
$("tokenFab").onclick = openToken;

// ---------- v3: 페이지 등록·스와이프 ----------
// 각 페이지는 DD.register({id, title, mount(sectionEl), start(), stop()})로 등록한다.
// start()는 그 페이지가 보이게 될 때(즉시 한 번 갱신 + 폴링 시작), stop()은 다른 페이지로 넘어갈 때 불린다.
const DD = window.DD = {
  pages: {}, order: [], cur: -1, badges: {}, badgeHooks: [],
  // parts: 한 페이지 안에 들어가는 조각(같은 모양 {mount, start, stop}). 작업 페이지 = claude + reentry
  parts: {},
  register(p) { this.pages[p.id] = p; },
  // 보이는 동안만 도는 폴링 루프. fn은 다음 간격(ms)을 돌려줄 수 있다.
  loop(fn, ms) {
    let timer = null, on = false, busy = false, again = false;
    const run = async () => {
      clearTimeout(timer); if (!on) return;
      if (busy) { again = true; return; }  // 진행 중에 다시 불리면(페이지 복귀 등) 끝나자마자 한 번 더 — 한 주기를 기다리지 않음
      busy = true; again = false; let next = ms;
      try { const v = await fn(); if (isNum(v)) next = v; } catch (e) { console.error(e); } finally { busy = false; }
      if (again) next = 0;
      if (on) timer = setTimeout(run, document.hidden ? Math.max(5000, next) : next);
    };
    return { start() { on = true; run(); }, stop() { on = false; clearTimeout(timer); }, now() { if (on) run(); } };
  },
};

// ---------- 되돌릴 수 없는 동작(전원 끄기) 카운트다운: 이 화면에서 취소 ----------
// 서버가 그 동작을 바로 실행하지 않고 몇 초 뒤로 걸어 둔다(controllers/power_guard.py). PC 화면에도 확인 창이 뜬다.
// 그 동작이 든 버튼을 누른 뒤(watch)와 처음 열 때 한 번 /api/power를 보고, 걸려 있으면 큰 [취소] 창을 띄운다.
const DDPower = window.DDPower = {
  box: null, until: 0, polling: false, shownId: null,
  async watch(ms = 15000) {
    this.until = Math.max(this.until, Date.now() + ms);
    if (this.polling) return;
    this.polling = true;
    try {
      for (;;) {
        const r = await api("/api/power");
        const st = r.ok ? r.data : null;
        if (st && st.pending) { this.show(st); this.until = Math.max(this.until, Date.now() + 2000); }
        else { this.hide(st); if (Date.now() > this.until) break; }
        await new Promise(res => setTimeout(res, 500));
      }
    } finally { this.polling = false; }
  },
  show(st) {
    if (!this.box) {
      const o = el("div", "pcd"); o.setAttribute("role", "alertdialog");
      const card = el("div", "pcd-card");
      const t = el("div", "pcd-title"), n = el("div", "pcd-num"), s = el("div", "pcd-sub", "PC 화면의 확인 창에서도 취소할 수 있습니다");
      const b = el("button", "pcd-cancel", "취소"); b.type = "button";
      b.onclick = () => this.cancel();
      card.append(t, n, s, b); o.append(card); document.body.append(o);
      this.box = { o, t, n };
    }
    this.shownId = st.id;
    this.box.t.textContent = `${st.label} 예정`;
    this.box.n.textContent = `${Math.max(0, Math.ceil(st.left))}초`;
  },
  hide(st) {
    if (!this.box) return;
    this.box.o.remove(); this.box = null;
    const last = st && st.last;
    if (last && last.result === "cancelled") toast(`${last.label}을(를) 취소했습니다`);
    this.shownId = null;
  },
  async cancel() {
    const r = await api("/api/power/cancel", {});
    if (!r.ok) toast(r.data.error || "취소하지 못했습니다", true);
    this.hide(r.data);
  },
};
setTimeout(() => DDPower.watch(0), 800);   // 다른 기기·PC에서 걸어 둔 카운트다운도 보이게(처음 열 때 한 번)
