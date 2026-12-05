import tempfile
import unittest
from pathlib import Path

from response_security import build_security_headers, private_attachment_policy


class ResponseSecurityHeaderTests(unittest.TestCase):
    def test_baseline_browser_security_headers_are_present(self):
        headers = build_security_headers()
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("X-Frame-Options", headers)
        self.assertEqual(
            headers["Content-Security-Policy"],
            "frame-ancestors 'self' https://dashboard.blitz.cloud https://*.blitz.cloud https://*.prod.page",
        )
        self.assertEqual(headers["Referrer-Policy"], "strict-origin-when-cross-origin")
        self.assertEqual(headers["Permissions-Policy"], "camera=(), microphone=(), geolocation=()")
        self.assertNotIn("Strict-Transport-Security", headers)

    def test_hsts_is_added_only_for_https_responses(self):
        headers = build_security_headers(is_https=True)
        self.assertEqual(
            headers["Strict-Transport-Security"],
            "max-age=31536000; includeSubDomains",
        )

    def test_only_matching_raster_images_and_pdf_can_be_inline(self):
        valid_files = (
            ("image.png", b"\x89PNG\r\n\x1a\n" + b"payload", "image/png"),
            ("photo.jpg", b"\xff\xd8\xff" + b"payload", "image/jpeg"),
            ("photo.jpeg", b"\xff\xd8\xff" + b"payload", "image/jpeg"),
            ("photo.webp", b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP" + b"payload", "image/webp"),
            ("document.pdf", b"%PDF-1.7\n" + b"payload", "application/pdf"),
        )
        with tempfile.TemporaryDirectory() as directory:
            for name, content, expected in valid_files:
                with self.subTest(name=name):
                    path = Path(directory) / name
                    path.write_bytes(content)
                    media_type, disposition, headers = private_attachment_policy(path)
                    self.assertEqual(media_type, expected)
                    self.assertEqual(disposition, "inline")
                    self.assertEqual(headers["Content-Security-Policy"], "sandbox; default-src 'none'")

    def test_allowlisted_extensions_with_mismatched_content_download(self):
        with tempfile.TemporaryDirectory() as directory:
            for name in ("image.png", "photo.jpg", "photo.webp", "document.pdf"):
                with self.subTest(name=name):
                    path = Path(directory) / name
                    path.write_text("<html>not the claimed file type</html>", encoding="utf-8")
                    media_type, disposition, headers = private_attachment_policy(path)
                    self.assertEqual(media_type, "application/octet-stream")
                    self.assertEqual(disposition, "attachment")
                    self.assertEqual(headers["Content-Security-Policy"], "sandbox; default-src 'none'")

    def test_active_and_unknown_formats_are_downloaded_as_opaque_bytes(self):
        for name in ("page.html", "image.svg", "notes.txt", "data.json", "script.js", "unknown.bin"):
            with self.subTest(name=name):
                media_type, disposition, headers = private_attachment_policy(name)
                self.assertEqual(media_type, "application/octet-stream")
                self.assertEqual(disposition, "attachment")
                self.assertEqual(headers["Content-Security-Policy"], "sandbox; default-src 'none'")


if __name__ == "__main__":
    unittest.main()
