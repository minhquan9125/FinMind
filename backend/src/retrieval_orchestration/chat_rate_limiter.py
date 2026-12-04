"""Thread-safe per-user rate, concurrency, and daily quota limiter for research chat."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta
import math
import threading
import time

from .chat_types import ChatError
from .retrieval_flow.history import VIETNAM


class ChatRateLimitError(ChatError):
    """429 rate-limit error carrying a Retry-After hint in seconds."""

    def __init__(self, message: str, *, retry_after: int = 5):
        super().__init__(429, message)
        self.retry_after = max(1, int(retry_after))


class ChatUserLimiter:
    """Bounds per-account concurrent turns, burst rate, daily turn quota, and session creation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._inflight: dict[str, int] = {}
        self._minute_turns: dict[str, deque[float]] = {}
        self._hour_creates: dict[str, deque[float]] = {}
        self._daily_day: str = ""
        self._daily_turns: dict[str, int] = {}

    def _seconds_until_vn_midnight(self) -> int:
        now_vn = datetime.now(VIETNAM)
        tomorrow = (now_vn + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return max(60, int((tomorrow - now_vn).total_seconds()))

    def check_session_create(self, owner: str, *, max_per_hour: int = 60) -> None:
        key = str(owner)
        now = time.monotonic()
        with self._lock:
            bucket = self._hour_creates.setdefault(key, deque())
            while bucket and now - bucket[0] >= 3600.0:
                bucket.popleft()
            if len(bucket) >= max_per_hour:
                retry = max(1, math.ceil(3600.0 - (now - bucket[0])))
                raise ChatRateLimitError(
                    "Bạn đã tạo quá nhiều phiên trò chuyện trong một giờ. Vui lòng thử lại sau.",
                    retry_after=retry,
                )
            bucket.append(now)

    @contextmanager
    def turn_slot(
        self,
        owner: str,
        *,
        max_concurrent: int = 3,
        max_per_minute: int = 30,
        max_per_day: int = 300,
    ):
        key = str(owner)
        now = time.monotonic()
        today_vn = datetime.now(VIETNAM).date().isoformat()
        with self._lock:
            if self._daily_day != today_vn:
                self._daily_day = today_vn
                self._daily_turns.clear()

            active = self._inflight.get(key, 0)
            if active >= max_concurrent:
                raise ChatRateLimitError(
                    "Bạn đang có quá nhiều câu hỏi đang xử lý cùng lúc. Vui lòng đợi phản hồi xong rồi gửi tiếp.",
                    retry_after=5,
                )

            minute_bucket = self._minute_turns.setdefault(key, deque())
            while minute_bucket and now - minute_bucket[0] >= 60.0:
                minute_bucket.popleft()
            if len(minute_bucket) >= max_per_minute:
                retry = max(1, math.ceil(60.0 - (now - minute_bucket[0])))
                raise ChatRateLimitError(
                    "Bạn gửi tin nhắn quá nhanh. Vui lòng đợi ít giây rồi thử lại.",
                    retry_after=retry,
                )

            used_today = self._daily_turns.get(key, 0)
            if used_today >= max_per_day:
                raise ChatRateLimitError(
                    "Bạn đã đạt hạn mức câu hỏi trong ngày. Vui lòng quay lại vào ngày mai.",
                    retry_after=self._seconds_until_vn_midnight(),
                )

            self._inflight[key] = active + 1
            minute_bucket.append(now)
            self._daily_turns[key] = used_today + 1

        try:
            yield
        finally:
            with self._lock:
                remaining = self._inflight.get(key, 1) - 1
                if remaining <= 0:
                    self._inflight.pop(key, None)
                else:
                    self._inflight[key] = remaining

    def reset(self) -> None:
        with self._lock:
            self._inflight.clear()
            self._minute_turns.clear()
            self._hour_creates.clear()
            self._daily_day = ""
            self._daily_turns.clear()


chat_user_limiter = ChatUserLimiter()
