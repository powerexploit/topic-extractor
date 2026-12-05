# Page Topic Crawler

A web crawler and API that takes a URL, extracts the page's metadata, classifies the page type and returns a ranked list of relevant topics.

**Live demo:** `[https://topic-extractor-443736410191.asia-south1.run.app](https://topic-extractor-443736410191.asia-south1.run.app)`

## Table of Contents

- [Features](#features)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
- [Usage](#usage)
- [API Reference](#api-reference)
- [How It Works](#how-it-works)
- [Results on Test URLs](#results-on-test-urls)
- [Security](#security)
- [Deployment](#deployment)
- [Limitations](#limitations)
- [Design Documents](#design-documents)

## Features

- **Metadata extraction**: title, meta description, keywords, canonical URL, language, author, publish date, Open Graph, Twitter cards, schema.org (JSON-LD) types, H1–H3 headings, link and image counts
- **Main content extraction**: strips navigation, footers, scripts and boilerplate to return the main body text
- **Page type classification**: `product`, `news_article`, `blog_post`, `article`, `homepage`, `other`, with a confidence score and the signals used
- **Topic extraction**: ranked single words and multi-word phrases, plus broad categories (e.g. *Technology*, *Home & Kitchen*)
- **Bot-wall detection**: identifies captcha/anti-bot responses and timeouts, and falls back to URL-based topics
- **SSRF protection**: blocks requests to private, loopback and cloud-metadata addresses, including through redirects
- **Interfaces**: REST API, web UI and command-line tool

## Tech Stack

| Component | Technology |
|---|---|
| Language | Python 3.11+ |
| HTTP client | requests |
| HTML parsing | BeautifulSoup 4 + lxml |
| API | FastAPI + Uvicorn |
| Frontend | Plain HTML/CSS/JavaScript (no external dependencies) |
| Tests | pytest |
| Deployment | Docker, Google Cloud Run |

## Project Structure

```
page-topic-crawler/
├── app.py                 # FastAPI app: endpoints, web UI, security headers
├── crawler/
│   ├── fetch.py           # URL validation, SSRF guard, HTTP fetching
│   ├── extract.py         # Metadata and main-content extraction
│   ├── topics.py          # Page type classification and topic scoring
│   ├── stopwords.py       # English and web-boilerplate stopwords
│   ├── core.py            # Pipeline: fetch → extract → classify
│   └── __main__.py        # Command-line interface
├── static/                # Web UI (index.html, style.css, app.js)
├── tests/                 # Offline unit tests
├── samples/               # Example output for the test URLs
├── docs/
│   ├── part2-design.md    # Large-scale system design
│   └── part3-poc-plan.md  # Proof of concept and release plan
├── Dockerfile
└── requirements.txt
```

## Getting Started

### Prerequisites

- Python 3.11 or later
- pip

### Installation

```bash
git clone https://github.com/<your-username>/page-topic-crawler.git
cd page-topic-crawler
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Run the tests

```bash
pip install pytest
pytest -q
```

The tests run offline and do not require network access.

## Usage

### Web UI

```bash
uvicorn app:app --port 8080
```

Open [http://localhost:8080](http://localhost:8080), enter a URL and click **Crawl**.

### Command line

```bash
python -m crawler "https://www.cnn.com/2025/09/23/tech/google-study-90-percent-tech-jobs-ai"

# multiple URLs, without body text
python -m crawler --no-body <url1> <url2>
```

### API

```bash
curl "http://localhost:8080/crawl?url=https://example.com&body=false"
```

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/crawl?url=<url>&body=<bool>` | Crawl a single URL. `body=false` omits the body text. |
| `POST` | `/crawl` | Crawl up to 10 URLs. Body: `{"urls": ["..."], "body": false}` |
| `GET` | `/healthz` | Health check |
| `GET` | `/docs` | Interactive OpenAPI documentation |

### Example response (abridged)

```json
{
  "url": "https://www.cnn.com/2025/09/23/tech/google-study-90-percent-tech-jobs-ai",
  "status": "ok",
  "http_status": 200,
  "classification": {
    "page_type": "news_article",
    "confidence": 0.86,
    "signals": ["schema.org NewsArticle", "date in URL path", "og:type/schema article"],
    "categories": ["Technology", "Jobs & Careers", "Business & Finance"]
  },
  "topics": [
    {"topic": "ai", "score": 1.0},
    {"topic": "tech", "score": 0.939},
    {"topic": "google study", "score": 0.774},
    {"topic": "software development", "score": 0.688}
  ],
  "metadata": {
    "title": "Google says 90% of tech workers are now using AI at work | CNN Business",
    "description": "The overwhelming majority of tech industry workers use artificial intelligence...",
    "canonical": "https://www.cnn.com/2025/09/23/tech/google-study-90-percent-tech-jobs-ai",
    "language": "en",
    "published": "2025-09-23T14:00:10.082Z",
    "schema_types": ["NewsArticle"],
    "headings": {"h1": ["Google says 90% of tech workers are now using AI at work"]},
    "word_count": 623
  }
}
```

### Status values

| Status | Meaning |
|---|---|
| `ok` | Page fetched and analysed |
| `blocked` | Site returned a captcha or anti-bot page; topics derived from the URL |
| `timeout` | Site did not respond in time; topics derived from the URL |
| `http_error` | Site returned a 4xx/5xx error |
| `rejected` | URL failed validation (e.g. private IP, unsupported scheme) |
| `error` | Other fetch failure (DNS, non-HTML content, too large) |

## How It Works

```
URL ─► fetch.py ─► extract.py ─► topics.py ─► JSON response
       validate     metadata      page type
       + fetch      + body text   + topics
```

### 1. Fetching
The URL is validated and its hostname resolved. Requests to non-public addresses are rejected. Redirects are followed manually so that each hop is validated again. Responses are limited to HTML, 15 MB and 10 seconds.

### 2. Metadata extraction
Standard meta tags, Open Graph, Twitter cards and JSON-LD are read from the document head. For the body, scripts, navigation, footers and common boilerplate elements (cookie banners, share buttons, related links) are removed. The text is then taken from `<article>` or `<main>`, falling back to the block with the most paragraph text.

### 3. Page type classification
A rule-based voting system. Structured data carries the most weight (schema.org `Product`, `NewsArticle`, `BlogPosting`), followed by URL and HTML signals such as `/dp/` paths, dates in the URL, add-to-cart buttons and `blog.` subdomains. The signals that fired are returned in the response.

### 4. Topic extraction
Weighted keyword scoring based on where each term appears:

| Field | Weight |
|---|---|
| Title | 5.0 |
| H1 | 4.0 |
| Meta description | 3.0 |
| URL slug | 2.5 |
| H2/H3 | 2.0 |
| Body | 1.0 |

- Scores are log-scaled so long body text does not outweigh the title.
- Two- and three-word phrases are included when they repeat in the content, and receive a bonus over single words.
- Stopwords, the site's own name and fragments of higher-ranked phrases are removed.

A rule-based approach was chosen over an ML model because it has no inference cost, is fast and produces explainable results. It also serves as a baseline for evaluating ML approaches later (see [design doc](docs/part2-design.md#7-next-steps-cost-reliability-performance-scale)).

## Results on Test URLs

Full output is available in [`samples/`](samples/).

| URL | Status | Page type | Categories | Top topics |
|---|---|---|---|---|
| [Amazon – Cuisinart toaster](http://www.amazon.com/Cuisinart-CPT-122-Compact-2-Slice-Toaster/dp/B009GQ034C/) | `ok` | product | Home & Kitchen | removable crumb tray, toaster, shade setting, bread, bagel |
| [CNN – Google AI study](https://www.cnn.com/2025/09/23/tech/google-study-90-percent-tech-jobs-ai) | `ok` | news_article | Technology, Jobs & Careers | ai, tech, google, google study, tech industry, software development |
| [REI – Outdoors blog](http://blog.rei.com/camp/how-to-introduce-your-indoorsy-friend-to-the-outdoors/) | `timeout` | blog_post | Outdoors & Recreation | indoorsy friend, camp, outdoor *(from URL)* |

**Note:** REI is protected by bot management and does not respond to automated clients. Amazon may also return a captcha, particularly to cloud IP addresses. In both cases the crawler reports the condition and returns URL-based topics. It does not attempt to bypass these protections.

## Security

| Control | Details |
|---|---|
| Scheme and port allowlist | Only `http`/`https` on ports 80, 443, 8080, 8443; credentials in URLs rejected |
| SSRF protection | Hostnames resolved and rejected if any address is private, loopback, link-local (incl. `169.254.169.254`), reserved or multicast; catches encodings such as `http://2130706433/` |
| Redirect validation | Every redirect target is re-validated before it is followed |
| Resource limits | 15 MB response cap, connect/read timeouts, HTML content only, max 10 URLs per batch, max URL length 2048 |
| XSS prevention | Web UI renders crawled content with `textContent` only |
| Security headers | `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` |
| Container | Runs as a non-root user |

**Known limitation:** a small DNS-rebinding window exists between validation and connection. In production, network-level egress controls (VPC firewall or egress proxy blocking private ranges) should be the primary control, with application checks as defence in depth.

## Deployment

### Google Cloud Run

```bash
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com

gcloud run deploy page-crawler \
  --source . \
  --region asia-south1 \
  --allow-unauthenticated \
  --memory 512Mi \
  --max-instances 3
```

Cloud Run builds the container from the Dockerfile and scales to zero when idle. `--max-instances` caps cost.

### Docker (local)

```bash
docker build -t page-topic-crawler .
docker run -p 8080:8080 page-topic-crawler
```

### Configuration

| Variable | Default | Description |
|---|---|---|
| `PORT` | `8080` | Server port |
| `CRAWLER_USER_AGENT` | Chrome-like UA | User-Agent header sent to sites |
| `CRAWL_WORKERS` | `5` | Thread pool size for batch requests |

## Limitations

- **No JavaScript rendering**: client-side rendered pages return limited content.
- **English only**: stopwords and stemming are English-specific.
- **Fixed category list**: 12 hand-defined categories rather than a full taxonomy.
- **No robots.txt check in the API**: the API is on-demand. The bulk crawler design includes robots.txt handling.

## Design Documents

| Document | Contents |
|---|---|
| [Part 2 – System Design](docs/part2-design.md) | Architecture for billions of URLs, storage, unified schema, SLOs/SLAs, monitoring, security, cost estimate |
| [Part 3 – PoC & Release Plan](docs/part3-poc-plan.md) | PoC scope, work breakdown and estimates, blockers, evaluation criteria, release plan |

All code was run and tested against the live test URLs, and the topic scoring was refined based on the results.
