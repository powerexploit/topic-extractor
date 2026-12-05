"""
Fetching pages safely.

The crawler takes arbitrary URLs from users, so it is basically an SSRF
machine if we're not careful. Every hop (including redirects) gets resolved
and checked against private/reserved ranges before we connect.
"""
import ipaddress
import os
import re
import socket
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import requests

MAX_BYTES = 15 * 1024 * 1024  # cnn article pages are ~6MB of inline JS
MAX_REDIRECTS = 5
META_CHARSET = re.compile(rb'<meta[^>]+charset=["\']?([\w-]+)', re.I)
TIMEOUT = (5, 10)  # connect, read

# Plain browser-ish headers. Some sites (amazon) serve a captcha to anything
# that looks like a script no matter what, we don't try to get around that.
HEADERS = {
    "User-Agent": os.getenv("CRAWLER_USER_AGENT", (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )),
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


class FetchError(Exception):
    pass


class FetchTimeout(FetchError):
    """Site didn't answer in time. Bot-protected sites often do this on
    purpose (tarpit) instead of returning a 403."""


class BlockedURL(FetchError):
    """URL points somewhere we refuse to go (private IP, bad scheme...)."""


@dataclass
class FetchResult:
    url: str            # what was asked for
    final_url: str      # after redirects
    status_code: int
    headers: dict
    html: str
    elapsed_ms: int
    redirects: list = field(default_factory=list)


def _check_host(host: str) -> None:
    if not host:
        raise BlockedURL("missing host")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise FetchError(f"could not resolve {host}")

    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            raise BlockedURL(f"{host} resolves to non-public address {ip}")


def validate_url(url: str) -> str:
    url = url.strip()
    if "://" not in url:
        url = "http://" + url
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        raise BlockedURL(f"scheme not allowed: {p.scheme}")
    if p.username or p.password:
        raise BlockedURL("credentials in URL not allowed")
    if p.port and p.port not in (80, 443, 8080, 8443):
        raise BlockedURL(f"port not allowed: {p.port}")
    _check_host(p.hostname)
    return url


def fetch(url: str, session: requests.Session | None = None) -> FetchResult:
    """
    Fetch a URL, following redirects by hand so each Location gets
    re-validated. Note there's still a small DNS-rebinding window between
    our check and requests' own lookup; in production the egress proxy /
    VPC firewall should be the real control, this is defence in depth.
    """
    s = session or requests.Session()
    original = url
    current = validate_url(url)
    hops = []

    for _ in range(MAX_REDIRECTS + 1):
        try:
            resp = s.get(current, headers=HEADERS, timeout=TIMEOUT,
                         allow_redirects=False, stream=True)
        except requests.Timeout:
            raise FetchTimeout(f"timed out fetching {current}")
        except requests.RequestException as e:
            raise FetchError(f"request failed: {e.__class__.__name__}: {e}")

        if resp.is_redirect:
            nxt = urljoin(current, resp.headers.get("Location", ""))
            resp.close()
            hops.append(nxt)
            current = validate_url(nxt)
            continue

        ctype = resp.headers.get("Content-Type", "")
        if ctype and "html" not in ctype and "xml" not in ctype:
            resp.close()
            raise FetchError(f"not an HTML page (Content-Type: {ctype})")

        body = bytearray()
        for chunk in resp.iter_content(64 * 1024):
            body += chunk
            if len(body) > MAX_BYTES:
                resp.close()
                raise FetchError("page larger than 15MB, giving up")

        encoding = resp.encoding
        if not encoding or encoding.lower() == "iso-8859-1":
            # requests defaults to latin-1 when no charset is sent, which
            # mangles most modern pages. Check <meta charset> instead of
            # resp.apparent_encoding - that one scans the whole body and
            # takes seconds on a 6MB page.
            m = META_CHARSET.search(bytes(body[:4096]))
            encoding = m.group(1).decode() if m else "utf-8"
        try:
            "".encode(encoding)
        except LookupError:
            encoding = "utf-8"

        return FetchResult(
            url=original,
            final_url=current,
            status_code=resp.status_code,
            headers={k.lower(): v for k, v in resp.headers.items()},
            html=bytes(body).decode(encoding, errors="replace"),
            elapsed_ms=int(resp.elapsed.total_seconds() * 1000),
            redirects=hops,
        )

    raise FetchError("too many redirects")
