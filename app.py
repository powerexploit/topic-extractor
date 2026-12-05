"""
HTTP API around the crawler.

    GET  /crawl?url=...&body=false
    POST /crawl   {"urls": ["...", "..."]}   (max 10)
    GET  /healthz
    GET  /           small web UI (static/)
"""
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from crawler import crawl

app = FastAPI(title="Page metadata & topic crawler", version="0.1.0")

MAX_BATCH = 10
pool = ThreadPoolExecutor(max_workers=int(os.getenv("CRAWL_WORKERS", "5")))
STATIC = Path(__file__).parent / "static"

app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Frame-Options"] = "DENY"
    # The UI only loads its own files. /docs is skipped because Swagger UI
    # pulls its JS/CSS from a CDN.
    if not request.url.path.startswith(("/docs", "/redoc", "/openapi")):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
    return resp


class BatchRequest(BaseModel):
    urls: list[str] = Field(..., min_length=1)
    body: bool = True


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/crawl")
def crawl_one(url: str = Query(..., max_length=2048),
              body: bool = Query(True, description="include extracted body text")):
    return crawl(url, include_body=body)


@app.post("/crawl")
def crawl_many(req: BatchRequest):
    if len(req.urls) > MAX_BATCH:
        raise HTTPException(400, f"max {MAX_BATCH} urls per request")
    if any(len(u) > 2048 for u in req.urls):
        raise HTTPException(400, "url too long")
    results = list(pool.map(lambda u: crawl(u, include_body=req.body), req.urls))
    return {"results": results}


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")
