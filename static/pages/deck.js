// 버튼 페이지(스트림덱처럼 5×3): 누르면 PC에서 단축키·앱/파일/웹 열기·내장 동작·기다리기·글자 입력을 차례로 한다.
// - 태블릿은 누르기만 한다(POST /api/deck/run/{id}: 버튼 id만 보냄).
// - 만들기·고치기는 이 PC(localhost)에서 연 화면에서만: 오른쪽 위 '✎ 편집' → 칸 누르기 → 시트에서 저장.
//   서버도 저장 API를 localhost에만 열고, 단계(경로·URL·단축키·글자)는 이 PC 화면에만 보낸다.
// - 페이지(탭)를 여러 개 둘 수 있다(마지막으로 본 탭은 이 기기에 기억).
(function () {
  const COLS = 5, SLOTS = 15, TAB_KEY = "dd_deck_tab";
  const STEP_NAMES = { keys: "단축키", open: "열기", action: "동작", wait: "기다리기", text: "글자 입력" };
  const COLOR_NAMES = { none: "기본", blue: "파랑", green: "초록", orange: "주황", yellow: "노랑", red: "빨강", purple: "보라", pink: "분홍", gray: "회색" };
  const svg = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
  const SPK = '<path d="M11 5 6 9H2v6h4l5 4V5z"/>';
  const GLYPH = {
    media_play_pause: '<path d="M4 5v14l9-7z"/><path d="M16 5v14M20 5v14"/>',
    media_next: '<path d="M5 5v14l9-7z"/><path d="M18 5v14"/>',
    media_prev: '<path d="M19 5v14l-9-7z"/><path d="M6 5v14"/>',
    volume_up: SPK + '<path d="M15 12h6M18 9v6"/>',
    volume_down: SPK + '<path d="M15 12h6"/>',
    volume_mute: SPK + '<path d="m16 9 5 6M21 9l-5 6"/>',
    mic_mute: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/>',
    keys: '<rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10"/>',
    url: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
    path: '<path d="M14 3h7v7M21 3l-9 9"/><path d="M19 14v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h5"/>',
    text: '<path d="M4 7V4h16v3M12 4v16M8 20h8"/>',
    wait: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  };
  function glyphHTML(kind) {
    if (GLYPH[kind]) return svg(GLYPH[kind]);
    if (typeof QA_ICON !== "undefined" && QA_ICON[kind]) return QA_ICON[kind];   // 1번 페이지 빠른 실행과 같은 그림
    return svg(GLYPH.keys);
  }

  let D = null, sig = "", tab = 0, edit = false, iconTries = 0;
  let root, tabsEl, gridEl, noteEl;
  const lim = () => D?.limits || { steps: 10, text: 500, wait_ms: 5000, pages: 6 };
  const pendingIcons = () => !!D?.pages.some(p => p.buttons.some(b => b.icon_wait));

  // ---------- 불러오기 ----------
  async function load() {
    const r = await api("/api/deck");
    if (!r.ok) { if (!D) showError(r.data.error || "버튼을 불러오지 못했습니다"); return; }
    setData(r.data);
  }
  function setData(d) {
    const s = JSON.stringify(d);
    if (s === sig) return;   // 바뀐 게 없으면 다시 그리지 않는다('한 번 더' 상태가 풀리지 않게)
    sig = s; D = d;
    if (!D.local) edit = false;
    tab = Math.max(0, Math.min(D.pages.length - 1, parseInt(localStorage.getItem(TAB_KEY), 10) || 0));
    render();
  }
  const poll = DD.loop(async () => { await load(); return pendingIcons() && iconTries++ < 4 ? 2000 : 30000; }, 30000);

  function showError(msg) { tabsEl.hidden = true; noteEl.hidden = true; gridEl.replaceChildren(el("div", "dk-msg", msg)); }

  // ---------- 그리기 ----------
  function render() { renderTabs(); renderGrid(); renderNote(); }

  function setTab(i) { tab = i; try { localStorage.setItem(TAB_KEY, String(i)); } catch { /* 저장 못 해도 지금 화면은 바꾼다 */ } }

  function renderTabs() {
    const showTabs = D.pages.length > 1 || D.local;
    tabsEl.hidden = !showTabs;
    if (!showTabs) return;
    const items = D.pages.map((p, i) => {
      const b = el("button", "dk-tab" + (i === tab ? " on" : ""), p.name); b.type = "button";
      if (edit && i === tab) { b.title = "이름 바꾸기·지우기"; b.textContent = p.name + " ✎"; }
      b.onclick = () => { if (edit && i === tab) { openPageSheet(i); return; } setTab(i); render(); };
      return b;
    });
    if (edit && D.pages.length < lim().pages) {
      const add = el("button", "dk-tab add", "+ 페이지"); add.type = "button"; add.onclick = addPage; items.push(add);
    }
    items.push(el("span", "sp"));
    if (D.local) {
      const eb = el("button", "dk-edit" + (edit ? " on" : ""), edit ? "✓ 편집 끝" : "✎ 편집"); eb.type = "button";
      eb.title = "버튼 만들기·고치기는 이 PC 화면에서만 됩니다";
      eb.onclick = () => { edit = !edit; render(); };
      items.push(eb);
    }
    tabsEl.replaceChildren(...items);
  }

  function renderGrid() {
    const page = D.pages[tab] || { buttons: [] };
    const bySlot = {};
    for (const b of page.buttons) bySlot[b.slot] = b;
    gridEl.classList.toggle("editing", edit);
    const cells = [];
    for (let s = 0; s < SLOTS; s++) {
      const b = bySlot[s];
      if (b) cells.push(buttonEl(b, s));
      else if (edit) {
        const c = el("button", "dk-btn empty add"); c.type = "button";
        c.append(el("span", "dk-plus", "+")); c.setAttribute("aria-label", `${s + 1}번 칸에 버튼 만들기`);
        c.onclick = () => openEditor(s, null); cells.push(c);
      } else cells.push(el("div", "dk-btn empty"));
    }
    gridEl.replaceChildren(...cells);
  }

  function renderNote() {
    const empty = !(D.pages[tab]?.buttons.length);
    let msg = "";
    if (edit) msg = "칸을 눌러 버튼을 만들거나 고칩니다 · 단축키·글자는 누르는 순간 PC 앞에 떠 있는 창으로 갑니다";
    else if (empty) msg = D.local ? "오른쪽 위 '✎ 편집'을 눌러 버튼을 만드세요"
      : `버튼은 PC에서 http://localhost:${location.port || 80} 을 열고 이 페이지의 '편집'으로 만듭니다`;
    noteEl.textContent = msg; noteEl.hidden = !msg;
  }

  function iconEl(b) {
    const ico = el("span", "dk-ico");
    if (b.icon) { ico.classList.add("emo"); ico.textContent = b.icon; }
    else if (b.app_icon) {   // 이 PC의 실행 파일에서 뽑은 아이콘(외부 로고 없음)
      const img = el("img"); img.alt = ""; img.src = "/api/icon/" + encodeURIComponent(b.app_icon);
      img.onerror = () => { ico.innerHTML = glyphHTML(b.kind); };
      ico.append(img);
    } else ico.innerHTML = glyphHTML(b.kind);
    return ico;
  }

  function buttonEl(b, s) {
    const btn = el("button", "dk-btn c-" + (b.color || "none")); btn.type = "button";
    const lab = el("span", "dk-lab", b.label);
    btn.append(iconEl(b), lab);
    if (b.confirm) btn.append(el("span", "x2", "×2"));
    if (b.n > 1) btn.append(el("span", "dk-n", `${b.n}단계`));
    btn.title = b.label + (b.confirm ? " (3초 안에 한 번 더 눌러야 실행)" : "");
    btn.setAttribute("aria-label", b.label);
    if (edit) { btn.onclick = () => openEditor(s, b); return btn; }
    btn.onclick = () => { if (!btn.classList.contains("busy")) press(btn, b, lab); };
    return btn;
  }

  // 두 번 눌러야 하는 버튼: 서버가 첫 누름에 {armed: true}로 답하고(4초 유효) 두 번째 누름에 실행한다.
  // 화면만 막으면 API를 한 번 부르는 것으로 바로 실행되므로 서버가 지킨다.
  async function press(btn, b, lab) {
    btn.classList.add("busy");
    const r = await api("/api/deck/run/" + encodeURIComponent(b.id), {});
    btn.classList.remove("busy");
    clearTimeout(btn._arm);
    if (r.ok && r.data.armed) {
      btn.classList.add("arm"); lab.textContent = "한 번 더";
      btn._arm = setTimeout(() => { btn.classList.remove("arm"); lab.textContent = b.label; }, 3000);
      return;
    }
    btn.classList.remove("arm"); lab.textContent = b.label;
    btn.classList.remove("ok", "bad"); void btn.offsetWidth;   // 같은 버튼을 빨리 다시 눌러도 깜빡임이 보이게
    btn.classList.add(r.ok ? "ok" : "bad");
    setTimeout(() => btn.classList.remove("ok", "bad"), 700);
    if (!r.ok) {
      toast(r.data.error || "실행 실패", true);
      if (r.status === 404) { sig = ""; load(); }   // PC에서 지운 버튼: 목록을 새로 받는다
    } else if (r.data.mock) toast(`${b.label} 실행 (MOCK)`);
    // 전원 끄기가 든 버튼: 서버가 바로 끄지 않고 카운트다운을 건다(앞 단계가 끝난 뒤). 걸리면 큰 [취소] 창
    if (r.ok && (b.countdown || r.data.countdown)) DDPower.watch(20000);
  }

  // ---------- 고치기(이 PC 화면에서만) ----------
  // 지금 덱을 저장용 모양으로 복사(서버가 준 화면용 값은 뺀다)
  const clonePages = () => D.pages.map(p => ({ name: p.name, buttons: p.buttons.map(b => ({
    id: b.id, slot: b.slot, label: b.label, icon: b.icon, color: b.color, confirm: !!b.confirm_set,
    steps: JSON.parse(JSON.stringify(b.steps || [])) })) }));

  function cleanStep(s) {
    switch (s.type) {
      case "keys": return { type: "keys", keys: String(s.keys || "").replace(/\+…$/, "").trim() };
      case "open": return { type: "open", target: String(s.target || "").trim() };
      case "action": return { type: "action", action: s.action };
      case "wait": return { type: "wait", ms: Number(s.ms) };
      default: return { type: "text", text: String(s.text || "") };
    }
  }
  function newStep(t) {
    return { keys: { type: "keys", keys: "" }, open: { type: "open", target: "" },
      action: { type: "action", action: D.actions?.[0]?.name }, wait: { type: "wait", ms: 300 },
      text: { type: "text", text: "" } }[t];
  }

  async function postSave(pages, btn, okMsg, onErr, nextTab) {
    if (btn) btn.disabled = true;
    const r = await api("/api/deck/save", { pages });
    if (btn) btn.disabled = false;
    if (!r.ok) {
      const msg = r.data.error || (r.status === 422 ? "입력 형식이 틀렸습니다" : "저장하지 못했습니다");
      if (onErr) onErr(msg); else toast(msg, true);
      return false;
    }
    stopCapture(); closeSheet();
    if (nextTab != null) setTab(nextTab);   // 저장이 된 뒤에만 탭을 옮긴다(실패하면 화면과 tab이 어긋나 다른 페이지에 저장됨)
    iconTries = 0; setData(r.data);
    poll.now();   // 새 아이콘이 있으면 곧 다시 묻는다
    toast(okMsg + (r.data.saved ? "" : " · 설정 파일에는 저장되지 않았습니다(MOCK 실행)"));
    return true;
  }

  let ed = null;   // {slot, isNew, draft}
  function openEditor(slot, b) {
    ed = { slot, isNew: !b, draft: b
      ? { id: b.id, slot, label: b.label, icon: b.icon || "", color: b.color || "none", confirm: !!b.confirm_set,
          steps: JSON.parse(JSON.stringify(b.steps || [])) }
      : { slot, label: "", icon: "", color: "none", confirm: false, steps: [] } };
    openSheet("deckedit"); sheet.classList.add("dksheet");
    drawEditor();
  }

  function field(label, ctl, tag = "label") { const f = el(tag, "dk-f"); f.append(el("span", null, label), ctl); return f; }
  function input(type, value, ph, on) {
    const i = el("input", "dk-in"); i.type = type; i.value = value ?? ""; i.placeholder = ph || "";
    i.autocomplete = "off"; i.spellcheck = false; i.oninput = () => on(i.value); return i;
  }
  function tool(txt, label, enabled, fn) {
    const b = el("button", null, txt); b.type = "button"; b.setAttribute("aria-label", label); b.title = label;
    b.disabled = !enabled; b.onclick = fn; return b;
  }

  function drawEditor(errMsg) {
    if (!ed || drawer?.type !== "deckedit") return;
    stopCapture();
    const d = ed.draft, L = lim();
    const st = sheet.querySelector(".sheetbody")?.scrollTop || 0;
    const body = el("div", "sheetbody dk-ed");
    const occupied = new Set((D.pages[tab]?.buttons || []).map(b => b.slot));

    const name = input("text", d.label, "비우면 첫 동작 이름", v => d.label = v); name.maxLength = 20;
    const icon = input("text", d.icon, "이모지 하나 (비우면 자동)", v => d.icon = v); icon.maxLength = 16;
    const row1 = el("div", "dk-row"); row1.append(field("이름", name), field("아이콘", icon));

    const sw = el("div", "dk-sw");
    for (const c of D.colors || ["none"]) {
      const b = el("button", "dk-swb c-" + c + (d.color === c ? " on" : "")); b.type = "button";
      b.title = COLOR_NAMES[c] || c; b.setAttribute("aria-label", "색: " + (COLOR_NAMES[c] || c));
      b.onclick = () => { d.color = c; drawEditor(); };
      sw.append(b);
    }

    const slotSel = el("select", "dk-in");
    for (let s = 0; s < SLOTS; s++) {
      const o = el("option", null, `${s + 1}번 칸 (${Math.floor(s / COLS) + 1}줄 ${s % COLS + 1}번째)` + (occupied.has(s) && s !== ed.slot ? " · 있는 버튼과 자리 바꿈" : ""));
      o.value = String(s); if (s === d.slot) o.selected = true; slotSel.append(o);
    }
    slotSel.onchange = () => { d.slot = Number(slotSel.value); };

    const cf = el("label", "dk-chk"); const cb = el("input"); cb.type = "checkbox"; cb.checked = d.confirm;
    cb.onchange = () => { d.confirm = cb.checked; };
    cf.append(cb, el("span", null, "두 번 눌러야 실행 (실수 방지 · 화면 잠금·모니터 끄기는 늘 두 번)"));

    const list = el("div", "dk-steps");
    d.steps.forEach((s, i) => list.append(stepRow(s, i)));
    if (!d.steps.length) list.append(el("div", "dk-empty", "아래에서 할 동작을 하나 이상 추가하세요. 여러 개면 위에서부터 차례로 합니다(매크로)."));
    const adds = el("div", "dk-adds");
    if (d.steps.length < L.steps) {
      for (const t of ["keys", "open", "action", "wait", "text"]) {
        const b = el("button", "dk-addb", "+ " + STEP_NAMES[t]); b.type = "button";
        b.onclick = () => { d.steps.push(newStep(t)); drawEditor(); sheet.querySelector(".dk-step:last-child .dk-in")?.focus(); };
        adds.append(b);
      }
    } else adds.append(el("span", "sub", `동작은 ${L.steps}개까지입니다`));

    const acts = el("div", "actions");
    const save = el("button", "btn", "저장"); save.type = "button"; save.onclick = () => saveEditor(save);
    acts.append(save);
    if (!ed.isNew) {
      const del = el("button", "btn danger", "이 버튼 지우기"); del.type = "button";
      del.onclick = () => {
        if (!del.classList.contains("solid")) { del.classList.add("solid"); del.textContent = "한 번 더 누르면 지웁니다"; return; }
        const pages = clonePages();
        pages[tab].buttons = pages[tab].buttons.filter(b => b.id !== d.id);
        postSave(pages, del, "버튼을 지웠습니다", (m) => drawEditor(m));
      };
      acts.append(del);
    }

    body.append(row1, field("색", sw, "div"), field("자리", slotSel), cf, el("div", "dk-h", "할 동작 (위에서부터 차례로)"), list, adds);
    if (errMsg) body.append(el("div", "note warn", errMsg));
    body.append(acts, el("div", "note",
      "· 단축키·글자는 누르는 순간 PC 앞에 떠 있는 창으로 갑니다. 관리자 권한으로 실행한 창에는 Windows가 넣어 주지 않습니다.\n"
      + "· 열기: 탐색기에서 파일·폴더를 Shift+오른쪽 클릭 → '경로로 복사' 후 붙여 넣으세요. https:// 웹 주소, steam:// 등도 됩니다.\n"
      + "· '⌨ 눌러서 입력'으로 못 받는 키(Win 조합, Ctrl+W 등)는 직접 적습니다: win+shift+s\n"
      + "· 키 이름: ctrl alt shift win, a–z, 0–9, f1–f24, enter esc tab space backspace delete insert home end pageup pagedown, "
      + "up down left right, printscreen, volumeup volumedown volumemute, playpause nexttrack prevtrack, hangul, num0–num9"));
    sheet.replaceChildren(head(ed.isNew ? `버튼 만들기 · ${ed.slot + 1}번 칸` : "버튼 고치기"), body);
    body.scrollTop = st;
  }

  function stepRow(s, i) {
    const d = ed.draft, L = lim();
    const row = el("div", "dk-step");
    row.append(el("span", "dk-sn", `${i + 1}. ${STEP_NAMES[s.type] || s.type}`));
    const ctl = el("div", "dk-sc");
    if (s.type === "keys") {
      const inp = input("text", s.keys, "예: ctrl+shift+m", v => s.keys = v);
      const cap = el("button", "dk-cap", "⌨ 눌러서 입력"); cap.type = "button";
      cap.onclick = () => (capture?.btn === cap ? stopCapture() : startCapture(inp, cap, s));
      ctl.append(inp, cap);
    } else if (s.type === "open") {
      ctl.append(input("text", s.target, "C:\\폴더\\앱.exe · 폴더 · https://…", v => s.target = v));
    } else if (s.type === "action") {
      const sel = el("select", "dk-in");
      for (const a of D.actions || []) {
        const o = el("option", null, a.label + (a.confirm ? " (두 번 누르기)" : "")); o.value = a.name;
        if (a.name === s.action) o.selected = true; sel.append(o);
      }
      sel.onchange = () => { s.action = sel.value; };
      ctl.append(sel);
    } else if (s.type === "wait") {
      const inp = input("number", s.ms, "ms", v => s.ms = v); inp.min = "10"; inp.max = String(L.wait_ms); inp.step = "50";
      ctl.append(inp, el("span", "sub", "ms (1000 = 1초)"));
    } else if (s.type === "text") {
      const ta = el("textarea", "dk-in"); ta.rows = 2; ta.maxLength = L.text; ta.value = s.text || "";
      ta.placeholder = "입력할 글자 (줄바꿈은 Enter로 들어갑니다)"; ta.spellcheck = false;
      ta.oninput = () => { s.text = ta.value; };
      ctl.append(ta);
    }
    const tools = el("div", "dk-st");
    const mv = (j) => { [d.steps[i], d.steps[j]] = [d.steps[j], d.steps[i]]; drawEditor(); };
    tools.append(tool("↑", "위로", i > 0, () => mv(i - 1)), tool("↓", "아래로", i < d.steps.length - 1, () => mv(i + 1)),
      tool("✕", "빼기", true, () => { d.steps.splice(i, 1); drawEditor(); }));
    row.append(ctl, tools);
    return row;
  }

  function saveEditor(btn) {
    const d = ed.draft;
    if (!d.steps.length) { drawEditor("할 동작을 하나 이상 추가하세요"); return; }
    const pages = clonePages(), pg = pages[tab];
    if (!pg) { drawEditor("페이지가 바뀌었습니다. 닫고 다시 열어 주세요"); return; }
    if (d.id) pg.buttons = pg.buttons.filter(b => b.id !== d.id);
    const other = pg.buttons.find(b => b.slot === d.slot);
    if (other) other.slot = ed.slot;   // 고른 칸에 버튼이 있으면 자리를 바꾼다
    const nb = { slot: d.slot, label: d.label.trim(), icon: d.icon.trim(), color: d.color, confirm: d.confirm, steps: d.steps.map(cleanStep) };
    if (d.id) nb.id = d.id;
    pg.buttons.push(nb);
    postSave(pages, btn, "저장했습니다", (m) => drawEditor(m));
  }

  // ---------- 페이지(탭) ----------
  function addPage() {
    const pages = clonePages();
    pages.push({ name: `페이지 ${pages.length + 1}`, buttons: [] });
    postSave(pages, null, "페이지를 만들었습니다", null, pages.length - 1);
  }
  function openPageSheet(i) {
    openSheet("deckpage");
    const p = D.pages[i], body = el("div", "sheetbody dk-ed");
    const name = input("text", p.name, "페이지 이름", () => {}); name.maxLength = 12;
    const acts = el("div", "actions");
    const save = el("button", "btn", "이름 저장"); save.type = "button";
    save.onclick = () => { const pages = clonePages(); pages[i].name = name.value.trim() || `페이지 ${i + 1}`; postSave(pages, save, "이름을 바꿨습니다"); };
    acts.append(save);
    if (i > 0) {
      const left = el("button", "btn", "← 앞으로"); left.type = "button";
      left.onclick = () => { const pages = clonePages(); [pages[i - 1], pages[i]] = [pages[i], pages[i - 1]]; postSave(pages, left, "순서를 바꿨습니다", null, i - 1); };
      acts.append(left);
    }
    if (D.pages.length > 1) {
      const del = el("button", "btn danger", "페이지 지우기"); del.type = "button";
      del.onclick = () => {
        if (!del.classList.contains("solid")) { del.classList.add("solid"); del.textContent = `버튼 ${p.buttons.length}개도 함께 지웁니다 · 한 번 더`; return; }
        const pages = clonePages(); pages.splice(i, 1);
        postSave(pages, del, "페이지를 지웠습니다", null, Math.max(0, i - 1));
      };
      acts.append(del);
    }
    body.append(field("이름", name), acts);
    sheet.replaceChildren(head("페이지"), body);
    name.focus();
  }

  // ---------- 단축키 받기(PC 키보드로 눌러서) ----------
  let capture = null;   // {inp, btn, s}
  function startCapture(inp, btn, s) {
    stopCapture();
    capture = { inp, btn, s };
    btn.classList.add("on"); btn.textContent = "키를 누르세요…";
    btn.focus();
    btn.addEventListener("blur", () => { if (capture?.btn === btn) stopCapture(); }, { once: true });   // 다른 칸을 누르면 받기 끝(타이핑이 빨려 들어가지 않게)
  }
  function stopCapture() {
    if (!capture) return;
    const c = capture; capture = null;
    c.btn.classList.remove("on"); c.btn.textContent = "⌨ 눌러서 입력";
    if (c.inp.value.endsWith("…")) c.inp.value = c.s.keys || "";   // 수정 키만 누르다 멈춘 표시는 실제 값으로 되돌림
  }
  const CODE = { Enter: "enter", NumpadEnter: "enter", Escape: "esc", Tab: "tab", Space: "space", Backspace: "backspace",
    Delete: "delete", Insert: "insert", Home: "home", End: "end", PageUp: "pageup", PageDown: "pagedown",
    ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", PrintScreen: "printscreen",
    CapsLock: "capslock", NumLock: "numlock", ScrollLock: "scrolllock", Pause: "pause", ContextMenu: "menu",
    NumpadMultiply: "nummultiply", NumpadAdd: "numplus", NumpadSubtract: "numminus", NumpadDecimal: "numdot", NumpadDivide: "numslash",
    Minus: "minus", Equal: "equals", Comma: "comma", Period: "period", Slash: "slash", Semicolon: "semicolon", Quote: "quote",
    BracketLeft: "bracketleft", BracketRight: "bracketright", Backslash: "backslash", Backquote: "backquote",
    AudioVolumeUp: "volumeup", AudioVolumeDown: "volumedown", AudioVolumeMute: "volumemute",
    MediaPlayPause: "playpause", MediaTrackNext: "nexttrack", MediaTrackPrevious: "prevtrack", MediaStop: "mediastop",
    Lang1: "hangul", Lang2: "hanja", HangulMode: "hangul", HanjaMode: "hanja" };
  function codeName(code) {
    if (/^(Control|Shift|Alt|Meta|OS)(Left|Right)?$/.test(code)) return null;   // 수정 키만: 다음 키를 기다린다
    let m;
    if ((m = /^Key([A-Z])$/.exec(code))) return m[1].toLowerCase();
    if ((m = /^Digit(\d)$/.exec(code))) return m[1];
    if ((m = /^F(\d{1,2})$/.exec(code))) return "f" + m[1];
    if ((m = /^Numpad(\d)$/.exec(code))) return "num" + m[1];
    return CODE[code];
  }
  document.addEventListener("keydown", (e) => {
    if (!capture) return;
    if (drawer?.type !== "deckedit" || !capture.inp.isConnected) { capture = null; return; }
    if (e.target !== capture.btn) { stopCapture(); return; }
    e.preventDefault(); e.stopPropagation();
    const mods = [];
    if (e.ctrlKey) mods.push("ctrl"); if (e.altKey) mods.push("alt"); if (e.shiftKey) mods.push("shift"); if (e.metaKey) mods.push("win");
    const k = codeName(e.code);
    if (k === null) { capture.inp.value = mods.join("+") + "+…"; return; }
    if (!k) { toast("이 키는 눌러서 받을 수 없습니다 · 직접 적어 주세요", true); return; }
    const combo = [...mods, k].join("+");
    capture.inp.value = combo; capture.s.keys = combo;
    stopCapture();
  }, true);

  // ---------- 페이지 등록 ----------
  function mount(sec) {
    root = el("div", "dk");
    tabsEl = el("div", "dk-tabs");
    gridEl = el("div", "dk-grid");
    noteEl = el("div", "dk-note"); noteEl.hidden = true;
    gridEl.append(el("div", "dk-msg", "불러오는 중…"));
    root.append(tabsEl, gridEl, noteEl);
    sec.append(root);
  }
  DD.register({ id: "deck", title: "버튼", mount,
    start() { poll.start(); },
    stop() { poll.stop(); stopCapture(); } });
})();
