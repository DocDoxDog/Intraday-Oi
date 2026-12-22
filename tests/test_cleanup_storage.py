import importlib.util
import os
from datetime import datetime, timedelta, timezone

import pytest

SPEC = importlib.util.spec_from_file_location(
    "cleanup_storage",
    os.path.join(os.path.dirname(__file__), "..", "scripts", "cleanup_storage.py"),
)
cs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cs)
NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)


class FakeBucket:
    def __init__(self, objects):
        self.objects = dict(objects)
        self.removed_batches = []

    def list(self, prefix="", options=None):
        opts = options or {}
        names, folders = [], set()
        for path in sorted(self.objects):
            if not path.startswith(prefix):
                continue
            rest = path[len(prefix):]
            if "/" in rest:
                folders.add(rest.split("/", 1)[0])
            else:
                names.append(rest)
        items = [{"name": f, "id": None} for f in sorted(folders)]
        for n in names:
            size, created = self.objects[prefix + n]
            items.append(
                {
                    "name": n,
                    "id": "x",
                    "created_at": created.isoformat(),
                    "metadata": {"size": size},
                }
            )
        off, lim = opts.get("offset", 0), opts.get("limit", 100)
        return items[off : off + lim]

    def remove(self, paths):
        self.removed_batches.append(len(paths))
        for p in paths:
            self.objects.pop(p, None)
        return type("R", (), {"data": [{"name": p} for p in paths]})()


def make(n, folder="OG2Q6_Intraday_Volume", days_old=40, now=NOW):
    return FakeBucket(
        {
            f"{folder}/{i:05d}.png": (
                400_000,
                now - timedelta(days=days_old, minutes=i),
            )
            for i in range(n)
        }
    )


def old_workflow(bucket, limit=1000):
    offset = 0
    while True:
        items = bucket.list(
            "OG2Q6_Intraday_Volume/",
            {"limit": limit, "offset": offset},
        )
        if not items:
            break
        bucket.remove(
            [
                f"OG2Q6_Intraday_Volume/{i['name']}"
                for i in items
                if i.get("id")
            ]
        )
        if len(items) < limit:
            break
        offset += limit


def test_old_loop_really_leaves_objects_behind():
    b = make(3218)
    old_workflow(b)
    assert len(b.objects) == 1218


def test_collect_then_delete_removes_everything_and_batches_are_capped():
    b = make(3218)
    files = cs.collect(b)
    assert len(files) == 3218
    assert cs.delete(b, [f["path"] for f in files]) == 3218
    assert b.objects == {} and max(b.removed_batches) <= 1000


def test_collect_walks_nested_folders():
    b = FakeBucket(
        {
            "gold/20260818_0700/gex_chart.png": (10, NOW),
            "line/distribution/2026-09-23/p.jpg": (20, NOW),
            "a.png": (5, NOW),
        }
    )
    assert sorted(f["path"] for f in cs.collect(b)) == [
        "a.png",
        "gold/20260818_0700/gex_chart.png",
        "line/distribution/2026-09-23/p.jpg",
    ]


def test_age_rule_keeps_recent_and_undated_objects():
    files = [
        {"path": "old", "size": 1, "created": NOW - timedelta(days=30)},
        {"path": "new", "size": 1, "created": NOW - timedelta(days=2)},
        {"path": "unknown", "size": 1, "created": None},
    ]
    assert [f["path"] for f in cs.select(files, older_than_days=14, now=NOW)] == ["old"]
    assert len(cs.select(files, older_than_days=None, delete_all=True, now=NOW)) == 3
    with pytest.raises(ValueError):
        cs.select(files, older_than_days=None, now=NOW)


def test_keep_latest_protects_newest_objects():
    files = [
        {
            "path": str(i),
            "size": 1,
            "created": NOW - timedelta(days=30 + i),
        }
        for i in range(10)
    ]
    chosen = cs.select(files, older_than_days=14, keep_latest=3, now=NOW)
    assert len(chosen) == 7 and {"0", "1", "2"}.isdisjoint(
        {f["path"] for f in chosen}
    )


class Client:
    def __init__(self, bucket):
        self.storage = type("S", (), {"from_": lambda s, name: bucket})()


def test_dry_run_and_execute_verifies_result():
    b = make(1500, days_old=40)
    cs.main(
        ["--bucket", "oi-screenshots", "--older-than-days", "14"],
        client=Client(b),
    )
    assert len(b.objects) == 1500
    cs.main(
        [
            "--bucket",
            "oi-screenshots",
            "--older-than-days",
            "14",
            "--execute",
        ],
        client=Client(b),
    )
    assert len(b.objects) == 0


def test_recent_objects_survive():
    b = make(50, days_old=3, now=datetime.now(timezone.utc))
    cs.main(
        ["--bucket", "x", "--older-than-days", "14", "--execute"],
        client=Client(b),
    )
    assert len(b.objects) == 50


def test_rule_is_required():
    with pytest.raises(SystemExit):
        cs.main(["--bucket", "x"], client=Client(make(1)))


def test_failed_delete_is_reported():
    b = make(5)
    b.remove = lambda paths: type("R", (), {"data": None})()
    with pytest.raises(RuntimeError, match="STORAGE_DELETE_FAILED"):
        cs.delete(b, ["OG2Q6_Intraday_Volume/00000.png"])
