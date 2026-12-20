"""공개 저장소 점검: 비밀값·개인 설정 파일이 git에 들어가지 않게 지킨다(새 커밋 전에 테스트가 잡도록).
실제 키를 몰라도 잡히는 모양(Anthropic·OpenAI·구글 키, OAuth 토큰, 개인 키)과 개인 파일 이름만 본다."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(not GIT or not (ROOT / ".git").exists(), reason="git 저장소가 아님")

SECRET_PATTERNS = {
    "Anthropic 키": r"sk-ant-[A-Za-z0-9_\-]{20,}",
    "OpenAI 키": r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}",
    "구글 API 키": r"AIza[0-9A-Za-z_\-]{35}",
    "구글 OAuth 클라이언트 비밀": r"GOCSPX-[A-Za-z0-9_\-]{20,}",
    "구글 액세스 토큰": r"ya29\.[A-Za-z0-9_\-]{20,}",
    "구글 리프레시 토큰": r"\b1//0[A-Za-z0-9_\-]{30,}",
    "GitHub 토큰": r"\bgh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}",
    "개인 키": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
}
PRIVATE_FILES = re.compile(r"(^|/)(config\.json|\.env|token\.json|credentials\.json|anthropic_api_key\.txt|kakao_(parked|recent)\.json"
                           r"|deck\.backup\.json|ai_usage\.json)$|^(secrets|data|sandbox)/|\.(db|db-wal|db-shm|log)$")


def _tracked() -> list[str]:
    out = subprocess.run([GIT, "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def test_private_files_are_not_tracked():
    bad = [p for p in _tracked() if PRIVATE_FILES.search(p)]
    assert not bad, f"개인 설정·비밀 파일이 git에 들어 있습니다: {bad}"


def test_private_files_are_ignored():
    names = ["config.json", ".env", "secrets/token.json", "secrets/credentials.json", "data/activity.db", "sandbox/x.py"]
    r = subprocess.run([GIT, "-C", str(ROOT), "check-ignore", *names], capture_output=True, text=True)
    assert set(r.stdout.split()) == set(names), "이 파일들은 .gitignore 대상이어야 합니다"


def test_no_secret_shaped_strings_in_tracked_files():
    hits = []
    for rel in _tracked():
        p = ROOT / rel
        if p.suffix.lower() in (".png", ".jpg", ".ico", ".gif", ".webp") or not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for name, pat in SECRET_PATTERNS.items():
            if re.search(pat, text):
                hits.append(f"{rel}: {name}")
    assert not hits, f"비밀값 모양의 문자열: {hits}"


def test_example_deck_has_no_personal_paths():
    text = (ROOT / "deck.example.json").read_text(encoding="utf-8")
    assert not re.search(r"[A-Za-z]:[\\/]+Users[\\/]+", text), "예시 덱은 %USERPROFILE% 같은 자리표시자만 쓴다"
