"""Defensive browser response headers for the public Nimi app."""

from pathlib import Path


_INLINE_ATTACHMENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}


def private_attachment_policy(path: str | Path) -> tuple[str, str, dict[str, str]]:
    """Return a safe MIME, disposition and CSP for a signed private attachment.

    Only raster images and PDF are eligible for inline display. Everything else
    is downloaded as opaque bytes so active content cannot execute on Nimi's
    origin, regardless of the filename's guessed MIME type.
    """
    suffix = Path(path).suffix.lower()
    media_type = _INLINE_ATTACHMENT_TYPES.get(suffix)
    if media_type:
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
