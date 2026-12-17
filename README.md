# desk-dashboard

책상 위 태블릿을 Windows PC의 **보조 모니터 겸 리모컨**으로 쓰는 다크모드 터치 대시보드입니다.
PC에서 돌아가는 작은 웹 서버가 CPU·GPU·메모리·프로세스 상태를 모으고, 태블릿은 브라우저로 접속해 한 화면에서 보고 조작합니다.
태블릿에 앱을 설치할 필요가 없고, 데이터는 집 안 네트워크 밖으로 나가지 않습니다.

## 소개

게임이나 작업 중에 "지금 무엇이 PC를 느리게 하는지", "볼륨·마이크·재생 상태가 어떤지"를 보려고 작업 관리자나 설정 창을 띄우는 일을 줄이려고 만들었습니다.
메인 화면을 가리지 않고, 옆에 세워 둔 태블릿에서 바로 확인하고 누를 수 있게 하는 것이 목표입니다.

**주요 기능**
- **실시간 모니터링**: CPU(코어별)·GPU(어댑터 두 개 각각)·메모리·네트워크·디스크를 1초 간격으로, 60초 추세 그래프와 함께 보여 줍니다.
- **원인 찾기**: 프로세스를 CPU·메모리·GPU·디스크를 합친 종합 부하 점수로 정렬하고, 리소스별 상세 창에서 어떤 프로그램이 얼마나 쓰는지 막대 표로 보여 줍니다.
- **태블릿 제어**: 볼륨, 마이크 음소거, 출력 장치 전환, 미디어 재생 제어, 전원 계획 전환, 화면 잠금을 터치로 합니다.
- **경고**: 온도·메모리·디스크 공간·과부하 프로세스가 기준을 넘으면 카드 테두리와 배지로 알립니다.
- **확장 슬롯**: AI 서비스 사용량, 날씨, 일정 카드를 설정했을 때만 표시합니다.

**동작 방식**

```
[Windows PC]                                          [태블릿]
 백그라운드 수집 스레드 ──▶ 스냅샷 ──▶ FastAPI 서버 ◀── 브라우저 (1.5초마다 폴링)
 (NtQuerySystemInformation, PDH GPU 카운터,           │
  nvidia-smi, pycaw, Windows 미디어 세션, powercfg)    └── 같은 Wi-Fi 또는 USB(adb reverse)
```

- 요청을 받을 때 측정하지 않고, 백그라운드 스레드가 미리 모아 둔 값을 돌려줍니다. 그래서 `/api/state` 응답은 PC 안에서 10 ms 안팎입니다.
- 화면은 프레임워크 없는 HTML 한 장이며, 그래프도 직접 그립니다.

**안전 원칙**
- 센서나 기능을 읽지 못하면 오류로 멈추지 않고 해당 칸만 "N/A"로 표시합니다.
- Wi-Fi(LAN) 모드에서는 상태를 바꾸는 모든 요청에 API 토큰이 필요합니다. 토큰은 처음 실행할 때 자동으로 만들어져 `config.json`에만 저장됩니다.
- 빠른 실행은 서버에 미리 정해 둔 항목(화면 잠금, 모니터 끄기)의 id만 받습니다. 임의의 명령어나 경로를 실행하는 기능은 없습니다.
- 전원 계획은 이미 있는 계획 사이의 전환만 하며, 계획을 만들거나 고치거나 지우지 않습니다.
- 프로세스 종료는 두 번 확인하고, 시스템 프로세스는 종료할 수 없게 막습니다.

**요구 사항**
- Windows 10/11, Python 3 (3.14.4에서 검증)
- 태블릿: 최신 크롬 계열 브라우저. 2000×1200 가로 화면 기준으로 스크롤 없이 맞췄습니다(레노버 P11에서 사용).
- 선택: CPU 온도는 [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor), NVIDIA GPU 전력·온도는 드라이버에 포함된 `nvidia-smi`
- 실제 하드웨어 없이 `--mock`(가짜 데이터) 모드로도 화면과 API를 확인할 수 있습니다.

**빠른 시작**

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-windows.txt
.\.venv\Scripts\python server.py          # 실제 PC 데이터, Wi-Fi 모드
.\.venv\Scripts\python server.py --mock   # 가짜 데이터로 화면만 확인
```

서버가 시작될 때 터미널에 태블릿에서 열 주소(토큰 포함)가 출력됩니다. 방화벽 허용과 USB 접속 방법은 아래 3장과 4장을 참고하세요.

## 화면 구성

PC에서 FastAPI 서버가 돌고, 태블릿 브라우저는 **같은 Wi-Fi**로 `http://<노트북IP>:8000`에 접속합니다(기본, LAN 모드).
USB(`adb reverse`) 접속도 지원합니다.

| 카드 | 내용 |
|---|---|
| 시계 | 시계·날짜, 연결 상태, 배터리, 경고 배지, 날씨·일정 위젯(설정했을 때만) |
| 미디어 | 재생 중인 곡·앱, 이전/재생·일시정지/다음 (Windows 미디어 세션, 없으면 미디어 키) |
| AI 사용량 | 작업 표시줄 위젯(ai-usage-widget)이 있으면 Claude·ChatGPT·Antigravity 한도별 사용률 막대와 리셋까지 남은 시간. 없으면 세션/주간 링 게이지 |
| 오디오 | 볼륨 슬라이더·±5·음소거, 마이크 음소거(상태 크게 표시), 출력 장치 전환 |
| 제어 | 전원 계획 전환(기존 계획만), 빠른 실행(화면 잠금·모니터 끄기, 두 번 눌러 실행) |
| CPU | 사용률, 60초 추세선, 코어별 막대, 온도 |
| GPU | RTX 5060 / 780M 두 줄: 사용률, 60초 추세선, VRAM, 전력, 온도 |
| 메모리 | 사용량, 60초 추세선, 여유·스왑 막대 |
| 네트워크·디스크 | 받기/보내기 속도와 60초 추세선, 디스크 읽기·쓰기 속도, C: 남은 공간 |
| 프로세스 | 종합 부하·CPU·메모리·GPU·디스크 정렬 탭, 원인 배지, 앱별 묶기. 탭하면 상세(60초 차트) + 2단계 종료 |

CPU·GPU·메모리 카드를 누르면 **리소스별 상세** 창이 열립니다: 전체 프로세스를 값 내림차순 막대 표로,
위에는 60초 차트(손가락으로 짚으면 그 시점 값), 아래에는 *나머지 합계* 행. GPU는 어댑터별 탭, 행을 누르면 프로세스 상세로 갑니다.
CPU·GPU 온도, 메모리, C: 공간, 한 프로세스의 CPU 과부하가 기준을 넘으면 해당 카드 테두리가 빨갛게 바뀌고 위쪽에 경고 배지가 뜹니다(누르면 원인으로 이동).

## 1. 설치 (PC, 최초 1회)

PowerShell에서 프로젝트 폴더로 이동한 뒤:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-windows.txt   # Windows (pycaw, comtypes, wmi 포함)
# 다른 OS/센서 없는 PC: .\.venv\Scripts\python -m pip install -r requirements.txt
```

## 2. 서버 실행

```powershell
.\start.ps1                               # 기본: LAN(Wi-Fi) 모드. 콘솔에 태블릿 접속 주소가 출력됨
.\.venv\Scripts\python server.py          # 위와 같음
.\.venv\Scripts\python server.py --mock   # 가짜 데이터 (DASHBOARD_MOCK=1 과 같음)
.\.venv\Scripts\python server.py --local  # LAN 끄기: 127.0.0.1 전용(USB adb reverse용)
```

- 설정 파일: 처음 실행하면 커밋된 기본값 `config.example.json`을 복사해 **`config.json`**을 만듭니다.
  `config.json`에는 토큰이 들어가므로 git에서 제외되어 있습니다. 설정은 이 파일에서 바꾸세요.
- LAN 모드에서 `api_token`이 비어 있으면 **처음 실행할 때 토큰을 자동 생성해 `config.json`에 저장**합니다.
  이후 실행에서는 저장된 토큰을 그대로 씁니다.
- 시작하면 콘솔에 다음이 출력됩니다.
  ```
  노트북 LAN IP:
    192.168.0.23    Wi-Fi ← 기본
  태블릿에서 처음 한 번 이 주소로 접속하세요 (토큰이 브라우저에 저장됨):
    http://192.168.0.23:8000/?token=…
  ```
  네트워크가 공용(Public)이거나 8000 포트 허용 규칙이 없으면 ⚠ 경고도 함께 나옵니다(읽기만 하고 아무것도 바꾸지 않음).
  점검을 건너뛰려면 `--no-firewall-check`.
- PC 브라우저에서는 `http://127.0.0.1:8000` 으로 바로 확인할 수 있습니다.

## 3. 태블릿 접속 (Wi-Fi, 기본)

1. 노트북과 태블릿을 **같은 Wi-Fi**에 연결합니다(게스트 Wi-Fi는 기기끼리 통신이 막혀 있는 경우가 많습니다).
2. 노트북에서 서버를 실행하고, 콘솔에 나온 **`http://<노트북IP>:8000/?token=…`** 주소를 태블릿 Chrome에 입력합니다.
   토큰은 태블릿 브라우저(localStorage)에 저장되고 주소창에서는 자동으로 지워집니다.
   이후 볼륨·음소거·종료 같은 POST 요청에는 `X-API-Token` 헤더로 자동으로 붙습니다.
3. 다음부터는 `http://<노트북IP>:8000/` 만 열면 됩니다. Chrome 메뉴 → *홈 화면에 추가*로 아이콘을 만들어 두면 편합니다.
4. 토큰이 없거나 틀리면 화면 위에 *토큰 없음 · 입력* 배지가 뜨고, 누르면 토큰을 직접 입력할 수 있습니다
   (`LAN` 배지를 눌러도 같은 창이 열립니다).
5. 연결이 끊기면(노트북 절전, Wi-Fi 끊김, 서버 종료) 화면 위에 빨간 배너와 마지막 갱신 시각이 표시되고 카드가 흐려집니다.
   1–5초 간격으로 자동 재연결하며, 태블릿 Wi-Fi가 다시 잡히면 즉시 재시도합니다. *지금 재시도* 버튼도 있습니다.

### 3-1. Windows 방화벽 허용 (개인 네트워크 프로필만, TCP 8000)

> 아래 명령은 **관리자 권한 PowerShell**에서 직접 실행하세요. 대시보드는 방화벽 설정을 바꾸지 않습니다.

```powershell
# 1) 현재 연결된 네트워크의 프로필 확인 (NetworkCategory가 Private여야 아래 규칙이 적용됨)
Get-NetConnectionProfile | Select-Object Name, InterfaceAlias, NetworkCategory

# 2) 집 Wi-Fi가 Public이면 개인(Private)으로 변경  ("Wi-Fi"는 1)에서 본 InterfaceAlias로 바꾸기)
Set-NetConnectionProfile -InterfaceAlias "Wi-Fi" -NetworkCategory Private

# 3) TCP 8000 인바운드 허용: 개인 프로필만, 같은 서브넷(공유기 안쪽)에서 오는 연결만
New-NetFirewallRule -DisplayName "desk-dashboard (TCP 8000, Private)" -Direction Inbound -Action Allow `
  -Protocol TCP -LocalPort 8000 -Profile Private -RemoteAddress LocalSubnet

# 확인 / 삭제
Get-NetFirewallRule -DisplayName "desk-dashboard*" | Format-Table DisplayName, Enabled, Profile, Action
Remove-NetFirewallRule -DisplayName "desk-dashboard (TCP 8000, Private)"
```

같은 일을 `netsh`로 할 수도 있습니다(관리자 명령 프롬프트):

```bat
netsh advfirewall firewall add rule name="desk-dashboard (TCP 8000, Private)" dir=in action=allow protocol=TCP localport=8000 profile=private remoteip=localsubnet
```

- 2)는 GUI로도 할 수 있습니다: 설정 → 네트워크 및 인터넷 → Wi-Fi → (연결된 네트워크) 속성 → 네트워크 프로필 유형 → *개인 네트워크*.
  카페·학교 등 공용 Wi-Fi는 Public 그대로 두세요. 이 규칙은 Private에서만 동작하므로 그런 곳에서는 태블릿이 접속하지 못합니다(의도한 동작).
- 서버를 처음 0.0.0.0으로 띄우면 Windows가 *python.exe 허용* 창을 띄울 수 있습니다. *개인 네트워크*만 체크하고 허용하세요.
  이 창에서 *취소*를 누르면 python.exe **차단** 규칙이 생길 수 있고, 차단 규칙은 위의 허용 규칙보다 우선합니다. 접속이 안 되면 확인:
  ```powershell
  Get-NetFirewallRule -Direction Inbound | Where-Object { $_.DisplayName -like "*python*" } |
    Format-Table DisplayName, Action, Profile, Enabled
  ```
  `Action`이 `Block`인 항목이 있으면 *Windows Defender 방화벽 → 고급 설정 → 인바운드 규칙*에서 해당 규칙을 사용 안 함으로 바꾸세요.

### 3-2. 노트북 IP 고정 (공유기 DHCP 주소 예약)

노트북 IP가 바뀌면 태블릿의 주소(홈 화면 아이콘)도 바꿔야 하므로, **공유기에서 노트북에 항상 같은 IP를 주도록 예약**해 두는 것을 권장합니다.
Windows에서 IP를 수동으로 고정하는 방법은 공유기의 할당 범위와 충돌할 수 있어 권장하지 않습니다.

1. 노트북 Wi-Fi의 MAC 주소와 현재 IP, 공유기 주소(기본 게이트웨이) 확인:
   ```powershell
   Get-NetAdapter -Name "Wi-Fi" | Select-Object Name, MacAddress, Status
   Get-NetIPConfiguration -InterfaceAlias "Wi-Fi" | Select-Object IPv4Address, IPv4DefaultGateway
   ```
2. **임의 하드웨어 주소(랜덤 MAC) 끄기**: 설정 → 네트워크 및 인터넷 → Wi-Fi → (연결된 네트워크) 속성 → *임의 하드웨어 주소* → 끔.
   켜져 있으면 MAC이 바뀌어 예약이 적용되지 않을 수 있습니다. 끈 뒤 1번의 MAC 주소를 다시 확인하세요.
3. 브라우저에서 기본 게이트웨이 주소(예: `http://192.168.0.1`)로 공유기 관리 페이지에 로그인합니다.
4. *DHCP 고정 할당*, *주소 예약*, *고정 IP 할당* 같은 메뉴에서 노트북 MAC 주소와 원하는 IP(현재 IP 그대로가 가장 간단)를 등록합니다.
   - 예: ipTIME → 관리 도구 → 고급 설정 → 네트워크 관리 → DHCP 서버 설정 → 사용 중인 IP 목록에서 노트북 선택 → 등록.
   - 통신사 공유기는 메뉴 이름이 다르니 *DHCP* 항목을 찾아보세요.
5. 노트북 Wi-Fi를 껐다 켜고(또는 `ipconfig /renew`) 서버 콘솔에 같은 IP가 나오는지 확인합니다.

### 3-3. 화면 꺼짐 방지

화면 꺼짐 방지(Wake Lock)는 브라우저 보안 정책상 HTTPS나 `localhost`에서만 동작하므로, Wi-Fi(`http://192.168…`) 접속에서는 켜지지 않습니다.
대신 태블릿에서 다음 중 하나를 쓰세요.

- 설정 → 디스플레이 → *화면 자동 꺼짐*을 가장 길게.
- 충전기에 꽂아 두고 쓸 때: 개발자 옵션 → *충전 중 화면 켜짐 상태 유지*.

## 4. 태블릿 접속 (USB, 선택)

Wi-Fi 대신 USB로 쓰려면 `.\start.ps1 -Usb` 로 실행합니다(`--local` + `adb reverse`).

1. 태블릿: 설정 → 태블릿 정보 → *빌드 번호* 7회 탭 → 개발자 옵션 → *USB 디버깅* ON.
2. PC: [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools) 설치(또는 `winget install Google.PlatformTools`).
3. USB 연결 → 태블릿의 *USB 디버깅 허용* 승인 → `adb devices`로 확인.
4. `adb reverse tcp:8000 tcp:8000` 후 태블릿 Chrome에서 **`http://localhost:8000`** (USB 모드는 토큰 불필요, Wake Lock 동작).

## 보안 메모

- LAN 모드에서 **모든 POST 요청은 토큰이 필요**합니다(토큰 비교는 상수 시간). 조회(GET)는 토큰 없이 가능하므로
  프로세스 이름·경로가 같은 네트워크에 보일 수 있습니다. 신뢰하는 집 네트워크에서만 쓰고, 방화벽 규칙은 위처럼 Private + LocalSubnet으로 제한하세요.
- 토큰 교체: `config.json`의 `api_token`을 `""`로 비우고 서버를 다시 시작하면 새 토큰이 생성됩니다. 태블릿은 새 `?token=` 주소로 한 번 다시 접속하세요.
- 토큰은 `config.json`(git 제외)에만 저장됩니다. 환경변수 `DASHBOARD_API_TOKEN`으로 주면 파일에 쓰지 않습니다.

환경변수로 설정을 덮어쓸 수 있습니다: `DASHBOARD_MOCK`, `DASHBOARD_LAN_MODE`, `DASHBOARD_API_TOKEN`, `DASHBOARD_PORT`, `DASHBOARD_CONFIG`.

## 5. CPU 온도 표시 (LibreHardwareMonitor)

Windows는 CPU 온도를 표준 API로 주지 않으므로 다음 순서로 찾고, 모두 실패하면 `N/A`로 표시합니다.

1. LibreHardwareMonitor WMI (`root\LibreHardwareMonitor`)
2. OpenHardwareMonitor WMI (`root\OpenHardwareMonitor`)
3. **LibreHardwareMonitor 웹 서버** (`http://127.0.0.1:8085/data.json`, `config.json`의 `sampler.lhm_http_url`)
4. 없음 → `null`

최신 LibreHardwareMonitor는 관리자 권한으로 실행해도 WMI 네임스페이스가 생기지 않는 경우가 있습니다(이 노트북에서 확인).
그래서 **3번 웹 서버 방식을 권장**합니다.

1. [LibreHardwareMonitor 릴리스](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases)를 받아 압축을 풉니다.
2. `LibreHardwareMonitor.exe` → 우클릭 → **관리자 권한으로 실행**합니다. 센서 드라이버를 쓰려면 관리자 권한이 필요하며, 권한이 없으면 CPU 온도가 비어 있습니다.
3. LHM 창에서 **Options → Remote Web Server → Run**을 체크합니다(기본 포트 8085).
   - 같은 메뉴의 포트/IP 설정에서 IP를 **127.0.0.1**로 두면 노트북 안에서만 열립니다. 0.0.0.0으로 두면 같은 네트워크에 센서 정보가 공개되니 피하세요.
   - 확인: PC 브라우저에서 `http://127.0.0.1:8085/data.json`을 열어 JSON이 보이면 성공입니다.
4. 부팅할 때마다 자동으로 켜지게 하려면 **Options → Run On Windows Startup**, **Start Minimized**, **Minimize To Tray**를 켭니다.
   LHM은 설정을 기억하므로 웹 서버도 다시 켜집니다.
5. 대시보드 서버는 30초마다 다시 탐색하므로 재시작할 필요가 없습니다. CPU 카드의 상세 화면에서 *온도 소스*가 `LibreHardwareMonitor (웹 서버)`로 바뀌면 됩니다.

문제 해결:
- 웹 서버는 켜졌는데 CPU 온도만 비어 있으면 LHM이 관리자 권한으로 실행되지 않은 것입니다. LHM 창에 CPU 항목 아래 *Temperatures*가 보이는지 확인하세요.
- LHM의 센서 드라이버를 백신이 차단하면 온도를 읽지 못합니다. 최신 버전은 PawnIO 드라이버를 쓰니 LHM을 최신 버전으로 업데이트하세요.
- 포트를 바꿨다면 `config.json`의 `sampler.lhm_http_url`도 같이 바꾸세요.

GPU는 `nvidia-smi`(NVIDIA)와 Windows GPU 성능 카운터(AMD/Intel 내장 GPU 사용률)로 읽습니다.
내장 GPU 온도는 LibreHardwareMonitor가 동작할 때만 표시됩니다.

## 6. AI 사용량 연결

### 6-0. 작업 표시줄 위젯과 연결 (권장)

[ai-usage-widget](https://github.com/starhead0327/ai-usage-widget)을 설치해 두면, 대시보드가 위젯이 10분마다 갱신하는
`%LOCALAPPDATA%\ai-usage-widget\usage.json`을 **읽기만** 해서 AI 카드에 보여 줍니다. 따로 설정할 것은 없습니다.

- 로그인·CLI 실행은 위젯이 하고, 대시보드는 파일만 읽습니다.
- 위젯 설정 창에서 고른 서비스와 요금제 이름을 그대로 따릅니다.
- 표시 규칙은 위젯과 같습니다: 사용률 70% 이상 노란색, 90% 이상 빨간색, 리셋 시각이 지난 값은 숨김, 모델별 추가 한도(예: Fable)는 쓰기 시작했을 때만 표시.
- 파일 갱신이 15분 넘게 없으면 카드에 *갱신 지연* 배지가 붙습니다.
- 서비스 이름 앞의 로고는 `static/logos/`에 있으며 위젯과 같은 파일입니다. 각 로고의 상표권은 해당 회사에 있고, 서비스를 구분하는 표시로만 씁니다.
- 위치를 바꿨다면 `config.json`의 `ai_usage.widget.path`에 `usage.json` 경로를 적습니다. 끄려면 `ai_usage.widget.enabled = false`.

위젯 파일이 없으면 아래의 기존 방식으로 동작합니다.

### 6-0-1. 직접 JSON 파일로 연결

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

### 6-1. 서비스별 AI 슬롯 (기본 비활성)

`config.json`의 `ai_usage.providers`에서 켠 서비스만 표시합니다. 모두 같은 형식의 **로컬 JSON 파일**만 읽습니다
(외부 서비스 로그인·스크래핑은 하지 않습니다).

```json
"ai_usage": { "providers": {
  "claude":      { "enabled": true,  "path": "ai_usage_claude.json" },
  "chatgpt":     { "enabled": false, "path": "ai_usage_chatgpt.json" },
  "gemini":      { "enabled": false, "path": "ai_usage_gemini.json" },
  "antigravity": { "enabled": false, "path": "ai_usage_antigravity.json" }
} }
```

파일 형식은 위 `ai_usage.json`과 같습니다. `ai_usage_*.json`은 git에서 제외됩니다.

### 6-2. 날씨·일정 위젯 (키·주소가 없으면 카드 숨김)

비밀값은 프로젝트 폴더의 `.env`에 두세요(git 제외). 서버가 시작할 때 읽습니다.

```dotenv
OPENWEATHER_API_KEY=발급받은_키           # https://openweathermap.org 무료 키
DASHBOARD_CALENDAR_ICS_URL=https://...    # 구글 캘린더 설정 → '비공개 주소(iCal 형식)'
```

위치는 `config.json`의 `widgets.weather.city`(예: `"Seoul"`) 또는 `lat`/`lon`으로 지정합니다.
날씨는 15분, 일정은 10분마다 별도 스레드가 갱신합니다. 반복 일정(RRULE)은 첫 회차만 보입니다.

## 7. 태블릿 제어

| 기능 | 동작 | 폴백·제한 |
|---|---|---|
| 미디어 | Windows 미디어 세션(winrt)으로 곡 정보·제어 | 세션이 없거나 winrt가 없으면 미디어 키 입력(상태는 표시 못 함) |
| 마이크 | 기본 녹음 장치 음소거 토글 | pycaw 필요 |
| 출력 장치 | 활성 출력 장치 중 하나를 기본 장치(콘솔·멀티미디어)로 | 통화용 기본 장치는 바꾸지 않음 |
| 전원 계획 | `powercfg /list`에 있는 계획 사이 전환만 | 계획 생성·삭제·수정 기능 없음 |
| 빠른 실행 | `config.json` `quick_actions`의 항목 id만 실행 | 항목은 내장 동작(`lock_workstation`, `monitor_off`)에만 연결. 명령어·경로를 받는 경로 없음 |

```json
"quick_actions": [
  { "id": "lock",        "label": "화면 잠금",   "action": "lock_workstation" },
  { "id": "monitor_off", "label": "모니터 끄기", "action": "monitor_off" }
]
```

새 동작이 필요하면 `controllers/quick_actions.py`의 `BUILTINS`에 코드로 추가합니다.

## 7-1. 프로세스 종료 안전장치

- UI: *프로세스 종료…* → *종료 확인* 2단계.
- 서버: `confirm: true` + 현재 이름과 일치하는 `name`이 있어야 하고(PID 재사용 방지),
  다음은 항상 거부합니다: `System`, `Idle`, `csrss.exe`, `wininit.exe`, `winlogon.exe`, `services.exe`,
  `lsass.exe`, `smss.exe`, `svchost.exe`, `dwm.exe`, `explorer.exe`, PID 0/4, 대시보드 서버 자신(및 venv 런처).
  `config.json`에서 차단 목록을 줄여도 이 필수 항목은 빠지지 않습니다.

## 8. API

| 메서드 | 경로 | 본문 | 설명 |
|---|---|---|---|
| GET | `/api/state?proc_sort=load&proc_group=true&proc_limit=12` | – | 전체 상태(센서 없으면 `null`, 오류는 `errors`). 정렬: `load`/`cpu`/`memory`/`gpu`/`disk` |
| GET | `/api/breakdown/{cpu\|gpu\|ram}?group=true&gpu=<luid>` | – | 리소스별 전체 프로세스 + 나머지 합계 + 60초 추세 (모달이 열려 있을 때만 호출) |
| POST | `/api/mic/mute` | `{"muted": true/false}` 또는 생략(토글) | 마이크 음소거 |
| POST | `/api/audio/output` | `{"id": "<장치 id>"}` | 기본 출력 장치 전환 |
| POST | `/api/media` | `{"action": "play_pause"\|"next"\|"prev"}` | 미디어 제어 |
| POST | `/api/power/plan` | `{"guid": "<GUID>"}` | 전원 계획 전환 |
| POST | `/api/quick/{id}` | – | 빠른 실행(등록된 id만) |
| POST | `/api/volume` | `{"level": 0-100}` | 볼륨 설정 |
| POST | `/api/mute` | `{"muted": true/false}` 또는 생략(토글) | 음소거 |
| GET | `/api/process/{pid}` | – | 프로세스 상세 + `killable`, `block_reason` |
| POST | `/api/process/kill` | `{"pid": 1234, "name": "notepad.exe", "confirm": true}` | 종료 |
| GET | `/api/health` | – | 헬스 체크 |

LAN 모드에서 모든 POST는 `X-API-Token` 헤더가 필요합니다.
오류 응답: 400(확인 누락·형식) / 401(LAN 토큰) / 403(차단·권한) / 404(없음·미등록 id) / 409(이름 불일치) / 422(값 범위) / 503(장치 없음). 500으로 죽지 않습니다.

## 9. 테스트

```powershell
.\.venv\Scripts\python -m pytest -q                       # mock 모드, 어느 PC에서나
$env:DASHBOARD_REAL_TESTS="1"; .\.venv\Scripts\python -m pytest -q tests/test_real_hardware.py
```

실기 테스트는 볼륨·마이크·출력 장치·전원 계획을 바꿨다가 **원래 상태로 되돌리고**, 미디어는 재생 중일 때만 일시정지→재개로 왕복합니다.
프로세스 종료는 **테스트가 직접 띄운 notepad.exe만** 대상으로 하고, 빠른 실행(화면 잠금 등)은 실기에서 실행하지 않습니다.

## 10. 설정 (`config.json`, 기본값은 `config.example.json`)

| 키 | 기본값 | 설명 |
|---|---|---|
| `host` / `port` | `127.0.0.1` / `8000` | 바인딩 |
| `lan_mode`, `lan_host`, `api_token` | `true`, `0.0.0.0`, 자동 생성 | LAN 모드(기본). `--local`로 끔 |
| `poll_interval_ms` | `1500` | 태블릿 폴링 주기(1000–5000) |
| `sampler.fast_interval_s` / `slow_interval_s` | `1.0` / `3.0` | CPU·RAM·프로세스 / GPU·온도 수집 주기 |
| `gpu.nvidia_smi`, `gpu.windows_counters` | `true` | GPU 소스 켜기/끄기 |
| `audio.nircmd_path` | `""` | pycaw 실패 시 쓸 nircmd 경로(없으면 PATH 검색) |
| `process.top_n`, `process.kill_blocklist` | `8`, … | 목록 개수, 추가 차단 항목 |
| `ai_usage.*` | `file`, `ai_usage.json` | AI 사용량 어댑터 |
| `disk_path` | `C:\\` | 남은 공간을 표시할 드라이브 |
| `load_score.weights` | cpu 0.4, memory 0.2, gpu 0.3, disk 0.1 | 종합 부하 가중치(합이 1이 되게 자동 정규화) |
| `load_score.smooth_seconds`, `disk_ref_mbps`, `badges` | `5`, `50`, … | 이동평균 구간, 디스크 100% 기준, 원인 배지 기준 |
| `alerts.*` | CPU·GPU 85℃, RAM 90%, C: 10% 미만, 프로세스 CPU 50% 30초 | 경고 기준(`enabled: false`로 끔) |
| `quick_actions` | 화면 잠금, 모니터 끄기 | 빠른 실행 항목(7절) |
| `ai_usage.providers.*` | 모두 `enabled: false` | 서비스별 AI 슬롯(6-1절) |
| `widgets.weather`, `widgets.calendar` | 키·주소 없음 → 숨김 | 날씨·일정(6-2절) |
