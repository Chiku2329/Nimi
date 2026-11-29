import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from security import (
    GLOBAL_REQUESTS_PER_MINUTE,
    IP_BOOTSTRAPS_PER_MINUTE,
    REQUESTS_PER_MINUTE,
    _ip_bucket_key,
    allow_chat_request,
    allow_guest_bootstrap,
)


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "chat.db")
        with sqlite3.connect(self.db_path) as con:
            con.execute(
                """
                CREATE TABLE nimi_rate_limits (
                    user_key TEXT PRIMARY KEY,
                    window_start INTEGER NOT NULL,
                    request_count INTEGER NOT NULL
                )
                """
            )
        self.env = patch.dict(
            os.environ,
            {
                "DATA_DIR": self.temp_dir.name,
                "NIMI_GUEST_SECRET": "test-secret-" + ("x" * 40),
            },
            clear=True,
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp_dir.cleanup()

    def test_allows_limit_then_blocks_excess_requests(self):
        for _ in range(REQUESTS_PER_MINUTE):
            self.assertTrue(allow_chat_request("guest_a", now=120))
        self.assertFalse(allow_chat_request("guest_a", now=120))

    def test_limit_resets_in_next_minute(self):
        for _ in range(REQUESTS_PER_MINUTE + 1):
            allow_chat_request("guest_a", now=120)
        self.assertTrue(allow_chat_request("guest_a", now=180))

    def test_visitors_have_separate_limits(self):
        for _ in range(REQUESTS_PER_MINUTE):
            self.assertTrue(allow_chat_request("guest_a", now=120))
        self.assertTrue(allow_chat_request("guest_b", now=120))

    def test_global_limit_blocks_cookie_rotation_abuse(self):
        for index in range(GLOBAL_REQUESTS_PER_MINUTE):
            self.assertTrue(allow_chat_request(f"guest_{index}", now=120))
        self.assertFalse(allow_chat_request("guest_new_cookie", now=120))

    def test_guest_bootstrap_is_limited_per_ip(self):
        for _ in range(IP_BOOTSTRAPS_PER_MINUTE):
            self.assertTrue(allow_guest_bootstrap("203.0.113.10", now=120))
        self.assertFalse(allow_guest_bootstrap("203.0.113.10", now=120))

    def test_bootstrap_limit_resets_next_minute(self):
        for _ in range(IP_BOOTSTRAPS_PER_MINUTE + 1):
            allow_guest_bootstrap("203.0.113.10", now=120)
        self.assertTrue(allow_guest_bootstrap("203.0.113.10", now=180))

    def test_different_ips_have_independent_bootstrap_limits(self):
        for _ in range(IP_BOOTSTRAPS_PER_MINUTE):
            self.assertTrue(allow_guest_bootstrap("203.0.113.10", now=120))
        self.assertTrue(allow_guest_bootstrap("198.51.100.7", now=120))

    def test_database_key_does_not_expose_ip_address(self):
        key = _ip_bucket_key("203.0.113.10")
        self.assertNotIn("203.0.113.10", key)
        self.assertTrue(key.startswith("__nimi_ip_bootstrap__:"))

    def test_invalid_ip_is_rejected(self):
        with self.assertRaises(ValueError):
            allow_guest_bootstrap("not-an-ip", now=120)

    def test_missing_secret_fails_closed_for_ip_limit(self):
        with patch.dict(os.environ, {"DATA_DIR": self.temp_dir.name}, clear=True):
            with self.assertRaises(RuntimeError):
                allow_guest_bootstrap("203.0.113.10", now=120)

    def test_reserved_rate_limit_keys_cannot_be_used_as_guest_ids(self):
        with self.assertRaises(ValueError):
            allow_chat_request("__nimi_global_request_bucket__", now=120)
        with self.assertRaises(ValueError):
            allow_chat_request(_ip_bucket_key("203.0.113.10"), now=120)


if __name__ == "__main__":
    unittest.main()
