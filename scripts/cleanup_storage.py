#!/usr/bin/env python3
"""Delete old objects from Supabase Storage through the Storage API.

Dry run unless --execute. The collector lists everything before deleting so
offset pagination cannot skip objects after deletions.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone

PAGE = 1000
BATCH = 1000


def _ts(value) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def collect(bucket, prefix: str = "") -> list[dict]:
    """Collect every file under prefix recursively without deleting during paging."""
    out: list[dict] = []
    offset = 0
    while True:
        items = bucket.list(
            prefix,
            {
                "limit": PAGE,
                "offset": offset,
                "sortBy": {"column": "name", "order": "asc"},
            },
        ) or []
        for item in items:
            name = item.get("name")
            if not name:
                continue
            path = f"{prefix}{name}"
            if item.get("id") is None:
                out.extend(collect(bucket, path.rstrip("/") + "/"))
            else:
                meta = item.get("metadata") or {}
                out.append(
                    {
                        "path": path,
                        "size": int(meta.get("size") or 0),
                        "created": _ts(item.get("created_at") or item.get("updated_at")),
                    }
                )
        if len(items) < PAGE:
            return out
        offset += PAGE


def select(
    files: list[dict],
    *,
    older_than_days: float | None,
    keep_latest: int = 0,
    delete_all: bool = False,
    now: datetime | None = None,
) -> list[dict]:
    """Select objects; unknown dates are never deleted by an age rule."""
    now = now or datetime.now(timezone.utc)
    if delete_all:
        chosen = list(files)
    elif older_than_days is not None:
        cutoff = now - timedelta(days=older_than_days)
        chosen = [
            f
            for f in files
            if f["created"] is not None and f["created"] < cutoff
        ]
    else:
        raise ValueError("NEED_older_than_days_OR_all")

    if keep_latest > 0:
        newest = {
            f["path"]
            for f in sorted(
                files,
                key=lambda f: f["created"]
                or datetime.min.replace(tzinfo=timezone.utc),
                reverse=True,
            )[:keep_latest]
        }
        chosen = [f for f in chosen if f["path"] not in newest]
    return chosen


def delete(bucket, paths: list[str]) -> int:
    done = 0
    for i in range(0, len(paths), BATCH):
        batch = paths[i : i + BATCH]
        removed = bucket.remove(batch)
        data = getattr(removed, "data", removed)
        if data is None:
            raise RuntimeError(f"STORAGE_DELETE_FAILED batch starting {batch[0]}")
        done += len(batch)
        print(f"  deleted {done}/{len(paths)}")
    return done


def mb(n: int) -> str:
    return f"{n / 1_048_576:,.1f} MB"


def run_bucket(
    client,
    name: str,
    *,
    older_than_days,
    keep_latest,
    delete_all,
    execute: bool,
    now: datetime | None = None,
) -> dict:
    bucket = client.storage.from_(name)
    files = collect(bucket)
    chosen = select(
        files,
        older_than_days=older_than_days,
        keep_latest=keep_latest,
        delete_all=delete_all,
        now=now,
    )
    total = sum(f["size"] for f in files)
    picked = sum(f["size"] for f in chosen)
    dates = [f["created"] for f in files if f["created"]]
    print(
        f"[{name}] {len(files)} objects, {mb(total)}"
        + (f", {min(dates).date()} .. {max(dates).date()}" if dates else "")
    )
    print(
        f"[{name}] to delete: {len(chosen)} objects, {mb(picked)}"
        f" | would remain: {len(files) - len(chosen)} objects, {mb(total - picked)}"
    )
    result = {
        "bucket": name,
        "found": len(files),
        "selected": len(chosen),
        "deleted": 0,
        "remaining": len(files),
        "selected_bytes": picked,
        "total_bytes": total,
        "failed": False,
    }
    if not execute:
        print(f"[{name}] DRY RUN: nothing deleted. Add --execute to delete.")
        return result

    result["deleted"] = delete(bucket, [f["path"] for f in chosen])
    after = collect(bucket)
    result["remaining"] = len(after)
    expected = len(files) - len(chosen)
    print(f"[{name}] verified: {len(after)} objects remain (expected {expected})")
    if len(after) != expected:
        raise RuntimeError(
            f"VERIFY_MISMATCH bucket={name} remaining={len(after)} expected={expected}"
        )
    return result


def main(argv: list[str] | None = None, client=None, *, now: datetime | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--bucket", action="append", required=True)
    ap.add_argument("--older-than-days", type=float)
    ap.add_argument("--keep-latest", type=int, default=0)
    ap.add_argument(
        "--all",
        dest="delete_all",
        action="store_true",
        help="select every object (needs --execute to act)",
    )
    ap.add_argument("--execute", action="store_true")
    a = ap.parse_args(argv)
    if a.older_than_days is None and not a.delete_all:
        ap.error("choose --older-than-days N or --all")

    if client is None:
        from supabase import create_client

        client = create_client(
            os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"]
        )

    for name in a.bucket:
        run_bucket(
            client,
            name,
            older_than_days=a.older_than_days,
            keep_latest=a.keep_latest,
            delete_all=a.delete_all,
            execute=a.execute,
            now=now,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
