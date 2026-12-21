"""Typographic clean-up: curly quotes, proper dashes, no orphaned last word."""
from __future__ import annotations

import re

NBSP = "\u00a0"


def smarten(text: str) -> str:
    t = text.strip()
    t = re.sub(r"\s+", " ", t)
    # Dashes: spaced hyphen or double hyphen -> spaced en dash (British style); number ranges -> en dash.
    t = re.sub(r"\s+--?\s+", " \u2013 ", t)
    t = re.sub(r"(?<=\d)-(?=\d)", "\u2013", t)
    t = t.replace("\u2014", " \u2013 ").replace("  ", " ")
    t = re.sub(r"\s+\u2013\s+", " \u2013 ", t)
    # Double quotes: opening after start/space/bracket, otherwise closing.
    t = re.sub(r'(^|[\s(\[\u2013])"', "\\1\u201c", t)
    t = t.replace('"', "\u201d")
    # Single quotes / apostrophes.
    t = re.sub(r"(^|[\s(\[\u2013\u201c])'", "\\1\u2018", t)
    t = t.replace("'", "\u2019")
    return t


def no_orphan(text: str) -> str:
    """Join the last two words with a non-breaking space."""
    head, sep, last = text.rpartition(" ")
    return f"{head}{NBSP}{last}" if sep else text


def plain(text: str) -> str:
    """Normalise for comparison (straight quotes, plain spaces)."""
    return (text.replace(NBSP, " ").replace("\u2019", "'").replace("\u2018", "'")
            .replace("\u201c", '"').replace("\u201d", '"'))
