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

### QuikStrike source heartbeat และ timestamp

ระบบแยกเวลาเป็น 3 ค่า: `captured_at` คือเวลาที่ scraper อ่านหน้าเสร็จ, `source_timestamp` คือเวลาที่ QuikStrike ระบุใน metadata ของข้อมูล และ `source_trade_date` คือวันที่ซื้อขาย/settlement ซึ่งมีความละเอียดเพียงระดับวัน. `observed_at` เดิมยังคงเป็นเวลาจับ snapshot เพื่อใช้จัดลำดับ run แต่ **ไม่ถือเป็นหลักฐานว่า QuikStrike อัปเดตข้อมูลแล้ว**.

Heartbeat ตรวจเฉพาะฟิลด์ metadata ที่มีชื่อสื่อความหมายชัด เช่น Last Updated, Updated At, As Of, Trade Date และ Settlement Date จาก DOM/JSON ของ QuikStrike. HTTP Date, Last-Modified, ETag และ Age จะเก็บเป็น transport diagnostics เท่านั้น ไม่ถูกยกเป็น source timestamp. Fingerprint ของ heading, DataObjectId และ OI chart payload ช่วยบอกได้ว่า scrape รอบใหม่ได้รับเนื้อหาเดิมซ้ำหรือไม่ แต่การที่ OI ไม่เปลี่ยนระหว่างวันไม่ใช่ stale โดยอัตโนมัติ เพราะ OI/settlement มี cadence ตาม session.

เมื่อมี source timestamp ที่ parse ได้และมี timezone ระบบใช้ timestamp นั้นเป็น freshness authority ของ Futures/OI/GEX. หากมีเพียงวันที่ หรือไม่พบ timestamp ที่ยืนยันได้ จะรายงาน heartbeat เป็น PARTIAL/UNKNOWN และ fail-closed สำหรับแผนเข้าใหม่; ยังเก็บ Market Snapshot/diagnostics ได้. ค่าเริ่มต้นของ source-age guard คือ 72 ชั่วโมง และปรับได้ด้วย `QUIKSTRIKE_MAX_SOURCE_AGE_SECONDS`. ก่อนเปิดใช้จริงต้องยืนยันว่าฟิลด์ timestamp ที่ QuikStrike แสดงมีความหมายและ cadence ตรงกับ data product ที่บัญชีนี้ได้รับ.

### QuikStrike EOD settlement date และ read-only source diagnostic

Vol2Vol เป็นข้อมูล OI/settlement แบบ EOD: CME ระบุว่ารายงานอ้างอิง most recent final settlement และค่าบน chart ยกเว้น Intraday เป็นค่าจาก final settlement ล่าสุด. ดังนั้น freshness authority สำหรับ Vol2Vol ใช้ `Trade Date` / `Settlement Date` ที่ต้นทางระบุเป็นหลัก ไม่ใช่การบังคับให้ OI ตัวเลขเปลี่ยนทุก 15 นาที.

- `source_trade_date` คือวันที่ข้อมูล settlement อ้างอิง หากตรงกับ CME trade date ล่าสุดที่คาดว่าจะเผยแพร่แล้ว ให้ถือว่า LIVE แม้ไม่มี intraday timestamp; ไม่สร้างเวลาเทียมให้ date-only field.
- `source_timestamp` ใช้เป็น fallback ได้เมื่อ date label ไม่มี แต่ต้องเป็น timestamp ที่ parse พร้อม timezone ได้เท่านั้น.
- `captured_at` เป็นเวลาที่ scraper เก็บหน้าเว็บ ใช้เป็น diagnostic เท่านั้น ไม่ใช่ source update.
- `content_fingerprint` เทียบกับ history เพื่อแสดง CHANGED/UNCHANGED; payload ที่ไม่เปลี่ยนเป็นคำเตือนเชิงวินิจฉัย ไม่ใช่เหตุหยุดเทรดโดยตัวมันเอง.

GC active-month settlement window ของ CME คือ 13:29–13:30 ET (12:29–12:30 Chicago). เนื่องจากเอกสารสาธารณะไม่ได้ระบุเวลา publish ที่แน่นอนสำหรับ QuikStrike จึงใช้ publication grace เริ่มต้น 60 นาทีหลัง settlement window. ปรับได้ด้วย `QUIKSTRIKE_EOD_PUBLICATION_GRACE_MINUTES` (0–240). การเทียบวันใช้ CME calendar ใน repository และ holiday override `OI_MARKET_HOLIDAYS`. Source Trade Date ที่เก่ากว่าวันที่คาดไว้จะ STALE; วันที่อยู่ในอนาคตจะ INVALID; ถ้าไม่พบทั้ง Trade Date และ source timestamp จะ fail-closed.

Workflow `QuikStrike Source Diagnostic (read-only)` also opens the public Product Selector in an isolated browser session and probes Silver (`Silver (SO|SI)`) and Energy/Crude Oil without saving product state. It records the exact menu label, selected identity, expiration menu and OI chart schema. A product is marked verified only when its selected product label, page heading and OI chart agree. For WTI, the diagnostic resolves the actual options product label shown under Energy (for example an LO option on CL underlying); it does not assume the futures code and options product code are identical.

Workflow `QuikStrike Source Diagnostic (read-only)` ใช้ bootstrap session แล้วอ่าน QuikStrike หนึ่งรอบเท่านั้น. Workflow ไม่เรียก main live pipeline, ไม่อ่าน/เขียน Supabase, ไม่ส่ง Telegram/LINE, ไม่ route orders และเก็บเฉพาะ metadata ที่ sanitize แล้วเป็น GitHub Actions artifact อายุ 2 วัน. ถ้า public session ไม่เปิดให้เข้าถึงหรือ QuikStrike ไม่แสดง Trade Date จะรายงาน NEEDS_SOURCE_DATE เพื่อให้ตรวจต่อ ไม่สร้าง timestamp ขึ้นเอง.

## ฟิลด์ที่ดึงได้จาก Intraday

ใน `raw_series.strike_rows` มีข้อมูลต่อ strike ได้แก่ strike, call/put/straddle premium, settle, change, implied volatility, call/put delta, gamma, vega, theta และ call/put/total open interest. หากหน้า source ส่งค่า OI change ระบบจะเก็บไว้ตามจริง; ระบบไม่สร้าง Intraday Volume จาก OI

ใน `raw_series.expected_ranges` มีช่วง One, Two และ Three Standard Deviations พร้อม lower/upper, เปอร์เซ็นต์ความน่าจะเป็น และเปอร์เซ็นต์การเบี่ยงเบนจากราคาอนาคต ส่วน `raw_series.delta_markers` มีระดับ 5/15/25/35/45 delta ฝั่ง Call/Put ตามที่หน้าแสดง

`put_volume` และ `call_volume` ถูกตั้งเป็นศูนย์เพื่อความเข้ากันได้กับ schema เดิม และไม่ควรนำไปแสดงเป็น volume. รายงานใช้ `open_interest_view_put`, `open_interest_view_call`, `oi_delta_put`, `oi_delta_call` และ `churn` แทน

## Expiration policy

ก่อน scrape ระบบจะเปิด expiration selector และเลือก Gold Options Friday series รหัส `OG<number><month><year>` ที่มี DTE เป็นบวกน้อยที่สุด โดยไม่เลือก Gold Futures daily series รหัส `G...`. ในสัปดาห์สุดท้ายของเดือน ระบบจะเลือก standard monthly options รหัส `OG<month><year>` ของเดือนปัจจุบันแทน weekly. ค่า `dte` ใช้ fractional DTE จาก expiration selector เช่น `3.27` แทนค่าในหัวกราฟที่อาจปัดลงเป็น `3 DTE`; รายละเอียด selection ถูกเก็บใน `raw_series.expiration_selection`

## CME cross-asset reference: XAG/SI และ OIL/CL

CME quote และ daily Volume/Open Interest collector รองรับ 3 products แยกตาม exchange contract:

- `GC` — Gold Futures (COMEX), หน่วยราคา USD/troy oz.
- `SI` — Silver Futures (COMEX), alias ที่ใช้ในระบบคือ `XAG` / `XAGUSD`; ราคาเป็น USD/troy oz และ contract size 5,000 troy oz.
- `CL` — WTI Light Sweet Crude Oil Futures (NYMEX), alias ที่ใช้ในระบบคือ `OIL` / `WTI`; ราคาเป็น USD/barrel และ contract size 1,000 barrels.

CME quote pages (public quote pages ระบุว่าข้อมูลล่าช้าอย่างน้อย 10 นาที) และ Volume & Open Interest pages ถูกดึงแยกตาม product URL. ข้อมูล Silver/WTI ถูกเก็บใน `raw_series.cme_related_products.SI` และ `raw_series.cme_related_products.CL` พร้อม contract, volume, curve, trade date และสถานะของแต่ละ feed. หากดึง product ใดไม่สำเร็จ จะบันทึก error ของ product/feed นั้นแยกต่างหาก โดยไม่ทำให้ Gold reference หรือ pipeline หลักหยุด.

**ขอบเขต:** SI/CL เป็น supplemental cross-asset futures references เท่านั้น ไม่ใช่ spot XAGUSD/USOIL quote, ไม่ถูกแปลงด้วย Gold CFD basis และไม่ถูกนำไปใช้คำนวณ Gold OI/GEX หรือ Gold trade plan. Source time ของ daily Volume/OI เป็น Trade Date/Final-or-Preliminary status ตาม CME; `fetched_at` และหน้า Quotes Last Updated เป็น metadata ของการดึง/หน้าเว็บ ไม่ใช่หลักฐานแทน trade date.

## CME Options Analytics API: XAG/SI และ OIL/CL

นอกจาก CME public Quote/Volume/OI references แล้ว ระบบรองรับ CME Group Options Analytics REST API อย่างเป็นทางการสำหรับ **Greeks และ Implied Volatility แบบ five-minute snapshot** ของ product ที่ API ID ได้รับ entitlement. Product List ของ CME มีทั้ง Silver `SI` และ Crude Oil `CL`; endpoint `/products` ใช้ตรวจ product ที่ account มีสิทธิ์ และ `/latest` ดึง underlying price, expiration/DTE, strike, call/put, IV, Delta, Gamma, Theta, Vega และ Rho พร้อม `businessDt` และ `transactTime`.

ตั้งค่า GitHub Secrets หรือ environment:
- `CME_OAUTH_API_ID`
- `CME_OAUTH_API_PASSWORD`

การขอ token ใช้ OAuth 2.0 Client Credentials ที่ CME OAuth endpoint และเรียก `https://markets.api.cmegroup.com/greeks/v1` ด้วย Bearer token. CME กำหนดให้ API ID ต้องถูก entitled สำหรับ service/product ที่เรียก; ถ้าไม่มี credentials ระบบจะแสดง `CONFIG_MISSING`, ถ้า CME ไม่อนุญาตจะแยกสถานะ auth/entitlement และไม่สร้างข้อมูลขึ้นเอง.

ผลลัพธ์ถูกเก็บแยกที่ `raw_series.cme_options_analytics.products.SI` และ `.CL` เป็น supplemental context เท่านั้น ไม่เปลี่ยน Gold decision freshness authority.

**ข้อจำกัดสำคัญ:** CME ระบุว่า Options Analytics API นี้ไม่ส่ง Options Open Interest, Volume หรือ Settlement. จึงใช้เติม Greeks/IV เท่านั้น; Open Interest ราย strike ยังต้องมาจาก QuikStrike Open Interest Profile/Vol2Vol หรือ CME DataMine/market-data dataset ที่ได้รับสิทธิ์. Snapshot จะไม่ถือว่า fresh หากไม่มี source timestamp ที่ timezone-aware.

## Twelve Data Futures-to-CFD conversion

เมื่อมี `TWELVEDATA_API_KEY` ระบบจะดึงราคาปิด XAU/USD ล่าสุดจาก Twelve Data แล้วคำนวณ basis จาก snapshot เดียวกันดังนี้: `diff = Futures price - Spot price` และ `CFD level = Futures level - diff`. ค่า Futures จาก QuikStrike จะไม่ถูกเขียนทับ. ระบบเก็บ `spot_price`, `basis_diff`, `cfd_price`, `raw_series.cfd_strike_rows` และ `raw_series.cfd_expected_ranges` เพิ่มเติม เพื่อให้รายงานใช้ระดับ OI และ Expected Range ในหน่วย CFD ได้. ต้องเพิ่ม `TWELVEDATA_API_KEY` ใน GitHub Actions Secrets; หากไม่มี key ระบบจะใช้ระดับ Futures แบบเดิมและไม่ทำให้ pipeline ล้มเหลว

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
OI + Gamma + IV + Futures/CFD + News + Structure
        ↓
Evidence → Scenario → Risk Gate → Narrative
        ↓
Telegram / LINE
```

หลักปฏิบัติสำคัญ:
- `desk`: heartbeat วิเคราะห์ทุก 15 นาที ไม่เก็บ full option-chain ลง `option_strike_observations` และไม่ archive รูปโดยค่าเริ่มต้น
- `reconcile`: โหมดสำหรับ operator; รอบปกติไม่ต้องตั้ง Cron แยก เพราะ runtime จะเลือก daily OI checkpoint อัตโนมัติจาก heartbeat
- `manual`: สำหรับ operator/test run โดย override policy ผ่าน environment ได้
- OI ถูกปฏิบัติเป็น **daily dimension**; intraday ใช้ price, futures/CFD basis, IV, gamma และ structure เป็นหลักจนกว่าจะมีหลักฐานว่าการเปลี่ยน OI intraday จาก source นั้นน่าเชื่อถือ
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
