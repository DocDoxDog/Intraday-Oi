from __future__ import annotations

import pytest

from src.supabase_project_identity import (
    SupabaseProjectIdentityError,
    extract_supabase_project_ref,
    validate_supabase_project_identity,
)

EXPECTED = "rkrzwvplorbwvzgpcokw"
EXPECTED_URL = f"https://{EXPECTED}.supabase.co"


def test_extract_project_ref_from_standard_supabase_url():
    assert extract_supabase_project_ref(EXPECTED_URL) == EXPECTED


def test_identity_matches_expected_project():
    result = validate_supabase_project_identity(EXPECTED_URL, EXPECTED)
    assert result == {
        "status": "MATCH",
        "expected_ref": EXPECTED,
        "actual_ref": EXPECTED,
    }


def test_identity_rejects_a_different_supabase_project():
    with pytest.raises(SupabaseProjectIdentityError) as caught:
        validate_supabase_project_identity(
            "https://aaaaaaaaaaaaaaaaaaaa.supabase.co",
            EXPECTED,
        )
    assert caught.value.code == "SUPABASE_PROJECT_IDENTITY_MISMATCH"
    assert caught.value.expected_ref == EXPECTED
    assert caught.value.actual_ref == "aaaaaaaaaaaaaaaaaaaa"


def test_identity_fails_closed_for_unverifiable_custom_host():
    with pytest.raises(SupabaseProjectIdentityError) as caught:
        validate_supabase_project_identity("https://db.example.com", EXPECTED)
    assert caught.value.code == "SUPABASE_PROJECT_IDENTITY_UNVERIFIABLE"


def test_identity_is_backward_compatible_when_no_expected_ref_is_configured():
    result = validate_supabase_project_identity(EXPECTED_URL, None)
    assert result["status"] == "NOT_CONFIGURED"
    assert result["actual_ref"] == EXPECTED


def test_runtime_supabase_client_blocks_writes_to_wrong_project(monkeypatch):
    import src.supabase_client as client_module

    called = []
    monkeypatch.setenv(
        "SUPABASE_URL",
        "https://aaaaaaaaaaaaaaaaaaaa.supabase.co",
    )
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-only-not-a-real-key")
    monkeypatch.setenv("OI_EXPECTED_SUPABASE_PROJECT_REF", EXPECTED)
    monkeypatch.setattr(
        client_module,
        "create_client",
        lambda *args, **kwargs: called.append((args, kwargs)),
    )

    with pytest.raises(SupabaseProjectIdentityError):
        client_module.get_client()

    assert called == []


def test_runtime_supabase_client_creates_client_for_the_expected_project(monkeypatch):
    import src.supabase_client as client_module

    sentinel = object()
    calls = []
    monkeypatch.setenv("SUPABASE_URL", EXPECTED_URL)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-only-not-a-real-key")
    monkeypatch.setenv("OI_EXPECTED_SUPABASE_PROJECT_REF", EXPECTED)
    monkeypatch.setattr(
        client_module,
        "create_client",
        lambda url, key: calls.append((url, key)) or sentinel,
    )

    assert client_module.get_client() is sentinel
    assert calls == [(EXPECTED_URL, "test-only-not-a-real-key")]


def test_identity_rejects_non_https_and_nonstandard_ports():
    with pytest.raises(SupabaseProjectIdentityError) as caught:
        validate_supabase_project_identity(
            "http://rkrzwvplorbwvzgpcokw.supabase.co",
            EXPECTED,
        )
    assert caught.value.code == "SUPABASE_PROJECT_IDENTITY_UNVERIFIABLE"

    with pytest.raises(SupabaseProjectIdentityError) as caught:
        validate_supabase_project_identity(
            "https://rkrzwvplorbwvzgpcokw.supabase.co:8443",
            EXPECTED,
        )
    assert caught.value.code == "SUPABASE_PROJECT_IDENTITY_UNVERIFIABLE"
