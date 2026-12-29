"""PICK, part 2: rank the multi-outlet stories by international significance.

One headless Claude call reads only the headlines of each candidate group and rates it.
Then, in order:
  1. Stories of broad international significance (significance >= min_significance).
  2. Individual crime or court cases, only as a last resort, and only if they also meet
     the significance bar.
Anything below the bar is never posted. If nothing above it passes the fact checks,
the day is skipped.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from .llm import structured_call
from .pick import Story

log = logging.getLogger(__name__)

KINDS = ["geopolitics", "conflict", "disaster", "economy", "climate", "science", "tech", "health",
         "culture", "sport", "individual_crime_or_court", "other"]

SYSTEM = """You are the front-page editor of a daily world news brief that posts one story at a time.
Rate each numbered candidate story, judging only from its headlines.

significance (1-5), for a global audience:
5 = major world event: war or peace moves between states, a disaster with mass casualties, a
    decision that changes life or markets in many countries.
4 = significant international story: clear consequences beyond one country's borders, or a
    national event the whole world is watching.
3 = important mainly inside one country or region.
2 = human interest, celebrity, culture or sport of limited consequence.
1 = minor.

kind: choose "individual_crime_or_court" for a story about one crime, one defendant, a trial,
sentencing or police case, however shocking, unless it is an international court or tribunal
ruling on states or leaders (then use geopolitics). Otherwise pick the closest kind.

war: true if the story is mainly about war, military action, an armed attack or the threat of one.

repeat: true if the story is the same event as one of the "Already posted" sentences, or only a
follow-up, reaction or update to it. A clearly separate event in the same country is not a repeat.

Judge consequence and reach, not how much coverage or emotion a story attracts."""

SCHEMA = {
    "type": "object",
    "properties": {
        "stories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "significance": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
                    "kind": {"type": "string", "enum": KINDS},
                    "war": {"type": "boolean"},
                    "repeat": {"type": "boolean"},
                    "reason": {"type": "string"},
                },
                "required": ["id", "significance", "kind", "war", "repeat", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["stories"],
    "additionalProperties": False,
}


@dataclass
class Rated:
    story: Story
    significance: int
    kind: str
    reason: str
    war: bool = False

    @property
    def last_resort(self) -> bool:
        return self.kind == "individual_crime_or_court"


def _prompt(stories: list[Story], posted: list[str] = ()) -> str:
    parts = []
    for n, s in enumerate(stories, 1):
        heads = "\n".join(f"   - [{i.outlet}] {i.title}" for i in s.items[:6])
        parts.append(f"[{n}] reported by {len(s.outlets)} outlets\n{heads}")
    done = "Already posted:\n" + "\n".join(f"- {s}" for s in posted) + "\n\n" if posted else ""
    return done + "Candidate stories:\n\n" + "\n\n".join(parts)


def is_war(post: dict) -> bool:
    """Posts from before this was recorded are judged by their label."""
    return bool(post.get("war", post.get("category") == "Conflict"))


def limit_war(eligible: list[Rated], today: list[dict], most: int) -> tuple[list[Rated], list[str]]:
    """Once a day has had its war stories, leave the rest out, even if that means skipping the slot."""
    if sum(is_war(p) for p in today) < most:
        return eligible, []
    return ([r for r in eligible if not r.war],
            [f"enough war for one day: {r.story.items[0].title}" for r in eligible if r.war])


def order(rated: list[Rated], min_significance: int, recent: list[dict] = (), war_gap: int = 2
          ) -> tuple[list[Rated], list[str]]:
    """Eligible stories in posting order, plus notes on what was dropped and why.

    Variety only changes the order among stories that already meet the bar: it never lets one in."""
    after_war = any(is_war(p) for p in list(recent)[-war_gap:]) if war_gap else False
    last_kind = recent[-1].get("kind_of_story") if recent else None

    def same_again(r: Rated) -> int:
        return 2 if r.war and after_war else 1 if r.kind == last_kind else 0
    notes, eligible = [], []
    for r in rated:
        if r.significance < min_significance:
            notes.append(f"below the bar ({r.significance}/5, {r.kind}): {r.story.items[0].title}")
        else:
            eligible.append(r)
    eligible.sort(key=lambda r: (r.last_resort, same_again(r), -r.significance, -len(r.story.outlets),
                                 -r.story.latest.timestamp()))
    return eligible, notes


def triage(stories: list[Story], model: str, min_significance: int,
           recent: list[dict] = (), war_gap: int = 2) -> tuple[list[Rated], list[str]]:
    if not stories:
        return [], []
    posted = [p["sentence"] for p in recent if p.get("sentence")]
    data = structured_call(model, SYSTEM, _prompt(stories, posted), SCHEMA)
    by_id = {s["id"]: s for s in data["stories"]}
    rated, repeats = [], []
    for n, story in enumerate(stories, 1):
        s = by_id.get(n)
        if s is None:  # unrated: treat as not significant rather than guess
            rated.append(Rated(story, 1, "other", "not rated"))
        elif s.get("repeat"):
            repeats.append(f"skip (same event as a recent post): {story.items[0].title}")
        else:
            rated.append(Rated(story, int(s["significance"]), s["kind"], s["reason"], bool(s.get("war"))))
    for r in rated:
        log.info("triage %d/5 %-26s %s%s", r.significance, r.kind, "[war] " if r.war else "", r.story.items[0].title)
    eligible, notes = order(rated, min_significance, recent, war_gap)
    return eligible, repeats + notes
