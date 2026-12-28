"""
supabase_client.py
===================
Insert record ลง table `options_flow_snapshots`
ใช้ service role key เท่านั้น (RLS เปิดอยู่ ไม่มี public policy)
"""

import os
import re
import math
import time
import uuid
from datetime import datetime, timezone
from src.event_outcome_engine import HORIZONS_SECONDS, measure_outcome
from supabase import create_client, Client
from src.json_safety import to_json_safe

SCREENSHOT_BUCKET = os.environ.get("SUPABASE_STORAGE_BUCKET", "oi-screenshots")
# bucket เป็น private — ใช้ signed URL อายุสั้น (แค่พอให้ Telegram ดึงรูปทัน)
# เพราะ CME data ต้องใช้ส่วนตัวเท่านั้น ห้ามเปิด public (ดู README หัวข้อ "ข้อควรระวัง")
SIGNED_URL_EXPIRY_SECONDS = 3600

def _num(value):
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None

# Keep the insert compatible with deployments that have the original schema.
# New enrichment fields (spot_price, basis_diff, cfd_price, technical_context)
# remain available to analysis and inside raw_series JSONB, but are not sent as
# top-level columns unless a migration explicitly adds them.
SNAPSHOT_COLUMNS = {
    "captured_at", "contract", "dte", "future_price", "future_chg",
    "put_volume", "call_volume", "vol", "vol_chg", "delta_levels",
    "raw_series", "product", "asset_code", "spot_price", "basis_diff", "cfd_price",
    "price_conversion", "technical_context", "ai_summary",
    "dte_low_cofidence",
}


def get_client() -> Client:
    url = os.environ["SUPABASE_URL"]
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    # The service-role key can write to any project it belongs to. Verify the
    # host before creating a client so a misconfigured Actions secret cannot
    # silently send live market data to a different Supabase project.
    from src.supabase_project_identity import validate_supabase_project_identity

    validate_supabase_project_identity(
        url,
        os.environ.get("OI_EXPECTED_SUPABASE_PROJECT_REF"),
    )
    return create_client(url, key)


def upload_screenshot(image_bytes: bytes | None, contract: str | None = None) -> dict | None:
    """อัปโหลดรูป chart ขึ้น Storage bucket (private) แล้วคืน dict {path, signed_url}
    signed_url หมดอายุใน SIGNED_URL_EXPIRY_SECONDS (พอส่ง Telegram ทัน) แต่ path ไม่หมดอายุ
    เก็บ path ไว้ด้วยเพื่อ regenerate signed url ใหม่ได้ทีหลังตอนอยากดูรูปย้อนหลัง
    ใช้ service role key ซึ่ง bypass RLS อยู่แล้ว ไม่ต้องตั้ง storage policy เพิ่ม"""
    if not image_bytes:
        return None

    client = get_client()
    # Supabase Storage object keys reject/interpret several characters that
    # appear in QuikStrike contract headings: |, ™, %, parentheses and spaces.
    # Keep only portable ASCII key characters; the original contract remains
    # in the database row, so no identifying information is lost.
    safe_contract = re.sub(r"[^A-Za-z0-9._-]+", "_", contract or "unknown")
    safe_contract = re.sub(r"_+", "_", safe_contract).strip("._-") or "unknown"
    # Object keys must be unique across rapid scheduled runs. Second-level
    # timestamps can collide and cause Storage 409s, which would silently drop
    # the real QuikStrike source screenshot from delivery.
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    unique_suffix = uuid.uuid4().hex[:10]
    path = f"{safe_contract}/{timestamp}-{unique_suffix}.png"

    client.storage.from_(SCREENSHOT_BUCKET).upload(
        path, image_bytes, {"content-type": "image/png"}
    )
    signed = client.storage.from_(SCREENSHOT_BUCKET).create_signed_url(
        path, SIGNED_URL_EXPIRY_SECONDS
    )
    signed_url = signed.get("signedURL") or signed.get("signedUrl")
    return {"path": path, "signed_url": signed_url}


def get_signed_url(path: str, expiry_seconds: int = SIGNED_URL_EXPIRY_SECONDS) -> str | None:
    """เรียกใหม่ทีหลังได้ตอนอยากดูรูปย้อนหลัง (signed url เดิมหมดอายุไปแล้ว)"""
    client = get_client()
    signed = client.storage.from_(SCREENSHOT_BUCKET).create_signed_url(path, expiry_seconds)
    return signed.get("signedURL") or signed.get("signedUrl")


def _bar_is_final(bar_time: str, timeframe: str, now: datetime | None = None) -> bool:
    """Return True only when the provider bar's interval has fully closed."""
    try:
        stamp = datetime.fromisoformat(str(bar_time).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        stamp = stamp.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return False

    minutes = {
        "m1": 1, "m5": 5, "m15": 15, "m30": 30,
        "h1": 60, "h4": 240, "d1": 1440,
    }.get(str(timeframe).lower())
    if minutes is None:
        return False
    current = now or datetime.now(timezone.utc)
    elapsed = (current - stamp).total_seconds()
    return elapsed >= minutes * 60


def upsert_market_bars(technical_context: dict) -> int:
    """Persist Twelve Data OHLCV with correct final/in-progress bar state."""
    client=get_client()
    rows=[]
    for timeframe,bars in (technical_context.get("ohlcv") or {}).items():
        for bar in bars or []:
            bar_time=bar.get("datetime") or bar.get("bar_time")
            if not bar_time:
                continue
            # Normalize equivalent timestamp spellings before de-duplication.
            # Twelve Data can return the same UTC bar with different offset/
            # separator representations across overlapping windows.
            try:
                parsed_time = datetime.fromisoformat(str(bar_time).replace("Z", "+00:00"))
                if parsed_time.tzinfo is None:
                    parsed_time = parsed_time.replace(tzinfo=timezone.utc)
                bar_time = parsed_time.astimezone(timezone.utc).isoformat()
            except (TypeError, ValueError):
                bar_time = str(bar_time).strip()
            rows.append({
                "source":"twelve_data",
                "instrument":technical_context.get("symbol") or "XAU/USD",
                "timeframe":timeframe,
                "bar_time":bar_time,
                "open":bar.get("open"),"high":bar.get("high"),
                "low":bar.get("low"),"close":bar.get("close"),
                "volume":bar.get("volume"),
                "is_final": _bar_is_final(bar_time, timeframe),
                "timezone": "UTC",
                "provenance": {
                    "source":"twelve_data",
                    "symbol":technical_context.get("symbol") or "XAU/USD",
                    "timeframe": timeframe,
                    "quality": "validated_ohlc",
                },
            })
    if not rows:
        return 0

    # Twelve Data windows can overlap/repeat a bar. Postgres rejects an
    # upsert batch when the same unique key appears twice in that single
    # statement (SQLSTATE 21000), so collapse duplicates before writing.
    unique_rows = {}
    for row in rows:
        key = (
            row["source"],
            row["instrument"],
            row["timeframe"],
            row["bar_time"],
        )
        unique_rows[key] = row

    deduped = list(unique_rows.values())
    client.table("market_bars").upsert(
        deduped,
        on_conflict="source,instrument,timeframe,bar_time",
    ).execute()
    return len(deduped)



def resolve_market_event_outcomes(client=None, instrument: str | None = None) -> int:
    """Fill fixed-horizon outcomes for observed events using stored m5 bars."""
    client = client or get_client()
    query = (
        client.table("market_events")
        .select("id,event_time,detected_at,level,direction,evidence,path_before")
        .eq("status", "OBSERVED")
        .order("event_time", desc=True)
        .limit(100)
    )
    if instrument:
        query = query.eq("instrument", instrument)
    events = query.execute().data or []
    if not events:
        return 0

    bars_query = (
        client.table("market_bars")
        .select("bar_time,open,high,low,close,volume")
        .eq("source", "twelve_data")
        .eq("timeframe", "m5")
        .eq("is_final", True)
        .order("bar_time", desc=False)
        .limit(1000)
    )
    if instrument:
        bars_query = bars_query.eq("instrument", instrument)
    bars = bars_query.execute().data or []
    if not bars:
        return 0

    written = 0
    for event in events:
        path_before = event.get("path_before") or {}
        nodes = path_before.get("nodes") or []
        for horizon in HORIZONS_SECONDS:
            existing = (
                client.table("market_event_outcomes")
                .select("id")
                .eq("event_id", event["id"])
                .eq("horizon_seconds", horizon)
                .limit(1)
                .execute()
            )
            if existing.data:
                continue
            measured = measure_outcome(event, bars, nodes=nodes, horizon_seconds=horizon)
            if measured is None:
                continue
            client.table("market_event_outcomes").insert({
                "event_id": event["id"],
                "horizon_seconds": horizon,
                "observed_at": measured["observed_at"],
                "forward_return": measured["forward_return"],
                "forward_range": measured["forward_range"],
                "mfe": measured["mfe"],
                "mae": measured["mae"],
                "next_node_hit": measured["next_node_hit"],
                "next_node_id": measured["next_node_id"],
                "time_to_next_node_seconds": measured["time_to_next_node_seconds"],
                "outcome_state": measured["outcome_state"],
                "metrics": measured["metrics"],
            }).execute()
            written += 1
    return written


def persist_flow_intelligence(parsed: dict, ai_result: dict, snapshot_id: int | None = None) -> dict:
    """Persist deterministic state/path/event evidence for replay and audit."""
    client = get_client()
    raw = parsed.get("raw_series") or {}
    state = raw.get("market_state") or {}
    flow = raw.get("market_flow") or {}
    path = flow.get("path") or ai_result.get("structural_path") or {}
    observed_at = parsed.get("observed_at") or parsed.get("retrieved_at")
    instrument = ((parsed.get("technical_context") or {}).get("symbol") or parsed.get("symbol") or "XAU/USD")

    state_row = {
        "as_of": observed_at,
        "instrument": instrument,
        "state_version": "market-state-v2",
        "regime": state.get("regime"),
        "price_state": state.get("price"),
        "volatility_state": state.get("volatility"),
        "options_state": state.get("gamma"),
        "macro_state": raw.get("macro_state"),
        "technical_state": state.get("technical"),
        "path_state": path,
        "evidence_refs": {"snapshot_id": snapshot_id, "market_flow_version": flow.get("version")},
        "data_quality": {"flow_status": flow.get("status"), "cfd_complete": state.get("cfd_complete")},
    }
    state_result = client.table("market_state_snapshots").insert(state_row).execute()
    state_id = (state_result.data or [{}])[0].get("id")

    node_ids = {}
    nodes = path.get("nodes") or flow.get("nodes") or []
    node_rows = []
    for node in nodes:
        if not isinstance(node, dict) or node.get("level") is None:
            continue
        node_rows.append({
            "snapshot_id": state_id,
            "instrument": instrument,
            "observed_at": observed_at,
            "level": node.get("level"),
            "futures_level": node.get("futures_level"),
            "cfd_level": node.get("level"),
            "node_type": node.get("node_type") or "STRUCTURAL_NODE",
            "role": node.get("role"),
            "tier": node.get("tier"),
            "direction": node.get("direction"),
            "source": node.get("source"),
            # The database requires a scope; preserve uncertainty explicitly instead of failing the whole node batch.
            "expiry_scope": node.get("expiry_scope") or "UNKNOWN",
            "oi_context": node.get("oi_context") or {},
            "risk_context": node.get("risk_context") or {},
            "local_prominence": node.get("local_prominence"),
            "distance_from_price": node.get("distance_from_price"),
            "volatility_distance": node.get("volatility_distance"),
            "state": node.get("state") or "UNKNOWN",
            "evidence_refs": node.get("evidence_refs") or [],
        })
    if node_rows:
        nr = client.table("structural_nodes").insert(node_rows).execute()
        for row, node in zip(nr.data or [], node_rows):
            node_ids[round(float(node["level"]), 5)] = row.get("id")

    transition_rows = []
    for transition in path.get("transitions") or []:
        if not isinstance(transition, dict):
            continue
        from_level = transition.get("from")
        to_level = transition.get("to")
        if from_level in (None, "CURRENT") or to_level in (None, "CURRENT"):
            continue
        from_id = node_ids.get(round(float(from_level), 5)) if _num(from_level) is not None else None
        to_id = node_ids.get(round(float(to_level), 5)) if _num(to_level) is not None else None
        if from_id and to_id:
            transition_rows.append({
                "from_node_id": from_id,
                "to_node_id": to_id,
                "condition_type": transition.get("condition_type") or "UNKNOWN",
                "condition": transition.get("condition") or {},
                "mechanism": transition.get("mechanism"),
                "priority": transition.get("priority"),
                "state": transition.get("state"),
                "evidence_refs": transition.get("evidence_refs") or [],
            })
    if transition_rows:
        client.table("structural_transitions").upsert(
            transition_rows,
            on_conflict="from_node_id,to_node_id,condition_type",
        ).execute()

    event = path.get("observed_last_event") or "NONE"
    event_id = None
    event_time = path.get("observed_event_time") or observed_at
    if event != "NONE" and event_time:
        current = _num(path.get("current_price")) or _num(parsed.get("cfd_price"))
        event_level = _num(path.get("observed_event_level")) or (path.get("upper_node") or path.get("lower_node") or {}).get("level")
        observed_node = path.get("observed_event_node") or {}
        observed_node_level = _num(observed_node.get("level"))
        if event == "BREAK_ACCEPT":
            direction = "UP" if observed_node_level is not None and current is not None and observed_node_level >= current else "DOWN"
        elif event == "RECLAIM":
            direction = "UP" if observed_node_level is not None and current is not None and observed_node_level <= current else "DOWN"
        elif event == "REJECT":
            upper_level = _num((path.get("upper_node") or {}).get("level"))
            lower_level = _num((path.get("lower_node") or {}).get("level"))
            if upper_level is not None and event_level is not None and abs(event_level - upper_level) < 1e-5:
                direction = "DOWN"
            elif lower_level is not None and event_level is not None and abs(event_level - lower_level) < 1e-5:
                direction = "UP"
            else:
                direction = None
        else:
            direction = None

        # Idempotency: the same bar/event/node must not become a new event every
        # scheduler run. A later run can still create a new event after the bar
        # timestamp changes.
        existing = (
            client.table("market_events")
            .select("id")
            .eq("instrument", instrument)
            .eq("event_type", event)
            .eq("event_time", event_time)
            .eq("source_type", "conditional_path")
            .limit(1)
            .execute()
        )
        if existing.data:
            event_id = existing.data[0].get("id")
        else:
            inserted = client.table("market_events").insert({
                "event_time": event_time,
                "detected_at": observed_at,
                "instrument": instrument,
                "event_type": event,
                "source_type": "conditional_path",
                "source_ref": str(snapshot_id or state_id or observed_at),
                "level": event_level,
                "direction": direction,
                "magnitude": None,
                "status": "OBSERVED",
                "evidence": {"path": path, "current_price": current},
                "state_before": state,
                "state_after": state,
                "path_before": path,
                "path_after": path,
            }).execute()
            event_id = (inserted.data or [{}])[0].get("id")

    # Resolve older observed events against persisted OHLC bars. Only bars
    # strictly after event_time are eligible, so outcome measurement cannot
    # leak the event bar into the result.
    outcomes_written = resolve_market_event_outcomes(client, instrument=instrument)
    return {
        "state_id": state_id,
        "nodes": len(node_rows),
        "transitions": len(transition_rows),
        "event": event,
        "event_id": event_id,
        "outcomes_written": outcomes_written,
    }

def insert_snapshot(
    parsed: dict,
    ai_summary: str | None = None,
    screenshot_path: str | None = None,
    screenshot_url: str | None = None,
    gamma_table_path: str | None = None,
    gamma_table_url: str | None = None,
    gamma_table_full_path: str | None = None,
    gamma_table_full_url: str | None = None,
) -> dict:
    client = get_client()
    row = {
        **{
            key: (
                to_json_safe(value)
                if key in {"delta_levels", "raw_series", "price_conversion", "technical_context"}
                else value
            )
            for key, value in parsed.items()
            if key in SNAPSHOT_COLUMNS
        },
        "dte_low_cofidence": parsed.get("dte_low_confidence"),
        "ai_summary": ai_summary,
        # Image bytes/paths are deliberately excluded from database persistence.
        # Legacy arguments remain accepted for caller compatibility only.
    }
    result = client.table("options_flow_snapshots").insert(row).execute()
    return result.data[0] if result.data else {}


def insert_news_announcements(items: list[dict]) -> list[dict]:
    """Upsert news/calendar facts and return only new or materially changed events.

    Economic-calendar rows are mutable: an event is often stored before release
    with no Actual, then the same source row gains Actual after release. Treat
    that transition as an update to the same event instead of creating a
    duplicate announcement.
    """
    if not items:
        return []

    client = get_client()
    normalized_items: list[dict] = []
    unique_items: dict[tuple[str, str], dict] = {}
    for item in items:
        source = str(item.get("source") or "").strip()
        external_id = str(item.get("external_id") or "").strip()
        if source and external_id:
            # Last observation wins within the same batch. This is critical
            # because Supabase/Postgres rejects an upsert batch containing the
            # same unique key more than once.
            unique_items[(source, external_id)] = dict(item)
    normalized_items = list(unique_items.values())
    if not normalized_items:
        return []

    keys = [
        (str(item.get("source") or "").strip(), str(item.get("external_id") or "").strip())
        for item in normalized_items
    ]

    existing_by_key: dict[tuple[str, str], dict] = {}
    for source, external_id in keys:
        result = (
            client.table("news_announcements")
            .select(
                "source,external_id,event_time,actual,forecast,previous,event_status,"
                "calendar_data_status,actual_source,forecast_source,previous_source"
            )
            .eq("source", source)
            .eq("external_id", external_id)
            .limit(1)
            .execute()
        )
        if result.data:
            row = result.data[0]
            existing_by_key[(source, external_id)] = dict(row)

    persistable_keys = {
        "source",
        "external_id",
        "headline",
        "summary",
        "url",
        "published_at",
        "detected_at",
        "event_time",
        "actual",
        "forecast",
        "previous",
        "event_status",
        "calendar_data_status",
        "actual_source",
        "forecast_source",
        "previous_source",
        "calendar_retrieved_at",
        "category",
        "relevance",
        "rights_status",
    }

    # Build the payload after reading the existing row so a transient provider
    # failure can never erase a previously verified Actual/Forecast/Previous.
    # Calendar facts are monotonic from "unknown" to "known", except when the
    # source explicitly supplies a new non-empty value (e.g. a revision).
    payload: list[dict] = []
    for item in normalized_items:
        key = (
            str(item.get("source") or "").strip(),
            str(item.get("external_id") or "").strip(),
        )
        existing = existing_by_key.get(key) or {}
        merged = {field: item.get(field) for field in persistable_keys if field in item}

        for field in ("actual", "forecast", "previous"):
            incoming = item.get(field)
            previous_value = existing.get(field)
            if incoming in (None, "") and previous_value not in (None, ""):
                merged[field] = previous_value

        for field in ("actual_source", "forecast_source", "previous_source"):
            if not merged.get(field) and existing.get(field):
                merged[field] = existing.get(field)

        if merged.get("event_time") is None and existing.get("event_time") is not None:
            merged["event_time"] = existing.get("event_time")
        if not merged.get("calendar_retrieved_at") and existing.get("calendar_retrieved_at"):
            merged["calendar_retrieved_at"] = existing.get("calendar_retrieved_at")
        if merged.get("calendar_data_status") in (None, "", "UNKNOWN"):
            merged["calendar_data_status"] = (
                existing.get("calendar_data_status")
                or item.get("calendar_data_status")
                or "UNKNOWN"
            )
        # The column is NOT NULL. Keep an explicit value even when a provider
        # omitted calendar metadata for this observation.
        if merged.get("calendar_data_status") in (None, ""):
            merged["calendar_data_status"] = "UNKNOWN"

        # Once an event is released, a later feed outage must not downgrade it
        # back to UNKNOWN/UPCOMING.
        effective_actual = merged.get("actual")
        if effective_actual not in (None, ""):
            merged["event_status"] = "RELEASED"
        elif existing.get("event_status") == "RELEASED":
            merged["event_status"] = "RELEASED"
        elif not merged.get("event_status"):
            merged["event_status"] = existing.get("event_status") or "UNKNOWN"

        payload.append(merged)

    # One database write for the batch. The unique(source, external_id)
    # constraint makes this an idempotent event ledger.
    client.table("news_announcements").upsert(
        payload,
        on_conflict="source,external_id",
    ).execute()

    changed: list[dict] = []
    compare_fields = (
        "event_time",
        "actual",
        "forecast",
        "previous",
        "event_status",
        "calendar_data_status",
        "actual_source",
        "forecast_source",
        "previous_source",
    )

    seen_keys: set[tuple[str, str]] = set()
    for item in normalized_items:
        key = (
            str(item.get("source") or "").strip(),
            str(item.get("external_id") or "").strip(),
        )
        if key in seen_keys:
            continue
        seen_keys.add(key)
        previous = existing_by_key.get(key)
        if previous is None or any(
            previous.get(field) != item.get(field)
            for field in compare_fields
        ):
            changed.append(dict(item))

    return changed


def _delivery_state_key(channel: str, recipient_id: str | None = None) -> str:
    channel = str(channel or "").strip().lower()
    if not channel:
        raise ValueError("DELIVERY_CHANNEL_REQUIRED")
    recipient = str(recipient_id or "").strip()
    return f"{channel}:{recipient}" if recipient else channel


def can_notify(
    channel: str,
    cooldown_minutes: int = 30,
    recipient_id: str | None = None,
) -> tuple[bool, float | None]:
    """Return whether a channel/recipient is outside its notification cooldown."""
    state_key = _delivery_state_key(channel, recipient_id)
    client = get_client()
    result = (
        client.table("bot_delivery_state")
        .select("last_sent_at")
        .eq("channel", state_key)
        .limit(1)
        .execute()
    )
    rows = result.data or []
    if not rows or not rows[0].get("last_sent_at"):
        return True, None

    from datetime import datetime, timezone
    last = datetime.fromisoformat(
        str(rows[0]["last_sent_at"]).replace("Z", "+00:00")
    ).astimezone(timezone.utc)
    elapsed = (datetime.now(timezone.utc) - last).total_seconds()
    remaining = float(cooldown_minutes * 60) - elapsed
    return remaining <= 0, max(0.0, remaining)


def mark_notified(channel: str, recipient_id: str | None = None) -> None:
    """Record a successful channel/recipient delivery timestamp."""
    from datetime import datetime, timezone
    state_key = _delivery_state_key(channel, recipient_id)
    client = get_client()
    client.table("bot_delivery_state").upsert(
        {
            "channel": state_key,
            "last_sent_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        on_conflict="channel",
    ).execute()


def record_delivery_event(
    *,
    platform: str,
    recipient_id: str,
    ref_id: str,
    status: str,
    message_count: int = 0,
    error: str | None = None,
    source: str = "judgment",
) -> None:
    """Best-effort delivery telemetry; never fail the customer delivery path."""
    try:
        client = get_client()
        safe_error = str(error or "").strip()
        if len(safe_error) > 500:
            safe_error = safe_error[:500]
        client.table("delivery_events").insert(
            {
                "source": {
                    "analyst": "judgment",
                    "news": "news_digest",
                }.get(str(source or "judgment").strip(), str(source or "judgment").strip())[:80],
                "platform": str(platform or "unknown")[:32],
                "chat_id": str(recipient_id or "")[:128],
                "ref_id": str(ref_id or "")[:160],
                "status": str(status or "FAILED").upper()[:16],
                "message_count": max(0, int(message_count or 0)),
                "error": safe_error or None,
            }
        ).execute()
    except Exception as exc:
        print(f"⚠️ Delivery telemetry write skipped: {exc}", flush=True)


def get_active_chat_ids() -> list[str]:
    """Return Telegram recipients from Supabase plus explicit hardcoded exceptions."""
    from src.customer_access import resolve_telegram_access

    try:
        client = get_client()
        customers = (
            client.table("customers")
            .select("id,chat_id,name,active,want_telegram")
            .execute()
            .data
            or []
        )
        entitlement_rows = (
            client.table("user_entitlements")
            .select("customer_id,asset_code,feature,active")
            .execute()
            .data
            or []
        )
        audit = resolve_telegram_access(
            customers,
            entitlement_rows,
            include_hardcoded_recipients=True,
        )
        legacy = audit["legacy_fallback"]
        if legacy:
            print(
                "    ⚠️ Customer access: {} active user(s) have no explicit GOLD "
                "entitlement; preserving legacy active access: {}".format(
                    len(legacy),
                    ", ".join(str(item.get("customer_id")) for item in legacy),
                ),
                flush=True,
            )
        blocked = audit["blocked"]
        if blocked:
            print(
                "    🔒 Customer access blocked: {}".format(
                    ", ".join(
                        f'{item.get("customer_id")}:{item.get("reason")}'
                        for item in blocked
                    )
                ),
                flush=True,
            )
        hardcoded = audit.get("hardcoded_recipients") or {}
        if hardcoded:
            print(
                "    ➕ Hardcoded Telegram recipients enabled: {}".format(
                    ", ".join(f"{name} ({chat_id})" for chat_id, name in hardcoded.items())
                ),
                flush=True,
            )
        return audit["authorized_chat_ids"]
    except Exception as e:
        raise RuntimeError("CUSTOMER_REGISTRY_UNAVAILABLE") from e

def get_active_line_user_ids() -> list[str]:
    """Return authorized LINE user IDs after applying the same customer gate."""
    from src.customer_access import resolve_telegram_access

    try:
        client = get_client()
        customers = (
            client.table("customers")
            .select("id,line_user_id,name,active,want_line")
            .execute()
            .data
            or []
        )
        entitlement_rows = (
            client.table("user_entitlements")
            .select("customer_id,asset_code,feature,active")
            .execute()
            .data
            or []
        )
        # Reuse the same entitlement semantics, then map authorized customers
        # to non-empty LINE user IDs. A missing LINE identity is not an access
        # grant; it simply means that recipient has not linked LINE yet.
        authorized = resolve_telegram_access(
            [
                {
                    "id": row.get("id"),
                    "chat_id": row.get("line_user_id"),
                    "name": row.get("name"),
                    "active": row.get("active"),
                    "want_telegram": row.get("want_line", True),
                }
                for row in customers
            ],
            entitlement_rows,
        )
        return authorized["authorized_chat_ids"]
    except Exception as e:
        raise RuntimeError("CUSTOMER_REGISTRY_UNAVAILABLE") from e


_ALLOWED_OI_FLOW_EVENT_LABELS = {
    "NEW_LONG", "NEW_SHORT", "SHORT_COVER", "LONG_LIQUIDATION", "UNKNOWN",
}


def _oi_flow_event_row(event: dict, snapshot_id: int | None, contract: str | None) -> dict:
    """Fit the persisted label contract without inventing signed OI flow."""
    source_label = str(event.get("label") or "UNKNOWN").strip().upper()
    label = source_label if source_label in _ALLOWED_OI_FLOW_EVENT_LABELS else "UNKNOWN"
    evidence = list(event.get("evidence") or [])
    limitations = list(event.get("limitations") or [])
    if label != source_label:
        evidence.append({"source_classification": source_label})
        limitations.append(
            f"Non-directional OI classification preserved as UNKNOWN for storage: {source_label}"
        )
    return {
        "snapshot_id": snapshot_id,
        "contract": contract,
        "strike": event.get("strike"),
        "label": label,
        "confidence": event.get("confidence", 0),
        "delta_oi_call": event.get("delta_oi_call"),
        "delta_oi_put": event.get("delta_oi_put"),
        "evidence": evidence,
        "limitations": limitations,
    }


def insert_oi_intelligence(parsed: dict, snapshot_id: int | None = None) -> None:
    """Persist structured OI intelligence; service-role only."""
    raw = parsed.get("raw_series") or {}
    client = get_client()
    exposure = raw.get("delta_exposure") or {}
    gex = raw.get("gex") or {}
    base = {
        "snapshot_id": snapshot_id,
        "contract": parsed.get("contract"),
        "dte": parsed.get("dte"),
        "future_price": parsed.get("future_price"),
        "net_delta_exposure": exposure.get("net_delta_exposure"),
        "gross_delta_exposure": exposure.get("gross_delta_exposure"),
        "net_gex": gex.get("net_gex"),
        "call_gex_total": gex.get("call_gex_total"),
        "put_gex_total": gex.get("put_gex_total"),
        "gamma_flip": gex.get("gamma_flip"),
        "call_wall": gex.get("call_wall"),
        "put_wall": gex.get("put_wall"),
        "payload": {"version": raw.get("intelligence_version"), "gex": gex},
    }
    client.table("oi_exposure_snapshots").insert(base).execute()
    events = raw.get("flow_hypotheses", {}).get("events") or []
    if events:
        client.table("oi_flow_events").insert([
            _oi_flow_event_row(e, snapshot_id, parsed.get("contract"))
            for e in events if isinstance(e, dict)
        ]).execute()
    shifts = raw.get("oi_migration", {}).get("shifts") or []
    if shifts:
        client.table("oi_migration_events").insert([{
            "snapshot_id": snapshot_id, "contract": parsed.get("contract"), "side": e.get("side"),
            "from_strike": e.get("from_strike"), "to_strike": e.get("to_strike"),
            "estimated_oi": e.get("estimated_oi"), "confidence": "low",
        } for e in shifts]).execute()


def insert_multi_expiry_options(parsed: dict, snapshot_id: int | None = None) -> int:
    """Persist normalized multi-expiry observations; missing values remain NULL."""
    snapshots = parsed.get("expiration_snapshots") or []
    if not snapshots:
        return 0

    client = get_client()
    product = str(parsed.get("product_symbol") or "").upper().strip()
    if not product:
        raise RuntimeError("MULTI_EXPIRY_PRODUCT_IDENTITY_UNRESOLVED")
    observed_at = parsed.get("observed_at") or parsed.get("retrieved_at")
    if not observed_at:
        raise RuntimeError("MULTI_EXPIRY_OBSERVED_AT_REQUIRED")

    written = 0
    for item in snapshots:
        raw = item.get("raw_series") or {}
        selection = raw.get("expiration_selection") or {}
        code = item.get("expiration_code") or selection.get("selected")
        if not code:
            raise RuntimeError("MULTI_EXPIRY_EXPIRATION_CODE_REQUIRED")

        expiry_row = {
            "product_symbol": product,
            "expiry_code": str(code),
            "expiry_date": item.get("expiry_date"),
            "observed_at": observed_at,
            "dte": item.get("dte"),
            "source": "cme_quikstrike",
            "source_snapshot_id": snapshot_id,
        }
        expiry_result = (
            client.table("option_expirations")
            .upsert(
                expiry_row,
                on_conflict="product_symbol,expiry_code,observed_at",
            )
            .execute()
        )
        expiry_id = None
        if expiry_result.data:
            expiry_id = expiry_result.data[0].get("id")
        if expiry_id is None:
            lookup = (
                client.table("option_expirations")
                .select("id")
                .eq("product_symbol", product)
                .eq("expiry_code", str(code))
                .eq("observed_at", observed_at)
                .single()
                .execute()
            )
            expiry_id = (lookup.data or {}).get("id")
        if expiry_id is None:
            raise RuntimeError(f"MULTI_EXPIRY_ID_LOOKUP_FAILED:{code}")

        rows = []
        for row in raw.get("strike_rows") or []:
            strike = row.get("strike")
            if not isinstance(strike, (int, float)):
                continue
            rows.append({
                "expiration_id": expiry_id,
                "strike": strike,
                "call_oi": row.get("oiCall"),
                "put_oi": row.get("oiPut"),
                "call_iv": row.get("callIV") if row.get("callIV") is not None else row.get("callImpliedVol"),
                "put_iv": row.get("putIV") if row.get("putIV") is not None else row.get("putImpliedVol"),
                "call_delta": row.get("callDelta"),
                "put_delta": row.get("putDelta"),
                "gamma": row.get("gamma"),
                "call_gex": row.get("call_gex"),
                "put_gex": row.get("put_gex"),
                "net_gex": row.get("net_gex"),
                "observed_at": observed_at,
            })
        if rows:
            client.table("option_strike_observations").upsert(
                rows,
                on_conflict="expiration_id,strike",
            ).execute()
            written += len(rows)

    return written


def upsert_wgc_gold_economics(observations: list[dict], client=None, batch_size: int = 100) -> int:
    """Persist validated WGC quarterly observations using service-role access only."""
    if not isinstance(observations, list) or not observations:
        return 0
    if not 1 <= int(batch_size) <= 500:
        raise ValueError("batch_size must be between 1 and 500")

    required = {
        "snapshot_id", "snapshot_observation_count", "source", "dataset", "metric", "period", "as_of", "value",
        "unit", "source_url", "retrieved_at", "methodology_version",
    }
    rows = []
    for observation in observations:
        if not isinstance(observation, dict) or not required.issubset(observation):
            raise ValueError("WGC observation is missing required fields")
        try:
            uuid.UUID(str(observation["snapshot_id"]))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("invalid WGC snapshot id") from exc
        try:
            expected_count = int(observation["snapshot_observation_count"])
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid WGC snapshot observation count") from exc
        if expected_count <= 0:
            raise ValueError("invalid WGC snapshot observation count")
        if observation["source"] != "World Gold Council":
            raise ValueError("unexpected source for WGC observation")
        if observation["dataset"] != "wgc_gold_supply_demand_quarterly":
            raise ValueError("unexpected WGC dataset")
        if observation["unit"] != "tonnes":
            raise ValueError("WGC quarterly physical metrics must use tonnes")
        if not re.fullmatch(r"\d{4}-Q[1-4]", str(observation["period"])):
            raise ValueError("invalid WGC reporting period")
        value = _num(observation["value"])
        if value is None or not math.isfinite(value):
            raise ValueError("WGC observation value must be finite numeric")
        if not re.fullmatch(r"(central_bank_net_purchases|gold_etf_demand|jewellery_demand|jewellery_consumption|bar_coin_demand|technology_demand|mine_production|producer_hedging|recycling)_tonnes", str(observation["metric"])):
            raise ValueError("unrecognized WGC metric")
        try:
            datetime.fromisoformat(str(observation["as_of"]))
            datetime.fromisoformat(str(observation["retrieved_at"]).replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("invalid WGC observation timestamp/date") from exc
        if not str(observation["source_url"]).startswith("https://www.gold.org/"):
            raise ValueError("WGC source URL rejected")
        if observation.get("source_api_url") and not str(observation["source_api_url"]).startswith("https://fsapi.gold.org/api/"):
            raise ValueError("WGC API URL rejected")
        row = {key: observation.get(key) for key in (
            "snapshot_id", "snapshot_observation_count", "source", "dataset", "metric", "period", "as_of", "unit",
            "definition", "historical_methodology", "data_coverage", "revision_policy",
            "source_url", "source_api_url", "published_at", "page_modified_at",
            "page_data_as_of", "source_api_response_time", "retrieved_at", "source_series",
            "source_section", "methodology_version",
        )}
        row["snapshot_observation_count"] = expected_count
        row["snapshot_complete"] = False
        row["value"] = value
        rows.append(row)

    snapshot_ids = {row["snapshot_id"] for row in rows}
    expected_counts = {row["snapshot_observation_count"] for row in rows}
    if len(snapshot_ids) != 1 or expected_counts != {len(rows)}:
        raise ValueError("WGC observations must form one complete, internally consistent snapshot")

    db = client or get_client()
    written = 0
    for offset in range(0, len(rows), batch_size):
        batch = rows[offset:offset + batch_size]
        db.table("gold_market_economics_observations").upsert(
            batch,
            on_conflict="source,dataset,metric,period,snapshot_id",
        ).execute()
        written += len(batch)
    return written


def verify_wgc_snapshot(snapshot_id: str, expected_count: int, client=None) -> bool:
    """Verify that every observation in one immutable WGC snapshot was persisted."""
    try:
        uuid.UUID(str(snapshot_id))
        expected = int(expected_count)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("invalid WGC snapshot verification arguments") from exc
    if expected <= 0:
        raise ValueError("expected_count must be positive")
    db = client or get_client()
    response = (
        db.table("gold_market_economics_observations")
        .select("id", count="exact", head=True)
        .eq("snapshot_id", str(snapshot_id))
        .execute()
    )
    actual = getattr(response, "count", None)
    return actual is not None and int(actual) == expected


def complete_wgc_snapshot(snapshot_id: str, expected_count: int, client=None) -> bool:
    """Mark a WGC snapshot visible only after its complete row count is verified."""
    db = client or get_client()
    if not verify_wgc_snapshot(snapshot_id, expected_count, client=db):
        return False
    db.table("gold_market_economics_observations").update(
        {"snapshot_complete": True}
    ).eq("snapshot_id", str(snapshot_id)).execute()
    finalized = (
        db.table("gold_market_economics_observations")
        .select("id", count="exact", head=True)
        .eq("snapshot_id", str(snapshot_id))
        .eq("snapshot_complete", True)
        .execute()
    )
    return getattr(finalized, "count", None) is not None and int(finalized.count) == int(expected_count)


def load_latest_gold_economics(client=None) -> dict | None:
    """Load only the latest quarter's metrics; avoid scanning historical snapshots per bot run."""
    db = client or get_client()
    pointer_response = (
        db.table("gold_market_economics_observations")
        .select("snapshot_id,snapshot_observation_count,snapshot_complete,as_of,period,retrieved_at")
        .eq("dataset", "wgc_gold_supply_demand_quarterly")
        .eq("snapshot_complete", True)
        .order("retrieved_at", desc=True)
        .order("as_of", desc=True)
        .limit(1)
        .execute()
    )
    pointers = pointer_response.data or []
    if not pointers:
        return None
    pointer = pointers[0]
    snapshot_id = str(pointer.get("snapshot_id") or "")
    latest_as_of = str(pointer.get("as_of") or "")
    latest_period = str(pointer.get("period") or "")
    if not snapshot_id or not latest_as_of or not latest_period:
        raise ValueError("WGC latest snapshot pointer is incomplete")

    response = (
        db.table("gold_market_economics_observations")
        .select(
            "snapshot_id,snapshot_observation_count,source,dataset,metric,period,as_of,value,unit,definition,"
            "historical_methodology,data_coverage,revision_policy,source_url,source_api_url,published_at,page_modified_at,page_data_as_of,source_api_response_time,retrieved_at"
        )
        .eq("dataset", "wgc_gold_supply_demand_quarterly")
        .eq("snapshot_id", snapshot_id)
        .eq("snapshot_complete", True)
        .eq("as_of", latest_as_of)
        .limit(20)
        .execute()
    )
    latest_rows = response.data or []
    if not latest_rows:
        raise ValueError("WGC latest snapshot has no observations for its latest quarter")
    if any(str(row.get("period") or "") != latest_period for row in latest_rows):
        raise ValueError("WGC latest quarter contains mixed reporting periods")

    metrics = {}
    for row in latest_rows:
        metric = str(row.get("metric") or "")
        if not metric or metric in metrics:
            raise ValueError("WGC latest observation set has duplicate or empty metrics")
        metrics[metric] = {
            "value": row.get("value"),
            "unit": row.get("unit"),
            "as_of": row.get("as_of"),
            "period": row.get("period"),
            "source": row.get("source"),
            "source_url": row.get("source_url"),
            "source_api_url": row.get("source_api_url"),
            "published_at": row.get("published_at"),
            "page_modified_at": row.get("page_modified_at"),
            "source_api_response_time": row.get("source_api_response_time"),
            "retrieved_at": row.get("retrieved_at"),
            "definition": row.get("definition"),
            "historical_methodology": row.get("historical_methodology"),
            "data_coverage": row.get("data_coverage"),
            "revision_policy": row.get("revision_policy"),
        }

    expected_metrics = {
        "central_bank_net_purchases_tonnes", "gold_etf_demand_tonnes",
        "jewellery_demand_tonnes", "jewellery_consumption_tonnes", "bar_coin_demand_tonnes",
        "technology_demand_tonnes", "mine_production_tonnes",
        "producer_hedging_tonnes", "recycling_tonnes",
    }
    missing_metrics = sorted(expected_metrics - set(metrics))
    first = latest_rows[0]
    latest_period_complete = not missing_metrics
    return {
        "status": "AVAILABLE" if latest_period_complete else "PARTIAL",
        "snapshot_complete": True,
        "latest_period_complete": latest_period_complete,
        "snapshot_observation_count": pointer.get("snapshot_observation_count"),
        "missing_metrics": missing_metrics,
        "source": first.get("source"),
        "dataset": first.get("dataset"),
        "period": latest_period,
        "snapshot_id": snapshot_id,
        "published_at": first.get("published_at"),
        "page_modified_at": first.get("page_modified_at"),
        "page_data_as_of": first.get("page_data_as_of"),
        "source_api_response_time": first.get("source_api_response_time"),
        "retrieved_at": first.get("retrieved_at"),
        "metrics": metrics,
        "limitations": [
            "WGC quarterly values are structural context, not intraday order flow.",
            "ETF demand tonnes is a change in physical holdings, not USD fund flows.",
            "OTC investment demand and separately reported ETF holdings are not ingested by this dataset.",
            "The live loader reads only the latest quarter; full-snapshot completeness is verified by the ingestion job.",
        ],
    }
