"""Usage accounting and hard limits: money for API providers, calls and time for a subscription."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from .common import USAGE, now_local, read_json, settings, write_json


class BudgetExceeded(Exception):
    pass


def price(model: str) -> dict:
    try:
        return settings()["pricing"][model]
    except KeyError:
        raise ValueError(f"No pricing configured for {model}; add it to settings.yaml") from None


@dataclass
class Budget:
    run_file: Path | None = None
    month_spent: float = 0.0
    calls: list[dict] = field(default_factory=list)

    @classmethod
    def load(cls, run_file: Path | None) -> "Budget":
        month = read_json(USAGE, {"months": {}})["months"].get(now_local().strftime("%Y-%m"), {})
        budget = cls(run_file, month.get("cost_usd", 0.0))
        budget.save()
        return budget

    @property
    def spent(self) -> float:
        return sum(call["cost_usd"] for call in self.calls)

    def authorize(self, model: str, input_chars: int, max_output: int) -> None:
        """Refuse a call whose worst-case cost could cross a limit."""
        limits = settings()["budget"]
        if len(self.calls) >= limits["max_model_calls_per_run"]:
            raise BudgetExceeded("model call limit reached for this run")
        tokens = estimate_tokens(input_chars)
        if tokens > limits["max_input_tokens_per_call"]:
            raise BudgetExceeded(f"input of about {tokens} tokens exceeds the per-call limit")
        rates = price(model)
        worst = (tokens * max(rates["input"], rates["cache_write"]) + max_output * rates["output"]) / 1e6
        if self.spent + worst > limits["max_cost_per_run_usd"]:
            raise BudgetExceeded(f"call could cost ${worst:.2f}, run has spent ${self.spent:.2f} "
                                 f"of ${limits['max_cost_per_run_usd']:.2f}")
        if self.month_spent + self.spent + worst > limits["max_cost_per_month_usd"]:
            raise BudgetExceeded(f"call could cost ${worst:.2f}, month has spent "
                                 f"${self.month_spent + self.spent:.2f} of ${limits['max_cost_per_month_usd']:.2f}")

    def record(self, role: str, model: str, *, input=0, output=0, cache_write=0, cache_read=0) -> None:
        rates = price(model)
        cost = (input * rates["input"] + output * rates["output"] + cache_write * rates["cache_write"]
                + cache_read * rates["cache_read"]) / 1e6
        self._add(role, model, input, output, cache_write, cache_read, cost)

    def _add(self, role, model, input, output, cache_write, cache_read, cost) -> None:
        self.calls.append({"role": role, "model": model, "input_tokens": input, "output_tokens": output,
                           "cache_write_tokens": cache_write, "cache_read_tokens": cache_read,
                           "cost_usd": round(cost, 5)})
        self.save()

    def save(self) -> None:
        if self.run_file:
            write_json(self.run_file, {"month": now_local().strftime("%Y-%m"),
                                       "cost_usd": round(self.spent, 4), "calls": self.calls})


@dataclass
class PlanBudget(Budget):
    """Limits for Claude Code on a subscription, where calls draw on plan limits instead of money."""

    def __post_init__(self):
        self.started = time.monotonic()

    def seconds_left(self) -> float:
        return settings()["plan_limits"]["max_run_minutes"] * 60 - (time.monotonic() - self.started)

    def authorize(self, model: str, input_chars: int, max_output: int) -> None:
        limits = settings()["plan_limits"]
        if len(self.calls) >= limits["max_calls_per_run"]:
            raise BudgetExceeded("Claude Code call limit reached for this run")
        if (tokens := estimate_tokens(input_chars)) > limits["max_input_tokens_per_call"]:
            raise BudgetExceeded(f"input of about {tokens} tokens exceeds the per-call limit")
        if self.seconds_left() < 60:
            raise BudgetExceeded("the time limit for this run is used up")

    def record(self, role: str, model: str, *, input=0, output=0, cache_write=0, cache_read=0) -> None:
        self._add(role, model, input, output, cache_write, cache_read, 0.0)


def load_budget(run_file: Path | None) -> Budget:
    return (PlanBudget if settings()["provider"] == "claude_cli" else Budget).load(run_file)


def estimate_tokens(chars: int) -> int:
    return chars // 3 + 500  # deliberately high for English and code


def record_usage(budget: Budget, run_id: str) -> None:
    """Add one run to the local ledger. Safe to repeat for the same run_id."""
    if not budget.calls:
        return
    ledger = read_json(USAGE, {"months": {}})
    month = ledger["months"].setdefault(now_local().strftime("%Y-%m"), {"cost_usd": 0.0, "runs": {}})
    month["runs"][run_id] = {
        "cost_usd": round(budget.spent, 4), "calls": len(budget.calls),
        "input_tokens": sum(c["input_tokens"] + c["cache_write_tokens"] + c["cache_read_tokens"] for c in budget.calls),
        "output_tokens": sum(c["output_tokens"] for c in budget.calls)}
    month["cost_usd"] = round(sum(r["cost_usd"] for r in month["runs"].values()), 4)
    write_json(USAGE, ledger)
