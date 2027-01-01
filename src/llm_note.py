"""Optional AI commentary under the deterministic desk note (``OI_LLM_NOTE=1``).

The model only rephrases facts the report already contains. Its text is dropped
unless every figure traces back to those facts and it carries no order wording.
The checks cover numbers and wording, not whether the interpretation is sound.
"""
from __future__ import annotations

import html
import os
import re
from typing import Any

from src.llm_router import GeminiRouter

TASK = "market.desk_note"
MAX_CHARS = 900
SYSTEM = (
    "You are a gold desk analyst. Write 3-5 short sentences in Thai that connect the facts given: "
    "what matters most now, what conflicts, and what would change the view. Use only those facts. "
    "Never introduce a number, price, level, percentage or time that is not written in the facts. "
    "Never give an order, entry, stop, target or position size. State uncertainty plainly. Plain text only."
)
BANNED = re.compile(
    r"\b(buy|sell|long|short|entry|stop|sl|tp|target)\b|เข้าซื้อ|เข้าขาย|ควรซื้อ|ควรขาย|แนะนำให้|"
    r"จุดเข้า|ตัดขาดทุน|ทำกำไร|เป้าหมาย|เปิดสถานะ",
    re.IGNORECASE,
)
_TIMEFRAME = re.compile(r"\b[MHD]\d{1,2}\b", re.IGNORECASE)
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[float]:
    return {float(m.replace(",", "")) for m in _NUMBER.findall(_TIMEFRAME.sub(" ", text))}


def check_note(note: str, facts: str) -> str | None:
    """Return why the note must be rejected, or ``None`` when it may be sent."""
    if not note.strip():
        return "EMPTY"
    if len(note) > MAX_CHARS:
        return "TOO_LONG"
    if not re.search(r"[ก-๙]", note):
        return "NOT_THAI"
    if BANNED.search(note):
        return "ORDER_WORDING"
    unknown = _numbers(note) - _numbers(facts)
    if unknown:
        return f"UNSOURCED_NUMBERS:{sorted(unknown)[:5]}"
    return None


def desk_commentary(report_html: str, parsed: dict[str, Any], *, router: Any = None) -> str:
    """Return an HTML-safe paragraph to append, or ``""``."""
    if os.environ.get("OI_LLM_NOTE", "").strip() != "1":
        return ""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return ""
    facts = html.unescape(re.sub(r"<[^>]+>", "", report_html))
    extra = [str(line) for line in parsed.get("_insights") or []]
    facts = "\n".join([facts, *extra])

    def validate(payload: dict[str, Any]) -> None:
        reason = check_note(str(payload.get("text") or ""), facts)
        if reason:
            raise ValueError(reason)

    try:
        result = (router or GeminiRouter(timeout_seconds=25)).generate(
            TASK, system_instruction=SYSTEM, user_payload={"facts": facts},
            validator=validate, api_key=key,
        )
        note = str(result["text"]).strip()
    except Exception as exc:  # noqa: BLE001 - commentary is optional.
        print(f"🟠 AI commentary skipped: {type(exc).__name__}: {str(exc)[:200]}", flush=True)
        return ""
    return ("\n\n🧠 <b>มุมมองเสริมจาก AI</b> <i>(ตรวจเฉพาะตัวเลขและคำสั่งเทรด การตีความยังไม่ได้ตรวจ)</i>\n"
            + html.escape(note))
