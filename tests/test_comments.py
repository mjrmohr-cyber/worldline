"""Comment ideas: short, checked, neutral, never about harm, and never posted by the code."""
import json

import pytest

from worldline import cli, comments, config, sourcing, triage
from worldline.pick import Story

from test_trim import items

GOOD = "The chip bill limits chip exports to China, and allies are asked to restrict exports too."


@pytest.mark.parametrize("bad", ["Follow me for more on the chip bill and China today.", "Great reporting on the chip bill and China exports today.",
                                 "More on the chip bill here: https://x.y about China exports.", "The chip bill limits exports to China #chips today again.",
                                 "@bbcnews the chip bill limits exports to China again today.", "Short one.", "The chip bill limits exports " * 8,
                                 "Senator Smith wrote the chip bill that limits exports to China."])
def test_rules(bad):
    assert comments.problems(GOOD, items()) == [] and comments.problems(bad, items())


def test_harm_is_skipped_but_health_and_votes_are_not_harm():
    assert sourcing.is_harm("Five killed in crash") and sourcing.is_harm("Earthquake hits") and not sourcing.is_harm("Voters back new hospital plan")
    assert sourcing.needs_two("Voters back new hospital plan")
    s = Story(items())
    assert comments.usable(s, "tech", False) and not comments.usable(s, "disaster", False) and not comments.usable(s, "tech", True)
    assert not comments.usable(Story(items()[:1]), "tech", False)


def two_reports(monkeypatch):
    # The shared sample gives both outlets the same words, which counts as one report. Here they are separate.
    monkeypatch.setattr(comments, "numbered_items", lambda story: story.items)


def fake(monkeypatch, *, reports=(1, 2), neutral=True, comment=GOOD):
    two_reports(monkeypatch)
    monkeypatch.setattr(comments.facts, "shared", lambda *a: [{"fact": "f", "related": False}] * 3)

    def call(model, system, user, schema):
        if system == comments.WRITE:
            return {"ideas": [{"id": 1, "story": "Chip bill passes", "job": "fact", "comment": comment}]}
        return {"comments": [{"id": 1, "claims": [{"claim": "c", "reports": list(reports)}], "neutral": neutral}]}
    monkeypatch.setattr(comments, "structured_call", call)
    return comments.make([triage.Rated(Story(items()), 4, "tech", 4)], "m", {"DW": "dwnews", "NPR": "npr", "BBC": "bbcnews"})


def test_only_checked_ideas_are_kept(monkeypatch):
    got = fake(monkeypatch)
    assert got[0]["comment"] == GOOD and got[0]["accounts"] == ["dwnews", "bbcnews"]     # only outlets that cover it
    assert fake(monkeypatch, reports=(1,)) == [] and fake(monkeypatch, neutral=False) == []
    assert fake(monkeypatch, comment="Senator Smith wrote the chip bill for China.") == []


def test_a_rejected_comment_is_rewritten_with_the_reason_then_given_up(monkeypatch):
    two_reports(monkeypatch)
    monkeypatch.setattr(comments.facts, "shared", lambda *a: [{"fact": "f", "related": False}] * 3)
    asked = []

    def run(texts):
        asked.clear()
        def call(model, system, user, schema):
            if system == comments.WRITE:
                asked.append(user)
                return {"ideas": [{"id": 1, "story": "s", "job": "fact", "comment": texts[len(asked) - 1]}]}
            return {"comments": [{"id": 1, "claims": [{"claim": "c", "reports": [1, 2]}], "neutral": True}]}
        monkeypatch.setattr(comments, "structured_call", call)
        return comments.make([triage.Rated(Story(items()), 4, "tech", 4)], "m", {})
    bad = "Senator Smith wrote the chip bill for China."
    assert run([bad, GOOD])[0]["comment"] == GOOD and "turned down" not in asked[0] and "Smith" in asked[1]
    assert run([bad] * 9) == [] and len(asked) == comments.ROUNDS


def test_command_works_once_a_day_and_only_writes_a_note(store, monkeypatch):
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    from worldline import llm
    calls = []
    monkeypatch.setattr(llm, "check_auth", lambda: "x")
    monkeypatch.setattr(cli.sources, "gather", lambda cfg: calls.append(1) or [])
    monkeypatch.setattr(cli.pick, "pick_candidates", lambda *a: ([], []))
    monkeypatch.setattr(triage, "triage", lambda *a: ([], []))
    before = set(store)
    assert cli.main(["comments", "--force"]) == 0 and set(store) - before == {("state", "comments.json")}
    assert json.loads(store[("state", "comments.json")])["ideas"] == []
    assert cli.main(["comments"]) == 0 and len(calls) == 1
    assert set(config.load().raw["accounts"]) <= {f["outlet"] if isinstance(f, dict) else f for f in config.load().pick["reputable"]}
