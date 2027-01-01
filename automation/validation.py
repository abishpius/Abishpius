"""Deterministic checks on a draft. These never rely on a model's judgement."""
from __future__ import annotations

import ast
import json
import re

from .common import ROOT, normalize_url, settings, source_tier

FENCE = re.compile(r"^```([^\n`]*)\n(.*?)^```[ \t]*$", re.M | re.S)
CITATION = re.compile(r"\[(S\d+(?:\s*,\s*S\d+)*)\]")
LINK = re.compile(r"\[[^\]]*\]\(\s*<?([^)\s>]+)")
BARE_URL = re.compile(r"https?://[^\s)>\]\"'`]+")
DIAGRAM = "[[DIAGRAM]]"
BANNED = [
    "rapidly evolving landscape", "game changer", "game-changer", "game changing", "revolutionary breakthrough",
    "let's dive in", "let’s dive in", "dive deep into", "unlocking the power", "unlock the power", "the future is here",
    "in conclusion", "in the ever-evolving", "delve into", "buckle up", "look no further",
]
# The author's real experience is unknown to the writer, so first-person claims of it are fabrications.
FIRST_PERSON = re.compile(
    r"\b(?:I|we)(?:'ve|’ve| have)?\s+(?:\w+\s+)?(?:tested|tried|ran|run|benchmarked|measured|built|deployed|shipped|"
    r"migrated|worked|used|found|saw|seen|observed|implemented|trained|evaluated|helped|consulted)\b|"
    r"\b(?:in|from) (?:my|our) (?:own )?(?:\w+ )?(?:experience|testing|tests|benchmarks?|work|projects?|deployments?)\b|"
    r"\b(?:my|our) (?:clients?|customers?|team|employer|company)\b", re.I)
QUANTITY = re.compile(r"\$\s?\d[\d,.]*\d|\$\d|\b\d[\d,]*(?:\.\d+)?\s?(?:%|x\b|×|percent|ms\b|GB\b|TB\b|tokens?/s|billion|million|trillion)", re.I)


def split_fences(body: str) -> list[tuple[str, str, str]]:
    """Split Markdown into ("text", "", text) and ("code", info string, code) parts."""
    parts, position = [], 0
    for match in FENCE.finditer(body):
        parts.append(("text", "", body[position:match.start()]))
        parts.append(("code", match.group(1).strip().lower(), match.group(2)))
        position = match.end()
    parts.append(("text", "", body[position:]))
    return parts


def prose(body: str) -> str:
    return "\n".join(text for kind, _, text in split_fences(body) if kind == "text")


def word_count(body: str) -> int:
    text = re.sub(r"\]\([^)]*\)", "]", CITATION.sub("", prose(body)).replace(DIAGRAM, ""))
    return len(re.findall(r"\b[\w'’.-]+\b", text))


def squash(text: str) -> str:
    table = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "\u00a0": " "})
    return re.sub(r"\s+", " ", text.translate(table)).strip().lower()


def cited_ids(body: str) -> set[str]:
    return {i.strip() for group in CITATION.findall(prose(body)) for i in group.split(",")}


def check_code(body: str) -> list[str]:
    problems = []
    for number, (_, info, code) in enumerate((p for p in split_fences(body) if p[0] == "code"), 1):
        language = info.split(" ")[0]
        try:
            if language in ("python", "py"):
                ast.parse(code)
            elif language == "json":
                json.loads(code)
        except (SyntaxError, ValueError) as exc:
            problems.append(f"Code block {number} is not valid {language}: {exc}")
        if not language:
            problems.append(f"Code block {number} has no language label")
    return problems


def check_diagram(diagram: dict | None) -> list[str]:
    if not diagram:
        return []
    ids = [n["id"] for n in diagram["nodes"]]
    problems = []
    if not 2 <= len(ids) <= 12 or len(ids) != len(set(ids)):
        problems.append("Diagram needs 2 to 12 nodes with unique ids")
    if not 1 <= len(diagram["edges"]) <= 18:
        problems.append("Diagram needs 1 to 18 edges")
    if any(e["from"] not in ids or e["to"] not in ids or e["from"] == e["to"] for e in diagram["edges"]):
        problems.append("Diagram has an edge with an unknown or repeated node")
    if any(len(n["label"]) > 60 for n in diagram["nodes"]):
        problems.append("Diagram node labels must be 60 characters or fewer")
    return problems


def check_article(article: dict, sources: list[dict], *, deep_dive: bool = True) -> list[str]:
    """Structural and policy problems that must be fixed before publication."""
    cfg = settings()["quality"]
    body, text = article["body_markdown"], prose(article["body_markdown"])
    everything = " ".join([article["title"], article["description"], text])
    problems = check_code(body) + check_diagram(article.get("diagram"))

    if not 20 <= len(article["title"]) <= 110:
        problems.append("Title must be 20 to 110 characters")
    if not 60 <= len(article["description"]) <= 240:
        problems.append("Description must be 60 to 240 characters")
    if article["category"] not in settings()["categories"]:
        problems.append(f"Unknown category {article['category']!r}")
    if not 2 <= len(article["tags"]) <= 6 or any(not 1 < len(t) <= 30 for t in article["tags"]):
        problems.append("Use 2 to 6 tags of at most 30 characters")

    words = word_count(body)
    limit = cfg["max_words_deep_dive"] if deep_dive else cfg["max_words_standard"]
    if words < cfg["min_words"] or words > limit * 1.05:
        problems.append(f"Article has {words} words; allowed range is {cfg['min_words']} to {limit}")
    if len(re.findall(r"^## \S", text, re.M)) < 2:
        problems.append("Use at least two '## ' section headings")
    if re.search(r"^# \S", text, re.M):
        problems.append("Do not use '# ' headings; the title is added automatically")
    if "```" in text or "~~~" in text:
        problems.append("Code fences must be closed and start at the beginning of a line")
    if bool(article.get("diagram")) != (body.count(DIAGRAM) == 1):
        problems.append(f"Place {DIAGRAM} exactly once if and only if a diagram is supplied")

    lowered = everything.lower()
    problems += [f"Remove the phrase '{p}'" for p in BANNED if p in lowered]
    for match in list(FIRST_PERSON.finditer(everything))[:5]:
        problems.append(f"Remove the first-person experience claim '{match.group(0)}'")

    known = {s["id"]: s for s in sources}
    cited = cited_ids(body)
    if unknown := cited - known.keys():
        problems.append(f"Unknown source ids: {', '.join(sorted(unknown))}")
    tiers = [source_tier(known[i]["url"]) for i in cited & known.keys()]
    if sum(t != "other" for t in tiers) < settings()["research"]["min_sources"]:
        problems.append(f"Cite at least {settings()['research']['min_sources']} credible sources")
    if "primary" not in tiers:
        problems.append("Cite at least one primary source")
    allowed = {normalize_url(s["url"]) for s in sources}
    site = normalize_url(settings()["site"]["url"])
    for url in {u.rstrip(".,;:") for u in LINK.findall(text) + BARE_URL.findall(text)}:
        if url.startswith("#"):
            continue
        clean = normalize_url(url)
        internal = clean.startswith(site + "/blog/")
        if internal and not (ROOT / "blog" / clean.removeprefix(site + "/blog/") / "index.html").exists():
            problems.append(f"Internal link does not exist: {url}")
        elif not internal and clean not in allowed:
            problems.append(f"Link is not one of the collected sources: {url}")
    return problems


def check_claims(article: dict, sources: list[dict]) -> list[str]:
    """Each listed claim must carry a quotation that really appears in the named source."""
    texts = {s["id"]: squash(s["text"]) for s in sources}
    problems = []
    if len(article["claims"]) < 5:
        problems.append("List at least five significant factual claims with supporting quotations")
    for claim in article["claims"]:
        quote = squash(claim["quote"]).strip('".')
        if claim["source_id"] not in texts:
            problems.append(f"Claim '{claim['claim'][:90]}' names unknown source {claim['source_id']}")
        elif len(quote) < 15 or quote not in texts[claim["source_id"]]:
            problems.append(f"Quotation for claim '{claim['claim'][:90]}' does not appear in {claim['source_id']}")
    return problems


def unsupported_quantities(body: str, sources: list[dict]) -> list[str]:
    """Figures in the prose that no source contains. Passed to the reviewer as leads, since some are derived."""
    corpus = squash(" ".join(s["text"] for s in sources)).replace(",", "")
    found = []
    for match in QUANTITY.finditer(re.sub(r"\]\([^)]*\)", "]", prose(body))):
        number = re.search(r"\d[\d,]*(?:\.\d+)?", match.group(0)).group(0).replace(",", "")
        if not re.search(rf"(?<![\d.]){re.escape(number)}(?![\d]|\.\d)", corpus):
            found.append(match.group(0).strip())
    return list(dict.fromkeys(found))
