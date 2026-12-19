// 작업 페이지: 위쪽 Claude Code 작업 현황(claude.js) + 아래쪽 오늘의 앱 사용·재진입(reentry.js).
// 두 조각은 DD.parts에 {mount, start, stop}으로 등록되어 있고, 이 페이지가 보일 때 함께 켜고 끈다.
(function () {
  const PARTS = ["claude", "reentry"];
  const each = (fn) => { for (const id of PARTS) { try { fn(DD.parts[id]); } catch (e) { console.error(e); } } };

  function mount(sec) {
    // 조각의 mount는 $(id)로 요소를 찾으므로 문서에 먼저 붙인 뒤 부른다
    const root = el("div", "wkp");
    sec.append(root);
    for (const id of PARTS) {
      const host = el("div", "wkp-" + id);
      root.append(host);
      try { DD.parts[id]?.mount(host); } catch (e) { console.error(e); host.textContent = "불러오지 못했습니다"; }
    }
  }

  DD.register({ id: "work", title: "작업", mount,
    start() { each(p => p?.start?.()); },
    stop() { each(p => p?.stop?.()); } });
})();
