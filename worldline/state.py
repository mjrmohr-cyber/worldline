"""STATE: the small shared memory between cloud runs, on this repo's `state` branch.

  control.json   the pause switch
  slots.json     what happened in each slot, recent failures, and a post whose result is not yet settled
  results.json   how each post did at 24 hours, 72 hours and 7 days (see results.py)
  comments.json  today's comment ideas for the owner (see comments.py)
  learning.json  the settings in use, the current test and the learning log (see learn.py)
  alert.json     written only when the owner needs to know something; Claude messages them when it changes

If the pause switch cannot be read, nothing is posted.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import hosting as gh

CONTROL, SLOTS, ALERT, RESULTS, LEARNING = "control.json", "slots.json", "alert.json", "results.json", "learning.json"
COMMENTS = "comments.json"
KEEP = 60


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _branch(hosting: dict) -> dict:
    return {**hosting, "branch": "state"}


def _read(hosting: dict, path: str) -> dict | None:
    raw = gh.get_file(_branch(hosting), path)
    return None if raw is None else json.loads(raw)


def _write(hosting: dict, path: str, data: dict, message: str) -> None:
    gh.put_file(_branch(hosting), path, json.dumps(data, ensure_ascii=False, indent=2).encode(), message)


def control(hosting: dict) -> dict:
    c = _read(hosting, CONTROL)
    if c is None or not isinstance(c.get("paused"), bool):
        raise gh.HostingError("the pause switch (control.json on the state branch) is missing or unreadable")
    return c


def set_paused(hosting: dict, paused: bool, reason: str) -> None:
    old = _read(hosting, CONTROL) or {}
    c = {"paused": paused, "reason": reason, "at": _now(),
         "resumed_at": old.get("resumed_at") if paused else _now()}
    _write(hosting, CONTROL, c, "Pause publishing" if paused else "Resume publishing")
    if paused:
        alert(hosting, "paused", f"Publishing is paused: {reason}")


def slots(hosting: dict) -> dict:
    return _read(hosting, SLOTS) or {"slots": {}, "failures": []}


def save_slots(hosting: dict, s: dict, message: str) -> None:
    s["slots"] = dict(sorted(s.get("slots", {}).items())[-KEEP:])
    s["failures"] = s.get("failures", [])[-10:]
    _write(hosting, SLOTS, s, message)


def results(hosting: dict) -> dict:
    return _read(hosting, RESULTS) or {}


def save_results(hosting: dict, data: dict) -> None:
    _write(hosting, RESULTS, data, "Record results")


def learning(hosting: dict) -> dict | None:
    return _read(hosting, LEARNING)


def save_learning(hosting: dict, data: dict, log_text: str) -> None:
    _write(hosting, LEARNING, data, "Weekly review")
    gh.put_file(_branch(hosting), "LEARNING.md", log_text.encode(), "Learning log")


def comments(hosting: dict) -> dict:
    return _read(hosting, COMMENTS) or {}


def save_comments(hosting: dict, data: dict) -> None:
    _write(hosting, COMMENTS, data, "Comment ideas")


def failures_in_a_row(s: dict, ctl: dict) -> int:
    """Failed runs since the last good one. Resuming publishing starts the count again."""
    since = ctl.get("resumed_at") or ""
    return sum(1 for f in s.get("failures", []) if f > since)


def alert(hosting: dict, kind: str, message: str, run_url: str = "") -> None:
    _write(hosting, ALERT, {"kind": kind, "message": message[:600], "run_url": run_url, "at": _now()}, f"Alert: {kind}")
