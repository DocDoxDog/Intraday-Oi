from pathlib import Path


def test_telegram_analysis_requires_execution_gate_before_entry_prices():
    source = Path(__file__).resolve().parents[1] / "src" / "telegram.py"
    text = source.read_text(encoding="utf-8")

    assert "primary_execution_ready = bool(primary_setup.get(\"execution_ready\"))" in text
    assert "and primary_execution_ready" in text
