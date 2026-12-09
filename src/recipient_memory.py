"""Last-known Telegram recipient registry for controlled degraded delivery."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import re


_TELEGRAM_CHAT_ID_RE = re.compile(r"^-?\d+$")


def is_valid_chat_id(value: Any) -> bool:
    value = str(value or "").strip()
    return bool(value and _TELEGRAM_CHAT_ID_RE.fullmatch(value))


def clean_chat_ids(values: list[str] | tuple[str, ...] | None) -> list[str]:
    return sorted({str(item).strip() for item in (values or []) if is_valid_chat_id(item)})


def recipient_cache_path() -> Path:
    return Path(
        os.environ.get(
            "OI_TELEGRAM_RECIPIENT_CACHE_PATH",
            ".runtime/telegram_recipients.json",
        )
    )


def save_authorized_chat_ids(
    chat_ids: list[str],
    *,
    path: str | os.PathLike[str] | None = None,
) -> None:
    target = Path(path) if path else recipient_cache_path()
    clean = clean_chat_ids(chat_ids)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "version": "telegram-recipient-cache-v1",
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "authorized_chat_ids": clean,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass


def load_cached_chat_ids(
    *,
    path: str | os.PathLike[str] | None = None,
    max_age_hours: float | None = None,
) -> list[str]:
    if max_age_hours is None:
        try:
            max_age_hours = float(
                os.environ.get("OI_TELEGRAM_RECIPIENT_CACHE_MAX_AGE_HOURS", "168")
            )
        except (TypeError, ValueError):
            max_age_hours = 168.0
    target = Path(path) if path else recipient_cache_path()
    try:
        payload: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
        captured_at = datetime.fromisoformat(
            str(payload.get("captured_at") or "").replace("Z", "+00:00")
        ).astimezone(timezone.utc)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return []

    if datetime.now(timezone.utc) - captured_at > timedelta(hours=max_age_hours):
        return []

    rows = payload.get("authorized_chat_ids")
    if not isinstance(rows, list):
        return []
    return clean_chat_ids(rows)



def forget_cached_chat_id(
    chat_id: str,
    *,
    path: str | os.PathLike[str] | None = None,
) -> bool:
    """Remove a Telegram chat ID from the last-known cache after a permanent API rejection.

    This only mutates the degraded-delivery cache. It never changes Supabase
    authorization or environment-backed active customer configuration.
    """
    target = Path(path) if path else recipient_cache_path()
    try:
        payload: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return False

    rows = payload.get("authorized_chat_ids")
    if not isinstance(rows, list):
        return False

    normalized = str(chat_id or "").strip()
    kept = clean_chat_ids([str(row) for row in rows if str(row).strip() != normalized])
    changed = len(kept) != len(clean_chat_ids([str(row) for row in rows]))
    if not changed:
        return False

    save_authorized_chat_ids(kept, path=target)
    return True
