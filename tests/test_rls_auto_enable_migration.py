from pathlib import Path
import re


MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "supabase"
    / "migrations"
    / "20261225160000_revoke_client_execute_rls_auto_enable.sql"
)


def test_rls_auto_enable_migration_revokes_only_client_execution() -> None:
    sql = " ".join(MIGRATION_PATH.read_text(encoding="utf-8").lower().split())

    assert "to_regprocedure('public.rls_auto_enable()')" in sql
    revoke_statements = re.findall(r"revoke\s+execute\s+on\s+function[^;]+;", sql)
    assert len(revoke_statements) == 1
    assert "from public, anon, authenticated" in revoke_statements[0]
    assert "service_role" not in revoke_statements[0]

    # The event-trigger function and its attachment must remain intact.
    assert "drop function" not in sql
    assert "drop event trigger" not in sql
    assert "disable event trigger" not in sql
