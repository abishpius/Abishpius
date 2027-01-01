"""Scheduling, daily limits, publication to a local Git remote, and recovery."""
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime

import pytest

from automation import local, publisher
from automation.common import ROOT

NESTED = pytest.mark.skipif(bool(os.environ.get("BLOG_NESTED_TEST")), reason="already inside a publication")


@pytest.mark.parametrize("when,ok", [
    ("2027-01-01 19:00", True), ("2027-01-01 21:59", True), ("2027-01-01 22:00", False), ("2027-01-01 18:59", False),
    ("2027-01-01 12:00", False), ("2027-01-02 19:30", False), ("2027-01-04 20:00", True), ("2027-07-07 19:00", True)])
def test_publication_window(when, ok):
    assert local.in_window(datetime.fromisoformat(when)) is ok


def test_only_one_run_at_a_time():
    with local.lock():
        code = "from automation import local\ntry:\n    with local.lock(): print('ran')\nexcept local.Busy: print('busy')"
        other = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert other.stdout.strip() == "busy"
    with local.lock():
        pass


def test_waiting_for_the_live_site(monkeypatch):
    pages = [False, False, True]
    monkeypatch.setattr(publisher, "is_live", lambda *a: pages.pop(0))
    monkeypatch.setattr(publisher.time, "sleep", lambda s: None)
    assert publisher.wait_until_live("t", "u", 1) and not pages
    monkeypatch.setattr(publisher, "is_live", lambda *a: False)
    assert not publisher.wait_until_live("t", "u", 0)


DRIVER = '''
import json, os, pathlib, sys
from automation import common, local, publisher
counter = pathlib.Path(sys.argv[1]) / "created"
out = common.OUT
def create():
    counter.write_text(counter.read_text() + "x" if counter.exists() else "x")
    out.mkdir(parents=True, exist_ok=True)
    (out / "bundle.json").write_text((pathlib.Path(sys.argv[1]) / "bundle.json").read_text())
    return {"status": "ready"}
local.in_window = lambda now=None: os.environ["WINDOW"] == "1"
publisher.is_live = lambda title, url: os.environ["LIVE"] == "1"
publisher.time.sleep = lambda s: None
common.settings()["publishing"]["verify_minutes"] = 0
common.setup_logging()
with local.lock():
    sys.exit(local.publish_run(create, out, sys.argv[2], scheduled=True))
'''


@NESTED
def test_publication_and_recovery(tmp_path, bundle):
    remote, work, box, states = (tmp_path / n for n in ("remote.git", "work copy", "box", "state"))

    def git(folder, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=folder,
                              check=True, capture_output=True, text=True).stdout.strip()

    ignore = shutil.ignore_patterns(".git", "out", "_site", ".cache", "__pycache__", ".pytest_cache", "venv", ".venv")
    shutil.copytree(ROOT, work, ignore=ignore)
    box.mkdir()
    config = work / "automation" / "config" / "settings.yaml"
    config.write_text(config.read_text(encoding="utf-8").replace("https://github.com/abishpius/Abishpius", remote.as_posix().removesuffix(".git")),
                      encoding="utf-8")
    git(tmp_path, "init", "-q", "--bare", "-b", "master", str(remote))
    git(work, "init", "-q", "-b", "master")
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("core.autocrlf", "false")):
        git(work, "config", key, value)
    git(work, "add", "-A")
    git(work, "commit", "-qm", "start")
    git(work, "remote", "add", "origin", remote.as_posix())
    git(work, "push", "-q", "origin", "master")
    bundle["topic"]["id"] = "e2e" + "0" * 9

    def run(run_id, live=True, window=True, body=None):
        (box / "bundle.json").write_text(json.dumps({**bundle, "body": body or bundle["body"]}))
        env = {**os.environ, "BLOG_NESTED_TEST": "1", "BLOG_STATE_DIR": str(states), "PYTHONPATH": str(work),
               "LIVE": str(int(live)), "WINDOW": str(int(window))}
        return subprocess.run([sys.executable, "-c", DRIVER, str(box), run_id], cwd=work, env=env, capture_output=True, text=True)

    record = lambda: json.loads((states / "state.json").read_text(encoding="utf-8"))
    change = lambda **k: (states / "state.json").write_text(json.dumps({**record(), **k}))
    created = lambda: len((box / "created").read_text()) if (box / "created").exists() else 0
    subjects = lambda: git(remote, "log", "--format=%s", "master").splitlines()

    # Outside the window nothing happens, and files this program did not create are left alone.
    assert run("0", window=False).returncode == 0 and record()["last_run"]["outcome"] == "skipped"
    (work / "notes.txt").write_text("mine")
    assert run("1").returncode == 1 and "unexpected changes" in record()["last_failure"]["reason"]
    assert (work / "notes.txt").read_text() == "mine" and created() == 0
    (work / "notes.txt").unlink()
    (work / "local.txt").write_text("mine")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "my commit")
    assert run("1").returncode == 1 and "not pushed" in record()["last_failure"]["reason"]
    assert git(work, "log", "-1", "--format=%s") == "my commit"
    git(work, "reset", "-q", "--hard", "HEAD~1")

    # An invalid article is dropped, and the later starts the same evening do nothing.
    assert run("2", body="Too short").returncode == 1 and "validation" in record()["last_failure"]["reason"]
    assert run("3").returncode == 0 and created() == 1 and subjects() == ["start"] and git(work, "status", "--porcelain") == ""
    change(last_run=None)

    # A refused push keeps the approved article, so the next start publishes it without writing a new one.
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", newline="\n")
    hook.chmod(0o755)
    failed = run("4")
    assert failed.returncode == 1 and "push failed" in record()["last_failure"]["reason"], failed.stderr
    assert git(work, "status", "--porcelain") == "" and git(work, "rev-parse", "HEAD") == git(work, "rev-parse", "origin/master")
    hook.unlink()
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(remote), str(other))
    (other / "note.txt").write_text("hello")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "unrelated change")
    git(other, "push", "-q", "origin", "master")
    late = run("5", live=False)
    assert late.returncode == 1 and record()["last_run"]["outcome"] == "unverified", late.stderr
    title = f"blog: publish {bundle['article']['title']}"
    assert subjects() == [title, "unrelated change", "start"] and created() == 2
    slug = "speculative-decoding-when-spare-compute-buys-lower-latency"
    files = git(remote, "ls-tree", "-r", "--name-only", "master").splitlines()
    assert {f"blog/{slug}/index.html", f"assets/blog/covers/{slug}.png", "note.txt"} <= set(files)
    changed = git(remote, "show", "--name-only", "--format=", "master").splitlines()
    assert publisher.unapproved(changed) == []
    assert abs(int(git(remote, "log", "-1", "--format=%ct", "master")) - time.time()) < 600

    # The website was slow: the next start only checks again. After that there is nothing to do.
    assert run("6").returncode == 0 and record()["last_run"]["outcome"] == "published" and not record()["unverified"]
    assert record()["last_article"]["url"].endswith(f"/blog/{slug}/")
    assert run("7").returncode == 0 and created() == 2 and len(subjects()) == 3
    # The run was cut off right after the push: the article is found in the history and verified.
    change(last_run=None, last_article=None)
    assert run("8").returncode == 0 and record()["last_article"]["url"].endswith(f"/blog/{slug}/") and len(subjects()) == 3

    # A crash halfway leaves files or a commit behind. Both are recognised as ours and removed.
    (work / "content" / "posts" / "half.md").write_text("half")
    change(last_run=None, publishing={"repo": str(work), "commit": None})
    assert run("9").returncode == 0 and not (work / "content" / "posts" / "half.md").exists()
    (work / "content" / "posts" / "half.md").write_text("half")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "blog: publish half")
    change(last_run=None, publishing={"repo": str(work), "commit": git(work, "rev-parse", "HEAD")})
    assert run("10").returncode == 0 and len(subjects()) == 3
    assert git(work, "rev-parse", "HEAD") == git(remote, "rev-parse", "master")


@NESTED
@pytest.mark.skipif(sys.platform != "win32" or bool(os.environ.get("CI")), reason="needs Windows Task Scheduler")
def test_scheduled_task_lifecycle(tmp_path):
    name = f"AbishPius-AutoBlog-Test-{uuid.uuid4().hex[:8]}"
    folder = tmp_path / "folder with space"
    folder.mkdir()

    def script(file, *args):
        done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "scripts" / file), "-TaskName", name, *args],
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    query = lambda *args: subprocess.run(["schtasks", "/query", *args], capture_output=True, text=True).stdout
    install = lambda: script("install-schedule.ps1", "-WorkingDirectory", str(folder), "-Program", sys.executable)
    others = lambda: sorted(line.split(",")[0] for line in query("/fo", "csv", "/nh").splitlines() if name not in line)
    before = others()
    try:
        install()
        install()
        assert query("/fo", "csv", "/nh").count(f'"\\{name}"') == 3  # one task, listed once per trigger
        root = ET.fromstring(query("/tn", name, "/xml"))
        text = lambda tag: [e.text for e in root.iter(f"{{http://schemas.microsoft.com/windows/2004/02/mit/task}}{tag}")]
        assert [t[11:] for t in text("StartBoundary")] == ["19:00:00", "19:30:00", "20:00:00"]  # no offset, so it follows DST
        days = [[d.tag.split("}")[1] for d in e] for e in root.iter() if e.tag.endswith("DaysOfWeek")]
        assert all(sorted(d) == ["Friday", "Monday", "Wednesday"] for d in days) and len(days) == 3
        assert text("LogonType") == ["InteractiveToken"] and "HighestAvailable" not in text("RunLevel")
        assert text("MultipleInstancesPolicy") == ["IgnoreNew"] and text("ExecutionTimeLimit") == ["PT1H"]
        assert text("DisallowStartIfOnBatteries") == text("StopIfGoingOnBatteries") == ["false"]
        assert "true" not in text("WakeToRun") + text("StartWhenAvailable")
        assert text("Command") == [sys.executable] and text("WorkingDirectory") == [str(folder)]
        script("pause-schedule.ps1")
        assert "false" in [e.text for e in ET.fromstring(query("/tn", name, "/xml")).iter() if e.tag.endswith("}Enabled")]
        script("resume-schedule.ps1")
    finally:
        script("uninstall-schedule.ps1")
    assert name not in query("/fo", "csv", "/nh") and others() == before
