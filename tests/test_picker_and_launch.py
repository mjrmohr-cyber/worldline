"""Significance ordering, crime/court as last resort, label = colour, launch first."""
import dataclasses
from datetime import datetime, timedelta, timezone

from worldline import caption, cli, history, triage
from worldline.pick import Story
from worldline.sources import Item

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)


def story(title, outlets, hours=1):
    return Story([Item(o, title, "", f"https://{o}/{title}", NOW - timedelta(hours=hours)) for o in outlets])


def rated(title, sig, kind, outlets=("BBC", "DW")):
    return triage.Rated(story(title, list(outlets)), sig, kind, sig)


def test_crime_and_court_cases_are_last_resort():
    queue, _ = triage.order([
        rated("Ex-councillor jailed for life", 5, "individual_crime_or_court", ("BBC", "DW", "Guardian", "NPR")),
        rated("Strikes cut bridge to Crimea", 4, "conflict"),
        rated("G20 agrees debt relief deal", 5, "economy"),
    ], bar=4, interest_bar=6)
    titles = [r.story.items[0].title for r in queue]
    assert titles == ["G20 agrees debt relief deal", "Strikes cut bridge to Crimea", "Ex-councillor jailed for life"]


def test_the_last_posts_subject_steps_back_but_topics_are_never_capped():
    def titles(recent, topics="mix"):
        return [r.story.items[0].title for r in triage.order([war, deal, planet], 3, 4, recent, topics)[0]]
    war, deal, planet = rated("Strikes hit port", 5, "conflict"), rated("Debt deal", 4, "economy"), rated("New planet", 4, "science")
    assert titles([{"kind_of_story": "conflict"}])[0] == "Strikes hit port"            # still much the biggest
    assert titles([{"kind_of_story": "economy"}]) == ["Strikes hit port", "New planet", "Debt deal"]
    assert titles([], "money_tech").index("Debt deal") < titles([], "money_tech").index("New planet")


def test_interesting_is_enough_and_so_is_significant():
    ok = [triage.Rated(story("Odd but true", ["BBC", "DW"]), 2, "culture", 5), triage.Rated(story("Dry but big", ["BBC", "DW"]), 4, "economy", 1)]
    assert len(triage.order(ok, 3, 4, appeal=3)[0]) == 2
    weak = triage.Rated(story("Dry and middling", ["BBC", "DW"]), 3, "economy", 2, share=2)
    assert triage.order([weak], 3, 4, appeal=3)[0] == [] and triage.order([dataclasses.replace(weak, share=3)], 3, 4, appeal=3)[0]


def test_a_third_post_on_one_subject_goes_to_the_back_and_new_subjects_step_up():
    war, talks, planet = rated("Strikes hit port", 5, "conflict"), rated("Leaders meet", 5, "geopolitics"), rated("New planet", 4, "science")
    titles = lambda today: [r.story.items[0].title for r in triage.order([war, talks, planet], 3, 4, [], today=today)[0]]
    assert titles([])[-1] == "New planet"
    assert titles(["conflict", "geopolitics"]) == ["New planet", "Strikes hit port", "Leaders meet"] or titles(["conflict", "geopolitics"])[0] == "New planet"


def test_a_story_people_would_send_to_a_friend_comes_first():
    a, b = (triage.Rated(story(t, ["BBC", "DW"]), 4, "economy", 4, share=s) for t, s in (("Rates held", 1), ("Coins found in a wall", 5)))
    assert triage.order([a, b], 3, 4)[0][0] is b


def test_nothing_big_means_skip_the_day():
    queue, notes = triage.order([
        rated("Pop star dies", 2, "culture"),
        rated("National court case", 3, "individual_crime_or_court"),
    ], bar=4, interest_bar=6)
    assert queue == []
    assert len(notes) == 2 and all("below the bar" in n for n in notes)


def test_triage_uses_model_ratings(monkeypatch):
    s1, s2 = story("Local trial", ["BBC", "DW"]), story("Ceasefire agreed", ["BBC", "DW"])
    monkeypatch.setattr(triage, "structured_call", lambda *a, **k: {"stories": [
        {"id": 1, "significance": 3, "repeat": False, "kind": "individual_crime_or_court", "interest": 3, "needs_two": True, "war": False},
        {"id": 2, "significance": 5, "kind": "geopolitics", "interest": 3, "needs_two": True, "war": False}]})
    queue, notes = triage.triage([s1, s2], "sonnet", 4, 6)
    assert [r.story for r in queue] == [s2]


def test_evening_never_repeats_the_mornings_event(monkeypatch):
    seen = {}

    def fake(model, system, user, schema):
        seen["user"] = user
        return {"stories": [{"id": 1, "significance": 5, "kind": "conflict", "repeat": True, "interest": 3, "needs_two": True, "war": False},
                            {"id": 2, "significance": 4, "kind": "economy", "repeat": False, "interest": 3, "needs_two": True, "war": False}]}
    monkeypatch.setattr(triage, "structured_call", fake)
    s1, s2 = story("World reacts to ceasefire", ["BBC", "DW"]), story("Debt deal signed", ["BBC", "DW"])
    queue, notes = triage.triage([s1, s2], "sonnet", 4, 6, [{"sentence": "Two countries agree a ceasefire."}])
    assert "Two countries agree a ceasefire." in seen["user"]
    assert [r.story for r in queue] == [s2] and "same event" in notes[0]


def test_label_matches_colour():
    assert cli.category_label("World", sensitive=True) == "Conflict"
    assert cli.category_label("Climate", sensitive=True) == "Conflict"
    assert cli.category_label("Tech", sensitive=False) == "Tech"


def test_launch_goes_out_first_and_takes_no_number():
    data = {"posts": []}
    assert history.next_publish_kind(data) == "launch"
    history.record_launch(data, "m0", "https://instagram.com/p/launch")
    assert history.next_publish_kind(data) == "daily"
    assert history.next_number(data) == 1        # the launch is No. 000; the first story is No. 001
    assert history.published(data) == []         # and it never blocks a story as "already posted"


def test_launch_caption():
    c = caption.build_launch(["BBC", "Guardian", "NPR", "Al Jazeera", "DW", "France 24"])
    assert c.startswith("The world, in one sentence.")
    assert "Sources: BBC · Guardian · NPR · Al Jazeera · DW · France 24" in c
    assert len(c) <= caption.MAX_CHARS
    assert len([w for w in c.split() if w.startswith("#")]) <= 5
