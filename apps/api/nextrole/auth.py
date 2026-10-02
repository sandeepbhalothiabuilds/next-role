"""Small, dependency-free local authentication primitives.

This module is intentionally limited to username/password sessions for the
local and self-hosted profile. Hosted deployments should set
``NEXTROLE_AUTH_MODE=oidc`` and put an OIDC provider in front of the API; the
API must not pretend that an unconfigured social-login button is secure.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,119}$")
PBKDF2_ROUNDS = 310_000
TOKEN_TTL_SECONDS = 60 * 60 * 12


def normalize_username(value: str) -> str:
    return " ".join(value.strip().lower().split())


def valid_username(value: str) -> bool:
    return bool(USERNAME_RE.fullmatch(normalize_username(value)))


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ROUNDS)
    encode = lambda item: base64.urlsafe_b64encode(item).decode().rstrip("=")
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${encode(salt)}${encode(digest)}"


def verify_password(password: str, encoded: str | None) -> bool:
    try:
        scheme, rounds_text, salt_text, digest_text = (encoded or "").split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        rounds = int(rounds_text)
        decode = lambda item: base64.urlsafe_b64decode(item + "=" * (-len(item) % 4))
        expected = decode(digest_text)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), decode(salt_text), rounds)
        return hmac.compare_digest(actual, expected)
    except (TypeError, ValueError):
        return False


def _auth_secret() -> bytes:
    value = os.getenv("NEXTROLE_AUTH_SECRET", "")
    if len(value) < 32 or value.startswith("__"):
        if os.getenv("NEXTROLE_FAKE_AUTH", "true").lower() == "true":
            # This is only for the isolated local workspace profile. A hosted
            # deployment always fails closed until a real secret is supplied.
            return b"nextrole-local-development-secret-do-not-use-in-production"
        raise RuntimeError("NEXTROLE_AUTH_SECRET must be a random value of at least 32 characters")
    return value.encode()


def issue_token(user_id: str, ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    now = int(time.time())
    payload = {"sub": user_id, "iat": now, "exp": now + ttl_seconds}
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    body = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    signature = hmac.new(_auth_secret(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"


def verify_token(token: str | None) -> str | None:
    if not token or token.count(".") != 1:
        return None
    body, encoded_signature = token.split(".", 1)
    try:
        decode = lambda item: base64.urlsafe_b64decode(item + "=" * (-len(item) % 4))
        expected = hmac.new(_auth_secret(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, decode(encoded_signature)):
            return None
        payload = json.loads(decode(body))
        user_id = payload.get("sub")
        if not isinstance(user_id, str) or not user_id or int(payload.get("exp", 0)) <= int(time.time()):
            return None
        return user_id
    except (TypeError, ValueError, KeyError, json.JSONDecodeError, RuntimeError):
        return None
