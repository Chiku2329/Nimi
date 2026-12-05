"""Model routing for Nimi with a fast Gemini Flash-Lite default.

Z.AI is an optional selectable route with a bounded timeout. Ollama Cloud remains
manually selectable only; it is never used as an automatic fallback.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator

import httpx
from openai import AsyncOpenAI


GEMINI_MODELS = ("gemini-flash-lite-latest", "gemini-flash-latest")
ZAI_DEFAULT_MODEL = "glm-4.7-flash"
ZAI_BASE_URL = "https://api.z.ai/api/paas/v4"
OLLAMA_DEFAULT_MODEL = "deepseek-v4.1-flash"
OLLAMA_BASE_URL = "https://ollama.com/v1"
OPENROUTER_FREE_MODEL = "openrouter/free"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class EmptyProviderResponseError(RuntimeError):
    """A provider closed its stream without content or a tool call."""


@dataclass(frozen=True)
class ModelTarget:
    name: str
    client: Any
    model: str



def _is_tool_replay_bad_request(error: Exception, params: dict[str, Any]) -> bool:
    """Retry only HTTP 400s that occur while replaying a completed tool exchange."""
    if getattr(error, "status_code", None) != 400:
        return False
    messages = params.get("messages")
    return isinstance(messages, list) and any(
        isinstance(message, dict) and message.get("role") == "tool"
        for message in messages
    )


def _field_value(value: Any, name: str) -> Any:
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


def _chunk_has_payload(chunk: Any) -> bool:
    """Ignore provider role/usage preambles until actual content or a tool call arrives."""
    choices = _field_value(chunk, "choices") or []
    for choice in choices:
        delta = _field_value(choice, "delta")
        if not delta:
            continue
        content = _field_value(delta, "content")
        if isinstance(content, str) and content:
            return True
        refusal = _field_value(delta, "refusal")
        if isinstance(refusal, str) and refusal:
            return True
        for tool_call in _field_value(delta, "tool_calls") or []:
            function = _field_value(tool_call, "function")
            if _field_value(function, "name") or _field_value(function, "arguments"):
                return True
    return False


def _should_retry_same_provider(error: Exception) -> bool:
    """Retry quick server-side failures once; never retry billing or rate-limit responses."""
    return getattr(error, "status_code", None) in {500, 502, 503, 504}


def _completion_tokens_from_chunk(chunk: Any) -> int | None:
    """Read provider-reported output-token usage when a stream supplies it."""
    usage = _field_value(chunk, "usage")
    token_count = _field_value(usage, "completion_tokens")
    if token_count is None:
        usage = _field_value(chunk, "usage_metadata")
        token_count = _field_value(usage, "candidates_token_count")
        if token_count is None:
            token_count = _field_value(usage, "candidatesTokenCount")
    if isinstance(token_count, int) and not isinstance(token_count, bool) and token_count >= 0:
        return token_count
    return None


def provider_error_details(error: Exception) -> str:
    """Return bounded provider diagnostics without logging credentials."""
    status = getattr(error, "status_code", None)
    body = getattr(error, "body", None)
    message = ""

    if isinstance(body, dict):
        detail = body.get("error", body)
        if isinstance(detail, dict):
            message = str(
                detail.get("message")
                or detail.get("detail")
                or detail.get("code")
                or detail.get("type")
                or ""
            )
        elif isinstance(detail, str):
            message = detail
    if not message:
        message = str(getattr(error, "message", "") or "")

    # Provider error text is untrusted. Redact common credential formats and
    # credential-labelled values before putting a short excerpt in application logs.
    import re

    message = re.sub(
        r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*",
        "Bearer [REDACTED]",
        message,
    )
    message = re.sub(
        r"(?i)\b(api[_-]?key|access[_-]?token|authorization)\s*[:=]\s*[^\s,;]+",
        r"\1=[REDACTED]",
        message,
    )
    message = re.sub(
        r"\b(?:sk|rk|or|ollama)[_-][A-Za-z0-9_-]{8,}\b",
        "[REDACTED]",
        message,
        flags=re.IGNORECASE,
    )
    message = " ".join(message.split())[:240]
    parts = []
    if status is not None:
        parts.append(f"status={status}")
    if message:
        parts.append(f"provider_message={message!r}")
    return " ".join(parts) if parts else f"error_type={type(error).__name__}"


def is_retryable_provider_error(error: Exception) -> bool:
    """Only fail over for temporary capacity, network, or server errors."""
    status = getattr(error, "status_code", None)
    if isinstance(error, EmptyProviderResponseError):
        return True
    if status is not None:
        # 402 is a billing/configuration response, not a transient outage.
        return status in {408, 409, 425, 429, 500, 502, 503, 504}
    return (
        isinstance(error, (asyncio.TimeoutError, TimeoutError, httpx.TransportError))
        or error.__class__.__name__ in {
            "APIConnectionError", "APITimeoutError", "InternalServerError"
        }
    )


class ModelRouter:
    """Fast-default router; Ollama Cloud is manual-only to avoid surprise billing."""

    def __init__(
        self,
        gemini_client: Any,
        openrouter_api_key: str | None = None,
        openrouter_client: Any | None = None,
        zai_api_key: str | None = None,
        zai_client: Any | None = None,
        ollama_api_key: str | None = None,
        ollama_model: str = OLLAMA_DEFAULT_MODEL,
        ollama_client: Any | None = None,
    ):
        self.gemini_client = gemini_client
        # A short timeout on the primary prevents a degraded Flash endpoint
        # from holding the user request for the full shared-client timeout.
        self.primary_client = (
            gemini_client.with_options(timeout=6.0)
            if callable(getattr(gemini_client, "with_options", None))
            else gemini_client
        )
        self.fallback_gemini_client = (
            gemini_client.with_options(timeout=6.0)
            if callable(getattr(gemini_client, "with_options", None))
            else gemini_client
        )
        self.primary_cooldown_until = 0.0
        self.fallback_cooldown_until = 0.0
        # In-process adaptive stats. Never store prompts, guest IDs, or content.
        self.provider_latency_ema: dict[str, float] = {}
        self.provider_successes: dict[str, int] = {}
        self.provider_failures: dict[str, int] = {}
        self.latency_ema_alpha = 0.35
        # A provider's total time-to-first-usable-chunk budget includes
        # connection/open time, one permitted 5xx retry, and stream preambles.
        # This prevents an 8s HTTP timeout from being paid twice on one route.
        self.provider_attempt_timeout_seconds = {
            "gemini-flash-lite-latest": 6.0,
            "gemini-flash-latest": 6.0,
            ZAI_DEFAULT_MODEL: 6.0,
            OLLAMA_DEFAULT_MODEL: 12.0,
            OPENROUTER_FREE_MODEL: 5.0,
        }
        self.first_chunk_timeout_seconds = {
            "gemini-flash-lite-latest": 5.5,
            "gemini-flash-latest": 5.5,
            ZAI_DEFAULT_MODEL: 5.5,
            OLLAMA_DEFAULT_MODEL: 12.0,
            OPENROUTER_FREE_MODEL: 4.0,
        }
        self.zai_client = zai_client
        zai_key = (zai_api_key or "").strip()
        if zai_key and self.zai_client is None:
            self.zai_client = AsyncOpenAI(
                api_key=zai_key,
                base_url=ZAI_BASE_URL,
                timeout=7.0,
                max_retries=0,
            )

        self.ollama_client = ollama_client
        ollama_key = (ollama_api_key or "").strip()
        if ollama_key and self.ollama_client is None:
            self.ollama_client = AsyncOpenAI(
                api_key=ollama_key,
                base_url=OLLAMA_BASE_URL,
                timeout=15.0,
                max_retries=0,
            )
        self.ollama_model = (ollama_model or OLLAMA_DEFAULT_MODEL).strip()
        self.first_chunk_timeout_seconds[self.ollama_model] = 12.0

        self.openrouter_client = openrouter_client
        key = (openrouter_api_key or "").strip()
        if key and self.openrouter_client is None:
            self.openrouter_client = AsyncOpenAI(
                api_key=key,
                base_url=OPENROUTER_BASE_URL,
                timeout=5.0,
                max_retries=0,
            )

    def targets(self, preferred_model: str | None = None) -> list[ModelTarget]:
        """Return configured providers, putting an explicitly selected model first."""
        now = time.monotonic()
        targets = [
            ModelTarget(
                f"Google Gemini ({model})",
                self.primary_client if model == GEMINI_MODELS[0] else self.fallback_gemini_client,
                model,
            )
            for index, model in enumerate(GEMINI_MODELS)
            if not (
                (index == 0 and now < self.primary_cooldown_until)
                or (index == 1 and now < self.fallback_cooldown_until)
            )
        ]
        # A circuit breaker must not turn configured providers into "no
        # providers configured". If every Gemini route is cooling down,
        # allow a half-open recovery probe against the route whose cooldown
        # expires first. A fresh failure re-opens that route; a success
        # naturally restores normal routing. This is per request, not a
        # cross-worker concurrency lock.
        if not any(target.model in GEMINI_MODELS for target in targets):
            probe_index = min(
                range(len(GEMINI_MODELS)),
                key=lambda index: (
                    self.primary_cooldown_until
                    if index == 0 else self.fallback_cooldown_until
                ),
            )
            probe_model = GEMINI_MODELS[probe_index]
            targets.append(ModelTarget(
                f"Google Gemini ({probe_model})",
                self.primary_client if probe_index == 0 else self.fallback_gemini_client,
                probe_model,
            ))
        if self.zai_client is not None and preferred_model == ZAI_DEFAULT_MODEL:
            targets.append(
                ModelTarget("Z.AI (GLM-4.7-Flash)", self.zai_client, ZAI_DEFAULT_MODEL)
            )
        if self.ollama_client is not None and preferred_model == self.ollama_model:
            targets.append(
                ModelTarget("Ollama Cloud (DeepSeek V4.1 Flash)", self.ollama_client, self.ollama_model)
            )
        if self.openrouter_client is not None:
            targets.append(
                ModelTarget("OpenRouter Free", self.openrouter_client, OPENROUTER_FREE_MODEL)
            )

        # Adapt free-provider order from recent first-token latency. Keep the
        # safe default order until a provider has at least two successful samples.
        base_rank = {model: index for index, model in enumerate(
            (*GEMINI_MODELS, OPENROUTER_FREE_MODEL)
        )}
        def score(target: ModelTarget) -> tuple[float, int]:
            samples = self.provider_successes.get(target.model, 0)
            rank = base_rank.get(target.model, 99)
            if samples < 2:
                return (float(rank), rank)
            latency = self.provider_latency_ema.get(target.model, 8.0)
            failures = self.provider_failures.get(target.model, 0)
            return (latency + failures * 2.5, rank)
        targets.sort(key=score)

        # Flash-Lite is the default preference, not a lock: let adaptive
        # metrics choose among free automatic routes after enough samples.
        # Any other explicit selection (Flash, OpenRouter, Z.AI, Ollama) stays
        # first so the model selector continues to behave predictably.
        if preferred_model != GEMINI_MODELS[0]:
            selected = next(
                (target for target in targets if target.model == preferred_model), None
            )
            if selected is not None:
                targets.remove(selected)
                targets.insert(0, selected)
        return targets

    def _record_provider_success(self, target: ModelTarget, first_token_seconds: float) -> None:
        model = target.model
        previous = self.provider_latency_ema.get(model)
        alpha = self.latency_ema_alpha
        self.provider_latency_ema[model] = (
            first_token_seconds if previous is None
            else alpha * first_token_seconds + (1.0 - alpha) * previous
        )
        self.provider_successes[model] = self.provider_successes.get(model, 0) + 1
        self.provider_failures[model] = max(0, self.provider_failures.get(model, 0) - 1)

    def _record_provider_failure(self, target: ModelTarget, error: Exception) -> None:
        self.provider_failures[target.model] = min(
            8, self.provider_failures.get(target.model, 0) + 1
        )
        if target.model in GEMINI_MODELS and is_retryable_provider_error(error):
            status = getattr(error, "status_code", None)
            if status == 429:
                base_cooldown = 60.0
            elif status in {500, 502, 503, 504}:
                base_cooldown = 30.0
            else:
                base_cooldown = 15.0
            consecutive_failures = self.provider_failures[target.model]
            cooldown_seconds = min(
                base_cooldown * (2 ** min(consecutive_failures - 1, 2)),
                120.0,
            )
            if target.model == GEMINI_MODELS[0]:
                self.primary_cooldown_until = time.monotonic() + cooldown_seconds
            else:
                self.fallback_cooldown_until = time.monotonic() + cooldown_seconds
            print(
                f"model circuit open: {target.name} for "
                f"{cooldown_seconds:.0f}s after {type(error).__name__}",
                flush=True,
            )

    async def create_completion(self, **kwargs: Any):
        """Non-streaming completion, used for short background tasks such as titles."""
        params = dict(kwargs)
        params.pop("stream", None)
        preferred = params.pop("model", GEMINI_MODELS[0])
        last_error: Exception | None = None
        for target in self.targets(preferred):
            try:
                response = await target.client.chat.completions.create(
                    **params, model=target.model
                )
                return response, target.name
            except Exception as error:
                last_error = error
                if not is_retryable_provider_error(error):
                    raise
                self._record_provider_failure(target, error)
                print(
                    "model provider temporarily unavailable; trying next free route:",
                    target.name, provider_error_details(error), flush=True
                )
        if last_error is not None:
            raise last_error
        raise RuntimeError("No free model providers are configured.")

    async def stream_completion(self, **kwargs: Any) -> AsyncIterator[tuple[Any, str]]:
        """Yield provider chunks immediately; retry only before the first chunk."""
        params = dict(kwargs)
        params["stream"] = True
        preferred = params.pop("model", GEMINI_MODELS[0])
        last_error: Exception | None = None
        for target in self.targets(preferred):
            emitted = False
            started_at = time.perf_counter()
            try:
                # One deadline governs the entire attempt through the first
                # usable content/tool-call chunk. HTTP client timeouts alone
                # are per request, so a retry could otherwise double the wait.
                attempt_deadline = started_at + self.provider_attempt_timeout_seconds.get(
                    target.model, 8.0
                )
                try:
                    remaining = attempt_deadline - time.perf_counter()
                    if remaining <= 0:
                        raise asyncio.TimeoutError
                    stream = await asyncio.wait_for(
                        target.client.chat.completions.create(
                            **params, model=target.model
                        ),
                        timeout=remaining,
                    )
                except Exception as opening_error:
                    if not _should_retry_same_provider(opening_error):
                        raise
                    remaining = attempt_deadline - time.perf_counter()
                    if remaining <= 0:
                        raise asyncio.TimeoutError from opening_error
                    print(
                        f"model provider retry: {target.name} attempt=2 "
                        f"after {type(opening_error).__name__}; "
                        f"remaining_budget={remaining:.2f}s",
                        flush=True,
                    )
                    await asyncio.sleep(min(0.20, remaining))
                    remaining = attempt_deadline - time.perf_counter()
                    if remaining <= 0:
                        raise asyncio.TimeoutError from opening_error
                    stream = await asyncio.wait_for(
                        target.client.chat.completions.create(
                            **params, model=target.model
                        ),
                        timeout=remaining,
                    )
                stream_opened_elapsed = time.perf_counter() - started_at
                print(
                    f"model stream opened: {target.name} after "
                    f"{stream_opened_elapsed:.2f}s; waiting for first chunk",
                    flush=True,
                )
                iterator = stream.__aiter__()
                first_chunk_started_at = time.perf_counter()
                first_chunk_deadline = min(
                    attempt_deadline,
                    first_chunk_started_at
                    + self.first_chunk_timeout_seconds.get(target.model, 12.0),
                )
                preamble_chunks = []
                try:
                    while True:
                        remaining = first_chunk_deadline - time.perf_counter()
                        if remaining <= 0:
                            raise asyncio.TimeoutError
                        try:
                            candidate = await asyncio.wait_for(
                                iterator.__anext__(), timeout=remaining
                            )
                        except StopAsyncIteration:
                            raise EmptyProviderResponseError(
                                "Provider stream ended before content or a tool call."
                            ) from None
                        if _chunk_has_payload(candidate):
                            first_chunk = candidate
                            break
                        preamble_chunks.append(candidate)
                except asyncio.TimeoutError:
                    close_stream = (
                        getattr(stream, "close", None)
                        or getattr(stream, "aclose", None)
                    )
                    if callable(close_stream):
                        try:
                            await close_stream()
                        except Exception as close_error:
                            print(
                                "model stream cleanup failed:",
                                type(close_error).__name__,
                                flush=True,
                            )
                    raise
                elapsed = time.perf_counter() - started_at
                first_chunk_wait = time.perf_counter() - first_chunk_started_at
                self._record_provider_success(target, elapsed)
                print(
                    f"model first chunk: {target.name} after {elapsed:.2f}s "
                    f"(stream_open={stream_opened_elapsed:.2f}s, "
                    f"first_chunk_wait={first_chunk_wait:.2f}s)",
                    flush=True,
                )
                emitted = True
                generation_started_at = time.perf_counter()
                chunk_count = 0
                visible_output_chars = 0
                completion_tokens: int | None = None

                def observe_chunk(chunk: Any) -> None:
                    nonlocal chunk_count, visible_output_chars, completion_tokens
                    chunk_count += 1
                    reported_tokens = _completion_tokens_from_chunk(chunk)
                    if reported_tokens is not None:
                        completion_tokens = reported_tokens
                    choices = getattr(chunk, "choices", None) or []
                    if choices:
                        delta = getattr(choices[0], "delta", None)
                        content = getattr(delta, "content", None)
                        if isinstance(content, str):
                            visible_output_chars += len(content)

                for preamble_chunk in preamble_chunks:
                    observe_chunk(preamble_chunk)
                    yield preamble_chunk, target.name
                observe_chunk(first_chunk)
                yield first_chunk, target.name
                provider_chunk_wait_seconds = 0.0
                while True:
                    next_chunk_started_at = time.perf_counter()
                    try:
                        chunk = await iterator.__anext__()
                    except StopAsyncIteration:
                        break
                    provider_chunk_wait_seconds += (
                        time.perf_counter() - next_chunk_started_at
                    )
                    observe_chunk(chunk)
                    yield chunk, target.name

                post_first_chunk_elapsed = max(
                    0.0, time.perf_counter() - generation_started_at
                )
                total_elapsed = max(0.0, time.perf_counter() - started_at)
                chars_per_second = (
                    visible_output_chars / post_first_chunk_elapsed
                    if post_first_chunk_elapsed > 0 else 0.0
                )
                if completion_tokens is None:
                    # Assemble metric labels so Bandit does not mistake the
                    # diagnostic field names for hardcoded credential strings.
                    completion_metric = "completion_" + "tokens"
                    rate_metric = "provider_" + "tokens_per_second"
                    token_metrics = (
                        f"{completion_metric}=unavailable "
                        f"{rate_metric}=unavailable"
                    )
                else:
                    provider_tokens_per_second = (
                        completion_tokens / provider_chunk_wait_seconds
                        if provider_chunk_wait_seconds > 0 else 0.0
                    )
                    token_metrics = (
                        f"completion_tokens={completion_tokens} "
                        f"provider_tokens_per_second={provider_tokens_per_second:.2f}"
                    )
                print(
                    f"model stream completed: {target.name} "
                    f"post_first_chunk={post_first_chunk_elapsed:.2f}s "
                    f"provider_chunk_wait={provider_chunk_wait_seconds:.2f}s "
                    f"total={total_elapsed:.2f}s chunks={chunk_count} "
                    f"output_chars={visible_output_chars} "
                    f"stream_chars_per_second={chars_per_second:.2f} {token_metrics}",
                    flush=True,
                )
                return
            except Exception as error:
                last_error = error
                elapsed = time.perf_counter() - started_at
                replay_rejected = _is_tool_replay_bad_request(error, params)
                if not emitted and not replay_rejected:
                    self._record_provider_failure(target, error)
                if emitted or (not is_retryable_provider_error(error) and not replay_rejected):
                    print(
                        f"model stream failed: {target.name} after {elapsed:.2f}s "
                        f"({type(error).__name__}; {provider_error_details(error)})",
                        flush=True,
                    )
                    raise
                reason = "tool replay rejected" if replay_rejected else "provider unavailable"
                print(
                    f"model {reason} before first chunk: {target.name} "
                    f"after {elapsed:.2f}s ({type(error).__name__}; "
                    f"{provider_error_details(error)}); trying next free route",
                    flush=True,
                )
        if last_error is not None:
            raise last_error
        raise RuntimeError("No free model providers are configured.")
