from src.live_price_refresh import refresh_delivery_price


def _parsed():
    candles = []
    for i in range(30):
        close = 3800 + (i % 3) * 0.2
        candles.append({
            "open": close - 0.1, "high": close + 0.4,
            "low": close - 0.4, "close": close,
        })
    return {
        "market_price": 3800.0,
        "spot_price": 3800.0,
        "cfd_price": 3800.0,
        "price_source": "twelve_data",
        "price_timestamp": "2026-12-11T09:59:55+00:00",
        "price_source_status": {"status": "LIVE", "source": "twelve_data"},
        "price_conversion": {"basis_aligned": False},
        "technical_context": {"ohlcv": {"m15": candles}},
        "raw_series": {},
    }


def _ai():
    primary = {
        "side": "LONG",
        "entry": 3801.0,
        "stop": 3795.0,
        "targets": [3810.0, 3820.0],
        "execution_ready": True,
    }
    pending = {"side": "LONG", "entry": 3801.0, "stop": 3795.0, "targets": [3810.0]}
    route = {"side": "SHORT", "entry": 3790.0, "stop": 3796.0, "targets": [3780.0]}
    return {"trade_plan": {
        "status": "READY",
        "execution_plan": {
            "status": "READY",
            "state": "CONFIRMED",
            "trade_permission": "EXECUTE_ALLOWED",
            "primary_setup": primary,
            "pending_orders": [pending],
            "routes": [route],
        },
    }}


def _quote(price=3800.4):
    return {
        "spot_price": price,
        "timestamp": "2026-12-11T10:00:00+00:00",
        "age_seconds": 5,
        "source": "twelve_data",
        "symbol": "XAU/USD",
        "source_endpoint": "quote",
    }


def test_refresh_updates_current_price_and_creates_shared_snapshot():
    parsed, ai = _parsed(), _ai()
    result = refresh_delivery_price(parsed, ai, fetcher=lambda **kwargs: _quote())

    assert result["status"] == "REFRESHED"
    assert parsed["market_price"] == 3800.4
    assert parsed["spot_price"] == 3800.4
    assert parsed["cfd_price"] == 3800.4
    assert parsed["spot_reference_price"] == 3800.4
    assert parsed["delivery_price_snapshot"]["analysis_market_price"] == 3800.0
    assert parsed["price_source"] == "twelve_data"
    assert parsed["price_source_status"]["price"] == 3800.4
    assert "source_timestamp" not in parsed["price_conversion"] or parsed["price_conversion"]["source_timestamp"] != "2026-12-11T10:00:00+00:00"
    assert parsed["price_conversion"]["delivery_reference"]["source_timestamp"].startswith("2026-12-11")
    assert result["snapshot_id"] == parsed["delivery_price_snapshot"]["snapshot_id"]
    assert ai["delivery_price_snapshot"] == parsed["delivery_price_snapshot"]
    assert parsed["raw_series"]["delivery_price_snapshot"] == parsed["delivery_price_snapshot"]
    assert len(ai["trade_plan"]["execution_plan"]["pending_orders"]) == 1


def test_large_price_move_blocks_execution_but_preserves_trade_plan():
    parsed, ai = _parsed(), _ai()
    result = refresh_delivery_price(
        parsed, ai, fetcher=lambda **kwargs: _quote(price=3810.0)
    )
    execution = ai["trade_plan"]["execution_plan"]

    assert result["status"] == "PRICE_MOVED"
    assert result["new_entries_allowed"] is False
    assert execution["pending_orders"][0]["entry"] == 3801.0
    assert execution["routes"][0]["entry"] == 3790.0
    assert execution["primary_setup"]["stop"] == 3795.0
    assert execution["trade_permission"] == "WAIT_PRICE_REVALIDATION"
    assert execution["primary_setup"]["execution_ready"] is False
    assert execution["primary_setup"]["price_revalidation_required"] is True
    assert execution["primary_setup"]["price_revalidation_note"] == (
        "ราคาเปลี่ยนหลังวิเคราะห์ — คงแผนเดิมไว้เป็นแนวทาง "
        "แต่ต้องรอประเมิน Entry ใหม่ก่อนเปิดสถานะ"
    )
    assert all(
        "ราคาเปลี่ยนหลังวิเคราะห์" not in item
        for item in execution["primary_setup"].get("conditions", [])
    )
    assert result["snapshot_id"] == parsed["raw_series"]["delivery_price_snapshot"]["snapshot_id"]


def test_refresh_rejects_non_twelve_data_provider():
    parsed, ai = _parsed(), _ai()
    quote = _quote()
    quote["source"] = "quikstrike"
    result = refresh_delivery_price(parsed, ai, fetcher=lambda **kwargs: quote)
    assert result["status"] == "FAILED"
    assert result["new_entries_allowed"] is False
    assert parsed["delivery_price_snapshot"]["quality_status"] == "STALE"
    assert ai["trade_plan"]["execution_plan"]["trade_permission"] == "WAIT_PRICE_REVALIDATION"

def test_failed_price_refresh_blocks_execution_and_keeps_reference_levels():
    parsed, ai = _parsed(), _ai()
    result = refresh_delivery_price(
        parsed, ai,
        fetcher=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("offline")),
    )
    execution = ai["trade_plan"]["execution_plan"]

    assert result["status"] == "FAILED"
    assert parsed["market_price"] == 3800.0
    assert parsed["cfd_price"] == 3800.0
    assert parsed["price_source_status"]["status"] == "STALE"
    assert parsed["delivery_price_snapshot"]["quality_status"] == "STALE"
    assert parsed["raw_series"]["delivery_price_snapshot"]["quality_status"] == "STALE"
    assert execution["pending_orders"][0]["entry"] == 3801.0
    assert execution["primary_setup"]["stop"] == 3795.0
    assert execution["trade_permission"] == "WAIT_PRICE_REVALIDATION"
    assert ai["trade_plan"]["direction"] == "WAIT"


def test_timestamped_price_can_support_report_but_not_new_entries_when_121_to_180s_old():
    parsed, ai = _parsed(), _ai()
    quote = _quote()
    quote["age_seconds"] = 150
    received_kwargs = {}

    def fetcher(**kwargs):
        received_kwargs.update(kwargs)
        return quote

    result = refresh_delivery_price(parsed, ai, fetcher=fetcher)

    assert received_kwargs["max_age_seconds"] == 180
    assert result["status"] == "ENTRY_PRICE_STALE"
    assert result["new_entries_allowed"] is False
    assert result["age_seconds"] == 150
    assert parsed["delivery_price_snapshot"]["quality_status"] == "FRESH"
    assert ai["trade_plan"]["execution_plan"]["trade_permission"] == "WAIT_PRICE_REVALIDATION"
