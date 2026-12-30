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

## Twelve Data single-source price architecture

`Twelve Data` เป็นแหล่งข้อมูลราคาเพียงแหล่งเดียวสำหรับ XAU/USD Spot, canonical market price และ OHLC ทุก timeframe (M1/M5/M15/M30/H1/H4/D1). Runtime เก็บ provider, symbol, market timestamp และ source age ไว้ใน Market Snapshot เดียวกัน; snapshot ที่เกิน 180 วินาทีหรือไม่มี timestamp จะเป็น `STALE/UNAVAILABLE` และ fail-closed สำหรับ Customer Analysis/Trade Plan รอบนั้น โดยห้าม fallback ไปใช้ QuikStrike, CME หรือ provider ราคาอื่น.

`QuikStrike` ใช้เฉพาะ Options OI, strike positioning, Call/Put Wall และ GEX. Futures reference ที่แสดงใน Options page เป็น options-contract context เท่านั้น ไม่ใช่ decision price. ระบบจะไม่คำนวณ Futures-to-Spot/CFD basis ข้าม provider; Call/Put Wall และ gamma levels จะแสดงเป็น `UNALIGNED_OPTIONS_STRIKE_COORDINATE` และจะไม่ถูก overlay กับ Twelve Data Spot จนกว่าจะมี mapping ที่ตรวจสอบได้จากแหล่ง/สัญญาเดียวกัน. ค่า compatibility `cfd_price` หมายถึง Twelve Data XAU/USD canonical price เท่านั้น ไม่ใช่ CFD quote จาก provider อื่น.

ต้องกำหนด `TWELVEDATA_API_KEY` ใน GitHub Actions Secrets. หากไม่มี key, price timestamp, หรือ snapshot freshness ไม่ผ่านเกณฑ์ ระบบแสดง `UNAVAILABLE/STALE` และไม่สร้างราคาแทน.

เมื่อมี key เดียวกัน ระบบยังดึง OHLC ของ `H4`, `H1`, `M15`, `M5` และ `M1` เพื่อคำนวณ EMA50/EMA200, trend, liquidity sweep, BOS, FVG และ Fibonacci ภายใน `technical_context`. ข้อมูลนี้ส่งให้ AI ใช้ยืนยันหรือหักล้าง Bias และคัดกรอง Entry/SL/TP/RR แต่ไม่แสดงเป็นหัวข้อ indicator ในรายงานปกติของผู้รับ

## LINE delivery

ระบบส่งรายงาน LINE สองทางในรอบเดียวกัน: Broadcast ไปยังผู้ติดตาม/ผู้ที่แชทกับ OA ตามสิทธิ์ของ LINE และ Push Message ซ้ำไปยัง `LINE_GROUP_ID` หากตั้งค่าไว้. Group ID ไม่ถูกใช้แทนรายชื่อผู้ติดตาม และไม่ต้องเก็บ user ID รายคนสำหรับ Broadcast. ใน GitHub Actions ให้ตั้ง `LINE_CHANNEL_ACCESS_TOKEN`, `LINE_GROUP_ID` และ `TWELVEDATA_API_KEY` เป็น Secrets.

## Telegram delivery

ในแต่ละรอบ Telegram ส่งสามชั้นตามลำดับเหมือนเดิม แต่รูปถูกส่งจาก bytes ในหน่วยความจำเป็นค่าเริ่มต้น ไม่ archive ลง Supabase Storage ทุกครั้ง. การเก็บรูปถาวรเปิดเฉพาะเมื่อ `OI_ARCHIVE_IMAGES=1`. ข้อความที่สองเป็นรายงาน Volatility & Options Flow และข้อความที่สามเป็น Bias + Trade Plan. สิทธิ์การส่ง Telegram ปัจจุบันมาจาก customer registry + entitlement resolver; ไม่มี recipient ID hardcoded ใน runtime

## Open Interest View และข้อจำกัด Free QuikStrike

ระบบปัจจุบันไม่คลิกหรืออ้างอิง Intraday tab แล้ว เพราะ QuikStrike free tier แจ้งว่า Intraday volume, Expected Range, volatility change และ intraday totals ไม่พร้อมใช้งาน. Parser ใช้ชื่อโหมด `open_interest` และรายงาน Put/Call จาก Open Interest เป็น `Open Interest View`. OI snapshot ไม่สามารถคำนวณ Intraday Volume จริงจาก snapshot เดียวได้; หากมี snapshot ก่อนหน้า ระบบจึงควรตีความส่วนต่างเป็น `ΔOI` เท่านั้น ไม่ใช่ volume. หากหน้า QuikStrike ไม่ส่ง OI image-map หรือ chart/API กลับมา ระบบจะหยุดด้วย error แทนการสร้างตัวเลข Intraday หรือ OI ปลอม. การเปิดข้อมูล OI/Expected Range ผ่าน paid subscription หรือ API ของ QuikStrike เป็นสิ่งจำเป็นหากหน้า free ไม่ส่งข้อมูลดังกล่าว.

หน้า URL ที่เป็น Open Interest และส่ง Highcharts กลับมายังรองรับได้แล้ว โดย parser แปลง series `Put` และ `Call` เป็น strike rows, รวม OI และสร้างภาพ `OI Positioning` ด้วยกราฟแท่ง Put/Call. ภาพนี้ติดป้ายว่าเป็น positioning ไม่ใช่ traded volume. `ΔOI` และ `Churn` จะแสดงเฉพาะเมื่อ source ส่งค่า change หรือมี snapshot ก่อนหน้าให้เปรียบเทียบอย่างถูกต้อง.


## การจัดการ duplicate strike

CME อาจสร้าง image-map area ซ้ำสำหรับแท่งเดียวกันบนกราฟ บาง snapshot พบ strike ซ้ำ 10 จุด แต่ payload เหมือนกันทุกฟิลด์ parser จึง deduplicate เฉพาะรายการที่ payload เหมือนกันแบบครบถ้วน หากอนาคต payload ต่างกัน parser จะเก็บไว้ทั้งคู่เพื่อไม่ทิ้งข้อมูล

## Weekend Weekly Intelligence

The weekend layer is separate from the 15-minute intraday heartbeat and does not scrape QuikStrike while the market is closed.

- Saturday 10:00 ICT — Weekly Recap: Monday-Friday price range/return, volatility, OI/GEX changes, key walls, and the highest-relevance released macro/news events from the completed week.
- Sunday 19:00 ICT — Weekly Plan: next Monday-Friday baseline, current structural levels, upcoming macro/news calendar, bull/base/bear conditions, and the Monday checklist.

Workflow: `.github/workflows/weekly-intelligence.yml`.

The weekend jobs read persisted `options_flow_snapshots` and `news_announcements`; they fail without inventing numbers when the historical source is unavailable.
## GOLD OI BOT V3 runtime policy

สถาปัตยกรรมใหม่แยก **Customer Analysis** ออกจาก **OI Data Reconciliation** เพื่อไม่เก็บ full option chain ซ้ำทุกครั้งที่ต้องส่งบทวิเคราะห์.

```text
External Scheduler (cronjob.org)
        ↓ repository_dispatch
GitHub Actions / src.main
        ↓
Canonical Market State
        ↓
Twelve Data Spot + Twelve Data OHLC + Options OI/GEX + News + Structure
        ↓
Evidence → Scenario → Risk Gate → Narrative
        ↓
Telegram / LINE
```

หลักปฏิบัติสำคัญ:
- `desk`: heartbeat วิเคราะห์ทุก 15 นาที ไม่เก็บ full option-chain ลง `option_strike_observations` และไม่ archive รูปโดยค่าเริ่มต้น
- `reconcile`: โหมดสำหรับ operator; รอบปกติไม่ต้องตั้ง Cron แยก เพราะ runtime จะเลือก daily OI checkpoint อัตโนมัติจาก heartbeat
- `manual`: สำหรับ operator/test run โดย override policy ผ่าน environment ได้
- OI ถูกปฏิบัติเป็น **daily dimension**; intraday ใช้ Twelve Data Spot/OHLC, IV, options gamma และ structure เป็นหลักจนกว่าจะมีหลักฐานว่าการเปลี่ยน OI intraday จาก source นั้นน่าเชื่อถือ
- Supabase ใช้เป็น serving/read model; รูปและ full chain ไม่ถูกเขียนซ้ำทุก analyst run

### Cronjob.org schedule

ตั้ง **Job เดียวทุก 15 นาที** ใน timezone ที่คุณใช้ (`Asia/Bangkok` แนะนำ) แล้วให้ Cron ยิง `repository_dispatch` เท่านั้น ไม่ต้องสร้างหลาย jobs และไม่ต้องส่งเวลาให้บอท.

Payload:

```json
{
  "event_type": "run-analysis",
  "client_payload": {
    "run_mode": "desk",
    "notify": true,
    "archive_images": false
  }
}
```

ไม่ต้องส่ง `slot` และไม่ต้องส่ง `persist_chain` ในการใช้งานปกติ. Runtime จะสร้าง rolling 15-minute heartbeat เอง และเลือก **daily OI checkpoint** อัตโนมัติในรอบประมาณ 23:30 ICT.

ใช้ GitHub token ใน header ของ Cron provider เท่านั้น ห้ามใส่ token ใน repository หรือ URL query string.
## Product Manager Handover — December 2026

A product and technical handover package covering the current system inventory, Supabase analytics data-platform blueprint, research metrics, roadmap, data dictionary, and verified open-work register is available in [docs/product_handover/README.md](docs/product_handover/README.md).

The package distinguishes live Supabase facts from repository code, open Draft PRs, and proposed architecture. It is design documentation only; it does not apply production database changes.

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


## Continuous Improvement Loop

Research and infrastructure improvement now run as a deterministic loop instead of ad-hoc model tweaking.

```text
TEST → DATA/STORAGE → POINT-IN-TIME VALIDATION → MODEL LEAGUE → ABLATION → TUNE → OOS/ROBUSTNESS → SHADOW → PROMOTE → repeat
```

The loop runs every 12 hours and on research-code changes through `.github/workflows/continuous-improvement.yml`. It writes `research/output/continuous_improvement_report.json`. A synthetic smoke-test winner can never be treated as the live winner.

Supabase Storage cleanup is manual-only and dry-run by default. The collector enumerates the full object set before deleting, then verifies the remaining count, preventing the previous offset-pagination deletion bug from silently leaving objects behind.

## Trade-plan continuity and outcome lifecycle

Trade-plan delivery remains available in its existing Telegram format, but a
plan is designed to keep one continuous identity from creation through outcome.
The additive migration
`supabase/migrations/20261221010000_trade_plan_lifecycle_events.sql` adds an
append-only `trade_plan_events` stream and channel-scoped
`trade_plan_delivery_receipts`. The current `trade_plan_journal` row remains
the projection used by existing outcome consumers.

The lifecycle core is in `src/plan_lifecycle.py`. It provides deterministic
transitions, stable event keys for heartbeat retries, material-plan-change
detection, and conservative outcome buckets. It does not place orders and does
not treat a Telegram message as execution evidence.

Rollout order:

1. Apply the lifecycle migration to the target Supabase project.
2. Deploy the application code containing the lifecycle writer.
3. Verify that each new pending plan has one `PLAN_CREATED` event and that a
   repeated heartbeat does not create a duplicate event.
4. Add the transition reconciliation worker to the production heartbeat before
   enabling channel-level lifecycle notifications.

The detailed Analyst Companion and lifecycle contract is documented in
`docs/ANALYST_COMPANION_AND_PLAN_LIFECYCLE_V1.md`. Telegram and Discord are
delivery surfaces; plan state and outcome truth remain in Supabase.
