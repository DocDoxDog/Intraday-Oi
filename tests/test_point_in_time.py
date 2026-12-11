from src.point_in_time import validate_dataset, validate_snapshot


def test_future_data_is_rejected():
    row = {
        "event_time": "2026-11-20T10:00:00Z",
        "as_of": "2026-11-20T10:01:00Z",
    }
    out = validate_dataset([row])
    assert out["status"] == "FAIL"
    assert out["failed_rows"] == 1


def test_news_publication_and_retrieval_times_are_checked():
    row = {
        "event_time": "2026-11-20T10:00:00Z",
        "as_of": "2026-11-20T09:59:00Z",
        "news": [
            {
                "published_at": "2026-11-20T10:05:00Z",
                "retrieved_at": "2026-11-20T09:59:00Z",
            }
        ],
    }
    issues = validate_snapshot(row, row["event_time"])
    assert any("published_at:future_data" in item for item in issues)


def test_pit_passes_with_explicit_availability_clock():
    row = {
        "event_time": "2026-11-20T10:00:00Z",
        "as_of": "2026-11-20T10:00:00Z",
        "news": [
            {
                "published_at": "2026-11-20T09:58:00Z",
                "retrieved_at": "2026-11-20T09:59:00Z",
            }
        ],
        "structural_nodes": [{"level": 4000, "observed_at": "2026-11-20T09:59:00Z"}],
    }
    assert validate_dataset([row])["status"] == "PASS"


def test_pit_fails_closed_when_snapshot_has_no_availability_clock():
    row = {
        "event_time": "2026-11-20T10:00:00Z",
        "news": [{"published_at": "2026-11-20T09:59:00Z"}],
    }
    out = validate_dataset([row])
    assert out["status"] == "FAIL"
    assert out["failure_rate"] == 1.0
    assert any("missing_availability_clock" in item for item in out["sample_failures"])


def test_pit_rejects_nodes_without_observation_time():
    row = {
        "event_time": "2026-11-20T10:00:00Z",
        "as_of": "2026-11-20T09:59:00Z",
        "options_nodes": [{"level": 4000}],
    }
    assert validate_dataset([row])["status"] == "FAIL"
