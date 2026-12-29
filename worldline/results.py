"""RESULTS: how the posts are doing, read from Instagram's official API, and what the test shows so far.

Saved as results.json on the `state` branch several times a day. Reach, views, saves, shares and follows
need the instagram_manage_insights permission; until the token has it, only likes and comments are recorded.

Posts are compared at the same age: the first reading taken 2 to 7 days after posting. The verdicts are
plain rules, not opinions: too few posts, no clear difference, or a difference unlikely to be chance.
"""
from __future__ import annotations

import logging
import random
from datetime import date, datetime, timezone
from statistics import mean, median

from . import experiment, history

log = logging.getLogger(__name__)
MIN_AGE_H, MAX_AGE_H = 48, 168
KEEP_FOLLOWERS = 120
LABELS = {"colour": "colour cover", "paper": "newsprint cover", "with": "question in the caption", "without": "no question"}
NAMES = {"cover": "cover colour", "question": "a question in the caption"}


def _age_h(post: dict, now: datetime) -> float:
    return (now - datetime.fromisoformat(post["published_at"])).total_seconds() / 3600


def collect(ig, posts: list[dict], old: dict, now: datetime) -> dict:
    """Add a fresh reading for every published post. A post that can't be read keeps its last numbers."""
    data = {"posts": dict(old.get("posts", {})), "followers": list(old.get("followers", []))}
    unread, blocked = [], False
    for p in posts:
        mid = str(p.get("media_id"))
        row = {**data["posts"].get(mid, {}),
               **{k: p.get(k) for k in ("slot", "number", "hook", "sentence", "style", "category", "kind_of_story", "war",
                                        "experiment", "permalink", "published_at")}}
        try:
            got = ig.media_counts(mid)
            if not blocked:
                extra = ig.media_insights(mid)
                blocked = extra is None
                got |= extra or {}
        except Exception as ex:   # one deleted post must not stop the rest
            log.warning("could not read No. %s: %s", p.get("number"), ex)
            unread.append(p.get("number"))
            data["posts"][mid] = row
            continue
        got["age_h"] = round(_age_h(p, now), 1)
        row["latest"] = got
        # Keep the first reading in the window; replace it only if it was taken without the insights permission.
        if MIN_AGE_H <= got["age_h"] <= MAX_AGE_H and "reach" not in row.get("compare", {}) \
                and ("reach" in got or "compare" not in row):
            row["compare"] = got
        data["posts"][mid] = row
    if posts and len(unread) == len(posts):
        raise RuntimeError("none of the posts could be read from Instagram")
    today = now.date().isoformat()
    data["followers"] = ([f for f in data["followers"] if f["date"] != today]
                         + [{"date": today, "count": ig.followers()}])[-KEEP_FOLLOWERS:]
    return {"updated": now.isoformat(timespec="seconds"), "insights": not blocked, **data}


def _chance(a: list[float], b: list[float], rounds: int = 4000) -> float:
    """How often a gap this big would appear if the version made no difference (permutation test)."""
    rng, both, gap = random.Random(1), a + b, abs(mean(a) - mean(b))
    hits = 0
    for _ in range(rounds):
        rng.shuffle(both)
        hits += abs(mean(both[:len(a)]) - mean(both[len(a):])) >= gap - 1e-9
    return hits / rounds


def _sum(rows: list[dict], *keys: str) -> int:
    return sum(r.get(k) or 0 for r in rows for k in keys)


def compare(rows: list[dict], phase: dict, least: int) -> dict:
    """One phase of the test. `rows` are the posts that took part."""
    out = {"name": phase["name"], "arms": {}}
    values = []
    for arm in phase["arms"]:
        read = [r["compare"] for r in rows if r["experiment"] == {"name": phase["name"], "arm": arm}
                and "reach" in r.get("compare", {})]
        out["arms"][arm] = {
            "posts": len(read), "median_reach": median([r["reach"] for r in read]) if read else None,
            **{k: _sum(read, k) for k in ("shares", "saved", "follows", "comments", "likes")}}
        values.append([float(r["reach"]) for r in read])
    a, b = values
    if min(len(a), len(b)) < least:
        out["verdict"] = "too early"
        out["text"] = f"Too early to say: {len(a)} and {len(b)} posts can be compared, and at least {least} of each are needed."
        return out
    x, y = phase["arms"]
    p = _chance(a, b)
    lead, other = (x, y) if mean(a) >= mean(b) else (y, x)
    # Shares, saves and follows count as well as reach: a wider reach that nobody acts on is not a win.
    acts = {arm: _sum([out["arms"][arm]], "shares", "saved", "follows") / out["arms"][arm]["posts"] for arm in (x, y)}
    if p >= 0.1:
        out["verdict"], out["text"] = "no clear difference", "No clear difference in reach: the gap could easily be chance."
    elif acts[lead] < acts[other]:
        out["verdict"] = "mixed"
        out["text"] = (f"Mixed: {LABELS[lead]} reached more people, but {LABELS[other]} got more shares, saves and follows.")
    else:
        out["verdict"] = lead
        out["text"] = f"{LABELS[lead].capitalize()} did better: more reach, and no fewer shares, saves and follows."
    return out


def report(cfg, data: dict, today: date) -> dict:
    """The part the weekly summary quotes. Plain text, one finding per line."""
    rows = list(data["posts"].values())
    phases, first = [], date.fromisoformat(cfg.raw["experiment"]["start"])
    lines = []
    now_running = experiment.phase(cfg, today)
    week = [f for f in data["followers"] if (today - date.fromisoformat(f["date"])).days <= 7]
    if week:
        change = week[-1]["count"] - week[0]["count"]
        lines.append(f"Followers: {week[-1]['count']} ({change:+d} since {week[0]['date']}).")
    if not data["insights"]:
        lines.append("Reach, views, saves, shares and follows are missing: the Instagram token does not have the "
                     "instagram_manage_insights permission yet. Without it the test cannot give a result.")
    new = [r for r in rows if r.get("style")]
    readable = [r for r in new if "reach" in r.get("compare", {})]
    if readable:
        for style in ("carousel", "single"):
            c = [r["compare"] for r in readable if r["style"] == style]
            if c:
                lines.append(f"{style.capitalize()} posts ({len(c)}): median reach {median([x['reach'] for x in c]):g}, "
                             f"{_sum(c, 'shares')} shares, {_sum(c, 'saved')} saves, {_sum(c, 'follows')} follows.")
        best = max(readable, key=lambda r: (_sum([r["compare"]], "shares", "saved", "follows"), r["compare"]["reach"]))
        lines.append(f"Strongest post so far: No. {best['number']:03d}, {best['hook']} ({best['permalink']}). One post proves nothing.")
    recent = sorted((r for r in rows if r.get("published_at")), key=lambda r: r["published_at"])[-14:]
    if recent:
        war = sum(bool(r.get("war", False) or (r.get("war") is None and r.get("category") == "Conflict")) for r in recent)
        lines.append(f"Topics: {war} of the last {len(recent)} posts were about war.")
    days = 0
    for p in cfg.raw["experiment"]["phases"]:
        started = (today - first).days >= days
        days += p["days"]
        if not started:
            continue
        c = compare([r for r in rows if r.get("experiment")], p, cfg.raw["experiment"]["min_posts_per_arm"])
        c["running"] = bool(now_running and now_running["name"] == p["name"])
        phases.append(c)
        lines.append(f"Test of {NAMES[p['name']]} ({'running' if c['running'] else 'finished'}): {c['text']}")
    if today < first:
        nxt = f"The 4-week test starts on {first}."
    elif now_running:
        rest = [p["name"] for p in cfg.raw["experiment"]["phases"]]
        after = rest[rest.index(now_running["name"]) + 1:]
        nxt = f"This test runs until {now_running['last']}." + (f" After that: {NAMES[after[0]]}." if after else " It is the last one.")
    else:
        won = [f"keep {LABELS[c['verdict']]}" for c in phases if c["verdict"] in LABELS]
        nxt = "The 4-week test is over. " + (f"Try next: {'; '.join(won)}, and test a short Reel." if won
                                             else "Nothing won clearly. Try next: test a short Reel against the carousel.")
    lines.append(nxt)
    return {"lines": lines, "tests": phases}


def update(cfg, ig, now: datetime, old: dict) -> dict:
    from . import slots
    data = collect(ig, history.published(history.load()), old, now)
    return {**data, "report": report(cfg, data, slots.local_day(cfg, now))}
