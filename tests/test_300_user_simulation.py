from scripts.simulate_300_users import build_personas, run_simulation


def test_simulation_has_exactly_300_users_across_diverse_personas():
    users = build_personas()
    assert len(users) == 300
    assert len({u.kind for u in users}) == 12
    assert all(sum(u.kind == kind for u in users) == 25 for kind in {u.kind for u in users})


def test_simulation_exercises_customer_contract_and_finds_no_catastrophic_failure():
    result = run_simulation()
    assert result["users"] == 300
    assert result["persona_types"] == 12
    assert result["pass_70"] >= 270
    assert result["lowest"] >= 60
    assert result["feature_requests"]


def test_simulation_keeps_news_inside_analysis_context():
    result = run_simulation()
    assert result["average_score"] >= 80
    assert result["pass_80"] >= 240
