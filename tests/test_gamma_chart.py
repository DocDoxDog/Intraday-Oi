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
