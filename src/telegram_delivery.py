"""Reliable Telegram Bot API delivery primitives.

Keeps transport retry policy isolated from message rendering so the desk-note
renderer remains deterministic and easy to test.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

import requests

RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})

@dataclass(frozen=True)
class DeliveryAttempt:
    attempt: int
    status_code: int | None
    delay_seconds: float
    retry: bool

def _retry_after_seconds(response: Any) -> float | None:
    headers = getattr(response, "headers", {}) or {}
    raw_header = headers.get("Retry-After")
    if raw_header is not None:
        try:
            return max(0.0, float(raw_header))
        except (TypeError, ValueError):
            pass
    try:
        payload = response.json() or {}
        value = (payload.get("parameters") or {}).get("retry_after")
        if value is not None:
            return max(0.0, float(value))
    except Exception:
        pass
    return None

def retry_delay(response: Any, attempt: int, *, cap_seconds: float = 12.0) -> float:
    """Return bounded deterministic retry delay."""
    retry_after = _retry_after_seconds(response)
    if retry_after is not None:
        return min(cap_seconds, retry_after)
    return min(cap_seconds, float(2 ** max(0, attempt - 1)))

def post_multipart_with_retry(
    url: str,
    *,
    data: dict[str, Any],
    files: dict[str, Any],
    timeout: int = 30,
    attempts: int = 3,
    post: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[DeliveryAttempt]:
    """POST multipart media with the same bounded 429/5xx retry policy."""
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    post_fn = post or requests.post
    history: list[DeliveryAttempt] = []
    for attempt in range(1, attempts + 1):
        try:
            response = post_fn(url, data=data, files=files, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as exc:
            retry = attempt < attempts
            delay = min(12.0, float(2 ** max(0, attempt - 1))) if retry else 0.0
            history.append(DeliveryAttempt(attempt, None, delay, retry))
            if retry:
                sleep(delay)
                continue
            raise RuntimeError(f"Telegram multipart transport failed: {exc}") from exc
        status = int(getattr(response, "status_code", 0) or 0)
        if status < 400:
            history.append(DeliveryAttempt(attempt, status, 0.0, False))
            return history
        retry = status in RETRYABLE_STATUS and attempt < attempts
        delay = retry_delay(response, attempt) if retry else 0.0
        history.append(DeliveryAttempt(attempt, status, delay, retry))
        if retry:
            sleep(delay)
            continue
        detail = str(getattr(response, "text", "") or "").replace("\n", " ").strip()
        raise RuntimeError(f"Telegram multipart API HTTP {status}: {detail[:500]}")
    raise RuntimeError("TELEGRAM_MULTIPART_SEND_FAILED")

def post_json_with_retry(
    url: str,
    payload: dict[str, Any],
    *,
    timeout: int = 20,
    attempts: int = 3,
    post: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[DeliveryAttempt]:
    """POST JSON and retry only transient Telegram/API failures."""
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    post_fn = post or requests.post
    history: list[DeliveryAttempt] = []
    for attempt in range(1, attempts + 1):
        try:
            response = post_fn(url, json=payload, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as exc:
            retry = attempt < attempts
            delay = min(12.0, float(2 ** max(0, attempt - 1))) if retry else 0.0
            history.append(DeliveryAttempt(attempt, None, delay, retry))
            if retry:
                sleep(delay)
                continue
            raise RuntimeError(f"Telegram transport failed: {exc}") from exc
        status = int(getattr(response, "status_code", 0) or 0)
        if status < 400:
            history.append(DeliveryAttempt(attempt, status, 0.0, False))
            return history
        retry = status in RETRYABLE_STATUS and attempt < attempts
        delay = retry_delay(response, attempt) if retry else 0.0
        history.append(DeliveryAttempt(attempt, status, delay, retry))
        if retry:
            sleep(delay)
            continue
        detail = str(getattr(response, "text", "") or "").replace("\n", " ").strip()
        raise RuntimeError(f"Telegram API HTTP {status}: {detail[:500]}")
    raise RuntimeError("TELEGRAM_SEND_FAILED")

__all__ = ["DeliveryAttempt", "RETRYABLE_STATUS", "post_json_with_retry", "post_multipart_with_retry", "retry_delay"]