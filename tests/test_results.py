"""Results are read at 24 hours, 72 hours and 7 days, and a missing permission is said plainly."""
import json
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from worldline import cli, config, history, publish, results, state

CFG = config.load()
NOW = datetime(2027, 1, 20, 12, tzinfo=timezone.utc)


def post(n, age_h, **kw):
    return {"media_id": f"M{n}", "number": n, "style": "carousel", "hook": f"Hook {n}", "category": "Tech", "war": False,
            "published_at": (NOW - timedelta(hours=age_h)).isoformat(), "permalink": f"https://ig/{n}", "features": {"topic": "tech"}, **kw}


class FakeIG:
    allowed, reach = True, 50

    def __init__(self):
        self.asked = []

    def media_counts(self, mid):
        if mid == "M9":
            raise publish.PublishError("gone")
        return {"likes": 3, "comments": 0}

    def media_insights(self, mid, reel=False):
        self.asked.append((mid, reel))
        return {"reach": self.reach, "views": 80, "shares": 1} if self.allowed else None

    def followers(self):
        return 7


def test_readings_are_kept_by_age():
    ages = {1: 5, 2: 25, 3: 71, 4: 170, 5: 400}
    data = results.collect(FakeIG(), [post(n, a) for n, a in ages.items()] + [post(9, 60)], {}, NOW)["posts"]
    assert {n: list(data[f"M{n}"].get("at", {})) for n in ages} == {1: [], 2: ["24"], 3: ["72"], 4: ["168"], 5: []}
    assert "latest" not in data["M9"] and data["M3"]["features"] == {"topic": "tech"}


def test_the_reading_nearest_the_target_age_wins():
    ig = FakeIG()
    first = results.collect(ig, [post(1, 62)], {}, NOW)
    ig.reach = 70
    nearer = results.collect(ig, [post(1, 73)], first, NOW)
    ig.reach = 90
    later = results.collect(ig, [post(1, 95)], nearer, NOW)
    assert later["posts"]["M1"]["at"]["72"]["reach"] == 70 and later["posts"]["M1"]["latest"]["reach"] == 90


def test_reels_are_asked_for_reel_numbers():
    ig = FakeIG()
    results.collect(ig, [post(1, 60, style="reel"), post(2, 60)], {}, NOW)
    assert ig.asked == [("M1", True), ("M2", False)]


def test_missing_permission_is_said_plainly_and_filled_in_later():
    ig = FakeIG()
    ig.allowed = False
    data = results.collect(ig, [post(2, 62)], {}, NOW)
    assert not data["insights"] and "instagram_manage_insights" in " ".join(results.report(data, NOW.date()))
    ig.allowed = True
    assert results.collect(ig, [post(2, 90)], data, NOW)["posts"]["M2"]["at"]["72"]["reach"] == 50


def test_weekly_comparison():
    day = date(2027, 1, 20)
    totals = [{"date": str(day - timedelta(days=d)), "followers": f, "views": v} for d, f, v in ((14, 3, 100), (8, 5, 300), (0, 12, 900))]
    text = " ".join(results.report({"totals": totals, "insights": True, "posts": {}}, day))
    assert "Followers: 12 (+7 this week, +2 last week)" in text and "Views: 600 this week, against 200 last week" in text


def test_follower_counts_from_before_are_kept():
    old = {"followers": [{"date": "2027-01-13", "count": 3}]}
    data = results.collect(FakeIG(), [post(1, 60)], old, NOW)
    assert "(+4 this week)" in results.report(data, NOW.date())[0]


def test_nothing_readable_is_an_error_not_an_empty_report():
    with pytest.raises(RuntimeError):
        results.collect(FakeIG(), [post(9, 60)], {}, NOW)


def ig_with(handler):
    return publish.Instagram("1", "T", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_insights_fall_back_and_know_a_missing_permission():
    def reply(code):
        return httpx.Response(400, json={"error": {"message": "no", "code": code}})

    def some(req):
        if "follows" in req.url.params["metric"] or "ig_reels" in req.url.params["metric"]:
            return reply(100)
        return httpx.Response(200, json={"data": [{"name": "reach", "values": [{"value": 12}]}]})
    assert ig_with(some).media_insights("M") == {"reach": 12} == ig_with(some).media_insights("M", reel=True)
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
