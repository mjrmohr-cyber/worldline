"""Significance ordering, crime/court as last resort, label = colour, launch first."""
from datetime import datetime, timedelta, timezone

from worldline import caption, cli, history, triage
from worldline.pick import Story
from worldline.sources import Item

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)


def story(title, outlets, hours=1):
    return Story([Item(o, title, "", f"https://{o}/{title}", NOW - timedelta(hours=hours)) for o in outlets])


def rated(title, sig, kind, outlets=("BBC", "DW")):
    return triage.Rated(story(title, list(outlets)), sig, kind, "")


def test_crime_and_court_cases_are_last_resort():
    queue, _ = triage.order([
        rated("Ex-councillor jailed for life", 5, "individual_crime_or_court", ("BBC", "DW", "Guardian", "NPR")),
        rated("Strikes cut bridge to Crimea", 4, "conflict"),
        rated("G20 agrees debt relief deal", 5, "economy"),
    ], min_significance=4)
    titles = [r.story.items[0].title for r in queue]
    assert titles == ["G20 agrees debt relief deal", "Strikes cut bridge to Crimea", "Ex-councillor jailed for life"]


def test_after_a_war_story_others_go_first_but_never_below_the_bar():
    def titles(recent, *stories):
        return [r.story.items[0].title for r in triage.order(list(stories), 4, recent)[0]]
    war = triage.Rated(story("Strikes hit port", ["BBC", "DW", "NPR"]), 5, "conflict", "", True)
    deal, small = rated("Debt deal signed", 4, "economy"), rated("Local vote", 3, "geopolitics")
    old_war, calm = {"category": "Conflict"}, {"category": "Economy", "war": False, "kind_of_story": "economy"}
    assert titles([calm, old_war], war, deal, small) == ["Debt deal signed", "Strikes hit port"]
    assert titles([{"war": True}, calm], war, deal) == ["Debt deal signed", "Strikes hit port"]
    assert titles([{"war": True}, calm, calm], war, deal) == ["Strikes hit port", "Debt deal signed"]   # two others since
    assert titles([old_war], war, small) == ["Strikes hit port"]                  # nothing else is big enough
    climate = rated("Climate pact agreed", 4, "climate", ("BBC", "DW"))
    assert titles([calm], deal, climate) == ["Climate pact agreed", "Debt deal signed"]


def test_one_war_story_a_day_at_most():
    war, deal = triage.Rated(story("Strikes", ["BBC", "DW"]), 5, "conflict", "", True), rated("Deal", 4, "economy")
    assert triage.limit_war([war, deal], [{"war": False}], 1) == ([war, deal], [])
    assert triage.limit_war([war, deal], [{"war": True}], 1)[0] == [deal]
    assert triage.limit_war([war], [{"category": "Conflict"}], 1)[0] == []      # then the slot is skipped


def test_nothing_big_means_skip_the_day():
    queue, notes = triage.order([
        rated("Pop star dies", 2, "culture"),
        rated("National court case", 3, "individual_crime_or_court"),
    ], min_significance=4)
    assert queue == []
    assert len(notes) == 2 and all("below the bar" in n for n in notes)


def test_triage_uses_model_ratings(monkeypatch):
    s1, s2 = story("Local trial", ["BBC", "DW"]), story("Ceasefire agreed", ["BBC", "DW"])
    monkeypatch.setattr(triage, "structured_call", lambda *a, **k: {"stories": [
        {"id": 1, "significance": 3, "kind": "individual_crime_or_court", "reason": ""},
        {"id": 2, "significance": 5, "kind": "geopolitics", "reason": ""}]})
    queue, notes = triage.triage([s1, s2], "sonnet", 4)
    assert [r.story for r in queue] == [s2]


def test_evening_never_repeats_the_mornings_event(monkeypatch):
    seen = {}

    def fake(model, system, user, schema):
        seen["user"] = user
        return {"stories": [{"id": 1, "significance": 5, "kind": "conflict", "repeat": True, "reason": ""},
                            {"id": 2, "significance": 4, "kind": "economy", "repeat": False, "reason": ""}]}
    monkeypatch.setattr(triage, "structured_call", fake)
    s1, s2 = story("World reacts to ceasefire", ["BBC", "DW"]), story("Debt deal signed", ["BBC", "DW"])
    queue, notes = triage.triage([s1, s2], "sonnet", 4, [{"sentence": "Two countries agree a ceasefire."}])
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
