// v3 2번 페이지: 일정(구글 캘린더, 읽기 전용) · 할 일(구글 Tasks, 추가·완료만)
(function () {
  const README_URL = "https://github.com/starhead0327/desk-dashboard#google-setup";
  const S = { root: null, week: 0, data: null, next: null, hours: [8, 24], tasks: null, listId: localStorage.getItem("dd_tasklist") || "",
              tick: 0, clock: null, undo: null, busy: false };
  const pad2 = (n) => String(n).padStart(2, "0");
  const hm = (d) => `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  const ymd = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  const parseDay = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
  const WD = ["일", "월", "화", "수", "목", "금", "토"];
  const color = (c) => (typeof c === "string" && /^#[0-9a-f]{3,8}$/i.test(c)) ? c : "#338ced";
  const plain = (html) => html ? (new DOMParser().parseFromString(String(html), "text/html").body.textContent || "") : "";

  function mount(sec) {
    sec.innerHTML = `
      <div class="sch">
        <section class="card" id="schWeek">
          <div class="sch-head">
            <h2 id="schTitle">이번 주</h2>
            <div class="sch-nav">
              <button type="button" id="schPrev" aria-label="이전 주">‹ 이전 주</button>
              <button type="button" id="schToday">이번 주</button>
              <button type="button" id="schNextW" aria-label="다음 주">다음 주 ›</button>
            </div>
            <span class="sp"></span>
            <div class="sch-next" id="schNext"></div>
            <span class="badge warn" id="schMock" hidden>예시</span>
          </div>
          <div class="sch-note" id="schNote" hidden></div>
          <div class="wk" id="schGrid"></div>
        </section>
        <section class="card" id="schTasks">
          <div class="sch-head"><h2>할 일</h2><span class="badge warn" id="tkMock" hidden>예시</span><span class="sp"></span><select class="tk-sel" id="tkSel" aria-label="할 일 목록"></select></div>
          <form class="tk-add" id="tkForm" autocomplete="off">
            <input id="tkTitle" type="text" maxlength="500" placeholder="새 할 일" enterkeyhint="done" aria-label="새 할 일 제목">
            <input id="tkDue" type="date" aria-label="마감일(선택)" title="마감일(선택)">
            <button type="submit" id="tkAddBtn">추가</button>
          </form>
          <div class="tk-list" id="tkList"></div>
        </section>
      </div>`;
    S.root = sec;
    $("schPrev").onclick = () => { S.week = Math.max(-52, S.week - 1); loadWeek(); };
    $("schNextW").onclick = () => { S.week = Math.min(52, S.week + 1); loadWeek(); };
    $("schToday").onclick = () => { S.week = 0; loadWeek(); };
    $("tkSel").onchange = (e) => { S.listId = e.target.value; localStorage.setItem("dd_tasklist", S.listId); loadTasks(); };
    $("tkForm").onsubmit = (e) => { e.preventDefault(); addTask(); };
  }

  // ---------- 주간 시간표 ----------
  async function loadWeek() {
    const r = await api("/api/schedule?week=" + S.week);
    if (!r.ok) { if (!S.data) $("schGrid").textContent = r.data.error || "일정을 불러오지 못했습니다"; return; }
    S.data = r.data.week; S.next = r.data.next; S.hours = r.data.hours || [8, 24];
    const st = r.data.status || S.data.status || {};
    $("schMock").hidden = S.data.source !== "mock";
    const note = $("schNote");
    if (!st.connected) {
      note.hidden = false; note.replaceChildren();
      const mockMode = st.reason === "mock_mode";
      note.append(el("b", null, mockMode ? "mock 모드 · " : "구글 연결 필요 · "),
        document.createTextNode((mockMode ? "가짜 일정과 할 일을 보여 줍니다" : (st.message || "secrets/credentials.json과 첫 로그인이 필요합니다") + " — 지금은 예시 일정입니다") + ". 설정 방법: "));
      const a = el("a", null, "README › 일정·할 일(구글) 연결"); a.href = README_URL; a.target = "_blank"; a.rel = "noopener";
      note.append(a);
    } else if (S.data.error) { note.hidden = false; note.textContent = "구글 응답 오류 · 마지막으로 받은 일정을 보여 줍니다 (" + S.data.error + ")"; }
    else note.hidden = true;
    renderWeek(); renderNext();
  }

  function layoutDay(evs) {
    // 겹치는 일정은 같은 묶음 안에서 칸을 나눠 나란히 놓는다.
    evs.sort((a, b) => a.s - b.s || b.e - a.e);
    let group = [], groupEnd = -1;
    const flush = () => { const n = Math.max(...group.map(g => g.lane)) + 1; group.forEach(g => g.lanes = n); group = []; };
    for (const ev of evs) {
      if (group.length && ev.s >= groupEnd) flush(), groupEnd = -1;
      const used = new Set(group.filter(g => g.e > ev.s).map(g => g.lane));
      let lane = 0; while (used.has(lane)) lane++;
      ev.lane = lane; group.push(ev); groupEnd = Math.max(groupEnd, ev.e);
    }
    if (group.length) flush();
    return evs;
  }

  // 시간표 세로 범위: 설정(schedule.hours) 안에서 이번 주 일정이 실제로 있는 시간대(+ 지금 시각)만.
  // 빈 시간이 줄어든 만큼 일정 칸이 커진다. 최소 8시간은 보여 준다.
  const MIN_SPAN_H = 8;
  function viewHours(d, days, today) {
    const [c0, c1] = S.hours;
    let lo = 24, hi = 0;
    for (const day of days) {
      const d0 = day.getTime(), d1 = d0 + 86400000;
      for (const e of d.events || []) {
        if (e.all_day) continue;
        const s = new Date(e.start).getTime(), en = new Date(e.end || e.start).getTime();
        if (!(s < d1 && en > d0)) continue;
        lo = Math.min(lo, Math.floor((Math.max(s, d0) - d0) / 3600000));
        hi = Math.max(hi, Math.ceil((Math.min(en, d1) - d0) / 3600000));
      }
      if (ymd(day) === today) { const n = new Date(), h = n.getHours(); lo = Math.min(lo, h); hi = Math.max(hi, h + 1); }
    }
    lo = Math.max(c0, lo); hi = Math.min(c1, hi);
    if (lo >= hi) return [c0, c1];
    while (hi - lo < MIN_SPAN_H && (hi < c1 || lo > c0)) { if (hi < c1) hi++; if (hi - lo < MIN_SPAN_H && lo > c0) lo--; }
    return [lo, hi];
  }

  function renderWeek() {
    const d = S.data; if (!d) return;
    const grid = $("schGrid"), days = d.days.map(parseDay), today = ymd(new Date());
    const [h0, h1] = S.view = viewHours(d, days, today), span = (h1 - h0) * 60;
    const first = days[0], last = days[6];
    $("schTitle").textContent = (S.week === 0 ? "이번 주" : S.week === -1 ? "지난주" : S.week === 1 ? "다음 주" : `${S.week > 0 ? "+" : ""}${S.week}주`) +
      ` · ${first.getMonth() + 1}월 ${first.getDate()}일–${last.getMonth() === first.getMonth() ? "" : last.getMonth() + 1 + "월 "}${last.getDate()}일`;
    const cal = Object.fromEntries((d.calendars || []).map(c => [c.id, c]));
    const kids = [el("div")];
    days.forEach(day => { const h = el("div", "wk-dh" + (ymd(day) === today ? " today" : "")); h.append(el("b", null, String(day.getDate())), document.createTextNode(WD[day.getDay()])); kids.push(h); });
    // 종일 일정 줄
    kids.push(el("div", "wk-adl", "종일"));
    const allDay = (d.events || []).filter(e => e.all_day);
    // 표시 시간대(schedule.hours) 밖에 통째로 있는 일정은 격자 경계에 잘못 그리지 않고 종일 줄에 시각과 함께 둔다
    const inDay = (e, day) => {
      const d0 = day.getTime(), s = new Date(e.start).getTime(), en = new Date(e.end || e.start).getTime();
      if (!(s < d0 + 86400000 && (en > d0 || (en === s && s >= d0)))) return null;
      const sm = (Math.max(s, d0) - d0) / 60000, em = (Math.min(en, d0 + 86400000) - d0) / 60000;
      return { s, en, sm, em, outside: em <= h0 * 60 || sm >= h1 * 60 };
    };
    days.forEach(day => {
      const cell = el("div", "wk-ad"), key = ymd(day);
      for (const e of d.events || []) {
        if (e.all_day) continue;
        const r = inDay(e, day); if (!r || !r.outside) continue;
        const c = el("button", "adchip", `${hm(new Date(e.start))} ${e.title || "(제목 없음)"}`); c.type = "button";
        c.style.setProperty("--c", color(e.color || cal[e.calendar_id]?.color));
        c.onclick = () => openEvent(e, cal); cell.append(c);
      }
      for (const e of allDay) {
        // 서버가 종일 일정의 끝 날짜를 '마지막 날 포함'으로 바꿔 준다(구글 원본은 다음 날 배제)
        const s = e.start.slice(0, 10), en = (e.end || e.start).slice(0, 10);
        if (s === key || (s < key && key <= en)) {
          const c = el("button", "adchip", e.title || "(제목 없음)"); c.type = "button"; c.style.setProperty("--c", color(e.color || cal[e.calendar_id]?.color));
          c.onclick = () => openEvent(e, cal); cell.append(c);
        }
      }
      kids.push(cell);
    });
    // 시간 격자
    const body = el("div", "wk-body"), hours = el("div", "wk-hours");
    for (let h = h0; h <= h1; h++) { const s = el("span", null, pad2(h % 24)); s.style.top = ((h - h0) * 60 / span * 100) + "%"; hours.append(s); }
    body.append(hours);
    const now = new Date();
    days.forEach(day => {
      const col = el("div", "wk-col" + (ymd(day) === today ? " today" : "")); col.dataset.day = ymd(day);
      for (let h = h0 + 1; h < h1; h++) { const l = el("div", "wk-line"); l.style.top = ((h - h0) * 60 / span * 100) + "%"; col.append(l); }
      const evs = [];
      for (const e of d.events || []) {
        if (e.all_day) continue;
        const r = inDay(e, day); if (!r || r.outside) continue;
        const sm = Math.max(h0 * 60, Math.min(h1 * 60 - 15, r.sm));
        const em = Math.max(sm + 15, Math.min(h1 * 60, r.em));
        evs.push({ ev: e, s: sm, e: em, endRaw: r.en });
      }
      for (const v of layoutDay(evs)) {
        const ev = v.ev, b = el("button", "ev" + (v.endRaw < now.getTime() ? " past" : "")); b.type = "button";
        b.style.setProperty("--c", color(ev.color || cal[ev.calendar_id]?.color));
        b.style.top = ((v.s - h0 * 60) / span * 100) + "%";
        b.style.height = `calc(${(v.e - v.s) / span * 100}% - 2px)`;
        b.style.left = `calc(${v.lane / v.lanes * 100}% + 2px)`; b.style.width = `calc(${100 / v.lanes}% - 4px)`;
        const st = new Date(ev.start), en = new Date(ev.end || ev.start);
        b.append(el("b", null, ev.title || "(제목 없음)"), el("span", null, `${hm(st)}–${hm(en)}` + (ev.location ? " · " + ev.location : "")));
        b.onclick = () => openEvent(ev, cal);
        col.append(b);
      }
      body.append(col);
    });
    const nl = el("div", "wk-now"); nl.id = "schNow"; body.append(nl);
    kids.push(body);
    grid.replaceChildren(...kids);
    placeNow();
  }

  function placeNow() {
    const nl = $("schNow"); if (!nl || !S.data) return;
    const now = new Date(), key = ymd(now), [h0, h1] = S.view || S.hours;
    const min = now.getHours() * 60 + now.getMinutes();
    // 빨간 선은 오늘 칸 안에만 긋는다(자정이 지나면 다음 날 칸으로 옮김)
    const col = nl.closest(".wk-body")?.querySelector(`.wk-col[data-day="${key}"]`);
    // 지금 시각이 좁혀 둔 범위를 벗어났지만 설정 범위 안이면(정각을 넘김 등) 범위를 다시 계산해 그린다 — 다음 일정 갱신(60초)을 기다리지 않게
    const [c0, c1] = S.hours;
    if (col && (min < h0 * 60 || min > h1 * 60) && min >= c0 * 60 && min <= c1 * 60) { renderWeek(); return; }
    const visible = !!col && min >= h0 * 60 && min <= h1 * 60;
    nl.hidden = !visible;
    if (col && nl.parentElement !== col) col.append(nl);
    if (visible) nl.style.top = ((min - h0 * 60) / ((h1 - h0) * 60) * 100) + "%";
  }

  function renderNext() {
    const box = $("schNext"); box.replaceChildren();
    const n = S.next; if (!n) { box.append(document.createTextNode("다음 일정 없음")); return; }
    const mins = Math.round((new Date(n.start).getTime() - Date.now()) / 60000);
    const when = mins <= 0 ? "지금" : mins < 60 ? `${mins}분 후` : mins < 1440 ? `${Math.floor(mins / 60)}시간 ${mins % 60}분 후` : `${Math.floor(mins / 1440)}일 후`;
    box.append(document.createTextNode("다음 일정"), el("b", null, n.title || "(제목 없음)"), el("span", "in", "· " + when));
  }

  function openEvent(e, cal) {
    openSheet("event");
    const st = e.all_day ? parseDay(e.start.slice(0, 10)) : new Date(e.start), en = e.all_day ? null : new Date(e.end || e.start);
    const fmtD = (d) => `${d.getMonth() + 1}월 ${d.getDate()}일(${WD[d.getDay()]})`;
    let when;
    if (e.all_day) {
      const last = parseDay((e.end || e.start).slice(0, 10));
      when = ymd(st) >= ymd(last) ? `${fmtD(st)} 종일` : `${fmtD(st)} – ${fmtD(last)} 종일`;
    } else when = ymd(st) === ymd(en) ? `${fmtD(st)} ${hm(st)}–${hm(en)}` : `${fmtD(st)} ${hm(st)} – ${fmtD(en)} ${hm(en)}`;
    sheet.append(head(e.title || "(제목 없음)", cal[e.calendar_id]?.name || null));
    const body = el("div", "sheetbody");
    body.append(kv([["시간", when], ["장소", e.location || ""], ["캘린더", cal[e.calendar_id]?.name || ""]]));
    const desc = plain(e.description).trim();
    if (desc) { const p = el("p", null, desc); p.style.cssText = "white-space:pre-wrap;color:var(--muted);font-size:var(--fs-s);line-height:1.5;margin-top:14px;-webkit-user-select:text;user-select:text"; body.append(p); }
    const ro = el("p", null, "읽기 전용 · 수정은 구글 캘린더에서"); ro.style.cssText = "color:var(--dim);font-size:var(--fs-xs);margin-top:12px"; body.append(ro);
    sheet.append(body);
  }

  // ---------- 할 일 ----------
  async function loadTasks() {
    const r = await api("/api/tasks" + (S.listId ? "?list_id=" + encodeURIComponent(S.listId) : ""));
    if (!r.ok) { if (!S.tasks) $("tkList").replaceChildren(el("div", "tk-empty", r.data.error || "할 일을 불러오지 못했습니다")); return; }
    S.tasks = r.data;
    $("tkMock").hidden = r.data.source !== "mock";
    if (r.data.list_id && r.data.list_id !== S.listId) { S.listId = r.data.list_id; localStorage.setItem("dd_tasklist", S.listId); }
    const sel = $("tkSel"), lists = r.data.lists || [];
    const sig = JSON.stringify(lists);
    if (sel.dataset.sig !== sig) {
      sel.dataset.sig = sig;
      sel.replaceChildren(...lists.map(l => { const o = el("option", null, l.title || "(이름 없음)"); o.value = l.id; return o; }));
    }
    sel.value = S.listId;
    renderTasks();
  }

  function dueText(t) {
    if (!t.due) return "";
    const d = parseDay(t.due), today = parseDay(ymd(new Date()));
    const diff = Math.round((d - today) / 86400000);
    const md = `${d.getMonth() + 1}/${d.getDate()}`;
    return t.overdue ? `기한 지남 · ${md}` : diff === 0 ? "오늘까지" : diff === 1 ? "내일까지" : `${md}까지`;
  }

  function renderTasks() {
    const list = $("tkList"), items = (S.tasks?.tasks || []).filter(t => !S.hiddenIds?.has(t.id));
    if (!items.length) { list.replaceChildren(el("div", "tk-empty", "남은 할 일이 없습니다")); return; }
    list.replaceChildren(...items.map(t => {
      const row = el("div", "tk" + (t.overdue ? " over" : ""));
      const ck = el("button", "ck"); ck.type = "button"; ck.setAttribute("aria-label", `완료: ${t.title}`);
      ck.onclick = () => complete(t);
      const tx = el("div", "t"); tx.append(el("b", null, t.title || "(제목 없음)"));
      const sub = [dueText(t), (t.notes || "").split("\n")[0]].filter(Boolean);
      if (sub.length) { const s = el("span", t.due ? "due" : null, sub.join(" · ")); tx.append(s); }
      row.append(ck, tx); return row;
    }));
  }

  async function addTask() {
    const title = $("tkTitle").value.trim(), due = $("tkDue").value || null;
    if (!title || S.busy) return;
    S.busy = true; $("tkAddBtn").disabled = true;
    const r = await api("/api/tasks", { list_id: S.listId || null, title, due });
    S.busy = false; $("tkAddBtn").disabled = false;
    if (r.ok) { $("tkTitle").value = ""; $("tkDue").value = ""; toast("할 일을 추가했습니다"); loadTasks(); }
    else toast(r.data.error || "추가하지 못했습니다", true);
  }

  async function complete(t) {
    S.hiddenIds = S.hiddenIds || new Set(); S.hiddenIds.add(t.id); renderTasks();  // 바로 사라지게
    const listId = S.listId;
    const r = await api("/api/tasks/done", { list_id: listId || null, task_id: t.id, done: true });
    if (!r.ok) { S.hiddenIds.delete(t.id); renderTasks(); toast(r.data.error || "완료 처리하지 못했습니다", true); return; }
    showUndo(t, listId);
    loadTasks().then(() => S.hiddenIds.delete(t.id));
  }

  function showUndo(t, listId) {
    S.undo?.remove(); clearTimeout(S.undoTimer);
    const bar = el("div", "undo"); bar.setAttribute("role", "status");
    bar.append(el("span", null, `완료: ${t.title}`));
    const b = el("button", null, "되돌리기"); b.type = "button";
    b.onclick = async () => {
      bar.remove(); S.undo = null;
      const r = await api("/api/tasks/done", { list_id: listId || null, task_id: t.id, done: false });
      toast(r.ok ? "되돌렸습니다" : (r.data.error || "되돌리지 못했습니다"), !r.ok); loadTasks();
    };
    bar.append(b, el("i"));
    document.body.append(bar); S.undo = bar;
    S.undoTimer = setTimeout(() => { bar.remove(); if (S.undo === bar) S.undo = null; }, 5000);
  }

  // ---------- 폴링: 이 페이지가 보일 때만 ----------
  const loop = DD.loop(async () => {
    S.tick++;
    const jobs = [loadTasks()];                       // 할 일: 30초마다(서버 캐시 1분)
    if (S.tick % 2 === 1 || !S.data) jobs.push(loadWeek());  // 일정: 60초마다(서버 캐시 5분)
    await Promise.all(jobs);
    return 30000;
  }, 30000);

  DD.register({
    id: "schedule", title: "일정·할 일", mount,
    start() { S.tick = 0; loop.start(); clearInterval(S.clock); S.clock = setInterval(() => { placeNow(); renderNext(); }, 15000); },
    stop() { loop.stop(); clearInterval(S.clock); },
  });
})();
