"""FastAPI entry point that silently provisions private guest sessions."""

import asyncio
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from chainlit.server import _authenticate_user
from chainlit.user import User
from chainlit.utils import mount_chainlit

from chainlit_hardening import apply_chainlit_session_guard
from chainlit_compat import apply_chat_profile_config_compat
from response_security import build_security_headers, private_attachment_policy
from file_storage import get_storage_client
from health import check_database_ready
from static_asset_cache import cache_control_for_asset
from security import allow_guest_bootstrap

from guest_auth import (
    COOKIE_MAX_AGE,
    COOKIE_NAME,
    guest_identifier_from_cookie,
    make_guest_cookie,
)

# CVE-2026-86099 mitigation: validate client-supplied session ids before
# Chainlit can use them as filesystem directory names.
apply_chainlit_session_guard()
# Nimi profiles do not use Chainlit config_overrides; avoid Chainlit 2.12.0's
# run_until_complete call against the async profile callback on a live loop.
apply_chat_profile_config_compat()

# Chainlit serves its own UI/API. Disable FastAPI's unused interactive API
# documentation and schema endpoints to reduce public attack surface.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/healthz", include_in_schema=False)
async def liveness():
    """Report that the Nimi web process is running; no private data is inspected."""
    return {"status": "ok", "service": "nimi"}


@app.get("/readyz", include_in_schema=False)
async def readiness():
    """Report database connectivity without modifying chats, memories, or files."""
    try:
        await asyncio.to_thread(check_database_ready)
    except Exception as error:
        print("readiness check failed:", type(error).__name__, flush=True)
        raise HTTPException(status_code=503, detail="Service temporarily unavailable.") from None
    return {"status": "ready", "service": "nimi"}


@app.get("/private-storage/{object_key:path}", include_in_schema=False)
async def serve_private_attachment(object_key: str, expires: int, signature: str):
    """Serve an attachment only through a short-lived, signed storage URL."""
    try:
        path = get_storage_client().resolve_signed_file(object_key, expires, signature)
    except (ValueError, FileNotFoundError):
        # Do not reveal whether an object key exists to an unauthenticated caller.
        raise HTTPException(status_code=404, detail="Attachment not found.") from None

    media_type, disposition, safe_headers = private_attachment_policy(path)
    return FileResponse(
        path,
        media_type=media_type,
        filename=path.name,
        content_disposition_type=disposition,
        headers={
            **safe_headers,
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.middleware("http")
async def send_login_page_to_guest_auth(request: Request, call_next):
    # Chainlit redirects unauthenticated visitors to /login. Send browser
    # navigations through the silent guest bootstrap instead of showing a form.
    if request.url.path.rstrip("/") == "/login" and "text/html" in request.headers.get("accept", ""):
        response = RedirectResponse(url="/guest-auth", status_code=303)
    else:
        response = await call_next(request)

    # Add defensive browser headers to normal responses and redirects alike.
    response.headers.update(build_security_headers(is_https=request.url.scheme == "https"))

    # Apply caching only to public static files; private app/API data remains
    # governed by its existing no-store security headers.
    cache_policy = cache_control_for_asset(
        request.url.path, versioned=bool(request.query_params.get("v"))
    )
    if cache_policy:
        response.headers["Cache-Control"] = cache_policy
    return response


@app.get("/favicon", include_in_schema=False)
@app.get("/favicon.ico", include_in_schema=False)
@app.get("/favicon.svg", include_in_schema=False)
async def nimi_favicon():
    # Chainlit does not expose a favicon setting in config.toml. Serve Nimi's
    # own infinity mark at the conventional browser favicon URLs instead.
    icon_path = Path(__file__).resolve().parent / "public" / "nimi-infinity.svg"
    return FileResponse(
        icon_path,
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-cache, max-age=0"},
    )


@app.get("/favicon.png", include_in_schema=False)
async def nimi_favicon_png():
    icon_path = Path(__file__).resolve().parent / "public" / "icon-192.png"
    return FileResponse(
        icon_path,
        media_type="image/png",
        headers={"Cache-Control": "no-cache, max-age=0"},
    )


@app.get("/guest-auth")
async def guest_auth(request: Request):
    cookie_header = request.headers.get("cookie", "")
    identifier = guest_identifier_from_cookie(cookie_header)
    new_cookie = None
    if identifier is None:
        # Use the ASGI peer address after Uvicorn's trusted-proxy handling.
        # Never trust X-Forwarded-For directly in application code.
        client_ip = request.client.host if request.client else ""
        try:
            allowed = await asyncio.to_thread(allow_guest_bootstrap, client_ip)
        except Exception as error:
            print("guest bootstrap rate limit failed:", type(error).__name__, flush=True)
            return JSONResponse(
                {"error": "Guest authentication is temporarily unavailable."},
                status_code=503,
            )
        if not allowed:
            return JSONResponse(
                {"error": "Too many new guest sessions. Please wait a minute and try again."},
                status_code=429,
                headers={"Retry-After": "60", "Cache-Control": "no-store"},
            )
        new_cookie = make_guest_cookie()
        identifier = guest_identifier_from_cookie(f"{COOKIE_NAME}={new_cookie}")
    if identifier is None:
        # Fail closed; never fall back to a shared anonymous identity.
        return JSONResponse(
            {"error": "Guest authentication is unavailable. Please contact the site owner."},
            status_code=503,
        )

    response = await _authenticate_user(
        request,
        User(identifier=identifier, metadata={"role": "guest", "provider": "nimi"}),
        redirect_to_callback=True,
    )
    if new_cookie:
        response.set_cookie(
            key=COOKIE_NAME,
            value=new_cookie,
            max_age=COOKIE_MAX_AGE,
            httponly=True,
            secure=True,
            samesite="lax",
            path="/",
        )
    return response


mount_chainlit(app=app, target="app.py", path="/")
