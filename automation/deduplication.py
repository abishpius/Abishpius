"""Article history and duplicate detection."""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from datetime import date

from .common import HISTORY, arxiv_id, normalize_url, now_local, read_json, settings, write_json

STOP = set("a an and are as at be by for from has how in into is it its new of on or that the this to using what when "
           "why with your you release released releases version introducing announcing update updates model models "
           "ai data learning machine guide practical engineering".split())
VERSIONED = re.compile(r"\b([a-z][a-z0-9+.-]*[a-z0-9+])[ -]v?(\d+(?:\.\d+)+)\b", re.I)


def load_history() -> list[dict]:
    return read_json(HISTORY, {"articles": []})["articles"]


def topic_id(url_or_topic: str) -> str:
    """Deterministic identifier for a development."""
    key = normalize_url(url_or_topic) if "://" in url_or_topic else url_or_topic.strip().lower()
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def tokens(text: str) -> Counter:
    words = re.findall(r"[a-z0-9][a-z0-9.+-]*", text.lower())
    return Counter(w.strip(".-") for w in words if w not in STOP and len(w) > 1)


def similarity(a: str, b: str) -> float:
    """Cosine similarity of term frequencies, 0 to 1."""
    x, y = tokens(a), tokens(b)
    dot = sum(x[w] * y[w] for w in x.keys() & y.keys())
    norm = math.sqrt(sum(v * v for v in x.values()) * sum(v * v for v in y.values()))
    return dot / norm if norm else 0.0


def versions(text: str) -> set[str]:
    return {f"{name.lower()} {version}" for name, version in VERSIONED.findall(text)}


def describe(article: dict) -> str:
    return " ".join([article["title"], article.get("description") or article.get("summary") or "",
                     *article.get("keywords", []), *article.get("tags", [])])


def find_duplicate(item: dict, history: list[dict], today: date | None = None) -> str | None:
    """Explain why `item` repeats a past article, or return None.

    The same announcement, paper or product version is never covered twice.
    Merely similar topics are blocked for a limited number of days.
    """
    cfg = settings()["quality"]
    today = today or now_local().date()
    url = item.get("url", "")
    text = describe(item)
    for past in history:
        if item.get("topic_id") and item["topic_id"] == past["id"]:
            return f"same topic as '{past['title']}'"
        if url and normalize_url(url) == normalize_url(past.get("primary_url") or ""):
            return f"same announcement as '{past['title']}'"
        paper = arxiv_id(url)
        if paper and paper == arxiv_id(past.get("primary_url") or ""):
            return f"same paper as '{past['title']}'"
        if shared := versions(item["title"]) & versions(past["title"]):
            return f"{sorted(shared)[0]} already covered in '{past['title']}'"
        age = (today - date.fromisoformat(past["date"])).days
        if age <= cfg["similar_topic_days"]:
            # Titles alone are also compared, so differing summaries cannot hide a repeat.
            score = max(similarity(text, describe(past)), similarity(item["title"], past["title"]))
            if score >= cfg["duplicate_similarity"]:
                return f"{score:.0%} similar to '{past['title']}' from {past['date']}"
    return None


def related_articles(item: dict, history: list[dict], limit: int = 3) -> list[dict]:
    text = describe(item)
    scored = [(similarity(text, describe(p)), p) for p in history if p.get("status") != "withdrawn"]
    minimum = settings()["quality"]["related_similarity"]
    return [p for s, p in sorted(scored, key=lambda x: -x[0])[:limit] if s >= minimum]


def already_ran(history: list[dict], run_id: str | None, scheduled: bool, today: date | None = None) -> str | None:
    """Stop a retried or repeated run from publishing a second article."""
    day = (today or now_local().date()).isoformat()
    for past in history:
        if run_id and past.get("run_id") == run_id:
            return f"run {run_id} already published '{past['title']}'"
        if scheduled and past.get("trigger") == "schedule" and past["date"] == day:
            return f"a scheduled article was already published today: '{past['title']}'"
    return None


def add_to_history(entry: dict) -> None:
    history = load_history()
    if not any(p["id"] == entry["id"] for p in history):
        history.append(entry)
        write_json(HISTORY, {"articles": history})
