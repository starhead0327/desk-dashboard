"""깨끗한 PC 설치 시험 자료(docs/clean-install)가 쓸 수 있는 상태인지 확인한다.

- .wsb는 Windows Sandbox가 읽는 XML이어야 하고, 이 PC의 폴더를 샌드박스에 연결하지 않아야 한다(개인 경로가 공개 저장소에 남지 않게).
- 체크리스트가 가리키는 명령·파일이 저장소에 실제로 있어야 한다(이름이 바뀌면 시험이 깨지게).
"""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "clean-install"
WSB = DOC / "desk-dashboard.wsb"
CHECK = DOC / "checklist.md"


def test_wsb_is_valid_sandbox_config():
    root = ET.parse(WSB).getroot()
    assert root.tag == "Configuration"
    assert root.findtext("Networking") == "Enable"          # git clone·pip install에 필요
    assert int(root.findtext("MemoryInMB")) >= 4096
    allowed = {"Networking", "MemoryInMB", "ClipboardRedirection", "AudioInput", "VideoInput",
               "PrinterRedirection", "ProtectedClient", "LogonCommand", "vGPU"}
    assert {c.tag for c in root} <= allowed


def test_wsb_maps_no_host_folders_or_personal_paths():
    text = WSB.read_text(encoding="utf-8")
    root = ET.parse(WSB).getroot()
    assert root.find("MappedFolders") is None
    assert not re.search(r"[A-Za-z]:\\Users\\", text)
    assert "HostFolder" not in text
    cmd = root.findtext("LogonCommand/Command") or ""
    assert "github.com/starhead0327/desk-dashboard" in cmd


def test_checklist_follows_claude_setup_steps():
    text = CHECK.read_text(encoding="utf-8")
    setup = (ROOT / "CLAUDE_SETUP.md").read_text(encoding="utf-8")
    heads = dict(re.findall(r"^## (\d+)\. (.+)$", setup, re.M))
    steps = re.findall(r"^\| \d+ \| (\d+)\. ([^|]+?) \|", text, re.M)
    assert {n for n, _ in steps} >= {"0", "1", "2", "3", "5", "7", "9"}
    for n, name in steps:   # 체크리스트의 단계 번호·이름이 CLAUDE_SETUP.md의 제목과 맞아야 한다
        assert n in heads, n
        for word in name.split():
            assert word in heads[n], (n, word, heads[n])
    assert "Home" in text and "새 로컬 사용자 계정" in text   # Home에는 Sandbox가 없다는 안내와 대안


def test_checklist_commands_exist_in_repo():
    text = CHECK.read_text(encoding="utf-8")
    for f in ("start.ps1", "autostart.ps1", "requirements-windows.txt", "tools/apply_deck.py", "server.py", "CLAUDE_SETUP.md"):
        assert (ROOT / f).exists(), f
    assert "--show-kakao" in text and "--show-kakao" in (ROOT / "server.py").read_text(encoding="utf-8")
    ps = (ROOT / "autostart.ps1").read_text(encoding="utf-8")
    assert "-Status" in text and "Status" in ps and "Remove" in ps
    deck = (ROOT / "tools" / "apply_deck.py").read_text(encoding="utf-8")
    assert '"--apply"' in deck and '"--restore"' in deck
    for link in re.findall(r"\]\(([^)#]+)\)", text):
        if not link.startswith("http"):
            assert (DOC / link).resolve().exists(), link
