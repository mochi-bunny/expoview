"""Sign-in tokens."""

import hashlib
import hmac
import os
import time

SECRET = os.environ.get("SHOP_SECRET", "").encode() or os.urandom(32)


def _sign(payload: str) -> str:
    return hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()


def create_token(customer_id: int, now: float | None = None) -> str:
    """Make a signed token for a customer."""
    issued = int(time.time() if now is None else now)
    payload = f"{customer_id}.{issued}"
    return f"{payload}.{_sign(payload)}"


def verify_token(token: str, now: float | None = None) -> int | None:
    """Return the customer id for a valid token."""
    payload, _, signature = token.rpartition(".")
    if not payload or not hmac.compare_digest(_sign(payload).encode(), signature.encode()):
        return None
    customer_id, issued = payload.split(".")
    age = (time.time() if now is None else now) - int(issued)
    if age > 24 * 60 * 60:
        return None
    return int(customer_id)


def normalise_email(value: str) -> str:
    """Tidy an email address before signing in."""
    text = value.strip().lower()
    if text.count("@") != 1:
        raise ValueError("Invalid email address")
    user, host = text.split("@")
    if not user or "." not in host:
        raise ValueError("Invalid email address")
    return f"{user}@{host}"
