"""Command line entry point.

    python -m automation.main --research-only
    python -m automation.main --dry-run
    python -m automation.main --topic "Specific topic" --dry-run
    python -m automation.main --publish
    python -m automation.main --dry-run --mock        sample data, no API key or cost
    python -m automation.main --revalidate
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import build_site, publisher, sandbox_runner
from .budget import Budget, BudgetExceeded
from .common import OUT, log, now_local, settings, setup_logging, write_json, write_text
from .deduplication import already_ran, find_duplicate, load_history, related_articles, topic_id
from .net import FetchError, fetch
from .providers import Provider, ProviderError, get_provider
from .research import discover, enough_evidence, fetch_source, gather, select, shortlist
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
        topic = {"title": args.topic, "url": url, "angle": "", "deep_dive": True, "score": None,
                 "main_source": fetch_source(url) if url else None}
        if url and not topic["main_source"]:
            return {"status": "skipped", "reason": "the topic URL could not be read"}
        if topic["main_source"]:
            topic["title"] = topic["main_source"]["title"]
        if reason := find_duplicate({**topic, "topic_id": topic_id(args.topic)}, history):
            return {"status": "skipped", "reason": f"duplicate: {reason}"}
        topics, report = [topic], {}
    else:
        report = discover(provider, history)
        finalists = shortlist(report["ranked"])
        if not finalists:
            return {"status": "skipped", "reason": "no topic reached the minimum quality score", "research": report}
        topics = select(provider, finalists)
        if not topics:
            return {"status": "skipped", "reason": "no finalist had enough technical evidence", "research": report}
        if args.research_only:
            return {"status": "researched", "research": report, "topic": topics[0]}
    for topic in topics:
        sources = gather(provider, topic)
        if enough_evidence(sources):
            break
        log.info("not enough credible sources for %s", topic["title"])
    else:
        return {"status": "skipped", "reason": "not enough credible sources", "research": report}
    if args.research_only:
        return {"status": "researched", "research": report, "topic": topic, "sources": sources}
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
    limits = cfg["budget"]
    lines += ["", "## Estimated cost", "", "| Step | Model | Input | Output | Cache read | Searches | USD |", "|---|---|--:|--:|--:|--:|--:|"]
    lines += [f"| {c['role']} | {c['model']} | {c['input_tokens'] + c['cache_write_tokens']} | {c['output_tokens']} | "
              f"{c['cache_read_tokens']} | {c['searches']} | {c['cost_usd']:.4f} |" for c in budget.calls]
    lines += ["", f"This run: ${budget.spent:.2f} of ${limits['max_cost_per_run_usd']:.2f}. "
              f"This month: ${budget.month_spent + budget.spent:.2f} of ${limits['max_cost_per_month_usd']:.2f}."]
    return "\n".join(lines) + "\n"


def slim(result: dict) -> dict:
    """Drop page text before writing results to an artifact."""
    result = {k: v for k, v in result.items() if k != "sources"}
    if result.get("topic"):
        result["topic"] = {k: v for k, v in result["topic"].items() if k != "main_source"}
    if result.get("research"):
        result["research"] = {**result["research"], "ranked": [
            {k: v for k, v in r.items() if k != "main_source"} for r in result["research"].get("ranked", [])]}
    return result


def save(result: dict, budget: Budget, args, out: Path) -> None:
    if result["status"] == "ready":
        topic = result["topic"]
        bundle = {"article": result["article"], "body": result["body"], "review": result["review"],
                  "sources": publisher.describe_sources(result["sources"]), "trigger": args.trigger,
                  "topic": {"id": topic_id(topic.get("url") or topic["title"]), "title": topic["title"],
                            "url": topic.get("url") or "", "deep_dive": topic["deep_dive"]}}
        write_json(out / "bundle.json", bundle)
        from .common import slugify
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
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(summary)
    # Written last: its presence means the other files are complete.
    write_json(out / "status.json", {"status": result["status"], "reason": result.get("reason")})


def set_output(**values) -> None:
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.writelines(f"{k}={v}\n" for k, v in values.items())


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
    mode.add_argument("--dry-run", action="store_true", help="write a reviewed draft and preview to out/")
    mode.add_argument("--publish", action="store_true", help="generate, commit and push an article")
    mode.add_argument("--finalize", action="store_true", help="commit a bundle already in out/ (used by GitHub Actions)")
    mode.add_argument("--revalidate", action="store_true", help="check published articles")
    parser.add_argument("--topic", help="write about this subject or URL instead of searching for news")
    parser.add_argument("--usage-only", action="store_true", help="with --finalize: record spending, publish nothing")
    parser.add_argument("--mock", action="store_true", help="use sample data instead of the network and AI provider")
    parser.add_argument("--trigger", default="manual", choices=["manual", "schedule"])
    args = parser.parse_args(argv)
    args.topic = (args.topic or "").strip()[:300]
    if args.mock and not (args.dry_run or args.research_only):
        parser.error("--mock can only be used with --dry-run or --research-only")
    return args


def main(argv=None, out: Path = OUT) -> int:
    args = parse_args(argv)
    setup_logging()
    run_id = os.environ.get("GITHUB_RUN_ID") or f"local-{now_local():%Y%m%d%H%M%S}"
    try:
        if args.revalidate:
            return revalidate()
        if args.finalize:
            post = publisher.finalize(out, run_id, publish=not args.usage_only)
            set_output(published=str(bool(post)).lower(), slug=post["slug"] if post else "")
            log.info("published %s", post["slug"]) if post else log.info("no article published")
            return 0

        if args.publish and (dirty := publisher.changed_paths()):
            raise publisher.PublishError(f"commit or stash local changes first: {dirty[:5]}")
        for name in ("status.json", "bundle.json", "draft.md", "usage.json"):  # never reuse an earlier run's result
            (out / name).unlink(missing_ok=True)
        history = load_history()
        budget = Budget.load(out / "usage.json")
        if reason := already_ran(history, run_id, args.trigger == "schedule"):
            result = {"status": "skipped", "reason": reason}
        else:
            try:
                if args.mock:
                    from . import mock
                    result = mock.run(lambda provider: generate(args, provider, history), budget)
                else:
                    result = generate(args, get_provider(budget), history)
            except BudgetExceeded as exc:
                result = {"status": "skipped", "reason": f"budget: {exc}"}
        save(result, budget, args, out)
        set_output(status=result["status"])
        log.info("finished: %s %s", result["status"], result.get("reason") or "")
        if result["status"] in ("skipped", "rejected") and publisher.in_ci():
            print(f"::warning title=No article::{result['status']}: {' '.join(str(result.get('reason')).split())[:300]}")
        if args.publish:
            post = publisher.finalize(out, run_id, publish=True)
            print(f"Published {post['slug']}" if post else "Nothing was published.")
        return 0
    except (ProviderError, publisher.PublishError) as exc:
        log.error("%s", exc)
        if publisher.in_ci():
            print(f"::error title=Blog pipeline::{' '.join(str(exc).split())[:500]}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
