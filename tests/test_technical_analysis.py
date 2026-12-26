from src.technical_analysis import _structure


def _candles(count=260):
    rows = []
    for i in range(count):
        close = 3700.0 + i * 0.8 + ((i % 7) - 3) * 0.15
        rows.append({
            "datetime": f"2026-12-07T{i % 24:02d}:{(i * 5) % 60:02d}:00Z",
            "open": close - 0.4,
            "high": close + 1.2,
            "low": close - 1.2,
            "close": close,
        })
    return rows


def test_structure_exposes_requested_ema_rsi_and_bollinger_fields():
    out = _structure(_candles())
    assert out["ema14"] is not None
    assert out["ema21"] is not None
    assert out["ema34"] is not None
    assert out["rsi14"] is not None
    assert out["rsi21"] is not None
    assert out["rsi34"] is not None
    assert out["bollinger"]["middle"] is not None
    assert out["bollinger"]["upper"] is not None
    assert out["bollinger"]["lower"] is not None
    assert out["bollinger"]["bandwidth"] is not None
    assert out["bollinger"]["percent_b"] is not None
    assert out["ema_alignment"] in {"bullish", "bearish", "mixed", "unknown"}



def test_build_context_keeps_chart_timeframes_when_daily_provider_call_fails(monkeypatch):
    from src import technical_analysis as ta

    data = _candles(260)

    monkeypatch.setenv("TWELVEDATA_REFRESH_OPTIONAL", "1")

    def fake_fetch(symbol, interval, key):
        if interval == "1day":
            raise RuntimeError("HTTP 500")
        return data

    monkeypatch.setattr(ta, "_fetch", fake_fetch)

    out = ta.build_context(api_key="test", symbol="XAU/USD")

    assert len(out["ohlcv"]["m15"]) == 260
    assert len(out["ohlcv"]["h1"]) == 260
    assert out["timeframes"]["m15"]["close"] is not None
    assert out["timeframes"]["h1"]["close"] is not None
    assert out["timeframes"]["d1"]["trend"] == "neutral"
    assert out["data_quality"]["status"] == "DEGRADED"
    assert out["fetch_errors"]["d1"]["error"] == "RuntimeError"


def test_build_context_raises_only_when_all_timeframes_fail(monkeypatch):
    from src import technical_analysis as ta

    monkeypatch.setattr(
        ta,
        "_fetch",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("provider down")),
    )

    try:
        ta.build_context(api_key="test", symbol="XAU/USD")
    except RuntimeError as exc:
        assert "all timeframes" in str(exc)
    else:
        raise AssertionError("build_context should fail when no timeframe is available")


def test_timeframe_refresh_policy_limits_optional_calls(monkeypatch):
    from datetime import datetime, timezone
    from src import technical_analysis as ta

    monkeypatch.delenv("TWELVEDATA_REFRESH_OPTIONAL", raising=False)

    regular = ta._timeframes_for_refresh(datetime(2026, 12, 10, 7, 44, tzinfo=timezone.utc))
    half_hour = ta._timeframes_for_refresh(datetime(2026, 12, 10, 7, 30, tzinfo=timezone.utc))
    hourly = ta._timeframes_for_refresh(datetime(2026, 12, 10, 7, 0, tzinfo=timezone.utc))
    daily = ta._timeframes_for_refresh(datetime(2026, 12, 10, 0, 15, tzinfo=timezone.utc))

    assert regular == ("h4", "h1", "m15", "m5", "m1")
    assert half_hour == ("h4", "h1", "m15", "m5", "m30", "m1")
    assert hourly == ("h4", "h1", "m15", "m5", "m30", "m1")
    assert daily == ("h4", "h1", "m15", "m5", "m1", "d1")


def test_timeframe_refresh_policy_can_reduce_m1_calls(monkeypatch):
    from datetime import datetime, timezone
    from src import technical_analysis as ta

    monkeypatch.delenv("TWELVEDATA_REFRESH_OPTIONAL", raising=False)
    now = datetime(2026, 12, 10, 7, 44, tzinfo=timezone.utc)

    monkeypatch.setenv("TWELVEDATA_M1_REFRESH_MODE", "hourly")
    assert "m1" not in ta._timeframes_for_refresh(now)
    assert "m1" in ta._timeframes_for_refresh(now.replace(minute=0))

    monkeypatch.setenv("TWELVEDATA_M1_REFRESH_MODE", "off")
    assert "m1" not in ta._timeframes_for_refresh(now)
    assert ta._m1_refresh_mode() == "off"

    monkeypatch.setenv("TWELVEDATA_M1_REFRESH_MODE", "unsupported")
    assert ta._m1_refresh_mode() == "every_heartbeat"
    assert "m1" in ta._timeframes_for_refresh(now)


def test_timeframe_refresh_policy_can_force_full_refresh(monkeypatch):
    from src import technical_analysis as ta

    monkeypatch.setenv("TWELVEDATA_REFRESH_OPTIONAL", "1")
    assert ta._timeframes_for_refresh() == (
        "h4", "h1", "m15", "m5", "m30", "m1", "d1"
    )


def test_optional_timeframe_skips_do_not_degrade_required_data(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from src import technical_analysis as ta

    data = _candles(260)
    start = datetime.now(timezone.utc) - timedelta(minutes=260)
    for index, candle in enumerate(data):
        candle["datetime"] = (start + timedelta(minutes=index)).isoformat()
    monkeypatch.delenv("TWELVEDATA_REFRESH_OPTIONAL", raising=False)
    monkeypatch.setattr(
        ta,
        "_timeframes_for_refresh",
        lambda now=None: ("h4", "h1", "m15", "m5"),
    )
    monkeypatch.setattr(ta, "_fetch", lambda symbol, interval, key: data)

    out = ta.build_context(api_key="test", symbol="XAU/USD")

    assert out["data_quality"]["status"] == "VALID"
    assert out["data_quality"]["timeframes"]["d1"]["status"] == "SKIPPED"
    assert "d1" in out["data_quality"]["skipped_timeframes"]


def test_fetch_retries_transient_http_500(monkeypatch):
    from src import technical_analysis as ta

    class Response:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self):
            return self._payload

    responses = [
        Response(500, {"code": 500, "message": "temporary"}),
        Response(200, {
            "values": [
                {
                    "datetime": f"2026-12-10T00:{i:02d}:00Z",
                    "open": "3700",
                    "high": "3701",
                    "low": "3699",
                    "close": "3700.5",
                }
                for i in range(20)
            ]
        }),
    ]
    calls = []

    def fake_get(*args, **kwargs):
        calls.append(kwargs)
        return responses.pop(0)

    monkeypatch.setattr(ta.requests, "get", fake_get)
    monkeypatch.setattr(ta.time, "sleep", lambda *_: None)

    out = ta._fetch("XAU/USD", "15min", "test")

    assert len(out) == 20
    assert len(calls) == 2



def test_fetch_does_not_retry_permanent_http_403(monkeypatch):
    from src import technical_analysis as ta

    class Response:
        status_code = 403
        text = "Forbidden"

        def json(self):
            return {"message": "Forbidden"}

    calls = []

    def fake_get(*args, **kwargs):
        calls.append(kwargs)
        return Response()

    monkeypatch.setattr(ta.requests, "get", fake_get)
    monkeypatch.setattr(ta.time, "sleep", lambda *_: None)

    try:
        ta._fetch("XAU/USD", "15min", "test")
    except RuntimeError as exc:
        assert "HTTP 403" in str(exc)
    else:
        raise AssertionError("HTTP 403 must fail immediately")

    assert len(calls) == 1


def test_fetch_retries_429_then_returns_ohlc(monkeypatch):
    from src import technical_analysis as ta

    class Response:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self):
            return self._payload

    responses = [
        Response(429, {"message": "rate limited"}),
        Response(200, {
            "values": [
                {
                    "datetime": f"2026-12-10T00:{i:02d}:00Z",
                    "open": "3700",
                    "high": "3701",
                    "low": "3699",
                    "close": "3700.5",
                }
                for i in range(20)
            ]
        }),
    ]
    calls = []

    def fake_get(*args, **kwargs):
        calls.append(kwargs)
        return responses.pop(0)

    monkeypatch.setattr(ta.requests, "get", fake_get)
    monkeypatch.setattr(ta.time, "sleep", lambda *_: None)

    result = ta._fetch("XAU/USD", "15min", "test")

    assert len(result) == 20
    assert len(calls) == 2
    assert calls[0]["headers"]["User-Agent"] == "Intraday-Oi/1.0"
