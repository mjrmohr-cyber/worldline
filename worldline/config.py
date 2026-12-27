"""Config loading: config.toml for settings, .env for secrets."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATEGORIES = ["World", "Politics", "Conflict", "Economy", "Climate",
              "Science", "Tech", "Health", "Culture", "Sport"]


@dataclass(frozen=True)
class Feed:
    short: str
    name: str
    url: str


@dataclass
class Config:
    raw: dict
    feeds: list[Feed] = field(default_factory=list)

    @property
    def brand(self) -> dict:
        return self.raw["brand"]

    @property
    def pick(self) -> dict:
        return self.raw["pick"]

    @property
    def schedule(self) -> dict:
        return self.raw["schedule"]

    @property
    def model(self) -> str:
        return self.raw["model"]["name"]

    @property
    def hosting(self) -> dict:
        return self.raw["hosting"]

    @property
    def accents(self) -> dict[str, str]:
        return self.raw["accents"]

    @property
    def instagram(self) -> dict:
        return self.raw["instagram"]


def load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover
        return
    load_dotenv(ROOT / ".env", override=False)


def load(path: Path | None = None) -> Config:
    path = path or ROOT / "config.toml"
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    feeds = [Feed(**f) for f in raw.get("feeds", [])]
    return Config(raw=raw, feeds=feeds)


def secret(name: str, required: bool = True) -> str | None:
    val = (os.environ.get(name) or "").strip()
    if required and not val:
        raise RuntimeError(f"Missing required secret {name} (set it in .env or GitHub Secrets)")
    return val


def use_os_trust_store() -> None:
    """Use the OS certificate store when available (fixes SSL on some Windows setups)."""
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:
        pass
