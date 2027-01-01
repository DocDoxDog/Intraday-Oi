import os
import time

import pytest

from src import tv_chart


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs tzset")
def test_header_time_does_not_depend_on_host_timezone(monkeypatch):
    seen = []

    class Fig:
        def text(self, x, y, value, **kwargs):
            seen.append(value)

    monkeypatch.setenv("TZ", "Asia/Bangkok")
    time.tzset()
    try:
        tv_chart._draw_header(Fig(), {}, "m15", last_bar_time="2026-12-31 21:30:00")
    finally:
        os.environ.pop("TZ", None)
        monkeypatch.undo()
        time.tzset()
    assert seen[0].endswith("04:30 ICT")
