"""Analyst brief (OI_CARD_STYLE=brief): Telegram short form, Discord long form.

Both read the same DecisionObject. No Entry/SL/TP, and nothing is written to
the database. Every directional sentence follows the data for this run.
"""
from __future__ import annotations

from html import escape
from typing import Any

from src.desk_voice import _n, _p, read_bias, render_news, render_stale_snapshot_context


def brief_facts(decision: Any) -> dict[str, Any]:
    t, o, s = decision.telemetry, decision.options, decision.price_structure
    return {
        "cfd": _n(t.get("cfd")), "fut": _n(t.get("fut")), "basis": _n(t.get("basis")),
        "iv": _n(t.get("atm_iv")), "dte": _n(t.get("dte")),
        "net_gex": _n(o.get("net_gex")), "max_pain": _n(o.get("max_pain")),
        "put_wall": _n(o.get("put_wall")), "call_wall": _n(o.get("call_wall")),
        "low": _n(s.get("range_low")), "high": _n(s.get("range_high")),
        "trends": (decision.voice or {}).get("trends") or {},
    }


def _v(value: float | None) -> str:
    return "n/a" if value is None else _p(value)


def gamma_label(net_gex: float | None) -> str:
    if net_gex is None:
        return "n/a"
    return "POSITIVE" if net_gex > 0 else "NEGATIVE" if net_gex < 0 else "FLAT"


def _header(f: dict[str, Any]) -> list[str]:
    net = f["net_gex"]
    gex = "n/a" if net is None else f"{'-' if net < 0 else '+'}${abs(net) / 1e6:,.2f}M"
    basis = "n/a" if f["basis"] is None else f"{f['basis']:+,.2f}"
    iv = "n/a" if f["iv"] is None else f"{_p(f['iv'])}%"
    dte = "n/a" if f["dte"] is None else f"{_p(f['dte'])} วัน"
    return [
        f"CFD: {_v(f['cfd'])} | Fut: {_v(f['fut'])} | Diff: {basis}",
        f"IV: {iv} | DTE: {dte}",
        f"ระดับ Max Pain: {_v(f['max_pain'])}",
        f"ค่า GEX: {gex} | Gamma: {gamma_label(net)}",
        f"Put Wall: {_v(f['put_wall'])} | Call Wall: {_v(f['call_wall'])}",
    ]


def _view(decision: Any, f: dict[str, Any]) -> tuple[str, list[str], list[str]]:
    """(side, paragraphs, expectation bullets)."""
    side = read_bias(decision)["side"]
    lean = {"UP": "ฝั่งซื้อ", "DOWN": "ฝั่งขาย"}.get(side, "สองทาง ยังไม่มีฝั่งนำชัด")
    words = {"bullish": "ขึ้น", "bearish": "ลง"}
    trends = " · ".join(f"{tf.upper()} {words.get(v, 'ไม่ชัด')}" for tf, v in f["trends"].items() if v)
    low, high = f["low"], f["high"]
    first = f"ภาพรวมให้น้ำหนัก{lean}"
    if low is not None and high is not None and f["cfd"] is not None:
        where = ("หลุดต่ำกว่ากรอบ" if f["cfd"] < low
                 else "ยืนเหนือกรอบ" if f["cfd"] > high else "อยู่ในกรอบ")
        first += f" ราคา{where} {_p(low)}–{_p(high)}"
    if trends:
        first += f" โครงสร้าง {trends}"

    net = f["net_gex"]
    second = []
    if net is not None:
        second.append("GEX ติดลบ การปรับสถานะมีโอกาสเร่งการเคลื่อนไหว" if net < 0
                      else "GEX เป็นบวก แรง hedge มีโอกาสดึงราคาให้แกว่งแคบ")
    if f["iv"] is not None:
        second.append(f"IV {_p(f['iv'])}%")
    if f["max_pain"] is not None:
        second.append(f"Max Pain {_p(f['max_pain'])} เป็นระดับอ้างอิง ไม่ใช่เป้าราคา")
    paragraphs = [first] + ([" · ".join(second)] if second else [])

    cfd = f["cfd"]
    bullets = []
    if low is not None:
        wall = f" (จับตา Put Wall {_p(f['put_wall'])})" if f["put_wall"] is not None and f["put_wall"] < low else ""
        if cfd is not None and cfd < low:
            bullets.append(f"ยังอยู่ใต้ {_p(low)} = น้ำหนักยังเอียงฝั่งลง{wall}")
        else:
            bullets.append(f"หลุด {_p(low)} และยืนใต้ได้ = ยืนยันแรงกดฝั่งลง{wall}")
    if high is not None:
        wall = f" (จับตา Call Wall {_p(f['call_wall'])})" if f["call_wall"] is not None and f["call_wall"] > high else ""
        if cfd is not None and cfd > high:
            bullets.append(f"ยังอยู่เหนือ {_p(high)} = น้ำหนักยังเอียงฝั่งขึ้น{wall}")
        else:
            bullets.append(f"ยืนเหนือ {_p(high)} ได้ = ยืนยันแรงส่งฝั่งขึ้น{wall}")
    if side == "UP":
        bullets.reverse()
    return side, paragraphs, bullets


def _render(decision: Any, *, detail: bool) -> str:
    title = f"🏛️ <b>XAUUSD ANALYSIS — {escape(str(decision.as_of_ict), quote=False)}</b>"
    if decision.data_truth != "FRESH":
        blocks = [title, *render_stale_snapshot_context(decision)]
        news = render_news(decision)
        if news:
            blocks.append(news)
        if detail:
            blocks.append(
                "<b>ข้อจำกัดข้อมูล</b>\n"
                "• ตัวเลขและ OI ด้านบนเป็น snapshot ไม่ใช่ราคาหรือ positioning สด\n"
                "• ระบบคง NO TRADE จนกว่า Spot reference จะผ่าน freshness gate"
            )
        return "\n\n".join(blocks)
    f = brief_facts(decision)
    _, paragraphs, bullets = _view(decision, f)
    blocks = [title, "\n".join(_header(f)), "<b>มุมมองตลาด</b>\n" + "\n\n".join(paragraphs)]
    reads = read_bias(decision)["reads"]
    if detail and reads:
        blocks.append("<b>หลักฐาน OI</b>\n" + "\n".join(f"• {escape(str(r), quote=False)}" for r in reads))
    if bullets:
        blocks.append("<b>ความคาดหวังหลัก</b>\n" + "\n".join(f"• {b}" for b in bullets))
    news = render_news(decision)
    if news:
        blocks.append(news)
    if detail:
        blocks.append("<b>ข้อจำกัดข้อมูล</b>\n• OI change ไม่บอกว่าใครเป็นฝ่ายเข้าหา\n"
                      "• GEX และ Max Pain เป็นค่าประมาณ ไม่ใช่สัญญาณเข้าเทรด")
    return "\n\n".join(blocks)


def render_telegram_brief(decision: Any) -> str:
    return _render(decision, detail=False)


def render_discord_detail(decision: Any) -> str:
    return _render(decision, detail=True)
