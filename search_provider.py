"""Multi-provider web and research search with bounded, free-first fallbacks.

Providers are independent: configured SearXNG instances, optional Tavily,
Wikipedia's public API, OpenAlex for scholarly queries, and DDGS as a final
general-web fallback. Credentials and search queries are never logged.
"""
from __future__ import annotations

import concurrent.futures
import html
import ipaddress
import os
import re
import threading
import time
from urllib.parse import urlsplit, urlunsplit

import httpx

SEARCH_TIMEOUT_SECONDS = 5
SEARCH_TOTAL_BUDGET_SECONDS = 7.5
MAX_SEARCH_RESULTS = 8
NEWS_QUERY_RE = re.compile(
    r"\b(news|headlines?|breaking|current affairs|top stories|latest updates|"
    r"recent developments|what happened)\b",
    re.IGNORECASE,
)
_SEARCH_GATE = threading.BoundedSemaphore(2)
_PROVIDER_GATE = threading.BoundedSemaphore(8)
MAX_SEARXNG_ENDPOINTS = 3
MAX_ENDPOINT_CHARS = 300
ACADEMIC_QUERY_RE = re.compile(
    r"\b(research paper|academic|scholarly|journal|study|studies|"
    r"peer.?reviewed|scientific|citation|arxiv|pubmed|clinical trial)\b",
    re.IGNORECASE,
)


def _clean(value, limit=500):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _safe_searxng_endpoint(value):
    """Accept only explicitly configured HTTPS public host endpoints."""
    if not isinstance(value, str) or len(value) > MAX_ENDPOINT_CHARS:
        return ""
    try:
        parsed = urlsplit(value.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        if (
            parsed.scheme != "https"
            or not host
            or "." not in host
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
            or parsed.query
            or parsed.fragment
            or host in {"localhost", "localhost.localdomain"}
            or host.endswith((".localhost", ".local", ".internal", ".test"))
        ):
            return ""
        try:
            if not ipaddress.ip_address(host).is_global:
                return ""
        except ValueError:
            pass
        path = parsed.path.rstrip("/")
        return urlunsplit(("https", host, path, "", ""))
    except (TypeError, ValueError):
        return ""


def _http_json(method, url, *, params=None, json_body=None, headers=None):
    with httpx.Client(
        timeout=httpx.Timeout(SEARCH_TIMEOUT_SECONDS, connect=2.0),
        follow_redirects=False,
        limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
        headers={"User-Agent": "NimiResearch/1.0 (+https://github.com/Chiku2329/Nimi)"},
    ) as client:
        response = client.request(
            method, url, params=params, json=json_body, headers=headers
        )
        response.raise_for_status()
        if len(response.content) > 1_000_000:
            raise ValueError("search response too large")
        return response.json()


def _searxng_search(query, endpoint):
    payload = _http_json(
        "GET", endpoint + "/search",
        params={"q": query, "format": "json", "categories": "general"},
    )
    rows = payload.get("results", []) if isinstance(payload, dict) else []
    return [
        {
            "title": _clean(row.get("title"), 160),
            "href": row.get("url"),
            "body": _clean(row.get("content"), 350),
            "date": _clean(row.get("publishedDate"), 48),
            "provider": "SearXNG",
        }
        for row in rows[:MAX_SEARCH_RESULTS]
        if isinstance(row, dict)
    ]


def _tavily_search(query):
    key = os.environ.get("TAVILY_API_KEY", "").strip()
    if not key:
        return []
    payload = _http_json(
        "POST", "https://api.tavily.com/search",
        json_body={
            "api_key": key,
            "query": query,
            "search_depth": "basic",
            "topic": "general",
            "max_results": MAX_SEARCH_RESULTS,
            "include_answer": False,
            "include_raw_content": "markdown",
        },
    )
    rows = payload.get("results", []) if isinstance(payload, dict) else []
    return [
        {
            "title": _clean(row.get("title"), 160),
            "href": row.get("url"),
            "body": _clean(row.get("content"), 350),
            "raw_content": _clean(row.get("raw_content"), 1200),
            "date": _clean(row.get("published_date"), 48),
            "provider": "Tavily",
        }
        for row in rows[:MAX_SEARCH_RESULTS]
        if isinstance(row, dict)
    ]


def _wikipedia_search(query):
    payload = _http_json(
        "GET", "https://en.wikipedia.org/w/api.php",
        params={
            "action": "query", "list": "search", "srsearch": query,
            "format": "json", "srlimit": 4, "utf8": 1,
        },
    )
    rows = payload.get("query", {}).get("search", []) if isinstance(payload, dict) else []
    results = []
    for row in rows[:4]:
        if not isinstance(row, dict):
            continue
        title = _clean(row.get("title"), 160)
        snippet = re.sub(r"<[^>]*>", " ", str(row.get("snippet") or ""))
        snippet = html.unescape(_clean(snippet, 350))
        if title:
            results.append({
                "title": title,
                "href": "https://en.wikipedia.org/wiki/" + title.replace(" ", "_"),
                "body": snippet,
                "provider": "Wikipedia",
            })
    return results


def _openalex_search(query):
    payload = _http_json(
        "GET", "https://api.openalex.org/works",
        params={"search": query, "per-page": 4, "select": "id,doi,title,publication_date,primary_location"},
    )
    rows = payload.get("results", []) if isinstance(payload, dict) else []
    results = []
    for row in rows[:4]:
        if not isinstance(row, dict):
            continue
        location = row.get("primary_location") or {}
        landing = location.get("landing_page_url") if isinstance(location, dict) else None
        url = row.get("doi") or landing or row.get("id")
        if isinstance(url, str) and url.startswith("https://doi.org/"):
            pass
        elif isinstance(url, str) and url.startswith("http://doi.org/"):
            url = "https://doi.org/" + url.split("doi.org/", 1)[1]
        title = _clean(row.get("title"), 160)
        if title and isinstance(url, str) and url.startswith("https://"):
            results.append({
                "title": title,
                "href": url,
                "body": "Scholarly work indexed by OpenAlex.",
                "date": _clean(row.get("publication_date"), 48),
                "provider": "OpenAlex",
            })
    return results


def _pubmed_search(query):
    payload = _http_json(
        "GET", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        params={"db": "pubmed", "term": query, "retmode": "json", "retmax": 4},
    )
    ids = payload.get("esearchresult", {}).get("idlist", []) if isinstance(payload, dict) else []
    results = []
    for pmid in ids[:4]:
        if isinstance(pmid, str) and pmid.isdigit():
            results.append({
                "title": "PubMed biomedical literature record",
                "href": "https://pubmed.ncbi.nlm.nih.gov/" + pmid + "/",
                "body": "Biomedical literature record indexed by PubMed.",
                "provider": "PubMed",
            })
    return results


def _arxiv_search(query):
    response = httpx.get(
        "https://export.arxiv.org/api/query",
        params={"search_query": "all:" + query, "start": 0, "max_results": 4},
        timeout=httpx.Timeout(SEARCH_TIMEOUT_SECONDS, connect=2.0),
        follow_redirects=False,
        headers={"User-Agent": "NimiResearch/1.0"},
    )
    response.raise_for_status()
    if len(response.content) > 1_000_000:
        raise ValueError("arXiv response too large")
    from defusedxml import ElementTree as ET

    root = ET.fromstring(response.text)
    namespace = {"atom": "http://www.w3.org/2005/Atom"}
    results = []
    for entry in root.findall("atom:entry", namespace)[:4]:
        title = _clean(entry.findtext("atom:title", default="", namespaces=namespace), 160)
        url = _clean(entry.findtext("atom:id", default="", namespaces=namespace), 500)
        summary = _clean(entry.findtext("atom:summary", default="", namespaces=namespace), 350)
        published = _clean(entry.findtext("atom:published", default="", namespaces=namespace), 48)
        if title and url.startswith("https://arxiv.org/"):
            results.append({
                "title": title, "href": url, "body": summary,
                "date": published, "provider": "arXiv",
            })
    return results


def _google_news_rss_search(query):
    """Use Google's public News RSS as an independent no-key fallback."""
    response = httpx.get(
        "https://news.google.com/rss/search",
        params={"q": query, "hl": "en", "gl": "US", "ceid": "US:en"},
        timeout=httpx.Timeout(SEARCH_TIMEOUT_SECONDS, connect=2.0),
        follow_redirects=True,
        headers={"User-Agent": "NimiResearch/1.0"},
    )
    response.raise_for_status()
    # Follow only redirects that remain on Google's News host. This handles
    # canonical RSS redirects without accepting an unexpected redirect target.
    if (urlsplit(str(response.url)).hostname or "").lower() != "news.google.com":
        raise ValueError("Google News RSS redirected outside its expected host")
    if len(response.content) > 1_000_000:
        raise ValueError("news RSS response too large")
    from defusedxml import ElementTree as ET

    root = ET.fromstring(response.content)
    results = []
    for item in root.findall("./channel/item")[:MAX_SEARCH_RESULTS]:
        title = _clean(item.findtext("title", default=""), 160)
        href = _clean(item.findtext("link", default=""), 500)
        description = item.findtext("description", default="")
        description = html.unescape(re.sub(r"<[^>]*>", " ", description))
        body = _clean(description, 350)
        date = _clean(item.findtext("pubDate", default=""), 48)
        if title and href.startswith("https://"):
            results.append({
                "title": title, "href": href, "body": body,
                "date": date, "provider": "Google News RSS",
            })
    return results


def _ddgs_search(query):
    """Use DDGS auto mode once; its internal engine selection is bounded by one timeout."""
    from ddgs import DDGS

    with DDGS(timeout=SEARCH_TIMEOUT_SECONDS) as search:
        rows = search.text(
            query, max_results=MAX_SEARCH_RESULTS, backend="auto"
        )
    return [
        {**row, "provider": "DuckDuckGo-compatible"}
        for row in rows or [] if isinstance(row, dict)
    ]


def _result_score(row, query):
    """Prefer relevant results while keeping provider provenance in the ranking."""
    provider_weights = {
        "Tavily": 2.0,
        "SearXNG": 1.6,
        "DuckDuckGo-compatible": 1.3,
        "OpenAlex": 1.5,
        "PubMed": 1.5,
        "arXiv": 1.5,
        "Google News RSS": 1.4,
        "Wikipedia": 1.0,
    }
    terms = set(re.findall(r"[a-z0-9]{3,}", query.casefold()))
    title = _clean(row.get("title", "")).casefold()
    snippet = _clean(row.get("body", "")).casefold()
    title_terms = set(re.findall(r"[a-z0-9]{3,}", title))
    body_terms = set(re.findall(r"[a-z0-9]{3,}", snippet))
    if not terms:
        relevance = 0.0
    else:
        relevance = len(terms & title_terms) * 2.0 + len(terms & body_terms) * 0.5
    return provider_weights.get(row.get("provider"), 0.5) + relevance


def _run_provider(search):
    """Cap active provider calls even when a timed-out fan-out has pending threads."""
    if not _PROVIDER_GATE.acquire(timeout=0.1):
        raise RuntimeError("research provider concurrency limit reached")
    try:
        return search()
    finally:
        _PROVIDER_GATE.release()


def _search_text_unbounded(query):
    """Search independent providers concurrently and merge their results.

    SearXNG URLs and Tavily are opt-in deployment settings. Wikipedia is a
    free reference source; OpenAlex is added for explicit academic queries.
    DDGS remains a fallback, not a single point of failure.
    """
    if not isinstance(query, str) or not query.strip() or len(query) > 300:
        return []

    providers = []
    endpoints = [
        _safe_searxng_endpoint(item)
        for item in os.environ.get("NIMI_SEARXNG_URLS", "").split(";")
    ]
    for endpoint in [item for item in endpoints if item][:MAX_SEARXNG_ENDPOINTS]:
        providers.append(("searxng", lambda endpoint=endpoint: _searxng_search(query, endpoint)))

    if os.environ.get("TAVILY_API_KEY", "").strip():
        providers.append(("tavily", lambda: _tavily_search(query)))

    is_news_query = bool(NEWS_QUERY_RE.search(query))
    # General reference pages are not evidence of current events. Keep them
    # out of news-only searches so stale encyclopedia results cannot masquerade
    # as current reporting when news providers are unavailable.
    if not is_news_query:
        providers.append(("wikipedia", lambda: _wikipedia_search(query)))
    else:
        providers.append(("google_news_rss", lambda: _google_news_rss_search(query)))
    if ACADEMIC_QUERY_RE.search(query):
        providers.extend([
            ("openalex", lambda: _openalex_search(query)),
            ("pubmed", lambda: _pubmed_search(query)),
            ("arxiv", lambda: _arxiv_search(query)),
        ])
    providers.append(("ddgs", lambda: _ddgs_search(query)))

    merged = []
    seen = set()
    failures = []
    started_at = time.monotonic()
    pool = concurrent.futures.ThreadPoolExecutor(
        max_workers=min(6, len(providers))
    )
    futures = {
        pool.submit(_run_provider, search): name
        for name, search in providers
    }
    try:
        completed, pending = concurrent.futures.wait(
            futures,
            timeout=SEARCH_TOTAL_BUDGET_SECONDS,
            return_when=concurrent.futures.ALL_COMPLETED,
        )
        # Preserve provider registration order for deterministic tie handling.
        for future, name in futures.items():
            if future not in completed:
                continue
            try:
                rows = future.result()
                for row in rows or []:
                    if not isinstance(row, dict):
                        continue
                    url = row.get("href") or row.get("url")
                    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
                        continue
                    canonical = url.split("#", 1)[0].rstrip("/")
                    if canonical in seen:
                        continue
                    seen.add(canonical)
                    merged.append(row)
            except httpx.HTTPStatusError as exc:
                failures.append(f"{name}:http_{exc.response.status_code}")
            except httpx.TimeoutException:
                failures.append(f"{name}:timeout")
            except Exception as exc:
                # Log only exception classes and HTTP status codes. Never log
                # provider exception messages, which may contain query text or URLs.
                cause = exc.__cause__ or exc.__context__
                detail = type(exc).__name__
                if cause is not None and cause is not exc:
                    detail += f"(cause={type(cause).__name__})"
                    status = getattr(getattr(cause, "response", None), "status_code", None)
                    if isinstance(status, int):
                        detail += f"(status={status})"
                failures.append(f"{name}:{detail}")
        for future in pending:
            name = futures[future]
            future.cancel()
            failures.append(f"{name}:deadline")
    finally:
        # Running providers have their own short HTTP timeout. Do not wait for a
        # slow DDGS/backend thread after the overall research budget expires.
        pool.shutdown(wait=False, cancel_futures=True)

    elapsed = time.monotonic() - started_at
    if failures:
        print("research providers unavailable:", ", ".join(failures), flush=True)
    if not merged and not failures:
        print("research providers returned no results", flush=True)
    print(
        f"research search completed: results={len(merged)} "
        f"providers={len(providers)} elapsed={elapsed:.2f}s",
        flush=True,
    )
    merged.sort(key=lambda row: _result_score(row, query), reverse=True)
    return merged[:MAX_SEARCH_RESULTS]



def search_text(query):
    """Bound concurrent fan-outs so public traffic cannot create unbounded worker pools."""
    if not _SEARCH_GATE.acquire(timeout=0.1):
        print("research search skipped: concurrency limit reached", flush=True)
        return []
    try:
        return _search_text_unbounded(query)
    finally:
        _SEARCH_GATE.release()
