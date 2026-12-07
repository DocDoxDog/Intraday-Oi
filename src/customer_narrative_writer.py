        call_text = f"Call {call_change:+,.0f}" if call_change is not None else "Call —"
        oi_text = (
            f"ด้าน OI รอบนี้เป็น {put_text} / {call_text}. "
            "แปลว่ามีการเพิ่มหรือลดสถานะในออปชัน แต่ OI อย่างเดียวบอกไม่ได้ว่าใครเป็นคนซื้อหรือขาย. "
        )
        if put_change is not None and put_change > 0:
            put_target = _f(put_nodes[0][0]) if put_nodes else _f(put_wall)
            if put_target != "—":
                oi_text += f"ฝั่ง Put กำลังเปลี่ยนแถว {_f(put_target)}"
        if call_change is not None and call_change > 0:
            call_target = _f(call_nodes[0][0]) if call_nodes else _f(call_wall)
            if call_target != "—":
                if not oi_text.endswith(" "):
                    oi_text += " และ "
                oi_text += f"ฝั่ง Call กำลังเปลี่ยนแถว {_f(call_target)}"
        oi_text += (
            ". จุดสำคัญไม่ใช่แค่ Put/Call รวมเพิ่มเท่าไร แต่คือเพิ่มที่ strike ไหนและอยู่ตรงไหนเมื่อเทียบกับราคา. "
            "ถ้า strike อยู่เหนือราคา ให้ดูว่าเป็นด่านที่ราคาต้องผ่านหรือถูกกดกลับ; ถ้าอยู่ใต้ราคา ให้ดูว่าเป็นฐานที่รับอยู่หรือถูกเจาะ. "
            "OI อย่างเดียวบอกไม่ได้ว่าใครซื้อหรือขาย และเราไม่เห็น inventory ของ dealer จริง; "
            "มุม dealer จึงเป็นเพียงสมมติฐานเรื่อง hedge ไม่ใช่ข้อสรุปเจตนา."
        )
    else:
        oi_text = "รอบนี้ยังไม่มี OI ที่เปลี่ยนชัดพอจะใช้เป็นตัวช่วยเลือกฝั่ง."

    oi_effect_text = _oi_effect_story(parsed, current)

    # Keep option walls explicit because they are execution landmarks, not generic support/resistance.
    gamma_concentrations = gamma.get("positive_concentrations") or []
    negative_concentrations = gamma.get("negative_concentrations") or []
    secondary_call = [x for x in _closest_change_strikes(parsed, side="CALL", current=current)]
    secondary_put = [x for x in _closest_change_strikes(parsed, side="PUT", current=current)]
    if put_wall is not None or call_wall is not None:
        primary_parts = []
        if put_wall is not None: