// 작업 페이지 아래쪽: 작업 재진입(이 PC의 앞 창 기록) + 다른 페이지에 뜨는 작은 "아까 하던 작업" 알림(누르면 카드)
(function () {
  // 앱 색: 검증된 범주형 팔레트(어두운 화면용) 7칸. 앱에 고정되고 순위로 바뀌지 않는다. 8번째부터는 '기타' 회색.
  const PAL = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef"];
  const OTHER = "#5c6478";
  const S = { data: null, sig: "", tip: null, dismissed: new Set(JSON.parse(sessionStorage.getItem("dd_rc_dismissed") || "[]")), float: null, floatSig: "",
              privacy: null };
  const pad2 = (n) => String(n).padStart(2, "0");
  const hm = (t) => { const d = new Date(t * 1000); return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };
  const dur = (s) => { s = Math.max(0, Math.round(s || 0)); const m = Math.round(s / 60); return m < 60 ? `${m}분` : `${Math.floor(m / 60)}시간 ${pad2(m % 60)}분`; };
  const appName = (a) => (a || "알 수 없음").replace(/\.exe$/i, "");
  const colorOf = (c) => isNum(c) && c >= 0 && c < PAL.length ? PAL[c] : OTHER;

  function mount(sec) {
    // 기록 상태·일시정지·안내는 타임라인 카드 제목 줄에 함께 둔다(긴 안내문은 'ⓘ'를 누르면 창으로)
    sec.innerHTML = `
      <div class="re">
        <section class="card re-tl">
          <div class="re-tlh">
            <span class="re-rec" id="reRec"><i></i><span id="reRecText">확인 중…</span></span>
            <span class="re-tlt">오늘의 앱 사용 <span id="reRange"></span></span>
            <span class="sp"></span>
            <button type="button" class="re-info" id="reInfo">ⓘ 기록 안내</button>
            <button type="button" class="re-btn" id="rePause">일시정지</button>
          </div>
          <div class="re-tl-bar" id="reBar" role="img" aria-label="오늘의 앱 사용 타임라인"></div>
          <div class="re-tl-axis" id="reAxis"></div>
        </section>
        <section class="card"><div class="label"><span>앱별 사용 시간</span><span class="sp"></span><span id="reActive"></span></div><div class="re-apps" id="reApps"></div></section>
        <section class="card re-side"><div class="label"><span>아까 뭐 하고 있었지</span></div><div id="reCardHost"></div></section>
      </div>`;
    $("rePause").onclick = togglePause;
    $("reInfo").onclick = openPrivacy;
    const bar = $("reBar");
    const showTip = (e) => {
      const d = S.data?.today; if (!d) return;
      const r = bar.getBoundingClientRect(), x = (e.clientX - r.left) / r.width, t = S.t0 + x * (S.t1 - S.t0);
      const sg = (d.segments || []).find(s => s.start <= t && t < s.end);
      if (!S.tip) { S.tip = el("div", "re-tip"); document.body.append(S.tip); }
      if (!sg) { S.tip.hidden = true; return; }
      S.tip.hidden = false;
      S.tip.textContent = `${sg.away ? "자리 비움" : appName(sg.app)} · ${hm(sg.start)}–${hm(sg.end)}`;
      S.tip.style.left = Math.min(innerWidth - 220, e.clientX + 12) + "px"; S.tip.style.top = (r.top - 40) + "px";
    };
    bar.addEventListener("pointermove", showTip); bar.addEventListener("pointerdown", showTip);
    bar.addEventListener("pointerleave", () => { if (S.tip) S.tip.hidden = true; });
  }

  async function togglePause() {
    const paused = !S.data?.status?.paused;
    $("rePause").disabled = true;
    const r = await api("/api/reentry/pause", { paused });
    $("rePause").disabled = false;
    if (r.ok) { toast(paused ? "기록을 일시정지했습니다" : "기록을 다시 시작합니다"); load(); }
    else toast(r.data.error || "바꾸지 못했습니다", true);
  }

  function renderStatus(st, privacy) {
    const rec = $("reRec");
    rec.className = "re-rec" + (st.paused ? " paused" : !st.recording ? " off" : "");
    $("reRecText").textContent = st.paused ? "기록 일시정지됨" : st.recording ? "기록 중" + (st.mock ? " (mock)" : "") : "기록 꺼짐" + (st.reason ? " · " + st.reason : "");
    $("rePause").textContent = st.paused ? "다시 기록" : "일시정지";
    $("rePause").className = "re-btn" + (st.paused ? " pri" : "");
    $("rePause").hidden = !st.available;
    S.privacy = {
      text: `앞에 있는 창의 앱 이름과 창 제목을 이 PC(data/activity.db)에만 저장하고 ${st.retention_days || 7}일 뒤 지웁니다. 외부로 보내지 않습니다.\n` +
        `제목을 저장하지 않는 앱: ${(privacy?.exclude_apps || []).map(appName).join(", ") || "없음"} · 브라우저 시크릿 창.`,
      ai: st.ai_summary ? "AI 요약 켜짐: 재진입 카드 요약 때 자리 비우기 전 앱 이름·창 제목만 Claude API로 보냅니다." : "AI 요약 꺼짐(설정 reentry.ai_summary).",
      aiOn: !!st.ai_summary,
    };
    // 외부로 보내는 설정(AI 요약)이 켜져 있으면 안내 버튼 자체를 경고색으로 — 창을 열지 않아도 보이게
    const info = $("reInfo");
    info.textContent = st.ai_summary ? "ⓘ AI 요약 켜짐" : "ⓘ 기록 안내";
    info.classList.toggle("warn", !!st.ai_summary);
    if (drawer?.type === "reprivacy") openPrivacy();
  }

  function openPrivacy() {
    const p = S.privacy; if (!p) return;
    if (drawer?.type !== "reprivacy") openSheet("reprivacy");
    const body = el("div", "sheetbody");
    body.append(el("div", "note", p.text), el("div", "note" + (p.aiOn ? " warn" : ""), p.ai));
    sheet.replaceChildren(head("기록 안내"), body);
  }

  function renderTimeline(d) {
    const segs = d.segments || [];
    const first = segs.length ? segs[0].start : d.now - 3600;
    const t0 = Math.floor(first / 3600) * 3600, t1 = Math.max(Math.ceil(d.now / 3600) * 3600, t0 + 3600);
    S.t0 = t0; S.t1 = t1;
    const span = t1 - t0, bar = $("reBar"), kids = [];
    for (const s of segs) {
      const sg = el("div", "sg" + (s.away ? " away" : ""));
      sg.style.left = ((s.start - t0) / span * 100) + "%"; sg.style.width = Math.max(0.15, (s.end - s.start) / span * 100) + "%";
      if (!s.away) sg.style.background = colorOf(s.color);
      kids.push(sg);
    }
    const now = el("div", "re-tl-now"); now.style.left = ((d.now - t0) / span * 100) + "%"; kids.push(now);
    bar.replaceChildren(...kids);
    const axis = $("reAxis"), hours = span / 3600, step = hours > 12 ? 2 : 1, ticks = [];
    for (let h = 0; h <= hours; h += step) { const s = el("span", null, pad2(new Date((t0 + h * 3600) * 1000).getHours())); s.style.left = (h / hours * 100) + "%"; ticks.push(s); }
    axis.replaceChildren(...ticks);
    $("reRange").textContent = `${hm(t0)}–지금`;
  }

  function renderApps(d) {
    const apps = d.apps || [], max = Math.max(1, ...apps.map(a => a.seconds));
    $("reActive").textContent = `사용 ${dur(d.active_s)} · 자리 비움 ${dur(d.away_s)}`;
    if (!apps.length) { $("reApps").replaceChildren(el("div", "re-empty", "오늘 기록이 아직 없습니다")); return; }
    $("reApps").replaceChildren(...apps.map(a => {
      const row = el("div", "re-app"), sw = el("i", "sw"); sw.style.background = colorOf(a.color);
      const m = el("div", "m");
      if (a.top_title) m.append(el("span", null, a.top_title));
      const mt = el("div", "meter"), fill = el("i"); fill.style.width = (a.seconds / max * 100) + "%"; fill.style.background = colorOf(a.color); mt.append(fill); m.append(mt);
      row.append(sw, el("b", null, appName(a.app) + (isNum(a.color) ? "" : " (기타)")), el("span", "v", dur(a.seconds)), m);
      return row;
    }));
  }

  // ---------- 재진입 카드(작업 페이지 안 · 다른 페이지에서는 작은 알림을 누르면 창으로) ----------
  function cardEl(c, inSheet) {
    const box = el("div", "rc");
    box.setAttribute("role", "region"); box.setAttribute("aria-label", "아까 하던 작업");
    const h = el("div", "rc-h");
    if (!inSheet) h.append(el("b", null, "아까 뭐 하고 있었지"));
    h.append(el("span", null, `${dur(c.away_s)} 자리 비움 · ${hm(c.away_start)}–${hm(c.away_end)}`));
    if (!inSheet) { const x = el("button", "rc-x", "✕"); x.type = "button"; x.setAttribute("aria-label", "닫기"); x.onclick = () => dismiss(c.id); h.append(x); }
    box.append(h);
    if (c.summary_pending) box.append(el("div", "rc-ai", "AI 요약 중…"));
    else if (c.summary) box.append(el("div", "rc-ai", c.summary));
    if (c.top?.length) {
      const t = el("div", "rc-top");
      for (const a of c.top) { const r = el("div"); r.append(el("em", null, dur(a.seconds)), el("span", null, appName(a.app) + (a.title ? " · " + a.title : ""))); t.append(r); }
      box.append(t);
    }
    if (c.last) {
      const l = el("div", "rc-last"), tx = el("div");
      tx.append(el("small", null, "마지막 창"), el("b", null, appName(c.last.app) + (c.last.title ? " · " + c.last.title : "")));
      const b = el("button", null, "이 창으로"); b.type = "button";
      b.onclick = async () => {
        const r = await api("/api/reentry/focus", { segment_id: c.last.segment_id });
        toast(r.ok ? "그 창을 앞으로 가져왔습니다" : (r.data.reason || r.data.error || "전환하지 못했습니다"), !r.ok);
      };
      l.append(tx, b); box.append(l);
    }
    for (const cc of c.claude_done || []) box.append(el("div", "rc-cc", `✓ 자리 비운 사이 끝난 Claude Code 작업: ${cc.project || ""}${cc.title ? " · " + cc.title : ""}`));
    return box;
  }

  async function dismiss(id) {
    S.dismissed.add(id); sessionStorage.setItem("dd_rc_dismissed", JSON.stringify([...S.dismissed]));
    paintFloat(null); renderInline(null);
    if (drawer?.type === "reentry") closeSheet();
    await api("/api/reentry/dismiss", { id });
  }

  function renderInline(c) {
    const host = $("reCardHost"); if (!host) return;
    host.replaceChildren(c && !S.dismissed.has(c.id) ? cardEl(c, false) : el("div", "re-empty", "5분 넘게 자리를 비웠다가 돌아오면 여기에 보여 줍니다. 다른 페이지에서는 오른쪽 아래에 작은 알림이 뜹니다."));
  }

  function openCard(c) {
    openSheet("reentry");
    const body = el("div", "sheetbody"), act = el("div", "actions"), off = el("button", "btn", "알림 지우기");
    off.type = "button"; off.onclick = () => dismiss(c.id); act.append(off);
    body.append(cardEl(c, true), act);
    sheet.replaceChildren(head("아까 뭐 하고 있었지"), body);
  }

  // 다른 페이지에서는 카드 대신 작은 알림(약 40px 높이)만: 누르면 카드가 창으로 열리고, ✕는 지우기
  function paintFloat(c) {
    const onPage = DD.order[DD.cur] === "work";
    const show = c && !onPage && !S.dismissed.has(c.id);
    const sig = show ? JSON.stringify(c) : "";
    if (sig === S.floatSig) return;
    S.floatSig = sig; S.float?.remove(); S.float = null;
    if (!show) { if (drawer?.type === "reentry") closeSheet(); return; }
    const pill = el("div", "rc-pill"), open = el("button", "rc-pill-open"), x = el("button", "rc-pill-x", "✕");
    open.type = "button"; open.setAttribute("aria-label", "아까 하던 작업 보기");
    open.append(el("b", null, "↩ 아까 하던 작업"), el("span", null, `${dur(c.away_s)} 자리 비움`));
    open.onclick = () => openCard(c);
    x.type = "button"; x.setAttribute("aria-label", "알림 지우기"); x.onclick = () => dismiss(c.id);
    pill.append(open, x); document.body.append(pill); S.float = pill;
    if (drawer?.type === "reentry") openCard(c);  // 열려 있는 창은 새 내용으로
  }
  DD.badgeHooks.push((b) => paintFloat(b.reentry_card));

  async function load() {
    const r = await api("/api/reentry");
    if (!r.ok) { $("reRecText").textContent = r.data.error || "불러오지 못했습니다"; return; }
    S.data = r.data;
    renderStatus(r.data.status || {}, r.data.privacy);
    const sig = JSON.stringify([r.data.today?.segments?.length, r.data.today?.apps, Math.floor(Date.now() / 60000)]);
    if (sig !== S.sig) { S.sig = sig; renderTimeline(r.data.today || {}); renderApps(r.data.today || {}); }
    renderInline(r.data.card);
  }

  const loop = DD.loop(async () => { await load(); return 10000; }, 10000);
  DD.parts.reentry = { mount,  // 작업 페이지(work.js) 아래쪽
    start() { S.sig = ""; paintFloat(null); loop.start(); },
    stop() { loop.stop(); if (S.tip) S.tip.hidden = true; setTimeout(() => paintFloat(DD.badges?.reentry_card), 0); } };  // DD.cur가 바뀐 뒤에 판단
})();
