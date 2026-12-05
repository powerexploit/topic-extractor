# Part 2 — Crawling billions of URLs a month

This doc covers how I'd take the Part 1 crawler and run it over a monthly
batch of billions of URLs (amazon.com, walmart.com, bestbuy.com, ...), where
the results get stored, what they look like, how we know it's working, and
what it costs.

I've written it against AWS since that's what I know best. Everything maps
fairly directly to GCP (GCS, Pub/Sub, GKE, BigQuery, Bigtable).

## 1. Sizing first

Assumptions (to be replaced with real numbers):

| | |
|---|---|
| URLs per month | 3 billion |
| Crawl window | ~10 days, leaving slack in the month for retries and reprocessing |
| Average HTML size | ~150 KB raw, ~25-30 KB gzipped on the wire |
| Parse cost | ~20-50 ms CPU per page with lxml (big pages like CNN's 6 MB are worse) |

That works out to:

- **3B / 10 days ≈ 3,500 pages/sec** sustained, so plan for ~5,000/sec of capacity
- **~450 TB raw HTML a month**, roughly 90 TB compressed
- parsing alone is ~100-175 CPU cores busy around the clock. Fetching is
  network wait, so it's cheap with async I/O

**The number that actually matters is per domain, not total.** If 1 billion of
those URLs are amazon.com, crawling them in 10 days means about 1,150
requests/sec to one site, nonstop. No large retailer is going to allow that
from a crawler, and trying will just get every IP we own blocked within
minutes (Part 1 already hit this with REI). So the design has to treat
per-domain rate limits as the main constraint, and the plan has to include
ways to *not* fetch most of those URLs (section 7). I'd raise this with
stakeholders before writing any more code. It's the biggest risk in the
project, and it's a business/legal question as much as a technical one.

## 2. Architecture

```
  text files (S3)      MySQL (read replica -> snapshot export to S3)
         \                 /
          v               v
   +-------------------------------+
   | 1. Ingest job (Spark on EMR   |  normalise + dedupe URLs, join against
   |    Serverless / AWS Glue)     |  last month's state (ETag, last-modified,
   +-------------------------------+  content hash), group by domain
                  |
                  v
   work units in S3: ~10k URLs each, all from ONE domain
                  |
                  v
   +-------------------------------+        +------------------------+
   | 2. Scheduler / SQS queue      |<------>| Redis                  |
   |    one message = one work unit|        |  per-domain token      |
   +-------------------------------+        |  buckets, robots.txt   |
                  |                         |  cache, DNS cache      |
                  v                         +------------------------+
   +-------------------------------+
   | 3. Crawler workers            |  ECS/EKS on Graviton spot instances
   |    asyncio fetch (SSRF guard, |  autoscaled on queue depth
   |    robots, conditional GET)   |  reuse crawler/extract.py + topics.py
   |    + process pool for parsing |
   +-------------------------------+
          |                    |
          v                    v
   raw HTML -> WARC files   metadata -> Parquet           events/metrics
   (S3, ~1 GB each)         (S3, partitioned by            -> Prometheus
                             crawl_month / domain)
                               |
               +---------------+----------------+
               v                                v
   Athena / Trino (analytics,          DynamoDB "latest" table
   reprocessing, reports)              + CloudFront/Redis cache
                                       -> metadata API (millions of req/day)
```

### Why these pieces

**Ingest as a batch job.** The input arrives monthly as a big batch, so
there's no need for a streaming system here. A Spark job reads the text
files and the MySQL export and does three things:

1. *Normalise.* Lowercase the host, drop fragments, strip tracking params
   (`ref`, `qid`, `sr`, `utm_*`...), and apply per-site rules. All the Amazon
   URL variants collapse to `/dp/<ASIN>`. On e-commerce lists this removes a
   surprising share of URLs.
2. *Dedupe* on `url_hash = sha256(normalised_url)`.
3. *Join with last month's state* so each URL carries the ETag,
   Last-Modified and content hash we saw last time.

Don't read billions of rows from production MySQL. Export from a read
replica or snapshot to S3 first.

**Work units, not one message per URL.** 3B SQS messages would cost money
and give us no control per domain. Grouping ~10k URLs *from the same
domain* into one file gives ~300k messages a month. It also lets the worker
hold one domain's robots.txt, DNS and connection pool for the whole unit.

**Per-domain rate limiting** is a token bucket in Redis, keyed by domain.
Default is ~1 req/sec, honouring `Crawl-delay`. It can be raised per domain
in config (for example a customer's own verified site). Workers back off
automatically when a domain's 403/429/captcha rate goes up. A max number of
in-flight work units per domain stops 50 workers piling onto amazon.com at
once.

**Workers** are the Part 1 code with `requests` swapped for an async client
(aiohttp/httpx) using the same SSRF checks. One process runs a few hundred
concurrent fetches and hands HTML to a process pool for parsing. They run
on spot instances. A spot interruption just means the SQS message becomes
visible again and another worker redoes the unit, so every write is
idempotent (keyed by `url_hash + crawl_month`).

**Storing raw HTML as WARC** (the Common Crawl / Internet Archive format):

- Batching pages into ~1 GB files avoids billions of tiny S3 objects. S3
  charges per PUT: 3B PUTs ≈ $15k/month, versus a few dollars for 100k WARC
  files.
- Keeping the raw HTML means a better topic algorithm next quarter is
  a Spark job over S3, not a re-crawl of the web. This is probably the
  single biggest long-term cost saver in the design.

**Metadata as Parquet** partitioned by `crawl_month/domain` is cheap to
store and query with Athena or Trino. **The serving API** ("millions of
requests on the content") reads from a DynamoDB table holding only the
*latest* record per URL, without body text, keyed by `url_hash`. A
cache sits in front for hot keys. Bulk or analytical questions ("top topics
on walmart.com in July") go to Athena, not the API.

## 3. Unified data schema

One record per (URL, crawl). The same schema works for every site, and
site-specific extras go into a JSON `extra` column rather than new columns.

| Field | Type | Notes |
|---|---|---|
| `url_hash` | string | sha256 of normalised URL, primary key part 1 |
| `crawl_month` | string `YYYY-MM` | partition + key part 2 |
| `url`, `normalized_url`, `final_url` | string | final = after redirects |
| `domain`, `registered_domain` | string | `www.amazon.com`, `amazon.com` |
| `fetched_at` | timestamp | UTC |
| `status` | enum | ok / not_modified / http_error / blocked / timeout / robots_disallowed / rejected / error |
| `http_status`, `content_type`, `content_length` | int / string / int | |
| `etag`, `last_modified` | string | for conditional GET next time |
| `content_hash` | string | sha256 of normalised body, skips re-parsing unchanged pages |
| `simhash` | int64 | near-duplicate detection |
| `title`, `description`, `canonical`, `language`, `author`, `published_at` | string / ts | |
| `headings` | struct{h1[], h2[], h3[]} | |
| `open_graph`, `twitter` | map<string,string> | |
| `schema_types` | array<string> | `Product`, `NewsArticle`... |
| `page_type`, `page_type_confidence` | string / float | |
| `categories` | array<string> | |
| `topics` | array<struct{topic, score}> | |
| `word_count`, `internal_links`, `external_links`, `images` | int | |
| `body_ref` | string | WARC file + offset, body text isn't duplicated here |
| `extra` | JSON | site-specific: price, rating, brand, availability... |
| `parser_version`, `schema_version` | string | which code produced this row |

`parser_version` is what makes reprocessing and canary releases (Part 3)
possible: two versions of a row can sit side by side and be compared.

Retention: raw WARC moves to S3 Glacier Instant Retrieval after 30 days and
is deleted after 13 months (enough for year-over-year comparison). Parquet
metadata is kept indefinitely since it's small.

## 4. SLOs and SLAs

SLOs are internal targets. SLAs are what we promise customers, deliberately
looser so there's room before a breach.

| Area | SLO (internal) | SLA (external) |
|---|---|---|
| Batch completion | 99% of submitted URLs reach a final status within 7 days of the batch landing, 100% within 14 | within 10 days for 99% |
| Fetch success | ≥ 95% of allowed fetches return usable content (excludes robots-disallowed and genuine 404/410s), tracked per domain | — |
| Data freshness | crawled record visible in the API within 1 hour | within 24 hours |
| API availability | 99.9% monthly (~43 min downtime) | 99.5% |
| API latency | p95 < 100 ms, p99 < 300 ms for single URL lookup | p99 < 1 s |
| Data quality | < 1% of `ok` HTML pages missing a title, < 0.5% parse errors | — |
| Durability | no loss of stored raw/metadata (S3, versioned buckets) | — |

Each SLO gets an error budget. If, say, API availability burns more than
half its monthly budget, feature releases pause until it's fixed.

A target like "95% success" has to be per domain. The overall average can
look fine while amazon.com is at 20% because we got blocked.

## 5. Monitoring

**Tools:** Prometheus (Amazon Managed Prometheus) + Grafana for metrics,
OpenTelemetry for traces, structured JSON logs to Loki or OpenSearch,
CloudWatch for AWS service metrics, alerting via Grafana → PagerDuty/Slack,
and AWS Cost Explorer / CUR for cost per page.

**Progress dashboard.** The one people will actually look at:

- % of the month's batch done, overall and per domain
- current pages/sec and an ETA (`remaining / rolling 1h rate`) compared
  with the SLO deadline. Alert if ETA > deadline
- status breakdown over time (ok / blocked / timeout / 4xx / 5xx / robots)

**Health metrics:**

| Metric | Why |
|---|---|
| SQS queue depth + age of oldest message | backlog, stuck units |
| per-domain 403/429/captcha rate | we're being blocked → auto back-off + alert |
| fetch latency p50/p95, timeouts | site or network trouble |
| parse time per page, parse errors | regressions in a new parser version |
| worker CPU/memory, OOM kills, spot interruptions | capacity |
| DNS lookup time / failures | a classic hidden bottleneck at thousands of lookups/sec |
| bytes downloaded, WARC files written | storage growth |
| API RPS, error rate, p95/p99 latency, cache hit ratio | serving SLOs |
| cost per million pages (daily) | cost |

**Data quality checks** run after each batch partition lands, with Great
Expectations or plain SQL in Athena: % missing title/description, average
word count, topics per page, and the distribution of page types and
categories compared with last month. A sudden jump usually means a site
redesigned its pages or started serving us something different, like a
captcha with a 200 status.

## 6. Security

Normal for a crawler, but easy to get wrong:

- **SSRF at the network layer.** Part 1 checks addresses in code, but
  workers should also run in a VPC that can't reach internal services. Use
  IMDSv2 with hop limit 1 so a fetched page can't get instance credentials,
  and no route to internal subnets.
- **Hostile content.** Response size caps, decompressed size caps (gzip
  bombs), parse timeouts, and workers that can be killed and restarted with
  no state lost.
- **Least-privilege IAM.** Workers can read their work units and write to
  their output prefixes, nothing else. Secrets go in Secrets Manager.
  Everything is encrypted at rest (KMS) and in transit.
- **Data handling.** Crawled pages can contain personal data (reviews,
  names). The retention policy above, plus access controls on the raw bucket.
- **Being a good citizen.** Honour robots.txt, use a clear user-agent with a
  contact page, and offer an opt-out list. Cloud providers act on abuse
  complaints, so ignoring this can get the account suspended.

## 7. Next steps: cost, reliability, performance, scale

**Fetch less.** This is the biggest lever on both cost and blocking.

- Conditional GETs (`If-None-Match` / `If-Modified-Since`). A `304` costs
  almost nothing and skips parsing and storage.
- Use sitemaps' `<lastmod>` to skip URLs that haven't changed since last month.
- Skip parsing when `content_hash` matches last month, and copy the old record.
- Adaptive re-crawl: pages that never change get crawled less often.

**Cost.**

- Graviton spot instances for workers (~70% cheaper than on-demand).
- **Avoid NAT Gateway for crawl traffic.** It charges ~$0.045/GB, which on
  ~90 TB/month is ~$4k for nothing. Put workers in public subnets with
  tight security groups, or use IPv6 egress where sites support it.
- Always send `Accept-Encoding: gzip, br` (5x less transfer).
- WARC batching and storage tiering as above.

**Reliability.**

- Idempotent work units, dead-letter queue after N failures, and replay
  from DLQ.
- Multi-AZ for Redis and the API.
- Raw HTML kept, so any bad parser release can be re-run.

**Performance.**

- Local DNS cache (unbound) on each node.
- HTTP keep-alive and connection pooling per domain.
- Parse in a process pool with lxml; selectolax is ~5x faster if parsing
  becomes the bottleneck.

**Better topics.**

1. Compute real IDF from our own crawl. We'll have billions of documents,
   so "how rare is this word across the web" is basically free and fixes
   most of the noise in the current scoring.
2. Then embeddings (e.g., a small sentence-transformer on GPU spot,
   batch-scored over the Parquet data) plus a classifier trained on a proper
   taxonomy like the IAB content taxonomy.
3. Evaluate each step against a labelled golden set (Part 3) before
   switching.

**JS-heavy pages.** Detect "empty" static HTML (tiny body, big JS bundle)
and send only those to a headless Chromium pool. Rendering is 10-50x more
expensive, so it shouldn't be the default.

## 8. Rough monthly cost (3B URLs)

Ballpark only, using us-east-1 list prices, before any of the
"fetch less" savings:

| Item | Estimate |
|---|---|
| Crawler compute: ~150-200 Graviton vCPU on spot | $1.5k – 2.5k |
| Ingest Spark jobs (EMR Serverless) | $0.5k – 1k |
| S3: ~90 TB new WARC/month (tiered after 30 days) + Parquet | $2k – 2.5k (first month), less after |
| Public IPv4 for workers (no NAT) | ~$0.2k |
| Redis (ElastiCache, small cluster) | ~$0.3k |
| DynamoDB latest table: ~3B writes + ~9 TB stored | $3.5k – 4.5k |
| API (Fargate/Lambda + CloudFront) | $0.5k – 1k |
| Monitoring (AMP, Grafana, logs) | $0.5k – 1k |
| **Total** | **~$9k – 13k/month ≈ $3-4 per million pages** |

Conditional GETs and skipping unchanged pages should cut the compute,
storage and DynamoDB lines a lot, since most product pages don't change
month to month. The PoC (Part 3) should measure what that saving really is.
