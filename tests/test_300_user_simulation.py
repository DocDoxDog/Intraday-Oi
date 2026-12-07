from scripts.simulate_300_users import build_personas, build_scenarios, run_simulation

def test_simulation_has_exactly_300_users_across_diverse_personas():
    users = build_personas()
    assert len(users) == 300
    assert len({u.kind for u in users}) == 12
    assert all(sum(u.kind == kind for u in users) == 25 for kind in {u.kind for u in users})

def test_simulation_runs_20_rounds_and_6000_user_runs():
    scenarios = build_scenarios()
    result = run_simulation()
    assert len(scenarios) == 20
    assert result["rounds"] == 20
    assert result["users_per_round"] == 300
    assert result["total_user_runs"] == 6000

def test_simulation_has_no_catastrophic_customer_failure():
    result = run_simulation()
    assert result["lowest"] >= 60
    assert result["pass_70"] >= 5400
    failing = [r for r in result["round_results"] if r["average_score"] < 80]
    assert result["pass_80"] >= 4800, failing
    assert result["average_score"] >= 80

def test_simulation_exposes_feature_requests_as_feedback_not_defects():
    result = run_simulation()
    requests = dict(result["feature_requests"])
    assert requests["show pending order beside news risk"] == 950
    assert requests["compact mobile-first news alert"] == 3325
    assert requests["show strike-level OI change beside each wall"] == 475
    assert requests["show source/evidence trail without extra prose"] == 475
