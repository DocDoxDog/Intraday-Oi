# Engineering Work Queue

Tasks are bounded by owner-approved scope. "Done" requires evidence and an exit gate, not a merged feature count.

| Priority | Work item | Owner | Status | Exit gate |
|---|---|---|---|
| P0 | Restore verified customer registry and authorized Telegram/LINE identities | OWNER | BLOCKED — OWNER INPUT REQUIRED | Opt-in, entitlement and channel identity checks pass without guessed recipients |
| P1 | Reconcile production migration ledger and repository migration history | OWNER + ENGINEERING | BLOCKED — OWNER REVIEW REQUIRED | Clean-room replay matches production; RLS/ACL negative tests pass |
| P1 | Resolve AI provider capacity with measured benchmark and approved routing | ENGINEERING | OPEN | Quota, latency and quality measured; no silent provider swap |
| P1 | Repair or replace inaccessible external feeds only with licensed field-equivalent sources | OWNER + DATA | OPEN | Provenance, field equivalence and freshness tests pass |
| P2 | Institutional desk-note presentation refactor | ENGINEERING | IN REVIEW | Desk voice regression tests and CI pass; output remains presentation-only |
| P2 | Add bounded headless factory task runner | ENGINEERING | NOT STARTED | Sandbox, timeout, retry budget, no-production-secret policy and human PR review tested |
| P2 | Improve technical map quality scoring and evidence lineage | ENGINEERING | OPEN | Chart labels, source timestamps and decision snapshot IDs reconcile |
| P3 | Strategy evolution / Darwinian research league | RESEARCH | RESEARCH ONLY | Walk-forward, OOS, costs, drawdown and shadow promotion gates pass |

## Queue policy

- One active implementation task by default.
- Reprioritize when a P0/P1 reliability blocker appears.
- No production-impacting item is marked done from CI alone.
- No strategy or model promotion from in-sample or synthetic evidence.
