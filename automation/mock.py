"""Offline stand-ins for the network and the AI provider.

Used by the tests and by `--dry-run --mock`. The sample can only be previewed: the command
line refuses to publish mock output.
"""
from __future__ import annotations

import json
from datetime import timedelta
from unittest.mock import patch

from .common import ROOT, now_utc
from .providers import Provider
from .ranking import JUDGED

PAGES = {
    "https://arxiv.org/abs/2211.17192": {
        "title": "Fast Inference from Transformers via Speculative Decoding", "kind": "Preprint, not peer reviewed",
        "text": "Inference from large autoregressive models like Transformers is slow - decoding K tokens takes K serial runs "
                "of the model. In this work we introduce speculative decoding - an algorithm to sample from autoregressive "
                "models faster without any changes to the outputs, by computing several tokens in parallel. We can make exact "
                "decoding from the large models faster, by running them in parallel on the outputs of the approximation models, "
                "potentially generating several tokens concurrently, and without changing the distribution. We demonstrate it on "
                "T5-XXL and show a 2X-3X acceleration compared to the standard T5X implementation, with identical outputs."},
    "https://docs.vllm.ai/en/latest/features/speculative_decoding/": {
        "title": "Speculative Decoding - vLLM documentation", "kind": "Official source",
        "text": "This document shows how to use Speculative Decoding with vLLM to reduce inter-token latency under medium-to-low "
                "QPS (queries per second), memory-bound workloads. Model-based methods such as EAGLE, MTP and draft models "
                "provide the best latency reduction, while simpler methods such as n-gram and suffix decoding provide modest "
                "speedups without increasing workload during peak traffic. Real gains depend on your model family, traffic "
                "pattern, hardware, and sampling settings. Draft model: Needs a separate draft model."},
}


def candidates(count: int = 24) -> list[dict]:
    now = now_utc()
    items = [{"title": "Speculative decoding: fast inference from Transformers", "url": "https://arxiv.org/abs/2211.17192",
              "published": (now - timedelta(hours=20)).isoformat(), "summary": "Sample candidate for offline runs.",
              "source": "arXiv", "discovery": False, "found_in": ["arXiv"]}]
    return items + [{"title": f"Sample routine update number {n}", "url": f"https://pytorch.org/blog/sample-{n}",
                     "published": (now - timedelta(hours=30 + n)).isoformat(), "summary": "Routine maintenance notes.",
                     "source": "PyTorch blog", "discovery": False, "found_in": ["PyTorch blog"]} for n in range(1, count)]


def article() -> dict:
    paper, docs = "S1", "S2"
    return {
        "title": "Speculative Decoding: When Spare Compute Buys Lower Latency",
        "cover_title": "When speculative decoding pays off",
        "description": "How drafting and verification cut LLM latency, a capacity estimate you can run, and the traffic conditions where it backfires.",
        "category": "Generative AI & LLMs", "tags": ["LLM Inference", "vLLM", "Python"],
        "keywords": ["speculative decoding", "draft model", "n-gram drafting", "acceptance rate", "vLLM"],
        "body_markdown": (ROOT / "tests" / "fixtures" / "sample_article.md").read_text(encoding="utf-8"),
        "diagram": {"title": "One round of speculative decoding",
                    "description": "Context goes to a drafter, the target model verifies the draft, and accepted or corrected tokens extend the context.",
                    "nodes": [{"id": "c", "label": "Context so far", "kind": "input"}, {"id": "d", "label": "Drafter proposes k tokens", "kind": "process"},
                              {"id": "t", "label": "Target model scores all k in one pass", "kind": "process"},
                              {"id": "q", "label": "Accept token?", "kind": "decision"},
                              {"id": "a", "label": "Keep token", "kind": "output"}, {"id": "r", "label": "Sample correction, drop the rest", "kind": "output"}],
                    "edges": [{"from": "c", "to": "d", "label": ""}, {"from": "d", "to": "t", "label": "draft"}, {"from": "t", "to": "q", "label": ""},
                              {"from": "q", "to": "a", "label": "yes"}, {"from": "q", "to": "r", "label": "no"}, {"from": "r", "to": "c", "label": "next round"}]},
        "claims": [
            {"claim": "Decoding is serial", "source_id": paper, "quote": "decoding K tokens takes K serial runs of the model", "kind": "verified_fact"},
            {"claim": "The distribution is unchanged", "source_id": paper, "quote": "without changing the distribution", "kind": "research_result"},
            {"claim": "2X-3X on T5-XXL", "source_id": paper, "quote": "show a 2X-3X acceleration compared to the standard T5X implementation", "kind": "research_result"},
            {"claim": "Aimed at low to medium QPS", "source_id": docs, "quote": "medium-to-low QPS (queries per second), memory-bound workloads", "kind": "verified_fact"},
            {"claim": "Draft models need a second model", "source_id": docs, "quote": "Needs a separate draft model", "kind": "verified_fact"}],
    }


def verdict(**changes) -> dict:
    return {"accuracy": 92, "depth": 88, "readability": 90, "originality": 86, "sources": 88, "issues": [],
            "unsupported_claims": [], "corrections": [], "recommendation": "publish", **changes}


class MockProvider(Provider):
    """Replays canned responses per role; the last one repeats."""
    name = "anthropic"

    def __init__(self, budget, responses: dict | None = None):
        super().__init__(budget)
        self.responses = {
            "writing": [article()],
            "review": [verdict(accuracy=80, recommendation="revise", corrections=["Attribute the speedup to the paper"],
                               issues=[{"severity": "material", "statement": "2X-3X", "problem": "Needs attribution"}]), verdict()],
            **(responses or {})}
        self.log: list[tuple[str, str]] = []

    def _call(self, role, cfg, system, context, task, schema) -> str:
        self.log.append((role, task))
        self.budget.record(role, cfg["model"], input=(len(system) + len(context) + len(task)) // 4, output=1500)
        if role in self.responses:
            queue = self.responses[role]
            reply = queue.pop(0) if len(queue) > 1 else queue[0]
        else:
            ids = range(task.count("<candidate id="))
            reply = {"candidates": [row(i, **{k: cap - 2 for k, cap in JUDGED.items()} if i == 0 else {}) for i in ids], "choices": [choice()]}
        return reply if isinstance(reply, str) else json.dumps(reply)


def row(number: int, score: int = 4, **changes) -> dict:
    return {"id": number, **dict.fromkeys(JUDGED, score), "category": "Generative AI & LLMs", "repeats_recent_article": False,
            "rationale": "Sample rationale", **changes}


def choice(number: int = 0, **changes) -> dict:
    return {"id": number, "title": "When speculative decoding pays off", "significance": "Cuts latency without changing outputs.",
            "audience": "Engineers who serve language models", "angle": "When does speculative decoding pay off?", "deep_dive": False,
            "evidence_quality": "strong", "supporting_sources": list(PAGES), "evidence_needed": [],
            "outline": ["Mechanism", "Capacity estimate", "When it backfires"], "reason": "Clear mechanism and trade-offs", **changes}


def fake_source(url: str, full: bool = True) -> dict | None:
    return {"url": url, "tier": "primary", "links": [], **PAGES[url]} if url in PAGES else None


def run(pipeline, budget, responses: dict | None = None, found: list[dict] | None = None):
    """Call `pipeline(provider)` with the network replaced by sample data."""
    provider = MockProvider(budget, responses)
    items = candidates() if found is None else found
    with patch("automation.sources.collect", lambda days, now=None: (items, [])), \
            patch("automation.research.fetch_source", fake_source):
        result = pipeline(provider)
    run.provider = provider
    return result
