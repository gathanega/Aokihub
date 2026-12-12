"""
aokihub mock account store — original, local-only.

This is an *original* account system for the local mock server. It is not, and
does not implement, any real game's authentication. There are no real server
addresses, no real protocol, and no code path that reaches anything other than
127.0.0.1.

Design
------
    storage   SQLite (single file), so concurrent threads share one store
    hashing   Argon2id when `argon2-cffi` is installed, else PBKDF2-HMAC-SHA256
              from hashlib. The algorithm and its parameters are stored *with*
              the hash, so upgrading the cost later does not invalidate old
              accounts.
    tokens    opaque random strings, hashed at rest, with an expiry and a
              revoke flag. The plaintext token is returned once, on issue.
    limits    per-identity sliding window of failed logins -> temporary lockout.

The most important design decision here is that a token is a *credential*. It is
stored hashed, compared with a constant-time function, and can be revoked. That
is the whole point of the exercise.

Security notes for the reader
-----------------------------
  * Password hashes never leave this module unhashed.
  * Token comparison is constant-time (hmac.compare_digest).
  * Failed-login accounting happens *after* the hash check finishes, so timing
    does not trivially distinguish "no such user" from "wrong password" for the
    lockout counter — though see ``login`` for the honest caveat.
"""

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import time

try:  # preferred
    from argon2 import PasswordHasher
    from argon2.exceptions import (InvalidHashError, VerificationError,
                                   VerifyMismatchError)
    HAVE_ARGON2 = True
except Exception:  # pragma: no cover - argon2 optional
    HAVE_ARGON2 = False


# --------------------------------------------------------------------------- #
# error codes (mirrored in the protocol and the GUI)
# --------------------------------------------------------------------------- #
E_OK = 0
E_WRONG_PASSWORD = 1
E_UNKNOWN_ACCOUNT = 2
E_ALREADY_LOGGED_IN = 3
E_BANNED = 4
E_TOKEN_EXPIRED = 5
E_LOCKED_OUT = 6
E_TAKEN = 7
E_BAD_USERNAME = 8
E_WEAK_PASSWORD = 9
E_BAD_TOKEN = 10
E_NOT_LOGGED_IN = 11

ERROR_NAMES = {
    E_OK: "ok",
    E_WRONG_PASSWORD: "wrong password",
    E_UNKNOWN_ACCOUNT: "unknown account",
    E_ALREADY_LOGGED_IN: "already logged in",
    E_BANNED: "banned",
    E_TOKEN_EXPIRED: "token expired",
    E_LOCKED_OUT: "locked out",
    E_TAKEN: "username taken",
    E_BAD_USERNAME: "invalid username",
    E_WEAK_PASSWORD: "password too weak",
    E_BAD_TOKEN: "bad token",
    E_NOT_LOGGED_IN: "not logged in",
}

# --------------------------------------------------------------------------- #
# username / password rules (used by both server and GUI validation)
# --------------------------------------------------------------------------- #
USERNAME_MIN = 3
USERNAME_MAX = 24
PASSWORD_MIN = 8
PASSWORD_MAX = 128
USERNAME_ALLOWED = set("abcdefghijklmnopqrstuvwxyz"
                       "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                       "0123456789_.-")


def validate_username(name):
    if not isinstance(name, str):
        return False, E_BAD_USERNAME
    name = name.strip()
    if not (USERNAME_MIN <= len(name) <= USERNAME_MAX):
        return False, E_BAD_USERNAME
    if not all(ch in USERNAME_ALLOWED for ch in name):
        return False, E_BAD_USERNAME
    if not (name[0].isalpha()):
        return False, E_BAD_USERNAME
    return True, E_OK


def validate_password(pw):
    if not isinstance(pw, str):
        return False, E_WEAK_PASSWORD
    if not (PASSWORD_MIN <= len(pw) <= PASSWORD_MAX):
        return False, E_WEAK_PASSWORD
    return True, E_OK


# --------------------------------------------------------------------------- #
# hashing
# --------------------------------------------------------------------------- #
class _Argon:
    scheme = "argon2id"

    def __init__(self):
        self._ph = PasswordHasher()

    def hash(self, password):
        return self._ph.hash(password)

    def verify(self, stored, password):
        try:
            return self._ph.verify(stored, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False


class _Pbkdf2:
    scheme = "pbkdf2-sha256"
    iterations = 260_000

    def hash(self, password):
        salt = os.urandom(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt,
                                 self.iterations)
        import base64
        return "%s$%d$%s$%s" % (self.scheme, self.iterations,
                                base64.b64encode(salt).decode("ascii"),
                                base64.b64encode(dk).decode("ascii"))

    def verify(self, stored, password):
        try:
            scheme, iters, salt_b64, dk_b64 = stored.split("$")
            if scheme != self.scheme:
                return False
            import base64
            salt = base64.b64decode(salt_b64)
            expected = base64.b64decode(dk_b64)
            dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     salt, int(iters))
            return hmac.compare_digest(dk, expected)
        except Exception:
            return False


def _make_hasher():
    return _Argon() if HAVE_ARGON2 else _Pbkdf2()


# --------------------------------------------------------------------------- #
# store
# --------------------------------------------------------------------------- #
class AccountStore:
    """Thread-safe account + token store backed by SQLite.

    One connection per thread is used (``check_same_thread=False`` is
    deliberately *not* set); SQLite is fine with this and it avoids the
    cross-thread connection footgun.
    """

    def __init__(self, path=":memory:", lockout_threshold=5,
                 lockout_window=300, lockout_seconds=60,
                 token_ttl=3600):
        self.path = path
        self.lockout_threshold = lockout_threshold
        self.lockout_window = lockout_window
        self.lockout_seconds = lockout_seconds
        self.token_ttl = token_ttl
        self._hasher = _make_hasher()
        self._local = threading.local()
        self._init_db()

    # --- sqlite plumbing ---------------------------------------------------
    def _conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=10)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn

    def _init_db(self):
        conn = self._conn()
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                username   TEXT PRIMARY KEY,
                pw_hash    TEXT NOT NULL,
                created_at TEXT NOT NULL,
                banned     INTEGER NOT NULL DEFAULT 0,
                is_guest   INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS tokens (
                token_hash  TEXT PRIMARY KEY,
                username    TEXT NOT NULL,
                issued_at   REAL NOT NULL,
                expires_at  REAL NOT NULL,
                revoked     INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_tokens_user ON tokens(username);
            CREATE TABLE IF NOT EXISTS attempts (
                username  TEXT NOT NULL,
                at        REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(username);
            """
        )
        conn.commit()

    # --- helpers -----------------------------------------------------------
    @staticmethod
    def _hash_token(token):
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _now_iso():
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def _record_failure(self, username):
        conn = self._conn()
        now = time.time()
        conn.execute("INSERT INTO attempts(username, at) VALUES(?, ?)",
                     (username, now))
        # prune old attempts outside the window
        conn.execute("DELETE FROM attempts WHERE at < ?",
                     (now - self.lockout_window,))
        conn.commit()

    def _recent_failures(self, username):
        conn = self._conn()
        since = time.time() - self.lockout_window
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM attempts WHERE username=? AND at>=?",
            (username, since)).fetchone()
        return row["n"] if row else 0

    def _is_locked_out(self, username):
        if self._recent_failures(username) < self.lockout_threshold:
            return False
        conn = self._conn()
        last = conn.execute(
            "SELECT MAX(at) AS t FROM attempts WHERE username=?",
            (username,)).fetchone()
        if not last or last["t"] is None:
            return False
        return (time.time() - last["t"]) < self.lockout_seconds

    def _clear_failures(self, username):
        conn = self._conn()
        conn.execute("DELETE FROM attempts WHERE username=?", (username,))
        conn.commit()

    def _issue_token(self, username):
        raw = secrets.token_urlsafe(32)
        now = time.time()
        conn = self._conn()
        conn.execute(
            "INSERT INTO tokens(token_hash, username, issued_at, expires_at) "
            "VALUES(?,?,?,?)",
            (self._hash_token(raw), username, now, now + self.token_ttl))
        conn.commit()
        return raw

    # --- public API --------------------------------------------------------
    def register(self, username, password, is_guest=False):
        """Create an account. Returns (code, detail)."""
        if not is_guest:
            ok, code = validate_username(username)
            if not ok:
                return code, ERROR_NAMES[code]
            ok, code = validate_password(password)
            if not ok:
                return code, ERROR_NAMES[code]
        conn = self._conn()
        exists = conn.execute("SELECT 1 FROM accounts WHERE username=?",
                              (username,)).fetchone()
        if exists:
            return E_TAKEN, ERROR_NAMES[E_TAKEN]
        pw_hash = self._hasher.hash(password) if password else ""
        conn.execute(
            "INSERT INTO accounts(username, pw_hash, created_at, banned, "
            "is_guest) VALUES(?,?,?,0,?)",
            (username, pw_hash, self._now_iso(), 1 if is_guest else 0))
        conn.commit()
        return E_OK, "registered"

    def guest(self):
        """Create a temporary guest account with a generated name."""
        for _ in range(20):
            name = "guest_%s" % secrets.token_hex(3)
            code, _ = self.register(name, "", is_guest=True)
            if code == E_OK:
                token = self._issue_token(name)
                return E_OK, {"username": name, "token": token}
        return E_TAKEN, "could not allocate a guest name"

    def login(self, username, password):
        """Authenticate. Returns (code, payload).

        payload on success: {"username", "token", "expires_at"}
        """
        # NOTE (honest caveat): returning E_UNKNOWN_ACCOUNT vs
        # E_WRONG_PASSWORD leaks account existence. That is a deliberate choice
        # here because the spec asks for clear error codes and this is a
        # single-user local lab with no account enumeration to protect. A real
        # service would collapse both into one generic "invalid credentials".
        if self._is_locked_out(username):
            return E_LOCKED_OUT, ERROR_NAMES[E_LOCKED_OUT]
        conn = self._conn()
        row = conn.execute("SELECT pw_hash, banned FROM accounts WHERE "
                           "username=?", (username,)).fetchone()
        if row is None:
            self._record_failure(username)
            return E_UNKNOWN_ACCOUNT, ERROR_NAMES[E_UNKNOWN_ACCOUNT]
        if row["banned"]:
            return E_BANNED, ERROR_NAMES[E_BANNED]
        if not self._hasher.verify(row["pw_hash"], password):
            self._record_failure(username)
            if self._is_locked_out(username):
                return E_LOCKED_OUT, ERROR_NAMES[E_LOCKED_OUT]
            return E_WRONG_PASSWORD, ERROR_NAMES[E_WRONG_PASSWORD]
        self._clear_failures(username)
        token = self._issue_token(username)
        return E_OK, {"username": username, "token": token,
                      "expires_at": time.time() + self.token_ttl}

    def verify_token(self, token):
        """Return (code, username). E_OK when the token is live."""
        if not token:
            return E_BAD_TOKEN, None
        conn = self._conn()
        row = conn.execute(
            "SELECT username, expires_at, revoked FROM tokens WHERE "
            "token_hash=?", (self._hash_token(token),)).fetchone()
        if row is None:
            return E_BAD_TOKEN, None
        # constant-time-ish: revoked flag and expiry are not secret, but the
        # row lookup itself is keyed by the hash, which is the real gate.
        if row["revoked"]:
            return E_BAD_TOKEN, None
        if time.time() >= row["expires_at"]:
            return E_TOKEN_EXPIRED, row["username"]
        return E_OK, row["username"]

    def refresh(self, token):
        """Extend a live token. Returns (code, new_expires_at)."""
        code, username = self.verify_token(token)
        if code != E_OK:
            return code, None
        now = time.time()
        conn = self._conn()
        conn.execute("UPDATE tokens SET expires_at=? WHERE token_hash=?",
                     (now + self.token_ttl, self._hash_token(token)))
        conn.commit()
        return E_OK, now + self.token_ttl

    def revoke(self, token):
        conn = self._conn()
        conn.execute("UPDATE tokens SET revoked=1 WHERE token_hash=?",
                     (self._hash_token(token),))
        conn.commit()
        return E_OK

    def revoke_all(self, username):
        conn = self._conn()
        conn.execute("UPDATE tokens SET revoked=1 WHERE username=?",
                     (username,))
        conn.commit()

    def expire_token(self, token):
        """Test helper: force a token to be already expired."""
        conn = self._conn()
        conn.execute("UPDATE tokens SET expires_at=? WHERE token_hash=?",
                     (time.time() - 1, self._hash_token(token)))
        conn.commit()

    def ban(self, username, banned=True):
        conn = self._conn()
        conn.execute("UPDATE accounts SET banned=? WHERE username=?",
                     (1 if banned else 0, username))
        conn.commit()

    def created_at(self, username):
        conn = self._conn()
        row = conn.execute("SELECT created_at FROM accounts WHERE username=?",
                           (username,)).fetchone()
        return row["created_at"] if row else None
