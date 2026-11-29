"""Shared per-guest, per-IP bootstrap, and global request limits for public Nimi."""

import hashlib
import hmac
import ipaddress
import os
import sqlite3
import time

from data_directory import resolve_data_dir

REQUESTS_PER_MINUTE = 10
IP_BOOTSTRAPS_PER_MINUTE = 30
GLOBAL_REQUESTS_PER_MINUTE = 120
_GLOBAL_KEY = "__nimi_global_request_bucket__"
_IP_KEY_PREFIX = "__nimi_ip_bootstrap__:"

_SQLITE_UPSERT = """
INSERT INTO nimi_rate_limits (user_key, window_start, request_count)
VALUES (?, ?, 1)
ON CONFLICT(user_key) DO UPDATE SET
    window_start = excluded.window_start,
    request_count = CASE
        WHEN nimi_rate_limits.window_start = excluded.window_start
        THEN nimi_rate_limits.request_count + 1
        ELSE 1
    END
"""
_SQLITE_SELECT = "SELECT request_count FROM nimi_rate_limits WHERE user_key = ?"

_POSTGRES_UPSERT = """
INSERT INTO nimi_rate_limits (user_key, window_start, request_count)
VALUES (%s, %s, 1)
ON CONFLICT (user_key) DO UPDATE SET
    window_start = EXCLUDED.window_start,
    request_count = CASE
        WHEN nimi_rate_limits.window_start = EXCLUDED.window_start
        THEN nimi_rate_limits.request_count + 1
        ELSE 1
    END
RETURNING request_count
"""
_POSTGRES_SELECT = "SELECT request_count FROM nimi_rate_limits WHERE user_key = %s"


def _next_count(cursor, user_key, window_start, sqlite_mode=False):
    """Increment one counter using static, parameterized SQL for each driver."""
    if sqlite_mode:
        cursor.execute(_SQLITE_UPSERT, (user_key, window_start))
        result = cursor.execute(_SQLITE_SELECT, (user_key,))
        return result.fetchone()[0]

    cursor.execute(_POSTGRES_UPSERT, (user_key, window_start))
    return cursor.fetchone()[0]


def _rate_limit_secret() -> bytes:
    """Use a dedicated secret where available; never persist raw client IPs."""
    guest_secret = os.environ.get("NIMI_GUEST_SECRET", "").strip()
    auth_secret = os.environ.get("CHAINLIT_AUTH_SECRET", "").strip()
    value = guest_secret or auth_secret
    if len(value) < 32:
        raise RuntimeError("A strong Nimi guest or Chainlit auth secret is required.")
    if guest_secret:
        return guest_secret.encode("utf-8")
    return hmac.new(
        auth_secret.encode("utf-8"),
        b"nimi-ip-rate-limit-v1",
        hashlib.sha256,
    ).digest()


def _ip_bucket_key(client_ip: str) -> str:
    """Return a keyed, non-reversible database key for a validated IP address."""
    if not isinstance(client_ip, str) or not client_ip or len(client_ip) > 64:
        raise ValueError("A valid client IP address is required.")
    try:
        normalized_ip = ipaddress.ip_address(client_ip).compressed
    except ValueError:
        raise ValueError("A valid client IP address is required.") from None
    digest = hmac.new(
        _rate_limit_secret(),
        normalized_ip.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return _IP_KEY_PREFIX + digest


def allow_guest_bootstrap(client_ip: str, now: float | None = None) -> bool:
    """Limit guest-cookie issuance per client IP without storing the IP itself.

    The caller must pass the ASGI peer address after the hosting proxy has
    applied its trusted-proxy policy. This function deliberately does not read
    X-Forwarded-For or other client-controlled forwarding headers.
    """
    bucket_key = _ip_bucket_key(client_ip)
    timestamp = int(time.time() if now is None else now)
    window_start = timestamp - (timestamp % 60)
    database_url = os.environ.get("DATABASE_URL", "").strip()

    if database_url:
        import psycopg2

        with psycopg2.connect(database_url) as con:
            with con.cursor() as cur:
                count = _next_count(cur, bucket_key, window_start)
                if count % 100 == 0:
                    cur.execute(
                        "DELETE FROM nimi_rate_limits WHERE window_start < %s",
                        (timestamp - 3600,),
                    )
    else:
        data_dir = resolve_data_dir()
        db_path = os.path.join(data_dir, "chat.db")
        with sqlite3.connect(db_path, timeout=10) as con:
            count = _next_count(con, bucket_key, window_start, sqlite_mode=True)
            if count % 100 == 0:
                con.execute(
                    "DELETE FROM nimi_rate_limits WHERE window_start < ?",
                    (timestamp - 3600,),
                )

    return count <= IP_BOOTSTRAPS_PER_MINUTE


def allow_chat_request(user_key: str, now: float | None = None) -> bool:
    """Atomically enforce both per-guest and shared global minute limits.

    The global bucket prevents trivial rate-limit evasion by repeatedly clearing
    anonymous cookies. PostgreSQL is shared across replicas; SQLite is used only
    for a single-instance local deployment. Database failures propagate so the
    caller can fail closed.
    """
    if (
        not isinstance(user_key, str)
        or not user_key
        or len(user_key) > 128
        or user_key == _GLOBAL_KEY
        or user_key.startswith(_IP_KEY_PREFIX)
    ):
        raise ValueError("A valid guest identifier is required.")

    timestamp = int(time.time() if now is None else now)
    window_start = timestamp - (timestamp % 60)

    database_url = os.environ.get("DATABASE_URL", "").strip()
    if database_url:
        import psycopg2

        with psycopg2.connect(database_url) as con:
            with con.cursor() as cur:
                guest_count = _next_count(cur, user_key, window_start)
                global_count = _next_count(cur, _GLOBAL_KEY, window_start)
                if global_count % 100 == 0:
                    cur.execute(
                        "DELETE FROM nimi_rate_limits WHERE window_start < %s",
                        (timestamp - 3600,),
                    )
    else:
        data_dir = resolve_data_dir()
        db_path = os.path.join(data_dir, "chat.db")
        with sqlite3.connect(db_path, timeout=10) as con:
            guest_count = _next_count(con, user_key, window_start, sqlite_mode=True)
            global_count = _next_count(con, _GLOBAL_KEY, window_start, sqlite_mode=True)
            if global_count % 100 == 0:
                con.execute(
                    "DELETE FROM nimi_rate_limits WHERE window_start < ?",
                    (timestamp - 3600,),
                )

    return (
        guest_count <= REQUESTS_PER_MINUTE
        and global_count <= GLOBAL_REQUESTS_PER_MINUTE
    )
