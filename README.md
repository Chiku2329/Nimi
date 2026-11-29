# Nimi — One AI. Infinite Possibilities.

**Your AI companion for thinking, creating, learning and exploring.**

Nimi is a free-first, browser-based AI platform built around a simple idea: useful AI should be approachable, practical, and available without requiring an account. It combines conversational AI with specialist chat profiles, private guest sessions, web research, memory, and document tools.

> **Live app:** https://nimi.prod.page  
> **Staging:** https://nimistaging.nimi.prod.page

## What Nimi can do

- **AI conversations** — ask questions, brainstorm, write, learn, and solve problems.
- **Specialist profiles** — General, Coding Helper, Writing Helper, Study Tutor, Research Agent, and Debugging Agent.
- **Free-first model routing** — Gemini Flash-Lite is the responsive default, with Gemini Flash and optional free-provider routing. Additional configured providers can be selected manually.
- **Web research** — search the web for current information and provide source links.
- **Private guest sessions** — visitors can start chatting without creating an account; each browser receives a separate signed guest identity.
- **Personal memory** — ask Nimi to remember useful facts, review them, or remove them.
- **File understanding** — upload supported documents, spreadsheets, presentations, text/code files, and images for analysis.
- **Document creation** — ask Nimi to create downloadable DOCX, PDF, XLSX, PPTX, CSV, TXT, Markdown, JSON, or HTML files.
- **Installable web app** — Nimi includes a Progressive Web App manifest and installable app experience.

## AI model routing

Nimi is designed to prioritize free access and avoid surprise provider charges.

| Provider / route | How it is used |
| --- | --- |
| Gemini Flash-Lite | Default responsive model |
| Gemini Flash | Available model option and Gemini route |
| OpenRouter Free | Optional free-only route when configured |
| Z.AI GLM-4.7-Flash | Optional, manually selectable provider |
| Ollama Cloud DeepSeek V4.1 Flash | Optional, manually selectable chat-only route |

Provider availability, quotas, and response times depend on the provider. Free services may impose rate limits or temporary capacity restrictions. Nimi does not automatically select a paid OpenRouter model; the OpenRouter route is pinned to `openrouter/free`. Ollama Cloud is not used as an automatic fallback.

## File support and limits

Nimi validates uploaded files on the server and extracts supported content for analysis. It does **not** accept every possible binary format.

- Up to **3 files per message**
- Up to **5 MB per file** and **15 MB total per upload batch**
- Supported images: PNG, JPG/JPEG, and WebP
- Supported documents: PDF, DOCX, XLSX, and PPTX
- Supported text and code formats include TXT, Markdown, CSV/TSV, JSON/JSONL, XML, YAML, HTML, CSS, JavaScript/TypeScript, Python, Java, C/C++, C#, Go, Rust, PHP, Ruby, SQL, shell scripts, logs, and configuration files

Extraction is bounded to protect the service. For example, PDF processing is limited to 25 pages, and extracted text is capped. Generated files support DOCX, PDF, XLSX, PPTX, CSV, TXT, MD, JSON, and HTML, with a 5 MB output limit.

## Privacy and security

Nimi is designed for anonymous public use while keeping visitor sessions separate.

- A signed, browser-bound guest cookie identifies each visitor; Nimi does not use one shared anonymous identity.
- Chat history and saved memory are associated with the guest identity.
- Memory is bounded to 50 facts, 500 characters per fact, and 10,000 total characters.
- Uploaded attachments are stored in private application storage and served through short-lived signed URLs.
- Web-search results and uploaded content are treated as untrusted data.
- Specialist profiles receive server-enforced tool allowlists.
- Nimi does not provide public shell access, arbitrary code execution, unrestricted filesystem access, or agent self-modification.
- Secrets belong in the hosting provider's environment settings and must never be committed to the repository.

Read the [Security Policy](SECURITY.md) for vulnerability reporting and the maintainer response process.

## Technology

- Python 3.12
- Chainlit (maintained community distribution)
- FastAPI / Uvicorn
- OpenAI-compatible provider clients
- PostgreSQL with SQLite fallback for local development
- SQLAlchemy / asyncpg
- Private local attachment storage
- GitHub Actions for build, tests, dependency auditing, secret scanning, and CodeQL analysis

## Configuration

Nimi reads credentials and deployment settings from environment variables. Configure them in your hosting provider's secret/environment settings; do not put real values in source files.

### Required

| Variable | Purpose |
| --- | --- |
| `API_KEY` | Gemini API key used by the Gemini-compatible API endpoint |
| `CHAINLIT_AUTH_SECRET` | Strong random secret used by Chainlit authentication/session signing; use at least 32 characters |

### Storage and database

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection string. If omitted, Nimi uses a local SQLite database under its data directory. |
| `NIMI_GUEST_SECRET` | Recommended separate secret for signing guest identity cookies; at least 32 characters. |
| `NIMI_STORAGE_SECRET` | Recommended separate secret for signing private attachment URLs; at least 32 characters. |
| `DATA_DIR` | Optional persistent data directory. Defaults are resolved by the application. |

If a dedicated guest or storage secret is not set, the application derives a purpose-specific key from the configured fallback secret. For production, use distinct strong random secrets and persistent storage.

### Optional model providers

| Variable | Purpose |
| --- | --- |
| `OPENROUTER_API_KEY` | Enables the OpenRouter Free option |
| `ZAI_API_KEY` | Enables the manually selectable Z.AI option |
| `OLLAMA_API_KEY` | Enables the manually selectable Ollama Cloud option |
| `OLLAMA_MODEL` | Optional Ollama model override; defaults to `deepseek-v4.1-flash` |
| `TAVILY_API_KEY` | Optional Tavily search and bounded source extraction; only used when explicitly configured |
| `NIMI_SEARXNG_URLS` | Optional semicolon-separated list of up to three trusted HTTPS SearXNG endpoints |

Web research merges independent providers: optional SearXNG endpoints and Tavily, plus free Wikipedia, OpenAlex, PubMed, arXiv, and DDGS sources. See [Multi-provider Research Search](docs/MULTI_PROVIDER_RESEARCH.md) for configuration, privacy safeguards, and staging validation. Provider keys and quotas are managed by their respective services.

## Run locally

1. Install Python 3.12.
2. Clone the repository and enter the project directory.
3. Create and activate a virtual environment.
4. Install dependencies.
5. Set the required environment variables.
6. Start the application.

```bash
git clone https://github.com/Chiku2329/Nimi.git
cd Nimi

python -m venv .venv

# Windows
.venv\\Scripts\\activate

# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

Set `API_KEY` and `CHAINLIT_AUTH_SECRET` before starting the app. For example, on macOS/Linux:

```bash
export API_KEY="your-gemini-api-key"
export CHAINLIT_AUTH_SECRET="your-long-random-secret"
export NIMI_GUEST_SECRET="your-separate-long-random-secret"
export NIMI_STORAGE_SECRET="your-separate-long-random-secret"
```

Then run:

```bash
python init_db.py
uvicorn server:app --host 127.0.0.1 --port 7860
```

Open http://127.0.0.1:7860 in your browser.

For a persistent deployment, configure a PostgreSQL `DATABASE_URL`, persistent application data storage, and the required secrets in your hosting provider. Review the Dockerfile and hosting-provider documentation before deploying.

## Health endpoints

- `/healthz` — process liveness check.
- `/readyz` — database readiness check.

## Development and repository safeguards

Changes should be made through pull requests to `main`. The repository's active main-branch ruleset requires a pull request, the configured CI/security checks, and an up-to-date branch; force pushes and branch deletion are blocked.

The GitHub Actions workflows provide build validation, tests and dependency auditing, Gitleaks secret scanning, and CodeQL analysis. See [main branch protection guidance](docs/GITHUB_MAIN_BRANCH_PROTECTION.md).

## Contributing

1. Fork the repository.
2. Create a focused feature or fix branch.
3. Add or update tests for behavior changes.
4. Run the relevant checks locally.
5. Open a pull request with a clear summary and test results.

Please do not include secrets, real user data, private chat content, or production database exports in issues or pull requests.

## License

No license file is currently provided in this repository. Unless and until a license is added, all rights are reserved; do not assume the code is open source or freely reusable.

---

**Nimi — One AI. Infinite Possibilities.**
