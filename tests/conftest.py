import os

import pytest

# Older tests assert the previous long-report wording.
os.environ.setdefault("OI_CARD_STYLE", "classic")


@pytest.fixture(autouse=True)
def _isolated_recipient_files(tmp_path, monkeypatch):
    """Keep delivery tests from leaking quarantine state into later runs."""
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_CACHE_PATH", str(tmp_path / "recipients.json"))
    monkeypatch.setenv("OI_TELEGRAM_RECIPIENT_QUARANTINE_PATH", str(tmp_path / "quarantine.json"))
