"""Runtime policy for GOLD OI BOT V3.

The scheduler is external. The pipeline decides what each invocation may
persist and whether it may deliver customer messages.

desk = customer-facing analysis; no full option-chain archival by default.
reconcile = daily OI checkpoint; persist one full chain and do not notify by default.
manual = explicit operator run; safe defaults match desk.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from typing import Mapping, Any

BANGKOK_TZ = timezone(timedelta(hours=7))
VALID_SLOTS = ("10:00", "14:00", "19:00", "21:00", "22:30", "23:30")

def _bool_env(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}

def _default_slot(now: datetime) -> str:
    local = now.astimezone(BANGKOK_TZ)
    minutes = local.hour * 60 + local.minute
    if minutes >= 1410:
        return "23:30"
    if minutes >= 1350:
        return "22:30"
    if minutes >= 1260:
        return "21:00"
    if minutes >= 1140:
        return "19:00"
    if minutes >= 840:
        return "14:00"
    return "10:00"

@dataclass(frozen=True)
class RunPolicy:
    mode: str
    slot: str
    notify: bool
    persist_chain: bool
    archive_images: bool

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["policy_version"] = "oi-runtime-v1"
        payload["customer_delivery"] = "ENABLED" if self.notify else "DISABLED"
        payload["chain_persistence"] = "DAILY_CHECKPOINT" if self.persist_chain else "SERVING_ONLY"
        payload["image_archive"] = "ENABLED" if self.archive_images else "IN_MEMORY_DELIVERY"
        return payload

def load_run_policy(environ: Mapping[str, str] | None = None, now: datetime | None = None) -> RunPolicy:
    env = environ or os.environ
    mode = str(env.get("OI_RUN_MODE") or "desk").strip().lower()
    if mode in {"archive", "daily", "reconciliation"}:
        mode = "reconcile"
    elif mode not in {"desk", "manual", "reconcile"}:
        mode = "desk"

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    slot = str(env.get("OI_REPORT_SLOT") or "").strip()
    if slot not in VALID_SLOTS:
        slot = _default_slot(current)

    return RunPolicy(
        mode=mode,
        slot=slot,
        notify=_bool_env(env, "OI_NOTIFY", mode != "reconcile"),
        persist_chain=_bool_env(env, "OI_PERSIST_CHAIN", mode == "reconcile"),
        archive_images=_bool_env(env, "OI_ARCHIVE_IMAGES", False),
    )