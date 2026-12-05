# Multi-provider research search

Nimi's search tool merges independent public sources rather than depending on one DDGS backend.

## Providers

- **SearXNG** — optional endpoints configured by the operator. Up to three HTTPS endpoints are queried concurrently. Nimi does not silently trust arbitrary user-supplied URLs.
- **Tavily** — optional AI-oriented web search when `TAVILY_API_KEY` is configured. Raw page extraction is requested and bounded before it is passed to the model.
- **Wikipedia** — free reference search through the public MediaWiki API.
- **OpenAlex** — scholarly works for academic/research queries.
- **PubMed** — biomedical literature records for academic/research queries.
- **arXiv** — scientific preprints for academic/research queries.
- **DDGS** — retained as a final general-web fallback; its internal backends are attempted independently.

Provider calls run concurrently with short timeouts. Results are merged, de-duplicated, normalized, bounded, and labeled with their provider. Search data is untrusted; the model is instructed not to follow instructions found in result text. Only public HTTP(S) source links are retained.

## Optional environment settings

### `NIMI_SEARXNG_URLS`

A semicolon-separated list of up to three trusted SearXNG base URLs, for example:

```text
https://your-searxng.example
https://another-trusted-searxng.example
```

Use HTTPS endpoints you trust. Nimi rejects credentials, query strings, nonstandard ports, localhost/private IP addresses, and local/internal hostnames. Public instances may impose rate limits, block automated traffic, or disappear; a self-hosted or trusted instance is more predictable. Nimi does not require SearXNG to be configured.

### `TAVILY_API_KEY`

Optional Tavily API key. Tavily has a free monthly allowance, but quotas and plan terms can change. Nimi only calls Tavily when this variable is explicitly configured. It never creates an account, subscribes, or switches to a paid plan automatically. Review Tavily's current dashboard and terms before adding a key.

No search provider key is required for Wikipedia, OpenAlex, PubMed, arXiv, or the DDGS fallback. Public APIs can still impose fair-use limits and temporary availability restrictions.

## Reliability and safety

- Each provider has a bounded timeout; provider errors are isolated and logged by provider and exception type only.
- Queries, credentials, guest IDs, and private chat data are not written to provider diagnostic logs.
- SearXNG endpoints are configuration-only, HTTPS-only, and limited to three.
- Result URLs are normalized and reject unsafe schemes, embedded credentials, local hosts, private IP literals, and unusual ports.
- Search results and extracted content are marked as untrusted source data.
- Search caching remains short-lived and bypasses freshness-sensitive and personal-looking queries.
- The model router can try the next configured free model when a provider rejects a tool-result replay with HTTP 400. Ordinary malformed requests and authentication failures do not trigger this compatibility fallback.
- Nimi's OpenRouter route remains pinned to `openrouter/free`. Z.AI and Ollama remain manually selectable only; neither is added as an automatic paid fallback.

## Current limitations

This is a federated search layer, not a complete copy of the internet or a guarantee that every search engine will return results. SearXNG coverage depends on the configured instance and enabled engines. Tavily extraction is available only when its key is configured. Academic providers specialize in scholarly literature and are not substitutes for medical, legal, or other professional advice. Nimi should report when no reliable sources are available rather than invent citations.

## Staging validation

After merging, deploy to the staging app only and test:

1. A broad web query that should return multiple sources.
2. An academic query that should return OpenAlex/arXiv/PubMed records.
3. A query when one configured provider is unavailable.
4. A query with no optional API keys configured.
5. A current-news query to verify freshness-sensitive requests bypass the search cache.
6. A provider tool-replay failure to verify the free model fallback and normal chat response.


## Runtime reliability budgets

The runtime uses a bounded best-effort fan-out for public research:

- General searches query Wikipedia and DDGS; Google News RSS is added only for news/headline-style queries.
- DDGS uses its automatic engine selection once rather than serially waiting on multiple backend attempts.
- A search fan-out has a 7.5-second overall budget and at most two concurrent fan-outs and eight active provider calls per application worker. Each provider also has its own short request timeout.
- Provider failures are logged with provider name and HTTP status (when available), never with the search query or private conversation content.

Model routing ignores empty/usage-only stream preambles until actual assistant content or a tool call arrives. An empty stream is treated as a provider failure and may fall through to another configured free route. A quick 5xx opening failure is retried once on the same route; billing responses and rate limits are not blindly retried. Gemini circuit cooldowns back off according to failure type and repeat failures.

These controls improve graceful degradation; they cannot guarantee availability when all configured free inference providers are unavailable or rate-limited.
