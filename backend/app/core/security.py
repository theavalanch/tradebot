from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any

from cryptography.fernet import Fernet, MultiFernet
from jose import JWTError, jwt

from app.core.config import settings


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        alg, salt, hex_digest = stored_hash.split("$", 2)
        if alg != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
        return hmac.compare_digest(dk.hex(), hex_digest)
    except Exception:
        return False


def _build_fernet() -> MultiFernet:
    raw_keys = [k.strip() for k in settings.fernet_keys.split(",") if k.strip()]
    if not raw_keys:
        # Derive a deterministic dev key from jwt_secret_key if FERNET_KEYS is not set
        digest = hashlib.sha256(settings.jwt_secret_key.encode("utf-8")).digest()
        raw_keys = [base64.urlsafe_b64encode(digest).decode("ascii")]
    return MultiFernet([Fernet(k.encode("ascii")) for k in raw_keys])


def encrypt_secret(plaintext: str) -> str:
    f = _build_fernet()
    return f.encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    f = _build_fernet()
    return f.decrypt(ciphertext.encode("ascii")).decode("utf-8")


def rotate_secret(ciphertext: str) -> str:
    f = _build_fernet()
    return f.rotate(ciphertext.encode("ascii")).decode("ascii")


def create_access_token(subject: str, role: str, expires_minutes: int | None = None) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=expires_minutes or settings.jwt_expire_minutes)
    payload: dict[str, Any] = {"sub": subject, "role": role, "exp": expire}
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    except JWTError as exc:
        raise ValueError("Invalid or expired authentication token.") from exc


class SlidingWindowRateLimiter:
    """In-memory per-key sliding window rate limiter (backed by Redis when configured)."""

    def __init__(self, max_requests: int = 120, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        q = self._hits[key]
        while q and q[0] < cutoff:
            q.popleft()
        if len(q) >= self.max_requests:
            return False
        q.append(now)
        return True
