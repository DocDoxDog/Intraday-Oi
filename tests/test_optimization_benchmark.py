from src.optimization_benchmark import benchmark_report

def test_benchmark_refuses_small_sample():
    result=benchmark_report([{"r_multiple":1.0},{"r_multiple":-0.5}])
    assert result["status"]=="INSUFFICIENT_OOS_SAMPLE"
    assert result["dataset"]["usable_r_trades"]==2

def test_benchmark_marks_minimum_sample_ready():
    rows=[{"r_multiple":0.1 if i%2 else -0.05} for i in range(30)]
    result=benchmark_report(rows)
    assert result["status"]=="READY_FOR_OPTIMIZER"
