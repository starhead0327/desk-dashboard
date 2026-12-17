# NOTES — desk-dashboard 구축 기록

작성일: 2026-12-17 · 검증 기기: AMD Ryzen 7 260(= 8845HS, Radeon 780M) + NVIDIA RTX 5060 Laptop, Windows 11, Python 3.14.4

## 1. 생성된 파일

| 파일 | 역할 |
|---|---|
| `server.py` | FastAPI 서버, 설정 로드(config.json + 환경변수), LAN 토큰 미들웨어, API 라우트, 정적 파일 |
| `config.json` | 바인딩·LAN 모드·토큰·폴링 주기·수집 주기·GPU/오디오 옵션·차단 리스트·AI 어댑터 |
| `collectors/system_stats.py` | CPU/RAM/배터리, 온도(LHM→OHM→null), GPU(nvidia-smi + DXGI×성능 카운터), 프로세스 샘플러, mock 데이터, 백그라운드 샘플러 |
| `collectors/ai_usage.py` | AI 사용량 어댑터 구조(`file`, `sample`, `register_adapter`)와 정규화 |
| `controllers/windows_audio.py` | 볼륨/음소거: pycaw → nircmd → 오류 반환, 전용 COM 워커 스레드 |
| `controllers/process_control.py` | 프로세스 상세, 차단 리스트·보호 PID, 확인 절차가 있는 종료 |
| `static/index.html` | 태블릿용 다크모드 터치 UI(단일 파일, 외부 의존성 없음) |
| `tests/conftest.py`, `test_api.py`, `test_ai_usage.py`, `test_collectors.py` | mock 모드 테스트 39건 |
| `tests/test_real_hardware.py` | 실기 테스트 2건(`DASHBOARD_REAL_TESTS=1`일 때만) |
| `requirements.txt` / `requirements-windows.txt` | 공통 / Windows 전용 의존성 |
| `ai_usage.example.json` | AI 사용량 JSON 형식 예시 (`ai_usage.json`으로 복사해 사용, git 제외) |
| `start.ps1` | adb reverse 설정 + 서버 실행 |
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
| 테스트 | ✅ | mock 39 passed, 실기 2 passed (검토 반영 후 재실행) |

## 4. 폴백(null)으로 남은 항목

| 항목 | 상태 | 원인 / 해결 방법 |
|---|---|---|
| **CPU 온도** | `null` (N/A) | LibreHardwareMonitor·OpenHardwareMonitor 둘 다 실행 중이 아님. LHM을 **관리자 권한으로 실행**하면 30초 안에 자동으로 잡힘. LHM 연동 코드는 센서 선택 로직만 단위 테스트했고 실제 LHM으로는 검증하지 못함 |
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

## 6. 실행 방법

```powershell
# 설치(최초 1회)
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-windows.txt

# 서버 실행
.\.venv\Scripts\python server.py          # 실제 데이터, 127.0.0.1:8000
.\.venv\Scripts\python server.py --mock   # 가짜 데이터
.\start.ps1                               # adb reverse + 서버 실행

# 테스트
.\.venv\Scripts\python -m pytest -q
$env:DASHBOARD_REAL_TESTS="1"; .\.venv\Scripts\python -m pytest -q tests/test_real_hardware.py
```

## 7. 태블릿 접속 (레노버 P11)

1. 태블릿: 설정 → 태블릿 정보 → 빌드 번호 7회 탭 → 개발자 옵션 → **USB 디버깅 ON**
2. PC: Android Platform-Tools 설치(`winget install Google.PlatformTools` 또는 수동 설치 후 PATH 추가)
3. USB 연결 → 태블릿의 *USB 디버깅 허용* 승인 → `adb devices`로 확인
4. `adb reverse tcp:8000 tcp:8000`
5. 태블릿 Chrome에서 **`http://localhost:8000`** → ⛶ 버튼으로 전체화면(또는 *홈 화면에 추가*)
6. USB를 다시 꽂으면 4번을 다시 실행(`start.ps1`이 자동 처리)
