import json

from src.json_safety import to_json_safe


def test_to_json_safe_breaks_nested_cycle():
    payload = {"value": 1}
    payload["self"] = payload

    safe = to_json_safe(payload)

    assert safe["value"] == 1
    assert safe["self"] == "[CIRCULAR_REFERENCE]"
    json.dumps(safe)


def test_to_json_safe_preserves_shared_non_cyclic_reference():
    shared = {"x": 1}
    payload = {"a": shared, "b": shared}

    safe = to_json_safe(payload)

    assert safe == {"a": {"x": 1}, "b": {"x": 1}}
