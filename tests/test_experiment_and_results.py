"""The 4-week test is fair and changes one thing at a time; results never claim more than the numbers show."""
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from worldline import cli, config, experiment, history, publish, results, slots, state

CFG = config.load()
START = date.fromisoformat(CFG.raw["experiment"]["start"])
NOW = datetime(2027, 1, 20, 12, tzinfo=timezone.utc)
PHASE = CFG.raw["experiment"]["phases"][0]


def test_four_weeks_one_change_at_a_time_and_evenly_shared():
    seen = [(experiment.assign(CFG, slots.make(CFG, START + timedelta(days=d), n)), n) for d in range(28) for n in slots.NAMES]
    assert [a["name"] for a, _ in seen] == ["cover"] * 28 + ["question"] * 28
    assert set(Counter((a["name"], a["arm"], n) for a, n in seen).values()) == {7}    # same number of mornings and evenings
    for d in (-1, 28):
        assert experiment.assign(CFG, slots.make(CFG, START + timedelta(days=d), "morning")) is None


def row(arm, reach, acts=1, name="cover"):
    return {"experiment": {"name": name, "arm": arm}, "compare": {"reach": reach, "shares": acts, "saved": 0, "follows": 0, "comments": 0, "likes": 9}}


def test_verdicts_are_cautious():
    def verdict(a, b):
        return results.compare(a + b, PHASE, 10)["verdict"]
    high, low = [row("colour", 200 + i) for i in range(12)], [row("paper", 100 + i) for i in range(12)]
    assert verdict(high[:9], low) == "too early"
    assert verdict(high, low) == "colour"
    assert verdict([row("colour", 100 + 7 * i) for i in range(12)], [row("paper", 103 + 7 * i) for i in range(12)]) == "no clear difference"
    assert verdict([row("colour", 200 + i, acts=0) for i in range(12)], low) == "mixed"
    assert verdict([{**r, "compare": {"likes": 50}} for r in high], low) == "too early"     # likes alone never decide


def post(n, age_h, **kw):
    return {"media_id": f"M{n}", "number": n, "style": "carousel", "hook": f"Hook {n}", "category": "Tech", "war": False,
            "published_at": (NOW - timedelta(hours=age_h)).isoformat(), "permalink": f"https://ig/{n}", **kw}


class FakeIG:
    allowed = True

    def media_counts(self, mid):
        if mid == "M9":
            raise publish.PublishError("gone")
        return {"likes": 3, "comments": 0}

    def media_insights(self, mid):
        return {"reach": 50, "shares": 1} if self.allowed else None

    def followers(self):
        return 7


def test_posts_are_compared_at_the_same_age():
    data = results.collect(FakeIG(), [post(1, 5), post(2, 60), post(3, 400), post(9, 60)], {}, NOW)
    assert "compare" not in data["posts"]["M1"] and data["posts"]["M2"]["compare"]["reach"] == 50
    assert "compare" not in data["posts"]["M3"] and "latest" not in data["posts"]["M9"]
    first = data["posts"]["M2"]["compare"]
    again = results.collect(FakeIG(), [post(2, 90)], data, NOW)
    assert again["posts"]["M2"]["compare"] == first and "M3" in again["posts"]


def test_missing_permission_is_said_plainly_and_filled_in_later():
    ig = FakeIG()
    ig.allowed = False
    data = results.collect(ig, [post(2, 60)], {}, NOW)
    lines = " ".join(results.report(CFG, data, NOW.date())["lines"])
    assert not data["insights"] and "instagram_manage_insights" in lines
    ig.allowed = True
    assert results.collect(ig, [post(2, 90)], data, NOW)["posts"]["M2"]["compare"]["reach"] == 50


def test_nothing_readable_is_an_error_not_an_empty_report():
    with pytest.raises(RuntimeError):
        results.collect(FakeIG(), [post(9, 60)], {}, NOW)


def ig_with(handler):
    return publish.Instagram("1", "T", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_insights_fall_back_and_know_a_missing_permission():
    def reply(code):
        return httpx.Response(400, json={"error": {"message": "no", "code": code}})

    def some(req):
        if "follows" in req.url.params["metric"]:
            return reply(100)
        return httpx.Response(200, json={"data": [{"name": "reach", "values": [{"value": 12}]}]})
    assert ig_with(some).media_insights("M") == {"reach": 12}
    assert ig_with(lambda r: reply(10)).media_insights("M") is None
    with pytest.raises(publish.PublishError):
        ig_with(lambda r: reply(190)).media_insights("M")


def test_results_command_saves_to_the_state_branch_only(store, monkeypatch, capsys):
    monkeypatch.setattr(history, "load", lambda path=None: {"posts": [{"status": "published", "kind": "daily", **post(2, 60)}]})
    monkeypatch.setattr(publish.Instagram, "from_env", classmethod(lambda c, ig: FakeIG()))
    monkeypatch.setattr(cli, "now", lambda: NOW)
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    before = dict(store)
    assert cli.main(["results", "--dry-run"]) == 0 and store == before
    assert cli.main(["results"]) == 0
    assert set(store) - set(before) == {("state", "results.json")}
    saved = json.loads(store[("state", "results.json")])
    assert saved["report"]["lines"] and state.results(CFG.hosting) == saved
    assert "Followers: 7" in capsys.readouterr().out
