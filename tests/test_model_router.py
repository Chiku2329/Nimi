import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from model_router import (
    GEMINI_MODELS,
    OPENROUTER_FREE_MODEL,
    OLLAMA_DEFAULT_MODEL,
    ZAI_DEFAULT_MODEL,
    ModelRouter,
    is_retryable_provider_error,
)


class ProviderError(Exception):
    def __init__(self, status_code):
        self.status_code = status_code


class ChunkStream:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.index = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.index >= len(self.chunks):
            raise StopAsyncIteration
        chunk = self.chunks[self.index]
        self.index += 1
        return chunk


class DelayedStream:
    def __init__(self, delay):
        self.delay = delay
        self.sent = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.sent:
            raise StopAsyncIteration
        await asyncio.sleep(self.delay)
        self.sent = True
        return SimpleNamespace(
            choices=[SimpleNamespace(
                delta=SimpleNamespace(content="ok", refusal=None, tool_calls=[])
            )]
        )


class ModelRouterTests(unittest.IsolatedAsyncioTestCase):
    def make_client(self, side_effect):
        client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(create=AsyncMock(side_effect=side_effect))
            )
        )
        return client

    async def test_manually_selected_ollama_is_first(self):
        gemini = self.make_client([object()])
        ollama = self.make_client([object()])
        router = ModelRouter(gemini, ollama_client=ollama)
        self.assertEqual(router.targets("deepseek-v4.1-flash")[0].model, "deepseek-v4.1-flash")

    async def test_manually_selected_zai_is_first(self):
        gemini = self.make_client([object()])
        zai = self.make_client([object()])
        router = ModelRouter(gemini, zai_client=zai)
        self.assertEqual(router.targets(ZAI_DEFAULT_MODEL)[0].model, ZAI_DEFAULT_MODEL)

    async def test_zai_is_not_used_as_automatic_fallback(self):
        response = object()
        gemini = self.make_client([ProviderError(429), ProviderError(503)])
        zai = self.make_client([object()])
        openrouter = self.make_client([response])
        router = ModelRouter(gemini, zai_client=zai, openrouter_client=openrouter)
        result, route = await router.create_completion(messages=[])
        self.assertIs(result, response)
        self.assertEqual(route, "OpenRouter Free")
        self.assertEqual(zai.chat.completions.create.await_count, 0)
        self.assertEqual(openrouter.chat.completions.create.await_count, 1)

    async def test_ollama_is_not_used_as_an_automatic_fallback(self):
        response = object()
        gemini = self.make_client([ProviderError(429), ProviderError(503)])
        ollama = self.make_client([object()])
        openrouter = self.make_client([response])
        router = ModelRouter(
            gemini, ollama_client=ollama, openrouter_client=openrouter
        )
        result, route = await router.create_completion(messages=[])
        self.assertIs(result, response)
        self.assertEqual(route, "OpenRouter Free")
        self.assertEqual(ollama.chat.completions.create.await_count, 0)

    async def test_manually_selected_openrouter_is_first(self):
        gemini = self.make_client([object()])
        openrouter = self.make_client([object()])
        router = ModelRouter(gemini, openrouter_client=openrouter)
        self.assertEqual(router.targets(OPENROUTER_FREE_MODEL)[0].model, OPENROUTER_FREE_MODEL)

    async def test_flash_lite_is_first_by_default(self):
        gemini = self.make_client([RuntimeError("unused")])
        router = ModelRouter(gemini)
        self.assertEqual(router.targets()[0].model, "gemini-flash-lite-latest")
        self.assertEqual(router.targets()[1].model, "gemini-flash-latest")

    async def test_rate_limit_on_flash_lite_falls_back_to_flash(self):
        response = object()
        gemini = self.make_client([ProviderError(429), response])
        router = ModelRouter(gemini)
        result, route = await router.create_completion(messages=[])
        self.assertIs(result, response)
        self.assertIn("gemini-flash-latest", route)
        self.assertEqual(gemini.chat.completions.create.await_count, 2)

    async def test_manually_selected_ollama_is_used_when_requested(self):
        response = object()
        gemini = self.make_client([object()])
        ollama = self.make_client([response])
        router = ModelRouter(gemini, ollama_client=ollama)
        result, route = await router.create_completion(
            model=OLLAMA_DEFAULT_MODEL, messages=[]
        )
        self.assertIs(result, response)
        self.assertEqual(route, "Ollama Cloud (DeepSeek V4.1 Flash)")

    async def test_openrouter_is_used_after_gemini_routes_fail_without_ollama(self):
        response = object()
        gemini = self.make_client([ProviderError(429), ProviderError(503)])
        ollama = self.make_client([ProviderError(503)])
        openrouter = self.make_client([response])
        router = ModelRouter(
            gemini, openrouter_client=openrouter, ollama_client=ollama
        )
        result, route = await router.create_completion(messages=[])
        self.assertIs(result, response)
        self.assertEqual(route, "OpenRouter Free")
        self.assertEqual(
            ollama.chat.completions.create.await_count, 0
        )
        self.assertEqual(
            openrouter.chat.completions.create.await_args.kwargs["model"],
            OPENROUTER_FREE_MODEL,
        )

    async def test_optional_fallbacks_are_not_configured_without_keys(self):
        router = ModelRouter(self.make_client([]))
        self.assertEqual(len(router.targets()), 2)
        self.assertEqual(OLLAMA_DEFAULT_MODEL, "deepseek-v4.1-flash")

    async def test_authentication_error_does_not_trigger_fallback(self):
        gemini = self.make_client([ProviderError(401)])
        openrouter = self.make_client([object()])
        router = ModelRouter(gemini, openrouter_client=openrouter)
        with self.assertRaises(ProviderError):
            await router.create_completion(messages=[])
        self.assertEqual(openrouter.chat.completions.create.await_count, 0)

    async def test_paid_model_ids_are_never_in_router_targets(self):
        router = ModelRouter(
            self.make_client([]),
            openrouter_client=self.make_client([]),
            ollama_client=self.make_client([]),
        )
        model_ids = [target.model for target in router.targets("paid-model-name")]
        self.assertEqual(
            model_ids,
            [*GEMINI_MODELS, OPENROUTER_FREE_MODEL],
        )
        self.assertNotIn("paid-model-name", model_ids)

    async def test_payment_required_does_not_trigger_provider_fallback(self):
        gemini = self.make_client([ProviderError(402)])
        openrouter = self.make_client([object()])
        router = ModelRouter(gemini, openrouter_client=openrouter)
        with self.assertRaises(ProviderError):
            await router.create_completion(messages=[])
        self.assertEqual(gemini.chat.completions.create.await_count, 1)
        self.assertEqual(openrouter.chat.completions.create.await_count, 0)

    def test_provider_error_details_include_status_and_safe_message(self):
        from model_router import provider_error_details

        error = ProviderError(401)
        error.body = {"error": {"message": "Invalid API key"}}
        details = provider_error_details(error)
        self.assertIn("status=401", details)
        self.assertIn("Invalid API key", details)

    def test_provider_error_details_redact_credentials_and_bound_message(self):
        from model_router import provider_error_details

        error = ProviderError(403)
        error.body = {
            "error": {
                "message": "Bearer abc.def.ghi api_key=secret-value "
                "sk-1234567890abcdef " + ("x" * 400)
            }
        }
        details = provider_error_details(error)
        self.assertIn("status=403", details)
        self.assertNotIn("abc.def.ghi", details)
        self.assertNotIn("secret-value", details)
        self.assertNotIn("sk-1234567890abcdef", details)
        self.assertLess(len(details), 300)

    def test_only_transient_errors_are_retryable(self):
        for code in (408, 409, 425, 429, 500, 502, 503, 504):
            self.assertTrue(is_retryable_provider_error(ProviderError(code)))
        for code in (400, 401, 402, 403, 404):
            self.assertFalse(is_retryable_provider_error(ProviderError(code)))

    async def test_fallback_gemini_cooldown_skips_unhealthy_flash(self):
        gemini = self.make_client([ProviderError(503)])
        router = ModelRouter(gemini)
        with patch("model_router.time.monotonic", return_value=1000.0):
            router._record_provider_failure(
                router.targets()[1], ProviderError(503)
            )
            self.assertNotIn(
                "gemini-flash-latest",
                [target.model for target in router.targets()],
            )

    async def test_primary_cooldown_skips_flash_until_cooldown_expires(self):
        gemini = self.make_client([ProviderError(503), object()])
        router = ModelRouter(gemini)
        with patch("model_router.time.monotonic", return_value=1000.0):
            _, route = await router.create_completion(messages=[])
            self.assertIn("gemini-flash-latest", route)
            self.assertEqual(router.targets()[0].model, "gemini-flash-latest")
        with patch("model_router.time.monotonic", return_value=1121.0):
            self.assertEqual(router.targets()[0].model, "gemini-flash-lite-latest")

    async def test_all_gemini_circuits_open_still_allows_one_recovery_probe(self):
        response = object()
        gemini = self.make_client([response])
        router = ModelRouter(gemini)
        with patch("model_router.time.monotonic", return_value=1000.0):
            router.primary_cooldown_until = 1120.0
            router.fallback_cooldown_until = 1130.0
            targets = router.targets()
            self.assertEqual(len(targets), 1)
            self.assertEqual(targets[0].model, GEMINI_MODELS[0])
            result, route = await router.create_completion(messages=[])
        self.assertIs(result, response)
        self.assertIn(GEMINI_MODELS[0], route)
        self.assertEqual(gemini.chat.completions.create.await_count, 1)

    async def test_first_chunk_deadline_fails_over_to_openrouter_not_ollama(self):
        gemini = self.make_client([DelayedStream(0.05), DelayedStream(0.05)])
        ollama = self.make_client([DelayedStream(0)])
        openrouter = self.make_client([DelayedStream(0)])
        router = ModelRouter(
            gemini, ollama_client=ollama, openrouter_client=openrouter
        )
        router.first_chunk_timeout_seconds["gemini-flash-latest"] = 0.001
        router.first_chunk_timeout_seconds["gemini-flash-lite-latest"] = 0.001
        router.first_chunk_timeout_seconds[OPENROUTER_FREE_MODEL] = 0.1

        received_routes = []
        async for _, route in router.stream_completion(messages=[]):
            received_routes.append(route)

        self.assertEqual(received_routes, ["OpenRouter Free"])
        self.assertEqual(ollama.chat.completions.create.await_count, 0)
        self.assertEqual(openrouter.chat.completions.create.await_count, 1)

    async def test_primary_timeout_is_shortened_when_client_supports_options(self):
        gemini = self.make_client([])
        gemini.with_options = lambda **kwargs: SimpleNamespace(
            chat=gemini.chat, timeout=kwargs["timeout"]
        )
        router = ModelRouter(gemini)
        self.assertEqual(router.targets()[0].client.timeout, 6.0)
        self.assertEqual(router.targets()[1].client.timeout, 6.0)
        self.assertEqual(router.provider_attempt_timeout_seconds[GEMINI_MODELS[0]], 6.0)
        self.assertEqual(router.provider_attempt_timeout_seconds[GEMINI_MODELS[1]], 6.0)
        self.assertEqual(router.first_chunk_timeout_seconds[GEMINI_MODELS[0]], 5.5)
        self.assertEqual(router.first_chunk_timeout_seconds[GEMINI_MODELS[1]], 5.5)



    async def test_tool_replay_bad_request_falls_back_to_openrouter_free(self):
        gemini = self.make_client([ProviderError(400), ProviderError(400)])
        openrouter = self.make_client([DelayedStream(0)])
        router = ModelRouter(gemini, openrouter_client=openrouter)
        received_routes = []
        async for _, route in router.stream_completion(
            model=GEMINI_MODELS[0],
            messages=[
                {"role": "assistant", "tool_calls": [{"id": "call_1"}]},
                {"role": "tool", "tool_call_id": "call_1", "content": "search results"},
            ],
        ):
            received_routes.append(route)
        self.assertEqual(received_routes, ["OpenRouter Free"])
        self.assertEqual(gemini.chat.completions.create.await_count, 2)
        self.assertEqual(openrouter.chat.completions.create.await_count, 1)

    async def test_bad_request_without_tool_replay_does_not_fall_back(self):
        gemini = self.make_client([ProviderError(400)])
        openrouter = self.make_client([DelayedStream(0)])
        router = ModelRouter(gemini, openrouter_client=openrouter)
        with self.assertRaises(ProviderError):
            async for _ in router.stream_completion(messages=[{"role": "user", "content": "hello"}]):
                pass
        self.assertEqual(openrouter.chat.completions.create.await_count, 0)


    async def test_empty_provider_stream_fails_over_before_emitting_a_chunk(self):
        valid_stream = ChunkStream([
            SimpleNamespace(
                choices=[SimpleNamespace(
                    delta=SimpleNamespace(content="Recovered", refusal=None, tool_calls=[])
                )]
            )
        ])
        gemini = self.make_client([ChunkStream([]), valid_stream])
        router = ModelRouter(gemini)
        received = []
        async for chunk, route in router.stream_completion(messages=[]):
            received.append((chunk.choices[0].delta.content, route))
        self.assertEqual(received, [("Recovered", "Google Gemini (gemini-flash-latest)")])
        self.assertEqual(gemini.chat.completions.create.await_count, 2)

    async def test_usage_only_preamble_does_not_count_as_first_response_chunk(self):
        stream = ChunkStream([
            SimpleNamespace(choices=[], usage=SimpleNamespace(completion_tokens=2)),
            SimpleNamespace(
                choices=[SimpleNamespace(
                    delta=SimpleNamespace(content="Hello", refusal=None, tool_calls=[])
                )]
            ),
        ])
        gemini = self.make_client([stream])
        router = ModelRouter(gemini)
        chunks = []
        async for chunk, _route in router.stream_completion(messages=[]):
            chunks.append(chunk)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0].choices, [])
        self.assertEqual(chunks[1].choices[0].delta.content, "Hello")

    async def test_transient_server_error_is_retried_once_on_same_free_route(self):
        stream = ChunkStream([
            SimpleNamespace(
                choices=[SimpleNamespace(
                    delta=SimpleNamespace(content="Recovered", refusal=None, tool_calls=[])
                )]
            )
        ])
        gemini = self.make_client([ProviderError(503), stream])
        router = ModelRouter(gemini)
        with patch("model_router.asyncio.sleep", new=AsyncMock()):
            received = []
            async for chunk, route in router.stream_completion(messages=[]):
                received.append((chunk.choices[0].delta.content, route))
        self.assertEqual(received[0][0], "Recovered")
        self.assertEqual(received[0][1], "Google Gemini (gemini-flash-lite-latest)")
        self.assertEqual(gemini.chat.completions.create.await_count, 2)
        self.assertEqual(router.provider_failures.get("gemini-flash-lite-latest", 0), 0)

    async def test_stream_logs_generation_duration_and_provider_token_usage(self):
        stream = ChunkStream([
            SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content="Hello"))]
            ),
            SimpleNamespace(choices=[], usage=SimpleNamespace(completion_tokens=2)),
        ])
        gemini = self.make_client([stream])
        router = ModelRouter(gemini)

        with patch("builtins.print") as log:
            async for _chunk, _route in router.stream_completion(messages=[]):
                pass

        messages = [str(call.args[0]) for call in log.call_args_list]
        summary = next(line for line in messages if "model stream completed:" in line)
        self.assertIn("post_first_chunk=", summary)
        self.assertIn("output_chars=5", summary)
        self.assertIn("completion_tokens=2", summary)
        self.assertIn("provider_tokens_per_second=", summary)
        self.assertIn("stream_chars_per_second=", summary)

    async def test_stream_logs_separate_open_and_first_chunk_wait(self):
        stream = DelayedStream(0.01)
        gemini = self.make_client([stream])

        async def delayed_create(**kwargs):
            await asyncio.sleep(0.01)
            return stream

        gemini.chat.completions.create = AsyncMock(side_effect=delayed_create)
        router = ModelRouter(gemini)
        with patch("builtins.print") as log:
            async for _chunk, _route in router.stream_completion(messages=[]):
                pass

        messages = [str(call.args[0]) for call in log.call_args_list]
        self.assertTrue(any("model stream opened:" in line for line in messages))
        self.assertTrue(any(
            "stream_open=" in line and "first_chunk_wait=" in line
            for line in messages
        ))


if __name__ == "__main__":
    unittest.main()
