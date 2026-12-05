# Nimi security roadmap audit

Audit baseline: the repository `main` branch inspected for the security-hardening work opened in this pull request. This document distinguishes code that is already present from changes in this pull request and deployment-owner actions that cannot be completed through a source-code change alone.

## Implemented in this pull request

- Private signed attachments now render inline only for PNG, JPEG, WebP, and PDF extensions.
- All other private-storage objects are served as `application/octet-stream` with `Content-Disposition: attachment`.
- Private attachment responses receive `Content-Security-Policy: sandbox; default-src 'none'`, `nosniff`, and private no-store caching.
- FastAPI's unused `/docs`, `/redoc`, and `/openapi.json` endpoints are disabled.

## Verified protections already present on the audited main branch

- Signed attachment URLs use HMAC-SHA256, `hmac.compare_digest`, expiry validation, and resolved-path confinement under the storage root.
- Guest bootstrap limits are keyed by a non-reversible HMAC of the validated client IP. Chat limits are per guest plus a global bucket. PostgreSQL is used when configured; SQLite is the local fallback.
- Chat is limited to 10 requests per guest per minute; new guest bootstraps are limited to 30 per IP per minute; the shared global chat limit is 120 per minute.
- Upload validation limits count, per-file and total bytes, extracted text, PDF pages, image pixels, OOXML ZIP entry count, expanded size, and compression ratio. Office XML parsing uses libraries that rely on bounded OOXML processing; `defusedxml` is pinned and used for external XML search feeds.
- Uploads are content/type checked for supported formats; unknown binary formats are rejected.
- Generated CSV formula-like values are neutralized; generated XLSX formula-like input is written as text.
- Search result URLs are restricted to public HTTP(S) URLs, and server-side search HTTP clients disable redirects. SearXNG endpoints are administrator-configured HTTPS endpoints, not user-provided URLs.
- Search results and uploaded attachment contents are explicitly treated as untrusted context.
- Memory writes are routed only when the user's original message matches an explicit remember/save intent. Uploaded or external text is not itself used as the routing input for memory writes.
- Chainlit session identifiers are canonical UUIDs and are revalidated at the filesystem boundary; symlinked session directories are rejected.
- Chainlit is exactly pinned in `requirements.txt`; the Docker image runs as a non-root user with application code read-only.
- Chainlit's configured allowed origins include the production and staging application origins (and the existing Blitz origin).

## Remaining deployment-owner actions

These cannot be safely completed by editing GitHub source because they require access to provider dashboards, deployment environment settings, or a verified retention policy:

1. Confirm that staging and production set three distinct, random secrets of at least 32 characters: `CHAINLIT_AUTH_SECRET`, `NIMI_GUEST_SECRET`, and `NIMI_STORAGE_SECRET`. The current code supports domain-separated fallback derivation when dedicated guest/storage secrets are absent; this is compatibility behavior, not the preferred production configuration. Add the dedicated secrets before making them mandatory in code.
2. Confirm Blitz's trusted proxy range and the deployed `FORWARDED_ALLOW_IPS` value. The application intentionally reads only the ASGI client address after Uvicorn proxy processing and never trusts forwarding headers itself. Do not broaden this range to `*`.
3. Configure provider-side quota/usage alerts or hard limits for every enabled model/search provider. Application rate limits cannot guarantee provider billing caps.
4. Publish a privacy notice only after verifying each enabled provider's current prompt/data handling, logging, retention, and training terms, plus Nimi's database and backup retention/deletion behavior. Do not claim provider data is never retained or used for training without evidence.
5. Verify the live deployment's TLS termination and HSTS behavior. HSTS is emitted when the ASGI request is recognized as HTTPS; proxy scheme forwarding must be trusted and correctly configured.

## Deliberately not changed without evidence

- No global restrictive Content Security Policy was added to the Chainlit application. Chainlit's scripts, styles, websocket connections, and embedded hosting frame require a policy designed against the actual deployed UI. Private attachment responses have their own restrictive sandbox policy.
- No new CSRF middleware was added to Chainlit's websocket/API routes. The custom FastAPI routes are read-only or guest-bootstrap flows; adding generic CSRF checks without matching Chainlit's authentication and origin behavior risks breaking legitimate sessions. Reassess if custom cookie-authenticated state-changing HTTP endpoints are introduced.
- `/healthz` and `/readyz` remain available for hosting health checks. Throttling them without the Blitz probe contract could make healthy instances appear unhealthy.
- No change was made to the existing Blitz proxy range, provider routing, free-model policy, database schema, or production environment.

## Validation required before release

- Run the repository's complete GitHub Actions security workflow on this branch.
- Deploy to staging only after the pull request is reviewed and merged.
- Verify normal chat, guest/incognito authentication, upload/download of each supported format, and signed attachment expiry on staging.
- Confirm that HTML, SVG, text, JSON, and unknown files download instead of rendering in the browser.
- Production remains unchanged until the owner explicitly approves a production release.
