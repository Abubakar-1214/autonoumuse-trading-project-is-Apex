# APEX Daily-Bar Net Edge Research (EURUSD / XAUUSD)

Find a deterministic, causal signal on 1500 daily OHLCV bars (through 2026-12-18) for
EURUSD and XAUUSD that beats the random-walk baseline AFTER transaction cost,
out-of-sample.

## Objective

Primary metric `oos_net_edge_bps` (maximize): pooled mean net edge per trade in basis
points across both instruments and horizons 5 / 21 / 63 bars, after the frozen APEX
07.06 round-trip cost (per horizon, per side; long pays broker swap carry, short carry
is zero). The random-walk baseline expectation is minus the mean cost, about
-20.4 bps per trade.

A candidate "beats random walk" only when `oos_net_edge_bps > 0`, `oos_n_trades >= 30`,
and `family_corrected_p <= 0.05` (Bonferroni over the 33 registered APEX hypotheses).
Secondary dimensions: `worst_cell_net_edge_bps`, `family_corrected_p`,
`oos_hit_rate_net`, `mean_cell_sharpe_annualised`, `max_cell_drawdown_bps`.

## Candidate contract

A candidate directory holds:

- `strategy.py` exposing `positions(bars, instrument, horizon) -> list[int]` with
  values in {-1, 0, +1}: the position taken at the close of bar i for the next horizon
  bars. At index i only bars[0..i] may be used (evaluator checks prefix invariance).
- `variant.json` with `variant_id`, `variant_name`, `summary`, `design_dimensions`
  and `changed_modules`.

Standard library Python only. Helpers: `assets/harness/features.py`.

## Evaluation protocol (APEX 07.02 walk-forward)

- train_bars = 300, five chronological non-overlapping out-of-sample folds, each fold's
  last h bars carry no signal (purged).
- Trade return: position x forward return in bps minus round-trip cost for that
  horizon and side.
- Family correction: 33 registered hypotheses (Bonferroni on the best cell's HAC
  one-sided p-value, Newey-West lag = h).
- Stages: `canary` (wiring check: last fold, 1m horizon; never a parent) and
  `complete` (six cells x five folds = 30 units; the only mature, parent-eligible,
  close-grade stage with effort_ratio = coverage_ratio = 1.0).

## Immutable boundary

The APEX data fixtures, cost model records, evaluator, harness, audit rules and
Praxist state are immutable. Researchers may create and edit only candidate
`strategy.py` and `variant.json` files.
