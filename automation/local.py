"""Scheduled and manual publication from this computer: timing, one article a day, recovery and status."""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from . import claude_cli, publisher, state
from .common import LOCAL_CONFIG, ROOT, STATE, ProviderError, log, now_local, read_json, settings, write_json, write_text
from .deduplication import already_published, load_history

PENDING = STATE / "pending.json"  # an approved article that could not be pushed yet


class Busy(Exception):
    pass


class CodeUpdated(Exception):
    pass


@contextmanager
def lock():
    """Allow one run at a time. The system releases the lock if the process dies."""
    STATE.mkdir(parents=True, exist_ok=True)
    handle = open(STATE / "run.lock", "a+b")
    try:
        try:
            if sys.platform == "win32":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Busy from None
        yield
    finally:
        handle.close()


def in_window(now: datetime | None = None) -> bool:
    cfg, now = settings()["publishing"], now or now_local()
    start, end = cfg["window"]
    return now.weekday() in cfg["days"] and start <= f"{now:%H:%M}" < end


def require_window() -> None:
    if not in_window():
        raise publisher.PublishError("outside the publication window; the article was not published")


def requirements_hash() -> str:
    return hashlib.sha256((ROOT / "automation" / "requirements.txt").read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def check_requirements() -> None:
    """New code may need new packages. Installing them is left to setup.ps1."""
    installed = read_json(LOCAL_CONFIG, {}).get("requirements_sha256")
    if installed and installed != requirements_hash():
        raise publisher.PublishError("the Python packages are out of date; run scripts\\setup.ps1 again")


def finish(run_id: str, scheduled: bool, outcome: str, reason: str = "", done_for_today: bool = False) -> int:
    """Record the attempt. Returns the exit code."""
    now = now_local()
    entry = {"run_id": run_id, "time": now.isoformat(timespec="seconds"), "date": now.date().isoformat(),
             "trigger": "schedule" if scheduled else "manual", "outcome": outcome, "reason": reason, "done_for_today": done_for_today}
    changes: dict = {"last_run": entry}
    if outcome in ("failed", "rejected", "skipped", "unverified"):
        changes["last_failure"] = entry
    state.update(**changes)
    (log.error if outcome == "failed" else log.info)("run %s: %s %s", run_id, outcome, reason)
    return 1 if outcome in ("failed", "unverified") else 0


def keep_report(out: Path, run_id: str, reason: str) -> None:
    folder = STATE / "failures"
    folder.mkdir(parents=True, exist_ok=True)
    if (out / "summary.md").exists():
        shutil.copy2(out / "summary.md", folder / f"{run_id}.md")
    else:
        write_text(folder / f"{run_id}.md", f"# No article\n\n{reason}\n")


def prune(days: int = 90) -> None:
    """Delete this program's own old logs, reports and cached pages."""
    limit = time.time() - timedelta(days=days).total_seconds()
    for folder, age in (("logs", limit), ("failures", limit), ("cache/http", time.time() - 14 * 86400)):
        for file in (STATE / folder).glob("*"):
            if file.is_file() and file.stat().st_mtime < age:
                file.unlink(missing_ok=True)


def verify_article(article: dict, minutes: float) -> bool:
    """Check the public page, and remember the article until it has been seen online."""
    live = publisher.wait_until_live(article["title"], article["url"], minutes)
    if live:
        now = now_local().isoformat(timespec="seconds")
        state.update(unverified=None, last_success=now, last_article={**article, "verified": now})
    else:
        state.update(unverified=article, last_article=article)
    return live


def publish_run(create: Callable[[], dict], out: Path, run_id: str, *, scheduled: bool) -> int:
    """One attempt to publish today's article. Never publishes more than one a day."""
    known, today = state.load(), now_local().date().isoformat()
    last = known.get("last_run") or {}
    if scheduled and not in_window():
        return finish(run_id, scheduled, "skipped", "outside the publication window")
    if waiting := known.get("unverified"):
        log.info("checking an article that was pushed earlier: %s", waiting["url"])
        if verify_article(waiting, 0) and waiting["date"] == today:
            return finish(run_id, scheduled, "published", f"{waiting['url']} is now live", True)
    if scheduled and last.get("date") == today and last.get("done_for_today"):
        log.info("nothing to do: today's run already finished with '%s'", last["outcome"])
        return 0
    prune()
    bundle = None
    try:
        check_requirements()
        if publisher.prepare() and not os.environ.get("BLOG_RESTARTED"):
            raise CodeUpdated
        check_requirements()
        if reason := already_published(load_history()):
            PENDING.unlink(missing_ok=True)
            post = next(p for p in load_history() if p["date"] == today)
            article = {"title": post["title"], "url": publisher.article_url(post["slug"]), "date": today, "commit": None}
            if (known.get("last_article") or {}).get("url") != article["url"]:  # the push worked but the run was cut off
                live = verify_article(article, settings()["publishing"]["verify_minutes"])
                return finish(run_id, scheduled, "published" if live else "unverified", article["url"], True)
            return finish(run_id, scheduled, "skipped", reason, True)

        pending = read_json(PENDING, {})
        if pending.get("date") == today:
            log.info("publishing the article that was approved earlier today")
            bundle = pending["bundle"]
        else:
            PENDING.unlink(missing_ok=True)
            result = create()
            if result["status"] != "ready":
                # Another attempt tonight would read the same news and use the plan's limits again.
                final = not str(result.get("reason")).startswith("budget:")
                keep_report(out, run_id, result.get("reason") or "")
                return finish(run_id, scheduled, result["status"], result.get("reason") or "", final)
            bundle = read_json(out / "bundle.json")
            write_json(PENDING, {"date": today, "bundle": bundle})
        post, commit = publisher.publish(bundle, run_id, require_window if scheduled else lambda: None)
    except (ProviderError, publisher.PublishError) as exc:
        # Only a problem with the finished article itself is final; the next start may get past anything else.
        retry = bundle is None or getattr(exc, "retry", False)
        if not retry:
            PENDING.unlink(missing_ok=True)
        keep_report(out, run_id, str(exc))
        return finish(run_id, scheduled, "failed", str(exc), not retry)
    except CodeUpdated:
        raise
    except Exception as exc:  # nobody is watching, so record bugs too
        log.exception("unexpected error")
        keep_report(out, run_id, f"{type(exc).__name__}: {exc}")
        return finish(run_id, scheduled, "failed", f"{type(exc).__name__}: {exc}")
    PENDING.unlink(missing_ok=True)
    article = {"title": post["title"], "url": publisher.article_url(post["slug"]), "date": post["date"], "commit": commit}
    log.info("pushed %s; waiting for the website", commit[:10])
    state.update(unverified=article, last_article=article)
    if verify_article(article, settings()["publishing"]["verify_minutes"]):
        return finish(run_id, scheduled, "published", article["url"], True)
    return finish(run_id, scheduled, "unverified", f"pushed, but {article['url']} is not online yet. It will be checked "
                  "again by the next run and no second article will be written. See the repository's Actions page.", True)


def print_status() -> int:
    """Live checks plus the local record, as plain text."""
    known = state.load()
    last, failure, article = (known.get(k) or {} for k in ("last_run", "last_failure", "last_article"))
    try:
        exe = claude_cli.find()
        claude = f"ready, {claude_cli.version(exe)}, signed in with a {claude_cli.check_auth(exe)} plan"
    except ProviderError as exc:
        claude = f"NOT READY: {exc}"
    try:
        publisher.check_repository()
        pushed = publisher.run_git("push", "--dry-run", "origin", f"HEAD:refs/heads/{settings()['publishing']['branch']}")
        git = "ready, can push" if pushed.returncode == 0 or "non-fast-forward" in pushed.stderr or "fetch first" in pushed.stderr \
            else f"NOT READY: {pushed.stderr.strip()[-200:]}"
    except publisher.PublishError as exc:
        git = f"NOT READY: {exc}"
    usage = read_json(STATE / "usage.json", {"months": {}})["months"].get(f"{now_local():%Y-%m}", {"runs": {}})["runs"].values()
    rows = {
        "Last attempted run": f"{last['time']}  {last['outcome']}  {last['reason']}" if last else "never",
        "Last successful publication": known.get("last_success") or "never",
        "Last article": article.get("url") or "none",
        "Waiting to be seen online": (known.get("unverified") or {}).get("url") or "no",
        "Last failure reason": f"{failure['time']}  {failure['reason']}" if failure else "none",
        "Claude Code": claude,
        "Git": git,
        "AI usage this month": f"{sum(r['calls'] for r in usage)} calls in {len(usage)} runs",
        "Files": str(STATE),
    }
    print("\n".join(f"{name + ':':<30}{value}" for name, value in rows.items()))
    return 0


def record_setup() -> None:
    """Called by setup.ps1 after installing packages."""
    exe = claude_cli.find()
    write_json(LOCAL_CONFIG, {**read_json(LOCAL_CONFIG, {}), "claude_path": exe, "python": sys.executable, "repository": str(ROOT),
                              "requirements_sha256": requirements_hash()})
