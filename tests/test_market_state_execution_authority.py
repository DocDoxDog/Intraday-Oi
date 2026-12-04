from __future__ import annotations

import ast
from pathlib import Path


def test_market_state_has_one_execution_plan_authority():
    source = Path(__file__).resolve().parents[1] / "src" / "market_state.py"
    text = source.read_text(encoding="utf-8")
    tree = ast.parse(text)

    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "build_trade_execution_plan"
    ]
    assert len(calls) == 1

    call_line = calls[0].lineno
    lines = text.splitlines()
    tail = "\n".join(lines[call_line - 1 :])

    assert 'primary_setup = execution_plan.get("primary_setup")' in tail
    assert "route_specs = []" not in tail
    assert 'execution_plan["primary_setup"] = primary_setup' in tail


def test_trade_plan_direction_schema_names_both_layers():
    source = Path(__file__).resolve().parents[1] / "src" / "market_state.py"
    text = source.read_text(encoding="utf-8")

    assert '"structural_direction": plan_direction' in text
    assert '"execution_direction": execution_direction' in text
    assert '"direction": effective_trade_direction' in text
