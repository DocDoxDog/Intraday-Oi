from src.quikstrike_heartbeat import (
    build_quikstrike_heartbeat,
    select_primary_heartbeat,
    extract_labeled_timestamp_evidence,
    extract_timestamp_evidence,
)


def test_timezone_aware_quikstrike_updated_at_is_verified_utc():
    evidence = extract_timestamp_evidence({
        "metadata": {"LastUpdated": "2026-12-25T11:55:00-06:00"}
    })
    heartbeat = build_quikstrike_heartbeat(
        chart_data={"strike_rows": [{"strike": 4300, "oiCall": 100}]},
        page_heading="OGZ6 (3 DTE)",
        timestamp_evidence=evidence,
        captured_at="2026-12-25T18:00:00+00:00",
    )

    assert heartbeat["timestamp_status"] == "VERIFIED"
    assert heartbeat["source_timestamp"] == "2026-12-25T17:55:00+00:00"
    assert heartbeat["captured_at"] == "2026-12-25T18:00:00+00:00"
    assert heartbeat["selected_timestamp_field"] == "LastUpdated"


def test_trade_date_is_recorded_as_date_only_not_an_intraday_timestamp():
    evidence = extract_labeled_timestamp_evidence("Trade Date: Dec 25, 2026")
    heartbeat = build_quikstrike_heartbeat(
        chart_data={"strike_rows": []},
        page_heading="Gold Options",
        timestamp_evidence=evidence,
        captured_at="2026-12-25T18:00:00+00:00",
    )

    assert heartbeat["timestamp_status"] == "DATE_ONLY"
    assert heartbeat["source_timestamp"] is None
    assert heartbeat["source_trade_date"] == "2026-12-25"


def test_http_date_header_is_not_accepted_as_source_data_timestamp():
    heartbeat = build_quikstrike_heartbeat(
        chart_data={"rows": [1]},
        page_heading="Gold Options",
        timestamp_evidence=[],
        transport_headers=[{
            "date": "Fri, 25 Dec 2026 18:00:00 GMT",
            "last_modified": "Fri, 25 Dec 2026 17:59:00 GMT",
            "etag": '"source-version-1"',
        }],
    )

    assert heartbeat["timestamp_status"] == "MISSING"
    assert heartbeat["source_timestamp"] is None
    assert heartbeat["transport_diagnostics"][0]["date"].startswith("Fri, 25 Dec 2026")


def test_timestamp_without_timezone_is_not_promoted_to_verified():
    evidence = extract_labeled_timestamp_evidence("Last Updated: 12/25/2026 11:55 AM")
    heartbeat = build_quikstrike_heartbeat(
        chart_data={},
        page_heading="",
        timestamp_evidence=evidence,
    )

    assert heartbeat["timestamp_status"] == "UNVERIFIED"
    assert heartbeat["source_timestamp"] is None


def test_content_fingerprint_is_stable_for_same_chart_and_changes_with_payload():
    common = {
        "page_heading": "OGZ6 (3 DTE)",
        "object_id": "12345",
        "timestamp_evidence": [],
    }
    first = build_quikstrike_heartbeat(
        chart_data={"strike_rows": [{"strike": 4300, "oiCall": 100}]}, **common
    )
    repeated = build_quikstrike_heartbeat(
        chart_data={"strike_rows": [{"strike": 4300, "oiCall": 100}]}, **common
    )
    changed = build_quikstrike_heartbeat(
        chart_data={"strike_rows": [{"strike": 4300, "oiCall": 101}]}, **common
    )

    assert first["content_fingerprint"] == repeated["content_fingerprint"]
    assert first["content_fingerprint"] != changed["content_fingerprint"]


def test_verified_as_of_is_preferred_when_higher_priority_last_updated_is_unparseable():
    evidence = [
        {"source": "DOM_TEXT", "field": "Last Updated", "value": "not a timestamp"},
        {"source": "NETWORK_JSON", "field": "asOf", "value": "2026-12-25T17:55:00Z"},
    ]
    heartbeat = build_quikstrike_heartbeat(
        chart_data={"strike_rows": []},
        page_heading="Gold Options",
        timestamp_evidence=evidence,
    )

    assert heartbeat["timestamp_status"] == "VERIFIED"
    assert heartbeat["source_timestamp"] == "2026-12-25T17:55:00+00:00"
    assert heartbeat["selected_timestamp_field"] == "asOf"


def test_content_fingerprint_ignores_ephemeral_image_urls_and_dom_ids():
    base = {
        "mode": "open_interest",
        "strike_rows": [{"coords": "1,2,3,4", "template_id": "a", "fields": {"oiCall": 100}}],
        "future_markers": ["Future: 4300"],
    }
    first = build_quikstrike_heartbeat(
        chart_data={**base, "chart_image_url": "https://example.test/chart.png?token=one", "object_id": "object-1"},
        page_heading="OGZ6 (3 DTE) vs 4300",
    )
    repeated = build_quikstrike_heartbeat(
        chart_data={**base, "chart_image_url": "https://example.test/chart.png?token=two", "object_id": "object-2", "future_markers": ["Future: 4310"]},
        page_heading="OGZ6 (3 DTE) vs 4310",
    )

    assert first["content_fingerprint"] == repeated["content_fingerprint"]



def test_json_array_trade_date_is_extracted_without_inherited_field_bug():
    evidence = extract_timestamp_evidence({
        "records": [
            {"TradeDate": "2026-12-24"},
            {"TradeDate": "2026-12-23"},
        ]
    })
    assert [row["value"] for row in evidence] == ["2026-12-24", "2026-12-23"]


def test_trade_date_populates_eod_date_but_last_updated_date_does_not():
    trade_evidence = extract_labeled_timestamp_evidence("Trade Date: Dec 24, 2026")
    last_updated_evidence = extract_labeled_timestamp_evidence("Last Updated: Dec 24, 2026")

    trade = build_quikstrike_heartbeat(
        chart_data={"strike_rows": []},
        page_heading="OGZ6 (3 DTE)",
        timestamp_evidence=trade_evidence,
    )
    updated = build_quikstrike_heartbeat(
        chart_data={"strike_rows": []},
        page_heading="OGZ6 (3 DTE)",
        timestamp_evidence=last_updated_evidence,
    )

    assert trade["source_trade_date"] == "2026-12-24"
    assert trade["source_trade_date_field"] == "trade_date"
    assert trade["data_cadence"] == "EOD_SETTLEMENT"
    assert trade["data_basis"] == "QUIKSTRIKE_VOL2VOL_MOST_RECENT_FINAL_SETTLEMENT"
    assert updated["source_trade_date"] is None
    assert updated["timestamp_status"] == "DATE_ONLY"

 
 
def test_json_array_trade_date_is_extracted_without_inherited_field_bug():
    evidence = extract_timestamp_evidence({
        "records": [
            {"TradeDate": "2026-12-24"},
            {"TradeDate": "2026-12-23"},
        ]
    })
    assert [row["value"] for row in evidence] == ["2026-12-24", "2026-12-23"]


def test_trade_date_populates_eod_date_but_last_updated_date_does_not():
    trade_evidence = extract_labeled_timestamp_evidence("Trade Date: Dec 24, 2026")
    last_updated_evidence = extract_labeled_timestamp_evidence("Last Updated: Dec 24, 2026")

    trade = build_quikstrike_heartbeat(
        chart_data={"strike_rows": []},
        page_heading="OGZ6 (3 DTE)",
        timestamp_evidence=trade_evidence,
    )
    updated = build_quikstrike_heartbeat(
        chart_data={"strike_rows": []},
        page_heading="OGZ6 (3 DTE)",
        timestamp_evidence=last_updated_evidence,
    )

    assert trade["source_trade_date"] == "2026-12-24"
    assert trade["source_trade_date_field"] == "trade_date"
    assert trade["data_cadence"] == "EOD_SETTLEMENT"
    assert trade["data_basis"] == "QUIKSTRIKE_VOL2VOL_MOST_RECENT_FINAL_SETTLEMENT"
    assert updated["source_trade_date"] is None
    assert updated["timestamp_status"] == "DATE_ONLY"


def test_primary_heartbeat_follows_parser_selected_rollover_expiry():
    raw = {
        "quikstrike_heartbeat": {
            "source_trade_date": "2026-12-24",
            "content_fingerprint": "front-expiry",
        },
        "expiration_snapshots": [
            {
                "expiration_selection": {"selected": "OGF7"},
                "quikstrike_heartbeat": {"source_trade_date": "2026-12-24", "content_fingerprint": "front-expiry"},
            },
            {
                "expiration_selection": {"selected": "G5TZ6"},
                "quikstrike_heartbeat": {"source_trade_date": "2026-12-24", "content_fingerprint": "rolled-expiry"},
            },
        ],
    }

    selected = select_primary_heartbeat(raw, {"expiration_code": "G5TZ6"})

    assert selected["content_fingerprint"] == "rolled-expiry"
    assert selected["content_scope_status"] == "MATCHED_PRIMARY_EXPIRY"
    assert selected["source_trade_date"] == "2026-12-24"


def test_primary_heartbeat_clears_fingerprint_when_selected_expiry_is_not_found():
    raw = {
        "quikstrike_heartbeat": {
            "source_trade_date": "2026-12-24",
            "content_fingerprint": "front-expiry",
        },
        "expiration_snapshots": [
            {
                "expiration_selection": {"selected": "OGF7"},
                "quikstrike_heartbeat": {"content_fingerprint": "front-expiry"},
            },
        ],
    }

    selected = select_primary_heartbeat(raw, {"expiration_code": "G5TZ6"})

    assert selected["source_trade_date"] == "2026-12-24"
    assert selected["content_fingerprint"] is None
    assert selected["content_scope_status"] == "UNMATCHED_PRIMARY_EXPIRY"


def test_html_and_javascript_response_bodies_yield_only_named_source_dates():
    from src.quikstrike_heartbeat import extract_timestamp_evidence_from_text

    body = """
    <table><tr><th>Trade Date</th><td>Dec 24, 2026</td></tr></table>
    <script>
      var source = {
        lastUpdatedAt: "2026-12-25T17:05:00Z",
        marketDataAsOf: "2026-12-24"
      };
    </script>
    <div>Published by CME Group</div>
    """
    evidence = extract_timestamp_evidence_from_text(body, source="NETWORK_HTML")
    values = {(row["field"].lower().replace(" ", ""), row["value"]) for row in evidence}

    assert ("trade_date", "Dec 24, 2026") in values
    assert ("lastupdatedat", "2026-12-25T17:05:00Z") in values
    assert ("marketdataasof", "2026-12-24") in values
    assert all(row["source"] == "NETWORK_HTML" for row in evidence)


def test_network_text_does_not_treat_unlabeled_or_http_date_as_market_timestamp():
    from src.quikstrike_heartbeat import extract_timestamp_evidence_from_text

    evidence = extract_timestamp_evidence_from_text(
        "Date: Fri, 25 Dec 2026 17:05:00 GMT\nLast-Modified: Fri, 25 Dec 2026 17:00:00 GMT\nPrice: 3646.7"
    )

    assert evidence == []

def test_network_text_ignores_javascript_switch_case_trade_date_label():
    from src.quikstrike_heartbeat import extract_timestamp_evidence_from_text

    evidence = extract_timestamp_evidence_from_text(
        '''
        switch (field) {
          case "tradeDate":
            return "+ this.value;\\r\\n break;";
          case "settlementDate":
            return "N/A";
        }
        '''
    )

    assert evidence == []


def test_html_table_trade_date_skips_empty_markup_lines():
    from src.quikstrike_heartbeat import extract_timestamp_evidence_from_text

    body = "<table><tr><th>Trade Date</th><td>Dec 24, 2026</td></tr></table>"
    evidence = extract_timestamp_evidence_from_text(body, source="NETWORK_HTML")

    assert evidence == [{
        "source": "NETWORK_HTML",
        "field": "trade_date",
        "path": "body.text[3]",
        "value": "Dec 24, 2026",
    }]


def test_transport_diagnostics_prioritize_application_endpoints_over_static_assets():
    heartbeat = build_quikstrike_heartbeat(
        chart_data={},
        page_heading="OGZ6 (3 DTE)",
        transport_response_count=5,
        transport_content_type_counts={
            "text/css": 4,
            "application/json": 1,
        },
        transport_headers=[
            {"host": "cmegroup-tools.quikstrike.net", "path": f"/static-{i}.css", "content_type": "text/css", "status": 200}
            for i in range(4)
        ] + [
            {"host": "cmegroup-tools.quikstrike.net", "path": "/api/market-data", "content_type": "application/json", "status": 200}
        ],
    )

    assert heartbeat["transport_response_count"] == 5
    assert heartbeat["transport_content_type_counts"] == {
        "text/css": 4,
        "application/json": 1,
    }
    assert heartbeat["transport_diagnostics"][0]["path"] == "/api/market-data"


def test_plain_text_data_endpoints_are_prioritized_over_static_assets():
    rows = [
        {"host": "cmegroup-tools.quikstrike.net", "path": f"/static-{idx:02d}.css", "content_type": "text/css", "status": 200}
        for idx in range(30)
    ]
    rows.extend([
        {"host": "cmegroup-tools.quikstrike.net", "path": "/AjaxPages/TradeDate.aspx", "content_type": "text/plain", "status": 200},
        {"host": "cmegroup-tools.quikstrike.net", "path": "/AjaxPages/MarketCalendar.aspx", "content_type": "text/csv", "status": 200},
    ])
    heartbeat = build_quikstrike_heartbeat(
        chart_data={},
        page_heading="OGZ6 (3 DTE)",
        transport_response_count=32,
        transport_content_type_counts={"text/css": 30, "text/plain": 1, "text/csv": 1},
        transport_headers=rows,
    )

    paths = [row["path"] for row in heartbeat["transport_diagnostics"]]

    assert "/AjaxPages/TradeDate.aspx" in paths
    assert "/AjaxPages/MarketCalendar.aspx" in paths
    assert paths[0] == "/AjaxPages/MarketCalendar.aspx" or paths[0] == "/AjaxPages/TradeDate.aspx"
