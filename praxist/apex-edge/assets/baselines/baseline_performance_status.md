# Baseline performance status

- Status: measured on 2026-12-25 in WSL Ubuntu (Python 3.12.3, stdlib only).
- Command: `python3 evaluations/edge_walkforward/run.py --variant-dir assets/reference_implementations/random_walk --mode complete --output-dir <dir>`
- Data: APEX fixtures `tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json`
  (1500 daily bars each, data through 2026-12-18), cost model
  `07_strategy/06_cost_model/cost/<inst>/2026-12-20.json`.
- Missing requirements: none.
