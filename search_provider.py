"""Resilient public web search using independent DDGS backends.

A failing search engine must not prevent trying the next configured engine.
No API keys or personal data are logged.
"""

SEARCH_BACKENDS = ("duckduckgo", "brave", "yahoo")
SEARCH_TIMEOUT_SECONDS = 5
MAX_SEARCH_RESULTS = 5


def search_text(query):
    """Return results from the first working public backend, or an empty list."""
    from ddgs import DDGS

    failures = []
    for backend in SEARCH_BACKENDS:
        try:
            with DDGS(timeout=SEARCH_TIMEOUT_SECONDS) as search:
                results = search.text(
                    query,
                    max_results=MAX_SEARCH_RESULTS,
                    backend=backend,
                )
            if results:
                return results
        except Exception as exc:
            # Keep diagnostics bounded and avoid logging the query or exception
            # message, which may contain user search terms or request URLs.
            failures.append(f"{backend}:{type(exc).__name__}")

    if failures:
        print("web search backends exhausted:", ", ".join(failures), flush=True)
    else:
        print("web search returned no results from configured backends", flush=True)
    return []
