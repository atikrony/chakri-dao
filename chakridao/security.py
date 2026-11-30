"""Secrets, encryption at rest and session tokens.

One environment variable, APP_SECRET (a long random string), is the root of everything:
separate keys for encryption and for user ids are derived from it.
Locally a random secret is created in .localdata/secret.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from cryptography.fernet import Fernet, InvalidToken

from .store import ROOT, StoreError

_lock = threading.Lock()
_secret: bytes | None = None
_fernet: Fernet | None = None


def _app_secret() -> bytes:
    global _secret
    with _lock:
        if _secret is None:
            env = os.environ.get("APP_SECRET", "")
            if env:
                if len(env) < 32:
                    raise StoreError("APP_SECRET must be at least 32 characters")
                _secret = env.encode()
            elif os.environ.get("VERCEL"):
                raise StoreError("APP_SECRET is not set in the Vercel project settings")
            else:
                f = ROOT / ".localdata" / "secret"
                f.parent.mkdir(parents=True, exist_ok=True)
                if not f.exists():
                    f.write_text(secrets.token_urlsafe(48), encoding="utf-8")
                _secret = f.read_text(encoding="utf-8").strip().encode()
        return _secret


def _derive(label: str) -> bytes:
    return hmac.new(_app_secret(), label.encode(), hashlib.sha256).digest()


def _f() -> Fernet:
    global _fernet
    if _fernet is None:
        _fernet = Fernet(base64.urlsafe_b64encode(_derive("encryption-v1")))
    return _fernet


def encrypt_bytes(data: bytes) -> str:
    return _f().encrypt(data).decode("ascii")


def decrypt_bytes(token: str) -> bytes:
    try:
        return _f().decrypt(token.encode("ascii"))
    except InvalidToken as e:
        raise StoreError("stored data could not be decrypted (was APP_SECRET changed?)") from e


def encrypt_json(obj) -> str:
    return encrypt_bytes(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def decrypt_json(token: str):
    return json.loads(decrypt_bytes(token))


def user_id(google_sub: str) -> str:
    """Stable, non-reversible id for a Google account (used in storage keys)."""
    return hmac.new(_derive("user-id-v1"), google_sub.encode(), hashlib.sha256).hexdigest()[:32]


def new_token() -> str:
    """Session token: random part + issue time + signature. Forged or altered tokens are rejected
    before any database lookup."""
    rand = secrets.token_urlsafe(32)
    ts = str(int(time.time()))
    sig = hmac.new(_derive("session-v1"), f"{rand}.{ts}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"{rand}.{ts}.{sig}"


def check_token(token: str) -> int | None:
    """Return the token's issue time if the signature is valid, else None."""
    parts = token.split(".")
    if len(parts) != 3 or not parts[1].isdigit():
        return None
    good = hmac.new(_derive("session-v1"), f"{parts[0]}.{parts[1]}".encode(), hashlib.sha256).hexdigest()[:32]
    return int(parts[1]) if hmac.compare_digest(good, parts[2]) else None


def token_hash(token: str) -> str:
    """Sessions are stored under a hash of the cookie value, never the value itself."""
    return hashlib.sha256(token.encode()).hexdigest()
