# Claude로 설치하기

이 파일은 **이 저장소 링크를 받은 AI 코딩 도우미(Claude 등)** 가 다른 사람의 Windows PC에 desk-dashboard를 설치할 때 따라 할 순서입니다.
사람이 읽어도 됩니다. 기능 설명과 세부 설정은 [README.md](README.md)에 있고, 여기서는 **순서와 누가 무엇을 하는지**만 정리합니다.

> Claude에게 맡길 때 이렇게 말하면 됩니다:
> "https://github.com/starhead0327/desk-dashboard 를 내 PC에 설치해 줘. 저장소의 CLAUDE_SETUP.md 순서대로 해 줘."

## 설치하는 AI가 지킬 것

- **비밀값을 출력하지 않는다.** `config.json`에는 태블릿 접속 토큰(`api_token`)이 들어 있다. 파일을 통째로 출력하거나 토큰을 채팅에 적지 않는다. 고칠 때는 필요한 키만 프로그램으로 바꾼다.
  `secrets/`(구글 인증), `.env`(API 키)도 마찬가지다. 이 파일들은 `.gitignore`에 들어 있으니 커밋하지 않는다.
- **토큰이 찍히는 출력을 읽지 않는다.** 서버는 시작할 때 토큰이 든 접속 주소를 콘솔과 로그에 남긴다.
  그래서 실제 서버(포트 8000)는 AI의 셸에서 띄우지 않고 `autostart.ps1`(창 없이 실행)이나 사람이 연 창에서 띄운다.
  `%LOCALAPPDATA%\desk-dashboard\server.log`, `server.out.log`도 통째로 읽지 말고, 필요하면 `Select-String`으로 오류 줄만 본다.
- **사람이 직접 하는 일**은 사람에게 넘긴다: 비밀번호·구글 로그인·권한 동의, 관리자 권한 창 승인, 공유기 관리 화면 로그인.
- **먼저 묻고 하는 일**: 프로그램 설치(Python, LibreHardwareMonitor 등), Windows 방화벽·네트워크 프로필 변경, `~/.claude/settings.json` 수정, 공유기 설정 변경, 시작 프로그램 등록, 덱(버튼 페이지) 덮어쓰기.
- PowerShell 실행 정책을 바꾸지 않는다. 스크립트가 막히면 `powershell -ExecutionPolicy Bypass -File .\스크립트.ps1`처럼 그 실행에만 허용한다.
- 포트 8000에서 이미 무언가 돌고 있으면 멈추지 말고 사람에게 확인한다. 시험용 서버는 다른 포트(예: 8123)와 `--mock`으로 띄운다.

## 0. 준비 확인

```powershell
[Environment]::OSVersion.Version        # Windows 10/11
py -3 --version                          # 또는 python --version. 3.12 이상 권장(3.14에서 검증)
git --version
```

- Python이 없으면 사람에게 묻고 설치한다(예: `winget install Python.Python.3.14`). git이 없으면 GitHub에서 ZIP으로 받아도 된다.
- 태블릿은 PC와 **같은 공유기(같은 Wi-Fi)** 에 있어야 한다. 게스트 Wi-Fi는 기기끼리 막혀 있는 경우가 많다.

## 1. 내려받기와 설치

```powershell
cd $HOME                                 # 원하는 폴더. 문서 폴더는 OneDrive로 옮겨져 있을 수 있음
git clone https://github.com/starhead0327/desk-dashboard.git
cd desk-dashboard
py -3 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-windows.txt
```

경로에 한글이 있어도 동작한다. 이후 명령은 모두 이 폴더에서 실행한다.

## 2. 설치 확인 (테스트)

```powershell
.\.venv\Scripts\python -m pytest -q
```

가짜 데이터(mock)로 돌아서 PC 상태를 바꾸지 않는다. 몇 개는 환경에 따라 건너뛴다(skipped). 실패가 있으면 다음 단계로 가기 전에 원인을 본다.

## 3. 첫 실행

두 방법 중 하나. **AI의 셸에서 `start.ps1`을 실행하지 않는다**(서버가 계속 돌아 셸이 막히고, 콘솔에 토큰이 찍힌다).

- **자동 실행으로 켜기(권장, 사람에게 묻고)**: 5단계의 `autostart.ps1`. 창 없이 켜지고 다음 로그인 때도 켜진다.
- **사람이 직접 켜기**: 사람이 PowerShell 창을 열어 이 폴더에서 `powershell -ExecutionPolicy Bypass -File .\start.ps1`. 창을 닫으면 서버도 꺼진다.

- 처음 실행하면 `config.example.json`을 복사해 `config.json`을 만들고 접속 토큰을 자동으로 만든다.
- 확인(AI가 해도 됨): `http://localhost:8000/api/health` 가 `{"ok":true,…}`. PC 브라우저에서 `http://localhost:8000` 이 열린다.
- 사람이 켠 창에 방화벽·공용 네트워크 경고가 나오면 4단계로. 경고 여부는 사람에게 물어본다.

## 4. Windows 방화벽 (사람이 관리자 PowerShell에서)

태블릿이 PC에 접속하려면 TCP 8000을 **개인 네트워크, 같은 공유기 안쪽**에만 열어야 한다.
명령은 README [3-1절](README.md#3-1-windows-방화벽-허용-개인-네트워크-프로필만-tcp-8000)에 있다.
AI는 명령을 보여 주고 사람이 관리자 PowerShell에서 실행하게 한다(또는 사람이 승인하면 실행).
처음 서버를 켤 때 Windows가 *python.exe 허용* 창을 띄우면 **개인 네트워크만** 체크하고 허용한다.

## 5. 로그인할 때 자동 실행 (선택, 사람에게 묻고)

```powershell
powershell -ExecutionPolicy Bypass -File .\autostart.ps1           # 시작 프로그램에 바로가기 하나 등록 + 지금 창 없이 실행
powershell -ExecutionPolicy Bypass -File .\autostart.ps1 -Status   # 확인
```

이미 `start.ps1`로 켠 서버가 있으면 먼저 그 창을 닫는다(포트 8000이 쓰이고 있으면 새로 켜지 않는다).
로그: `%LOCALAPPDATA%\desk-dashboard\server.log`.

## 6. 태블릿 연결

1. PC에서 `http://localhost:8000` → 위쪽 띠의 **태블릿 연결** → QR이 뜬다.
2. 태블릿 카메라로 QR을 찍어 링크를 연다. 주소와 토큰이 태블릿 브라우저에 저장된다.
3. 이후에는 태블릿 Chrome에서 `http://<PC 주소>:8000`. Chrome 메뉴 → *홈 화면에 추가*.
4. PC 주소가 바뀌면 연결이 끊긴다. 공유기에서 PC에 주소를 고정해 두면 좋다(README [3-2절](README.md#3-2-노트북-ip-고정-공유기-dhcp-주소-예약), 공유기 로그인은 사람이).

## 7. 버튼 페이지(덱) 예시 넣기 (선택)

기본 덱은 15칸 한 쪽이다. [deck.example.json](deck.example.json)에 3쪽(기본 / 게임 / 작업) 예시가 있다.
원래 사용자의 습관(게임·코딩·카톡)에 맞춘 구성이므로, **넣기 전에 사람에게 보여 주고 원하는지 묻는다.**

```powershell
.\.venv\Scripts\python -m tools.apply_deck            # 미리 보기: 이 PC에서 찾은 프로그램, 들어갈 버튼, 빠질 버튼
.\.venv\Scripts\python -m tools.apply_deck --apply    # 지금 덱을 백업하고 예시로 바꿈(서버가 켜져 있어야 함)
.\.venv\Scripts\python -m tools.apply_deck --restore  # 백업한 덱으로 되돌리기
```

- 백업은 처음 `--apply` 할 때 한 번만 만든다. 예시를 고쳐 여러 번 넣어도 `--restore`는 맨 처음 덱으로 돌아간다.
  백업한 덱의 프로그램 경로가 그사이 없어졌으면(외장 드라이브 등) 되돌리기가 거절되니, 그 버튼은 편집 화면에서 다시 만든다.
- 크롬·VS Code·카카오톡 같은 프로그램은 흔한 설치 경로에서 찾고, 이 PC에 없으면 그 버튼(또는 그 단계)을 뺀다.
- 오버워치·롤·디스코드는 대시보드 내장 동작이라 런처가 설치돼 있으면 된다. 없으면 누를 때 "찾지 못했습니다"로 실패한다.
- 전원 끄기·화면 잠금·모니터 끄기 버튼은 두 번 눌러야 실행된다.
- 다른 버튼을 원하면 PC에서 `http://localhost:8000` → 버튼 페이지 → **✎ 편집**으로 고친다(README [11-9절](README.md#11-9-버튼-페이지-스트림덱처럼)).
  예시 파일을 고쳐 다시 `--apply` 해도 된다.

## 8. 선택 기능

필요한 것만 사람에게 물어 켠다. 각 절차는 README에 있다.

| 기능 | README | 누가 무엇을 |
|---|---|---|
| CPU 온도 | 5장 | LibreHardwareMonitor 설치(묻고), 관리자 실행과 *Remote Web Server* 켜기는 사람이 |
| 구글 캘린더·할 일 | 11-1 | Google Cloud 프로젝트·OAuth 클라이언트 만들기와 로그인은 사람이. 내려받은 JSON을 `secrets/credentials.json`에 두고 `server.py --google-login` |
| Claude Code 작업 현황 | 11-2 | `python -m hooks.install --print`로 조각을 출력. `~/.claude/settings.json`에 붙이는 건 사람에게 묻고 |
| Claude 요약(API 키) | 11-3 | 키는 사람이 `.env`에 넣는다. AI는 키를 보거나 출력하지 않는다 |
| AI 사용량 | 6-0 | 별도 위젯(ai-usage-widget)을 쓸 때만 |
| 카카오톡 분할 보기 | 11-6 | PC 카톡이 켜져 있으면 바로 동작. 설정 없음 |
| 펜 패드 | 11-7 | 기본 꺼짐. 켜는 건 PC 화면에서만 |

## 9. 마지막 확인

- PC 화면 위 막대의 **점검** 버튼: 기능 13가지를 한 번씩 돌려 보고 정상 / 확인 필요 / 고장을 보여 준다(README 11-8).
- 태블릿에서 1번 페이지 숫자가 1–2초마다 바뀌고, 볼륨 버튼이 PC 볼륨을 바꾸면 연결된 것이다.
- 접속이 안 되면: 같은 Wi-Fi인지 → PC 주소가 맞는지 → 방화벽(4단계)과 *python.exe 차단* 규칙 → 네트워크 프로필이 개인인지 순서로 본다.

## 설정 파일 요약

- `config.json`: 이 PC의 설정(토큰, 덱, 페이지 순서 등). git에서 제외. 기본값은 `config.example.json`, 항목 설명은 README 10장.
- `%LOCALAPPDATA%\desk-dashboard\`: 로그와 로컬 데이터(활동 기록, 카톡 최근 방, 아이콘 캐시). 밖으로 보내지 않는다.
- `secrets/`, `.env`: 구글 인증과 API 키. git에서 제외.
