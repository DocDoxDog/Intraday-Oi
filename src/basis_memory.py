"""Small durable basis memory independent of Supabase.

GitHub Actions restores this file from cache between live runs. Keeping the
memory outside Supabase means a storage-quota incident does not force the
basis filter back to a raw one-tick observation.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def basis_state_path() -> Path:
    return Path(
        os.environ.get("OI_BASIS_STATE_PATH", ".runtime/basis_state.json")
    )


def load_basis_memory(
    path: str | os.PathLike[str] | None = None,
    *,
    limit: int = 49,
    contract: str | None = None,
) -> list[dict[str, Any]]:
    target = Path(path) if path else basis_state_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    rows = payload.get("observations") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        return []
    clean: list[dict[str, Any]] = []
    for row in rows[-max(1, int(limit)):]:
        if not isinstance(row, dict):
            continue
        value = row.get("basis_diff")
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        row_contract = str(row.get("contract") or "").strip()
        if contract is not None and row_contract != str(contract).strip():
            continue
        clean.append(
            {
                "captured_at": row.get("captured_at"),
                "contract": row_contract or None,
                "basis_diff": value,
                "used_basis": row.get("used_basis"),
                "future_price": row.get("future_price"),
                "spot_price": row.get("spot_price"),
            }
        )
    return clean


def append_basis_observation(
    basis_diff: float,
    *,
    used_basis: float | None = None,
    captured_at: str | None = None,
    contract: str | None = None,
    future_price: float | None = None,
    spot_price: float | None = None,
    path: str | os.PathLike[str] | None = None,
    limit: int = 49,
) -> None:
    target = Path(path) if path else basis_state_path()
    rows = load_basis_memory(target, limit=limit - 1)
    rows.append(
        {
            "captured_at": captured_at
            or datetime.now(timezone.utc).isoformat(),
            "contract": str(contract).strip() if contract else None,
            "basis_diff": round(float(basis_diff), 5),
            "used_basis": (
                round(float(used_basis), 5)
                if used_basis is not None
                else None
            ),
            "future_price": (
                round(float(future_price), 5)
                if future_price is not None
                else None
            ),
            "spot_price": (
                round(float(spot_price), 5)
                if spot_price is not None
                else None
            ),
        }
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "version": "basis-memory-v1",
                "observations": rows[-max(1, int(limit)):],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
