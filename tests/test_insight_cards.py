import json
import math
import random
from datetime import datetime, timedelta, timezone

from src import insight_cards as ic
from src.llm_note import check_note, desk_commentary

NOW = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)


def _bars(closes):
    start = datetime(2026, 11, 2, tzinfo=timezone.utc)
    return [(start + timedelta(hours=i), c, c + 1, c - 1, c) for i, c in enumerate(closes)]


def test_mean_reversion_separates_reverting_series_from_random_walk():
    rng = random.Random(7)
    reverting = [100.0]
    for _ in range(600):
        reverting.append(reverting[-1] + 0.3 * (100 - reverting[-1]) + rng.gauss(0, 0.5))
    assert ic.mean_reversion(reverting)["t"] < ic.ADF_CRITICAL_5PCT
    assert 1 < ic.mean_reversion(reverting)["half_life"] < 4
    # A random walk must rarely look significant (nominal rate 5%).
    false_positives = 0
    for _ in range(100):
        walk = [100.0]
        for _ in range(240):
            walk.append(walk[-1] * math.exp(rng.gauss(0, 0.001)))
        false_positives += ic.mean_reversion(walk)["t"] < ic.ADF_CRITICAL_5PCT
    assert false_positives < 12
    returns = [math.log(b / a) for a, b in zip(reverting, reverting[1:])]
    vr, z = ic.variance_ratio(returns)
    assert vr < 1 and z < -1.96


def test_markov_counts_only_consecutive_hours():
    bars = _bars([100 + math.sin(i) for i in range(200)])
    chain = ic.markov(bars)
    assert chain["total"] == 198
    gapped = bars[:100] + [(t + timedelta(days=2), *rest) for t, *rest in bars[100:]]
    assert ic.markov(gapped)["total"] == 196
    low, high = ic.wilson(5, 10)
    assert low < 0.5 < high


def _row(title, when, impact="HIGH", **extra):
    return {"source": "ff_calendar", "title": f"USD — {title}", "impact": impact,
            "scheduled_at_utc": when.isoformat(), **extra}


def test_calendar_keeps_latest_revision_and_important_upcoming_rows(tmp_path):
    archive = tmp_path / "news.jsonl"
    soon = NOW + timedelta(hours=3)
    rows = [_row("CPI m/m", soon, forecast="0.2%"), _row("HPI m/m", soon, "LOW"),
            _row("Old Release", NOW - timedelta(days=3))]
    archive.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    events = ic.load_calendar(NOW, [_row("CPI m/m", soon, forecast="0.3%")], archive=archive)
    assert [(e["title"], e["forecast"]) for e in events] == [("CPI m/m", "0.3%")]
    assert ic.gold_playbook("CPI m/m").endswith("gold -")
    assert "gold +" in ic.gold_playbook("Unemployment Claims")


def test_cards_without_data_are_skipped_not_faked(monkeypatch):
    assert ic.render_volatility(ic.vol_curves({})) is None
    assert ic.render_macro_calendar({}, [], NOW) is None
    assert ic.quant_stats(_bars([100.0] * 20)) is None
    monkeypatch.setenv("OI_EXTRA_CARDS", "off")
    assert ic.build_extra_cards({}, now=NOW) == []


def test_volatility_skew_and_sigma_from_strikes():
    rows = [{"strike": k, "vol": 20 + (100 - k) * 0.5} for k in range(94, 107)]
    parsed = {"future_price": 100.0, "dte": 365.0, "raw_series": {"strike_rows": rows}}
    (curve,) = ic.vol_curves(parsed)
    assert curve["atm"] == 20
    assert curve["skew"] == 2
    assert round(curve["sigma_move"], 6) == 20
    assert ic.render_volatility([curve], 15.0).startswith(b"\x89PNG")


def test_ai_note_rejects_unsourced_numbers_and_orders(monkeypatch):
    facts = "แนวต้าน 3,600.50 แนวรับ 3,550 บน H1"
    assert check_note("ราคายังต่ำกว่า 3600.50 บน M15", facts) is None
    assert check_note("ราคาอาจไป 3,700", facts).startswith("UNSOURCED")
    assert check_note("ควรซื้อที่ 3,550", facts) == "ORDER_WORDING"

    class Router:
        def generate(self, _task, *, validator, **_):
            validator({"text": "เป้าหมาย 3,550"})
            return {"text": "เป้าหมาย 3,550"}

    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.delenv("OI_LLM_NOTE", raising=False)
    assert desk_commentary(facts, {}, router=Router()) == ""
    monkeypatch.setenv("OI_LLM_NOTE", "1")
    assert desk_commentary(facts, {}, router=Router()) == ""
