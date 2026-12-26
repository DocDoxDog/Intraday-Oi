"""
main.py
=======
Orchestrate: scrape -> parse -> analyze -> insert
รันตัวนี้ตัวเดียวพอ (local หรือ GitHub Actions)
"""

import sys
import hashlib
import json
import os
import time
import traceback
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv

load_dotenv()

# Always import Intraday-Oi as a package so the same code path works in
# GitHub Actions (python -m src.main) and direct local execution (python src/main.py).
if __package__ in {None, ""}:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.scraper import scrape, scrape_multi_expiration, ScrapeError
from src.parser import parse, ParseError
from src.analyze import analyze
from src.twelve_data import fetch_spot, enrich_with_canonical_price, TwelveDataError
from src.basis_memory import load_basis_memory, append_basis_observation
from src.recipient_memory import clean_chat_ids, load_cached_chat_ids, save_authorized_chat_ids
from src.technical_analysis import build_context
from src.decision_object import build_decision_object
from src.supabase_client import (
    insert_snapshot,
    insert_oi_intelligence,
    insert_multi_expiry_options,
    upload_screenshot,
    get_active_chat_ids,
    get_active_line_user_ids,
    insert_news_announcements,
    can_notify,
    mark_notified,
    upsert_market_bars,
    persist_flow_intelligence,
    get_client,
    record_delivery_event,
    load_latest_gold_economics,
)
from src.url_manager import UrlManager, UrlManagerError
from src import history, telegram, line, discord
from src.multi_expiry import build_gamma_matrix, summarize_gamma_zones, merge_expected_expirations, build_gold_weekly_series_window
from src.gamma_chart import render_gamma_table, render_gamma_table_full
from src.news_announcement import collect_news_with_health, format_news_announcement
from src.market_state import enrich_market_state, normalize_analyst_output
from src.macro_state import build_macro_state
from src.cftc_cot import build_cot_state
from src.quant_metrics import enrich_quant_metrics
from src.market_flow_engine import build_flow_context
from src.multi_domain_engine import build_multi_domain_context
from src.trade_plan_engine import build_trade_execution_plan, apply_active_trade_state
from src.historical_memory import load_multi_timeframe_memory
from src.trade_plan_journal import build_signal_plan_ledger_rows, append_signal_plan_ledger, persist_trade_plan_journal, sync_active_trade_plan
from src.thesis_memory import persist_thesis_memory
from src.data_hygiene import inspect_ohlcv
from src.edge_shadow import build_shadow_context, red_team
from src.direction_gate import enforce_red_team
from src.market_calendar import is_market_open, market_status, is_bar_open
from src.continuous_improvement import tuning_advice
from src.quality_tracking import (
    calibration_report, record_forecasts, record_news_reactions, record_news_revisions,
)
from src.plan_lifecycle_delivery import render_telegram_lifecycle_update, build_discord_lifecycle_payload
from src.expiry_intelligence import build_expiry_intelligence
from src.plan_outcome_engine import evaluate_open_trade_plans
from intelligence.news.free_feed import collect_free_news_with_health
from intelligence.news.health import combine_news_source_health, mark_news_pipeline_failure
from intelligence.news.ranking import build_news_intelligence, rank_news, build_news_state
from intelligence.news.event_clock import select_event_actions, build_event_state, select_customer_news_card_actions
from src.news_event import format_news_event_alert
from src.news_event_memory import filter_unsent_actions, load_sent_event_keys, remember_sent_event, save_sent_event_keys
from src.run_policy import load_run_policy
from src.runtime_guard import audit_runtime_payload
from src.agentic_research import build_agentic_research
from src.time_series_engine import build_time_series_context
from src.macro_causality import build_macro_event_causality
from src.market_psychology import build_market_psychology
from src.volatility_profile_chart import render_volatility_profile
from src.tv_chart import render_tv_chart
from src.smc_chart import render_smc_chart
from src.squeeze_engine import build_squeeze_playbook
from src.oi_sd_memory import build_oi_sd_lock
from src.utility_layer import build_utility_layer
from src.daily_intelligence import build_daily_market_plan, format_daily_market_plan
from src.cme_market import enrich_parsed_with_cme
from src.json_safety import to_json_safe
from src.analysis_audit import audit_analysis, downgrade_execution_on_audit_failure
from src.cme_volume_oi import enrich_parsed_with_cme_volume_oi
from src.news_daily_brief import maybe_daily_board, mark_sent
from intelligence.quant_fe import build_fe_metrics, build_conviction_score
from src.github_trade_ledger import sync_trade_ledger
from src.github_quant_archive import (
    archive_trade_plan, archive_news_rows, archive_analysis_snapshot,
)
from src.live_price_refresh import refresh_delivery_price
from intelligence.news.ff_breaking import collect_new_ff_breaking
from intelligence.news.reconcile import reconcile_news_evidence
from intelligence.news.news_store import (
    build_market_news_row,
    upsert_market_news,
    backfill_market_news_m15_ranges,
    load_market_news_stages,
    filter_market_news_actions,
    mark_market_news_stage,
)


def _render_market_story_with_fallback(
    parsed: dict,
    timeframe: str,
    ai_result: dict | None = None,
) -> tuple[bytes | None, str | None]:
    """Render the standalone TV-style chart from the canonical execution plan.

    M15/H1 are isolated: one renderer failure never suppresses the other.
    The fallback is presentation-only and never recalculates trade logic.
    """
    tf = str(timeframe or "m15").lower()
    try:
        return render_tv_chart(parsed, tf, ai_result=ai_result), "tv_chart"
    except Exception as primary_error:
        print(
            f"⚠️ {tf.upper()} TV chart failed: "
            f"{type(primary_error).__name__}: {primary_error}; trying fallback",
            file=sys.stderr,
        )
        try:
            return (
                render_volatility_profile(parsed, timeframe=tf),
                "volatility_profile_fallback",
            )
        except Exception as fallback_error:
            print(
                f"⚠️ {tf.upper()} chart fallback failed: "
                f"{type(fallback_error).__name__}: {fallback_error}",
                file=sys.stderr,
            )
            return None, None



def _make_delivery_audit(
    ref_id: str,
    source: str,
    *,
    sink: list[dict] | None = None,
):
    def audit(status: str, recipient_id: str, message_count: int, error: str | None) -> None:
        event = {
            "platform": source,
            "recipient_id": recipient_id,
            "ref_id": ref_id,
            "status": status,
            "message_count": message_count,
            "error": error,
            "source": "news_digest" if "_news" in source else "judgment",
        }
        if sink is not None:
            sink.append(event)
            return
        # Backward-compatible direct persistence for external callers.
        record_delivery_event(**event)
    return audit

def _claim_delivery_targets(
    *,
    channel: str,
    recipient_ids: list[str],
    event_id: str,
    phase: str,
    payload: dict,
) -> tuple[dict[str, object], dict[str, str]]:
    """Claim an event separately for every authorized channel recipient.

    Failure to consult the durable outbox is fail-closed for lifecycle news
    notifications; it does not affect the independent analyst heartbeat.
    """
    from src.delivery_outbox import claim_delivery_outbox

    claims: dict[str, object] = {}
    skipped: dict[str, str] = {}
    for raw_id in recipient_ids:
        recipient_id = str(raw_id or "").strip()
        if not recipient_id:
            continue
        try:
            claim = claim_delivery_outbox(
                channel=channel,
                recipient_id=recipient_id,
                event_id=event_id,
                phase=phase,
                payload=payload,
            )
        except Exception as exc:
            skipped[recipient_id] = "OUTBOX_UNAVAILABLE"
            print(
                f"🟠 {channel} event delivery held for {recipient_id}: "
                f"{type(exc).__name__}",
                file=sys.stderr,
            )
            continue
        if claim.claimed:
            claims[recipient_id] = claim
        else:
            skipped[recipient_id] = claim.status
    return claims, skipped


def _make_outbox_delivery_audit(
    *,
    channel: str,
    event_id: str,
    phase: str,
    claims: dict[str, object],
    source: str,
    sink: list[dict] | None,
):
    """Finalize one recipient claim when its provider callback reports a result."""
    from src.delivery_outbox import complete_delivery_outbox, fail_delivery_outbox

    base_audit = _make_delivery_audit(
        f"{event_id}:{phase}",
        source,
        sink=sink,
    )
    finalized: set[str] = set()
    sent: set[str] = set()

    def audit(
        status: str,
        recipient_id: str,
        message_count: int,
        error: str | None,
    ) -> None:
        cid = str(recipient_id or "").strip()
        base_audit(status, cid, message_count, error)
        claim = claims.get(cid)
        if claim is None or cid in finalized:
            return
        normalized = str(status or "").upper()
        try:
            if normalized == "SENT":
                completed = complete_delivery_outbox(
                    claim,
                    channel=channel,
                    recipient_id=cid,
                    event_id=event_id,
                    phase=phase,
                    message_count=message_count,
                )
                if completed:
                    sent.add(cid)
                else:
                    print(
                        f"🟠 {channel} outbox lease lost after delivery for {cid}",
                        file=sys.stderr,
                    )
            else:
                fail_delivery_outbox(
                    claim,
                    channel=channel,
                    recipient_id=cid,
                    event_id=event_id,
                    phase=phase,
                    message_count=message_count,
                    error=error or normalized,
                )
        except Exception as exc:
            print(
                f"🟠 {channel} outbox finalize failed for {cid}: {type(exc).__name__}",
                file=sys.stderr,
            )
        finalized.add(cid)

    audit.sent_recipients = sent
    audit.finalized_recipients = finalized
    return audit


def _release_unfinalized_delivery_claims(
    *,
    channel: str,
    event_id: str,
    phase: str,
    claims: dict[str, object],
    finalized: set[str],
    error: str,
) -> None:
    from src.delivery_outbox import fail_delivery_outbox

    for cid, claim in claims.items():
        if cid in finalized:
            continue
        try:
            fail_delivery_outbox(
                claim,
                channel=channel,
                recipient_id=cid,
                event_id=event_id,
                phase=phase,
                message_count=0,
                error=error,
            )
        except Exception as exc:
            print(
                f"🟠 {channel} outbox claim release failed for {cid}: {type(exc).__name__}",
                file=sys.stderr,
            )


def _send_telegram_event_with_outbox(
    message: str,
    *,
    chat_ids: list[str],
    event_id: str,
    phase: str,
    source: str,
    audit_sink: list[dict],
) -> set[str]:
    claims, _skipped = _claim_delivery_targets(
        channel="telegram",
        recipient_ids=chat_ids,
        event_id=event_id,
        phase=phase,
        payload={"message": message},
    )
    if not claims:
        return set()
    audit = _make_outbox_delivery_audit(
        channel="telegram",
        event_id=event_id,
        phase=phase,
        claims=claims,
        source=source,
        sink=audit_sink,
    )
    try:
        telegram.send_news(
            message,
            chat_ids=list(claims),
            audit_callback=audit,
        )
    except Exception as exc:
        _release_unfinalized_delivery_claims(
            channel="telegram",
            event_id=event_id,
            phase=phase,
            claims=claims,
            finalized=audit.finalized_recipients,
            error=type(exc).__name__,
        )
        print(
            f"⚠️  Telegram {phase} event delivery failed: {type(exc).__name__}",
            file=sys.stderr,
        )
    return set(audit.sent_recipients)


def _send_line_event_with_outbox(
    message: str,
    *,
    recipient_ids: list[str],
    event_id: str,
    phase: str,
    source: str,
    audit_sink: list[dict],
) -> set[str]:
    claims, _skipped = _claim_delivery_targets(
        channel="line",
        recipient_ids=recipient_ids,
        event_id=event_id,
        phase=phase,
        payload={"message": message},
    )
    if not claims:
        return set()
    audit = _make_outbox_delivery_audit(
        channel="line",
        event_id=event_id,
        phase=phase,
        claims=claims,
        source=source,
        sink=audit_sink,
    )
    try:
        line.send_news(
            message,
            recipient_ids=list(claims),
            audit_callback=audit,
        )
    except Exception as exc:
        _release_unfinalized_delivery_claims(
            channel="line",
            event_id=event_id,
            phase=phase,
            claims=claims,
            finalized=audit.finalized_recipients,
            error=type(exc).__name__,
        )
        print(
            f"⚠️  LINE {phase} event delivery failed: {type(exc).__name__}",
            file=sys.stderr,
        )
    return set(audit.sent_recipients)


def _send_line_plan_lifecycle_with_outbox(
    active_trade_state: dict,
    *,
    recipient_ids: list[str],
    audit_sink: list[dict],
) -> set[str]:
    """Deliver one active-plan lifecycle transition to authorized LINE recipients."""
    lifecycle_event = (active_trade_state or {}).get("lifecycle_event") or {}
    event_key = str(lifecycle_event.get("event_key") or "").strip()
    if not event_key or not recipient_ids:
        return set()
    plan_id = str(
        (active_trade_state or {}).get("plan_id")
        or lifecycle_event.get("plan_id")
        or "unknown"
    )
    event_id = f"plan-lifecycle:{plan_id}:{event_key}"
    message = render_telegram_lifecycle_update(active_trade_state or {})
    if not str(message or "").strip():
        return set()
    return _send_line_event_with_outbox(
        message,
        recipient_ids=recipient_ids,
        event_id=event_id,
        phase="PLAN_LIFECYCLE",
        source="line_plan_lifecycle",
        audit_sink=audit_sink,
    )


def _filter_telegram_recipients(
    chat_ids: list[str],
    cooldown_minutes: int,
    *,
    force_notify: bool,
    can_notify_fn=can_notify,
) -> tuple[list[str], list[tuple[str, float | None]]]:
    """Apply analyst cooldown per recipient, not once for the whole Telegram channel."""
    eligible: list[str] = []
    skipped: list[tuple[str, float | None]] = []
    for raw in chat_ids:
        cid = str(raw or "").strip()
        if not cid:
            continue
        if force_notify:
            eligible.append(cid)
            continue
        try:
            allowed, remaining = can_notify_fn("telegram", cooldown_minutes, recipient_id=cid)
        except Exception as exc:
            # Supabase cooldown state is advisory, never a live-delivery gate.
            # If the state read fails, send to the already-resolved recipient;
            # a database outage must not become a Telegram outage.
            eligible.append(cid)
            print(
                f"    🟠 Telegram cooldown unavailable for {cid}; sending: {type(exc).__name__}",
                flush=True,
            )
            continue
        if allowed:
            eligible.append(cid)
        else:
            skipped.append((cid, remaining))
    return eligible, skipped


def _sync_live_candles(parsed: dict) -> None:
    """Overlay only a fresh timestamp-aligned quote on its currently open bar."""
    from datetime import timedelta
    from src.market_calendar import BAR_MINUTES, is_bar_open, is_market_open, parse_market_timestamp

    snapshot = parsed.get("delivery_price_snapshot") or {}
    if not isinstance(snapshot, dict) or str(snapshot.get("quality_status") or "").upper() != "FRESH":
        return
    try:
        live = float(snapshot.get("price"))
    except (TypeError, ValueError):
        return
    quote_time = parse_market_timestamp(snapshot.get("market_timestamp") or snapshot.get("received_at"))
    observed_time = parse_market_timestamp(parsed.get("observed_at") or parsed.get("retrieved_at"))
    if quote_time is None or observed_time is None:
        return
    age = (observed_time - quote_time).total_seconds()
    if age < -30 or age > 120 or not is_market_open(quote_time, "GOLD_COMPOSITE"):
        return

    technical = parsed.get("technical_context") or {}
    raw = parsed.setdefault("raw_series", {})
    ohlcv = technical.get("ohlcv") or raw.get("ohlcv") or {}
    if not isinstance(ohlcv, dict):
        return

    changed = False
    for timeframe in ("m15", "h1", "h4"):
        rows = ohlcv.get(timeframe) or ohlcv.get(timeframe.upper()) or []
        if not rows or not isinstance(rows[-1], dict):
            continue
        last = rows[-1]
        bar_time = parse_market_timestamp(last.get("datetime") or last.get("time"))
        duration = BAR_MINUTES.get(timeframe)
        if bar_time is None or duration is None:
            continue
        if not (bar_time <= quote_time < bar_time + timedelta(minutes=duration)):
            continue
        if not is_bar_open(bar_time, timeframe, "GOLD_COMPOSITE"):
            continue
        try:
            last["close"] = live
            last["high"] = max(float(last["high"]), live)
            last["low"] = min(float(last["low"]), live)
            changed = True
        except (KeyError, TypeError, ValueError):
            continue

    if changed:
        technical["ohlcv"] = ohlcv
        parsed["technical_context"] = technical
        raw["ohlcv"] = ohlcv



def _emergency_delivery_enabled() -> bool:
    return os.environ.get("OI_EMERGENCY_DELIVERY", "").strip().lower() in {
        "1", "true", "yes", "on"
    }


def _emergency_admin_chat_ids() -> list[str]:
    """Resolve only owner/admin recipients for runtime-degraded diagnostics.

    Emergency diagnostics must never reuse the customer registry. A blocked
    customer-data run may disclose internal failure details, so the transport
    path is deliberately bounded to explicit admin destinations.
    """
    configured = clean_chat_ids(
        str(os.environ.get("OI_EMERGENCY_ADMIN_CHAT_IDS") or "").split(",")
    )
    if configured:
        return configured
    fallback = clean_chat_ids(
        [str(os.environ.get("OI_EMERGENCY_FALLBACK_CHAT_ID") or "").strip()]
    )
    return fallback


def _runtime_degraded_alert(parsed: dict, runtime_quality: dict) -> str:
    """Build a deterministic owner/admin diagnostic with no trading instruction."""
    issues = [str(item) for item in (runtime_quality.get("issues") or []) if str(item).strip()]
    warnings = [str(item) for item in (runtime_quality.get("warnings") or []) if str(item).strip()]
    observed = parsed.get("observed_at") or parsed.get("retrieved_at") or "UNKNOWN"
    canonical_price = parsed.get("market_price")
    price_text = "UNKNOWN"
    try:
        price_text = f"{float(canonical_price):,.2f}"
    except (TypeError, ValueError):
        pass
    issue_text = ", ".join(issues) or "RUNTIME_QUALITY_BLOCKED"
    warning_text = ", ".join(warnings) or "ไม่มี"
    return (
        "🚨 GOLD BOT — DATA DEGRADED\n"
        f"เวลา: {observed}\n"
        "สถานะ: หยุดส่ง Customer Analysis / Trade Plan ชั่วคราว\n"
        f"XAU/USD (Twelve Data): {price_text}\n"
        f"สาเหตุหลัก: {issue_text}\n"
        f"คำเตือน: {warning_text}\n"
        "การป้องกัน: ระบบไม่สร้างหรือใช้ราคาแทนจาก provider อื่น\n"
        "เส้นทางฉุกเฉิน: แจ้งเฉพาะ owner/admin เพื่อให้ตรวจ data provider และ heartbeat"
    )


def _send_runtime_degraded_alert(
    parsed: dict,
    runtime_quality: dict,
    *,
    audit_sink: list[dict] | None = None,
) -> bool:
    recipients = _emergency_admin_chat_ids()
    if not recipients:
        print(
            "🟠 Runtime degraded alert enabled but no explicit admin recipient is configured",
            file=sys.stderr,
        )
        return False
    try:
        telegram.send_news(
            _runtime_degraded_alert(parsed, runtime_quality),
            chat_ids=recipients,
            audit_callback=_make_delivery_audit(
                f"{parsed.get('observed_at') or parsed.get('retrieved_at') or 'unknown'}:runtime-degraded",
                "telegram_runtime_degraded",
                sink=audit_sink,
            ),
        )
        print(
            f"✅ Runtime degraded diagnostic sent to {len(recipients)} owner/admin recipient(s)",
            flush=True,
        )
        return True
    except Exception as exc:
        print(
            f"⚠️ Runtime degraded diagnostic delivery failed: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return False


def _skip_closed_market(now: datetime) -> bool:
    if os.environ.get("OI_SEND_WHEN_CLOSED", "").strip() == "1":
        return False
    from src.market_calendar import market_status
    return market_status(now) == "CLOSED"




def _attach_last_known_twelve_data_ohlc(
    parsed: dict,
    *,
    market_state: str,
    now: datetime | None = None,
) -> bool:
    """Attach a completed Twelve Data bar close for reporting only.

    This is not a live quote. The runtime gate marks it stale or closed-last-known,
    so it cannot authorize a new entry.
    """
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)
    technical = parsed.get("technical_context") or {}
    ohlcv = technical.get("ohlcv") or {}
    durations = {"m5": 5, "m15": 15, "h1": 60, "h4": 240}
    candidates: list[tuple[datetime, str, float]] = []

    for timeframe, duration in durations.items():
        rows = ohlcv.get(timeframe) or ohlcv.get(timeframe.upper()) or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw_stamp = row.get("datetime") or row.get("bar_time") or row.get("ts_utc")
            try:
                stamp = datetime.fromisoformat(str(raw_stamp).replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                stamp = stamp.astimezone(timezone.utc)
                close = float(row.get("close"))
            except (TypeError, ValueError, OverflowError):
                continue
            if close <= 0 or close == float("inf") or close != close:
                continue
            if stamp + timedelta(minutes=duration) > current:
                continue
            if not is_bar_open(stamp, timeframe, "EXNESS_XAUUSD"):
                continue
            candidates.append((stamp, timeframe, close))

    if not candidates:
        return False

    stamp, timeframe, close = max(candidates, key=lambda item: item[0])
    timestamp = stamp.isoformat()
    age = max(0.0, (current - stamp).total_seconds())
    quality = "CLOSED_LAST_KNOWN" if market_state == "CLOSED" else "STALE"
    snapshot = {
        "snapshot_id": f"twelve-data-ohlc:{timeframe}:{timestamp}",
        "symbol": "XAU/USD",
        "source": "twelve_data",
        "price": close,
        "market_timestamp": timestamp,
        "timestamp": timestamp,
        "quality_status": quality,
        "price_role": "LAST_KNOWN_OHLC_CLOSE_NOT_LIVE_EXECUTION_PRICE",
        "source_timeframe": timeframe,
        "age_seconds": age,
    }
    parsed["market_price"] = close
    parsed["spot_price"] = close
    parsed["cfd_price"] = close
    parsed["price_source"] = "twelve_data"
    parsed["price_symbol"] = "XAU/USD"
    parsed["price_timestamp"] = timestamp
    parsed["price_age_seconds"] = age
    parsed["price_source_status"] = {
        "status": quality,
        "source": "twelve_data",
        "symbol": "XAU/USD",
        "price": close,
        "timestamp": timestamp,
        "age_seconds": age,
        "last_known_only": True,
        "source_timeframe": timeframe,
    }
    parsed["delivery_price_snapshot"] = snapshot
    parsed.setdefault("raw_series", {})["market_price_snapshot"] = dict(snapshot)
    parsed["raw_series"]["delivery_price_snapshot"] = dict(snapshot)
    parsed.setdefault("price_conversion", {}).update({
        "status": "LAST_KNOWN_ONLY",
        "basis_diff": None,
        "basis_aligned": False,
        "reason": "Completed Twelve Data OHLC close is for reporting only; not a live execution quote.",
    })
    return True


def run():
    # Snapshot, market and outcome persistence remains best-effort. Duplicate-
    # sensitive lifecycle news is the exception: it must claim a durable
    # channel/recipient/event/phase outbox lease before contacting a customer.
    pending_delivery_events: list[dict] = []
    pending_notified: dict[str, set[str]] = {"telegram": set(), "line": set()}
    sent_news_event_keys = load_sent_event_keys()

    # External scheduling is intentionally kept outside the engine. cronjob.org
    # sends a repository_dispatch payload; the runtime policy decides what this
    # invocation may persist and whether it may deliver customer messages.
    policy = load_run_policy()
    print(
        "[policy] mode={} slot={} notify={} persist_chain={} archive_images={}".format(
            policy.mode, policy.slot, policy.notify, policy.persist_chain, policy.archive_images
        ),
        flush=True,
    )

    # Weekend reports are historical intelligence jobs. They do not scrape
    # QuikStrike while the market is closed; they read persisted price/OI/news
    # evidence and deliver a dedicated recap/plan.
    if policy.mode in {"weekly_recap", "weekly_plan"}:
        from src.weekly_intelligence import send_weekly_report
        print(f"[weekly] building {policy.mode} ...", flush=True)
        if policy.notify:
            send_weekly_report(policy.mode)
        else:
            print("[weekly] notification disabled; report was not delivered", flush=True)
        return

    print("[1/9] Resolving QuikStrike URL (self-healing)...")
    url_started = time.monotonic()
    try:
        env_url = os.environ.get("QUIKSTRIKE_URL", "").strip()
        url_manager = UrlManager()
        # Always let UrlManager probe the explicit Secret URL. QuikStrike can
        # invalidate an ObjectStore/instance while the Secret string remains
        # unchanged, so bypassing this check prevents self-healing.
        quikstrike_url = url_manager.get_url()
        if env_url and quikstrike_url != env_url:
            print("    [url] self-healed QuikStrike URL; using refreshed session", flush=True)
        elif env_url:
            print("    [url] explicit QUIKSTRIKE_URL passed live probe", flush=True)
        print(f"    [url] resolution elapsed={time.monotonic() - url_started:.1f}s", flush=True)
    except UrlManagerError as e:
        print(f"❌ URL resolution failed completely: {e}", file=sys.stderr)
        sys.exit(1)

    print("[2/9] Scraping QuikStrike...")
    try:
        configured_expirations = os.environ.get("QUIKSTRIKE_MAX_EXPIRATIONS", "").strip()
        try:
            default_expirations = (
                12 if policy.persist_chain
                else max(1, int(os.environ.get("QUIKSTRIKE_INTRADAY_MAX_EXPIRATIONS", "2")))
            )
        except (TypeError, ValueError):
            default_expirations = 2
        try:
            max_expirations = max(
                1, int(configured_expirations or default_expirations)
            )
        except (TypeError, ValueError):
            max_expirations = default_expirations
            print(
                f"🟠 Invalid QUIKSTRIKE_MAX_EXPIRATIONS; using {default_expirations}",
                file=sys.stderr,
            )
        print(
            f"    [latency] QuikStrike expirations={max_expirations} "
            f"(full_checkpoint={policy.persist_chain})",
            flush=True,
        )
        if max_expirations > 1:
            raw = scrape_multi_expiration(quikstrike_url, limit=max_expirations)
            print(f"    multi-expiration enabled: {len(raw.get('expiration_snapshots') or [])} expirations")
        else:
            raw = scrape(quikstrike_url)
    except ScrapeError as e:
        # QuikStrike may invalidate the ObjectStore between the URL preflight
        # and the actual scrape. Discover a fresh session and retry once.
        if str(e).startswith("QUIKSTRIKE_SESSION_INVALID"):
            print(
                "⚠️  QuikStrike session became invalid during scrape; "
                "refreshing URL and retrying once...",
                flush=True,
            )
            try:
                quikstrike_url = UrlManager().get_url()
                if max_expirations > 1:
                    raw = scrape_multi_expiration(quikstrike_url, limit=max_expirations)
                    print(
                        f"    multi-expiration retry enabled: "
                        f"{len(raw.get('expiration_snapshots') or [])} expirations",
                        flush=True,
                    )
                else:
                    raw = scrape(quikstrike_url)
            except (ScrapeError, UrlManagerError, ValueError) as retry_error:
                print(f"❌ Scrape retry failed: {retry_error}", file=sys.stderr)
                sys.exit(1)
        else:
            print(f"❌ Scrape failed: {e}", file=sys.stderr)
            sys.exit(1)
    except ValueError as e:
        print(f"❌ Scrape failed: {e}", file=sys.stderr)
        sys.exit(1)

    print("[3/9] Parsing raw data...")
    try:
        parsed = parse(raw)
    except ParseError as e:
        print(f"❌ Parse failed: {e}", file=sys.stderr)
        sys.exit(1)

    parsed["retrieved_at"] = datetime.now(timezone.utc).isoformat()
    parsed["observed_at"] = parsed["retrieved_at"]
    parsed.setdefault("raw_series", {})["run_policy"] = policy.as_dict()
    expiry_snapshots = parsed.get("expiration_snapshots") or []
    # 0DTE rollover: once the selected front contract is <= 0.15 DTE,
    # promote the next available expiry for the primary OI/GEX analysis.
    # Keep the full term structure intact for the gamma table.
    try:
        front_dte = float(parsed.get("dte")) if parsed.get("dte") is not None else None
    except (TypeError, ValueError):
        front_dte = None
    if front_dte is not None and front_dte <= 0.15 and len(expiry_snapshots) > 1:
        candidates = [
            item for item in expiry_snapshots
            if isinstance(item, dict)
            and item.get("expiration_code") != parsed.get("expiration_code")
            and item.get("dte") is not None
        ]
        candidates.sort(key=lambda item: float(item.get("dte")))
        if candidates:
            rollover = candidates[0]
            previous_code = str(parsed.get("expiration_code") or "")
            previous_dte = front_dte
            for key in ("contract", "expiration_code", "dte", "dte_low_confidence", "vol", "future_price", "future_chg"):
                if rollover.get(key) is not None:
                    parsed[key] = rollover.get(key)
            parsed["raw_series"] = dict(rollover.get("raw_series") or parsed.get("raw_series") or {})
            parsed["raw_series"]["expiration_rollover"] = {
                "active": True,
                "from": previous_code,
                "to": str(rollover.get("expiration_code") or ""),
                "from_dte": previous_dte,
                "threshold_dte": 0.15,
                "reason": "front expiry <= 0.15 DTE",
            }
            print(
                f"    0DTE rollover: primary={rollover.get('expiration_code')} "
                f"dte={rollover.get('dte')}"
            )
    if expiry_snapshots:
        try:
            try:
                display_expirations = max(
                    7, int(os.environ.get("QUIKSTRIKE_DISPLAY_EXPIRATIONS", "7"))
                )
            except (TypeError, ValueError):
                display_expirations = 7
                print(
                    "🟠 Invalid QUIKSTRIKE_DISPLAY_EXPIRATIONS; using 7",
                    file=sys.stderr,
                )
            gamma_matrix = build_gamma_matrix(
                expiry_snapshots, current_price=parsed.get("future_price")
            )
            gamma_matrix = merge_expected_expirations(
                gamma_matrix,
                as_of=parsed.get("observed_at"),
                count=display_expirations,
            )
            gamma_zones = summarize_gamma_zones(gamma_matrix)
            parsed.setdefault("raw_series", {})["multi_expiry_gamma"] = gamma_matrix
            parsed["raw_series"]["multi_expiry_gamma_zones"] = gamma_zones
            parsed["raw_series"]["gold_series_window"] = build_gold_weekly_series_window(
                as_of=parsed.get("observed_at"),
                count=display_expirations,
            )
            observed_columns = sum(
                1 for c in gamma_matrix["columns"] if c.get("status") == "OBSERVED"
            )
            print(
                f"    gamma matrix: {len(gamma_matrix['columns'])} display expirations "
                f"(observed {observed_columns}) x {len(gamma_matrix['strikes'])} strikes"
            )
        except Exception as e:
            parsed.setdefault("raw_series", {})["multi_expiry_gamma"] = {
                "status": "ERROR",
                "error": type(e).__name__,
            }
            parsed["raw_series"]["multi_expiry_gamma_zones"] = {}
            print(
                f"⚠️  Multi-expiry gamma build failed; continuing without term-structure layer: {e}",
                file=sys.stderr,
            )
    print(f"    product={parsed.get('product_symbol') or 'UNKNOWN'} contract={parsed['contract']} options_reference={parsed.get('future_price')} "
          f"dte={parsed.get('dte')} retrieved_at={parsed['retrieved_at']}")
    if parsed.get("dte_low_confidence"):
        print("    ⚠️  DTE จับได้จาก fallback pattern เท่านั้น (ไม่เจอ 'vs <price>' ต่อท้าย) "
              "— ค่านี้อาจไม่แม่นยำ ควรเช็คหน้า QuikStrike ว่าโครง heading เปลี่ยนไปหรือไม่",
              file=sys.stderr)

    print("[3.2/9] Fetching recent history for basis stabilization...")
    try:
        hist_context = history.get_context(
            contract=parsed.get("contract"),
            reference_time=parsed.get("observed_at"),
        )
        print("    history loaded for basis: recent_option_series={}".format(
            len(hist_context.get("option_series") or [])
        ))
    except Exception as e:
        hist_context = {
            "hour_ago": None, "two_hours_ago": None,
            "today": {"count": 0}, "yesterday": {"count": 0},
            "price_memory": {"timeframes": {}}, "oi_baseline": None,
            "option_series": [],
        }
        print(f"⚠️  Early history unavailable; basis will use raw observation: {e}", file=sys.stderr)

    # Term-structure intelligence uses the current multi-expiry scrape plus the
    # latest normalized expiry snapshot strictly before this run. It is descriptive
    # only: a roll candidate never becomes a directional signal by itself.
    try:
        if expiry_snapshots:
            product_symbol = str(parsed.get("product_symbol") or "").strip().upper()
            previous_expiry_snapshots = history.get_previous_multi_expiry_snapshots(
                product_symbol,
                parsed.get("observed_at"),
            )
            expiry_intelligence = build_expiry_intelligence(
                expiry_snapshots,
                previous_expiry_snapshots,
                current_observed_at=parsed.get("observed_at"),
                previous_observed_at=(
                    previous_expiry_snapshots[0].get("observed_at")
                    if previous_expiry_snapshots
                    else None
                ),
            )
            parsed.setdefault("raw_series", {})["expiry_intelligence"] = expiry_intelligence
            front = (expiry_intelligence.get("front") or {}).get("code")
            next_exp = (expiry_intelligence.get("next") or {}).get("code")
            roll = ((expiry_intelligence.get("comparison") or {}).get("front_to_next") or {})
            print(
                "    expiry intelligence: count={} front={} next={} roll_candidate={}".format(
                    expiry_intelligence.get("expiry_count", 0),
                    front or "UNKNOWN",
                    next_exp or "UNKNOWN",
                    roll.get("roll_candidate", False),
                )
            )
    except Exception as e:
        parsed.setdefault("raw_series", {})["expiry_intelligence"] = {
            "version": "expiry-intelligence-v1",
            "status": "ERROR",
            "error": type(e).__name__,
        }
        print(f"⚠️  Expiry intelligence failed (analysis continues): {e}", file=sys.stderr)

    print("[3.5/9] Fetching the sole canonical XAU/USD price from Twelve Data...")
    initial_spot_market_status = market_status(
        datetime.now(timezone.utc), "EXNESS_XAUUSD"
    )
    if initial_spot_market_status != "OPEN":
        # Do not poll a closed/close-only spot market. A Twelve Data OHLC close
        # may be attached later as report-only last-known evidence.
        parsed["market_price"] = None
        parsed["spot_price"] = None
        parsed["cfd_price"] = None
        parsed["basis_diff"] = None
        parsed["basis_observed_diff"] = None
        parsed["price_source"] = "twelve_data"
        parsed["price_timestamp"] = None
        parsed["price_age_seconds"] = None
        parsed["price_source_status"] = {
            "status": "CLOSED_LAST_KNOWN" if initial_spot_market_status == "CLOSED" else "CLOSE_ONLY",
            "source": "twelve_data",
            "market_status": initial_spot_market_status,
        }
        parsed["delivery_price_snapshot"] = {
            "symbol": parsed.get("price_symbol") or "XAU/USD",
            "source": "twelve_data",
            "price": None,
            "quality_status": initial_spot_market_status,
            "price_role": "LAST_KNOWN_ONLY_NOT_EXECUTION_PRICE",
        }
        parsed.setdefault("raw_series", {})["delivery_price_snapshot"] = dict(
            parsed["delivery_price_snapshot"]
        )
        print(
            f"    ⏸️ Spot quote skipped: XAU/USD market status={initial_spot_market_status}",
            flush=True,
        )
    else:
        try:
            spot_data = fetch_spot(max_age_seconds=180)
            parsed = enrich_with_canonical_price(parsed, spot_data)
            print(
                "    Twelve Data price={} symbol={} timestamp={} age={}s; "
                "QuikStrike Futures reference is options-context only".format(
                    parsed.get("market_price"),
                    parsed.get("price_symbol"),
                    parsed.get("price_timestamp"),
                    parsed.get("price_age_seconds"),
                )
            )
        except TwelveDataError as e:
            # Never substitute the QuikStrike Futures print or another provider.
            parsed["market_price"] = None
            parsed["spot_price"] = None
            parsed["cfd_price"] = None
            parsed["basis_diff"] = None
            parsed["basis_observed_diff"] = None
            parsed["price_source"] = "twelve_data"
            parsed["price_timestamp"] = None
            parsed["price_age_seconds"] = None
            parsed["price_source_status"] = {
                "status": "UNAVAILABLE",
                "source": "twelve_data",
                "reason": str(e),
            }
            parsed["delivery_price_snapshot"] = {
                "symbol": parsed.get("price_symbol") or "XAU/USD",
                "source": "twelve_data",
                "price": None,
                "quality_status": "STALE" if "stale" in str(e).lower() else "INVALID",
                "reason": str(e),
                "price_role": "LAST_KNOWN_ONLY_NOT_EXECUTION_PRICE",
            }
            parsed.setdefault("raw_series", {})["market_price_snapshot"] = dict(parsed["delivery_price_snapshot"])
            parsed["raw_series"]["delivery_price_snapshot"] = dict(parsed["delivery_price_snapshot"])
            print(
                f"🛑 Twelve Data canonical price unavailable; new trade decisions will be blocked: {e}",
                file=sys.stderr,
            )
    print("[3.6/9] Fetching CME Gold reference snapshot...")
    try:
        parsed = enrich_parsed_with_cme(parsed)
        cme = (parsed.get("raw_series") or {}).get("cme_gold") or {}
        dominant = cme.get("dominant_contract") or {}
        print(
            "    CME dominant={} volume={} CVOL={} change={} curve={} anchor_diff={}".format(
                dominant.get("symbol") or "UNKNOWN",
                dominant.get("volume") if dominant.get("volume") is not None else "UNKNOWN",
                cme.get("cvol") if cme.get("cvol") is not None else "UNKNOWN",
                cme.get("cvol_change") if cme.get("cvol_change") is not None else "UNKNOWN",
                cme.get("curve_regime") or "UNKNOWN",
                cme.get("anchor_diff") if cme.get("anchor_diff") is not None else "UNKNOWN",
            )
        )
    except Exception as e:
        print(f"⚠️  CME enrichment failed (analysis continues): {e}", file=sys.stderr)

    print("[3.65/9] Fetching CME Gold daily Volume/OI reference...")
    try:
        parsed = enrich_parsed_with_cme_volume_oi(parsed)
        cme_voi = (parsed.get("raw_series") or {}).get("cme_gold_volume_oi") or {}
        voi_dominant = cme_voi.get("dominant_contract") or {}
        print(
            "    CME VOI trade_date={} status={} total_vol={} total_OI={} ΔOI={} dominant={} dom_OI={} dom_ΔOI={}".format(
                cme_voi.get("trade_date") or "UNKNOWN",
                cme_voi.get("data_status") or "UNKNOWN",
                cme_voi.get("total_volume") if cme_voi.get("total_volume") is not None else "UNKNOWN",
                cme_voi.get("total_open_interest") if cme_voi.get("total_open_interest") is not None else "UNKNOWN",
                cme_voi.get("total_open_interest_change") if cme_voi.get("total_open_interest_change") is not None else "UNKNOWN",
                voi_dominant.get("month") or "UNKNOWN",
                voi_dominant.get("open_interest") if voi_dominant.get("open_interest") is not None else "UNKNOWN",
                voi_dominant.get("oi_change") if voi_dominant.get("oi_change") is not None else "UNKNOWN",
            )
        )
    except Exception as e:
        print(f"⚠️  CME Volume/OI enrichment failed (analysis continues): {e}", file=sys.stderr)

    print("[3.7/9] Building hidden multi-timeframe technical confirmation...")
    if os.environ.get("TWELVEDATA_API_KEY"):
        try:
            parsed["technical_context"] = build_context()
            print("    ✅ Twelve Data OHLC context built (persistence deferred until delivery completes)")
            confirmation = parsed["technical_context"].get("confirmation", {})
            print(
                f"    bias={confirmation.get('bias')} "
                f"htf_aligned={confirmation.get('htf_aligned')}"
            )
        except Exception as e:
            print(f"⚠️  Technical confirmation failed (AI will use Options data only): {e}", file=sys.stderr)
    else:
        print("    ⏭️  ข้าม technical confirmation (ไม่มี Twelve Data key)")

    # Preserve the latest completed Twelve Data candle as report-only context.
    # It is never a live quote; the market-aware final gate keeps entries blocked.
    try:
        spot_status_now = market_status(datetime.now(timezone.utc), "EXNESS_XAUUSD")
        current_price_status = str((parsed.get("price_source_status") or {}).get("status") or "").upper()
        if (
            spot_status_now != "OPEN"
            or parsed.get("market_price") is None
            or current_price_status in {"UNAVAILABLE", "ERROR", "FAILED", "STALE"}
        ):
            attached = _attach_last_known_twelve_data_ohlc(
                parsed, market_state=spot_status_now
            )
            if attached:
                print(
                    "    ℹ️ Last-known Twelve Data OHLC close attached for reporting only; "
                    "no live entry authority",
                    flush=True,
                )
    except Exception as last_known_error:
        print(
            f"⚠️ Last-known Twelve Data OHLC fallback skipped: {type(last_known_error).__name__}: {last_known_error}",
            file=sys.stderr,
        )

    print("[4/9] Preparing Gamma Table + OI screenshot assets...")
    # Gamma rendering waits until history is available so the image header can
    # show the same timestamp/market context and a deterministic 1H GEX change.
    screenshot_bytes = parsed.pop("screenshot", None)
    screenshot_path = None
    screenshot_url = None
    gamma_table_path = None
    gamma_table_url = None
    gamma_table_full_path = None
    gamma_table_full_url = None
    gamma_table_bytes = None
    gamma_table_full_bytes = None
    volatility_profile_bytes = None
    print("[5/9] Using history context already loaded before basis enrichment (1H + 2H + today + yesterday)...")
    hr_ago_status = "พบ" if hist_context.get("hour_ago") else "ไม่พบ"
    two_hr_status = "พบ" if hist_context.get("two_hours_ago") else "ไม่พบ"
    today_count = hist_context.get("today", {}).get("count", 0)
    yesterday_count = hist_context.get("yesterday", {}).get("count", 0)
    print(f"    1H: {hr_ago_status} | 2H: {two_hr_status} | today snapshots: {today_count} | yesterday snapshots: {yesterday_count}")
    oi_totals = (parsed.get("raw_series") or {}).get("totals") or {}
    print(
        f"    QuikStrike OI CHANGE put={oi_totals.get('oi_change_put') if oi_totals.get('oi_change_put') is not None else 'UNKNOWN'} "
        f"call={oi_totals.get('oi_change_call') if oi_totals.get('oi_change_call') is not None else 'UNKNOWN'} "
        f"total={oi_totals.get('oi_change_total') if oi_totals.get('oi_change_total') is not None else 'UNKNOWN'} | "
        f"CHURN put={oi_totals.get('quikstrike_churn_put') if oi_totals.get('quikstrike_churn_put') is not None else 'UNKNOWN'} "
        f"call={oi_totals.get('quikstrike_churn_call') if oi_totals.get('quikstrike_churn_call') is not None else 'UNKNOWN'} "
        f"total={oi_totals.get('churn') if oi_totals.get('churn') is not None else 'UNKNOWN'}"
    )

    print("[5.5/9] Building deterministic OI intelligence...")
    try:
        from src.oi_intelligence import enrich as enrich_oi_intelligence
        previous = hist_context.get("hour_ago")
        parsed = enrich_oi_intelligence(parsed, previous)
        intel = (parsed.get("raw_series") or {})
        dex = intel.get("delta_exposure") or {}
        flow = intel.get("flow_hypotheses") or {}
        migration = intel.get("oi_migration") or {}
        def _fmt_num(value):
            return f"{value:,.0f}" if isinstance(value, (int, float)) else "UNKNOWN"
        def _fmt_pct(value):
            return f"{value:.0%}" if isinstance(value, (int, float)) else "UNKNOWN"
        print(f"    net_delta={_fmt_num(dex.get('net_delta_exposure'))} "
              f"gross_delta={_fmt_num(dex.get('gross_delta_exposure'))} "
              f"flow_unknown={_fmt_pct(flow.get('unknown_rate'))} "
              f"migrations={len(migration.get('shifts', []))}")
    except Exception as e:
        print(f"⚠️  OI intelligence failed (raw OI remains available): {e}", file=sys.stderr)

    # Deterministic cross-session deltas used by the renderer and LLM.
    try:
        raw_intel = parsed.setdefault("raw_series", {})
        cur_totals = raw_intel.get("totals") or {}
        cur_gex = raw_intel.get("gex") or {}
        cur_price = parsed.get("future_price")
        cur_vol = parsed.get("vol")
        def _num(v):
            return float(v) if isinstance(v, (int, float)) else None
        today = hist_context.get("today") or {}
        yesterday = hist_context.get("yesterday") or {}
        today_open = today.get("future_price_open")
        today_oi = today.get("oi_first") or {}
        today_gex = today_oi.get("gex_net")
        yesterday_last = yesterday.get("future_price_last")
        yesterday_oi = yesterday.get("oi_last") or {}
        yesterday_gex = yesterday_oi.get("gex_net")
        current_oi_total = _num(cur_totals.get("open_interest_view_total", cur_totals.get("open_interest_total")))
        current_oi_put = _num(cur_totals.get("open_interest_view_put", cur_totals.get("open_interest_put")))
        current_oi_call = _num(cur_totals.get("open_interest_view_call", cur_totals.get("open_interest_call")))
        raw_intel["history_comparison"] = {
            "H-1": {
                "baseline_time": (hist_context.get("hour_ago") or {}).get("captured_at"),
                "price_change": (
                    _num(cur_price) - _num((hist_context.get("hour_ago") or {}).get("future_price"))
                    if _num(cur_price) is not None and _num((hist_context.get("hour_ago") or {}).get("future_price")) is not None else None
                ),
            },
            "D-1": {
                # D-1 is the first snapshot of the current trading day/session.
                "baseline_time": today.get("first_snapshot_time"),
                "price_change": _num(cur_price) - _num(today_open) if _num(cur_price) is not None and _num(today_open) is not None else None,
                "oi_change": current_oi_total - _num(today_oi.get("oi_total")) if current_oi_total is not None and _num(today_oi.get("oi_total")) is not None else None,
                "gex_change": _num(cur_gex.get("net_gex")) - _num(today_gex) if _num(cur_gex.get("net_gex")) is not None and _num(today_gex) is not None else None,
            },
            "PREVIOUS_SESSION": {
                "baseline_time": yesterday.get("latest_snapshot_time"),
                "price_change": _num(cur_price) - _num(yesterday_last) if _num(cur_price) is not None and _num(yesterday_last) is not None else None,
                "oi_change": current_oi_total - _num(yesterday_oi.get("oi_total")) if current_oi_total is not None and _num(yesterday_oi.get("oi_total")) is not None else None,
                "gex_change": _num(cur_gex.get("net_gex")) - _num(yesterday_gex) if _num(cur_gex.get("net_gex")) is not None and _num(yesterday_gex) is not None else None,
            },
            "coverage": {
                "H-1": bool(hist_context.get("hour_ago")),
                "D-1": bool(today.get("count")),
                "PREVIOUS_SESSION": bool(yesterday.get("count")),
            },
        }
    except Exception as e:
        print(f"⚠️  History comparison enrichment failed: {e}", file=sys.stderr)

    print("[5.7/9] Rendering Gamma Table with snapshot context...")
    gamma_matrix = (parsed.get("raw_series") or {}).get("multi_expiry_gamma")
    if gamma_matrix and gamma_matrix.get("status") == "VALID":
        try:
            raw_series = parsed.get("raw_series") or {}
            gex = raw_series.get("gex") or {}
            current_gex = gex.get("net_gex")
            hour_raw = (hist_context.get("hour_ago") or {}).get("raw_series") or {}
            hour_gex = (hour_raw.get("gex") or {}).get("net_gex")
            try:
                current_gex = float(current_gex) if current_gex is not None else None
            except (TypeError, ValueError):
                current_gex = None
            try:
                hour_gex = float(hour_gex) if hour_gex is not None else None
            except (TypeError, ValueError):
                hour_gex = None

            display_context = {
                "observed_at": parsed.get("observed_at") or parsed.get("retrieved_at"),
                "future_price": parsed.get("future_price"),
                "cfd_price": parsed.get("cfd_price"),
                "basis_diff": parsed.get("basis_diff"),
                "iv": parsed.get("vol"),
                "gex_change_1h": (
                    current_gex - hour_gex
                    if current_gex is not None and hour_gex is not None
                    else None
                ),
            }
            gamma_matrix["display_context"] = display_context

            # Render ALL Telegram assets before any Supabase upload.
            # Supabase may be restricted (e.g. 402 exceed_egress_quota); a failed
            # archive upload must never prevent the remaining image from being
            # rendered and delivered directly to Telegram.
            gamma_table_bytes = render_gamma_table(gamma_matrix, context=display_context)
            gamma_table_full_bytes = render_gamma_table_full(gamma_matrix, context=display_context)

            print("    ✅ Gamma images rendered in memory; Supabase archive deferred until after delivery")

            print("    ✅ Gamma Table compact(30 rows) + full rendered for delivery")
        except Exception as e:
            print(f"⚠️  Gamma Table upload failed (continuing): {e}", file=sys.stderr)

    if screenshot_bytes:
        print("    ✅ Source screenshot kept in memory for live delivery; Supabase archive deferred")
    else:
        print("    ⚠️  ไม่มี screenshot จากขั้นตอน scrape (ข้ามขั้นตอนนี้)")

    print("[5.8/9] Fetching governed macro/news announcements...")
    new_news_rows = []
    news_event_actions = []
    news_source_health: dict = {
        "status": "NOT_RUN",
        "sources_attempted": 0,
        "sources_succeeded": 0,
        "sources_failed": 0,
        "source_errors": [],
        "items_returned": 0,
    }
    # Keep delivery payloads initialized before the collection block so a
    # degraded news source cannot turn a recoverable ingestion error into an
    # UnboundLocalError while the rest of the live analysis continues.
    news_event_alert_actions: list[dict] = []
    customer_news_alert_actions: list[dict] = []
    daily_news_brief = None
    ff_breaking_rows: list[dict] = []
    try:
        detected_at = datetime.fromisoformat(parsed["observed_at"].replace("Z", "+00:00"))
        governed_result = collect_news_with_health(detected_at=detected_at)
        governed_items = governed_result.items
        news_source_health = {
            "status": governed_result.status,
            "sources_attempted": governed_result.sources_attempted,
            "sources_succeeded": governed_result.sources_succeeded,
            "sources_failed": governed_result.sources_failed,
            "source_errors": list(governed_result.source_errors),
            "items_returned": governed_result.items_returned,
            "checked_at_utc": detected_at.astimezone(timezone.utc).isoformat(),
        }
        parsed.setdefault("raw_series", {})["news_source_health"] = news_source_health
        free_result = collect_free_news_with_health(detected_at=detected_at)
        free_items = free_result.items
        parsed.setdefault("raw_series", {})["free_news_source_health"] = free_result.health_dict()
        ff_breaking_rows = collect_new_ff_breaking(now=detected_at)
        news_source_health = combine_news_source_health(
            {"official": news_source_health, "discovery": free_result.health_dict()},
            checked_at_utc=detected_at.astimezone(timezone.utc).isoformat(),
        )
        parsed.setdefault("raw_series", {})["news_source_health"] = news_source_health

        # Keep the governed feeds plus free calendar/geopolitical discovery.
        # News delivery is intentionally decided from the live ranked payload
        # BEFORE persistence, so Supabase 402/5xx cannot silence news alerts.
        combined = [item.as_dict() for item in governed_items]
        combined.extend(item.as_legacy_dict() for item in free_items)
        combined.extend(
            {
                "source": item.get("source") or "Forex Factory",
                "external_id": item.get("news_id"),
                "headline": item.get("headline"),
                "summary": item.get("summary_snippet"),
                "url": item.get("url"),
                "published_at": item.get("published_at_utc"),
                "detected_at": item.get("detected_at_utc"),
                "category": "BREAKING",
                "severity": "HIGH",
                "relevance": "HIGH",
                "gold_bias": "POTENTIALLY_VOLATILE",
            }
            for item in ff_breaking_rows
        )
        # Reconcile calendar, official and discovery roles before ranking.
        combined = reconcile_news_evidence(combined)
        deduped = {}
        for item in combined:
            key = (
                str(item.get("source") or "").strip().lower(),
                str(item.get("url") or "").strip(),
                str(item.get("headline") or "").strip().lower(),
                str(item.get("published_at") or "").strip(),
            )
            deduped[key] = item

        # Use recent stored snapshots only as a baseline for novelty. Missing
        # history means UNKNOWN/NEW, never a reason to discard live news.
        previous_news = []
        for baseline_key in ("hour_ago", "two_hours_ago", "today", "yesterday"):
            baseline = hist_context.get(baseline_key)
            if isinstance(baseline, dict):
                candidate = baseline.get("news_context")
                if not isinstance(candidate, list):
                    candidate = (baseline.get("raw_series") or {}).get("news_context")
                if isinstance(candidate, list):
                    previous_news.extend(candidate)
        previous_seen = set()
        unique_previous = []
        for row in previous_news:
            if not isinstance(row, dict):
                continue
            key = (
                str(row.get("source") or "").strip(),
                str(row.get("headline") or "").strip().lower(),
            )
            if key in previous_seen:
                continue
            previous_seen.add(key)
            unique_previous.append(row)
        previous_news = unique_previous

        news_intelligence = build_news_intelligence(
            list(deduped.values()),
            detected_at=detected_at,
            top_n=8,
            previous_items=previous_news,
        )
        ranked_news = list(news_intelligence.get("all_ranked") or [])
        news_dicts = ranked_news[:30]

        # Durable news warehouse: calendar + breaking metadata survives
        # ephemeral GitHub Actions runners and is independent from the
        # legacy news_announcements ledger.
        try:
            market_news_items = list(news_dicts)
            market_news_items.extend(ff_breaking_rows)
            stored_market_news = upsert_market_news(
                market_news_items,
                detected_at=detected_at,
            )
            try:
                archive_rows = [
                    {**item, **normalized}
                    for item in market_news_items
                    if isinstance(item, dict)
                    for normalized in [build_market_news_row(item, detected_at=detected_at)]
                    if normalized
                ]
                archive_news_rows(archive_rows, observed_at=detected_at)
            except Exception as archive_error:
                print(f"⚠️  Git news archive unavailable: {archive_error}", file=sys.stderr)
            print(f"    market_news upserted={stored_market_news}")
            try:
                print(f"    news revisions recorded={record_news_revisions(get_client(), market_news_items)}")
            except Exception as revision_error:
                print(f"⚠️  news revision history skipped: {type(revision_error).__name__}", file=sys.stderr)
        except Exception as news_store_error:
            print(
                f"⚠️  market_news warehouse unavailable; live news continues: "
                f"{type(news_store_error).__name__}: {news_store_error}",
                file=sys.stderr,
            )

        # Event clock is the new delivery authority for scheduled high-impact
        # events and genuinely new breaking headlines.
        news_event_actions = select_event_actions(news_dicts, now=detected_at, limit=5)
        news_event_actions.extend(
            {
                "event_phase": "BREAKING",
                "event_key": f"ff:{item.get('news_id')}",
                "external_id": item.get("news_id"),
                "headline": item.get("headline"),
                "source": item.get("source") or "Forex Factory",
                "event_priority": "HIGH",
                "news_score": 100,
                "novelty": "NEW",
                "gold_bias": "POTENTIALLY_VOLATILE",
                "why_it_matters": "ข่าวด่วนที่เกี่ยวข้องกับ Gold/USD/Macro; ให้ price reaction ยืนยันก่อนเปลี่ยนแผน",
                "event_time": item.get("published_at_utc"),
            }
            for item in ff_breaking_rows
        )
        news_event_alert_candidates = filter_unsent_actions(
            news_event_actions,
            sent_news_event_keys,
        )
        # Customer Card 3 has its own smaller delivery contract:
        # NEW -> PRE_EVENT (<=30m) -> RELEASED. Each stage is sent once.
        customer_news_actions = select_customer_news_card_actions(
            news_dicts, now=detected_at, limit=5
        )
        customer_news_alert_candidates = filter_unsent_actions(
            customer_news_actions,
            sent_news_event_keys,
        )

        # Supabase is the authoritative cross-run stage ledger. The local
        # JSON memory remains a fast advisory dedupe for the current runner.
        stage_actions = list(news_event_actions) + list(customer_news_actions)
        stage_uids = []
        for stage_action in stage_actions:
            try:
                row = build_market_news_row(stage_action, detected_at=detected_at)
                if row and row.get("news_uid"):
                    stage_uids.append(row["news_uid"])
            except Exception:
                continue

        try:
            market_news_stages = load_market_news_stages(stage_uids)
        except Exception as stage_error:
            market_news_stages = {}
            print(
                f"⚠️  market_news stage read unavailable; local dedupe remains active: "
                f"{type(stage_error).__name__}: {stage_error}",
                file=sys.stderr,
            )

        news_event_alert_actions = filter_market_news_actions(
            news_event_alert_candidates,
            stages=market_news_stages,
        )
        customer_news_alert_actions = filter_market_news_actions(
            customer_news_alert_candidates,
            stages=market_news_stages,
        )
        news_event_state = build_event_state(
            news_event_actions,
            now=detected_at,
            alert_actions=news_event_alert_actions,
        )

        try:
            backfilled = backfill_market_news_m15_ranges(
                now=detected_at,
                max_rows=100,
            )
            if backfilled:
                print(f"    market_news m15_range backfilled={backfilled}")
            # Re-read enriched rows after the M15 reaction window has elapsed.
            # The Git archive appends an update only when Actual/Δdata/reaction changes.
            try:
                # Use the module-level get_client import; a local import here would
                # shadow it throughout main() and break earlier lifecycle sync calls.
                archive_uids = sorted({
                    str(normalized.get("news_uid"))
                    for item in market_news_items
                    if isinstance(item, dict)
                    for normalized in [build_market_news_row(item, detected_at=detected_at)]
                    if normalized and normalized.get("news_uid")
                })
                if archive_uids:
                    refreshed_news = (
                        get_client().table("market_news")
                        .select(
                            "news_uid,source,currency,impact,title,summary,scheduled_at_utc,"
                            "published_at_utc,forecast,previous,actual,m15_range_pts"
                        )
                        .in_("news_uid", archive_uids)
                        .execute()
                        .data or []
                    )
                    if refreshed_news:
                        archive_news_rows(refreshed_news, observed_at=detected_at)
            except Exception as news_archive_update_error:
                print(
                    f"⚠️  Enriched news archive update skipped: "
                    f"{type(news_archive_update_error).__name__}",
                    file=sys.stderr,
                )
        except Exception as backfill_error:
            print(
                f"⚠️  market_news m15 impact backfill skipped: "
                f"{type(backfill_error).__name__}: {backfill_error}",
                file=sys.stderr,
            )

        news_event_state["customer_card_actions"] = customer_news_actions
        news_event_state["customer_card_alert_actions"] = customer_news_alert_actions
        news_event_state["customer_card_suppressed_count"] = max(
            0, len(customer_news_actions) - len(customer_news_alert_actions)
        )

        # Regular one-off news announcements are restricted to very recent
        # NEW/UPDATE stories so a 15m heartbeat cannot repeat an old headline.
        recent_cutoff = detected_at.timestamp() - 15 * 60
        recent_news_candidates = []
        for row in ranked_news:
            if row.get("novelty") not in {"NEW", "UPDATE"}:
                continue
            if row.get("impact_tier") not in {"CRITICAL", "HIGH"}:
                continue
            try:
                published = datetime.fromisoformat(str(row.get("published_at")).replace("Z", "+00:00"))
                if published.tzinfo is None:
                    continue
                if published.astimezone(timezone.utc).timestamp() >= recent_cutoff:
                    recent_news_candidates.append(row)
            except (TypeError, ValueError):
                continue
            if len(recent_news_candidates) >= 5:
                break

        # News ledger persistence is deferred until after customer delivery.
        news_intelligence["all_ranked"] = news_dicts
        news_intelligence["news_state"] = build_news_state(
            news_dicts,
            previous_items=previous_news,
            detected_at=detected_at,
        )
        news_intelligence["news_state"]["event_clock"] = news_event_state
        news_intelligence["total_items"] = len(news_dicts)
        news_intelligence["previous_baseline_items"] = len(previous_news)
        parsed["news_context"] = news_dicts[:12]
        parsed.setdefault("raw_series", {})["news_context"] = parsed["news_context"]
        parsed["raw_series"]["news_intelligence"] = news_intelligence
        parsed["raw_series"]["news_state"] = news_intelligence["news_state"]
        parsed["raw_series"]["news_event"] = news_event_state

        # Keep the regular announcement payload separate from scheduled
        # lifecycle analysis. The latter is rendered from news_event_actions.
        new_news_rows = recent_news_candidates[:5]

        top_story = (news_intelligence.get("primary_stories") or [None])[0]
        if top_story:
            print(
                "    top news: "
                f"{top_story.get('impact_tier')} score={top_story.get('news_score')} "
                f"bias={top_story.get('gold_bias')} "
                f"headline={top_story.get('headline')}"
            )
        print(
            f"    news candidates={len(news_dicts)} "
            f"(governed={len(governed_items)} free={len(free_items)}) "
            f"| regular alerts={len(new_news_rows)} | event actions={len(news_event_actions)} "
            f"| lifecycle alerts={len(news_event_alert_actions)} "
            f"| customer-card alerts={len(customer_news_alert_actions)} "
            f"| suppressed={news_event_state.get('alert_suppressed_count', 0)} "
            f"| phases={','.join(news_event_state.get('phases') or []) or 'NONE'}"
        )
    except Exception as e:
        # Keep source transport health distinct from a legitimate NO_NEWS result.
        # A downstream failure after the governed feed completed must not rewrite
        # the successful source status as an outage.
        if news_source_health.get("status") == "NOT_RUN":
            news_source_health = {
                "status": "FAILED",
                "sources_attempted": 0,
                "sources_succeeded": 0,
                "sources_failed": 0,
                "source_errors": [type(e).__name__],
                "items_returned": 0,
            }
        parsed.setdefault("raw_series", {})["news_source_health"] = news_source_health
        # Preserve partial collection whenever possible. An ingestion failure
        # should not wipe an already-built news context into an empty list.
        parsed.setdefault("raw_series", {})["news_event"] = {
            "version": "news-event-clock-v1",
            "active": False,
            "count": 0,
            "error": type(e).__name__,
        }
        news_source_health = mark_news_pipeline_failure(news_source_health, e)
        parsed.setdefault("raw_series", {})["news_source_health"] = news_source_health
        if "news_context" not in parsed:
            parsed["news_context"] = []
        parsed["raw_series"]["news_context"] = parsed.get("news_context") or []
        print(f"⚠️  News collection failed (analysis continues without fresh news): {e}", file=sys.stderr)

    try:
        daily_news_brief = maybe_daily_board(
            parsed.get("news_context") or [],
            now=detected_at,
        )
        if daily_news_brief:
            print(f"    daily news brief ready: {daily_news_brief[0]}")
    except Exception as e:
        daily_news_brief = None
        print(f"⚠️  Daily news brief preparation failed: {e}", file=sys.stderr)

    # Build the point-in-time time-series context only after fresh news is
    # known, so event windows can be aligned to the exact same as-of clock.
    try:
        time_series_context = build_time_series_context(
            parsed.get("technical_context") or {},
            as_of=detected_at,
            news_items=parsed.get("news_context") or [],
            option_snapshots=hist_context.get("option_series") or [],
        )
        parsed.setdefault("raw_series", {})["time_series"] = time_series_context
        print(
            "    time series: version={} alignment={} "
            "available={} missing={}".format(
                time_series_context.get("version"),
                (time_series_context.get("alignment") or {}).get("state"),
                len((time_series_context.get("quality") or {}).get("timeframes_available") or []),
                len((time_series_context.get("quality") or {}).get("missing_timeframes") or []),
            )
        )
    except Exception as e:
        parsed.setdefault("raw_series", {})["time_series"] = {
            "version": "time-series-v1",
            "status": "ERROR",
            "error": type(e).__name__,
        }
        print(f"⚠️  Time-series engine failed (analysis continues): {e}", file=sys.stderr)

    # Slow macro context is optional and fail-open. It is never allowed to
    # block QuikStrike analysis or become an entry trigger.
    if os.environ.get("ENABLE_FRED_MACRO", "1").strip().lower() not in {"0", "false", "no", "off"}:
        try:
            parsed.setdefault("raw_series", {})["macro_state"] = build_macro_state(
                api_key=os.environ.get("FRED_API_KEY")
            )
            print(
                f"    macro: status={parsed['raw_series']['macro_state'].get('status')} "
                f"bias={parsed['raw_series']['macro_state'].get('macro_bias')} "
                f"as_of={parsed['raw_series']['macro_state'].get('as_of')}"
            )
        except Exception as e:
            parsed.setdefault("raw_series", {})["macro_state"] = {
                "version": "macro-state-v1",
                "source": "fred",
                "status": "UNKNOWN",
                "macro_bias": "UNKNOWN",
                "error": type(e).__name__,
            }
            print(f"⚠️  Macro state failed (continuing without macro): {e}", file=sys.stderr)
    else:
        parsed.setdefault("raw_series", {})["macro_state"] = {
            "version": "macro-state-v1", "source": "fred",
            "status": "UNKNOWN", "macro_bias": "UNKNOWN",
            "limitations": ["Disabled by ENABLE_FRED_MACRO."],
        }

    # CFTC COT is slow institutional positioning context, not live flow.
    if os.environ.get("ENABLE_CFTC_COT", "1").strip().lower() not in {"0", "false", "no", "off"}:
        try:
            cot_state = build_cot_state(
                cache_path=os.environ.get("CFTC_COT_CACHE_PATH", ".runtime/cot_state.json"),
                cache_max_age_hours=float(os.environ.get("CFTC_COT_CACHE_MAX_AGE_HOURS", "6")),
                app_token=os.environ.get("CFTC_APP_TOKEN"),
            )
            parsed.setdefault("raw_series", {})["cot_state"] = cot_state
            print(
                f"    CFTC COT: status={cot_state.get('status')} "
                f"as_of={cot_state.get('as_of')} "
                f"managed_money_net={cot_state.get('managed_money_net')}"
            )
        except Exception as cot_error:
            parsed.setdefault("raw_series", {})["cot_state"] = {
                "version": "cftc-cot-v1", "source": "CFTC_DISAGGREGATED_COMBINED",
                "status": "UNAVAILABLE", "error": type(cot_error).__name__,
            }
            print(f"⚠️  CFTC COT unavailable; continuing without weekly positioning: {cot_error}", file=sys.stderr)
    else:
        parsed.setdefault("raw_series", {})["cot_state"] = {
            "version": "cftc-cot-v1", "source": "CFTC_DISAGGREGATED_COMBINED",
            "status": "DISABLED",
        }

    # Macro causality is evaluated after both the fresh event and the point-in-time
    # time series exist. It explains the policy transmission but never creates
    # an entry/SL/TP or overrides the execution engine.
    try:
        if news_event_actions:
            for action in news_event_actions:
                related_macro_events = []
                event_time = action.get("event_time")
                try:
                    if event_time:
                        event_dt = datetime.fromisoformat(str(event_time).replace("Z", "+00:00"))
                        for candidate in news_dicts:
                            if candidate is action:
                                continue
                            candidate_time = candidate.get("event_time")
                            if not candidate_time:
                                continue
                            try:
                                candidate_dt = datetime.fromisoformat(str(candidate_time).replace("Z", "+00:00"))
                            except (TypeError, ValueError):
                                continue
                            if candidate_dt.tzinfo is None:
                                continue
                            if abs((candidate_dt - event_dt).total_seconds()) <= 5 * 60:
                                related_macro_events.append(candidate)
                except (TypeError, ValueError):
                    related_macro_events = []

                action["macro_causality"] = build_macro_event_causality(
                    action,
                    parsed,
                    related_events=related_macro_events,
                )
            if parsed.get("raw_series", {}).get("news_event"):
                parsed["raw_series"]["news_event"]["actions"] = news_event_actions
            print(
                "    macro causality: events={} kinds={}".format(
                    len(news_event_actions),
                    ",".join(sorted({str((a.get("macro_causality") or {}).get("event_kind") or "UNKNOWN")
                                     for a in news_event_actions})),
                )
            )
    except Exception as e:
        print(f"⚠️  Macro causality enrichment failed (event analysis continues): {e}", file=sys.stderr)

    # Historical memory is context only; it never creates a trade signal.
    try:
        instrument = ((parsed.get("technical_context") or {}).get("symbol") or parsed.get("symbol") or "XAU/USD")
        parsed.setdefault("raw_series", {})["historical_memory"] = load_multi_timeframe_memory(instrument=instrument)
        print("    historical memory: " + ", ".join(
            f"{k}={v.get('bars',0)}" for k,v in (parsed["raw_series"]["historical_memory"].get("horizons") or {}).items()
        ))
    except Exception as e:
        parsed.setdefault("raw_series", {})["historical_memory"] = {"version":"historical-memory-v1","status":"UNAVAILABLE","error":type(e).__name__}
        print(f"⚠️  Historical memory unavailable (analysis continues): {e}", file=sys.stderr)

    # Deterministic state is prepared AFTER news so the same governed input
    # reaches both the analyst and the Telegram/LINE renderers. These enrichers
    # are important but additive: a regression here must not kill a live scrape.
    try:
        parsed = enrich_market_state(parsed, hist_context)
    except Exception as e:
        raw_series = parsed.setdefault("raw_series", {})
        raw_series["market_state"] = {
            "version": "market-state-v2",
            "status": "DEGRADED",
            "flow": {},
            "volatility": {"iv": parsed.get("vol")},
            "gamma": {
                "net_gex": None,
                "call_wall": None,
                "put_wall": None,
            },
            "price": {
                "futures": parsed.get("future_price"),
                "cfd": parsed.get("cfd_price"),
                "basis": parsed.get("basis_diff"),
                "dte": parsed.get("dte"),
            },
            "levels": {
                "resistance_far": None,
                "resistance_main": None,
                "resistance_current": None,
                "support_current": None,
                "support_main": None,
                "support_deep": None,
            },
            "cfd_complete": all(
                parsed.get(key) is not None
                for key in ("future_price", "cfd_price", "basis_diff")
            ),
            "data_health": {"status": "DEGRADED", "error": type(e).__name__},
        }
        print(
            f"⚠️  Canonical market-state enrichment failed; "
            f"continuing in degraded mode: {e}",
            file=sys.stderr,
        )

    try:
        parsed = enrich_quant_metrics(parsed, hist_context)
    except Exception as e:
        parsed.setdefault("raw_series", {}).setdefault("market_state", {})[
            "quant_metrics"
        ] = {
            "status": "UNAVAILABLE",
            "error": type(e).__name__,
        }
        print(
            f"⚠️  Quant metrics enrichment failed (analysis continues): {e}",
            file=sys.stderr,
        )
    try:
        flow_context = build_flow_context(parsed)
        parsed.setdefault("raw_series", {})["market_flow"] = flow_context
        parsed["raw_series"]["market_state"]["path"] = flow_context.get("path") or {}
        parsed["raw_series"]["market_state"]["price_memory"] = flow_context.get("price_memory") or {}
        print("    market flow: status={} nodes={}".format(flow_context.get("status"), len(flow_context.get("nodes") or [])))
    except Exception as e:
        parsed.setdefault("raw_series", {})["market_flow"] = {"status": "UNKNOWN", "error": type(e).__name__}
        print(f"⚠️  Market flow engine failed (continuing with canonical state): {e}", file=sys.stderr)
    market_state = (parsed.get("raw_series") or {}).get("market_state") or {}
    market_state["expiry_intelligence"] = (parsed.get("raw_series") or {}).get("expiry_intelligence") or {}
    print(
        f"    market state: CFD={'OK' if market_state.get('cfd_complete') else 'UNKNOWN'} | "
        f"1H={'OK' if hist_context.get('hour_ago') else 'UNKNOWN'} | "
        f"Today={'OK' if hist_context.get('today', {}).get('count') else 'UNKNOWN'} | "
        f"Yesterday={'OK' if hist_context.get('yesterday', {}).get('count') else 'UNKNOWN'}"
    )
    market_psychology = {}
    execution_for_context = {}

    # Deterministic psychology layer: observed price/OI/gamma relationships first;
    # participant intent remains a hypothesis with explicit invalidation.
    try:
        market_psychology = build_market_psychology(parsed, hist_context)
        parsed.setdefault("raw_series", {})["market_psychology"] = market_psychology
        market_state["psychology"] = market_psychology
        print(
            "    psychology: state={} positioning_events={} wall_events={} squeeze={}".format(
                market_psychology.get("state"),
                len(market_psychology.get("positioning_events") or []),
                len(market_psychology.get("wall_events") or []),
                (market_psychology.get("squeeze") or {}).get("status"),
            )
        )
    except Exception as e:
        parsed.setdefault("raw_series", {})["market_psychology"] = {
            "version": "market-psychology-v2",
            "status": "ERROR",
            "error": type(e).__name__,
        }
        print(f"⚠️  Market psychology enrichment failed (analysis continues): {e}", file=sys.stderr)

    # Squeeze playbook is an execution context, not a permission to chase.
    try:
        squeeze_playbook = build_squeeze_playbook(
            parsed,
            psychology=market_psychology if isinstance(market_psychology, dict) else None,
        )
        parsed.setdefault("raw_series", {})["squeeze_playbook"] = squeeze_playbook
        market_state["squeeze_playbook"] = squeeze_playbook
        print(
            "    squeeze playbook: status={} action={} direction={} score={}".format(
                squeeze_playbook.get("status"),
                squeeze_playbook.get("action"),
                squeeze_playbook.get("direction"),
                squeeze_playbook.get("evidence_score"),
            )
        )
    except Exception as e:
        parsed.setdefault("raw_series", {})["squeeze_playbook"] = {
            "version": "squeeze-playbook-v1",
            "status": "ERROR",
            "error": type(e).__name__,
        }
        print(f"⚠️  Squeeze playbook unavailable (analysis continues): {e}", file=sys.stderr)

    # Final thesis pass: psychology/squeeze is now available, so the customer
    # thesis is recomposed from the complete deterministic evidence packet.
    try:
        from src.thesis_engine import build_market_thesis
        market_state["thesis"] = build_market_thesis(market_state, hist_context)
        parsed.setdefault("raw_series", {})["market_state"] = market_state
        print(
            "    thesis: regime={} view={} execution={}".format(
                (market_state["thesis"] or {}).get("regime"),
                (market_state["thesis"] or {}).get("market_view"),
                (market_state["thesis"] or {}).get("execution_state"),
            )
        )
    except Exception as e:
        print(f"⚠️  Thesis recomposition failed (analysis continues): {e}", file=sys.stderr)


    # One structured SMC evidence packet feeds both the analyst and the chart.
    # It uses confirmed pivots and close-confirmed external breaks only.
    try:
        from src.smc_structure_engine import build_smc_structure
        smc_m15 = build_smc_structure(parsed, "m15")
        smc_h1 = build_smc_structure(parsed, "h1")
        parsed.setdefault("raw_series", {})["smc_structure"] = smc_m15
        parsed["raw_series"]["smc_structure_h1"] = smc_h1
        market_state["smc_structure"] = smc_m15
        market_state["smc_structure_h1"] = smc_h1
        print(
            "    SMC v2: status={} bias={} external_events={} active_fvg={} active_ob={}".format(
                smc_m15.get("status"), smc_m15.get("structure_bias"),
                len(smc_m15.get("events") or []), len(smc_m15.get("fvg") or []),
                len(smc_m15.get("order_blocks") or []),
            ),
            flush=True,
        )
    except Exception as smc_error:
        parsed.setdefault("raw_series", {})["smc_structure"] = {
            "version": "smc-structure-v2", "status": "ERROR",
            "error": type(smc_error).__name__,
        }
        print(f"🟠 SMC context degraded; other analysis continues: {smc_error}", file=sys.stderr)

    # Load the latest WGC quarter from the private research table. This is a
    # slow-horizon context lookup only; the live bot never scrapes WGC on each run.
    try:
        wgc_packet = load_latest_gold_economics()
        if wgc_packet:
            parsed.setdefault("raw_series", {})["gold_market_economics"] = wgc_packet
            print(
                "    WGC physical economics: period={} metrics={} retrieved_at={}".format(
                    wgc_packet.get("period"),
                    len(wgc_packet.get("metrics") or {}),
                    wgc_packet.get("retrieved_at"),
                ),
                flush=True,
            )
        else:
            print("    WGC physical economics: UNKNOWN (no ingested observations)", flush=True)
    except Exception as wgc_error:
        print(
            f"    WGC physical economics unavailable; analysis continues: {type(wgc_error).__name__}",
            file=sys.stderr,
            flush=True,
        )

    # Build the same deterministic multi-domain evidence before the LLM call.
    # The model can explain the evidence, but the ranker still owns the plans.
    try:
        execution_for_context = build_trade_execution_plan(market_state)
        multi_domain_context = build_multi_domain_context(
            parsed, market_state, execution_for_context
        )
        market_state["multi_domain"] = multi_domain_context
        market_state["market_structure"] = multi_domain_context.get("market_structure") or {}
        market_state["microstructure"] = multi_domain_context.get("microstructure") or {}
        market_state["microeconomics"] = multi_domain_context.get("microeconomics") or {}
        market_state["gold_market_economics"] = multi_domain_context.get("gold_market_economics") or {}
        market_state["psychology"] = multi_domain_context.get("psychology") or {}
        market_state["quant"] = multi_domain_context.get("quant") or {}
        market_state["strategy_candidates"] = multi_domain_context.get("strategy_candidates") or []
        parsed.setdefault("raw_series", {})["multi_domain"] = multi_domain_context
        print(
            "    multi-domain evidence: macro={} microstructure={} gold_economics={} candidates={}".format(
                (multi_domain_context.get("macro") or {}).get("regime", "UNKNOWN"),
                (multi_domain_context.get("microstructure") or {}).get("status", "UNKNOWN"),
                (multi_domain_context.get("gold_market_economics") or {}).get("status", "UNKNOWN"),
                len(multi_domain_context.get("strategy_candidates") or []),
            )
        )

    except Exception as e:
        # Multi-domain enrichment is additive. The canonical analysis pipeline
        # continues and the post-LLM normalizer can still rebuild its state.
        print(f"⚠️  Multi-domain pre-LLM context unavailable: {e}", file=sys.stderr)

    # V3.2 agentic research harness: deterministic information agents, evidence packet,

    # Quantitative Financial Engineering layer: second-order Greeks,
    # volatility surface, basis Z-score and DTE-sensitive regimes. These are
    # contextual model features, never a replacement for observed price action.
    try:
        fe_metrics = build_fe_metrics(parsed)
        parsed.setdefault("raw_series", {})["fe_metrics"] = fe_metrics
        market_state["fe_metrics"] = fe_metrics
        try:
            conviction = build_conviction_score(
                parsed,
                execution=execution_for_context if "execution_for_context" in locals() else {},
                fe_metrics=fe_metrics,
                state=market_state,
            )
        except Exception as conviction_error:
            conviction = {"version": "conviction-v1", "score": 0.0, "grade": "NO-TRADE", "side": "NONE", "error": type(conviction_error).__name__}
        parsed.setdefault("raw_series", {})["conviction"] = conviction
        market_state["conviction"] = conviction
        print(
            "    Conviction: {} {} score={}".format(
                conviction.get("grade"), conviction.get("side"), conviction.get("score")
            )
        )
        print(
            "    FE metrics: status={} vanna={} charm={} term={} skew={} basis_z={}".format(
                fe_metrics.get("status"),
                (fe_metrics.get("regimes") or {}).get("vanna"),
                (fe_metrics.get("regimes") or {}).get("charm"),
                (fe_metrics.get("volatility_surface") or {}).get("term_regime"),
                (fe_metrics.get("volatility_surface") or {}).get("skew_regime"),
                (fe_metrics.get("basis") or {}).get("basis_zscore"),
            )
        )
    except Exception as e:
        fe_metrics = {"version": "quant-fe-v1", "status": "ERROR", "error": type(e).__name__}
        parsed.setdefault("raw_series", {})["fe_metrics"] = fe_metrics
        market_state["fe_metrics"] = fe_metrics
        print(f"⚠️  Quant FE layer failed (analysis continues): {e}", file=sys.stderr)

    # Canonical Utility Layer V1: one point-in-time packet shared by
    # Telegram, four images, research and downstream decision context.
    try:
        utility_layer = build_utility_layer(parsed, hist_context)
        parsed.setdefault("raw_series", {})["utility_layer"] = utility_layer
        utility_snapshot = utility_layer.get("snapshot") or {}
        utility_health = utility_layer.get("data_health") or {}
        utility_session = utility_layer.get("session") or {}
        print(
            "    utility layer: session={} health={} missing={} stale={}".format(
                utility_session.get("session"),
                utility_health.get("overall"),
                ",".join(utility_health.get("missing") or []) or "NONE",
                ",".join(utility_health.get("stale") or []) or "NONE",
            )
        )
    except Exception as e:
        parsed.setdefault("raw_series", {})["utility_layer"] = {
            "version": "utility-layer-v1",
            "status": "ERROR",
            "error": type(e).__name__,
        }
        print(f"⚠️  Utility Layer failed (analysis continues): {e}", file=sys.stderr)


    # scenario tree and skeptical evaluator run in SHADOW_ONLY mode. This adds
    # research context without changing the existing execution authority.
    try:
        agentic_research = build_agentic_research(
            parsed,
            market_state=market_state,
            execution_plan=execution_for_context if "execution_for_context" in locals() else {},
        )
        parsed.setdefault("raw_series", {})["agentic_research"] = agentic_research
        print(
            "    agentic research: signals={} scenarios={} decision={} mode={}".format(
                agentic_research["summary"]["signal_count"],
                agentic_research["summary"]["scenario_count"],
                agentic_research["summary"]["decision"],
                agentic_research["mode"],
            )
        )
    except Exception as e:
        parsed.setdefault("raw_series", {})["agentic_research"] = {
            "version": "agentic-research-v1",
            "mode": "SHADOW_ONLY",
            "status": "ERROR",
            "error": type(e).__name__,
        }
        print(f"⚠️  Agentic research harness failed (analysis continues): {e}", file=sys.stderr)

    print("[6/9] Running local supaBOT-compatible analyst core → Gemini...")
    try:
        ai_result = analyze(parsed, history=hist_context)
        if not isinstance(ai_result, dict):
            raise TypeError(f"analyze() returned {type(ai_result).__name__}, expected dict")
    except Exception as e:
        # กันไว้อีกชั้น เผื่อ analyze.py มี unexpected error ที่ไม่ใช่ RequestException
        # (เช่น bug ใหม่ในอนาคต) — ไม่ให้ข้อมูลที่ scrape มาดีๆ เสียทิ้งทั้งรอบ
        print(f"⚠️  Unexpected error in analyze() (continuing to save raw data): {e}", file=sys.stderr)
        ai_result = {"error": f"Unexpected exception: {e}"}

    if "error" in ai_result:
        print(f"⚠️  AI analysis had an issue: {ai_result['error']}")
    else:
        print(f"    market_overview: {ai_result.get('market_overview', '')[:80]}...")

    # Expose the deterministic point-in-time time series to every downstream
    # renderer/validator without letting the LLM mutate its source values.
    ai_result["time_series"] = (parsed.get("raw_series") or {}).get("time_series") or {}

    ai_failed = "error" in ai_result
    if ai_failed:
        # LLM failure must degrade analyst quality, not collapse the market read into a raw data dump.
        from src.deterministic_analyst import build_deterministic_fallback
        ai_result = build_deterministic_fallback(
            parsed, hist_context, error=str(ai_result.get("error") or "LLM_UNAVAILABLE")
        )
        print("    ⚠️ ใช้ deterministic analyst fallback: conditional roadmap preserved")

    # Hard post-processing boundary: the LLM may narrate, but it cannot
    # replace deterministic CFD levels, history coverage, or the requirement
    # to emit a conditional trade roadmap.
    try:
        ai_result = normalize_analyst_output(parsed, hist_context, ai_result)
    except Exception as e:
        # Normalization is a safety boundary. If a future regression breaks it,
        # keep the deterministic/LLM result but force degraded, conditional
        # semantics instead of terminating a valid scrape.
        from src.deterministic_analyst import build_deterministic_fallback
        try:
            ai_result = build_deterministic_fallback(
                parsed,
                hist_context,
                error=f"NORMALIZER_EXCEPTION: {type(e).__name__}: {e}",
            )
        except Exception:
            ai_result = {
                "analysis_status": "DEGRADED",
                "bias": "WAIT",
                "market_overview": "ข้อมูลตลาดถูกเก็บแล้ว แต่ชั้นสรุปผลมีข้อผิดพลาด จึงงดตีความทิศทาง",
                "trade_plan": {
                    "status": "NO_TRADE",
                    "direction": "WAIT",
                    "market_condition": "DEGRADED",
                },
                "data_limitations": [
                    f"ANALYST_NORMALIZER_EXCEPTION: {type(e).__name__}",
                ],
            }
        ai_result["normalization_status"] = "DEGRADED"
        ai_result["normalization_error"] = type(e).__name__
        print(
            f"⚠️  Analyst normalization failed; forcing degraded output: {e}",
            file=sys.stderr,
        )

    # Final deterministic analyst audit: verify the text/trade plan is coherent
    # with the same canonical levels and psychology packet used by the charts.
    try:
        analysis_audit = audit_analysis(parsed, ai_result)
        parsed.setdefault("raw_series", {})["analysis_audit"] = analysis_audit
        ai_result["analysis_audit"] = analysis_audit
        ai_result = downgrade_execution_on_audit_failure(ai_result, analysis_audit)
        print(
            "    analysis audit: status={} issues={} warnings={}".format(
                analysis_audit.get("status"),
                len(analysis_audit.get("issues") or []),
                len(analysis_audit.get("warnings") or []),
            )
        )
        if analysis_audit.get("issues"):
            print(
                "    🛑 analysis consistency issues: "
                + ", ".join(analysis_audit.get("issues") or []),
                file=sys.stderr,
            )
        if analysis_audit.get("warnings"):
            print(
                "    🟡 analysis consistency warnings: "
                + ", ".join(analysis_audit.get("warnings") or [])
            )
    except Exception as e:
        # The audit is a safety layer; failure to audit must not mutate the
        # market evidence or silently grant execution authority.
        parsed.setdefault("raw_series", {})["analysis_audit"] = {
            "version": "analysis-audit-v1",
            "status": "ERROR",
            "severity": "CRITICAL",
            "issues": ["ANALYSIS_AUDIT_EXCEPTION"],
            "warnings": [],
            "error": type(e).__name__,
        }
        print(f"⚠️  Analysis audit failed (execution will remain conditional): {e}", file=sys.stderr)

    # Last-mile Twelve Data refresh: only request a live quote while the spot session is OPEN.
    # A closed/close-only market must not turn its normal last-known price into a feed incident.
    final_spot_market_status = market_status(
        datetime.now(timezone.utc), "EXNESS_XAUUSD"
    )
    if final_spot_market_status != "OPEN":
        from src.live_price_refresh import _block_new_entries
        from src.data_clock import apply_data_clock
        apply_data_clock(parsed)
        reason = "MARKET_CLOSED" if final_spot_market_status == "CLOSED" else "MARKET_CLOSE_ONLY"
        _block_new_entries(ai_result, reason)
        price_refresh = {
            "status": "CLOSED_LAST_KNOWN" if final_spot_market_status == "CLOSED" else "CLOSE_ONLY",
            "age_seconds": parsed.get("price_age_seconds"),
            "new_entries_allowed": False,
            "reason": reason,
        }
        parsed.setdefault("raw_series", {})["late_price_refresh"] = {
            "version": "delivery-price-v2",
            **price_refresh,
        }
        print(
            f"    ⏸️ Final price refresh skipped: market status={final_spot_market_status}; "
            "new entries blocked",
            flush=True,
        )
    else:
        try:
            price_refresh = refresh_delivery_price(parsed, ai_result, max_age_seconds=120)
            from src.data_clock import apply_data_clock
            apply_data_clock(parsed)
            print(
                "    [latency] canonical Twelve Data price status={} price={} age={}s move={} "
                "new_entries_allowed={}".format(
                    price_refresh.get("status"),
                    parsed.get("market_price"),
                    price_refresh.get("age_seconds", "UNKNOWN"),
                    price_refresh.get("move_points", "UNKNOWN"),
                    price_refresh.get("new_entries_allowed"),
                ),
                flush=True,
            )
        except Exception as price_refresh_error:
            # Never keep or promote a stale prior-close quote into an entry.
            from src.live_price_refresh import _block_new_entries
            _block_new_entries(ai_result, "PRICE_REFRESH_UNAVAILABLE")
            parsed.setdefault("raw_series", {})["late_price_refresh"] = {
                "version": "delivery-price-v1",
                "status": "FAILED",
                "reason": "PRICE_REFRESH_UNAVAILABLE",
                "error": type(price_refresh_error).__name__,
            }
            print(
                f"🟠 Last-mile price refresh failed; new entries blocked: {price_refresh_error}",
                file=sys.stderr,
            )

    # Re-run the authoritative gate against the exact final delivery snapshot.
    # The early analysis-time gate cannot authorize a later, different snapshot.
    try:
        from src.runtime_guard import audit_runtime_payload
        from src.data_health import build_data_health
        from src.live_price_refresh import _block_new_entries
        final_runtime_quality = audit_runtime_payload(parsed)
        raw = parsed.setdefault("raw_series", {})
        raw["runtime_quality"] = final_runtime_quality
        ai_result["runtime_quality"] = final_runtime_quality
        market_state = raw.setdefault("market_state", {})
        market_state["runtime_quality"] = final_runtime_quality
        market_state["data_health"] = build_data_health(parsed)
        if not final_runtime_quality.get("new_entries_allowed", False):
            issues = final_runtime_quality.get("issues") or []
            if final_runtime_quality.get("market_status") == "CLOSED":
                reason = "MARKET_CLOSED"
            elif final_runtime_quality.get("market_status") == "CLOSE_ONLY":
                reason = "MARKET_CLOSE_ONLY"
            elif final_runtime_quality.get("market_price_status") == "REOPENING_PENDING":
                reason = "PRICE_REOPENING_PENDING"
            elif final_runtime_quality.get("market_price_status") == "STALE_MARKET_OPEN":
                reason = "TWELVEDATA_PRICE_STALE"
            elif any("PRICE" in item for item in issues):
                reason = "PRICE_REFRESH_UNAVAILABLE"
            else:
                reason = "TWELVEDATA_OHLC_UNAVAILABLE"
            _block_new_entries(ai_result, reason)
            print("    🛑 Final Twelve Data gate blocked new entries: " + ", ".join(issues), file=sys.stderr)
    except Exception as final_gate_error:
        from src.live_price_refresh import _block_new_entries
        _block_new_entries(ai_result, "PRICE_REFRESH_UNAVAILABLE")
        parsed.setdefault("raw_series", {})["runtime_quality"] = {
            "version": "runtime-quality-v2", "status": "BLOCKED",
            "delivery_allowed": False, "new_entries_allowed": False,
            "issues": ["FINAL_RUNTIME_GUARD_EXCEPTION"], "warnings": [type(final_gate_error).__name__],
        }
        print(f"🛑 Final delivery gate failed closed: {final_gate_error}", file=sys.stderr)

    # Canonical delivery contract: after normalization/audit and live quote refresh,
    # freeze the exact execution plan consumed by every customer renderer and chart.
    canonical_execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    if not canonical_execution and "execution_for_context" in locals():
        canonical_execution = execution_for_context
    parsed.setdefault("raw_series", {})["canonical_execution_plan"] = canonical_execution
    if canonical_execution:
        ai_result.setdefault("trade_plan", {})["execution_plan"] = canonical_execution

    # Red-team gate. It runs before the plan is journalled or made active, and
    # checks the price feed first so DATA_FEED_SUSPECT can actually fire.
    try:
        if is_market_open(datetime.now(timezone.utc), "GOLD_COMPOSITE"):
            parsed.setdefault("raw_series", {})["data_hygiene"] = inspect_ohlcv(
                (parsed.get("technical_context") or {}).get("ohlcv")
            )
        mode = os.environ.get("RED_TEAM_MODE", "shadow").strip().lower()
        actions = enforce_red_team(
            ai_result, red_team(parsed, ai_result, now=datetime.now(timezone.utc)), mode=mode
        )
        if actions:
            print(f"    [red-team:{mode}] {' '.join(actions)}", flush=True)
        if canonical_execution:
            canonical_execution = ai_result["trade_plan"]["execution_plan"]
            parsed["raw_series"]["canonical_execution_plan"] = canonical_execution
    except Exception as e:  # the gate must not stop delivery
        print(f"⚠️  red-team gate skipped: {type(e).__name__}: {e}", file=sys.stderr)

    # Freeze the generated candidate set before the active lifecycle can replace
    # customer-facing plans with an existing trade's management state.
    signal_generation_ai = {
        **ai_result,
        "trade_plan": {
            **(ai_result.get("trade_plan") or {}),
            "execution_plan": to_json_safe(canonical_execution),
        },
    }

    # Stateful active-order gate: once a pending plan is filled, lock its
    # original Entry/SL/TP geometry and publish management updates instead of
    # replacing it with a fresh PENDING scenario every 15 minutes.
    try:
        active_trade_state = sync_active_trade_plan(
            get_client(),
            parsed,
            canonical_execution,
        )
    except Exception as e:
        active_trade_state = None
        print(f"⚠️  Active trade state sync unavailable; live path continues: {e}", file=sys.stderr)

    # Mirror the lifecycle state into a human/machine-readable Git ledger.
    # The workflow commits these files with [skip ci] after the live run.
    try:
        sync_trade_ledger(
            active_trade_state,
            parsed,
            statistics=(active_trade_state or {}).get("stats") if isinstance(active_trade_state, dict) else None,
        )
    except Exception as e:
        print(f"⚠️  Git trade ledger sync unavailable: {e}", file=sys.stderr)

    if active_trade_state:
        parsed.setdefault("raw_series", {})["active_trade_state"] = active_trade_state
        canonical_execution = apply_active_trade_state(
            canonical_execution,
            active_trade_state,
        )
        parsed["raw_series"]["canonical_execution_plan"] = canonical_execution
        ai_result.setdefault("trade_plan", {})["execution_plan"] = canonical_execution
        print(
            "    active trade: state={} plan={} R={}".format(
                active_trade_state.get("status"),
                active_trade_state.get("plan_id"),
                active_trade_state.get("unrealized_r"),
            )
        )

    # Persist the Analyst Companion thesis independently of the executable
    # plan, so a refreshed heartbeat does not create a new trade ticket.
    if os.environ.get("OI_EDGE_SHADOW", "1") == "1":
        try:
            shadow = build_shadow_context(parsed, ai_result)
            parsed.setdefault("raw_series", {})["edge_shadow"] = shadow
            print("    [edge-shadow] " + json.dumps(shadow, ensure_ascii=False, default=str), flush=True)
        except Exception as e:  # research context must never stop delivery
            print(f"⚠️  edge shadow skipped: {type(e).__name__}: {e}\\n{traceback.format_exc()}", file=sys.stderr)

    try:
        thesis_memory = persist_thesis_memory(get_client(), parsed, ai_result)
        parsed.setdefault("raw_series", {})["thesis_memory"] = thesis_memory
        print(
            "    thesis memory: key={} event={} heartbeat={}".format(
                thesis_memory.get("thesis_key"),
                thesis_memory.get("event_type"),
                thesis_memory.get("heartbeat_count"),
            )
        )
    except Exception as thesis_error:
        print(f"⚠️  Analyst thesis memory unavailable; live path continues: {thesis_error}", file=sys.stderr)

    # Compact Git quant archive: structured evidence only, never PNG images.
    try:
        # GitHub stores non-OI evidence only. Full OI/options snapshots remain in Supabase.
        archive_analysis_snapshot(parsed, ai_result)
        archive_trade_plan(
            parsed,
            canonical_execution,
            active_trade_state=active_trade_state,
        )
    except Exception as archive_error:
        print(f"⚠️  Git quant archive unavailable: {archive_error}", file=sys.stderr)

    # Customer charts are rendered only after normalization/audit so they read
    # exactly the same execution plan that Telegram and Discord will publish.
    # Lock OI SD before chart rendering for stable evidence across heartbeats.
    try:
        sd_lock = build_oi_sd_lock(parsed)
        if sd_lock:
            parsed.setdefault("raw_series", {}).setdefault("market_story_chart", {})["oi_sd_lock"] = sd_lock
            print(
                "    OI SD lock: {} contract={} locked_at={}".format(
                    sd_lock.get("status", "UNKNOWN"),
                    sd_lock.get("contract", "UNKNOWN"),
                    sd_lock.get("locked_at", "UNKNOWN"),
                )
            )
    except Exception as e:
        print(f"⚠️  OI SD lock failed; chart will use live SD fallback: {e}", file=sys.stderr)

    _sync_live_candles(parsed)
    try:
        # Closed markets repeat prices by design, so only check while open.
        if is_market_open(datetime.now(timezone.utc), "GOLD_COMPOSITE"):
            hygiene = inspect_ohlcv((parsed.get("technical_context") or {}).get("ohlcv"))
            parsed.setdefault("raw_series", {})["data_hygiene"] = hygiene
            if hygiene:
                print("⚠️  [data-hygiene] " + json.dumps(hygiene), file=sys.stderr, flush=True)
    except Exception as e:  # a detector must never stop delivery
        print(f"⚠️  data hygiene check skipped: {type(e).__name__}", file=sys.stderr)
    # Canonical OHLC persistence is performed once to public.market_bars after delivery.


    market_story_bytes, m15_renderer = _render_market_story_with_fallback(
        parsed, "m15", ai_result=ai_result
    )
    market_story_h1_bytes, h1_renderer = _render_market_story_with_fallback(
        parsed, "h1", ai_result=ai_result
    )
    smc_chart_bytes: bytes | None = None
    try:
        smc_chart_bytes = render_smc_chart(parsed, timeframe="m15")
        print("    ✅ Image #6 rendered: SMC / Price Action Structure")
    except Exception as e:
        print(f"    ⚠️ Image #6 unavailable: {type(e).__name__}: {e}", file=sys.stderr)
    if market_story_bytes:
        print(
            f"    ✅ Image #4 rendered: M15 Price Journey + OI Positioning [{m15_renderer}]"
        )
    else:
        print(
            "    ⚠️ Image #4 unavailable after TV chart + fallback renderers",
            file=sys.stderr,
        )
    if market_story_h1_bytes:
        print(
            f"    ✅ Image #5 rendered: H1 Context + OI Positioning [{h1_renderer}]"
        )
    else:
        print("    ℹ️ Image #5 unavailable; M15 image is unaffected", file=sys.stderr)

    try:
        runtime_quality = audit_runtime_payload(parsed)
    except Exception as e:
        # Fail closed when the quality gate itself breaks: raw data can still
        # be persisted, but customer delivery must not receive an unverified state.
        runtime_quality = {
            "version": "runtime-quality-v1",
            "status": "BLOCKED",
            "delivery_allowed": False,
            "age_minutes": None,
            "max_age_minutes": 45.0,
            "critical_fields": {},
            "issues": ["RUNTIME_GUARD_EXCEPTION"],
            "warnings": [type(e).__name__],
            "error": type(e).__name__,
        }
        print(
            f"🛑 Runtime quality guard failed; customer delivery blocked safely: {e}",
            file=sys.stderr,
        )
    parsed.setdefault("raw_series", {})["runtime_quality"] = runtime_quality
    ai_result["runtime_quality"] = runtime_quality
    if runtime_quality.get("status") == "BLOCKED":
        print(
            "    🛑 Customer delivery blocked by runtime quality gate: "
            + ", ".join(runtime_quality.get("issues") or []),
            file=sys.stderr,
        )
    else:
        warnings = runtime_quality.get("warnings") or []
        if warnings:
            print("    🟡 Runtime quality warnings: " + ", ".join(warnings))
        else:
            print("    ✅ Runtime quality gate: PASS")
    # Refresh the research harness after the runtime gate so the evaluator
    # sees the same delivery-quality boundary as customer output. Still shadow-only.
    try:
        agentic_research = build_agentic_research(
            parsed,
            market_state=market_state,
            execution_plan=execution_for_context if "execution_for_context" in locals() else {},
            runtime_quality=runtime_quality,
        )
        parsed.setdefault("raw_series", {})["agentic_research"] = agentic_research
        ai_result["agentic_research"] = {
            "version": agentic_research.get("version"),
            "mode": agentic_research.get("mode"),
            "summary": agentic_research.get("summary"),
            "evaluator": agentic_research.get("evaluator"),
            "routing": agentic_research.get("routing"),
        }
    except Exception as e:
        print(f"⚠️  Agentic research refresh failed (customer narrative continues): {e}", file=sys.stderr)

    # Flow context is deterministic source-of-truth for customer narrative.
    # Never let the LLM silently replace the observed path/nodes.
    flow_context = (parsed.get("raw_series") or {}).get("market_flow") or {}
    if flow_context.get("status") == "VALID":
        ai_result["market_flow"] = {
            "version": flow_context.get("version"),
            "read": flow_context.get("market_read"),
            "flow": flow_context.get("flow_read"),
        }
        ai_result["structural_path"] = flow_context.get("path") or {}
        ai_result["price_memory"] = flow_context.get("price_memory") or {}
        ai_result["structural_nodes"] = flow_context.get("nodes") or []
    # Expose the same deterministic thesis to all renderers/persistence.
    # It is explanatory context only; execution authority remains in trade_plan.
    ai_result["market_thesis"] = (parsed.get("raw_series") or {}).get("market_state", {}).get("thesis") or {}
    ai_result["expiry_intelligence"] = (parsed.get("raw_series") or {}).get("expiry_intelligence") or {}

    print(
        f"    analyst guardrails: status={ai_result.get('analysis_status')} "
        f"trade_plan={((ai_result.get('trade_plan') or {}).get('status') or 'UNKNOWN')} "
        f"direction={((ai_result.get('trade_plan') or {}).get('direction') or 'UNKNOWN')}"
    )

    # Supabase persistence is intentionally deferred until after Telegram/LINE delivery.
    # All live customer output below uses in-memory bytes/context only.

    # Separate customer-content approval from emergency transport. A blocked
    # customer bundle must never silence the owner/admin diagnostic path.
    delivery_enabled = bool(policy.notify and runtime_quality.get("delivery_allowed", True))
    if delivery_enabled and _skip_closed_market(datetime.now(timezone.utc)):
        print("⏸️ Gold market closed (weekend/holiday/break) — no customer analysis this cycle")
        delivery_enabled = False
    if delivery_enabled:
        try:
            from src.bias_journal import update_journal
            parsed.setdefault("raw_series", {})["desk_journal"] = update_journal(
                get_client(), parsed, build_decision_object(parsed, ai_result)
            )
        except Exception as e:
            # Missing table or a DB outage must never stop delivery.
            print(f"🟠 Bias journal unavailable: {type(e).__name__}", file=sys.stderr)
    emergency_delivery_enabled = bool(policy.notify and _emergency_delivery_enabled())
    registry_available = False
    chat_ids: list[str] = []
    if delivery_enabled:
        print("[7/9] Sending to Telegram...")
        # Customer delivery is authorization-driven. Do not bypass the registry
        # when Supabase is unavailable: a DB outage must never become an implicit
        # customer access grant.
        try:
            chat_ids = clean_chat_ids(get_active_chat_ids())
            registry_available = True
            try:
                save_authorized_chat_ids(chat_ids)
            except Exception as cache_error:
                print(
                    f"    🟠 Telegram recipient cache save skipped: {cache_error}",
                    file=sys.stderr,
                )
        except Exception as e:
            cached_ids = load_cached_chat_ids()
            configured_ids = clean_chat_ids(
                str(os.environ.get("OI_ACTIVE_TELEGRAM_CHAT_IDS") or "").split(",")
            )
            chat_ids = clean_chat_ids(cached_ids + configured_ids)
            print(
                f"    🟠 Telegram authorization registry unavailable; using last-known authorized recipients: {e}",
                file=sys.stderr,
            )
    else:
        print("[7/9] Customer delivery disabled by run policy/runtime quality gate")
        if (
            emergency_delivery_enabled
            and str(runtime_quality.get("status") or "").upper() == "BLOCKED"
        ):
            _send_runtime_degraded_alert(
                parsed,
                runtime_quality,
                audit_sink=pending_delivery_events,
            )

    if chat_ids:
        print(
            f"    ผู้รับ Telegram: {len(chat_ids)} คน"
            + (" (registry)" if registry_available else " (degraded cache/config)")
        )
    else:
        print(
            "    ❌ Customer delivery blocked: no authorized Telegram recipients",
            file=sys.stderr,
        )

    # Lifecycle events are durable, material plan changes. Deliver them from
    # the canonical plan identity, independently of the analyst-bundle
    # cooldown, and let the outbox deduplicate per recipient/event.
    lifecycle_event = (active_trade_state or {}).get("lifecycle_event") or {}
    lifecycle_event_key = str(lifecycle_event.get("event_key") or "").strip()
    if delivery_enabled and chat_ids and lifecycle_event_key:
        lifecycle_plan_id = str(
            (active_trade_state or {}).get("plan_id")
            or lifecycle_event.get("plan_id")
            or "unknown"
        )
        lifecycle_event_id = f"plan-lifecycle:{lifecycle_plan_id}:{lifecycle_event_key}"
        try:
            lifecycle_text = render_telegram_lifecycle_update(active_trade_state or {})
            lifecycle_sent = _send_telegram_event_with_outbox(
                lifecycle_text,
                chat_ids=chat_ids,
                event_id=lifecycle_event_id,
                phase="PLAN_LIFECYCLE",
                source="telegram_plan_lifecycle",
                audit_sink=pending_delivery_events,
            )
            print(f"✅ Lifecycle Telegram update delivered to {len(lifecycle_sent)} recipient(s)")
        except Exception as lifecycle_error:
            print(
                f"⚠️  Telegram lifecycle update failed; will retry from outbox: {lifecycle_error}",
                file=sys.stderr,
            )

    # Active-plan transitions are immediate on LINE too. This uses LINE's own
    # recipient-scoped outbox claims and is independent of the analyst cooldown.
    if (
        delivery_enabled
        and lifecycle_event_key
        and os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")
    ):
        try:
            lifecycle_line_ids = sorted({str(value).strip() for value in get_active_line_user_ids() if str(value).strip()})
            if lifecycle_line_ids:
                line_lifecycle_sent = _send_line_plan_lifecycle_with_outbox(
                    active_trade_state or {},
                    recipient_ids=lifecycle_line_ids,
                    audit_sink=pending_delivery_events,
                )
                print(
                    f"✅ Lifecycle LINE update delivered to {len(line_lifecycle_sent)} recipient(s)"
                )
        except Exception as line_lifecycle_error:
            print(
                f"⚠️  LINE lifecycle update failed; will retry from outbox: "
                f"{type(line_lifecycle_error).__name__}",
                file=sys.stderr,
            )

    if delivery_enabled and chat_ids and daily_news_brief:
        brief_kind, brief_text = daily_news_brief
        try:
            telegram.send_news(
                brief_text,
                chat_ids=chat_ids,
                audit_callback=_make_delivery_audit(
                    f"{parsed.get('observed_at') or parsed.get('retrieved_at') or 'unknown'}:news-daily:{brief_kind}",
                    "telegram_news_daily",
                    sink=pending_delivery_events,
                ),
            )
            mark_sent(brief_kind, datetime.fromisoformat(
                str(parsed.get("observed_at") or parsed.get("retrieved_at")).replace("Z", "+00:00")
            ))
            print(f"✅ Sent {brief_kind.upper()} NEWS BOARD to Telegram")
        except Exception as e:
            print(f"⚠️  Telegram {brief_kind.upper()} NEWS BOARD failed; will retry next heartbeat: {e}", file=sys.stderr)

    if delivery_enabled and policy.mode == "daily_plan" and chat_ids:
        try:
            as_of = parsed.get("observed_at") or parsed.get("retrieved_at")
            daily_plan = build_daily_market_plan(
                parsed,
                ai_result,
                parsed.get("news_context") or [],
                now=datetime.fromisoformat(str(as_of).replace("Z", "+00:00")) if as_of else None,
            )
            daily_text = format_daily_market_plan(daily_plan)
            telegram.send_news(
                daily_text,
                chat_ids=chat_ids,
                audit_callback=_make_delivery_audit(
                    f"{as_of or 'unknown'}:daily",
                    "telegram_daily",
                    sink=pending_delivery_events,
                ),
            )
            print("✅ Sent DAILY MARKET PLAN to Telegram")
        except Exception as e:
            print(f"⚠️  Telegram DAILY MARKET PLAN failed: {e}", file=sys.stderr)

    try:
        cooldown_minutes = max(
            0,
            int(os.environ.get("OI_BOT_NOTIFICATION_COOLDOWN_MINUTES", "50")),
        )
    except (TypeError, ValueError):
        cooldown_minutes = 50
        print(
            "🟠 Invalid OI_BOT_NOTIFICATION_COOLDOWN_MINUTES; using 50 minutes",
            file=sys.stderr,
        )
    force_notify = os.environ.get("OI_BOT_FORCE_NOTIFY", "").strip().lower() in {"1", "true", "yes"}

    if delivery_enabled and policy.mode != "daily_plan":
        try:
            eligible_chat_ids, skipped_recipients = _filter_telegram_recipients(
                chat_ids,
                cooldown_minutes,
                force_notify=force_notify,
                can_notify_fn=can_notify,
            )
            for cid, remaining in skipped_recipients:
                print(
                    f"    ⏭️ Telegram recipient {cid} cooldown active — "
                    f"skip for ~{(remaining or 0) / 60:.1f} min."
                )
        except Exception as e:
            # Cooldown state is advisory. We already have an authorized recipient
            # set, so a Supabase/read outage must not become a Telegram outage.
            # The next successful cycle will rebuild cooldown state.
            eligible_chat_ids = list(chat_ids)
            print(
                f"🟠 Telegram cooldown state unavailable; fail-open for already-authorized recipients: {e}",
                file=sys.stderr,
            )

        if eligible_chat_ids:
            try:
                telegram.send(
                    parsed,
                    ai_result,
                    screenshot_url=screenshot_url,
                    gamma_table_url=gamma_table_url,
                    gamma_table_full_url=gamma_table_full_url,
                    screenshot_bytes=screenshot_bytes,
                    gamma_table_bytes=gamma_table_bytes,
                    gamma_table_full_bytes=gamma_table_full_bytes,
                    market_story_bytes=market_story_bytes,
                    market_story_h1_bytes=market_story_h1_bytes,
                    smc_chart_bytes=smc_chart_bytes,
                    chat_ids=eligible_chat_ids,
                    audit_callback=_make_delivery_audit(
                        parsed.get("observed_at") or parsed.get("retrieved_at") or "unknown",
                        "telegram",
                        sink=pending_delivery_events,
                    ),
                    recipient_success_callback=lambda cid: pending_notified["telegram"].add(cid),
                    include_news=False,
                )
                print("✅ Sent to Telegram (recipient-scoped cooldown)")
            except Exception as e:
                print(f"⚠️  Telegram send failed (data still saved to Supabase): {e}", file=sys.stderr)
        else:
            print("⏭️ No Telegram recipients eligible for this analyst cycle")
    else:
        print("⏭️ Standard analyst bundle skipped for daily_plan mode")

    # Card 3 is an independent, trigger-gated customer delivery. Its durable
    # identity is the canonical set of underlying news events, not the runtime
    # heartbeat; one recipient can receive this phase only once.
    if delivery_enabled and chat_ids and customer_news_alert_actions:
        customer_news_card_recipients: set[str] = set()
        customer_event_ids = sorted({
            str(
                action.get("canonical_event_id")
                or action.get("event_key")
                or action.get("external_id")
                or action.get("headline")
                or ""
            )
            for action in customer_news_alert_actions
        })
        customer_event_id = "customer-news:" + hashlib.sha256(
            "|".join(customer_event_ids).encode("utf-8")
        ).hexdigest()[:32]
        card_claims, _card_skipped = _claim_delivery_targets(
            channel="telegram",
            recipient_ids=chat_ids,
            event_id=customer_event_id,
            phase="CUSTOMER_NEWS_CARD",
            payload={"event_ids": customer_event_ids},
        )
        if card_claims:
            card_audit = _make_outbox_delivery_audit(
                channel="telegram",
                event_id=customer_event_id,
                phase="CUSTOMER_NEWS_CARD",
                claims=card_claims,
                source="telegram_news_card",
                sink=pending_delivery_events,
            )
            try:
                telegram.send_customer_news_card(
                    parsed,
                    ai_result,
                    chat_ids=list(card_claims),
                    audit_callback=card_audit,
                    recipient_success_callback=lambda cid: customer_news_card_recipients.add(cid),
                )
            except Exception as exc:
                _release_unfinalized_delivery_claims(
                    channel="telegram",
                    event_id=customer_event_id,
                    phase="CUSTOMER_NEWS_CARD",
                    claims=card_claims,
                    finalized=card_audit.finalized_recipients,
                    error=type(exc).__name__,
                )
                print(
                    f"⚠️  Telegram MACRO & NEWS card failed: {type(exc).__name__}",
                    file=sys.stderr,
                )
            if customer_news_card_recipients:
                for action in customer_news_alert_actions:
                    remember_sent_event(action, sent_news_event_keys, when=detected_at)
                    try:
                        if not mark_market_news_stage(action):
                            print(
                                f"⚠️  market_news stage claim returned false for "
                                f"{action.get('headline') or action.get('external_id')}",
                                file=sys.stderr,
                            )
                    except Exception as stage_error:
                        print(
                            f"⚠️  market_news stage mark failed after customer-news delivery: "
                            f"{type(stage_error).__name__}",
                            file=sys.stderr,
                        )
            print(
                f"✅ MACRO & NEWS ANALYSIS card: "
                f"recipients={len(customer_news_card_recipients)} / claimed={len(card_claims)}"
            )
        else:
            print("⏭️ MACRO & NEWS ANALYSIS card held: no durable outbox claims", flush=True)

    # Regular headline announcements and scheduled lifecycle phases use a
    # durable per-channel/per-recipient claim. A recipient is contacted only
    # after its exact event/phase claim has been acquired.
    if delivery_enabled and chat_ids and new_news_rows:
        news_text = format_news_announcement(new_news_rows, limit=3)
        announcement_ids = sorted({
            str(row.get("external_id") or row.get("news_id") or row.get("headline") or "")
            for row in new_news_rows
            if isinstance(row, dict)
        })
        batch_digest = hashlib.sha256(
            "|".join(announcement_ids).encode("utf-8")
        ).hexdigest()[:32]
        announcement_event_id = f"news-batch:{batch_digest}"
        telegram_sent = _send_telegram_event_with_outbox(
            news_text,
            chat_ids=chat_ids,
            event_id=announcement_event_id,
            phase="NEW_ANNOUNCEMENT",
            source="telegram_news",
            audit_sink=pending_delivery_events,
        )
        print(
            f"✅ NEWS ANNOUNCEMENT Telegram delivered to {len(telegram_sent)} "
            f"recipient(s) after outbox claim"
            if telegram_sent
            else "⏭️ NEWS ANNOUNCEMENT Telegram held: no durable recipient claims",
            flush=True,
        )

        if os.environ.get("LINE_CHANNEL_ACCESS_TOKEN"):
            try:
                line_user_ids = get_active_line_user_ids()
            except Exception as e:
                print(f"❌ LINE authorization registry unavailable for news: {type(e).__name__}", file=sys.stderr)
                line_user_ids = []
            public_broadcast = os.environ.get("OI_LINE_PUBLIC_BROADCAST", "0").strip().lower() in {"1", "true", "yes", "on"}
            line_sent = _send_line_event_with_outbox(
                news_text,
                recipient_ids=line_user_ids,
                event_id=announcement_event_id,
                phase="NEW_ANNOUNCEMENT",
                source="line_news",
                audit_sink=pending_delivery_events,
            )
            print(
                f"✅ NEWS ANNOUNCEMENT LINE delivered to {len(line_sent)} "
                f"recipient(s) after outbox claim"
                if line_sent
                else "⏭️ NEWS ANNOUNCEMENT LINE held: no durable recipient claims",
                flush=True,
            )
            # Public broadcast has no per-recipient callback/audit contract.
            # Do not bypass the outbox by broadcasting to an anonymous audience.
            if public_broadcast and not line_user_ids:
                print(
                    "⏭️ LINE public broadcast held: recipient-scoped outbox identity is required",
                    file=sys.stderr,
                )

    event_actions = ((parsed.get("raw_series") or {}).get("news_event") or {}).get("alert_actions") or []
    if delivery_enabled and chat_ids and event_actions:
        print(f"[8.5/9] Sending {len(event_actions)} NEWS EVENT lifecycle alert(s)...")
        for action in event_actions:
            event_phase = str(action.get("event_phase") or "NEWS").upper()
            canonical_id = str(
                action.get("canonical_event_id")
                or action.get("event_key")
                or action.get("external_id")
                or "event"
            ).strip()
            event_text = format_news_event_alert(action, parsed)
            telegram_sent = _send_telegram_event_with_outbox(
                event_text,
                chat_ids=chat_ids,
                event_id=canonical_id,
                phase=event_phase,
                source="telegram_news_event",
                audit_sink=pending_delivery_events,
            )
            delivered_any = bool(telegram_sent)

            if os.environ.get("LINE_CHANNEL_ACCESS_TOKEN"):
                try:
                    line_user_ids = get_active_line_user_ids()
                except Exception as e:
                    print(
                        f"❌ LINE authorization registry unavailable for event news: {type(e).__name__}",
                        file=sys.stderr,
                    )
                    line_user_ids = []
                line_sent = _send_line_event_with_outbox(
                    event_text,
                    recipient_ids=line_user_ids,
                    event_id=canonical_id,
                    phase=event_phase,
                    source="line_news_event",
                    audit_sink=pending_delivery_events,
                )
                delivered_any = delivered_any or bool(line_sent)

            if delivered_any:
                remember_sent_event(action, sent_news_event_keys)
                try:
                    if not mark_market_news_stage(action):
                        print(
                            f"⚠️  market_news stage mark returned false for "
                            f"{action.get('headline') or action.get('external_id')}",
                            file=sys.stderr,
                        )
                except Exception as stage_error:
                    print(
                        f"⚠️  market_news stage mark failed after customer-news delivery: "
                        f"{type(stage_error).__name__}",
                        file=sys.stderr,
                    )

    # Discord shares the data heartbeat, not Telegram's report cadence:
    # session opens are time-gated; news requires CRITICAL severity; structure
    # alerts require a material market-state transition.
    if delivery_enabled:
        try:
            discord.send_event_updates(
                parsed,
                ai_result,
                event_actions=event_actions,
                images=[
                    ("01_gamma.png", gamma_table_bytes),
                    ("02_gamma_full.png", gamma_table_full_bytes),
                    ("03_oi_source.png", screenshot_bytes),
                    ("04_market_story_m15.png", market_story_bytes),
                    ("05_chart_h1.png", market_story_h1_bytes),
                    ("06_smc_structure.png", smc_chart_bytes),
                ],
                lifecycle_state=active_trade_state,
            )
        except Exception as e:
            # Discord is an additional delivery sink; it must never block
            # Telegram, persistence, or the next 15-minute heartbeat.
            print(f"⚠️  Discord delivery wrapper failed: {e}", file=sys.stderr)

    # ------------------------------------------------------------------
    # FINAL NON-BLOCKING PERSISTENCE
    # ------------------------------------------------------------------
    # Market snapshot and research persistence below is best-effort. The
    # recipient-scoped news outbox is intentionally committed before the
    # corresponding customer send so repeated heartbeats cannot double-alert.
    print("[10/10] Persisting run to Supabase (best effort)...")
    import json

    persistence_degraded = False
    snapshot_id = None

    # Archive images only now, after Telegram has already received the bytes.
    if policy.archive_images:
        if gamma_table_bytes:
            try:
                uploaded_gamma = upload_screenshot(
                    gamma_table_bytes,
                    contract=f"{parsed.get('contract')}_GAMMA_COMPACT",
                )
                if uploaded_gamma:
                    gamma_table_path = uploaded_gamma.get("path")
                    gamma_table_url = uploaded_gamma.get("signed_url")
                print("    ✅ Compact Gamma archive persisted")
            except Exception as e:
                print(f"⚠️  Compact Gamma archive failed: {e}", file=sys.stderr)

        if gamma_table_full_bytes:
            try:
                uploaded_full = upload_screenshot(
                    gamma_table_full_bytes,
                    contract=f"{parsed.get('contract')}_GAMMA_FULL",
                )
                if uploaded_full:
                    gamma_table_full_path = uploaded_full.get("path")
                    gamma_table_full_url = uploaded_full.get("signed_url")
                print("    ✅ Full Gamma archive persisted")
            except Exception as e:
                print(f"⚠️  Full Gamma archive failed: {e}", file=sys.stderr)

        if screenshot_bytes:
            try:
                uploaded = upload_screenshot(screenshot_bytes, contract=parsed.get("contract"))
                if uploaded:
                    screenshot_path = uploaded.get("path")
                    screenshot_url = uploaded.get("signed_url")
                print("    ✅ Source screenshot archived")
            except Exception as e:
                print(f"⚠️  Source screenshot archive failed: {e}", file=sys.stderr)
    else:
        print("    ⏭️ Image archive disabled")

    # Market bars are also deferred until after delivery.
    if parsed.get("technical_context"):
        try:
            persisted_bars = upsert_market_bars(parsed["technical_context"])
            print(f"    ✅ Twelve Data OHLC persisted: {persisted_bars}")
        except Exception as e:
            print(f"⚠️  OHLC persistence failed: {e}", file=sys.stderr)

    # News ledger is non-critical and is intentionally flushed last.
    try:
        news_dicts = parsed.get("news_context") or []
        if news_dicts:
            changed_rows = insert_news_announcements(news_dicts)
            print(f"    ✅ News ledger persisted rows={len(changed_rows)}")
    except Exception as e:
        print(f"⚠️  News ledger persistence failed: {e}", file=sys.stderr)

    # Main snapshot and all dependent Supabase tables.
    try:
        row = insert_snapshot(
            parsed,
            ai_summary=json.dumps(to_json_safe(ai_result), ensure_ascii=False),
            screenshot_path=screenshot_path,
            screenshot_url=screenshot_url,
            gamma_table_path=gamma_table_path,
            gamma_table_url=gamma_table_url,
            gamma_table_full_path=gamma_table_full_path,
            gamma_table_full_url=gamma_table_full_url,
        )
        snapshot_id = row.get("id")
        print(f"    ✅ Snapshot persisted row_id={snapshot_id}")
    except Exception as e:
        persistence_degraded = True
        row = {}
        print(f"⚠️  Supabase snapshot persistence unavailable: {e}", file=sys.stderr)

    # Research truth is append-only and independent of the one-active-trade lifecycle.
    # This is written before persist_trade_plan_journal applies its active-plan guard.
    try:
        try:
            signal_expiry_hours = max(
                1, int(os.environ.get("OI_PLAN_OUTCOME_HORIZON_HOURS", "4"))
            )
        except (TypeError, ValueError):
            signal_expiry_hours = 4
        signal_count = append_signal_plan_ledger(
            get_client(),
            parsed,
            signal_generation_ai,
            snapshot_id=snapshot_id,
            was_notified=bool(pending_notified.get("telegram") or set()),
            expiry_hours=signal_expiry_hours,
        )
        mark = "✅" if signal_count else "⏭️ "
        print(f"    {mark} Append-only signal ledger persisted: {signal_count}")
        try:
            signals = build_signal_plan_ledger_rows(
                parsed, signal_generation_ai, snapshot_id=snapshot_id, expiry_hours=signal_expiry_hours
            )
            record_forecasts(get_client(), signals)
        except Exception as forecast_error:
            print(f"⚠️  forecast scoring skipped: {type(forecast_error).__name__}", file=sys.stderr)
    except Exception as signal_error:
        print(f"⚠️  Signal ledger persistence failed: {signal_error}", file=sys.stderr)

    if snapshot_id:
        try:
            flow_persisted = persist_flow_intelligence(parsed, ai_result, snapshot_id=snapshot_id)
            print(
                "    ✅ Flow persisted: state={} nodes={} transitions={} event={}".format(
                    flow_persisted.get("state_id"),
                    flow_persisted.get("nodes"),
                    flow_persisted.get("transitions"),
                    flow_persisted.get("event"),
                )
            )
        except Exception as e:
            print(f"⚠️  Flow persistence failed: {e}", file=sys.stderr)

        try:
            journal_count = persist_trade_plan_journal(
                get_client(), parsed, ai_result, snapshot_id=snapshot_id
            )
            print(f"    ✅ Trade plan journal persisted: {journal_count}")
        except Exception as e:
            print(f"⚠️  Trade plan journal persistence failed: {e}", file=sys.stderr)

        try:
            insert_oi_intelligence(parsed, snapshot_id=snapshot_id)
            print("    ✅ Structured OI intelligence persisted")
        except Exception as e:
            print(f"⚠️  Structured OI persistence failed: {e}", file=sys.stderr)

        if policy.persist_chain and parsed.get("expiration_snapshots"):
            try:
                written = insert_multi_expiry_options(parsed, snapshot_id=snapshot_id)
                print(f"    ✅ Option-strike rows persisted: {written}")
            except Exception as e:
                print(f"⚠️  Option-chain persistence failed: {e}", file=sys.stderr)

    try:
        print(f"    news reactions measured={record_news_reactions(get_client())}")
        print(f"    calibration={json.dumps(calibration_report(get_client()))}")
        reviews = (get_client().table("quant_trade_reviews").select("failure_type")
                   .order("reviewed_at", desc=True).limit(50).execute().data or [])
        print(f"    tuning={json.dumps(tuning_advice(reviews))}")
    except Exception as quality_error:
        print(f"⚠️  quality tracking skipped: {type(quality_error).__name__}", file=sys.stderr)

    # Grade the append-only Signal Ledger independently of snapshot persistence.
    # A failed/missing snapshot must not stall forward research for signals already saved.
    # This remains an OHLC trigger proxy, not a broker-fill or net-PnL simulation.
    try:
        try:
            outcome_horizon_hours = max(
                1, int(os.environ.get("OI_PLAN_OUTCOME_HORIZON_HOURS", "4"))
            )
        except (TypeError, ValueError):
            outcome_horizon_hours = 4
        outcome_result = evaluate_open_trade_plans(
            get_client(),
            now=datetime.fromisoformat(
                str(parsed.get("observed_at") or parsed.get("retrieved_at")).replace("Z", "+00:00")
            ),
            instrument=(
                ((parsed.get("technical_context") or {}).get("symbol"))
                or parsed.get("symbol")
                or "XAU/USD"
            ),
            horizon_hours=outcome_horizon_hours,
        )
        print(
            "    ✅ Trade-plan outcome research: evaluated={} closed={} not_ready={}".format(
                outcome_result.get("evaluated", 0),
                outcome_result.get("closed", 0),
                outcome_result.get("not_ready", 0),
            )
        )
    except Exception as outcome_error:
        print(
            f"⚠️  Trade-plan outcome research skipped: {outcome_error}",
            file=sys.stderr,
        )

    # LINE image delivery is intentionally after persistence because LINE
    # requires public image URLs. Telegram has already completed from in-memory
    # bytes before any Supabase write.
    if delivery_enabled:
        # LINE image messages require public URLs, so LINE remains after the archive
        # stage. Telegram has already completed from in-memory bytes before this point.
        if os.environ.get("LINE_CHANNEL_ACCESS_TOKEN"):
            line_allowed = False
            try:
                line_allowed, line_remaining = can_notify("line", cooldown_minutes)
            except Exception as e:
                line_allowed = True
                line_remaining = None
                print(f"⚠️  LINE cooldown state unavailable: {e}", file=sys.stderr)
    
            line_daily_mode = policy.mode == "daily_plan"
            if force_notify or line_allowed or line_daily_mode:
                try:
                    line_user_ids = get_active_line_user_ids()
                except Exception as e:
                    print(f"❌ LINE authorization registry unavailable: {e}", file=sys.stderr)
                    line_user_ids = []
    
                public_broadcast = os.environ.get("OI_LINE_PUBLIC_BROADCAST", "0").strip().lower() in {"1", "true", "yes", "on"}
                group_broadcast = os.environ.get("OI_LINE_GROUP_BROADCAST", "0").strip().lower() in {"1", "true", "yes", "on"}
                group_id = os.environ.get("LINE_GROUP_ID", "").strip() if group_broadcast else None
    
                if line_user_ids or (public_broadcast and not line_user_ids) or group_id:
                    try:
                        as_of = parsed.get("observed_at") or parsed.get("retrieved_at")
                        if line_daily_mode:
                            line_daily_plan = build_daily_market_plan(
                                parsed,
                                ai_result,
                                parsed.get("news_context") or [],
                                now=datetime.fromisoformat(str(as_of).replace("Z", "+00:00")) if as_of else None,
                            )
                            line.send_daily_plan(
                                line_daily_plan,
                                parsed=parsed,
                                ai_result=ai_result,
                                recipient_ids=line_user_ids,
                                public_broadcast=public_broadcast,
                                group_id=group_id,
                                audit_callback=_make_delivery_audit(
                                    as_of or "unknown",
                                    "line_daily",
                                ),
                            )
                        else:
                            line.send(
                                parsed,
                                ai_result,
                                screenshot_url=screenshot_url,
                                gamma_table_url=gamma_table_url,
                                gamma_table_full_url=gamma_table_full_url,
                                recipient_ids=line_user_ids,
                                public_broadcast=public_broadcast,
                                group_id=group_id,
                                audit_callback=_make_delivery_audit(
                                    as_of or "unknown",
                                    "line",
                                ),
                            )
                        try:
                            mark_notified("line")
                        except Exception as notify_error:
                            persistence_degraded = True
                            print(f"⚠️  LINE notified-state persistence failed: {notify_error}", file=sys.stderr)
                        print("✅ Sent to LINE")
                    except Exception as e:
                        print(f"⚠️  LINE send failed: {e}", file=sys.stderr)
                else:
                    print("⏭️  LINE delivery blocked: no authorized line_user_id recipients")
            else:
                print(
                    f"⏭️  LINE cooldown active — skip delivery for ~{line_remaining / 60:.1f} min."
                )
        else:
            print("    ⏭️  ข้าม LINE (ไม่ได้ตั้งค่า LINE_CHANNEL_ACCESS_TOKEN)")
    
    

    # Persist local lifecycle-alert memory separately from Supabase. It records
    # only events that actually reached at least one configured delivery sink.
    if sent_news_event_keys:
        if not save_sent_event_keys(sent_news_event_keys):
            print("⚠️  News event delivery memory could not be saved; next run may repeat an alert.", file=sys.stderr)

    # Final flush: all customer sends are complete. This is the only remaining
    # Supabase work for delivery audit/notified state.
    for event in pending_delivery_events:
        try:
            record_delivery_event(**event)
        except Exception as e:
            persistence_degraded = True
            print(f"⚠️  Delivery audit persistence failed: {e}", file=sys.stderr)

    for recipient_id in sorted(pending_notified.get("telegram") or set()):
        try:
            mark_notified("telegram", recipient_id=recipient_id)
        except Exception as e:
            persistence_degraded = True
            print(f"⚠️  Telegram notified-state persistence failed for {recipient_id}: {e}", file=sys.stderr)

    if persistence_degraded:
        print("    🟠 LIVE DELIVERY COMPLETED; SUPABASE PERSISTENCE PARTIALLY DEGRADED")
    else:
        print("    ✅ Final persistence completed")

    print("[done] Analyst heartbeat and outbox-governed news delivery completed; remaining persistence was best-effort.")
