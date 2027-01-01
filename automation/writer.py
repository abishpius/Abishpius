"""Draft and revise articles as structured content."""
from __future__ import annotations

import json

from . import sandbox_runner
from .common import prompt, settings
from .providers import Provider
from .ranking import TEXT, TEXTS as STRINGS, _object
from .research import source_block


SCHEMA = _object(
    title=TEXT, cover_title=TEXT, description=TEXT,
    category={"type": "string", "enum": list(settings()["categories"])},
    tags=STRINGS, keywords=STRINGS, body_markdown=TEXT,
    diagram={"anyOf": [{"type": "null"}, _object(
        title=TEXT, description=TEXT,
        nodes={"type": "array", "items": _object(
            id=TEXT, label=TEXT, kind={"type": "string", "enum": ["input", "process", "store", "decision", "output"]})},
        edges={"type": "array", "items": _object(**{"from": TEXT, "to": TEXT, "label": TEXT})})]},
    claims={"type": "array", "items": _object(
        claim=TEXT, source_id=TEXT, quote=TEXT,
        kind={"type": "string", "enum": ["verified_fact", "vendor_claim", "research_result"]})},
)


def write(provider: Provider, topic: dict, sources: list[dict], related: list[dict],
          previous: dict | None = None, problems: list[str] | None = None) -> dict:
    cfg = settings()
    limit = cfg["quality"]["max_words_deep_dive" if topic.get("deep_dive") else "max_words_standard"]
    task = (f"Write the article.\n\nTopic: {topic['title']}\nPublished: {topic.get('published') or 'unknown'}\n"
            f"Question to answer: {topic.get('angle') or 'What should practitioners understand about this?'}\n"
            f"Length: {cfg['quality']['min_words']} to {limit} words, excluding code. Use only the length the material earns.")
    if not sandbox_runner.available():
        task += ("\n\nCode cannot be executed in this run, so no output will be added below examples. Do not state or imply "
                 "results of running code. Results worked out by hand must show the calculation.")
    if topic.get("outline"):
        task += (f"\n\nThe editor's plan, to adapt where the sources lead elsewhere. It is not evidence.\n"
                 f"Working title: {topic['proposed_title']}\nWhy it matters: {topic['significance']}\n"
                 f"Readers: {topic['audience']}\nOutline:\n" + "\n".join(f"- {o}" for o in topic["outline"]))
    if related:
        links = "\n".join(f"- {a['title']}: {cfg['site']['url']}/blog/{a['slug']}/" for a in related)
        task += ("\n\nEarlier articles on this blog. If this development builds on one, link to it once with a Markdown "
                 f"link and do not repeat its explanation:\n{links}")
    if previous:
        draft = {k: previous[k] for k in SCHEMA["properties"]}
        task += ("\n\nThis is a revision. Fix every problem below, keep what already works, and return the complete "
                 "article. Remove a claim if the sources cannot support it.\n\nProblems:\n"
                 + "\n".join(f"- {p}" for p in problems or [])
                 + f"\n\n<article>\n{json.dumps(draft, ensure_ascii=False)}\n</article>")
    return provider.complete("writing", prompt("writer"), source_block(sources), task, SCHEMA)
