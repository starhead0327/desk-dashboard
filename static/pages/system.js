"use strict";
// 1번 페이지(시스템): 상단 띠(시계·날씨·연결 상태), 오디오·미디어·빠른 실행·AI, 리소스 카드·경고, 프로세스, 리소스 상세, /api/state 폴링.
// 공통 도우미($, el, api, openSheet, DD 등)는 core.js.
// GPU 표시 이름은 서버가 어댑터 실제 이름에서 제조사 접두어만 뗀 short_name(예: RTX 5060 Laptop GPU)
const gpuName = (g) => g?.short_name || g?.name || "GPU";
const gpuColor = (i) => i === 0 ? "var(--s-gpu1)" : "var(--s-gpu2)";
const RES_COLOR = { cpu: "var(--s-cpu)", ram: "var(--s-ram)" };

// ---------- 앱 아이콘: /api/icon/{key}(실행 파일에서 추출) 또는 이름 첫 글자 원형 배지 ----------
const INI_COLORS = ["#35598f", "#80502c", "#1f6b5a", "#634f8f", "#8a3f62", "#55682c", "#2c6878", "#76622a"];
const appBase = (name) => String(name || "?").replace(/\.exe$/i, "");
function iniBadge(name) {
  const base = appBase(name).trim() || "?";
  const s = el("span", "aico ini", [...base][0].toUpperCase());
  let h = 0; for (const c of base.toLowerCase()) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  s.style.background = INI_COLORS[h % INI_COLORS.length]; s.setAttribute("aria-hidden", "true");
  return s;
}
function appIcon(name, key) {
  if (!key) return iniBadge(name);
  const img = el("img", "aico"); img.alt = ""; img.src = "/api/icon/" + encodeURIComponent(key);
  img.onerror = () => img.replaceWith(iniBadge(name));
  return img;
}
function renderTops(box, items, fmtV, emptyText) {
  const sig = JSON.stringify(items || []);
  if (box._sig === sig) return; box._sig = sig;
  if (!items?.length) { box.replaceChildren(el("div", "trow empty", emptyText)); return; }
  box.replaceChildren(...items.map(a => {
    const r = el("div", "trow"), nm = appBase(a.name) + (a.count > 1 ? ` ×${a.count}` : "");
    r.title = nm; r.append(appIcon(a.name, a.icon), el("span", "t", nm), el("span", "v num", fmtV(a.value)));
    return r;
  }));
}

// ---------- 그래프 도구 ----------
const SPAN = 60; // 초
function segments(data, max, W, H, min = 0) {
  const n = data.length, off = SPAN - n, segs = []; let cur = null;
  data.forEach((v, i) => {
    if (!isNum(v)) { cur = null; return; }
    const x = (off + i) / (SPAN - 1) * W, y = H - clamp01((v - min) / (max - min || 1)) * H;
    if (!cur) { cur = []; segs.push(cur); }
    cur.push([x, y]);
  });
  return segs;
}
const linePath = (segs) => segs.map(s => s.map((p, i) => (i ? "L" : "M") + p[0].toFixed(2) + "," + p[1].toFixed(2)).join("")).join("");
const areaPath = (segs, H) => segs.filter(s => s.length > 1).map(s => linePath([s]) + `L${s[s.length - 1][0].toFixed(2)},${H}L${s[0][0].toFixed(2)},${H}Z`).join("");
function niceMax(v, floor) {
  v = Math.max(v || 0, floor);
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}
/** 카드용 미니 추세선. series: [{data, color, area}] */
function spark(svg, series, max = 100) {
  const W = 100, H = 40;
  svg.replaceChildren(svgEl("path", { class: "gl", d: `M0,${H / 2}L${W},${H / 2}` }));
  series.forEach((s, k) => {
    const segs = segments(s.data || [], max, W, H);
    if (s.area !== false && k === 0) svg.appendChild(svgEl("path", { d: areaPath(segs, H), fill: s.color, "fill-opacity": .16, stroke: "none" }));
    svg.appendChild(svgEl("path", { class: "ln", d: linePath(segs), stroke: s.color }));
  });
}
/** 상세 모달용 60초 차트(축·눈금·터치 십자선·툴팁) */
function makeChart(host) {
  host.className = "chart";
  const W = 600, H = 200;
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none" });
  const grid = svgEl("g"), plots = svgEl("g"), xh = svgEl("path", { class: "xh", visibility: "hidden" });
  svg.append(grid, plots, xh);
  const tip = el("div", "tip"); tip.hidden = true;
  host.append(svg, tip);
  const ylab = [0, 0.5, 1].map(f => { const d = el("div", "yl"); d.style.top = (100 - f * 100) + "%"; host.appendChild(d); return d; });
  const xl1 = el("div", "xl", "−60초"); xl1.style.left = "0"; const xl2 = el("div", "xl", "지금"); xl2.style.right = "0";
  host.append(xl1, xl2);
  [0, .5, 1].forEach(f => grid.appendChild(svgEl("path", { class: "gl", d: `M0,${H - f * H}L${W},${H - f * H}` })));
  let state = { series: [], max: 100, fmt: (v) => v.toFixed(0) + "%" }, dots = [], hoverX = null;
  function draw() {
    plots.replaceChildren();
    state.series.forEach((s, k) => {
      const segs = segments(s.data || [], state.max, W, H);
      if (k === 0 && s.area !== false) plots.appendChild(svgEl("path", { d: areaPath(segs, H), fill: s.color, "fill-opacity": .14 }));
      plots.appendChild(svgEl("path", { class: "ln", d: linePath(segs), stroke: s.color }));
    });
    ylab.forEach((d, i) => d.textContent = state.fmtAxis ? state.fmtAxis(state.max * [0, .5, 1][i]) : state.fmt(state.max * [0, .5, 1][i]));
    if (hoverX != null) hover(hoverX);
  }
  function hover(px) {
    const rect = host.getBoundingClientRect();
    const f = clamp01((px - rect.left) / rect.width), slot = Math.round(f * (SPAN - 1));
    const x = slot / (SPAN - 1);
    const vals = state.series.map(s => { const d = s.data || []; const i = slot - (SPAN - d.length); return i >= 0 && i < d.length ? d[i] : null; });
    if (vals.every(v => !isNum(v))) { leave(); return; }
    hoverX = px;
    xh.setAttribute("d", `M${x * W},0L${x * W},${H}`); xh.setAttribute("visibility", "visible");
    dots.forEach(d => d.remove()); dots = [];
    state.series.forEach((s, k) => {
      if (!isNum(vals[k])) return;
      const d = el("div", "dotm"); d.style.background = s.color; d.style.left = (x * 100) + "%";
      d.style.top = (100 - clamp01(vals[k] / state.max) * 100) + "%"; host.appendChild(d); dots.push(d);
    });
    const ago = SPAN - 1 - slot;
    tip.textContent = (ago ? `${ago}초 전` : "지금") + " · " + state.series.map((s, k) => (state.series.length > 1 ? s.label + " " : "") + (isNum(vals[k]) ? state.fmt(vals[k]) : "N/A")).join(" · ");
    tip.style.left = Math.min(85, Math.max(15, x * 100)) + "%"; tip.hidden = false;
  }
  function leave() { hoverX = null; xh.setAttribute("visibility", "hidden"); tip.hidden = true; dots.forEach(d => d.remove()); dots = []; }
  host.addEventListener("pointermove", (e) => hover(e.clientX));
  host.addEventListener("pointerdown", (e) => hover(e.clientX));
  host.addEventListener("pointerleave", leave);
  host.addEventListener("pointercancel", leave);
  return { update(series, max, fmtFn, fmtAxis) { state = { series, max, fmt: fmtFn || state.fmt, fmtAxis }; draw(); } };
}
function legend(items) {
  const lg = el("div", "legend");
  items.forEach(([label, color]) => { const s = el("span"); const k = el("i", "key"); k.style.background = color; s.append(k, label); lg.appendChild(s); });
  return lg;
}

// ---------- 시계·위젯 ----------
const dateFmt = new Intl.DateTimeFormat("ko-KR", { month: "long", day: "numeric", weekday: "long" });
function tick() {
  const n = new Date();
  const p = (x) => String(x).padStart(2, "0");
  $("time").innerHTML = `${p(n.getHours())}:${p(n.getMinutes())}<small>:${p(n.getSeconds())}</small>`;
  $("date").textContent = dateFmt.format(n);
}
tick(); setInterval(tick, 1000);
$("fsBtn").onclick = () => {
  const d = document;
  if (d.fullscreenElement) d.exitFullscreen?.(); else d.documentElement.requestFullscreen?.().catch(() => toast("전체화면을 지원하지 않습니다", true));
};
let wakeLock = null;
async function keepAwake() { try { if ("wakeLock" in navigator && !wakeLock) { wakeLock = await navigator.wakeLock.request("screen"); wakeLock.onrelease = () => wakeLock = null; } } catch (_) {} }
document.addEventListener("pointerdown", keepAwake, { once: true });
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") keepAwake(); });

const WX = { Clear: "☀️", Clouds: "☁️", Rain: "🌧️", Drizzle: "🌦️", Thunderstorm: "⛈️", Snow: "❄️", Mist: "🌫️", Fog: "🌫️", Haze: "🌫️" };
// 날씨·다가오는 일정(config widgets)을 켜 두었으면 상단 바에 한 줄 칩으로
// ---------- 상단 띠 날씨: 지금 + 12시간 예보 ----------
// 선 아이콘(다른 아이콘과 같은 1.8 굵기). 색은 그림 종류(해·구름·비…)마다 고정, 글자는 글자색
const WXC = { sun: "#f5b83d", moon: "#c9cfe0", cloud: "#9aa6bd", rain: "#5aa9ff", snow: "#e3ebff", bolt: "#f5d33d", fog: "#8b95aa" };
const wxg = (color, d, w) => `<g stroke="${color}"${w ? ` stroke-width="${w}"` : ""}>${d}</g>`;
const WX_SUN = '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>';
const WX_MOON = '<path d="M19.5 14.2A7.5 7.5 0 1 1 9.8 4.5a6 6 0 0 0 9.7 9.7z"/>';
const WX_CLOUD = '<path d="M7.5 19h9.5a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.2A3.4 3.4 0 0 0 7.5 19z"/>';
const WX_CLOUD_HI = '<path d="M7.5 15h9.5a3.8 3.8 0 0 0 .4-7.6 5.3 5.3 0 0 0-10.2 1.1A3.3 3.3 0 0 0 7.5 15z"/>';
const WX_CLOUD_SM = '<path d="M9.5 20h8a3.4 3.4 0 0 0 .4-6.8 4.7 4.7 0 0 0-9 1A2.9 2.9 0 0 0 9.5 20z"/>';
function wxIcon(kind, day = true) {
  const parts = {
    clear: day ? wxg(WXC.sun, WX_SUN) : wxg(WXC.moon, WX_MOON),
    partly: (day ? wxg(WXC.sun, '<circle cx="8.5" cy="8.5" r="3"/><path d="M8.5 2.5v1.4M2.5 8.5h1.4M4.3 4.3l1 1M12.7 4.3l-1 1"/>')
                 : wxg(WXC.moon, '<path d="M11.4 10.2A4 4 0 1 1 6.6 5.4a3.1 3.1 0 0 0 4.8 4.8z"/>')) + wxg(WXC.cloud, WX_CLOUD_SM),
    cloudy: wxg(WXC.cloud, WX_CLOUD),
    fog: wxg(WXC.fog, '<path d="M4 8h16M6 12h12M4 16h16M8 20h8"/>'),
    drizzle: wxg(WXC.cloud, WX_CLOUD_HI) + wxg(WXC.rain, '<path d="M9 18v1M13 18.5v1M17 18v1"/>', 2.2),
    rain: wxg(WXC.cloud, WX_CLOUD_HI) + wxg(WXC.rain, '<path d="M9 17.5l-1 3M13 17.5l-1 3M17 17.5l-1 3"/>'),
    sleet: wxg(WXC.cloud, WX_CLOUD_HI) + wxg(WXC.rain, '<path d="M9 17.5l-1 3M15 17.5l-1 3"/>') + wxg(WXC.snow, '<path d="M12 19h.01M18 20.5h.01"/>', 2.6),
    snow: wxg(WXC.cloud, WX_CLOUD_HI) + wxg(WXC.snow, '<path d="M8.5 18.5h.01M12.5 20.5h.01M16.5 18.5h.01M10.5 22h.01M14.5 22h.01"/>', 2.6),
    thunder: wxg(WXC.cloud, WX_CLOUD_HI) + wxg(WXC.bolt, '<path d="M12.8 15.5l-2.3 3.6h3l-2.2 3.4"/>'),
  };
  return `<svg class="wi" viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${parts[kind] || parts.cloudy}</svg>`;
}
const tdeg = (v) => isNum(v) ? `${Math.round(v)}°` : "–";
let wxPeekTimer = null, wxLast = null, wxFc = null;
const escHTML = (v) => String(v ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
function wxNowHTML(c, place, fc, hourLabel) {
  const extra = hourLabel
    ? `<b>${escHTML(hourLabel)} 예보</b> · ${escHTML(c.desc)}${isNum(c.pop) ? ` · 강수 ${c.pop}%` : ""}`
    : `<b>${escHTML(place || "지금")}</b> · ${escHTML(c.desc)}<br>체감 ${tdeg(c.feels_like)} · 최저 ${tdeg(fc.temp_min)} 최고 ${tdeg(fc.temp_max)}`;
  return wxIcon(c.icon, c.is_day) + `<span class="wt num">${tdeg(c.temp)}</span><span class="wd">${extra}</span>`;
}
function hoursFromNow(list) {
  // ms(UTC epoch)로 비교: 그 시각 칸이 아직 끝나지 않았으면 남긴다. 태블릿과 예보 지역의 시간대가 달라도 맞다
  const nowMs = Date.now();
  return (list || []).filter(h => (isNum(h.ms) ? h.ms : new Date(h.t).getTime()) + 3600000 > nowMs).slice(0, 13);
}
// 미리보기를 닫을 때는 그때 가장 최근 예보로 되돌린다(미리보기 중에 새 예보가 와도 옛 값으로 돌아가지 않게)
function wxRestore() {
  clearTimeout(wxPeekTimer);
  const now = $("wxNow"); now.classList.remove("peek");
  if (wxFc) now.innerHTML = wxNowHTML(wxFc.current || {}, wxFc.place, wxFc);
  $("wxStrip").querySelectorAll(".sel").forEach(e => e.classList.remove("sel"));
}
function renderForecast(fc) {
  const wx = $("wx"), msg = $("wxMsg");
  if (!fc) { wx.hidden = true; msg.hidden = true; return; }  // 설정 없음 → 자리 자체를 숨김
  const hrs = fc.available ? hoursFromNow(fc.hours) : [];
  const temps = hrs.map(h => h.temp).filter(isNum);
  if (!fc.available || hrs.length < 2 || temps.length < 2) {
    wx.hidden = true; msg.hidden = false;
    msg.textContent = fc.available ? "예보를 기다리는 중" : (fc.error === "불러오는 중" ? "날씨 불러오는 중…" : "날씨를 불러오지 못했습니다 · 잠시 후 다시 시도");
    return;
  }
  msg.hidden = true; wx.hidden = false;
  const sig = JSON.stringify([fc.current, hrs, fc.place]);
  if (sig === wxLast) return;
  wxFc = fc;
  const now = $("wxNow");
  if (!now.classList.contains("peek")) now.innerHTML = wxNowHTML(fc.current || {}, fc.place, fc);
  now.title = [fc.place, fc.current?.desc, "Open-Meteo 예보"].filter(Boolean).join(" · ");
  now.onclick = wxRestore;

  const strip = $("wxStrip"), n = hrs.length;
  strip.style.setProperty("--n", n);
  let lo = Math.min(...temps), hi = Math.max(...temps);
  if (hi - lo < 4) { const mid = (hi + lo) / 2; lo = mid - 2; hi = mid + 2; }   // 거의 평평해도 곡선이 과장되지 않게
  const loI = hrs.findIndex(h => h.temp === Math.min(...temps)), hiI = hrs.findIndex(h => h.temp === Math.max(...temps));
  // 기온 → 세로 위치(%): 위쪽 34%는 숫자 라벨 자리, 아래 8%는 여백
  const yOf = (t) => 34 + (1 - (t - lo) / (hi - lo)) * 58;
  const xOf = (i) => (i + .5) / n * 100;
  const kids = [];
  const pick = (i) => { // 열을 누르면 그 시각 예보를 '지금' 자리에 6초 동안 보여 준다
    const h = hrs[i];
    strip.querySelectorAll(".sel").forEach(e => e.classList.remove("sel"));
    strip.querySelectorAll(`[data-i="${i}"]`).forEach(e => e.classList.add("sel"));
    now.classList.add("peek");
    now.innerHTML = wxNowHTML({ ...h, temp: h.temp }, fc.place, fc, i === 0 ? "지금" : `${h.hour}시`);
    clearTimeout(wxPeekTimer);
    wxPeekTimer = setTimeout(wxRestore, 6000);
  };
  hrs.forEach((h, i) => {
    const c = el("div", "wxc" + (i === 0 ? " now" : "")); c.dataset.i = i; c.setAttribute("role", "listitem");
    c.innerHTML = wxIcon(h.icon, h.is_day);
    c.appendChild(el("span", "pop num", isNum(h.pop) && h.pop >= 30 ? h.pop + "%" : ""));
    c.style.gridColumn = String(i + 1);
    const label = `${i === 0 ? "지금" : h.hour + "시"} · ${h.desc} · ${tdeg(h.temp)}${isNum(h.pop) ? " · 강수 " + h.pop + "%" : ""}`;
    c.title = label; c.setAttribute("aria-label", label);
    const hl = el("div", "wxh num" + (i === 0 ? " now" : h.hour === 0 ? " mid" : ""), i === 0 ? "지금" : h.hour === 0 ? "내일" : `${h.hour}시`);
    hl.dataset.i = i; hl.style.gridColumn = String(i + 1); hl.title = label;
    c.onclick = hl.onclick = () => pick(i);
    kids.push(c, hl);
  });
  // 기온 곡선(면 + 선) — 축 하나, 계열 하나
  const chart = el("div", "wxchart");
  const pts = hrs.map((h, i) => isNum(h.temp) ? [xOf(i), yOf(h.temp)] : null).filter(Boolean);
  const d = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(2) + " " + p[1].toFixed(2)).join(" ");
  const area = d + ` L${pts[pts.length - 1][0].toFixed(2)} 100 L${pts[0][0].toFixed(2)} 100 Z`;
  chart.innerHTML = `<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
    <defs><linearGradient id="wxGrad" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f0a23b" stop-opacity=".28"/><stop offset="1" stop-color="#f0a23b" stop-opacity="0"/></linearGradient></defs>
    <rect class="nowband" x="0" y="0" width="${(100 / n).toFixed(3)}" height="100"/>
    <path class="ar" d="${area}"/><path class="ln" d="${d}"/></svg>`;
  hrs.forEach((h, i) => {
    if (!isNum(h.temp)) return;
    const pt = el("i", "wxpt"); pt.style.left = xOf(i) + "%"; pt.style.top = yOf(h.temp) + "%"; chart.appendChild(pt);
    // 숫자는 고르게: 지금, 짝수 칸, 최저·최고만(모든 점에 숫자를 달지 않음)
    if (i === 0 || i % 2 === 0 || i === loI || i === hiI) {
      const lb = el("span", "wxlbl num" + (i === loI && loI !== 0 ? " lo" : i === hiI && hiI !== 0 ? " hi" : ""), tdeg(h.temp));
      lb.style.left = xOf(i) + "%"; lb.style.top = yOf(h.temp) + "%"; chart.appendChild(lb);
    }
  });
  strip.replaceChildren(...kids, chart);
  wxLast = sig;   // 끝까지 그린 뒤에만 기억: 중간에 실패하면 다음 갱신 때 다시 그린다
}

function renderWidgets(w) {
  safe(renderForecast, w?.forecast);
  const wt = w?.weather, cal = w?.calendar;
  // 12시간 예보가 보이면 오른쪽 작은 날씨 칩은 같은 정보라 숨긴다
  const wb = $("weather"); wb.hidden = !wt || !!w?.forecast?.available;
  if (wt) {
    if (!wt.available) { wb.replaceChildren(el("span", "na", "날씨 —")); wb.title = wt.error || "불러오는 중"; }
    else { wb.replaceChildren(el("span", null, WX[wt.main] || "🌡️"), el("b", "num", fmt(wt.temp, "°", 0)), el("span", null, wt.desc || "")); wb.title = [wt.desc, wt.city].filter(Boolean).join(" · "); }
  }
  const cb = $("calendar"); cb.hidden = !cal;
  if (cal) {
    const e = (cal.events || [])[0];
    if (!cal.available) { cb.replaceChildren(el("span", "na", "일정 —")); cb.title = cal.error || "불러오는 중"; }
    else if (!e) { cb.replaceChildren(el("span", "na", "다가오는 일정 없음")); cb.title = ""; }
    else {
      const d = new Date(e.start), today = new Date().toDateString() === d.toDateString();
      const when = e.ongoing ? "진행 중" : e.all_day ? (today ? "오늘" : `${d.getMonth() + 1}/${d.getDate()}`) :
        (today ? "" : `${d.getMonth() + 1}/${d.getDate()} `) + `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
      cb.replaceChildren(el("span", "num", when), el("span", null, e.title)); cb.title = `${when} ${e.title}`;
    }
  }
}

// ---------- 볼륨·마이크·출력 ----------
const ICON_VOL = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H2v6h4l5 4V5z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/></svg>';
const ICON_MUTE = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M11 5 6 9H2v6h4l5 4V5z"/><path d="m23 9-6 6M17 9l6 6"/></svg>';
const ICON_MIC = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/></svg>';
const ICON_MICOFF = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m2 2 20 20M9 9v2a3 3 0 0 0 5.1 2.1M15 9.3V5a3 3 0 0 0-5.9-.7"/><path d="M19 11a7 7 0 0 1-1.2 3.9M5 11a7 7 0 0 0 11 5.7M12 18v4"/></svg>';
const slider = $("volSlider");
let volLockUntil = 0, dragging = false, sendTimer = null, pendingLevel = null, sending = false, volState = null, micLockUntil = 0;

function paintVol(level, muted) {
  if (isNum(level)) { slider.value = level; $("volVal").textContent = level + "%"; } else $("volVal").textContent = "--";
  slider.style.setProperty("--p", (isNum(level) ? level : 0) + "%");
  $("audio").classList.toggle("muted", !!muted);
  $("muteBtn").classList.toggle("muted", !!muted);
  $("muteBtn").innerHTML = muted ? ICON_MUTE : ICON_VOL;
}
async function flushVolume() {
  if (sending || pendingLevel == null) return;
  sending = true; const lv = pendingLevel; pendingLevel = null;
  const r = await api("/api/volume", { level: lv });
  sending = false;
  if (!r.ok) toast(r.data.error || "볼륨 변경 실패", true);
  if (pendingLevel != null) flushVolume();
}
function queueVolume(lv) {
  lv = Math.max(0, Math.min(100, Math.round(lv)));
  paintVol(lv, volState?.muted); pendingLevel = lv; volLockUntil = Date.now() + 1500;
  clearTimeout(sendTimer); sendTimer = setTimeout(flushVolume, 120);
}
slider.addEventListener("pointerdown", () => { dragging = true; });
const endDrag = () => { if (dragging) { dragging = false; volLockUntil = Date.now() + 1500; } };
window.addEventListener("pointerup", endDrag);
window.addEventListener("pointercancel", endDrag);
slider.addEventListener("input", () => queueVolume(+slider.value));
document.querySelectorAll(".volstep").forEach(b => b.onclick = () => queueVolume(+slider.value + +b.dataset.step));
$("muteBtn").onclick = async () => {
  const target = !(volState && volState.muted);
  paintVol(+slider.value, target); volLockUntil = Date.now() + 1500;
  const r = await api("/api/mute", { muted: target });
  if (r.ok) { volState = r.data; paintVol(r.data.level ?? +slider.value, r.data.muted); }
  else toast(r.data.error || "음소거 변경 실패", true);
};
function renderVolume(v) {
  if (!v || !v.available) { $("audio").style.opacity = ".6"; $("volVal").title = v?.error ? "사용 불가: " + v.error : "사용 불가"; $("volVal").textContent = "N/A"; return; }
  $("audio").style.opacity = "";
  $("volVal").title = v.backend === "nircmd" ? "nircmd (마지막 설정값)" : "볼륨";
  volState = v;
  if (dragging || sending || Date.now() < volLockUntil) return;
  paintVol(v.level, v.muted);
}
let micState = null;
function paintMic(m) {
  const b = $("micBtn");
  const ok = m && m.available, muted = ok && m.muted;
  b.className = "abtn" + (muted ? " micoff" : "") + (ok ? "" : " dis");
  b.innerHTML = (muted ? ICON_MICOFF : ICON_MIC);
  b.appendChild(el("span", null, !ok ? "마이크 N/A" : muted ? "마이크 꺼짐" : "마이크 켜짐"));
  b.title = m?.error || (ok ? (m.name || "기본 마이크") : "");
}
$("micBtn").onclick = async () => {
  if (!micState?.available) { toast(micState?.error || "마이크를 사용할 수 없습니다", true); return; }
  const target = !micState.muted; micState = { ...micState, muted: target }; paintMic(micState); micLockUntil = Date.now() + 1500;
  const r = await api("/api/mic/mute", { muted: target });
  if (r.ok) { micState = r.data; paintMic(micState); toast(r.data.muted ? "마이크 음소거" : "마이크 켜짐"); }
  else { toast(r.data.error || "마이크 변경 실패", true); }
};
function renderMic(m) { if (Date.now() < micLockUntil) return; micState = m; paintMic(m); }
let outState = null, outSig = null, outSwitching = false;
function renderOutputs(o) {
  outState = o;
  const sig = JSON.stringify(o);
  const changed = sig !== outSig; outSig = sig;
  const cur = (o?.devices || []).find(d => d.id === o.default_id);
  $("outName").textContent = cur ? cur.name : (o?.available ? "알 수 없음" : "사용 불가");
  $("outBtn").title = "출력 장치: " + $("outName").textContent;
  $("outBtn").classList.toggle("dis", !o?.available);
  if (drawer?.type === "outputs" && changed && !outSwitching) renderOutputsSheet();
}
$("outBtn").onclick = () => { openSheet("outputs"); renderOutputsSheet(); };
function renderOutputsSheet() {
  const body = el("div", "sheetbody");
  const o = outState;
  if (!o?.available) body.appendChild(el("div", "note warn", "출력 장치 목록을 읽을 수 없습니다. " + (o?.error || "")));
  for (const d of o?.devices || []) {
    const b = el("button", "opt" + (d.id === o.default_id ? " on" : ""));
    b.append(el("span", null, d.name)); if (d.id === o.default_id) b.append(el("span", "ck", "✓ 사용 중"));
    b.onclick = async () => {
      if (d.id === o.default_id) { closeSheet(); return; }
      if (outSwitching) return;
      outSwitching = true; body.querySelectorAll(".opt").forEach(x => x.disabled = true);
      b.appendChild(el("span", "ck", "전환 중…"));
      const r = await api("/api/audio/output", { id: d.id });
      outSwitching = false;
      if (r.ok) { toast(`출력: ${d.name}`); renderOutputs(r.data); closeSheet(); }
      else { toast(r.data.error || "전환 실패", true); renderOutputsSheet(); }
    };
    body.appendChild(b);
  }
  body.appendChild(el("div", "note", "Windows '기본 장치로 설정'과 같습니다(콘솔·멀티미디어). 통화용 기본 장치는 바꾸지 않습니다."));
  sheet.replaceChildren(head("출력 장치"), body);
}

// ---------- 미디어 ----------
const ICON_PLAY = '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M7 4v16l13-8z"/></svg>';
const ICON_PAUSE = '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>';
const ICON_NOTE = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>';
let mediaLockUntil = 0, coverSig = null;
// 앨범 커버: 세션 썸네일(/api/media/thumbnail) → 없으면 재생 앱 아이콘 → 그것도 없으면 첫 글자/음표
function renderCover(m) {
  const box = $("mediaCover"), bg = $("mediaBg");
  const live = m && m.available && m.has_session;
  const sig = !live ? "none" : m.thumb ? "t:" + m.thumb : `a:${m.app_icon || ""}:${m.app || ""}`;
  if (sig === coverSig) return; coverSig = sig;
  const setBg = (url) => { bg.style.backgroundImage = url ? `url("${url}")` : ""; bg.classList.toggle("on", !!url); };
  const shape = (wide) => { $("media").classList.toggle("wd", wide); $("media").classList.toggle("sq", !wide); };
  if (live && m.thumb) {
    const url = "/api/media/thumbnail?v=" + encodeURIComponent(m.thumb);
    const img = el("img"); img.alt = "앨범 커버";
    // 가로로 긴 그림(영상 썸네일)이면 16:9 칸, 아니면 정사각형 칸. 그림이 다 받아진 뒤에 칸을 바꾼다
    img.onload = () => { if (coverSig === sig) { shape(img.naturalWidth > img.naturalHeight * 1.3); box.replaceChildren(img); setBg(url); } };
    img.onerror = () => { if (coverSig === sig) { shape(false); box.innerHTML = ICON_NOTE; setBg(null); } };
    img.src = url;
    return;
  }
  shape(false);
  if (live && m.app_icon) {
    const url = "/api/icon/" + encodeURIComponent(m.app_icon);
    const img = el("img", "appico"); img.alt = ""; img.src = url;
    img.onerror = () => { box.replaceChildren(iniBadge(m.app)); setBg(null); };
    box.replaceChildren(img); setBg(url);
  } else if (live && m.app) { box.replaceChildren(iniBadge(m.app)); setBg(null); }
  else { box.innerHTML = ICON_NOTE; setBg(null); }
}
function renderMedia(m) {
  if (Date.now() < mediaLockUntil) return;
  renderCover(m);
  const app = $("mediaApp");
  if (!m || !m.available) { $("mediaTitle").textContent = "미디어 제어 불가"; $("mediaSub").textContent = m?.error || ""; app.hidden = true; $("playBtn").innerHTML = ICON_PLAY; return; }
  if (!m.has_session) {
    $("mediaTitle").textContent = "재생 중인 미디어 없음";
    $("mediaSub").textContent = m.source === "winrt" ? "재생하면 곡 정보가 표시됩니다 · 버튼은 미디어 키로 전송" : "미디어 키로 제어(곡 정보 표시 불가)";
    app.hidden = true; $("playBtn").innerHTML = ICON_PLAY; return;
  }
  $("mediaTitle").textContent = m.title || "(제목 없음)";
  $("mediaSub").textContent = [m.artist, m.status === "playing" ? "재생 중" : m.status === "paused" ? "일시정지" : m.status].filter(Boolean).join(" · ");
  app.hidden = !m.app; app.textContent = m.app || "";
  $("playBtn").innerHTML = m.status === "playing" ? ICON_PAUSE : ICON_PLAY;
}
document.querySelectorAll("[data-media]").forEach(b => b.onclick = async () => {
  b.disabled = true;
  const r = await api("/api/media", { action: b.dataset.media });
  b.disabled = false;
  if (r.ok) { if (r.data.has_session) { renderMedia({ ...r.data, app_icon: last?.media?.app_icon }); mediaLockUntil = Date.now() + 1200; } else toast("미디어 키 전송"); }
  else toast(r.data.error || "미디어 제어 실패", true);
});

// ---------- 빠른 실행 ----------
const SVG = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
const QA_ICON = {
  lock_workstation: SVG('<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>'),
  overwatch: SVG('<circle cx="12" cy="12" r="9"/><path d="M8 9l2 7M16 9l-2 7M12 7v6"/>'),
  league_of_legends: SVG('<path d="M5 3h6v15h8v3H5z"/>'),
  discord: SVG('<path d="M5 7.5C7 6 9 5.5 9.5 5.5l.5 1.2h4l.5-1.2c.5 0 2.5.5 4.5 2 1.5 3 2 6 1.8 9-1.6 1.3-3.2 2-4.8 2.3l-1-1.8m-6 0l-1 1.8C6.4 18.5 4.8 17.8 3.2 16.5 3 13.5 3.5 10.5 5 7.5z"/><circle cx="9.5" cy="12.5" r="1.2"/><circle cx="14.5" cy="12.5" r="1.2"/>'),
  monitor_off: SVG('<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4M3 3l18 14"/>'),
  power_off: SVG('<path d="M12 3v9"/><path d="M6.3 6.8a8 8 0 1 0 11.4 0"/>'),
  task_manager: SVG('<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M6 13h3l2-4 2 7 2-3h3"/>'),
  file_explorer: SVG('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'),
  // 실행 파일이 없는 동작: 다른 프로그램 아이콘과 어울리게 색을 채운 그림
  show_desktop: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="3" width="20" height="14" rx="2.5" fill="#1f6fd1"/>'
    + '<path d="M2 13.5l5.5-4.5 4.5 3.5 3-2.2 7 5.2v.5a2 2 0 0 1-2 2H4.5a2.5 2.5 0 0 1-2.5-2.5z" fill="#7fc3ff"/>'
    + '<circle cx="16.5" cy="7.5" r="1.8" fill="#ffd45c"/><path d="M8 21h8M12 17v4" stroke="#c9d1e0" stroke-width="2" stroke-linecap="round" fill="none"/></svg>',
  screen_snip: SVG('<path d="M6 2v14a2 2 0 0 0 2 2h14"/><path d="M18 22V8a2 2 0 0 0-2-2H2"/>'),
};
let quickSig = "";
function renderQuick(list) {
  const sig = JSON.stringify(list || []);
  if (sig === quickSig) return; quickSig = sig;
  const box = $("quickGrid");
  const hint = document.querySelector(".qhint"); if (hint) hint.hidden = !(list || []).some(q => q.confirm);   // 두 번 눌러야 하는 버튼이 있을 때만 안내
  if (!list?.length) { box.replaceChildren(el("span", "sub", "config.json quick_actions 없음")); return; }
  box.replaceChildren(...list.map(q => {
    const b = el("button"); b.innerHTML = QA_ICON[q.icon] || "";
    if (q.app_icon) {   // 게임 등: 이 PC의 실행 파일에서 뽑은 아이콘
      const img = el("img", "qaico"); img.alt = ""; img.src = "/api/icon/" + encodeURIComponent(q.app_icon);
      img.onerror = () => { const t = document.createElement("template"); t.innerHTML = QA_ICON[q.icon] || ""; img.replaceWith(...t.content.childNodes); };   // 못 불러오면 기본 그림
      b.replaceChildren(img);
    }
    const label = el("span", null, q.label); b.append(label);
    b.title = q.label; b.setAttribute("aria-label", q.label);
    if (q.confirm) { b.append(el("span", "x2", "×2")); b.title = q.label + " (3초 안에 한 번 더 눌러야 실행)"; }
    let armTimer = null;
    const run = async () => {
      const r = await api("/api/quick/" + encodeURIComponent(q.id), {});
      if (r.ok && r.data.countdown) { DDPower.watch(15000); return; }   // 전원 끄기 등: 바로 실행하지 않고 취소 창
      toast(r.ok ? `${q.label} 실행` + (r.data.mock ? " (MOCK)" : "") : (r.data.error || "실행 실패"), !r.ok);
    };
    b.onclick = () => {
      if (!q.confirm) { run(); return; }
      if (!b.classList.contains("arm")) {   // 실수 방지: 3초 안에 한 번 더 눌러야 실행
        b.classList.add("arm"); label.textContent = "한 번 더";
        armTimer = setTimeout(() => { b.classList.remove("arm"); label.textContent = q.label; }, 3000); return;
      }
      clearTimeout(armTimer); b.classList.remove("arm"); label.textContent = q.label;
      run();
    };
    return b;
  }));
}

// ---------- AI ----------
const C = 2 * Math.PI * 48;
function untilText(iso) {
  if (!iso) return "";
  const ms = new Date(iso) - Date.now(); if (!isFinite(ms)) return "";
  if (ms <= 0) return "곧 초기화";
  const m = Math.round(ms / 60000), d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60), mm = m % 60;
  return (d ? `${d}일 ${h}시간` : h ? `${h}시간 ${mm}분` : `${mm}분`) + " 후 초기화";
}
function ringEl(key) {
  let r = document.querySelector(`.ring[data-k="${key}"]`);
  if (r) return r;
  r = el("div", "ring"); r.dataset.k = key;
  r.innerHTML = `<svg viewBox="0 0 120 120"><circle class="bgc" cx="60" cy="60" r="48"/><circle class="fg" cx="60" cy="60" r="48" stroke-dasharray="${C}" stroke-dashoffset="${C}"/><text x="60" y="60">--</text></svg><div class="ringinfo"><b></b><span></span></div>`;
  $("rings").appendChild(r); return r;
}
const meterColor = (p) => !isNum(p) ? "var(--dim)" : p >= 90 ? "var(--crit)" : p >= 70 ? "var(--warn)" : "var(--s-cpu)";
// ---------- 작업 표시줄 위젯(ai-usage-widget) 값 ----------
function spanText(sec) {
  const m = Math.max(1, Math.floor(sec / 60)), d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60), mm = m % 60;
  return d ? (h ? `${d}일 ${h}시간` : `${d}일`) : h ? (mm ? `${h}시간 ${mm}분` : `${h}시간`) : `${mm}분`;
}
const ageText = (sec) => !isNum(sec) ? "" : sec < 60 ? "방금" : spanText(sec) + " 전";
// 서비스 로고(ai-usage-widget과 같은 파일). 목록에 없는 서비스는 이름만 표시
const AI_LOGOS = { claude: {}, chatgpt: { inv: true }, antigravity: {} };
const SVC_STATUS = { stale: ["이전 값", "warn"], error: ["오류", "bad"], unsupported: ["미설치", ""] };
// 위젯 표시와 같게 버림(89.6%를 90%로 올리면 색 단계와 어긋난다)
const pctText = (p) => isNum(p) ? Math.floor(p) + "%" : "–";
function limitName(l) {
  const short = String(l.label || "").replace(/\s*한도/, "").trim() || "한도";
  return l.group ? `${l.group} · ${short}` : short;
}
function limitReset(l) {
  if (l.state === "reset") return "리셋됨 · 갱신 대기";
  if (l.state === "unused") return "사용 안 함";
  if (isNum(l.reset_in_s)) return spanText(l.reset_in_s) + " 후 리셋";
  return "리셋 시각 알 수 없음";
}
let aiwSig = "";
function renderAiWidget(w) {
  const view = (w.services || []).map(s => ({
    id: s.id, name: s.name, plan: s.plan || "", status: s.status, error: s.error || "",
    limits: (s.limits || []).map(l => ({ n: limitName(l), r: limitReset(l), p: l.pct, u: l.state === "unused" })),
  }));
  const foot = `작업 표시줄 위젯 · ${ageText(w.age_s) || "시각 없음"} 갱신` + (w.outdated ? " · 갱신 지연" : "");
  const sig = JSON.stringify([view, foot]);
  if (sig === aiwSig) return;
  aiwSig = sig; aiwView = { view, foot };
  const box = $("aiw");
  const blocks = aiBlocks(view, false);
  if (!blocks.length) blocks.push(el("div", "aierr", "위젯 설정에서 고른 서비스가 없습니다"));
  box.replaceChildren(...blocks, el("div", "aifoot", foot));
  if (drawer?.type === "ai") openAiSheet();
}
// 카드에는 서비스마다 많이 쓴 한도 2개만(사용 안 함 제외), 나머지는 카드를 누르면 창에서 전부
const AI_CARD_LIMITS = 2;
let aiwView = null;
function aiBlocks(view, full) {
  return view.map(s => {
    const b = el("div", "aisvc");
    const h = el("div", "aih");
    if (Object.hasOwn(AI_LOGOS, s.id)) {
      const img = el("img", "logo" + (AI_LOGOS[s.id].inv ? " inv" : ""));
      img.src = `/static/logos/${s.id}.png`; img.alt = ""; img.decoding = "async";
      img.onerror = () => img.remove();  // 파일이 없으면 이름만
      h.append(img);
    }
    h.append(el("b", null, s.name));
    if (s.plan) h.append(el("span", "plan", s.plan));
    const st = Object.hasOwn(SVC_STATUS, s.status) ? SVC_STATUS[s.status] : null;
    if (st) { const bd = el("span", "badge" + (st[1] ? " " + st[1] : ""), st[0]); bd.title = s.error; h.append(bd); }
    b.append(h);
    let shown = s.limits;
    if (!full) {
      const used = s.limits.filter(l => !l.u);
      const top = new Set([...used].sort((a, c) => (isNum(c.p) ? c.p : -1) - (isNum(a.p) ? a.p : -1)).slice(0, AI_CARD_LIMITS));
      shown = s.limits.filter(l => top.has(l));  // 원래 순서는 유지
      const more = s.limits.length - shown.length;
      if (more > 0) h.append(el("span", "aimore", `+${more}`));
    }
    for (const l of shown) {
      const row = el("div", "ail" + (l.u ? " unused" : ""));
      const n = el("span", "n", l.n);
      const m = el("div", "meter"), i = el("i");
      i.style.width = (isNum(l.p) ? l.p : 0) + "%"; i.style.background = meterColor(l.p); m.append(i);
      m.setAttribute("role", "img"); m.setAttribute("aria-label", `${s.name} ${l.n} ${pctText(l.p)}`);
      row.append(n, el("span", "r", l.r), el("span", "v num", pctText(l.p)), m);
      b.append(row);
    }
    if (!s.limits.length) b.append(el("div", "aierr", s.error || "표시할 한도가 없습니다"));
    else if (!shown.length) b.append(el("div", "aierr", "지금 쓰는 한도 없음"));
    return b;
  });
}
function openAiSheet() {
  if (!aiwView || $("aiw").hidden) return;
  if (drawer?.type !== "ai") openSheet("ai");
  const body = el("div", "sheetbody aisheet");
  body.append(...aiBlocks(aiwView.view, true), el("div", "aifoot", aiwView.foot));
  sheet.replaceChildren(head("AI 사용량"), body);
}
$("ai").addEventListener("click", openAiSheet);

function renderAi(a, provs, w) {
  const badge = $("aiBadge");
  const useW = !!(w && w.available);
  $("aiw").hidden = !useW; $("rings").hidden = useW;
  if (useW) {
    $("provs").hidden = true;
    $("aiTitle").textContent = "AI 사용량";
    const tag = w.source === "mock" ? "MOCK" : w.outdated ? "갱신 지연" : w.error ? "읽기 오류" : "";
    badge.hidden = !tag; badge.textContent = tag; badge.title = w.error || "";
    badge.className = "badge" + (tag && w.source !== "mock" ? " warn" : "");
    renderAiWidget(w);
    return;
  }
  aiwSig = ""; aiwView = null;
  if (drawer?.type === "ai") closeSheet();  // 위젯 데이터가 사라지면 열린 창의 옛 값을 남기지 않는다
  if (!a || !a.available) { $("aiTitle").textContent = "AI 한도"; badge.hidden = false; badge.className = "badge bad"; badge.textContent = "데이터 없음"; }
  else {
    $("aiTitle").textContent = `${a.provider || "AI"} 한도` + (a.plan ? ` · ${a.plan}` : "");
    const tag = a.source === "sample" ? "샘플" : a.source === "mock" ? "MOCK" : a.stale ? "오래됨" : "";
    badge.hidden = !tag; badge.textContent = tag; badge.className = "badge" + (a.stale || a.source === "sample" ? " warn" : ""); badge.title = a.error || "";
    for (const key of ["session", "weekly"]) {
      const m = a[key]; const r = ringEl(key);
      const p = m && isNum(m.percent) ? m.percent : null;
      const fg = r.querySelector(".fg");
      fg.style.strokeDashoffset = C * (1 - (p ?? 0) / 100); fg.style.stroke = meterColor(p);
      r.querySelector("text").textContent = p == null ? "N/A" : Math.round(p) + "%";
      r.querySelector("b").textContent = (m?.label || (key === "session" ? "세션" : "주간")) + (m && isNum(m.used) && isNum(m.limit) ? ` ${m.used}/${m.limit}` : "");
      r.querySelector("span").textContent = m ? untilText(m.resets_at) : "데이터 없음";
    }
  }
  const box = $("provs");
  box.hidden = !provs?.length;
  if (provs?.length) box.replaceChildren(...provs.map(p => {
    const row = el("div", "prov"); row.title = p.error || "";
    row.appendChild(el("span", null, p.provider || p.id));
    const bars = el("div", "bars");
    const s = p.session?.percent, w = p.weekly?.percent;
    for (const v of [s, w]) { const m = el("div", "meter"); m.style.height = "5px"; const i = el("i"); i.style.width = (isNum(v) ? v : 0) + "%"; i.style.background = meterColor(v); m.appendChild(i); bars.appendChild(m); }
    row.append(bars, el("span", "v num", p.available ? (isNum(s) ? Math.round(s) + "%" : "N/A") : "없음"));
    return row;
  }));
}

// ---------- 시스템 카드 ----------
function setText(id, text, na) { const e = $(id); e.textContent = text; e.classList.toggle("na", !!na); }
function renderCpu(c, hist) {
  setText("cpuUse", c && isNum(c.usage) ? c.usage.toFixed(0) + "%" : "N/A", !c);
  $("cpuSub").textContent = c ? [isNum(c.freq_mhz) ? (c.freq_mhz / 1000).toFixed(2) + " GHz" : null, c.threads ? c.threads + "스레드" : null].filter(Boolean).join(" · ") : "";
  const t = $("cpuTemp"); t.textContent = isNum(c?.temp) ? c.temp.toFixed(0) + "℃" : "온도 N/A";
  spark($("cpuSpark"), [{ data: hist.cpu, color: "var(--s-cpu)" }]);
  const box = $("cores"), pc = c?.per_core || [];
  if (box.children.length !== pc.length) box.replaceChildren(...pc.map(() => { const i = el("i"); i.appendChild(el("b")); return i; }));
  pc.forEach((v, i) => { const b = box.children[i]; b.firstChild.style.height = (isNum(v) ? Math.max(2, v) : 0) + "%"; b.title = `코어 ${i}: ${fmt(v, "%")}`; });
  renderTops($("cpuTops"), last?.top_apps?.cpu, (v) => v.toFixed(1) + "%", "CPU를 쓰는 앱 없음");
}
let gpuSig = null;
function renderGpu(gs, hist) {
  // 첫 GPU(주 GPU)만 크게, 두 번째(보통 내장 그래픽)는 아래 한 줄로만 — 눌러서 상세는 그대로
  const box = $("gpuSecs"); gs = (gs || []).slice(0, 2);
  const sig = gs.map(g => g.luid).join("|");
  if (sig !== gpuSig) {
    gpuSig = sig;
    if (!gs.length) { box.replaceChildren(el("div", "note warn", "GPU 정보를 가져오지 못했습니다.")); return; }
    box.replaceChildren(...gs.map((g, i) => {
      if (i > 0) {
        const m = el("button", "gmini"); m.type = "button"; m.dataset.luid = g.luid;
        m.innerHTML = `<svg class="ricon" style="color:${gpuColor(i)}" viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="6" width="20" height="11" rx="2"/><circle cx="9" cy="11.5" r="3"/><path d="M15 9.5h4M15 13.5h4M6 17v3M10 17v3"/></svg><span class="gname"></span><span class="achip">⚠</span><span class="sp"></span><b class="num guse"></b><span class="chip gtemp"></span><span class="chev">›</span>`;
        m.onclick = () => openBreakdown("gpu", g.luid);
        return m;
      }
      const s = el("div", "gsec"); s.dataset.luid = g.luid;
      // 아이콘 선 색 = 그 GPU의 추세선 색(이름 글자와 함께 표시되므로 색만으로 구분하지 않음)
      s.innerHTML = `<div class="label"><svg class="ricon" style="color:${gpuColor(i)}" viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="6" width="20" height="11" rx="2"/><circle cx="9" cy="11.5" r="3"/><path d="M15 9.5h4M15 13.5h4M6 17v3M10 17v3"/></svg><span class="gname"></span><span class="achip">⚠</span><span class="sp"></span><span class="chip gtemp"></span><span class="chev">›</span></div>
        <div class="bigrow"><span class="big num guse"></span><span class="gmeta gm1"></span></div><div class="gmeta gm2"></div>
        <svg class="spark third" viewBox="0 0 100 40" preserveAspectRatio="none"></svg><div class="tops gtops"></div>`;
      s.onclick = () => openBreakdown("gpu", g.luid);
      return s;
    }));
  }
  gs.forEach((g, i) => {
    const s = box.children[i]; if (!s) return;
    s.querySelector(".gname").textContent = gpuName(g); s.querySelector(".gname").title = g.name || "";
    setText2(s.querySelector(".guse"), fmt(g.usage, "%"), !isNum(g.usage));
    const gt = s.querySelector(".gtemp");
    gt.textContent = isNum(g.temp) ? g.temp.toFixed(0) + "℃" : i > 0 ? "" : "온도 N/A";
    gt.hidden = i > 0 && !isNum(g.temp);
    if (i > 0) return;  // 한 줄짜리는 사용률·온도만
    const vram = isNum(g.mem_used_mb) ? `VRAM ${(g.mem_used_mb / 1024).toFixed(1)}${isNum(g.mem_total_mb) && g.mem_total_mb >= 1024 ? "/" + (g.mem_total_mb / 1024).toFixed(0) : ""} GB` : null;
    s.querySelector(".gm1").textContent = isNum(g.power_w) ? g.power_w.toFixed(0) + " W" : "";
    s.querySelector(".gm2").textContent = [vram, isNum(g.shared_used_mb) ? `공유 ${(g.shared_used_mb / 1024).toFixed(1)} GB` : null, isNum(g.clock_mhz) ? g.clock_mhz.toFixed(0) + " MHz" : null].filter(Boolean).join(" · ") || "세부 정보 없음";
    spark(s.querySelector(".spark"), [{ data: hist["gpu:" + g.luid] || [], color: gpuColor(i) }]);
    renderTops(s.querySelector(".gtops"), last?.top_apps?.gpu?.[g.luid], (v) => v.toFixed(v < 10 ? 1 : 0) + "%", "이 GPU를 쓰는 앱 없음");
  });
}
function setText2(e, text, na) { e.textContent = text; e.classList.toggle("na", !!na); }
function renderRam(r, hist) {
  setText("ramUse", r && isNum(r.used_gb) ? r.used_gb.toFixed(1) : "N/A", !r);
  if (r && isNum(r.total_gb)) $("ramUse").insertAdjacentHTML("beforeend", ` <small>/ ${r.total_gb.toFixed(0)} GB</small>`);
  $("ramPct").textContent = fmt(r?.usage, "%");
  spark($("ramSpark"), [{ data: hist.ram, color: "var(--s-ram)" }]);
  $("ramBar").style.width = (r?.usage || 0) + "%";
  $("ramAvail").textContent = r && isNum(r.available_gb) ? `여유 ${r.available_gb.toFixed(1)} GB` : "N/A";
  $("swapBar").style.width = (r?.swap_usage || 0) + "%";
  $("swapV").textContent = r && isNum(r.swap_used_gb) ? `${r.swap_used_gb.toFixed(1)}/${fmt(r.swap_total_gb, " GB", 0)}` : "N/A";
  renderTops($("ramTops"), last?.top_apps?.ram, fmtMB, "앱 정보 없음");
}
// 네트워크 연결 종류별 선 아이콘(다른 카드 제목 아이콘과 같은 굵기)
const NET_ICON = {
  wifi: '<path d="M2.5 9a14 14 0 0 1 19 0"/><path d="M5.5 12.5a9.5 9.5 0 0 1 13 0"/><path d="M8.7 15.8a5 5 0 0 1 6.6 0"/><path d="M12 19.2h.01"/>',
  ethernet: '<rect x="4" y="4" width="16" height="12" rx="2"/><path d="M8 16v4h8v-4"/><path d="M8 8v3M11 8v3M14 8v3M17 8v3" opacity=".9"/>',
  mobile: '<path d="M4 20h2v-4H4zM9 20h2v-7H9zM14 20h2v-10h-2zM19 20h2V6h-2z"/>',
  other: '<path d="M8 20V5M4 9l4-4 4 4"/><path d="M16 4v15M12 15l4 4 4-4"/>',
  off: '<path d="M3 3l18 18"/><path d="M8.7 15.8a5 5 0 0 1 6.6 0"/><path d="M5.5 12.5a9.5 9.5 0 0 1 4-2.3M2.5 9a14 14 0 0 1 5-3.2M14.5 10.2a9.5 9.5 0 0 1 4 2.3M12 5a14 14 0 0 1 9.5 4"/><path d="M12 19.2h.01"/>',
};
const NET_NAME = { wifi: "Wi-Fi", ethernet: "이더넷", mobile: "모바일", other: "기타 연결" };
const fmtLink = (mbps) => !isNum(mbps) ? null : mbps >= 1000 ? `${+(mbps / 1000).toFixed(mbps % 1000 ? 1 : 0)} Gbps` : `${Math.round(mbps)} Mbps`;
let netIconKind = null;
function renderNet(io, net, hist) {
  const kind = net?.connected ? (net.type || "other") : "off";
  if (kind !== netIconKind) { netIconKind = kind; $("netIcon").innerHTML = SVG(NET_ICON[kind] || NET_ICON.other).replace("<svg ", '<svg class="ricon" aria-hidden="true" '); }
  setText2($("netType"), net ? (net.connected ? NET_NAME[kind] || "연결" : "연결 없음") : "--", !net?.connected);
  $("netType").classList.toggle("off", !net?.connected);
  $("netDown").textContent = fmtRate(io?.net_down_bps); $("netUp").textContent = fmtRate(io?.net_up_bps);
  // 어댑터 이름·연결 속도는 자주 볼 정보가 아니라 연결 종류 칩을 길게 누르면(title) 보이게만
  const link = fmtLink(net?.link_mbps);
  $("netType").title = !net ? "" : !net.connected ? "인터넷 연결을 찾지 못했습니다"
    : [net.name, net.adapter, link && "연결 속도 " + link].filter(Boolean).join(" · ");
}
let drivesSig = "";
function renderDisk(io, disks, disk) {
  $("diskR").textContent = fmtRate(io?.disk_read_bps); $("diskW").textContent = fmtRate(io?.disk_write_bps);
  const list = (disks && disks.length) ? disks : (disk ? [disk] : []);
  const low = new Set(alerts.filter(a => a.card === "disk").map(a => a.path));
  const sig = JSON.stringify([list, [...low]]);
  if (sig === drivesSig) return;
  drivesSig = sig;
  const box = $("drives");
  if (!list.length) { box.replaceChildren(el("div", "sub", "드라이브 정보를 읽지 못했습니다")); return; }
  box.replaceChildren(...list.map(d => {
    const row = el("div", "drv" + (low.has(d.path) ? " low" : ""));
    // 1줄: 드라이브 문자 + 남은 용량(크게) / 막대(사용량) / 2줄: 이름 · 전체 용량 · 여유 비율
    const top = el("div", "dtop");
    top.append(el("span", "dl", d.path || "?"), el("span", "df num", fmt(d.free_gb, " GB", d.free_gb < 100 ? 1 : 0) + " 남음"));
    const meter = el("div", "meter"), bar = el("i");
    bar.style.width = (d.used_pct || 0) + "%";
    bar.style.background = low.has(d.path) ? "var(--crit)" : "#6b7590";
    meter.appendChild(bar);
    const sub = el("div", "dsub num", [d.label, `전체 ${fmt(d.total_gb, " GB", 0)}`, `여유 ${fmt(d.free_pct, "%")}`].filter(Boolean).join(" · "));
    row.title = `${d.path}${d.label ? " (" + d.label + ")" : ""} 사용 ${fmt(d.used_pct, "%")} · 여유 ${fmt(d.free_pct, "%")}`;
    row.append(top, meter, sub);
    return row;
  }));
}
function renderBattery(b) {
  const e = $("battery");
  if (!b || !isNum(b.percent)) { e.hidden = true; return; }
  e.hidden = false;
  const p = Math.round(b.percent), w = Math.max(1, 14 * p / 100), low = p <= 15 && !b.plugged;
  e.innerHTML = SVG(`<rect x="2" y="7" width="18" height="10" rx="2"/><path d="M22 11v2"/><rect x="4" y="9" width="${w.toFixed(1)}" height="6" rx="1" fill="${low ? "var(--crit)" : "currentColor"}" stroke="none"/>`)
    + (b.plugged ? SVG('<path d="M13 2 6 13h5l-1 9 7-11h-5z"/>') : "");
  e.append(p + "%"); e.title = b.plugged ? "전원 연결됨" : "배터리 사용 중";
}

// ---------- 경고 ----------
let alerts = [], alertSig = null;
function renderAlerts(list) {
  alerts = list || [];
  const sig = JSON.stringify(alerts), changed = sig !== alertSig; alertSig = sig;
  const has = (id) => alerts.some(a => a.id === id);
  $("cpuTemp").classList.toggle("hot", has("cpu_temp"));
  $("ramPct").classList.toggle("hot", has("ram"));
  document.querySelectorAll(".gsec, .gmini").forEach(s => s.querySelector(".gtemp").classList.toggle("hot", has("gpu_temp:" + s.dataset.luid)));
  const cards = new Set(alerts.map(a => a.card));
  for (const id of ["cpu", "ram", "proc"]) $(id).classList.toggle("alert", cards.has(id));
  $("io").classList.toggle("alert", cards.has("disk"));  // 디스크는 네트워크와 한 칸(#io)을 쓴다
  const gpuAlerts = new Set(alerts.filter(a => a.card === "gpu").map(a => a.target?.gpu));
  $("gpu").classList.toggle("alert", gpuAlerts.size > 0);
  document.querySelectorAll(".gsec, .gmini").forEach(s => s.querySelector(".achip").style.display = gpuAlerts.has(s.dataset.luid) ? "inline" : "none");
  const b = $("alertBadge");
  b.hidden = !alerts.length;
  if (alerts.length) b.textContent = `⚠ ${alerts[0].title}` + (alerts.length > 1 ? ` 외 ${alerts.length - 1}` : "");
  if (drawer?.type === "alerts" && changed) renderAlertSheet();
}
function goAlert(a) {
  const t = a.target;
  if (!t) { closeSheet(); toast(a.detail); return; }
  if (t.type === "breakdown") openBreakdown(t.kind, t.gpu);
  else if (t.type === "process") openProcess({ pid: t.pid, name: t.name });
}
$("alertBadge").onclick = () => { if (alerts.length === 1) goAlert(alerts[0]); else { openSheet("alerts"); renderAlertSheet(); } };
function renderAlertSheet() {
  const body = el("div", "sheetbody");
  if (!alerts.length) body.appendChild(el("div", "note", "현재 경고가 없습니다."));
  for (const a of alerts) { const b = el("button", "alertrow"); b.append(el("b", null, "⚠ " + a.title), el("span", null, a.detail + (a.target ? "  ›" : ""))); b.onclick = () => goAlert(a); body.appendChild(b); }
  sheet.replaceChildren(head("경고"), body);
}

// ---------- 프로세스 패널 ----------
let procSort = localStorage.getItem("dd_sort") || "load";
let procGroup = localStorage.getItem("dd_group") !== "0";
let procLimit = 12;
const COLS = { load: ["CPU", "메모리", "GPU"], cpu: ["CPU", "메모리", "GPU"], memory: ["CPU", "메모리", "GPU"], gpu: ["CPU", "메모리", "GPU"], disk: ["CPU", "메모리", "디스크"] };
const SELCOL = { load: -1, cpu: 0, memory: 1, gpu: 2, disk: 2 };
function paintProcTools() {
  document.querySelectorAll("#sortTabs button").forEach(b => b.classList.toggle("on", b.dataset.sort === procSort));
  $("groupBtn").classList.toggle("on", procGroup); $("groupBtn").textContent = procGroup ? "✓ 앱별 묶기" : "앱별 묶기";
}
document.querySelectorAll("#sortTabs button").forEach(b => b.onclick = () => { procSort = b.dataset.sort; localStorage.setItem("dd_sort", procSort); paintProcTools(); poll(true); });
$("groupBtn").onclick = () => { procGroup = !procGroup; localStorage.setItem("dd_group", procGroup ? "1" : "0"); paintProcTools(); poll(true); };
function rowHeight() { return Math.round(Math.max(38, Math.min(54, innerHeight * 0.058))); }
function computeLimit() {
  const box = $("plist"); const rh = rowHeight();
  box.style.setProperty("--rowh", rh + "px");
  const h = box.clientHeight - 22; // 머리글
  procLimit = Math.max(4, Math.min(40, Math.floor(h / rh)));
}
window.addEventListener("resize", () => { computeLimit(); poll(true); });
let procTouchUntil = 0; // 손가락이 목록 위에 있는 동안은 행을 다시 그리지 않는다(탭 유실 방지)
$("plist").addEventListener("pointerdown", () => procTouchUntil = Date.now() + 10000);
["pointerup", "pointercancel"].forEach(ev => window.addEventListener(ev, () => { if (procTouchUntil) procTouchUntil = Date.now() + 400; }));
function badgeEls(bs) { return (bs || []).map(b => el("span", "rb " + b, b)); }
function renderProcs(list, count, sortUsed) {
  $("procCount").textContent = isNum(count) ? count + "개" : "";
  if (Date.now() < procTouchUntil) return;
  const box = $("plist");
  const cols = COLS[sortUsed] || COLS.load, sel = SELCOL[sortUsed] ?? -1;
  const hd = el("div", "prow phead"); const hn = el("span", null, "이름"); hn.title = "막대 = 정렬 기준 값(최댓값 대비)"; hd.append(el("span", "ic"), hn);
  cols.forEach((c, i) => hd.appendChild(el("span", "c" + (i === sel ? " sel" : ""), c)));
  const maxScore = Math.max(1, ...(list || []).map(p => p.score || 0));
  const rows = (list || []).map(p => {
    const b = el("button", "prow");
    const metric = sortUsed === "cpu" ? p.cpu_avg : sortUsed === "memory" ? p.mem_pct : sortUsed === "gpu" ? p.gpu_avg : sortUsed === "disk" ? p.disk_avg : p.score;
    const mx = sortUsed === "load" ? maxScore : Math.max(1e-9, ...(list.map(x => (sortUsed === "cpu" ? x.cpu_avg : sortUsed === "memory" ? x.mem_pct : sortUsed === "gpu" ? x.gpu_avg : sortUsed === "disk" ? x.disk_avg : x.score) || 0)));
    b.style.setProperty("--w", (clamp01((metric || 0) / mx) * 100).toFixed(1) + "%");
    const n = el("span", "n"), l1 = el("span", "l1"), l2 = el("span", "l2");
    const nm = el("span", "t", appBase(p.name)); nm.title = p.name || ""; l1.appendChild(nm);
    if (p.killable === false) l1.appendChild(el("span", "lock", "🔒"));
    if (p.count > 1) l2.appendChild(el("span", "cnt", "×" + p.count));
    l2.append(...badgeEls(p.badges));
    n.append(l1, l2);
    const third = sortUsed === "disk" ? fmtRate(p.disk_avg).replace("/s", "") : (isNum(p.gpu) && p.gpu > 0 ? p.gpu.toFixed(0) + "%" : "–");
    const vals = [fmt(p.cpu_avg ?? p.cpu, "%", 1), fmtMB(p.mem_mb), third];
    vals.forEach((v, i) => b.appendChild(el("span", "c num" + (i === sel ? " sel" : ""), v)));
    b.prepend(appIcon(p.name, p.icon), n);
    b.onclick = () => openProcess(p);
    return b;
  });
  box.replaceChildren(hd, ...rows);
  if (!rows.length) box.appendChild(el("div", "note", "프로세스 정보를 가져올 수 없습니다."));
}

// ---------- 리소스별 상세 ----------
document.querySelectorAll("[data-bd]").forEach(c => c.onclick = () => openBreakdown(c.dataset.bd));
let bd = null; // {kind, gpu, chart, list, ...}
let bdGroup = localStorage.getItem("dd_bdgroup") !== "0";
let bdTouchUntil = 0;
function openBreakdown(kind, gpu) {
  openSheet("breakdown", true);
  drawer.kind = kind;
  bd = { kind, gpu: gpu || null, data: null };
  const tabs = el("div", "tabs");
  for (const [k, label] of [["cpu", "CPU"], ["gpu", "GPU"], ["ram", "메모리"]]) {
    const b = el("button", k === kind ? "on" : "", label); b.onclick = () => openBreakdown(k); tabs.appendChild(b);
  }
  const grp = el("button", "toggle"); const paintGrp = () => { grp.classList.toggle("on", bdGroup); grp.textContent = bdGroup ? "✓ 앱별 묶기" : "PID별 보기"; };
  paintGrp(); grp.onclick = () => { bdGroup = !bdGroup; localStorage.setItem("dd_bdgroup", bdGroup ? "1" : "0"); paintGrp(); pollBreakdown(); };
  const tools = el("div", "bdtools"); tools.append(tabs);
  bd.adapterTabs = el("div", "tabs"); bd.adapterTabs.hidden = kind !== "gpu"; tools.append(bd.adapterTabs, el("span", "sp"), grp);
  tools.lastChild.style.marginLeft = "auto";
  bd.chips = el("div", "chips");
  const chartHost = el("div"); bd.chart = makeChart(chartHost);
  bd.legend = el("div"); bd.note = el("div"); bd.list = el("div", "bdlist");
  const body = el("div", "sheetbody");
  body.addEventListener("pointerdown", () => bdTouchUntil = Date.now() + 10000);
  body.addEventListener("pointerup", () => bdTouchUntil = Date.now() + 500);
  body.addEventListener("pointercancel", () => bdTouchUntil = Date.now() + 500);
  body.append(bd.list, bd.note);
  const title = { cpu: "CPU 사용 상세", gpu: "GPU 사용 상세", ram: "메모리 사용 상세" }[kind];
  sheet.replaceChildren(head(title), tools, bd.chips, chartHost, bd.legend, body);
  if (last) renderBdChips();
  pollBreakdown();
}
let bdPolling = false, bdTimer = null;
async function pollBreakdown() {
  clearTimeout(bdTimer);
  if (!bd || drawer?.type !== "breakdown") return;
  if (bdPolling) { bdTimer = setTimeout(pollBreakdown, 300); return; }
  bdPolling = true;
  const my = bd;
  const q = new URLSearchParams({ group: bdGroup ? "true" : "false" }); if (bd.gpu) q.set("gpu", bd.gpu);
  const r = await api(`/api/breakdown/${bd.kind}?` + q);
  bdPolling = false;
  if (my !== bd || drawer?.type !== "breakdown") return;
  if (r.ok) { bd.data = r.data; if (!bd.gpu && r.data.gpu) bd.gpu = r.data.gpu; renderBreakdown(); }
  else { bd.note.replaceChildren(el("div", "note warn", r.data.error || "상세 정보를 가져오지 못했습니다.")); }
  bdTimer = setTimeout(pollBreakdown, document.hidden ? 5000 : 1500);
}
function renderBdChips() {
  if (!bd || !last) return;
  const s = last, chips = [];
  if (bd.kind === "cpu") {
    const c = s.cpu || {};
    chips.push(c.name, isNum(c.freq_mhz) ? (c.freq_mhz / 1000).toFixed(2) + " GHz" : null, c.cores ? `${c.cores}코어 ${c.threads}스레드` : null,
      isNum(c.temp) ? `온도 ${c.temp.toFixed(0)}℃ (${c.temp_source})` : "온도 N/A");
  } else if (bd.kind === "ram") {
    const r = s.ram || {};
    chips.push(`사용 ${fmt(r.used_gb, "", 1)} / ${fmt(r.total_gb, " GB", 1)}`, `여유 ${fmt(r.available_gb, " GB", 1)}`, `스왑 ${fmt(r.swap_used_gb, "", 1)} / ${fmt(r.swap_total_gb, " GB", 1)}`,
      s.memory_source === "private_working_set" ? "프로세스 값: 개인 작업 집합(작업 관리자 '메모리' 열)" : s.memory_source === "rss" ? "프로세스 값: 작업 집합(RSS)" : null);
  } else {
    const g = (s.gpu || []).find(x => x.luid === bd.gpu) || (s.gpu || [])[0] || {};
    chips.push(g.name, isNum(g.temp) ? `온도 ${g.temp.toFixed(0)}℃` : "온도 N/A", isNum(g.power_w) ? `전력 ${g.power_w.toFixed(1)} W` : null,
      isNum(g.mem_used_mb) ? `VRAM ${(g.mem_used_mb / 1024).toFixed(1)}${isNum(g.mem_total_mb) ? " / " + (g.mem_total_mb / 1024).toFixed(1) : ""} GB` : null,
      isNum(g.clock_mhz) ? `${g.clock_mhz.toFixed(0)} MHz` : null, isNum(g.usage_smi) ? `nvidia-smi ${g.usage_smi.toFixed(0)}%` : null);
  }
  bd.chips.replaceChildren(...chips.filter(Boolean).map(t => el("span", "chip", t)));
  if (bd.kind === "cpu" && !isNum(s.cpu?.temp)) bd.chips.appendChild(el("span", "chip hot", "온도 센서 없음: README 5절(LibreHardwareMonitor 웹 서버)"));
}
function renderBreakdown() {
  const d = bd.data; if (!d) return;
  renderBdChips();
  // GPU 어댑터 탭
  if (d.kind === "gpu") {
    bd.adapterTabs.hidden = !(d.adapters || []).length;
    bd.adapterTabs.replaceChildren(...(d.adapters || []).map((a, i) => {
      const b = el("button", a.luid === d.gpu ? "on" : "", `${gpuName(a)} ${fmt(a.usage, "%")}`);
      const k = el("i", "key"); k.style.background = gpuColor(i); b.prepend(k);
      b.onclick = () => { bd.gpu = a.luid; pollBreakdown(); }; return b;
    }));
  }
  const gi = Math.max(0, (d.adapters || []).findIndex(a => a.luid === d.gpu));
  const color = d.kind === "gpu" ? gpuColor(gi) : RES_COLOR[d.kind];
  // 60초 차트
  if (d.kind === "ram") {
    bd.chart.update([{ data: d.history, color, label: "사용률" }], 100, (v) => v.toFixed(0) + "%");
    bd.legend.replaceChildren(legend([["전체 메모리 사용률(60초)", color]]));
  } else {
    bd.chart.update([{ data: d.history, color, label: "사용률" }], 100, (v) => v.toFixed(0) + "%");
    bd.legend.replaceChildren(legend([[d.kind === "cpu" ? "전체 CPU 사용률(60초)" : "GPU 사용률(60초, 작업 관리자와 같은 카운터)", color]]));
  }
  if (Date.now() < bdTouchUntil) return;
  // 목록
  const rows = d.rows || [], mx = Math.max(1e-9, ...rows.map(r => r.value || 0));
  const hd = el("div", "brow bdhead");
  const secLabel = d.kind === "gpu" ? "VRAM" : d.kind === "ram" ? "전체 대비" : "메모리";
  hd.append(el("span", null, d.group ? "앱(프로세스 수)" : "프로세스"), el("span", null, "막대: 가장 큰 항목 기준"), el("span", "v", d.kind === "ram" ? "메모리" : "사용률"), el("span", "s", secLabel));
  const out = [hd];
  for (const r of rows) {
    const b = el("button", "brow");
    const n = el("span", "n"); n.appendChild(el("span", "t", r.name));
    if (r.count > 1) n.appendChild(el("span", "cnt", "×" + r.count));
    if (r.killable === false) n.appendChild(el("span", "cnt", "🔒"));
    const bar = el("div", "bar"); const i = el("i"); i.style.width = (clamp01(r.value / mx) * 100).toFixed(1) + "%"; i.style.background = color; bar.appendChild(i);
    const v = d.kind === "ram" ? fmtMB(r.value) : r.value.toFixed(1) + "%";
    const sec = d.kind === "gpu" ? fmtMB(r.vram) : d.kind === "ram" ? fmt(r.pct, "%", 1) : fmtMB(r.mem_mb);
    b.append(n, bar, el("span", "v num", v), el("span", "s num", sec));
    b.onclick = () => openProcess({ pid: r.pid, name: r.name, count: r.count, pids: r.pids });
    out.push(b);
  }
  if (d.rest && d.rest.count) {
    const b = el("div", "brow rest"); b.append(el("span", null, `나머지 ${d.rest.count}개 합계`), el("span"), el("span", "v num", d.kind === "ram" ? fmtMB(d.rest.value) : d.rest.value.toFixed(1) + "%"), el("span"));
    out.push(b);
  }
  if (d.kind === "ram" && isNum(d.non_process_mb)) {
    const b = el("div", "brow rest"); b.append(el("span", null, "프로세스 밖(커널·드라이버·캐시 등)"), el("span"), el("span", "v num", fmtMB(d.non_process_mb)), el("span"));
    out.push(b);
  }
  if (!rows.length) out.push(el("div", "note", d.kind === "gpu" ? "이 GPU를 쓰는 프로세스가 없습니다." : "표시할 프로세스가 없습니다."));
  bd.list.replaceChildren(...out);
  const tot = d.kind === "ram" ? `프로세스 합계 ${fmtMB(d.sum)} · 사용 중 ${fmtMB(d.total)}` : `프로세스 합계 ${fmt(d.sum, "%", 1)} · 전체 ${fmt(d.total, "%", 1)}`;
  bd.note.replaceChildren(el("div", "note", `${tot} · 프로세스 ${d.process_count}개` +
    (d.kind === "cpu" ? "\n값은 전체 논리 코어 대비 %(작업 관리자와 같은 기준)입니다." : d.kind === "gpu" ? "\n프로세스별 값은 엔진 종류(3D·복사·비디오 등) 중 가장 높은 사용률입니다(작업 관리자와 같은 방식)." : "")));
}

// ---------- 프로세스 상세 + 종료 ----------
let procTimer = null;
async function openProcess(p) {
  openSheet("proc"); drawer.pid = p.pid; drawer.group = p.count > 1 ? p : null; drawer.confirming = false;
  sheet.replaceChildren(head(p.name, "PID " + p.pid), el("div", "note", "불러오는 중…"));
  await refreshProcess(true);
}
async function refreshProcess(first = false) {
  clearTimeout(procTimer);
  if (drawer?.type !== "proc") return;
  const pid = drawer.pid;
  const r = await api("/api/process/" + pid);
  if (drawer?.type !== "proc" || drawer.pid !== pid) return;
  if (!r.ok) {
    if (first) { sheet.replaceChildren(head(drawer.name || "프로세스", "PID " + pid), el("div", "note warn", r.data.error || "프로세스 정보를 가져올 수 없습니다 (이미 종료되었을 수 있음).")); return; }
    if (r.status === 404) { if (drawer.memLine) drawer.memLine.textContent = "프로세스가 종료되었습니다."; return; }
    procTimer = setTimeout(refreshProcess, 3000);  // 일시적 연결 실패는 다시 시도
    return;
  }
  drawer.data = r.data;
  if (first) renderProcess(r.data, false); else if (!drawer.confirming) updateProcess(r.data);
  procTimer = setTimeout(refreshProcess, 2000);
}
function updateProcess(d) {
  if (!drawer.chart) return;
  drawer.chart.update([{ data: d.history?.cpu || [], color: "var(--s-cpu)", label: "CPU" }, { data: d.history?.gpu || [], color: "var(--s-gpu1)", label: "GPU", area: false }], 100, (v) => v.toFixed(1) + "%", (v) => v.toFixed(0) + "%");
  const mem = d.history?.mem_mb || [];
  drawer.memLine.textContent = `메모리 ${fmtMB(d.mem_mb)}` + (mem.length > 1 ? ` (60초 최소 ${fmtMB(Math.min(...mem))} · 최대 ${fmtMB(Math.max(...mem))})` : "");
  drawer.kvBox.replaceChildren(procKv(d));
}
function procKv(d) {
  return kv([["CPU", fmt(d.cpu, "%", 1)], ["메모리(개인)", isNum(d.mem_mb) ? fmtMB(d.mem_mb) : null], ["GPU", isNum(d.gpu) ? d.gpu.toFixed(1) + "%" : null],
    ["VRAM", isNum(d.vram_mb) && d.vram_mb > 0 ? fmtMB(d.vram_mb) : null], ["디스크 I/O", isNum(d.disk_bps) ? fmtRate(d.disk_bps) : null],
    ["종합 부하", isNum(d.score) ? d.score.toFixed(1) + (d.badges?.length ? " · " + d.badges.join(", ") : "") : null],
    ["상태", d.status], ["경로", d.exe], ["사용자", d.username], ["스레드", d.threads], ["시작", d.started_at ? d.started_at.replace("T", " ") : null]]);
}
function renderProcess(d, confirming) {
  drawer.confirming = confirming;
  const top = el("div");
  const chartHost = el("div"); drawer.chart = makeChart(chartHost);
  drawer.memLine = el("div", "sub");
  top.append(chartHost, legend([["CPU %", "var(--s-cpu)"], ["GPU %", "var(--s-gpu1)"]]), drawer.memLine);
  const body = el("div", "sheetbody");
  drawer.kvBox = el("div"); body.appendChild(drawer.kvBox);
  if (drawer.group) body.appendChild(el("div", "note", `'${drawer.group.name}' 이름의 프로세스 ${drawer.group.count}개가 묶여 있습니다. 여기 정보와 종료는 가장 무거운 PID ${d.pid} 하나에만 해당합니다.`));
  if (!d.killable) body.appendChild(el("div", "note warn", "🔒 종료할 수 없습니다: " + (d.block_reason || "보호된 프로세스")));
  const actions = el("div", "actions");
  if (!confirming) {
    const close = el("button", "btn", "닫기"); close.onclick = closeSheet;
    const kill = el("button", "btn danger", "프로세스 종료…"); kill.disabled = !d.killable; kill.onclick = () => renderProcess(d, true);
    actions.append(close, kill);
  } else {
    const box = el("div", "confirmbox");
    box.appendChild(el("p", null, `정말 '${d.name}' (PID ${d.pid})을(를) 종료할까요?`));
    box.appendChild(el("div", "sub", "저장하지 않은 작업은 사라집니다. 이 작업은 되돌릴 수 없습니다."));
    body.appendChild(box);
    const cancel = el("button", "btn", "취소"); cancel.onclick = () => renderProcess(drawer.data || d, false);
    const ok = el("button", "btn danger solid", "종료 확인");
    ok.onclick = async () => {
      ok.disabled = true; ok.textContent = "종료 중…";
      const r = await api("/api/process/kill", { pid: d.pid, name: d.name, confirm: true });
      if (r.ok && r.data.terminated === false) { toast(`${d.name}: 종료 요청을 보냈지만 아직 실행 중입니다`, true); closeSheet(); poll(true); }
      else if (r.ok) { toast(`${d.name} 종료됨`); closeSheet(); poll(true); }
      else { toast(r.data.error || "종료 실패", true); renderProcess(d, false); }
    };
    actions.append(cancel, ok);
  }
  body.appendChild(actions);
  sheet.replaceChildren(head(d.name || "프로세스", "PID " + d.pid), top, body);
  updateProcess(d);
}

// ---------- 폴링 ----------
let last = null, pollMs = 1500, pollTimer = null, failCount = 0, polling = false, lastOkAt = 0, wasOffline = false;
let sysActive = false; // 1번 페이지가 보일 때만 폴링(v3)
const hhmmss = (t) => { const d = new Date(t); return [d.getHours(), d.getMinutes(), d.getSeconds()].map(n => String(n).padStart(2, "0")).join(":"); };
function setConn(ok, status) {
  $("connDot").className = "dot " + (ok ? "on" : "off");
  $("connText").textContent = ok ? "실시간" : failCount >= 2 ? "연결 끊김 — 자동 재연결 중" : "재연결 중…";
  const offline = !ok && failCount >= 2;
  document.body.classList.toggle("offline", offline);
  $("connBanner").hidden = !offline;
  if (offline) {
    const why = status ? `서버 응답 오류(${status})` : "PC와 연결이 끊겼습니다";
    $("connBannerText").textContent = `${why} · 자동 재연결 ${failCount}회째` + (lastOkAt ? ` · 마지막 갱신 ${hhmmss(lastOkAt)}` : "");
    wasOffline = true;
  } else if (ok && wasOffline) { wasOffline = false; toast("다시 연결되었습니다"); }
}
$("retryBtn").onclick = () => { $("connBannerText").textContent = "재연결 시도 중…"; poll(); };
window.addEventListener("online", () => poll());
function safe(fn, ...a) { try { fn(...a); } catch (e) { console.error(e); } }  // 카드 하나의 오류가 전체 갱신을 막지 않게
async function poll(once = false) {
  if (polling) {
    if (!once && sysActive) { clearTimeout(pollTimer); pollTimer = setTimeout(poll, 300); }
    return;
  }
  polling = true;
  if (!once) clearTimeout(pollTimer);
  let r;
  const q = new URLSearchParams({ proc_sort: procSort, proc_group: procGroup ? "true" : "false", proc_limit: String(procLimit) });
  try { r = await api("/api/state?" + q); } finally { polling = false; }
  if (r.ok) {
    const d = r.data, h = d.history || {};
    failCount = 0; last = d; lastOkAt = Date.now(); setConn(true);
    pollMs = Math.max(1000, Math.min(5000, d.poll_interval_ms || 1500));
    $("mockBadge").hidden = !d.mock; $("lanBadge").hidden = !d.lan_mode;
    $("lanBadge").textContent = d.lan_mode && d.token_required === false ? "LAN · 이 PC" : "LAN";
    $("lanBadge").title = d.token_required === false ? "이 PC에서 연 화면이라 토큰 없이 제어할 수 있습니다" : "API 토큰 설정";
    $("pairBtn").hidden = !(d.lan_mode && d.token_required === false);
    const tokBad = (d.token_required ?? (d.lan_mode && !token())) && d.token_ok !== true;
    $("tokenBadge").hidden = !tokBad;
    $("tokenBadge").textContent = token() ? "토큰 틀림 · 다시 입력" : "토큰 필요 · 입력";
    if (!tokBad) $("tokenFab").hidden = true;
    safe(renderCpu, d.cpu, h); safe(renderGpu, d.gpu, h); safe(renderRam, d.ram, h); safe(renderNet, d.io, d.net, h);
    safe(renderBattery, d.battery); safe(renderVolume, d.volume); safe(renderMic, d.mic); safe(renderOutputs, d.outputs);
    safe(renderMedia, d.media); safe(renderQuick, d.quick_actions);
    safe(renderAi, d.ai_usage, d.ai_providers, d.ai_widget); safe(renderWidgets, d.widgets);
    safe(renderProcs, d.processes, d.process_count, d.process_sort); safe(renderAlerts, d.alerts);
    safe(renderDisk, d.io, d.disks, d.disk);  // 드라이브별 빨간 표시가 이번 경고를 쓰도록 경고 다음에
    if (drawer?.type === "breakdown") safe(renderBdChips);
  } else { failCount++; setConn(false, r.status); }
  if (!once && sysActive) pollTimer = setTimeout(poll, document.hidden ? 5000 : (r.ok ? pollMs : Math.min(5000, 1000 * failCount)));
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && sysActive) poll(); });
paintVol(null, false); paintMic(null); paintProcTools();
requestAnimationFrame(() => computeLimit());


DD.register({ id: "system", title: "시스템", start() { sysActive = true; poll(); }, stop() { sysActive = false; clearTimeout(pollTimer); } });
