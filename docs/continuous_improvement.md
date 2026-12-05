# Continuous Improvement Loop

The GOLD OI BOT now uses a repeatable research loop rather than manually adding indicators one by one.

## Loop

```text
TEST
  ↓
DATA HEALTH / STORAGE
  ↓
POINT-IN-TIME MARKET VALIDATION
  ↓
BASELINE vs OPTIONS LEAGUE
  ↓
FEATURE ABLATION
  ↓
TRAIN/VALIDATION TUNING
  ↓
UNSEEN OOS + SEED STABILITY
  ↓
SHADOW
  ↓
PROMOTE
  ↺
```

Each iteration produces `research/output/continuous_improvement_report.json` and appends a ledger entry to `research/continuous_improvement_ledger.jsonl`.

## Promotion rules

- A synthetic smoke-test winner cannot become a production winner.
- Real point-in-time market validation is required.
- The loop requires at least 30 usable OOS rows before treating a model ranking as credible.
- The live trade-plan optimizer remains gated until at least 30 closed outcomes exist.
- A blocked Supabase project is treated as a P0 data blocker, not as evidence that the current model is best.
- The loop is research-only; it never changes a production entry threshold automatically.

## Current priority logic

1. CI failure → fix code/infrastructure first.
2. Supabase restriction/storage failure → restore historical market-data access.
3. Missing/insufficient OOS history → collect more point-in-time samples.
4. Missing closed trade outcomes → keep strategy optimization in research mode.
5. With valid data → compare model families, ablate features, tune on train/validation only, then test unseen OOS.
6. Only after stability and shadow checks can a challenger be promoted.

## Storage safety

Storage cleanup is manual-only and defaults to dry run. The cleanup utility lists the full object set before deletion so deleting a page cannot shift the next page and silently leave objects behind. It also verifies the final object count after execution.

The cleanup workflow is based on the safer collector/deleter design supplied for this project. It does not run on arbitrary pushes and does not perform destructive work unless `execute=true` is explicitly selected.
