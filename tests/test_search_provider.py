import sys
import types
import unittest
from unittest.mock import patch

from search_provider import SEARCH_BACKENDS, search_text


class SearchProviderTests(unittest.TestCase):
    def test_tries_next_backend_after_provider_exception(self):
        calls = []

        class FakeDDGS:
            def __init__(self, timeout):
                self.timeout = timeout

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def text(self, query, max_results, backend):
                calls.append((query, max_results, backend))
                if backend == SEARCH_BACKENDS[0]:
                    raise RuntimeError("provider unavailable")
                return [{"title": "Result", "href": "https://example.com"}]

        fake_module = types.SimpleNamespace(DDGS=FakeDDGS)
        with patch.dict(sys.modules, {"ddgs": fake_module}):
            results = search_text("public test query")

        self.assertEqual(results, [{"title": "Result", "href": "https://example.com"}])
        self.assertEqual([call[2] for call in calls], list(SEARCH_BACKENDS[:2]))
        self.assertTrue(all(call[1] == 5 for call in calls))

    def test_returns_empty_list_when_all_backends_fail(self):
        calls = []

        class FakeDDGS:
            def __init__(self, timeout):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def text(self, query, max_results, backend):
                calls.append(backend)
                raise RuntimeError("provider unavailable")

        fake_module = types.SimpleNamespace(DDGS=FakeDDGS)
        with patch.dict(sys.modules, {"ddgs": fake_module}):
            results = search_text("public test query")

        self.assertEqual(results, [])
        self.assertEqual(calls, list(SEARCH_BACKENDS))


if __name__ == "__main__":
    unittest.main()
