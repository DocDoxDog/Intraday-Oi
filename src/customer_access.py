"""Deterministic customer delivery authorization.

The legacy customer table predates user_entitlements, so customers without an
entitlement row remain eligible when active=true. Once a customer has any GOLD
entitlement row, that entitlement becomes authoritative for GOLD delivery.
This prevents accidental lockouts while ensuring an explicit inactive
entitlement cannot be bypassed by customers.active alone.
"""

from __future__ import annotations


# Explicit Telegram-only exception for a manually approved recipient.
# Keep this separate from the Supabase customer/entitlement registry and never
# apply it to LINE recipients.
HARDCODED_TELEGRAM_RECIPIENTS = {
    "8166755737": "Bam paweena",
}


def resolve_telegram_access(
    customers: list[dict],
    entitlements: list[dict],
    *,
    include_hardcoded_recipients: bool = False,
) -> dict:
    by_customer: dict[int, list[dict]] = {}
    for row in entitlements or []:
        try:
            customer_id = int(row.get("customer_id"))
        except (TypeError, ValueError):
            continue
        by_customer.setdefault(customer_id, []).append(row)

    authorized: list[str] = []
    blocked: list[dict] = []
    legacy_fallback: list[dict] = []

    for customer in customers or []:
        try:
            customer_id = int(customer.get("id"))
        except (TypeError, ValueError):
            customer_id = None

        chat_id = str(customer.get("chat_id") or "").strip()
        active = bool(customer.get("active", False))
        want_telegram = bool(customer.get("want_telegram", True))
        rows = by_customer.get(customer_id, [])

        if not chat_id or not active or not want_telegram:
            blocked.append(
                {
                    "customer_id": customer_id,
                    "chat_id": chat_id,
                    "name": customer.get("name"),
                    "reason": (
                        "CUSTOMER_INACTIVE"
                        if not active
                        else "TELEGRAM_OPT_OUT"
                        if not want_telegram
                        else "CHAT_ID_MISSING"
                    ),
                }
            )
            continue

        # No entitlement row means this is a legacy customer created before
        # user_entitlements existed. Preserve access rather than surprising
        # currently active customers with an immediate lockout.
        if not rows:
            authorized.append(chat_id)
            legacy_fallback.append(
                {
                    "customer_id": customer_id,
                    "chat_id": chat_id,
                    "name": customer.get("name"),
                    "reason": "NO_GOLD_ENTITLEMENT_ROW",
                }
            )
            continue

        gold_rows = [
            row
            for row in rows
            if str(row.get("asset_code") or "").upper() in {"GOLD", "ALL"}
            and str(row.get("feature") or "").upper() in {"ALL", "GOLD"}
        ]
        if any(bool(row.get("active")) for row in gold_rows):
            authorized.append(chat_id)
            continue

        blocked.append(
            {
                "customer_id": customer_id,
                "chat_id": chat_id,
                "name": customer.get("name"),
                "reason": "GOLD_ENTITLEMENT_INACTIVE",
            }
        )

    if include_hardcoded_recipients:
        authorized.extend(HARDCODED_TELEGRAM_RECIPIENTS)

    return {
        "authorized_chat_ids": sorted(set(authorized)),
        "blocked": blocked,
        "legacy_fallback": legacy_fallback,
        "hardcoded_recipients": (
            dict(HARDCODED_TELEGRAM_RECIPIENTS)
            if include_hardcoded_recipients
            else {}
        ),
    }
