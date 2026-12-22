from datetime import datetime, UTC

from src import plan_outcome_engine as engine
from src.data_hygiene import inspect_ohlcv


class _Client:
    def __init__(self, fail=False):
        self.rows, self.fail = [], fail

    def table(self, name):
        assert name == "quant_trade_reviews"
        return self

    def upsert(self, row, **_):
        self.rows.append(row)
        return self

    def execute(self):
        if self.fail:
            raise RuntimeError("down")


def _result(tag):
    return {"gross_r": -1.0, "outcome_snapshot": {"failure_tag": tag, "bar_coverage_pct": 101}}


def test_classified_stop_out_is_stored_with_table_names():
    client = _Client()
    assert engine._save_review(client, "id", _result("DATA_ARTIFACT"), datetime.now(UTC))
    assert client.rows[0]["failure_type"] == "DATA_OR_BASIS_ARTIFACT"
    assert client.rows[0]["bar_coverage_pct"] == 100.0


def test_pending_review_is_skipped_and_errors_do_not_raise():
    client = _Client()
    assert engine._save_review(client, "id", _result("PENDING_HORIZON"), datetime.now(UTC))
    assert not client.rows
    assert not engine._save_review(_Client(fail=True), "id", _result("DIRECTION_WRONG"), datetime.now(UTC))


def test_stuck_feed_is_reported_and_normal_bars_are_not():
    bar = {"open": 1, "high": 2, "low": 1, "close": 1.5}
    assert inspect_ohlcv({"m15": [bar] * 4})["m15"]["frozen"]
    moving = [{**bar, "close": 100 + i * 0.1} for i in range(40)]
    assert inspect_ohlcv({"m15": moving}) == {}
