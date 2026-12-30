# Engineering Decisions

## 2026-12-29 — Single-Orchestrator engineering model

- Decision: use one Orchestrator, one scoped Worker and one read-only Advisor by default.
- Reason: reduce token waste, conflicting edits and merge contention while retaining independent review.
- Boundary: this is a repository engineering workflow, not a replacement for the deterministic trading decision engine.
- Approval: owner retains production, schema, recipient, secret, broker and strategy-promotion authority.
- Provenance: PR #281; implementation commit is recorded in the PR history; CI verification run #52562856602.

## 2026-12-29 — Institutional desk note format

- Decision: render the customer note as compact labeled desk sections from the canonical decision object.
- Reason: reduce repeated explanatory boilerplate and make market state, options context, positioning, thesis, invalidation and action scannable.
- Boundary: renderer is presentation-only; it cannot create or modify Entry, SL, TP or execution permission.
- Provenance: PR #281; implementation commit is recorded in the PR history; CI verification run #52562856602.
