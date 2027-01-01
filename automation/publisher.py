"""Validate a generated bundle again, write the article and commit it.

This runs in the only job that can write to the repository. That job holds no AI keys and
trusts nothing in the bundle: content is re-checked, and only approved paths are committed.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import build_site
from .budget import commit_usage
from .common import POSTS, ROOT, log, normalize_url, now_local, read_json, source_kind, source_tier, write_text
from .deduplication import add_to_history, already_ran, find_duplicate, load_history
from .validation import check_article

APPROVED = ("blog/", "assets/blog/covers/", "content/posts/", "data/", "index.html", "rss.xml", "sitemap.xml", "robots.txt")
BOT = ("github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com")


class PublishError(Exception):
    pass


def git(*args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if check and done.returncode:
        raise PublishError(f"git {args[0]} failed: {done.stderr.strip()[-500:]}")
    return done.stdout


def in_ci() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


def changed_paths() -> list[str]:
    listing = git("-c", "core.quotepath=off", "status", "--porcelain", "--untracked-files=all", "--no-renames")
    return [line[3:] for line in listing.splitlines()]


def unapproved(paths: list[str]) -> list[str]:
    return [p for p in paths if not any(p == a or (a.endswith("/") and p.startswith(a)) for a in APPROVED)]


def make_post(bundle: dict, slug: str) -> tuple[dict, str]:
    """Build front matter. Source labels are recomputed here rather than taken from the bundle."""
    article, now = bundle["article"], now_local()
    meta = {
        "title": article["title"], "cover_title": article["cover_title"][:80], "slug": slug,
        "date": now.date().isoformat(), "published_at": now.isoformat(timespec="seconds"),
        "description": article["description"], "category": article["category"], "tags": article["tags"],
        "keywords": article["keywords"],
        "sources": [{"id": s["id"], "title": s["title"], "url": s["url"], "kind": source_kind(s["url"])}
                    for s in bundle["sources"]],
        "diagram": article.get("diagram"),
        "review": {"overall": bundle["review"]["overall"], "accuracy": bundle["review"]["accuracy"]},
        "status": "published",
    }
    return meta, bundle["body"]


def choose_slug(title: str, published: list[str]) -> str:
    from .common import slugify
    slug = slugify(title)
    if not slug:
        raise PublishError("title does not produce a slug")
    if slug in published:
        raise PublishError(f"an article already exists at {slug}")
    return slug


def apply_bundle(bundle: dict, run_id: str) -> dict | None:
    """Write the article and rebuild the site. Returns the post, or None if it was already handled."""
    history = load_history()
    if reason := already_ran(history, run_id, bundle["trigger"] == "schedule"):
        log.info("nothing to publish: %s", reason)
        return None
    article = {**bundle["article"], "body_markdown": bundle["body"]}
    problems = check_article(article, bundle["sources"], deep_dive=bundle["topic"]["deep_dive"])
    if problems:
        raise PublishError("bundle failed validation: " + "; ".join(problems))
    identity = {**article, "url": bundle["topic"]["url"], "topic_id": bundle["topic"]["id"]}
    if reason := find_duplicate(identity, history):
        raise PublishError(f"duplicate article: {reason}")
    slug = choose_slug(article["title"], [p["slug"] for p in history])
    meta, body = make_post(bundle, slug)
    text = build_site.dump_post(meta, body)
    post = build_site.parse_post(text)
    write_text(POSTS / f"{meta['date']}-{slug}.md", text)
    add_to_history({
        "id": bundle["topic"]["id"], "title": meta["title"], "slug": slug, "date": meta["date"],
        "description": meta["description"], "category": meta["category"], "tags": meta["tags"],
        "keywords": meta["keywords"], "primary_url": bundle["topic"]["url"] or bundle["sources"][0]["url"],
        "source_urls": [normalize_url(s["url"]) for s in bundle["sources"]],
        "run_id": run_id, "trigger": bundle["trigger"]})
    build_site.build()
    return post


def run_tests() -> None:
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=ROOT, capture_output=True, text=True)
    if done.returncode:
        raise PublishError("tests failed after adding the article:\n" + done.stdout[-3000:])


def discard() -> None:
    """Undo this run's edits. Only called after the tree was confirmed clean at the start."""
    git("restore", "--staged", "--worktree", "--", *[a for a in APPROVED if git("ls-files", "--", a)])
    git("clean", "-fdq", "--", *APPROVED)


def sync(branch: str) -> None:
    git("fetch", "origin", branch)
    if in_ci():  # a disposable clone, so dropping an unpushed commit is safe
        git("reset", "--hard", f"origin/{branch}")
    else:
        git("merge", "--ff-only", f"origin/{branch}")


def commit_and_push(message: str, branch: str) -> bool:
    """Return False if someone else pushed first. Never forces."""
    paths = changed_paths()
    if not paths:
        return True
    if bad := unapproved(paths):
        raise PublishError(f"refusing to commit unexpected paths: {bad[:5]}")
    git("add", "--", *paths)
    identity = ["-c", f"user.name={BOT[0]}", "-c", f"user.email={BOT[1]}"] if in_ci() else []
    git(*identity, "commit", "-m", message)
    pushed = subprocess.run(["git", "push", "origin", f"HEAD:{branch}"], cwd=ROOT, capture_output=True, text=True)
    if pushed.returncode == 0:
        return True
    if "rejected" in pushed.stderr and "protected" not in pushed.stderr.lower():
        log.warning("push rejected because the branch moved; retrying on top of it")
        return False
    raise PublishError(f"push failed: {pushed.stderr.strip()[-500:]}")


def finalize(out: Path, run_id: str, *, publish: bool) -> dict | None:
    """Publish the bundle in `out` (if allowed) and record spending. Retries when the branch moves."""
    branch = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    if dirty := changed_paths():
        raise PublishError(f"commit or stash local changes first: {dirty[:5]}")
    status = read_json(out / "status.json", {})
    bundle = read_json(out / "bundle.json") if publish and status.get("status") == "ready" else None
    for attempt in range(3):
        sync(branch)
        post, failure = None, None
        if bundle:
            try:
                post = apply_bundle(bundle, run_id)
                if post:
                    run_tests()
            except Exception as exc:  # keep the live site, still record what was spent
                discard()
                post, failure = None, exc
        commit_usage(out / "usage.json", run_id)
        title = post["title"] if post else None
        done = commit_and_push(f"blog: publish {title}" if title else "blog: record automation usage", branch)
        if done and failure:
            raise failure if isinstance(failure, PublishError) else PublishError(str(failure)) from failure
        if done:
            return post
        if not in_ci():
            raise PublishError("the remote branch moved; pull and push the local commit yourself")
    raise PublishError("could not push after three attempts")


def describe_sources(sources: list[dict]) -> list[dict]:
    """Bundle form of the evidence, without page text."""
    return [{"id": s["id"], "title": s["title"], "url": s["url"], "kind": s["kind"], "tier": source_tier(s["url"])}
            for s in sources]
