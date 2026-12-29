"""The learning engine on made-up results: a clear winner, no winner, missing data, a sudden drop, one viral post."""
import json
import random
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pytest

from worldline import cli, config, learn, slots, state

START = date(2026, 12, 30)


@pytest.fixture
def cfg():
    return config.load()


def fake(days, reach, *, start=START, per_day=2, settings=None, share=.5, name="format", arms=("carousel", "reel"), tested=True, seed=3):
    """Made-up posts, one test running. reach(arm, day, rng) gives each post's reach."""
    rng, rows, n = random.Random(seed), {}, 0
    for d in range(days):
        for k in range(per_day):
            arm = arms[(d + k) % 2]
            r = max(1, int(reach(arm, d, rng)))
            at = datetime.combine(start + timedelta(days=d), datetime.min.time(), timezone.utc) + timedelta(hours=8 + 10 * k)
            m = {"reach": r, "views": r * 2, "shares": r // 40, "saved": r // 50, "follows": 0, "likes": 5, "comments": 0, "age_h": 72}
            rows[f"M{n}"] = {"number": n, "hook": f"Hook {n}", "style": arm, "category": "Tech", "published_at": at.isoformat(), "at": {"72": m}, "latest": m,
                             "features": {"topic": ["tech", "science"][n % 2]}, "role": "experiment" if arm == arms[1] else "best",
                             "experiment": {"name": name, "arm": arm} if tested else None}
            n += 1
    return {"insights": True, "posts": rows, "totals": []}


def noisy(level):
    return lambda arm, d, rng: rng.lognormvariate(0, .4) * level(arm, d)


def test_clear_winner_is_adopted_and_the_next_test_starts(cfg):
    s = learn.review(cfg, None, fake(16, noisy(lambda a, d: 300 if a == "reel" else 100)), START + timedelta(days=20))
    assert s["settings"]["format"] == "reel" and s["test"]["name"] == "cover"
    assert s["log"][0]["confidence"] in ("medium", "high") and "won" in s["log"][0]["what"] and s["log"][0]["next"]
    assert any("format from carousel to reel" in x for x in s["review"]["lines"])


def test_no_winner_changes_nothing(cfg):
    wrong = 0
    for seed in range(20):
        s = learn.review(cfg, None, fake(22, noisy(lambda a, d: 100), seed=seed), START + timedelta(days=25))
        wrong += s["settings"] != cfg.raw["learning"]["defaults"]
    assert wrong <= 1


def test_a_few_posts_never_make_a_winner(cfg):
    s = learn.review(cfg, None, fake(9, lambda a, d, r: 900 if a == "reel" else 100), START + timedelta(days=12))
    assert s["settings"]["format"] == "carousel" and s["test"]["name"] == "format"
    assert any("Too early" in x for x in s["review"]["lines"])


def test_a_clearly_worse_idea_is_stopped_early(cfg):
    s = learn.review(cfg, None, fake(8, lambda a, d, r: 20 + d if a == "reel" else 200 + d), START + timedelta(days=11))
    assert s["settings"]["format"] == "carousel" and s["done"][0]["verdict"] == "drop" and s["test"]["name"] != "format"


def test_missing_data_changes_nothing_and_says_so(cfg):
    none = fake(20, noisy(lambda a, d: 100))
    for r in none["posts"].values():
        r["at"]["72"] = {"likes": 5}
    for data in ({**none, "insights": False}, none, {}):
        s = learn.review(cfg, None, data, START + timedelta(days=25))
        assert s["settings"] == cfg.raw["learning"]["defaults"] and s["per_day"] == 2 and s["test"]["name"] == "format"
        assert "No settings were changed" in s["review"]["lines"][0]
    half = fake(16, noisy(lambda a, d: 300 if a == "reel" else 100))      # half the readings missing: too few left to judge
    for k in list(half["posts"])[::2] + list(half["posts"])[1::4]:
        half["posts"][k]["at"] = {}
    assert learn.review(cfg, None, half, START + timedelta(days=20))["settings"]["format"] == "carousel"


def test_one_viral_post_does_not_win_a_test(cfg):
    data = fake(12, lambda a, d, r: 100 + 3 * d)
    reel = next(r for r in data["posts"].values() if r["style"] == "reel")
    reel["at"]["72"] |= {"reach": 500000, "shares": 9000, "saved": 9000}
    s = learn.review(cfg, None, data, START + timedelta(days=16))
    assert s["settings"]["format"] == "carousel"
    assert max(r["score"] for r in learn.scored(list(data["posts"].values()))) <= learn.CLIP + .001


def test_a_sudden_drop_undoes_the_change(cfg):
    s = learn.review(cfg, None, fake(16, noisy(lambda a, d: 300 if a == "reel" else 100)), START + timedelta(days=20))
    assert s["settings"]["format"] == "reel" and s["watch"]
    since = START + timedelta(days=20)
    calm = learn.review(cfg, s, fake(10, noisy(lambda a, d: 100), start=since, tested=False), since + timedelta(days=12))
    assert calm["settings"]["format"] == "reel"
    drop = learn.review(cfg, s, fake(10, noisy(lambda a, d: 12), start=since, tested=False), since + timedelta(days=12))
    assert drop["settings"]["format"] == "carousel" and not drop["watch"]
    assert any(x.startswith("Changed back") for x in drop["review"]["lines"])
    assert ("format", "reel") not in learn.possible_tests(cfg, drop, since + timedelta(days=30))      # not tried again soon


def test_half_the_posts_use_what_works_evenly_over_the_slots(cfg):
    s = learn.clean(cfg, None)
    picks = [(learn.choose(cfg, s, slots.make(cfg, START + timedelta(days=d), n)), n) for d in range(14) for n in slots.active(cfg)]
    assert set(Counter((c["role"], n) for c, n in picks).values()) == {7}
    for c, _ in picks:      # one change at a time
        diff = {k for k, v in c["settings"].items() if v != s["settings"][k]}
        assert diff == ({"format"} if c["role"] == "experiment" else set())
    s["test"]["share"] = .7
    best = sum(learn.choose(cfg, s, slots.make(cfg, START + timedelta(days=d), n))["role"] == "best" for d in range(20) for n in slots.active(cfg))
    assert 27 <= best <= 29
    assert learn.next_test(cfg, s, START, posts=0)["share"] == .5 and learn.next_test(cfg, s, START, posts=500)["share"] == .7
    assert learn.choose(cfg, s, slots.make(cfg, START - timedelta(days=1), "evening"))["experiment"] is None


def test_only_approved_values_survive(cfg):
    bad = {"settings": {"format": "clickbait", "cover": "paper", "evil": 1}, "per_day": 50,
           "test": {"name": "hook", "arms": ["plain", "fake"], "started": "2027-01-01", "share": .5}}
    s = learn.clean(cfg, bad)
    assert s["settings"]["format"] == "carousel" and s["settings"]["cover"] == "paper" and "evil" not in s["settings"]
    assert s["per_day"] == 4 and s["test"]["arms"][1] != "fake"


def test_claude_can_only_suggest_a_listed_test_and_its_patterns_are_guesses(cfg):
    data = fake(16, noisy(lambda a, d: 300 if a == "reel" else 100))
    s = learn.review(cfg, None, data, START + timedelta(days=20),
                     critic=lambda best, worst, tests: {"posts": [], "patterns": ["Numbers in the hook"], "try_next": "hook=curious"})
    assert s["test"]["name"] == "hook" and next(e for e in s["log"] if "Numbers" in e["what"])["guess"]
    assert "GUESS: Numbers in the hook" in learn.markdown(s) and all(e["next"] for e in s["log"])
    s = learn.review(cfg, None, data, START + timedelta(days=20), critic=lambda *a: {"patterns": [], "try_next": "format=hologram"})
    assert s["test"]["arms"][1] in cfg.raw["learning"]["options"][s["test"]["name"]]

    def broken(*a):
        raise RuntimeError("no Claude")
    assert learn.review(cfg, None, data, START + timedelta(days=20), critic=broken)["settings"]["format"] == "reel"


def more_posts(cfg, after):
    today = START + timedelta(days=40)
    old = {**learn.fresh(cfg), "test": {"name": "per_day", "arms": [2, 3], "started": str(today - timedelta(days=18)), "share": 1}}
    a = fake(20, noisy(lambda *_: 100), tested=False)
    b = fake(15, noisy(lambda *_: after), start=today - timedelta(days=18), per_day=3, tested=False)
    return learn.review(cfg, old, {"insights": True, "posts": {**a["posts"], **{"B" + k: v for k, v in b["posts"].items()}}}, today)


def test_more_posts_a_day_only_while_reach_holds(cfg):
    assert more_posts(cfg, 110)["per_day"] == 3
    assert more_posts(cfg, 40)["per_day"] == 2
    steady = fake(38, noisy(lambda *_: 100), tested=False)
    s = {**learn.fresh(cfg), "test": {"name": "format", "arms": ["carousel", "reel"], "started": str(START - timedelta(days=30)), "share": .5}}
    day = START + timedelta(days=38)
    assert learn.review(cfg, s, steady, day)["test"]["arms"] == [2, 3]
    assert learn.review(cfg, s, steady, day, allowance_short=str(day))["test"]["name"] != "per_day"


def test_four_weeks_without_growth_is_said_plainly(cfg):
    flat = learn.review(cfg, None, fake(30, noisy(lambda *_: 100)), START + timedelta(days=33))
    assert any("NOT improved after 4 weeks" in x and "Recommended bigger change" in x for x in flat["review"]["lines"])
    up = learn.review(cfg, None, fake(30, noisy(lambda a, d: 60 + 10 * d)), START + timedelta(days=33))
    assert any("Reach has improved" in x for x in up["review"]["lines"])


def test_posts_per_day_and_a_short_allowance_reach_the_schedule(cfg, store):
    s = {**learn.clean(cfg, None), "per_day": 3}
    store[("state", "learning.json")] = json.dumps(s).encode()
    learn.load(cfg)
    assert slots.active(cfg) == ("morning", "midday", "evening")
    store[("state", "slots.json")] = json.dumps({"allowance_short": datetime.now(timezone.utc).isoformat()}).encode()
    learn.load(cfg)
    assert slots.active(cfg) == ("morning", "evening")


def test_review_command_runs_once_a_week_and_only_writes_notes(store, monkeypatch, capsys):
    monkeypatch.setattr(learn, "critic", lambda model: None)
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    store[("state", "results.json")] = json.dumps({"insights": False, "posts": {}, "totals": []}).encode()
    before = set(store)
    assert cli.main(["review", "--dry-run"]) == 0 and set(store) == before
    assert cli.main(["review"]) == 0 and set(store) - before == {("state", "learning.json"), ("state", "LEARNING.md")}
    saved = store[("state", "learning.json")]
    assert cli.main(["review"]) == 0 and store[("state", "learning.json")] == saved
    assert state.learning(config.load().hosting)["review"]["lines"]
