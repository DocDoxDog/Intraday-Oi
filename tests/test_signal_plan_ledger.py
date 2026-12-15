from __future__ import annotations

from copy import deepcopy

from src import trade_plan_journal as journal


def _plan(**overrides):
    row = {
        "run_id": "run-a",
        "instrument": "XAU/USD",
        "as_of": "2026-12-15T10:00:00+00:00",
        "route": "BUY_PULLBACK",
        "side": "LONG",
        "order_type": "BUY_LIMIT",
        "entry": 4200.0,
        "stop": 4190.0,
        "targets": [4210.0, 4220.0, 4230.0, 4240.0, 4250.0],
        "confidence": "MODERATE",
        "risk": {"status": "PASS"},
        "evidence_refs": ["PRICE", "OI"],
        "evidence_snapshot": {"price": 4201.0, "source": "snapshot-a"},
    }
    row.update(overrides)
    return row


def test_signal_id_is_stable_across_repeated_heartbeat_runs(monkeypatch):
    plan = _plan()
    monkeypatch.setattr(journal, "build_plan_journal_rows", lambda *_: [deepcopy(plan)])
    parsed = {"observed_at": plan["as_of"]}

    first = journal.build_signal_plan_ledger_rows(parsed, {}, snapshot_id=10)
    plan["run_id"] = "run-b"
    plan["evidence_snapshot"] = {"price": 4201.0, "source": "snapshot-b"}
    monkeypatch.setattr(journal, "build_plan_journal_rows", lambda *_: [deepcopy(plan)])
    repeated = journal.build_signal_plan_ledger_rows(parsed, {}, snapshot_id=11)

    assert first[0]["signal_id"] == repeated[0]["signal_id"]
    assert first[0]["signal_snapshot"]["identity_version"] == "signal-identity-v1"
    assert first[0]["signal_snapshot"]["evidence_snapshot"] != repeated[0]["signal_snapshot"]["evidence_snapshot"]


def test_signal_id_changes_when_execution_geometry_changes(monkeypatch):
    plan = _plan()
    monkeypatch.setattr(journal, "build_plan_journal_rows", lambda *_: [deepcopy(plan)])
    parsed = {"observed_at": plan["as_of"]}
    original = journal.build_signal_plan_ledger_rows(parsed, {}, snapshot_id=1)[0]["signal_id"]

    changed = _plan(entry=4200.25)
    monkeypatch.setattr(journal, "build_plan_journal_rows", lambda *_: [deepcopy(changed)])
    modified = journal.build_signal_plan_ledger_rows(parsed, {}, snapshot_id=1)[0]["signal_id"]

    assert original != modified


def test_append_signal_ledger_uses_insert_once_upsert_and_does_not_update_existing(monkeypatch):
    plan = _plan()
    monkeypatch.setattr(journal, "build_plan_journal_rows", lambda *_: [deepcopy(plan)])
    calls = []

    class Query:
        def upsert(self, rows, **kwargs):
            calls.append((rows, kwargs))
            return self

        def execute(self):
            # Simulates PostgREST DO NOTHING conflict result on duplicate.
            return type("Response", (), {"data": []})()

    class Client:
        def table(self, name):
            assert name == "signal_plan_ledger"
            return Query()

    written = journal.append_signal_plan_ledger(
        Client(), {"observed_at": plan["as_of"]}, {}
    )

    assert written == 0
    assert len(calls) == 1
    assert calls[0][1] == {
        "on_conflict": "signal_id",
        "ignore_duplicates": True,
    }


def test_signal_ledger_persists_fifth_target_and_identity_includes_it(monkeypatch):
    plan = _plan()
    monkeypatch.setattr(journal, "build_plan_journal_rows", lambda *_: [deepcopy(plan)])
    parsed = {"observed_at": plan["as_of"]}
    original = journal.build_signal_plan_ledger_rows(parsed, {}, snapshot_id=10)[0]

    assert original["tp5"] == 4250.0

    changed = _plan(targets=[4210.0, 4220.0, 4230.0, 4240.0, 4251.0])
    monkeypatch.setattr(journal, "build_plan_journal_rows", lambda *_: [deepcopy(changed)])
    next_signal = journal.build_signal_plan_ledger_rows(parsed, {}, snapshot_id=10)[0]

    assert original["signal_id"] != next_signal["signal_id"]
