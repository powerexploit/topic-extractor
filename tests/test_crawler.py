"""
Offline tests - no network needed. Run with:  pytest -q
"""
import pytest

from crawler import core
from crawler.extract import extract
from crawler.fetch import BlockedURL, FetchResult, validate_url
from crawler.topics import classify_page, extract_topics, url_words

ARTICLE = """
<html lang="en"><head>
<title>How to Pick a Tent for Your First Camping Trip | Outdoor Mag</title>
<meta name="description" content="A beginner's guide to choosing a camping tent.">
<meta property="og:type" content="article">
<meta property="og:site_name" content="Outdoor Mag">
<link rel="canonical" href="/gear/pick-a-tent">
<script type="application/ld+json">{"@type": "BlogPosting", "datePublished": "2024-05-01"}</script>
</head><body>
<nav><a href="/">Home</a><a href="https://facebook.com/x">Facebook</a></nav>
<article>
<h1>How to pick a tent</h1>
<p>Choosing a camping tent is the first real decision for a new camper. A good camping tent keeps you dry.</p>
<p>Backpacking tents are lighter, while car camping tents give you more room for the family.</p>
<h2>Tent capacity</h2>
<p>Tent capacity is listed in people. A two person tent is snug, so most campers size up one.</p>
</article>
<footer>Copyright 2024. Privacy policy. Subscribe to our newsletter.</footer>
<script>var tracking = "camping camping camping";</script>
</body></html>
"""


def test_extract_basic_fields():
    m = extract(ARTICLE, "https://outdoormag.example/gear/pick-a-tent")
    assert m["title"].startswith("How to Pick a Tent")
    assert m["description"] == "A beginner's guide to choosing a camping tent."
    assert m["canonical"] == "https://outdoormag.example/gear/pick-a-tent"
    assert m["language"] == "en"
    assert m["published"] == "2024-05-01"
    assert m["headings"]["h1"] == ["How to pick a tent"]
    assert "BlogPosting" in m["schema_types"]
    assert m["links"] == {"internal": 1, "external": 1}


def test_body_skips_nav_footer_and_scripts():
    body = extract(ARTICLE, "https://outdoormag.example/x")["body"]
    assert "camping tent" in body
    assert "Privacy policy" not in body
    assert "tracking" not in body


def test_topics_for_article():
    m = extract(ARTICLE, "https://outdoormag.example/gear/pick-a-tent")
    topics = [t["topic"] for t in extract_topics(m, "https://outdoormag.example/gear/pick-a-tent")]
    assert any("tent" in t for t in topics[:3])
    # site name shouldn't be a topic
    assert not any("outdoor mag" in t for t in topics)


def test_url_words_amazon_slug():
    url = "http://www.amazon.com/Cuisinart-CPT-122-Compact-2-Slice-Toaster/dp/B009GQ034C/ref=sr_1_1"
    words = url_words(url)
    assert "Toaster" in words and "Cuisinart" in words
    assert "B009GQ034C" not in words


@pytest.mark.parametrize("url,meta,expected", [
    ("https://shop.example/dp/B0001", {"schema_types": ["Product"]}, "product"),
    ("https://news.example/2025/09/23/tech/story", {"schema_types": ["NewsArticle"]}, "news_article"),
    ("https://blog.example/camp/some-post", {"schema_types": []}, "blog_post"),
    ("https://example.com/", {"schema_types": []}, "homepage"),
])
def test_classify_page(url, meta, expected):
    meta.setdefault("open_graph", {})
    assert classify_page(meta, url)[0] == expected


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "gopher://example.com",
    "http://127.0.0.1/",
    "http://localhost/",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.5/",
    "http://[::1]/",
    "http://2130706433/",          # 127.0.0.1 written as an integer
    "http://user:pass@example.com/",
    "http://example.com:6379/",
])
def test_ssrf_guard_rejects(url):
    with pytest.raises(BlockedURL):
        validate_url(url)


def test_captcha_page_falls_back_to_url(monkeypatch):
    captcha = ("<html><head><title>Amazon.com</title></head><body>"
               "Enter the characters you see below. To discuss automated access "
               "to Amazon data please contact api-services-support@amazon.com"
               "</body></html>")
    url = "https://www.amazon.com/Cuisinart-CPT-122-Compact-2-Slice-Toaster/dp/B009GQ034C"

    def fake_fetch(u):
        return FetchResult(url=u, final_url=u, status_code=200, headers={},
                           html=captcha, elapsed_ms=5)

    monkeypatch.setattr(core, "fetch", fake_fetch)
    out = core.crawl(url)
    assert out["status"] == "blocked"
    assert out["classification"]["page_type"] == "product"
    assert any("toaster" in t["topic"] for t in out["topics"])
