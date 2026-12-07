from src.main import _filter_telegram_recipients


def test_telegram_cooldown_failure_fails_open_for_authorized_recipients():
    calls = []

    def unavailable(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError("supabase unavailable")

    eligible, skipped = _filter_telegram_recipients(
        ["100", "200", "100", ""],
        30,
        force_notify=False,
        can_notify_fn=unavailable,
    )

    assert eligible == ["100", "200", "100"]
    assert skipped == []
    assert len(calls) == 3


def test_telegram_cooldown_still_respects_authorized_recipient_state():
    def can_notify(platform, cooldown_minutes, *, recipient_id):
        return (recipient_id == "100", 0.0 if recipient_id == "100" else 120.0)

    eligible, skipped = _filter_telegram_recipients(
        ["100", "200"],
        30,
        force_notify=False,
        can_notify_fn=can_notify,
    )

    assert eligible == ["100"]
    assert skipped == [("200", 120.0)]
