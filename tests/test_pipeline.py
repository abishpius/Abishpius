import argparse
import json
import os
import shutil
import subprocess
import sys

import pytest

from automation import budget as budget_module
from automation import mock, publisher
from automation.budget import Budget, BudgetExceeded, commit_usage
from automation.common import ROOT, settings
from automation.main import generate, main
from automation.providers import ProviderError, get_provider
from automation.reviewer import approved

ARGS = argparse.Namespace(topic="", research_only=False)


def run(budget, responses=None, history=(), args=ARGS, **kwargs):
    return mock.run(lambda p: generate(args, p, list(history)), budget, responses, **kwargs)


def test_article_is_revised_then_approved(budget):
    result = run(budget)
    assert result["status"] == "ready" and [e["attempt"] for e in result["attempts"]] == [1, 2]
    revision = [task for role, task in mock.run.provider.log if role == "writing"][1]
    assert "Attribute the speedup" in revision


def test_article_is_rejected_after_two_revisions(budget):
    result = run(budget, {"review": [mock.verdict(depth=10, readability=60)]})
    assert result["status"] == "rejected" and len(result["attempts"]) == 3


def test_failed_checks_skip_the_paid_review(budget):
    bad = {**mock.article(), "title": "Bad"}
    result = run(budget, {"writing": [bad, mock.article()], "review": [mock.verdict()]})
    roles = [role for role, _ in mock.run.provider.log]
    assert result["status"] == "ready" and roles.count("writing") == 2 and roles.count("review") == 1


@pytest.mark.parametrize("change", [
    {"accuracy": 84, "depth": 100}, {"recommendation": "revise"}, {"unsupported_claims": ["x"]},
    {"issues": [{"severity": "material", "statement": "", "problem": ""}]}, {"overall": 84.9}])
def test_publication_rule(change):
    assert approved({**mock.verdict(), "overall": 90}) and not approved({**mock.verdict(), "overall": 90, **change})


def test_no_topic_means_no_article(budget):
    result = run(budget, found=[])
    assert result["status"] == "skipped" and not budget.calls


def test_previously_covered_topic_is_skipped(budget):
    past = {"id": "x", "title": "Earlier", "slug": "e", "date": "2020-01-01", "description": "", "primary_url": "https://arxiv.org/abs/2211.17192v2"}
    result = run(budget, history=[past])
    assert result["status"] == "skipped"


def test_research_only_and_manual_topic(budget):
    result = run(budget, args=argparse.Namespace(topic="", research_only=True))
    assert result["status"] == "researched" and "writing" not in [r for r, _ in mock.run.provider.log]
    result = run(Budget(), args=argparse.Namespace(topic="Speculative decoding", research_only=False))
    assert result["status"] == "ready" and "ranking" not in [r for r, _ in mock.run.provider.log]


def test_malformed_model_output_is_retried_once(budget):
    with pytest.raises(ProviderError, match="valid JSON"):
        run(budget, {"ranking": ["{not json"]})
    assert len(budget.calls) == 2  # both attempts are charged


def test_cost_calculation(budget):
    budget.record("writing", "claude-opus-5-6", input=1_000_000, output=100_000, searches=0)
    budget.record("research", "claude-sonnet-5-6", cache_read=1_000_000, searches=2)
    assert budget.spent == pytest.approx(4 + 2 + 0.10 + 0.02)


def test_budget_limits():
    limits = settings()["budget"]
    Budget().authorize("claude-opus-5-6", 90_000, 24_000)
    with pytest.raises(BudgetExceeded, match="month"):
        Budget(month_spent=limits["max_cost_per_month_usd"] - 0.01).authorize("claude-opus-5-6", 9000, 24_000)
    with pytest.raises(BudgetExceeded, match="run has"):
        Budget(calls=[{"cost_usd": limits["max_cost_per_run_usd"]}]).authorize("claude-opus-5-6", 9000, 1000)
    with pytest.raises(BudgetExceeded, match="call limit"):
        Budget(calls=[{"cost_usd": 0}] * limits["max_model_calls_per_run"]).authorize("claude-haiku-5-5", 10, 10)
    with pytest.raises(BudgetExceeded, match="per-call"):
        Budget().authorize("claude-haiku-5-5", 10_000_000, 10)


def test_budget_stops_model_calls():
    spent = Budget(month_spent=settings()["budget"]["max_cost_per_month_usd"])
    with pytest.raises(BudgetExceeded):
        run(spent)
    assert not spent.calls


def test_usage_is_recorded_once_per_run(tmp_path, monkeypatch):
    monkeypatch.setattr(budget_module, "USAGE", tmp_path / "usage.json")
    budget = Budget.load(tmp_path / "run.json")
    budget.record("writing", "claude-opus-5-6", output=50_000)
    for _ in range(2):
        commit_usage(tmp_path / "run.json", "r1")
    commit_usage(tmp_path / "run.json", "r2")
    month = next(iter(json.loads((tmp_path / "usage.json").read_text())["months"].values()))
    assert month["cost_usd"] == 2.0 and Budget.load(None).month_spent == 2.0


def test_every_configured_model_has_a_price():
    for roles in settings()["models"].values():
        for role in roles.values():
            assert role["model"] in settings()["pricing"]


def test_missing_key_gives_instructions(monkeypatch, budget):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="GitHub Actions secret"):
        get_provider(budget)


def test_mock_output_cannot_be_published():
    with pytest.raises(SystemExit):
        main(["--publish", "--mock"])


def test_only_approved_paths_can_be_committed():
    assert publisher.unapproved(["blog/a/index.html", "data/usage.json", "index.html"]) == []
    bad = [".github/workflows/x.yml", "automation/main.py", "script.js", "index.html.bak", "assets/blog/blog.js"]
    assert publisher.unapproved(bad) == bad


def git(folder, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=folder,
                          check=True, capture_output=True, text=True).stdout


@pytest.mark.skipif(bool(os.environ.get("BLOG_NESTED_TEST")), reason="already inside the publication test")
def test_publication_end_to_end(tmp_path, bundle):
    """Publish into a local remote: first run, a retry, a duplicate, a moved branch and a bad bundle."""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    ignore = shutil.ignore_patterns(".git", "out", "_site", ".cache", "__pycache__", ".pytest_cache", "venv", ".venv")
    shutil.copytree(ROOT, work, ignore=ignore)
    git(tmp_path, "init", "-q", "--bare", "-b", "master", str(remote))
    git(work, "init", "-q", "-b", "master")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "start")
    git(work, "remote", "add", "origin", str(remote))
    git(work, "push", "-q", "origin", "master")

    out = work / "out"
    out.mkdir()
    bundle["topic"]["id"] = "e2e" + "0" * 9
    call = {"role": "writing", "model": "claude-opus-5-6", "cost_usd": 0.5}
    (out / "usage.json").write_text(json.dumps({"month": "2099-01", "cost_usd": 0.5, "calls": [call]}))
    (out / "status.json").write_text('{"status": "ready"}')

    def finalize(run_id):
        (out / "bundle.json").write_text(json.dumps(bundle))
        env = {**os.environ, "BLOG_NESTED_TEST": "1", "GITHUB_ACTIONS": "true", "GITHUB_RUN_ID": run_id,
               "GITHUB_OUTPUT": str(out / "gh"), "PYTHONPATH": str(work)}
        env.pop("GITHUB_STEP_SUMMARY", None)
        return subprocess.run([sys.executable, "-m", "automation.main", "--finalize", "--trigger", "schedule"],
                              cwd=work, env=env, capture_output=True, text=True)

    subjects = lambda: git(remote, "log", "--format=%s", "master").splitlines()
    # Another commit lands on the branch first; publishing must build on it.
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(remote), str(other))
    (other / "note.txt").write_text("hello")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "unrelated change")
    git(other, "push", "-q", "origin", "master")

    first = finalize("1")
    assert first.returncode == 0, first.stderr
    assert subjects()[:2] == [f"blog: publish {bundle['article']['title']}", "unrelated change"]
    files = git(remote, "ls-tree", "-r", "--name-only", "master").splitlines()
    slug = "speculative-decoding-when-spare-compute-buys-lower-latency"
    assert {f"blog/{slug}/index.html", f"assets/blog/covers/{slug}.png", "note.txt"} <= set(files)
    assert slug in git(remote, "show", "master:index.html") and slug in git(remote, "show", "master:rss.xml")
    assert "published=true" in (out / "gh").read_text()

    count = len(subjects())
    assert finalize("1").returncode == 0 and len(subjects()) == count  # same run retried
    bundle["trigger"] = "manual"
    duplicate = finalize("2")
    assert duplicate.returncode == 1 and "duplicate" in duplicate.stderr
    assert subjects()[0] == "blog: record automation usage"  # spending is still recorded
    bundle["topic"].update(id="f" * 12, url="")
    bundle["article"]["title"] = "An unrelated article about columnar storage"
    bundle["article"]["body_markdown"] = bundle["body"] = "Too short"
    assert finalize("3").returncode == 1
    assert git(work, "status", "--porcelain").strip() == ""
    assert sum(s.startswith("blog: publish") for s in subjects()) == 1
