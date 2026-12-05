# Part 3 — Proof of concept, estimates and release plan

## What the PoC needs to prove

Not "can we parse HTML". Part 1 already does that. The PoC should answer the
questions that decide whether the Part 2 design works and what it costs:

1. Can one worker node hit the throughput we assumed (pages/sec per vCPU)?
2. What success rate do we actually get on amazon / walmart / bestbuy at a
   polite rate, and how fast do we get blocked if we push it?
3. What's the real cost per million pages, including storage and transfer?
4. How much do conditional GETs and change detection save on a second pass?
5. Is the extracted data good enough? (measured, not eyeballed)
6. Does the pipeline survive failures, e.g. spot nodes dying mid-batch?

**Scope:** ~10M URLs. A sample from the three big retailers plus a long
tail of ~50k other domains, crawled twice a week apart so we can measure
change detection. Full pipeline (ingest → queue → workers → S3/Parquet →
DynamoDB → API), but single region, minimal UI, Terraform from day one.

**Out of scope for PoC:** JS rendering, ML topic model, multi-region,
customer-facing auth/billing.

## Work breakdown and estimates

Assuming 2 engineers. Estimates are in engineer-days and include tests.

| # | Task | Est. (eng-days) | Confidence |
|---|---|---|---|
| 1 | Async fetcher (httpx/aiohttp) with the Part 1 SSRF guard, robots.txt + Redis cache, conditional GET | 4 | high |
| 2 | WARC writer + Parquet writer, idempotent output keys | 3 | high |
| 3 | URL normalisation rules (generic + amazon/walmart/bestbuy) and dedupe | 3 | medium. Site rules always have surprises |
| 4 | Ingest Spark job: text files + MySQL export → domain-grouped work units | 4 | medium |
| 5 | Per-domain token bucket + in-flight limits in Redis, auto back-off on 403/429/captcha | 4 | medium |
| 6 | Worker container, ECS on spot, autoscaling on queue depth, DLQ | 3 | high |
| 7 | Terraform for all of it (VPC without NAT, IAM, S3, SQS, Redis, DynamoDB) | 4 | high |
| 8 | Metrics + Grafana dashboards + alerts (section 5 of design) | 3 | high |
| 9 | DynamoDB loader + read API + cache | 3 | high |
| 10 | Golden set: label ~500 pages (title, main text, page type, top-5 topics) | 4 | high, but tedious |
| 11 | Evaluation harness (scores parser output against golden set, runs in CI) | 2 | high |
| 12 | Load test + chaos test + cost measurement runs | 5 | low. Depends on blocking |
| 13 | Write-up, go/no-go review | 2 | high |
| | **Total** | **~44 eng-days** | |
| | **+ 25% buffer** | **~55 eng-days ≈ 5½–6 weeks with 2 engineers** | |

Buffer is applied to the whole thing rather than padding each line, so it's
visible. Most of it is really for tasks 3, 5 and 12.

### Schedule

```
Week 1   [1 fetcher][2 writers][7 terraform.........]
Week 2   [3 normalise][4 ingest job][6 workers/ECS]
Week 3   [5 rate limiting][8 monitoring][10 golden set labelling....]
Week 4   [9 API][11 eval harness][first 1M URL run]
Week 5   [12 10M run #1 -> wait a week -> run #2, chaos tests, cost data]
Week 6   [buffer / fixes][13 write-up + go/no-go]
```

Milestones:

- **end of wk 2:** a work unit flows end-to-end, from file to S3
- **end of wk 4:** a 1M URL run finishes and the dashboards show it
- **end of wk 6:** decision

## Known, trivial, and unknown

**Known and trivial** (well understood, low risk, estimates good to ±20%):

- HTML parsing and metadata extraction (done in Part 1)
- writing to S3, SQS queues, containers on ECS, Terraform, Grafana
- the API (key-value lookup behind a cache)

**Known but not trivial** (we know what to do, but it takes care; ±50%):

- URL normalisation per site. Getting it wrong either misses pages or
  crawls the same product 20 times.
- Fair per-domain rate limiting with hundreds of workers
- DNS and connection reuse at thousands of requests/sec
- Making every step idempotent so spot interruptions are harmless
- Exporting billions of rows from MySQL without hurting production

**Unknowns / potential blockers** (could change the plan; ±100% or worse):

| Blocker | Why it matters | What I'd do |
|---|---|---|
| Anti-bot blocking by large retailers | The volume per domain in the brief (~1,000+ req/sec to amazon.com) isn't realistic without permission. Part 1 already got blocked by REI | Measure in the PoC. Escalate early. Options: crawl only customer-verified domains at higher rates, use official product feeds/APIs, use sitemaps + change detection to cut volume |
| Legal / ToS review | Some sites' terms forbid crawling. Needs a decision before production, not after | Start legal review in week 1, in parallel |
| Cloud abuse complaints / IP reputation | High-volume crawling from AWS IPs gets complaints and blocks | Clear user-agent + contact page + opt-out. Talk to the AWS account team beforehand |
| Share of JS-rendered pages | If it's high, cost goes up 10-50x for those pages | Measure "empty HTML" rate in the PoC before committing to rendering |
| Real page sizes / parse cost | Drives compute and storage cost directly | Measured in the 10M run |
| Source data quality | Bad URLs, wrong months, duplicates in the MySQL feed | Validation report from the ingest job |

## How to evaluate the PoC

Agreed **before** the run, so the result can't be argued after the fact:

| Question | Metric | Target to pass |
|---|---|---|
| Throughput | pages/sec per vCPU (fetch+parse) | ≥ 15 |
| Completeness | % of 10M URLs with a final status | ≥ 99% within the run window |
| Success | % usable content, **per domain** | ≥ 95% long tail; record actuals for the big 3 |
| Cost | $ per million pages, all-in | ≤ $5 |
| Change detection | % of URLs skipped as unchanged on run #2 | record actual (I'd expect 40-70% for product pages) |
| Extraction quality | title exact match / main-text token F1 vs golden set | ≥ 98% / ≥ 0.85 |
| Classification | page type accuracy on golden set | ≥ 90% |
| Topics | precision@5 judged by two reviewers | ≥ 0.7 (baseline for the ML version to beat) |
| Resilience | kill 30% of workers mid-run | no data loss, no duplicates, run still finishes |
| API | p99 latency at 2,000 RPS (k6 load test) | < 300 ms |

**Go / no-go:**

- If everything passes except big-retailer success rate, the engineering
  works and the blocker is the access question. That goes to the business
  with the numbers.
- If cost per page is far off, revisit the design before scaling.

## Release plan: getting to production with good quality

**After the PoC, to production** (roughly 6-8 more weeks):

- multi-AZ everything
- run-books for the top alerts
- on-call rota
- security review / pen test of the API
- capacity plan for the full 3B
- a retention and deletion process

**How changes ship:**

1. **CI on every PR.** Lint and unit tests, plus the golden-set evaluation.
   If extraction F1 or topic precision drops by more than an agreed
   threshold, the build fails. This catches the "small regex change broke
   CNN" kind of bug.
2. **Infrastructure as code only.** Terraform plans are reviewed in PRs. No
   console changes.
3. **Staging run.** Each release crawls a fixed set of ~50k URLs in staging,
   and the output is diffed against the previous version.
4. **Canary by `parser_version`.** The new version processes 1-5% of work
   units in production. A daily job compares its output distributions
   (missing titles, word counts, page types, topic counts) with the current
   version. Promote only if they look sane.
5. **Rollback is cheap.** Redeploy the previous container image. Because raw
   HTML is stored, any partition written by a bad version can be
   re-processed without re-crawling.
6. **Feature flags** for risky behaviour (higher rate limits for a domain,
   JS rendering).

**Rolling out to real data:**

- **Month 1, shadow:** full batch runs alongside whatever exists today.
  Results are compared, not used.
- **Month 2:** one domain's results are used for real.
- **Month 3:** all domains. SLAs start being reported to customers only
  after a month of meeting the SLOs internally.

**Afterwards:**

- monthly review of SLOs and error budget
- a postmortem for every SLO breach, written without blame
- a cost review each month (cost per million pages trend)
