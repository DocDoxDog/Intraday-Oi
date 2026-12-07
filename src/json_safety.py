"""Helpers for converting arbitrary runtime objects into JSON-safe data.

The live bot keeps rich in-memory evidence graphs. Some enrichers can share
references or accidentally create a cycle; customer delivery and Supabase
JSONB persistence must fail closed on the offending value, not the whole run.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from math import isfinite
from typing import Any


def to_json_safe(value: Any, *, _active: set[int] | None = None) -> Any:
    """Return a JSON-serializable copy while preserving cycle boundaries."""
    active = _active if _active is not None else set()

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")

    marker = id(value)
    if marker in active:
        return "[CIRCULAR_REFERENCE]"

    if isinstance(value, Mapping):
        active.add(marker)
        try:
            return {
                str(key): to_json_safe(item, _active=active)
                for key, item in value.items()
            }
        finally:
            active.remove(marker)

    if isinstance(value, (list, tuple)):
        active.add(marker)
        try:
            return [to_json_safe(item, _active=active) for item in value]
        finally:
            active.remove(marker)

    if isinstance(value, set):
        active.add(marker)
        try:
            return [to_json_safe(item, _active=active) for item in sorted(value, key=str)]
        finally:
            active.remove(marker)

    return str(value)
