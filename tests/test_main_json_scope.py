"""Regression tests for local-name shadowing in the live orchestration function."""
from __future__ import annotations

import inspect
import symtable

from src import main


def test_run_uses_module_json_binding_not_a_local_shadow():
    source = inspect.getsource(main.run)
    module_scope = symtable.symtable(source, "<src.main.run>", "exec")
    run_scope = next(
        child for child in module_scope.get_children()
        if child.get_name() == "run"
    )

    json_symbol = run_scope.lookup("json")
    assert json_symbol.is_global()
    assert not json_symbol.is_local()
