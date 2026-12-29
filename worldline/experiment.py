"""EXPERIMENT: the 4-week test. One thing changes at a time.

Each phase compares two versions of one thing. They take turns, swapping between mornings and
evenings, so each version gets the same number of each. Set in config.toml, [experiment].
"""
from __future__ import annotations

from datetime import date, timedelta

DEFAULTS = {"cover": "", "question": "with"}   # "": colour for carousels, newsprint for single images


def phase(cfg, day: date) -> dict | None:
    """The phase running on this day, with its first and last day."""
    first = date.fromisoformat(cfg.raw["experiment"]["start"])
    for p in cfg.raw["experiment"]["phases"]:
        last = first + timedelta(days=p["days"] - 1)
        if first <= day <= last:
            return {**p, "first": first, "last": last}
        first = last + timedelta(days=1)
    return None


def assign(cfg, slot) -> dict | None:
    """{"name": ..., "arm": ...} for this slot, or None when no test is running."""
    p = phase(cfg, slot.day)
    if p is None:
        return None
    turn = (slot.day - p["first"]).days + (slot.name == "evening")
    return {"name": p["name"], "arm": p["arms"][turn % 2]}


def setting(assigned: dict | None, name: str) -> str:
    return assigned["arm"] if assigned and assigned["name"] == name else DEFAULTS[name]
