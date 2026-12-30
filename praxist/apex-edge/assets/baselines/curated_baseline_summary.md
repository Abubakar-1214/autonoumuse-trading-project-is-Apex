# Baseline summary — APEX daily-edge task

## Random walk after cost (the bar to beat)

- Expected net edge per trade = minus the mean round-trip cost across the six
  instrument x horizon cells and both sides: **-20.41 bps**.
- Cost inputs (APEX 07.06, as of 2026-12-20): EURUSD 1w 5.74 / 2.00 bps (long/short),
  1m 17.71 / 2.00, 3m 49.13 / 2.00; XAUUSD 1w 10.10 / 1.13, 1m 38.78 / 1.13,
  3m 114.08 / 1.13.

## Measured deterministic control

- Reference implementation `assets/reference_implementations/random_walk` (fixed
  pseudo-random positions): oos_net_edge_bps **-14.88**, worst cell -46.32, 4183
  trades, family_corrected_p 1.0, beats_random_walk false.

## Prior APEX evidence

- 07.02 validation: 33 hypotheses registered, 0 validated, 8 rejected, 10 thin, 15
  unavailable. Strategy library empty; decision gate default `no_trade`.
