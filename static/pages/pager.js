// v3 페이지 넘김: CSS scroll-snap으로 한 장씩, 키보드 ←/→, 하단 점 탭.
// 노트북(마우스): 빈 곳을 끌어서 넘기기, 화면 좌우 가장자리 ‹ › 버튼. 터치패드 두 손가락 좌우 스크롤은 브라우저 기본 동작.
// - 보이는 페이지만 start(), 떠나면 stop() → 그 페이지만 폴링한다.
// - 다른 페이지의 경고(시스템 경고·Claude Code 승인 대기)는 /api/badges(가벼운 요약)로 점에 빨간 표시.
// - 마지막으로 보던 페이지를 localStorage에 기억한다.
// - 어떤 페이지를 넘겨 볼지는 기기(브라우저)마다 고른다: 위 막대 '페이지'. 기본값은 서버 설정 pages[].hidden.
(function () {
  const pager = $("pager"), dots = $("dots");
  const DEFAULT_ORDER = ["system", "deck", "schedule", "work"];
  const VIS_KEY = "dd_page_vis";  // {id: true|false} — 이 기기에서 바꾼 것만
  let all = [];  // 서버가 켠 페이지 전체 [{id, hidden}] (이 기기에서 숨긴 것 포함)
  const readVis = () => { try { const v = JSON.parse(localStorage.getItem(VIS_KEY) || "{}"); return v && typeof v === "object" ? v : {}; } catch { return {}; } };
  const shown = (p, vis = readVis()) => p.id === "system" || (typeof vis[p.id] === "boolean" ? vis[p.id] : !p.hidden);

  function pageEl(id) {
    if (id === "system") return $("pg-system");
    let sec = document.querySelector(`.page[data-page="${id}"]`);
    if (sec) return sec;
    sec = el("section", "page"); sec.dataset.page = id; sec.setAttribute("aria-label", DD.pages[id].title || id);
    pager.appendChild(sec);  // 문서에 먼저 붙여야 mount 안에서 $(id)로 요소를 찾을 수 있다
    try { DD.pages[id].mount?.(sec); } catch (e) { console.error(e); sec.textContent = "페이지를 불러오지 못했습니다"; }
    return sec;
  }

  function paintDots() {
    const b = DD.badges || {};
    [...dots.children].forEach((btn, i) => {
      const id = DD.order[i];
      btn.classList.toggle("on", i === DD.cur);
      btn.setAttribute("aria-current", i === DD.cur ? "page" : "false");
      const alert = i !== DD.cur && ((id === "system" && b.alerts > 0) || (id === "work" && b.claude_waiting > 0));
      btn.classList.toggle("alert", !!alert);
      btn.title = (DD.pages[id]?.title || id) + (alert ? (id === "system" ? " · 경고 있음" : " · 승인·입력 대기") : "");
    });
  }

  function activate(i) {
    if (i === DD.cur || i < 0 || i >= DD.order.length) return;
    const prev = DD.pages[DD.order[DD.cur]];
    try { prev?.stop?.(); } catch (e) { console.error(e); }
    DD.cur = i;
    const id = DD.order[i];
    localStorage.setItem("dd_page", id);
    try { DD.pages[id].start?.(); } catch (e) { console.error(e); }
    paintDots(); paintNav();
  }
  DD.go = function (i, smooth = true) {
    i = Math.max(0, Math.min(DD.order.length - 1, i));
    pager.scrollTo({ left: i * pager.clientWidth, behavior: smooth ? "smooth" : "auto" });
    activate(i);
  };
  DD.goId = (id) => { const i = DD.order.indexOf(id); if (i >= 0) DD.go(i); };

  let scrollTimer = null, drag = null, noClickUntil = 0;
  const settle = () => {
    if (drag?.moved) return;  // 끄는 중에는 손을 뗄 때 정한다
    const w = pager.clientWidth || 1; activate(Math.round(pager.scrollLeft / w));
  };

  // ---- 마우스로 끌어서 넘기기 (터치는 브라우저 스크롤이 처리하므로 mouse만) ----
  // 버튼 위에서 시작해도 끌 수 있다(끌기 뒤 클릭은 아래에서 버림). 슬라이더·입력란은 제외.
  const NO_DRAG = "input, select, textarea, [contenteditable], .overlay, .noswipe";
  pager.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "mouse" || e.button !== 0 || e.target.closest(NO_DRAG)) return;
    drag = { x: e.clientX, y: e.clientY, start: pager.scrollLeft, moved: false };
  });
  window.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved) {
      if (Math.abs(dx) < 10 || Math.abs(dx) < Math.abs(dy) * 1.5) return;
      drag.moved = true; pager.classList.add("dragging"); window.getSelection()?.removeAllRanges();
    }
    pager.scrollLeft = drag.start - dx;
  });
  const endDrag = (e) => {
    if (!drag) return;
    const d = drag; drag = null;
    if (!d.moved) return;
    pager.classList.remove("dragging");
    const dx = (e?.clientX ?? d.x) - d.x, w = pager.clientWidth || 1;
    const from = Math.round(d.start / w);
    DD.go(from + (dx < -w * 0.1 ? 1 : dx > w * 0.1 ? -1 : 0));
    noClickUntil = Date.now() + 350;  // 끌기 끝에 따라오는 클릭(카드·행 열기) 무시
  };
  window.addEventListener("pointerup", endDrag);
  window.addEventListener("pointercancel", endDrag);
  window.addEventListener("blur", () => endDrag());
  window.addEventListener("click", (e) => {
    if (Date.now() < noClickUntil) { e.stopPropagation(); e.preventDefault(); noClickUntil = 0; }
  }, true);

  // ---- 좌우 가장자리 버튼 (마우스 환경에서만 CSS로 보임) ----
  const prevBtn = $("pgPrev"), nextBtn = $("pgNext");
  prevBtn.onclick = () => DD.go(DD.cur - 1);
  nextBtn.onclick = () => DD.go(DD.cur + 1);
  const paintNav = () => {
    prevBtn.hidden = DD.cur <= 0 || DD.order.length < 2;
    nextBtn.hidden = DD.cur >= DD.order.length - 1 || DD.order.length < 2;
  };
  pager.addEventListener("scroll", () => { clearTimeout(scrollTimer); scrollTimer = setTimeout(settle, 140); }, { passive: true });
  if ("onscrollend" in window) pager.addEventListener("scrollend", settle);
  window.addEventListener("resize", () => { pager.scrollLeft = DD.cur * pager.clientWidth; });

  document.addEventListener("keydown", (e) => {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    const t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    if (document.querySelector(".overlay.open")) return;  // 상세 창이 열려 있으면 넘기지 않는다
    if (e.key === "ArrowRight") { e.preventDefault(); DD.go(DD.cur + 1); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); DD.go(DD.cur - 1); }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    const id = DD.order[DD.cur];
    if (id && id !== "system") { try { DD.pages[id].start?.(); } catch (e) { console.error(e); } }  // 돌아오면 즉시 한 번 갱신
  });

  // 배지: 페이지와 무관하게 5초마다 아주 작은 요약만 받는다.
  // 작업 페이지를 숨긴 기기에서는 Claude 승인·입력 대기를 알릴 점이 없으므로 왼쪽 아래 작은 표시로 알린다
  let ccChip = null;
  function paintClaudeChip(n) {
    const show = n > 0 && !DD.order.includes("work");
    if (!show) { ccChip?.remove(); ccChip = null; return; }
    if (!ccChip) { ccChip = el("div", "cc-chip"); ccChip.setAttribute("role", "status"); document.body.append(ccChip); }
    ccChip.textContent = `● Claude 승인·입력 대기 ${n}`;
    ccChip.title = "PC에서 승인하세요. 작업 페이지는 위 막대 '페이지'에서 켤 수 있습니다";
  }

  async function pollBadges() {
    const r = await api("/api/badges");
    if (r.ok) {
      DD.badges = r.data;
      paintDots();
      paintClaudeChip(r.data.claude_waiting || 0);
      for (const f of DD.badgeHooks) { try { f(r.data); } catch (e) { console.error(e); } }
    }
    setTimeout(pollBadges, document.hidden ? 15000 : 5000);
  }

  // ---- 페이지 고르기(이 기기에만 저장) ----
  function openPages() {
    openSheet("pages");
    const vis = readVis(), body = el("div", "sheetbody");
    body.append(el("div", "note", "넘겨 볼 페이지를 고릅니다. 이 기기(브라우저)에만 저장되어, 태블릿마다 다르게 둘 수 있습니다."));
    for (const p of all) {
      const on = shown(p, vis), b = el("button", "opt" + (on ? " on" : "")); b.type = "button";
      b.append(el("span", null, DD.pages[p.id]?.title || p.id), el("span", "ck", p.id === "system" ? "항상" : on ? "✓ 보임" : "숨김"));
      if (p.id === "system") b.disabled = true;
      else b.onclick = () => {
        const v = readVis(); v[p.id] = !on;
        try { localStorage.setItem(VIS_KEY, JSON.stringify(v)); }
        catch { toast("이 브라우저에 저장하지 못했습니다(사생활 보호 모드 등)", true); return; }
        location.reload();  // 페이지 구성이 바뀌면 처음부터 다시 그린다(폴링·스와이프 위치가 꼬이지 않게)
      };
      body.append(b);
    }
    sheet.replaceChildren(head("페이지"), body);
  }
  $("pagesBtn").onclick = openPages;

  async function init() {
    let list = DEFAULT_ORDER.map(id => ({ id, hidden: id === "work" }));  // 서버 기본값과 같게(작업은 숨김)
    const r = await api("/api/pages");
    if (r.ok && Array.isArray(r.data.pages)) list = r.data.pages.filter(p => p && p.enabled !== false).map(p => ({ id: p.id, hidden: !!p.hidden }));
    list = list.filter((p, i) => DD.pages[p.id] && list.findIndex(q => q.id === p.id) === i);
    all = list;
    const vis = readVis();
    let order = list.filter(p => shown(p, vis)).map(p => p.id);
    if (!order.length) order = ["system"];
    DD.order = order;
    if (!order.includes("system")) $("pg-system").hidden = true;
    for (const id of order) pager.appendChild(pageEl(id));  // 순서대로 다시 붙인다(이미 있으면 이동)
    dots.replaceChildren(...order.map((id, i) => {
      const b = el("button"); b.type = "button"; b.setAttribute("aria-label", DD.pages[id].title || id);
      b.appendChild(el("i")); b.onclick = () => DD.go(i); return b;
    }));
    dots.hidden = order.length < 2;
    const saved = Math.max(0, order.indexOf(localStorage.getItem("dd_page")));
    pager.scrollLeft = saved * pager.clientWidth;
    activate(saved);
    pollBadges();
  }
  init();
})();
