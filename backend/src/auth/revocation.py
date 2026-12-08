"""Bounded in-memory access-token and session revocation registry.

Works alongside PostgreSQL `public.sessions.revoked_at` so logout and password reset
invalidate active access JWTs immediately (0ms in-process and persistent across restarts).
Never stores raw JWT strings; only SHA-256 token digests and session/user IDs are kept.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from uuid import UUID

_DEFAULT_TTL_SECONDS = 3600
_MAX_ENTRIES = 20_000


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class _RevocationStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: dict[str, float] = {}       # sha256(jwt) -> expires_at (unix ts)
        self._sessions: dict[str, float] = {}     # str(session_id) -> expires_at (unix ts)
        self._user_cutoff: dict[str, tuple[float, float]] = {}  # str(user_id) -> (cutoff_iat, expires_at)
        self._refresh_to_sid: dict[str, tuple[str, float]] = {} # sha256(refresh) -> (str(sid), expires_at)
        self._reset_otps: dict[str, tuple[str, float, int]] = {} # email -> (sha256(otp), expires_at, attempts)

    def _prune(self, now: float) -> None:
        for bucket in (self._tokens, self._sessions):
            if len(bucket) > _MAX_ENTRIES // 2:
                expired = [k for k, exp in bucket.items() if exp <= now]
                for k in expired:
                    bucket.pop(k, None)
            if len(bucket) > _MAX_ENTRIES:
                oldest = sorted(bucket.items(), key=lambda kv: kv[1])[: len(bucket) - _MAX_ENTRIES]
                for k, _ in oldest:
                    bucket.pop(k, None)
        if len(self._user_cutoff) > _MAX_ENTRIES // 2:
            expired_users = [k for k, (_, exp) in self._user_cutoff.items() if exp <= now]
            for k in expired_users:
                self._user_cutoff.pop(k, None)
        if len(self._refresh_to_sid) > _MAX_ENTRIES // 2:
            expired_ref = [k for k, (_, exp) in self._refresh_to_sid.items() if exp <= now]
            for k in expired_ref:
                self._refresh_to_sid.pop(k, None)
        if len(self._reset_otps) > _MAX_ENTRIES // 2:
            expired_otp = [k for k, (_, exp, _) in self._reset_otps.items() if exp <= now]
            for k in expired_otp:
                self._reset_otps.pop(k, None)

    def revoke_token(self, token: str, *, ttl_seconds: float = _DEFAULT_TTL_SECONDS, session_id: UUID | str | None = None) -> None:
        if not token:
            return
        now = time.time()
        exp = now + max(float(ttl_seconds), 60.0)
        digest = _digest(token)
        with self._lock:
            self._prune(now)
            self._tokens[digest] = max(self._tokens.get(digest, 0.0), exp)
            if session_id is not None:
                sid = str(session_id)
                self._sessions[sid] = max(self._sessions.get(sid, 0.0), exp)

    def revoke_session_id(self, session_id: UUID | str, *, ttl_seconds: float = _DEFAULT_TTL_SECONDS) -> None:
        if session_id is None:
            return
        now = time.time()
        exp = now + max(float(ttl_seconds), 60.0)
        sid = str(session_id)
        with self._lock:
            self._prune(now)
            self._sessions[sid] = max(self._sessions.get(sid, 0.0), exp)

    def revoke_user_tokens_before(self, user_id: UUID | str, *, cutoff_ts: float | None = None, ttl_seconds: float = _DEFAULT_TTL_SECONDS) -> None:
        now = time.time()
        cutoff = now if cutoff_ts is None else float(cutoff_ts)
        exp = now + max(float(ttl_seconds), 60.0)
        uid = str(user_id)
        with self._lock:
            self._prune(now)
            prev_cutoff, prev_exp = self._user_cutoff.get(uid, (0.0, 0.0))
            self._user_cutoff[uid] = (max(prev_cutoff, cutoff), max(prev_exp, exp))

    def is_token_revoked(self, token: str) -> bool:
        if not token:
            return False
        now = time.time()
        digest = _digest(token)
        with self._lock:
            exp = self._tokens.get(digest)
            if exp is None:
                return False
            if exp <= now:
                self._tokens.pop(digest, None)
                return False
            return True

    def is_revoked(
        self,
        *,
        token: str | None = None,
        session_id: UUID | str | None = None,
        user_id: UUID | str | None = None,
        issued_at: float | int | None = None,
    ) -> bool:
        now = time.time()
        digest = _digest(token) if token else None
        sid = str(session_id) if session_id is not None else None
        uid = str(user_id) if user_id is not None else None
        with self._lock:
            if digest is not None:
                exp = self._tokens.get(digest)
                if exp is not None:
                    if exp > now:
                        return True
                    self._tokens.pop(digest, None)
            if sid is not None:
                exp = self._sessions.get(sid)
                if exp is not None:
                    if exp > now:
                        return True
                    self._sessions.pop(sid, None)
            if uid is not None and issued_at is not None:
                entry = self._user_cutoff.get(uid)
                if entry is not None:
                    cutoff, exp = entry
                    if exp <= now:
                        self._user_cutoff.pop(uid, None)
                    elif float(issued_at) <= cutoff:
                        return True
            return False

    def bind_refresh_session(self, refresh_hash: str, session_id: UUID | str, *, ttl_seconds: float = 86400 * 7) -> None:
        if not refresh_hash or session_id is None:
            return
        now = time.time()
        exp = now + max(float(ttl_seconds), 60.0)
        with self._lock:
            self._prune(now)
            self._refresh_to_sid[refresh_hash] = (str(session_id), exp)

    def pop_refresh_session(self, refresh_hash: str) -> str | None:
        if not refresh_hash:
            return None
        now = time.time()
        with self._lock:
            entry = self._refresh_to_sid.pop(refresh_hash, None)
            if entry is None:
                return None
            sid, exp = entry
            return sid if exp > now else None

    def issue_reset_otp(self, email: str, *, ttl_seconds: float = 900.0) -> str:
        key = email.strip().lower()
        code = f"{secrets.randbelow(1_000_000):06d}"
        now = time.time()
        exp = now + max(float(ttl_seconds), 60.0)
        with self._lock:
            self._prune(now)
            self._reset_otps[key] = (_digest(code), exp, 0)
        return code

    def verify_reset_otp(self, email: str, code: str) -> bool:
        key = email.strip().lower()
        digits = "".join(ch for ch in (code or "") if ch.isdigit())
        if len(digits) != 6:
            return False
        now = time.time()
        candidate_digest = _digest(digits)
        with self._lock:
            entry = self._reset_otps.get(key)
            if entry is None:
                return False
            expected_digest, exp, attempts = entry
            if exp <= now:
                self._reset_otps.pop(key, None)
                return False
            if not hmac.compare_digest(candidate_digest, expected_digest):
                attempts += 1
                if attempts >= 5:
                    self._reset_otps.pop(key, None)
                else:
                    self._reset_otps[key] = (expected_digest, exp, attempts)
                return False
            self._reset_otps.pop(key, None)
            return True

    def reset(self) -> None:
        with self._lock:
            self._tokens.clear()
            self._sessions.clear()
            self._user_cutoff.clear()
            self._refresh_to_sid.clear()
            self._reset_otps.clear()


_store = _RevocationStore()


def revoke_token(token: str, *, ttl_seconds: float = _DEFAULT_TTL_SECONDS, session_id: UUID | str | None = None) -> None:
    _store.revoke_token(token, ttl_seconds=ttl_seconds, session_id=session_id)


def revoke_session_id(session_id: UUID | str, *, ttl_seconds: float = _DEFAULT_TTL_SECONDS) -> None:
    _store.revoke_session_id(session_id, ttl_seconds=ttl_seconds)


def revoke_user_tokens_before(user_id: UUID | str, *, cutoff_ts: float | None = None, ttl_seconds: float = _DEFAULT_TTL_SECONDS) -> None:
    _store.revoke_user_tokens_before(user_id, cutoff_ts=cutoff_ts, ttl_seconds=ttl_seconds)


def is_token_revoked(token: str) -> bool:
    return _store.is_token_revoked(token)


def is_revoked(
    *,
    token: str | None = None,
    session_id: UUID | str | None = None,
    user_id: UUID | str | None = None,
    issued_at: float | int | None = None,
) -> bool:
    return _store.is_revoked(token=token, session_id=session_id, user_id=user_id, issued_at=issued_at)


def reset() -> None:
    _store.reset()


def bind_refresh_session(refresh_hash: str, session_id: UUID | str, *, ttl_seconds: float = 86400 * 7) -> None:
    _store.bind_refresh_session(refresh_hash, session_id, ttl_seconds=ttl_seconds)


def pop_refresh_session(refresh_hash: str) -> str | None:
    return _store.pop_refresh_session(refresh_hash)


def issue_reset_otp(email: str, *, ttl_seconds: float = 900.0) -> str:
    return _store.issue_reset_otp(email, ttl_seconds=ttl_seconds)


def verify_reset_otp(email: str, code: str) -> bool:
    return _store.verify_reset_otp(email, code)
