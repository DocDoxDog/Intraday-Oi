from src.continuous_improvement import build_report, next_decision


def test_ci_red_always_wins_priority():
    d = next_decision(ci_passed=False, options_report={"status": "OK"})
    assert d.action == "fix_ci"
    assert d.priority == "P0"


def test_supabase_blocker_is_next_when_ci_is_green():
    d = next_decision(
        ci_passed=True,
        options_report={
            "status": "BLOCKED_SUPABASE_RESTRICTED",
            "market_validation": "NOT_RUN",
        },
    )
    assert d.action == "unblock_supabase"


def test_small_dataset_never_selects_model():
    d = next_decision(
        ci_passed=True,
        options_report={"status": "OK", "dataset": {"rows": 12}},
        trade_outcome_count=100,
    )
    assert d.action == "collect_more_market_history"


def test_trade_outcome_gate_stays_research_only():
    d = next_decision(
        ci_passed=True,
        options_report={"status": "OK", "dataset": {"rows": 100}},
        trade_outcome_count=4,
    )
    assert d.action == "increase_trade_outcomes"


def test_report_never_allows_synthetic_promotion():
    report = build_report(
        ci_passed=True,
        options_report={
            "status": "BLOCKED_SUPABASE_RESTRICTED",
            "market_validation": "NOT_RUN",
        },
        storage_report=None,
        trade_outcome_count=0,
    )
    assert report["promotion_policy"]["synthetic_smoke_can_promote"] is False
    assert report["decision"]["safe_to_promote"] is False


def test_continuous_improvement_reads_paper_outcome_summary(monkeypatch):
    from scripts import run_continuous_improvement as runner

    monkeypatch.setattr(runner, "get_client", lambda: object())
    monkeypatch.setattr(
        runner,
        "fetch_paper_outcome_summary",
        lambda client, **kwargs: {
            "status": "VALID",
            "closed_filled_count": 31,
            "basis": "OHLC_GROSS_PROXY_NOT_REALIZED_PNL",
        },
    )

    summary = runner._paper_outcomes()
    assert summary["closed_filled_count"] == 31
    assert summary["source_table"] == "trade_plan_paper_execution_runs"
    assert summary["basis"] == "OHLC_GROSS_PROXY_NOT_REALIZED_PNL"


def test_continuous_improvement_fails_closed_when_paper_outcome_store_unavailable(monkeypatch):
    from scripts import run_continuous_improvement as runner

    monkeypatch.setattr(runner, "get_client", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
    summary = runner._paper_outcomes()
    assert summary["status"] == "UNAVAILABLE"
    assert summary["closed_filled_count"] == 0
