from datetime import datetime, timedelta, timezone

from src.time_series_engine import build_time_series_context, _time_return


UTC = timezone.utc


def bars(start, count=12, step=5):
    out = []
    for i in range(count):
        ts = start + timedelta(minutes=i * step)
        price = 3800 + i
        out.append({
            "datetime": ts.isoformat(),
            "open": price - 0.5,
            "high": price + 1,
            "low": price - 1,
            "close": price,
            "volume": 100 + i,
            "is_final": True,
        })
    return out


def test_time_return_uses_only_past_data():
    start = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    rows = bars(start)
    assert _time_return(rows, 5) is not None


def test_time_series_blocks_future_bars():
    start = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    data = bars(start)
    future = start + timedelta(minutes=120)
    context = build_time_series_context(
        {"ohlcv": {"m5": data}},
        as_of=future - timedelta(minutes=10),
    )
    assert context["timeframes"]["m5"]["latest_event_time"] < future.isoformat()


def test_time_series_marks_missing_timeframes():
    start = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    context = build_time_series_context(
        {"ohlcv": {"m5": bars(start)}},
        as_of=start + timedelta(minutes=55),
    )
    assert "m5" in context["quality"]["timeframes_available"]
    assert "h1" in context["quality"]["missing_timeframes"]


def test_post_news_window_is_not_future_lookahead():
    start = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    event = start + timedelta(minutes=30)
    context = build_time_series_context(
        {"ohlcv": {"m5": bars(start, count=8)}},
        as_of=event + timedelta(minutes=2),
        news_items=[{
            "external_id": "n1",
            "headline": "CPI",
            "event_time": event.isoformat(),
            "impact_tier": "CRITICAL",
        }],
    )
    window = context["news_event_windows"][0]
    assert window["post_5m_price"] is None
    assert window["post_30m_price"] is None


def test_post_news_window_available_after_horizon():
    start = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    event = start + timedelta(minutes=15)
    context = build_time_series_context(
        {"ohlcv": {"m5": bars(start, count=12)}},
        as_of=event + timedelta(minutes=10),
        news_items=[{
            "external_id": "n2",
            "headline": "CPI",
            "event_time": event.isoformat(),
            "impact_tier": "CRITICAL",
        }],
    )
    window = context["news_event_windows"][0]
    assert window["response_ready"] is True
    assert window["post_5m_price"] is not None
    assert window["post_30m_price"] is None


def test_news_event_windows_include_long_horizon_reactions():
    from datetime import datetime, timezone, timedelta
    from src.time_series_engine import build_time_series_context

    event = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
    bars = []
    for i in range(0, 24 * 5 + 1):
        ts = event - timedelta(minutes=90) + timedelta(minutes=5 * i)
        px = 3700.0 + i
        bars.append({
            "datetime": ts.isoformat(),
            "open": px - 0.2,
            "high": px + 0.3,
            "low": px - 0.3,
            "close": px,
            "is_final": True,
        })

    ctx = build_time_series_context(
        {"ohlcv": {"m5": bars}},
        as_of=event + timedelta(days=1, minutes=5),
        news_items=[{"external_id": "evt1", "headline": "NFP", "event_time": event.isoformat()}],
    )
    row = ctx["news_event_windows"][0]
    assert "pre_90m_return" in row
    assert "post_4h_return" in row
    assert "next_day_return" in row


def test_time_series_excludes_current_forming_bar_even_when_source_omits_final_flag():
    start = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    data = bars(start, count=3)
    data[-1].pop("is_final")
    context = build_time_series_context(
        {"ohlcv": {"m5": data}},
        as_of=start + timedelta(minutes=11),
    )
    row = context["timeframes"]["m5"]
    assert row["latest_event_time"] == (start + timedelta(minutes=10)).isoformat()
    assert row["latest_final_time"] == (start + timedelta(minutes=5)).isoformat()
    assert row["latest_is_final"] is False
    assert row["final_bars"] == 2


def test_explicit_final_flag_cannot_override_timeframe_close_boundary():
    start = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    data = bars(start, count=2)
    context = build_time_series_context(
        {"ohlcv": {"m5": data}},
        as_of=start + timedelta(minutes=7),
    )
    row = context["timeframes"]["m5"]
    assert row["latest_event_time"] == (start + timedelta(minutes=5)).isoformat()
    assert row["latest_final_time"] == start.isoformat()
    assert row["latest_is_final"] is False


def test_event_study_uses_completed_bar_close_not_bar_open_timestamp():
    start = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    event = start + timedelta(minutes=17)
    context = build_time_series_context(
        {"ohlcv": {"m5": bars(start, count=10)}},
        as_of=event + timedelta(minutes=13),
        news_items=[{
            "external_id": "off-grid-event",
            "headline": "CPI",
            "event_time": event.isoformat(),
        }],
    )

    window = context["news_event_windows"][0]

    assert window["baseline_bar_time"] == (start + timedelta(minutes=10)).isoformat()
    assert window["post_5m_bar_time"] == (start + timedelta(minutes=15)).isoformat()
    assert window["post_5m_bar_time"] != (event + timedelta(minutes=5)).isoformat()
    assert window["measurement_resolution_minutes"] == 5
    assert "completed by each event-window cutoff" in window["measurement_method"]


def test_event_study_does_not_fallback_to_stale_pre_release_baseline():
    start = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    event = start + timedelta(minutes=30)
    context = build_time_series_context(
        {"ohlcv": {"m5": bars(start, count=5)}},
        as_of=event + timedelta(minutes=40),
        news_items=[{
            "external_id": "no-baseline",
            "headline": "CPI",
            "event_time": start - timedelta(minutes=30),
        }],
    )

    window = context["news_event_windows"][0]

    assert window["release_price"] is None
    assert window["post_5m_return"] is None
    assert window["response_ready"] is False
