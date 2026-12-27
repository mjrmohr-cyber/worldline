"""A bad background line is removed and everything is checked again; nothing else gets through."""
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from worldline import check, cli, config, slots, verify, write
from worldline.sources import Item
from worldline.write import Draft

SENTENCE = ("Russian attacks kill at least 12 people across Ukraine, officials say, as strikes hit homes "
            "and power sites in several regions of the country.")
GOOD = "Officials say the strikes hit homes in Ukraine."
META = "This brief includes only the information shared across the source reports."


def items():
    text = "Russian attacks kill at least 12 people across Ukraine, officials say. The strikes hit homes in Ukraine."
    return [Item(outlet=o, title=text, summary=text, link="https://x/" + o,
                 published=datetime(2026, 12, 27, 12, tzinfo=timezone.utc)) for o in ("DW", "Al Jazeera")]


def draft(context=f"{GOOD} {META}", sentence=SENTENCE):
    d = Draft(sentence, "attacks kill", "Conflict", True, "alt", context, ["Ukraine"], [1, 2])
    d.problems = write.check(d, items())
    return d


def claim(part, n, ids):
    return {"part": part, "context_sentence": n, "claim": "c", "supporting_items": ids}


def report(monkeypatch, d, claims, neutrality=()):
    monkeypatch.setattr(verify, "structured_call",
                        lambda *a: {"claims": claims, "neutrality_problems": list(neutrality)})
    return verify.verify(d, items(), "m")


def test_only_the_bad_context_line_is_removed(monkeypatch):
    d = draft()
    r = report(monkeypatch, d, [claim("sentence", 0, [1, 2]), claim("context", 1, [1, 2]), claim("context", 2, [])])
    assert not r.ok
    t = verify.without_bad_context(d, r, items())
    assert t.caption_context == GOOD and t.sentence == d.sentence and not t.problems


@pytest.mark.parametrize("claims,neutrality", [
    ([claim("sentence", 0, [1]), claim("context", 2, [])], []),       # the sentence itself is wrong
    ([claim("context", 2, [])], ["loaded word"]),                       # not only a sourcing problem
    ([claim("context", 1, []), claim("context", 2, [])], []),           # nothing would be left
    ([claim("context", 0, [])], []), ([claim("context", 7, [])], []),   # can't tell which line
])
def test_anything_else_is_still_rejected(monkeypatch, claims, neutrality):
    d = draft()
    r = report(monkeypatch, d, claims, neutrality)
    assert not r.ok and verify.without_bad_context(d, r, items()) is None


def test_names_only_one_outlet_has_are_trimmed_from_context_but_never_from_the_sentence():
    d = draft(f"{GOOD} The strikes also hit Odesa.")
    assert d.problems and verify.without_bad_context(d, None, items()).caption_context == GOOD
    d = draft(GOOD, SENTENCE.replace("the country", "Odesa"))
    assert d.problems and verify.without_bad_context(d, None, items()) is None


def test_splitting_keeps_abbreviations_whole():
    assert write.split_sentences("The U.S. Navy sent a ship. Cuba objects.") == ["The U.S. Navy sent a ship.", "Cuba objects."]


@pytest.mark.parametrize("second_check_ok", [True, False])
def test_trimmed_post_is_fact_checked_again(monkeypatch, tmp_path, second_check_ok):
    checked = []

    def fake_verify(d, used, model):
        checked.append(d.caption_context)
        good = d.caption_context == GOOD and second_check_ok
        c = {**claim("context", 1 if d.caption_context == GOOD else 2, [1, 2] if good else []), "outlets": []}
        return verify.Report([c], [] if good else ["context: bad"], set() if good else {c["context_sentence"]})

    class Renderer:
        def measure(self, html): pass

        def post(self, html, path):
            path.write_bytes(b"x")
            return SimpleNamespace(rendered={}, size=80, lines=5)

    monkeypatch.setattr(write, "write", lambda *a, **k: (draft(), items()))
    monkeypatch.setattr(verify, "verify", fake_verify)
    monkeypatch.setattr(check, "require_ok", lambda out: None)
    story = SimpleNamespace(outlets=["DW", "Al Jazeera"], items=items(), links=[], vector={})
    cfg = config.load()
    code = cli._preview_candidates(cfg, [story], Renderer(), lambda *a: "", tmp_path,
                                   slots.make(cfg, date(2026, 12, 27), "evening"), 6)
    assert checked == [f"{GOOD} {META}", f"{GOOD} {META}", GOOD]
    assert code == (0 if second_check_ok else 2) and (tmp_path / "meta.json").exists() == second_check_ok
    if second_check_ok:
        assert json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))["verified"]["context"] == GOOD
