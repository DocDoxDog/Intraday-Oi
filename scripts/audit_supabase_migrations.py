"""Static, read-only audit of the repository's Supabase SQL migrations.

This utility does not connect to Supabase, execute SQL, edit migration files, or
repair remote migration history. Findings are evidence for a human-reviewed
reconciliation plan, not an automatically executable deployment plan.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

_IDENTIFIER = r'(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*)(?:\.(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*))?'
_POLICY_NAME = r'(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*)'
_VERSION_RE = re.compile(r"^(?P<version>\d+)_")
_BUILTIN_SCHEMAS = {
    "auth",
    "extensions",
    "graphql",
    "graphql_public",
    "pgbouncer",
    "realtime",
    "storage",
    "supabase_migrations",
    "vault",
}
_CREATE_TABLE_RE = re.compile(
    rf"\bcreate\s+(?:unlogged\s+)?table\s+(?:if\s+not\s+exists\s+)?(?P<name>{_IDENTIFIER})",
    re.IGNORECASE,
)
_ALTER_TABLE_RE = re.compile(
    rf"\balter\s+table\s+(?:(?P<if_exists>if\s+exists)\s+)?(?:only\s+)?(?P<name>{_IDENTIFIER})",
    re.IGNORECASE,
)
_REFERENCE_RE = re.compile(
    rf"\breferences\s+(?P<name>{_IDENTIFIER})",
    re.IGNORECASE,
)
_POLICY_RE = re.compile(
    rf"\b(?:create|drop)\s+policy\s+(?:if\s+exists\s+)?(?P<policy>{_POLICY_NAME})\s+on\s+(?P<name>{_IDENTIFIER})",
    re.IGNORECASE,
)
_DROP_POLICY_RE = re.compile(
    rf"\bdrop\s+policy\s+(?:if\s+exists\s+)?(?P<policy>{_POLICY_NAME})\s+on\s+(?P<name>{_IDENTIFIER})",
    re.IGNORECASE,
)
_DROP_RE = re.compile(
    rf"\bdrop\s+(?P<kind>table|schema|function|trigger|type)\s+(?:if\s+exists\s+)?(?P<name>{_IDENTIFIER})",
    re.IGNORECASE,
)
_CREATE_SCHEMA_RE = re.compile(
    rf"\bcreate\s+schema\s+(?:if\s+not\s+exists\s+)?(?P<name>{_IDENTIFIER})",
    re.IGNORECASE,
)
_RLS_RE = re.compile(
    rf"\balter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?(?P<name>{_IDENTIFIER})\s+enable\s+row\s+level\s+security",
    re.IGNORECASE,
)



def _strip_comments(sql: str) -> str:
    """Remove SQL comments for approximate DDL token scanning."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"(?m)--[^\n]*$", " ", sql)


def _canonical_name(value: str) -> str:
    parts = [part.strip('"').lower() for part in value.split(".")]
    if len(parts) == 1:
        return "public." + parts[0]
    return ".".join(parts)


def _canonical_schema_name(value: str) -> str:
    """Normalize a CREATE SCHEMA name without assuming the public schema."""
    return value.strip('"').lower()


def _version(path: Path) -> str | None:
    match = _VERSION_RE.match(path.name)
    return match.group("version") if match else None


def _scan_file(path: Path, root: Path, order: int) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    sql = _strip_comments(raw)
    version = _version(path)
    creates = [
        {"name": _canonical_name(match.group("name")), "offset": match.start()}
        for match in _CREATE_TABLE_RE.finditer(sql)
    ]
    alters = [
        {
            "name": _canonical_name(match.group("name")),
            "offset": match.start(),
            "if_exists": bool(match.group("if_exists")),
        }
        for match in _ALTER_TABLE_RE.finditer(sql)
    ]
    references = [
        {"name": _canonical_name(match.group("name")), "offset": match.start()}
        for match in _REFERENCE_RE.finditer(sql)
    ]
    policies = [
        {
            "name": _canonical_name(match.group("name")),
            "policy": match.group("policy").strip('"'),
            "offset": match.start(),
        }
        for match in _POLICY_RE.finditer(sql)
    ]
    drops_policy = [
        {
            "policy": match.group("policy").strip('"'),
            "table": _canonical_name(match.group("name")),
        }
        for match in _DROP_POLICY_RE.finditer(sql)
    ]
    drops = [
        {
            "kind": match.group("kind").upper(),
            "name": _canonical_name(match.group("name")),
        }
        for match in _DROP_RE.finditer(sql)
    ]
    return {
        "file": str(path.relative_to(root)),
        "version": version,
        "order": order,
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "bytes": len(raw.encode("utf-8")),
        "creates": creates,
        "alters": alters,
        "references": references,
        "policy_targets": policies,
        "drop_policies": drops_policy,
        "destructive_drops": drops,
        "creates_schemas": [
            _canonical_schema_name(match.group("name"))
            for match in _CREATE_SCHEMA_RE.finditer(sql)
        ],
        "rls_enabled_tables": [
            _canonical_name(match.group("name"))
            for match in _RLS_RE.finditer(sql)
        ],
        "has_security_definer": bool(
            re.search(r"\bsecurity\s+definer\b", sql, flags=re.IGNORECASE)
        ),
        "grant_revoke_count": len(
            re.findall(r"\b(?:grant|revoke)\b", sql, flags=re.IGNORECASE)
        ),
    }


def audit_migrations(migration_dir: Path) -> dict[str, Any]:
    """Return deterministic structural findings for every SQL migration file."""
    root = migration_dir.resolve()
    paths = sorted(root.glob("*.sql"), key=lambda item: item.name)
    records = [_scan_file(path, root, order) for order, path in enumerate(paths)]

    versions: dict[str, list[str]] = defaultdict(list)
    creators: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if record["version"] is not None:
            versions[record["version"]].append(record["file"])
        for table in record["creates"]:
            creators[table["name"]].append({
                "file": record["file"],
                "order": record["order"],
                "offset": table["offset"],
            })

    duplicate_versions = {
        version: files for version, files in sorted(versions.items()) if len(files) > 1
    }
    missing_alter_dependencies: list[dict[str, Any]] = []
    guarded_alter_dependencies: list[dict[str, Any]] = []
    forward_alter_dependencies: list[dict[str, Any]] = []
    unresolved_references: list[dict[str, Any]] = []
    forward_references: list[dict[str, Any]] = []
    unmanaged_policy_targets: list[dict[str, Any]] = []
    forward_policy_dependencies: list[dict[str, Any]] = []
    drop_policies: list[dict[str, Any]] = []
    destructive_operations: list[dict[str, Any]] = []

    for record in records:
        order = record["order"]
        for target in record["alters"]:
            known_creators = creators.get(target["name"], [])
            earlier = [
                creator for creator in known_creators
                if creator["order"] < order
                or (
                    creator["order"] == order
                    and creator["offset"] < target["offset"]
                )
            ]
            if not earlier:
                if known_creators:
                    forward_alter_dependencies.append({
                        "migration": record["file"],
                        "table": target["name"],
                        "created_later_in": [
                            creator["file"] for creator in known_creators
                        ],
                        "if_exists": target["if_exists"],
                    })
                elif target["if_exists"]:
                    # ALTER TABLE IF EXISTS can silently become a no-op when
                    # the external table is absent. Track it for review, but
                    # don't label it a hard replay blocker by itself.
                    guarded_alter_dependencies.append({
                        "migration": record["file"],
                        "table": target["name"],
                    })
                else:
                    missing_alter_dependencies.append({
                        "migration": record["file"],
                        "table": target["name"],
                        "if_exists": False,
                    })

        for target in record["references"]:
            name = target["name"]
            if name in creators:
                created_before_reference = any(
                    creator["order"] < order
                    or (
                        creator["order"] == order
                        and creator["offset"] < target["offset"]
                    )
                    for creator in creators[name]
                )
                if not created_before_reference:
                    forward_references.append({
                        "migration": record["file"],
                        "references": name,
                        "created_later_in": [creator["file"] for creator in creators[name]],
                    })
            elif name.split(".", 1)[0] not in _BUILTIN_SCHEMAS:
                unresolved_references.append({
                    "migration": record["file"],
                    "references": name,
                })

        for target in record["policy_targets"]:
            name = target["name"]
            created_before_policy = any(
                creator["order"] < order
                or (
                    creator["order"] == order
                    and creator["offset"] < target["offset"]
                )
                for creator in creators.get(name, [])
            )
            if created_before_policy:
                continue
            if creators.get(name):
                finding = {
                    "migration": record["file"],
                    "table": name,
                    "created_later_in": [creator["file"] for creator in creators[name]],
                }
                if finding not in forward_policy_dependencies:
                    forward_policy_dependencies.append(finding)
            else:
                finding = {
                    "migration": record["file"],
                    "table": name,
                }
                if finding not in unmanaged_policy_targets:
                    unmanaged_policy_targets.append(finding)

        for item in record["drop_policies"]:
            drop_policies.append({"migration": record["file"], **item})
        for item in record["destructive_drops"]:
            destructive_operations.append({"migration": record["file"], **item})

    result = {
        "audit_version": "supabase-migration-audit-v1",
        "migration_count": len(records),
        "migrations": [
            {
                "file": record["file"],
                "version": record["version"],
                "sha256": record["sha256"],
                "bytes": record["bytes"],
                "creates": sorted({item["name"] for item in record["creates"]}),
                "alters": sorted({item["name"] for item in record["alters"]}),
                "creates_schemas": record["creates_schemas"],
                "rls_enabled_tables": sorted(set(record["rls_enabled_tables"])),
                "has_security_definer": record["has_security_definer"],
                "grant_revoke_count": record["grant_revoke_count"],
            }
            for record in records
        ],
        "duplicate_versions": duplicate_versions,
        "missing_alter_dependencies": missing_alter_dependencies,
        "guarded_alter_dependencies": guarded_alter_dependencies,
        "forward_alter_dependencies": forward_alter_dependencies,
        "unresolved_references": unresolved_references,
        "forward_references": forward_references,
        "unmanaged_policy_targets": unmanaged_policy_targets,
        "forward_policy_dependencies": forward_policy_dependencies,
        "drop_policies": drop_policies,
        "destructive_operations": destructive_operations,
    }
    result["blocking_finding_count"] = sum(
        len(result[key]) for key in (
            "duplicate_versions",
            "missing_alter_dependencies",
            "forward_alter_dependencies",
            "unresolved_references",
            "forward_references",
            "unmanaged_policy_targets",
            "forward_policy_dependencies",
        )
    )
    return result


def _render_text(report: dict[str, Any]) -> str:
    lines = [
        f"Supabase migration audit: {report['migration_count']} SQL files",
        f"Blocking structural findings: {report['blocking_finding_count']}",
        "",
    ]
    for key, heading in (
        ("duplicate_versions", "Duplicate migration versions"),
        ("missing_alter_dependencies", "ALTER TABLE targets without a repository CREATE TABLE"),
        ("guarded_alter_dependencies", "External ALTER TABLE IF EXISTS targets (review; may no-op)"),
        ("forward_alter_dependencies", "ALTER TABLE targets created later"),
        ("unresolved_references", "Foreign-key references without a repository CREATE TABLE"),
        ("forward_references", "Foreign-key references created later"),
        ("unmanaged_policy_targets", "RLS policy targets without a repository CREATE TABLE"),
        ("forward_policy_dependencies", "RLS policy targets created later"),
        ("drop_policies", "DROP POLICY operations (review before replay)"),
        ("destructive_operations", "Destructive DDL operations"),
    ):
        values = report[key]
        if not values:
            continue
        lines.extend([heading + ":"])
        if isinstance(values, dict):
            for version, files in values.items():
                lines.append(f"- {version}: {', '.join(files)}")
        else:
            for value in values:
                lines.append("- " + json.dumps(value, ensure_ascii=False, sort_keys=True))
        lines.append("")
    return "\n".join(lines).rstrip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--migrations-dir",
        type=Path,
        default=Path("supabase/migrations"),
        help="Directory containing SQL migrations (default: supabase/migrations)",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Return exit code 1 when structural blockers are found",
    )
    args = parser.parse_args(argv)
    report = audit_migrations(args.migrations_dir)
    print(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
        if args.json else _render_text(report)
    )
    return 1 if args.strict and report["blocking_finding_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
