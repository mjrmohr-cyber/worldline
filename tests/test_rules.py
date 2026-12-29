"""Fast tests: no network, no browser."""
from datetime import datetime, timedelta, timezone

import pytest

from worldline import caption, pick, write
from worldline.sources import Item
from worldline.typography import NBSP, no_orphan, smarten

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)


def item(outlet, title, summary="", link=None, hours=1):
    return Item(outlet, title, summary, link or f"https://{outlet}.example/{abs(hash(title))}", NOW - timedelta(hours=hours))


# ---- highlight is an exact copy of words in the sentence

S = "Ukraine says renewed strikes on the Kerch bridge, the crossing that links Russia to occupied Crimea, have halted rail traffic between the two."


@pytest.mark.parametrize("hl,ok", [
    ("halted rail traffic", True),
    ("Kerch bridge", True),
    ("the Kerch bridge,", True),
    ("halted rail", True),
    ("halted", False),                      # too short
    ("strikes on the Kerch bridge", False), # too long
    ("halted train traffic", False),        # not a copy
    ("alted rail traffic", False),          # partial word
    ("Halted rail traffic", False),         # case matters: exact copy
])
def test_highlight_exact_copy(hl, ok):
    assert write.highlight_ok(S, hl) is ok


def test_highlight_survives_typography_and_markup():
    from worldline.render import sentence_markup
    s = smarten("Officials say the 'last' talks end today without a deal on the island's future and its people.")
    hl = smarten("island's future")
    assert write.highlight_ok(s, hl)
    html = str(sentence_markup(s, hl))
    assert '<span class="hl">island’s future</span>' in html


# ---- sentence rules

def test_word_count_and_single_sentence():
    assert 18 <= len(write.words(S)) <= 30
    assert write.single_sentence(S)
    assert not write.single_sentence("Two sentences here. And another one here.")
    assert write.single_sentence("The U.S. Senate passes a bill on chips.")
    assert not write.single_sentence("Is this a question?")


def test_no_orphan_and_smart_quotes():
    assert no_orphan("one two three").endswith(f"two{NBSP}three")
    t = smarten('He said "no" -- it\'s 2010-2012 now')
    assert "“no”" in t and "–" in t and "it’s" in t and "2010–2012" in t


def test_factcheck_needs_two_outlets():
    items = [
        item("BBC", "Ukraine strikes Kerch bridge", "Rail traffic halted to Crimea"),
        item("DW", "Ukrainian strikes cut Crimean bridge", "Transport to Crimea halted"),
        item("Guardian", "Russia suspends Kerch rail", "Moscow says 12 injured"),
    ]
    assert write.unsupported_terms("Ukraine strikes the Kerch bridge to Crimea.", items) == []
    assert "12" in write.unsupported_terms("Ukraine strikes the bridge, injuring 12.", items)
    assert "Moscow" in write.unsupported_terms("The bridge is hit, and Moscow condemns the attack.", items)


def test_factcheck_ignores_sentence_openers_and_knows_aliases():
    items = [
        item("BBC", "UK man jailed for life", "Train services to Kerch were halted, police said. Moscow responded."),
        item("DW", "British court jails man", "The court in Britain heard the case. Moscow spoke."),
        item("Guardian", "Rail link cut", "Reports from Moscow."),
    ]
    # "Train" and "Reports" open sentences and are ordinary words, not names.
    ctx = "A United Kingdom court jails a man. Train services stop. Reports differ."
    assert write.unsupported_terms(ctx, items) == []
    # A real name that opens a sentence is still checked: Moscow is in 3 outlets, Kerch in only 1.
    assert write.unsupported_terms("Moscow responds. Kerch is hit.", items) == ["Kerch"]


def test_factcheck_splits_hyphenated_names():
    items = [
        item("BBC", "Russian strikes", "Russian forces in Crimea"),
        item("DW", "Bridge to Russian-occupied Crimea cut", ""),
    ]
    assert write.unsupported_terms("Strikes hit the bridge to Russian-occupied Crimea.", items) == []
    assert write.unsupported_terms("Strikes hit the bridge to Franco-Russian Crimea.", items) == ["Franco"]


# ---- caption

def test_caption_under_limit_and_format():
    c = caption.build(S, "Context one. Context two.", ["BBC", "Guardian", "NPR"],
                      ["Ukraine", "#Russia", "Crimea", "War News", "Europe", "Extra", "More"])
    lines = c.split("\n")
    assert lines[0] == S
    assert lines[1] == ""
    assert "Sources: BBC · Guardian · NPR" in lines
    assert f"{caption.DISCLOSURE} {caption.CORRECTIONS}" in lines
    assert len([w for w in c.split() if w.startswith("#")]) <= 5
    assert len(c) <= 2200


def test_caption_trims_long_context():
    long_ctx = " ".join(["This is a long background sentence about the story."] * 80)
    c = caption.build(S, long_ctx, ["BBC", "DW"], ["A", "B", "C"])
    assert len(c) <= 2200
    assert caption.CORRECTIONS in c


# ---- grouping and the never-twice rule

def _items():
    return [
        item("BBC", "Ukraine says strikes on Crimean Bridge halted rail traffic", "Kerch bridge", hours=2),
        item("DW", "Ukraine says fresh strikes on Crimean Bridge have fully cut transport", "Crimea Russia", hours=3),
        item("Guardian", "Russia suspends rail traffic on Kerch bridge after Ukraine strike", "Kerch Crimea", hours=1),
        item("BBC", "Four Seasons singer Frankie Valli dies aged 92", "", hours=5),
        item("DW", "Frankie Valli, lead singer of the Four Seasons, dies at 92", "", hours=6),
        item("NPR", "Local bakery wins award for best croissant", "", hours=2),
    ]


def test_grouping_and_ranking():
    stories = pick.rank(pick.cluster(_items(), 0.22), 2)
    assert len(stories) == 2
    assert stories[0].outlets == ["BBC", "DW", "Guardian"]
    assert "Valli" in stories[1].items[0].title


def test_same_story_never_posted_twice():
    cfg = {"cluster_threshold": 0.22, "reputable": [], "max_single_outlet": 5, "dedupe_similarity": 0.45, "max_candidates": 5,
           "related_similarity": 0.12}
    first, _ = pick.pick_candidates(_items(), cfg, [])
    top = first[0]
    posted = [{"links": top.links, "vector": top.vector}]
    again, notes = pick.pick_candidates(_items(), cfg, posted)
    assert all(s.outlets != top.outlets for s in again)
    assert any("already posted" in n for n in notes)
    # Same event, new wording and new links the next day: still caught by similarity.
    tomorrow = [
        item("BBC", "Ukraine strikes Crimean Bridge again, rail traffic halted", "Kerch", link="https://b/2"),
        item("DW", "Fresh Ukrainian strikes cut Kerch bridge rail transport to Crimea", "", link="https://d/2"),
    ]
    later, _ = pick.pick_candidates(tomorrow, cfg, [{"links": [], "vector": top.vector}])
    assert later == []


def test_history_numbering(tmp_path):
    from worldline import history
    p = tmp_path / "h.json"
    data = history.load(p)
    assert history.next_number(data) == 1
    meta = {"date": "2026-12-21", "slot": "2026-12-21-morning", "number": 1, "sentence": S, "category": "Conflict",
            "outlets": ["BBC", "DW"], "links": ["x"], "vector": {"kerch": 1.0}}
    history.record_published(data, meta, "123", "https://instagram.com/p/x")
    history.save(data, p)
    data = history.load(p)
    assert history.next_number(data) == 2
    assert history.in_slot(data, "2026-12-21-morning") and not history.in_slot(data, "2026-12-21-evening")


def test_us_and_american_match_both_ways_but_used_is_not_us():
    a, b = item("BBC", "The US warship is near Cuba"), item("DW", "A U.S. warship is near Cuba")
    assert write.unsupported_terms("An American warship is near Cuba.", [a, b]) == []
    assert write.unsupported_terms("A warship from America\u2019s navy is near Cuba.", [a, b]) == []
    c, d = item("BBC", "A ship used by Cuba"), item("DW", "Cuba used a ship")
    assert write.unsupported_terms("A US ship is near Cuba.", [c, d]) == ["US"]
