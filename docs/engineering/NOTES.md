# Engineering Notes

This directory is the durable, non-secret memory for the Intraday-Oi engineering workflow.

## Current operating facts

- Repository: DocDoxDog/Intraday-Oi; default branch: main.
- Twelve Data is the only canonical XAU/USD price and OHLC source.
- QuikStrike provides Options context, not canonical spot price.
- Supabase is the serving/source-of-truth store for runtime snapshots and delivery records.
- The live scrape pipeline is triggered by external scheduler dispatch with a bounded recovery heartbeat.
- CI, the live pipeline watchdog and the trade-plan/risk gates are separate controls.

## Current engineering loop

See docs/agentic_engineering_workflow.md.

## Update rule

Append only verified architecture changes, incidents and test evidence. Reference the relevant commit or PR. Do not store API keys, recipient identifiers, customer PII, session URLs or broker credentials.
