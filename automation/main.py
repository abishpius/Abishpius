"""Command line entry point.

    python -m automation.main --research-only
    python -m automation.main --dry-run
    python -m automation.main --topic "Specific topic" --dry-run
    python -m automation.main --publish
    python -m automation.main --dry-run --mock        sample data, no AI calls
    python -m automation.main --revalidate
    python -m automation.main --status

Results go to the drafts folder in %LOCALAPPDATA%\\AbishPiusBlog (or BLOG_STATE_DIR).
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import build_site, local, publisher, sandbox_runner
from .budget import Budget, BudgetExceeded, PlanBudget, load_budget, record_usage
from .common import OUT, ROOT, ProviderError, log, now_local, run_quiet, settings, setup_logging, slugify, write_json, write_text
from .deduplication import find_duplicate, load_history, related_articles, topic_id
from .net import FetchError, fetch
from .providers import Provider, get_provider
from .research import discover, enough_evidence, gather, plan, select
from .reviewer import SCORES, approved, problems as review_problems, review
from .validation import check_article, check_claims, split_fences, unsupported_quantities
from .writer import write


def run_examples(body: str) -> tuple[str, list[str]]:
    """Execute blocks marked runnable and place their real output below them."""
    parts, problems = [], []
    can_run = sandbox_runner.available()
    for kind, info, text in split_fences(body):
        if kind == "text":
            parts.append(text)
            continue
        words = info.split()
        if "executed" in words or words[:1] == ["output"]:
            problems.append("Do not write execution results or mark code as executed; that is added automatically")
        if words[:2] in (["python", "runnable"], ["py", "runnable"]):
            info = "python"
            if can_run:
                ok, output = sandbox_runner.run_python(text)
                if ok and output.strip():
                    safe = output.rstrip().replace("```", "'''")
                    parts.append(f"```python executed\n{text}```\n\n```output\n{safe}\n```")
                    continue
                problems.append("Runnable example " + (f"failed: {output.strip()[-600:]}" if not ok else "printed nothing"))
        parts.append(f"```{info}\n{text}```")
    return "".join(parts), problems


def edit(provider: Provider, topic: dict, sources: list[dict], history: list[dict]) -> dict:
    """Write, check, review and revise. Returns a result with status ready or rejected."""
    allowed = settings()["quality"]["max_revisions"]
    draft, found, log_entries = None, [], []
    for attempt in range(allowed + 1):
        draft = write(provider, topic, sources, related_articles(topic, history), draft, found)
        draft["tags"] = list(dict.fromkeys(t.strip() for t in draft["tags"]))
        draft["title"], draft["description"] = draft["title"].strip(), draft["description"].strip()
        body, code_problems = run_examples(draft["body_markdown"])
        found = (check_article(draft, sources, deep_dive=topic["deep_dive"]) + check_claims(draft, sources) + code_problems)
        if reason := find_duplicate({**draft, "url": topic.get("url") or ""}, history):
            return {"status": "rejected", "reason": f"duplicate: {reason}", "attempts": log_entries}
        if found:  # no point paying for a review of a draft that already fails
            log_entries.append({"attempt": attempt + 1, "automatic_checks": found})
            log.info("draft %d failed %d automatic checks", attempt + 1, len(found))
            continue
        verdict = review(provider, draft, body, sources, unsupported_quantities(draft["body_markdown"], sources))
        log_entries.append({"attempt": attempt + 1, "review": verdict})
        log.info("draft %d reviewed: overall %s, recommendation %s", attempt + 1, verdict["overall"], verdict["recommendation"])
        if approved(verdict):
            return {"status": "ready", "article": draft, "body": body, "review": verdict, "attempts": log_entries}
        if verdict["recommendation"] == "reject":
            break
        found = review_problems(verdict) or ["Raise the overall quality: deeper analysis and clearer explanation"]
    return {"status": "rejected", "reason": "the draft did not pass checks and review", "attempts": log_entries, "draft": draft}


def generate(args, provider: Provider, history: list[dict]) -> dict:
    if args.topic:
        url = args.topic if re.match(r"https?://", args.topic) else ""
        if reason := find_duplicate({"title": args.topic, "url": url, "topic_id": topic_id(args.topic)}, history):
            return {"status": "skipped", "reason": f"duplicate: {reason}"}
        item = {"title": args.topic, "url": url, "published": None, "summary": "Topic requested by the editor.", "source": "manual"}
        report = {"ranked": plan(provider, [item], history)}
        topics = select(report["ranked"], minimum=0)
    else:
        report = discover(provider, history)
        topics = select(report["ranked"])
    if not topics:
        return {"status": "skipped", "reason": "no topic reached the minimum quality score with enough evidence", "research": report}
    if args.research_only:
        return {"status": "researched", "research": report, "topic": topics[0]}
    for topic in topics:
        sources = gather(topic)
        if enough_evidence(sources):
            break
        log.info("not enough credible sources for %s", topic["title"])
    else:
        return {"status": "skipped", "reason": "not enough credible sources", "research": report}
    return {**edit(provider, topic, sources, history), "research": report, "topic": topic, "sources": sources}


def plain(text) -> str:
    """Make web text safe inside the Markdown run summary."""
    return re.sub(r"([\\`*_\[\]<>|!#])", r"\\\1", " ".join(str(text).split()))[:220]


def summarize(result: dict, budget: Budget, mode: str) -> str:
    cfg = settings()
    lines = [f"# Blog pipeline: {result['status']}", "", f"Mode: {mode}. Provider: {cfg['provider']}."]
    if result.get("reason"):
        lines += ["", f"**Reason:** {plain(result['reason'])}"]
    if topic := result.get("topic"):
        lines += ["", f"**Topic:** {plain(topic['title'])}", "", f"**Angle:** {plain(topic.get('angle', ''))}"]
        if topic.get("selection_reason"):
            lines += ["", f"**Why it was chosen:** {plain(topic['selection_reason'])}"]
    if article := result.get("article"):
        lines += ["", f"**Article:** {plain(article['title'])}"]
    if result.get("sources"):
        lines += ["", "## Sources", ""] + [f"- {s['id']} ({s['tier']}): {plain(s['title'])} `{s['url']}`" for s in result["sources"]]
    for entry in result.get("attempts", []):
        lines += ["", f"## Draft {entry['attempt']}", ""]
        if verdict := entry.get("review"):
            lines += ["Scores: " + ", ".join(f"{s} {verdict[s]}" for s in SCORES)
                      + f". Overall {verdict['overall']}. Recommendation: {verdict['recommendation']}."]
            lines += ["", *[f"- {plain(p)}" for p in review_problems(verdict)]]
        else:
            lines += ["Failed automatic checks:", "", *[f"- {plain(p)}" for p in entry["automatic_checks"]]]
    research = result.get("research") or {}
    if research.get("ranked"):
        lines += ["", "## Candidate ranking", "", "| Score | With preference | Title | Category | Source | Rationale |", "|--:|--:|---|---|---|---|"]
        lines += [f"| {r['score']} | {r['order']} | {plain(r['title'])} | {plain(r['category'])} | {plain(r['source'])} | {plain(r['rationale'])} |"
                  for r in research["ranked"][:25]]
    for window in research.get("windows", []):
        lines += ["", f"{window['days']}-day window: {window['found']} candidates, {len(window['duplicates'])} already covered. "
                  f"Sources that failed: {', '.join(window['failed_sources']) or 'none'}."]
    lines += ["", "## AI usage", "", "| Step | Model | Input | Output | Cache read | USD |", "|---|---|--:|--:|--:|--:|"]
    lines += [f"| {c['role']} | {c['model']} | {c['input_tokens'] + c['cache_write_tokens']} | {c['output_tokens']} | "
              f"{c['cache_read_tokens']} | {c['cost_usd']:.4f} |" for c in budget.calls]
    if isinstance(budget, PlanBudget):
        lines += ["", f"{len(budget.calls)} of {cfg['plan_limits']['max_calls_per_run']} allowed calls. They count against the "
                  "Claude plan's usage limits and are not billed separately."]
    else:
        limits = cfg["budget"]
        lines += ["", f"This run: ${budget.spent:.2f} of ${limits['max_cost_per_run_usd']:.2f}. "
                  f"This month: ${budget.month_spent + budget.spent:.2f} of ${limits['max_cost_per_month_usd']:.2f}."]
    return "\n".join(lines) + "\n"


def slim(result: dict) -> dict:
    """Drop page text before writing results to disk."""
    return {**result, "sources": publisher.describe_sources(result.get("sources", []))}


def save(result: dict, budget: Budget, args, out: Path) -> None:
    if result["status"] == "ready":
        topic = result["topic"]
        bundle = {"article": result["article"], "body": result["body"], "review": result["review"],
                  "sources": publisher.describe_sources(result["sources"]), "trigger": args.trigger,
                  "topic": {"id": topic_id(topic.get("url") or topic["title"]), "title": topic["title"],
                            "url": topic.get("url") or "", "deep_dive": topic["deep_dive"]}}
        write_json(out / "bundle.json", bundle)
        meta, body = publisher.make_post(bundle, slugify(result["article"]["title"]))
        text = build_site.dump_post(meta, body)
        write_text(out / "draft.md", text)
        posts = [build_site.parse_post(text), *build_site.load_posts()]
        build_site.build(out / "preview", posts)
        log.info("preview written to %s", out / "preview" / "blog" / meta["slug"] / "index.html")
    write_json(out / "research.json", slim(result))
    mode = "research only" if args.research_only else "publish" if args.publish else "draft"
    summary = summarize(result, budget, mode)
    write_text(out / "summary.md", summary)
    # Written last: its presence means the other files are complete.
    write_json(out / "status.json", {"status": result["status"], "reason": result.get("reason")})


def revalidate() -> int:
    """Check that published articles still parse, match their pages and cite live URLs."""
    posts = build_site.load_posts()
    problems = [f"out of date: {name}" for name in build_site.outdated()]
    urls = sorted({s["url"] for p in posts for s in p["sources"]})

    def check(url):
        try:
            fetch(url)
        except FetchError as exc:
            return f"source not reachable: {exc}"

    with ThreadPoolExecutor(6) as pool:
        problems += [p for p in pool.map(check, urls) if p]
    report = f"# Article revalidation\n\n{len(posts)} articles, {len(urls)} source URLs, {len(problems)} problems.\n\n"
    report += "".join(f"- {plain(p)}\n" for p in problems)
    print(report)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(report)
    return 1 if problems else 0


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--research-only", action="store_true", help="rank topics and stop")
    mode.add_argument("--dry-run", action="store_true", help="write a reviewed draft and preview, publish nothing")
    mode.add_argument("--publish", action="store_true", help="generate, commit, push and verify an article")
    mode.add_argument("--revalidate", action="store_true", help="check published articles")
    mode.add_argument("--status", action="store_true", help="show the state of the automation")
    parser.add_argument("--topic", help="write about this subject or URL instead of searching for news")
    parser.add_argument("--mock", action="store_true", help="use sample data instead of the network and AI provider")
    parser.add_argument("--trigger", default="manual", choices=["manual", "schedule"])
    args = parser.parse_args(argv)
    args.topic = (args.topic or "").strip()[:300]
    if args.mock and not (args.dry_run or args.research_only):
        parser.error("--mock can only be used with --dry-run or --research-only")
    return args


def create(args, out: Path, run_id: str) -> dict:
    """Research and write one article, and save everything about the attempt in `out`."""
    for name in ("status.json", "bundle.json", "draft.md", "usage.json", "summary.md"):  # never reuse an earlier run's result
        (out / name).unlink(missing_ok=True)
    budget = load_budget(out / "usage.json")
    try:
        if args.mock:
            from . import mock
            result = mock.run(lambda provider: generate(args, provider, load_history()), budget)
        else:
            result = generate(args, get_provider(budget), load_history())
    except BudgetExceeded as exc:
        result = {"status": "skipped", "reason": f"budget: {exc}"}
    finally:
        if not args.mock:
            record_usage(budget, run_id)
    save(result, budget, args, out)
    log.info("finished: %s %s", result["status"], result.get("reason") or "")
    return result


def main(argv=None, out: Path = OUT) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = parse_args(argv)
    if args.status:
        return local.print_status()
    setup_logging(to_file=not args.revalidate)
    if args.revalidate:
        return revalidate()
    run_id = f"{now_local():%Y%m%d-%H%M%S}"
    try:
        with local.lock():
            if args.publish:
                return local.publish_run(lambda: create(args, out, run_id), out, run_id, scheduled=args.trigger == "schedule")
            create(args, out, run_id)
            return 0
    except local.Busy:
        log.warning("another run is in progress; nothing was started")
        return 0
    except local.CodeUpdated:  # start again so that new code is not mixed with old
        return run_quiet([sys.executable, "-m", "automation.main", *argv], cwd=ROOT, env={**os.environ, "BLOG_RESTARTED": "1"}).returncode
    except (ProviderError, publisher.PublishError) as exc:
        log.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
