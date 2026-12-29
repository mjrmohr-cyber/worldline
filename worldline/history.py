"""data/history.json: what has been published, used for numbering and de-duplication."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import ROOT

PATH = ROOT / "data" / "history.json"
EXTRA = ("hook", "style", "kind_of_story", "war", "experiment", "role", "features")   # for variety and for the results
META_KEYS = ("date", "slot", "number", "sentence", "category", "outlets", "links", "vector", *EXTRA)


def load(path: Path = PATH) -> dict:
    if not path.exists():
        return {"posts": []}
    return json.loads(path.read_text(encoding="utf-8"))


def save(data: dict, path: Path = PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def published(data: dict) -> list[dict]:
    """Published daily stories (the launch post is not one: it has no number and no story)."""
    return [p for p in data["posts"] if p.get("status") == "published" and p.get("kind", "daily") == "daily"]


def launch_published(data: dict) -> bool:
    return any(p.get("status") == "published" and p.get("kind") == "launch" for p in data["posts"])


def next_publish_kind(data: dict) -> str:
    """The launch post goes out before any daily story; one post per run."""
    return "daily" if launch_published(data) else "launch"


def record_launch(data: dict, media_id: str, permalink: str | None) -> dict:
    entry = {"status": "published", "kind": "launch", "number": 0, "media_id": media_id,
             "permalink": permalink, "published_at": datetime.now(timezone.utc).isoformat()}
    data["posts"].append(entry)
    return entry


def next_number(data: dict) -> int:
    return len(published(data)) + 1


def recent_published(data: dict, days: int, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    out = []
    for p in published(data):
        try:
            when = datetime.fromisoformat(p["published_at"])
        except (KeyError, ValueError):
            out.append(p)  # unknown date: be safe, keep it in the dedupe set
            continue
        if when >= cutoff:
            out.append(p)
    return out


def in_slot(data: dict, key: str) -> dict | None:
    return next((p for p in published(data) if p.get("slot") == key), None)


def record_published(data: dict, meta: dict, media_id: str, permalink: str | None,
                     published_at: str | None = None) -> dict:
    entry = {
        "status": "published",
        "kind": "daily",
        "date": meta["date"],
        "slot": meta.get("slot"),
        "number": meta["number"],
        "sentence": meta["sentence"],
        "category": meta["category"],
        "outlets": meta["outlets"],
        "links": meta["links"],
        "vector": meta["vector"],
        **{k: meta[k] for k in EXTRA if meta.get(k) is not None},
        "media_id": media_id,
        "permalink": permalink,
        "published_at": published_at or datetime.now(timezone.utc).isoformat(),
    }
    data["posts"].append(entry)
    return entry
