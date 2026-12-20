# 깨끗한 PC 설치 시험 체크리스트

친구가 GitHub 링크만 받아 [CLAUDE_SETUP.md](../../CLAUDE_SETUP.md)대로 설치할 때 막히는 곳이 없는지,
아무것도 깔려 있지 않은 Windows에서 미리 확인하는 순서입니다. 실행은 직접 하고, 결과를 표에 적어 주세요.

## 시험 환경 고르기

| 방법 | 되는 Windows | 준비 | 특징 |
|---|---|---|---|
| **A. Windows Sandbox** | Pro·Enterprise·Education | *Windows 기능 켜기/끄기*에서 *Windows 샌드박스* 켜기(재부팅) → [desk-dashboard.wsb](desk-dashboard.wsb) 더블클릭 | 닫으면 모두 사라짐. 가장 깨끗함 |
| **B. 새 로컬 사용자 계정** | Home 포함 모두 | 설정 → 계정 → 기타 사용자 → *계정 추가* → *이 사용자의 로그인 정보가 없습니다* → *Microsoft 계정 없이 사용자 추가* | Python을 *이 사용자만* 설치하면 거의 새 PC와 같음. 시험 후 계정 삭제 |
| C. 친구 PC | – | 친구에게 부탁 | 실제 조건 그대로 |

> 지금 PC(Windows 11 Home)에서는 A가 안 됩니다. **B**를 쓰세요. 계정 만들기·지우기와 비밀번호는 직접 합니다.
> B에서는 시스템 전체에 깔린 프로그램(예: 이 PC의 Python 3.14가 *모든 사용자용*으로 설치돼 있다면)이 보일 수 있습니다. 0단계에서 확인합니다.

## 시험 전에 알아 둘 것

- 샌드박스·새 계정에서는 **태블릿 연결(4·6단계)은 시험하지 않습니다.** 샌드박스는 공유기에서 보이지 않고, 새 계정은 방화벽 설정이 PC 전체에 남기 때문입니다.
- **카카오톡·CPU 온도·GPU 전력**은 그 환경에 프로그램·센서가 없으면 *N/A* 나 *건너뜀* 이 정상입니다.
- Claude로 설치하는 것까지 시험하려면 그 환경에 Claude Code를 설치하고 **직접 로그인**해야 합니다. 그때는 Claude에게
  "https://github.com/starhead0327/desk-dashboard 를 내 PC에 설치해 줘. 저장소의 CLAUDE_SETUP.md 순서대로 해 줘."라고만 말하고, 아래 표대로 지켜봅니다.
- 원래 PC의 `config.json`, `secrets/`, `.env`를 옮기지 마세요. 새로 만들어지는지가 시험 대상입니다.

## 체크리스트

각 줄을 해 보고 **결과**(통과 / 실패 + 메시지)를 적습니다. CLAUDE_SETUP.md의 단계 번호를 따릅니다.

| # | CLAUDE_SETUP 단계 | 할 일 | 통과 기준 | 결과 |
|---|---|---|---|---|
| 1 | 0. 준비 확인 | PowerShell에서 `py -3 --version`, `python --version`, `git --version` | Python·git이 **없다**고 나오면 정상(깨끗한 환경). 있다면 버전을 적기 | |
| 2 | 0. 준비 확인 | Python 설치: python.org 설치 파일(B 방법이면 *Install for all users* 체크 해제) 또는 `winget install Python.Python.3.14` | 새 PowerShell 창에서 `py -3 --version`이 3.12 이상 | |
| 3 | 0. 준비 확인 | git 설치(`winget install Git.Git`) 또는 GitHub에서 **Code → Download ZIP** | `git --version` 또는 ZIP 압축 해제 | |
| 4 | 1. 내려받기와 설치 | `cd $HOME` → `git clone …` → `cd desk-dashboard` → `py -3 -m venv .venv` | 오류 없음 | |
| 5 | 1. 내려받기와 설치 | `.\.venv\Scripts\python -m pip install -r requirements-windows.txt` | 마지막 줄이 `Successfully installed …`. 걸린 시간 적기 | |
| 6 | 2. 설치 확인 | `.\.venv\Scripts\python -m pytest -q` | `passed`만 있고 `failed` 0개(skipped는 괜찮음). 실패하면 실패한 시험 이름 적기 | |
| 7 | 3. 첫 실행 | 새 PowerShell 창에서 `powershell -ExecutionPolicy Bypass -File .\start.ps1` | 창에 접속 안내가 나오고 꺼지지 않음. `config.json`이 새로 생김 | |
| 8 | 3. 첫 실행 | 브라우저에서 `http://localhost:8000/api/health` | `{"ok":true,…}` | |
| 9 | 3. 첫 실행 | 브라우저에서 `http://localhost:8000` | 1번 페이지가 뜨고 CPU·메모리 숫자가 1–2초마다 바뀜 | |
| 10 | 3. 첫 실행 | 방화벽 *python.exe 허용* 창이 뜨면 **취소**(이 시험에서는 열지 않음) | 창이 뜨는지 여부만 적기 | |
| 11 | 5. 자동 실행 | 7번 창을 닫고 `powershell -ExecutionPolicy Bypass -File .\autostart.ps1` → `-Status` | *서버 실행 중(포트 8000): 예*. 시험 후 `-Remove` | |
| 12 | 7. 덱 예시 | `.\.venv\Scripts\python -m tools.apply_deck` (미리 보기만) | 찾은 프로그램·빠질 버튼 목록이 나옴(대부분 빠지는 것이 정상) | |
| 13 | 7. 덱 예시 | `--apply` 후 브라우저 2번(버튼) 페이지 → `--restore` | 3쪽이 보였다가 원래 15칸으로 돌아옴 | |
| 14 | 9. 마지막 확인 | 브라우저 위 막대 **점검** | *고장* 0개(센서·카톡·구글은 *건너뜀/확인 필요*가 정상). 고장 항목 이름 적기 | |
| 15 | 보안 | `git status` | `config.json`·`.venv`·로그가 **안 보임**(모두 git 제외) | |
| 16 | 복구 명령 | `.\.venv\Scripts\python server.py --show-kakao` | 카톡이 없으면 "카톡 창 0개를 … 보이게 했습니다"로 끝나고 오류 없음 | |
| 17 | 정리 | 서버 끄기(`autostart.ps1 -Remove` 후 작업 관리자에서 `python.exe` 종료) → A면 샌드박스 닫기, B면 계정 삭제 | 시험 흔적 없음 | |

## 결과 알려 주기

표를 채워 Claude에게 주면 막힌 단계를 고칩니다. 함께 주면 좋은 것:

- 실패한 줄의 **오류 메시지 마지막 10줄**(토큰이 든 `?token=` 주소는 지우고)
- 5번에서 걸린 시간, 6번의 `passed / skipped` 숫자
- Windows 버전(`winver`)과 시험 방법(A/B/C)
