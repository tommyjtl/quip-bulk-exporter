from __future__ import annotations

import logging
import time
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)

RETRY_AFTER_HEADERS = (
    "X-Company-Retry-After",
    "X-Documentbulkexport-Retry-After",
    "Retry-After",
)

REMAINING_RESET_PAIRS = (
    ("X-Ratelimit-Remaining", "X-Ratelimit-Reset"),
    ("X-Company-RateLimit-Remaining", "X-Company-RateLimit-Reset"),
    ("X-Documentbulkexport-RateLimit-Remaining", "X-Documentbulkexport-RateLimit-Reset"),
)

LOW_REMAINING_THRESHOLD = 2


def format_resume_at(seconds: float) -> str:
    return datetime.fromtimestamp(time.time() + seconds).strftime("%Y-%m-%d %H:%M:%S")


def seconds_until_reset(reset_value: str) -> float | None:
    try:
        reset_ts = float(reset_value)
    except ValueError:
        return None
    wait = reset_ts - time.time()
    if wait <= 0:
        return None
    return wait


def retry_after_seconds(response: httpx.Response, *, attempt: int) -> float:
    waits: list[float] = []

    for header in RETRY_AFTER_HEADERS:
        value = response.headers.get(header)
        if not value:
            continue
        try:
            waits.append(float(value))
        except ValueError:
            continue

    for remaining_header, reset_header in REMAINING_RESET_PAIRS:
        remaining_value = response.headers.get(remaining_header)
        reset_value = response.headers.get(reset_header)
        if remaining_value is None or not reset_value:
            continue
        try:
            remaining = int(remaining_value)
        except ValueError:
            continue
        if remaining <= 0:
            reset_wait = seconds_until_reset(reset_value)
            if reset_wait is not None:
                waits.append(reset_wait)

    if waits:
        return max(max(waits), 1.0)
    return min(2.0**attempt, 30.0)


def proactive_pause_seconds(response: httpx.Response) -> float | None:
    waits: list[float] = []

    for remaining_header, reset_header in REMAINING_RESET_PAIRS:
        remaining_value = response.headers.get(remaining_header)
        reset_value = response.headers.get(reset_header)
        if remaining_value is None or not reset_value:
            continue
        try:
            remaining = int(remaining_value)
        except ValueError:
            continue
        if remaining <= LOW_REMAINING_THRESHOLD:
            reset_wait = seconds_until_reset(reset_value)
            if reset_wait is not None:
                waits.append(reset_wait)

    if not waits:
        return None
    return max(waits)


class RateLimitGate:
    """Serialize API calls using Quip rate-limit response headers."""

    def __init__(self, *, min_interval_sec: float = 1.25) -> None:
        self._min_interval_sec = min_interval_sec
        self._not_before = 0.0
        self._last_request_end = 0.0

    def wait_turn(self) -> None:
        now = time.monotonic()
        earliest = max(
            self._not_before,
            self._last_request_end + self._min_interval_sec,
        )
        if earliest > now:
            delay = earliest - now
            logger.info(
                "Waiting %.1fs before next API request (resume ~%s)",
                delay,
                format_resume_at(delay),
            )
            time.sleep(delay)

    def mark_request_finished(self) -> None:
        self._last_request_end = time.monotonic()

    def defer(self, seconds: float) -> None:
        self._not_before = max(self._not_before, time.monotonic() + max(seconds, 0.0))

    def observe_success(self, response: httpx.Response) -> None:
        pause = proactive_pause_seconds(response)
        if pause is None:
            return
        logger.info(
            "Rate budget low (%s); pausing %.1fs until reset (~%s)",
            _format_remaining_headers(response),
            pause,
            format_resume_at(pause),
        )
        self.defer(pause)


def _format_remaining_headers(response: httpx.Response) -> str:
    parts: list[str] = []
    for remaining_header, _ in REMAINING_RESET_PAIRS:
        value = response.headers.get(remaining_header)
        if value is not None:
            parts.append(f"{remaining_header}={value}")
    return ", ".join(parts) if parts else "unknown"
