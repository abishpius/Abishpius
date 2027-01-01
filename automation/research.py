"""Topic discovery and source gathering."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from bs4 import BeautifulSoup

from . import sources as registry
from .budget import BudgetExceeded
from .common import (arxiv_id, host_matches, log, normalize_url, prompt, settings, source_config, source_kind,
                     source_tier)
from .deduplication import find_duplicate, topic_id
from .net import FetchError, fetch
from .providers import Provider, ProviderError
from .ranking import rank

SELECTION_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["choices"],
    "properties": {"choices": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["id", "suitable", "angle", "deep_dive", "evidence_quality", "reason"],
        "properties": {"id": {"type": "integer"}, "suitable": {"type": "boolean"}, "angle": {"type": "string"},
                       "deep_dive": {"type": "boolean"},
                       "evidence_quality": {"type": "string", "enum": ["strong", "adequate", "weak"]},
                       "reason": {"type": "string"}}}}},
}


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


def dated_section(text: str, url: str) -> str:
    """For release-note pages that list many dates, start at the entry the URL points to."""
    fragment = url.partition("#")[2]
    when = registry.parse_date(re.sub(r"[_]", " ", fragment)) if re.search(r"20\d\d", fragment) else None
    if when:
        for form in (f"{when:%B} {when.day}, {when.year}", f"{when:%Y-%m-%d}"):
            if (at := text.find(form)) >= 0:
                return text[at:at + 6000]
    return text


def fetch_source(url: str) -> dict | None:
    """Fetch one page as evidence. Only pages that load can be cited."""
    if host_matches(url, source_config()["blocked_domains"]):
        return None
    paper, limit = arxiv_id(url), settings()["research"]["max_chars_per_source"]
    try:
        page = fetch(url, cache=True)
        if not re.search(r"html|text|xml", page.content_type, re.I):
            return None
        title, text = page_text(page.text)
        if paper:  # the abstract page is the citation; add the full text when arXiv has an HTML version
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
    return {"url": final, "title": title or final, "tier": source_tier(final), "kind": source_kind(final), "text": text}


def source_block(sources: list[dict]) -> str:
    """Render evidence for a prompt, with delimiters that page text cannot forge."""
    blocks = []
    for s in sources:
        text = re.sub(r"</?\s*(source|candidate|article)\b", "[tag removed]", s["text"], flags=re.I)
        title = s["title"].replace('"', "'").replace("<", "").replace(">", "")
        blocks.append(f"<source id=\"{s['id']}\" title=\"{title}\" type=\"{s['kind']}\" url=\"{s['url']}\">\n{text}\n</source>")
    return "\n\n".join(blocks)


def discover(provider: Provider, history: list[dict], day: datetime | None = None) -> dict:
    """Collect and rank topics, widening the window when nothing is good enough."""
    cfg, minimum = settings()["research"], settings()["quality"]["min_topic_score"]
    report: dict = {"windows": []}
    ranked: list[dict] = []
    for days in (cfg["window_days"], cfg["expanded_window_days"]):
        found, failed = registry.collect(days)
        fresh, duplicates = [], []
        for item in found:
            reason = find_duplicate({**item, "topic_id": topic_id(item["url"])}, history)
            (duplicates if reason else fresh).append({**item, "duplicate": reason} if reason else item)
        expanded = days != cfg["window_days"]
        ranked = rank(provider, fresh[:cfg["max_candidates_ranked"]], history, expanded=expanded, day=day)
        report["windows"].append({
            "days": days, "found": len(found), "duplicates": [(d["title"], d["duplicate"]) for d in duplicates],
            "failed_sources": failed})
        report["ranked"] = ranked
        if len(found) < cfg["min_candidates"]:
            log.warning("only %d candidates in %d days", len(found), days)
        if any(r["score"] >= minimum for r in ranked):
            break
    return report


def shortlist(ranked: list[dict]) -> list[dict]:
    good = [r for r in ranked if r["score"] >= settings()["quality"]["min_topic_score"]]
    return good[:settings()["research"]["finalists"]]


def select(provider: Provider, finalists: list[dict]) -> list[dict]:
    """Read each finalist's main source, then order the suitable ones."""
    with ThreadPoolExecutor(3) as pool:
        for item, source in zip(finalists, pool.map(lambda i: fetch_source(i["url"]), finalists)):
            item["main_source"] = source
    readable = [i for i in finalists if i["main_source"]]
    if not readable:
        return []
    listing = "\n\n".join(
        f"Candidate {n}: {i['title']}\nQuality score: {i['score']}\nProposed angle: {i['angle']}\n"
        + source_block([{**i["main_source"], "id": f"C{n}", "text": i["main_source"]["text"][:9000]}])
        for n, i in enumerate(readable))
    reply = provider.complete("research", prompt("researcher"), "", (
        "Choose which development deserves an article. Return every candidate, best first. Mark one suitable only if "
        "its source has enough technical substance for an original article, beyond restating the announcement. Refine "
        "the angle into the specific question the article should answer, and set deep_dive when it justifies more than "
        f"1,500 words.\n\n{listing}"), SELECTION_SCHEMA)
    chosen, seen = [], set()
    for choice in reply["choices"]:
        if choice["suitable"] and choice["evidence_quality"] != "weak" and choice["id"] not in seen \
                and 0 <= choice["id"] < len(readable):
            seen.add(choice["id"])
            chosen.append({**readable[choice["id"]], "angle": choice["angle"], "deep_dive": choice["deep_dive"],
                           "selection_reason": choice["reason"]})
    return chosen


def gather(provider: Provider, topic: dict) -> list[dict]:
    """Build the evidence pack: the main source plus pages found by web search and by following its links."""
    cfg = settings()["research"]
    urls: list[str] = [topic["url"]] if topic.get("url") else []
    if topic.get("code"):
        urls.append(topic["code"])
    if cfg["web_searches_per_run"]:
        main = source_block([{**topic["main_source"], "id": "C0", "text": topic["main_source"]["text"][:6000]}]) \
            if topic.get("main_source") else ""
        try:
            answer = provider.complete("research", prompt("researcher"), "", (
                f"Topic: {topic['title']}\nMain source: {topic.get('url') or 'none yet'}\n"
                f"Article question: {topic.get('angle') or 'explain it for practitioners'}\n\n{main}\n\n"
                "Search the web for the best evidence: official documentation, the repository or paper, earlier approaches "
                "it should be compared with, and independent evaluation or criticism. Finish with up to 8 lines, best "
                "first, each exactly in the form\nURL: https://...\nusing only URLs that appeared in your search results."),
                searches=cfg["web_searches_per_run"])
            urls += re.findall(r"URL:\s*<?(https?://[^\s>)\]]+)", answer)
        except (ProviderError, BudgetExceeded) as exc:
            log.warning("web search skipped: %s", exc)
    unique = list({normalize_url(u): u for u in reversed(urls)}.values())[::-1]
    with ThreadPoolExecutor(5) as pool:
        pages = [p for p in pool.map(fetch_source, unique[:cfg["max_sources"] + 4]) if p]
    pages = list({normalize_url(p["url"]): p for p in reversed(pages)}.values())[::-1]
    # Keep the main source first, then prefer stronger tiers; the sort is stable.
    order = {"primary": 0, "credible": 1, "other": 2}
    pages = pages[:1] + sorted(pages[1:], key=lambda p: order[p["tier"]])
    return [{"id": f"S{n}", **p} for n, p in enumerate(pages[:cfg["max_sources"]], 1)]


def enough_evidence(pack: list[dict]) -> bool:
    good = [s for s in pack if s["tier"] != "other"]
    return len(good) >= settings()["research"]["min_sources"] and any(s["tier"] == "primary" for s in pack)
