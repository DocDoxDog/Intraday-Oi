import gzip
from datetime import datetime, timedelta, timezone

from src.analyst_read import build_analyst_read, story_lines, watch_lines
from src.trade_plan_journal import _build_path_summary

NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)


def _series(count, step, start_price=4000.0):
    rows = []
    for i in range(count):
        start = NOW - step * (count - i)
        mid = start_price + (i % 10) * 2.0
        rows.append({"datetime": start.strftime("%Y-%m-%d %H:%M:%S"),
                     "open": mid, "high": mid + 3, "low": mid - 3, "close": mid + 1})
    return rows


def _parsed(price=4010.0):
    return {"cfd_price": price, "observed_at": NOW.isoformat(), "technical_context": {"ohlcv": {
        "m15": _series(96, timedelta(minutes=15)), "h1": _series(72, timedelta(hours=1))}}}


def test_read_places_levels_around_price():
    read = build_analyst_read(_parsed())
    assert all(x["price"] > read["price"] for x in read["resistance"])
    assert all(x["price"] < read["price"] for x in read["support"])
    assert watch_lines(read) and story_lines(read, {})


def test_read_ignores_the_unfinished_bar():
    parsed = _parsed()
    before = build_analyst_read(parsed)
    parsed["technical_context"]["ohlcv"]["m15"].append(
        {"datetime": NOW.strftime("%Y-%m-%d %H:%M:%S"), "open": 4010, "high": 9999, "low": 1, "close": 4010})
    assert build_analyst_read(parsed) == before


def test_read_stays_empty_without_enough_data():
    assert build_analyst_read({"cfd_price": 4000.0}) == {}
    assert watch_lines({}) == [] and story_lines({}, {}) == []


def test_watch_map_never_issues_an_order():
    text = " ".join(watch_lines(build_analyst_read(_parsed())))
    assert not any(word in text for word in ("Entry", "SL", "TP", "BUY", "SELL", "ซื้อ", "ขาย"))


def _path(side, entry, stop, targets, bar):
    parsed = {"observed_at": "2026-12-09T15:19:00+00:00", "technical_context": {"ohlcv": {"m5": [
        {"datetime": "2026-12-09T15:15:00+00:00", **bar}]}}}
    plan = {"plan_id": "p", "as_of": "2026-12-09T15:04:00+00:00", "status": "PENDING", "side": side,
            "entry": entry, "stop": stop, "targets": targets}
    return _build_path_summary(None, parsed, plan)


def test_closed_by_path_records_r_multiple():
    win = _path("SHORT", 100.0, 105.0, [95.0, 90.0], {"open": 99, "high": 100.5, "low": 89, "close": 89.5})
    assert (win["closed_status"], win["r_multiple"]) == ("TP2", 2.0)
    loss = _path("LONG", 100.0, 95.0, [110.0], {"open": 101, "high": 101, "low": 94, "close": 94.5})
    assert (loss["closed_status"], loss["r_multiple"]) == ("SL", -1.0)


def test_options_levels_join_the_same_level_map():
    read = build_analyst_read(_parsed(), extra_levels=[("Call Wall", 4060.0), ("Put Wall", None)])
    names = [n for level in read["resistance"] for n in level["names"]]
    assert "Call Wall" in names


def test_chart_draws_the_levels_the_note_names():
    from src.decision_object import build_decision_object
    from src.desk_voice import render_desk_note
    from src import tv_chart

    labels = []

    class Axis:
        def axhline(self, *args, **kwargs):
            pass

        def text(self, x, y, value, **kwargs):
            labels.append(value)

    parsed = _parsed()
    decision = build_decision_object(parsed, {})
    tv_chart._draw_watch_levels(Axis(), parsed, {}, 0.0, 10_000.0)
    if str(decision.data_truth).upper() in {"STALE", "INVALID"}:
        assert labels == []
        return
    note = render_desk_note(decision)
    assert labels
    assert f"{decision.voice['read']['resistance'][0]['price']:,.2f}" in note


def test_closed_market_never_allows_new_entries():
    from src.data_health import build_data_health

    health = build_data_health({"observed_at": "2027-01-01T09:17:00+00:00"})
    assert health["market_open"] is False and health["new_entries_allowed"] is False
