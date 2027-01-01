"""Score candidates out of 100 and order them."""
from __future__ import annotations

from collections import Counter
from datetime import datetime

from .common import now_local, now_utc, prompt, settings, source_tier
from .providers import Provider

# Judged by the model. Credibility and recency (10 points each) are computed below.
JUDGED = {"significance": 20, "usefulness": 20, "relevance": 15, "novelty": 15, "audience": 10}

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["candidates"],
    "properties": {"candidates": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["id", *JUDGED, "category", "organizations", "applications", "has_implementation",
                     "repeats_recent_article", "angle", "rationale"],
        "properties": {
            "id": {"type": "integer"},
            **{name: {"type": "integer"} for name in JUDGED},
            "category": {"type": "string", "enum": list(settings()["categories"])},
            "organizations": {"type": "array", "items": {"type": "string"}},
            "applications": {"type": "string"},
            "has_implementation": {"type": "boolean"},
            "repeats_recent_article": {"type": "boolean"},
            "angle": {"type": "string"},
            "rationale": {"type": "string"},
        }}}},
}


def recency_score(published: str | None, now: datetime | None = None) -> int:
    if not published:
        return 0
    hours = ((now or now_utc()) - datetime.fromisoformat(published)).total_seconds() / 3600
    for limit, points in ((48, 10), (72, 9), (120, 6), (168, 4), (336, 2)):
        if hours <= limit:
            return points
    return 0


def credibility_score(item: dict) -> int:
    points = {"primary": 10, "credible": 7, "other": 3}[source_tier(item["url"])]
    # A repository or paper surfaced only by community votes has not been vetted by a known publisher.
    return min(points, 7) if item.get("discovery") else points


def theme_for(day: datetime) -> dict:
    """Editorial preference for the day; off-calendar days use the most recent slot."""
    slot = "monday" if day.weekday() in (0, 1) else "wednesday" if day.weekday() in (2, 3) else "friday"
    return settings()["calendar"][slot]


def preference(category: str, theme: dict, history: list[dict]) -> float:
    """Tie-breaker in [-3, 6]: calendar fit plus how under-covered a category is."""
    targets = settings()["categories"]
    recent = Counter(a.get("category") for a in history[-40:])
    share = 100 * recent[category] / max(sum(recent.values()), 1) if recent else targets[category]
    balance = max(-3.0, min(3.0, (targets[category] - share) / 10))
    return balance + (3 if category in theme["categories"] else 0)


def rank(provider: Provider, candidates: list[dict], history: list[dict], *, expanded: bool = False,
         day: datetime | None = None) -> list[dict]:
    """Return scored candidates, best first. `score` is the quality score; `order` adds preference."""
    if not candidates:
        return []
    theme = theme_for(day or now_local())
    listing = "\n\n".join(
        f"<candidate id=\"{i}\">\ntitle: {c['title']}\npublished: {c['published']}\nurl: {c['url']}\n"
        f"found in: {', '.join(c.get('found_in', [c['source']]))}\nsummary: {c['summary'][:400]}\n</candidate>"
        for i, c in enumerate(candidates))
    recent = "\n".join(f"- {a['title']}" for a in history[-20:]) or "- none yet"
    task = (f"Today's editorial preference: {theme['theme']}. This must not change your scores.\n\n"
            f"Recently published articles:\n{recent}\n\n")
    if expanded:
        task += ("No routine news item was strong enough, so the window is now 14 days. Also judge each candidate "
                 "as the starting point for an original technical deep dive, and say so in `angle`.\n\n")
    reply = provider.complete("ranking", prompt("topic_selector"), "", task + "Score every candidate.\n\n" + listing, SCHEMA)
    ranked, seen = [], set()
    for row in reply["candidates"]:
        if not 0 <= row["id"] < len(candidates) or row["id"] in seen or row["repeats_recent_article"]:
            continue
        seen.add(row["id"])
        item = dict(candidates[row["id"]])
        scores = {k: max(0, min(cap, int(row[k]))) for k, cap in JUDGED.items()}
        scores["credibility"], scores["recency"] = credibility_score(item), recency_score(item["published"])
        item.update(scores=scores, score=sum(scores.values()),
                    **{k: row[k] for k in ("category", "organizations", "applications", "has_implementation",
                                           "angle", "rationale")})
        item["order"] = round(item["score"] + preference(item["category"], theme, history), 1)
        ranked.append(item)
    return sorted(ranked, key=lambda i: (-i["order"], -i["score"], i["title"]))
