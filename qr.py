"""외부 라이브러리 없이 QR 코드를 만든다(태블릿 연결용 짧은 URL 전용).

바이트 모드, 오류 정정 M 단계, 버전 1–10(최대 213바이트). ISO/IEC 18004 절차를 그대로 따른다.
결과는 SVG 문자열(svg)이나 True/False 행렬(matrix)로 돌려준다.
"""
from __future__ import annotations

# 버전별 오류 정정 M: (블록당 EC 코드워드 수, [(블록 수, 블록당 데이터 코드워드 수), ...])
_EC_M = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]),
    5: (24, [(2, 43)]), 6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)]),
}
_ALIGN = {
    1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
    7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50],
}
_ECL_M_BITS = 0  # 형식 정보에서 M = 00

# ---- GF(256) (원시 다항식 0x11D) ----
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gmul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs_ec(data: list[int], n: int) -> list[int]:
    """리드-솔로몬 오류 정정 코드워드 n개."""
    gen = [1]
    for i in range(n):  # (x - α^0)(x - α^1)…(x - α^(n-1))
        nxt = [0] * (len(gen) + 1)
        for j, c in enumerate(gen):
            nxt[j] ^= c
            nxt[j + 1] ^= _gmul(c, _EXP[i])
        gen = nxt
    rem = [0] * n
    for d in data:
        f = d ^ rem[0]
        rem = rem[1:] + [0]
        for j in range(n):
            rem[j] ^= _gmul(gen[j + 1], f)
    return rem


def _data_capacity(v: int) -> int:
    return sum(cnt * size for cnt, size in _EC_M[v][1])


def _encode_codewords(payload: bytes, v: int) -> list[int]:
    bits: list[int] = []

    def put(val: int, n: int) -> None:
        bits.extend((val >> (n - 1 - i)) & 1 for i in range(n))

    cap_bits = _data_capacity(v) * 8
    put(0b0100, 4)                            # 바이트 모드
    put(len(payload), 8 if v <= 9 else 16)    # 글자 수
    for b in payload:
        put(b, 8)
    put(0, min(4, cap_bits - len(bits)))      # 종료 표시
    put(0, (-len(bits)) % 8)
    data = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(data) < _data_capacity(v):
        data.append(pad)
        pad ^= 0xEC ^ 0x11
    # 블록으로 나눠 EC를 붙이고 엇갈려 배치
    ec_len, groups = _EC_M[v]
    blocks, pos = [], 0
    for cnt, size in groups:
        for _ in range(cnt):
            blocks.append(data[pos:pos + size])
            pos += size
    ecs = [_rs_ec(b, ec_len) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        out.extend(b[i] for b in blocks if i < len(b))
    for i in range(ec_len):
        out.extend(e[i] for e in ecs)
    return out


def _pick_version(n: int) -> int:
    for v in range(1, 11):
        header = 4 + (8 if v <= 9 else 16)
        if header + n * 8 <= _data_capacity(v) * 8:
            return v
    raise ValueError(f"QR로 넣기에 너무 깁니다({n}바이트, 최대 213바이트)")


def _mask_fn(m: int):
    return [
        lambda x, y: (x + y) % 2 == 0,
        lambda x, y: y % 2 == 0,
        lambda x, y: x % 3 == 0,
        lambda x, y: (x + y) % 3 == 0,
        lambda x, y: (x // 3 + y // 2) % 2 == 0,
        lambda x, y: x * y % 2 + x * y % 3 == 0,
        lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
        lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
    ][m]


class _Grid:
    def __init__(self, v: int):
        self.v = v
        self.n = n = 17 + 4 * v
        self.m = [[False] * n for _ in range(n)]
        self.fn = [[False] * n for _ in range(n)]
        self._draw_function_patterns()

    def set_fn(self, x: int, y: int, dark: bool) -> None:
        self.m[y][x] = dark
        self.fn[y][x] = True

    def _draw_function_patterns(self) -> None:
        n = self.n
        for i in range(n):  # 타이밍 패턴
            self.set_fn(6, i, i % 2 == 0)
            self.set_fn(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):  # 위치 찾기 패턴 + 구분자
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < n and 0 <= y < n:
                        self.set_fn(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = _ALIGN[self.v]
        last = len(pos) - 1
        for i, ay in enumerate(pos):  # 정렬 패턴
            for j, ax in enumerate(pos):
                if (i == 0 and j == 0) or (i == 0 and j == last) or (i == last and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set_fn(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)
        self.draw_format(0)  # 자리만 잡아 둔다(마스크 정한 뒤 다시 그림)
        if self.v >= 7:
            rem = self.v
            for _ in range(12):
                rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
            bits = self.v << 12 | rem
            for i in range(18):
                bit = (bits >> i) & 1 == 1
                a, b = n - 11 + i % 3, i // 3
                self.set_fn(a, b, bit)
                self.set_fn(b, a, bit)

    def draw_format(self, mask: int) -> None:
        n = self.n
        data = _ECL_M_BITS << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412
        bit = lambda i: (bits >> i) & 1 == 1  # noqa: E731
        for i in range(6):
            self.set_fn(8, i, bit(i))
        self.set_fn(8, 7, bit(6))
        self.set_fn(8, 8, bit(7))
        self.set_fn(7, 8, bit(8))
        for i in range(9, 15):
            self.set_fn(14 - i, 8, bit(i))
        for i in range(8):
            self.set_fn(n - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set_fn(8, n - 15 + i, bit(i))
        self.set_fn(8, n - 8, True)  # 항상 어두운 모듈

    def draw_data(self, codewords: list[int]) -> None:
        n, i, total = self.n, 0, len(codewords) * 8
        right = n - 1
        while right >= 1:
            if right == 6:
                right = 5
            upward = ((right + 1) & 2) == 0
            for vert in range(n):
                y = n - 1 - vert if upward else vert
                for j in range(2):
                    x = right - j
                    if not self.fn[y][x] and i < total:
                        self.m[y][x] = (codewords[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1
            right -= 2

    def apply_mask(self, mask: int) -> None:
        f = _mask_fn(mask)
        for y in range(self.n):
            for x in range(self.n):
                if not self.fn[y][x] and f(x, y):
                    self.m[y][x] = not self.m[y][x]

    def penalty(self) -> int:
        n, m, score = self.n, self.m, 0
        lines = [row for row in m] + [[m[y][x] for y in range(n)] for x in range(n)]
        finder_a = [True, False, True, True, True, False, True, False, False, False, False]
        finder_b = finder_a[::-1]
        for line in lines:
            run, prev = 0, None
            for c in line + [None]:
                if c == prev:
                    run += 1
                else:
                    if run >= 5:
                        score += 3 + run - 5
                    run, prev = 1, c
            for i in range(n - 10):
                seg = line[i:i + 11]
                if seg == finder_a or seg == finder_b:
                    score += 40
        for y in range(n - 1):
            for x in range(n - 1):
                if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3
        dark = sum(sum(row) for row in m)
        score += abs(dark * 20 - n * n * 10) // (n * n) * 10
        return score


def matrix(text: str) -> list[list[bool]]:
    """text(UTF-8)를 담은 QR 모듈 행렬. True = 어두운 칸. 바깥 여백은 포함하지 않는다."""
    payload = text.encode("utf-8")
    v = _pick_version(len(payload))
    codewords = _encode_codewords(payload, v)
    best, best_score = None, None
    for mask in range(8):
        g = _Grid(v)
        g.draw_data(codewords)
        g.apply_mask(mask)
        g.draw_format(mask)
        s = g.penalty()
        if best_score is None or s < best_score:
            best, best_score = g, s
    return best.m


def svg(text: str, quiet: int = 4) -> str:
    """흰 바탕 검은 모듈 SVG. viewBox 단위 1 = 모듈 1칸이라 CSS로 크기만 정하면 된다."""
    m = matrix(text)
    size = len(m) + quiet * 2
    path = "".join(f"M{x + quiet} {y + quiet}h1v1h-1z"
                   for y, row in enumerate(m) for x, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
            f'shape-rendering="crispEdges"><rect width="{size}" height="{size}" fill="#fff"/>'
            f'<path d="{path}" fill="#000"/></svg>')
