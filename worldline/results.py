"""RESULTS: how the posts are doing, read from Instagram's official API.

Each post is read at about 24 hours, 72 hours and 7 days, so posts can be compared at the same age.
Saved as results.json on the `state` branch several times a day; learn.py draws the conclusions once a week.
Reach, views, saves, shares and follows need the instagram_manage_insights permission. Until the token has it,
only likes, comments and the follower count are recorded. Instagram does not report follows for Reels.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from . import history

log = logging.getLogger(__name__)
# Age in hours: (target, earliest, latest). GitHub's timer is erratic, so the reading nearest the target is kept.
AGES = {"24": (24, 18, 42), "72": (72, 60, 100), "168": (168, 150, 216)}
STOP_AFTER_H = 240          # older posts keep their last numbers
KEEP_DAYS = 120
KEEP = ("slot", "number", "hook", "sentence", "style", "category", "kind_of_story", "war", "experiment", "role",
        "features", "permalink", "published_at")


def _age_h(post: dict, now: datetime) -> float:
    return (now - datetime.fromisoformat(post["published_at"])).total_seconds() / 3600


def collect(ig, posts: list[dict], old: dict, now: datetime) -> dict:
    """Add a fresh reading for every recent post. A post that can't be read keeps its last numbers."""
    rows, unread, tried, blocked = dict(old.get("posts", {})), 0, 0, False
    for p in posts:
        mid, age = str(p.get("media_id")), round(_age_h(p, now), 1)
        row = {**rows.get(mid, {}), **{k: p.get(k) for k in KEEP}}
        rows[mid] = row
        if age > STOP_AFTER_H and "reach" in row.get("latest", {}):
            continue
        tried += 1
        try:
            got = ig.media_counts(mid)
            if not blocked:
                extra = ig.media_insights(mid, reel=p.get("style") == "reel")
                blocked = extra is None
                got |= extra or {}
        except Exception as ex:   # one deleted post must not stop the rest
            log.warning("could not read No. %s: %s", p.get("number"), ex)
            unread += 1
            continue
        got["age_h"] = age
        row["latest"] = got
        at = row["at"] = dict(row.get("at", {}))
        for name, (target, first, last) in AGES.items():
            if not first <= age <= last:
                continue
            had = at.get(name)
            nearer = had is None or abs(age - target) < abs(had["age_h"] - target)
            # A reading with reach always beats one without; otherwise the nearest to the target age is kept.
            if had is None or ("reach" in got) > ("reach" in had) or (nearer and ("reach" in got) == ("reach" in had)):
                at[name] = got
    if tried and unread == tried:
        raise RuntimeError("none of the posts could be read from Instagram")
    today = now.date().isoformat()
    seen = [r["latest"] for r in rows.values() if "views" in r.get("latest", {})]
    totals = [t for t in old.get("totals", []) if t["date"] != today]
    if not totals:   # the follower counts recorded before totals existed
        totals = [{"date": f["date"], "followers": f["count"], "views": None} for f in old.get("followers", []) if f["date"] != today]
    totals.append({"date": today, "followers": ig.followers(), "views": sum(r["views"] or 0 for r in seen) if seen else None})
    return {"updated": now.isoformat(timespec="seconds"), "insights": not blocked, "posts": rows, "totals": totals[-KEEP_DAYS:]}


def _on(totals: list[dict], day: date) -> dict | None:
    """The totals on that day, or up to 2 days earlier if that day was missed."""
    return next((t for t in reversed(totals) if day - timedelta(days=2) <= date.fromisoformat(t["date"]) <= day), None)


def report(data: dict, today: date) -> list[str]:
    """Plain facts for the weekly summary, one per line."""
    now, week, before = (_on(data["totals"], today - timedelta(days=d)) for d in (0, 7, 14))
    lines = []
    if now:
        text = f"Followers: {now['followers']}"
        if week:
            text += f" ({now['followers'] - week['followers']:+d} this week"
            text += f", {week['followers'] - before['followers']:+d} last week)" if before else ")"
        lines.append(text + ".")
    if not data["insights"]:
        lines.append("Reach, views, saves, shares and follows are missing: the Instagram token does not have the "
                     "instagram_manage_insights permission yet. Nothing can be learned until it does.")
    elif now and now["views"] is not None and week and week["views"] is not None:
        text = f"Views: {now['views'] - week['views']} this week"
        if before and before["views"] is not None:
            text += f", against {week['views'] - before['views']} last week"
        lines.append(text + ".")
    else:
        lines.append("Views: no comparison yet, as a full week of view counts is needed.")
    got = [r for r in data["posts"].values() if "reach" in r.get("latest", {}) and r.get("published_at")
           and (today - date.fromisoformat(r["published_at"][:10])).days <= 7]
    if got:
        top = max(got, key=lambda r: r["latest"]["reach"])
        lines.append(f"Widest reach this week: No. {top['number']:03d}, {top.get('hook') or top['sentence']} "
                     f"({top['latest']['reach']} people, {top['permalink']}). One post proves nothing.")
    return lines


def update(cfg, ig, now: datetime, old: dict) -> dict:
    from . import slots
    data = collect(ig, history.published(history.load()), old, now)
    return {**data, "report": {"lines": report(data, slots.local_day(cfg, now))}}
