"""Password hashing for authentication. Stdlib only (PBKDF2-HMAC-SHA256 with a random salt) --
no extra dependency, since bcrypt/passlib wheels are not reliably available on this Python version."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets

_ALGORITHM = "pbkdf2_sha256"
_ITERATIONS = 600_000


def hash_password(password: str) -> str:
    """Stored format: "algorithm$iterations$salt_hex$hash_hex"."""
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"{_ALGORITHM}${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, password_hash: str) -> bool:
    """Uses the iteration count stored in the hash, so older hashes still verify."""
    try:
        algorithm, iterations, salt_hex, hash_hex = password_hash.split("$")
        if algorithm != _ALGORITHM:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations))
        return hmac.compare_digest(digest.hex(), hash_hex)
    except (ValueError, AttributeError):
        return False


def generate_token() -> str:
    """An opaque session id, not a password hash."""
    return secrets.token_urlsafe(32)
