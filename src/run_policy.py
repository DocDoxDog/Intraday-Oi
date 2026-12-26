"""Runtime policy for GOLD OI BOT V3.

The external scheduler can call this workflow every 15 minutes. The runtime
treats every invocation as a heartbeat and decides persistence/delivery.

Modes:
- desk = customer-facing heartbeat analysis.
- reconcile = explicit daily OI checkpoint mode.
- weekly_recap = Saturday completed-week recap.
- weekly_plan = Sunday next-week plan.
- daily_plan = daily market + event risk brief.
- manual = operator/test mode.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from typing import Mapping, Any

BANGKOK_TZ = timezone(timedelta(hours=7))

def _bool_env(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}

def _rolling_quarter(dt: datetime) -> str:
    minute = (dt.minute // 15) * 15
    return f"{dt.hour:02d}:{minute:02d}"

def _auto_daily_checkpoint(dt: datetime, env: Mapping[str, str]) -> bool:
    # cron-job.org runs every 15 minutes; tolerate scheduler startup delay
    # within that heartbeat window after the configured daily checkpoint.
    try:
        hour = int(env.get("OI_DAILY_RECONCILE_HOUR", "23"))
    except (TypeError, ValueError):
        hour = 23
    try:
        minute = int(env.get("OI_DAILY_RECONCILE_MINUTE", "30"))
    except (TypeError, ValueError):
        minute = 30
    hour = min(23, max(0, hour))
    minute = min(59, max(0, minute))
    elapsed_minutes = (dt.hour * 60 + dt.minute) - (hour * 60 + minute)
    return 0 <= elapsed_minutes < 15

@dataclass(frozen=True)
class RunPolicy:
    mode: str
    slot: str
    notify: bool
    persist_chain: bool
    archive_images: bool
    daily_checkpoint: bool

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["policy_version"] = "oi-runtime-v2"
        payload["scheduler_cadence"] = "15m-heartbeat"
        payload["customer_delivery"] = "ENABLED" if self.notify else "DISABLED"
        payload["chain_persistence"] = "DAILY_CHECKPOINT" if self.persist_chain else "SERVING_ONLY"
        payload["image_archive"] = "ENABLED" if self.archive_images else "IN_MEMORY_DELIVERY"
        return payload

def load_run_policy(environ: Mapping[str, str] | None = None, now: datetime | None = None) -> RunPolicy:
    env = environ or os.environ
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    local = current.astimezone(BANGKOK_TZ)

    mode = str(env.get("OI_RUN_MODE") or "desk").strip().lower()
    if mode in {"archive", "daily", "reconciliation"}:
        mode = "reconcile"
    elif mode in {"saturday_recap", "week_recap", "weekly_recap"}:
        mode = "weekly_recap"
    elif mode in {"sunday_plan", "week_plan", "weekly_plan"}:
        mode = "weekly_plan"
    elif mode not in {"desk", "manual", "reconcile", "weekly_recap", "weekly_plan", "daily_plan"}:
        mode = "desk"

    slot = str(env.get("OI_REPORT_SLOT") or "").strip() or _rolling_quarter(local)
    explicit_persist = str(env.get("OI_PERSIST_CHAIN") or "").strip()
    auto_checkpoint = _auto_daily_checkpoint(local, env) and mode == "desk"
    if explicit_persist:
        persist_chain = _bool_env(env, "OI_PERSIST_CHAIN", False)
    else:
        persist_chain = mode == "reconcile" or auto_checkpoint

    if mode == "weekly_recap":
        slot = slot if slot != _rolling_quarter(local) else "WEEKLY_RECAP"
    elif mode == "weekly_plan":
        slot = slot if slot != _rolling_quarter(local) else "WEEKLY_PLAN"

    return RunPolicy(
        mode=mode,
        slot=slot,
        notify=_bool_env(env, "OI_NOTIFY", True),
        persist_chain=persist_chain,
        # Charts are ephemeral delivery artifacts; never archive them to
        # Supabase Storage, regardless of legacy environment configuration.
        archive_images=False,
        daily_checkpoint=auto_checkpoint or mode == "reconcile",
    )
