"""
Pull metadata and the main body text out of an HTML page.
"""
import json
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

# tags that never contain article text
JUNK_TAGS = ["script", "style", "noscript", "svg", "iframe", "form",
             "nav", "footer", "header", "aside", "button", "template"]

# class/id fragments that usually mean boilerplate
JUNK_PATTERN = re.compile(
    r"(cookie|consent|newsletter|subscribe|social|share|related|promo|"
    r"advert|banner|sidebar|breadcrumb|comment|footer|nav|menu|modal|popup)",
    re.I,
)

BODY_TEXT_LIMIT = 20000  # chars we keep in the response


def _meta(soup, *, name=None, prop=None):
    if name:
        tag = soup.find("meta", attrs={"name": re.compile(f"^{re.escape(name)}$", re.I)})
    else:
        tag = soup.find("meta", attrs={"property": re.compile(f"^{re.escape(prop)}$", re.I)})
    if tag and tag.get("content"):
        return tag["content"].strip()
    return None


def _clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _json_ld(soup):
    out = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        # can be a dict, a list, or a dict with @graph
        if isinstance(data, dict) and "@graph" in data:
            data = data["@graph"]
        if isinstance(data, dict):
            data = [data]
        if isinstance(data, list):
            out.extend(d for d in data if isinstance(d, dict))
    return out


def _ld_types(items):
    types = []
    for it in items:
        t = it.get("@type")
        if isinstance(t, list):
            types.extend(t)
        elif t:
            types.append(t)
    return types


def _main_text(soup):
    """
    Cheap content extraction: drop obvious junk, then prefer <article> or
    <main>, otherwise take the element with the most paragraph text.
    Not as good as readability/trafilatura but no extra deps and easy to
    reason about.
    """
    for t in soup(JUNK_TAGS):
        t.decompose()
    for t in soup.find_all(attrs={"class": JUNK_PATTERN}):
        if t.name not in ("body", "html", "main", "article"):
            t.decompose()

    container = soup.find("article") or soup.find("main") or soup.find(attrs={"role": "main"})
    if container is None:
        best, best_len = None, 0
        for div in soup.find_all(["div", "section"]):
            n = sum(len(p.get_text()) for p in div.find_all("p", recursive=False))
            if n > best_len:
                best, best_len = div, n
        container = best or soup.body or soup

    paras = [_clean(p.get_text(" ")) for p in container.find_all(["p", "li", "h2", "h3"])]
    paras = [p for p in paras if len(p) > 30]
    text = "\n".join(paras) if paras else _clean(container.get_text(" "))
    return text


def extract(html: str, base_url: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    ld = _json_ld(soup)

    title = _clean(soup.title.get_text()) if soup.title else None
    canonical = soup.find("link", rel=lambda v: v and "canonical" in v)
    html_tag = soup.find("html")

    host = urlparse(base_url).hostname or ""
    internal = external = 0
    for a in soup.find_all("a", href=True):
        h = urlparse(urljoin(base_url, a["href"])).hostname
        if not h:
            continue
        if h == host or h.endswith("." + host):
            internal += 1
        else:
            external += 1

    headings = {
        lvl: [_clean(h.get_text(" ")) for h in soup.find_all(lvl) if _clean(h.get_text())][:20]
        for lvl in ("h1", "h2", "h3")
    }

    meta = {
        "title": title,
        "description": _meta(soup, name="description") or _meta(soup, prop="og:description"),
        "keywords": _meta(soup, name="keywords"),
        "canonical": urljoin(base_url, canonical["href"]) if canonical and canonical.get("href") else None,
        "robots": _meta(soup, name="robots"),
        "language": html_tag.get("lang") if html_tag else None,
        "author": _meta(soup, name="author"),
        "published": (_meta(soup, prop="article:published_time")
                      or _meta(soup, name="pubdate")
                      or next((i.get("datePublished") for i in ld if i.get("datePublished")), None)),
        "open_graph": {
            k: _meta(soup, prop=f"og:{k}")
            for k in ("title", "type", "site_name", "image", "url")
            if _meta(soup, prop=f"og:{k}")
        },
        "twitter": {
            k: _meta(soup, name=f"twitter:{k}")
            for k in ("card", "title", "description", "site")
            if _meta(soup, name=f"twitter:{k}")
        },
        "headings": headings,
        "schema_types": sorted(set(_ld_types(ld))),
        "links": {"internal": internal, "external": external},
        "images": len(soup.find_all("img")),
    }

    # needs to run last, it mutates the soup
    body = _main_text(soup)
    meta["word_count"] = len(body.split())
    meta["body"] = body[:BODY_TEXT_LIMIT]
    meta["_json_ld"] = ld  # used by the classifier, stripped before returning
    return meta
