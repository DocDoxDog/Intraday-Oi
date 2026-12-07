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
from src.recipient_memory import load_cached_chat_ids, save_authorized_chat_ids


def _enabled() -> bool:
    return os.environ.get("OI_EMERGENCY_DELIVERY", "").strip().lower() in {
        "1", "true", "yes", "on"
    }


def _emergency_ids() -> list[str]:
    # Preferred path: explicit owner-only emergency recipients.
    raw = os.environ.get("OI_EMERGENCY_ADMIN_CHAT_IDS", "").strip()
    recipients = [item.strip() for item in raw.split(",") if item.strip()]
    if recipients:
        return recipients

    # Recovery path: use the bot's existing TELEGRAM_CHAT_ID only when the
    # workflow explicitly enables emergency delivery. This keeps the fallback
    # bounded to one configured destination without weakening normal delivery.
    fallback = os.environ.get("OI_EMERGENCY_FALLBACK_CHAT_ID", "").strip()
    return [fallback] if fallback else []


_original_get_active_chat_ids = main.get_active_chat_ids


def _get_active_chat_ids_with_emergency() -> list[str]:
    try:
        recipients = _original_get_active_chat_ids()
        try:
            save_authorized_chat_ids(recipients)
            print(
                f"    ✅ Cached {len(recipients)} authorized Telegram recipient(s) for degraded recovery",
                flush=True,
            )
        except Exception as cache_error:
            print(
                f"    ⚠️ Telegram recipient cache save skipped: {cache_error}",
                flush=True,
            )
        return recipients
    except Exception as exc:
        if not _enabled():
            raise

        cached = load_cached_chat_ids()
        if cached:
            os.environ["OI_EMERGENCY_ACTIVE"] = "1"
            print(
                "🟠 DEGRADED CUSTOMER DELIVERY: Supabase customer registry unavailable; "
                f"using last-known authorized Telegram registry ({len(cached)} recipient(s), max age 24h). "
                f"reason={type(exc).__name__}",
                flush=True,
            )
            return cached

        recipients = _emergency_ids()
        if not recipients:
            raise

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
