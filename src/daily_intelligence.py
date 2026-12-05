"""Daily market/news intelligence presentation."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from typing import Any

BANGKOK = timezone(timedelta(hours=7))

def _num(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool): return None
    try: return float(value)
    except (TypeError, ValueError): return None

def _f(value: Any, digits: int = 2) -> str:
    n=_num(value); return f"{n:,.{digits}f}" if n is not None else "—"

def _dt(value: Any) -> datetime | None:
    if isinstance(value, datetime): dt=value
    elif value:
        try: dt=datetime.fromisoformat(str(value).replace("Z","+00:00"))
        except (TypeError,ValueError): return None
    else: return None
    return dt.astimezone(timezone.utc) if dt and dt.tzinfo else None

def _thai_time(value: Any) -> str:
    dt=_dt(value)
    return dt.astimezone(BANGKOK).strftime("%d/%m %H:%M ICT") if dt else "เวลาไม่ระบุ"

def _next_events(rows: list[dict[str, Any]], now: datetime, limit: int=5) -> list[dict[str, Any]]:
    out=[]
    for row in rows:
        event_time=_dt(row.get("event_time"))
        impact=str(row.get("impact_tier") or row.get("severity") or "").upper()
        if event_time and event_time>=now and impact in {"CRITICAL","HIGH"}: out.append(row)
    out.sort(key=lambda x: _dt(x.get("event_time")) or datetime.max.replace(tzinfo=timezone.utc))
    return out[:limit]

def build_daily_market_plan(parsed: dict[str, Any], ai_result: dict[str, Any], news_rows: list[dict[str, Any]], *, now: datetime|None=None) -> dict[str,Any]:
    current=(now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    state=(parsed.get("raw_series") or {}).get("market_state") or {}
    gamma=state.get("gamma") or {}
    levels=state.get("levels") or {}
    decision=state.get("decision") or {}
    vol=state.get("volatility") or {}
    cme=(parsed.get("raw_series") or {}).get("cme_gold") or {}
    cme_dominant=cme.get("dominant_contract") or {}
    cme_voi=(parsed.get("raw_series") or {}).get("cme_gold_volume_oi") or {}
    cme_voi_dominant=cme_voi.get("dominant_contract") or {}
    execution=((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    primary=execution.get("primary_setup") or {}
    reaction_payload=(parsed.get("raw_series") or {}).get("news_reaction") or {}
    recent_reactions=[
        row for row in (reaction_payload.get("events") or [])
        if row.get("status") in {"READY","PENDING"}
    ][-5:]
    events=_next_events(news_rows,current)
    return {
        "version":"daily-market-plan-v1","as_of":parsed.get("observed_at") or parsed.get("retrieved_at"),
        "market":{
            "cfd":_num(parsed.get("cfd_price")),"futures":_num(parsed.get("future_price")),
            "basis":_num(parsed.get("basis_diff")),"iv":_num(parsed.get("vol")) or _num(vol.get("iv")),
            "net_gex":_num(gamma.get("net_gex")),
            "put_wall":_num(gamma.get("put_wall")) or _num(levels.get("support_current")),
            "call_wall":_num(gamma.get("call_wall")) or _num(levels.get("resistance_current")),
            "structural_bias":str(decision.get("structural_bias") or ai_result.get("structural_bias") or "MIXED").upper(),
            "cme_symbol":cme_dominant.get("symbol"),
            "cme_volume":_num(cme_dominant.get("volume")),
            "cme_cvol":_num(cme.get("cvol")),
            "cme_cvol_change":_num(cme.get("cvol_change")),
            "cme_curve_regime":str(cme.get("curve_regime") or "UNKNOWN").upper(),
            "cme_curve_delta":_num(cme.get("curve_delta")),
            "cme_rollover_ratio":_num(cme.get("rollover_ratio")),
            "cme_price_vol_regime":str(cme.get("price_vol_regime") or "UNKNOWN").upper(),
            "cme_anchor_diff":_num(cme.get("anchor_diff")),
            "cme_voi_status":str(cme_voi.get("data_status") or "UNKNOWN").upper(),
            "cme_trade_date":cme_voi.get("trade_date"),
            "cme_total_volume":_num(cme_voi.get("total_volume")),
            "cme_total_oi":_num(cme_voi.get("total_open_interest")),
            "cme_total_oi_change":_num(cme_voi.get("total_open_interest_change")),
            "cme_voi_dominant_month":cme_voi_dominant.get("month"),
            "cme_voi_dominant_oi":_num(cme_voi_dominant.get("open_interest")),
            "cme_voi_dominant_oi_change":_num(cme_voi_dominant.get("oi_change")),
            "cme_dominant_month_alignment":(
                str(cme_dominant.get("month") or "").upper() == str(cme_voi_dominant.get("month") or "").upper()
                if cme_dominant.get("month") and cme_voi_dominant.get("month") else None
            ),
            "cme_participation_regime":str(cme_voi.get("participation_regime") or "UNKNOWN").upper(),
        },
        "today":{
            "recent_reactions":[{
                "headline":r.get("headline"),
                "source":r.get("source"),
                "event_time":r.get("event_time"),
                "impact":r.get("impact_tier"),
                "gold_bias":r.get("gold_bias"),
                "t5_return":_num((r.get("horizons") or {}).get("t_plus_5m",{}).get("price_return_from_release")),
                "t30_return":_num((r.get("horizons") or {}).get("t_plus_30m",{}).get("price_return_from_release")),
                "t4h_return":_num((r.get("horizons") or {}).get("t_plus_240m",{}).get("price_return_from_release")),
                "reversal":bool(r.get("reversal_5m_to_30m")),
                "wall_30m":(r.get("horizons") or {}).get("t_plus_30m",{}).get("wall_state"),
                "surprise_delta":_num((r.get("surprise") or {}).get("delta")),
            } for r in recent_reactions],
            "events":[{"headline":r.get("headline"),"source":r.get("source"),"event_time":r.get("event_time"),
                "event_time_ict":_thai_time(r.get("event_time")),"impact":r.get("impact_tier") or r.get("severity"),
                "gold_bias":r.get("gold_bias"),"actual":r.get("actual"),"forecast":r.get("forecast"),"previous":r.get("previous")} for r in events],
            "event_count":len(events)},
        "trade":{"permission":str(execution.get("trade_permission") or "NO_TRADE").upper(),
            "side":str(primary.get("side") or "").upper(),"execution_ready":bool(primary.get("execution_ready")),
            "trigger":primary.get("trigger") or primary.get("entry_reference"),"stop":primary.get("stop"),
            "targets":list(primary.get("targets") or [])},
        "analyst":{k:ai_result.get(k) for k in ("market_overview","why","bull_case","bear_case","sideway_case")},
    }

def format_daily_market_plan(plan: dict[str,Any]) -> str:
    market=plan.get("market") or {}; today=plan.get("today") or {}; trade=plan.get("trade") or {}; analyst=plan.get("analyst") or {}
    gex=_num(market.get("net_gex"))
    lines=["<b>🧭 GOLD DAILY MARKET PLAN</b>",f"As of {_thai_time(plan.get('as_of'))}",
        f"CFD <b>{_f(market.get('cfd'))}</b> | FUT <b>{_f(market.get('futures'))}</b> | BASIS {_f(market.get('basis'))} | IV {_f(market.get('iv'))}%",
        f"Gamma {((_f(gex/1_000_000,2)+'M') if gex is not None else '—')} | Put Wall {_f(market.get('put_wall'))} | Call Wall {_f(market.get('call_wall'))}",
        f"โครงสร้างหลัก: <b>{market.get('structural_bias') or 'MIXED'}</b>"]
    cvol=market.get("cme_cvol")
    cvol_change=market.get("cme_cvol_change")
    curve_delta=market.get("cme_curve_delta")
    if market.get("cme_symbol") or cvol is not None:
        cvol_text=_f(cvol,2) if cvol is not None else "—"
        change_text=(("+" if cvol_change is not None and cvol_change >= 0 else "") + _f(cvol_change,2)) if cvol_change is not None else "—"
        curve_text=str(market.get("cme_curve_regime") or "UNKNOWN")
        if curve_delta is not None:
            curve_text += f" {_f(curve_delta,1)}"
        rollover=market.get("cme_rollover_ratio")
        rollover_text=f"{rollover:.1%}" if isinstance(rollover,(int,float)) else "—"
        lines.append(
            f"CME {market.get('cme_symbol') or '—'} | Vol {_f(market.get('cme_volume'),0)} | "
            f"CVOL {cvol_text} ({change_text}) | Curve {curve_text} | Rollover {rollover_text}"
        )
        lines.append(f"CME regime: {market.get('cme_price_vol_regime') or 'UNKNOWN'}")
    voi_oi=market.get("cme_total_oi")
    voi_oi_change=market.get("cme_total_oi_change")
    voi_dom_oi=market.get("cme_voi_dominant_oi")
    voi_dom_change=market.get("cme_voi_dominant_oi_change")
    if voi_oi is not None:
        total_change_text=("+" if voi_oi_change is not None and voi_oi_change >= 0 else "") + _f(voi_oi_change,0) if voi_oi_change is not None else "—"
        dom_change_text=("+" if voi_dom_change is not None and voi_dom_change >= 0 else "") + _f(voi_dom_change,0) if voi_dom_change is not None else "—"
        align=market.get("cme_dominant_month_alignment")
        align_text="MATCH" if align is True else "MISMATCH" if align is False else "UNKNOWN"
        lines.append(
            f"CME OI {voi_oi:,.0f} ({total_change_text}) | "
            f"{market.get('cme_voi_dominant_month') or '—'} OI {_f(voi_dom_oi,0)} ({dom_change_text}) | "
            f"Participation {market.get('cme_participation_regime') or 'UNKNOWN'} | Liquidity {align_text}"
        )
    if str(analyst.get("market_overview") or "").strip(): lines.append(f"อ่านตลาด: {str(analyst['market_overview']).strip()}")
    reactions=today.get("recent_reactions") or []
    lines+=["","<b>🧪 POST-RELEASE REACTION</b>"]
    if reactions:
        for row in reversed(reactions[:5]):
            t5=row.get("t5_return"); t30=row.get("t30_return"); t4h=row.get("t4h_return")
            def pct(v):
                return (("+" if v >= 0 else "") + _f(v*100,2) + "%") if v is not None else "—"
            rev=" | REVERSAL" if row.get("reversal") else ""
            lines.append(f"• {row.get('event_time') or '—'} | {row.get('headline') or '—'}")
            lines.append(f"  T+5 {pct(t5)} | T+30 {pct(t30)} | T+4h {pct(t4h)} | Wall30 {row.get('wall_30m') or '—'}{rev}")
    else:
        lines.append("ยังไม่มี post-release reaction ที่มีข้อมูล bar เพียงพอ")
    lines+=["","<b>🔥 EVENT RISK — วันนี้</b>"]
    events=today.get("events") or []
    if events:
        for row in events[:5]:
            lines.append(f"• {row.get('event_time_ict') or '—'} | {row.get('impact') or '—'} | {row.get('headline') or '—'}")
            bias=str(row.get('gold_bias') or "").strip()
            if bias and bias.upper() not in {"UNKNOWN","MIXED"}: lines.append(f"  Gold channel: {bias}")
            vals=[f"Actual {row.get('actual')}" if row.get('actual') not in (None,"") else None,
                  f"Fcst {row.get('forecast')}" if row.get('forecast') not in (None,"") else None,
                  f"Prev {row.get('previous')}" if row.get('previous') not in (None,"") else None]
            if any(vals): lines.append("  "+" | ".join(x for x in vals if x))
    else: lines.append("วันนี้ยังไม่พบ high-impact scheduled event ที่ข้อมูลยืนยันได้")
    lines+=["","<b>🎯 TRADE MAP</b>",f"Permission: {trade.get('permission') or 'NO_TRADE'}"]
    if trade.get("execution_ready") and trade.get("side"):
        side=str(trade["side"]); lines.append(f"{'BUY' if side.startswith('LONG') else 'SELL'} | Entry {_f(trade.get('trigger'))} | SL {_f(trade.get('stop'))} | TP {_f((trade.get('targets') or [None])[0])}")
    else: lines.append("วันนี้ไม่ควรบังคับให้ตลาดต้องมีสถานะ — รอ price acceptance + Risk Gate")
    b=str(analyst.get("bull_case") or "").strip(); s=str(analyst.get("bear_case") or "").strip(); r=str(analyst.get("sideway_case") or "").strip()
    if b or s or r: lines+=["","<b>3 SCENARIOS</b>",f"🟢 Bull: {b or '—'}",f"🔴 Bear: {s or '—'}",f"🟡 Sideway: {r or '—'}"]
    lines+=["","หมายเหตุ: ข่าวเป็น catalyst; direction ต้องอ่านร่วมกับ yields/USD, IV, Gamma, liquidity และ price acceptance"]
    return "\n".join(lines)

__all__=["build_daily_market_plan","format_daily_market_plan"]
