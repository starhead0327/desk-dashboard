import os
import sys
from pathlib import Path

import pytest

# 모든 테스트는 기본적으로 mock 모드 (하드웨어/OS 무관하게 통과해야 함)
ROOT = Path(__file__).resolve().parents[1]
os.environ["DASHBOARD_MOCK"] = "1"
# 사용자 로컬 config.json(토큰 등)에 영향받지 않도록 커밋된 기본 설정을 쓰고, LAN 모드는 끈 상태로 시작
os.environ["DASHBOARD_CONFIG"] = str(ROOT / "config.example.json")
os.environ["DASHBOARD_LAN_MODE"] = "0"
os.environ.pop("DASHBOARD_API_TOKEN", None)
sys.path.insert(0, str(ROOT))

import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def cfg():
    c = server.load_config()
    assert c["mock"] is True
    return c


@pytest.fixture
def client(cfg):
    with TestClient(server.create_app(cfg)) as c:
        yield c
