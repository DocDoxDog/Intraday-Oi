"""Run the live pipeline with an explicit owner-only emergency Telegram fallback.

Normal customer authorization always uses Supabase. If the Supabase customer
registry is unavailable, this fallback is used only when OI_EMERGENCY_DELIVERY
is explicitly enabled and OI_EMERGENCY_ADMIN_CHAT_IDS is present.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Allow direct execution from GitHub Actions as `python scripts/...`.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import src.main as main


def _enabled() -> bool:
    return os.environ.get("OI_EMERGENCY_DELIVERY", "").strip().lower() in {
        "1", "true", "yes", "on"
    }


def _emergency_ids() -> list[str]:
    raw = os.environ.get("OI_EMERGENCY_ADMIN_CHAT_IDS", "").strip()
    if not raw:
        # Emergency mode may reuse the owner bot recipient already configured
        # in TELEGRAM_CHAT_ID. This path is reachable only when
        # OI_EMERGENCY_DELIVERY is explicitly enabled and normal Supabase
        # authorization is unavailable.
        raw = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    return [item.strip() for item in raw.split(",") if item.strip()]


_original_get_active_chat_ids = main.get_active_chat_ids


def _get_active_chat_ids_with_emergency() -> list[str]:
    try:
        return _original_get_active_chat_ids()
    except Exception as exc:
        if not _enabled():
            raise
        recipients = _emergency_ids()
        if not recipients:
            raise
        # Tell the main pipeline that the explicit owner-only fallback was used.
        # This is the only condition that may fail-open the delivery cooldown.
        os.environ["OI_EMERGENCY_ACTIVE"] = "1"
        print(
            "🟠 EMERGENCY DELIVERY: Supabase customer registry unavailable; "
            f"sending owner-only Telegram delivery to {len(recipients)} configured recipient(s). "
            f"reason={type(exc).__name__}",
            flush=True,
        )
        return recipients


main.get_active_chat_ids = _get_active_chat_ids_with_emergency


if __name__ == "__main__":
    main.run()
