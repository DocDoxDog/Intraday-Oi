from datetime import datetime, timezone, timedelta
from src.supabase_client import _bar_is_final


def test_bar_is_final_only_after_interval_close():
    stamp = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    assert _bar_is_final(stamp.isoformat(), "m5", stamp + timedelta(minutes=4, seconds=59)) is False
    assert _bar_is_final(stamp.isoformat(), "m5", stamp + timedelta(minutes=5)) is True
    assert _bar_is_final(stamp.isoformat(), "h1", stamp + timedelta(minutes=59)) is False
    assert _bar_is_final(stamp.isoformat(), "h1", stamp + timedelta(hours=1)) is True
