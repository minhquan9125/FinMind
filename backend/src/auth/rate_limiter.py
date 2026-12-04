from collections import OrderedDict, deque
from dataclasses import dataclass
import math
from threading import Lock
import time


@dataclass
class AttemptState:
    failed_count: int = 0
    first_attempt_time: float = 0.0
    locked_until: float = 0.0


class LoginRateLimiter:
    """In-memory rate limiter and account lockout protection for login attempts.
    
    Protects against brute-force password guessing by enforcing consecutive
    failure thresholds and temporary lockout periods.
    """

    def __init__(
        self,
        max_failed_attempts: int = 5,
        lockout_duration_seconds: int = 900,  # 15 minutes
        window_seconds: int = 900,
    ):
        self.max_failed_attempts = max_failed_attempts
        self.lockout_duration_seconds = lockout_duration_seconds
        self.window_seconds = window_seconds
        self._states: dict[str, AttemptState] = {}
        self._lock = Lock()

    def _normalize_key(self, key: str) -> str:
        return key.strip().lower()

    def is_locked(self, key: str) -> tuple[bool, int]:
        """Check if a key is currently locked out.
        
        Returns:
            (is_locked, remaining_lockout_seconds)
        """
        norm_key = self._normalize_key(key)
        now = time.time()
        with self._lock:
            state = self._states.get(norm_key)
            if not state:
                return False, 0

            if state.locked_until > now:
                remaining = int(state.locked_until - now) + 1
                return True, remaining

            # Lockout expired, reset state
            if state.locked_until > 0:
                self._states.pop(norm_key, None)

            return False, 0

    def record_failure(
        self,
        key: str,
        max_attempts: int | None = None,
        lockout_seconds: int | None = None,
    ) -> tuple[bool, int]:
        """Record a failed login attempt.
        
        Returns:
            (is_now_locked, remaining_attempts_or_lockout_seconds)
        """
        norm_key = self._normalize_key(key)
        limit = max_attempts or self.max_failed_attempts
        lockout_dur = lockout_seconds or self.lockout_duration_seconds
        now = time.time()

        with self._lock:
            state = self._states.get(norm_key)
            if not state:
                state = AttemptState(failed_count=0, first_attempt_time=now)
                self._states[norm_key] = state

            # If the sliding window has expired since first attempt, reset counter
            if now - state.first_attempt_time > self.window_seconds:
                state.failed_count = 0
                state.first_attempt_time = now

            state.failed_count += 1

            if state.failed_count >= limit:
                state.locked_until = now + lockout_dur
                return True, lockout_dur

            remaining_attempts = limit - state.failed_count
            return False, remaining_attempts

    def record_success(self, key: str) -> None:
        """Reset failed attempt counters upon successful login."""
        norm_key = self._normalize_key(key)
        with self._lock:
            self._states.pop(norm_key, None)

    def reset(self) -> None:
        """Clear all rate limit states (useful for testing)."""
        with self._lock:
            self._states.clear()
        auth_endpoint_limiter.reset()
        rotated_token_tracker.reset()


class SlidingWindowLimiter:
    """Thread-safe sliding-window rate limiter for auth endpoints (by IP or target)."""

    def __init__(self, max_keys: int = 10_000) -> None:
        self._max_keys = max_keys
        self._buckets: dict[str, deque[float]] = {}
        self._lock = Lock()

    def allow(self, key: str, *, limit: int, window_seconds: float) -> tuple[bool, int]:
        norm = key.strip().lower()
        now = time.monotonic()
        with self._lock:
            if len(self._buckets) > self._max_keys:
                cutoff = now - window_seconds
                stale = [k for k, q in self._buckets.items() if not q or q[-1] < cutoff]
                for k in stale[: len(self._buckets) // 2 + 1]:
                    self._buckets.pop(k, None)
            bucket = self._buckets.setdefault(norm, deque())
            while bucket and now - bucket[0] >= window_seconds:
                bucket.popleft()
            if len(bucket) >= limit:
                retry = max(1, math.ceil(window_seconds - (now - bucket[0])))
                return False, retry
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


class RotatedTokenTracker:
    """Tracks recently rotated refresh-token hashes so replay revokes the whole session."""

    def __init__(self, max_entries: int = 10_000) -> None:
        self._max_entries = max_entries
        self._items: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._lock = Lock()

    def record(self, old_token_hash: str, session_id: object, ttl_seconds: float) -> None:
        if not old_token_hash or session_id is None:
            return
        now = time.monotonic()
        exp = now + max(60.0, float(ttl_seconds))
        with self._lock:
            self._items.pop(old_token_hash, None)
            self._items[old_token_hash] = (str(session_id), exp)
            while len(self._items) > self._max_entries:
                self._items.popitem(last=False)

    def pop_compromised_session(self, token_hash: str) -> str | None:
        if not token_hash:
            return None
        now = time.monotonic()
        with self._lock:
            entry = self._items.pop(token_hash, None)
            if entry is None:
                return None
            sid, exp = entry
            return sid if exp > now else None

    def reset(self) -> None:
        with self._lock:
            self._items.clear()


# Global singleton instances for auth routes
auth_endpoint_limiter = SlidingWindowLimiter()
rotated_token_tracker = RotatedTokenTracker()
login_limiter = LoginRateLimiter()
