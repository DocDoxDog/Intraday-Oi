from datetime import datetime, timedelta, timezone

from src.bias_journal import grade, review_lines

T0 = datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc)
ROW = {"as_of": T0.isoformat(), "side": "UP", "price": 4300, "target": 4320, "invalidation": 4290}


def _bar(minutes, high, low, close):
    return {"datetime": (T0 + timedelta(minutes=minutes)).isoformat(), "high": high, "low": low, "close": close}


def test_grading_order_and_horizon():
    later = T0 + timedelta(hours=5)
    assert grade(ROW, [_bar(0, 4321, 4299, 4320)], later) == "HIT"
    assert grade(ROW, [_bar(0, 4321, 4289, 4300)], later) == "MISS"
    assert grade(ROW, [_bar(0, 4305, 4295, 4304)], later) == "DRIFT_RIGHT"
    assert grade(ROW, [_bar(0, 4305, 4295, 4304)], T0 + timedelta(hours=1)) is None
    assert grade(ROW, [], later) == "UNGRADED"


def test_bars_before_the_call_are_ignored():
    assert grade(ROW, [_bar(-15, 4400, 4200, 4300)], T0 + timedelta(minutes=30)) is None


def test_scorecard_hidden_until_sample_is_large_enough():
    review = {"previous": {**ROW, "outcome": "MISS"}, "right": 3, "total": 5}
    text = " ".join(review_lines(review, "DOWN"))
    assert "ผมพลาด" in text and "กลับความคิด" in text and "3/5" not in text


class _Query:
    def __init__(self, rows):
        self.rows, self.action, self.data = rows, None, rows

    def select(self, *_):
        return self

    def order(self, *_, **__):
        return self

    def limit(self, *_):
        return self

    def insert(self, row):
        self.rows.append(row)
        return self

    def update(self, values):
        self.action = values
        return self

    def eq(self, key, value):
        for row in self.rows:
            if row[key] == value:
                row.update(self.action)
        return self

    def execute(self):
        return self


class _Client:
    def __init__(self):
        self.rows = []

    def table(self, _):
        return _Query(self.rows)


def test_same_view_is_stored_once():
    from src.bias_journal import update_journal
    from src.decision_object import build_decision_object

    parsed = {
        "cfd_price": 4300.0, "future_price": 4310.0, "observed_at": datetime.now(timezone.utc).isoformat(),
        "raw_series": {"market_state": {"data_health": {"status": "OK"}, "technical": {"h4": {"trend": "bullish"}, "h1": {"trend": "bullish"}}}},
    }
    client = _Client()
    decision = build_decision_object(parsed, {})
    update_journal(client, parsed, decision)
    update_journal(client, parsed, decision)
    assert len(client.rows) == 1 and client.rows[0]["side"] == "UP"
