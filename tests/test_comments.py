"""Comment ideas: for exact posts, short, checked, uncontroversial, and never posted by the code."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from worldline import cli, comments, config
from worldline.sources import Item

NOW = datetime(2026, 12, 30, 8, tzinfo=timezone.utc)
LEMURS = "Four endangered red ruffed lemurs were born at a wildlife charity in Devon. Twins are common for the species, but quadruplets are rare."
GOOD = "Twins are common for red ruffed lemurs, so four at once is a full house. What would you name them?"


def post(account="guardian", caption=LEMURS, link="https://www.instagram.com/p/A/", hours=3, n=5):
    return {"outlet": account, "account": account, "link": link, "caption": caption, "at": (NOW - timedelta(hours=hours)).isoformat(), "comments": n, "kind": "post"}


def texts():
    return [Item("Guardian", "", LEMURS, "", NOW)]


@pytest.mark.parametrize("bad", ["Follow me for more on the red ruffed lemurs of Devon today.", "Great post about the four red ruffed lemurs in Devon.",
                                 "More on the lemurs here: https://x.y about Devon and the charity.", "Four red ruffed lemurs in Devon #lemurs again today.",
                                 "@guardian four red ruffed lemurs were born in Devon.", "So cute.", "Four red ruffed lemurs were born " * 6,
                                 "Four lemurs in Devon, and Paris has none of them today.", "Four lemurs in Devon, and Trump has none of them today."])
def test_rules(bad):
    assert comments.problems(GOOD, texts()) == [] and comments.problems(bad, texts())


@pytest.mark.parametrize("touchy", ["Three people have died in a storm on the East Coast, officials said on Tuesday, as wind and snow continued.",
                                    "President Trump said on Tuesday that the new rules will come into force next month, after weeks of talks.",
                                    "Voters go to the polls on Sunday in what is expected to be a close race between the two largest parties.",
                                    "A man was arrested after a painting vanished from a museum in the centre of the city late on Monday."])
def test_sensitive_posts_are_never_used(touchy):
    assert comments.usable(LEMURS) and not comments.usable(touchy) and not comments.usable("Look at this!")


def fake(monkeypatch, comment=GOOD, *, backed=(1,), calm=True, specific=True, choose=None, posts=None):
    asked = []

    def call(model, system, user, schema):
        asked.append((system, user))
        if system == comments.CHOOSE:
            return {"posts": choose or [{"id": n, "calm": True, "event": True, "fun": 4} for n in range(1, user.count("[") + 1)]}
        ids = schema["properties"]["ideas" if system == comments.WRITE else "comments"]["items"]["properties"]["id"]["enum"]
        if system == comments.WRITE:
            text = comment if isinstance(comment, str) else comment[sum(s == comments.WRITE for s, _ in asked) - 1]
            return {"ideas": [{"id": n, "about": "Four lemurs", "job": "question", "comment": text} for n in ids]}
        return {"comments": [{"id": n, "claims": [{"claim": "c", "texts": list(backed)}], "calm": calm, "specific": specific} for n in ids]}
    monkeypatch.setattr(comments, "structured_call", call)
    return comments.make(posts or [post()], [], "m"), asked


def test_an_idea_names_the_exact_post_and_the_exact_words(monkeypatch):
    (idea,), _ = fake(monkeypatch)
    assert idea["link"] == "https://www.instagram.com/p/A/" and idea["account"] == "guardian" and idea["comment"] == GOOD
    assert LEMURS.startswith(idea["starts"]) and len(idea["starts"].split()) == 10


def test_only_checked_calm_and_specific_ideas_are_kept(monkeypatch):
    for bad in ({"backed": ()}, {"backed": (9,)}, {"calm": False}, {"specific": False}, {"comment": "Four lemurs, and Paris has none of them."},
                {"choose": [{"id": 1, "calm": False, "event": True, "fun": 5}]}, {"choose": [{"id": 1, "calm": True, "event": True, "fun": 2}]}):
        assert fake(monkeypatch, **bad)[0] == []


def test_a_rejected_comment_is_rewritten_with_the_reason_then_given_up(monkeypatch):
    bad = "Four lemurs, and Paris has none of them."
    got, asked = fake(monkeypatch, [bad, GOOD])
    writes = [u for s, u in asked if s == comments.WRITE]
    assert got[0]["comment"] == GOOD and "turned down" not in writes[0] and "Paris" in writes[1]
    got, asked = fake(monkeypatch, [bad] * 9)
    assert got == [] and sum(s == comments.WRITE for s, _ in asked) == comments.ROUNDS


def test_three_ideas_come_from_different_accounts_and_stories(monkeypatch):
    other = ["A new telescope photographed a pair of spiral galaxies that will merge in several billion years, astronomers said today.",
             "The oldest known chocolate recipe in the library was baked again by two students, who shared the result with visitors."]
    posts = [post(), post("bbcnews", link="https://www.instagram.com/p/B/"), post("npr", other[0], "https://www.instagram.com/p/C/"),
             post("dwnews", other[1], "https://www.instagram.com/p/D/")]
    got, _ = fake(monkeypatch, "What a lovely detail to find in there, who noticed it first?", posts=posts)
    assert len(got) == 3 and len({i["account"] for i in got}) == 3 and len({i["link"] for i in got} & {posts[0]["link"], posts[1]["link"]}) == 1


def test_only_recent_posts_are_read_and_a_broken_account_is_left_out():
    class IG:
        def others_media(self, name):
            if name == "npr":
                raise RuntimeError("no")
            return [{"caption": LEMURS, "permalink": "https://www.instagram.com/reel/A/", "timestamp": "2026-12-30T05:00:00+0000", "comments_count": 1},
                    {"caption": LEMURS, "permalink": "https://www.instagram.com/p/B/", "timestamp": "2026-12-28T05:00:00+0000"}]
    got = comments.collect(IG(), {"BBC": "bbcnews", "NPR": "npr"}, NOW)
    assert [(p["account"], p["kind"]) for p in got] == [("bbcnews", "Reel")]


def test_claude_never_runs_with_the_instagram_token_in_reach():
    text = (config.ROOT / ".github" / "workflows" / "comments.yml").read_text(encoding="utf-8")
    steps = text.split("- name:")
    assert not any("IG_ACCESS_TOKEN" in s and "CLAUDE_CODE_OAUTH_TOKEN" in s for s in steps)


def test_command_works_once_a_day_and_only_writes_a_note(store, monkeypatch, tmp_path):
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    from worldline import llm, publish
    calls = []
    monkeypatch.setattr(cli, "OUTPUT", tmp_path)
    monkeypatch.setattr(llm, "check_auth", lambda: "x")
    monkeypatch.setattr(publish.Instagram, "from_env", classmethod(lambda cls, c: None))
    monkeypatch.setattr(comments, "collect", lambda *a: [post()])
    monkeypatch.setattr(cli.sources, "gather", lambda cfg: calls.append(1) or [])
    monkeypatch.setattr(comments, "make", lambda *a: [])
    before = set(store)
    assert cli.main(["comments", "--force"]) == 0 and set(store) == before        # nothing collected yet
    assert cli.main(["comments", "--collect", "--force"]) == 0 and set(store) == before
    assert cli.main(["comments", "--force"]) == 0 and set(store) - before == {("state", "comments.json")}
    assert json.loads(store[("state", "comments.json")])["ideas"] == []
    assert cli.main(["comments"]) == 0 and len(calls) == 1
    assert set(config.load().raw["accounts"]) <= set(config.load().pick["reputable"])
