"""HTTP GET for untrusted URLs.

Every hop is resolved once, checked to be a public address, and then connected to by
that exact IP (so DNS cannot change between check and use). Redirects are re-checked.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import random
import socket
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import certifi
import urllib3

from .common import STATE, host_matches, log, settings, source_config

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; BlogResearchBot/1.0)",
    "Accept": "text/html,application/xhtml+xml,application/xml,application/json;q=0.9,*/*;q=0.5",
}
CACHE = STATE / "cache" / "http"


class FetchError(Exception):
    pass


class BlockedURL(FetchError):
    pass


@dataclass
class Response:
    url: str
    content: bytes
    content_type: str = ""

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")


def public_ip(host: str, port: int) -> str:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise FetchError(f"cannot resolve {host}") from exc
    addresses = [info[4][0] for info in infos]
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise BlockedURL(f"{host} resolves to non-public address {ip}")
    return next((a for a in addresses if ":" not in a), addresses[0])


def _request(url: str, timeout: float, max_bytes: int):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BlockedURL(f"unsupported URL: {url[:120]}")
    if parts.username or parts.password:
        raise BlockedURL("credentials in URL")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise BlockedURL("invalid port") from exc
    if port not in (80, 443):
        raise BlockedURL(f"port {port} not allowed")
    host = parts.hostname.encode("idna").decode() if not parts.hostname.isascii() else parts.hostname
    ip = public_ip(host, port)
    limits = {"timeout": urllib3.Timeout(connect=min(timeout, 10), read=timeout), "retries": False}
    if parts.scheme == "https":
        pool = urllib3.HTTPSConnectionPool(ip, port, server_hostname=host, assert_hostname=host,
                                           cert_reqs="CERT_REQUIRED", ca_certs=certifi.where(), **limits)
    else:
        pool = urllib3.HTTPConnectionPool(ip, port, **limits)
    target = urllib3.util.parse_url(url).request_uri
    with pool:
        response = pool.urlopen("GET", target, headers={**HEADERS, "Host": host,
                                "Accept-Encoding": "gzip, deflate"}, redirect=False, preload_content=False)
        try:
            body, deadline = bytearray(), time.monotonic() + timeout * 2
            if response.status < 300:
                for chunk in response.stream(65536, decode_content=True):
                    body += chunk
                    if len(body) > max_bytes:
                        raise FetchError(f"response larger than {max_bytes} bytes")
                    if time.monotonic() > deadline:
                        raise FetchError("response too slow")
            return response.status, response.headers, bytes(body)
        finally:
            response.close()


def fetch(url: str, *, cache: bool = False) -> Response:
    """GET a public URL. Raises FetchError; retries 429, 5xx and connection errors with backoff."""
    cfg = settings()["research"]
    path = CACHE / hashlib.sha256(url.encode()).hexdigest()
    if cache and path.exists() and time.time() - path.stat().st_mtime < cfg["cache_hours"] * 3600:
        head, _, body = path.read_bytes().partition(b"\n")
        meta = json.loads(head)
        return Response(meta["url"], body, meta["type"])
    current, redirects, attempt = url, 0, 0
    while True:
        if host_matches(current, source_config()["blocked_domains"]) and "reddit.com/r/" not in current:
            raise BlockedURL(f"domain not used as a source: {current[:120]}")
        retry_after = None
        try:
            status, headers, body = _request(current, cfg["http_timeout_seconds"], cfg["max_response_bytes"])
        except (urllib3.exceptions.HTTPError, OSError) as exc:
            status, error = 0, f"{type(exc).__name__} for {current[:120]}"
        else:
            error = f"HTTP {status} for {current[:120]}"
            if 200 <= status < 300:
                result = Response(current, body, headers.get("Content-Type", ""))
                if cache:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    meta = json.dumps({"url": current, "type": result.content_type}).encode()
                    path.write_bytes(meta + b"\n" + body)
                return result
            if status in (301, 302, 303, 307, 308) and headers.get("Location"):
                redirects += 1
                if redirects > 5:
                    raise FetchError("too many redirects")
                current = urljoin(current, headers["Location"])
                continue
            retry_after = headers.get("Retry-After")
        if attempt >= cfg["http_retries"] or (status and status != 429 and status < 500):
            raise FetchError(error)
        delay = 2 ** attempt + random.random()
        if retry_after and retry_after.isdigit():
            delay = max(delay, int(retry_after))
        if delay > 20:
            raise FetchError(f"{error} (asked to wait {delay:.0f}s)")
        log.info("retrying after %s", error)
        time.sleep(delay)
        attempt += 1
