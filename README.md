# desk-dashboard

책상 위 태블릿을 Windows PC의 **보조 모니터 겸 리모컨**으로 쓰는 다크모드 터치 대시보드입니다.
PC에서 돌아가는 작은 웹 서버가 CPU·GPU·메모리·프로세스 상태를 모으고, 태블릿은 브라우저로 접속해 한 화면에서 보고 조작합니다.
태블릿에 앱을 설치할 필요가 없고, 데이터는 집 안 네트워크 밖으로 나가지 않습니다(직접 연결한 구글·Anthropic 기능만 예외, [11-5](#11-5-외부로-나가는-데이터)).

## 소개

게임이나 작업 중에 "지금 무엇이 PC를 느리게 하는지", "볼륨·마이크·재생 상태가 어떤지"를 보려고 작업 관리자나 설정 창을 띄우는 일을 줄이려고 만들었습니다.
메인 화면을 가리지 않고, 옆에 세워 둔 태블릿에서 바로 확인하고 누를 수 있게 하는 것이 목표입니다.

**주요 기능**
- **실시간 모니터링**: CPU(코어별)·GPU(어댑터 두 개 각각)·메모리·네트워크·디스크를 1초 간격으로, 60초 추세 그래프와 함께 보여 줍니다.
- **원인 찾기**: 프로세스를 CPU·메모리·GPU·디스크를 합친 종합 부하 점수로 정렬하고, 리소스별 상세 창에서 어떤 프로그램이 얼마나 쓰는지 막대 표로 보여 줍니다.
- **태블릿 제어**: 볼륨, 마이크 음소거, 출력 장치 전환, 미디어 재생 제어(앨범 커버 표시), 빠른 실행(화면 잠금·모니터 끄기·작업 관리자 등)을 터치로 합니다.
- **경고**: 온도·메모리·디스크 공간·과부하 프로세스가 기준을 넘으면 카드 테두리와 배지로 알립니다.
- **확장 슬롯**: AI 서비스 사용량, 날씨, 일정 카드를 설정했을 때만 표시합니다.
- **스와이프 페이지(v3)**: 시스템 → 일정·할 일(구글 캘린더·Tasks) → 작업(Claude Code 현황 + 작업 재진입) → 카카오톡 → 펜 패드. 좌우로 밀거나 ←/→ 키, 아래 점을 눌러 넘깁니다. 노트북에서는 마우스로 끌거나 화면 좌우 가장자리 ‹ › 버튼을 씁니다. 넘겨 볼 페이지는 기기마다 위 막대 **페이지**에서 고릅니다(11장).

**동작 방식**

```
[Windows PC]                                          [태블릿]
 백그라운드 수집 스레드 ──▶ 스냅샷 ──▶ FastAPI 서버 ◀── 브라우저 (1.5초마다 폴링)
 (NtQuerySystemInformation, PDH GPU 카운터,           │
  nvidia-smi, pycaw, Windows 미디어 세션)              └── 같은 Wi-Fi 또는 USB(adb reverse)
```

- 요청을 받을 때 측정하지 않고, 백그라운드 스레드가 미리 모아 둔 값을 돌려줍니다. 그래서 `/api/state` 응답은 PC 안에서 10 ms 안팎입니다.
- 화면은 프레임워크 없는 HTML 한 장이며, 그래프도 직접 그립니다.

**안전 원칙**
- 센서나 기능을 읽지 못하면 오류로 멈추지 않고 해당 칸만 "N/A"로 표시합니다.
- Wi-Fi(LAN) 모드에서는 다른 기기(태블릿)가 보내는 상태 변경 요청에 API 토큰이 필요합니다. 토큰은 처음 실행할 때 자동으로 만들어져 `config.json`에만 저장됩니다. PC 자신에서 `http://localhost:8000`으로 연 화면은 토큰 없이 씁니다.
- 빠른 실행은 서버에 미리 정해 둔 항목의 id만 받습니다. 임의의 명령어나 경로를 실행하는 기능은 없습니다.
- 앱 아이콘은 이 PC의 실행 파일에서만 뽑고, 외부 사이트에서 로고를 받아오지 않습니다.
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

AI 코딩 도우미(Claude 등)에게 설치를 맡길 때는 [CLAUDE_SETUP.md](CLAUDE_SETUP.md)를 먼저 읽게 하세요. 설치 순서와 사람이 직접 할 일(로그인·방화벽 등)이 정리되어 있습니다.

친구에게 링크를 주기 전에 깨끗한 Windows에서 설치가 되는지 보고 싶으면 [docs/clean-install/checklist.md](docs/clean-install/checklist.md)를 따라 하세요(Pro는 Windows Sandbox, Home은 새 로컬 사용자 계정).

## 화면 구성

PC에서 FastAPI 서버가 돌고, 태블릿 브라우저는 **같은 Wi-Fi**로 `http://<노트북IP>:8000`에 접속합니다(기본, LAN 모드).
USB(`adb reverse`) 접속도 지원합니다.

| 카드 | 내용 |
|---|---|
| 상단 띠 | 왼쪽 큰 시계·날짜, 가운데 지금 날씨 + 12시간 예보(기온 곡선·아이콘·강수 확률 30% 이상, 칸을 누르면 그 시각 상세 6초), 오른쪽 연결 상태·MOCK·LAN·토큰·경고 배지, 다음 일정, 배터리, 전체화면. 세로 화면에서는 예보가 아래 줄로 내려감 |
| 미디어 | 커버 자리를 모양별로 따로 잡음: 앨범 커버는 정사각형, 영상 썸네일(가로가 세로의 1.3배 넘음)은 16:9. 글자는 그 오른쪽 칸에만 있어 겹치지 않음. 곡·앱, 이전/재생·일시정지/다음. 커버가 없으면 재생 앱 아이콘 |
| 빠른 실행 | 화면 잠금·모니터 끄기(×2: 두 번 눌러 실행), 작업 관리자, 파일 탐색기, 바탕화면 보기, 화면 캡처 |
| AI 사용량 | 작업 표시줄 위젯(ai-usage-widget)이 있으면 Claude·ChatGPT·Antigravity 한도별 사용률 막대와 리셋까지 남은 시간. 없으면 세션/주간 링 게이지 |
| 오디오(한 줄) | 음소거, 볼륨 슬라이더, −/+, 마이크 켜기·끄기, 출력 장치 칩(누르면 장치 목록) |
| CPU | 사용률, 60초 추세선(카드의 약 1/3), 코어별 막대, 온도, 상위 사용 앱 2개 |
| GPU | 첫 GPU(주 GPU)를 크게: 사용률, 추세선, VRAM, 전력, 온도, 상위 사용 앱 2개. 두 번째 GPU(보통 내장 그래픽)는 카드 아래 한 줄(사용률·온도). 이름은 실제 어댑터 이름에서 제조사 접두어만 뗀 것, 누르면 각 GPU 상세 |
| 메모리 | 사용량, 작은 60초 추세선, 여유·스왑 막대, 메모리 상위 앱 3개 |
| 네트워크·디스크 | 한 칸에 위아래로. 위: 지금 쓰는 연결이 Wi-Fi인지 이더넷인지(아이콘·칩)와 받기/보내기 속도(그 연결만, Hamachi·WSL 같은 가상 어댑터 제외). 연결 속도·어댑터 이름은 칩을 길게 누르면. 아래: 고정 드라이브(C:, D: …)마다 남은 용량·막대, 디스크 읽기·쓰기 속도. 여유가 기준 미만인 드라이브는 빨간색 |
| AI 사용량 | 서비스마다 많이 쓴 한도 2개만(나머지는 `+1`처럼 표시). 카드를 누르면 모든 한도 |
| 프로세스 | 앱 아이콘(없으면 이름 첫 글자 배지), 종합 부하·CPU·메모리·GPU·디스크 정렬 탭, 원인 배지, 앱별 묶기. 탭하면 상세(60초 차트) + 2단계 종료 |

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

### 2-1. Windows 로그인 시 자동 실행

```powershell
.\autostart.ps1            # 시작프로그램 폴더에 바로가기 등록 + 지금 바로 서버를 창 없이 실행
.\autostart.ps1 -Status    # 등록 여부, 서버 실행 여부, 로그 위치 확인
.\autostart.ps1 -Remove    # 자동 실행 해제 (실행 중인 서버는 그대로 둠)
```

- 바로가기 하나(`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\desk-dashboard.lnk`)만 만듭니다.
  관리자 권한, 레지스트리, 작업 스케줄러는 쓰지 않습니다. 작업 관리자 → 시작 앱에서도 끌 수 있습니다.
- 서버는 콘솔 창 없이 LAN 모드로 실행되고, 포트 8000이 이미 사용 중이면 새로 켜지 않습니다.
- 로그: `%LOCALAPPDATA%\desk-dashboard\server.log`(서버 로그), `server.out.log`(시작 메시지와 태블릿 접속 주소).
  이전 실행의 로그는 `.1`로 한 번 보관합니다.
- 서버를 끄려면 작업 관리자에서 `python.exe`(명령줄에 `server.py`)를 종료합니다. 다음 로그인 때 다시 켜집니다.

## 3. 태블릿 접속 (Wi-Fi, 기본)

1. 노트북과 태블릿을 **같은 Wi-Fi**에 연결합니다(게스트 Wi-Fi는 기기끼리 통신이 막혀 있는 경우가 많습니다).
2. **가장 쉬운 방법(QR):** 노트북에서 `http://localhost:8000`을 열고 상단 바의 **태블릿 연결**을 누릅니다.
   뜨는 QR을 태블릿 카메라로 찍어 링크를 열면 주소와 토큰이 한 번에 들어갑니다.
   QR에는 지금 노트북의 LAN 주소가 들어가므로, IP가 바뀌었을 때도 QR만 다시 찍으면 됩니다.
   이 버튼과 `/api/pair`는 노트북 자신(localhost)에서 연 화면에만 열리고, LAN에서는 토큰이 맞아도 403입니다.
   QR 대신 콘솔에 나온 **`http://<노트북IP>:8000/?token=…`** 주소를 태블릿 Chrome에 직접 입력해도 됩니다.
   토큰은 태블릿 브라우저(localStorage)에 저장되고 주소창에서는 자동으로 지워집니다.
   브라우저는 주소(IP)마다 저장소가 따로라서, 노트북 IP가 바뀌면 토큰을 한 번 다시 넣어야 합니다.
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

- LAN 모드에서 **다른 기기가 보내는 모든 POST 요청은 토큰이 필요**합니다(토큰 비교는 상수 시간).
  PC 자신에서 `http://localhost:8000`(또는 `127.0.0.1`)으로 연 화면은 토큰 없이 제어·조회할 수 있습니다.
  이때 접속 주소뿐 아니라 `Host` 머리글도 localhost여야 해서, 악성 웹페이지가 DNS 재바인딩으로 들어오는 경우는 면제되지 않습니다.
  다른 출처(Origin)에서 온 POST는 localhost여도 거부합니다.
  주의: 이 PC에서 ngrok 같은 터널·역방향 프록시를 `Host`를 localhost로 바꿔 쓰게 돌리면 바깥 요청도 이 PC 요청으로 보여 토큰 없이 통과합니다. 그런 도구로 대시보드를 외부에 열지 마세요.
- 태블릿 등에서 토큰 없이 열면 상단 바에 *토큰 필요 · 입력* 배지가, 다른 페이지에는 왼쪽 아래 *토큰 입력 필요* 버튼이 뜹니다.
  눌러서 `config.json`의 `api_token` 값을 붙여 넣으면 서버에 맞는지 확인한 뒤 이 브라우저에 기억합니다.
- 기본 조회(GET `/api/state` 등)는 토큰 없이 가능하므로
  프로세스 이름·경로가 같은 네트워크에 보일 수 있습니다. 신뢰하는 집 네트워크에서만 쓰고, 방화벽 규칙은 위처럼 Private + LocalSubnet으로 제한하세요.
- **암호화 없음(평문 HTTP)**: 태블릿과 PC 사이는 `http://`라서 토큰(`X-API-Token` 머리글, 처음 연결 주소의 `?token=`)과 화면 데이터(카톡 화면·일정 등)가
  같은 Wi-Fi에서 암호화되지 않고 오갑니다. 같은 네트워크에서 패킷을 엿볼 수 있는 사람(공유기 관리자, 같은 Wi-Fi의 악성 기기)은 토큰을 가로채
  버튼·카톡 조작·전원 끄기(10초 카운트다운)를 할 수 있습니다. **비밀번호가 걸린 집 Wi-Fi에서만** 쓰고, 카페·회사·공용 Wi-Fi에서는 LAN 모드를 켜지 마세요
  (USB `adb reverse` 접속은 케이블로만 오가므로 해당 없음).
- **토큰 재발급(회전)**: 토큰이 새어 나갔을 수 있거나 태블릿을 잃어버렸으면 PC에서 `.\.venv\Scripts\python server.py --rotate-token`을 실행하세요.
  서버가 켜져 있으면 곧바로 바뀌어 예전 토큰은 막히고, 꺼져 있으면 `config.json`만 바꿔 다음 실행부터 적용됩니다.
  서버를 다른 포트로 켰다면 `--port`도 같이 주세요. 그 포트를 쓰는 프로그램이 있는데 이 PC(127.0.0.1)에서 닿지 않으면 아무것도 바꾸지 않고 알려 줍니다.
  새 토큰은 화면이나 로그에 출력하지 않습니다. 태블릿은 PC에서 `http://localhost:8000`을 열고 위쪽 **태블릿 연결** QR을 다시 찍으면 됩니다.
  이 기능은 이 PC에서만 됩니다(`POST /api/token/rotate`는 localhost 전용). `config.json`의 `api_token`을 `""`로 비우고 서버를 다시 시작해도 새 토큰이 생깁니다.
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

**12시간 예보(상단 띠)** 는 키가 필요 없는 [Open-Meteo](https://open-meteo.com)를 씁니다. `config.json`의 `widgets.forecast`에
`place`(화면에 보일 이름)와 `lat`·`lon`을 넣으면 켜지고, 좌표가 없으면 숨깁니다. 30분(`refresh_minutes`, 최소 10분)마다 갱신합니다.
예보가 보이면 오른쪽의 작은 OpenWeather 날씨 칩은 같은 정보라 숨깁니다.

```json
"widgets": { "forecast": { "enabled": true, "place": "서울", "lat": 37.5665, "lon": 126.978, "refresh_minutes": 30 } }
```

## 7. 태블릿 제어

| 기능 | 동작 | 폴백·제한 |
|---|---|---|
| 미디어 | Windows 미디어 세션(winrt)으로 곡 정보·제어 | 세션이 없거나 winrt가 없으면 미디어 키 입력(상태는 표시 못 함) |
| 마이크 | 기본 녹음 장치 음소거 토글 | pycaw 필요 |
| 출력 장치 | 활성 출력 장치 중 하나를 기본 장치(콘솔·멀티미디어)로 | 통화용 기본 장치는 바꾸지 않음 |
| 앨범 커버 | 미디어 세션 썸네일을 곡이 바뀔 때만 읽어 메모리에 둠(`/api/media/thumbnail`) | 썸네일이 없으면 재생 앱(예: chrome.exe) 아이콘, 그것도 없으면 첫 글자 |
| 빠른 실행 | `config.json` `quick_actions`의 항목 id만 실행 | 항목은 아래 내장 동작에만 연결. 명령어·경로를 받는 경로 없음 |

| action | 기본 라벨 | 하는 일 | 두 번 눌러 실행 |
|---|---|---|---|
| `lock_workstation` | 화면 잠금 | Windows 잠금 | 예 |
| `monitor_off` | 모니터 끄기 | 모니터 절전 신호 | 예 |
| `power_off` | 전원 끄기 | **10초 취소 카운트다운** 뒤 `shutdown.exe /s /t 0`(고정 인자, 저장 안 한 문서는 Windows가 물음). 아래 '되돌릴 수 없는 동작' 참고 | 예 |
| `task_manager` | 작업 관리자 | `taskmgr.exe` 열기 | 아니요 |
| `file_explorer` | 파일 탐색기 | `explorer.exe` 새 창 | 아니요 |
| `show_desktop` | 바탕화면 보기 | Win+D (한 번 더 누르면 창 복귀) | 아니요 |
| `screen_snip` | 화면 캡처 | `ms-screenclip:`(캡처 도구) | 아니요 |
| `overwatch` | 오버워치 | Battle.net으로 오버워치 실행(`--exec="launch Pro"`) | 아니요 |
| `league_of_legends` | 리그 오브 레전드 | Riot Client로 롤 실행(`--launch-product=league_of_legends`) | 아니요 |
| `discord` | 디스코드 | `%LOCALAPPDATA%\Discord\Discord.exe` 실행(이미 켜져 있으면 창을 앞으로) | 아니요 |

게임 버튼의 설치 위치는 이 PC의 '프로그램 제거' 목록(레지스트리)과 `C:\ProgramData\Riot Games\RiotClientInstalls.json`에서 찾고,
버튼 아이콘은 그 프로그램의 실행 파일(작업 관리자 `Taskmgr.exe`, 파일 탐색기 `explorer.exe`, 게임·디스코드 실행 파일)이나
캡처 도구 앱 패키지의 아이콘 그림에서 가져옵니다(외부 로고 없음). 실행 파일이 없는 '바탕화면 보기'는 화면에 그린 그림을 씁니다. 게임이 없으면 누를 때 'Battle.net/Riot Client를 찾지 못했습니다'가 뜹니다.

```json
"quick_actions": [
  { "id": "lock",        "label": "화면 잠금",   "action": "lock_workstation" },
  { "id": "monitor_off", "label": "모니터 끄기", "action": "monitor_off" },
  { "id": "taskmgr",     "label": "작업 관리자", "action": "task_manager" }
]
```

`config.json`에 `quick_actions`가 없으면 위 표의 6개가 기본으로 나옵니다. 새 동작이 필요하면 `controllers/quick_actions.py`의 `BUILTINS`에 코드로 추가합니다.
전원 계획 전환 기능은 v4 화면 개편에서 제거했습니다(Windows 설정에서 직접 바꾸세요).

## 7-1. 프로세스 종료 안전장치

- UI: *프로세스 종료…* → *종료 확인* 2단계.
- 서버: `confirm: true` + 현재 이름과 일치하는 `name`이 있어야 하고(PID 재사용 방지),
  다음은 항상 거부합니다: `System`, `Idle`, `csrss.exe`, `wininit.exe`, `winlogon.exe`, `services.exe`,
  `lsass.exe`, `smss.exe`, `svchost.exe`, `dwm.exe`, `explorer.exe`, PID 0/4, 대시보드 서버 자신(및 venv 런처).
  `config.json`에서 차단 목록을 줄여도 이 필수 항목은 빠지지 않습니다.

## 11. 스와이프 페이지 (v3)

화면은 가로로 넘기는 여섯 페이지입니다. 좌우로 밀기, 키보드 ←/→, 아래 점 누르기로 이동하고, 마지막으로 보던 페이지를 기억합니다.
노트북(마우스)에서는 화면을 왼쪽·오른쪽으로 끌거나(버튼 위에서 시작해도 됨, 끈 뒤의 클릭은 무시), 화면 좌우 가장자리 가운데의 ‹ › 버튼을 누릅니다. 터치패드는 두 손가락 좌우 스크롤도 됩니다. 볼륨 슬라이더·입력란에서 시작한 끌기는 넘기지 않습니다.

| 순서 | 페이지 | 내용 | 키·계정 없을 때 |
|---|---|---|---|
| 1 | 시스템 | 기존 대시보드(변경 없음) | – |
| 2 | 버튼 | 스트림덱처럼 5×3 버튼: 단축키·앱/파일/웹 열기·내장 동작·여러 동작 묶기(11-9절) | 기본 버튼 15개로 시작 |
| 3 | 일정·할 일 | 구글 캘린더 주간 표(읽기 전용) + 구글 Tasks(추가·완료) | "구글 연결 필요" 안내 + 예시 데이터 |
| 4 | 작업 (기본 숨김) | 위: Claude Code 세션별 상태(작업 중·승인 대기·입력 대기·완료·종료), 완료 요약, 오늘 통계. 아래: 오늘 앱 사용 타임라인, 앱별 사용 시간, 자리 비움 후 "어디까지 했나" 카드 | hooks를 붙이기 전에는 Claude 칸에 설정 안내. 재진입은 키 불필요(AI 요약만 선택) |
| 5 | 카카오톡 | PC에 열린 카톡 채팅창 1·2·3·4분할 보기, 태블릿에서 방 골라 PC에서 열기(11-6절) | PC 카톡이 꺼져 있으면 안내만 |
| 6 | 펜 패드 (기본 숨김) | 태블릿 펜을 PC의 펜 입력으로(와콤 펜 태블릿처럼, 11-7절) | 기본 꺼짐: PC에서 켜야 동작 |

- 보이는 페이지만 서버를 폴링하고, 돌아오면 즉시 새로고침합니다.
- 다른 페이지에 있을 때 시스템 경고나 Claude 승인 대기가 생기면 해당 점이 빨갛게 표시됩니다(작업 페이지를 숨겨 두면 승인 대기 표시는 없음).
- **넘겨 볼 페이지 고르기**: 1번 페이지 위 막대의 **페이지**를 누르고 켜거나 끕니다. 그 기기(브라우저)에만 저장되므로 P11에서는 펜 패드를 숨기고 S펜 태블릿에서만 켜 두는 식으로 쓸 수 있습니다. 바꾸면 화면이 한 번 새로 고쳐집니다.
- 서버 쪽 순서·기본값은 `config.json`의 `pages`로 바꿉니다. `enabled: false`면 어느 기기에서도 빠지고, `hidden: true`면 기본으로 숨김(기기에서 다시 켤 수 있음)입니다. 예전 id `claude`·`reentry`는 `work`로 읽습니다.
  예전 설정 파일에 없는 새 페이지(`deck`)는 기본 순서 자리에 자동으로 들어갑니다. 빼려면 `{"id": "deck", "enabled": false}`를 적습니다.
  ```json
  "pages": [{"id": "system", "enabled": true}, {"id": "deck", "enabled": true}, {"id": "schedule", "enabled": true},
            {"id": "work", "enabled": true, "hidden": true}, {"id": "kakao", "enabled": true},
            {"id": "pen", "enabled": true, "hidden": true}]
  ```
- LAN 모드에서는 개인 정보가 담긴 GET(`/api/schedule`, `/api/tasks`, `/api/claude/sessions`, `/api/reentry`, `/api/kakao`, `/api/deck`)도 토큰이 필요합니다. 태블릿은 처음 `?token=` 주소로 접속할 때 저장한 토큰을 자동으로 보냅니다.
- 비밀 파일은 모두 `secrets/` 폴더에 두며, `secrets/`와 `data/`는 git에서 제외되어 있습니다.

<a id="google-setup"></a>
### 11-1. 구글 캘린더·Tasks 연결 (Google Cloud 설정)

연결하지 않아도 페이지는 예시 데이터로 동작합니다. 대시보드는 **캘린더 읽기**와 **할 일 읽기·추가·완료**만 합니다. 일정 수정·삭제와 할 일 삭제 기능은 없습니다.

1. <https://console.cloud.google.com> 에 로그인해 위쪽 프로젝트 선택 → **새 프로젝트**(이름 예: `desk-dashboard`)를 만듭니다.
2. **API 및 서비스 → 라이브러리**에서 `Google Calendar API`와 `Google Tasks API`를 각각 찾아 **사용**을 누릅니다.
3. **Google Auth Platform**(예전 이름: OAuth 동의 화면) → **시작하기**
   - 앱 이름(예: desk-dashboard), 사용자 지원 이메일 = 내 계정
   - 대상(Audience): **외부(External)**
   - 연락처 이메일 입력 → 동의 → **만들기**
4. **대상(Audience) → 테스트 사용자 → 사용자 추가**에서 캘린더를 쓰는 내 구글 계정을 추가합니다.
   - 게시 상태가 **테스트**이면 로그인 토큰이 **7일 뒤 만료**됩니다. 그때 화면에 "구글 인증 오류"가 뜨면 6단계를 다시 하면 됩니다.
   - 매주 다시 로그인하기 싫다면 **앱 게시(프로덕션으로 푸시)**를 누릅니다. 심사 없이도 본인 계정은 쓸 수 있고, 로그인할 때 "확인되지 않은 앱" 경고가 한 번 나옵니다.
5. **클라이언트 → 클라이언트 만들기** → 애플리케이션 유형 **데스크톱 앱** → 만들기 → **JSON 다운로드**.
   내려받은 파일을 프로젝트 폴더의 **`secrets/credentials.json`**으로 저장합니다(폴더가 없으면 만드세요).
6. PowerShell에서 한 번 로그인합니다.
   ```powershell
   .\.venv\Scripts\python server.py --google-login
   ```
   브라우저가 열리면 내 계정으로 로그인 → (경고가 나오면 **고급 → desk-dashboard(으)로 이동**) → 권한 허용.
   `secrets/token.json`이 저장되고 명령이 끝납니다. 이후 토큰은 서버가 자동으로 갱신합니다.
7. 서버가 이미 켜져 있어도 다음 새로고침(최대 1분)부터 실제 일정이 보입니다. 상단 안내가 사라지면 연결된 것입니다.

요청 권한(scope): `calendar.readonly`, `tasks`. 캐시는 캘린더 5분, 할 일 1분이며 할 일을 추가·완료하면 바로 다시 읽습니다.

| 설정 | 기본값 | 설명 |
|---|---|---|
| `google.enabled` | `true` | `false`면 항상 예시 데이터 |
| `google.secrets_dir` | `secrets` | credentials.json·token.json 위치 |
| `google.calendars` | `[]`(전부) | 표시할 캘린더 id 또는 이름 목록 |
| `google.calendar_cache_s` / `tasks_cache_s` | `300` / `60` | 캐시(초) |
| `schedule.hours` | `[8, 24]` | 주간 표에 보일 시간대 |

### 11-2. Claude Code 작업 현황 연결 (hooks)

Claude Code가 세션 시작·요청·알림·응답 완료·종료 때 `hooks/claude_hook.py`를 실행하면, 이 스크립트가 이벤트를 `http://127.0.0.1:8000/api/claude/events`로 넘깁니다.
훅은 2초 안에 끝나고, 대시보드가 꺼져 있어도 아무것도 출력하지 않고 종료 코드 0으로 끝나므로 Claude Code 작업을 방해하지 않습니다.

대시보드는 `~/.claude/settings.json`을 **직접 고치지 않습니다**. 아래 명령으로 붙여 넣을 조각을 출력해 직접 추가하세요(이 명령도 파일을 쓰지 않습니다).

```powershell
.\.venv\Scripts\python -m hooks.install --print
.\.venv\Scripts\python -m hooks.install --print --with-tool-events   # 선택: 승인 후 '작업 중'으로 바로 돌아오게 PostToolUse 포함
```

출력 모양(경로는 내 PC 경로로 채워져 나옵니다):

```json
{
  "hooks": {
    "SessionStart": [{ "hooks": [{ "type": "command",
        "command": "<저장소>/.venv/Scripts/python.exe",
        "args": ["-I", "<저장소>/hooks/claude_hook.py"], "timeout": 5 }] }],
    "UserPromptSubmit": [ …같은 형태… ],
    "Notification": [{ "matcher": "permission_prompt|idle_prompt|elicitation_dialog", "hooks": [ … ] }],
    "Stop": [ … ],
    "SessionEnd": [ … ]
  }
}
```

붙이는 법: `~/.claude/settings.json`을 열어 `"hooks"` 키가 없으면 출력의 `"hooks"` 블록을 그대로 추가하고, 이미 있으면 이벤트별 배열에 항목을 덧붙입니다. Claude Code를 새로 시작하면 적용됩니다.

- 이벤트 API는 **PC 자신(127.0.0.1)에서 온 요청만** 받습니다. 태블릿이나 다른 기기는 보낼 수 없습니다. LAN 모드면 훅이 저장소의 `config.json`에서 포트와 토큰을 읽어 함께 보냅니다. 서버를 `--config`·`--port`나 환경 변수로 다른 포트·토큰으로 띄우면 훅이 그 값을 모르니, 그때는 저장소 `config.json`의 값을 같게 맞추세요.
- 새로 연 세션(아직 요청 전)은 일반 카드로 보이고, 승인 요청이나 입력 대기 알림이 왔을 때만 빨간 점과 깜빡이는 큰 카드가 됩니다.
- 승인은 태블릿에서 하지 않습니다. 승인 대기 카드는 크게 깜빡이며 **표시만** 합니다.
- 응답이 끝나면(Stop) 마지막 답변을 "3줄 요약 + 직접 해야 할 일"로 정리합니다. Anthropic 키가 없으면 답변 앞부분을 잘라 보여 줍니다. 같은 응답은 한 번만 요약하고 로컬 DB(`claude_sessions.db`, 위치는 11-4절 '기록 위치')에 저장합니다.

### 11-3. Anthropic API 키 (선택: Claude 완료 요약, 재진입 AI 요약)

키가 없어도 모든 기능이 동작하며, 요약만 "잘라서 보여 주기"로 바뀝니다. 키는 다음 중 한 곳에 둡니다(앞쪽 우선).

1. 환경 변수 또는 프로젝트의 `.env`: `ANTHROPIC_API_KEY=sk-ant-...`
2. 파일 `secrets/anthropic_api_key.txt` (키 한 줄)

모델은 `config.json`의 `ai.model`(기본 `claude-haiku-5-5`)입니다. 키는 로그나 화면에 출력하지 않습니다.

### 11-4. 작업 재진입 (활동 기록)

서버가 5초마다 **맨 앞 창의 프로그램 이름과 창 제목**을 기록하고, 입력이 없으면 자리 비움으로 봅니다. 5분 이상 자리를 비웠다 돌아오면 작업 페이지에 재진입 카드가 뜨고, 다른 페이지에서는 오른쪽 아래에 한 줄짜리 *↩ 아까 하던 작업* 알림만 뜹니다(누르면 카드, ✕는 지우기). 화면을 가리지 않게 하려고 큰 카드는 띄우지 않습니다.
카드에는 떠나기 전 30분 동안 많이 쓴 앱·창 3개, 마지막 창, 자리 비운 사이 끝난 Claude 작업이 나오고, **이 창으로** 버튼은 이미 열려 있는 그 창을 앞으로 가져오기만 합니다(프로그램을 새로 실행하지 않음).

- 기록은 이 PC의 `activity.db`에만 저장되고 `reentry.retention_days`(기본 7일)가 지나면 지웁니다.
- **기록 위치**: 기본은 저장소의 `data/`(git 제외)입니다. 단, 저장소가 **OneDrive 폴더 안**이면 창 제목·요청 문장이 클라우드로 동기화되지 않도록 `%LOCALAPPDATA%\desk-dashboard\data`를 쓰고, 예전 `data/`의 DB가 있으면 처음 시작할 때 그쪽으로 옮깁니다. `config.json`의 `data_dir`로 직접 정할 수도 있습니다. 서버 시작 로그의 `로컬 기록 위치:` 줄에서 확인할 수 있습니다.
- 페이지의 **기록 일시정지** 버튼으로 언제든 멈출 수 있습니다(재시작해도 유지).
- `reentry.exclude_apps`에 넣은 프로그램은 **이름만** 남고 제목은 저장하지 않습니다. 기본값: 카카오톡, 비밀번호 관리자.
- 브라우저의 시크릿·InPrivate 창은 창 제목에 붙는 표시(InPrivate, Incognito, 시크릿 등)로 알아보고 제목을 저장하지 않습니다. 제목에 표시를 붙이지 않는 브라우저는 알아볼 수 없으니, 그런 브라우저로 비공개 작업을 한다면 그 exe를 `exclude_apps`에 넣으세요.
- `reentry.ai_summary`(기본 **false**)를 `true`로 켜면, 카드에 1–2문장 요약을 붙이기 위해 **앱 이름과 창 제목을 Anthropic API로 보냅니다**. 창 제목에는 문서 이름, 메일 제목, 웹 페이지 제목이 들어갈 수 있으니 이 점을 이해한 경우에만 켜세요. 페이지 아래쪽 설정 문구에도 현재 상태가 표시됩니다.

| 설정 | 기본값 | 설명 |
|---|---|---|
| `reentry.enabled` | `true` | 기록 자체를 끔 |
| `reentry.interval_s` / `idle_s` | `5` / `60` | 기록 주기, 이 시간 이상 입력이 없으면 자리 비움 |
| `reentry.retention_days` | `7` | 보관 기간 |
| `reentry.card` / `away_minutes` | `true` / `5` | 재진입 카드 표시, 카드가 뜨는 최소 자리 비움(분) |
| `reentry.lookback_minutes` | `30` | 카드에서 돌아볼 구간 |
| `reentry.card_window_minutes` | `60` | 돌아온 뒤 카드를 유지하는 시간 |
| `reentry.ai_summary` | `false` | 켜면 앱 이름·창 제목만 Anthropic으로 전송 |
| `reentry.exclude_apps` | 카카오톡, 비밀번호 관리자 | 제목을 남기지 않을 프로그램(exe 이름) |

### 11-5. 외부로 나가는 데이터

v3에서 새로 생긴 외부 전송은 아래뿐이며, 모두 사용자가 직접 설정했을 때만 일어납니다.

| 대상 | 언제 | 보내는 것 |
|---|---|---|
| Google Calendar API | `secrets/token.json`이 있을 때 | 내 캘린더 목록·일정 조회(읽기만) |
| Google Tasks API | 같음 | 할 일 목록 조회, 내가 추가·완료한 할 일 |
| Anthropic API | 키가 있고 Claude Code 응답이 끝났을 때 | 그 응답의 마지막 답변 텍스트(요약용) |
| Anthropic API | 키가 있고 `reentry.ai_summary: true`일 때만 | 재진입 카드용 앱 이름·창 제목 |
| Open-Meteo | `widgets.forecast`에 좌표가 있을 때, 30분마다 | 위도·경도만(키·계정 없음) |

Claude Code 훅은 PC 안(127.0.0.1)으로만 보냅니다. 활동 기록, Claude 세션 기록, 요약 결과는 이 PC의 로컬 DB에만 저장됩니다(11-4절 '기록 위치').

> **OneDrive 주의**: 저장소가 OneDrive 안에 있으면 `secrets/`(구글 `token.json`, `anthropic_api_key.txt`)도 내 OneDrive로 동기화됩니다. git에는 올라가지 않지만 클라우드에 두고 싶지 않다면 `google.secrets_dir`에 OneDrive 밖 절대 경로(예: `C:\\Users\\<나>\\AppData\\Local\\desk-dashboard\\secrets`)를 넣고 Anthropic 키는 `.env` 대신 사용자 환경 변수 `ANTHROPIC_API_KEY`로 두세요.

### 11-6. 카카오톡 분할 보기 (5번 페이지)

PC에 열어 둔 카카오톡 채팅창의 화면을 따서 태블릿에 1·2·3·4칸으로 보여 줍니다.

- **보이는 방**: 칸 위의 방 이름을 누르면 고르는 창이 열립니다. *PC에 열려 있는 채팅창* 중에서 고르거나,
  방 이름(일부만 써도 됨)을 검색하거나 *최근 방*을 누르면 PC 카톡에서 그 방을 열고 그 칸에 띄웁니다.
  빈 칸은 아직 어느 칸에도 없는 열린 채팅창으로 자동으로 채워집니다. 칸 배치는 그 기기(브라우저)에 기억됩니다.
- **화면 보기**: 채팅창에서 대화 부분만(위 방 이름 줄·아래 입력칸 제외) 잘라 칸 폭에 맞춰 아래쪽(최근 대화)부터 보입니다.
  그림을 살짝 누르면 전체 보기와 바뀝니다. 대화 글씨는 칸 수나 PC 창 크기와 상관없이 같은 크기로 보입니다(아래). 더 크게 보려면 위의 **크게 / 아주 크게**를 누르세요. PC에 띄워 둔 방은 잘린 좌우를 칸 안에서 손가락으로 끌어 옮깁니다. 한 방을 넓게 보려면 **1칸**. PC 카톡 설정의 글자 크기를 키워도 잘리지 않고 커집니다(PC 화면의 카톡 글씨도 함께 커짐). 이 페이지의 방 이름·버튼·안내 글씨는 다른 페이지보다 크게 했습니다
  (확대 중에는 그 칸에서 좌우로 밀어도 페이지가 넘어가지 않으니, 위 막대에서 밀어 넘기세요).
  칸 오른쪽 위 모니터 버튼은 PC 화면에서 그 채팅창을 다른 창들 위로 올립니다(최소화돼 있거나 숨겨 둔 창이면 다시 보이게).
  Windows는 백그라운드 프로그램이 키보드 초점을 가져가는 것을 막기 때문에, 초점은 그대로 두고 작업 표시줄에서 깜빡이게 합니다.
- **조건**: 채팅창은 PC에서 열려 있어야 합니다(닫으면 안 됨). 다른 창 뒤에 가려져 있어도, **최소화해도** 보입니다.
  화면은 1.5초마다 확인하고, 바뀌었을 때만 새 그림을 받습니다. 조작 모드·키보드 연결 중이거나 방금 누르거나 스크롤한 칸(5초)은 0.4초마다 확인하고, 스크롤하는 동안에는 한 칸 움직일 때마다 받습니다.
- **최소화한 창**: Windows는 최소화된 창을 그리지 않아서, 태블릿이 그 방을 보여 줄 때 서버가 그 창을 먼저 **완전히 투명하고 마우스가 통과하게** 만든 뒤
  *활성화하지 않고* 제자리에 복원해 둡니다. PC 화면에는 최소화했을 때처럼 보이지 않고, 그 자리를 눌러도 뒤에 있는 창이 눌리며, 키보드 초점도 그대로입니다.
  창은 화면 안에 있으므로 카톡이 계속 그려서, 태블릿에서 누르거나 스크롤한 결과가 바로 보입니다.
  - 그 창을 다시 쓰려면 평소처럼 **작업 표시줄의 카톡 창을 누르거나 Alt+Tab**으로 고르세요. 앞 창이 되는 순간(0.25초 안) 다시 보입니다.
  - 숨긴 동안 작업 표시줄에서는 최소화가 아닌 열린 창처럼 보입니다.
  - 최소화한 직후 키보드가 아직 그 창에 남아 있으면 숨기지 않고 "PC에서 다른 창을 한 번 누르면 보입니다"라고 안내합니다
    (보이지 않는 창에 글자가 입력되지 않게).
  - 최소화돼 있을 때와 달리 카톡은 그 창을 '열린 창'으로 보므로, 그 방에 온 메시지가 읽음 처리될 수 있습니다.
  - 태블릿이 그 방을 20초 넘게 보지 않으면(다른 페이지로 가거나 칸에서 뺌) 원래대로 최소화합니다.
    최대화한 채 최소화했던 창은 이렇게 되돌아갈 때 보통 크기로 돌아옵니다(최대화 정보를 지키려면 창을 활성화해야 해서).
  - **태블릿에서 연 방**(검색·최근 방)도 PC 화면에는 남기지 않습니다. 카톡이 새 채팅창을 PC 앞에 띄우면 곧바로 내려(최소화) 투명하게 숨깁니다.
    새 창이 뜨는 순간은 카톡이 그리므로 PC 화면에 0.3초쯤 보였다가 사라질 수 있고, 키보드는 원래 쓰던 창으로 돌아갑니다.
    이미 열려 있는 방이 PC 화면에 떠 있었다면 그대로 둡니다(최소화했던 방만 숨김).
  - 숨긴 직후 카톡이 그 창으로 초점을 가져가면 PC 화면에 띄우지 않고 다시 최소화합니다(10초 뒤 다시 시도).
  - PC에서 다른 카톡 채팅창에 글을 쓰는 중에는 최소화한 방을 숨기지 않고 기다립니다(입력이 그 방으로 넘어가지 않게).
  - 서버가 꺼질 때(정상 종료·Ctrl+C·콘솔 창 닫기·예외로 끝남) 숨겨 둔 창은 다시 최소화된 뒤 원래 스타일·투명도로 돌아갑니다.
    작업 관리자의 '작업 끝내기'처럼 강제로 꺼진 경우는 잡을 수 없어서, 원래 상태를 데이터 폴더(`kakao_parked.json`)에 적어 두고
    **다음에 서버가 켜질 때 먼저 모두 되돌립니다**. 기록 파일이 없어도 숨김 상태(완전히 투명 + 마우스 통과)로 남은 카톡 채팅창은 찾아서 되돌립니다.
  - **모든 카톡 창 보이기**(비상용): PC에서 `.\.venv\Scripts\python server.py --show-kakao`를 실행하면 숨겨 둔 카톡 창을 모두 PC 화면에 보이게 합니다.
    서버가 켜져 있으면 서버에 맡기고(이 PC에서만 받는 `POST /api/kakao/restore`), 꺼져 있으면 명령이 기록 파일까지 읽어 직접 되돌립니다(최소화된 채 숨김 스타일이 남은 창 포함).
    카톡이 응답하지 않는 창은 응답할 때 다시 시도합니다. 그래도 안 보이면 카톡을 껐다 켜면 됩니다.
  - 카톡 창이 이미 반투명 창 등 특수한 창이면 예전 방식(모든 모니터 바깥으로 옮기기)을 씁니다. 이때는 옮길 때 오른쪽 아래 구석에 창이 잠깐 비칠 수 있고,
    카톡이 화면 밖 창은 다시 그리지 않아 조작 결과가 늦게 보입니다.
  - **글씨 크기는 PC 카톡 창 크기와 상관없이 일정합니다.** PC 화면 1픽셀을 태블릿에 늘 같은 크기(기본 1.25 CSS 픽셀, 위의 글씨 크기 버튼으로 1.35배·1.7배)로 그립니다.
    PC에서 숨겨 둔(최소화한) 방은 그 칸에 딱 맞는 크기로 창을 바꿔 찍어 잘리는 곳이 없습니다. PC로 되돌릴 때(다시 최소화·작업 표시줄에서 열기·모든 카톡 창 보이기)는 원래 크기로 돌아갑니다.
    PC 화면에 띄워 둔 방은 PC 화면을 바꾸지 않으려고 창은 그대로 두고, **보통**에서는 칸에 꽉 차게(위·좌우를 자르지 않고) 늘이거나 줄여 그립니다.
    그래서 띄워 둔 방만 글씨 크기가 조금 다를 수 있습니다(같게 하려면 그 창을 최소화). 크게·아주 크게에서는 배율을 지키고 잘린 곳을 끌어서 봅니다.
    같은 숨긴 방을 두 기기(예: 태블릿과 PC 브라우저)가 보면 먼저 보던 기기 칸에 맞추고, 그 기기가 15초 동안 안 보면 다른 기기 칸에 맞춥니다.
  - 예전처럼 최소화한 창은 안 보이게 하려면 `config.json`에 `"kakao": {"keep_minimized_visible": false}`.
- **읽음 처리**: 방을 열면 카톡이 그 방을 읽음으로 처리합니다(카톡 자체 동작). 열려 있는 창에 온 메시지도 카톡이 읽음 처리할 수 있습니다.
- **태블릿에서 조작**: 칸 위 **손 모양 버튼**(조작 모드)을 켜면 그림을 누르면 카톡에서 그 자리를 클릭하고, 위아래로 끌면 스크롤합니다
  (손가락을 내리면 위쪽 대화). 끄면 예전처럼 보기 전용(누르면 창 전체 보기). 조작 모드는 새로 열면 꺼진 상태입니다.
  - 숨겨 둔 창도 되도록 실제 마우스를 움직이지 않고 그 창에 메시지를 보냅니다. 스크롤은 대화 목록에 스크롤 메시지(휠 한 칸에 4.5줄)로 보내며
    실제 카톡에서 0.04초 안에 다시 그려지는 것을 확인했고,
    클릭은 카톡 쪽 처리 방식에 따라 안 먹히는 곳이 있을 수 있습니다.
  - 누를 수 있는 곳은 **대화 목록 안뿐**입니다. 키보드 연결 중에는 그림에 입력칸·전송·이모티콘·파일 버튼도 보이지만, 그 자리를 누르면
    "대화 목록 안만 누를 수 있습니다" 안내만 뜨고 카톡에는 보내지 않습니다(누른 자리의 창이 대화 목록이 아니어도 거부). 스크롤은 위치와 상관없이 됩니다.
  - 실제 카톡에서 처음 시험할 때는 [docs/kakao-real-test.md](docs/kakao-real-test.md)의 순서대로 *나와의 채팅*에서 먼저 확인하세요.
  - **⌨ 버튼**: PC 키보드를 그 방에 연결합니다. 창은 숨긴 채로 키보드 초점만 그 방 입력칸으로 옮기므로,
    PC에서 친 글자와 **Enter(전송)**가 그 방으로 갑니다. 연결된 칸은 노란 테두리와 "PC 키보드 연결됨" 표시가 뜨고, 그림에 입력칸까지 보입니다.
    PC에서 다른 창을 누르거나 ⌨ 버튼을 다시 누르면 끊깁니다(다시 누르면 연결 전에 쓰던 창으로 키보드를 돌려줌).
    태블릿이 그 방을 30초 넘게 보지 않으면(페이지를 떠나거나 화면이 꺼짐) 저절로 끊고, 키보드를 돌려주지 못하면 그 방을 PC 화면에 보이게 합니다.
  - 대시보드가 글자를 대신 입력하거나 보내지는 않습니다. 끄려면 `"kakao": {"allow_control": false}`.
  - 토큰을 가진 기기는 카톡 창을 누를 수 있으므로 토큰을 다른 사람에게 주지 마세요.
- **하지 않는 것**: 글자를 대신 입력·전송, 카톡 외 다른 프로그램 창 캡처·조작(창마다 KakaoTalk.exe 채팅창인지 확인), 화면 저장.
  그림은 메모리에만 있고 `no-store`로 보냅니다. *최근 방* 이름만 이 PC의 데이터 폴더(`kakao_recent.json`)에 남습니다.
- **주의**: LAN은 HTTP라 채팅 화면이 같은 Wi-Fi에서 암호화 없이 오갑니다(토큰이 있어야 받을 수 있음). 집 네트워크에서만 쓰세요.
  끄려면 `config.json`에 `"kakao": {"enabled": false}`.

### 11-7. 펜 패드 (6번 페이지, 와콤 펜 태블릿처럼)

태블릿을 PC용 펜 태블릿으로 씁니다. **PC 모니터를 보면서** 태블릿에 펜을 대면 PC 화면의 같은 위치에 펜 입력이 들어갑니다.
S펜처럼 필압을 내는 펜이면 필압·기울기도 함께 갑니다.

- **켜기(기본 꺼짐)**: 태블릿이 PC를 직접 누를 수 있게 되므로 처음에는 꺼져 있습니다.
  - *그때그때 켜기*: PC에서 `http://localhost:8000`을 열고 펜 패드 페이지의 **펜 입력 켜기**를 누릅니다(서버를 다시 켜면 꺼짐). 태블릿에서는 켤 수 없습니다.
  - *늘 켜 두기*: `config.json`에 `"pen": {"enabled": true}`를 넣고 서버를 다시 켭니다.
- **집 네트워크에서만(기본)**: 펜 입력은 PC가 *집으로 등록한 네트워크*에 있을 때만 켜집니다. 토큰이 새더라도 밖(카페·학교 Wi-Fi 등)에서는
  화면 보기와 펜 입력이 막힙니다.
  - 등록: 처음에는 꺼짐으로 보이고 *꺼짐 · 집 네트워크 아님*이 뜹니다. PC에서 `http://localhost:8000` 펜 패드 페이지의 **이 네트워크를 집으로 등록**을 누르면 됩니다.
    공유기(기본 게이트웨이) MAC 주소의 해시만 `config.json`의 `pen.home_networks`에 저장합니다. 공유기를 바꾸면 다시 등록하세요.
  - 15초마다 확인해, 집이 아니면 즉시 끄고 집으로 돌아오면(늘 켜 두기이고 PC에서 직접 끄지 않았으면) 다시 켭니다.
  - VPN을 켜서 인터넷 경로가 바뀌면 집으로 인식하지 못해 꺼질 수 있습니다. 이 제한을 끄려면 `"pen": {"home_only": false}`(권장하지 않음).
  - 등록을 지우려면 `config.json`의 `pen.home_networks`를 `[]`로 바꾸고 서버를 다시 켭니다.
- **영역**: 패드의 테두리 칸 전체가 고른 모니터 전체에 대응합니다(절대 좌표, 칸 비율은 모니터와 같음). 모니터가 여럿이면 위에서 고릅니다.
  칸 밖으로 나간 펜은 가장자리로 붙습니다. 패드에 그린 선은 1초 정도 보였다가 사라집니다(감각 확인용).
- **PC 화면 보기(기본 켬)**: 칸 배경에 고른 모니터의 화면이 앞 그림을 받자마자 다음을 받는 식으로 계속 갱신되고(최대 초당 약 12회, 막대에 *화면 갱신 N회/초* 표시), 펜 끝 위치는 흰 점으로 바로 표시됩니다.
  화면 그림은 조금 늦게(약 0.1–0.15초) 따라오지만 흰 점은 즉시 움직입니다. 마우스·펜 커서는 그림에 찍히지 않습니다.
  **선명/빠름**: 선명은 태블릿 화면 해상도 그대로(글씨가 또렷), 빠름은 절반 해상도·가벼운 축소로 그림이 작아 더 빨리 옵니다. 고른 값은 태블릿에 기억됩니다.
  화면이 바뀌지 않으면 PC는 그림을 다시 보내지 않습니다. 펜 패드를 보는 동안 PC CPU를 조금(코어 하나의 절반 안팎) 쓰고 Wi-Fi로 초당 수 MB가 오갑니다.
  끄려면 위 막대의 **PC 화면 보기**를 끕니다. 펜 입력이 켜져 있을 때만 받을 수 있고, 그림은 저장하지 않고 메모리에만 둡니다(`no-store`).
  LAN은 HTTP라 화면이 같은 Wi-Fi에서 암호화 없이 오갑니다(토큰이 있어야 받음). 집 네트워크에서만 쓰세요.
  펜 패드에 있는 동안에는 재진입 '아까 하던 작업' 알림을 숨깁니다(패드를 가리지 않게).
- **입력**: 펜을 띄운 채 움직이면 PC의 펜 커서가 따라오고, 대면 누름·끌기, 떼면 뗌입니다. 펜 옆 버튼을 누른 채 대면 오른쪽 클릭입니다.
  손가락·손바닥 터치는 무시합니다(펜이 없으면 **손가락도 입력**을 켜면 위치만 들어감, 필압 없음).
  **전체 화면**을 누르면 브라우저 주소창이 사라져 패드가 넓어집니다. 페이지 넘김은 위 막대에서 밀어서 합니다.
- **받는 프로그램**: Windows Ink 펜 입력을 받는 프로그램(그림판, 원노트, 포토샵의 Windows Ink 설정, 클립 스튜디오, PDF 서명 창 등)은 필압까지 받습니다.
  펜을 지원하지 않는 프로그램에서는 마우스처럼 동작합니다. **관리자 권한으로 실행된 창에는 입력되지 않습니다**(Windows 제한).
- **끊김 대비**: 와이파이가 끊기거나 탭을 닫아 펜이 닿은 채 신호가 0.6초 끊기면 PC 쪽에서 스스로 펜을 뗍니다.
- **S펜 팁**: 펜을 띄운 채 옆 버튼을 누르면 삼성 '에어 커맨드'가 열릴 수 있습니다. 옆 버튼을 오른쪽 클릭으로 쓰려면 태블릿 설정 → 유용한 기능 → S펜에서 에어 커맨드를 끄세요(One UI 기준, 기기마다 메뉴 이름이 다를 수 있음).
- **지연**: 와이파이로 보내므로 유선 펜 태블릿보다 조금 늦습니다(같은 공유기에서 보통 수십 ms, 막대에 표시). 서명·필기에는 충분합니다.
- 구현: Windows 10(1809)+ 합성 펜 입력(`InjectSyntheticPointerInput`), 드라이버 설치 없음. 태블릿은 좌표를 0–1 비율로만 보냅니다.

### 11-8. 고장 점검

위 막대 오른쪽의 **점검**을 누르면 대시보드가 기대는 기능 13가지를 한 번씩 실제로 돌려 보고 결과를 보여 줍니다(보통 1초 안).
Windows나 카카오톡을 업데이트한 뒤, 또는 어떤 카드가 멈춰 보일 때 눌러 보세요.

| 항목 | 보는 것 |
|---|---|
| 시스템 측정·GPU | CPU·메모리·디스크 측정이 갱신되는지, GPU 사용률을 읽는지 |
| 오디오·미디어 정보 | 볼륨·출력 장치·마이크, 재생 중 미디어 정보 |
| 화면 캡처 | 주 모니터를 160px로 한 장 따 보고 바로 버림(저장·전송 없음) |
| 펜 입력 장치 | 합성 펜 장치를 만들었다 바로 지움(입력은 넣지 않음) |
| 집 네트워크 | 지금 네트워크가 등록한 집인지 |
| 카카오톡 창 찾기 | 카카오톡이 켜져 있으면 채팅창 개수만 셈(제목은 결과에 없음) |
| 구글 연결·활동 기록·Claude Code 훅·빠른 실행·날씨 | 연결·설치 상태(Claude 훅은 `~/.claude/settings.json`을 읽기만 함) |

결과는 **정상 / 확인 필요 / 고장 / 건너뜀**으로 나옵니다. *고장*이 있으면 **점검** 버튼이 빨갛게 바뀝니다. 각 점검은 5초 안에 끝나지 않으면 고장으로 표시합니다.

### 11-9. 버튼 페이지 (스트림덱처럼)

태블릿을 5×3 버튼판으로 씁니다. 버튼을 누르면 PC에서 정해 둔 일을 위에서부터 차례로 합니다(최대 10단계).

| 동작 | 예 | 메모 |
|---|---|---|
| 단축키 | `ctrl+shift+m`, `alt+tab`, `win+shift+s`, `f9` | 누르는 순간 PC 앞에 떠 있는 창으로 갑니다 |
| 열기 | `C:\Program Files\…\앱.exe`, 폴더, `https://…`, `steam://…` | 이미 있는 파일·폴더의 전체 경로나 http(s)·steam·ms-settings·spotify 주소만. 인자·네트워크 경로(`\\서버\…`)는 안 됨 |
| 동작 | 재생/일시정지, 다음·이전 곡, 볼륨, 마이크, 화면 잠금, 작업 관리자, 게임 실행 등 | 1번 페이지 빠른 실행과 같은 내장 동작 |
| 기다리기 | 300ms | 한 단계 5초, 버튼 하나에 합쳐 10초까지 |
| 글자 입력 | 자주 쓰는 문장 | 500자까지. 한/영 상태와 상관없이 그대로 들어감, 줄바꿈은 Enter |

- **만들기·고치기는 PC에서만**: PC에서 `http://localhost:8000`을 열고 버튼 페이지 오른쪽 위 **✎ 편집** → 칸을 누르면 이름·아이콘(이모지)·색·자리·두 번 누르기·동작을 고르는 창이 뜹니다.
  단축키는 **⌨ 눌러서 입력**을 누르고 PC 키보드로 누르면 됩니다(Win 조합·Ctrl+W처럼 브라우저·Windows가 먼저 가져가는 키는 직접 적기).
  파일 경로는 탐색기에서 Shift+오른쪽 클릭 → **경로로 복사**를 붙여 넣으면 됩니다. 탭(페이지)은 6개까지, 편집 중 탭을 누르면 이름 바꾸기·순서·지우기.
- **예시 3쪽(기본 / 게임 / 작업)**: [deck.example.json](deck.example.json). `.\.venv\Scripts\python -m tools.apply_deck`로 미리 보고 `--apply`로 넣습니다(처음 넣을 때의 덱을 `%LOCALAPPDATA%\desk-dashboard\deck.backup.json`에 한 번만 백업, `--restore`로 되돌림). 이 PC에 없는 프로그램 버튼은 빠집니다.
- 태블릿은 **누르기만** 합니다. 실행 API는 버튼 id만 받고, 단축키·경로·글자는 태블릿에 보내지도 않습니다. 저장은 `config.json`의 `deck`.
- 화면 잠금·모니터 끄기·전원 끄기가 든 버튼은 언제나 두 번 눌러야 실행됩니다(서버가 확인: 첫 누름 뒤 4초 안에 다시). 한 번에 버튼 하나만 실행합니다.
- **되돌릴 수 없는 동작(전원 끄기)**: 두 번 누른 뒤에도 바로 실행하지 않고 **10초 카운트다운**을 겁니다. '잘 준비'처럼 여러 단계를 묶은 버튼은
  앞 단계를 다 한 뒤 마지막 전원 끄기에서 카운트다운이 시작됩니다.
  - 태블릿에는 남은 초와 큰 **[취소]** 창이 뜨고, PC 화면 맨 위에도 확인 창이 떠서 **[취소]**(또는 창 닫기)로 멈출 수 있습니다.
    PC에서 연 대시보드(localhost)의 창에서도 취소됩니다. 확인 창의 기본 버튼은 [취소]라서 치던 Enter가 실수로 진행시키지 않습니다. [확인]은 창만 닫고 그대로 진행합니다.
  - 한 번에 하나만 걸리고, 서버가 그 사이 꺼지면(Ctrl+C·콘솔 창 닫기·오류로 종료) 끄는 정리를 시작하자마자 취소해 실행하지 않습니다. LAN 토큰을 가진 누군가가 API로 불러도 PC 앞에서 보고 멈출 시간이 생깁니다.
  - 빠른 실행(1번 페이지)에 `power_off`를 넣어도 똑같이 동작합니다. API: `GET /api/power`(남은 초), `POST /api/power/cancel`(취소, LAN에서는 토큰 필요).
- 열기에 실패해도 태블릿에는 경로·주소 없이 이유만 보냅니다("1번째 동작(열기) 실패: 파일·폴더를 찾지 못했습니다").
- 외장 드라이브를 뺀 채 켜도 그 버튼은 지워지지 않습니다(누를 때 없으면 실패로 알림). 없는 경로는 새로 넣을 때만 거절합니다.
- USB(`adb reverse`)로 붙은 태블릿은 주소가 localhost라 이 PC 화면으로 취급되어, 그 태블릿에서도 버튼을 고칠 수 있습니다.
- 관리자 권한으로 실행한 창(작업 관리자 등)에는 Windows가 단축키·글자를 넣어 주지 않습니다(대시보드를 관리자로 실행하지 않는 한).
- 첫 동작이 `.exe` 열기거나 게임·프로그램 동작이면 그 프로그램의 아이콘을 씁니다(이 PC의 실행 파일에서 추출, 외부 로고 없음).

## 8. API

| 메서드 | 경로 | 본문 | 설명 |
|---|---|---|---|
| GET | `/api/state?proc_sort=load&proc_group=true&proc_limit=12` | – | 전체 상태(센서 없으면 `null`, 오류는 `errors`). 정렬: `load`/`cpu`/`memory`/`gpu`/`disk`. `net`(연결 종류·연결 속도), `disks`(드라이브별 용량) 포함 |
| GET | `/api/breakdown/{cpu\|gpu\|ram}?group=true&gpu=<luid>` | – | 리소스별 전체 프로세스 + 나머지 합계 + 60초 추세 (모달이 열려 있을 때만 호출) |
| POST | `/api/mic/mute` | `{"muted": true/false}` 또는 생략(토글) | 마이크 음소거 |
| POST | `/api/audio/output` | `{"id": "<장치 id>"}` | 기본 출력 장치 전환 |
| POST | `/api/media` | `{"action": "play_pause"\|"next"\|"prev"}` | 미디어 제어 |
| POST | `/api/quick/{id}` | – | 빠른 실행(등록된 id만) |
| GET | `/api/deck` | – | 버튼 페이지 목록. 단계(경로·URL·키·글자)는 이 PC(localhost) 화면에만 |
| POST | `/api/deck/run/{id}` | – | 버튼 누르기(등록된 id만). 다른 버튼 실행 중이면 409, 1.5초 넘게 걸리면 `running: true`로 먼저 답함 |
| GET | `/api/power` | – | 전원 끄기 카운트다운 상태(`pending`, 동작 이름, 남은 초, 마지막 결과) |
| POST | `/api/power/cancel` | – | 걸려 있는 카운트다운 취소(LAN에서는 토큰 필요, PC 확인 창에서도 취소 가능) |
| POST | `/api/deck/save` | `{"pages": [{"name": "기본", "buttons": [{"slot": 0, "label": "", "icon": "", "color": "blue", "confirm": false, "steps": [...]}]}]}` | 버튼 저장(**localhost에서만**, 잘못된 단계가 있으면 400·저장 안 함) |
| POST | `/api/volume` | `{"level": 0-100}` | 볼륨 설정 |
| POST | `/api/mute` | `{"muted": true/false}` 또는 생략(토글) | 음소거 |
| GET | `/api/process/{pid}` | – | 프로세스 상세 + `killable`, `block_reason` |
| POST | `/api/process/kill` | `{"pid": 1234, "name": "notepad.exe", "confirm": true}` | 종료 |
| GET | `/api/health` | – | 헬스 체크 |
| GET | `/api/auth` | – | 이 요청에 토큰이 필요한지(`token_required`), 보낸 토큰이 맞는지(`token_ok`). 토큰 값은 돌려주지 않음 |
| GET | `/api/pair` | – | 태블릿 연결 QR(SVG)과 `http://<LAN IP>:<포트>/?token=…` 주소. **이 PC(localhost)에서만**, 그 외 403·LAN 모드 아니면 404 |
| POST | `/api/token/rotate` | – | 토큰 재발급(예전 토큰 바로 막힘, 새 토큰은 돌려주지 않음). **이 PC(localhost)에서만**, `server.py --rotate-token`이 씀 |
| GET | `/api/media/thumbnail?v=<버전>` | – | 지금 곡의 앨범 커버(없으면 404). `v`는 `/api/state`의 `media.thumb` |
| GET | `/api/icon/{key}` | – | 실행 파일에서 뽑은 앱 아이콘 PNG(48px). `key`는 `/api/state`가 준 12자리 값만, 없으면 404 |
| GET | `/api/pages` | – | 페이지 순서·표시 여부 |
| GET | `/api/badges` | – | 페이지 점 배지(시스템 경고, Claude 승인 대기, 재진입 카드) |
| GET | `/api/schedule?week=0` | – | 주간 일정(구글 또는 예시). `week`는 이번 주 기준 주 오프셋(-52–52) |
| GET | `/api/tasks?list_id=<id>` | – | 할 일 목록 |
| POST | `/api/tasks` | `{"list_id": "<id>", "title": "...", "due": "YYYY-MM-DD"}` | 할 일 추가(due 선택) |
| POST | `/api/tasks/done` | `{"list_id": "<id>", "task_id": "...", "done": true/false}` | 완료·되돌리기(삭제 없음) |
| POST | `/api/claude/events` | Claude Code hook JSON | 127.0.0.1에서만, `application/json`, 브라우저(Origin) 요청 거부 |
| GET | `/api/claude/sessions`, `/api/claude/sessions/{id}` | – | 세션 목록·상세 |
| POST | `/api/claude/sessions/{id}/todo` | `{"index": 0, "done": true}` | 할 일 체크(로컬 저장) |
| GET | `/api/reentry` | – | 오늘 타임라인·앱 사용량·재진입 카드 |
| GET | `/api/kakao` | – | 열린 카톡 채팅창 목록·최근 방 이름 |
| GET | `/api/kakao/shot/{id}?w=&since=` | – | 채팅창 화면 PNG(같으면 204, 닫힘 404, 최소화한 창을 보여 줄 수 없으면 409). 최소화한 창은 투명하게 숨긴 채 복원한 뒤 그린다 |
| POST | `/api/kakao/open` / `focus` | `{"name": "방 이름"}` / `{"id": n}` | PC 카톡에서 방 열기 / 창 앞으로 |
| POST | `/api/kakao/input` | `{"id": n, "kind": "click"\|"wheel", "u": 0–1, "v": 0–1, "n": -10–10}` | 태블릿 그림 위 한 점을 그 창에 클릭·휠(숨긴 창도, 휠은 대화 목록 스크롤) |
| POST | `/api/kakao/keyboard` | `{"id": n, "on": true}` | PC 키보드를 그 방에 연결·끊기 |
| POST | `/api/kakao/restore` | – | 숨겨 둔 카톡 창을 모두 PC 화면에 보이게(**이 PC에서만**, `server.py --show-kakao`가 씀) |
| GET | `/api/pen` | – | 펜 패드 상태(켜짐·모니터 목록·이 PC에서 연 화면인지) |
| POST | `/api/pen/input` | `{"mon": 0, "ev": [[x, y, 필압, 기울기X, 기울기Y, 상태], …]}` | 펜 움직임 묶음(최대 128개)을 PC 펜 입력으로. 꺼져 있으면 403 |
| GET | `/api/pen/screen?mon=&w=&since=` | – | 펜 패드 배경용 모니터 화면 JPEG(같으면 204, 펜 입력 꺼짐 403). LAN에서 토큰 필요 |
| POST | `/api/pen/power` | `{"on": true}` | 펜 입력 켜기·끄기(이 PC(localhost)에서만). 집 네트워크가 아니면 409 |
| POST | `/api/selfcheck` | 없음 | 고장 점검(11-8절). 결과: `{results: [{id, name, status, detail, ms}], counts}` |
| POST | `/api/pen/home` | `{"action": "add"}` 또는 `"clear"` | 지금 네트워크를 집으로 등록/등록 모두 지우기(localhost에서만, `config.json`에 저장) |
| POST | `/api/reentry/pause` / `dismiss` / `focus` | `{"paused": true}` / `{"id": "<카드 id>"}` / `{"segment_id": n}` | 기록 일시정지, 카드 닫기, 창 앞으로 |

LAN 모드에서 다른 기기의 모든 POST와 개인 정보 GET(일정·할 일·Claude 세션·재진입)은 `X-API-Token` 헤더가 필요합니다(이 PC의 localhost 요청은 면제).
`/api/state`에는 v4에서 `top_apps`(CPU 2·메모리 3·GPU 어댑터별 2), 프로세스 행마다 `icon`, GPU마다 `short_name`, `token_required`·`token_ok`가 추가됐고 `power`는 빠졌습니다.
오류 응답: 400(확인 누락·형식) / 401(LAN 토큰) / 403(차단·권한) / 404(없음·미등록 id) / 409(이름 불일치) / 422(값 범위) / 503(장치 없음). 500으로 죽지 않습니다.

## 9. 테스트

```powershell
.\.venv\Scripts\python -m pytest -q                       # mock 모드, 어느 PC에서나
$env:DASHBOARD_REAL_TESTS="1"; .\.venv\Scripts\python -m pytest -q tests/test_real_hardware.py
```

실기 테스트는 볼륨·마이크·출력 장치를 바꿨다가 **원래 상태로 되돌리고**, 미디어는 재생 중일 때만 일시정지→재개로 왕복합니다.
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
| `disk_path` | `C:\\` | 기본 드라이브(공간 부족 경고 id `disk_free`) |
| `disk_paths` | (없음) | 디스크 카드에 보일 드라이브 목록(예: `["C:\\", "D:\\"]`). 없으면 Windows 고정 디스크를 모두(최대 4개) |
| `load_score.weights` | cpu 0.4, memory 0.2, gpu 0.3, disk 0.1 | 종합 부하 가중치(합이 1이 되게 자동 정규화) |
| `load_score.smooth_seconds`, `disk_ref_mbps`, `badges` | `5`, `50`, … | 이동평균 구간, 디스크 100% 기준, 원인 배지 기준 |
| `alerts.*` | CPU·GPU 85℃, RAM 90%, C: 10% 미만, 프로세스 CPU 50% 30초 | 경고 기준(`enabled: false`로 끔) |
| `quick_actions` | 6개(7절 표) | 빠른 실행 항목(7절) |
| `ai_usage.providers.*` | 모두 `enabled: false` | 서비스별 AI 슬롯(6-1절) |
| `widgets.weather`, `widgets.calendar` | 키·주소 없음 → 숨김 | 날씨·일정(6-2절) |
| `widgets.forecast` | 좌표 없음 → 숨김 | 상단 띠 12시간 예보(6-2절) |
| `pages` | 6페이지 모두 표시 | 페이지 순서·표시(11장) |
| `kakao.enabled` | `true` | 카카오톡 분할 보기(11-6절) |
| `kakao.keep_minimized_visible` | `true` | 최소화한 카톡 창도 PC 화면에는 안 보이게 숨긴 채 태블릿에 보여 줌(11-6절) |
| `kakao.allow_control` | `true` | 태블릿에서 카톡 창 누르기·스크롤·PC 키보드 연결(11-6절) |
| `pen.enabled` | `false` | 펜 패드 입력을 서버 시작부터 켜 둠(11-7절). 끄면 PC 화면에서 켤 때만 |
| `pen.home_only` | `true` | 집으로 등록한 네트워크에서만 펜 입력을 켬 |
| `pen.home_networks` | `[]` | 집 네트워크 목록(공유기 MAC 해시). PC 화면의 **이 네트워크를 집으로 등록**으로 채움 |
| `google.*`, `schedule.hours` | 연결 안 됨, `[8, 24]` | 구글 연결(11-1절) |
| `ai.model` | `claude-haiku-5-5` | 요약 모델(11-3절) |
| `reentry.*` | 기록 켬, AI 요약 끔 | 작업 재진입(11-4절) |
| `data_dir` | `""`(자동) | 활동·Claude 세션 DB 폴더(11-4절 '기록 위치'). 앱 아이콘 PNG 캐시도 그 아래 `icons/`에 둡니다 |
