from datetime import datetime, timezone

from src.decision_object import build_decision_object, render_market_analysis_card


def _card(monkeypatch, **extra):
    monkeypatch.setenv("OI_CARD_STYLE", "desk")
    parsed = {
        "cfd_price": 4330.0, "future_price": 4340.0,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "raw_series": {
            "strike_rows": [{"strike": 4320, "oiPutChange": 900}],
            "market_state": {
                "volatility": {"iv_change_1h": -0.4},
                "technical": {"h4": {"trend": "bullish"}, "h1": {"trend": "bullish"}},
            },
        },
    }
    parsed.update(extra)
    return render_market_analysis_card(build_decision_object(parsed, {}))


def test_desk_note_commits_to_a_side(monkeypatch):
    card = _card(monkeypatch)
    assert "โครงสร้างระยะสั้นเอนขึ้น" in card
    assert "Open Interest ฝั่ง Put เพิ่มขึ้น" in card
    assert "ไม่ได้ระบุว่าใครเป็นผู้ซื้อ" in card
    assert "ผมอยู่ฝั่ง" not in card
    assert "Entry" not in card


def test_desk_note_without_price_does_not_guess(monkeypatch):
    card = _card(monkeypatch, cfd_price=None)
    assert "ไม่มีราคาที่ผ่านการตรวจสอบ" in card


def test_telegram_report_uses_desk_voice_and_news(monkeypatch):
    from src.market_analyst_v4 import render_customer_report
    monkeypatch.setenv("OI_CARD_STYLE", "desk")
    parsed = {
        "cfd_price": 4330.0, "future_price": 4340.0,
        "observed_at": "2026-12-22T00:00:00+00:00",
        "news_context": [{"headline": "Fed trigger talk", "impact_tier": "HIGH",
                          "published_at": "2026-12-21T15:00:00+00:00"}],
    }
    analysis, _ = render_customer_report(parsed, {}, build_decision_object(parsed, {}))
    assert "XAUUSD MARKET BRIEF" in analysis and "Fed trigger talk" in analysis
    assert "ANALYST COMPANION" not in analysis


def test_daily_oi_snapshot_never_changes_directional_bias(monkeypatch):
    from src.desk_voice import read_bias

    decision = build_decision_object({
        "cfd_price": 4330.0,
        "future_price": 4340.0,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "raw_series": {
            "strike_rows": [{"strike": 4320, "oiPutChange": 900}],
            "market_state": {
                "technical": {"h4": {"trend": "bullish"}, "h1": {"trend": "bullish"}},
            },
        },
    }, {})
    bias = read_bias(decision)

    assert bias["side"] == "UP"
    assert bias["score"] == 2.25
    assert "ไม่ได้ระบุว่าใครเป็นผู้ซื้อ" in " ".join(bias["reads"])


def test_desk_voice_uses_price_path_and_fresh_wall_reaction(monkeypatch):
    monkeypatch.setenv("OI_CARD_STYLE", "desk")
    parsed = {
        "cfd_price": 4330.0,
        "future_price": 4340.0,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "raw_series": {
            "market_psychology": {
                "price_journey": {
                    "windows": {
                        "1h": {"status": "VALID", "start_price": 4320.0, "end_price": 4330.0, "move": 10.0},
                        "15m": {"status": "VALID", "start_price": 4327.0, "end_price": 4330.0, "move": 3.0},
                        "5m": {"status": "VALID", "start_price": 4329.0, "end_price": 4330.0, "move": 1.0},
                        "1m": {"status": "VALID", "start_price": 4329.5, "end_price": 4330.0, "move": 0.5, "data_age_seconds": 30},
                    },
                },
                "fresh_wall_events": [{
                    "wall": "CALL_WALL",
                    "reaction": "REJECT_UP",
                    "level": 4340.0,
                    "age_m15_bars": 0,
                    "fresh_for_intraday": True,
                }],
            },
            "market_state": {
                "gamma": {"net_gex": -1000000.0, "gamma_flip": 4325.0, "call_wall": 4340.0, "put_wall": 4300.0},
                "technical": {"h4": {"trend": "bullish"}, "h1": {"trend": "bullish"}},
            },
        },
    }
    card = render_market_analysis_card(build_decision_object(parsed, {}))

    assert "1 ชั่วโมง 4,320.00 → 4,330.00" in card
    assert "15 นาที 4,327.00 → 4,330.00" in card
    assert "ถูกปฏิเสธ" in card
    assert "Dealer โดยตรง" in card


def test_holidays_and_weekend_are_closed():
    from src.market_calendar import is_market_open
    assert not is_market_open("2026-12-20T05:00:00+00:00")
    assert not is_market_open("2026-12-25T15:00:00+00:00")
    assert is_market_open("2026-12-22T15:00:00+00:00")


def test_charts_never_pad_with_closed_bars():
    from src.volatility_profile_chart import _cfd_ohlcv
    bar = {"open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5}
    rows = [{"datetime": "2026-12-20T05:00:00+00:00", **bar}, {"datetime": "2026-12-22T15:00:00+00:00", **bar}]
    out = _cfd_ohlcv({"technical_context": {"ohlcv": {"m15": rows}}}, "m15", limit=2)
    assert [r["datetime"] for r in out] == ["2026-12-22T15:00:00+00:00"]


def test_small_move_keeps_a_pending_plan_that_is_still_placeable():
    from src.live_price_refresh import _plan_survives_move
    setup = {"order_type": "BUY_LIMIT", "entry": 4300.0, "stop": 4290.0, "targets": [4340.0]}
    ai = {"trade_plan": {"execution_plan": {"primary_setup": setup}}}
    assert _plan_survives_move(ai, 4325.0, 4.0, 6.0)
    assert not _plan_survives_move(ai, 4299.0, -4.0, 6.0)   # entry already crossed
    assert not _plan_survives_move(ai, 4341.0, 4.0, 6.0)    # TP1 already reached
    assert not _plan_survives_move(ai, 4325.0, 20.0, 6.0)   # beyond hard cap


def test_playbook_lists_conditional_routes(monkeypatch):
    from src.decision_object import render_trade_plan_card
    monkeypatch.setenv("OI_CARD_STYLE", "desk")
    parsed = {"cfd_price": 4330.0, "future_price": 4340.0, "observed_at": datetime.now(timezone.utc).isoformat()}
    ai = {"trade_plan": {"execution_plan": {"long_support": {"trigger": 4300.0, "stop": 4290.0, "targets": [4340.0]}}}}
    card = render_trade_plan_card(build_decision_object(parsed, ai))
    assert "ฉากที่รออยู่" in card and "4,300" in card


def test_invalid_price_keeps_snapshot_analysis_but_blocks_trade_levels(monkeypatch):
    from src.brief_card import render_telegram_brief
    from src.decision_object import render_trade_plan_card

    monkeypatch.setenv("OI_CARD_STYLE", "desk")
    parsed = {
        "cfd_price": 4330.0,
        "future_price": 4340.0,
        "price_conversion": {"basis_aligned": True},
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "raw_series": {
            "data_truth": "INVALID",
            "strike_rows": [{"strike": 4320, "oiPutChange": 900}],
            "market_state": {
                "range": {"low": 4325.0, "high": 4335.0},
                "levels": {"support_current": 4325.0, "resistance_current": 4335.0},
                "gamma": {"gamma_flip": 4327.0, "put_wall": 4320.0, "call_wall": 4340.0},
                "volatility": {"iv_change_1h": -0.4},
                "technical": {"h4": {"trend": "bullish"}, "h1": {"trend": "bullish"}},
            },
        },
    }
    decision = build_decision_object(parsed, {})
    analysis = render_market_analysis_card(decision)
    brief = render_telegram_brief(decision)
    ticket = render_trade_plan_card(decision)

    assert decision.data_truth == "INVALID"
    assert "บริบทจาก snapshot" in analysis and "ครึ่งบน" in analysis
    assert "อ่านจาก trend ใน snapshot: เอนขึ้น" in analysis
    assert "Open Interest ฝั่ง Put เพิ่มขึ้น" in analysis
    assert "ไม่ใช่ราคาสด" in brief and "เอนขึ้น" in brief
    assert "NO TRADE — DATA INVALID" in ticket
    assert all(label not in ticket for label in ("Entry:", "SL:", "TP1:"))



def test_desk_note_adds_tpo_auction_context_without_turning_it_into_entry_signal(monkeypatch):
    monkeypatch.setenv("OI_CARD_STYLE", "desk")
    parsed = {
        "cfd_price": 3604.5,
        "future_price": 3604.5,
        "observed_at": "2026-12-29T01:00:00+00:00",
        "price_conversion": {"basis_aligned": True},
        "technical_context": {
            "ohlcv": {
                "m15": [
                    {"datetime": "2026-12-29T00:00:00+00:00", "open": 3600, "high": 3602, "low": 3599, "close": 3601, "volume": 0},
                    {"datetime": "2026-12-29T00:15:00+00:00", "open": 3601, "high": 3603, "low": 3600, "close": 3602, "volume": 0},
                    {"datetime": "2026-12-29T00:30:00+00:00", "open": 3602, "high": 3604, "low": 3601, "close": 3603, "volume": 0},
                    {"datetime": "2026-12-29T00:45:00+00:00", "open": 3603, "high": 3605, "low": 3602, "close": 3604, "volume": 0},
                    {"datetime": "2026-12-29T01:00:00+00:00", "open": 3604, "high": 3610, "low": 3603, "close": 3609, "volume": 0},
                ]
            }
        },
        "raw_series": {
            "market_state": {
                "gamma": {"gamma_flip": 3604.0},
                "technical": {"h4": {"trend": "bearish"}, "h1": {"trend": "bearish"},
                              "m15": {"trend": "mixed"}, "m5": {"trend": "mixed"}},
            }
        },
    }
    card = render_market_analysis_card(build_decision_object(parsed, {}))
    assert "TPO Value Area" in card
    assert "POC" in card
    assert "TPO" in card
    assert "ไม่ใช่สัญญาณเข้า" not in card or "เป็น confluence ของระดับราคา ไม่ใช่สัญญาณเข้า" in card


def test_desk_note_uses_canonical_tpo_and_gamma_liquidity_cluster(monkeypatch):
    from src.decision_object import build_decision_object, render_market_analysis_card

    monkeypatch.setenv("OI_CARD_STYLE", "desk")
    parsed = {
        "cfd_price": 3860.0,
        "future_price": 3860.0,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "raw_series": {
            "market_state": {
                "price": {"cfd": 3860.0, "source": "twelve_data",
                          "timestamp": datetime.now(timezone.utc).isoformat()},
                "auction": {"intraday_tpo": {
                    "status": "VALID", "val": 3850.0, "vah": 3870.0, "poc": 3860.0,
                    "read": "ราคายังซื้อขายอยู่ภายใน Value Area; ตลาดยังอยู่ในภาวะสมดุล",
                    "condition": "BALANCE_IN_VALUE",
                }},
                "gamma_liquidity": {
                    "status": "VALID",
                    "strongest_cluster": {
                        "mid": 3861.0, "domain_count": 3,
                        "domains": ["AUCTION", "LIQUIDITY", "OPTIONS"],
                        "levels": [
                            {"name": "TPO POC"}, {"name": "INTERNAL HIGH"}, {"name": "GAMMA FLIP"}
                        ],
                    },
                    "clusters": [{
                        "mid": 3861.0, "domain_count": 3,
                        "domains": ["AUCTION", "LIQUIDITY", "OPTIONS"],
                        "levels": [
                            {"name": "TPO POC"}, {"name": "INTERNAL HIGH"}, {"name": "GAMMA FLIP"}
                        ],
                    }],
                },
                "technical": {"h4": {"trend": "bearish"}, "h1": {"trend": "bearish"},
                              "m15": {"trend": "mixed"}, "m5": {"trend": "mixed"}},
                "levels": {"support_current": 3850.0, "resistance_current": 3870.0},
                "decision": {"structural_bias": "BEARISH", "tactical_direction": "BEARISH_ALIGNED",
                             "confirmation_state": "NOT_CONFIRMED", "conflicts": []},
            }
        },
    }
    card = render_market_analysis_card(build_decision_object(parsed, {}))
    assert "TPO Value Area" in card
    assert "3,850" in card and "3,870" in card
    assert "ซ้อนกันบริเวณ" in card and "Auction" in card and "Options" in card


def test_desk_note_uses_institutional_sections_and_removes_repeated_llm_boilerplate(monkeypatch):
    monkeypatch.setenv("OI_CARD_STYLE", "desk")
    parsed = {
        "cfd_price": 3606.66,
        "future_price": 3621.60,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "raw_series": {
            "strike_rows": [
                {"strike": 3570, "oiPutChange": 63},
                {"strike": 3610, "oiPutChange": 42},
            ],
            "market_state": {
                "gamma": {
                    "net_gex": -399_200_000,
                    "gamma_flip": 3610.1,
                    "put_wall": 3588.7,
                    "call_wall": 3624.6,
                    "gamma_regime": "NEGATIVE_GAMMA",
                },
                "technical": {
                    "h4": {"trend": "bearish"},
                    "h1": {"trend": "bearish"},
                    "m15": {"trend": "bearish"},
                    "m5": {"trend": "bearish"},
                },
            },
        },
    }
    card = render_market_analysis_card(build_decision_object(parsed, {}))

    assert "INSTITUTIONAL DESK NOTE" in card
    assert "<b>MARKET</b>" in card
    assert "<b>OPTIONS / GAMMA</b>" in card
    assert "<b>POSITIONING</b>" in card
    assert "<b>THESIS</b>" in card
    assert "<b>INVALIDATION</b>" in card
    assert "<b>DESK ACTION</b>" in card
    assert "OI เป็นยอดคงค้าง ไม่ระบุ aggressor" in card
    assert card.count("OI เป็นยอดคงค้าง ไม่ระบุ aggressor") == 1
    assert "หลักฐานที่ให้น้ำหนักกับมุมมองนี้" not in card
    assert "ด้าน Positioning," not in card
