# Research directions (offline pack, no live lookup)

Prior evidence from the APEX project (2026-12-24):

- 33 hypotheses registered; 0 validated, 8 rejected, 10 thin, 15 unavailable on the same
  1500 daily bars. No registered signal beats the random-walk baseline after cost.
- Trend/momentum, reversal and channel-breakout rules were tested at 5/21/63 bars
  (see APEX 07.02 validation records) and failed the corrected-p or stability gates.
- Cost asymmetry is large: EURUSD 3m long round trip is about 49 bps vs 2 bps short;
  XAUUSD 3m long is about 114 bps vs 1.1 bps short. Long signals at long horizons must
  clear a high bar; short signals face a low bar.

Known effect families worth a causal, cost-aware retry:

- Time-series momentum with volatility scaling and a holding period chosen to amortise cost.
- Short-horizon reversal after stretched moves (z-score vs SMA or ATR).
- Volatility-regime gating that abstains when expected move is below cost.
- Calendar effects (month-turn, weekday) with sparse trades.
- Cross-asset risk-on/risk-off conditioning between XAUUSD and EURUSD (only these two
  series are available inside the strategy interface).
