from __future__ import annotations

import json

from scripts import check_cme_reference as checker


SNAPSHOT = {
    "dominant_contract": {"symbol": "GCZ6", "volume": 125000},
    "cvol": 23.4,
    "curve_regime": "CONTANGO",
}
VOLUME_OI = {
    "trade_date": "Friday, 26 Dec 2026",
    "total_open_interest": 412000,
    "dominant_contract": {"month": "DEC 2026", "open_interest": 190000},
}


def test_both_cme_sources_healthy(monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(checker, "fetch_cme_gold_snapshot", lambda: SNAPSHOT)
    monkeypatch.setattr(checker, "fetch_cme_gold_volume_oi", lambda: VOLUME_OI)

    assert checker.main() == 0


def test_quotes_403_does_not_skip_volume_oi_source(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    calls = []

    def unavailable_quotes():
        calls.append("quotes")
        raise RuntimeError("403 Client Error: Forbidden")

    def healthy_voi():
        calls.append("volume_oi")
        return VOLUME_OI

    monkeypatch.setattr(checker, "fetch_cme_gold_snapshot", unavailable_quotes)
    monkeypatch.setattr(checker, "fetch_cme_gold_volume_oi", healthy_voi)

    assert checker.main() == 1
    assert calls == ["quotes", "volume_oi"]
    output = capsys.readouterr()
    report = json.loads(output.out)
    assert report["status"] == "DEGRADED"
    assert report["source_status"]["quotes"]["status"] == "UNAVAILABLE"
    assert report["source_status"]["volume_oi"]["status"] == "OK"
    assert report["unavailable_sources"] == ["quotes"]
    assert "::warning::CME quotes source unavailable" in output.err


def test_volume_oi_403_does_not_hide_healthy_quotes(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(checker, "fetch_cme_gold_snapshot", lambda: SNAPSHOT)

    def unavailable_voi():
        raise PermissionError("403 Forbidden")

    monkeypatch.setattr(checker, "fetch_cme_gold_volume_oi", unavailable_voi)

    assert checker.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["source_status"]["quotes"]["status"] == "OK"
    assert report["source_status"]["volume_oi"]["status"] == "UNAVAILABLE"


def test_both_sources_are_attempted_when_both_fail(monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    calls = []

    def fail_quotes():
        calls.append("quotes")
        raise ConnectionError("blocked")

    def fail_voi():
        calls.append("volume_oi")
        raise TimeoutError("timeout")

    monkeypatch.setattr(checker, "fetch_cme_gold_snapshot", fail_quotes)
    monkeypatch.setattr(checker, "fetch_cme_gold_volume_oi", fail_voi)

    assert checker.main() == 1
    assert calls == ["quotes", "volume_oi"]


def test_non_positive_dominant_volume_degrades_health():
    report = checker.build_health_report(
        {**SNAPSHOT, "dominant_contract": {"symbol": "GCZ6", "volume": 0}},
        VOLUME_OI,
        snapshot_status={"status": "OK", "error": ""},
        volume_oi_status={"status": "OK", "error": ""},
    )
    assert report["status"] == "DEGRADED"
    assert report["invalid_fields"] == ["dominant_volume_must_be_positive"]


def test_step_summary_includes_both_independent_source_statuses(monkeypatch, tmp_path):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(checker, "fetch_cme_gold_snapshot", lambda: SNAPSHOT)

    def unavailable_voi():
        raise RuntimeError("403 Forbidden")

    monkeypatch.setattr(checker, "fetch_cme_gold_volume_oi", unavailable_voi)
    assert checker.main() == 1
    body = summary.read_text(encoding="utf-8")
    assert "CME Gold supplemental reference health" in body
    assert "| quotes | OK | available |" in body
    assert "| volume_oi | UNAVAILABLE | RuntimeError: 403 Forbidden |" in body
    assert "Twelve Data remains the canonical" in body
