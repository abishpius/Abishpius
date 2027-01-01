import json
import re
import xml.etree.ElementTree as ET
from urllib.parse import unquote, urljoin, urlsplit

import pytest
import yaml
from bs4 import BeautifulSoup

from automation import build_site
from automation.common import ROOT, settings

BASE = settings()["site"]["url"] + "/"


def pages(out):
    return [p for p in out.rglob("*.html")]


def broken_links(out):
    """Resolve every local link as GitHub Pages would under /Abishpius/."""
    broken = []
    for page in pages(out):
        address = urljoin(BASE, page.relative_to(out).as_posix().removesuffix("index.html"))
        soup = BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser")
        for tag in soup.find_all(["a", "link", "img", "script"]):
            link = tag.get("href") or tag.get("src")
            if not link or link.startswith(("mailto:", "data:")):
                continue
            target = urlsplit(urljoin(address, link))
            if target.netloc != urlsplit(BASE).netloc or (tag.name == "link" and "canonical" in tag.get("rel", [])):
                continue
            if target.path.startswith("/data-science-book"):
                continue  # a different repository on the same domain
            if not target.path.startswith("/Abishpius/"):
                broken.append((page.name, link, "outside base path"))
                continue
            file = out / unquote(target.path.removeprefix("/Abishpius/"))
            file = file / "index.html" if file.is_dir() else file
            if not file.is_file():
                broken.append((str(page), link, "missing"))
            elif target.fragment and not BeautifulSoup(file.read_text(encoding="utf-8"), "html.parser").find(id=unquote(target.fragment)):
                broken.append((str(page), link, "missing anchor"))
    return broken


def test_sample_site_has_no_broken_links(site):
    assert broken_links(site[0]) == []


def test_repository_site_is_current_and_linked(tmp_path):
    assert build_site.outdated() == []
    build_site.build(tmp_path / "s")
    assert broken_links(tmp_path / "s") == []


def test_private_files_are_not_deployed(site):
    names = {p.name for p in site[0].iterdir()}
    assert not names & {"automation", "data", "tests", "templates", "content", "README.md", ".github", ".git", "out"}
    assert {"index.html", "style.css", "script.js", "Abish_Resume_Gen_AI.pdf", "blog", "rss.xml", "robots.txt"} <= names | {"Abish_Resume_Gen_AI.pdf"}


def test_article_page_metadata(site):
    out, posts = site
    page = (out / "blog" / "sample-1" / "index.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(page, "html.parser")
    data = json.loads(soup.find("script", type="application/ld+json").string)
    assert data["@type"] == "BlogPosting" and data["headline"] == posts[1]["title"]
    url = f"{BASE}blog/sample-1/"
    assert soup.find("link", rel="canonical")["href"] == url == data["url"]
    assert soup.find("meta", property="og:image")["content"].endswith("sample-1.png")
    assert soup.find("meta", attrs={"name": "description"})["content"]
    assert len(soup.find_all("h1")) == 1 and all(i.has_attr("alt") for i in soup.find_all("img"))
    assert soup.select_one(".post-nav [rel=prev]")["href"].endswith("sample-0/")
    assert soup.select_one(".post-nav [rel=next]")["href"].endswith("sample-2/")
    assert len(soup.select(".related .blog-card")) == 2 and len(soup.select(".references li")) == 2
    assert "AI assistance" in soup.text and soup.select_one("#copy-url") and soup.select_one(".toc")
    assert "<b>" not in page  # titles are escaped


def test_titles_are_unique(site):
    titles = [BeautifulSoup(p.read_text(encoding="utf-8"), "html.parser").title.string for p in pages(site[0])]
    assert len(titles) == len(set(titles)) == 5


def test_rss_and_sitemap(site):
    out, posts = site
    items = ET.parse(out / "rss.xml").getroot().findall("./channel/item")
    assert [i.findtext("title") for i in items] == [p["title"] for p in posts]
    assert items[0].findtext("link") == f"{BASE}blog/sample-2/" and "-0500" in items[0].findtext("pubDate")
    urls = [e.text for e in ET.parse(out / "sitemap.xml").getroot().iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert urls[:2] == [BASE, f"{BASE}blog/"] and len(urls) == 5
    assert f"Sitemap: {BASE}sitemap.xml" in (out / "robots.txt").read_text()


def test_home_shows_at_most_six_posts(tmp_path, site):
    posts = [{**site[1][0], "slug": f"p{n}"} for n in range(8)]
    build_site.build(tmp_path / "many", posts)
    home = BeautifulSoup((tmp_path / "many" / "index.html").read_text(encoding="utf-8"), "html.parser")
    assert len(home.select("#blog .blog-card")) == 6 and "View All Articles" in home.text
    assert "medium.com" in str(home.select_one("#blog"))
    archive = BeautifulSoup((tmp_path / "many" / "blog" / "index.html").read_text(encoding="utf-8"), "html.parser")
    assert len(archive.select(".blog-card")) == 8


def test_empty_state(tmp_path):
    build_site.build(tmp_path / "empty", [])
    for page in ("index.html", "blog/index.html"):
        text = (tmp_path / "empty" / page).read_text(encoding="utf-8")
        assert "First article coming soon" in text and "blog-card" not in text
    assert broken_links(tmp_path / "empty") == []


def test_build_is_idempotent_and_removes_withdrawn_posts(site):
    out, posts = site
    before = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
    build_site.build(out, posts)
    assert before == {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
    build_site.build(out, posts[1:])
    assert not (out / "blog" / "sample-2").exists() and not (out / "assets/blog/covers/sample-2.svg").exists()


def test_front_matter_validation(bundle):
    from automation.publisher import make_post
    meta, body = make_post(bundle, "ok")
    assert build_site.parse_post(build_site.dump_post(meta, body))["reading_time"] >= 4
    for key, value in (("slug", "../evil"), ("category", "Nope"), ("title", ""), ("date", "soon"), ("sources", [{"url": "javascript:x"}])):
        with pytest.raises(ValueError):
            build_site.parse_post(build_site.dump_post({**meta, key: value}, body))
    with pytest.raises(ValueError):
        build_site.parse_post("no front matter")


def test_workflows():
    load = lambda name: yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))
    flow, deploy = load("publish-blog.yml"), load("deploy-pages.yml")
    triggers = flow[True]  # YAML reads the key `on` as true
    assert triggers["schedule"] == [{"cron": "0 19 * * 1,3,5", "timezone": "America/New_York"}] and "push" not in triggers
    assert flow["concurrency"]["cancel-in-progress"] is False
    # The job that talks to AI and the web cannot write; the job that writes has no AI keys.
    assert flow["jobs"]["generate"]["permissions"] == {"contents": "read"}
    assert "API_KEY" in json.dumps(flow["jobs"]["generate"]) and "API_KEY" not in json.dumps(flow["jobs"]["publish"])
    assert deploy[True]["push"]["branches"] == ["master"]
    for workflow in (flow, deploy):
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                assert "uses" not in step or re.search(r"@[0-9a-f]{40}$", step["uses"])
                assert "inputs." not in step.get("run", "")  # user input reaches the shell only through env
