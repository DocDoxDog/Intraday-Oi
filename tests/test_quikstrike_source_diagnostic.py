from scripts.quikstrike_source_diagnostic import build_diagnostic_payload


def test_diagnostic_reports_trade_date_and_safety_scope_without_urls():
    raw = {
        "source": "quikstrike_open_interest_image_map",
        "page_heading": "Gold (OG|GC) OGF7 (3.08 DTE) vs 3646.7 - Open Interest",
        "expiration_selection": {"selected": "OGF7", "dte_hint": 3.08, "policy": "multi_expiry_term_structure"},
        "chart_data": {"strike_rows": [{"strike": 3600}, {"strike": 3650}]},
        "page_text": "Trade Date: Dec 24, 2026\nLast Updated: Dec 25, 2026",
        "quikstrike_heartbeat": {
            "timestamp_status": "DATE_ONLY",
            "captured_at": "2026-12-25T18:00:00+00:00",
            "source_trade_date": "2026-12-24",
            "source_trade_date_field": "trade_date",
            "data_cadence": "EOD_SETTLEMENT",
            "content_fingerprint": "abc123",
            "transport_diagnostics": [{"host": "cmegroup-tools.quikstrike.net", "path": "/User/QuikStrikeView.aspx"}],
        },
    }

    report = build_diagnostic_payload(raw)

    assert report["status"] == "SOURCE_TRADE_DATE_CAPTURED"
    assert report["heartbeat"]["source_trade_date"] == "2026-12-24"
    assert report["chart_row_count"] == 2
    assert report["safety_scope"]["database_access"] is False
    assert report["safety_scope"]["customer_messaging"] is False
    assert report["safety_scope"]["session_url_included"] is False
    assert "session_url" not in report
    assert "qsid=" not in str(report)
    assert "insid=" not in str(report)


def test_diagnostic_flags_missing_source_date_for_manual_validation():
    raw = {
        "page_heading": "Gold OGF7 (3.08 DTE)",
        "page_text": "Last Updated: Dec 25, 2026",
        "quikstrike_heartbeat": {
            "timestamp_status": "DATE_ONLY",
            "source_timestamp": None,
            "source_trade_date": None,
            "data_cadence": "EOD_SETTLEMENT",
        },
    }

    report = build_diagnostic_payload(raw)

    assert report["status"] == "NEEDS_SOURCE_DATE"
    assert report["heartbeat"]["source_trade_date"] is None
    assert report["date_label_lines"] == [
        {"label": "Last Updated", "value": "Dec 25, 2026"}
    ]


def test_diagnostic_never_emits_query_strings_from_transport_diagnostics():
    raw = {
        "quikstrike_heartbeat": {
            "timestamp_status": "VERIFIED",
            "source_timestamp": "2026-12-24T18:30:00+00:00",
            "transport_diagnostics": [{
                "host": "cmegroup-tools.quikstrike.net",
                "path": "/User/QuikStrikeView.aspx",
                "date": "Fri, 25 Dec 2026 18:00:00 GMT",
            }],
        },
    }

    report = build_diagnostic_payload(raw)
    serialized = str(report)

    assert "qsid=" not in serialized
    assert "insid=" not in serialized
    assert "?" not in serialized
    assert report["status"] == "SOURCE_TIMESTAMP_FALLBACK"


def test_diagnostic_summarizes_legacy_highcharts_when_strike_rows_are_empty():
    raw = {
        "source": "quikstrike_highcharts_fallback",
        "chart_data": {
            "strike_rows": [],
            "charts": [{
                "title": "Open Interest",
                "series": [
                    {"name": "Put", "data": [{"x": 3600, "y": 100}, {"x": 3650, "y": 120}]},
                    {"name": "Call", "data": [{"x": 3600, "y": 50}]},
                ],
            }],
        },
        "quikstrike_heartbeat": {"timestamp_status": "MISSING"},
    }

    report = build_diagnostic_payload(raw)

    assert report["chart_row_count"] == 0
    assert report["chart_schema"]["legacy_chart_count"] == 1
    assert report["chart_schema"]["legacy_chart_titles"] == ["Open Interest"]
    assert report["chart_schema"]["legacy_series_names"] == ["Put", "Call"]
    assert report["chart_schema"]["legacy_point_count"] == 3


def test_import_diagnostic_does_not_mutate_environment(monkeypatch):
    import importlib
    import os
    import scripts.quikstrike_source_diagnostic as diagnostic

    monkeypatch.delenv("QUIKSTRIKE_SESSION_STATE", raising=False)
    importlib.reload(diagnostic)

    assert "QUIKSTRIKE_SESSION_STATE" not in os.environ


def test_diagnostic_exposes_response_coverage_without_raw_body_or_query_strings():
    raw = {
        "source": "quikstrike_highcharts_fallback",
        "chart_data": {"charts": [{"series": []}]},
        "quikstrike_heartbeat": {
            "timestamp_status": "MISSING",
            "transport_response_count": 25,
            "transport_content_type_counts": {"text/html": 1, "application/json": 2, "text/css": 22},
            "transport_diagnostics": [
                {"host": "cmegroup-tools.quikstrike.net", "path": "/api/market", "content_type": "application/json"}
            ],
        },
    }

    report = build_diagnostic_payload(raw)

    assert report["heartbeat"]["transport_response_count"] == 25
    assert report["heartbeat"]["transport_content_type_counts"]["application/json"] == 2
    assert "body" not in report
    assert "?" not in str(report)



def test_diagnostic_exposes_product_selector_controls_without_session_urls():
    raw = {
        "product_selector_inspection": {
            "control_count": 2,
            "controls": [
                {
                    "tag": "button",
                    "id": "productGroupSelector",
                    "text": "Metals",
                    "visible": True,
                },
                {
                    "tag": "select",
                    "id": "productSelector",
                    "options": [
                        {"text": "Gold", "value": "GC", "selected": True},
                        {"text": "Silver", "value": "SI", "selected": False},
                        {"text": "WTI Crude Oil", "value": "CL", "selected": False},
                    ],
                },
            ],
            "matching_text_lines": ["Product Group", "Metals", "Gold"],
        },
    }

    report = build_diagnostic_payload(raw)

    assert report["product_selector_inspection"]["control_count"] == 2
    controls = report["product_selector_inspection"]["controls"]
    assert controls[1]["options"][1]["value"] == "SI"
    assert controls[1]["options"][2]["value"] == "CL"
    assert "qsid=" not in str(report)
    assert "insid=" not in str(report)



def test_product_diagnostic_reports_si_and_cl_selection_without_session_state():
    raw = {
        "product_diagnostic": {
            "status": "PARTIAL",
            "products": {
                "SI": {
                    "requested_underlying": "SI",
                    "status": "PRODUCT_AND_OI_CHART_VERIFIED",
                    "selected_product_label": "Silver (SO|SI)",
                    "page_heading": "Silver SOH7 (12.0 DTE) - Open Interest",
                    "expiration_count": 4,
                    "oi_chart": {
                        "strike_row_count": 80,
                        "legacy_chart_count": 0,
                        "series_names": [],
                        "point_count": 0,
                    },
                },
                "CL": {
                    "requested_underlying": "CL",
                    "status": "PRODUCT_LABEL_NOT_FOUND",
                    "product_group": "Energy",
                    "available_products": [
                        {"label": "WTI Crude Oil (LO|CL)", "selected": False}
                    ],
                },
            },
            "safety": {
                "database_access": False,
                "customer_messaging": False,
                "order_routing": False,
                "live_pipeline": False,
                "session_persistence": False,
            },
        },
    }

    report = build_diagnostic_payload(raw)

    assert report["product_diagnostic"]["products"]["SI"]["status"] == "PRODUCT_AND_OI_CHART_VERIFIED"
    assert report["product_diagnostic"]["products"]["CL"]["status"] == "PRODUCT_LABEL_NOT_FOUND"
    assert report["product_diagnostic"]["safety"]["session_persistence"] is False
    assert "qsid=" not in str(report)
    assert "insid=" not in str(report)
