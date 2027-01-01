import re
import xml.etree.ElementTree as ET
from datetime import date

import pytest

from automation import mock, sandbox_runner
from automation.deduplication import already_published, find_duplicate, related_articles, similarity, topic_id, versions
from automation.main import run_examples
from automation.render import render_markdown
from automation.validation import check_article, check_claims, unsupported_quantities, word_count
from automation.visuals import ICONS, cover_svg, diagram_svg, write_covers

TODAY = date(2027, 1, 20)
PAST = {"id": "1" * 12, "title": "Inside vLLM 0.9.1: Paged Attention Changes", "slug": "inside-vllm", "date": "2027-01-10",
        "description": "How paged attention and prefix caching behave.", "tags": ["vLLM"], "keywords": ["paged attention"],
        "primary_url": "https://arxiv.org/abs/2601.01234", "run_id": "77", "trigger": "schedule"}


def item(title="Something else entirely", url="https://x.org/a", **extra):
    return {"title": title, "description": "", "url": url, **extra}


@pytest.mark.parametrize("candidate,expected", [
    (item(url="https://arxiv.org/pdf/2601.01234v2"), "same announcement"),
    (item(topic_id="1" * 12), "same topic"),
    (item("Benchmarks for vLLM v0.9.1 released"), "vllm 0.9.1"),
    (item("Inside vLLM: Paged Attention Changes"), "similar"),
    (item("DuckDB adds a new join algorithm"), None)])
def test_duplicates(candidate, expected):
    reason = find_duplicate(candidate, [PAST], TODAY)
    assert (expected in reason) if expected else reason is None


def test_similar_topic_is_allowed_after_30_days():
    candidate = item("Inside vLLM: Paged Attention Changes")
    assert find_duplicate(candidate, [PAST], date(2027, 2, 9)) and not find_duplicate(candidate, [PAST], date(2027, 2, 10))


def test_related_articles_and_helpers():
    assert related_articles(item("Paged attention memory in vLLM"), [PAST]) == [PAST]
    assert similarity("alpha beta", "alpha beta") == pytest.approx(1) and similarity("alpha", "gamma") == 0
    assert versions("PyTorch 2.9.1 and llama.cpp v1.2") >= {"pytorch 2.9.1"}
    assert topic_id("https://a.com/x?utm_source=q") == topic_id("http://www.a.com/x/")


def test_one_article_per_day():
    assert already_published([PAST], date(2027, 1, 10)) and not already_published([PAST], date(2027, 1, 11))



def test_sample_article_is_valid(evidence):
    article = mock.article()
    assert check_article(article, evidence, deep_dive=False) == [] and check_claims(article, evidence) == []


@pytest.mark.parametrize("change,expected", [
    (lambda a: a.update(title="Short"), "Title"), (lambda a: a.update(category="News"), "category"),
    (lambda a: a.update(tags=["One"]), "tags"), (lambda a: a.update(description="x"), "Description"),
    (lambda a: a.update(body_markdown=a["body_markdown"] + "\nA fact [S7]."), "Unknown source ids: S7"),
    (lambda a: a.update(body_markdown=a["body_markdown"].replace("[S2]", "")), "credible sources"),
    (lambda a: a.update(body_markdown=a["body_markdown"] + "\nSee [this](https://evil.example/x)."), "not one of the collected"),
    (lambda a: a.update(body_markdown=a["body_markdown"] + "\nhttps://evil.example/y"), "not one of the collected"),
    (lambda a: a.update(body_markdown=a["body_markdown"] + "\n[x](https://abishpius.github.io/Abishpius/blog/nope/)"), "does not exist"),
    (lambda a: a.update(body_markdown=a["body_markdown"] + "\nIn conclusion, it is a game changer."), "game changer"),
    (lambda a: a.update(body_markdown=a["body_markdown"] + "\nI tested this on a cluster."), "first-person"),
    (lambda a: a.update(body_markdown=a["body_markdown"] + "\nIn my experience this fails."), "first-person"),
    (lambda a: a.update(body_markdown=a["body_markdown"] + "\n```python\ndef broken(:\n```\n"), "not valid python"),
    (lambda a: a.update(body_markdown=a["body_markdown"] + "\n```python\nx = 1\n"), "closed"),
    (lambda a: a.update(body_markdown="Too short."), "words"), (lambda a: a.update(diagram=None), "DIAGRAM"),
    (lambda a: a["diagram"]["edges"].append({"from": "c", "to": "zz", "label": ""}), "unknown or repeated node")])
def test_invalid_articles_are_rejected(change, expected, evidence):
    article = mock.article()
    change(article)
    assert any(expected in p for p in check_article(article, evidence, deep_dive=False))


def test_invented_quotation_is_caught(evidence):
    article = mock.article()
    article["claims"][0]["quote"] = "achieves a 9X speedup on every model"
    article["claims"][1]["source_id"] = "S9"
    assert len(check_claims(article, evidence)) == 2


def test_figures_missing_from_sources_are_flagged(evidence):
    assert unsupported_quantities("It is 47% faster and 2X better, at $3.50.", evidence) == ["47%", "$3.50"]


def test_word_count_ignores_code_and_citations():
    assert word_count("one two [S1]\n\n```python\na b c d\n```\n\nthree") == 3


def test_article_links_open_in_a_new_tab_but_citations_do_not():
    html, _ = render_markdown("See [the docs](https://example.com/a) [S1].")
    outside, citation = re.findall(r"<a [^>]*>", html)
    assert 'target="_blank"' in outside and "noopener" in outside
    assert "target" not in citation


def test_markdown_rendering():
    html, toc = render_markdown("## First part [S1]\n\nText [S1, S2] and `[x]` with \\(a < b\\).\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
                                "```python\nif a < b:\n    pass\n```\n\n$$x^2$$\n")
    assert toc == [{"id": "section-first-part-s1", "name": "First part"}]
    assert 'href="#ref-2"' in html and "table-wrap" in html and html.count("<math") == 2
    assert "&lt;" in html and "copy-code" in html and "hold" not in html


@pytest.mark.parametrize("attack", [
    "<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "[x](javascript:alert(1))", "[x](data:text/html,<script>1</script>)",
    "<a href='https://a' onclick='x()'>y</a>", "![x](https://evil.example/t.png)", "```\"><script>alert(1)</script>\nx\n```",
    "```output\n</code></pre><script>alert(1)</script>\n```", "\\(\\text{<script>alert(1)</script>}\\)", "zq0hold `<script>`"])
def test_html_is_sanitized(attack):
    html, _ = render_markdown(attack)
    for tag in re.findall(r"<[^>]*>", html):
        assert not re.match(r"<(script|img|iframe|svg)", tag, re.I)
        assert not re.search(r"\son\w+\s*=|(javascript|data):", tag, re.I)


def test_covers_are_deterministic_and_valid(tmp_path):
    for category in ICONS:
        assert cover_svg("a", category) == cover_svg("a", category) != cover_svg("b", category)
        ET.fromstring(cover_svg("a", category))
    write_covers(tmp_path, "a", "A fairly long title that needs to wrap over lines", "Cloud & MLOps")
    assert (tmp_path / "a.png").read_bytes().startswith(b"\x89PNG")


def test_diagram_handles_cycles_and_escapes():
    spec = mock.article()["diagram"]
    spec["nodes"][0]["label"] = "<script>x</script>"
    svg = diagram_svg(spec)
    assert 'class="back"' in svg and "<script" not in svg and svg.count("<rect") == 6


def test_examples_are_not_marked_executed_without_a_sandbox(monkeypatch):
    monkeypatch.setattr(sandbox_runner, "available", lambda: False)
    body, problems = run_examples("```python runnable\nprint(1)\n```\n")
    assert body == "```python\nprint(1)\n```\n" and not problems


def test_executed_examples_show_real_output(monkeypatch):
    monkeypatch.setattr(sandbox_runner, "available", lambda: True)
    monkeypatch.setattr(sandbox_runner, "run_python", lambda code: (True, "1```\n"))
    body, problems = run_examples("```python runnable\nprint(1)\n```\nEnd")
    assert body == "```python executed\nprint(1)\n```\n\n```output\n1'''\n```\nEnd" and not problems
    monkeypatch.setattr(sandbox_runner, "run_python", lambda code: (False, "NameError"))
    assert "NameError" in run_examples("```python runnable\nx\n```")[1][0]


def test_writer_cannot_forge_execution_results():
    assert run_examples("```output\n42\n```")[1] and run_examples("```python executed\nx\n```")[1]


@pytest.mark.skipif(not sandbox_runner.available(), reason="sandbox image not built")
def test_sandbox_isolation(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "canary-secret")
    ok, output = sandbox_runner.run_python(
        "import os, socket\nprint('canary-secret' in str(os.environ), os.getuid())\n"
        "try:\n    socket.create_connection(('1.1.1.1', 443), 3); print('online')\nexcept OSError: print('offline')\n"
        "try:\n    open('/x', 'w'); print('writable')\nexcept OSError: print('readonly')")
    assert ok and output.splitlines() == ["False 65534", "offline", "readonly"]
    assert sandbox_runner.run_python("while True: pass", timeout=5)[0] is False
