# Praxist Run Report: run_2026-12-26_07-32-28-546255_apex-edge

- Generated at: `2026-12-26T07:55:52Z`
- Trigger: `first_credible_baseline_beat`
- Generation context: `0`
- Report kind: `frontier_lineage_health`
- Run directory: `/mnt/e/Desktop/autnoumuse trading/praxist/apex-edge/experiments/run_2026-12-26_07-32-28-546255_apex-edge`

## A. Strongest Variants And Pareto Front

### Clean Frontier / Pareto Entries

| Rank | Variant | Gen | Lane | Metric | Value | Stage | Principle / Evidence |
| --- | --- | ---: | --- | --- | ---: | --- | --- |
| 1 | `gen0_peer1_vol_scal_mom_001` | 0 | incubator | `oos_net_edge_bps` | -33.9849 | complete | No principle summary declared. |

### Mature Dimension Winners

| Metric | Direction | Best Variant | Gen | Value | Baseline Relation | Promotion | Evidence | Source |
| --- | --- | --- | ---: | ---: | --- | --- | --- | --- |
| `lookahead_violations` | minimize | `gen0_peer1_vol_scal_mom_001` | ? | 0 | baseline unknown | eligible | result summary / complete | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/complete/evaluation_summary.json |
| `cells_positive_after_cost` | maximize | `gen0_peer1_vol_scal_mom_001` | ? | 3 | baseline unknown | eligible | result summary / complete | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/complete/evaluation_summary.json |
| `family_corrected_p` | minimize | `gen0_peer1_vol_scal_mom_001` | ? | 1 | ties baseline 1 | eligible | result summary / complete | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/complete/evaluation_summary.json |
| `max_cell_drawdown_bps` | minimize | `gen0_peer1_vol_scal_mom_001` | ? | 199574 | baseline unknown | eligible | result summary / complete | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/complete/evaluation_summary.json |
| `oos_hit_rate_net` | maximize | `gen0_peer1_vol_scal_mom_001` | ? | 0.476767 | baseline unknown | eligible | result summary / complete | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/complete/evaluation_summary.json |
| `oos_n_trades` | maximize | `gen0_peer1_vol_scal_mom_001` | ? | 4627 | beats baseline 4183 | eligible | result summary / complete | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/complete/evaluation_summary.json |
| `oos_net_edge_bps` | maximize | `gen0_peer1_vol_scal_mom_001` | ? | -33.9849 | worse than baseline -14.8828 | eligible | result summary / complete | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/complete/evaluation_summary.json |
| `worst_cell_net_edge_bps` | maximize | `gen0_peer1_vol_scal_mom_001` | ? | -379.105 | worse than baseline -46.3235 | eligible | result summary / complete | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/complete/evaluation_summary.json |

### Strong Signals Requiring Validation

These measurements remain visible but are not presented as mature evidence.

| Metric | Direction | Best Signal | Gen | Value | Evidence | Blocker / Status | Source |
| --- | --- | --- | ---: | ---: | --- | --- | --- |
| `lookahead_violations` | minimize | `gen0_peer1_vol_scal_mom_001` | ? | 0 | result summary / canary | promotion_eligible=false | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/canary/evaluation_summary.json |
| `cells_positive_after_cost` | maximize | `gen0_peer1_vol_scal_mom_001` | ? | 3 | shared finding / unknown | required_ratio_not_computable | shared_finding |
| `family_corrected_p` | minimize | `gen0_peer1_vol_scal_mom_001` | ? | 1 | result summary / canary | promotion_eligible=false | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/canary/evaluation_summary.json |
| `max_cell_drawdown_bps` | minimize | `gen0_peer1_vol_scal_mom_001` | ? | 15493 | result summary / canary | promotion_eligible=false | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/canary/evaluation_summary.json |
| `oos_hit_rate_net` | maximize | `gen0_peer1_vol_scal_mom_001` | ? | 0.670918 | result summary / canary | promotion_eligible=false | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/canary/evaluation_summary.json |
| `oos_n_trades` | maximize | `gen0_peer1_vol_scal_mom_001` | ? | 4627 | shared finding / unknown | required_ratio_not_computable | shared_finding |
| `oos_net_edge_bps` | maximize | `gen0_peer1_vol_scal_mom_001` | ? | 108.736 | result summary / canary | promotion_eligible=false | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/canary/evaluation_summary.json |
| `worst_cell_net_edge_bps` | maximize | `gen0_peer1_vol_scal_mom_001` | ? | 16.3015 | result summary / canary | promotion_eligible=false | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/canary/evaluation_summary.json |

Comparative claims and charts were omitted for metrics with unknown or conflicting direction: `scored_complete_score`, `n_hard_constraint_violations`, `oos_mean_cost_bps`, `best_cell_raw_p`, `cells_second_half_positive`, `cells_traded`, `coverage_ratio`, `effort_ratio`, `eurusd_net_edge_bps`, `evaluation_units_completed`, `evaluation_units_required`, `evidence_maturity_rank`, `h21_net_edge_bps`, `h5_net_edge_bps`, `h63_net_edge_bps`, `invalid_position_entries` and others.

## B. Strong-Variant Evolution And Lineage

| Variant | Gen | Parent | Result Source | Parent Usage | Effective Config | Development Note |
| --- | ---: | --- | --- | --- | --- | --- |
| `gen0_peer1_vol_scal_mom_001` | 0 | not declared | results/gen_0/gen0_peer1/gen0_peer1_vol_scal_mom_001/complete/evaluation_summary.json | not declared | complete (6c919eb1da47) | No principle summary declared. |

## Visual Companion

- PDF report with charts: `/mnt/e/Desktop/autnoumuse trading/praxist/apex-edge/docs/praxist_reports/20261226_075552_run_2026-12-26_07-32-28-546255_apex-edge_first_credible_baseline_beat_gen0.pdf`
- Chart: Single-metric winners by task dimension

## C. Run Health And Evidence State

- Status: `unknown`, exit condition: `in_progress`.
- Generation progress: `0` / `2`.
- Structured findings visible: `3`.
- No explicit run-summary warnings were found.
- Validation candidates retained for follow-up: `2` (partial/scout/repair/late signals are preserved separately from clean frontier truth).
- Latest generation boundary: `gen_0` status `committed`.

## Report Semantics

This Markdown report is a derived human-readable view. Canonical facts remain in frontier, findings, result summaries, Gems state, and generation boundary artifacts. Do not hand-edit this report to change run truth.
A companion PDF is written next to this Markdown file at `/mnt/e/Desktop/autnoumuse trading/praxist/apex-edge/docs/praxist_reports/20261226_075552_run_2026-12-26_07-32-28-546255_apex-edge_first_credible_baseline_beat_gen0.pdf`.
