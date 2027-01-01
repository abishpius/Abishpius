"""Validate a generated bundle again, write the article, commit it and push it.

Runs after the AI calls have finished and trusts nothing in the bundle: content is re-checked,
the test suite must pass, and only approved paths are committed. Uses the existing Git sign-in.
"""
from __future__ import annotations

import html
import os
import subprocess
import sys
import time

from . import build_site, state
from .common import (POSTS, ROOT, log, normalize_url, now_local, run_quiet, settings, slugify, source_kind, source_tier,
                     write_text)
from .deduplication import add_to_history, already_published, find_duplicate, load_history
from .net import FetchError, fetch
from .validation import check_article

APPROVED = ("blog/", "assets/blog/covers/", "content/posts/", "data/", "index.html", "rss.xml", "sitemap.xml", "robots.txt")


class PublishError(Exception):
    """`retry` is True when the same article may be tried again later, such as after a network failure."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


def run_git(*args: str) -> subprocess.CompletedProcess:
    # Never wait for a password prompt or open a sign-in window.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    try:
        return run_quiet(["git", *args], cwd=ROOT, env=env, text=True, encoding="utf-8", errors="replace", timeout=180)
    except subprocess.TimeoutExpired:
        raise PublishError(f"git {args[0]} timed out", retry=True) from None


def git(*args: str, retry: bool = False) -> str:
    done = run_git(*args)
    if done.returncode:
        raise PublishError(f"git {args[0]} failed: {done.stderr.strip()[-500:]}", retry)
    return done.stdout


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
    slug = slugify(title)
    if not slug:
        raise PublishError("title does not produce a slug")
    if slug in published:
        raise PublishError(f"an article already exists at {slug}")
    return slug


def apply_bundle(bundle: dict, run_id: str) -> dict:
    """Write the article and rebuild the site. Returns the post."""
    history = load_history()
    if reason := already_published(history):
        raise PublishError(reason)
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
    python = sys.executable.replace("pythonw.exe", "python.exe")
    done = run_quiet([python, "-m", "pytest", "-q", "tests"], cwd=ROOT, text=True, encoding="utf-8", errors="replace",
                     env={**os.environ, "BLOG_NESTED_TEST": "1"}, timeout=900)
    if done.returncode:
        raise PublishError("tests failed after adding the article:\n" + done.stdout[-3000:])


def discard() -> None:
    """Undo an unfinished article. Only called when the tree was clean before the article was written."""
    git("restore", "--staged", "--worktree", "--", *[a for a in APPROVED if git("ls-files", "--", a)])
    git("clean", "-fdq", "--", *APPROVED)


def check_repository() -> None:
    cfg = settings()["publishing"]
    remote = git("remote", "get-url", "origin").strip()
    if remote.removesuffix(".git").rstrip("/") != cfg["remote"]:
        raise PublishError(f"origin is not {cfg['remote']}")
    if (branch := git("rev-parse", "--abbrev-ref", "HEAD").strip()) != cfg["branch"]:
        raise PublishError(f"the checkout is on {branch}, not {cfg['branch']}")


def prepare() -> bool:
    """Clean up after an interrupted run and fast-forward to the remote. Returns True if code changed.

    Only leftovers recorded by this program are removed. Anything else stops the run.
    """
    check_repository()
    target = f"origin/{settings()['publishing']['branch']}"
    marker = state.load().get("publishing") or {}
    ours = marker.get("repo") == str(ROOT)
    if dirty := changed_paths():
        if not ours or unapproved(dirty):
            raise PublishError(f"the working tree has unexpected changes: {dirty[:5]}")
        log.warning("removing an unfinished article left by an interrupted run")
        discard()
    git("fetch", "origin", settings()["publishing"]["branch"], retry=True)
    if int(git("rev-list", "--count", f"{target}..HEAD")):
        if not ours or git("rev-parse", "HEAD").strip() != marker.get("commit"):
            raise PublishError("the checkout has local commits that were not pushed")
        log.warning("dropping a local commit that never reached GitHub; the article will be committed again")
        git("reset", "--hard", target)
    if ours:
        state.update(publishing=None)
    before = git("rev-parse", "HEAD").strip()
    git("merge", "--ff-only", target)
    return bool(git("diff", "--name-only", before, "HEAD", "--", "automation", "templates").strip())


def on_remote(commit: str) -> bool:
    """Ask GitHub whether the branch contains the commit."""
    branch = settings()["publishing"]["branch"]
    git("fetch", "origin", branch, retry=True)
    return run_git("merge-base", "--is-ancestor", commit, f"origin/{branch}").returncode == 0


def push(commit: str) -> None:
    """Push without force. Afterwards the commit is confirmed on GitHub, or removed locally, or left for `prepare`."""
    branch = settings()["publishing"]["branch"]
    done = run_git("push", "origin", f"HEAD:refs/heads/{branch}")
    if on_remote(commit):  # also covers a push that worked but reported an error
        return
    git("reset", "--hard", f"origin/{branch}")
    state.update(publishing=None)
    raise PublishError(f"push failed: {done.stderr.strip()[-500:]}", retry=True)


def publish(bundle: dict, run_id: str, allowed=lambda: None) -> tuple[dict, str]:
    """Commit and push one article. Returns (post, commit). `allowed` may raise just before the push."""
    if dirty := changed_paths():
        raise PublishError(f"the working tree has unexpected changes: {dirty[:5]}")
    state.update(publishing={"repo": str(ROOT), "run_id": run_id, "commit": None})
    try:
        post = apply_bundle(bundle, run_id)
        run_tests()
        paths = changed_paths()
        if bad := unapproved(paths):
            raise PublishError(f"refusing to commit unexpected paths: {bad[:5]}")
        allowed()
        git("add", "--", *paths)
        git("commit", "-m", f"blog: publish {post['title']}")
    except Exception as exc:
        discard()
        state.update(publishing=None)
        raise exc if isinstance(exc, PublishError) else PublishError(f"could not prepare the article: {exc}") from exc
    commit = git("rev-parse", "HEAD").strip()
    state.update(publishing={"repo": str(ROOT), "run_id": run_id, "commit": commit})
    push(commit)
    state.update(publishing=None)
    return post, commit


def article_url(slug: str) -> str:
    return f"{settings()['site']['url']}/blog/{slug}/"


def is_live(title: str, url: str) -> bool:
    try:
        return title in html.unescape(fetch(f"{url}?check={int(time.time())}").text)
    except FetchError:
        return False


def wait_until_live(title: str, url: str, minutes: float) -> bool:
    """Poll the public article page until the deployment shows it."""
    deadline = time.monotonic() + minutes * 60
    while not (live := is_live(title, url)) and time.monotonic() < deadline:
        time.sleep(15)
    return live


def describe_sources(sources: list[dict]) -> list[dict]:
    """Bundle form of the evidence, without page text."""
    return [{"id": s["id"], "title": s["title"], "url": s["url"], "kind": s["kind"], "tier": source_tier(s["url"])}
            for s in sources]
