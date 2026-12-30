# Protocol Intent — APEX daily-edge task

| Stage | Launch | Rank | Mature | Parent | Close | Units |
|---|---|---|---|---|---|---|
| canary | yes | no | no | no | no | 2 (2 instruments x last fold x 1m horizon) |
| complete | yes | yes | yes | yes | yes | 30 (2 instruments x 3 horizons x 5 folds) |

- Only `complete` evidence with `effort_ratio = coverage_ratio = 1.0` and a clean
  protocol-integrity check counts as mature, parent-eligible and close-grade.
- `canary` exists only as a cheap wiring check and is retained as a non-parentable
  candidate signal.
- `beats_random_walk` is a task-owned truthy metric: `oos_net_edge_bps > 0`,
  `oos_n_trades >= 30`, `family_corrected_p <= 0.05` and integrity passed.
- The family correction uses N = 33, the number of registered APEX hypotheses in the
  07.01 registry (see APEX 07.02 research protocol).
