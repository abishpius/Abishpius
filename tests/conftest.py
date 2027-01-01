import os
import tempfile

# Keep tests away from the real state folder. Must be set before automation is imported.
os.environ["BLOG_STATE_DIR"] = tempfile.mkdtemp(prefix="blog-tests-")
os.environ.pop("BLOG_AI_PROVIDER", None)

import pytest

from automation import build_site, common, mock, publisher
from automation.budget import Budget


@pytest.fixture
def budget():
    return Budget()


@pytest.fixture
def evidence():
    return [{"id": f"S{n}", **mock.fake_source(url)} for n, url in enumerate(mock.PAGES, 1)]


@pytest.fixture
def bundle(evidence):
    article = mock.article()
    return {"article": article, "body": article["body_markdown"], "review": {**mock.verdict(), "overall": 88.8},
            "sources": publisher.describe_sources(evidence), "trigger": "schedule",
            "topic": {"id": "abc123abc123", "title": "t", "url": evidence[0]["url"], "deep_dive": False}}


@pytest.fixture
def site(tmp_path, bundle):
    """A complete website containing three sample articles."""
    posts = []
    for n in range(3):
        meta, body = publisher.make_post(bundle, f"sample-{n}")
        meta.update(title=f"Sample article {n} <b>&amp;</b>", date=f"2027-01-0{n + 1}", published_at=f"2027-01-0{n + 1}T19:00:00-05:00")
        posts.insert(0, build_site.parse_post(build_site.dump_post(meta, body)))
    out = tmp_path / "_site"
    build_site.build(out, posts)
    return out, posts
