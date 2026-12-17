# desk-dashboard

Windows PC의 상태를 안드로이드 태블릿(레노버 P11, 가로 모드)에 띄우는 다크모드 터치 대시보드입니다.
PC에서 FastAPI 서버가 돌고, 태블릿 브라우저는 USB(`adb reverse`)로 `http://localhost:8000`에 접속합니다.

| 카드 | 내용 |
|---|---|
| 시계 | 실시간 시계·날짜, 연결 상태, 배터리, 전체화면 버튼 |
| 볼륨 | 시스템 볼륨 슬라이더, ±5 버튼, 음소거 토글 |
| AI 한도 | 세션/주간 사용량 링 게이지와 초기화까지 남은 시간 (로컬 JSON 또는 샘플) |
| CPU / GPU / RAM | 사용률·온도 게이지. 탭하면 상세 드로어(코어별 사용률, VRAM, 전력, 스왑 등) |
| 프로세스 | CPU 상위 목록. 탭하면 상세 모달(PID, CPU%, 메모리, 경로, 상태) + 2단계 확인 후 종료 |

## 1. 설치 (PC, 최초 1회)

PowerShell에서 프로젝트 폴더로 이동한 뒤:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-windows.txt   # Windows (pycaw, comtypes, wmi 포함)
# 다른 OS/센서 없는 PC: .\.venv\Scripts\python -m pip install -r requirements.txt
```

## 2. 서버 실행

```powershell
.\.venv\Scripts\python server.py          # 실제 데이터, 127.0.0.1:8000
.\.venv\Scripts\python server.py --mock   # 가짜 데이터 (DASHBOARD_MOCK=1 과 같음)
.\start.ps1                               # adb reverse 설정 + 서버 실행 한 번에
```

PC 브라우저에서 `http://127.0.0.1:8000` 으로 먼저 확인할 수 있습니다.

## 3. 태블릿 접속 (USB, 권장)

1. **태블릿 개발자 옵션 켜기**: 설정 → 태블릿 정보 → *빌드 번호* 7회 탭.
2. **USB 디버깅 켜기**: 설정 → 시스템 → 개발자 옵션 → *USB 디버깅* ON.
3. **PC에 adb 설치**: [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools)를 받아 압축을 풀고, 그 폴더를 PATH에 추가 (또는 `winget install Google.PlatformTools`).
4. USB로 연결 후 태블릿에 뜨는 *USB 디버깅 허용* 팝업에서 허용.
5. PC에서:
   ```powershell
   adb devices                        # 기기가 device 로 보이면 OK
   adb reverse tcp:8000 tcp:8000      # 태블릿의 localhost:8000 → PC의 8000
   ```
6. 태블릿 Chrome에서 **`http://localhost:8000`** 접속.
7. 전체화면: 시계 카드 오른쪽 위 ⛶ 버튼, 또는 Chrome 메뉴 → *홈 화면에 추가* 후 홈 아이콘으로 실행.
   화면 꺼짐 방지(Wake Lock)는 `localhost` 접속 시 자동으로 켜집니다.

> `adb reverse`는 USB를 뽑거나 태블릿/adb가 재시작되면 풀립니다. 다시 연결하면 5번을 다시 실행하세요(`start.ps1`이 자동으로 해 줍니다).

## 4. LAN 모드 (Wi-Fi, 선택)

USB 없이 같은 네트워크에서 쓰려면 `config.json`에서:

```json
"lan_mode": true,
"api_token": "충분히-긴-임의-문자열"
```

- 서버가 `0.0.0.0`에 바인딩되고, **모든 POST 요청에 `X-API-Token` 헤더가 필요**합니다.
- 태블릿에서 `http://<PC의 IP>:8000/?token=<토큰>` 으로 한 번 접속하면 토큰이 브라우저에 저장됩니다(이후 주소에서 자동 제거).
- `api_token`이 비어 있으면 서버가 임시 토큰을 만들어 로그에 출력합니다(재시작하면 바뀜).
- Windows 방화벽이 8000 포트 인바운드 허용을 물어볼 수 있습니다. 조회(GET)는 토큰 없이 가능하므로 신뢰할 수 있는 네트워크에서만 쓰세요. HTTP라 Wake Lock은 동작하지 않을 수 있습니다.

환경변수로도 덮어쓸 수 있습니다: `DASHBOARD_MOCK`, `DASHBOARD_LAN_MODE`, `DASHBOARD_API_TOKEN`, `DASHBOARD_PORT`, `DASHBOARD_CONFIG`.

## 5. CPU 온도 표시 (LibreHardwareMonitor)

Windows는 CPU 온도를 표준 API로 주지 않으므로 다음 순서로 찾고, 없으면 `N/A`로 표시합니다.

1. **LibreHardwareMonitor** WMI (`root\LibreHardwareMonitor`)
2. OpenHardwareMonitor WMI (`root\OpenHardwareMonitor`)
3. 없음 → `null`

**LibreHardwareMonitor는 반드시 관리자 권한으로 실행 중이어야 센서 값이 WMI에 게시됩니다.**
[LibreHardwareMonitor 릴리스](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases)를 받아
`LibreHardwareMonitor.exe` → 우클릭 → *관리자 권한으로 실행*. 트레이로 최소화해 두면 되고,
*Options → Run On Windows Startup*을 켜면 부팅 때마다 자동 실행됩니다.
서버는 30초마다 다시 탐색하므로 서버를 재시작할 필요는 없습니다.

GPU는 `nvidia-smi`(NVIDIA)와 Windows GPU 성능 카운터(AMD/Intel 내장 GPU 사용률)로 읽습니다.
내장 GPU 온도는 LibreHardwareMonitor가 실행 중일 때만 표시됩니다.

## 6. AI 사용량 연결

기본은 프로젝트 폴더의 `ai_usage.json`을 읽고, 없으면 **샘플 데이터**(카드에 *샘플 데이터* 배지)를 보여 줍니다.
`ai_usage.example.json`을 복사해 `ai_usage.json`으로 만들고, 다른 스크립트가 이 파일을 주기적으로 갱신하면 됩니다.

```json
{
  "provider": "Claude", "plan": "Max", "updated_at": "2026-12-17T21:00:00+09:00",
  "session": { "used": 37, "limit": 100, "resets_at": "2026-12-17T23:00:00+09:00" },
  "weekly":  { "percent": 58, "resets_at": "2026-12-22T09:00:00+09:00" }
}
```

- 각 미터는 `used`+`limit` 또는 `percent` 중 하나만 있어도 됩니다.
- `updated_at`이 `stale_after_minutes`(기본 120분)보다 오래되면 *오래된 데이터* 배지가 붙습니다.
- API 등 다른 소스를 직접 붙이려면 `collectors/ai_usage.py`의 `UsageAdapter`를 상속해 `fetch()`를 구현하고
  `register_adapter("이름", 클래스)` 후 `config.json`의 `ai_usage.adapter`를 그 이름으로 바꾸면 됩니다.

## 7. 프로세스 종료 안전장치

- UI: *프로세스 종료…* → *종료 확인* 2단계.
- 서버: `confirm: true` + 현재 이름과 일치하는 `name`이 있어야 하고(PID 재사용 방지),
  다음은 항상 거부합니다: `System`, `Idle`, `csrss.exe`, `wininit.exe`, `winlogon.exe`, `services.exe`,
  `lsass.exe`, `smss.exe`, `svchost.exe`, `dwm.exe`, `explorer.exe`, PID 0/4, 대시보드 서버 자신(및 venv 런처).
  `config.json`에서 차단 목록을 줄여도 이 필수 항목은 빠지지 않습니다.

## 8. API

| 메서드 | 경로 | 본문 | 설명 |
|---|---|---|---|
| GET | `/api/state` | – | 전체 상태(센서 없으면 해당 값 `null`, 오류는 `errors`에) |
| POST | `/api/volume` | `{"level": 0-100}` | 볼륨 설정 |
| POST | `/api/mute` | `{"muted": true/false}` 또는 생략(토글) | 음소거 |
| GET | `/api/process/{pid}` | – | 프로세스 상세 + `killable`, `block_reason` |
| POST | `/api/process/kill` | `{"pid": 1234, "name": "notepad.exe", "confirm": true}` | 종료 |
| GET | `/api/health` | – | 헬스 체크 |

오류 응답: 400(확인 누락) / 401(LAN 토큰) / 403(차단·권한) / 404(없음) / 409(이름 불일치) / 422(값 범위) / 503(볼륨 장치 없음). 500으로 죽지 않습니다.

## 9. 테스트

```powershell
.\.venv\Scripts\python -m pytest -q                       # mock 모드, 어느 PC에서나
$env:DASHBOARD_REAL_TESTS="1"; .\.venv\Scripts\python -m pytest -q tests/test_real_hardware.py
```

실기 테스트는 볼륨을 바꿨다가 원래 값으로 되돌리고, **테스트가 직접 띄운 notepad.exe만** 종료합니다.

## 10. 설정 (`config.json`)

| 키 | 기본값 | 설명 |
|---|---|---|
| `host` / `port` | `127.0.0.1` / `8000` | 바인딩 |
| `lan_mode`, `lan_host`, `api_token` | `false`, `0.0.0.0`, `""` | LAN 모드 |
| `poll_interval_ms` | `1500` | 태블릿 폴링 주기(1000–5000) |
| `sampler.fast_interval_s` / `slow_interval_s` | `1.0` / `3.0` | CPU·RAM·프로세스 / GPU·온도 수집 주기 |
| `gpu.nvidia_smi`, `gpu.windows_counters` | `true` | GPU 소스 켜기/끄기 |
| `audio.nircmd_path` | `""` | pycaw 실패 시 쓸 nircmd 경로(없으면 PATH 검색) |
| `process.top_n`, `process.kill_blocklist` | `8`, … | 목록 개수, 추가 차단 항목 |
| `ai_usage.*` | `file`, `ai_usage.json` | AI 사용량 어댑터 |
