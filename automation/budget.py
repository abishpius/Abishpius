"""Cost accounting and hard limits on model spending."""
from __future__ import annotations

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

    def authorize(self, model: str, input_chars: int, max_output: int, searches: int = 0) -> None:
        """Refuse a call whose worst-case cost could cross a limit."""
        limits = settings()["budget"]
        if len(self.calls) >= limits["max_model_calls_per_run"]:
            raise BudgetExceeded("model call limit reached for this run")
        tokens = estimate_tokens(input_chars)
        if tokens > limits["max_input_tokens_per_call"]:
            raise BudgetExceeded(f"input of about {tokens} tokens exceeds the per-call limit")
        rates = price(model)
        # Search results are billed as input; allow 15k tokens for each search.
        worst = ((tokens + searches * 15000) * max(rates["input"], rates["cache_write"])
                 + max_output * rates["output"]) / 1e6 + searches * self._search_price()
        if self.spent + worst > limits["max_cost_per_run_usd"]:
            raise BudgetExceeded(f"call could cost ${worst:.2f}, run has spent ${self.spent:.2f} "
                                 f"of ${limits['max_cost_per_run_usd']:.2f}")
        if self.month_spent + self.spent + worst > limits["max_cost_per_month_usd"]:
            raise BudgetExceeded(f"call could cost ${worst:.2f}, month has spent "
                                 f"${self.month_spent + self.spent:.2f} of ${limits['max_cost_per_month_usd']:.2f}")

    def record(self, role: str, model: str, *, input=0, output=0, cache_write=0, cache_read=0, searches=0) -> None:
        rates = price(model)
        cost = (input * rates["input"] + output * rates["output"] + cache_write * rates["cache_write"]
                + cache_read * rates["cache_read"]) / 1e6 + searches * self._search_price()
        self.calls.append({"role": role, "model": model, "input_tokens": input, "output_tokens": output,
                           "cache_write_tokens": cache_write, "cache_read_tokens": cache_read,
                           "searches": searches, "cost_usd": round(cost, 5)})
        self.save()

    def save(self) -> None:
        if self.run_file:
            write_json(self.run_file, {"month": now_local().strftime("%Y-%m"),
                                       "cost_usd": round(self.spent, 4), "calls": self.calls})

    @staticmethod
    def _search_price() -> float:
        cfg = settings()
        return cfg["search_cost_usd"][cfg["provider"]]


def estimate_tokens(chars: int) -> int:
    return chars // 3 + 500  # deliberately high for English and code


def commit_usage(run_file: Path, run_id: str) -> bool:
    """Add one run's spending to the ledger. Safe to repeat for the same run_id."""
    run = read_json(run_file)
    if not run or not run["calls"]:
        return False
    ledger = read_json(USAGE, {"months": {}})
    month = ledger["months"].setdefault(run["month"], {"cost_usd": 0.0, "runs": {}})
    month["runs"][run_id] = run["cost_usd"]
    month["cost_usd"] = round(sum(month["runs"].values()), 4)
    write_json(USAGE, ledger)
    return True
