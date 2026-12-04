# OI-intraday

Pipeline ดึงข้อมูล Options/Open Interest จาก CME QuikStrike สำหรับ Gold Futures แล้วเดินต่อแบบ
SOURCE → RAW → NORMALIZE → DETERMINISTIC OI/GEX → supaBOT LLM GATEWAY → VERIFIED NARRATIVE → Supabase → Telegram/LINE

LLM ใน repository นี้เป็น downstream adapter เท่านั้น: Intraday-Oi ไม่เลือก Gemini model และไม่เรียก Gemini API โดยตรง.

## กลไก scraping ปัจจุบัน

หน้า QuikStrike รุ่นปัจจุบันไม่ได้สร้าง Highcharts object สำหรับแท็บ Intraday แบบเดิมเสมอไป แต่ส่ง chart เป็น PNG ที่มี HTML image-map กำกับอยู่ ค่าใน tooltip ราย strike ถูกเก็บใน attribute `fields` ของ `<area>`. `src/scraper.py` จึงทำงานดังนี้:

1. เปิดหน้า QuikStrike ด้วย Playwright
2. ใช้หน้า Open Interest View ค่าเริ่มต้น โดยไม่คลิกหรือพึ่งแท็บ Intraday
3. อ่าน `map area[fields]` โดยตรง แทนการ parse รูปภาพหรือ OCR
4. เก็บข้อมูลทุก strike, expected range, delta marker, DataObjectId, chart URL และ screenshot
5. `src/parser.py` แปลงค่า numeric และรักษาข้อมูลราย strike ไว้ใน `raw_series` พร้อมคีย์เดิมที่ pipeline ใช้อยู่

ถ้า CME เปลี่ยนกลับไปสร้าง Highcharts, scraper ยังมี legacy fallback สำหรับ Highcharts object เดิม

## ฟิลด์ที่ดึงได้จาก Intraday

ใน `raw_series.strike_rows` มีข้อมูลต่อ strike ได้แก่ strike, call/put/straddle premium, settle, change, implied volatility, call/put delta, gamma, vega, theta และ call/put/total open interest. หากหน้า source ส่งค่า OI change ระบบจะเก็บไว้ตามจริง; ระบบไม่สร้าง Intraday Volume จาก OI

ใน `raw_series.expected_ranges` มีช่วง One, Two และ Three Standard Deviations พร้อม lower/upper, เปอร์เซ็นต์ความน่าจะเป็น และเปอร์เซ็นต์การเบี่ยงเบนจากราคาอนาคต ส่วน `raw_series.delta_markers` มีระดับ 5/15/25/35/45 delta ฝั่ง Call/Put ตามที่หน้าแสดง

`put_volume` และ `call_volume` ถูกตั้งเป็นศูนย์เพื่อความเข้ากันได้กับ schema เดิม และไม่ควรนำไปแสดงเป็น volume. รายงานใช้ `open_interest_view_put`, `open_interest_view_call`, `oi_delta_put`, `oi_delta_call` และ `churn` แทน

## Expiration policy

ก่อน scrape ระบบจะเปิด expiration selector และเลือก Gold Options Friday series รหัส `OG<number><month><year>` ที่มี DTE เป็นบวกน้อยที่สุด โดยไม่เลือก Gold Futures daily series รหัส `G...`. ในสัปดาห์สุดท้ายของเดือน ระบบจะเลือก standard monthly options รหัส `OG<month><year>` ของเดือนปัจจุบันแทน weekly. ค่า `dte` ใช้ fractional DTE จาก expiration selector เช่น `3.27` แทนค่าในหัวกราฟที่อาจปัดลงเป็น `3 DTE`; รายละเอียด selection ถูกเก็บใน `raw_series.expiration_selection`

## Twelve Data Futures-to-CFD conversion

เมื่อมี `TWELVEDATA_API_KEY` ระบบจะดึงราคาปิด XAU/USD ล่าสุดจาก Twelve Data แล้วคำนวณ basis จาก snapshot เดียวกันดังนี้: `diff = Futures price - Spot price` และ `CFD level = Futures level - diff`. ค่า Futures จาก QuikStrike จะไม่ถูกเขียนทับ. ระบบเก็บ `spot_price`, `basis_diff`, `cfd_price`, `raw_series.cfd_strike_rows` และ `raw_series.cfd_expected_ranges` เพิ่มเติม เพื่อให้รายงานใช้ระดับ OI และ Expected Range ในหน่วย CFD ได้. ต้องเพิ่ม `TWELVEDATA_API_KEY` ใน GitHub Actions Secrets; หากไม่มี key ระบบจะใช้ระดับ Futures แบบเดิมและไม่ทำให้ pipeline ล้มเหลว

เมื่อมี key เดียวกัน ระบบยังดึง OHLC ของ `H4`, `H1`, `M15`, `M5` และ `M1` เพื่อคำนวณ EMA50/EMA200, trend, liquidity sweep, BOS, FVG และ Fibonacci ภายใน `technical_context`. ข้อมูลนี้ส่งให้ AI ใช้ยืนยันหรือหักล้าง Bias และคัดกรอง Entry/SL/TP/RR แต่ไม่แสดงเป็นหัวข้อ indicator ในรายงานปกติของผู้รับ

## LINE delivery

ระบบส่งรายงาน LINE สองทางในรอบเดียวกัน: Broadcast ไปยังผู้ติดตาม/ผู้ที่แชทกับ OA ตามสิทธิ์ของ LINE และ Push Message ซ้ำไปยัง `LINE_GROUP_ID` หากตั้งค่าไว้. Group ID ไม่ถูกใช้แทนรายชื่อผู้ติดตาม และไม่ต้องเก็บ user ID รายคนสำหรับ Broadcast. ใน GitHub Actions ให้ตั้ง `LINE_CHANNEL_ACCESS_TOKEN`, `LINE_GROUP_ID` และ `TWELVEDATA_API_KEY` เป็น Secrets.

## Telegram delivery

ในแต่ละรอบ Telegram ส่งสามชั้นตามลำดับเหมือนเดิม แต่รูปถูกส่งจาก bytes ในหน่วยความจำเป็นค่าเริ่มต้น ไม่ archive ลง Supabase Storage ทุกครั้ง. การเก็บรูปถาวรเปิดเฉพาะเมื่อ `OI_ARCHIVE_IMAGES=1`. ข้อความที่สองเป็นรายงาน Volatility & Options Flow และข้อความที่สามเป็น Bias + Trade Plan. ผู้รับ `8622081180` ใช้การ์ด Micro-Scalp.

## Open Interest View และข้อจำกัด Free QuikStrike

ระบบปัจจุบันไม่คลิกหรืออ้างอิง Intraday tab แล้ว เพราะ QuikStrike free tier แจ้งว่า Intraday volume, Expected Range, volatility change และ intraday totals ไม่พร้อมใช้งาน. Parser ใช้ชื่อโหมด `open_interest` และรายงาน Put/Call จาก Open Interest เป็น `Open Interest View`. OI snapshot ไม่สามารถคำนวณ Intraday Volume จริงจาก snapshot เดียวได้; หากมี snapshot ก่อนหน้า ระบบจึงควรตีความส่วนต่างเป็น `ΔOI` เท่านั้น ไม่ใช่ volume. หากหน้า QuikStrike ไม่ส่ง OI image-map หรือ chart/API กลับมา ระบบจะหยุดด้วย error แทนการสร้างตัวเลข Intraday หรือ OI ปลอม. การเปิดข้อมูล OI/Expected Range ผ่าน paid subscription หรือ API ของ QuikStrike เป็นสิ่งจำเป็นหากหน้า free ไม่ส่งข้อมูลดังกล่าว.

หน้า URL ที่เป็น Open Interest และส่ง Highcharts กลับมายังรองรับได้แล้ว โดย parser แปลง series `Put` และ `Call` เป็น strike rows, รวม OI และสร้างภาพ `OI Positioning` ด้วยกราฟแท่ง Put/Call. ภาพนี้ติดป้ายว่าเป็น positioning ไม่ใช่ traded volume. `ΔOI` และ `Churn` จะแสดงเฉพาะเมื่อ source ส่งค่า change หรือมี snapshot ก่อนหน้าให้เปรียบเทียบอย่างถูกต้อง.

## User 8622081180 micro-scalp

ผู้รับ `8622081180` ใช้การ์ดสั้นแยกจากรายงานทั่วไป โดยเลือกแผนเดียว (`LONG`, `SHORT` หรือ `WAIT`) และแสดง Entry/Limit, SL ไม่เกิน 10 ดอลลาร์ และ TP1–TP4 ระยะสั้น 5/10/15/20 ดอลลาร์. OI, IV, Flow, CFD conversion และ technical context ยังใช้คัดกรองภายในเหมือนเดิม แต่ไม่แสดง indicator ยาวในข้อความ.

ในการ์ดที่ส่งจริงจะแสดงสถานะเป็น `🟢 BUY` เมื่อราคาผ่าน Buy trigger, `🔴 SELL` เมื่อราคาผ่าน Sell trigger และ `🟡 WAIT` ก่อน trigger ผ่าน. TP1–TP4 จะแสดงทั้งระดับราคาและเปอร์เซ็นต์การเปลี่ยนแปลงเทียบกับ Entry/Limit เพื่อช่วยตัดสินใจทยอยถือหรือปิดกำไร.

## การจัดการ duplicate strike

CME อาจสร้าง image-map area ซ้ำสำหรับแท่งเดียวกันบนกราฟ บาง snapshot พบ strike ซ้ำ 10 จุด แต่ payload เหมือนกันทุกฟิลด์ parser จึง deduplicate เฉพาะรายการที่ payload เหมือนกันแบบครบถ้วน หากอนาคต payload ต่างกัน parser จะเก็บไว้ทั้งคู่เพื่อไม่ทิ้งข้อมูล

## GOLD OI BOT V3 runtime policy

สถาปัตยกรรมใหม่แยก **Customer Analysis** ออกจาก **OI Data Reconciliation** เพื่อไม่เก็บ full option chain ซ้ำทุกครั้งที่ต้องส่งบทวิเคราะห์.

```text
External Scheduler (cronjob.org)
        ↓ repository_dispatch
GitHub Actions / src.main
        ↓
Canonical Market State
        ↓
OI + Gamma + IV + Futures/CFD + News + Structure
        ↓
Evidence → Scenario → Risk Gate → Narrative
        ↓
Telegram / LINE
```

หลักปฏิบัติสำคัญ:
- `desk`: รอบส่งบทวิเคราะห์ ไม่เก็บ full option-chain ลง `option_strike_observations` และไม่ archive รูปโดยค่าเริ่มต้น
- `reconcile`: รอบเก็บ OI แบบ daily checkpoint เก็บ full chain หนึ่งครั้งต่อวัน และไม่ส่งข้อความซ้ำโดยค่าเริ่มต้น
- `manual`: สำหรับ operator/test run โดย override policy ผ่าน environment ได้
- OI ถูกปฏิบัติเป็น **daily dimension**; intraday ใช้ price, futures/CFD basis, IV, gamma และ structure เป็นหลักจนกว่าจะมีหลักฐานว่าการเปลี่ยน OI intraday จาก source นั้นน่าเชื่อถือ
- Supabase ใช้เป็น serving/read model; รูปและ full chain ไม่ถูกเขียนซ้ำทุก analyst run

### Cronjob.org schedule

แนะนำ timezone **Asia/Bangkok** สำหรับรอบที่ส่งลูกค้า:

- `10:00` → desk
- `14:00` → desk
- `19:00` → desk
- `21:00` → desk
- `22:30` → desk
- `23:30` → reconcile (daily OI checkpoint, `notify=false`)

ให้ Cron ส่ง `POST` ไปยัง GitHub `repository_dispatch` endpoint ของ repo นี้ โดย payload ตัวอย่าง:

```json
{
  "event_type": "run-analysis",
  "client_payload": {
    "run_mode": "desk",
    "slot": "19:00",
    "notify": true,
    "persist_chain": false,
    "archive_images": false
  }
}
```

รอบ `23:30` เปลี่ยนเป็น:

```json
"client_payload": {
  "run_mode": "reconcile",
  "slot": "23:30",
  "notify": false,
  "persist_chain": true,
  "archive_images": false
}
```

ใช้ GitHub token ใน header ของ Cron provider เท่านั้น ห้ามใส่ token ใน repository หรือ URL query string.
## Setup

```bash
pip install -r requirements.txt
playwright install chromium
cp .env.example .env
python src/main.py
```

## Environment Variables

ดู `.env.example` สำหรับ `QUIKSTRIKE_URL`, Supabase, supaBOT gateway, Telegram และ LINE credentials. ห้าม commit credentials ลง git; ใช้ GitHub Secrets ใน CI

## ข้อควรระวัง

CME market data มีเงื่อนไขการใช้งาน ควรใช้เพื่อวิเคราะห์ส่วนตัวและไม่เผยแพร่ข้อมูลดิบต่อสาธารณะ. `qsid` อาจหมดอายุและระบบ URL manager จะพยายามหา session ใหม่ตามลำดับที่กำหนดไว้. ความถี่การดึงควรจำกัดเพื่อลดความเสี่ยง rate-limit และควรตรวจสิทธิ์การเข้าถึง QuikStrike ให้ตรงกับแผนบริการ

## Supabase Schema

ตารางเดิม `options_flow_snapshots` ยังรองรับฟิลด์หลักและ `raw_series` แบบ JSONB. migration ที่มีอยู่เพิ่ม `dte`, screenshot columns และ customer configuration ตามลำดับ

## Shared AI / Gemini standard
Canonical standard: https://github.com/DocDoxDog/skill/blob/main/LLM_MARKET_INTELLIGENCE_STANDARD.md
Canonical LLM gateway: https://github.com/DocDoxDog/supaBOT
Intraday-Oi sends a governed request envelope with deterministic evidence and receives a verified human-readable narrative.
Required CI secrets: SUPABOT_LLM_GATEWAY_URL and SUPABOT_LLM_GATEWAY_TOKEN.
