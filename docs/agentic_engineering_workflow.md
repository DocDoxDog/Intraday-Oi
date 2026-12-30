# Agentic Engineering Workflow — Intraday-Oi

**Status:** governed implementation standard  
**Owner:** human operator  
**Execution model:** one Orchestrator, one scoped Worker, one read-only Advisor  
**Default mode:** headless sandbox; no production credentials

## 1. Purpose

Apply the engineering architecture reference to Intraday-Oi without introducing an uncontrolled agent swarm or allowing an LLM to become an execution authority. The engineering loop improves code, tests, documentation and observability. It is separate from the live trading decision loop.

## 2. Operating architecture

USER / OWNER defines goal, constraints, success metrics and stop conditions.

ENGINEERING ORCHESTRATOR inventories the repository, prioritizes work, writes the task contract and makes the final keep/revert decision.

WORKER receives a bounded task, inspects the relevant code, implements the smallest change, adds tests and reports the diff.

ADVISOR receives read-only access to code, evidence and test results. It challenges assumptions, checks regressions and identifies missing tests. It cannot edit or commit.

VERIFICATION GATE runs compile, unit/regression tests, lint, type checks, security checks and before/after profiling.

KEEP sends the change to a PR for human review. REVERT restores the prior behavior and records the failure.

KNOWLEDGE BASE stores verified decisions, incidents, test evidence and the next task.

The Orchestrator is the only component that assigns work, resolves conflicting recommendations and declares a task complete. Default concurrency is one Worker to minimize merge conflicts and token waste.

## 3. Roles and permissions

| Role | May do | Must not do |
|---|---|---|
| Owner | Set objectives, risk limits, stop rules and approve production-impacting changes | Delegate ownership of credentials or live execution |
| Orchestrator | Inspect repository state, define tasks, coordinate review, accept/reject evidence | Bypass gates or claim unverified work is complete |
| Worker | Edit assigned files, add tests, run approved headless checks and open a PR | Change unrelated modules, production secrets, schema or broker permissions |
| Advisor | Read diffs, tests, logs and docs; return findings with evidence | Edit, commit, merge, deploy or invoke side effects |
| CI / sandbox | Run deterministic checks with timeouts and isolated credentials | Receive production broker credentials or customer recipient secrets |

Parallel workers are allowed only for independent file scopes with explicit ownership. Default concurrency remains one.

## 4. Task contract

Every task begins with:
- Objective: one observable problem or capability.
- Baseline: current behavior, relevant commit and existing tests.
- Scope: allowed files and modules.
- Non-goals: adjacent systems that must remain unchanged.
- Acceptance criteria: measurable and testable.
- Risk class: documentation, presentation, research, runtime, persistence, security or execution.
- Rollback: exact revert boundary.
- Stop conditions: missing evidence, timeout, repeated failure or production authorization requirement.

A task without a baseline or acceptance criteria is not ready for implementation.

## 5. Development state machine

| State | Required action | Exit condition |
|---|---|---|
| INTAKE | Resolve request and preserve owner constraints | Task contract is explicit |
| BASELINE | Inspect current code, production-safe evidence and existing tests | Baseline recorded |
| PLAN | Identify the smallest high-impact change and regression surface | Files and tests selected |
| IMPLEMENT | Worker changes only scoped files | Diff is complete |
| VERIFY | Run compile, targeted tests, regression suite and static checks | Required checks pass |
| REVIEW | Advisor challenges logic, edge cases, lineage and safety | Findings resolved or explicitly accepted |
| DECIDE | Orchestrator compares result with baseline | KEEP or REVERT |
| RECORD | Store decision, evidence and follow-up | Knowledge base updated |
| STOP / NEXT | Stop at a gate or select the next bounded task | No unbounded loop |

Do not repeatedly ask an LLM to rewrite a failing patch without changing the diagnosis. After two unsuccessful repair attempts, stop and record the root cause for human review.

## 6. Measure before and after

Engineering metrics:
- Targeted and full regression pass rate.
- New failures, skipped tests and flaky-test rate.
- Runtime p50/p95 and peak memory for profiled paths.
- Error rate, retry count and timeout frequency.
- Data freshness and source-to-output lineage.
- Report completeness, duplication and readability checks.
- Diff size and unrelated-file change count.

Trading research metrics:
- Net expectancy after spread, commission and slippage.
- Profit factor, max drawdown and tail loss.
- MAE/MFE, holding time and target/stop path.
- Walk-forward and out-of-sample stability.
- Performance by market regime and session.

Trading metrics must come from point-in-time records. A synthetic test, in-sample backtest or model-generated explanation cannot promote a strategy.

## 7. Intraday-Oi-specific invariants

1. Twelve Data remains the sole canonical XAU/USD Spot/OHLC source.
2. QuikStrike remains Options context; OI change is not traded volume or aggressor flow.
3. GEX is a model estimate, not observed dealer inventory.
4. TPO is time-at-price, not exchange-traded volume.
5. Price/Options coordinates must pass the explicit basis-alignment contract before comparison.
6. Only completed bars may confirm technical structure or auction acceptance.
7. Deterministic trade-plan and risk engines retain sole authority over Entry, SL, TP, size and execution permission.
8. An OHLC touch is a paper proxy, not a broker fill.
9. No production DDL, RLS/ACL, customer registry, recipient, secret or broker permission change without owner-authorized review.
10. No secrets, recipient identifiers or session-bearing URLs in logs, docs, PRs or model prompts.

## 8. Headless factory mode

Factory mode is optional and non-production:
- Run in an isolated CI runner with explicit timeout and least-privilege token.
- Read a bounded task queue; do not let an agent invent an unlimited backlog.
- Reproduce the issue, add a failing regression test, implement the smallest fix, then run the full required suite.
- Open a draft PR with baseline, diff summary, test evidence, limitations and rollback instructions.
- A human reviews and merges. The factory never merges to main, deploys, accesses broker credentials or changes production data.
- Failed tasks are quarantined with a reason and retry budget; they are not silently requeued forever.

## 9. Persistent engineering memory

Keep durable Markdown notes in the repository:
- docs/engineering/NOTES.md — current architecture and operational facts.
- docs/engineering/DECISIONS.md — accepted/rejected decisions and rationale.
- docs/engineering/INCIDENTS.md — symptom, impact, root cause, fix and regression test.
- docs/engineering/WORK_QUEUE.md — prioritized tasks, owner, status and exit gate.

Update memory only with verified facts. Include commit/PR and test-run references. Never store secrets or customer identifiers.

## 10. Completion and stop rules

A task is complete only when its acceptance tests pass, relevant regression tests pass, the Advisor has no unresolved critical finding, the diff contains no unexplained scope expansion, before/after evidence is recorded and a PR is open for human review.

Stop immediately when a task needs production credentials, schema/ACL/recipient mutation, broker access, unavailable licensed data or an unapproved model/provider change.

Report BLOCKED — OWNER INPUT REQUIRED rather than simulating completion.

## 11. Current application

This workflow is applied incrementally to the existing Intraday-Oi repository. Existing deterministic engines, research harness, CI and production watchdog are reused. It does not create a second live scheduler or replace the current trading pipeline.

The customer-facing desk note is rendered from the canonical decision object. Presentation changes may improve readability, but they must not recalculate market levels or change trade-plan authority.
