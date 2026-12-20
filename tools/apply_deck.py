"""deck.example.json(버튼 페이지 예시)을 이 PC에 맞춰 덱에 넣는다.

    .\\.venv\\Scripts\\python -m tools.apply_deck            # 무엇이 들어가고 빠지는지 보여 주기만(바꾸지 않음)
    .\\.venv\\Scripts\\python -m tools.apply_deck --apply    # 지금 덱을 백업한 뒤 예시로 바꿈

- 열기 대상의 {이름}을 예시의 apps 후보 경로(%LOCALAPPDATA% 같은 환경 변수 포함) 중 이 PC에 있는 첫 경로로 바꾼다.
  없는 프로그램을 여는 단계는 빼고, 할 일이 남지 않은 버튼은 통째로 뺀다.
- 저장은 서버의 /api/deck/save로 한다. 이 API는 PC 자신(localhost)에서만 받으므로 토큰이 필요 없다.
- 처음 --apply 할 때의 덱을 %LOCALAPPDATA%\\desk-dashboard\\deck.backup.json에 둔다(되돌리기: --restore).
  백업이 이미 있으면 덮어쓰지 않는다: 예시를 고쳐 여러 번 넣어도 맨 처음 덱으로 돌아갈 수 있게.
"""
from __future__ import annotations

import argparse
import copy
import http.client
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "deck.example.json"
PLACEHOLDER = re.compile(r"^\{([a-z0-9_]+)\}$")


def backup_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "desk-dashboard" / "deck.backup.json"


def resolve(example: dict, exists: Callable[[str], bool] = os.path.exists,
            expand: Callable[[str], str] = os.path.expandvars) -> tuple[list[dict], list[str], dict[str, str]]:
    """예시 → (이 PC용 pages, 빠진 것 설명 목록, 찾은 프로그램 {이름: 경로})."""
    found: dict[str, str] = {}
    for name, cands in (example.get("apps") or {}).items():
        for c in cands:
            p = expand(c)
            if "%" not in p and exists(p):
                found[name] = p
                break
    pages, skipped = [], []
    for page in example.get("pages") or []:
        buttons = []
        for b in page.get("buttons") or []:
            steps, missing = [], []
            for s in b.get("steps") or []:
                m = PLACEHOLDER.match(s.get("target", "")) if s.get("type") == "open" else None
                if m:
                    if m.group(1) not in found:
                        missing.append(m.group(1))
                        continue
                    s = {**s, "target": found[m.group(1)]}
                if s.get("type") == "wait" and (not steps or steps[-1].get("type") == "wait"):
                    continue   # 앞 단계가 빠져 맨 앞이나 기다리기 뒤에 온 기다리기
                steps.append(copy.deepcopy(s))
            while steps and steps[-1].get("type") == "wait":   # 뒤 단계가 빠져 남은 기다리기
                steps.pop()
            if not any(s.get("type") != "wait" for s in steps):
                skipped.append(f"'{page.get('name')}' 쪽 '{b.get('label')}' 버튼: 프로그램 없음({', '.join(missing)})")
                continue
            if missing:
                skipped.append(f"'{page.get('name')}' 쪽 '{b.get('label')}' 버튼에서 {', '.join(missing)} 여는 단계만 뺌")
            buttons.append({k: v for k, v in b.items() if k != "steps"} | {"steps": steps})
        pages.append({"name": page.get("name"), "buttons": buttons})
    return pages, skipped, found


def _call(base: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """(상태 코드, JSON). 서버에 닿지 못하면 (0, {"error": …}).

    urllib은 요청에 'Connection: close'를 붙여 서버가 먼저 연결을 닫게 한다. Windows에서는 그때 응답이 클라이언트에
    닿기 전에 연결이 끊긴 것으로 보이는 일이 있다(요청은 서버에 도착해 처리됨, NOTES 23절).
    그래서 연결을 유지하는 요청(HTTP/1.1 기본)으로 보내고 응답을 다 읽은 뒤 이쪽에서 닫는다.
    http.client는 시스템 프록시도 타지 않는다."""
    u = urlsplit(base)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    for attempt in range(3):   # 그래도 끊기면 다시(저장은 페이지 전체를 바꾸는 것이라 다시 보내도 결과가 같다)
        conn = http.client.HTTPConnection(u.hostname or "127.0.0.1", u.port or 80, timeout=15)
        try:
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            raw = r.read()
            try:
                return r.status, json.loads(raw or b"{}")
            except ValueError:
                return r.status, {}
        except (ConnectionResetError, http.client.RemoteDisconnected):
            if attempt == 2:
                break
            time.sleep(0.3)
        except OSError:
            break
        finally:
            conn.close()
    return 0, {"error": f"서버에 연결하지 못했습니다({base}). 서버가 켜져 있는지 확인하세요."}


def _save(base: str, pages: list[dict]) -> int:
    st, res = _call(base, "POST", "/api/deck/save", {"pages": pages})
    if st != 200 or not res.get("ok"):
        print(f"저장 실패({st or '연결 안 됨'}):", res.get("error") or "; ".join(res.get("errors") or []) or res)
        return 1
    print("저장했습니다. 태블릿에서 새로고침하면 보입니다." if res.get("saved") else
          "덱은 바뀌었지만 config.json에 쓰지 못했습니다(서버 로그 확인).")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="실제로 덱을 바꾼다(기본은 미리 보기)")
    ap.add_argument("--restore", action="store_true", help="--apply 전에 백업한 덱으로 되돌린다")
    ap.add_argument("--port", type=int, default=int(os.environ.get("DASHBOARD_PORT") or 8000))
    args = ap.parse_args(argv)
    base = f"http://127.0.0.1:{args.port}"

    if args.restore:
        bp = backup_path()
        if not bp.exists():
            print("백업이 없습니다:", bp)
            return 1
        return _save(base, json.loads(bp.read_text(encoding="utf-8")))

    example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    pages, skipped, found = resolve(example)
    print("찾은 프로그램:", ", ".join(sorted(found)) or "없음")
    for p in pages:
        print(f"- {p['name']}: " + ", ".join(b["label"] for b in p["buttons"]))
    for s in skipped:
        print("  빠짐:", s)
    if not args.apply:
        print("\n미리 보기만 했습니다. 넣으려면 --apply 를 붙여 다시 실행하세요.")
        return 0

    st, cur = _call(base, "GET", "/api/deck")
    if st != 200 or not cur.get("local"):
        print(cur.get("error") or f"서버에서 덱을 읽지 못했습니다({st}). 이 PC에서 실행했는지 확인하세요.")
        return 1
    bp = backup_path()
    if bp.exists():
        print("처음 덱 백업이 이미 있어 그대로 둡니다:", bp)
    else:
        bp.parent.mkdir(parents=True, exist_ok=True)
        keep = ("id", "slot", "label", "icon", "color", "steps")
        old = [{"name": p["name"], "buttons": [{k: b[k] for k in keep if k in b} | {"confirm": b.get("confirm_set", False)}
                                               for b in p["buttons"]]} for p in cur["pages"]]
        bp.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
        print("지금 덱 백업:", bp)
    return _save(base, pages)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
