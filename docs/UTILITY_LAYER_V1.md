# Utility Layer V1

The utility layer is the deterministic common context shared by the analyst and
customer renderers.

```
DATA SOURCES
  -> Data Health
  -> Point-in-Time Snapshot
       -> CFD/Futures coordinate
       -> Basis anchor (same snapshot only)
       -> Session clock
  -> Feature Utilities
       -> IV / realized volatility
       -> Historical comparison
       -> Liquidity map
  -> Existing canonical engines
       -> Gamma/GEX
       -> OI/flow
       -> Time Series
       -> Regime
       -> Macro causality
       -> Trade/risk gates
  -> CUSTOMER
       -> Telegram narrative
       -> 4 images
       -> Dashboard
```

## Invariants

1. Futures option strikes are converted to CFD with the basis observed in the
   same snapshot.
2. Basis is not frozen forever; every live snapshot can re-anchor.
3. Mean/SD calculated from CFD candles stay in CFD space and are never shifted
   by basis a second time.
4. Historical comparisons are point-in-time and never use future observations.
5. Missing data is represented as missing; no synthetic price levels are created.
6. Utility output never creates an entry, stop or target. Execution remains
   owned by the deterministic trade/risk gates.
7. Customer-facing artifacts should read from raw_series.utility_layer and
   the embedded snapshot instead of independently recomputing coordinates.

## Packet

- snapshot.coordinate
- session
- data_health
- historical_comparison
- iv
- liquidity
- embedded canonical snapshot containing price, volatility, gamma, flow,
  levels, regime, news and time series.
