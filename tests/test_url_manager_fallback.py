from __future__ import annotations

import os
from pathlib import Path

from src import url_manager


VALID_URL = (
    "https://cmegroup-tools.quikstrike.net/User/QuikStrikeView.aspx?"
    "pid=40&pf=6&viewitemid=IntegratedV2VExpectedRange"
    "&insid=266291450&qsid=96cedcad-db96-4ede-b084-7d4447ea68f3"
)


def test_local_quikstrike_cache_accepts_only_cme_oi_view_urls(tmp_path, monkeypatch):
    monkeypatch.setenv("QUIKSTRIKE_LOCAL_URL_CACHE_PATH", str(tmp_path / "url.cache"))
    monkeypatch.setattr(url_manager, "get_client", lambda: None)
    manager = url_manager.UrlManager()

    assert manager._is_valid_cached_url(VALID_URL)
    assert not manager._is_valid_cached_url(
        "https://example.com/User/QuikStrikeView.aspx?insid=123&qsid=abc"
    )
    assert not manager._is_valid_cached_url(
        "https://cmegroup-tools.quikstrike.net/Error/ErrorPage.aspx?insid=123&qsid=abc"
    )
    assert not manager._is_valid_cached_url(
        "http://cmegroup-tools.quikstrike.net/User/QuikStrikeView.aspx?insid=123&qsid=abc"
    )


def test_url_manager_uses_validated_local_url_when_app_config_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("QUIKSTRIKE_LOCAL_URL_CACHE_PATH", str(tmp_path / "url.cache"))
    monkeypatch.setenv(
        "QUIKSTRIKE_URL",
        "https://cmegroup-tools.quikstrike.net/Error/ErrorPage.aspx?MSG=expired",
    )
    monkeypatch.setenv("QUIKSTRIKE_PREFER_ENV_URL", "1")
    monkeypatch.setattr(
        url_manager,
        "get_client",
        lambda: (_ for _ in ()).throw(RuntimeError("app_config missing")),
    )
    manager = url_manager.UrlManager()
    assert manager.save_local_url(VALID_URL)

    validation_calls = []
    manager.validate = lambda value: validation_calls.append(value) or value == VALID_URL
    manager.discover = lambda: (_ for _ in ()).throw(
        AssertionError("discover should not run when the encrypted cache has a valid URL")
    )

    assert manager.get_url() == VALID_URL
    assert validation_calls == [
        "https://cmegroup-tools.quikstrike.net/Error/ErrorPage.aspx?MSG=expired",
        VALID_URL,
    ]


def test_url_manager_saves_local_fallback_when_supabase_config_store_is_unavailable(tmp_path, monkeypatch):
    cache_path = tmp_path / "url.cache"
    monkeypatch.setenv("QUIKSTRIKE_LOCAL_URL_CACHE_PATH", str(cache_path))
    monkeypatch.setattr(
        url_manager,
        "get_client",
        lambda: (_ for _ in ()).throw(RuntimeError("app_config missing")),
    )
    manager = url_manager.UrlManager()

    manager.save_url(VALID_URL)

    assert manager.get_local_saved_url() == VALID_URL
    if os.name == "posix":
        assert cache_path.stat().st_mode & 0o777 == 0o600


def test_url_manager_ignores_corrupt_or_malformed_local_cache(tmp_path, monkeypatch):
    cache_path = tmp_path / "url.cache"
    cache_path.write_text("not a quikstrike URL", encoding="utf-8")
    monkeypatch.setenv("QUIKSTRIKE_LOCAL_URL_CACHE_PATH", str(cache_path))
    monkeypatch.setattr(url_manager, "get_client", lambda: None)

    manager = url_manager.UrlManager()

    assert manager.get_local_saved_url() is None


def test_quikstrike_session_identifiers_are_redacted_before_logging():
    from src.url_manager import _redact_quikstrike_url

    qsid = "96cedcad-db96-4ede-b084-7d4447ea68f3"
    insid = "266291450"
    redacted = _redact_quikstrike_url(VALID_URL)

    assert f"qsid={qsid}" not in redacted
    assert f"insid={insid}" not in redacted
    assert "qsid=REDACTED" in redacted
    assert "insid=REDACTED" in redacted


def test_local_quikstrike_cache_requires_guid_qsid(tmp_path, monkeypatch):
    monkeypatch.setenv("QUIKSTRIKE_LOCAL_URL_CACHE_PATH", str(tmp_path / "url.cache"))
    monkeypatch.setattr(url_manager, "get_client", lambda: None)
    manager = url_manager.UrlManager()
    invalid = VALID_URL.replace(
        "96cedcad-db96-4ede-b084-7d4447ea68f3",
        "not-a-session-id",
    )
    assert not manager._is_valid_cached_url(invalid)
