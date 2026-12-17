import os
import sys
from pathlib import Path

import pytest

# 모든 테스트는 기본적으로 mock 모드 (하드웨어/OS 무관하게 통과해야 함)
os.environ["DASHBOARD_MOCK"] = "1"
os.environ.pop("DASHBOARD_LAN_MODE", None)
os.environ.pop("DASHBOARD_API_TOKEN", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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
