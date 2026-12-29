"""One named outlet is enough for light subjects; serious ones need two, whatever Claude says."""
import json

import pytest

from worldline import check, pick, sourcing, triage, write
from worldline.pick import Story

from test_picker_and_launch import story
from test_trim import draft, items


@pytest.mark.parametrize("text", ["Three die in factory fire", "Man charged with fraud", "New cancer drug approved", "Voters head to the polls",
                                  "Minister accused of lying", "Drone attack on port", "Court rules on merger", "Flood warnings issued"])
def test_serious_subjects_need_two(text):
    assert sourcing.needs_two(text)


@pytest.mark.parametrize("text", ["Telescope spots a planet with two suns", "Striker breaks the world record", "Chip maker opens a plant in Japan",
                                  "Village holds a cheese-rolling festival"])
def test_light_subjects_do_not(text):
    assert not sourcing.needs_two(text)


def test_only_reputable_single_outlets_are_considered():
    good, serious, minor = story("Planet with two suns found", ["BBC"]), story("Man arrested", ["BBC"]), story("Festival opens", ["MercoPress"])
    assert pick.single_outlet([good, serious, minor, story("Both", ["BBC", "DW"])], ["BBC", "DW"]) == [good]


def test_triage_cannot_relax_a_serious_story(monkeypatch):
    a, b = story("Three killed in crash", ["BBC"]), story("Planet with two suns found", ["BBC"])
    row = {"significance": 4, "interest": 5, "war": False, "needs_two": False, "repeat": False}
    monkeypatch.setattr(triage, "structured_call", lambda *x, **k: {"stories": [{"id": 1, "kind": "other", **row}, {"id": 2, "kind": "science", **row}]})
    queue, notes = triage.triage([a, b], "sonnet", 3, 4)
    assert [r.story for r in queue] == [b] and "needs two outlets" in notes[0]


def light(**kw):
    s = "Congress passed the chip bill unanimously and lets it limit chip exports to China, BBC reports today."
    d = draft(sentence=s, hook="The chip bill limits exports", highlight="limits exports", source_ids=[1], question="", **kw)
    return d, [i for i in items() if i.outlet == "BBC"]


def test_one_outlet_must_be_named_in_the_sentence():
    d, one = light()
    assert not [p for p in write.check(d, one, need=1, credit="BBC") if p[0] == "sentence"]
    d.sentence = d.sentence.replace(", BBC reports", "")
    assert any("credit" in why for _, why in write.check(d, one, need=1, credit="BBC"))


def test_a_serious_word_in_the_finished_text_stops_a_one_outlet_post():
    d, one = light(what_text="Two people were killed.")
    with pytest.raises(ValueError, match="two outlets"):
        write.check(d, one, need=1, credit="BBC")


def test_too_little_shared_falls_back_to_one_outlet_only_when_allowed(monkeypatch):
    asked = []

    def shared(used, model, own, need=2):
        asked.append(need)
        return [] if need == 2 else [{"fact": "f", "items": [1], "outlets": ["BBC"], "related": False}] * 3
    monkeypatch.setattr(write.facts, "shared", shared)
    with pytest.raises(ValueError):
        write._gather_facts(Story(items()), "m", True)
    s = Story(items())
    used = write._gather_facts(s, "m", False)
    assert asked == [2, 2, 1] and s.credit and {i.outlet for i in used} == {s.credit} and s.need == 1


def test_final_check_enforces_it_again(tmp_path, make_post):
    folder = make_post(tmp_path / "p", "2026-12-31-morning")
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    assert check.problems(folder) == []
    for c in meta["verification"]:
        c["outlets"] = ["BBC"]
    meta["credit"] = "BBC"
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert "the caption does not name its only source" in check.problems(folder)


def test_hooks_stay_plain_for_serious_stories():
    o = {**write.PLAIN, "hook": "playful"}
    assert write.HOOKS["playful"] in write.system(o, strict=False) and write.HOOKS["plain"] in write.system(o, strict=True)
    d = draft(hook="Will Trump sign the chip bill now?", highlight="sign")
    assert not [p for p in write.check(d, items(), hook="curious") if "statement" in p[1]]
