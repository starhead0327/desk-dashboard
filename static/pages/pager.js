// v3 페이지 넘김: CSS scroll-snap으로 한 장씩, 키보드 ←/→, 하단 점 탭.
// - 보이는 페이지만 start(), 떠나면 stop() → 그 페이지만 폴링한다.
// - 다른 페이지의 경고(시스템 경고·Claude Code 승인 대기)는 /api/badges(가벼운 요약)로 점에 빨간 표시.
// - 마지막으로 보던 페이지를 localStorage에 기억한다.
(function () {
  const pager = $("pager"), dots = $("dots");
  const DEFAULT_ORDER = ["system", "schedule", "claude", "reentry"];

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
      const alert = i !== DD.cur && ((id === "system" && b.alerts > 0) || (id === "claude" && b.claude_waiting > 0));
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
    paintDots();
  }
  DD.go = function (i, smooth = true) {
    i = Math.max(0, Math.min(DD.order.length - 1, i));
    pager.scrollTo({ left: i * pager.clientWidth, behavior: smooth ? "smooth" : "auto" });
    activate(i);
  };
  DD.goId = (id) => { const i = DD.order.indexOf(id); if (i >= 0) DD.go(i); };

  let scrollTimer = null;
  const settle = () => { const w = pager.clientWidth || 1; activate(Math.round(pager.scrollLeft / w)); };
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
  async function pollBadges() {
    const r = await api("/api/badges");
    if (r.ok) {
      DD.badges = r.data;
      paintDots();
      for (const f of DD.badgeHooks) { try { f(r.data); } catch (e) { console.error(e); } }
    }
    setTimeout(pollBadges, document.hidden ? 15000 : 5000);
  }

  async function init() {
    let order = DEFAULT_ORDER;
    const r = await api("/api/pages");
    if (r.ok && Array.isArray(r.data.pages)) order = r.data.pages.filter(p => p && p.enabled !== false).map(p => p.id);
    order = order.filter((id, i) => DD.pages[id] && order.indexOf(id) === i);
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
