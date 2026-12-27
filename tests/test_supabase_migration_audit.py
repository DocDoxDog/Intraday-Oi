from __future__ import annotations

import hashlib
from pathlib import Path

from scripts.audit_supabase_migrations import audit_migrations


def _write(root, name, sql):
    path = root / name
    path.write_text(sql, encoding="utf-8")
    return path


def test_duplicate_versions_are_reported_without_renaming_files(tmp_path):
    _write(tmp_path, "011_first.sql", "create table public.a (id int);")
    _write(tmp_path, "011_second.sql", "create table public.b (id int);")

    report = audit_migrations(tmp_path)

    assert report["duplicate_versions"] == {
        "011": ["011_first.sql", "011_second.sql"]
    }
    assert report["migration_count"] == 2


def test_alter_target_without_create_is_reported(tmp_path):
    _write(tmp_path, "20261201000000_alter.sql", "alter table public.external_table add column x int;")

    report = audit_migrations(tmp_path)

    assert report["missing_alter_dependencies"] == [{
        "migration": "20261201000000_alter.sql",
        "table": "public.external_table",
        "if_exists": False,
    }]


def test_future_create_does_not_satisfy_an_earlier_alter(tmp_path):
    _write(tmp_path, "001_alter.sql", "alter table public.later add column x int;")
    _write(tmp_path, "002_create.sql", "create table public.later (id int);")

    report = audit_migrations(tmp_path)

    assert report["forward_alter_dependencies"] == [{
        "migration": "001_alter.sql",
        "table": "public.later",
        "created_later_in": ["002_create.sql"],
        "if_exists": False,
    }]
    assert report["missing_alter_dependencies"] == []


def test_same_migration_create_before_alter_is_valid(tmp_path):
    _write(
        tmp_path,
        "001_base.sql",
        "create table public.local_table (id int); alter table public.local_table add column x int;",
    )

    report = audit_migrations(tmp_path)

    assert report["missing_alter_dependencies"] == []
    assert report["forward_alter_dependencies"] == []


def test_custom_foreign_key_reference_without_create_is_reported(tmp_path):
    _write(
        tmp_path,
        "001_refs.sql",
        "create table public.child (id int references public.external_parent(id), user_id uuid references auth.users(id));",
    )

    report = audit_migrations(tmp_path)

    assert report["unresolved_references"] == [{
        "migration": "001_refs.sql",
        "references": "public.external_parent",
    }]


def test_forward_foreign_key_reference_is_reported(tmp_path):
    _write(
        tmp_path,
        "001_child.sql",
        "create table public.child (parent_id int references public.parent(id));",
    )
    _write(tmp_path, "002_parent.sql", "create table public.parent (id int primary key);")

    report = audit_migrations(tmp_path)

    assert report["forward_references"] == [{
        "migration": "001_child.sql",
        "references": "public.parent",
        "created_later_in": ["002_parent.sql"],
    }]


def test_policy_targets_and_drop_policy_replacements_are_audited(tmp_path):
    _write(
        tmp_path,
        "001_policy.sql",
        'drop policy if exists "old_policy" on news_bot.raw_events; '
        'create policy "new_policy" on news_bot.raw_events for all using (true);',
    )

    report = audit_migrations(tmp_path)

    assert report["unmanaged_policy_targets"] == [{
        "migration": "001_policy.sql",
        "table": "news_bot.raw_events",
    }]
    assert report["drop_policies"] == [{
        "migration": "001_policy.sql",
        "policy": "old_policy",
        "table": "news_bot.raw_events",
    }]


def test_destructive_ddl_is_reported_separately(tmp_path):
    _write(
        tmp_path,
        "001_drop.sql",
        "drop table if exists public.old_table; drop function public.old_fn();",
    )

    report = audit_migrations(tmp_path)

    assert report["destructive_operations"] == [
        {"migration": "001_drop.sql", "kind": "TABLE", "name": "public.old_table"},
        {"migration": "001_drop.sql", "kind": "FUNCTION", "name": "public.old_fn"},
    ]


def test_sha256_manifest_and_strict_mode_findings_are_deterministic(tmp_path):
    sql = "create table public.sample (id int);\n"
    path = _write(tmp_path, "001_sample.sql", sql)

    report = audit_migrations(tmp_path)

    assert report["migrations"][0]["file"] == path.name
    assert report["migrations"][0]["sha256"] == hashlib.sha256(sql.encode()).hexdigest()
    assert report["blocking_finding_count"] == 0


def test_guarded_alter_without_creator_is_review_only_not_a_blocker(tmp_path):
    _write(
        tmp_path,
        "001_guarded.sql",
        "alter table if exists public.external_optional add column x int;",
    )

    report = audit_migrations(tmp_path)

    assert report["guarded_alter_dependencies"] == [{
        "migration": "001_guarded.sql",
        "table": "public.external_optional",
    }]
    assert report["missing_alter_dependencies"] == []
    assert report["blocking_finding_count"] == 0


def test_create_schema_keeps_unqualified_schema_name(tmp_path):
    _write(tmp_path, "001_schema.sql", "create schema if not exists news_bot;")
    report = audit_migrations(tmp_path)
    assert report["migrations"][0]["creates_schemas"] == ["news_bot"]


def test_alter_table_if_exists_only_modifier_order_is_parsed(tmp_path):
    _write(
        tmp_path,
        "001_guarded_only.sql",
        "alter table if exists only public.external_table add column x int;",
    )
    report = audit_migrations(tmp_path)
    assert report["guarded_alter_dependencies"] == [{
        "migration": "001_guarded_only.sql",
        "table": "public.external_table",
    }]


def test_unquoted_policy_names_are_detected(tmp_path):
    _write(
        tmp_path,
        "001_unquoted_policy.sql",
        "drop policy if exists old_policy on news_bot.raw_events; "
        "create policy new_policy on news_bot.raw_events for all using (true);",
    )
    report = audit_migrations(tmp_path)
    assert report["unmanaged_policy_targets"] == [{
        "migration": "001_unquoted_policy.sql",
        "table": "news_bot.raw_events",
    }]
    assert report["drop_policies"] == [{
        "migration": "001_unquoted_policy.sql",
        "policy": "old_policy",
        "table": "news_bot.raw_events",
    }]


def test_forward_fk_reference_in_same_file_is_reported(tmp_path):
    _write(
        tmp_path,
        "001_same_file_forward_fk.sql",
        "create table public.child (parent_id int references public.parent(id)); "
        "create table public.parent (id int primary key);",
    )
    report = audit_migrations(tmp_path)
    assert report["forward_references"] == [{
        "migration": "001_same_file_forward_fk.sql",
        "references": "public.parent",
        "created_later_in": ["001_same_file_forward_fk.sql"],
    }]


def test_policy_before_same_file_table_create_is_forward_dependency(tmp_path):
    _write(
        tmp_path,
        "001_same_file_forward_policy.sql",
        "create policy child_policy on public.child for all using (true); "
        "create table public.child (id int);",
    )
    report = audit_migrations(tmp_path)
    assert report["forward_policy_dependencies"] == [{
        "migration": "001_same_file_forward_policy.sql",
        "table": "public.child",
        "created_later_in": ["001_same_file_forward_policy.sql"],
    }]


def test_policy_before_later_migration_table_create_is_forward_dependency(tmp_path):
    _write(
        tmp_path,
        "001_policy.sql",
        "create policy child_policy on public.child for all using (true);",
    )
    _write(tmp_path, "002_child.sql", "create table public.child (id int);")
    report = audit_migrations(tmp_path)
    assert report["forward_policy_dependencies"] == [{
        "migration": "001_policy.sql",
        "table": "public.child",
        "created_later_in": ["002_child.sql"],
    }]


def test_real_repository_migrations_report_known_replay_blockers():
    repo_root = Path(__file__).resolve().parents[1]
    report = audit_migrations(repo_root / "supabase" / "migrations")

    assert report["migration_count"] >= 38
    assert "011" in report["duplicate_versions"]
    assert any(
        finding["table"] == "public.user_entitlements"
        for finding in report["missing_alter_dependencies"]
    )
    assert any(
        finding["references"] == "public.news_events"
        for finding in report["unresolved_references"]
    )
    assert any(
        finding["table"] == "news_bot.raw_events"
        for finding in report["unmanaged_policy_targets"]
    )
    assert report["blocking_finding_count"] > 0


def test_real_repository_migrations_create_market_bars_research_warehouse():
    repo_root = Path(__file__).resolve().parents[1]
    report = audit_migrations(repo_root / "supabase" / "migrations")

    creators = [
        migration for migration in report["migrations"]
        if "public.market_bars" in migration["creates"]
    ]
    assert any(
        migration["file"] == (
            "supabase/migrations/20261008120000_flow_intelligence_backbone_v1.sql"
        )
        for migration in creators
    )
