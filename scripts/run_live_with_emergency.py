"""Run the live pipeline with controlled degraded Telegram delivery.

Normal customer authorization uses Supabase. When the customer registry is
unavailable, every independently known active recipient source is merged:

1. explicit active-customer allowlist (environment-backed),
2. last-known encrypted customer registry cache,
3. owner/admin fallback only when no customer recipients are known.

This avoids the previous "pick one source" behavior that could silently drop
customers such as Dew during a Supabase outage.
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
from src.recipient_memory import (
    clean_chat_ids,
    filter_quarantined_chat_ids,
    load_cached_chat_ids,
    save_authorized_chat_ids,
)


def _enabled() -> bool:
    return os.environ.get("OI_EMERGENCY_DELIVERY", "").strip().lower() in {
        "1", "true", "yes", "on"
    }


def _clean_chat_ids(values: list[str] | tuple[str, ...] | None) -> list[str]:
    """Normalize, deduplicate, and discard invalid Telegram recipient IDs."""
    return clean_chat_ids(values)


# Temporary production allowlist requested by the owner.
# Keep only until the customer registry/cache path is independently healthy.
HARDCODED_ACTIVE_TELEGRAM_CHAT_IDS = (
    "6366135709",
    "7809999023",
    "6892594260",
    "7647796564",
    "6388937591",
    "8622081180",
    "7287512142",
    "8629494695",
    "8166755737",  # Bam paweena: owner-approved Telegram recipient
)


def _configured_active_chat_ids() -> list[str]:
    """Return the temporary hardcoded customer set plus any env additions."""
    raw = os.environ.get("OI_ACTIVE_TELEGRAM_CHAT_IDS", "").strip()
    configured = _clean_chat_ids(raw.split(","))
    return _clean_chat_ids(list(HARDCODED_ACTIVE_TELEGRAM_CHAT_IDS) + configured)

def _merge_recipient_sources(*sources: list[str] | tuple[str, ...]) -> list[str]:
    """Merge all known customer-recipient sources instead of choosing one."""
    merged: list[str] = []
    for source in sources:
        merged.extend(source or [])
    return filter_quarantined_chat_ids(_clean_chat_ids(merged))


def _emergency_ids() -> list[str]:
    # Owner/admin final fallback only when no customer registry source exists.
    raw = os.environ.get("OI_EMERGENCY_ADMIN_CHAT_IDS", "").strip()
    recipients = _clean_chat_ids(raw.split(","))
    if recipients:
        return recipients

    # Recovery path: use the bot's existing TELEGRAM_CHAT_ID only when the
    # workflow explicitly enables emergency delivery. This keeps the fallback
    # bounded to one configured destination without weakening normal delivery.
    fallback = os.environ.get("OI_EMERGENCY_FALLBACK_CHAT_ID", "").strip()
    return filter_quarantined_chat_ids([fallback] if fallback else [])


_original_get_active_chat_ids = main.get_active_chat_ids


def _get_active_chat_ids_with_emergency() -> list[str]:
    try:
        registry_recipients = _original_get_active_chat_ids()
        # Supabase is authoritative when it returns authorized recipients.
        # An empty result during emergency mode is treated as a degraded
        # registry state, not as a silent "send to nobody" decision.
        recipients = filter_quarantined_chat_ids(_clean_chat_ids(registry_recipients))
        if recipients:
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
            print(
                f"    📣 Telegram customer delivery source=supabase registry recipients={len(recipients)}",
                flush=True,
            )
            return recipients

        if not _enabled():
            print(
                "    🟠 Telegram customer registry returned zero authorized recipients; "
                "emergency recovery is disabled, so no fallback is applied",
                flush=True,
            )
            return []

        configured = _configured_active_chat_ids()
        cached = load_cached_chat_ids()

        # Empty registry responses are indistinguishable from a transient
        # registry/entitlement failure at the delivery boundary. In explicit
        # emergency mode, merge the known active allowlist and last-known cache.
        merged = _merge_recipient_sources(configured, cached)
        if merged:
            os.environ["OI_EMERGENCY_ACTIVE"] = "1"
            try:
                save_authorized_chat_ids(merged)
            except Exception as cache_error:
                print(
                    f"    ⚠️ Active Telegram registry cache refresh skipped: {cache_error}",
                    flush=True,
                )
            sources = []
            if configured:
                sources.append(f"allowlist={len(configured)}")
            if cached:
                sources.append(f"cache={len(cached)}")
            print(
                "🟠 DEGRADED CUSTOMER DELIVERY: Supabase customer registry returned "
                f"zero authorized recipients; merged known active Telegram recipients "
                f"({len(merged)} total; {', '.join(sources)}).",
                flush=True,
            )
            return merged

        recipients = _emergency_ids()
        if not recipients:
            print(
                "    ❌ Emergency Telegram recovery has no configured recipient fallback",
                file=sys.stderr,
            )
            return []

        os.environ["OI_EMERGENCY_ACTIVE"] = "1"
        print(
            "🟠 EMERGENCY DELIVERY INCOMPLETE: Supabase customer registry returned zero "
            "authorized recipients and no active customer registry/cache was available; "
            f"sending only {len(recipients)} configured owner/admin recipient(s).",
            flush=True,
        )
        return recipients
    except Exception as exc:
        if not _enabled():
            raise

        configured = _configured_active_chat_ids()
        cached = load_cached_chat_ids()
        merged = _merge_recipient_sources(configured, cached)
        if merged:
            os.environ["OI_EMERGENCY_ACTIVE"] = "1"
            try:
                save_authorized_chat_ids(merged)
            except Exception as cache_error:
                print(
                    f"    ⚠️ Active Telegram registry cache refresh skipped: {cache_error}",
                    flush=True,
                )
            sources = []
            if configured:
                sources.append(f"allowlist={len(configured)}")
            if cached:
                sources.append(f"cache={len(cached)}")
            print(
                "🟠 DEGRADED CUSTOMER DELIVERY: Supabase customer registry unavailable; "
                f"merged all known active Telegram recipients ({len(merged)} total; "
                f"{', '.join(sources)}). reason={type(exc).__name__}",
                flush=True,
            )
            return merged

        recipients = _emergency_ids()
        if not recipients:
            raise

        os.environ["OI_EMERGENCY_ACTIVE"] = "1"
        print(
            "🟠 EMERGENCY DELIVERY INCOMPLETE: Supabase customer registry unavailable "
            "and no active customer registry/cache was available; "
            f"sending only {len(recipients)} configured owner/admin recipient(s). "
            f"reason={type(exc).__name__}",
            flush=True,
        )
        return recipients


main.get_active_chat_ids = _get_active_chat_ids_with_emergency


if __name__ == "__main__":
    main.run()
