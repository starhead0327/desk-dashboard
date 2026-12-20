/* 카카오톡 칸: 누른 화면 좌표 → 그림 안 (u, v)(0–1). 브라우저(kakao.js)와 node 시험(tests/test_kakao_geom.py)이 같이 쓴다.
   r: 그림(img)의 getBoundingClientRect(확대·좌우 이동이 반영된 크기·위치), natW·natH: 그림 원래 크기,
   fit: 창 전체 보기(object-fit: contain)면 실제로 그려진 부분 기준. 그림 밖(전체 보기의 빈 여백 포함)이면 null. */
(function (root) {
  function uvIn(r, natW, natH, fit, x, y) {
    if (!r || !natW || !natH || !(r.width > 0) || !(r.height > 0)) return null;
    let b = r;
    if (fit) {
      const k = Math.min(r.width / natW, r.height / natH), w = natW * k, h = natH * k;
      b = { left: r.left + (r.width - w) / 2, top: r.top + (r.height - h) / 2, width: w, height: h };
    }
    const u = (x - b.left) / b.width, v = (y - b.top) / b.height;
    return u >= 0 && u <= 1 && v >= 0 && v <= 1 ? { u, v } : null;
  }
  const api = { uvIn };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.KakaoGeom = api;
})(typeof window !== "undefined" ? window : globalThis);
