"""Defensive browser response headers for the public Nimi app."""

from pathlib import Path


_INLINE_ATTACHMENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}


def _has_expected_signature(path: Path, suffix: str) -> bool:
    """Require file bytes to match the allowlisted inline format."""
    try:
        with path.open("rb") as handle:
            header = handle.read(1024)
    except OSError:
        return False

    if suffix == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if suffix == ".webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    if suffix == ".pdf":
        return b"%PDF-" in header
    return False


def private_attachment_policy(path: str | Path) -> tuple[str, str, dict[str, str]]:
    """Return a safe MIME, disposition and CSP for a signed private attachment.

    Only raster images and PDF with matching file signatures are eligible for
    inline display. Everything else is downloaded as opaque bytes, even when
    an active or malformed file has been given an allowlisted extension.
    """
    file_path = Path(path)
    suffix = file_path.suffix.lower()
    media_type = _INLINE_ATTACHMENT_TYPES.get(suffix)
    if media_type and _has_expected_signature(file_path, suffix):
        return media_type, "inline", {
            "Content-Security-Policy": "sandbox; default-src 'none'",
        }
    return "application/octet-stream", "attachment", {
        "Content-Security-Policy": "sandbox; default-src 'none'",
    }


def build_security_headers(is_https: bool = False) -> dict[str, str]:
    """Return headers that do not interfere with Chainlit's scripts or sockets."""
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "frame-ancestors 'self' https://dashboard.blitz.cloud https://*.blitz.cloud https://*.prod.page",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "X-Permitted-Cross-Domain-Policies": "none",
    }
    if is_https:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return headers
