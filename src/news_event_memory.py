"""Durable, local memory for successfully delivered news-event alerts.

The memory is advisory delivery state only. It is intentionally independent
from market analysis and Supabase so a persistence failure never removes an
event from the analyst context.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

DEFAULT_PATH = Path(".runtime/news_event_delivery.json")
MAX_AGE_HOURS = 48


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _path(path: str | Path | None) -> Path:
    return Path(path or os.environ.get("OI_NEWS_EVENT_MEMORY_PATH") or DEFAULT_PATH)


def load_sent_event_keys(
    path: str | Path | None = None,
    *,
    now: datetime | None = None,
    max_age_hours: int = MAX_AGE_HOURS,
) -> dict[str, str]:
    target = _path(path)
    if not target.exists():
        return {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    if not isinstance(payload, dict):
        return {}

    cutoff = (now or _now()) - timedelta(hours=max(1, int(max_age_hours)))
    output: dict[str, str] = {}
    for key, value in payload.get("sent") if isinstance(payload.get("sent"), dict) else {}:
        pass
    sent = payload.get("sent") or {}
    if not isinstance(sent, dict):
        return {}
    for key, value in sent.items():
        if not isinstance(key, str) or not key.strip():
            continue
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if dt.tzinfo is None or dt < cutoff:
            continue
        output[key] = dt.astimezone(timezone.utc).isoformat()
    return output


def filter_unsent_actions(
    actions: Iterable[dict],
    sent_keys: dict[str, str] | None = None,
) -> list[dict]:
    sent = sent_keys or {}
    output: list[dict] = []
    for action in actions:
        if not isinstance(action, dict):
            continue
        key = str(action.get("event_key") or action.get("external_id") or "").strip()
        if key and key in sent:
            continue
        output.append(action)
    return output


def remember_sent_event(
    action: dict,
    sent_keys: dict[str, str],
    *,
    when: datetime | None = None,
) -> bool:
    key = str(action.get("event_key") or action.get("external_id") or "").strip()
    if not key:
        return False
    dt = (when or _now()).astimezone(timezone.utc)
    sent_keys[key] = dt.isoformat()
    return True


def save_sent_event_keys(
    sent_keys: dict[str, str],
    path: str | Path | None = None,
    *,
    now: datetime | None = None,
    max_age_hours: int = MAX_AGE_HOURS,
) -> bool:
    target = _path(path)
    cutoff = (now or _now()) - timedelta(hours=max(1, int(max_age_hours)))
    cleaned = {}
    for key, value in sent_keys.items():
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if dt.tzinfo is None or dt < cutoff:
            continue
        cleaned[str(key)] = dt.astimezone(timezone.utc).isoformat()

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(target.suffix + ".tmp")
        temp.write_text(
            json.dumps({"version": "news-event-memory-v1", "sent": cleaned}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(target)
        return True
    except OSError:
        return False
