"""Cloud runs: waiting at the gate, recording results, alerts, pausing after three failures, the switch."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from worldline import cli, cloud, config, history, hosting, state

CFG = config.load()
CFG.schedule["max_per_day"] = 2
KEY = "2026-12-28-morning"


@pytest.fixture
def clock(monkeypatch):
    t = [datetime(2026, 12, 28, 7, 40, tzinfo=timezone.utc)]
    monkeypatch.setattr(cloud, "now", lambda: t[0])
    monkeypatch.setattr(state, "_now", lambda: t[0].isoformat(timespec="seconds"))
    monkeypatch.setattr(history, "load", lambda path=None: {"posts": []})
    return t


def read(store, name):
    raw = store.get(("state", name))
    return json.loads(raw) if raw else None


def rec(outcome="", code=None, why="", saved=True, key=KEY):
    return cloud.record(CFG, key, code=code, outcome=outcome, why=why, saved=saved, run_url="https://run")


def test_gate_waits_and_notices_a_pause_meanwhile(store, clock):
    clock[0] = clock[0].replace(hour=5, minute=41)
    naps = []

    def sleep(s):
        naps.append(s)
        clock[0] += timedelta(seconds=s)
    p = cloud.gate(CFG, sleep=sleep, refresh=lambda: None)
    assert p.go and p.slot.key == KEY and sum(naps) == 105 * 60 and max(naps) <= 1800

    clock[0] = clock[0].replace(hour=5, minute=41)
    p = cloud.gate(CFG, sleep=lambda s: state.set_paused(CFG.hosting, True, "test"), refresh=lambda: None)
    assert not p.go and "paused" in p.why


def test_unreadable_pause_switch_means_no_post(store, clock):
    del store[("state", "control.json")]
    with pytest.raises(hosting.HostingError):
        cloud.gate(CFG)


def test_good_and_skipped_slots_send_no_message(store, clock):
    assert rec("published") == "published"
    assert rec(code=2) == "skipped"
    assert rec("off") == "off"
    assert read(store, "alert.json") is None


def test_a_failure_alerts_and_the_third_in_a_row_pauses(store, clock):
    for n, key in enumerate((KEY, KEY, "2026-12-28-evening"), 1):
        clock[0] += timedelta(hours=1)
        assert rec("failed", code=0, why="Instagram said no", key=key) == "error"
        assert read(store, "alert.json")["kind"] == ("failed" if n < 3 else "paused")
        assert read(store, "control.json")["paused"] is (n == 3)
    assert read(store, "slots.json")["slots"][KEY]["attempts"] == 2
    clock[0] += timedelta(hours=1)
    state.set_paused(CFG.hosting, False, "resumed")
    clock[0] += timedelta(hours=1)
    rec("failed", key="2026-12-29-morning")
    assert read(store, "control.json")["paused"] is False          # the count started again


def test_a_success_resets_the_count(store, clock):
    for outcome in ("failed", "failed", "published", "failed", "failed"):
        clock[0] += timedelta(hours=1)
        rec(outcome)
    assert read(store, "control.json")["paused"] is False


def test_a_short_allowance_protects_the_reels_and_says_so_once(store, clock):
    from worldline import slots
    day = clock[0].date()
    cfg4 = config.load()
    reel = slots.reel_slots(cfg4, day)[0]
    image = next(n for n in slots.NAMES if n not in slots.reel_slots(cfg4, day))
    run = lambda n: cloud.record(cfg4, f"{day}-{n}", code=6, outcome="", why="", saved=True, run_url="u")
    assert run(image) == "skipped"
    first = read(store, "alert.json")
    assert first["kind"] == "allowance" and "Reels" in first["message"]
    clock[0] += timedelta(hours=2)
    assert run(reel) == "waiting" and read(store, "alert.json") == first
    assert read(store, "slots.json")["failures"] == [] and read(store, "control.json")["paused"] is False


def test_token_trouble_is_named(store, clock):
    rec("failed", why="GET 17841/media: HTTP 401 Error validating access token (code 190, subcode 463)")
    assert read(store, "alert.json")["kind"] == "token"


def test_posted_but_history_not_saved_is_a_failure(store, clock):
    assert rec("published", saved=False) == "published"
    assert "history" in read(store, "alert.json")["message"]


def test_claude_token_warning_is_weekly(store, clock):
    clock[0] = datetime(2027, 11, 25, 8, tzinfo=timezone.utc)
    rec("published", key="2027-11-25-morning")
    first = read(store, "alert.json")
    assert first["kind"] == "token" and "setup-token" in first["message"]
    clock[0] += timedelta(days=1)
    rec("published", key="2027-11-26-morning")
    assert read(store, "alert.json") == first
    clock[0] += timedelta(days=7)
    rec("published", key="2027-12-03-morning")
    assert read(store, "alert.json")["at"] != first["at"]


def test_switch_commands(store, monkeypatch):
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    assert cli.main(["cloud", "pause"]) == 0
    assert read(store, "control.json")["paused"] is True
    assert cli.main(["cloud", "resume"]) == 0
    assert read(store, "control.json")["paused"] is False


def test_status_page_escapes_text(store, clock):
    rec("failed", why="<script>x</script>")
    html = store[("gh-pages", cloud.PAGE)].decode()
    assert "<script>x" not in html and "&lt;script&gt;" in html
