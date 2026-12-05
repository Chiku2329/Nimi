# Nimi free model routing

## Automatic routing

Nimi's automatic free routes are:

1. Google Gemini Flash-Lite (`gemini-flash-lite-latest`) is the default.
2. Google Gemini Flash (`gemini-flash-latest`) is the second Gemini route.
3. OpenRouter's `openrouter/free` route is included only when `OPENROUTER_API_KEY` is configured.

The router may adapt the default Flash-Lite preference after it has enough successful latency samples. Explicitly selecting a non-default model puts that model first. Flash-Lite and Flash are both Google-hosted models; they are not independent provider services.

## Manual-only routes

- Z.AI GLM-4.7-Flash (`glm-4.7-flash`) is selectable manually only.
- Ollama Cloud (`deepseek-v4.1-flash`) is selectable manually only and does not support Nimi's multi-turn tool replay flow.

These routes are not automatic fallbacks. Do not silently add them to automatic routing.

## No-paid-model guarantee

Nimi never accepts an arbitrary OpenRouter model ID from a user setting or environment variable. Its OpenRouter route is hard-coded as `openrouter/free`; no paid OpenRouter model ID or paid-model retry is configured. Ollama Cloud is manual-only and must not be used as an automatic fallback.

## Failover behavior

- The router can fail over to the next configured free automatic route for temporary network errors, timeouts, empty streams, rate limits, and transient server errors.
- A quick 5xx error may be retried once on the same route, but that retry shares the route's total first-response deadline; it does not restart the timeout.
- A 402 billing/configuration response and non-transient client errors (for example 400, 401, 403, 404) are not retried or automatically failed over.
- Responses are streamed live. Failover is attempted only before the first usable content or tool-call chunk; restarting after partial output could duplicate or contradict an answer.
- Tool calls use the same provider order and server-side tool allowlists.
- If all configured free routes fail, Nimi returns a temporary-unavailability message. It never switches to a paid model.

## Required environment variables

- `API_KEY`: Google Gemini API key.
- `OPENROUTER_API_KEY`: optional; enables the independent OpenRouter Free route.
- `ZAI_API_KEY`: optional; enables manual-only Z.AI.
- `OLLAMA_API_KEY`: optional; enables manual-only Ollama Cloud.
- `OLLAMA_MODEL`: optional Ollama model override; defaults to `deepseek-v4.1-flash`.

All keys are server-side secrets. Never put them in source control or expose them to the browser.

## Operational limitations

Free quotas, provider capacity, and rate limits can change. Gemini Flash and Flash-Lite share Google's service availability. For an independent automatic fallback, configure `OPENROUTER_API_KEY`; the code pins that route to `openrouter/free`. OpenRouter's free route is also rate-limited and its available free models can change.

No code can guarantee uninterrupted inference when every configured free provider is unavailable. Nimi should fail over within bounded deadlines, preserve the user's chat, and report temporary provider unavailability clearly rather than hanging or attempting a paid model.
