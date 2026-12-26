"""Authentication models and JWT token utilities."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import base64
import json


SECRET_KEY = "dev-secret-change-in-production"


@dataclass
class User:
    """Represents a registered platform user."""

    id: int
    email: str
    password_hash: str
    tier: str = "free"
    is_active: bool = True


def hash_password(raw_password: str, salt: str = "codelens-salt") -> str:
    """Hash a raw password using SHA-256 with salt."""
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        raw_password.encode("utf-8"),
        salt.encode("utf-8"),
        100_000,
    )
    return base64.b64encode(digest).decode("ascii")


def verify_password(raw_password: str, expected_hash: str) -> bool:
    """Verify a plaintext password against its stored hash in constant time."""
    computed = hash_password(raw_password)
    return hmac.compare_digest(computed, expected_hash)


def issue_jwt_token(user: User, ttl_minutes: int = 60) -> str:
    """Create a signed bearer token carrying user identity and tier."""
    payload = {
        "sub": user.id,
        "email": user.email,
        "tier": user.tier,
        "exp": (datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)).isoformat(),
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    sig = hmac.new(SECRET_KEY.encode("utf-8"), encoded.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{encoded}.{sig}"


def verify_jwt_token(token: str) -> dict:
    """Validate token signature and expiration, returning the decoded payload."""
    if "." not in token:
        raise ValueError("Malformed bearer token")
    encoded, signature = token.rsplit(".", 1)
    expected = hmac.new(SECRET_KEY.encode("utf-8"), encoded.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise ValueError("Invalid token signature")
    payload = json.loads(base64.urlsafe_b64decode(encoded.encode("ascii")).decode("utf-8"))
    exp = datetime.fromisoformat(payload["exp"])
    if datetime.now(timezone.utc) > exp:
        raise ValueError("ERR_TOKEN_EXPIRED")
    return payload
