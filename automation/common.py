"""Shared configuration, paths, logging and small helpers."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "automation" / "config"
PROMPTS = ROOT / "automation" / "prompts"
POSTS = ROOT / "content" / "posts"
HISTORY = ROOT / "data" / "article_history.json"


def _state_dir() -> Path:
    """Operational files live outside the repository and are never committed."""
    if chosen := os.environ.get("BLOG_STATE_DIR"):
        return Path(chosen).resolve()
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "AbishPiusBlog" if local else ROOT / ".cache" / "state"


STATE = _state_dir()
OUT = STATE / "drafts"
USAGE = STATE / "usage.json"
LOCAL_CONFIG = STATE / "config.json"

log = logging.getLogger("blog")


class ProviderError(Exception):
    """An AI call failed. `kind` says what to do about it.

    temporary: try again later. invalid: the answer was unusable. limit: the plan's usage limit
    is reached. auth: sign in again. billing: the call could cost money, so nothing is generated.
    """

    def __init__(self, message: str, kind: str = "temporary"):
        super().__init__(message)
        self.kind = kind


def run_quiet(command: list[str], **options) -> subprocess.CompletedProcess:
    """subprocess.run with captured output and no console window on Windows."""
    if sys.platform == "win32":
        options.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    return subprocess.run(command, capture_output=True, **options)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "level": record.levelname,
            "module": record.module,
            "message": record.getMessage(),
        }
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


def setup_logging(to_file: bool = False) -> None:
    """Log to the console if there is one, and optionally to a daily file in the state folder."""
    handlers: list[logging.Handler] = [logging.StreamHandler()] if sys.stderr else []
    if to_file:
        folder = STATE / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(folder / f"{now_local():%Y-%m-%d}.log", encoding="utf-8"))
    for handler in handlers:
        handler.setFormatter(JsonFormatter())
    log.handlers = handlers
    log.setLevel(logging.INFO)
    log.propagate = False


@lru_cache
def settings() -> dict:
    cfg = yaml.safe_load((CONFIG / "settings.yaml").read_text(encoding="utf-8"))
    cfg["provider"] = os.environ.get("BLOG_AI_PROVIDER") or cfg["provider"]
    if cfg["provider"] not in cfg["models"]:
        raise ValueError(f"Unknown AI provider {cfg['provider']!r}")
    return cfg


@lru_cache
def source_config() -> dict:
    return yaml.safe_load((CONFIG / "sources.yaml").read_text(encoding="utf-8"))


def prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_local() -> datetime:
    return datetime.now(ZoneInfo(settings()["site"]["timezone"]))


def read_json(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_text(path: Path, text: str) -> None:
    """Write atomically with LF endings so an interrupted run leaves no partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def write_json(path: Path, data) -> None:
    write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def slugify(text: str, limit: int = 70) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    if len(slug) > limit:
        slug = slug[:limit].rsplit("-", 1)[0]
    return slug


def normalize_url(url: str) -> str:
    """Canonical form for comparing URLs: no scheme, www, tracking or arXiv version.

    Fragments are dropped unless they hold a date, as release-note pages use those per entry.
    """
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").removeprefix("www.")
    path = parts.path.rstrip("/")
    if host.endswith("arxiv.org"):
        if arxiv := arxiv_id(url):
            return f"arxiv.org/abs/{arxiv}"
    query = [(k, v) for k, v in parse_qsl(parts.query)
             if not k.lower().startswith("utm_") and k.lower() not in {"ref", "referrer", "source", "fbclid", "gclid"}]
    fragment = parts.fragment if re.search(r"20\d\d", parts.fragment) else ""
    return urlunsplit(("", host, path, urlencode(sorted(query)), fragment)).lstrip("/")


def arxiv_id(text: str) -> str | None:
    match = re.search(r"(?:arxiv\.org/(?:abs|pdf|html)/|arxiv:|huggingface\.co/papers/)(\d{4}\.\d{4,5})", text, re.I)
    return match.group(1) if match else None


def host_matches(url: str, domains: list[str]) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def source_tier(url: str) -> str:
    cfg = source_config()
    if host_matches(url, cfg["primary_domains"]):
        return "primary"
    return "credible" if host_matches(url, cfg["credible_domains"]) else "other"


def source_kind(url: str) -> str:
    if host_matches(url, ["arxiv.org"]):
        return "Preprint, not peer reviewed"
    if host_matches(url, source_config()["peer_reviewed_domains"]):
        return "Peer-reviewed publication"
    if host_matches(url, ["github.com"]):
        return "Repository or release notes"
    return "Official source" if source_tier(url) == "primary" else "Third-party source"
