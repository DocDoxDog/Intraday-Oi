# CFD Anchor + Volatility Profile Image

## Price conversion

Options strikes are sourced from Futures. The chart uses one basis anchor per rendered snapshot:

\`CFD level = Futures level - (Futures price - CFD spot)\`

The anchor is fixed inside that image so Call/Put/Gamma walls share one coordinate system.

Do **not** freeze that basis forever. A new live run may use the new observed basis. Historical replay uses the historical snapshot's own basis.

## Mean and SD

The volatility profile calculates mean/std directly from the CFD OHLC series. Those values are already in the customer's price coordinate system, so they must not be shifted by basis.

For a static snapshot, the calculated mean/std and SD levels are effectively locked to that snapshot's \`as_of\`. A later live snapshot recalculates them.

## Image 4

Image #4 contains:

- CFD candlesticks.
- -3SD to +3SD bands in CFD space.
- Call Wall / Put Wall / Gamma Wall.
- Vertical Call/Put OI profile converted to CFD.
- IV, DTE, Basis, Mean and 1SD.
- Compact market-state and desk-read panels.

The renderer is deterministic and does not use LLM-generated numbers.
