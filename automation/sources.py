"""Collect candidate developments from the configured sources."""
from __future__ import annotations

import calendar
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote, urlencode, urljoin

import feedparser
from bs4 import BeautifulSoup

from .common import arxiv_id, log, normalize_url, now_utc, settings, source_config
from .net import FetchError, fetch

# Accepts v1.2.3, 1.2, b1234, ray-2.50.0, py-1.35.0. Rejects nightlies, candidates and sub-package tags.
RELEASE_TAG = re.compile(r"^(?:(?:release|ray|py)-)?v?\d+(?:\.\d+){1,3}$|^b\d+$")
# arXiv publishes hundreds of papers a day, so keep those near the blog's subject areas.
ARXIV_TERMS = re.compile(
    r"agent|retriev|rag\b|inference|quantiz|serving|gpu|latency|efficien|benchmark|evaluat|medical|clinical|"
    r"health|biomed|genom|vision|forecast|tabular|time series|fine-tun|distill|reinforcement|attention|mixture", re.I)


def clean(text: str, limit: int = 700) -> str:
    text = BeautifulSoup(text or "", "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text)[:limit]


def parse_date(text: str) -> datetime | None:
    """Find an ISO or English month-name date."""
    if match := re.search(r"(20\d\d)-(\d\d)-(\d\d)", text or ""):
        try:
            return datetime(*map(int, match.groups()), tzinfo=timezone.utc)
        except ValueError:
            return None
    if match := re.search(r"\b([A-Z][a-z]{2})[a-z]*\.? (\d{1,2}),? (20\d\d)\b", text or ""):
        try:
            return datetime.strptime(" ".join(match.groups()), "%b %d %Y").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def candidate(source: dict, title: str, url: str, published: datetime | None, summary: str = "", **extra) -> dict:
    return {"title": clean(title, 200), "url": url, "published": published.isoformat() if published else None,
            "summary": clean(summary), "source": source["name"], "discovery": bool(source.get("discovery")), **extra}


def parse_feed(source: dict, content: bytes, url: str) -> list[dict]:
    items = []
    for entry in feedparser.parse(content).entries:
        stamp = entry.get("published_parsed") or entry.get("updated_parsed")
        when = datetime.fromtimestamp(calendar.timegm(stamp), timezone.utc) if stamp else None
        body = entry.get("summary") or (entry.get("content") or [{}])[0].get("value", "")
        title = entry.get("title", "")
        if re.fullmatch(r"[A-Z][a-z]+ \d{1,2}, 20\d\d", title):  # release notes are titled by date
            title = f"{source['name']}: {clean(body, 110)}"
        if title and entry.get("link"):
            items.append(candidate(source, title, urljoin(url, entry.link), when, body))
    return items


def fetch_feed(source: dict, since: datetime) -> list[dict]:
    return parse_feed(source, fetch(source["url"]).content, source["url"])


def fetch_github(source: dict, since: datetime) -> list[dict]:
    url = f"https://github.com/{source['repo']}/releases.atom"
    items = [i for i in parse_feed(source, fetch(url).content, url)
             if RELEASE_TAG.match(unquote(i["url"].rsplit("/tag/", 1)[-1]))]
    project = source["repo"].split("/")[1]
    for item in items:
        if project.lower() not in item["title"].lower():
            item["title"] = f"{project} {item['title']}"
    return items[:source.get("max_items", 2)]


def page_date(html: str) -> datetime | None:
    soup = BeautifulSoup(html, "html.parser")
    for attrs in ({"property": "article:published_time"}, {"name": "date"}, {"itemprop": "datePublished"}):
        tag = soup.find("meta", attrs=attrs)
        if tag and (when := parse_date(tag.get("content", ""))):
            return when
    if match := re.search(r'"datePublished"\s*:\s*"([^"]+)"', html):
        if when := parse_date(match.group(1)):
            return when
    for tag in soup(["script", "style", "nav", "footer"]):
        tag.decompose()
    return parse_date(soup.get_text(" ", strip=True)[:3000])


def fetch_html(source: dict, since: datetime) -> list[dict]:
    soup = BeautifulSoup(fetch(source["url"]).text, "html.parser")
    urls = list(dict.fromkeys(urljoin(source["url"], a["href"]) for a in
                              soup.find_all("a", href=re.compile(source["link_pattern"]))))
    items = []
    for url in urls[:12]:
        try:
            html = fetch(url, cache=True).text
        except FetchError as exc:
            log.info("skipped %s: %s", url, exc)
            continue
        when = page_date(html)
        if not when:
            continue
        page = BeautifulSoup(html, "html.parser")
        title = page.find("meta", property="og:title")
        about = page.find("meta", attrs={"name": "description"}) or page.find("meta", property="og:description")
        name = title.get("content") if title else (page.title.get_text() if page.title else "")
        if name:
            items.append(candidate(source, name, url, when, about.get("content", "") if about else ""))
    return items


def fetch_changelog(source: dict, since: datetime) -> list[dict]:
    soup = BeautifulSoup(fetch(source["url"]).text, "html.parser")
    items = []
    for heading in soup.find_all("h2"):
        when = parse_date(heading.get_text(" ", strip=True))
        if not when:
            continue
        parts = []
        for sibling in heading.find_next_siblings():
            if sibling.name == "h2":
                break
            parts.append(sibling.get_text(" ", strip=True))
        sub = heading.find_next_sibling("h3")
        title = re.sub(r"[^\w\s.,:/()&+-]", "", sub.get_text(" ", strip=True)) if sub else "Update"
        anchor = f"#{heading['id']}" if heading.get("id") else ""
        items.append(candidate(source, f"{source['name']}: {title}", source["url"] + anchor, when, " ".join(parts)))
    return items


def fetch_arxiv(source: dict, since: datetime) -> list[dict]:
    query = " OR ".join(f"cat:{c}" for c in source["categories"])
    url = "https://export.arxiv.org/api/query?" + urlencode(
        {"search_query": query, "sortBy": "submittedDate", "sortOrder": "descending", "max_results": 120})
    items = [i for i in parse_feed(source, fetch(url).content, url) if ARXIV_TERMS.search(i["title"])]
    for item in items:
        item["url"] = f"https://arxiv.org/abs/{arxiv_id(item['url'])}" if arxiv_id(item["url"]) else item["url"]
    return items


def fetch_hf_papers(source: dict, since: datetime) -> list[dict]:
    items = []
    for row in json.loads(fetch("https://huggingface.co/api/daily_papers?limit=50").content):
        paper = row.get("paper", {})
        if paper.get("id") and paper.get("title"):
            items.append(candidate(source, paper["title"], f"https://arxiv.org/abs/{paper['id']}",
                                   parse_date(row.get("publishedAt") or paper.get("publishedAt") or ""),
                                   paper.get("ai_summary") or paper.get("summary") or "",
                                   popularity=paper.get("upvotes") or 0, code=paper.get("githubRepo")))
    return sorted(items, key=lambda i: -i["popularity"])


def fetch_hackernews(source: dict, since: datetime) -> list[dict]:
    items = []
    for query in source["queries"]:
        url = "https://hn.algolia.com/api/v1/search?" + urlencode({
            "tags": "story", "query": query, "hitsPerPage": 20,
            "numericFilters": f"created_at_i>{int(since.timestamp())},points>{source['min_points']}"})
        for hit in json.loads(fetch(url).content).get("hits", []):
            if hit.get("url") and hit.get("title"):
                items.append(candidate(source, hit["title"], hit["url"], parse_date(hit.get("created_at", "")),
                                       f"{hit.get('points')} points, {hit.get('num_comments')} comments on Hacker News",
                                       popularity=hit.get("points") or 0))
    return sorted(items, key=lambda i: -i["popularity"])


def fetch_github_trending(source: dict, since: datetime) -> list[dict]:
    items = []
    for topic in source["topics"]:
        query = quote(f"topic:{topic} created:>{since:%Y-%m-%d}", safe=":")
        url = f"https://api.github.com/search/repositories?q={query}&sort=stars&order=desc&per_page=10"
        for repo in json.loads(fetch(url).content).get("items", []):
            items.append(candidate(source, f"{repo['full_name']}: {repo.get('description') or ''}", repo["html_url"],
                                   parse_date(repo["created_at"]), f"{repo['stargazers_count']} stars",
                                   popularity=repo["stargazers_count"]))
    return sorted(items, key=lambda i: -i["popularity"])


FETCHERS = {"feed": fetch_feed, "github": fetch_github, "html": fetch_html, "changelog": fetch_changelog,
            "arxiv": fetch_arxiv, "hf_papers": fetch_hf_papers, "hackernews": fetch_hackernews,
            "github_trending": fetch_github_trending}


def within(item: dict, since: datetime, until: datetime) -> bool:
    return bool(item["published"]) and since <= datetime.fromisoformat(item["published"]) <= until


def merge(items: list[dict]) -> list[dict]:
    """Combine entries that point at the same URL."""
    merged: dict[str, dict] = {}
    for item in items:
        key = normalize_url(item["url"])
        if key not in merged:
            merged[key] = {**item, "found_in": [item["source"]]}
            continue
        kept = merged[key]
        if item["source"] not in kept["found_in"]:
            kept["found_in"].append(item["source"])
        kept["discovery"] = kept["discovery"] and item["discovery"]
        kept["popularity"] = max(kept.get("popularity", 0), item.get("popularity", 0))
        kept["summary"] = max(kept["summary"], item["summary"], key=len)
    return list(merged.values())


def collect(window_days: int, now: datetime | None = None) -> tuple[list[dict], list[str]]:
    """Return (candidates, failed source names) for the window, newest first."""
    until = (now or now_utc()) + timedelta(hours=14)  # some feeds stamp local dates
    since = (now or now_utc()) - timedelta(days=window_days)
    active = [s for s in source_config()["sources"] if s.get("enabled", True)]

    def run(source: dict):
        try:
            items = [i for i in FETCHERS[source["type"]](source, since) if within(i, since, until)]
        except Exception as exc:  # one bad source must not stop the run
            log.warning("source %s failed: %s", source["name"], str(exc)[:200])
            return source["name"], None
        limit = source.get("max_items", settings()["research"]["max_per_source"])
        return source["name"], items[:limit]

    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(run, active))
    found = merge([item for _, items in results if items for item in items])
    found.sort(key=lambda i: i["published"], reverse=True)
    log.info("collected %d candidates over %d days", len(found), window_days)
    return found, [name for name, items in results if items is None]
