# NOTES — desk-dashboard 구축 기록

작성일: 2026-12-17 · 검증 기기: AMD Ryzen 7 260(= 8845HS, Radeon 780M) + NVIDIA RTX 5060 Laptop, Windows 11, Python 3.14.4

## 1. 생성된 파일

| 파일 | 역할 |
|---|---|
| `server.py` | FastAPI 서버, 설정 로드(config.json + 환경변수), LAN 토큰 미들웨어, API 라우트, 정적 파일 |
| `config.example.json` | 커밋되는 기본 설정(LAN 모드 기본, 토큰 비어 있음). 처음 실행 시 `config.json`으로 복사됨 |
| `config.json` | 로컬 설정. 자동 생성된 API 토큰이 저장되므로 **git 제외** |
| `lan.py` | LAN 모드 보조: 설정 파일 준비, 토큰 생성·저장, LAN IP 탐지, 방화벽/네트워크 프로필 읽기 전용 점검, 시작 안내문 |
| `collectors/system_stats.py` | CPU/RAM/배터리, 온도(LHM→OHM→null), GPU(nvidia-smi + DXGI×성능 카운터), 프로세스 샘플러, mock 데이터, 백그라운드 샘플러 |
| `collectors/ai_usage.py` | AI 사용량 어댑터 구조(`file`, `sample`, `register_adapter`)와 정규화 |
| `controllers/windows_audio.py` | 볼륨/음소거: pycaw → nircmd → 오류 반환, 전용 COM 워커 스레드 |
| `controllers/process_control.py` | 프로세스 상세, 차단 리스트·보호 PID, 확인 절차가 있는 종료 |
| `static/index.html` | 태블릿용 다크모드 터치 UI의 마크업(18절에서 CSS·JS를 아래 파일로 나눔, 외부 의존성 없음) |
| `static/core.css`, `static/core.js` | 모든 페이지 공통: 색·글자 변수, 카드·배지·시트, `$`·`el`·`api()`·`toast`·`openSheet`, 토큰 입력, 태블릿 연결 QR, 페이지 등록(`DD`) |
| `static/pages/system.css`, `static/pages/system.js` | 1번(시스템) 페이지: 상단 띠, 오디오·미디어·빠른 실행·AI, 리소스 카드, 프로세스, 리소스 상세, `/api/state` 폴링 |
| `static/pages/work.css`, `static/pages/work.js` | 작업 페이지(19절): `claude.js`(위)·`reentry.js`(아래) 조각(`DD.parts`)을 한 화면에 묶음 |
| `controllers/deck.py`, `static/pages/deck.css`, `static/pages/deck.js` | 버튼 페이지(20절): 단계 검증·SendInput 실행 / 5×3 버튼·PC 전용 편집 창 |
| `tests/conftest.py`, `test_api.py`, `test_ai_usage.py`, `test_collectors.py`, `test_lan.py` | mock 모드 테스트 47건 |
| `tests/test_real_hardware.py` | 실기 테스트 2건(`DASHBOARD_REAL_TESTS=1`일 때만) |
| `requirements.txt` / `requirements-windows.txt` | 공통 / Windows 전용 의존성 |
| `ai_usage.example.json` | AI 사용량 JSON 형식 예시 (`ai_usage.json`으로 복사해 사용, git 제외) |
| `start.ps1` | 서버 실행(기본 LAN). `-Usb`면 adb reverse + 로컬 전용 |
| `pytest.ini` | 테스트 수집 범위를 `tests/`로 제한 |
| `README.md`, `NOTES.md` | 사용 설명서 / 이 기록 |

`sandbox/`(실험 스크립트·로그), `.venv/`는 git에서 제외됩니다.

## 2. 구현 기능

- `GET /api/state`, `POST /api/volume`, `POST /api/mute`(생략 시 토글), `GET /api/process/{pid}`, `POST /api/process/kill`, `GET /api/health`
- `DASHBOARD_MOCK=1`(또는 `--mock`) → 모든 수집기·제어기가 가짜 데이터로 동작
- 수집은 백그라운드 스레드가 하고 API는 스냅샷만 읽음 → `/api/state` 응답 약 30ms
- 각 수집기는 독립적으로 실패하며, 실패 시 해당 값만 `null`이고 원인은 `errors`에 담김
- UI: 실시간 시계, 볼륨 슬라이더(드래그 중 서버 값으로 되돌아가지 않도록 잠금)·±5·음소거, AI 링 게이지와 초기화 남은 시간,
  CPU/GPU/RAM 게이지 + 상세 드로어(실시간 갱신), 프로세스 목록 + 상세 모달 + 2단계 종료 확인, 연결 상태 표시와 자동 재연결,
  Wake Lock(화면 꺼짐 방지), 전체화면 버튼, LAN 토큰 입력, 세로 모드 대응
- 보안: 기본 127.0.0.1 바인딩, LAN 모드에서 모든 POST에 `X-API-Token` 요구(상수 시간 비교), 토큰이 비면 임시 토큰 생성
- 종료 안전장치: `confirm=true` + 이름 일치(PID 재사용 방지) + 차단 리스트(설정에서 빼도 필수 항목 유지) + PID 0/4 + 서버 자신 + venv 런처(부모 python)

## 3. 이 노트북에서 실제로 확인된 항목

| 항목 | 결과 | 비고 |
|---|---|---|
| CPU 사용률·코어별·클럭·모델명 | ✅ | `AMD Ryzen 7 260 w/ Radeon 780M Graphics`, 8C/16T |
| RAM / 스왑 | ✅ | 31.3 GB 중 약 52% |
| 배터리 | ✅ | 92%, 충전 중 |
| NVIDIA GPU | ✅ | nvidia-smi: 사용률, **온도(48℃)**, VRAM, 전력, 클럭. 팬은 노트북이라 `[N/A]` → null |
| AMD 780M 내장 GPU 사용률 | ✅ | DXGI로 LUID→어댑터 이름 매핑 후 `GPU Engine` 성능 카운터 합산 |
| 볼륨 읽기/설정/음소거/토글 | ✅ | pycaw. API·UI 버튼 양쪽 검증 후 **원래 51%·음소거 해제로 복원** |
| 프로세스 목록 | ✅ | 약 390개, NtQuerySystemInformation 1회 호출로 8ms |
| 프로세스 종료 | ✅ | **직접 띄운 Notepad.exe만** 종료(스크립트, pytest, 브라우저 UI 2단계 확인 각각 1회). 확인 누락(400)·이름 불일치(409)·보호 PID(System, 버튼 비활성) 거부 확인 |
| 실제 모드 서버 기동 | ✅ | `python server.py` → `/` 200, `/api/state` 200 |
| UI 렌더링 | ✅ | PC Chrome에서 확인. P11 실제 뷰포트에 가까운 1067×640에서 한 화면에 모든 카드 표시 |
| 테스트 | ✅ | mock 47 passed, 실기 2 passed |

## 4. 폴백(null)으로 남은 항목

| 항목 | 상태 | 원인 / 해결 방법 |
|---|---|---|
| CPU 온도 | ✅ 해결(6-1절) | 6-1절 참고: LHM은 실행 중이나 WMI 게시 안 됨 → 웹 서버 폴백 추가, LHM에서 Remote Web Server를 켜면 표시됨. (최초 기록:) LibreHardwareMonitor·OpenHardwareMonitor 둘 다 실행 중이 아님. LHM을 **관리자 권한으로 실행**하면 30초 안에 자동으로 잡힘. LHM 연동 코드는 센서 선택 로직만 단위 테스트했고 실제 LHM으로는 검증하지 못함 |
| AMD 780M 온도 | `null` | 표준 API 없음. LHM 실행 시 `/gpu-amd` 센서로 채워지도록 구현됨(미검증) |
| AMD 780M VRAM 사용량·전력·클럭 | `null` | 성능 카운터로는 사용률만 신뢰성 있게 얻을 수 있어 사용률만 표시. 전용 메모리 크기(419 MB)만 표시 |
| NVIDIA 팬 | `null` | 노트북 GPU라 nvidia-smi가 `[N/A]` 반환 |
| AI 사용량 실데이터 | 샘플 | `ai_usage.json`이 없어 샘플(배지 표시). 실데이터 소스는 사용자가 연결해야 함(README 6절) |
| nircmd 폴백 | 미검증 | 이 PC에 nircmd 없음. pycaw가 동작하므로 쓰이지 않음. 명령 구성만 단위 테스트 |
| 태블릿 실기 접속 | 미검증 | 이 PC에 adb가 없고 태블릿이 연결되어 있지 않음. 접속 절차는 README 3절 |

## 5. 설계 판단과 막혔던 점

- **psutil 프로세스 순회가 2.4초**: 권한 없는 프로세스마다 psutil이 전체 목록을 다시 조회해 O(n²)이 됨.
  Windows에서는 `NtQuerySystemInformation(SystemProcessInformation)` 한 번으로 전체 CPU 시간·개인 작업 집합을 읽도록 바꿈(8ms).
  실패 시 psutil 경로로 자동 전환. 목록의 메모리는 작업 관리자 '메모리' 열과 같은 *개인 작업 집합*이고, 상세 모달에는 *작업 집합*도 함께 표시.
- **내장 GPU 식별**: 성능 카운터 인스턴스에는 LUID만 있어 어느 것이 AMD인지 알 수 없음 → ctypes로 DXGI(`CreateDXGIFactory1`/`EnumAdapters1`)를 호출해 LUID↔이름·벤더를 매핑.
  Microsoft Basic Render Driver는 제외. nvidia-smi가 성공하면 NVIDIA는 nvidia-smi 값을 쓰고, 실패하면 카운터 사용률로 대체.
  카운터는 `AddEnglishCounter`로 추가해 한국어 등 지역화된 Windows에서도 동작하게 함.
- **COM 스레드**: pycaw·WMI는 스레드마다 COM 초기화가 필요. 볼륨은 전용 단일 워커 스레드, WMI는 샘플러 스레드에서 `CoInitialize`.
  기본 출력 장치가 바뀌어도 따라가도록 매 호출 장치를 다시 얻음.
- **nvidia-smi와 배터리**: Optimus 노트북에서 nvidia-smi를 자주 호출하면 외장 GPU가 절전 상태로 못 들어가 배터리가 더 닳을 수 있음.
  그래서 GPU는 3초 주기(`sampler.slow_interval_s`)로 조회하며, 배터리 사용 시 `gpu.nvidia_smi: false`로 끌 수 있음.
- **Win11 메모장**: `notepad.exe`를 실행하면 런처가 Store 앱 프로세스(`Notepad.exe`)를 새로 띄우고 종료함.
  실기 테스트는 실행 전 notepad PID 목록을 저장하고, 실행 후 새로 생긴(생성 시각이 실행 이후인) 프로세스만 종료하며, 식별 실패 시 아무것도 종료하지 않고 skip.
- **볼륨 복원 정밀도**: 스크립트 수동 테스트에서는 정수 %로 복원해 내부 값이 0.5100005 → 0.5100이 됨(표시값 51% 동일).
  pytest 실기 테스트는 원래 스칼라 값을 저장해 정확히 복원.
- **pytest가 sandbox 스크립트를 수집한 일**: 첫 전체 테스트 실행 때 `sandbox/kill_notepad_test.py`가 `*_test.py` 패턴에 걸려
  모듈 수준 코드가 한 번 실행됨(자기가 띄운 notepad만 종료하는 코드라 다른 프로그램에는 영향 없음). `pytest.ini`로 수집 범위를 `tests/`로 제한해 재발 방지.
- **Windows asyncio 로그 소음**: 클라이언트가 먼저 연결을 끊으면 Proactor 루프가 `WinError 10022`를 ERROR로 찍음. 기능 영향이 없어 로깅 필터로 숨김.
- **500 금지**: 상태 응답은 섹션별 try/except, 그 외 예상 못 한 예외는 503 JSON으로 응답. 볼륨 장치가 없으면 503 + 오류 메시지.
- LAN 모드에서도 GET(상태 조회)은 토큰 없이 허용(요구사항: POST만). 프로세스 이름·경로가 노출되므로 신뢰하는 네트워크에서만 사용.
  비밀값이 들어 있을 수 있는 명령줄(cmdline)은 응답에서 제외.

### 별도 코드 검토에서 나온 문제와 수정
치명적 결함(차단 프로세스 종료, 토큰 우회, XSS, ctypes 크래시)은 없었고, 아래 문제를 고침.
- 요청 스레드가 `sample_once()`를 직접 호출해 샘플러 스레드와 동시에 수집할 수 있었음(COM 미초기화로 온도가 30초간 N/A, dict 동시 수정 예외로 샘플러 스레드가 멈출 수 있음)
  → 수집은 샘플러 스레드만 하고, 요청 쪽은 첫 스냅샷을 기다리거나 `request_refresh()`로 깨우기만 함. 샘플 루프는 예외가 나도 계속 돎. 수집 자체도 락으로 직렬화.
- 오디오 COM 호출이 멈추면 요청마다 10초씩 줄줄이 대기 → 대기 3초, 밀린 작업이 있으면 즉시 오류 반환.
- 화면을 껐다 켤 때 폴링 타이머 체인이 겹칠 수 있었음 → 진행 중 플래그로 체인을 항상 1개로 유지.
- 3초 안에 안 죽은 프로세스도 UI가 '종료됨'으로 표시 → `terminated:false`면 경고 토스트.
- 그 밖에: 음수·초대형 PID는 422/404, `pointercancel` 처리, AI JSON을 쓰는 중에 읽으면 직전 값 유지, 보호 PID를 `py.exe` 등 상위 런처 체인까지 확장.
- 남은 한계: 이름 확인과 종료 사이에 PID가 재사용되는 경쟁은 이론상 마이크로초 단위로 남음(psutil 한계).

## 6. LAN(Wi-Fi) 모드 기본화 (2026-12-17 추가)

- `lan_mode: true`가 기본. 0.0.0.0에 바인딩하고, `api_token`이 비어 있으면 처음 실행 때 생성해 `config.json`에 저장(원자적 쓰기, 다른 키 보존).
  두 번째 실행부터는 저장된 토큰을 재사용. 저장에 실패하면 이번 실행만 임시 토큰으로 동작.
- **설계 판단**: 요청은 "토큰을 config.json에 저장"이었지만, 기존 `config.json`은 git에 커밋되는 파일이라 그대로 두면 비밀값이 커밋됨(사용자 지침 위반).
  그래서 기본값은 `config.example.json`으로 커밋하고, `config.json`은 git 추적에서 빼서 토큰을 저장하는 로컬 파일로 바꿈.
- 시작 시 콘솔에 노트북 LAN IP 목록(가상 어댑터 표시), 태블릿 첫 접속 주소(`?token=`)와 이후 주소를 출력.
  Windows에서는 네트워크 프로필(공용이면 경고)과 해당 포트의 인바운드 허용 규칙 유무를 **읽기만** 해서 경고. 방화벽은 바꾸지 않음.
- UI: `?token=` → localStorage 저장 후 주소에서 제거, 이후 POST에 `X-API-Token` 헤더. 토큰이 없으면 *토큰 없음 · 입력* 배지.
  연속 2회 실패 시 빨간 배너(마지막 갱신 시각, 재시도 횟수, *지금 재시도*)와 카드 흐림 처리, 1–5초 간격 자동 재연결, `online` 이벤트 시 즉시 재시도, 복구 시 알림.
- `--local`(또는 `start.ps1 -Usb`)로 기존 127.0.0.1 + adb reverse 방식 사용 가능.

확인된 항목:
- 토큰 자동 생성·`config.json` 저장(32자), 재실행 시 재사용, 토큰이 git 스테이징 대상에 없음.
- 토큰 없음/틀림 POST → 401, 올바른 토큰 → 200. GET은 200.
- 브라우저: `?token=` 접속 후 주소 정리, 저장된 토큰으로 UI 음소거 토글 성공(원래 상태로 복원).
- 서버를 내리면 6초 안에 끊김 배너, 다시 올리면 자동 재연결과 *다시 연결되었습니다* 알림.
- 콘솔 안내: 이 노트북의 기본 네트워크는 **`이더넷 2`(192.168.35.48)이고 프로필이 공용(Public)**이라 경고가 정상 출력됨. 8000 포트 허용 규칙도 아직 없음.

확인하지 못한 항목:
- 실제 0.0.0.0 바인딩과 태블릿 Wi-Fi 접속. 0.0.0.0으로 처음 띄우면 Windows 방화벽 허용 창이 떠서 사용자 판단이 필요하므로,
  테스트는 `--host 127.0.0.1`로 LAN 모드 로직(토큰, 안내문, 인증)만 검증함.
- Wi-Fi 접속은 HTTP라 Wake Lock이 동작하지 않음 → README 3-3에 태블릿 설정으로 대체하는 방법을 적음.

## 6-1. CPU 온도: LHM 웹 서버 폴백 추가 (2026-12-18)

- 현상: 이 노트북에서 LibreHardwareMonitor가 관리자 권한으로 실행 중인데도 `root\LibreHardwareMonitor` WMI 네임스페이스가 없어 CPU 온도가 N/A.
  공식 릴리스 노트(v0.9.4–0.9.6)에는 WMI 관련 언급이 없어 정확한 원인은 확인하지 못함.
- 조치: 온도 소스에 LHM 내장 웹 서버(`/data.json`)를 3순위로 추가. WMI에 의존하지 않고 HTTP로 읽음(표준 라이브러리 urllib, 타임아웃 1.5초).
  최신 형식(SensorId·Type)과 구형식(상위 노드 아이콘으로 CPU/GPU 판별)을 모두 파싱하고, `°C` 앞 숫자의 쉼표 소수점도 처리.
- 확인: 파서·폴백 단위 테스트 통과(49건). 사용자가 LHM Remote Web Server를 켠 뒤 실측 확인(2026-12-18):
  `/api/state`의 CPU 온도 48.4℃(소스 `LibreHardwareMonitor (웹 서버)`), RTX 5060 47.0℃(nvidia-smi), 780M 45.0℃, `errors` 비어 있음.
- 한계: 780M은 LHM이 `GPU Core` 온도를 주지 않아 `GPU VR SoC`(전원부 온도)를 표시함. 내장 GPU는 CPU와 같은 칩이라 실제 칩 온도는 CPU 온도에 더 가까움.

## 7. 실행 방법

```powershell
# 설치(최초 1회)
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-windows.txt

# 서버 실행
.\start.ps1                               # LAN 모드(기본). 콘솔에 태블릿 접속 주소 출력
.\.venv\Scripts\python server.py --mock   # 가짜 데이터
.\start.ps1 -Usb                          # USB: adb reverse + 127.0.0.1 전용

# 테스트
.\.venv\Scripts\python -m pytest -q
$env:DASHBOARD_REAL_TESTS="1"; .\.venv\Scripts\python -m pytest -q tests/test_real_hardware.py
```

## 8. 태블릿 접속 (레노버 P11)

Wi-Fi(기본): 같은 Wi-Fi 연결 → 서버 콘솔의 `http://<노트북IP>:8000/?token=…`로 한 번 접속 → 이후 `http://<노트북IP>:8000/`.
방화벽 명령(개인 프로필, TCP 8000)과 공유기 DHCP 예약은 README 3-1, 3-2 참고.

USB(선택):

1. 태블릿: 설정 → 태블릿 정보 → 빌드 번호 7회 탭 → 개발자 옵션 → **USB 디버깅 ON**
2. PC: Android Platform-Tools 설치(`winget install Google.PlatformTools` 또는 수동 설치 후 PATH 추가)
3. USB 연결 → 태블릿의 *USB 디버깅 허용* 승인 → `adb devices`로 확인
4. `adb reverse tcp:8000 tcp:8000`
5. 태블릿 Chrome에서 **`http://localhost:8000`** → ⛶ 버튼으로 전체화면(또는 *홈 화면에 추가*)
6. USB를 다시 꽂으면 4번을 다시 실행(`start.ps1`이 자동 처리)

## 9. v2 확장 (2026-12-18)

### 9-1. 추가·수정 파일

| 파일 | 변경 |
|---|---|
| `collectors/system_stats.py` | GPU 성능 카운터를 프로세스별(사용률·VRAM)로 집계, 프로세스 I/O, 네트워크·디스크 속도, C: 공간, 60초 추세, 프로세스별 60초 기록, `/api/breakdown`용 메서드 |
| `collectors/process_rank.py` (신규) | 종합 부하 점수(이동평균 + 정규화 가중합), 원인 배지, 앱별 묶기, 정렬, 리소스별 상세 계산 |
| `collectors/alerts.py` (신규) | 경고 판정(온도·RAM·디스크·프로세스 CPU 지속) + 원인 대상 |
| `collectors/widgets.py` (신규) | 날씨(OpenWeatherMap)·일정(ICS) 어댑터, 전용 스레드, 키 없으면 null |
| `collectors/ai_usage.py` | Claude/ChatGPT/Gemini/Antigravity 공통 슬롯(로컬 JSON) |
| `controllers/windows_audio.py` | 마이크 음소거, 출력 장치 목록·전환, 워커 스레드가 갱신하는 캐시 스냅샷 |
| `controllers/media.py` (신규) | Windows 미디어 세션(winrt) + 미디어 키 폴백 |
| `controllers/power.py` (신규) | `powercfg /list` 계획 사이 전환만 |
| `controllers/quick_actions.py` (신규) | id → 내장 동작 화이트리스트 |
| `server.py` | 새 엔드포인트, `/api/state` 정렬·묶기·개수 파라미터, `.env` 로더 |
| `static/index.html` | UI 전면 개편(추세선, 상세 차트·막대 표, 정렬 탭, 제어 카드, 경고) |
| `tests/test_rank.py`, `test_controls.py`, `test_extensions.py` (신규), 기존 테스트 보강 | mock 86건, 실기 6건 |
| `requirements-windows.txt` | winrt 패키지 추가 |

### 9-2. 측정 기준과 판단

- **메모리 값**: 프로세스별은 **개인 작업 집합**(작업 관리자 '메모리' 열과 같은 값, `WorkingSetPrivateSize`)을 우선 쓰고,
  Windows 외 환경의 psutil 폴백에서는 RSS(작업 집합)를 씁니다. 응답의 `memory_source`에 어느 쪽인지 표시합니다.
  메모리 상세의 *프로세스 밖* 행 = 전체 사용량 − 프로세스 합계(커널·드라이버·캐시 등).
- **CPU 값**: 직전 1초 동안의 CPU 시간 차이 ÷ 논리 코어 수(작업 관리자와 같은 기준). 정렬과 배지는 5초 이동평균.
- **GPU 값**: 작업 관리자와 같은 `\GPU Engine(*)\Utilization Percentage` 카운터를 pid·LUID별로 모아,
  엔진 종류(3D·Copy·VideoDecode 등)별 합 중 최댓값을 씁니다. VRAM은 `\GPU Process Memory(*)\Dedicated Usage`.
  RTX 카드의 사용률도 nvidia-smi 대신 같은 카운터 값을 우선 쓰고(작업 관리자와 일치), nvidia-smi 값은 `usage_smi`로 남깁니다.
  nvidia-smi `pmon`/`--query-compute-apps`는 WDDM 노트북에서 프로세스별 값을 주지 않아(`-`, `[N/A]`) 쓰지 않습니다.
- **디스크(프로세스별)**: `ReadTransferCount + WriteTransferCount` 증가량이라 파일·네트워크·장치 I/O를 모두 포함합니다.
  작업 관리자 '디스크' 열(ETW 기반, 물리 디스크만)보다 크게 나올 수 있습니다.
- **종합 부하 점수**: 0–100. CPU% · 메모리 점유율 · GPU% · 디스크(50 MB/s = 100%)를 각각 0–1로 정규화해 가중합(기본 0.4/0.2/0.3/0.1).
- **경고**: 프로세스 CPU 과부하는 5초 이동평균이 기준(50%) 이상인 상태가 30초 이어질 때. 한 번이라도 기준 밑으로 내려가면 다시 셉니다.

### 9-3. 실측

| 항목 | 결과 |
|---|---|
| 샘플러 1회(프로세스 약 390개 + GPU 카운터 + I/O) | 약 21 ms (백그라운드 스레드) |
| `/api/state` (실제 모드, 서버 내부 측정 20회) | 중앙값 8.7 ms, p95 12.1 ms, 응답 약 7.7 KB |
| `/api/breakdown/cpu` · `ram` · `gpu` | 중앙값 8.0 · 10.4 · 8.3 ms |
| 실제 HTTP(LAN 주소, 요청마다 새 연결, 재시작한 서버) | `/api/state` 중앙값 27.6 ms(최대 32 ms), `/api/breakdown/*` 25–28 ms — 차이는 TCP 연결·HTTP 처리 비용 |
| 오디오 장치 열거 / 기본 장치 조회 | 75 ms / 16 ms → 요청 경로에서 빼고 캐시(볼륨·마이크 1초, 장치 목록 15초) |
| 프로세스별 GPU vs `Get-Counter`(같은 구간 동시 측정) | 유휴: 항목별 차이 0.4%p 이하. WebGL 부하(780M): Chrome 9.4% vs 12.3% — 1초 샘플 구간이 조금 어긋난 차이이며 같은 카운터라 평균은 일치 |
| 어댑터 사용률 vs nvidia-smi | 유휴 0.7% vs 0–1%. nvidia-smi는 자체 샘플링 주기를 써서 순간값이 다를 수 있음 |

### 9-4. 검증한 기능과 폴백

| 기능 | 실기 | 비고 |
|---|---|---|
| 프로세스별 GPU·VRAM, 어댑터 2개 분리 | ✅ | RTX 5060(LUID …1471c), 780M(…15de3) |
| 네트워크·디스크 속도, C: 공간 | ✅ | |
| 마이크 음소거 | ✅ | 토글 후 **원래 상태(켜짐)로 복원** |
| 출력 장치 전환 | ✅ | 다른 장치로 전환 → **Samsung USB C 이어폰(콘솔·멀티미디어)으로 복원** 확인 |
| 전원 계획 | ⚠️ 부분 | 이 PC에는 '균형 조정' 하나뿐이라 실제 전환은 못 함. 같은 계획 재적용 경로만 실기 확인, 전환은 mock으로 검증 |
| 미디어 | ⚠️ 부분 | winrt 세션 관리자 연결·읽기 확인. 테스트 시점에 재생 중인 미디어가 없어 제어는 실행하지 않음(멈춘 미디어를 갑자기 재생하지 않도록). 제어는 mock으로 검증 |
| 빠른 실행(잠금·모니터 끄기) | mock만 | 실기에서 실행하면 화면이 잠기거나 꺼지므로 실행하지 않음. API가 id만 받고 미등록 id는 404인 것은 테스트로 확인 |
| 날씨·일정 | mock만 | 키·주소가 없어 실제 모드에서는 카드가 숨겨짐(의도된 동작) |
| AI 서비스 슬롯 | mock만 | 실제 모드 기본은 모두 비활성 |
| UI 배치 | ✅ | CSS 1333×800, 1000×600(P11 2000×1200의 배율 1.5·2)에서 넘침 없음 확인 |

### 9-5. 사용자가 할 일

- (이미 완료) LibreHardwareMonitor 관리자 실행 + Remote Web Server → CPU 온도 표시.
- 날씨·일정을 쓰려면 `.env`에 `OPENWEATHER_API_KEY`, `DASHBOARD_CALENDAR_ICS_URL`, `config.json`에 `widgets.weather.city`를 넣고 서버를 재시작.
- 다른 AI 서비스 사용량을 보려면 `config.json` `ai_usage.providers.<이름>.enabled = true`와 `ai_usage_<이름>.json` 파일.
- 전원 계획을 여러 개 쓰려면 Windows 설정에서 직접 계획을 만들어 두면 대시보드에 나타납니다(대시보드는 만들지 않음).

### 9-6. 별도 코드 검토에서 나온 문제와 수정

| 문제 | 수정 |
|---|---|
| 60초 추세 dict를 요청 스레드가 순회하는 중 샘플러가 키를 추가하면 `RuntimeError` | 키 목록을 복사해 순회 + 회귀 테스트 |
| 전원 계획 버튼·출력 장치·경고 시트가 1.5초마다 다시 그려져 누르는 중 탭이 사라지고, 전환 중 두 번 요청 가능 | 내용이 바뀔 때만 다시 그림, 전환 중 버튼 잠금 |
| 첫 `/api/state`가 오디오 COM·winrt·powercfg를 요청 스레드에서 기다림(최대 수 초) | 서버 시작 시 백그라운드로 미리 읽고, 첫 요청은 최대 0.5–0.8초만 기다린 뒤 "읽는 중" 반환 |
| 전원·미디어: 늦게 끝난 백그라운드 조회가 방금 바꾼 상태를 덮어씀 | 세대 카운터로 오래된 결과 폐기, 미디어 명령 뒤엔 동기 조회 |
| 드라이버 재시작으로 GPU LUID가 바뀌면 사용률이 계속 0% | 카운터에 어댑터 LUID가 하나도 없으면 카운터 재생성 |
| GPU가 처음부터 없으면 안내 문구가 안 그려짐 | 초기 시그니처 수정 |
| 같은 종류 엔진 여러 개(Copy 등)를 더해 과대 표시 | 엔진(phys·eng 번호) 단위 합산 후 최댓값 |
| ICS 이스케이프 순서, 알람(VALARM) 제목이 일정 제목으로 잡힘 | 순차 파서로 교체, VALARM 블록 제외 |
| UI가 경고 기준(85℃·90%·10%)을 하드코딩 | 서버 경고 결과로만 강조 표시(config 기준과 일치) |
| 프로세스 상세: 갱신 한 번 실패하면 폴링이 멈춤 | 일시 실패는 재시도, 404면 "종료됨" 표시 |
| 오디오: 일시적 "응답 대기" 오류에도 백엔드를 버리고 실패 상태로 캐시를 덮음 | 바쁨 오류는 백엔드 유지, 실패 응답은 캐시에 쓰지 않음 |
| powercfg 조회 실패를 404(목록에 없음)로 응답 | 503 + 원인 |

수정 후: mock 86 passed, 실기 6 passed(모두 원래 상태로 복원 확인), `/api/state` 중앙값 8.8 ms.

### 9-7. 보고 후 발견한 문제: 서버 비정상 종료와 연결 리셋

**서버 비정상 종료(exit 139)**: 실기 서버가 몇 분 돌다가 "COM method call without VTable" 로그를 남기고 죽었다.
- 원인: `PycawBackend._mic()`(그리고 구버전 pycaw용 `_endpoint` 폴백)가 comtypes 포인터를 `ctypes.cast`로 바꿨다. cast된 포인터와 원래 포인터가 같은 COM 객체를 각각 Release해서, 1초마다 도는 마이크 조회가 참조 수를 깎다 객체를 해제했다.
- 수정: 두 곳 모두 `iface.QueryInterface(IAudioEndpointVolume)`로 바꿔 참조 수를 정상적으로 늘리고 줄이게 했다.
- 확인: 재시작 후 180초 + 60초 읽기 부하에서 VTable 오류 0건, 프로세스 유지.

**새 연결 리셋(WinError 10054)**: 부하 테스트에서 요청의 15–20%가 연결 리셋으로 실패했다.
- 대시보드 문제가 아니다. 같은 비율이 mock 서버, `--local`(127.0.0.1 전용), 그리고 Python 기본 `http.server`에서도 똑같이 나왔다. 이 PC의 OS·보안 소프트웨어 수준에서 새 루프백 TCP 연결 일부가 끊기는 현상이다.
- 같은 연결을 재사용(keep-alive)하면 150회 중 0회 실패.
- 대응: UI의 GET 요청은 네트워크 오류 시 150 ms 뒤 한 번 재시도한다. POST(재생/일시정지 토글 등)는 중복 실행 위험 때문에 재시도하지 않고, 실패 시 토스트만 띄운다.

### 9-8. AI 카드: 작업 표시줄 위젯 값 표시 (2026-12-18)

- `collectors/ai_widget.py`가 ai-usage-widget의 `usage.json`·`settings.json`을 읽기 전용으로 읽는다. 파일 수정 시각이 바뀔 때만 다시 파싱하며, 한 번 호출에 약 0.07 ms.
- 파일이 없으면 `available: false`(오류 아님) → 기존 링 게이지 카드. 깨진 파일(위젯이 쓰는 도중 등)은 마지막으로 읽은 값을 유지하고 "읽기 오류" 배지.
- 화면: 서비스별 이름·요금제, 한도별 사용률(버림, 위젯과 같은 70/90% 색 단계)·막대·리셋까지 남은 시간.
- 배치 실측(넘침 0, 글자 잘림 0): 2000×1200, 1333×800, 1000×600. 칸 폭 280 px 이하에서는 리셋 문구를, 높이 680 px 이하에서는 "사용 안 함" 줄과 갱신 문구를 숨긴다.
- 실제 파일로 확인: Claude(Max 5x) 5시간 2%·주간 12%, ChatGPT(Pro) 주간 2%, Antigravity(Google AI Pro) 4개 한도가 위젯 값과 일치.
- 서비스 이름 앞에 로고(`static/logos/{claude,chatgpt,antigravity}.png`, ai-usage-widget `display/assets`에서 복사). ChatGPT 로고는 검은색이라 CSS `invert(1)`로 흰색 표시. 목록에 없는 서비스나 파일이 없으면 이름만 표시. 2000×1200·1333×800·1000×600에서 넘침 0.

## 10. v3 스와이프 멀티 페이지 (2026-12-18)

### 10-1. 추가·수정 파일

| 파일 | 변경 |
|---|---|
| `static/index.html` | 1번 페이지를 `#pager` 안 `section`으로 감쌈(레이아웃·기능 변경 없음), 아래 점, `DD.register`/`DD.loop`, 1번 폴링을 보일 때만, GET에도 토큰, GET 401은 토큰 창 대신 페이지 안내 |
| `static/pages/pager.js` (신규) | scroll-snap 스와이프, ←/→, 점, 빨간 점 배지, 마지막 페이지 기억, 보이는 페이지만 start/stop |
| `static/pages/schedule.{js,css}` (신규) | 주간 표(오늘 열·현재 시각 선·종일 줄·캘린더 색·겹침 배치), 다음 일정 카운트다운, 상세 모달(읽기 전용), 이전/다음 주, 할 일(목록 선택·추가·완료·5초 되돌리기) |
| `static/pages/claude.{js,css}` (신규) | 세션 카드, 대기 세션 상단·크게·깜빡임, 오늘 통계, 상세(요약·직접 할 일 체크) |
| `static/pages/reentry.{js,css}` (신규) | 기록 상태·일시정지, 오늘 타임라인·앱 사용 목록, 재진입 카드(현재 페이지 위에 뜸) |
| `collectors/google_workspace.py` (신규) | OAuth 토큰 로드·자동 갱신, 캘린더(읽기)·Tasks(목록·추가·완료만), 캐시, mock 폴백, `--google-login` |
| `collectors/claude_sessions.py` (신규) | hook 이벤트 → 세션 상태 머신, SQLite, Stop 요약(턴마다 한 번, 백그라운드) |
| `collectors/llm.py` (신규) | Anthropic SDK 호출(키: `ANTHROPIC_API_KEY` → `secrets/anthropic_api_key.txt`), 실패 시 None |
| `collectors/activity.py` (신규) | 앞 창·자리 비움 기록(ctypes Win32), 제외 앱·시크릿 창 제목 제거, 일시정지, 보관 기간, 재진입 카드, 창 앞으로(pid·exe 확인, 실행 없음) |
| `hooks/claude_hook.py`, `hooks/install.py` (신규) | stdin → 127.0.0.1 전달(2초 이내, 항상 exit 0, 출력 없음), settings.json 조각 출력(파일 쓰지 않음) |
| `server.py` | 새 엔드포인트, 개인 정보 GET 토큰, 교차 출처 POST 차단, `data_dir`(OneDrive 밖), `--google-login` |
| `collectors/system_stats.py` | `alerts()`(배지용 경량 조회) |
| `config.example.json` | `pages`, `google`, `schedule`, `ai`, `reentry`, `data_dir` |
| `.gitignore`, `requirements.txt` | `secrets/`, `data/`, `*.db*`, `token.json`, `credentials.json` / 구글·Anthropic SDK |
| `tests/` | `test_pages`, `test_schedule_api`, `test_google_workspace`, `test_claude_api`, `test_claude_sessions`, `test_hooks`, `test_activity`, `test_reentry_api` 신규, `test_api` 보강 |

테스트: **212 passed, 6 skipped**(실기 전용 6건은 `DASHBOARD_REAL_TESTS=1`일 때만).

### 10-2. 실제로 확인한 것 / mock으로만 확인한 것

| 기능 | 확인 | 내용 |
|---|---|---|
| 스와이프·키보드·점·마지막 페이지 | ✅ 브라우저(2000×1200) | `scrollLeft` 0.6·1.3폭에서 놓으면 가까운 페이지로 스냅·활성화. 입력칸 포커스 중 ←/→ 무시 |
| 보이는 페이지만 폴링 | ✅ 브라우저 | 4번 페이지에 있는 동안 `/api/state`·`/api/tasks` 0회, 1번 복귀 400 ms 안에 `/api/state` |
| 빨간 점 | ✅ mock | 다른 페이지에서 Claude 승인 대기 → 3번 점 빨강 |
| 1번 페이지 | ✅ | 기존 레이아웃·기능 그대로(회귀 테스트 포함) |
| 활동 기록 | ✅ 실기 | 실제 앞 창이 5초마다 기록됨(오늘 세그먼트 7개 확인), 토큰 없는 GET 401 |
| OneDrive 밖 DB 이동 | ✅ 실기 | 재시작 시 `data/*.db` → `%LOCALAPPDATA%\desk-dashboard\data`로 이동, 기록 유지 |
| Claude hook | ✅ 실기 스크립트 | 실제 `hooks/claude_hook.py`로 전송: exit 0, 출력 없음, 약 0.3초, 서버 꺼짐 시에도 1.8초 안에 exit 0, 깨진 입력 exit 0 |
| `~/.claude/settings.json` | ✅ 변경 없음 | 수정 시각 그대로(12-17) |
| CSRF 차단 | ✅ 실기 | 다른 Origin POST 403 |
| 토큰 없는 태블릿 | ✅ 브라우저 | 2–4번 페이지에 "토큰이 필요합니다" 안내, 토큰 창 반복 열림 없음 |
| 구글 캘린더·Tasks | ✅ 실계정(10-7) | 처음엔 mock으로 검증, 이후 실제 계정 연결: 캘린더 10개·이번 주 일정 읽기, 할 일 추가·완료 확인 |
| Claude 완료 요약(AI) | mock만 | Anthropic 키 없음 → 마지막 답변 잘라 보여 주기 폴백으로 동작 |
| 재진입 AI 요약 | mock만 | 기본 꺼짐 + 키 없음 |
| 재진입 카드·창 앞으로 | mock + 단위 테스트 | 실제 5분 자리 비움은 이번 세션에서 재현하지 않음 |
| Google Tasks 테스트 항목 | 정리함 | 10-7 참고: 1건 만들고 바로 완료 처리 |

### 10-3. 설계 판단

- **요약은 세션이 아니라 턴(요청 1회)마다 한 번**: 한 세션에서 여러 작업을 맡기므로 Stop마다 새 요약이 필요하다. 같은 (세션, 턴)의 Stop이 다시 와도 다시 부르지 않는다(SQLite 캐시, 재시작 후에도 유지).
- **개인 정보 GET도 토큰**: LAN 모드에서 일정·할 일·창 제목·요청 문장은 같은 Wi-Fi의 누구나 읽으면 안 되므로 `/api/schedule`, `/api/tasks`, `/api/claude/sessions`, `/api/reentry`는 GET도 토큰을 요구한다. `/api/badges`는 숫자만 주고, 재진입 카드 내용은 토큰이 있을 때만 넣는다.
- **교차 출처 POST 차단**: 로컬 모드(토큰 없음)에서 PC 브라우저로 연 다른 웹페이지가 단순 POST로 대시보드를 조작하거나 가짜 Claude 세션을 넣지 못하게, Origin이 다른 POST는 403. `/api/claude/events`는 추가로 `application/json`만 받고 Origin이 있으면 거부(hook은 Origin을 붙이지 않음).
- **로컬 DB는 OneDrive 밖**: 저장소가 OneDrive 안이라 `data/`에 두면 창 제목·요청 문장이 클라우드로 동기화된다. "로컬에만 저장" 원칙에 맞게 기본 위치를 `%LOCALAPPDATA%`로 옮겼다(`data_dir`로 변경 가능). `secrets/`는 사양대로 저장소 안에 두되, README에 OneDrive 동기화 주의와 옮기는 방법을 적었다.
- **시크릿 창 판정**: 브라우저가 창 제목에 붙이는 표시(InPrivate, 시크릿 모드, Incognito, Private Browsing 등)로만 판정한다. 제목에 표시가 없는 브라우저는 걸러지지 않으므로, 그런 브라우저는 `exclude_apps`에 넣어야 한다(README에 안내).
- **새 세션은 '대기'가 아님**: SessionStart 직후는 상태가 "입력 대기"지만 빨간 점·깜빡이는 큰 카드는 승인 대기와 Notification으로 온 입력 대기에만 쓴다. 완료 뒤 idle 알림은 완료 상태를 유지한다.
- **PostToolUse는 선택**: 승인 후 '작업 중' 복귀를 바로 보려면 `--with-tool-events`. 기본은 이벤트 5종만(도구마다 hook이 도는 부담을 피함). 기본 구성에서는 승인 뒤 다음 Stop·알림까지 '승인 대기'로 남을 수 있다.
- **hook 설정 위치**: hook은 저장소의 `config.json`만 읽는다. 서버를 다른 설정 파일·포트로 띄우면 이벤트가 조용히 사라진다(README에 명시).
- **표시 시간대 밖 일정**: 08–24시 밖에 통째로 있는 일정은 격자 경계에 잘못 그리지 않고 종일 줄에 "시각 제목" 칩으로 둔다.

### 10-4. 별도 코드 검토에서 나온 문제와 수정

| 문제 | 수정 |
|---|---|
| LAN 모드에서 토큰 없는 태블릿: 2–4번 페이지 GET 401마다 토큰 창이 다시 열려 다른 상세 창을 덮음 | GET 401은 페이지 안 안내만, 토큰 창은 POST 401에서만 |
| mock 때 저장된 예시 목록 id가 남으면 구글 연결 뒤에도 가짜 할 일·가짜 추가 성공 | 연결 상태에서 mock id → 첫 구글 목록, mock id 쓰기 400, 할 일 패널 '예시' 배지 |
| `/api/claude/events`가 이벤트 루프에서 sqlite commit(OneDrive 잠금 시 최대 5초 전체 정지 가능) | 스레드풀로 |
| 창 제목·요청 문장 DB가 OneDrive로 동기화 | `%LOCALAPPDATA%`로 이동(위 10-3) |
| 로컬 모드 CSRF로 가짜 세션·요약 비용 유발 가능, 기존 POST도 같은 문제 | 교차 출처 POST 403, 이벤트는 JSON·Origin 검사 |
| 새로 연 세션이 바로 빨간 점·깜빡임 | 대기 판정 변경(위 10-3) |
| 일시정지 직후 표본 1개 기록 가능 / `DD.loop` 진행 중 재시작 시 한 주기 대기 / 표시 시간대 밖 일정 위치 / hook stdin 1 MB 초과 시 이벤트 유실 | 기록 직전 일시정지 재확인 / 끝나자마자 즉시 갱신 / 종일 줄로 / 상한 32 MB |

남은 알려진 제약: 구글 토큰 갱신이 네트워크로 오래 걸리면 그동안 구글 상태 조회가 기다린다(읽기 캐시가 있어 화면은 마지막 값을 유지). 할 일 되돌리기 직후 완료 쪽 응답이 늦게 오면 항목이 다음 갱신(30초)까지 안 보일 수 있다.

### 10-5. 사용자가 할 일 (순서대로)

1. **구글 연결**: README 11-1의 Google Cloud 설정 → `secrets/credentials.json` 저장 → `.\.venv\Scripts\python server.py --google-login`. 게시 상태가 '테스트'면 7일마다 다시 로그인.
2. **Anthropic API 키**(선택): `ANTHROPIC_API_KEY` 환경 변수(또는 `.env`) 또는 `secrets/anthropic_api_key.txt`. 없으면 요약이 잘라 보여 주기로 동작.
3. **Claude Code hooks**: `.\.venv\Scripts\python -m hooks.install --print` 출력을 `~/.claude/settings.json`의 `"hooks"`에 직접 붙여 넣고 Claude Code 재시작.
4. **재진입 AI 요약**(선택, 기본 꺼짐): `config.json` `reentry.ai_summary: true`. 켜면 자리 비우기 전 앱 이름·창 제목이 Anthropic으로 전송됨.

### 10-6. 새로 생긴 외부 전송 경로

| 대상 | 조건 | 내용 |
|---|---|---|
| Google Calendar API (`googleapis.com`) | `secrets/token.json` 있을 때 | 캘린더 목록·일정 읽기 |
| Google Tasks API | 같음 | 할 일 목록 읽기, 사용자가 누른 추가·완료 |
| Google OAuth (`oauth2.googleapis.com`) | 같음 | 토큰 갱신 |
| Anthropic API (`api.anthropic.com`) | 키가 있고 Claude Code 응답이 끝났을 때 | 마지막 답변 텍스트(최대 8000자) |
| Anthropic API | 키 + `reentry.ai_summary: true`일 때만 | 앱 이름·창 제목 |

Claude Code hook → 대시보드는 127.0.0.1 안에서만 오간다. 활동 기록·세션·요약은 로컬 DB에만 저장된다.

### 10-7. 구글 실제 계정 연결 (2026-12-18)

- Google Cloud 프로젝트 `desk-dashboard`(ID `<프로젝트 ID>`)를 만들고 Calendar API·Tasks API를 켰다.
- Google Auth Platform: 대상 외부(External), 게시 상태 **테스트**, 테스트 사용자는 본인 계정 1명.
  프로덕션 게시는 브랜딩에 소유 도메인의 홈페이지·개인정보처리방침 주소가 필요해 보류했다. 따라서 **7일마다 `python server.py --google-login` 재로그인**이 필요하다.
- OAuth 클라이언트(데스크톱 앱) `desk-dashboard`의 JSON을 `secrets/credentials.json`으로 저장(git 제외 확인), 다운로드 폴더 원본은 이동으로 남기지 않음.
- `--google-login`으로 `secrets/token.json` 생성(refresh token 있음, 권한 `calendar.readonly`·`tasks`). 실행 중이던 서버가 재시작 없이 다음 조회부터 연결됨.
- 확인: `/api/schedule` source=google, 캘린더 10개, 이번 주 일정 5건, 다음 일정 표시. `/api/tasks` source=google, 목록 1개.
- **테스트 항목 정리**: 할 일 쓰기 확인을 위해 기본 목록에 "desk-dashboard 연결 테스트(자동 완료 처리됨)" 1건을 추가하고 곧바로 완료 처리했다(삭제 기능은 없으므로 완료 목록에 남음). 미완료 목록에서 사라진 것 확인.

### 10-8. Claude Code hooks 연결 (2026-12-18, 사용자 요청)

- 사용자가 직접 요청해 `~/.claude/settings.json`에 `hooks.install --print` 조각을 병합했다(그 전까지는 사양대로 건드리지 않음).
- 백업: `~/.claude/settings.json.bak-desk-dashboard`. 변경은 추가뿐: SessionStart·UserPromptSubmit·Notification(matcher `permission_prompt|idle_prompt|elicitation_dialog`)·Stop·SessionEnd에 desk-dashboard 훅 1개씩. 기존 pixel-agents 훅 12개와 `model`·`modelSettings`·`tui`는 그대로.
- 되돌리기: 백업 파일로 덮어쓰거나, 각 이벤트 배열에서 `hooks/claude_hook.py`를 가리키는 항목만 지우면 된다.

## 11. v4: 1번 페이지(시스템) UI 개편 (2026-12-18)

기능은 유지하고 배치·표시만 바꿨다. 예외는 사용자가 요청한 두 가지: 전원 계획 기능 제거, 이 PC(localhost)에서 온 요청의 토큰 면제.

### 11-1. 변경 전후 화면 (2000×1200 기준, 실제 PC 데이터로 브라우저에서 확인)

변경 전
- 왼쪽 위에 큰 시계 카드(2칸 너비, 높이 약 1/4)가 있고, 그 안 위쪽 줄에 연결 상태·LAN·토큰 배지·배터리·전체화면 버튼이 있었다.
- 그 아래 볼륨 카드가 2칸 × 1줄을 차지하고, 볼륨 슬라이더 줄과 마이크·출력 장치 알약 줄이 위아래 두 줄이었다.
- 미디어 카드는 1칸 너비에 제목·부제·버튼만(커버 없음), 그 아래 '전원 계획'(균형 조정 한 개뿐) + 빠른 실행 2개 카드.
- CPU·GPU·메모리 카드는 추세 그래프가 카드 대부분을 채웠고(CPU 약 60%, 메모리 약 50%), 상위 앱 정보는 없었다. 카드 제목은 글자만.
- GPU 이름은 화면 쪽 정규식으로 'RTX 5060', 'Radeon 780M'처럼 잘랐다(Laptop GPU·Graphics까지 지움).
- 프로세스 목록은 이름 글자만.
- 노트북에서 localhost로 열어도 '토큰 없음 · 입력' 배지가 떠 있었고, 2–4번 페이지 조회에도 토큰이 필요했다.

변경 후
- 맨 위 높이 약 60px(1200 기준 5%)의 얇은 상단 바 한 줄: 시각(초는 작게)·날짜 | 실시간 점·LAN·토큰·경고 배지 | (날씨·다음 일정) | 배터리 아이콘·% | 전체화면.
  이 PC에서 열면 LAN 배지가 'LAN · 이 PC'로 바뀌고 토큰 배지는 사라진다.
- 둘째 줄: 미디어(2칸) · 빠른 실행(1칸) · AI 사용량(2줄 높이) · 프로세스(전체 높이).
  미디어는 왼쪽에 정사각 커버(약 365px), 같은 이미지를 카드 배경에 흐리게(blur 30px, 밝기 42%) 깔았다.
  유튜브처럼 가로로 긴 썸네일은 잘리지 않게 contain으로 넣는다. 커버가 없으면 재생 앱(Chrome) 아이콘을 크게 + 배경에 흐리게, 그것도 없으면 첫 글자 원형 배지.
  빠른 실행은 2×3 버튼 그리드(아이콘 + 라벨). 잠금·모니터 끄기에는 오른쪽 위 '×2' 표시.
- 셋째 줄: 볼륨 한 줄(3칸 너비, 높이 약 84px): 음소거 | 슬라이더 | 61% | − | + | 마이크 켜짐 | 출력 장치 칩(헤드폰 아이콘 + 장치 이름 + ›).
- 넷째 줄: CPU · GPU · 메모리 · 네트워크·디스크. 제목 앞에 같은 굵기(1.8)의 선 아이콘(칩 / 그래픽카드 / 램 / 위아래 화살표).
  CPU 추세선은 카드 높이의 약 28%(598px 중 169px), GPU는 어댑터 칸마다 그 칸의 30%, 메모리는 19%(113px).
  남는 자리에 '상위 앱' 목록: CPU 2개(chrome ×17 3.2% 등), GPU 어댑터별 2개, 메모리 3개(Memory Compression·Code ×14·chrome ×17), 각각 앱 아이콘 포함.
  GPU 이름은 서버가 실제 이름에서 제조사 접두어만 뗀 값: 'RTX 5060 Laptop GPU', 'Radeon 780M Graphics'.
- 프로세스 목록 왼쪽에 실행 파일 아이콘(Chrome·VS Code·Discord·Notion 등). 경로를 읽을 수 없는 시스템 프로세스(System, Memory Compression, svchost 등)는 첫 글자 원형 배지. 이름의 '.exe'는 숨기고 툴팁에 전체 이름.

### 11-2. 스크롤 없이 보이는지 (같은 출처 iframe을 정확한 크기로 띄워 측정)

| 화면(CSS px) | 가정 | 페이지 스크롤 | 넘친 카드 |
|---|---|---|---|
| 2000×1200 | 태블릿 가로(DPR 1) | 없음 | 없음 |
| 1333×800 | 태블릿 가로(DPR 1.5) | 없음 | 없음 |
| 1707×860 | 노트북 2560×1440·150% 배율, 브라우저 창 최대화 | 없음 | 없음 |
| 1536×730 | 노트북 1920×1080·125% | 없음 | 없음 |
| 1280×650 | 작은 노트북 창 | 없음 | 없음 |

- 처음 측정에서 1333×800 이하일 때 GPU 칸이 몇 px 넘쳐(이름 줄 가로, 상위 앱 아래쪽) 860px 이하 높이에서 GPU 칸의 '상위 앱' 제목을 숨기고 추세선을 24%로 줄였다.
- 미디어 카드는 흐린 배경이 카드 밖으로 40px 나가게 그린 뒤 잘라 내는 구조라 측정상 '넘침'으로 잡히지만 화면에는 보이지 않는다.
- 좁은 화면(볼륨 줄 900px 미만)에서는 마이크 버튼이 아이콘만 남는다.

### 11-3. 실제로 확인한 것

- 이 PC 실서버: localhost 요청은 `token_required: false`, 개인 정보 GET(`/api/tasks`) 200, POST 200. 같은 서버를 LAN 주소(192.168.35.85)로 부르면 토큰 없는 POST·개인 GET 모두 401.
- LAN 주소로 연 브라우저(토큰 없음): 상단 바 '토큰 필요 · 입력', 2번 페이지 왼쪽 아래 '토큰 입력 필요' 버튼 → 토큰 창. 틀린 값(wrong)을 넣으면 '토큰이 맞지 않습니다'(값은 확인 뒤 지움). 실제 토큰 입력은 하지 않았다.
- Chrome 재생 세션의 썸네일(150×83 PNG)을 winrt로 읽어 `/api/media/thumbnail`로 제공. 앱 아이콘 대체·커버 전환은 mock 서버(8021)에서 확인.
- 아이콘 추출: 실행 중 151개 이름 중 69개 성공(투명 배경 유지), 나머지는 권한 없는 시스템 프로세스라 첫 글자 배지. 2.6초(전용 스레드에서 처음 한 번만, 이후 `%LOCALAPPDATA%\desk-dashboard\data\icons\`에서 읽음).
- 브라우저 콘솔 오류 없음. 전체 테스트 232 통과(5 건너뜀 = 실기), 실기 테스트 5개도 통과.
- 확인하지 않은 것: 새 빠른 실행 동작(작업 관리자·탐색기·바탕화면 보기·화면 캡처)은 사용자 화면에 창이 뜨는 동작이라 실기에서 누르지 않았다(mock 경로와 허용 목록만 테스트).

### 11-4. 설계 판단

- 토큰 면제는 '접속 주소가 루프백' **그리고** 'Host 머리글이 localhost'일 때만. 루프백만 보면 DNS 재바인딩(악성 도메인을 127.0.0.1로 돌림)으로 PC의 브라우저를 거쳐 들어오는 요청도 면제된다. 교차 출처 POST 차단(403)은 그대로.
  사양(127.0.0.1의 POST 허용)보다 넓혀 개인 정보 GET도 면제했다: 같은 PC에서 보는 화면이라 '노트북에서도 볼 수 있게' 요청을 함께 해결하려는 것.
- 아이콘 키는 이름의 SHA-1 앞 12자리. URL에 이름·경로를 싣지 않고, 엔드포인트는 이 형식만 받아 파일 경로로 쓰지 않는다.
- 상위 앱은 앱별로 묶은 값(크롬 17개 프로세스 합계). 사용량 0인 앱은 넣지 않아 쉬는 GPU에는 '이 GPU를 쓰는 앱 없음'.
- 빠른 실행은 '고정된 Windows 기본 프로그램·URI만 여는 내장 동작'을 4개 늘렸다. API·config로 경로를 받는 길은 여전히 없다.

### 11-5. 별도 코드 검토에서 나온 문제와 수정

| 문제 | 수정 |
|---|---|
| 곡이 바뀐 순간 앱이 아직 이전 곡 커버를 주면 그 그림이 곡이 끝날 때까지 남음 | 곡이 바뀐 뒤 8초 동안은 매번 다시 읽음 |
| `/api/media/thumbnail`이 `?v=`를 무시해 다른 곡 그림이 옛 주소로 1시간 캐시될 수 있음 | `v`가 지금 커버와 다르면 404 |
| 아이콘 PNG 디스크 저장이 원자적이지 않음, 작업 스레드 종료 순간 넣은 항목이 큐에 갇힐 수 있음 | 임시 파일 + `os.replace`, 작업 스레드는 끝나지 않고 대기 |
| Host를 localhost로 바꾸는 터널(ngrok 등)을 이 PC에서 돌리면 바깥 요청도 면제됨 | 설계상 한계로 README 보안 메모에 경고 |
| 토큰 창 안내 문구의 포트가 8000 고정 | 실제 포트로 |

### 11-6. 사용자가 할 일

- 이 PC(노트북)에서는 `http://localhost:8000`으로 열면 토큰 없이 됩니다(LAN IP로 열면 다른 기기와 같게 토큰 필요).
- 이 PC의 LAN 주소가 192.168.35.48 → **192.168.35.85**로 바뀌어 있었다(공유기 DHCP). 태블릿 북마크를 새 주소로 바꾸거나, README 3-2절대로 공유기에서 주소를 예약하세요.
- 새 외부 전송 경로 없음(아이콘·커버 모두 이 PC 안에서만 읽음).

## 12. 자동 실행과 태블릿 QR 연결 (2026-12-18)

- **자동 실행**: `autostart.ps1`이 시작프로그램 폴더에 바로가기 하나만 만든다(관리자 권한·레지스트리·작업 스케줄러 없음).
  로그인 시 서버를 창 없이 LAN 모드로 띄우고, 포트 8000이 쓰는 중이면 건너뛴다. 로그는 `%LOCALAPPDATA%\desk-dashboard\server.log`.
  바로가기를 직접 실행해 서버가 뜨는 것까지 확인했고, 실제 재부팅 후 동작은 확인하지 않았다.
- **태블릿 QR 연결**: 노트북 화면(localhost) 상단 바의 *태블릿 연결*이 `http://<LAN IP>:8000/?token=…` QR을 보여 준다.
  - 배경: 브라우저 저장소는 주소(출처)마다 따로라 IP가 바뀌면 태블릿에 토큰을 다시 넣어야 했다. QR이면 주소와 토큰이 한 번에 들어간다.
  - `qr.py`는 외부 라이브러리 없이 만든 인코더(바이트 모드, 오류 정정 M, 버전 1–10). 라이브러리를 내려받지 않으려고 직접 구현했다.
  - 검증: 시스템 Python의 OpenCV로 버전 2–10 × 마스크 8종을 모두 디코딩했고, 실제 서버가 준 QR도 원래 URL과 일치했다.
    별도 리뷰에서 EC 표, 형식·버전 정보, RS 예제값이 규격과 일치함을 확인했다. 태블릿 카메라로 찍는 것은 사용자가 처음 연결할 때 확인하게 된다.
  - 보안: `/api/pair`는 이 PC(루프백 + localhost Host)에서만 열리고, LAN은 토큰이 맞아도 403, DNS 재바인딩도 403. 응답은 `no-store`.
- **리뷰 반영**: 토큰을 URL에 넣을 때 퍼센트 인코딩(`+ & #`가 든 토큰 대비), 다른 사이트의 iframe 클릭재킹 차단
  (`X-Frame-Options: SAMEORIGIN`, `frame-ancestors 'self'`, 같은 출처 iframe은 허용), QR 창을 다시 열었을 때 늦은 응답 무시.

## 13. 1번 페이지: 아래 리소스 줄 70%, 네트워크·디스크 분리 (2026-12-18)

- **높이**: 아래 줄(CPU·GPU·메모리·네트워크·디스크)을 예전의 약 70%로 낮췄다. 행 비율 `1fr : 1.5fr` → `1.38fr : 1fr`
  (가변 높이 중 아래 줄 비중 60% → 42%). 남는 높이는 미디어·빠른 실행 줄로 갔다.
- **다섯 칸**: 네 열 폭 안에 `.sysrow`(5열 그리드)로 CPU·GPU·메모리·네트워크·디스크를 고르게 놓았다. 프로세스 열은 그대로.
- **네트워크 카드**: 기본 경로 IPv4를 가진 인터페이스를 찾고, Windows `GetAdaptersAddresses`의 IfType(71 = Wi-Fi, 6 = 이더넷)과
  ReceiveLinkSpeed로 종류·연결 속도를 표시한다. 받기·보내기 속도는 그 인터페이스만 센다(전에는 Hamachi·WSL 가상 어댑터까지 합산).
- **디스크 카드**: 고정 디스크(C:, D:)마다 남은 용량·막대·볼륨 이름·전체 용량·여유 비율. 공간 부족 경고도 드라이브마다(`disk_free:D:`),
  기본 드라이브는 예전 id `disk_free` 유지.
- **작아진 높이 대응**(측정: 2000×1200, 1333×800, 1707×860, 1536×730, 1280×650, 2327×1155 모두 잘림·스크롤 없음):
  - 높이 900px 이하에서 CPU·메모리의 "60초/지금" 줄과 "상위 앱" 제목을 숨겨 상위 앱 목록(CPU 2개, 메모리 3개)을 지킨다.
  - GPU가 두 개면(`#gpu.multi`) 그래프 18%, 행 높이·글자를 조금 줄여 GPU마다 상위 앱 2개를 유지한다.
  - 미디어 줄이 높아지면서 앨범 커버가 제목을 덮는 문제가 생겨, 커버를 `min(카드 높이, 카드 폭의 50%)` 정사각형으로 제한했다(컨테이너 쿼리 단위).
- 실제 값 확인: 이 PC는 이더넷(Realtek USB GbE, 1 Gbps), C: 86.4/476 GB, D: 1624/1863 GB 여유로 표시됐다. Wi-Fi 아이콘·"연결 없음" 상태는 화면에 값을 넣어 확인했다.
- **리뷰 반영**: 디스크 빨간 표시가 이번 경고를 쓰도록 렌더 순서를 경고 다음으로, 세로 화면 디스크 카드 최소 높이 260px,
  `disk_path`가 하위 폴더(D:\data)여도 같은 드라이브 경고는 한 번만, `disk_paths` 설정 순서 유지,
  연결이 바뀌어도 디스크 속도 기준점은 유지(네트워크만 다시 잡음), 연결이 사라지면 네트워크 속도는 null(가상 어댑터 합계로 대신하지 않음),
  컨테이너 쿼리 단위를 모르는 옛 브라우저용 커버 크기 대체값.

## 14. 상단 띠 확장: 큰 시계 + 12시간 날씨, 미디어 커버 자리 분리 (2026-12-18)

- **공간 배분**: 사용자가 고른 "상단 띠 확장". 상단 바 높이를 `clamp(78px, 11vh, 136px)`(예전의 약 2배)로 키우고
  왼쪽 큰 시계(`clamp(40px, 7.2vh, 92px)`), 가운데 지금 날씨 + 12시간 예보, 오른쪽 상태 두 줄로 나눴다.
  아래 리소스 줄은 `clamp(180px, 34vh, 420px)`로 고정해, 늘어난 상단 높이는 미디어 줄에서만 가져간다.
- **날씨 출처**: Open-Meteo(키 없음, 좌표만 전송), 위치 서울(37.5665, 126.978). 서버가 16시간을 받아 두고
  화면은 "지금 시각 이후" 13칸(지금 + 12시간)을 잘라 쓴다. 30분마다 갱신해도 시각이 바뀌면 앞 칸이 자연스럽게 빠진다.
- **예보 시각화(dataviz 원칙)**: 축 하나·계열 하나(기온 곡선 + 옅은 면). 강수는 두 번째 축을 만들지 않고
  30% 이상일 때만 아이콘 아래 "NN%" 글자로. 라벨은 지금·짝수 칸·최저·최고만. 칸에 툴팁(title)이 있고, 누르면 그 시각 상세를 6초 보여준다.
  자정은 "내일"로 표시.
- **미디어 커버**: 앨범 커버는 정사각형(`.sq`, 카드 높이와 폭 42% 중 작은 값), 영상 썸네일은 16:9(`.wd`, 폭 54%까지).
  이미지가 다 읽힌 뒤 가로/세로 비율(1.3배 초과면 16:9)로 자리를 정하고, 글자는 오른쪽 칸(`.minfo`, overflow hidden)에만 둔다.
  컨테이너 쿼리 단위를 지원하지 않는 브라우저용 vh/vw 대체값 유지.
- **세로 화면**: 폭이 모자라 예보 띠가 0px로 접히던 것을, 세로에서는 상단 띠를 줄바꿈해 예보를 아래 줄(높이 120px)로 내렸다.
- **중복 정리**: 예보가 보이면 오른쪽 작은 OpenWeather 날씨 칩은 숨긴다(목업에서 둘 다 보이던 것).
- **검증**: 테스트 253 통과(예보 파싱이 현재 시각부터 시작, 좌표 없으면 꺼짐, 목업 상태에 예보 포함). 실제 Open-Meteo 응답 16시간 확인.
  2000×1200, 1333×800, 1707×860, 1536×730, 1280×650, 2327×1155에서 카드 잘림·페이지 스크롤 없음, 예보 띠와 오른쪽 상태 칸 겹침 없음.
  커버: 실제 YouTube 썸네일 16:9(1333×800에서 244×137), 목업 앨범 커버 정사각형(190×190), 둘 다 글자 칸과 겹침 없음. 콘솔 오류 없음.
- **리뷰 반영**(별도 리뷰어): 미리보기 6초 중에 새 예보가 오면 닫을 때 옛 날씨로 돌아가던 것 → 항상 최신 예보로 복원(`wxRestore`).
  기온이 모두 비면 띠가 멈추던 것 → 메시지로 보내고, 끝까지 그린 뒤에만 서명(`wxLast`)을 기억.
  '지금 이후' 판단을 문자열 시각 대신 서버가 주는 UTC epoch(`ms`)로(태블릿·예보 지역 시간대가 달라도 맞음).
  `refresh_minutes`가 null·빈 값이면 서버 시작 실패 → 30분으로. 시각이 None인 행은 건너뜀, `is_day`가 없으면 시각으로 추정.
  지명·설명은 HTML 이스케이프. 테스트 254 통과, 화면에서 복원·빈 기온·복구 동작 확인.

## 15. 5번 페이지: 카카오톡 채팅창 2·3·4분할 보기 (2026-12-18)

- **요청**: 카톡 채팅창 여러 개를 태블릿에서 나눠 보기, 태블릿에서 방을 골라 열기. '1'(읽음)이 사라지는 것은 상관없다고 사용자가 정함.
- **방식**: 카톡에는 개인 채팅을 읽는 공식 API가 없고 채팅 내용은 직접 그리는 컨트롤이라 글자를 읽을 수 없다. 그래서 PC에 열린 채팅창의 화면을 딴다.
  - 채팅창 찾기: KakaoTalk.exe의 보이는 `EVA_Window_Dblclk` 중 입력칸(`RICHEDIT50W`) 자식이 있고 제목(방 이름)이 있는 창.
    매 요청마다 그 창 하나를 다시 확인해 다른 프로그램 창은 캡처·조작하지 않는다(실측: 다른 보이는 창 23개 모두 거부).
  - 캡처: `PrintWindow(PW_RENDERFULLCONTENT)`. 다른 창에 가려져도 되지만 최소화된 창은 그릴 화면이 없다(409로 안내 + 복원 버튼).
    스레드 단위 DPI 인식으로 실제 픽셀(이 PC는 760×1280 등) 그대로.
  - PNG: Pillow가 없어 zlib로 직접 인코딩. 화면 CRC가 같으면 204(그림 없음), 같은 화면·같은 폭은 PNG 재사용.
    축소는 요청 폭보다 작아지지 않는 정수 배율만(760→650 칸이면 줄이지 않음: 반으로 줄이면 글자가 흐려짐).
  - 방 열기: 메인 창 → `EVA_ChildWindow` → 두 번째 `EVA_Window`(채팅 탭) → `Edit` 검색창에 `WM_SETTEXT` + Enter, 새 채팅창이 뜨는지 3초 확인.
    이미 열린 방은 검색 없이 그 창을 쓴다. 실측: 메인 창이 최소화돼 있어도 검색+Enter로 열린다. 메시지 입력·전송 기능은 없다.
  - 최근 방: 열려 있던 방 이름만 데이터 폴더 `kakao_recent.json`(30개)에. 화면은 메모리에만, `no-store`.
- **화면**: 칸 위 방 이름 → 고르기 창(열린 채팅창 / 이름 검색 / 최근 방). 기본은 칸 폭에 맞춰 아래쪽(최근 대화)부터, 그림을 누르면 창 전체.
  빈 칸은 열린 창으로 자동 채움, 사용자가 비운 칸은 그대로 둔다. 1.5초마다 화면, 3초마다 창 목록(보이는 페이지일 때만).
- **검증**: 테스트 264 통과(PNG 인코딩, 축소, 204, 최소화·닫힘, 방 열기, 최근 방 저장, LAN 토큰, 창 번호 범위, 멈춤 시 포기).
  실제 PC: 채팅창 4개 인식, 캡처 43ms·약 100KB, 변화 없음 확인 34ms. 화면 확인은 mock으로(실제 채팅 내용은 스크린숏하지 않음).
- **리뷰 반영**(별도 리뷰어): 카톡이 '응답 없음'이면 캡처·검색 입력이 서버 스레드를 붙잡던 것 → `IsHungAppWindow` 확인,
  `SendMessageTimeoutW(SMTO_ABORTIFHUNG)`, 캡처 잠금은 2초만 대기. 창 앞으로 가져오기의 Alt 키 흉내 제거(다른 앱에 Alt가 갈 수 있었음) →
  TOPMOST로 잠깐 올렸다 내리고, 초점을 못 가져오면 작업 표시줄 깜빡임. 캡처마다 전체 창 목록을 돌던 것 → 그 창만 확인 + 프로세스 목록 5초 캐시,
  PNG 압축 수준 1·재사용. 최근 방 파일 쓰기 잠금. 분할 바꿀 때 겹친 요청이 옛 그림으로 덮던 것 → 칸별 요청 번호.
  '이 칸 비우기'가 자동 채우기로 바로 되돌아가던 것. 창 번호 범위 검사.
- **글씨 키우기**(사용자: "태블릿에서 글씨가 너무 작다"): 캡처를 채팅창 안 대화 목록(`EVA_VH_ListControl_Dblclk`)만 잘라 보냄
  (위 방 이름 줄 89px·아래 입력칸·오른쪽 스크롤 막대 14px 제외, 예: 760×1244 → 744×1037). 같은 칸에서 대화가 더 크고 길게 보인다.
  위 막대에 글씨 크기(보통 1× / 크게 1.35× / 아주 크게 1.7×) 추가: 그림 폭을 키우고 잘린 좌우는 칸 안에서 끌어 옮긴다.
  확대 중인 칸은 가로 끌기를 페이지 넘기기 대신 옮기기로 쓰므로(touch-action: pan-y, 마우스는 .noswipe) 페이지는 위 막대나 칸 제목에서 넘긴다.
- **글씨 키우기 리뷰 반영**: 확대한 만큼 큰 그림을 요청(배율을 올리면 같은 화면이어도 다시 받음, 흐림 방지),
  안내 문구만 있는 칸은 확대 표시를 떼어 밀어서 넘기기 가능, 남은 끌기 상태로 마우스가 그림을 옮기던 것 방지(포인터 번호·버튼 확인),
  가로 화면 확대 칸은 touch-action: none(대각선으로 끌다 끊기지 않게, 세로 화면은 pan-y 유지),
  칸에 다른 방을 넣으면 좌우 위치·전체 보기 초기화, 스크롤 막대는 목록과 겹치는 것을 골라 제외.

## 16. 빠른 실행: 화면 잠금·모니터 끄기 자리에 오버워치·리그 오브 레전드 (2026-12-18)

- 내장 동작 `overwatch`(Battle.net.exe `--exec="launch Pro"`), `league_of_legends`(RiotClientServices.exe `--launch-product=league_of_legends --launch-patchline=live`) 추가.
  빠른 실행은 여전히 코드에 있는 내장 동작만 실행하고, 경로는 API·config로 받지 않는다. 설치 위치는 레지스트리 제거 목록·Riot 설정 파일에서 찾는다.
- 이 PC: Battle.net `C:\Program Files (x86)\Battle.net`, 오버워치 `D:\games\Overwatch`, Riot Client `C:\Riot Games\Riot Client`, 롤 `D:\Riot Games\League of Legends`.
- 버튼 아이콘은 게임 실행 파일(Overwatch.exe, LeagueClient.exe)에서 뽑아 기존 아이콘 캐시로(`/api/icon/{key}`). 경로는 화면에 보내지 않는다.
- 사용자 `config.json`(git 제외)의 `quick_actions` 앞 두 칸을 게임으로 바꿨다. 저장소 기본값(`화면 잠금`·`모니터 끄기`)은 그대로.
- 긴 이름("리그 오브 레전드")이 한 글자만 다음 줄로 넘어가 낱말 단위 줄바꿈(keep-all).
- 실제 게임 실행은 하지 않았다(누르면 런처가 뜸). 경로 탐지·아이콘 추출·화면 배치(3가지 크기 잘림 없음)만 확인.
- **리뷰 반영**: 게임·런처에는 대시보드 비밀값(.env의 API 키, DASHBOARD_ 토큰 등)을 넘기지 않고(환경 변수 걸러냄), 작업 폴더는 런처 폴더로
  (프로젝트 폴더를 붙잡지 않게). 아이콘을 못 불러오면 기본 그림으로. Riot 설정 파일 형식이 달라도 예외 없이 넘어감.
- **빠른 실행 아이콘**(사용자: "버튼이 너무 글로 되어 있다"): 버튼마다 그 프로그램의 실제 아이콘을 크게(1333×800에서 37px, 2000×1200에서 52px), 이름은 작게 아래.
  작업 관리자·파일 탐색기는 Windows 실행 파일에서, 캡처 도구(스토어 앱)는 레지스트리에 적힌 패키지 폴더의 아이콘 PNG(WindowsApps는 목록 조회가 막혀 있음),
  바탕화면 보기는 색을 채운 그림. 높이 680px 이하 화면은 아이콘만. 두 번 눌러야 하는 버튼이 없으면 "×2" 안내를 숨긴다.
- **작업 관리자 → 디스코드**(사용자: "작업 관리자가 빠른 실행에 왜 필요하지?"): 내장 동작 `discord` 추가. 시작 메뉴 바로가기와 같은
  `%LOCALAPPDATA%\Discord\Discord.exe`를 인자 없이 실행(이미 켜져 있으면 디스코드가 기존 창을 띄움), 없으면 예전 방식 `Update.exe --processStart Discord.exe`.
  아이콘은 Discord.exe에서. `task_manager` 동작 자체는 남겨 두어 원하면 config로 되돌릴 수 있다.
- 리뷰 반영: 캡처 도구 아이콘을 찾을 때 열 수 없는 레지스트리 항목은 건너뛰고 다음 항목을 본다. 두 번 누름 버튼의 툴팁에 이름을 남긴다.

## 17. 펜 패드: 태블릿을 와콤 펜 태블릿처럼 (2026-12-18)

- 사용자 요청: "태블릿을 마치 와콤 타블렛처럼 쓰고 싶은거지". 직접 만들기 선택, 펜은 S펜이 있는 갤럭시 탭 S8 울트라로 쓸 예정.
- 6번 페이지 `pen`. 태블릿: Pointer Events(펜만, 손가락은 선택) → 좌표 0–1 비율·필압·기울기·버튼 비트를 묶어 `/api/pen/input`으로
  (앞 요청이 끝나면 바로 다음 묶음, 닿아 있는 동안 0.12초마다 유지 신호). websockets 패키지가 없어 새 의존성 없이 HTTP로 했다.
- PC: `controllers/pen_input.py`, `CreateSyntheticPointerDevice(PT_PEN)` + `InjectSyntheticPointerInput`.
  상태 전환: 호버(INRANGE|UPDATE) → 누름(INRANGE|INCONTACT|DOWN|FIRSTBUTTON, FIRSTBUTTON_DOWN) → 끌기(…|UPDATE) → 뗌(INRANGE|UP) → 범위 밖(UPDATE).
  옆 버튼은 PEN_FLAG_BARREL + SECONDBUTTON_DOWN/UP(Windows가 오른쪽 버튼으로 바꿈).
- **함정(이 PC에서 확인)**: 합성 포인터 좌표(`ptPixelLocation`)는 **가상 화면 왼쪽 위 기준**이다. InjectTouchInput(옛 API)은 화면 좌표라 그대로 됐지만
  합성 API는 보조 모니터가 왼쪽(-2560)에 있으면 2560px 왼쪽으로 들어간다. 반환값은 TRUE라 실패가 드러나지 않는다.
  → `SM_XVIRTUALSCREEN/SM_YVIRTUALSCREEN`를 빼서 넣는다. 시험 중 이 때문에 왼쪽 모니터의 크롬 창(아래쪽 y≈1170)에 짧은 펜 획이 여러 번 들어갔다(사용자에게 알림).
  시험은 그 뒤로 화면 구석의 활성화되지 않는 시험 창에만, 그 창이 맨 위인지 확인하고 넣었다: 펜 종류 3, 필압 102→819, 기울기 15/-25, 옆 버튼 → SECONDBUTTON 확인.
- 보안: 기본 꺼짐. `pen.enabled: true`이거나 PC(localhost) 화면의 '펜 입력 켜기'(`/api/pen/power`, localhost 전용)로만 켠다. 태블릿은 켤 수 없다.
  LAN에서는 다른 변경 요청처럼 토큰 필요. 좌표는 비율만 받고 모니터 범위로 자른다. NaN 등은 버린다. 끊기면 0.6초 뒤 스스로 뗀다. 끄면 즉시 뗀다.
- 세로 화면 공통 카드 최소 높이(190px)가 막대에 붙어 `.pn-bar { min-height: 0 }`.
- **PC 화면 배경**(사용자: "어디를 누르는지 알 수 없으니 화면이 뜨게 해줘"): `collectors/screen.py`. 화면 DC에서 모니터 영역을 StretchBlt(HALFTONE)로
  요청 폭에 바로 그리고 GDI+ JPEG(품질 70)로 인코딩(새 패키지 없음, IStream::Seek로 크기). 이 PC 2560×1440 전체: 평균 53ms, 약 260KB.
  태블릿은 앞 요청이 끝나면 다음을 받는 식으로, 서명이 같으면 204. 펜 입력이 켜져 있을 때만, `/api/pen*` GET은 LAN에서 토큰 필요.
  지연 줄이기(사용자: "화면의 딜레이가 조금 있는거같은데"): 처음엔 요청 사이 쉼이 있어 약 0.22초 간격이었다. 쉼을 없애고 요청 시작 간격만 최소 80ms,
  변화 없으면(204) 120ms 쉼, 실패는 늘어나는 대기. 서버 캐시 0.12→0.04초. **선명/빠름**: 빠름은 dpr 1·품질 60·`fast=1`(StretchBlt COLORONCOLOR,
  HALFTONE보다 약 30% 빠름). 실측(LAN IP, PC에서): 선명 2560폭 1회 51ms(따기 47ms, 236KB), 빠름 1354폭 38ms(따기 34ms, 76KB), 둘 다 초당 12.5회.
  주의: 이 PC는 127.0.0.1/localhost로 65KB 넘는 응답이 약 300ms 더 걸린다(LAN IP로는 130KB 9ms). PC 화면에서 재면 느려 보이니 LAN IP로 잴 것. `Server-Timing: grab;dur=` 헤더로 따기 시간 확인.
  커서는 찍히지 않으므로 펜 끝 위치는 태블릿이 흰 점(어두운 테두리)으로 즉시 그린다. 펜 패드에서는 재진입 알림(`.rc-pill`, 19절)을 숨김.
  검증은 화면 내용을 보지 않고 크기·JPEG 머리·SOF 해상도·시간만 숫자로 확인.
- **집 네트워크에서만**(평가 뒤 사용자: "모두 진행시켜"): 늘 켜 둠 + 토큰 하나 = 같은 Wi-Fi의 누구나 화면 보기·펜 입력이 되는 문제를 줄이려고.
  집 구분은 GetBestRoute(1.1.1.1)의 다음 홉 → SendARP로 공유기 MAC → `sha256("desk-dashboard:"+MAC)[:16]`(`collectors/netinfo.network_signature`, 이 PC 약 10ms).
  SSID는 유선이면 없고 네트워크 프로필 이름은 바꾸기 쉬워 MAC을 골랐다. MAC은 흉내 낼 수 있으니 '토큰 + 집 공유기' 두 겹으로 보는 정도.
  확인은 따로 도는 스레드에서 15초마다(ARP가 늦어도 펜 떼기 감시가 밀리지 않게). 집 아님 → 즉시 끄고 뗌. 집 복귀 → enabled이고 PC에서 끄지 않았으면 켬.
  집이 아닐 때 PC의 '켜기'도 409로 거절(엄격). 서명은 API 응답에 내보내지 않는다(`at_home`·`network_known`만).
  설정 저장은 `_config_path`(main에서 mock이 아닐 때만) → mock 실행이 config.example.json을 고치지 않게.

## 18. 평가 뒤 개선 세 가지 (2026-12-18)

사용자가 "이 시스템에 대해서 평가해볼래?" → 약점 4개와 추천 3개를 냈고 "그래 모두 진행시켜".

- **집 네트워크에서만 펜 입력**: 17절 끝 참고.
- **고장 점검**(`collectors/selfcheck.py`, `POST /api/selfcheck`, `static/pages/selfcheck.js`): 테스트가 거의 mock이라 Windows·카카오톡 업데이트로
  조용히 깨지는 부분(합성 펜, GDI 캡처, 오디오 COM, 카카오 창 클래스)을 못 잡는 약점 보완. 13개를 스레드 8개로 병렬, 하나당 5초 제한
  (화면 api()의 7초 제한 안). 결과 detail에는 창 제목·경로·네트워크 서명을 넣지 않는다(테스트로 확인). 펜 점검은 장치를 만들었다 지우기만,
  화면은 160px 한 장 따고 버림. mock은 실제 `~/.claude/settings.json`을 읽지 않게 가짜 경로. 이 PC 실측: 13개 모두 정상, 0.65초(구글 0.63초가 가장 김).
  멈춘 점검 스레드는 기다리지 않고 버린다(shutdown(wait=False)) → 계속 멈추는 점검이면 누를 때마다 스레드 하나씩 남을 수 있음.
- **시스템 페이지 코드 분리**: `index.html` 1,803줄(CSS 435줄 + JS 1,200줄 인라인) → 마크업 171줄. 공통은 `static/core.css`·`core.js`,
  1번 페이지는 `static/pages/system.css`·`system.js`(다른 페이지와 같은 자리). 내용은 옮기기만 했고 고치지 않음(구획 머리 주석으로 잘라
  합치면 원본과 같은지 assert). 스크립트는 일반 `<script>`라 최상위 `const`·`function`이 파일 사이에서 그대로 보인다(순서: core.js → system.js
  → 다른 페이지 → pager.js). 세로 화면 규칙 중 모든 페이지에 걸리는 셋(`html, body` 스크롤, `.card` 최소 높이 190px, 시트 폭)은 core로.
  CSS 순서가 바뀌므로 검증: 같은 DOM에서 새 CSS와 옛 인라인 CSS로 모든 요소(::before/::after 포함)의 계산된 스타일 전체를 비교 →
  1480×860, 1333×800, 1280×650, 924×1300 × (페이지 6개 + 시트 5개) = 44번 모두 차이 0(요소 1,018–1,391개). 스크립트 오류 없음.
- 리뷰 반영(집 네트워크·점검): ① 집에 있다가 네트워크를 못 읽은 것(ARP 실패)은 3번 연속(약 45초)일 때만 끔(한 번 실패로 획이 끊기던 문제).
  ② '켜 두기 바람'(`_want`: 설정 enabled 또는 PC에서 켬)을 네트워크 때문에 꺼져도 기억 → 집으로 돌아오면 PC에서 켠 것도 되살림. PC에서 끄면 False.
  ③ 확인마다 순번을 매겨 늦게 끝난 옛 결과는 버림. ④ 종료 뒤 set_on·probe 거절. ⑤ 다시 등록하면 목록 맨 뒤로(8개 제한에서 지금 집이 빠지지 않게).
  ⑥ 점검: 항목마다 스레드(앞이 느려 뒤가 시간 초과로 잘못 나오던 문제), 지난번에 멈춘 항목은 다시 띄우지 않음(스레드 쌓임 방지),
  예외 메시지의 경로는 '(경로)'로 가림. ⑦ `/api/pen/home` 등록·지우기·저장을 잠금 하나로 묶음.
- 2차 검증 반영: 경로 가리기가 공백 있는 경로(이 PC의 `Claude Code` 폴더)를 중간까지만 가리고 `http://`의 `p:/`를 경로로 오인 →
  드라이브 문자 앞에 글자가 없을 때만, 따옴표·줄 끝까지 가림 + 홈 폴더 문자열도 가림(`hide_paths`). 동시에 두 번 누르면 아직 도는 항목은
  새로 띄우지 않고 그 결과를 기다림. 등록·켜기는 그 호출이 직접 읽은 서명으로 판단(같은 때 도는 확인의 옛 값을 쓰지 않게).
  등록을 지운 뒤에는 유예 없이 끔. 종료 뒤 '끄기'는 오류로 보지 않음.

## 19. 가시성 정리: 필요한 정보만, 가리지 않게 (2026-12-19)

사용자 요청 "가시성을 좀 더 좋게하면서 필요한 정보들만 담아야겠다" → 1480×860 mock 화면을 페이지별로 보고 네 가지를 제안, 모두 선택.
숨길 페이지로 펜·Claude·재진입을 고르고 Claude+재진입은 합치기로 함 → 합친 '작업'과 펜은 기본 숨김.

- **가리는 것 없애기**: 모든 페이지 위에 뜨던 재진입 카드(460px)가 1번 페이지의 프로세스·디스크, 2번의 할 일을 덮었음 →
  다른 페이지에서는 오른쪽 아래 한 줄 알림(약 44px, `.rc-pill`)만. 누르면 카드가 창으로, ✕는 지우기. 작업 페이지 안에서는 예전처럼 카드.
- **1번 페이지**: 아래 리소스 줄 5칸 → 4칸(네트워크와 디스크를 한 칸 `#io`로, 네트워크 추세선·연결 속도·어댑터 줄은 뺌 → 칩의 title).
  칸이 넓어진 만큼 큰 숫자 `clamp(26px, 5.2vh, 58px)`. GPU는 첫 GPU만 크게, 두 번째(내장)는 한 줄(`.gmini`). 원래 두 GPU를 반씩 쌓느라
  둘 다 작았음. AI 사용량은 서비스마다 많이 쓴 한도 2개(+N 표시), 카드를 누르면 전부. 디스크 경고는 `#io` 카드 테두리로.
- **2–5번 글씨·여백**: 일정 시간표 범위를 설정(08–24) 안에서 이번 주 일정이 있는 시간(+지금)으로 좁힘(최소 8시간) → mock 주에서 16→13시간,
  칸이 약 23% 커짐. 일정 제목은 두 줄까지. 할 일 입력은 제목·마감일·추가 한 줄. 재진입의 긴 안내문(작은 글씨 한 줄 가득)은 'ⓘ 기록 안내' 버튼 →
  창으로(AI 요약이 켜져 있으면 버튼 자체를 경고색 'AI 요약 켜짐'으로 — 외부 전송은 창을 안 열어도 보이게). 펜 위 막대 버튼 높이 44–48px
  (글씨 폭은 그대로 둬야 한 줄에 들어감). 페이지 점 10px·지금 페이지 28px.
- **페이지 합치기·숨기기**: 서버 `pages[]`에 `hidden` 추가(기본값), 예전 id `claude`·`reentry`는 `work`로 읽고 중복은 하나로(하나라도 켜져 있으면 켬).
  보일지 말지는 기기마다 `localStorage dd_page_vis`(위 막대 '페이지' 창) — 서버 설정은 모든 태블릿 공통이라 P11·S펜 태블릿을 다르게 두려면 기기별이어야 함.
  바꾸면 `location.reload()`(폴링·스와이프 위치를 다시 맞추는 것보다 단순하고 안전). 작업 페이지를 숨기면 Claude 승인 대기 빨간 점도 안 보임(README에 적음).
- 확인: 테스트 300개 통과. mock 1480×860·1333×800에서 다섯 페이지를 넘기며 화면 확인, 콘솔 오류 0. 처음엔 작업 페이지 아래가 "불러오지 못했습니다" →
  조각의 mount가 `$(id)`로 찾는데 문서에 붙이기 전에 불렀기 때문. 붙인 뒤 mount로 고침.
- 리뷰 반영: ① 작업 페이지를 숨기면(새 기본값) Claude 승인·입력 대기를 알릴 점이 없어짐 → 그 기기에서는 왼쪽 아래 빨간 표시(`.cc-chip`, 누를 수 없음).
  ② 정각을 넘기면 좁혀 둔 범위 밖이라 빨간 선이 다음 일정 갱신(최대 60초)까지 사라짐 → `placeNow`가 설정 범위 안이면 바로 다시 그림.
  ③ 옛 설정 합치기에서 꺼진 줄의 `hidden:false`까지 AND에 넣어 숨겨 둔 페이지가 보이던 것 → 숨김은 켜진 줄끼리만 합침(테스트 추가).
  그 밖에 한도가 모두 '사용 안 함'인 서비스 안내, 위젯이 사라지면 열린 AI 창 닫기, `/api/pages` 실패 때도 작업은 숨김, 저장 실패 시 안내.
- 주의(작업 중 실수): PowerShell 5.1의 `Get-Content -Raw`는 인코딩을 안 주면 UTF-8 한글을 깨뜨림 → 문서 치환은 Edit 도구나 `-Encoding utf8`로.

## 20. 버튼 페이지: 스트림덱처럼 (2026-12-19)

사용자 질문 "스트림덱의 상위 호환으로 볼 수 있나?" → 아직 아님(마음대로 만드는 버튼판이 없음) → "버튼 페이지 만들어줘".
고른 것: 단축키·앱/파일/웹 열기·멀티 동작(매크로)·기존 빠른 실행/미디어 모두, 편집은 PC 화면에서만, 5×3(15칸).

- **보안 경계**: 태블릿은 `POST /api/deck/run/{id}`로 id만 보낸다(빠른 실행과 같은 원칙). 경로·URL·단축키·글자를 저장하는 `/api/deck/save`는
  `is_local_request`(접속 주소 + Host 머리글 둘 다 localhost)일 때만. 단계는 `GET /api/deck`에서도 localhost에만 내보냄(경로에 사용자 이름 등).
  `/api/deck`은 LAN에서 토큰 필요(개인 GET 목록에 추가). 열기는 `os.startfile`에 인자 없이: 존재하는 절대 경로 또는 http(s)·steam·ms-settings·spotify만.
  UNC 경로는 거절(NTLM 해시가 다른 PC로 나갈 수 있음), `file:`·`ms-msdt:`·`search-ms:` 같은 주소도 거절.
- **실행**: 한 번에 하나(`_busy` 잠금, 겹치면 409). 작업 스레드에서 돌리고 1.5초까지만 기다려 답한다(화면 `api()`는 7초에 끊김; 기다리기 합 최대 10초).
  키는 `SendInput`(스캔 코드 + 확장 키 표시: 화살표·Home 등이 숫자 패드로 읽히지 않게), 글자는 `KEYEVENTF_UNICODE`(한/영 상태 무관).
  시험 창(tkinter)이 맨 앞일 때만 보내는 탐침으로 확인: `INPUT` 크기 40바이트, "안녕 abc" 입력 후 Home → `X안녕 abc`.
  관리자 권한 창에는 UIPI 때문에 안 들어간다(실패도 알려 주지 않음) — README·편집 창에 적음.
- **미디어·마이크**는 서버가 `extra_actions`로 넘김(`media.command`, `audio.set_mic_mute(None)`), 볼륨 3개는 미디어 키 한 번. 기본 덱 15개는 이 이름들을 써서
  `Deck`만 따로 만들면(테스트) 미디어 버튼이 빠진다 — 서버로 만든 덱은 오류 0(테스트).
- **새 페이지 자동 추가**: 사용자 `config.json`의 `pages`에는 `deck`이 없어 그대로면 안 보임 → `_pages()`가 `NEW_PAGES`(지금은 deck)를
  설정에 없을 때 기본 순서의 바로 앞 페이지 뒤에 끼움. `enabled:false`로 적으면 그대로 꺼짐(테스트).
- **화면**: 편집은 시트 하나(이름·이모지·색 9가지·자리(있는 칸을 고르면 서로 바꿈)·두 번 누르기·단계 목록 ↑↓✕). 저장은 덱 전체를 보내고 서버가 다시 검사,
  실패하면 시트 안에 첫 오류. 키 받기는 `e.code` 기준(배열이 달라도 같은 키). 재진입 알림·Claude 표시가 떠 있으면 버튼판 아래를 비움(`body:has(...)`).
- 확인: 테스트 316개 통과(덱 16개 추가). mock 1480×860·1333×800에서 보기·편집(키 받기, 상대 경로 거절 메시지, 새 버튼·자리 바꾸기, 탭 추가·삭제)·누르기(두 번 누르기 포함), 콘솔 오류 0.
- 리뷰 반영(별도 리뷰어): ① 설정을 읽을 때 없는 경로 버튼을 빼던 것 → 외장 드라이브를 뺀 채 켜고 다른 버튼을 저장하면 영구 삭제였음.
  읽을 때는 존재 검사를 안 하고, 저장 때도 이미 저장된 경로는 다시 보지 않음. ② 열기 실패 메시지(WinError 2 '…: C:\\전체 경로')가 태블릿 토스트로 나감
  → `_public_error`가 이유만. ③ 로컬 모드에서 DNS 재바인딩(루프백 + Host=남의 도메인)이 토큰 없이 버튼을 누를 수 있었음 → `token_guard`가
  루프백에서 Host가 localhost가 아니면 모든 요청 403(빠른 실행 등 기존 API도 함께 막힘. 테스트 두 개의 기대값 401→403, 훅은 127.0.0.1로 보내 영향 없음).
  ④ 두 번 누르기를 화면만 지킴 → 서버가 첫 누름을 `armed`로 답하고 4초 안의 두 번째에 실행. ⑤ 페이지 추가·삭제·순서 저장이 실패해도 tab을 먼저 옮겨
  다른 페이지에 저장되던 것 → 성공한 뒤에 옮김. ⑥ 색 영역이 `<label>` 안이라 빈틈을 누르면 '기본'이 눌림 → `div`. ⑦ 키 받기 중 다른 칸에 타이핑하면
  키가 빨려 들어감 → 받기 버튼에서 온 keydown만, 포커스가 나가면 끝. ⑧ `send_keys` 누르기가 실패하면 Ctrl 등이 눌린 채 남음 → `finally`로 늘 뗌.
  그 밖에 스레드 시작 실패 때 잠금 풀기, 실행 기록 50개 제한, 저장 때 16개 넘는 버튼 오류, 아이콘 캐시를 전체 경로로, 이모지 아이콘 16자. 테스트 322개 통과.
- 이 무렵 사용자가 "cmd 창 번쩍·화면 번쩍·강제 종료"를 물음. 강제 종료 두 번(12-19 20:35, 21:21)은 블루스크린 0x1E, 덤프(직접 만든 트리아지 덤프 파서로
  드라이버 목록·스택 확인) 결과 `NETIO.SYS`에서, 스택에 AdGuard의 `adgnetworkwfpdrv.sys`(8.0.93) — 대시보드 코드가 아니라 AdGuard 네트워크 필터 드라이버.
  대시보드가 늘린 연결이 버그를 드러냈을 가능성 → AdGuard 업데이트·python.exe 필터링 제외를 안내. cmd 창은 Claude Code 훅이 `python.exe`(콘솔)로 돌던 것 →
  사용자 허락을 받아 `~/.claude/settings.json`의 대시보드 훅만 `pythonw.exe`로(백업 `settings.json.bak-20261219-223628`), 바꾼 뒤 이벤트 수신 확인.

## 21. 카카오톡: 최소화한 창도 보이게 (2026-12-19)

- **요청**: "카톡 쪽에 창을 최소화해도 보이도록 방법을 좀 바꿔줘. 너무 불편해". 예전에는 최소화하면 409 + 복원 버튼만 있었다.
- **왜 그냥은 안 되나**: 최소화된 창은 Windows가 그리지 않는다(PrintWindow·DWM 미리보기 모두 마지막 그림이거나 빈 그림). 그래서 '그려지는 상태'로 두되 화면에는 안 보이게 해야 한다.
- **방식(화면 밖 주차, `collectors/kakao.py`)**: 태블릿이 최소화된 방을 요청하면(shot) 그 창을 활성화 없이 복원해 모든 모니터 오른쪽 바깥에 둔다.
  - `SetWindowPlacement`는 화면 밖 위치를 화면 안으로 당긴다(실측: x=3160을 주면 2244로). 그래서 오른쪽 아래 구석으로 `SW_SHOWNOACTIVATE` 복원 →
    곧바로 `SetWindowPos`(NOACTIVATE)로 바깥에. 그 창만 DWM 전환 애니메이션을 잠시 끈다(`DWMWA_TRANSITIONS_FORCEDISABLED`, 다른 프로세스 창에도 됨.
    `DWMWA_CLOAK`은 다른 프로세스 창에 E_ACCESSDENIED라 못 씀). 시험 창에서 158ms, 화면 밖에서도 캡처 정상.
  - 원래 `WINDOWPLACEMENT`를 기억했다가 돌려놓는다. 최대화였던 창은 보통 크기로 옮겨 두고(화면을 덮지 않게) 돌아올 때 다시 최대화.
  - **돌아오기**: 0.25초마다 앞 창을 보고, 옮겨 둔 창이 앞 창이 되면(작업 표시줄·Alt+Tab) 원래 자리로. 태블릿의 '앞으로' 버튼도 먼저 되돌린다.
    2초마다 정리: 닫힌 창, 누가 화면 안으로 옮긴 창, 다시 최소화된 창(복원 위치만 원래대로). 막 옮긴 창은 3초 동안 정리에서 뺀다(복원 중 오판 방지).
  - **키보드 안전**: 최소화한 직후에도 그 창이 앞 창으로 남아 있는 경우가 있다(실측). 그 상태로 복원하면 보이지 않는 카톡 입력칸에 글자가 갈 수 있으므로
    앞 창인 창은 옮기지 않고 안내만, 옮긴 뒤 앞 창이 돼 버리면 바로 원래대로 최소화.
  - **강제 종료 대비**: 원래 위치를 `data/kakao_parked.json`에. 서버 시작 때 아직 화면 밖에 있는 카톡 창이면 다시 맡는다. 기록이 없는 화면 밖 카톡 창이 앞 창이 되면
    주 모니터 작업 영역 가운데로. 서버 정상 종료 때는 모두 원래 자리로 되돌려 다시 최소화.
  - 다른 프로그램 창은 건드리지 않는다: 옮기기는 `_is_chat` 확인을 거친 창만, 감시도 카톡 채팅창 클래스·프로세스를 확인한다.
- **리뷰 반영**(별도 리뷰어 두 번): 다시 최소화된 화면 밖 창을 또 옮길 때 원래 자리가 화면 밖 좌표로 덮이던 것 → 처음 기록 유지.
  화면 밖 창은 보통 창이라 앞 창을 닫으면 Windows가 활성화할 수 있음 → z 순서 맨 아래, 감시 0.1초, 태블릿이 20초 안 보면 다시 최소화,
  자동 채우기에서 최소화 창 제외, 카톡 프로세스 창이 앞 창이면 옮기지 않음. 되돌리기 실패 시 기록 유지·재시도, 되돌리는 중(5초) 다시 맡지 않기,
  창마다 잠금(한 창을 옮기는 동안 다른 창 되돌리기가 기다리지 않게), 모든 Win32 호출 비동기(카톡이 멈춰도 서버가 붙잡히지 않게), 실패 뒤 10초 쉬기,
  설정을 꺼도 강제 종료 뒤 남은 창 복구, 닫힌 창 번호 재사용 대비 클래스·프로세스 재확인, '앞으로' 버튼은 화면 안으로 돌아온 뒤 앞으로.
  받아들인 것: 다시 최소화할 때 최대화 정보는 잃음(지키려면 활성화 필요), 되돌릴 때 애니메이션이 보일 수 있음.
- **태블릿에서만 보이게**(사용자: "태블릿에서만 띄우고싶은데 컴퓨터에서도 뜨네"): 태블릿에서 방을 열면 카톡이 새 창을 PC 앞에 띄우고,
  최소화한 방을 열 때 옮기지 못하면 예전처럼 PC 화면에 복원하던 것이 원인. → 새로 열린 창(또는 안 보이던 창이 앞으로 온 경우)은
  `ShowWindowAsync(SW_MINIMIZE)`로 내려 초점을 다음 창으로 넘긴 뒤 화면 밖으로(시험 창: 앞 창이던 창이 0.25초 만에 화면 밖, 초점도 넘어감).
  최소화한 방은 PC 화면에 복원하지 않는다(설정을 끈 경우만 예전처럼). 태블릿에서 연 방을 내릴 때는 '카톡 앞 창이면 옮기지 않기'를 건너뛰고,
  태블릿 화면 요청 때는 앞 창이 카톡 *채팅창*(입력칸 있음)일 때만 기다린다(메인 창은 괜찮음). 옮기기를 마친 지 1초 안에 그 창이 앞 창이 되면
  사용자가 고른 것이 아니므로 다시 최소화하고 10초 쉼(판단은 창 잠금을 잡은 뒤 다시 읽어서). 내리기도 창 잠금 안에서, 앞 창이 아니면 SW_SHOWMINNOACTIVE.
- **설정**: `kakao.keep_minimized_visible`(기본 true). 끄면 예전처럼 409.
- **화면(`static/pages/kakao.js`)**: 목록의 `keep_visible`이 켜져 있으면 최소화된 창도 그림을 요청하고 자동 채우기에도 넣는다. 옮기지 못하면(409) 서버 안내 문구 + 복원 버튼.
- **검증**: 가짜 창 API 테스트 19개(화면 밖으로 옮기기·캡처, 사용자가 고르면 원래 자리, 종료 때 다시 최소화, 앞으로 버튼, 설정 끔, 강제 종료 뒤 다시 맡기·가운데로,
  다른 프로그램 창 무시, 정리 규칙, 앞 창 보호, 앞 창이 돼 버리면 되돌리기, mock). 실제 Win32는 직접 띄운 시험 창(tkinter, 별도 프로세스)으로 확인.
  실제 카톡 창은 건드리지 않았다(사용자가 직접 확인).

## 22. 카톡 태블릿 조작, CPU 온도 복구, 프로세스 표 줄 맞춤 (2026-12-20)

- **카톡 조작**(사용자: "스크롤이나 누르고 컴퓨터의 키보드로 입력하면 입력이 되게까지"). 사용자 선택: 조작 모드 버튼, ⌨ 버튼으로 키보드 연결, 실제 카톡 시험은 스크롤만.
  - 화면 밖 창은 실제 마우스로 못 누르므로 창에 메시지를 보낸다: 그림 위 (u, v) → 마지막 캡처의 잘라 낸 위치(`last_box`)로 창 좌표 →
    `ChildWindowFromPointEx`로 가장 안쪽 자식(대화 목록) → `WM_MOUSEMOVE/LBUTTONDOWN/UP` 또는 `WM_MOUSEWHEEL`(화면 좌표, 화면 밖도 됨).
  - 실측: 실제 카톡 채팅창 하나에 휠만 보냄(체크섬 비교, 내용은 보지 않음) → 위로 3칸에 그림이 바뀌고, 아래로 되돌리자 처음과 같음.
    클릭은 시험 창(tkinter)에서 자식 창은 정확히 찾았지만 tk 버튼은 반응하지 않음(tk가 실제 커서 위치를 확인하는 것으로 보임) → 카톡은 사용자 확인 필요.
  - 키보드: `AttachThreadInput`(앞 창·대상 스레드) + `SetForegroundWindow` + 입력칸 `SetFocus`. 키 입력 흉내 없음. 시험 창에서 연결·되돌리기 확인.
    연결된 창은 감시가 화면 안으로 꺼내지 않는다. 앞 창이 바뀌면 연결 해제. 연결 중엔 캡처를 입력칸까지(방 이름 줄만 빼고).
  - 누를 수 있는 범위는 그림 안(대화 목록, 키보드 연결 중엔 입력칸까지) → 위쪽 통화 버튼 등은 못 누른다. 설정 `kakao.allow_control`.
  - 리뷰 반영: 키보드 연결이 끝없이 남던 것 → 태블릿이 30초 안 보면 끊고 이전 창으로(못 돌려주면 그 방을 PC 화면에 보이게).
    연결 직후 감시가 '앞 창 아님'으로 오판해 끊고 창을 꺼내던 경쟁 → 1.5초 유예. 카톡은 시스템 DPI 인식(실측 awareness 1, 96 DPI)이라
    배율이 다른 모니터에서 보낸 마우스 좌표가 어긋날 수 있음 → `PhysicalToLogicalPointForPerMonitorDPI` + 그 창의 DPI 문맥에서 `ScreenToClient`.
    오래된 그림 기준 클릭 → 그림 위치(`X-Shot-Box`)를 돌려받아 다르면 거부. 멈춘 프로그램 스레드와는 `AttachThreadInput` 하지 않음. 세로 화면 조작 모드 `touch-action`.
- **CPU 온도 N/A**: 12-19 블루스크린 뒤 LHM이 다시 켜질 때 웹 서버가 꺼진 채였다. LHM은 설정을 정상 종료 때만 저장해 웹 서버 켜기가 파일에 없었음.
  → LHM 설정 파일에 `runWebServerMenuItem=true` 추가(백업 `LibreHardwareMonitor.config.bak-20261220`), 예약 작업 LibreHardwareMonitor를 끝냈다 다시 실행.
  대시보드는 30초 재시도 뒤 64.0℃(LHM 웹 서버) 표시 확인.
- **프로세스 표 줄 어긋남**: 숫자 열 폭이 `em`이라 글씨가 작은 머리글(`--fs-xs`)은 칸이 좁아 CPU·메모리·GPU 머리글이 숫자와 어긋났다 →
  `calc(var(--fs-m) * n)`로 고정(리소스 상세 표도 같게). 머리글과 첫 행의 열 좌우 끝이 픽셀 단위로 같음을 확인.

## 23. 로컬 요청이 가끔 '연결 끊김'으로 실패하던 원인 (2026-12-20)

- **증상**: 이 PC에서 Python(urllib)으로 대시보드에 요청하면 15–25%가 `ConnectionResetError`(WinError 10054). curl·브라우저는 멀쩡.
- **원인(코드 밖, 이 PC의 Windows)**: 서버가 응답을 보낸 직후 **서버가 먼저** 연결을 닫으면, 클라이언트가 응답을 읽기 전에 RST를 받아 응답이 버려진다.
  urllib은 요청마다 `Connection: close`를 붙여 서버가 먼저 닫게 하므로 걸린다. 브라우저·curl(기본 keep-alive)은 클라이언트가 닫아서 안 걸린다.
  - 같은 현상이 우리 서버(uvicorn, Proactor·Selector 둘 다), 표준 `http.server`, 소켓 몇 줄짜리 Python 서버, .NET `TcpListener` 서버에서 모두 났다(100–200회 중 10–37%).
    http.sys 서버(LibreHardwareMonitor 웹 서버)는 0%. 응답 뒤 `shutdown(SHUT_WR)`으로 점잖게 닫아도 10%. 요청 사이 간격과도 무관.
  - 요청은 **매번 서버에 도착해 처리된다**(100/100). 잃는 것은 응답뿐. 그래서 Claude Code 훅(응답을 안 씀)은 영향이 없어 그대로 둠.
  - 백신은 Windows Defender뿐, Winsock LSP도 기본값. 어느 필터 드라이버 탓인지는 관리자 권한 없이 더 좁히지 못했다.
- **조치**: `tools/apply_deck.py`를 `http.client` keep-alive 요청 + 응답을 다 읽고 이쪽에서 닫기로 바꿈(같은 조건 30/30, 앞서 측정 60/60 성공).
  그래도 끊기면 0.3초 뒤 두 번까지 다시 보냄(덱 저장은 페이지 전체 교체라 다시 보내도 결과가 같다).
- 이 PC에서 대시보드 API를 부르는 스크립트를 새로 만들 때는 urllib 대신 같은 방식(keep-alive, 클라이언트가 닫기)을 쓸 것.

## 24. 카톡 조작이 늦게 보이던 것 (2026-12-20)

- 측정: 서버의 캡처+압축은 창 하나에 25–50ms, 전송은 50–120KB. Wi-Fi·서버가 아니라 **받는 주기**가 지연의 대부분이었다.
  - 태블릿은 1.5초마다만 화면을 받았다.
  - 서버는 같은 창을 0.8초 안에 다시 그리지 않았다: 누른 뒤 0.2초에 받은 그림(카톡이 아직 안 바뀐 화면)이 0.7초 요청에도 그대로 나가, 결과가 다음 주기(최대 1.5초 뒤)에야 보였다.
  - 끌어서 스크롤하는 동안에는 화면을 아예 받지 않고, 다 끈 뒤에야 받았다.
- 조치: 조작 모드·키보드 연결·방금 조작한 칸(5초)은 0.4초마다 받기(바뀌지 않았으면 204라 가벼움), 휠 한 칸 보낼 때마다 바로 받기,
  칸마다 받기를 한 번에 하나씩(밀리면 끝난 뒤 한 번 더), 서버의 다시 그리기 최소 간격 0.8 → 0.25초.
- mock에서 확인: 조작 모드 칸 4.5초에 11번(평소 3번), 휠 5번에 화면 요청이 0.1초 안팎 간격으로 따라옴, 조작을 끈 뒤 5초 지나 평소 주기로 돌아감, 콘솔 오류 없음.
- 유선(USB, adb reverse)은 전송 시간(수십 ms)만 줄어 체감 차이는 작다.

## 25. 카톡 조작이 여전히 늦던 진짜 원인: 화면 밖 창은 다시 그리지 않는다 (2026-12-20)

- 증상: §24 뒤에도 태블릿에서 누른 뒤 반응·스크롤이 느림(태블릿 새로고침 뒤).
- 측정(실제 카톡, 그림은 보지 않고 체크섬만):
  - 화면 안 창: 보낸 `WM_MOUSEWHEEL` 뒤 40–49ms, 대화 목록(`EVA_VH_ListControl_Dblclk`)에 보낸 `WM_VSCROLL`(SB_LINEUP/DOWN) 뒤 35–40ms에 다시 그림.
  - 화면 밖(x=3160)에 둔 창: 휠·`WM_VSCROLL`·PgUp 어느 것도 2초 안에 그림이 바뀌지 않음(`RedrawWindow`·`InvalidateRect`를 더해도 같음).
    카톡은 모니터 밖 창을 다시 그리지 않는다 → §21의 화면 밖 주차는 근본적으로 늦거나 옛 화면.
  - 카톡은 휠 메시지의 화면 좌표가 그 창 위가 아니면(모니터 밖·다른 창 위) 무시한다(`WindowFromPoint` 검사처럼 동작).
- 조치: **투명하게 숨기기**.
  - 최소화된 채로 `WS_EX_LAYERED | WS_EX_TRANSPARENT` + `SetLayeredWindowAttributes(알파 0)`을 먼저 걸고(다른 프로세스 창에도 됨),
    `SW_SHOWNOACTIVATE`로 제자리(최대화였으면 보통 크기)에 복원, z 순서 맨 아래. PC 화면에는 한 번도 비치지 않고 클릭은 뒤 창으로 간다.
  - 화면 안이라 카톡이 계속 그린다: 숨긴 상태에서 `WM_VSCROLL` 뒤 35ms에 다시 그림, 캡처 정상.
  - 마우스가 통과하므로 휠 메시지는 무시된다 → 태블릿 휠은 대화 목록에 `WM_VSCROLL` 한 줄씩. 휠 한 칸 약 90픽셀, 한 줄 20픽셀이라 한 칸 = 4.5줄(남은 반 줄은 다음 휠에).
  - 되돌리기: 다시 최소화(min)할 때는 안 보이는 채로 먼저 최소화한 뒤 원래 확장 스타일로, 사용자가 고르면(show) 스타일만 되돌린다.
    스타일 변경은 그 창에 메시지를 보내므로 응답 없음이면 미루고 기록을 지킨다(스타일을 못 되돌린 채 잊으면 나중에 복원했을 때 안 보이는 창이 됨).
  - 원래 확장 스타일은 `kakao_parked.json`의 `ex`에. 서버 시작 때 최소화된 채 숨기기 비트가 남은 창은 스타일만 되돌린다.
    숨기기 비트 일부만 풀린 창(안 보이는데 클릭은 막는 반쪽 상태)은 정리 때 다시 최소화하고 원래대로.
  - 이미 층 창(`WS_EX_LAYERED`)인 창만 예전 화면 밖 주차를 쓴다(투명도를 덮어쓰지 않게).
- 확인: 다른 프로세스의 시험 창(Tk)으로 최소화 → 투명 → 제자리 복원(앞 창 아님, 그 자리 `WindowFromPoint`는 뒤 창, 캡처는 계속 바뀜) →
  다시 최소화 → 원래 스타일, 사용자가 복원하면 정상으로 보이고 눌림. 실제 카톡에서 숨긴 상태의 `WM_VSCROLL` 35ms(위 측정).
  이 변경 뒤 실제 카톡 전체 흐름은 카톡이 꺼져 있어 확인하지 못함. 실제 카톡 클릭은 아직 확인하지 않음.
