from src.optimization_benchmark import benchmark_report, extract_r


def test_benchmark_refuses_small_sample():
    result = benchmark_report([{"r_multiple": 1.0}, {"r_multiple": -0.5}])
    assert result["status"] == "INSUFFICIENT_OOS_SAMPLE"
    assert result["dataset"]["usable_r_trades"] == 2
    assert result["gate"]["type"] == "SAMPLE_SIZE_ONLY"


def test_benchmark_marks_minimum_sample_ready():
    rows = [{"r_multiple": 0.1 if i % 2 else -0.05} for i in range(30)]
    result = benchmark_report(rows)
    assert result["status"] == "READY_FOR_OPTIMIZER"
    assert result["gate"]["sample_size_ok"] is True


def test_benchmark_reads_explicit_r_from_journal_outcome_snapshot():
    rows = [
        {"status": "CLOSED", "outcome_snapshot": {"r_multiple": 1.25}},
        {"status": "CLOSED", "outcome_snapshot": {"metrics": {"realized_r": -0.5}},
        },
    ]
    assert extract_r(rows) == [1.25, -0.5]
