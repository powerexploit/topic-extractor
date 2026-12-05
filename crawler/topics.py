"""
Page classification and topic extraction.

Two separate questions:
  1. what *kind* of page is it?  (product, news article, blog post, ...)
     -> rule based, using structured data first, then URL/HTML hints
  2. what is it *about*?         (topics + a broad category)
     -> weighted keyword scoring over title/headings/description/body

Deliberately no ML model here. It's explainable, has zero runtime cost,
and is a reasonable baseline to measure something fancier against later.
"""
import math
import re
from collections import Counter
from urllib.parse import urlparse, unquote

from .stopwords import STOPWORDS

WORD_RE = re.compile(r"[a-z][a-z0-9\-']+")

# how much a word counts depending on where it appears
FIELD_WEIGHTS = {
    "title": 5.0,
    "h1": 4.0,
    "description": 3.0,
    "url": 2.5,
    "headings": 2.0,
    "body": 1.0,
}

CONTENT_FIELDS = {"description", "headings", "body"}

# Broad categories with seed words. Small and hand-picked; good enough to
# bucket pages, and easy to swap for a trained classifier later.
CATEGORIES = {
    "Home & Kitchen": "kitchen toaster appliance cook cooking bake oven blender coffee "
                      "slice bread cookware stainless countertop microwave home furniture",
    "Outdoors & Recreation": "outdoor outdoors camping camp hike hiking trail backpacking tent "
                             "nature climbing paddling park gear adventure campsite wilderness",
    "Technology": "tech technology software ai artificial intelligence developer engineer "
                  "engineers computer data cloud google apple microsoft app digital coding",
    "Jobs & Careers": "job jobs career careers hiring employment workers workforce salary "
                      "layoffs skills employer employees work workplace study survey",
    "Business & Finance": "business market markets stock investors company revenue economy "
                          "finance price prices sales earnings bank",
    "Health & Fitness": "health fitness exercise diet medical doctor wellness nutrition "
                        "workout disease hospital mental",
    "Travel": "travel trip hotel flight destination vacation tourism airport visit",
    "Sports": "game team season player players league coach match score championship",
    "Politics": "election president government congress senate policy vote campaign law",
    "Fashion & Apparel": "shirt dress shoes jacket clothing apparel fashion wear size women men",
    "Electronics": "laptop phone tv camera headphones battery screen usb wireless bluetooth",
    "Food & Recipes": "recipe recipes food ingredients dinner meal flavor sauce chicken",
}
CATEGORY_WORDS = {c: set(w.split()) for c, w in CATEGORIES.items()}


# --------------------------------------------------------------------------
# tokenising

def _norm(word):
    # very light stemming, just enough to merge plurals
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def tokens(text):
    words = WORD_RE.findall((text or "").lower())
    return [_norm(w.strip("-'")) for w in words]


# short words that are real topics, everything else under 3 chars is noise
SHORT_OK = {"ai", "tv", "vr", "ev", "pc", "ux", "ui"}


def _good(word):
    if word in SHORT_OK:
        return True
    return len(word) > 2 and word not in STOPWORDS and not word.isdigit()


def url_words(url):
    path = unquote(urlparse(url).path)
    # amazon-style slugs: /Cuisinart-CPT-122-Compact-2-Slice-Toaster/dp/B009...
    parts = re.split(r"[/\-_.]+", path)
    return " ".join(p for p in parts if p and not re.fullmatch(r"[A-Z0-9]{8,}|\d+", p))


# --------------------------------------------------------------------------
# topics

def _site_words(meta, url):
    """Site/brand name tokens, e.g. 'cnn', 'rei'. They're on every page of
    the site so they say nothing about this particular page."""
    host = (urlparse(url).hostname or "").lower().split(".")
    words = set(tokens(meta.get("open_graph", {}).get("site_name")))
    if len(host) >= 2:
        words.add(_norm(host[-2]))
    return words


def extract_topics(meta, url, limit=10):
    fields = {
        "title": meta.get("title") or "",
        "h1": " ".join(meta.get("headings", {}).get("h1", [])),
        "description": meta.get("description") or "",
        "url": url_words(url),
        "headings": " ".join(meta.get("headings", {}).get("h2", [])
                             + meta.get("headings", {}).get("h3", [])),
        "body": meta.get("body") or "",
    }
    site = _site_words(meta, url)

    def ok(w):
        return _good(w) and w not in site

    # n-grams up to 3 words, only counted when every word is meaningful.
    # (that also means a phrase never spans a stopword: "state of the art"
    # won't become a topic, which is fine for this purpose)
    grams = {1: Counter(), 2: Counter(), 3: Counter()}
    seen = Counter()  # raw occurrence count, independent of field weight
    for field, text in fields.items():
        w = FIELD_WEIGHTS[field]
        toks = tokens(text)
        for n in (1, 2, 3):
            for i in range(len(toks) - n + 1):
                g = toks[i:i + n]
                if all(ok(t) for t in g) and len(set(g)) == n:
                    grams[n][" ".join(g)] += w
                    if field in CONTENT_FIELDS:
                        seen[" ".join(g)] += 1

    if not grams[1]:
        return []

    # Long articles would otherwise drown the title. Squash with log so
    # repetition still helps but with diminishing returns. Phrases have to
    # show up more than once and get a bonus, since "tech jobs" says more
    # than "tech" and "jobs" separately.
    scored = {t: math.log1p(s) for t, s in grams[1].items()}
    # A title repeated in the URL slug would make every 3-word window of it
    # a "phrase", so require real repetition: 2+ times for pairs, 3+ for
    # triples.
    # Only content fields count towards that (title, h1 and URL usually
    # repeat each other). With no content at all (blocked page) we take
    # what the URL gives us.
    has_content = bool(fields["body"].strip())
    for n, bonus, min_seen in ((2, 1.3, 2), (3, 1.4, 3)):
        for phrase, s in grams[n].items():
            if seen[phrase] >= min_seen or (not has_content and n == 2):
                scored[phrase] = math.log1p(s) * bonus

    ranked = sorted(scored.items(), key=lambda kv: kv[1], reverse=True)

    # Walk down the ranking and skip anything a higher ranked phrase already
    # says ("crumb tray" after "removable crumb tray"), or the same words in
    # a different order.
    picked = []
    for term, score in ranked:
        words = term.split()
        dup = False
        for p, _ in picked:
            pw = p.split()
            if set(words) == set(pw) or (len(pw) > len(words) and f" {term} " in f" {p} "):
                dup = True
                break
        if dup:
            continue
        picked.append((term, score))
        if len(picked) >= limit:
            break

    top = picked[0][1]
    return [{"topic": t, "score": round(s / top, 3)} for t, s in picked]


def categorize(topics, meta):
    words = set()
    for t in topics:
        words.update(t["topic"].split())
    words.update(tokens(meta.get("title")))
    words.update(tokens(meta.get("description")))

    scores = {c: len(words & seeds) for c, seeds in CATEGORY_WORDS.items()}
    ranked = sorted(((c, s) for c, s in scores.items() if s > 0),
                    key=lambda kv: kv[1], reverse=True)
    return [c for c, _ in ranked[:3]]


# --------------------------------------------------------------------------
# page type

DATE_IN_PATH = re.compile(r"/(19|20)\d{2}/\d{1,2}/\d{1,2}/")
PRICE_RE = re.compile(r"[$€£]\s?\d+[.,]\d{2}")


def classify_page(meta, url, html=""):
    """Returns (page_type, confidence, signals)."""
    signals = []
    types = {t.lower() for t in meta.get("schema_types", [])}
    og_type = (meta.get("open_graph", {}).get("type") or "").lower()
    p = urlparse(url)
    path = p.path.lower()
    host = (p.hostname or "").lower()
    body = (meta.get("body") or "").lower()

    votes = Counter()

    if "product" in types:
        votes["product"] += 3; signals.append("schema.org Product")
    if og_type.startswith("product"):
        votes["product"] += 2; signals.append(f"og:type={og_type}")
    if re.search(r"/(dp|gp/product|product|products|p|ip)/", path):
        votes["product"] += 2; signals.append("product-style URL")
    if "add to cart" in html.lower() or "add to basket" in html.lower():
        votes["product"] += 1; signals.append("add-to-cart button")
    if PRICE_RE.search(body[:3000]):
        votes["product"] += 1; signals.append("price in content")

    if types & {"newsarticle", "reportagenewsarticle"}:
        votes["news_article"] += 3; signals.append("schema.org NewsArticle")
    if DATE_IN_PATH.search(path):
        votes["news_article"] += 2; signals.append("date in URL path")

    if "blogposting" in types:
        votes["blog_post"] += 3; signals.append("schema.org BlogPosting")
    if host.startswith("blog.") or "/blog" in path:
        votes["blog_post"] += 2; signals.append("blog in URL")

    if og_type == "article" or "article" in types:
        votes["article"] += 1; signals.append("og:type/schema article")
        # an "article" on a news or blog site is that kind of article
        for k in ("news_article", "blog_post"):
            if votes[k]:
                votes[k] += 1

    if path in ("", "/"):
        votes["homepage"] += 3; signals.append("root path")

    if not votes:
        if meta.get("word_count", 0) > 400:
            return "article", 0.3, ["long text, no other signals"]
        return "other", 0.2, []

    kind, score = votes.most_common(1)[0]
    total = sum(votes.values())
    return kind, round(score / total, 2), signals
