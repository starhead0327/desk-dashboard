"""경고·AI 서비스 슬롯·날씨/일정 위젯."""
import json
from datetime import datetime

import server
from fastapi.testclient import TestClient

from collectors.ai_usage import AiProviders
from collectors.alerts import AlertEngine
from collectors.widgets import WidgetService, parse_ics


# ---------------- 경고 ----------------
def test_alert_thresholds():
    e = AlertEngine({"cpu_temp_c": 80, "gpu_temp_c": 80, "ram_pct": 90, "disk_free_pct": 10})
    a = e.evaluate(cpu={"temp": 81}, gpus=[{"luid": "L1", "name": "RTX", "temp": 79}, {"luid": "L2", "temp": 90}],
                   ram={"usage": 95}, disk={"path": "C:", "free_pct": 5}, rows=[], now=0)
    ids = {x["id"] for x in a}
    assert ids == {"cpu_temp", "gpu_temp:L2", "ram", "disk_free"}
    g = next(x for x in a if x["card"] == "gpu")
    assert g["target"] == {"type": "breakdown", "kind": "gpu", "gpu": "L2"}
    assert e.evaluate(cpu={"temp": None}, gpus=[], ram=None, disk=None, rows=[], now=0) == []
    assert AlertEngine({"enabled": False}).evaluate(cpu={"temp": 200}, gpus=[], ram=None, disk=None, rows=[], now=0) == []


def test_alert_sustained_process_cpu():
    e = AlertEngine({"proc_cpu_pct": 50, "proc_cpu_seconds": 30})
    row = {"pid": 7, "name": "hog.exe", "cpu_avg": 60.0}
    assert e.evaluate(cpu=None, gpus=[], ram=None, disk=None, rows=[row], now=100) == []
    assert e.evaluate(cpu=None, gpus=[], ram=None, disk=None, rows=[row], now=129) == []
    a = e.evaluate(cpu=None, gpus=[], ram=None, disk=None, rows=[row], now=131)
    assert a and a[0]["target"] == {"type": "process", "pid": 7, "name": "hog.exe"}
    # 한 번 기준 아래로 내려가면 다시 처음부터 센다
    e.evaluate(cpu=None, gpus=[], ram=None, disk=None, rows=[{**row, "cpu_avg": 10}], now=132)
    assert e.evaluate(cpu=None, gpus=[], ram=None, disk=None, rows=[row], now=150) == []


def test_alerts_in_state(cfg):
    cfg["alerts"] = {**cfg["alerts"], "ram_pct": 1, "proc_cpu_pct": 0.0, "proc_cpu_seconds": 0}
    with TestClient(server.create_app(cfg)) as c:
        al = c.get("/api/state").json()["alerts"]
        assert any(a["id"] == "ram" for a in al) and any(a["card"] == "proc" for a in al)


# ---------------- AI 서비스 슬롯 ----------------
def test_ai_providers_disabled_by_default(client):
    assert len(client.get("/api/state").json()["ai_providers"]) == 4  # mock: 네 서비스 샘플
    p = AiProviders(server.load_config()["ai_usage"]["providers"], server.BASE_DIR, mock=False)
    assert p.get() == []  # 실제 모드 기본값은 모두 비활성


def test_ai_providers_read_local_json(tmp_path):
    (tmp_path / "ai_usage_gemini.json").write_text(json.dumps({"session": {"used": 3, "limit": 4}}), encoding="utf-8")
    p = AiProviders({"gemini": {"enabled": True}, "chatgpt": {"enabled": True}, "claude": {"enabled": False}},
                    tmp_path, mock=False)
    out = {x["id"]: x for x in p.get()}
    assert set(out) == {"gemini", "chatgpt"}
    assert out["gemini"]["available"] and out["gemini"]["provider"] == "Gemini" and out["gemini"]["session"]["percent"] == 75
    assert out["chatgpt"]["available"] is False and "없음" in out["chatgpt"]["error"]


# ---------------- 위젯 ----------------
def test_widgets_hidden_without_keys(monkeypatch):
    monkeypatch.delenv("OPENWEATHER_API_KEY", raising=False)
    monkeypatch.delenv("DASHBOARD_CALENDAR_ICS_URL", raising=False)
    w = WidgetService(server.load_config()["widgets"], mock=False)
    assert w.get() == {"weather": None, "calendar": None}
    w.start()
    assert w._thread is None  # 아무것도 설정 안 됐으면 네트워크 스레드도 없음
    w2 = WidgetService({"weather": {"api_key": "k"}}, mock=False)  # 키만 있고 위치가 없으면 비활성
    assert w2.get()["weather"] is None


def test_widgets_mock_and_fetch_failure(monkeypatch):
    assert WidgetService({}, mock=True).get()["weather"]["temp"] is not None
    w = WidgetService({"weather": {"api_key": "k", "city": "Seoul"}}, mock=False)
    assert w.get()["weather"] == {"available": False, "error": "불러오는 중"}

    def boom():
        raise OSError("network down")
    monkeypatch.setattr(w.adapters["weather"], "fetch", boom)
    w._refresh("weather", w.adapters["weather"])
    got = w.get()["weather"]
    assert got["available"] is False and got["error"] == "OSError" and "k" not in json.dumps(got)


def test_parse_ics():
    now = datetime(2026, 12, 18, 10, 0).astimezone()
    tz = now.strftime("%z")
    ics = "\r\n".join([
        "BEGIN:VCALENDAR",
        "BEGIN:VEVENT", "DTSTART:20261218T120000", "DTEND:20261218T130000", "SUMMARY:점심\\, 팀", "END:VEVENT",
        "BEGIN:VEVENT", "DTSTART;VALUE=DATE:20261219", "SUMMARY:종일 일정", "END:VEVENT",
        "BEGIN:VEVENT", "DTSTART:20261218T080000", "DTEND:20261218T090000", "SUMMARY:지난 일정", "END:VEVENT",
        "BEGIN:VEVENT", "DTSTART:20261218T093000", "DTEND:20261218T110000", "SUMMARY:진행 중", "END:VEVENT",
        "BEGIN:VEVENT", "DTSTART:20261225T100000", "SUMMARY:먼 일정", "END:VEVENT",
        "BEGIN:VEVENT", "DTSTART:20261218T150000", "STATUS:CANCELLED", "SUMMARY:취소", "END:VEVENT",
        "BEGIN:VEVENT", "DTSTART:20261218T160000", "SUMMARY:아주 긴 제목이 다음 줄로", " 접힘", "END:VEVENT",
        "END:VCALENDAR"])
    ev = parse_ics(ics, now=now, days=2, limit=10)
    assert [e["title"] for e in ev] == ["진행 중", "점심, 팀", "아주 긴 제목이 다음 줄로접힘", "종일 일정"]
    assert ev[0]["ongoing"] and ev[-1]["all_day"] and tz


def test_state_has_extension_fields(client):
    d = client.get("/api/state").json()
    assert d["widgets"]["weather"]["temp"] is not None and d["widgets"]["calendar"]["events"]


def test_dotenv_loader(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("# 주석\nOPENWEATHER_API_KEY='abc'\nexport DASHBOARD_X=1\nBROKEN\nEXISTING=new\n", encoding="utf-8")
    monkeypatch.delenv("OPENWEATHER_API_KEY", raising=False)
    monkeypatch.delenv("DASHBOARD_X", raising=False)
    monkeypatch.setenv("EXISTING", "old")
    loaded = server.load_dotenv(f)
    import os
    assert os.environ["OPENWEATHER_API_KEY"] == "abc" and os.environ["DASHBOARD_X"] == "1"
    assert os.environ["EXISTING"] == "old" and "EXISTING" not in loaded
    monkeypatch.delenv("OPENWEATHER_API_KEY")
    monkeypatch.delenv("DASHBOARD_X")


def test_ics_unescape_and_valarm():
    from collectors.widgets import _ics_unescape
    assert _ics_unescape("a\\\\nb") == "a\\nb"      # 이스케이프된 역슬래시 뒤의 n은 줄바꿈이 아님
    assert _ics_unescape("x\\, y\\; z\\nw") == "x, y; z w"
    now = datetime(2026, 12, 18, 10, 0).astimezone()
    ics = "BEGIN:VEVENT\nDTSTART:20261218T120000\nBEGIN:VALARM\nSUMMARY:알람\nEND:VALARM\nSUMMARY:진짜 제목\nEND:VEVENT"
    assert parse_ics(ics, now=now)[0]["title"] == "진짜 제목"


def test_power_stale_refresh_does_not_overwrite(monkeypatch):
    from controllers.power import PowerController
    p = PowerController(mock=True)
    p.state()
    target = next(x["guid"] for x in p.state()["plans"] if not x["active"])
    old = p._read()  # 전환 전 목록
    orig_read = p._read
    calls = {"n": 0}

    def slow_read():
        calls["n"] += 1
        if calls["n"] == 1:  # 백그라운드 조회가 전환 전 값을 읽은 상태로 늦게 끝나는 상황
            p.set_plan(target)
            return old
        return orig_read()
    monkeypatch.setattr(p, "_read", slow_read)
    p._refresh()
    assert p.state()["active"] == target
