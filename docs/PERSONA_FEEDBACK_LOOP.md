# Persona Feedback Loop — Gold OI Analyst

This document defines a simulated customer-testing loop for the Intraday-Oi customer experience.
It is a product-design simulation, not evidence from real customers.

## Target personas

| Persona | Primary job | What they value | What makes them reject the bot |
|---|---|---|---|
| Execution Scalper | Trade M1/M5 around levels | Clear trigger, invalidation, timing | Long prose, vague bias, late entries |
| OI/Gamma Trader | Read OI/GEX/IV and positioning | Gamma walls, OI changes, dealer mechanism, squeeze | OI treated as buy/sell proof |
| Price-Action Trader | Trade M5/M15 structure | BOS/CHoCH, sweep, acceptance/rejection | Options jargon overriding price |
| Macro/Event Trader | Trade around news | Event clock, pre/post reaction, catalyst relevance | Generic news dump |
| Learning Trader | Learn while trading | Plain Thai, one clear story, examples | AI-sounding jargon and repeated caveats |
| Pro/Quant User | Verify and audit decisions | Consistent coordinates, timestamps, raw vs normalized data | Moving levels, unexplained transformations |
| Telegram Subscriber | Consume on a phone | Compact hierarchy, low spam, scannable actions | Repetition and walls of text |

## Round 0 — Current product simulation

The 17:30 snapshot is used as the shared test case: CFD 3,773.55, Futures 3,807.00, Basis 33.45, IV 22.21%, Net GEX +59.55M, Put OI +589, Call OI +501, squeeze 2/5 and a conditional SELL plan.

### Feedback

**Execution Scalper**
- I understand the levels, but I have to read too much before finding the actual decision.
- The article describes both sides, then suddenly says SELL. Tell me why SELL wins now.

**OI/Gamma Trader**
- The OI section is good, but I want the change interpreted at the actual strike, not just repeated.
- Tell me what would make the positioning hypothesis become bullish or bearish.

**Price-Action Trader**
- Price is already above 3,766.55, so saying to wait for price to stand above 3,766.55 is stale.
- Do not let Gamma become the headline when price structure is the decision-maker.

**Macro/Event Trader**
- Where is the catalyst? If there is no material event, explicitly say the market is moving on positioning/price rather than inventing a macro explanation.

**Learning Trader**
- I understand the words, but the message still feels like separate indicator lessons.

**Pro/Quant User**
- Basis 33.45 is large relative to the earlier ~22–23 area. Is that a market shift or a timestamp/source mismatch?
- I need raw basis and the basis actually used for CFD conversion.

**Telegram Subscriber**
- Too many paragraphs. I should know the thesis in the first few lines.

## Round 1 — Thesis-first analyst

### Product changes

1. Introduce one market_thesis object.
2. Rank evidence instead of giving every metric equal narrative weight.
3. Make current_state, what_is_happening, confirmation, invalidation, and action first-class fields.
4. Make trade plan a child of the thesis.
5. Move recurring data limitations out of prose unless they change the conclusion.

### Result

Shared thesis for the 17:30 case:

> Gold has reclaimed the lower decision boundary and is now testing the upper boundary. The market is attempting to transition from range to breakout, but acceptance above 3,776.55 has not been proven.

### Remaining complaints

- Scalper: still too long.
- OI trader: wants stronger positioning/psychology.
- Pro: Basis still needs hard stabilization.
- Beginner: wants one-line what do I do now?
- Macro trader: wants news only when it changes the thesis.

## Round 2 — Evidence hierarchy + basis separation

### Product changes

Evidence hierarchy:
1. Price location + recent reaction
2. Structural boundaries and acceptance/rejection
3. M15/M5 confirmation
4. Liquidity event
5. Gamma regime
6. IV response
7. OI positioning
8. Macro/news context

Options data can enrich the thesis but cannot override observed price confirmation.

Basis is split into:
- basis_observed_diff = raw Futures - Spot observation
- basis_anchor = smoothed value used for coordinate conversion
- basis_health = OK / STALE / JUMP / CONTRACT_CHANGE
- basis_confidence = confidence in the conversion

The customer-facing note shows the conversion anchor unless the raw-vs-anchor gap is large enough to affect interpretation.

### Remaining complaints

- Pro: Do not let one snapshot re-map every CFD level.
- Scalper: Show current decision level and next action, not the whole model.
- OI trader: Give me the psychology only when OI is actually relevant to the current level.

## Round 3 — Decision-first Telegram

### New message structure

**GOLD MARKET — time**

**THESIS**
One or two sentences explaining the market's current game.

**WHY THIS MATTERS**
Two to four strongest pieces of evidence only.

**WHAT CHANGES THE VIEW**
Bullish confirmation and bearish invalidation, each tied to a real price event.

**OPTIONS CONTEXT**
Gamma / IV / OI only where they explain the thesis.

**PLAN**
Current action + exact confirmation required. No executable Entry/SL/TP until confirmation and risk gates pass.

**NEWS**
Only material catalyst(s); otherwise: no catalyst changed the thesis.

### New anti-AI rule

Do not generate one paragraph per data source.
A paragraph is allowed only when it changes the market thesis, explains a contradiction, or changes the trade decision.

## Round 4 — Personalization without fragmenting the core analysis

The core thesis remains identical for all users. Presentation can vary:

### SCALP
- Thesis: 1–2 lines
- Key level
- Trigger
- Invalidation
- No long educational explanation

### STANDARD
- Thesis
- Evidence hierarchy
- Options psychology
- Two-way scenario
- Trade plan

### PRO
- STANDARD content
- Raw vs normalized basis
- Source timestamps
- Data quality
- Explicit evidence references

### LEARN
- STANDARD content
- Plain-language explanation of why the evidence matters
- Minimal jargon

The engine must never create different market facts for different personas. Only presentation depth changes.

## Round 5 — Final acceptance simulation

**Execution Scalper — PASS:** sees thesis and trigger immediately; no forced direction before confirmation.

**OI/Gamma Trader — PASS:** Gamma/OI/IV are integrated into the market story and tied to observed price reactions.

**Price-Action Trader — PASS:** structure and liquidity are the decision layer; options explain rather than dictate.

**Macro/Event Trader — PASS:** news is catalyst context, not filler.

**Learning Trader — PASS:** one coherent story instead of indicator-by-indicator narration.

**Pro/Quant User — PASS:** conversion anchor is stable, raw basis is auditable, contract changes cannot contaminate memory.

**Telegram Subscriber — PASS:** the first lines answer what the market is doing and what to watch next.

## Product acceptance criteria

- The first 3–5 lines contain one coherent thesis.
- No paragraph exists only to report one indicator.
- Trade direction cannot contradict the thesis without being explicitly labelled as a tactical counter-route.
- A level already crossed cannot be described as a future confirmation condition.
- OI never claims buyer/seller/dealer identity without direct evidence.
- Gamma explains market mechanism, not direction by itself.
- Basis used for conversion is smoother than the raw observation and cannot jump excessively from one snapshot.
- Basis memory is isolated by contract and survives Supabase degradation.
- Raw basis remains auditable.
- News appears only when it changes the catalyst/risk interpretation.
- Every directional route has an observable confirmation and invalidation event.
- The customer can understand the current action in one sentence.
- Pro users can reconstruct why the CFD levels were what they were.
- Persona modes change verbosity, not market facts.

## Next engineering order

1. Finish and merge the degraded-mode + contract-aware basis anchor fixes.
2. Build the market_thesis reasoning layer as the single source of narrative truth.
3. Refactor customer_narrative_writer.py to render the thesis rather than append module paragraphs.
4. Make trade_plan_engine consume the same thesis state and prevent narrative/plan contradiction.
5. Add regression tests for stale levels, contradiction, repeated OI caveats, and basis jumps.
6. Add persona presentation modes after the core analyst is coherent.
