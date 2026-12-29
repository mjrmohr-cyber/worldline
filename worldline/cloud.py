"""CLOUD: what GitHub Actions needs around preview and publish. No laptop, no approval.

  gate     decide whether this run has a slot to fill, and wait for the slot if it is early
  record   note how the slot went, update the public page, alert on failure, pause after repeated failures
  pause / resume   the owner's switch
"""
from __future__ import annotations

import html
import logging
import subprocess
import time
from datetime import date, datetime, timedelta, timezone

from . import history, hosting as gh, learn, slots, state

log = logging.getLogger(__name__)
PAGE = "preview/index.html"


def now() -> datetime:
    return datetime.now(timezone.utc)


def _refresh_repo() -> None:
    """After a long wait, pick up any post recorded meanwhile."""
    subprocess.run(["git", "pull", "--ff-only", "-q"], check=True, timeout=120)


def gate(cfg, *, sleep=time.sleep, refresh=_refresh_repo) -> slots.Plan:
    while True:
        learn.load(cfg)     # how many posts a day
        posts = history.published(history.load())
        paused = state.control(cfg.hosting)["paused"]
        p = slots.plan(cfg, now(), posts, state.slots(cfg.hosting), paused)
        log.info("gate: go=%s (%s)", p.go, p.why)
        if not p.go or p.wait_s == 0:
            return p
        sleep(min(p.wait_s, 1800))   # look again at least every half hour: it may be paused meanwhile
        refresh()


TOKEN_SIGNS = ("code 190", "HTTP 401", "OAuth token", "authentication_error", "not signed in", "Invalid bearer",
               "Please run /login", "API Error: 401")


def _kind(why: str) -> str:
    return "token" if any(t in why for t in TOKEN_SIGNS) else "failed"


def record(cfg, slot_key: str, *, code: int | None, outcome: str, why: str, saved: bool, run_url: str) -> str:
    """Write down how this slot went. Returns the status recorded."""
    learn.load(cfg)
    slot = slots.parse(cfg, slot_key) if slot_key else slots.by_clock(cfg, now())
    s = state.slots(cfg.hosting)
    old = s.setdefault("slots", {}).get(slot.key, {})
    entry = {"at": now().isoformat(timespec="seconds"), "run_url": run_url, "attempts": old.get("attempts", 0)}
    failed = short = False
    if outcome == "published":
        done = history.in_slot(history.load(), slot.key) or {}
        entry |= {"status": "published", **{k: done.get(k) for k in ("number", "sentence", "permalink")}}
        s["failures"] = []
        if not saved:
            failed, why = True, "The post is live, but the post history could not be saved. Nothing more will be posted until it is."
    elif outcome in ("skipped", "paused", "off"):
        entry |= {"status": outcome, "why": why}
    elif outcome == "settled":       # an earlier unclear post was found live and recorded; try this slot again
        entry |= {"status": "retry", "why": why}
    elif code == 6:                  # the Claude allowance is used up: only the Reels for 3 days, and say so once
        told = learn.is_short(s.get("allowance_short"), now())
        reel = slot.name in slots.reel_slots(cfg, slot.day)     # a Reel is tried again while its slot is open
        entry |= {"status": "waiting" if reel else "skipped", "why": "the Claude allowance ran short"}
        s["allowance_short"] = entry["at"]
        short = not told
    elif code == 2:
        entry |= {"status": "skipped", "why": "no story passed the checks"}
        s["failures"] = []
    else:
        failed = True
        entry |= {"status": "error", "attempts": entry["attempts"] + 1, "why": why or "the run stopped early"}
    s["slots"][slot.key] = entry
    if failed:
        s.setdefault("failures", []).append(entry["at"])

    warning = _claude_token_warning(cfg, s)
    state.save_slots(cfg.hosting, s, f"{slot.key}: {entry['status']}")

    if failed:
        row = state.failures_in_a_row(s, state.control(cfg.hosting))
        text = f"{slot.key}: {why or 'the run stopped early'}"
        if row >= cfg.schedule["failures_before_pause"]:
            state.set_paused(cfg.hosting, True, f"{row} runs failed in a row. Last problem: {text}")
        else:
            state.alert(cfg.hosting, _kind(text), text, run_url)
    elif short:
        state.alert(cfg.hosting, "allowance", "The Claude allowance ran short, so posts are being skipped to protect the Reels. "
                    "For 3 days only the two Reels a day are made. Then it goes back to normal by itself.", run_url)
    elif warning:
        state.alert(cfg.hosting, "token", warning)
    gh.put_file(cfg.hosting, PAGE, page(cfg, s).encode(), f"Status page: {slot.key} {entry['status']}")
    return entry["status"]


def _claude_token_warning(cfg, s: dict) -> str | None:
    """From 30 days before the Claude token runs out, warn once a week."""
    expires = date.fromisoformat(cfg.raw["tokens"]["claude_expires"])
    today = now().date()
    if today < expires - timedelta(days=30):
        return None
    last = s.get("token_warned")
    if last and today - date.fromisoformat(last) < timedelta(days=7):
        return None
    s["token_warned"] = today.isoformat()
    return (f"The Claude login token runs out around {expires}. Run `claude setup-token` on a computer, save it as "
            "CLAUDE_CODE_OAUTH_TOKEN in GitHub, and update claude_expires in config.toml.")


def page(cfg, s: dict) -> str:
    """A small public page: the last few slots and how they went."""
    e = html.escape
    rows = []
    for key, r in sorted(s.get("slots", {}).items(), key=lambda kv: (kv[0][:10], slots.NAMES.index(kv[0][11:])),
                         reverse=True)[:14]:
        what = r["status"]
        if r["status"] == "published":
            what = f'<a href="{e(r.get("permalink") or "")}">No. {r.get("number") or 0:03d}</a> {e(r.get("sentence") or "")}'
        elif r.get("why"):
            what += f": {e(r['why'])}"
        rows.append(f"<tr><th>{e(key[:10])}<br>{e(key[11:])}</th><td>{what}</td></tr>")
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="robots" content="noindex">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>WORLDLINE status</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:640px;margin:0 auto;padding:16px;background:#F3EFE6;color:#141414}}
th{{text-align:left;vertical-align:top;white-space:nowrap;padding:8px 16px 8px 0}}td{{padding:8px 0}}a{{color:#C8352B}}</style>
<h1>WORLDLINE</h1><p>Recent posts, {e(', '.join(cfg.schedule[n] for n in slots.active(cfg)))} London time.</p>
<table>{''.join(rows)}</table></html>"""
