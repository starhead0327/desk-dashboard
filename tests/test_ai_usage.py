import json
from datetime import datetime, timedelta, timezone

from collectors.ai_usage import AiUsageService, UsageAdapter, normalize, register_adapter


def svc(tmp_path, **cfg):
    base = {"adapter": "file", "path": "u.json", "fallback_to_sample": True, "stale_after_minutes": 60}
    base.update(cfg)
    return AiUsageService(base, tmp_path, mock=False)


def write(tmp_path, data):
    (tmp_path / "u.json").write_text(json.dumps(data), encoding="utf-8")


def test_file_used_limit_and_percent(tmp_path):
    now = datetime.now(timezone.utc).isoformat()
    write(tmp_path, {"provider": "Claude", "updated_at": now,
                     "session": {"used": 30, "limit": 120}, "weekly": {"percent": 58.26}})
    d = svc(tmp_path).get()
    assert d["source"] == "file" and d["error"] is None and d["stale"] is False
    assert d["session"]["percent"] == 25.0 and d["weekly"]["percent"] == 58.3


def test_missing_file_falls_back_to_sample(tmp_path):
    d = svc(tmp_path).get()
    assert d["available"] and d["source"] == "sample" and "u.json" in d["error"]
    assert 0 <= d["session"]["percent"] <= 100


def test_malformed_file(tmp_path):
    (tmp_path / "u.json").write_text("{oops", encoding="utf-8")
    d = svc(tmp_path).get()
    assert d["source"] == "sample" and d["error"]


def test_no_fallback_returns_unavailable(tmp_path):
    d = svc(tmp_path, fallback_to_sample=False).get()
    assert d["available"] is False and d["error"]


def test_stale_and_clamp(tmp_path):
    old = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    write(tmp_path, {"updated_at": old, "session": {"percent": 140}, "weekly": "bad"})
    d = svc(tmp_path).get()
    assert d["stale"] is True and d["session"]["percent"] == 100.0 and d["weekly"] is None


def test_unknown_adapter_and_custom_adapter(tmp_path):
    d = svc(tmp_path, adapter="nope").get()
    assert d["available"] and "nope" in d["error"]

    class Fixed(UsageAdapter):
        name = "fixed"

        def fetch(self):
            return {"provider": "X", "session": {"percent": 12}, "weekly": {"used": 1, "limit": 4}}
    register_adapter("fixed", Fixed)
    d = svc(tmp_path, adapter="fixed").get()
    assert d["source"] == "fixed" and d["session"]["percent"] == 12 and d["weekly"]["percent"] == 25


def test_normalize_handles_garbage():
    d = normalize({"session": {"used": "abc", "limit": 0}, "weekly": {"percent": float("nan")}})
    assert d["session"]["percent"] is None and d["weekly"]["percent"] is None
