# Page metadata & topic crawler

Give it a URL, get back the page's metadata (title, description, headings,
canonical, OG tags, schema.org types, body text...), what kind of page it is
(product / news article / blog post / ...) and a ranked list of topics.

Part 2 and 3 (design for billions of URLs, PoC plan) are in [`docs/`](docs/).

## Running it

```
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# CLI
python -m crawler "https://www.cnn.com/2025/09/23/tech/google-study-90-percent-tech-jobs-ai"
python -m crawler --no-body <url> <url> ...

# API
uvicorn app:app --port 8080
curl "localhost:8080/crawl?url=https://example.com&body=false"
curl -X POST localhost:8080/crawl -H 'content-type: application/json' \
     -d '{"urls": ["https://example.com", "https://www.cnn.com"], "body": false}'

# tests (offline)
pip install pytest && pytest -q
```

Open http://localhost:8080 for a small web UI (paste a URL, see topics,
page type, metadata and headings). Endpoints: `GET /crawl?url=`, `POST /crawl`
(up to 10 URLs), `GET /healthz`, and `/docs` for the auto-generated OpenAPI page.

## Deploying (GCP Cloud Run)

```
gcloud run deploy page-crawler --source . --region asia-south1 \
    --allow-unauthenticated --memory 512Mi --max-instances 3
```

Cloud Run builds the Dockerfile, gives you an HTTPS URL, and scales to zero
when idle, so a demo costs basically nothing. `--max-instances` keeps a
runaway client from turning into a big bill.

Live demo: `<add URL after deploying>`

## How it works

```
crawler/
  fetch.py      URL validation + SSRF guard, fetch with limits, manual redirects
  extract.py    metadata + main-content extraction (BeautifulSoup/lxml)
  topics.py     page-type classification, topic scoring, broad category
  stopwords.py  english + "web boilerplate" stopwords
  core.py       glues it together, handles blocked/timeout pages
app.py          FastAPI wrapper + security headers
static/         web UI (plain HTML/CSS/JS, no frameworks or CDNs)
```

**Extraction.** Standard meta tags, Open Graph, Twitter cards and JSON-LD
are read straight from the `<head>`. For the body I strip
script/style/nav/footer and anything whose class looks like boilerplate
(cookie banners, share buttons, "related stories"), then prefer `<article>`
or `<main>` and fall back to whichever block has the most paragraph text.
Simple, but it worked on all the test pages.

**Page type** is a small voting system. Structured data counts the most
(schema.org `Product`, `NewsArticle`, `BlogPosting`), then weaker hints like
`/dp/` in the path, a date in the URL, an add-to-cart button, a `blog.`
subdomain. The response includes which signals fired so the answer can be
checked.

**Topics** are weighted keyword scoring, not ML. A word in the title counts
5x, H1 4x, meta description 3x, URL slug 2.5x, sub-headings 2x, body 1x.
Scores are log-squashed so a long article doesn't drown out its own title.
Two and three word phrases are counted too, but only if they actually repeat
in the content, and they get a bonus over single words. Fragments of a
higher-ranked phrase are dropped, and so is the site's own name (otherwise
"cnn" is the top topic of every CNN page).

I went with this over an embedding model or an LLM because it's free to
run, fast (the parsing is a few ms, the network is the slow part), and every
result can be explained. That matters when the target is billions of pages.
It's also a baseline to measure anything fancier against. See the design doc
for where I'd take it next.

## The three test URLs

Saved outputs are in [`samples/`](samples/).

| URL | Result |
|---|---|
| Amazon toaster | `product`, Home & Kitchen. Topics: removable crumb tray, toaster, shade setting, bread, bagel... |
| CNN article | `news_article`, Technology / Jobs & Careers. Topics: ai, tech, google, worker, google study, job, tech industry, software development... |
| REI blog | **Timed out.** REI sits behind bot protection: a plain client gets a 403, and a browser user-agent just gets held open until it times out. The crawler reports `status: "timeout"` and still returns `blog_post` / Outdoors & Recreation with topics from the URL slug (indoorsy friend, camp, outdoor). |

Amazon also sometimes returns a captcha page instead of the product,
depending on the IP (cloud IPs get it a lot more). That's detected and
reported as `status: "blocked"`, with the same URL fallback.

I didn't try to get around either of these (no captcha solving, TLS
fingerprint spoofing or proxy rotation). For a real product, the answer is
crawling with permission or using official feeds and APIs. More on that in
the design doc.

## Security notes

The service fetches whatever URL it's given, which makes it an SSRF risk by
default. What's in place:

- only `http`/`https`, no credentials in the URL, only ports 80/443/8080/8443
- the hostname is resolved and rejected if *any* address is private,
  loopback, link-local (`169.254.169.254` cloud metadata), reserved or multicast.
  That also catches tricks like `http://2130706433/` (= 127.0.0.1)
- redirects are followed manually and every hop is re-checked, so a public URL
  can't 302 you into the internal network
- 15 MB response cap, connect/read timeouts, non-HTML content types refused
- batch endpoint capped at 10 URLs, URL length capped at 2048
- container runs as a non-root user
- the web UI only writes crawled text with `textContent` (a crawled page
  title like `<img onerror=...>` can't run script), and is served with a
  strict Content-Security-Policy, `X-Frame-Options: DENY` and `nosniff`

Known gap: there's a small DNS-rebinding window between my DNS check and the
connection requests makes. In production the real control should be at the
network layer (egress proxy or VPC firewall that blocks private ranges), with
this code as a second layer.

## Limitations

- No JavaScript rendering. Pages that build their content client-side will
  come back thin. A headless browser pool would fix that but costs 10-50x more
  per page, so I'd only route pages there when the static HTML is clearly empty.
- English only for topics (stopwords, plural stripping).
- The category list is a hand-written seed list of 12 buckets, good enough
  to sort pages but not a real taxonomy.
- No robots.txt check in the single-URL API. It's on-demand and user
  triggered. The bulk crawler in the design doc does check it.

## AI tools used

<!-- The assignment requires listing these. Edit to match exactly how you used them. -->
- **Claude (Claude Code)** — used as a pair programmer: scaffolding the
  project layout, drafting parts of the extraction and test code, and
  reviewing the SSRF handling. I tested everything against the live URLs
  and changed the topic scoring several times based on what came back.
