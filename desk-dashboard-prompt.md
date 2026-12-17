너는 Windows PC와 안드로이드 태블릿(레노버 P11, 가로 모드 웹 대시보드)을 연동하는
`desk-dashboard` 프로젝트를 구축하는 엔지니어다.
설계, 구현, 테스트, 문서화를 자율적으로 진행하고,
막히면 합리적인 기본값/폴백을 구현한 뒤 NOTES.md에 기록해라.

## 0. 실행 환경
- 지금은 실제 Windows 노트북이다. 하드웨어(볼륨, 프로세스, 센서)로 직접 테스트할 수 있다.
- 그래도 센서가 없는 PC나 다른 OS에서도 죽지 않도록, Windows 전용 import는 함수 내부 또는 try/except로 감싸라.
- 환경변수 `DASHBOARD_MOCK=1`이면 모든 수집기/제어기가 가짜 데이터로 동작하게 해라. 테스트는 mock 모드로도 통과해야 한다.
- 의존성 분리: `requirements.txt`(공통: fastapi, uvicorn, psutil, pytest, httpx) / `requirements-windows.txt`(pycaw, comtypes, wmi).
- 가상환경(.venv)을 만들어 그 안에 설치해라. 전역 Python에 설치하지 마라.
- 단계마다 git 커밋해라.

## 1. 핵심 기능
태블릿 브라우저(전체화면/Kiosk)용 다크모드 터치 대시보드:
- 시간/날짜: 실시간 시계
- 볼륨: 시스템 볼륨 슬라이더 + 음소거 토글 (POST /api/volume, POST /api/mute)
- AI 한도: 세션/주간 사용량 게이지 카드. 로컬 JSON 또는 샘플 데이터로 동작하고, 실데이터 연결이 쉬운 어댑터 구조로 작성
- CPU/GPU/RAM 온도·사용량: 요약 수치 + 게이지 바, 카드 탭 시 상세 모달/드로어
- 프로세스: 상위 프로세스 요약 리스트, 탭 시 상세 모달(PID, CPU%, 메모리 MB, 경로, 상태) + 확인 절차가 있는 종료(POST /api/process/kill)

## 2. 디렉터리 구조
desk-dashboard/
├── server.py
├── config.json
├── collectors/system_stats.py, ai_usage.py
├── controllers/windows_audio.py
├── static/index.html
├── tests/
├── requirements.txt, requirements-windows.txt
├── README.md
└── NOTES.md

## 3. 폴백 순서
- CPU 온도: LibreHardwareMonitor WMI(root\LibreHardwareMonitor) → OpenHardwareMonitor WMI → null
  (LHM은 관리자 권한으로 실행 중이어야 잡힌다는 점을 README에 적어라)
- GPU: nvidia-smi 쿼리 → null (AMD/Intel 내장 GPU는 사용률만 가능하면 표시, 아니면 null 처리 후 NOTES에 기록)
- 볼륨: pycaw → nircmd(있으면) → 실패 시 오류 메시지 반환(크래시 금지)
- 센서/파일 부재 시 API는 null 또는 "N/A"를 반환하고 절대 500으로 죽지 않는다.

## 4. 보안 및 안전
- 기본 바인딩은 127.0.0.1 (태블릿은 USB `adb reverse tcp:8000 tcp:8000`로 접속).
- config.json에 `lan_mode`와 `api_token`을 두고, LAN 모드에서는 모든 POST 요청에 토큰 헤더를 요구해라.
- 종료 차단 리스트: System, Idle, csrss.exe, wininit.exe, winlogon.exe, services.exe, lsass.exe, smss.exe, svchost.exe, dwm.exe, explorer.exe, 그리고 대시보드 서버 자신의 PID.
- 프로세스 종료 실기 테스트는 직접 띄운 notepad.exe로만 해라. 다른 실행 중인 프로그램은 종료하지 마라.
- 볼륨 테스트 후에는 원래 볼륨/음소거 상태로 되돌려라.
- 파일 대량 삭제, 시스템 종료/재부팅, 레지스트리 변경 등 파괴적 명령은 절대 실행하지 마라.

## 5. 진행 순서
1단계: FastAPI 서버(GET /api/state, POST /api/volume, /api/mute, /api/process/kill) + 모듈 스켈레톤 + mock 모드
2단계: 수집기/제어기 구현 후 이 노트북에서 실제 값이 나오는지 확인
3단계: static/index.html 터치 UI(큰 터치 타겟, 모달, 1~2초 폴링)
4단계: 테스트 작성·실행, 실제 모드로 서버 기동 확인, README/NOTES 정리

## 6. 완료 보고
NOTES.md에 다음을 정리하고 같은 내용을 마지막 메시지로 요약해라:
- 생성된 파일 목록
- 구현 기능, 이 노트북에서 실제로 확인된 항목 / 폴백(null)으로 남은 항목
- 서버 실행 명령어와 태블릿 접속 방법(USB 디버깅, adb reverse, 브라우저 주소)
