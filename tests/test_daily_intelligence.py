from datetime import datetime, timezone
from src.daily_intelligence import build_daily_market_plan, format_daily_market_plan

def test_daily_plan_prioritizes_high_impact_future_events():
    parsed={"observed_at":"2026-12-06T01:00:00+00:00","cfd_price":4200,"future_price":4220,"basis_diff":20,"vol":18,
            "raw_series":{"market_state":{"gamma":{"net_gex":-12000000,"put_wall":4180,"call_wall":4250},"decision":{"structural_bias":"BEARISH"}},
                          "cme_gold":{"dominant_contract":{"symbol":"GCG7","month":"FEB 2027","volume":191479},"cvol":29.0932,"cvol_change":1.5326,
                                      "curve_regime":"CONTANGO","curve_delta":31.4,"rollover_ratio":0.0015,
                                      "price_vol_regime":"UP_PRICE_UP","anchor_diff":1.1},
                          "cme_gold_volume_oi":{"data_status":"PRELIMINARY","trade_date":"Friday, 04 Dec 2026",
                                               "total_volume":212598,"total_open_interest":350955,"total_open_interest_change":599,
                                               "dominant_contract":{"month":"FEB 2027","open_interest":261492,"oi_change":754},
                                               "participation_regime":"O_ACTIVE_INCREASE"},
                          "news_reaction":{"status":"READY","events":[{
                              "event_id":"cpi-1","headline":"CPI release","event_time":"2026-12-06T00:00:00+00:00","status":"READY",
                              "horizons":{"t_plus_5m":{"price_return_from_release":0.01},
                                          "t_plus_30m":{"price_return_from_release":-0.005,"wall_state":"BELOW_PUT"},
                                          "t_plus_240m":{"price_return_from_release":-0.012}},
                              "reversal_5m_to_30m":True
                          }]}}}
    ai={"market_overview":"range","bull_case":"ผ่าน 4250","bear_case":"หลุด 4180","sideway_case":"อยู่ในกรอบ","structural_bias":"BEARISH",
        "trade_plan":{"execution_plan":{"trade_permission":"WAIT","primary_setup":{}}}}
    rows=[{"headline":"Low","event_time":"2026-12-06T05:00:00+00:00","impact_tier":"LOW"},
          {"headline":"CPI","event_time":"2026-12-06T05:30:00+00:00","impact_tier":"HIGH","gold_bias":"POTENTIALLY_NEGATIVE","forecast":"3.2%"}]
    plan=build_daily_market_plan(parsed,ai,rows,now=datetime(2026,12,6,1,0,tzinfo=timezone.utc))
    assert plan["today"]["event_count"]==1
    formatted=format_daily_market_plan(plan)
    assert "CPI" in formatted
    assert "GCG7" in formatted
    assert "CVOL 29.09" in formatted
    assert "CONTANGO 31.4" in formatted
    assert "UP_PRICE_UP" in formatted
    assert "CME OI 350,955 (+599)" in formatted
    assert "FEB 2027 OI 261,492 (+754)" in formatted
    assert "Participation O_ACTIVE_INCREASE" in formatted
    assert "Liquidity MATCH" in formatted
    assert "POST-RELEASE REACTION" in formatted
    assert "T+5 +1.00%" in formatted
    assert "T+30 -0.50%" in formatted
    assert "T+4h -1.20%" in formatted
    assert "REVERSAL" in formatted
