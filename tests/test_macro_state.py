from datetime import datetime, timedelta, timezone


from src import macro_state


NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def _observations(latest: float, step: float, *, age_days: int = 1, count: int = 25):
    end = NOW.date() - timedelta(days=age_days)
    return {
        "observations": [
            {
                "date": (end - timedelta(days=count - 1 - index)).isoformat(),
                "value": latest - step * (count - 1 - index),
            }
            for index in range(count)
        ]
    }


def _healthy_series():
    return {
        "DGS2": _observations(4.20, -0.002),
        "DGS10": _observations(4.40, -0.003),
        "DFII10": _observations(2.00, -0.020),
        "T10YIE": _observations(2.30, 0.001),
        "DFF": _observations(3.90, 0.000),
        "DTWEXBGS": _observations(100.0, -0.050),
    }


def _patch_fetch(monkeypatch, data):
    def fake_fetch(series, api_key=None):
        value = data.get(series)
        if isinstance(value, Exception):
            raise value
        return value or {}
    monkeypatch.setattr(macro_state, "_fetch_series", fake_fetch)


def test_macro_state_requires_fresh_aligned_real_yield_and_usd(monkeypatch):
    _patch_fetch(monkeypatch, _healthy_series())

    result = macro_state.build_macro_state(now=NOW)

    assert result["version"] == "macro-state-v2"
    assert result["status"] == "OK"
    assert result["bias_eligible"] is True
    assert result["macro_bias"] == "GOLD_SUPPORTIVE"
    assert result["data_quality"]["core_aligned"] is True
    assert result["series"]["real_10y"]["direction_5obs"] == "DOWN"
    assert result["series"]["broad_usd"]["direction_5obs"] == "DOWN"
    assert result["series"]["real_10y"]["direction_20obs"] == "DOWN"


def test_stale_core_macro_data_is_not_given_a_directional_label(monkeypatch):
    data = _healthy_series()
    data["DFII10"] = _observations(2.00, -0.020, age_days=20)
    _patch_fetch(monkeypatch, data)

    result = macro_state.build_macro_state(now=NOW)

    assert result["status"] == "PARTIAL"
    assert result["bias_eligible"] is False
    assert result["macro_bias"] == "UNKNOWN"
    assert "real_10y" in result["data_quality"]["series_stale"]


def test_optional_macro_feed_failure_does_not_invalidate_fresh_core(monkeypatch):
    data = _healthy_series()
    data["T10YIE"] = RuntimeError("temporary source failure")
    _patch_fetch(monkeypatch, data)

    result = macro_state.build_macro_state(now=NOW)

    assert result["status"] == "PARTIAL"
    assert result["bias_eligible"] is True
    assert result["macro_bias"] == "GOLD_SUPPORTIVE"
    assert result["failures"] == ["T10YIE:RuntimeError"]


def test_conflicting_real_yield_and_usd_trends_produce_mixed_regime(monkeypatch):
    data = _healthy_series()
    data["DTWEXBGS"] = _observations(100.0, 0.050)
    _patch_fetch(monkeypatch, data)

    result = macro_state.build_macro_state(now=NOW)

    assert result["bias_eligible"] is True
    assert result["macro_bias"] == "MIXED"


def test_insufficient_history_cannot_create_macro_direction(monkeypatch):
    data = _healthy_series()
    data["DFII10"] = _observations(2.00, -0.020, count=4)
    data["DTWEXBGS"] = _observations(100.0, -0.050, count=4)
    _patch_fetch(monkeypatch, data)

    result = macro_state.build_macro_state(now=NOW)

    assert result["bias_eligible"] is False
    assert result["macro_bias"] == "UNKNOWN"
    assert result["series"]["real_10y"]["direction_5obs"] == "UNKNOWN"


def test_short_horizon_reversal_blocks_unqualified_macro_regime(monkeypatch):
    data = _healthy_series()
    end = NOW.date() - timedelta(days=1)

    # The real yield has fallen over the full 20-observation window, but risen
    # over the latest five observations. The short impulse must not override
    # the slower regime without being reported as mixed.
    values = [4.00 - (0.03 * index) for index in range(20)]
    values.extend([3.45, 3.46, 3.47, 3.48, 3.49])
    data["DFII10"] = {
        "observations": [
            {
                "date": (end - timedelta(days=24 - index)).isoformat(),
                "value": value,
            }
            for index, value in enumerate(values)
        ]
    }
    _patch_fetch(monkeypatch, data)

    result = macro_state.build_macro_state(now=NOW)

    real = result["series"]["real_10y"]
    assert real["direction_5obs"] == "UP"
    assert real["direction_20obs"] == "DOWN"
    assert result["bias_eligible"] is True
    assert result["macro_bias"] == "MIXED"
    assert result["data_quality"]["core_horizon_agreement"]["real_10y"] is False
