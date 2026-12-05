import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import importlib.util

import pytest


if importlib.util.find_spec("hypothesis") is None:
    pytest.skip("research-only Hypothesis dependency is not installed", allow_module_level=True)

from hypothesis import given, strategies as st


SPEC = importlib.util.spec_from_file_location(
    "cleanup_storage",
    Path(__file__).resolve().parents[1] / "scripts" / "cleanup_storage.py",
)
cs = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(cs)

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)


@given(st.integers(min_value=0, max_value=50))
def test_age_rule_never_selects_undated_objects(count):
    files = [
        {"path": "unknown", "size": 1, "created": None},
        *[
            {
                "path": str(i),
                "size": 1,
                "created": NOW - timedelta(days=30 + i),
            }
            for i in range(count)
        ],
    ]
    chosen = cs.select(files, older_than_days=14, now=NOW)
    assert "unknown" not in {item["path"] for item in chosen}
