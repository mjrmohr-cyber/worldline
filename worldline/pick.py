"""PICK: group headlines describing the same event and rank the groups.

Grouping is lexical (TF-IDF cosine, average-linkage clustering) with proper nouns
boosted. It is deliberately conservative; the writer also reports which sources it
actually used, and the 2-outlet rule is re-checked on that list.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from .sources import Item

STOP = set("""
a about above after again against all also am an and any are as at be because been before being
below between both but by can could did do does doing down during each few for from further had has
have having he her here hers herself him himself his how i if in into is it its itself just me more
most my myself no nor not now of off on once only or other our ours out over own same she should so
some such than that the their theirs them themselves then there these they this those through to too
under until up very was we were what when where which while who whom why will with would you your
says said say saying new news latest live update updates report reports reported amid after over
year years day days week weeks month first last one two three people man woman men women world
told tells could may might us via get gets make makes made take takes took back call calls called
""".split())
_WORD = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’\-]+|\d[\d,.]*")


def _stem(w: str) -> str:
    w = w.lower().replace("’", "'")
    if w.endswith("'s"):
        w = w[:-2]
    for suf in ("ians", "ian", "ese", "ish"):  # Ukrainian -> ukra(ine) ~ crude demonym folding
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[: len(w) - len(suf)][:6]
    if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return w[:7]  # crude prefix stem: "ukraine"/"ukrain" etc.


def tokens(text: str) -> Counter:
    out: Counter = Counter()
    words = _WORD.findall(text)
    for i, w in enumerate(words):
        lw = w.lower()
        if lw in STOP or len(lw) < 3:
            continue
        weight = 1.0
        if w[0].isupper() and i > 0:
            weight = 2.0  # proper nouns carry the event identity
        out[_stem(w)] += weight
    return out


def item_text(it: Item) -> str:
    # Title counts double: it is the densest description of the event.
    return f"{it.title}. {it.title}. {it.summary}"


@dataclass
class Story:
    items: list[Item]
    vector: dict = field(default_factory=dict, repr=False)
    related: list[Item] = field(default_factory=list)   # connected coverage, for background only
    facts: list[dict] | None = None                    # filled in by the writer: what the outlets say
    credit: str = ""                                   # set when only this outlet is used: the post must name it

    @property
    def need(self) -> int:
        """How many outlets must back every claim."""
        return 1 if self.credit else 2

    @property
    def outlets(self) -> list[str]:
        return sorted({i.outlet for i in self.items})

    @property
    def latest(self):
        return max(i.published for i in self.items)

    @property
    def links(self) -> list[str]:
        return [i.link for i in self.items if i.link]

    def keywords(self, n: int = 12) -> list[str]:
        return [k for k, _ in sorted(self.vector.items(), key=lambda kv: -kv[1])[:n]]


def _tfidf(docs: list[Counter]) -> list[dict]:
    df: Counter = Counter()
    for d in docs:
        df.update(set(d))
    n = len(docs)
    vecs = []
    for d in docs:
        v = {t: (1 + math.log(c)) * math.log((1 + n) / (1 + df[t])) for t, c in d.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({t: x / norm for t, x in v.items()})
    return vecs


def cosine(a: dict, b: dict) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(t, 0.0) for t, x in a.items())


def cluster(items: list[Item], threshold: float) -> list[Story]:
    vecs = _tfidf([tokens(item_text(i)) for i in items])
    clusters: list[list[int]] = [[i] for i in range(len(items))]
    sim = [[cosine(vecs[i], vecs[j]) if i != j else 1.0 for j in range(len(items))] for i in range(len(items))]

    def link(a: list[int], b: list[int]) -> float:
        return sum(sim[i][j] for i in a for j in b) / (len(a) * len(b))

    while True:
        best, pair = threshold, None
        for x in range(len(clusters)):
            for y in range(x + 1, len(clusters)):
                s = link(clusters[x], clusters[y])
                if s > best:
                    best, pair = s, (x, y)
        if not pair:
            break
        x, y = pair
        clusters[x].extend(clusters[y])
        del clusters[y]

    stories = []
    for c in clusters:
        merged: dict = {}
        for i in c:
            for t, x in vecs[i].items():
                merged[t] = merged.get(t, 0.0) + x
        norm = math.sqrt(sum(x * x for x in merged.values())) or 1.0
        stories.append(Story([items[i] for i in c], {t: x / norm for t, x in merged.items()}))
    return stories


def rank(stories: list[Story], min_outlets: int) -> list[Story]:
    ok = [s for s in stories if len(s.outlets) >= min_outlets]
    return sorted(ok, key=lambda s: (len(s.outlets), s.latest), reverse=True)


def single_outlet(stories: list[Story], reputable: list[str]) -> list[Story]:
    """Stories only one reputable outlet has, on subjects where one is enough: newest first, taking turns by outlet."""
    from .sourcing import needs_two
    by: dict[str, list[Story]] = {}
    for s in sorted(stories, key=lambda s: s.latest, reverse=True):
        if len(s.outlets) == 1 and s.outlets[0] in reputable and not needs_two(" ".join(f"{i.title}. {i.summary}" for i in s.items)):
            by.setdefault(s.outlets[0], []).append(s)
    turns = max((len(v) for v in by.values()), default=0)
    return [v[n] for n in range(turns) for v in by.values() if n < len(v)]


def add_related(stories: list[Story], items: list[Item], floor: float, limit: int = 6) -> None:
    """Give each story the closest other coverage. It never counts as a source for the story."""
    vecs = _tfidf([tokens(item_text(i)) for i in items])
    for s in stories:
        own = {id(i) for i in s.items}
        near = sorted(((cosine(s.vector, v), n) for n, v in enumerate(vecs) if id(items[n]) not in own), reverse=True)
        s.related = [items[n] for score, n in near[:limit] if score >= floor]


def already_posted(story: Story, history_posts: list[dict], similarity: float) -> bool:
    links = set(story.links)
    for p in history_posts:
        if links & set(p.get("links", [])):
            return True
        past = p.get("vector") or {}
        if past and cosine(story.vector, past) >= similarity:
            return True
    return False


def pick_candidates(items: list[Item], cfg_pick: dict, history_posts: list[dict]) -> tuple[list[Story], list[str]]:
    """Return ranked, unposted candidate stories plus log notes explaining what was skipped."""
    notes: list[str] = []
    stories = cluster(items, cfg_pick["cluster_threshold"])
    several, single = rank(stories, 2), single_outlet(stories, cfg_pick["reputable"])
    notes.append(f"{len(items)} items -> {len(stories)} groups -> {len(several)} with 2+ outlets, "
                 f"{len(single)} from one reputable outlet")
    out: list[Story] = []
    for group, most in ((several, cfg_pick["max_candidates"]), (single, cfg_pick["max_single_outlet"])):
        kept = 0
        for s in group:
            if kept >= most:
                break
            if already_posted(s, history_posts, cfg_pick["dedupe_similarity"]):
                notes.append(f"skip (already posted): {s.items[0].title}")
                continue
            out.append(s)
            kept += 1
    add_related(out, items, cfg_pick["related_similarity"])
    return out, notes
