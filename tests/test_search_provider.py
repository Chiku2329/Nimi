import os
import unittest
from unittest.mock import patch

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
            results = search_provider.search_text("public test query")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["provider"], "Google News RSS")

    def test_invalid_query_is_rejected_without_network(self):
        self.assertEqual(search_provider.search_text(""), [])
        self.assertEqual(search_provider.search_text("x" * 301), [])


if __name__ == "__main__":
    unittest.main()
