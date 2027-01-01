"""Topic discovery and source gathering."""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urlencode, urljoin

from bs4 import BeautifulSoup

from . import sources as registry
from .common import (arxiv_id, host_matches, log, normalize_url, settings, source_config, source_kind,
                     source_tier)
from .deduplication import find_duplicate, topic_id
from .net import FetchError, fetch
from .providers import Provider
from .ranking import prescore, rank

def page_text(content: str) -> tuple[str, str]:
    """Return (title, readable text) for an HTML page."""
    soup = BeautifulSoup(content, "html.parser")
    meta = soup.find("meta", property="og:title")
    title = (meta.get("content") if meta else "") or (soup.title.get_text(" ", strip=True) if soup.title else "")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form", "svg", "noscript", "iframe"]):
        tag.decompose()
    main = soup.find("article") or soup.find("main") or soup.body or soup
    if len(main.get_text(strip=True)) < 600 and soup.body:
        main = soup.body
    text = re.sub(r"\n{3,}", "\n\n", main.get_text("\n", strip=True))
    return re.sub(r"\s+", " ", title).strip()[:200], text


def page_links(content: str, base: str, limit: int = 8) -> list[str]:
    """Links in the main text that point to sources good enough to cite."""
    soup = BeautifulSoup(content, "html.parser")
    main = soup.find("article") or soup.find("main") or soup.body or soup
    for tag in main(["nav", "footer", "header", "aside"]):
        tag.decompose()
    links = [urljoin(base, a["href"]).partition("#")[0] for a in main.find_all("a", href=True)]
    good = {normalize_url(u): u for u in reversed(links)
            if u.startswith("https://") and len(u) < 200 and source_tier(u) != "other" and normalize_url(u) != normalize_url(base)}
    return list(good.values())[::-1][:limit]


def dated_section(text: str, url: str) -> str:
    """For release-note pages that list many dates, start at the entry the URL points to."""
    fragment = url.partition("#")[2]
    when = registry.parse_date(re.sub(r"[_]", " ", fragment)) if re.search(r"20\d\d", fragment) else None
    if when:
        for form in (f"{when:%B} {when.day}, {when.year}", f"{when:%Y-%m-%d}"):
            if (at := text.find(form)) >= 0:
                return text[at:at + 6000]
    return text


def fetch_source(url: str, full: bool = True) -> dict | None:
    """Fetch one page as evidence. Only pages that load can be cited. `full` adds the text of arXiv papers."""
    if host_matches(url, source_config()["blocked_domains"]):
        return None
    paper, limit = arxiv_id(url), settings()["research"]["max_chars_per_source"]
    try:
        page = fetch(url, cache=True)
        if not re.search(r"html|text|xml", page.content_type, re.I):
            return None
        title, text = page_text(page.text)
        if paper and full:  # the abstract page is the citation; add the full text when arXiv has an HTML version
            try:
                text += "\n\n" + page_text(fetch(f"https://arxiv.org/html/{paper}", cache=True).text)[1]
            except FetchError:
                log.info("no HTML full text for arXiv %s", paper)
    except FetchError as exc:
        log.info("source not usable: %s", exc)
        return None
    text = dated_section(text, url)
    if len(text) < 400:
        return None
    if len(text) > limit:
        text = text[:limit] + "\n[source text shortened here]"
    final = url if "#" in url or paper else page.url
    return {"url": final, "title": title or final, "tier": source_tier(final), "kind": source_kind(final), "text": text,
            "links": page_links(page.text, page.url)}


def source_block(sources: list[dict]) -> str:
    """Render evidence for a prompt, with delimiters that page text cannot forge."""
    blocks = []
    for s in sources:
        text = re.sub(r"</?\s*(source|candidate|article)\b", "[tag removed]", s["text"], flags=re.I)
        title = s["title"].replace('"', "'").replace("<", "").replace(">", "")
        blocks.append(f"<source id=\"{s['id']}\" title=\"{title}\" type=\"{s['kind']}\" url=\"{s['url']}\">\n{text}\n</source>")
    return "\n\n".join(blocks)


def excerpts(items: list[dict]) -> dict[int, dict]:
    """Read the main page of each candidate, as far as it can be read."""
    with ThreadPoolExecutor(8) as pool:
        pages = pool.map(lambda i: fetch_source(i["url"], full=False) if i["url"] else None, items)
        return {n: page for n, page in enumerate(pages) if page}


def plan(provider: Provider, items: list[dict], history: list[dict], **options) -> list[dict]:
    """Show the model each candidate with an excerpt and its links; get scores and article plans back."""
    pages, size = excerpts(items), settings()["research"]["shortlist_excerpt_chars"]

    def describe(item: dict, n: int) -> str:
        if n not in pages:
            return "page: could not be read"
        text = re.sub(r"</?\s*(source|candidate|article)\b", "[tag removed]", pages[n]["text"][:size], flags=re.I)
        return f"page excerpt: {text}\nlinks on the page: {' '.join(pages[n]['links']) or 'none'}"

    return rank(provider, items, history, describe=describe, **options)


def discover(provider: Provider, history: list[dict], day: datetime | None = None) -> dict:
    """Collect, shortlist and rank topics, widening the window when nothing is good enough."""
    cfg = settings()["research"]
    report: dict = {"windows": [], "ranked": []}
    for days in (cfg["window_days"], cfg["expanded_window_days"]):
        found, failed = registry.collect(days)
        fresh, duplicates = [], []
        for item in found:
            reason = find_duplicate({**item, "topic_id": topic_id(item["url"])}, history)
            (duplicates if reason else fresh).append({**item, "duplicate": reason} if reason else item)
        fresh = sorted(fresh, key=prescore, reverse=True)[:cfg["shortlist"]]
        report["windows"].append({
            "days": days, "found": len(found), "duplicates": [(d["title"], d["duplicate"]) for d in duplicates],
            "failed_sources": failed})
        report["ranked"] = plan(provider, fresh, history, expanded=days != cfg["window_days"], day=day)
        if len(found) < cfg["min_candidates"]:
            log.warning("only %d candidates in %d days", len(found), days)
        if select(report["ranked"]):
            break
    return report


def select(ranked: list[dict], minimum: int | None = None) -> list[dict]:
    """Topics good enough to write about, best first, merged with their plan."""
    minimum = settings()["quality"]["min_topic_score"] if minimum is None else minimum
    return [as_topic(r) for r in ranked if r["score"] >= minimum and r["choice"] and r["choice"]["evidence_quality"] != "weak"]


def as_topic(item: dict) -> dict:
    choice = item["choice"]
    return {**{k: v for k, v in item.items() if k != "choice"}, "angle": choice["angle"], "deep_dive": choice["deep_dive"],
            "proposed_title": choice["title"], "significance": choice["significance"], "audience": choice["audience"],
            "outline": choice["outline"], "supporting_sources": choice["supporting_sources"],
            "evidence_needed": choice["evidence_needed"], "selection_reason": choice["reason"]}


def arxiv_search(query: str) -> list[str]:
    """Find papers through arXiv's free public API."""
    words = re.findall(r"[A-Za-z0-9-]+", query)[:8]
    if not words:
        return []
    url = "https://export.arxiv.org/api/query?" + urlencode(
        {"search_query": " AND ".join(f"all:{w}" for w in words), "sortBy": "relevance", "max_results": 2})
    try:
        found = registry.parse_feed({"name": "arXiv", "type": "arxiv"}, fetch(url, cache=True).content, url)
    except FetchError as exc:
        log.info("arXiv search failed: %s", exc)
        return []
    time.sleep(3)  # arXiv asks for a pause between requests
    return [f"https://arxiv.org/abs/{arxiv_id(i['url'])}" for i in found if arxiv_id(i["url"])]


def gather(topic: dict) -> list[dict]:
    """Build the evidence pack: the main source plus the public pages the plan asked for.

    The model only names pages. Code fetches them, and whatever cannot be read is dropped.
    """
    cfg = settings()["research"]
    needed = topic.get("evidence_needed", [])[:6]
    urls = [topic.get("url"), topic.get("code"), *topic.get("supporting_sources", [])[:8], *[n["url"] for n in needed]]
    for query in [n["arxiv_query"] for n in needed if n["arxiv_query"]][:3]:
        urls += arxiv_search(query)
    urls = [u.strip() for u in urls if u and re.match(r"https?://", u.strip())]
    unique = list({normalize_url(u): u for u in reversed(urls)}.values())[::-1]
    with ThreadPoolExecutor(5) as pool:
        pages = [p for p in pool.map(fetch_source, unique[:16]) if p]
    pages = list({normalize_url(p["url"]): p for p in reversed(pages)}.values())[::-1]
    # Keep the main source first, then prefer stronger tiers; the sort is stable.
    order = {"primary": 0, "credible": 1, "other": 2}
    pages = pages[:1] + sorted(pages[1:], key=lambda p: order[p["tier"]])
    log.info("evidence: %d of %d pages could be read", len(pages), len(unique))
    return [{"id": f"S{n}", **p} for n, p in enumerate(pages[:cfg["max_sources"]], 1)]


def enough_evidence(pack: list[dict]) -> bool:
    good = [s for s in pack if s["tier"] != "other"]
    return len(good) >= settings()["research"]["min_sources"] and any(s["tier"] == "primary" for s in pack)
