// 고장 점검: 위 막대의 '점검'을 누르면 서버가 기능을 한 번씩 실제로 돌려 보고(/api/selfcheck) 결과를 시트로 보여 준다.
// Windows·카카오톡 업데이트 뒤 조용히 깨진 기능을 일찍 찾으려는 것. 결과에는 상태와 짧은 설명만 온다.
(function () {
  const MARK = { ok: "✓", warn: "!", fail: "✕", skip: "–" };
  const WORD = { ok: "정상", warn: "확인 필요", fail: "고장", skip: "건너뜀" };
  let busy = false;

  async function openCheck() {
    if (drawer?.type === "selfcheck") return;
    openSheet("selfcheck", true);
    const me = drawer;
    const body = el("div", "sheetbody");
    const again = el("button", "badge", "다시 점검");
    again.type = "button";
    sheet.replaceChildren(head("고장 점검", null, again), body);
    const run = async () => {
      if (busy) return;
      busy = true; again.disabled = true;
      body.replaceChildren(el("div", "note", "점검하는 중… (최대 5초)"));
      const r = await api("/api/selfcheck", {});
      busy = false; again.disabled = false;
      if (drawer !== me) return;
      if (!r.ok) { body.replaceChildren(el("div", "note warn", r.data?.error || "점검하지 못했습니다")); return; }
      const d = r.data, c = d.counts || {};
      const sum = el("div", "sc-sum");
      for (const k of ["ok", "warn", "fail", "skip"]) if (c[k]) sum.appendChild(el("span", "sc-chip " + k, `${WORD[k]} ${c[k]}`));
      const list = el("div", "sc-list");
      const order = { fail: 0, warn: 1, ok: 2, skip: 3 };
      [...d.results].sort((a, b) => order[a.status] - order[b.status]).forEach((x) => {
        const row = el("div", "sc-row " + x.status);
        row.append(el("span", "sc-mark", MARK[x.status] || "?"), el("span", "sc-name", x.name),
                   el("span", "sc-detail", x.detail || ""), el("span", "sc-ms num", x.ms >= 1000 ? (x.ms / 1000).toFixed(1) + "s" : x.ms + "ms"));
        list.appendChild(row);
      });
      body.replaceChildren(sum, list, el("div", "note",
        "Windows나 카카오톡을 업데이트한 뒤 한 번씩 눌러 보세요. '고장'이 있으면 해당 기능이 화면에서 멈춰 있을 수 있습니다.\n"
        + "점검은 읽기와 만들었다 바로 지우기만 합니다(화면 캡처는 작은 그림 한 장을 따서 바로 버림, 펜은 장치만 만들었다 지움)."));
      $("checkBtn")?.classList.toggle("bad", !!c.fail);
    };
    again.onclick = run;
    run();
  }

  const btn = $("checkBtn");
  if (btn) btn.onclick = openCheck;
})();
