"""
Ties fetch -> extract -> classify together and produces the API response.
"""
import time
from datetime import datetime, timezone

from .extract import extract
from .fetch import BlockedURL, FetchError, FetchTimeout, fetch
from .topics import categorize, classify_page, extract_topics, url_words

# What anti-bot / captcha interstitials tend to contain. We detect these
# and report them; we don't try to solve or bypass them.
BOT_WALL_MARKERS = [
    "api-services-support@amazon.com",
    "to discuss automated access to amazon data",
    "enter the characters you see below",
    "captcha",
    "are you a robot",
    "verify you are human",
    "access denied",
    "cf-chl-",  # cloudflare challenge
]


def _looks_blocked(status, html):
    if status in (403, 429, 503):
        return True
    # Only trust the markers on small pages. Real pages often load
    # recaptcha somewhere, a challenge page is usually just a few KB.
    if len(html) > 60000:
        return False
    low = html.lower()
    return any(m in low for m in BOT_WALL_MARKERS)


def _url_only(url):
    """
    When we can't get real content we can still say *something* from the
    URL. For e-commerce and blog slugs that's surprisingly informative.
    """
    slug = url_words(url)
    meta = {"title": None, "description": None, "headings": {}, "body": "",
            "schema_types": [], "open_graph": {}, "word_count": 0}
    topics = extract_topics({"title": slug}, url)
    page_type, conf, signals = classify_page(meta, url)
    return meta, topics, {
        "page_type": page_type,
        "confidence": conf,
        "signals": signals + ["url only"],
        "categories": categorize(topics, {"title": slug}),
    }


def crawl(url: str, include_body: bool = True) -> dict:
    started = time.monotonic()
    out = {
        "url": url,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "ok",
    }

    def done():
        out["total_ms"] = int((time.monotonic() - started) * 1000)
        return out

    try:
        res = fetch(url)
    except BlockedURL as e:
        out.update(status="rejected", error=str(e))
        return done()
    except FetchTimeout as e:
        meta, topics, cls = _url_only(url)
        out.update(status="timeout", error=str(e),
                   note="no response in time (often a bot-protection tarpit); "
                        "topics are derived from the URL only",
                   classification=cls, topics=topics, metadata=meta)
        return done()
    except FetchError as e:
        out.update(status="error", error=str(e))
        return done()

    out["final_url"] = res.final_url
    out["http_status"] = res.status_code
    out["fetch_ms"] = res.elapsed_ms
    if res.redirects:
        out["redirects"] = res.redirects

    if _looks_blocked(res.status_code, res.html):
        meta, topics, cls = _url_only(res.final_url)
        out.update(status="blocked",
                   note="site returned an anti-bot or error page; topics are "
                        "derived from the URL only",
                   classification=cls, topics=topics, metadata=meta)
        return done()

    if res.status_code >= 400:
        out["status"] = "http_error"
        return done()

    meta = extract(res.html, res.final_url)
    topics = extract_topics(meta, res.final_url)
    page_type, conf, signals = classify_page(meta, res.final_url, res.html)

    out["classification"] = {
        "page_type": page_type,
        "confidence": conf,
        "signals": signals,
        "categories": categorize(topics, meta),
    }
    out["topics"] = topics

    meta.pop("_json_ld", None)
    if not include_body:
        meta.pop("body", None)
    out["metadata"] = meta
    return done()
