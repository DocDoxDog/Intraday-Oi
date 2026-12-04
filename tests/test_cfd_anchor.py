from src.cfd_anchor import build_cfd_price_anchor, futures_to_cfd


def test_snapshot_basis_anchor_converts_levels():
    parsed = {"future_price": 3700, "cfd_price": 3675, "basis_diff": 25}
    anchor = build_cfd_price_anchor(parsed)
    assert anchor["status"] == "VALID"
    assert anchor["lock_scope"] == "SAME_SNAPSHOT"
    assert futures_to_cfd(3725, anchor) == 3700


def test_missing_basis_derives_from_futures_and_cfd():
    parsed = {"future_price": 3700, "cfd_price": 3675}
    anchor = build_cfd_price_anchor(parsed)
    assert anchor["basis_futures_minus_cfd"] == 25
