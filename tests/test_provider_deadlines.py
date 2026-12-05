import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from model_router import GEMINI_MODELS, ModelRouter


class ProviderError(Exception):
    def __init__(self, status_code):
        self.status_code = status_code


class ChunkStream:
    def __init__(self, content):
        self.content = content
        self.sent = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.sent:
            raise StopAsyncIteration
        self.sent = True
        return SimpleNamespace(
            choices=[SimpleNamespace(
                delta=SimpleNamespace(content=self.content, refusal=None, tool_calls=[])
            )]
        )


class DelayedStream:
    def __init__(self, delay, content="slow"):
        self.delay = delay
        self.content = content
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
                delta=SimpleNamespace(content=self.content, refusal=None, tool_calls=[])
            )]
        )


class ProviderDeadlineTests(unittest.IsolatedAsyncioTestCase):
    def make_router(self, create):
        client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(create=AsyncMock(side_effect=create))
            )
        )
        return ModelRouter(client), client

    async def test_open_and_first_chunk_share_one_provider_deadline(self):
        async def create(**kwargs):
            if kwargs["model"] == GEMINI_MODELS[0]:
                # Each phase is individually below 60ms, but together exceed it.
                await asyncio.sleep(0.035)
                return DelayedStream(0.04)
            return ChunkStream("Recovered from the second route")

        router, client = self.make_router(create)
        router.provider_attempt_timeout_seconds[GEMINI_MODELS[0]] = 0.06
        router.first_chunk_timeout_seconds[GEMINI_MODELS[0]] = 0.06
        router.provider_attempt_timeout_seconds[GEMINI_MODELS[1]] = 0.2
        router.first_chunk_timeout_seconds[GEMINI_MODELS[1]] = 0.2

        received = []
        async for chunk, route in router.stream_completion(messages=[]):
            received.append((chunk.choices[0].delta.content, route))

        self.assertEqual(
            received,
            [("Recovered from the second route", "Google Gemini (gemini-flash-latest)")],
        )
        self.assertEqual(client.chat.completions.create.await_count, 2)

    async def test_retry_and_second_open_are_inside_the_same_deadline(self):
        calls = {GEMINI_MODELS[0]: 0, GEMINI_MODELS[1]: 0}

        async def create(**kwargs):
            model = kwargs["model"]
            calls[model] += 1
            if model == GEMINI_MODELS[0]:
                if calls[model] == 1:
                    raise ProviderError(503)
                await asyncio.Event().wait()
                return ChunkStream("This should miss the first route deadline")
            return ChunkStream("Recovered without waiting for the slow retry")

        router, client = self.make_router(create)
        router.provider_attempt_timeout_seconds[GEMINI_MODELS[0]] = 0.08
        router.first_chunk_timeout_seconds[GEMINI_MODELS[0]] = 0.08
        router.provider_attempt_timeout_seconds[GEMINI_MODELS[1]] = 0.2
        router.first_chunk_timeout_seconds[GEMINI_MODELS[1]] = 0.2

        from unittest.mock import patch
        with patch("model_router.asyncio.sleep", new=AsyncMock()):
            received = []
            async for chunk, route in router.stream_completion(messages=[]):
                received.append((chunk.choices[0].delta.content, route))

        self.assertEqual(calls[GEMINI_MODELS[0]], 2)
        self.assertEqual(calls[GEMINI_MODELS[1]], 1)
        self.assertEqual(
            received,
            [(
                "Recovered without waiting for the slow retry",
                "Google Gemini (gemini-flash-latest)",
            )],
        )
        self.assertEqual(client.chat.completions.create.await_count, 3)


if __name__ == "__main__":
    unittest.main()
