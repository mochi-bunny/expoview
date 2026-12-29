"""Customer accounts."""

import hashlib
import hmac
import os
import sqlite3


def clean_email(value: str) -> str:
    """Tidy an email address before saving it."""
    text = value.strip().lower()
    if text.count("@") != 1:
        raise ValueError("Invalid email address")
    name, domain = text.split("@")
    if not name or "." not in domain:
        raise ValueError("Invalid email address")
    return f"{name}@{domain}"


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password with a random salt."""
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return f"{salt.hex()}:{digest.hex()}"


def register(conn: sqlite3.Connection, email: str, password: str) -> int:
    """Create an account and return its id."""
    with conn:
        return conn.execute(
            "INSERT INTO customers (email, password_hash) VALUES (?, ?)",
            (clean_email(email), hash_password(password)),
        ).lastrowid


def sign_in(conn: sqlite3.Connection, email: str, password: str) -> int | None:
    """Return the customer id when the password is right."""
    row = conn.execute(
        "SELECT id, password_hash FROM customers WHERE email = ?", (email,)
    ).fetchone()
    if row is None:
        return None
    salt = bytes.fromhex(row["password_hash"].split(":")[0])
    matches = hmac.compare_digest(hash_password(password, salt), row["password_hash"])
    return row["id"] if matches else None
