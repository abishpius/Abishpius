import argparse
import json

import pytest

from automation import budget as budget_module
from automation import mock, publisher
from automation.budget import Budget, BudgetExceeded, PlanBudget, record_usage
from automation.common import settings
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


@pytest.mark.parametrize("available", [True, False])
def test_writer_knows_whether_code_can_run(budget, monkeypatch, available):
    monkeypatch.setattr("automation.sandbox_runner.available", lambda: available)
    monkeypatch.setattr("automation.sandbox_runner.run_python", lambda code: (True, "1"))
    run(budget)
    task = next(task for role, task in mock.run.provider.log if role == "writing")
    assert ("cannot be executed" in task) is not available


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
    result = run(budget, history=[past], found=mock.candidates(1))
    assert result["status"] == "skipped"


def test_research_only_and_manual_topic(budget):
    result = run(budget, args=argparse.Namespace(topic="", research_only=True))
    assert result["status"] == "researched" and "writing" not in [r for r, _ in mock.run.provider.log]
    result = run(Budget(), args=argparse.Namespace(topic="Speculative decoding", research_only=False))
    assert result["status"] == "ready" and "research" in [r for r, _ in mock.run.provider.log]


def test_malformed_model_output_is_retried_once(budget):
    with pytest.raises(ProviderError, match="valid JSON"):
        run(budget, {"research": ["{not json"]})
    assert len(budget.calls) == 2  # both attempts are charged


def test_cost_calculation(budget):
    budget.record("writing", "claude-opus-5-6", input=1_000_000, output=100_000)
    budget.record("research", "claude-sonnet-5-6", cache_read=1_000_000)
    assert budget.spent == pytest.approx(4 + 2 + 0.10)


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
    for run_id in ("r1", "r1", "r2"):
        record_usage(budget, run_id)
    month = next(iter(json.loads((tmp_path / "usage.json").read_text())["months"].values()))
    assert month["cost_usd"] == 2.0 and Budget.load(None).month_spent == 2.0 and month["runs"]["r1"]["calls"] == 1


def test_plan_limits_replace_money(monkeypatch):
    limits, budget = settings()["plan_limits"], PlanBudget()
    budget.authorize("claude-opus-5-6", 90_000, 24_000)
    budget.record("writing", "a-model-without-a-price", input=10, output=5)
    assert budget.spent == 0 and budget.calls[0]["input_tokens"] == 10
    with pytest.raises(BudgetExceeded, match="per-call"):
        budget.authorize("claude-opus-5-6", 10_000_000, 10)
    with pytest.raises(BudgetExceeded, match="call limit"):
        PlanBudget(calls=[{}] * limits["max_calls_per_run"]).authorize("claude-opus-5-6", 10, 10)
    budget.started -= limits["max_run_minutes"] * 60
    with pytest.raises(BudgetExceeded, match="time limit"):
        budget.authorize("claude-opus-5-6", 10, 10)


def test_every_paid_model_has_a_price():
    for provider in ("anthropic", "gemini"):
        for role in settings()["models"][provider].values():
            assert role["model"] in settings()["pricing"]


def test_api_provider_without_a_key_stops(monkeypatch, budget):
    monkeypatch.setitem(settings(), "provider", "anthropic")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="claude_cli, needs no key"):
        get_provider(budget)


def test_mock_output_cannot_be_published():
    with pytest.raises(SystemExit):
        main(["--publish", "--mock"])


def test_only_approved_paths_can_be_committed():
    assert publisher.unapproved(["blog/a/index.html", "data/usage.json", "index.html"]) == []
    bad = [".github/workflows/x.yml", "automation/main.py", "script.js", "index.html.bak", "assets/blog/blog.js"]
    assert publisher.unapproved(bad) == bad
