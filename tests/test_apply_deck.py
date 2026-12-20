"""deck.example.json + tools.apply_deck: 이 PC에 있는 프로그램만 넣고, 결과가 덱 검사를 통과하는가."""
import json
from pathlib import Path

from controllers.deck import Deck
from tools.apply_deck import EXAMPLE, resolve

SERVER_ACTIONS = {k: (k, lambda: None, False) for k in ("media_play_pause", "media_next", "media_prev", "mic_mute")}   # server.py가 더하는 동작
EX = json.loads(Path(EXAMPLE).read_text(encoding="utf-8"))


def _expand(p):
    return p.replace("%LOCALAPPDATA%", r"C:\U\AppData\Local").replace("%ProgramFiles%", r"C:\PF") \
            .replace("%ProgramFiles(x86)%", r"C:\PF86").replace("%USERPROFILE%", r"C:\U")


def _labels(pages, name):
    return [b["label"] for p in pages if p["name"] == name for b in p["buttons"]]


def test_all_apps_found_keeps_every_button_and_passes_validation():
    pages, skipped, found = resolve(EX, exists=lambda p: True, expand=_expand)
    assert skipped == [] and set(found) == set(EX["apps"])
    assert [len(p["buttons"]) for p in pages] == [len(p["buttons"]) for p in EX["pages"]]
    assert found["chrome"] == r"C:\PF\Google\Chrome\Application\chrome.exe"   # 첫 후보
    d = Deck(mock=True, extra_actions=SERVER_ACTIONS, exists_fn=lambda p: True)
    _, errors = d.validate(pages, strict=True)
    assert errors == []


def test_missing_apps_drop_steps_or_buttons():
    have = {r"C:\PF\Google\Chrome\Application\chrome.exe"}   # 크롬만 있는 PC
    pages, skipped, found = resolve(EX, exists=lambda p: p in have, expand=_expand)
    assert found == {"chrome": r"C:\PF\Google\Chrome\Application\chrome.exe"}
    assert "크롬" in _labels(pages, "기본") and "VS Code" not in _labels(pages, "기본")
    start = [b for p in pages for b in p["buttons"] if b["label"] == "작업 시작"][0]
    assert start["steps"] == [{"type": "open", "target": r"C:\PF\Google\Chrome\Application\chrome.exe"}]   # 크롬만, 기다리기 없이
    assert any("작업 시작" in s and "단계만" in s for s in skipped)
    assert "전원 끄기" in _labels(pages, "기본") and "오버워치" in _labels(pages, "게임")   # 내장 동작은 그대로
    _, errors = Deck(mock=True, extra_actions=SERVER_ACTIONS, exists_fn=lambda p: p in have).validate(pages, strict=True)
    assert errors == []


def test_nothing_found_leaves_no_wait_only_button():
    pages, skipped, _ = resolve(EX, exists=lambda p: False, expand=_expand)
    for p in pages:
        for b in p["buttons"]:
            assert any(s["type"] != "wait" for s in b["steps"]) and b["steps"][-1]["type"] != "wait"
    assert "작업 시작" not in _labels(pages, "작업")
    _, errors = Deck(mock=True, extra_actions=SERVER_ACTIONS, exists_fn=lambda p: False).validate(pages, strict=True)
    assert errors == []


def test_unexpanded_env_var_is_not_used():
    ex = {"apps": {"x": [r"%NOPE%\x.exe", r"C:\x.exe"]},
          "pages": [{"name": "a", "buttons": [{"slot": 0, "label": "x", "steps": [{"type": "open", "target": "{x}"}]}]}]}
    _, _, found = resolve(ex, exists=lambda p: True, expand=lambda p: p)
    assert found == {"x": r"C:\x.exe"}
