"""Independent editorial review against the collected sources."""
from __future__ import annotations

import json

from .common import prompt, settings
from .providers import Provider
from .research import source_block
from .ranking import TEXT, TEXTS as STRINGS, _object

SCORES = ("accuracy", "depth", "readability", "originality", "sources")
SCHEMA = _object(
    issues={"type": "array", "items": _object(
        severity={"type": "string", "enum": ["material", "minor"]}, statement=TEXT, problem=TEXT)},
    unsupported_claims=STRINGS, corrections=STRINGS,
    **{name: {"type": "integer"} for name in SCORES},
    recommendation={"type": "string", "enum": ["publish", "revise", "reject"]},
)


def review(provider: Provider, article: dict, body: str, sources: list[dict], leads: list[str]) -> dict:
    """Review `body` (the draft including real code output). Returns the verdict with an overall score."""
    fields = {k: article[k] for k in ("title", "description", "category", "tags", "diagram", "claims")}
    task = (f"<article>\n{json.dumps(fields, ensure_ascii=False)}\n\n{body}\n</article>\n\n")
    if leads:
        task += ("These figures do not appear literally in any source. Each must be a correct calculation from "
                 f"stated inputs, a labelled assumption, or an error: {', '.join(leads[:20])}\n\n")
    task += "Review the article."
    verdict = provider.complete("review", prompt("reviewer"), source_block(sources), task, SCHEMA)
    for name in SCORES:
        verdict[name] = max(0, min(100, int(verdict[name])))
    verdict["overall"] = round(sum(verdict[n] for n in SCORES) / len(SCORES), 1)
    return verdict


def approved(verdict: dict) -> bool:
    """The publication rule. The model's recommendation alone is never enough."""
    cfg = settings()["quality"]
    return (verdict["overall"] >= cfg["min_editorial_score"] and verdict["accuracy"] >= cfg["min_accuracy_score"]
            and verdict["recommendation"] == "publish" and not verdict["unsupported_claims"]
            and not any(i["severity"] == "material" for i in verdict["issues"]))


def problems(verdict: dict) -> list[str]:
    found = [f"[{i['severity']}] {i['statement']}: {i['problem']}" for i in verdict["issues"]]
    return found + [f"Unsupported: {c}" for c in verdict["unsupported_claims"]] + verdict["corrections"]
