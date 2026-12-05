import os
import unittest
from unittest.mock import patch

import httpx
import search_provider
from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException


class SearchProviderTests(unittest.TestCase):
    def test_safe_xml_parser_rejects_entity_expansion_payload(self):
        malicious = '''<?xml version="1.0"?>
        <!DOCTYPE data [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
        <data>&xxe;</data>'''
        with self.assertRaises(DefusedXmlException):
            SafeET.fromstring(malicious)

    def test_rejects_unsafe_searxng_endpoints(self):
        for endpoint in (
            "http://search.example.com",
            "https://localhost",
            "https://search.local",
            "https://user:pass@search.example.com",
            "https://search.example.com:8443",
            "https://127.0.0.1",
        ):
            self.assertEqual(search_provider._safe_searxng_endpoint(endpoint), "")

    def test_accepts_https_searxng_endpoint_and_path(self):
        self.assertEqual(
            search_provider._safe_searxng_endpoint("https://search.example.com/searx/"),
            "https://search.example.com/searx",
        )

    def test_merges_independent_providers_and_deduplicates_urls(self):
        with patch.dict(os.environ, {"NIMI_SEARXNG_URLS": ""}, clear=False):
            with (
                patch.object(search_provider, "_wikipedia_search", return_value=[
                    {"title": "Wiki", "href": "https://example.com/wiki", "provider": "Wikipedia"}
                ]),
                patch.object(search_provider, "_ddgs_search", return_value=[
                    {"title": "Duplicate", "href": "https://example.com/wiki", "provider": "DDGS"},
                    {"title": "Web", "href": "https://example.org/article", "provider": "DDGS"},
                ]),
            ):
                results = search_provider.search_text("public test query")

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["provider"], "Wikipedia")
        self.assertEqual(results[1]["provider"], "DDGS")

    def test_one_provider_failure_does_not_block_another(self):
        with (
            patch.object(search_provider, "_wikipedia_search", side_effect=RuntimeError("offline")),
            patch.object(search_provider, "_ddgs_search", return_value=[
                {"title": "Available", "href": "https://example.org", "provider": "DDGS"}
            ]),
        ):
            results = search_provider.search_text("public test query")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "Available")

    def test_google_news_provider_survives_ddgs_backend_failure(self):
        with (
            patch.object(search_provider, "_wikipedia_search", return_value=[]),
            patch.object(search_provider, "_google_news_rss_search", return_value=[
                {"title": "Independent news result", "href": "https://news.example.org/story",
                 "body": "A test result", "provider": "Google News RSS"}
            ]),
            patch.object(search_provider, "_ddgs_search", side_effect=RuntimeError("offline")),
        ):
            results = search_provider.search_text("latest news public test query")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["provider"], "Google News RSS")

    def test_google_news_provider_is_not_called_for_general_queries(self):
        with (
            patch.object(search_provider, "_wikipedia_search", return_value=[]),
            patch.object(search_provider, "_google_news_rss_search") as news,
            patch.object(search_provider, "_ddgs_search", return_value=[]),
        ):
            search_provider.search_text("explain how photosynthesis works")
        news.assert_not_called()

    def test_ddgs_uses_single_auto_backend_request(self):
        class FakeDDGS:
            def __init__(self, timeout):
                self.timeout = timeout

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def text(self, query, max_results, backend):
                self.call = (query, max_results, backend)
                return [{"title": "Result", "href": "https://example.org"}]

        with patch("ddgs.DDGS", FakeDDGS):
            rows = search_provider._ddgs_search("test query")
        self.assertEqual(rows[0]["provider"], "DuckDuckGo-compatible")

    def test_http_status_failures_are_logged_without_query_or_url(self):
        request = httpx.Request("GET", "https://example.org/search")
        response = httpx.Response(429, request=request)
        error = httpx.HTTPStatusError("rate limited", request=request, response=response)
        with (
            patch.object(search_provider, "_wikipedia_search", side_effect=error),
            patch.object(search_provider, "_ddgs_search", return_value=[
                {"title": "Fallback", "href": "https://results.example.org", "provider": "DDGS"}
            ]),
            patch("builtins.print") as log,
        ):
            rows = search_provider.search_text("private test query")
        self.assertEqual(rows[0]["title"], "Fallback")
        self.assertTrue(any("wikipedia:http_429" in str(call.args) for call in log.call_args_list))
        self.assertFalse(any("private test query" in str(call.args) for call in log.call_args_list))

    def test_google_news_rss_follows_same_host_redirect(self):
        request = httpx.Request("GET", "https://news.google.com/rss/search?redirected=1")
        response = httpx.Response(
            200,
            request=request,
            content=b'<?xml version="1.0"?><rss><channel><item>'
                   b'<title>Redirected story</title><link>https://publisher.example/story</link>'
                   b'<description>Current reporting</description></item></channel></rss>',
        )
        with patch("search_provider.httpx.get", return_value=response) as get:
            rows = search_provider._google_news_rss_search("latest news test")
        self.assertEqual(rows[0]["title"], "Redirected story")
        self.assertTrue(get.call_args.kwargs["follow_redirects"])

    def test_google_news_rss_rejects_redirect_outside_news_host(self):
        request = httpx.Request("GET", "https://news.google.com/rss/search?redirected=1")
        redirected_request = httpx.Request("GET", "https://example.org/redirected")
        response = httpx.Response(200, request=redirected_request, content=b"<rss/>")
        with patch("search_provider.httpx.get", return_value=response):
            with self.assertRaisesRegex(ValueError, "outside its expected host"):
                search_provider._google_news_rss_search("latest news test")

    def test_news_queries_do_not_use_wikipedia_as_current_news(self):
        with (
            patch.object(search_provider, "_google_news_rss_search", return_value=[
                {"title": "Current story", "href": "https://news.example/story",
                 "provider": "Google News RSS"}
            ]),
            patch.object(search_provider, "_ddgs_search", return_value=[]),
            patch.object(search_provider, "_wikipedia_search") as wiki,
        ):
            rows = search_provider.search_text("latest AI news")
        wiki.assert_not_called()
        self.assertEqual([row["title"] for row in rows], ["Current story"])

    def test_ddgs_failure_diagnostic_omits_exception_message(self):
        class WrappedError(Exception):
            pass
        class RootError(Exception):
            pass
        wrapped = WrappedError("private query https://private.example/path")
        wrapped.__cause__ = RootError("sensitive details")
        with (
            patch.object(search_provider, "_wikipedia_search", return_value=[]),
            patch.object(search_provider, "_ddgs_search", side_effect=wrapped),
            patch("builtins.print") as log,
        ):
            search_provider.search_text("latest news")
        output = " ".join(str(call.args) for call in log.call_args_list)
        self.assertIn("ddgs:WrappedError(cause=RootError)", output)
        self.assertNotIn("private query", output)
        self.assertNotIn("private.example", output)

    def test_invalid_query_is_rejected_without_network(self):
        self.assertEqual(search_provider.search_text(""), [])
        self.assertEqual(search_provider.search_text("x" * 301), [])


if __name__ == "__main__":
    unittest.main()
