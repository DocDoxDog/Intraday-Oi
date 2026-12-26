"""
scraper.py
==========
ดึงข้อมูล QuikStrike Open Interest View

โครงหน้าใหม่ของ CME ไม่ได้สร้าง Highcharts object ใน DOM แล้ว แต่สร้างภาพ
PNG พร้อม HTML image-map โดยเก็บค่าราย strike ทั้งหมดไว้ใน attribute `fields`.
ฟังก์ชันนี้ใช้ chart Open Interest/EOD ที่เปิดให้ใช้ฟรี แล้วอ่าน image-map
โดยตรง. Intraday volume และ Expected Range อาจไม่มีใน free tier จึงไม่ควร
เรียก OI ว่า Intraday volume หรือสร้างค่าดังกล่าวขึ้นมาเอง.
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
try:
    from .quikstrike_heartbeat import (
        build_quikstrike_heartbeat,
        extract_labeled_timestamp_evidence,
        extract_timestamp_evidence,
        extract_timestamp_evidence_from_text,
    )
except ImportError:  # direct script execution
    from quikstrike_heartbeat import (
        build_quikstrike_heartbeat,
        extract_labeled_timestamp_evidence,
        extract_timestamp_evidence,
    )
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


OI_SELECTOR = "map area[fields]"
INTRADAY_LINK_ID = "MainContent_ucViewControl_IntegratedV2VExpectedRange_1_lbIntraday"
OI_LINK_ID = "MainContent_ucViewControl_IntegratedV2VExpectedRange_lbOI"
EXPIRATION_LINK_SELECTOR = "a[id*='lvExpirations'][id$='lbExpiration']"
QUIKSTRIKE_REFERER = "https://www.cmegroup.com/tools-information/quikstrike/vol2vol-expected-range.html"
QUIKSTRIKE_SESSION_STATE = os.environ.get("QUIKSTRIKE_SESSION_STATE", "/tmp/quikstrike_storage_state.json")


EXTRACT_INTRADAY_JS = r"""
() => {
    const parseFields = (value) => {
        const out = {};
        for (const item of (value || '').split('~')) {
            const sep = item.indexOf('|');
            if (sep < 0) continue;
            out[item.slice(0, sep)] = item.slice(sep + 1);
        }
        return out;
    };

    const areas = [...document.querySelectorAll('map area')];
    const strikeRows = areas
        .map(a => ({
            coords: a.getAttribute('coords'),
            template_id: a.getAttribute('templateid'),
            fields: parseFields(a.getAttribute('fields')),
        }))
        .filter(x => x.fields.callPremium !== undefined);

    const expectedRanges = areas
        .map(a => ({
            coords: a.getAttribute('coords'),
            fields: parseFields(a.getAttribute('fields')),
        }))
        .filter(x => x.fields.lower !== undefined && x.fields.upper !== undefined)
        .map(x => x.fields);

    const markerText = areas
        .map(a => a.getAttribute('title') || a.getAttribute('alt') || '')
        .filter(Boolean);

    const deltaMarkers = markerText
        .filter(t => /^Delta:/i.test(t))
        .map(t => {
            const delta = t.match(/Delta:\s*([^\n]+)/i);
            const strike = t.match(/Strike:\s*([^\n]+)/i);
            const vol = t.match(/Vol:\s*([^\n]+)/i);
            return {
                delta: delta ? delta[1].trim() : null,
                strike: strike ? strike[1].trim() : null,
                vol: vol ? vol[1].trim() : null,
            };
        });

    const futureMarkers = markerText.filter(t => /Future:/i.test(t));
    const heading = document.querySelector('.viewheader-info h3')?.innerText || '';
    const chart = document.querySelector('img.chart');
    const panel = document.querySelector('[dataobjectid]');

    return {
        mode: 'open_interest',
        heading,
        object_id: panel?.getAttribute('dataobjectid') || null,
        chart_image_url: chart ? new URL(chart.getAttribute('src'), location.href).href : null,
        chart_image_width: chart?.naturalWidth || null,
        chart_image_height: chart?.naturalHeight || null,
        strike_rows: strikeRows,
        expected_ranges: expectedRanges,
        future_markers: futureMarkers,
        delta_markers: deltaMarkers,
    };
}
"""


# Fallback สำหรับหน้า/มุมมองเก่าที่สร้าง Highcharts object ไว้ใน DOM
EXTRACT_AUX_IMAGE_MAP_JS = r"""
() => {
    const parseFields = (value) => {
        const out = {};
        for (const item of (value || '').split('~')) {
            const sep = item.indexOf('|');
            if (sep < 0) continue;
            out[item.slice(0, sep)] = item.slice(sep + 1);
        }
        return out;
    };

    const areas = [...document.querySelectorAll('map area[fields]')];
    const rows = areas.map(a => {
        const fields = parseFields(a.getAttribute('fields'));
        const title = fields.title || a.getAttribute('title') || a.getAttribute('alt') || '';
        const directStrike =
            fields.strike || fields.Strike || fields.strikePrice ||
            fields.strike_price || fields.x || null;
        const titleMatch = String(title).match(/(?:^|\s)(-?[\d,]+(?:\.\d+)?)\s*(?:Strike|$)/i);
        const strike = directStrike || (titleMatch ? titleMatch[1] : null);
        const changeKeys = Object.keys(fields).filter(k =>
            /change|chg|churn/i.test(k)
        );
        return {
            coords: a.getAttribute('coords'),
            template_id: a.getAttribute('templateid'),
            title,
            strike,
            fields,
            change_keys: changeKeys,
        };
    }).filter(x => x.strike !== null && x.change_keys.length);

    return {
        mode: 'image_map_aux',
        heading: document.querySelector('.viewheader-info h3')?.innerText || '',
        rows,
    };
}
"""


EXTRACT_HIGHCHARTS_JS = r"""
() => {
    const result = { charts: [], source: 'highcharts' };
    if (typeof Highcharts === 'undefined' || !Highcharts.charts) {
        result.error = 'ไม่พบทั้ง QuikStrike image-map และ Highcharts';
        return result;
    }
    for (const chart of Highcharts.charts) {
        if (!chart) continue;
        const chartData = {
            title: chart.title ? chart.title.textStr : null,
            subtitle: chart.subtitle ? chart.subtitle.textStr : null,
            series: [],
            plotLines: [],
        };
        for (const s of chart.series) {
            chartData.series.push({
                name: s.name,
                type: s.type,
                data: s.data.map(pt => ({
                    x: pt.x,
                    y: pt.y,
                    category: pt.category !== undefined ? pt.category : null,
                })),
            });
        }
        for (const ax of chart.xAxis) {
            chartData.plotLines.push(...(ax.plotLinesAndBands || []).map(pl => ({
                value: pl.options.value,
                label: pl.options.label ? pl.options.label.text : null,
            })));
        }
        result.charts.push(chartData);
    }
    return result;
}
"""



EXTRACT_HEARTBEAT_DOM_JS = r"""
() => {
    const evidence = [];
    const seen = new Set();
    const emit = (field, value, source, path) => {
        const clean = String(value || '').replace(/\s+/g, ' ').trim();
        if (!clean) return;
        const key = field + '|' + clean;
        if (seen.has(key) || evidence.length >= 60) return;
        seen.add(key);
        evidence.push({source, field, path, value: clean});
    };
    const patterns = [
        [/^Last Updated\s*:?\s*(.*)$/i, 'last_updated'],
        [/^Updated At\s*:?\s*(.*)$/i, 'updated_at'],
        [/^As Of Date\s*:?\s*(.*)$/i, 'as_of_date'],
        [/^As Of\s*:?\s*(.*)$/i, 'as_of'],
        [/^Current Trade Date\s*:?\s*(.*)$/i, 'trade_date'],
        [/^Trade Date\s*:?\s*(.*)$/i, 'trade_date'],
        [/^Data Date\s*:?\s*(.*)$/i, 'data_date'],
        [/^Market Date\s*:?\s*(.*)$/i, 'market_date'],
        [/^Settlement Date\s*:?\s*(.*)$/i, 'settlement_date'],
    ];
    const attrs = [
        ['[data-last-updated]', 'last_updated', 'data-last-updated'],
        ['[data-updated-at]', 'updated_at', 'data-updated-at'],
        ['[data-as-of]', 'as_of', 'data-as-of'],
        ['[data-trade-date]', 'trade_date', 'data-trade-date'],
        ['[data-settlement-date]', 'settlement_date', 'data-settlement-date'],
        ['[data-data-date]', 'data_date', 'data-data-date'],
        ['[data-market-date]', 'market_date', 'data-market-date'],
    ];
    for (const [selector, field, attr] of attrs) {
        for (const node of [...document.querySelectorAll(selector)].slice(0, 10)) {
            emit(field, node.getAttribute(attr), 'DOM_ATTRIBUTE', selector);
        }
    }

    // Read labels from visible and hidden table/tooltip markup.
    const nodes = [...document.querySelectorAll(
        'label,th,td,dt,dd,span,div,p,strong,b,small,time,[title],[aria-label]'
    )].slice(0, 8000);
    for (const node of nodes) {
        const raw = String(node.innerText || node.textContent || '').trim();
        const firstLine = raw.split(/\r?\n/)[0].replace(/\s+/g, ' ').trim();
        let matched = null;
        for (const [pattern, field] of patterns) {
            const result = firstLine.match(pattern);
            if (result) {
                matched = {field, value: (result[1] || '').trim()};
                break;
            }
        }
        if (!matched) {
            for (const attr of ['title', 'aria-label']) {
                const attributeValue = node.getAttribute?.(attr);
                if (!attributeValue) continue;
                for (const [pattern, field] of patterns) {
                    const result = String(attributeValue).trim().match(pattern);
                    if (result) {
                        matched = {field, value: (result[1] || '').trim()};
                        break;
                    }
                }
                if (matched) break;
            }
        }
        if (!matched) continue;
        let value = matched.value;
        if (!value && node.nextElementSibling) {
            value = String(node.nextElementSibling.innerText || node.nextElementSibling.textContent || '').trim();
        }
        if (!value && node.parentElement?.nextElementSibling) {
            value = String(
                node.parentElement.nextElementSibling.innerText
                || node.parentElement.nextElementSibling.textContent
                || ''
            ).trim();
        }
        if (!value && node.getAttribute?.('datetime')) {
            value = node.getAttribute('datetime');
        }
        emit(matched.field, value, 'DOM_LABEL', node.tagName.toLowerCase());
    }

    // A hidden form field can retain the selected Trade Date after a postback.
    const fieldNames = {
        lastupdated: 'last_updated',
        lastupdatedat: 'last_updated',
        updatedat: 'updated_at',
        asof: 'as_of',
        asofutc: 'as_of',
        marketdataasof: 'as_of',
        settlementtimestamp: 'settlement_timestamp',
        settlementtime: 'settlement_timestamp',
        tradetimestamp: 'trade_timestamp',
        tradetime: 'trade_timestamp',
        datadate: 'data_date',
        marketdate: 'market_date',
        asofdate: 'as_of_date',
        tradedate: 'trade_date',
        settlementdate: 'settlement_date',
    };
    for (const node of [...document.querySelectorAll('input[name],input[id]')].slice(0, 2000)) {
        const name = String(node.getAttribute('name') || node.getAttribute('id') || '');
        const normalized = name.replace(/[^a-z0-9]/gi, '').toLowerCase();
        const field = fieldNames[normalized];
        if (field) emit(field, node.value || node.getAttribute('value'), 'DOM_FORM_FIELD', name);
    }

    // Inspect bounded inline scripts for explicitly named source-date fields.
    // Only values attached to known date/update keys are retained.
    const scriptText = [...document.scripts]
        .map(script => script.textContent || '')
        .join('\n')
        .slice(0, 500000);
    const keyPattern = /["']?(lastUpdatedAt|lastUpdated|updatedAt|marketDataAsOf|asOfUtc|asOfDate|asOf|settlementTimestamp|settlementTime|tradeTimestamp|tradeTime|dataDate|marketDate|tradeDate|settlementDate)["']?\s*[:=]\s*(?:"([^"]+)"|'([^']+)'|(\d{4}-\d{2}-\d{2}(?:[T ][^,}\]]+)?))/gi;
    let match;
    let scriptHits = 0;
    while ((match = keyPattern.exec(scriptText)) && scriptHits < 40) {
        const rawKey = match[1].toLowerCase();
        const field = fieldNames[rawKey.replace(/[^a-z0-9]/g, '')] || (
            rawKey.includes('trade') ? 'trade_date'
            : rawKey.includes('settlement') ? 'settlement_date'
            : rawKey.includes('asof') ? 'as_of'
            : rawKey.includes('market') ? 'market_date'
            : rawKey.includes('data') ? 'data_date'
            : 'last_updated'
        );
        emit(field, match[2] || match[3] || match[4], 'INLINE_SCRIPT', 'script');
        scriptHits += 1;
    }

    for (const node of [...document.querySelectorAll('time[datetime]')].slice(0, 20)) {
        const parentText = String(node.parentElement?.innerText || '').toLowerCase();
        if (/trade date|settlement date|as of date/.test(parentText)) {
            const field = /settlement date/.test(parentText)
                ? 'settlement_date'
                : /trade date/.test(parentText) ? 'trade_date' : 'as_of_date';
            emit(field, node.getAttribute('datetime'), 'DOM_TIME', 'time[datetime]');
        }
    }
    for (const node of [...document.querySelectorAll('meta[name],meta[property]')].slice(0, 100)) {
        const name = String(node.getAttribute('name') || node.getAttribute('property') || '').toLowerCase();
        if (/^(last-modified|updated_time|article:modified_time|og:updated_time)$/.test(name)) {
            emit('last_updated', node.getAttribute('content'), 'DOM_META', 'meta[' + name + ']');
        }
    }

    const chart = document.querySelector('img.chart');
    const panel = document.querySelector('[dataobjectid]');
    return {
        object_id: panel?.getAttribute('dataobjectid') || null,
        chart_image_url: chart ? chart.getAttribute('src') : null,
        timestamp_evidence: evidence
    };
}
"""


def _listen_quikstrike_responses(page, source_url: str) -> dict:
    """Collect source-labeled JSON timestamps; transport headers stay diagnostic."""
    capture = {"timestamp_evidence": [], "transport_headers": [], "responses_seen": 0, "content_type_counts": {}}
    try:
        base_host = (urlsplit(source_url).hostname or "").lower()
    except Exception:
        base_host = ""

    def on_response(response) -> None:
        if len(capture["timestamp_evidence"]) >= 200:
            return
        try:
            parts = urlsplit(response.url)
            host = (parts.hostname or "").lower()
            if not host:
                return
            allowed = (
                host == base_host or host == "cmegroup.com" or host.endswith(".cmegroup.com")
                or host == "quikstrike.com" or host.endswith(".quikstrike.com")
                or host == "bantix.com" or host.endswith(".bantix.com")
            )
            if not allowed:
                return
            capture["responses_seen"] += 1
            if capture["responses_seen"] > 500:
                return
            headers = response.headers or {}
            content_type = str(headers.get("content-type") or "").split(";", 1)[0].lower()
            capture["content_type_counts"][content_type] = (
                capture["content_type_counts"].get(content_type, 0) + 1
            )
            if len(capture["transport_headers"]) < 100:
                capture["transport_headers"].append({
                    "host": host,
                    "path": parts.path or "/",
                    "status": response.status,
                    "content_type": content_type,
                    "date": headers.get("date"),
                    "last_modified": headers.get("last-modified"),
                    "etag": headers.get("etag"),
                    "age": headers.get("age"),
                })
            content_length = int(headers.get("content-length") or 0)
            if content_length > 2_000_000:
                return
            if "json" in content_type.lower():
                capture["timestamp_evidence"].extend(
                    extract_timestamp_evidence(response.json(), source="NETWORK_JSON")
                )
            elif any(token in content_type.lower() for token in ("html", "javascript", "xml", "plain", "csv")):
                body_text = response.text()
                if len(body_text) <= 2_000_000:
                    capture["timestamp_evidence"].extend(
                        extract_timestamp_evidence_from_text(
                            body_text, source="NETWORK_" + content_type.upper().replace("/", "_")
                        )
                    )
        except Exception:
            # Instrumentation must never break the primary scrape path.
            return

    page.on("response", on_response)
    return capture


def _build_page_heartbeat(page, *, chart_data: dict, page_heading: str | None,
                           page_text: str, network_capture: dict) -> dict:
    try:
        dom = page.evaluate(EXTRACT_HEARTBEAT_DOM_JS) or {}
    except Exception:
        dom = {}
    evidence = []
    evidence.extend(dom.get("timestamp_evidence") or [])
    evidence.extend(extract_labeled_timestamp_evidence(page_text or ""))
    evidence.extend(network_capture.get("timestamp_evidence") or [])
    return build_quikstrike_heartbeat(
        chart_data=chart_data,
        page_heading=page_heading,
        object_id=dom.get("object_id"),
        chart_image_url=dom.get("chart_image_url"),
        timestamp_evidence=evidence,
        transport_headers=network_capture.get("transport_headers") or [],
        transport_response_count=network_capture.get("responses_seen"),
        transport_content_type_counts=network_capture.get("content_type_counts") or {},
    )


class ScrapeError(Exception):
    pass


def _launch_browser(playwright):
    """Prefer runner-provided Chrome; fall back to Playwright Chromium."""
    launch_args = ["--no-sandbox", "--disable-dev-shm-usage"]
    channel = os.environ.get("PLAYWRIGHT_BROWSER_CHANNEL", "").strip()
    if channel:
        try:
            print(f"[browser] launching Playwright channel={channel}", flush=True)
            return playwright.chromium.launch(
                channel=channel,
                headless=True,
                args=launch_args,
            )
        except Exception as exc:
            print(
                f"⚠️  Browser channel {channel!r} unavailable; "
                f"falling back to bundled Chromium: {type(exc).__name__}: {exc}",
                flush=True,
            )
    return playwright.chromium.launch(headless=True, args=launch_args)


def _select_preferred_expiration(page) -> dict:
    """เลือก Gold option expiry ตาม policy ของงานนี้.

    ปกติเลือก Gold Options Friday expiry (`OG<number><month><year>`) ที่มี DTE
    เป็นบวกน้อยที่สุด ซึ่งคือวันศุกร์ถัดไปและไม่ใช่ 0DTE Futures รายวัน. ในสัปดาห์
    สุดท้ายของเดือน ให้เลือก standard monthly Gold Options (`OG<month><year>`)
    ของเดือนปัจจุบันแทน weekly.
    """
    links = page.locator(EXPIRATION_LINK_SELECTOR)
    candidates = []
    for i in range(links.count()):
        link = links.nth(i)
        try:
            text = link.inner_text() or ""
            title = (link.get_attribute("title") or "").strip()
            code = ""
            item_name = link.locator(".item-name")
            if item_name.count():
                code = (item_name.first.inner_text(timeout=2_000) or "").strip()
            if not code:
                match = re.search(r"Option Symbol:\s*([A-Za-z0-9._-]+)", title, re.I)
                code = match.group(1).strip() if match else ""
        except Exception:
            continue
        if not code.startswith("OG"):
            continue
        match = re.search(r"\(([0-9]+(?:\.[0-9]+)?)\s*DTE\)", text, re.I)
        if not match:
            continue
        dte = float(match.group(1))
        if dte <= 0.5:
            continue
        weekly_friday = bool(re.match(r"^OG\d+[A-Z]\d$", code, re.I))
        monthly = bool(re.match(r"^OG[A-Z]\d$", code, re.I))
        if weekly_friday or monthly:
            candidates.append({"link": link, "code": code, "dte": dte, "weekly": weekly_friday, "monthly": monthly})

    if not candidates:
        # Some QuikStrike renders expose the active expiration only in the
        # heading while the selector entries are populated later. The active
        # heading is still authoritative for this snapshot, so use it rather
        # than rejecting a valid current contract.
        try:
            heading = page.locator(".viewheader-info h3").first.inner_text()
        except Exception:
            heading = ""
        match = re.search(
            r"(?P<code>[A-Za-z0-9._-]+)\s*\((?P<dte>[0-9]+(?:\.[0-9]+)?)\s*DTE\)",
            heading,
            re.I,
        )
        if match:
            dte = float(match.group("dte"))
            code = match.group("code")
            if dte > 0:
                return {
                    "selected": code,
                    "policy": "active_heading_fallback",
                    "dte_hint": dte,
                }
        return {"selected": None, "policy": "no_positive_gold_expiry_found"}

    now = datetime.now(timezone(timedelta(hours=7))).date()
    next_friday = now + timedelta(days=(4 - now.weekday()) % 7)
    next_month = (now.replace(day=28) + timedelta(days=4)).replace(day=1)
    month_end = next_month - timedelta(days=1)
    last_friday = month_end - timedelta(days=(month_end.weekday() - 4) % 7)
    last_week = next_friday >= last_friday

    if last_week:
        monthly = [x for x in candidates if x["monthly"]]
        if monthly:
            expected = max(0, (last_friday - now).days)
            chosen = min(monthly, key=lambda x: abs(x["dte"] - expected))
            policy = "current_month_end_monthly_options_last_week"
        else:
            chosen = min(candidates, key=lambda x: x["dte"])
            policy = "weekly_options_fallback_no_monthly_series"
    else:
        weekly = [x for x in candidates if x["weekly"]]
        chosen = min(weekly or candidates, key=lambda x: x["dte"])
        policy = "next_friday_weekly_options"

    selected = chosen["code"]
    current_heading = page.locator(".viewheader-info h3").first.inner_text() if page.locator(".viewheader-info h3").count() else ""
    if selected not in current_heading:
        try:
            target_link = chosen["link"]
            if not target_link.is_visible():
                trigger = page.locator("#ctl00_ucSelector_hlExpiration")
                if trigger.count():
                    trigger.click(timeout=10_000)
                    page.wait_for_timeout(250)
            # Expiration links live inside a hidden popup; force the ASP.NET
            # postback click rather than relying on popup visibility.
            target_link.click(force=True, timeout=10_000)
            # This postback is a full reload in some QuikStrike deployments
            # and an async update in others. A short polling loop handles both
            # without relying on a navigation event that can be missed.
            for _ in range(30):
                page.wait_for_timeout(1_000)
                heading = page.locator(".viewheader-info h3").first.inner_text() if page.locator(".viewheader-info h3").count() else ""
                if selected in heading:
                    break
            else:
                raise ScrapeError(f"postback แล้วแต่ heading ไม่เปลี่ยนเป็น {selected}")
        except Exception as exc:
            raise ScrapeError(f"เลือก expiration {selected} ไม่สำเร็จ: {exc}") from exc
    return {"selected": selected, "policy": policy, "dte_hint": chosen["dte"]}


def _load_oi_chart(page) -> None:
    """คลิก OI tab ที่ยังเปิดให้ใช้ฟรี แล้วรอ chart โหลด."""
    oi_link = page.locator(f"#{OI_LINK_ID}")
    if oi_link.count():
        try:
            oi_link.click(force=True, timeout=15_000)
            page.wait_for_timeout(2_000)
        except Exception:
            pass
    try:
        # ResizerPanel loads Chart.aspx asynchronously; GitHub Actions runners
        # are often slower than local Chromium, so give the first chart up to
        # 35 seconds to appear before deciding that a postback is necessary.
        page.wait_for_selector(OI_SELECTOR, state="attached", timeout=15_000)
        return
    except PlaywrightTimeoutError:
        pass

    # Some free-tier pages render the OI chart as Highcharts rather than an
    # image-map. Let scrape() use its Highcharts fallback instead of trying to
    # click the unavailable Intraday tab.
    return


def _read_highcharts(page) -> dict:
    return page.evaluate(EXTRACT_HIGHCHARTS_JS)


def _read_secondary_oi_views(page) -> dict:
    """Read OI Change and Churn from the live QuikStrike UI when exposed."""
    candidates = {
        "oi_change": [
            "#MainContent_ucViewControl_IntegratedV2VExpectedRange_lbOIChg",
            "#MainContent_ucViewControl_IntegratedV2VExpectedRange_lbOIChange",
        ],
        "churn": [
            "#MainContent_ucViewControl_IntegratedV2VExpectedRange_lbChurn",
        ],
    }
    out = {}

    for name, selectors in candidates.items():
        link = None
        for selector in selectors:
            loc = page.locator(selector)
            if loc.count():
                link = loc.first
                break

        if link is None:
            label = re.compile(
                r"^\s*(?:OI\s*Change|OI\s*Chg|Churn)(?:\s*\([^)]*\))?\s*$",
                re.I,
            )
            loc = page.get_by_text(label)
            if loc.count():
                link = loc.first

        if link is None:
            # Last fallback: match the semantic label instead of requiring an
            # exact DOM id/text. QuikStrike has changed these labels across
            # renderers and deployments.
            label_text = "oi change" if name == "oi_change" else "churn"
            loc = page.locator("a,button,[role='tab'],[role='button'],input")
            for i in range(min(loc.count(), 500)):
                try:
                    text = " ".join((loc.nth(i).inner_text() or loc.nth(i).get_attribute("value") or "").split()).lower()
                    if label_text in text:
                        link = loc.nth(i)
                        break
                except Exception:
                    continue

        if link is None:
            continue

        try:
            if not link.is_visible():
                continue
            link.click(force=True, timeout=15_000)
            page.wait_for_timeout(2_500)

            aux = page.evaluate(EXTRACT_AUX_IMAGE_MAP_JS)
            if aux.get("rows"):
                out[name] = aux
                continue

            data = _read_highcharts(page)
            if data.get("charts"):
                out[name] = data
        except Exception:
            continue

    return out



def _inspect_product_selector(page) -> dict:
    """Capture sanitized QuikStrike product-selector controls without changing state."""
    try:
        return page.evaluate(
            """
            () => {
              const visible = (el) => {
                const rect = el.getBoundingClientRect();
                const style = window.getComputedStyle(el);
                return rect.width > 0 && rect.height > 0 &&
                       style.visibility !== 'hidden' && style.display !== 'none';
              };
              const nodes = [...document.querySelectorAll(
                'select,button,a,input,[role],[class*="product" i],[id*="product" i],' +
                '[class*="selector" i],[id*="selector" i],[class*="dropdown" i],[id*="dropdown" i]'
              )];
              const seen = new Set();
              const controls = [];
              for (const el of nodes) {
                if (seen.has(el) || controls.length >= 100) continue;
                seen.add(el);
                const text = String(el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
                const id = String(el.id || '');
                const cls = String(el.className?.baseVal || el.className || '');
                const aria = String(el.getAttribute('aria-label') || '');
                const title = String(el.getAttribute('title') || '');
                const hint = (id + ' ' + cls + ' ' + aria + ' ' + title + ' ' + text).toLowerCase();
                if (!/product|group|gold|silver|crude|oil|energy|metal|selector|dropdown|expiration/.test(hint)) continue;
                const row = {
                  tag: el.tagName.toLowerCase(),
                  id: id.slice(0, 160),
                  class_name: cls.slice(0, 220),
                  text: text.slice(0, 180),
                  aria_label: aria.slice(0, 120),
                  title: title.slice(0, 120),
                  role: String(el.getAttribute('role') || '').slice(0, 60),
                  visible: visible(el),
                };
                if (el.tagName === 'SELECT') {
                  row.name = String(el.getAttribute('name') || '').slice(0, 120);
                  row.options = [...el.options].slice(0, 80).map(option => ({
                    text: String(option.textContent || '').trim().slice(0, 100),
                    value: String(option.value || '').slice(0, 100),
                    selected: option.selected,
                  }));
                }
                controls.push(row);
              }
              const lines = String(document.body?.innerText || '').split('\\n')
                .map(x => x.trim()).filter(Boolean)
                .filter(x => /product|group|gold|silver|crude|oil|energy|metal|expiration/i.test(x))
                .slice(0, 80);
              return { control_count: controls.length, controls, matching_text_lines: lines };
            }
            """
        )
    except Exception as exc:
        return {"status": "ERROR", "error": type(exc).__name__}




def _visible_product_menu_state(page) -> dict:
    """Read current selector menu labels and selection state without mutating data."""
    return page.evaluate(
        """
        () => {
          const visible = (el) => {
            const rect = el.getBoundingClientRect();
            const style = window.getComputedStyle(el);
            return rect.width > 0 && rect.height > 0 &&
                   style.visibility !== 'hidden' && style.display !== 'none';
          };
          const root = document.querySelector('#ctl11_ucProductSelectorPopup_pnlProductSelectorPopup');
          if (!root) return {present: false, visible: false};
          const links = (selector) => [...root.querySelectorAll(selector)].map(el => ({
            text: String(el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim(),
            title: String(el.getAttribute('title') || ''),
            selected: el.classList.contains('selected') ||
                      String(el.className || '').includes('selected'),
            visible: visible(el)
          })).filter(x => x.text).slice(0, 100);
          const products = root.querySelector('.products.left');
          return {
            present: true,
            visible: visible(root),
            groups: links('.product-selector.group a'),
            product_labels: products
              ? [...products.querySelectorAll('a')].map(el => ({
                  text: String(el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim(),
                  title: String(el.getAttribute('title') || ''),
                  selected: el.classList.contains('selected'),
                  visible: visible(el)
                })).filter(x => x.text).slice(0, 100)
              : [],
            product_panel_text: products
              ? String(products.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 1200)
              : ''
          };
        }
        """
    )


def diagnose_quikstrike_products(
    url: str | None = None,
    *,
    targets: tuple[str, ...] = ("SI", "CL"),
) -> dict:
    """Read-only experiment of the QuikStrike product selector and OI chart.

    The diagnostic never saves product selection, changes application data, or
    calls the live pipeline. A product is only marked verified after the
    selected product label and a corresponding option chart are both observed.
    """
    resolved_url = url or os.environ.get("QUIKSTRIKE_URL", "")
    if not resolved_url:
        raise ScrapeError("QUIKSTRIKE_URL_EMPTY")
    requested = tuple(str(x).upper() for x in targets)
    results: dict[str, dict] = {}

    with sync_playwright() as p:
        browser = _launch_browser(p)
        context_options = {
            "viewport": {"width": 1600, "height": 1000},
            "device_scale_factor": 1,
            "extra_http_headers": {"Referer": QUIKSTRIKE_REFERER},
        }
        if os.path.exists(QUIKSTRIKE_SESSION_STATE):
            context_options["storage_state"] = QUIKSTRIKE_SESSION_STATE
        context = browser.new_context(**context_options)
        page = context.new_page()
        try:
            page.goto(resolved_url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(800)
            selector = page.locator("#ctl11_hlProductText")
            arrow = page.locator("#ctl11_hlProductArrow")
            if not selector.count() and not arrow.count():
                return {
                    "status": "PRODUCT_SELECTOR_NOT_FOUND",
                    "products": {
                        symbol: {"status": "PRODUCT_SELECTOR_NOT_FOUND"}
                        for symbol in requested
                    },
                }
            root = page.locator("#ctl11_ucProductSelectorPopup_pnlProductSelectorPopup")
            if not root.count():
                return {
                    "status": "PRODUCT_POPUP_NOT_FOUND",
                    "products": {
                        symbol: {"status": "PRODUCT_POPUP_NOT_FOUND"}
                        for symbol in requested
                    },
                }
            open_attempts = []
            initial_menu = {"visible": False}
            for trigger_selector in ("#ctl11_hlProductText", "#ctl11_hlProductArrow"):
                trigger = page.locator(trigger_selector)
                if not trigger.count() or not trigger.is_visible():
                    open_attempts.append({"trigger": trigger_selector, "status": "NOT_VISIBLE"})
                    continue
                try:
                    trigger.click(force=True, timeout=5_000)
                    page.wait_for_timeout(500)
                    initial_menu = _visible_product_menu_state(page)
                    open_attempts.append({"trigger": trigger_selector, "status": "CLICKED", "visible": initial_menu.get("visible")})
                    if initial_menu.get("visible"):
                        break
                    trigger.hover(timeout=2_000)
                    page.wait_for_timeout(300)
                    initial_menu = _visible_product_menu_state(page)
                    open_attempts.append({"trigger": trigger_selector, "status": "HOVERED", "visible": initial_menu.get("visible")})
                    if initial_menu.get("visible"):
                        break
                except Exception as exc:
                    detail = re.sub(r"https?://\S+", "[url]", str(exc))
                    detail = re.sub(r"(?i)(qsid|insid)=\S+", r"\1=[redacted]", detail)
                    open_attempts.append({"trigger": trigger_selector, "status": "ERROR", "error_type": type(exc).__name__, "error": detail[:200]})
            initial_menu["open_attempts"] = open_attempts
            if not initial_menu.get("visible"):
                return {
                    "status": "PRODUCT_MENU_NOT_OPEN",
                    "selector_button_visible": bool(selector.count() and selector.is_visible()),
                    "selector_arrow_visible": bool(arrow.count() and arrow.is_visible()),
                    "menu": initial_menu,
                    "products": {
                        symbol: {"status": "PRODUCT_MENU_NOT_OPEN"}
                        for symbol in requested
                    },
                    "safety": {
                        "database_access": False,
                        "customer_messaging": False,
                        "order_routing": False,
                        "live_pipeline": False,
                        "session_persistence": False,
                    },
                }
            for target_index, symbol in enumerate(requested):
                if target_index > 0:
                    # Probe each product from a fresh QuikStrike page/session view.
                    page.goto(resolved_url, wait_until="domcontentloaded", timeout=60_000)
                    page.wait_for_timeout(800)
                    initial_menu = _open_product_selector_menu(page)
                    if not initial_menu.get("visible"):
                        results[symbol] = {
                            "requested_underlying": symbol,
                            "status": "PRODUCT_MENU_NOT_OPEN",
                            "menu": initial_menu,
                        }
                        continue

                record: dict = {
                    "requested_underlying": symbol,
                    "status": "UNRESOLVED",
                    "initial_menu_visible": initial_menu.get("visible", False),
                }
                results[symbol] = record

                if symbol == "SI":
                    group = "Metals"
                    expected_fragment = "Silver"
                    expected_identity = re.compile(r"Silver\s*\(SO\s*\|\s*SI\)", re.I)
                elif symbol == "CL":
                    group = "Energy"
                    expected_fragment = "Crude Oil"
                    expected_identity = re.compile(
                        r"Crude\s*Oil\s*\([^)]*\bCL\b[^)]*\)", re.I
                    )
                else:
                    record["status"] = "UNSUPPORTED_DIAGNOSTIC_TARGET"
                    continue

                try:
                    group_link = root.locator(".product-selector.group a").filter(
                        has_text=re.compile(rf"^\s*{re.escape(group)}\s*$", re.I)
                    )
                    if not group_link.count():
                        record["status"] = "PRODUCT_GROUP_NOT_FOUND"
                        record["menu"] = _visible_product_menu_state(page)
                        continue
                    group_link.first.click(force=True, timeout=10_000)
                    page.wait_for_timeout(500)

                    menu = _visible_product_menu_state(page)
                    record["product_group"] = group
                    record["available_group_labels"] = [
                        {
                            "label": str(item.get("text") or "")[:100],
                            "selected": bool(item.get("selected")),
                        }
                        for item in menu.get("groups", [])
                    ][:60]
                    record["product_group_selected"] = any(
                        item.get("selected") and item.get("text", "").lower() == group.lower()
                        for item in menu.get("groups", [])
                    )

                    # Energy has an additional product-family level (for example
                    # Crude Oil). Resolve that family only from the visible menu,
                    # never by assuming WTI uses the CL option product code.
                    if symbol == "CL":
                        family_links = root.locator(".product-selector.group a").filter(
                            has_text=re.compile(r"^\s*Crude Oil\s*$", re.I)
                        )
                        family_group = next(
                            (
                                item for item in menu.get("groups", [])
                                if str(item.get("text") or "").strip().lower() == "crude oil"
                            ),
                            None,
                        )
                        if family_group is not None and not family_group.get("selected"):
                            if family_links.count() == 1:
                                family_links.first.click(force=True, timeout=10_000)
                                page.wait_for_timeout(500)
                                menu = _visible_product_menu_state(page)
                                record["product_family_selected"] = True
                            else:
                                record["product_family_selected"] = False
                        else:
                            record["product_family_selected"] = bool(
                                family_group and family_group.get("selected")
                            )
                        record["available_group_labels_after_family"] = [
                            {
                                "label": str(item.get("text") or "")[:100],
                                "selected": bool(item.get("selected")),
                            }
                            for item in menu.get("groups", [])
                        ][:60]

                    labels = menu.get("product_labels") or []
                    record["product_panel_text"] = str(menu.get("product_panel_text") or "")[:1200]
                    record["available_products"] = [
                        {
                            "label": str(item.get("text") or "")[:120],
                            "selected": bool(item.get("selected")),
                        }
                        for item in labels
                    ][:40]

                    matches = [
                        item for item in labels
                        if expected_identity.search(str(item.get("text") or ""))
                    ]
                    # If the exact label is unavailable, preserve candidate labels
                    # for an operator rather than inferring from an underlying code.
                    if len(matches) != 1:
                        record["status"] = (
                            "PRODUCT_LABEL_AMBIGUOUS" if matches
                            else "PRODUCT_LABEL_NOT_FOUND"
                        )
                        continue

                    target_label = str(matches[0].get("text") or "").strip()
                    product_links = root.locator(".products.left a").filter(
                        has_text=re.compile(rf"^\s*{re.escape(target_label)}\s*$", re.I)
                    )
                    if product_links.count() != 1:
                        record["status"] = "PRODUCT_LINK_AMBIGUOUS"
                        continue
                    product_links.first.click(force=True, timeout=15_000)
                    heading = ""
                    selector_label = ""
                    page_title = ""
                    current_selected = []
                    active_menu = {}
                    # Wait for either the product heading or selector label to update.
                    for _ in range(24):
                        page.wait_for_timeout(500)
                        try:
                            heading_locator = page.locator(".viewheader-info h3")
                            heading = (heading_locator.first.inner_text(timeout=1_000) or "").strip() if heading_locator.count() else ""
                        except Exception:
                            heading = ""
                        try:
                            label_locator = page.locator("#ctl11_hlProductText")
                            selector_label = (label_locator.first.inner_text(timeout=1_000) or "").strip() if label_locator.count() else ""
                        except Exception:
                            selector_label = ""
                        try:
                            page_title = (page.title() or "").strip()
                        except Exception:
                            page_title = ""
                        if expected_fragment.lower() in heading.lower() or expected_fragment.lower() in selector_label.lower():
                            break
                    try:
                        active_menu = _visible_product_menu_state(page)
                        current_selected = [
                            str(item.get("text") or "").strip()
                            for item in active_menu.get("product_labels") or []
                            if item.get("selected")
                        ]
                    except Exception:
                        active_menu = {}
                        current_selected = []
                    record["selected_product_label"] = target_label
                    record["active_selected_labels"] = current_selected[:10]
                    record["selector_label"] = selector_label[:160]
                    record["page_heading"] = heading[:240]
                    record["page_title"] = page_title[:160]
                    record["page_url_path"] = urlsplit(page.url).path[:180]
                    identity_selected = (
                        any(target_label.lower() == value.lower() for value in current_selected)
                        or expected_fragment.lower() in heading.lower()
                        or expected_fragment.lower() in selector_label.lower()
                    )
                    record["selector_identity_confirmed"] = identity_selected

                    expiration_rows = []
                    links = page.locator(EXPIRATION_LINK_SELECTOR)
                    for idx in range(min(links.count(), 80)):
                        link = links.nth(idx)
                        try:
                            text = (link.inner_text(timeout=1_500) or "").strip()
                            title = (link.get_attribute("title") or "").strip()
                            item_name = link.locator(".item-name")
                            code = (
                                (item_name.first.inner_text(timeout=1_000) or "").strip()
                                if item_name.count() else ""
                            )
                            if not code:
                                match = re.search(
                                    r"Option Symbol:\s*([A-Za-z0-9._-]+)",
                                    title,
                                    re.I,
                                )
                                code = match.group(1) if match else ""
                            if text or code:
                                expiration_rows.append({
                                    "code": code[:60],
                                    "text": text[:120],
                                })
                        except Exception:
                            continue
                    record["expiration_count"] = len(expiration_rows)
                    record["expirations"] = expiration_rows[:30]

                    # Verify the OI view after the product switch.
                    _load_oi_chart(page)
                    chart_data = page.evaluate(EXTRACT_INTRADAY_JS)
                    if not chart_data.get("strike_rows"):
                        chart_data = page.evaluate(EXTRACT_HIGHCHARTS_JS)
                    legacy_charts = chart_data.get("charts") or []
                    series_names = [
                        str(series.get("name") or "")
                        for chart in legacy_charts if isinstance(chart, dict)
                        for series in (chart.get("series") or [])
                        if isinstance(series, dict)
                    ]
                    strike_rows = chart_data.get("strike_rows") or []
                    record["oi_chart"] = {
                        "strike_row_count": len(strike_rows),
                        "legacy_chart_count": len(legacy_charts),
                        "series_names": series_names[:20],
                        "point_count": sum(
                            len(series.get("data") or [])
                            for chart in legacy_charts if isinstance(chart, dict)
                            for series in (chart.get("series") or [])
                            if isinstance(series, dict)
                        ),
                    }
                    heading_matches = (
                        expected_fragment.lower() in heading.lower()
                        or expected_fragment.lower() in selector_label.lower()
                        or any(expected_fragment.lower() in value.lower() for value in current_selected)
                    )
                    has_chart = bool(strike_rows or record["oi_chart"]["point_count"])
                    if identity_selected and heading_matches and has_chart:
                        record["status"] = "PRODUCT_AND_OI_CHART_VERIFIED"
                    elif not identity_selected:
                        record["status"] = "PRODUCT_SELECTION_NOT_CONFIRMED"
                    elif not has_chart:
                        record["status"] = "OI_CHART_NOT_AVAILABLE"
                    else:
                        record["status"] = "PRODUCT_HEADING_MISMATCH"
                except Exception as exc:
                    detail = re.sub(r"https?://\S+", "[url]", str(exc))
                    detail = re.sub(r"(?i)(qsid|insid)=\S+", r"\1=[redacted]", detail)
                    record["status"] = "DIAGNOSTIC_ERROR"
                    record["error_type"] = type(exc).__name__
                    record["error"] = detail[:300]

                # Re-open the product selector for the next independent target.
                if symbol != requested[-1]:
                    try:
                        page.locator("#ctl11_hlProductText").click(force=True, timeout=5_000)
                        page.wait_for_timeout(300)
                    except Exception:
                        pass

            return {
                "status": (
                    "OK"
                    if results and all(
                        item.get("status") == "PRODUCT_AND_OI_CHART_VERIFIED"
                        for item in results.values()
                    )
                    else "PARTIAL"
                ),
                "selector_initial_state": initial_menu,
                "products": results,
                "safety": {
                    "database_access": False,
                    "customer_messaging": False,
                    "order_routing": False,
                    "live_pipeline": False,
                    "session_persistence": False,
                },
            }
        finally:
            browser.close()



def scrape(url: str | None = None) -> dict:
    url = url or os.environ.get("QUIKSTRIKE_URL", "")
    if not url:
        raise ScrapeError("QUIKSTRIKE_URL ว่างเปล่า")

    with sync_playwright() as p:
        browser = _launch_browser(p)
        context_options = {
            "viewport": {"width": 1600, "height": 1000},
            "device_scale_factor": 2,
            "extra_http_headers": {"Referer": QUIKSTRIKE_REFERER},
        }
        if os.path.exists(QUIKSTRIKE_SESSION_STATE):
            context_options["storage_state"] = QUIKSTRIKE_SESSION_STATE
        context = browser.new_context(**context_options)
        page = context.new_page()
        network_capture = _listen_quikstrike_responses(page, url)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(500)
            expiration_selection = _select_preferred_expiration(page)
            _load_oi_chart(page)
            page.wait_for_timeout(500)

            page_text = page.locator("body").inner_text()
            page_heading = None
            heading_locator = page.locator(".viewheader-info h3")
            if heading_locator.count():
                page_heading = heading_locator.first.inner_text()

            chart_data = page.evaluate(EXTRACT_INTRADAY_JS)
            if not chart_data.get("strike_rows"):
                # ใช้ fallback เฉพาะกรณี CME เปลี่ยนกลับไปใช้ Highcharts
                chart_data = page.evaluate(EXTRACT_HIGHCHARTS_JS)
                if chart_data.get("error") or not chart_data.get("charts"):
                    raise ScrapeError(
                        chart_data.get("error")
                        or "ไม่พบข้อมูล strike ใน QuikStrike chart"
                    )

            secondary_views = _read_secondary_oi_views(page)
            # Return to the primary OI view before capturing the image sent to Telegram.
            oi_link = page.locator(f"#{OI_LINK_ID}")
            if oi_link.count():
                try:
                    oi_link.click(force=True, timeout=15_000)
                    page.wait_for_timeout(2_000)
                except Exception:
                    pass

            screenshot = None
            try:
                chart_image = page.locator("img.chart")
                if chart_image.count() and chart_image.first.is_visible():
                    screenshot = chart_image.first.screenshot(type="png")
                else:
                    chart_container = page.locator("#chart")
                    if chart_container.count() and chart_container.first.is_visible():
                        screenshot = chart_container.first.screenshot(type="png")
            except Exception:
                screenshot = None

            # Last-resort source capture: the actual rendered QuikStrike page.
            if not screenshot:
                try:
                    screenshot = page.screenshot(
                        type="png", full_page=False, animations="disabled"
                    )
                except Exception:
                    screenshot = None

            result = {
                "product_selector_inspection": _inspect_product_selector(page),
                "source": "quikstrike_open_interest_image_map"
                if chart_data.get("strike_rows")
                else "quikstrike_highcharts_fallback",
                "chart_data": chart_data,
                "secondary_views": secondary_views,
                "expiration_selection": expiration_selection,
                "page_heading": page_heading,
                "page_text": page_text,
                "screenshot": screenshot,
                "quikstrike_heartbeat": _build_page_heartbeat(
                    page,
                    chart_data=chart_data,
                    page_heading=page_heading,
                    page_text=page_text,
                    network_capture=network_capture,
                ),
            }
            return result
        finally:
            browser.close()


if __name__ == "__main__":
    import json

    result = scrape()
    debug = {
        **result,
        "screenshot": (
            f"<{len(result['screenshot'])} bytes>"
            if result.get("screenshot")
            else None
        ),
    }
    print(json.dumps(debug, ensure_ascii=False, indent=2))



def _chart_fingerprint(page) -> str:
    """Fingerprint the currently rendered OI surface.

    QuikStrike may leave the previous image-map attached while an expiration
    postback is still updating. We must prove the chart changed before storing
    it under the new expiration identity.
    """
    return page.evaluate("""
    () => {
        const parseFields = (value) => {
            const out = {};
            for (const item of (value || '').split('~')) {
                const sep = item.indexOf('|');
                if (sep < 0) continue;
                out[item.slice(0, sep)] = item.slice(sep + 1);
            }
            return out;
        };
        const areas = [...document.querySelectorAll('map area[fields]')];
        const rows = areas
            .map(a => parseFields(a.getAttribute('fields')))
            .filter(f => f.oiCall !== undefined || f.oiPut !== undefined);
        const sample = rows.slice(0, 3).map(f => ({
            title: f.title || null,
            call: f.oiCall || null,
            put: f.oiPut || null,
            total: f.oiTotal || null
        }));
        const chart = document.querySelector('img.chart');
        return JSON.stringify({
            heading: document.querySelector('.viewheader-info h3')?.innerText || '',
            object_id: document.querySelector('[dataobjectid]')?.getAttribute('dataobjectid') || '',
            count: rows.length,
            sample,
            src: chart?.getAttribute('src') || ''
        });
    }
    """)


def _open_expiration_menu(page) -> None:
    """Open the rendered expiration selector before discovering its entries."""
    triggers = [
        page.locator("#ctl00_ucSelector_hlExpiration"),
        page.get_by_text(re.compile(r"^\\s*EXPIRATION\\s*:?\\s*$", re.I)),
        page.locator("[aria-label*='expiration' i]"),
        page.locator("[title*='expiration' i]"),
        page.get_by_text("Expiration", exact=True),
        page.get_by_text("Expirations", exact=True),
    ]
    for trigger in triggers:
        try:
            if trigger.count() and trigger.first.is_visible():
                trigger.first.click(timeout=5_000, force=True)
                page.wait_for_timeout(1_500)
                return
        except Exception:
            continue


def _extract_dte(text: str) -> float | None:
    """Accept the common QuikStrike renderings: '(12.5 DTE)' or 'DTE: 12.5'."""
    patterns = (
        r"\(([0-9]+(?:\.[0-9]+)?)\s*DTE\)",
        r"\bDTE\s*[:=-]?\s*([0-9]+(?:\.[0-9]+)?)",
    )
    for pattern in patterns:
        match = re.search(pattern, text or "", re.I)
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                pass
    return None


def _expiration_code_from_text(text: str, dte_match: re.Match[str] | None = None) -> str:
    """Recover an option code from visible anchor text without assuming OG."""
    if not text:
        return ""
    prefix = text[:dte_match.start()] if dte_match else text
    tokens = re.findall(r"[A-Za-z0-9._-]+", prefix)
    for token in reversed(tokens):
        if re.search(r"[A-Za-z]", token) and re.search(r"\d", token) and 2 <= len(token) <= 20:
            return token
    return ""


def _discover_gold_expirations(page, limit: int = 7) -> list[dict]:
    """Discover real expiration identities despite delayed/changed QuikStrike rendering."""
    for attempt in range(3):
        _open_expiration_menu(page)
        page.wait_for_timeout(1500 if attempt == 0 else 2500)

        links = page.locator(EXPIRATION_LINK_SELECTOR)
        if links.count() == 0:
            links = page.locator("a,button,[role='option'],[role='menuitem'],li")
        if links.count() == 0:
            links = page.locator("a")

        candidates = []
        seen = set()
        for i in range(links.count()):
            link = links.nth(i)
            try:
                text = (link.inner_text() or "").strip()
                title = (link.get_attribute("title") or "").strip()
            except Exception:
                continue

            metadata = "\n".join(x for x in (text, title) if x)
            if not metadata or ("DTE" not in metadata.upper() and "OPTION EXPIRATION" not in metadata.upper()):
                continue

            dte = _extract_dte(metadata)
            if dte is None or dte <= 0:
                continue

            code = ""
            try:
                item_name = link.locator(".item-name")
                if item_name.count():
                    code = (item_name.first.inner_text(timeout=2_000) or "").strip()
            except Exception:
                pass
            if not code:
                match = re.search(r"Option Symbol:\s*([A-Za-z0-9._-]+)", metadata, re.I)
                code = match.group(1).strip() if match else ""
            if not code:
                code = _expiration_code_from_text(metadata, re.search(
                    r"(?:(?:\([0-9]+(?:\.[0-9]+)?)\s*DTE\))|(?:DTE\s*[:=-]?\s*[0-9]+(?:\.[0-9]+)?))",
                    metadata, re.I,
                ))
            code = code.strip()
            if not code or code.upper() in seen:
                continue

            seen.add(code.upper())
            candidates.append({
                "code": code,
                "dte": dte,
                "title": title,
                "text": text,
                "id": (link.get_attribute("id") or "").strip(),
            })

        candidates.sort(key=lambda x: (x["dte"], x["code"]))
        if candidates:
            return candidates[: max(1, int(limit))]

        # Active heading can identify the current expiry even if the dropdown
        # itself has not rendered yet.
        heading = ""
        try:
            if page.locator(".viewheader-info h3").count():
                heading = page.locator(".viewheader-info h3").first.inner_text(timeout=2_000)
        except Exception:
            pass
        match = re.search(
            r"(?P<code>[A-Za-z0-9._-]+)\s*\((?P<dte>[0-9]+(?:\.[0-9]+)?)\s*DTE\)",
            heading,
            re.I,
        )
        if match and float(match.group("dte")) > 0:
            code = match.group("code")
            print(f"⚠️  QuikStrike expiration menu not rendered; using active heading {code} ({match.group('dte')} DTE)")
            return [{"code": code, "dte": float(match.group("dte"))}]

        if attempt < 2:
            try:
                page.wait_for_function(
                    """() => {
                        const t = document.body?.innerText || '';
                        return /DTE/i.test(t) ||
                               !!document.querySelector('.viewheader-info h3') ||
                               !!document.querySelector('img.chart') ||
                               !!document.querySelector('map area[fields]');
                    }""",
                    timeout=5_000,
                )
            except Exception:
                pass

    heading = ""
    try:
        if page.locator(".viewheader-info h3").count():
            heading = page.locator(".viewheader-info h3").first.inner_text(timeout=2_000)
    except Exception:
        pass
    body_text = ""
    try:
        body_text = page.locator("body").inner_text(timeout=2_000)
    except Exception:
        pass
    dte_lines = [line.strip() for line in body_text.splitlines() if "DTE" in line.upper()][:12]
    anchor_count = page.locator("a").count()
    page_title = page.title()
    page_url = page.url or ""
    print(f"[scrape] expiration discovery failed | title={page_title!r} | url={page_url!r}")
    print(f"[scrape] page text preview={body_text[:500]!r}")
    if (
        "errorpage.aspx" in page_url.lower()
        or "quikstrike error" in page_title.lower()
        or ("objectstore" in body_text.lower() and "not found" in body_text.lower())
        or "stored object" in body_text.lower()
    ):
        raise ScrapeError(
            "QUIKSTRIKE_SESSION_INVALID"
            f" | title={page_title!r} | url={page_url!r}"
        )
    raise ScrapeError(
        "ไม่พบ Gold expirations ที่มี DTE"
        f" | heading={heading!r} | anchors={anchor_count}"
        f" | DTE_text={dte_lines!r}"
    )

def _expiration_target(page, code: str):
    """Find the exact visible QuikStrike expiration control, never a hidden duplicate."""
    exact = page.locator(
        f"a[title*='Option Symbol: {code}' i], "
        f"button[title*='Option Symbol: {code}' i], "
        f"[role='option'][title*='Option Symbol: {code}' i]"
    )
    visible_targets = []
    for i in range(exact.count()):
        candidate = exact.nth(i)
        try:
            if candidate.is_visible():
                visible_targets.append(candidate)
        except Exception:
            continue
    if visible_targets:
        return visible_targets[0]
    if exact.count():
        return exact.first

    links = page.locator(EXPIRATION_LINK_SELECTOR)
    if links.count() == 0:
        links = page.locator("a,button,[role='option'],[role='menuitem'],li")
    if links.count() == 0:
        links = page.locator("a")

    matches = []
    for i in range(links.count()):
        link = links.nth(i)
        try:
            text = (link.inner_text() or "").strip()
            title = (link.get_attribute("title") or "").strip()
            item_name = link.locator(".item-name")
            candidate = (
                (item_name.first.inner_text(timeout=2_000) or "").strip()
                if item_name.count() else ""
            )
        except Exception:
            continue
        metadata = "\n".join(x for x in (text, title) if x)
        if not candidate:
            match = re.search(r"Option Symbol:\s*([A-Za-z0-9._-]+)", metadata, re.I)
            candidate = match.group(1).strip() if match else ""
        if candidate.upper() == code.upper():
            matches.append(link)

    for link in matches:
        try:
            if link.is_visible():
                return link
        except Exception:
            continue
    return matches[0] if matches else None


def _activate_expiration(page, code: str) -> None:
    """Select one expiration and prove the rendered heading changed to that exact code."""
    try:
        heading = page.locator(".viewheader-info h3").first.inner_text()
    except Exception:
        heading = ""
    if code and code in heading:
        return

    target = _expiration_target(page, code)
    if target is None:
        try:
            _open_expiration_menu(page)
            target = _expiration_target(page, code)
        except Exception:
            target = None
    if target is None:
        raise ScrapeError(f"ไม่พบ expiration {code}")

    before = _chart_fingerprint(page)
    for attempt in range(2):
        try:
            if not target.is_visible():
                trigger = page.locator("#ctl00_ucSelector_hlExpiration")
                if trigger.count():
                    trigger.click(timeout=10_000, force=True)
                    page.wait_for_timeout(500)
                    target = _expiration_target(page, code) or target
            target.click(force=True, timeout=10_000)
            last_heading = ""
            # Bound each expiration transition. A QuikStrike ASP.NET postback
            # can stall for a long time; one bad expiry must not consume the
            # entire scheduled job.
            for _ in range(30):
                page.wait_for_timeout(500)
                heading = (
                    page.locator(".viewheader-info h3").first.inner_text()
                    if page.locator(".viewheader-info h3").count()
                    else ""
                )
                current = _chart_fingerprint(page)
                if code in heading and current != before:
                    return
                last_heading = heading

            # The first click can race an ASP.NET menu refresh. Re-open the
            # dropdown and resolve the exact Option Symbol before retrying.
            if attempt == 0:
                _open_expiration_menu(page)
                page.wait_for_timeout(750)
                target = _expiration_target(page, code)
                if target is None:
                    break
                before = _chart_fingerprint(page)
        except Exception as exc:
            if attempt == 1:
                raise ScrapeError(f"เลือก expiration {code} ไม่สำเร็จ: {exc}") from exc
            _open_expiration_menu(page)
            target = _expiration_target(page, code)
            if target is None:
                break

    raise ScrapeError(
        f"expiration {code} เปลี่ยน heading เป็น '{last_heading}' แต่ไม่สามารถยืนยัน "
        "OI chart identity ได้ — หยุดเพื่อป้องกันการติดป้ายข้อมูลผิด"
    )

def scrape_multi_expiration(url: str | None = None, limit: int = 7) -> dict:
    """Scrape several real Gold expirations in one browser session.

    The first snapshot remains compatible with scrape()/parse(). Additional
    snapshots are returned under expiration_snapshots and are not collapsed
    into a single synthetic DTE.
    """
    url = url or os.environ.get("QUIKSTRIKE_URL", "")
    if not url:
        raise ScrapeError("QUIKSTRIKE_URL ว่างเปล่า")

    with sync_playwright() as p:
        browser = _launch_browser(p)
        context_options = {
            "viewport": {"width": 1600, "height": 1000},
            "extra_http_headers": {"Referer": QUIKSTRIKE_REFERER},
        }
        if os.path.exists(QUIKSTRIKE_SESSION_STATE):
            context_options["storage_state"] = QUIKSTRIKE_SESSION_STATE
        context = browser.new_context(**context_options)
        page = context.new_page()
        network_capture = _listen_quikstrike_responses(page, url)
        try:
            print("[scrape] goto QuikStrike...", flush=True)
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(500)
            print("[scrape] discovering expirations...", flush=True)
            candidates = _discover_gold_expirations(page, limit=limit)
            print(f"[scrape] discovered {len(candidates)} expiration(s): {[x['code'] for x in candidates]}", flush=True)
            if not candidates:
                raise ScrapeError("ไม่พบ Gold expirations ที่มี DTE")

            snapshots = []
            try:
                configured_budget = int(
                    os.environ.get("QUIKSTRIKE_MULTI_EXPIRY_BUDGET_SECONDS", "840")
                )
            except (TypeError, ValueError):
                configured_budget = 840
                print(
                    "🟠 Invalid QUIKSTRIKE_MULTI_EXPIRY_BUDGET_SECONDS; using 840s",
                    flush=True,
                )
            scrape_budget_seconds = max(120, configured_budget)
            scrape_deadline = time.monotonic() + scrape_budget_seconds
            for index, candidate in enumerate(candidates):
                remaining = scrape_deadline - time.monotonic()
                if remaining <= 0:
                    print(
                        f"[scrape] budget exhausted after {len(snapshots)} expiration(s); "
                        f"stopping multi-expiration collection",
                        flush=True,
                    )
                    break

                print(f"[scrape] activating {candidate['code']} ({candidate['dte']} DTE)...", flush=True)
                try:
                    _activate_expiration(page, candidate["code"])
                    print(f"[scrape] loading OI for {candidate['code']}...", flush=True)
                    _load_oi_chart(page)
                    page.wait_for_timeout(500)
                    chart_data = page.evaluate(EXTRACT_INTRADAY_JS)
                    if not chart_data.get("strike_rows"):
                        chart_data = page.evaluate(EXTRACT_HIGHCHARTS_JS)

                    if chart_data.get("error") or (
                        not chart_data.get("strike_rows") and not chart_data.get("charts")
                    ):
                        raise ScrapeError(
                            f"ไม่พบข้อมูล strike สำหรับ expiration {candidate['code']}"
                        )

                    heading_locator = page.locator(".viewheader-info h3")
                    heading = (
                        heading_locator.first.inner_text()
                        if heading_locator.count()
                        else ""
                    )
                    if candidate["code"] not in heading:
                        raise ScrapeError(
                            f"expiration identity mismatch: requested={candidate['code']} heading={heading!r}"
                        )

                    # Capture the real QuikStrike OI source image BEFORE
                    # switching to OI Change / Churn secondary views.
                    source_screenshot = None
                    if index == 0:
                        try:
                            chart_image = page.locator("img.chart")
                            if chart_image.count() and chart_image.first.is_visible():
                                source_screenshot = chart_image.first.screenshot(type="png")
                            else:
                                chart_container = page.locator("#chart")
                                if chart_container.count() and chart_container.first.is_visible():
                                    source_screenshot = chart_container.first.screenshot(type="png")
                        except Exception:
                            source_screenshot = None

                        # Last-resort source capture: this is still the real QuikStrike
                        # viewport, never a synthetic chart. Keeping it as a source
                        # screenshot is preferable to silently sending no source image.
                        if not source_screenshot:
                            try:
                                source_screenshot = page.screenshot(
                                    type="png", full_page=False, animations="disabled"
                                )
                            except Exception:
                                source_screenshot = None

                    # Collect secondary source views only for the primary expiry,
                    # then return to the OI view before the next expiration.
                    secondary_views = _read_secondary_oi_views(page) if index == 0 else {}
                    if index == 0:
                        print(
                            "[scrape] secondary views: "
                            + ", ".join(sorted(secondary_views.keys()))
                            if secondary_views
                            else "[scrape] secondary views: none exposed",
                            flush=True,
                        )
                    if index == 0 and secondary_views:
                        _load_oi_chart(page)

                    snapshot = {
                        "product_selector_inspection": _inspect_product_selector(page),
                        "source": (
                            "quikstrike_open_interest_image_map"
                            if chart_data.get("strike_rows")
                            else "quikstrike_highcharts_fallback"
                        ),
                        "chart_data": chart_data,
                        "secondary_views": secondary_views,
                        "expiration_selection": {
                            "selected": candidate["code"],
                            "policy": "multi_expiry_term_structure",
                            "dte_hint": candidate["dte"],
                        },
                        "page_heading": heading,
                        "page_text": page.locator("body").inner_text(),
                        "screenshot": source_screenshot,
                        "source_screenshot": source_screenshot,
                        "quikstrike_heartbeat": _build_page_heartbeat(
                            page,
                            chart_data=chart_data,
                            page_heading=heading,
                            page_text=page.locator("body").inner_text(),
                            network_capture=network_capture,
                        ),
                    }

                    snapshots.append(snapshot)
                except Exception as exc:
                    print(
                        f"[scrape] skipping expiration {candidate['code']}: {exc}",
                        flush=True,
                    )
                    if index == 0:
                        raise

            if not snapshots:
                raise ScrapeError("ไม่สามารถเก็บ Gold expiration ใดได้ภายในเวลา scrape budget")
            primary = dict(snapshots[0])
            primary["expiration_snapshots"] = snapshots
            primary["multi_expiration"] = {
                "enabled": True,
                "count": len(snapshots),
                "codes": [item["expiration_selection"]["selected"] for item in snapshots],
            }
            return primary
        finally:
            browser.close()
