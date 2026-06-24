from __future__ import annotations

import time

import httpx

from quip_bulk_exporter.rate_limit import (
    RateLimitGate,
    proactive_pause_seconds,
    retry_after_seconds,
    seconds_until_reset,
)


def test_retry_after_uses_company_header() -> None:
    response = httpx.Response(
        429,
        headers={"X-Company-Retry-After": "52"},
        request=httpx.Request("GET", "https://platform.quip.com/test"),
    )
    assert retry_after_seconds(response, attempt=0) == 52.0


def test_retry_after_uses_reset_when_remaining_zero() -> None:
    reset_at = time.time() + 45
    response = httpx.Response(
        429,
        headers={
            "X-Ratelimit-Remaining": "0",
            "X-Ratelimit-Reset": str(reset_at),
        },
        request=httpx.Request("GET", "https://platform.quip.com/test"),
    )
    assert retry_after_seconds(response, attempt=0) >= 44.0


def test_retry_after_takes_max_of_all_signals() -> None:
    response = httpx.Response(
        429,
        headers={
            "Retry-After": "10",
            "X-Company-Retry-After": "52",
        },
        request=httpx.Request("GET", "https://platform.quip.com/test"),
    )
    assert retry_after_seconds(response, attempt=0) == 52.0


def test_proactive_pause_when_remaining_low() -> None:
    reset_at = time.time() + 30
    response = httpx.Response(
        200,
        headers={
            "X-Ratelimit-Remaining": "1",
            "X-Ratelimit-Reset": str(reset_at),
        },
        request=httpx.Request("GET", "https://platform.quip.com/test"),
    )
    pause = proactive_pause_seconds(response)
    assert pause is not None
    assert pause >= 29.0


def test_rate_limit_gate_defers_after_success() -> None:
    gate = RateLimitGate(min_interval_sec=0.0)
    reset_at = time.time() + 60
    response = httpx.Response(
        200,
        headers={
            "X-Ratelimit-Remaining": "0",
            "X-Ratelimit-Reset": str(reset_at),
        },
        request=httpx.Request("GET", "https://platform.quip.com/test"),
    )
    gate.observe_success(response)
    assert gate._not_before > 0
