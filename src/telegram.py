    execution = ((ai_result.get("trade_plan") or {}).get("execution_plan") or {})
    pending_orders = [
        x for x in (execution.get("pending_orders") or [])
        if isinstance(x, dict) and x.get("entry") is not None and x.get("stop") is not None
    ]
    schedule = ai_result.get("desk_note_context") or desk_note_schedule(
        parsed.get("observed_at") or parsed.get("retrieved_at")
    )
    valid_until = str(ai_result.get("valid_until_label") or schedule.get("valid_until_label") or "-")

    if pending_orders and str(execution.get("trade_permission") or "").upper() == "PLACE_PENDING_ORDERS":
        lines = [
            "<b>🎯 TRADE PLAN</b>",
            "วางคำสั่งรอได้เลย — ไม่ต้องรอข้อความรอบถัดไป",
        ]
        for idx, order in enumerate(pending_orders[:2], 1):
            side = str(order.get("side") or "").upper()
            title = "BUY" if side.startswith("LONG") else "SELL"
            emoji = "🟢" if title == "BUY" else "🔴"
            order_type = str(order.get("order_type") or "").upper()
            entry = order.get("entry")
            stop = order.get("stop")
            targets = [x for x in (order.get("targets") or []) if x is not None][:4]
            lines.append(f"{emoji} <b>{order_type} {_show(entry)}</b>")
            lines.append(f"SL <b>{_escape(_show(stop))}</b>")
            for i, tp in enumerate(targets, 1):
                lines.append(f"TP{i} <b>{_escape(_show(tp))}</b>")
            rr = [x for x in (order.get("rr") or []) if x is not None]
            if rr:
                lines.append(f"R:R1 <b>{_escape(_show(rr[0]))}</b>")
            risk_status = str(order.get("risk_status") or "").upper()
            risk_warning = str(order.get("risk_warning") or "").strip()
            if risk_status == "WARNING":
                lines.append("⚠️ <b>Risk Gate ยังไม่ผ่าน</b> — เป็นแผน Pending สำหรับวางล่วงหน้า ต้องตรวจ risk ก่อนส่งจริง")
                if risk_warning:
                    lines.append(f"เหตุผล: {_escape(risk_warning)}")
            if idx < min(2, len(pending_orders)):
                lines.append("—")
        lines.append("ยกเลิกคำสั่งเมื่อโครงสร้างตามแผนถูกยกเลิก")
        lines.append(f"ใช้ได้ถึง <b>{_escape(valid_until)}</b>")
        return "\n".join(lines)

    primary = execution.get("primary_setup")
    legacy_fallback = False

    if not isinstance(primary, dict):
        legacy_fallback = True
        # Legacy payloads may expose only route arrays. Keep the customer contract
        # conservative: without an explicit execution gate, never publish fills.
        bias = str(ai_result.get("structural_bias") or ai_result.get("bias") or "").upper()
        preferred = "SHORT" if bias == "BEARISH" else "LONG" if bias == "BULLISH" else ""
        candidates = [x for x in (execution.get("routes") or []) if isinstance(x, dict)]
        primary = next(
            (x for x in candidates if str(x.get("side") or "").upper().startswith(preferred)),
            candidates[0] if candidates else None,
        )

    if not isinstance(primary, dict):
        return "<b>🎯 TRADE PLAN</b>\nรอดู — ยังไม่มีแผนหลักที่ยืนยันได้"

    side = str(primary.get("side") or "").upper()
    title = "BUY" if side.startswith("LONG") else "SELL" if side.startswith("SHORT") else side
    emoji = "🟢" if title == "BUY" else "🔴" if title == "SELL" else "⚪"

    state_name = str(primary.get("state") or "").upper()
    permission = str(execution.get("trade_permission") or "").upper()
    primary_execution_ready = bool(primary.get("execution_ready"))
    execution_ready = primary_execution_ready and permission == "ENTER_CONDITION_SATISFIED"

    if not execution_ready:
        event_raw = (
            primary.get("preferred_liquidity_event")
            or primary.get("event_required")
            or ""
        )
        event_map = {
            "BUY_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_SWEEP": "กวาดสภาพคล่องฝั่งขาย",
            "BUY_SIDE_LIQUIDITY": "สภาพคล่องฝั่งซื้อ",
            "SELL_SIDE_LIQUIDITY": "สภาพคล่องฝั่งขาย",
        }
        event = event_map.get(str(event_raw).upper())
        route = str(primary.get("route") or primary.get("strategy") or "").upper()
        route_label = {
            "SHORT_BREAKDOWN": "หลุดแนวรับ → รีเทสต์ไม่ผ่าน",
            "SELL_BREAKDOWN": "หลุดแนวรับ → รีเทสต์ไม่ผ่าน",
            "SHORT_REJECTION": "ต้านไม่ผ่าน → กลับตัวลง",
            "SELL_REJECTION": "ต้านไม่ผ่าน → กลับตัวลง",
            "LONG_RECLAIM": "เบรกแนวต้าน → รีเทสต์แล้วยืนได้",
            "BUY_BREAKOUT": "เบรกแนวต้าน → รีเทสต์แล้วยืนได้",
            "LONG_SUPPORT": "รับแนวรับ → มีแรงตอบสนองขึ้น",
            "BUY_SUPPORT": "รับแนวรับ → มีแรงตอบสนองขึ้น",
            "BREAKOUT_RETEST": "เบรกแล้วรีเทสต์",
            "REVERSAL / FAILED_RETEST": "กลับตัวหลังผ่านระดับไม่สำเร็จ",
            "SQUEEZE_RETEST": "Squeeze → รอ retest โซน",
            "REVERSAL": "กลับตัว",
        }.get(route, "รอพฤติกรรมราคาตามแผน")