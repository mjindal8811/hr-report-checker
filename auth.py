"""Local account and session helpers for the HR report checker."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from pathlib import Path
import secrets
import sqlite3
from http.cookies import SimpleCookie


DATABASE = Path(__file__).parent / "data" / "history.sqlite3"
SESSION_HOURS = 12
PASSWORD_MIN_LENGTH = 12


@contextmanager
def _connection():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE, timeout=15)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_auth():
    with _connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'hr')),
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)


def _normalize_username(username: str) -> str:
    return " ".join(username.strip().split())


def _password_hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=64)


def _validate_new_account(username: str, password: str, role: str):
    username = _normalize_username(username)
    if not username or len(username) > 120 or any(ord(char) < 32 for char in username):
        raise ValueError("Enter a valid username (up to 120 characters).")
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Passwords must be at least {PASSWORD_MIN_LENGTH} characters long.")
    if role not in {"admin", "hr"}:
        raise ValueError("Role must be admin or hr.")
    return username


def create_user(username: str, password: str, role: str = "hr"):
    username = _validate_new_account(username, password, role)
    salt = secrets.token_bytes(16)
    digest = _password_hash(password, salt)
    created_at = datetime.now(timezone.utc).isoformat()
    try:
        with _connection() as connection:
            connection.execute(
                "INSERT INTO users (username, password_salt, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
                (username, salt, digest, role, created_at),
            )
    except sqlite3.IntegrityError as error:
        raise ValueError("That username already exists.") from error


def reset_password(username: str, password: str):
    username = _normalize_username(username)
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Passwords must be at least {PASSWORD_MIN_LENGTH} characters long.")
    salt = secrets.token_bytes(16)
    digest = _password_hash(password, salt)
    with _connection() as connection:
        cursor = connection.execute(
            "UPDATE users SET password_salt = ?, password_hash = ? WHERE username = ? COLLATE NOCASE",
            (salt, digest, username),
        )
        if cursor.rowcount == 0:
            raise ValueError("No account has that username.")
        connection.execute("DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE username = ? COLLATE NOCASE)", (username,))


def set_user_enabled(username: str, enabled: bool):
    with _connection() as connection:
        cursor = connection.execute(
            "UPDATE users SET enabled = ? WHERE username = ? COLLATE NOCASE",
            (1 if enabled else 0, _normalize_username(username)),
        )
        if cursor.rowcount == 0:
            raise ValueError("No account has that username.")
        if not enabled:
            connection.execute("DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE username = ? COLLATE NOCASE)", (_normalize_username(username),))


def list_users():
    with _connection() as connection:
        rows = connection.execute("SELECT username, role, enabled, created_at FROM users ORDER BY username COLLATE NOCASE").fetchall()
    return [dict(row) for row in rows]


def user_count() -> int:
    with _connection() as connection:
        row = connection.execute("SELECT COUNT(*) AS count FROM users WHERE enabled = 1").fetchone()
    return int(row["count"])


def authenticate(username: str, password: str):
    username = _normalize_username(username)
    with _connection() as connection:
        row = connection.execute(
            "SELECT id, username, password_salt, password_hash, role, enabled FROM users WHERE username = ? COLLATE NOCASE",
            (username,),
        ).fetchone()
    if row is None:
        # Run a dummy derivation to keep unknown-user and wrong-password timing closer.
        _password_hash(password, b"\x00" * 16)
        return None
    candidate = _password_hash(password, bytes(row["password_salt"]))
    if not row["enabled"] or not hmac.compare_digest(candidate, bytes(row["password_hash"])):
        return None
    return {"id": row["id"], "username": row["username"], "role": row["role"]}


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    with _connection() as connection:
        connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now.isoformat(),))
        connection.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (token_hash, user_id, (now + timedelta(hours=SESSION_HOURS)).isoformat(), now.isoformat()),
        )
    return token


def session_token_from_header(cookie_header: str | None) -> str | None:
    if not cookie_header:
        return None
    try:
        cookies = SimpleCookie()
        cookies.load(cookie_header)
        morsel = cookies.get("hr_session")
        return morsel.value if morsel else None
    except Exception:
        return None


def get_session_user(token: str | None):
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    with _connection() as connection:
        row = connection.execute(
            """SELECT users.id, users.username, users.role
               FROM sessions JOIN users ON users.id = sessions.user_id
               WHERE sessions.token_hash = ? AND sessions.expires_at > ? AND users.enabled = 1""",
            (token_hash, now),
        ).fetchone()
    return dict(row) if row else None


def delete_session(token: str | None):
    if not token:
        return
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with _connection() as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
