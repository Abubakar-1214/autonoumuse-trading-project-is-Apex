# Praxist Run Report: run_2026-12-29_10-41-35-366617_order-construction

- Generated at: `2026-12-29T10:46:55Z`
- Trigger: `first_credible_baseline_beat`
- Generation context: `0`
- Report kind: `frontier_lineage_health`
- Run directory: `/mnt/e/Desktop/autnoumuse trading/praxist/order-construction/experiments/run_2026-12-29_10-41-35-366617_order-construction`

## A. Strongest Variants And Pareto Front

### Clean Frontier / Pareto Entries

| Rank | Variant | Gen | Lane | Metric | Value | Stage | Principle / Evidence |
| --- | --- | ---: | --- | --- | ---: | --- | --- |
| 1 | `gen0_peer0` | 0 | confirmed | `rules_passed` | 18 | complete | No principle summary declared. |

### Mature Dimension Winners

| Metric | Direction | Best Variant | Gen | Value | Baseline Relation | Promotion | Evidence | Source |
| --- | --- | --- | ---: | ---: | --- | --- | --- | --- |
| `rule_score` | maximize | `gen0_peer0` | ? | 1 | beats baseline 0 | eligible | result summary / complete | results/gen_0/gen0_peer0/gen0_peer0/complete/evaluation_summary.json |
| `rules_passed` | maximize | `gen0_peer0` | ? | 18 | beats baseline 0 | eligible | result summary / complete | results/gen_0/gen0_peer0/gen0_peer0/complete/evaluation_summary.json |

Comparative claims and charts were omitted for metrics with unknown or conflicting direction: `scored_complete_score`, `n_hard_constraint_violations`, `checks_total`, `coverage_ratio`, `effort_ratio`, `evaluation_units_completed`, `evaluation_units_required`, `protocol_version`, `rules_total`, `schema_version`.

## B. Strong-Variant Evolution And Lineage

| Variant | Gen | Parent | Result Source | Parent Usage | Effective Config | Development Note |
| --- | ---: | --- | --- | --- | --- | --- |
| `gen0_peer0` | 0 | not declared | results/gen_0/gen0_peer0/gen0_peer0/complete/evaluation_summary.json | not declared | complete (813c5fc7d1d4) | No principle summary declared. |

## Visual Companion

- PDF report with charts: `/mnt/e/Desktop/autnoumuse trading/praxist/order-construction/docs/praxist_reports/20261229_104655_run_2026-12-29_10-41-35-366617_order-construction_first_credible_baseline_beat_gen0.pdf`
- Chart: Single-metric winners by task dimension

## C. Run Health And Evidence State

- Status: `unknown`, exit condition: `in_progress`.
- Generation progress: `0` / `1`.
- Structured findings visible: `1`.
- No explicit run-summary warnings were found.
- Latest generation boundary: `gen_0` status `committed`.

## Report Semantics

This Markdown report is a derived human-readable view. Canonical facts remain in frontier, findings, result summaries, Gems state, and generation boundary artifacts. Do not hand-edit this report to change run truth.
A companion PDF is written next to this Markdown file at `/mnt/e/Desktop/autnoumuse trading/praxist/order-construction/docs/praxist_reports/20261229_104655_run_2026-12-29_10-41-35-366617_order-construction_first_credible_baseline_beat_gen0.pdf`.
