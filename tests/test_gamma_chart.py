def test_gamma_full_data_trim_keeps_local_and_strongest_distant_rows():
    from src.gamma_chart import _trim_full_rows

    rows = []
    for strike in range(3400, 4101, 5):
        rows.append({"strike": strike, "G1": 0.0})
    for strike in (3310, 4200, 4300):
        rows.append({"strike": strike, "G1": 2_000_000.0})

    context = {"cfd_price": 3775.52}
    trimmed = _trim_full_rows(rows, [{"code": "G1"}], context)

    displayed = [row["strike"] for row in trimmed]
    assert all(abs(strike - 3775.52) <= 125.0 or strike in {4200, 4300, 3310} for strike in displayed)
    assert len(trimmed) < len(rows)
    assert 3310 in displayed
    assert 4200 in displayed
    assert 4300 in displayed


def test_gamma_marker_helper_exists_for_current_price_divider():
    from src.gamma_chart import _draw_current_price_marker

    assert callable(_draw_current_price_marker)


def test_technique_map_gamma_layer_draws_positive_and_negative_blocks():
    from src.smc_chart_v3 import _draw_gamma_blocks

    class Axis:
        def __init__(self):
            self.spans = []
            self.lines = []
            self.labels = []

        def axhspan(self, low, high, **kwargs):
            self.spans.append((low, high, kwargs))

        def axhline(self, level, **kwargs):
            self.lines.append((level, kwargs))

        def text(self, x, y, label, **kwargs):
            self.labels.append((y, label, kwargs))

    axis = Axis()
    parsed = {"raw_series": {"market_state": {"gamma": {"rows": [
        {"strike_cfd": 3590.0, "net_gex": 120.0},
        {"strike_cfd": 3610.0, "net_gex": -240.0},
        {"strike_cfd": 3700.0, "net_gex": 999.0},
    ]}}}}
    _draw_gamma_blocks(axis, parsed, 3580.0, 3620.0)

    assert len(axis.spans) == 2
    assert {label for _, label, _ in axis.labels} == {"+GAMMA 3,590.00", "-GAMMA 3,610.00"}
    assert len(axis.lines) == 4


def test_market_gamma_fallback_fills_missing_side_independently():
    from src.tv_chart import _draw_gamma_blocks

    class Axis:
        def __init__(self):
            self.spans = []
            self.labels = []

        def axhspan(self, low, high, **kwargs):
            self.spans.append((low, high, kwargs))

        def axhline(self, *args, **kwargs):
            pass

        def text(self, *args, **kwargs):
            self.labels.append(args[2])

    axis = Axis()
    state = {"gamma": {
        "positive_concentrations": [{"strike_cfd": 3600.0, "aggregate_gex": 10.0}],
        "negative_concentrations": [],
        "rows": [
            {"strike_cfd": 3590.0, "net_gex": -20.0},
            {"strike_cfd": 3610.0, "net_gex": 30.0},
        ],
    }}
    _draw_gamma_blocks(axis, state, 3580.0, 3620.0)
    assert "+GAMMA 3,610.00" not in axis.labels
    assert "-GAMMA 3,590.00" in axis.labels
