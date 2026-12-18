// v3 3번 페이지: Claude Code 작업 현황(hooks로 받은 세션 상태). 승인은 PC에서 한다 — 여기서는 표시만.
(function () {
  const LABEL = { working: "작업 중", approval: "승인 대기", input: "입력 대기", done: "완료", ended: "종료" };
  const S = { data: null, sig: "", openId: null };
  const pad2 = (n) => String(n).padStart(2, "0");
  const clock = (t) => { if (!t) return ""; const d = new Date(t * 1000); return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };
  const dur = (s) => {
    if (!isNum(s)) return "";
    s = Math.max(0, Math.round(s));
    if (s < 60) return `${s}초`;
    const m = Math.floor(s / 60);
    return m < 60 ? `${m}분` : `${Math.floor(m / 60)}시간 ${m % 60}분`;
  };

  function mount(sec) {
    sec.innerHTML = `
      <div class="cc">
        <section class="card cc-top">
          <h2>Claude Code 작업</h2>
          <div class="cc-stat">오늘 맡긴 작업 <b id="ccTasks">–</b></div>
          <div class="cc-stat">완료 <b id="ccDone">–</b></div>
          <div class="cc-stat">평균 소요 <b id="ccAvg">–</b></div>
          <span class="sp"></span>
          <span class="badge warn" id="ccMock" hidden>MOCK</span>
          <span class="cc-note">승인은 PC에서 · 이 화면은 표시만 합니다</span>
        </section>
        <div class="cc-wait" id="ccWait"></div>
        <div class="cc-grid" id="ccGrid"></div>
      </div>`;
  }

  function card(s, big) {
    const b = el("button", "ss" + (big ? " big " + s.state : "")); b.type = "button";
    const h = el("div", "ss-h");
    h.append(el("b", null, s.project || "(폴더 없음)"), el("span", "sp"), el("span", "st " + s.state, LABEL[s.state] || s.state));
    b.append(h);
    const meta = el("div", "ss-meta num");
    if (s.started_at) meta.append(el("span", null, "시작 " + clock(s.started_at)));
    if (s.state === "working" && s.task_started_at) meta.append(el("span", null, "작업 " + dur(Date.now() / 1000 - s.task_started_at) + "째"));
    else if (isNum(s.task_s)) meta.append(el("span", null, "소요 " + dur(s.task_s)));
    if (isNum(s.elapsed_s)) meta.append(el("span", null, "세션 " + dur(s.elapsed_s)));
    b.append(meta);
    if (s.last_prompt) b.append(el("div", "ss-q", "“" + s.last_prompt + "”"));
    if (big && s.notification) b.append(el("div", "ss-hint", s.notification));
    const sm = s.summary;
    if (sm && sm.pending) b.append(el("div", "ss-sum", "요약 중…"));
    else if (sm && sm.lines?.length) b.append(el("div", "ss-sum", sm.lines[0]));
    const todos = sm?.todos || [];
    if (todos.length) {
      const left = todos.filter((_, i) => !(s.todos_done || [])[i]).length;
      b.append(el("div", "ss-todo", left ? `직접 할 일 ${left}개 남음` : "직접 할 일 모두 완료"));
    }
    b.onclick = () => openSession(s.id);
    return b;
  }

  function render() {
    const d = S.data; if (!d) return;
    const sig = JSON.stringify([d.sessions, d.today, Math.floor(Date.now() / 30000)]);  // 경과 시간은 30초 단위로만 다시 그림
    if (sig === S.sig) return;
    S.sig = sig;
    $("ccMock").hidden = !d.mock;
    $("ccTasks").textContent = d.today?.tasks ?? 0;
    $("ccDone").textContent = d.today?.done ?? 0;
    $("ccAvg").textContent = isNum(d.today?.avg_s) ? dur(d.today.avg_s) : "–";
    const list = d.sessions || [];
    // 크게 깜빡이는 카드는 응답이 필요한 세션만(승인 대기, 알림으로 온 입력 대기). 새로 연 세션은 일반 카드
    const isWait = (s) => s.waiting ?? (s.state === "approval" || s.state === "input");
    const waiting = list.filter(isWait);
    const rest = list.filter(s => !isWait(s));
    $("ccWait").replaceChildren(...waiting.map(s => card(s, true)));
    const grid = $("ccGrid");
    if (!list.length) {
      const e = el("div", "cc-empty");
      e.append(document.createTextNode("아직 받은 세션이 없습니다. Claude Code hooks를 설정하면 여기에 나타납니다. 설정 조각 출력: "),
        el("code", null, "python -m hooks.install --print"), document.createTextNode(" (README › Claude Code 작업 현황)"));
      grid.replaceChildren(e);
    } else grid.replaceChildren(...rest.map(s => card(s, false)));
  }

  async function load() {
    const r = await api("/api/claude/sessions");
    if (r.ok) { S.data = r.data; render(); }
    else if (!S.data) $("ccGrid").replaceChildren(el("div", "cc-empty", r.data.error || "세션을 불러오지 못했습니다"));
    if (S.openId && drawer?.type === "claude") refreshOpen();
  }

  async function openSession(id) {
    S.openId = id; openSheet("claude", true);
    sheet.append(head("불러오는 중…"));
    refreshOpen(true);
  }
  async function refreshOpen(first = false) {
    const id = S.openId;
    const r = await api("/api/claude/sessions/" + encodeURIComponent(id));
    if (S.openId !== id || drawer?.type !== "claude") return;
    if (!r.ok) { if (first) { sheet.replaceChildren(head("세션을 찾을 수 없습니다")); } return; }
    const s = r.data.session, sig = JSON.stringify(s);
    if (!first && sig === S.openSig) return;
    S.openSig = sig;
    const body = el("div", "sheetbody");
    body.append(kv([["상태", LABEL[s.state] || s.state], ["폴더", s.cwd || ""], ["시작", s.started_at ? new Date(s.started_at * 1000).toLocaleString("ko-KR") : ""],
      ["마지막 요청", s.last_prompt || ""], ["소요", isNum(s.task_s) ? dur(s.task_s) : ""]]));
    const sm = s.summary;
    body.append(el("div", "cc-sec", "요약" + (sm?.source === "fallback" ? " (AI 키 없음 · 마지막 메시지 앞부분)" : sm?.source === "ai" ? " (AI)" : "")));
    if (!sm) body.append(el("div", "cc-empty", s.state === "done" ? "요약이 없습니다" : "작업이 끝나면(Stop) 요약이 만들어집니다"));
    else if (sm.pending) body.append(el("div", "cc-empty", "요약 중…"));
    else { const ul = el("ul", "cc-sum"); (sm.lines || []).forEach(l => ul.append(el("li", null, l))); body.append(ul); }
    const todos = sm?.todos || [];
    if (todos.length) {
      body.append(el("div", "cc-sec", "직접 해야 할 일 (이 PC에만 저장)"));
      const box = el("div", "cc-todos");
      todos.forEach((t, i) => {
        const done = !!(s.todos_done || [])[i];
        const lab = el("label", done ? "done" : null), cb = el("input"); cb.type = "checkbox"; cb.checked = done;
        cb.onchange = async () => {
          lab.classList.toggle("done", cb.checked);
          const rr = await api(`/api/claude/sessions/${encodeURIComponent(s.id)}/todo`, { index: i, done: cb.checked });
          if (!rr.ok) { cb.checked = !cb.checked; lab.classList.toggle("done", cb.checked); toast(rr.data.error || "저장하지 못했습니다", true); }
          load();
        };
        lab.append(cb, el("span", null, t)); box.append(lab);
      });
      body.append(box);
    }
    sheet.replaceChildren(head(s.project || "세션", LABEL[s.state] || null), body);
  }

  const loop = DD.loop(async () => { await load(); return 3000; }, 3000);
  DD.register({ id: "claude", title: "Claude Code", mount, start() { S.sig = ""; loop.start(); }, stop() { loop.stop(); } });
})();
