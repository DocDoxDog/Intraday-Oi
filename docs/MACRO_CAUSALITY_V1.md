# Macro Causality V1

The bot now separates a macro release into four layers:

1. Shock — Actual vs Forecast vs Previous, with event-specific surprise thresholds.
2. Economy — What the release says about growth, labor, and inflation pressure.
3. Policy — Whether the evidence increases or reduces pressure for tighter Fed policy.
4. Asset transmission — Fed path -> Treasury yields -> USD -> Gold, followed by actual M5/T+30 price response.

## NFP example

A payrolls miss normally creates **dovish pressure**, not automatic hawkish pressure. A weak headline can support gold through lower expected yields/USD. A later reversal is still possible when the Fed's existing policy pricing remains hawkish, when secondary indicators conflict (for example unemployment improves), or when positioning/liquidity dominates the first move.

The system therefore reports:

- fundamental_bias: the macro/policy channel.
- market_reaction: what gold actually did after the release.
- reversal_risk: whether the first impulse conflicts with the later path.
- transmission: a plain-Thai-ready causal explanation.
- trade_note: macro is context; execution still belongs to structure/gamma/risk gates.

## Point-in-time rule

The engine only reads time-series observations available at the current as_of. It must never use T+30 information to explain a T+5 message.

## Important limitation

A macro data surprise cannot by itself prove what the Fed **will** do. Existing rate pricing, inflation data, Fed communication, Treasury yields, USD and labor-market details can dominate the policy interpretation. The engine should say this explicitly rather than fabricate certainty.
