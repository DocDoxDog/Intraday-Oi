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


def resolve_degraded_telegram_recipients(
    cached_ids: list[str] | None,
    configured_ids: list[str] | None,
) -> list[str]:
    """Merge last-known/configured IDs with explicit Telegram-only exceptions.

    This resolver is used only when the Supabase customer registry is
    unavailable. Explicit hardcoded recipients remain authorized in degraded
    mode, while quarantined IDs stay excluded after Telegram rejects delivery.
    """
    from src.customer_access import HARDCODED_TELEGRAM_RECIPIENTS

    candidates = clean_chat_ids(
        list(cached_ids or [])
        + list(configured_ids or [])
        + list(HARDCODED_TELEGRAM_RECIPIENTS)
    )
    quarantined = load_quarantined_chat_ids()
    return [chat_id for chat_id in candidates if chat_id not in quarantined]


def recipient_cache_path() -> Path:
    return Path(
        os.environ.get(
            "OI_TELEGRAM_RECIPIENT_CACHE_PATH",
            ".runtime/telegram_recipients.json",
        )
    )


def recipient_quarantine_path() -> Path:
    return Path(
        os.environ.get(
            "OI_TELEGRAM_RECIPIENT_QUARANTINE_PATH",
            ".runtime/telegram_recipient_quarantine.json",
        )
    )


def _quarantine_hours() -> float:
    try:
        return max(
            1.0,
            float(os.environ.get("OI_TELEGRAM_RECIPIENT_QUARANTINE_HOURS", "168")),
        )
    except (TypeError, ValueError):
        return 168.0


def load_quarantined_chat_ids(
    *,
    path: str | os.PathLike[str] | None = None,
) -> set[str]:
    target = Path(path) if path else recipient_quarantine_path()
    try:
        payload: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return set()

    now = datetime.now(timezone.utc)
    active: set[str] = set()
    changed = False
    rows = payload.get("quarantined") if isinstance(payload.get("quarantined"), dict) else {}
    for chat_id, expires_at in rows.items():
        try:
            expiry = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00")).astimezone(timezone.utc)
        except (TypeError, ValueError):
            changed = True
            continue
        if expiry > now:
            active.add(str(chat_id).strip())
        else:
            changed = True

    if changed:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(
                    {
                        "version": "telegram-recipient-quarantine-v1",
                        "quarantined": {
                            cid: rows[cid]
                            for cid in sorted(active)
                            if cid in rows
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass
    return active


def quarantine_chat_id(
    chat_id: str,
    *,
    path: str | os.PathLike[str] | None = None,
    hours: float | None = None,
) -> bool:
    target = Path(path) if path else recipient_quarantine_path()
    normalized = str(chat_id or "").strip()
    if not is_valid_chat_id(normalized):
        return False

    active = load_quarantined_chat_ids(path=target)
    if normalized in active:
        return False

    try:
        payload: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        payload = {}

    rows = payload.get("quarantined") if isinstance(payload.get("quarantined"), dict) else {}
    expiry = datetime.now(timezone.utc) + timedelta(hours=hours if hours is not None else _quarantine_hours())
    rows[normalized] = expiry.isoformat()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "version": "telegram-recipient-quarantine-v1",
                "quarantined": rows,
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
    return True


def filter_quarantined_chat_ids(values: list[str] | tuple[str, ...] | None) -> list[str]:
    quarantined = load_quarantined_chat_ids()
    return [cid for cid in clean_chat_ids(values) if cid not in quarantined]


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
    quarantined = load_quarantined_chat_ids()
    return [cid for cid in clean_chat_ids(rows) if cid not in quarantined]



def forget_cached_chat_id(
    chat_id: str,
    *,
    path: str | os.PathLike[str] | None = None,
) -> bool:
    """Quarantine a stale chat and remove it from the degraded cache."""
    normalized = str(chat_id or "").strip()
    if not is_valid_chat_id(normalized):
        return False

    cache_target = Path(path) if path else recipient_cache_path()
    quarantine_target = (
        Path(os.environ["OI_TELEGRAM_RECIPIENT_QUARANTINE_PATH"])
        if os.environ.get("OI_TELEGRAM_RECIPIENT_QUARANTINE_PATH")
        else (cache_target.parent / "telegram_recipient_quarantine.json" if path else recipient_quarantine_path())
    )
    newly_quarantined = quarantine_chat_id(normalized, path=quarantine_target)

    try:
        payload: dict[str, Any] = json.loads(cache_target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return newly_quarantined

    rows = payload.get("authorized_chat_ids")
    if not isinstance(rows, list):
        return newly_quarantined

    original = clean_chat_ids([str(row) for row in rows])
    kept = [cid for cid in original if cid != normalized]
    if kept == original:
        return newly_quarantined

    save_authorized_chat_ids(kept, path=cache_target)
    return True

    rows = payload.get("authorized_chat_ids")
    if not isinstance(rows, list):
        return True

    original = clean_chat_ids([str(row) for row in rows])
    kept = [cid for cid in original if cid != normalized]
    if kept == original:
        return True

    save_authorized_chat_ids(kept, path=target)
    return True
