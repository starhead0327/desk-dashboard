"""작업 표시줄 위젯(ai-usage-widget) usage.json 읽기."""
import json
import os
from datetime import datetime, timedelta, timezone

from collectors.ai_widget import WidgetUsage, default_data_dir, level_of, summarize

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 18, 3, 0, tzinfo=KST)


def iso(**kw):
    return (NOW + timedelta(**kw)).isoformat()


def report(**over):
    r = {
        "updated_at": iso(minutes=-1),
        "providers": [
            {"id": "claude", "name": "Claude", "status": "ok", "fetched_at": iso(minutes=-1), "plan": None, "error": None,
             "metrics": [{"label": "5시간 한도", "used_pct": 40.0, "resets_at": iso(hours=2)},
                         {"label": "주간 한도", "used_pct": 95.5, "resets_at": iso(days=3)},
                         {"label": "주간 한도 (Fable)", "used_pct": 0.0, "resets_at": iso(days=3)},
                         {"label": "주간 한도 (Opus)", "used_pct": 7.0, "resets_at": iso(days=3)}]},
            {"id": "chatgpt", "name": "ChatGPT", "status": "error", "fetched_at": None, "plan": "Pro",
             "error": "Codex CLI 응답 없음", "metrics": []},
            {"id": "antigravity", "name": "Antigravity", "status": "ok", "fetched_at": iso(minutes=-1), "plan": None,
             "error": None,
             "metrics": [{"label": "5시간 한도", "used_pct": 0.0, "resets_at": None, "group": "Gemini"},
                         {"label": "주간 한도", "used_pct": 60.0, "resets_at": iso(minutes=-5), "group": "Gemini"},
                         {"label": "주간 한도", "used_pct": 12.0, "resets_at": None, "group": "Claude·GPT"}]},
        ],
    }
    r.update(over)
    return r


def test_summarize_rules():
    d = summarize(report(), NOW)
    assert d["available"] and not d["outdated"] and d["age_s"] == 60
    claude, chatgpt, ag = d["services"]
    # 모델별 추가 한도는 0%면 숨기고, 쓰기 시작하면 보인다
    assert [l["label"] for l in claude["limits"]] == ["5시간 한도", "주간 한도", "주간 한도 (Opus)"]
    assert claude["limits"][0]["reset_in_s"] == 7200 and claude["limits"][0]["state"] == "ok"
    assert claude["limits"][1]["level"] == "danger"
    # 실패한 서비스는 오류 문구와 함께 빈 한도
    assert chatgpt["status"] == "error" and chatgpt["limits"] == [] and chatgpt["error"] and chatgpt["plan"] == "Pro"
    unused, reset, unknown = ag["limits"]
    assert unused["state"] == "unused" and unused["pct"] == 0
    # 리셋 시각이 지난 한도는 옛 사용률을 버린다
    assert reset["state"] == "reset" and reset["pct"] is None and reset["reset_in_s"] is None
    assert unknown["state"] == "unknown" and unknown["group"] == "Claude·GPT"
    assert d["worst_pct"] == 95.5 and d["worst_level"] == "danger"


def test_summarize_outdated_and_settings_filter():
    d = summarize(report(updated_at=iso(minutes=-20)), NOW, services={"claude"}, plans={"claude": "Max 5x"})
    assert d["outdated"] is True
    assert [s["id"] for s in d["services"]] == ["claude"] and d["services"][0]["plan"] == "Max 5x"


def test_level_thresholds_match_widget():
    assert [level_of(v) for v in (None, 0, 69.9, 70, 89.9, 90)] == \
        ["unknown", "normal", "normal", "warning", "warning", "danger"]


def test_widget_usage_reads_file_and_settings(tmp_path):
    (tmp_path / "usage.json").write_text(json.dumps(report(), ensure_ascii=False), encoding="utf-8")
    (tmp_path / "settings.json").write_text(json.dumps({"services": ["claude", "antigravity"], "plans": {"antigravity": "AI Pro"}}),
                                            encoding="utf-8-sig")
    w = WidgetUsage({"path": str(tmp_path / "usage.json")})
    d = w.get(NOW)
    assert d["available"] and d["source"] == "ai-usage-widget"
    assert [s["id"] for s in d["services"]] == ["claude", "antigravity"]
    assert d["services"][1]["plan"] == "AI Pro"


def test_widget_usage_missing_broken_and_cache(tmp_path):
    path = tmp_path / "usage.json"
    w = WidgetUsage({"path": str(path)})
    assert w.get(NOW) == {"available": False, "reason": "not_installed"}

    path.write_text(json.dumps(report(), ensure_ascii=False), encoding="utf-8")
    assert w.get(NOW)["available"]
    # 위젯이 쓰는 도중처럼 깨진 파일: 마지막으로 읽은 값을 계속 보여 준다
    path.write_text("{ not json", encoding="utf-8")
    os.utime(path, ns=(1, 1))
    d = w.get(NOW)
    assert d["available"] and d["error"] == "JSONDecodeError" and d["services"]

    fresh = WidgetUsage({"path": str(path)})
    d = fresh.get(NOW)
    assert d["available"] is False and d["reason"] == "read_error"


def test_widget_usage_disabled_and_mock(tmp_path):
    assert WidgetUsage({"enabled": False, "path": str(tmp_path / "x.json")}).get(NOW)["reason"] == "disabled"
    d = WidgetUsage(mock=True).get(NOW)
    assert d["available"] and d["source"] == "mock" and len(d["services"]) == 3


def test_default_data_dir_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_USAGE_WIDGET_DATA_DIR", str(tmp_path))
    assert default_data_dir() == tmp_path


def test_state_includes_ai_widget(client):
    d = client.get("/api/state").json()
    assert d["ai_widget"]["available"] and d["ai_widget"]["source"] == "mock"
    assert "ai_widget" not in d["errors"]


def test_review_fixes_match_widget(tmp_path):
    # 리셋이 지난 모델별 한도는 0%였어도 "리셋됨"으로 남는다(위젯과 같은 판정 순서)
    r = report()
    r["providers"][0]["metrics"].append({"label": "주간 한도 (Sonnet)", "used_pct": 0.0, "resets_at": iso(minutes=-1)})
    labels = [(l["label"], l["state"]) for l in summarize(r, NOW)["services"][0]["limits"]]
    assert ("주간 한도 (Sonnet)", "reset") in labels
    # settings.json에 모르는 서비스만 있으면 전부 표시
    (tmp_path / "usage.json").write_text(json.dumps(report(), ensure_ascii=False), encoding="utf-8")
    (tmp_path / "settings.json").write_text(json.dumps({"services": ["unknown"]}), encoding="utf-8")
    assert len(WidgetUsage({"path": str(tmp_path / "usage.json")}).get(NOW)["services"]) == 3
    # 잘못된 설정 값도 시작을 막지 않는다, 상대 경로는 base_dir 기준
    w = WidgetUsage({"path": "usage.json", "outdated_minutes": "abc"}, base_dir=tmp_path)
    assert w.outdated_minutes == 15.0 and w.path == tmp_path / "usage.json" and w.get(NOW)["available"]
    assert WidgetUsage("bad").enabled is True
