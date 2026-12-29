"""Unsupported text is removed and everything is checked again. Too few facts for slides: a single image instead."""
import hashlib
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from worldline import check, cli, config, facts, render, slots, triage, verify, write
from worldline.pick import Story
from worldline.sources import Item
from worldline.write import Draft

TEXT = ("Congress passed the chip bill unanimously. Trump will not sign the bill but lets it proceed. The bill limits chip exports "
        "to China. China objects to the bill. Allies are asked to restrict exports. Farmers may lose sales.")


def hash_of(s):
    return hashlib.sha256(s.encode()).hexdigest()


def items(n=2):
    # Different word order per outlet, as in real reporting.
    bits = TEXT.split(". ")
    return [Item(outlet=o, title=o, summary=". ".join(sorted(bits, key=lambda s: hash_of(o + s))), link="https://x/" + o, published=datetime(2026, 12, 27, 12, tzinfo=timezone.utc))
            for o in ("DW", "BBC", "NPR")[:n]]


def draft(**kw):
    base = dict(hook="Trump will not sign the chip bill", highlight="will not sign", sub="Congress passed it unanimously.",
                sentence="Trump will not sign the chip bill passed by Congress, but he lets it proceed without him.",
                caption_context="China objects to the bill. Allies are asked to restrict exports.", category="Tech", sensitive=False,
                hashtags=["AI"], source_ids=[1, 2], what_head="Congress passed it unanimously", what_text="It limits chip exports to China.",
                sides=[{"who": "Trump", "text": "Lets it proceed."}, {"who": "China", "text": "Objects to it."}],
                why_head="Allies are asked to restrict exports", why_text="Farmers may lose sales.", question="Should countries limit chip exports?")
    d = Draft(**{**base, **kw})
    d.problems = write.check(d, items())
    return d


def test_a_good_draft_has_no_problems():
    assert draft().problems == [] and draft().carousel


@pytest.mark.parametrize("change, part", [
    ({"hook": "Will Trump sign the chip bill now?"}, "hook"), ({"highlight": "signs"}, "hook"),
    ({"hook": "Trump will not sign the chip bill " * 3}, "hook"),
    ({"what_text": "Senator Smith wrote the bill."}, "what"), ({"why_head": "Trump will not sign it", "why_text": ""}, "why"),
    ({"sides": [{"who": "China", "text": "Objects."}]}, "side1"), ({"question": "Good? Bad?"}, "question"),
    ({"sensitive": True}, "question"), ({"caption_context": "A brutal bill. China objects."}, "context1"),
    ({"source_ids": [1]}, ""),
    ({"what_head": "", "sub": "Trump will not sign the bill on chips."}, "sub"),
])
def test_rules_name_the_part_to_blame(change, part):
    assert part in {p for p, _ in draft(**change).problems}


def test_removing_a_part_never_touches_the_rest():
    d = draft()
    assert d.without({"context1"}).caption_context == "Allies are asked to restrict exports."
    assert d.without({"question"}).question == "" and d.without({"question"}).carousel
    assert d.without({"side2"}).sides == [] and d.without({"side2"}).carousel
    single = d.without({"why"})
    assert not single.carousel and single.hook == d.hook and single.sub == d.sub
    assert d.without({"why", "sub"}).sub == d.sentence and d.without({"sub"}).carousel
    assert set(single.parts()) == {"hook", "sub", "sentence", "context1", "context2", "question"}


@pytest.mark.parametrize("bad", [{"hook"}, {"sentence"}, {"sentence", "why"}, {"context1", "context2"}, {""}, {"other"}, set()])
def test_what_cannot_be_trimmed_is_rejected(bad):
    assert draft().without(bad) is None


def fake_check(monkeypatch, unsupported=(), skip=(), problems=(), thin=()):
    def call(model, system, user, schema):
        parts = schema["properties"]["claims"]["items"]["properties"]["part"]["enum"]
        return {"claims": [{"part": p, "claim": "c", "supporting_items": [1] if p in unsupported else [1, 2]}
                           for p in parts if p not in skip], "problems": list(problems), "thin_slides": list(thin)}
    monkeypatch.setattr(verify, "structured_call", call)


def test_fact_check_covers_every_part(monkeypatch):
    fake_check(monkeypatch)
    assert verify.verify(draft(), items(), "m").ok
    fake_check(monkeypatch, unsupported={"why"}, skip={"what", "question"}, problems=[{"part": "hook", "problem": "loaded"}])
    assert {p for p, _ in verify.verify(draft(), items(), "m").flags} == {"why", "what", "hook"}


def test_a_thin_slide_costs_the_slides_but_not_the_story(monkeypatch):
    fake_check(monkeypatch, thin=["why"])
    d = draft()
    flags = verify.verify(d, items(), "m").flags
    assert [p for p, _ in flags] == ["why"]
    single = d.without({"why"})
    assert not single.carousel and verify.verify(single, items(), "m").ok


class FakeRenderer:
    def slide(self, spec, out=None, tall=False):
        if out:
            out.write_bytes(b"x")
        return {"size": 150, "fits": True, "texts": []}


def run(monkeypatch, tmp_path, flags, war=False, drafts=draft, test=None, strict=False, **changed):
    """Drive the real loop. `flags(draft)` gives the parts the fact-check rejects."""
    seen = []

    def fake_verify(d, used, model, own=None, credit=""):
        seen.append(d)
        bad = flags(d)
        return verify.Report([{"part": p, "claim": "c", "outlets": ["BBC", "DW"]} for p in d.parts()], [(p, "bad") for p in bad])
    monkeypatch.setattr(write, "write", lambda *a, **k: (drafts(), items()))
    monkeypatch.setattr(verify, "verify", fake_verify)
    monkeypatch.setattr(check, "require_ok", lambda out: None)
    rated = triage.Rated(Story(items()), 4, "tech", 4, war, strict)
    cfg = config.load()
    choice = {"settings": {**cfg.raw["learning"]["defaults"], **changed}, "role": "best", "experiment": test}
    code = cli._preview_candidates(cfg, [rated], FakeRenderer(), tmp_path, slots.make(cfg, date(2026, 12, 31), "evening"), 6, choice)
    meta = json.loads((tmp_path / "meta.json").read_text(encoding="utf-8")) if code == 0 else None
    return code, meta, seen


def test_enough_facts_make_a_carousel(monkeypatch, tmp_path):
    code, meta, seen = run(monkeypatch, tmp_path, lambda d: set())
    assert code == 0 and meta["style"] == "carousel" and len(meta["slides"]) == 5 and len(seen) == 1
    assert meta["verified"]["cover"] == "colour" and "sub" not in meta["parts"]


def test_an_unsupported_slide_becomes_a_single_image_checked_again(monkeypatch, tmp_path):
    code, meta, seen = run(monkeypatch, tmp_path, lambda d: {"why"} if d.carousel else set())
    assert code == 0 and meta["style"] == "single" and len(meta["slides"]) == 1
    assert [d.carousel for d in seen] == [True, True, False]      # draft, rewrite, then the trimmed one in full
    assert meta["verified"]["cover"] == "colour" and meta["verified"]["sub"]


def test_a_trimmed_post_that_still_fails_is_not_posted(monkeypatch, tmp_path):
    for flags in (lambda d: {"why"} if d.carousel else {"context1"}, lambda d: {"hook"}, lambda d: {"sentence", "why"}):
        assert run(monkeypatch, tmp_path, flags)[0] == 2 and not (tmp_path / "meta.json").exists()


def test_questions_and_fair_comparisons(monkeypatch, tmp_path):
    go = lambda **k: run(monkeypatch, tmp_path, lambda d: set(), **k)[1]
    ask = {"name": "question", "arm": "without"}
    assert go(war=True)["verified"]["question"] == "" and go(war=True, test=ask)["experiment"] is None
    m = go(question="without", test=ask)
    assert m["verified"]["question"] == "" and m["experiment"] == ask and not m["features"]["question"]
    hook = {"name": "hook", "arm": "curious"}
    assert go(hook="curious", test=hook)["experiment"] == hook
    m = go(hook="curious", test=hook, strict=True)
    assert m["experiment"] is None and m["features"]["hook_style"] == "plain"


def test_formats_are_compared_only_on_stories_rich_enough_for_each(monkeypatch, tmp_path):
    fmt = {"name": "format", "arm": "single"}
    code, m, _ = run(monkeypatch, tmp_path, lambda d: set(), test=fmt, format="single")
    assert m["style"] == "single" and m["experiment"] == fmt and m["story"] and m["features"]["format"] == "single"
    code, m, _ = run(monkeypatch, tmp_path, lambda d: {"why"} if d.carousel else set(), test={"name": "format", "arm": "carousel"})
    assert m["style"] == "single" and m["experiment"] is None


def test_short_captions_and_no_hashtags(monkeypatch, tmp_path):
    run(monkeypatch, tmp_path, lambda d: set(), hashtags="none")
    assert "#" not in (tmp_path / "caption.txt").read_text(encoding="utf-8")


def test_text_that_cannot_fit_is_rewritten_not_posted(monkeypatch, tmp_path):
    def too_big(self, spec, out=None, tall=False):
        raise render.OverflowError_("too much text")
    monkeypatch.setattr(FakeRenderer, "slide", too_big)
    code, _, seen = run(monkeypatch, tmp_path, lambda d: set())
    assert code == 2 and seen == []


def test_related_coverage_is_marked_and_never_counts_as_the_story():
    a, b, far = items(3)
    b.summary, far.summary = "Lawmakers sent the measure to the president.", "Chip makers fear a fall in orders from Asia."
    story = Story([a, b], related=[far, a])
    shown = write.numbered_items(story)
    assert [i.outlet for i in shown[-1:]] == ["NPR"] and story.outlets == ["BBC", "DW"]
    assert write.own_count(story, shown) == 2
    block = write.source_block(shown, 2)
    assert block.count("(RELATED)") == 1 and "NPR (RELATED)" in block


def test_splitting_keeps_abbreviations_whole():
    assert write.split_sentences("The U.S. Navy sent a ship. Cuba objects.") == ["The U.S. Navy sent a ship.", "Cuba objects."]


def test_the_same_agency_text_in_two_outlets_counts_once():
    a, b, own = items(3)
    a.summary = b.summary = "Rescue teams reached the flooded valley on Tuesday, the agency said, as rain eased across the north."
    a.title, b.title = "Rescuers reach flooded valley", "Rescue teams reach valley hit by floods"
    own.title, own.summary = "Flood rescuers get through", "Crews arrived in the valley after two days of rain cut every road."
    shown = write.numbered_items(Story([a, b, own]))
    assert len(shown) == 2 and "NPR" in {i.outlet for i in shown}


def test_the_writer_sees_only_facts_that_two_outlets_share(monkeypatch):
    a, b = items()
    a.summary += " Senator Lindqvist spoke for 40 minutes."
    b.summary = "The measure goes ahead although Trump keeps his pen in his pocket, to the anger of China."
    seen = []

    def call(model, system, user, schema):
        seen.append(user)
        if "facts" in schema["properties"]:
            return {"facts": [{"fact": f, "items": i, "related": False} for f, i in (
                ("Trump will not sign the chip bill", [1, 2]), ("China objects to the bill", [1, 2]),
                ("Allies are asked to restrict exports", [2, 1]), ("Farmers may lose sales", [1]),       # one outlet only
                ("The bill was debated by Lindqvist", [1, 2]))]}                                          # a name only one has
        if "candidates" in schema["properties"]:
            return {"candidates": [{"id": 1, "true_and_fair": True, "clear": 4, "interesting": 4}]}
        d = draft()
        return {**{k: getattr(d, k) for k in write._PROPS if k not in ("facts_used", "hooks")}, "facts_used": [1, 2, 3],
                "hooks": [{"hook": d.hook, "highlight": d.highlight}]}
    monkeypatch.setattr(write, "structured_call", call)
    monkeypatch.setattr(facts, "structured_call", call)
    story = Story([a, b])
    d, used = write.write(story, "m")
    assert "China objects" in seen[1] and not any(x in seen[1] for x in ("Farmers", "Lindqvist", "Outlet:"))
    assert write.outlets_for(d.source_ids, used) == ["BBC", "DW"]
    write.write(story, "m", feedback=["x"], previous=d)
    assert len(seen) == 5 and sum("Items:" in x for x in seen) == 1     # a rewrite does not ask for the facts again
    story.facts = story.facts[:2]
    with pytest.raises(ValueError, match="too few facts"):
        write.write(story, "m")


def hooks_run(monkeypatch, cands, marks, **options):
    d = draft()
    story = Story(items(), facts=[{"fact": f, "items": [1, 2], "related": False} for f in TEXT.split(". ")])

    def call(model, system, user, schema):
        if system == write.JUDGE:
            return {"candidates": [{"id": n, "true_and_fair": t, "clear": c, "interesting": i} for n, (t, c, i) in enumerate(marks, 1)
                                   if n <= user.count("\n[") - len(story.facts) + 1]}
        return {**{k: getattr(d, k) for k in write._PROPS if k not in ("facts_used", "hooks")}, "facts_used": [1, 2],
                "hooks": [{"hook": h, "highlight": m} for h, m in cands]}
    monkeypatch.setattr(write, "structured_call", call)
    monkeypatch.setattr(write, "numbered_items", lambda st: st.items)     # the sample outlets share their words
    return write.write(story, "m", {**write.PLAIN, **options}, strict=False)[0]


FIVE = [("Congress passed the chip bill unanimously", "passed the chip"), ("Trump will not sign the chip bill", "will not sign"),
        ("China objects to the chip bill", "China objects"), ("Farmers may lose sales over the bill", "lose sales"),
        ("Allies are asked to restrict exports", "restrict exports")]


def test_the_best_true_hook_of_five_is_used_and_the_next_is_kept_in_reserve(monkeypatch):
    d = hooks_run(monkeypatch, FIVE, [(True, 3, 3), (False, 5, 5), (True, 5, 4), (True, 4, 4), (True, 2, 5)])
    assert d.hook == FIVE[2][0] and d.highlight == "China objects" and len(d.hooks) == 5 and not d.problems
    assert [s["hook"] for s in d.spare] == [FIVE[3][0], FIVE[0][0]]          # untrue and unclear ones are out
    swapped = d.without({"hook"})
    assert swapped.hook == FIVE[3][0] and swapped.highlight == "lose sales" and swapped.without({"hook"}).without({"hook"}) is None


def test_hooks_that_break_the_rules_never_reach_the_judge(monkeypatch):
    bad = [("Shocking chip bill passed by Congress", "chip bill"), ("Senator Lindqvist wrote the chip bill", "chip bill")]
    d = hooks_run(monkeypatch, [*bad, FIVE[2]], [(True, 4, 4)])
    assert d.hook == FIVE[2][0] and not d.problems
    assert "hook" in {p for p, _ in hooks_run(monkeypatch, bad, []).problems}
    assert "hook" in {p for p, _ in hooks_run(monkeypatch, FIVE, [(False, 5, 5)] * 5).problems}


def test_a_reels_hook_is_short_enough_for_two_seconds(monkeypatch):
    long = ("China objects to the chip bill that Congress passed", "China objects")
    assert hooks_run(monkeypatch, [long, FIVE[0]], [(True, 4, 4)], format="reel").hook == FIVE[0][0]
    assert not write.hook_problems(*long, False) and write.hook_problems(*long, False, reel=True)
    assert "4 to 8 words" in write.system({**write.PLAIN, "format": "reel"}, False) and "{" not in write.system(write.PLAIN, True).replace("{hook, highlight}", "").replace("{who, text}", "")


def test_every_reel_lasts_seven_to_twelve_seconds():
    from worldline import reel
    for hook, a, b in ((4, 2, 2), (8, 9, 10), (8, 11, 12), (6, 5, 4)):
        for slides_too in (True, False):
            w = lambda n: " ".join(["word"] * n)
            p = {"hook": w(hook), "highlight": "", "what_head": w(a) if slides_too else "", "why_head": w(b), "sub": w(a + b)}
            parts, dur = reel.timed(p)
            assert 6.99 <= dur <= 12.01 and parts[0]["b"] >= 0.28 * hook + 0.75 and parts[-1]["b"] - parts[-1]["a"] >= 1.5


def test_a_carousel_dry_run_moves_on_when_a_story_is_too_thin(monkeypatch, tmp_path):
    from worldline import config
    cfg = config.load()
    thin = draft(what_head="", what_text="", why_head="", why_text="", sides=[])
    monkeypatch.setattr(cli, "_checked_draft", lambda *a: (thin, items(), None, False))
    rated = triage.Rated(Story(items()), 4, "tech", 4)
    choice = {"settings": dict(cfg.raw["learning"]["defaults"]), "role": "best", "experiment": None, "only": "carousel"}
    assert cli._preview_candidates(cfg, [rated], None, tmp_path, slots.make(cfg, date(2026, 12, 31), "evening"), 6, choice) == 2
    assert not list(tmp_path.iterdir())
