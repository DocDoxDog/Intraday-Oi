from __future__ import annotations

import pytest

from scripts.enforce_supabase_persistence_gate import evaluate_gate, main


def test_healthy_core_and_matching_project_pass():
    result = evaluate_gate(
        overall_status="HEALTHY",
        core_status="HEALTHY",
        identity_status="MATCH",
    )

    assert result.passed is True
    assert result.errors == ()
    assert result.warnings == ()


@pytest.mark.parametrize(
    "identity", ["UNKNOWN", "NOT_CONFIGURED", "MISMATCH", "UNVERIFIABLE"]
)
def test_gate_fails_closed_when_project_identity_is_not_a_match(identity):
    result = evaluate_gate(
        overall_status="HEALTHY",
        core_status="HEALTHY",
        identity_status=identity,
    )

    assert result.passed is False
    assert any("project identity" in error.lower() for error in result.errors)


def test_gate_fails_when_core_persistence_is_degraded():
    result = evaluate_gate(
        overall_status="DEGRADED",
        core_status="DEGRADED",
        identity_status="MATCH",
    )

    assert result.passed is False
    assert any("core persistence" in error.lower() for error in result.errors)


@pytest.mark.parametrize("overall", ["UNKNOWN", "DEGRADED", "FAILED", ""])
def test_gate_fails_for_unrecognized_or_degraded_overall_status(overall):
    result = evaluate_gate(
        overall_status=overall,
        core_status="HEALTHY",
        identity_status="MATCH",
    )

    assert result.passed is False
    assert any("overall status" in error.lower() for error in result.errors)


def test_partial_optional_tables_warn_but_allow_healthy_core():
    result = evaluate_gate(
        overall_status="PARTIAL",
        core_status="HEALTHY",
        identity_status="MATCH",
    )

    assert result.passed is True
    assert result.errors == ()
    assert len(result.warnings) == 1


def test_main_writes_explicit_fail_result_to_github_summary(
    monkeypatch, tmp_path, capsys
):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("OI_SUPABASE_PREFLIGHT_STATUS", "HEALTHY")
    monkeypatch.setenv("OI_SUPABASE_PREFLIGHT_CRITICAL_STATUS", "HEALTHY")
    monkeypatch.setenv("OI_SUPABASE_PROJECT_IDENTITY_STATUS", "NOT_CONFIGURED")

    assert main() == 1
    assert "Gate result: **FAIL**" in summary.read_text(encoding="utf-8")
    assert "Project identity: **NOT_CONFIGURED**" in summary.read_text(encoding="utf-8")
    assert "::error::" in capsys.readouterr().out


def test_main_passes_partial_with_identity_match(monkeypatch, tmp_path, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("OI_SUPABASE_PREFLIGHT_STATUS", "PARTIAL")
    monkeypatch.setenv("OI_SUPABASE_PREFLIGHT_CRITICAL_STATUS", "HEALTHY")
    monkeypatch.setenv("OI_SUPABASE_PROJECT_IDENTITY_STATUS", "MATCH")

    assert main() == 0
    output = capsys.readouterr().out
    assert "SUPABASE_PERSISTENCE_GATE=PASS" in output
    assert "::warning::" in output
    assert "Gate result: **PASS**" in summary.read_text(encoding="utf-8")
