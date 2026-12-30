---
title: 09.04 — Concept Drift Detection
component: drift_detection
layer: 09
status: implemented
updated: 2026-12-30
---

# 09.04 — Concept Drift Detection

## Kaam

Live data aur model errors mein **distribution / relationship change** detect karna:
feature distributions, residuals, calibration, market regimes aur execution metrics.
Jawab: "kya market ka behaviour badal gaya hai, kya model ki ghaltiyan badal rahi hain,
aur kaunsa component affect hua?" — alert record ke saath. Jhoothi ya jaldi alert se
bachne ke liye multiple detectors + escalation thresholds, aur history na ho to alert
nahi — `insufficient_history`. **Advisory only:** yeh layer koi model, strategy,
threshold ya live behaviour nahi badalti; action sirf `notify` / `review_retraining` hai.

## Research basis

| Baat | Kahan se |
|---|---|
| Online monitoring / concept drift: feature distributions, residuals, calibration, regimes, execution metrics → drift alerts + affected components; multiple detectors + escalation thresholds; measure: detection delay + false alarm rate | `../../../notion_research/layer09.md` §3 |
| Regime (trend/range × vol) aur transitions | `../../06_forecasting/02_market_regime/CONTEXT.md` |
| Change-point detection | `../../06_forecasting/03_change_point/CONTEXT.md` |
| Calibration aur skill vs random walk | `../../06_forecasting/09_calibration/CONTEXT.md` |
| Execution quality grades (slippage vs model) | `../../08_risk_execution/05_fill_tracking/CONTEXT.md` |
| Cross-asset beta / correlation stability | `../../04_rates/07_cross_asset/CONTEXT.md` |
| Quality verdicts (data badalna bhi drift signal) | `../../01_integrity/02_quality_validation/CONTEXT.md` |
| Abstention / uncertainty threshold | `../../06_forecasting/10_abstention/CONTEXT.md` |
| PSI (population stability index) / two-sample KS — standard distribution-drift measures | Population stability index; Kolmogorov–Smirnov two-sample test (stdlib implementation) |
| Record envelope — har record apna schema batata hai | `../../_shared/contracts/record-envelope.md` |

## Research — jo data sach mein maujood hai (2026-12-30 run)

| Cheez | Halat | Drift mein |
|---|---|---|
| Daily bars | **Maujood** — EURUSD 1500 bars (`mt5_eurusd_d1_long.json`), XAUUSD 1500 bars (`mt5_xauusd_d1.json`) through 2026-12-18 | `distribution_shift` evaluated: baseline 500 bars vs recent 250 bars, PSI + KS per feature |
| Calibration snapshots (06.09) | **Ek snapshot per instrument** — `2026-12-20.json` (1500 obs) | 1 point → `insufficient_history` |
| Regime records (06.02) | **Ek record per instrument** — `2026-12-20.json`, history 20 labels (2026-11-26 → 2026-12-18) | 21 labels < 30 → `insufficient_history` |
| Cross-asset dependency (04.07) | **Ek record** — EURUSD `2026-12-19.json`; XAUUSD none | 1 snapshot → `insufficient_history` |
| Execution grades (08.05) / fills | **Nahi** — 0 fills, `grades/` folder nahi | `execution_drift` → `unavailable` |
| Decision gate (07.10) | **2 records** — `no_trade`, `intents: []` | 0 residual observations → `insufficient_history` |
| Live feature snapshots series | **Nahi** | `distribution_shift` bar features par chalta hai; live snapshot series aane par bhi wahi detector |
| Drift history | **Khali** shuru (pehla run), ab append hota hai | `history_points` strictly pichhli dates ginta hai |

Aaj ka real jawab (2026-12-30): **distribution_shift breach dono instruments par** —
EURUSD PSI 0.2836 (log_tick_volume) → ek breach, value < 2× threshold → `watch`
(`notify`); XAUUSD PSI 0.9766 → value ≥ 2× threshold → `drift` (`alert`,
`review_retraining`). Baqi detectors honest:
calibration/regime/relationship/error `insufficient_history`, execution `unavailable`.
Overall status `drift`, **2 advisory alerts**, koi model ya threshold nahi badla.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Daily bars | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` | feature distribution |
| Calibration (06.09) | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` | calibration drift |
| Regime (06.02) | `../../06_forecasting/02_market_regime/regime/<pair>/<date>.json` | regime shift |
| Change-point (06.03) | `../../06_forecasting/03_change_point/changepoint/<pair>/<date>.json` | structural break (context; detector reads regime history) |
| Cross-asset dependency (04.07) | `../../04_rates/07_cross_asset/dependency/<pair>/<date>.json` | relationship drift |
| Execution grades (08.05) | `../../08_risk_execution/05_fill_tracking/grades/<date>.json` | execution drift |
| Fills (08.05) | `../../08_risk_execution/05_fill_tracking/fills/<date>.jsonl` | fill count when grades absent |
| Decision gate (07.10) | `../../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` | error/residual series |
| Drift history | `drift/history.jsonl` | prior history count |
| explicit series feed | `--series <json>` | haan — calibration / regime / relationship / execution / error series |

## Does

- **Six deterministic detectors** (pure Python, stdlib only):
  - `distribution_shift` — daily bar features (`log_return`, `range_pct`, `log_tick_volume`)
    baseline window (500 bars) vs recent window (250 bars); 10-bin quantile PSI on the
    worst feature, two-sample KS stat + asymptotic p in the detail; threshold 0.25.
  - `calibration_drift` — earliest vs latest 06.09 calibration snapshot: max |Δ calibration_error|
    (threshold 0.05) and max |Δ coverage80| (threshold 0.10).
  - `regime_shift` — regime label PSI of the recent window vs baseline over the regime
    history (min 30 labels; recent 10), plus change frequency in the detail; threshold 0.25.
  - `relationship_drift` — earliest vs latest 04.07 snapshot: max |Δ driver correlation|
    (threshold 0.30).
  - `execution_drift` — latest 08.05 `cost_vs_model.excess_bps` for the instrument:
    |excess bps| (threshold 2.0).
  - `error_drift` — recent half vs baseline half mean absolute residual relative change
    (min 20 observations; threshold 0.5).
- **Escalation:** ek detector breach = `watch`; do ya zyada breaches ya koi value
  ≥ 2× threshold = `drift`; koi evaluated detector nahi (data short) = `insufficient_history`;
  kuch bhi available nahi = `unavailable`. Alert sirf `watch` / `drift` par.
- **Drift report** (`apex.drift.report/v1`): `report_id`, `as_of`, `available`, `status`,
  `instruments` (per instrument: `status`, `alert_level`, `detectors[]`, `affected_components`,
  `history_points`, `escalation`, `reason`), flat `detectors[]` summary,
  `affected_components`, `history_points`, `reason`, `spec`, `limits`.
- **Alert record** (`apex.drift.alert/v1`): `alert_id`, `as_of`, `instrument`, `level`
  (`watch` / `alert`), `detectors` (breached names), `detector_values`, `affected_components`,
  `action` (`notify` / `review_retraining`), `advisory: true`, `basis` (report id),
  `detector`, `severity`, `detail`, `reason`, `spec`, `limits`.
- **History entry** (`apex.drift.history/v1`): `entry_id`, `as_of`, `instrument`, `status`,
  `alert_level`, compact `detectors`, `report_id`, `spec` — `drift/history.jsonl` append-only.
- **Fail-closed:** `min_observations` se kam → `insufficient_history`, value `null`,
  alert nahi. Missing source → `unavailable`.
- **Point-in-time:** har reader `as_of` par slice karta hai (bar time, snapshot date,
  series item date); future records ignore, clamp nahi.
- **Idempotent + deterministic:** same input → same `report_id`, `alert_id`, `entry_id`;
  duplicate report/alerts write skipped; same history entry skip.
- **`--series` feed** (optional): `{"instrument": "EURUSD", "series": {"calibration_drift":
  [{"date", "horizon", "calibration_error", "coverage80"}], "execution_drift":
  [{"date", "excess_bps"}], "error_drift": [{"date", "residual"}], "regime_shift":
  [{"date", "regime"}], "relationship_drift": [{"date", "driver", "correlation"}]}}`;
  feed items `date > as_of` ignore.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.drift.report/v1` | `report_id`, `as_of`, `available`, `status`, `instruments`, `detectors`, `affected_components`, `history_points`, `reason`, `spec`, `limits` | `drift/<date>.json` |
| `apex.drift.alert/v1` | `alert_id`, `as_of`, `instrument`, `level`, `detectors`, `affected_components`, `action`, `advisory`, `basis`, `spec`, `limits` | `alerts/<date>.jsonl` |
| `apex.drift.history/v1` | `entry_id`, `as_of`, `instrument`, `status`, `alert_level`, `detectors`, `report_id`, `spec` | `drift/history.jsonl` (append) |

`NULLABLE_BY_SCHEMA[DRIFT_HISTORY] = {"alert_level"}` (no breach → `null`).

**Writes:** `drift/<date>.json`, `alerts/<date>.jsonl` (sirf jab alert ho),
`drift/history.jsonl` (append). Default output dir `09_learning_eval/04_drift_detection`.

**Detector statuses:** `ok` · `breach` · `insufficient_history` · `unavailable`.
**Report statuses:** `ok` · `watch` · `drift` · `insufficient_history` · `unavailable`.
**Alert levels:** `watch` · `alert`.

### Detector thresholds (`DriftSpec`)

| Detector | Metric | Threshold | Min observations |
|---|---|---|---|
| `distribution_shift` | max PSI over bar features (KS in detail) | 0.25 (watch band 0.1) | 60 per window, 250 recent / 500 baseline bars |
| `calibration_drift` | max |Δ calibration_error| + max |Δ coverage80| | 0.05 / 0.10 | 2 snapshots |
| `regime_shift` | regime label PSI | 0.25 | 30 labels, recent 10 |
| `relationship_drift` | max |Δ correlation| | 0.30 | 2 snapshots, common driver |
| `execution_drift` | |excess_bps| vs 07.06 model | 2.0 bps | 1 graded date |
| `error_drift` | mean abs residual relative change | 0.5 | 20 observations |

Affected components per breached detector: distribution → `06.02_market_regime`,
`06.09_calibration`; calibration → `06.09_calibration`, `07.02_validation`; regime →
`06.02_market_regime`, `06.03_change_point`; relationship → `04.07_cross_asset`,
`06.09_calibration`; execution → `08.05_fill_tracking`, `07.06_cost_model`; error →
`06.09_calibration`, `07.10_decision_gate`.

## Logic design (step-by-step)

1. **Discover instruments** — daily bar fixtures (`mt5_<pair>_d1*.json`, longest wins)
   aur calibration folders; `--series` ka instrument bhi add.
2. **Read prior history** — `drift/history.jsonl` se strictly pichhli dates per instrument
   gino (`history_points`), current date se future count nahi.
3. **Load sliced inputs** — har loader `as_of` par filter karta hai:
   bars (time), calibration/regime/relationship snapshots (filename date + available),
   grades (filename date), fills (deal_time), decisions (filename / `as_of`).
4. **Run detectors** — har detector value + threshold + `n_observations` + `basis` +
   `detail`; data short → `insufficient_history` (value null), source absent → `unavailable`.
5. **Escalate** — `escalate()`: breached list, doubled list (value ≥ 2× threshold) →
   `watch` / `drift` / `ok` / `insufficient_history` / `unavailable`; affected components
   breached detectors se map.
6. **Report id** — `drift-<sha256(as_of | spec digest | per-instrument status + detector
   values)[:16]>`; deterministic.
7. **Alerts** — `watch` → `action: notify`, `drift` → `action: review_retraining`;
   `alert_id = drift-alert-<sha16(as_of|instrument|level|detectors|report_id)>`.
8. **History entry** — `entry_id = drift-h-<sha16(as_of|instrument|report_id)>`.
9. **Write** — report `drift/<date>.json` (identical → duplicate skipped); alerts
   `alerts/<date>.jsonl` (sirf jab alerts hon; identical → skipped); history append-only
   (same `entry_id` skipped).
10. **Report/exit codes** — 0 ok; 2 unusable input (bad `--date` / malformed `--series`)
    — kuch likha nahi.

**Look-ahead kyun nahi:** har series `as_of` par slice hoti hai; baseline window recent
window se pehle ka hai; snapshots ka earliest-vs-latest comparison dono `as_of` se pehle
ke records hain; feed items future-dated ignore; koi wall clock detector mein nahi.

## Check

```
python _tools/run_drift_detection.py --date 2026-12-30
python _tools/run_drift_detection.py --date 2026-12-30      # second run: duplicate skipped
python -m unittest tests.test_drift_detection
python -I _tools/links.py
python -I _tools/paths.py
```

- History kam → `insufficient_history`, 0 alerts, value null
- Multi-detector escalation: 1 breach = watch, 2 breaches ya ≥ 2× threshold = drift/alert
- Same input → same `report_id` / `alert_id` / `entry_id`; duplicate write skipped
- Aaj: distribution_shift breach EURUSD 0.2836 (watch) / XAUUSD 0.9766 (drift), 2 alerts
- Real capture: `drift/2026-12-30.json`, `alerts/2026-12-30.jsonl`, `drift/history.jsonl` (2 lines)

## Failure modes

| Kya | Rok |
|---|---|
| Jhoothi drift alert (chhoti window) | `min_observations` + multi-detector escalation (1 breach = watch, not alert) |
| Chhota sample drift samjha jaye | `min_observations` se kam → `insufficient_history`, value null, no alert |
| Missing source ko "stable" samajhna | absent source → `unavailable`, zeros nahi |
| Drift khud model badal de | sirf advisory alert (`notify` / `review_retraining`); change `06_retraining_queue` + insaan |
| History overwrite / duplicate | append-only `history.jsonl`, deterministic `entry_id`, skip |
| Future data leak | har loader `as_of` par slice; baseline window recent se pehle |
| Galat fixture (chhota `_d1` vs `_d1_long`) | `bars_fixture` sabse lambi bar file chunta hai |
| Feed malformed / bad date | exit 2, kuch likha nahi |

## Code

| File | Kaam |
|---|---|
| `drift_detection.py` | `DriftSpec`, `DriftError`, stats (`quantile`, `psi_continuous`, `psi_categorical`, `ks_two_sample`), loaders, 6 `detect_*` detectors, `escalate`, `validate_feed`, `evaluate_instrument`, `build_drift_report`, `write_drift`, `load_history`, `default_as_of` |
| `../../_tools/run_drift_detection.py` | CLI: `--date`, `--out`, `--series`, `--dry-run` |
| `../../tests/test_drift_detection.py` | 71 tests (schemas, stats, 6 detectors, escalation, point-in-time, feed, determinism, idempotent write, history, CLI, real capture) |
| `drift/2026-12-30.json` | real report (as_of 2026-12-30, status drift) |
| `alerts/2026-12-30.jsonl` | 2 advisory alerts |
| `drift/history.jsonl` | 2 history entries (EURUSD, XAUUSD) |

## Evidence — 2026-12-30 run

```
$ python _tools/run_drift_detection.py --date 2026-12-30
drift detection | as_of 2026-12-30 | status drift | available=True
  EURUSD: status watch | alert=watch | affected=06.02_market_regime, 06.09_calibration | history_points=0
    distribution_shift: breach | value=0.283636 | threshold=0.25 | n=750 — max PSI 0.283636 on log_tick_volume >= 0.25
    calibration_drift: insufficient_history | value=null | threshold=0.05 | n=1 — 1 calibration snapshot(s); need >= 2 (baseline + current)
    regime_shift: insufficient_history | value=null | threshold=0.25 | n=21 — 21 regime labels (< 30 required)
    relationship_drift: insufficient_history | value=null | threshold=0.3 | n=1 — 1 cross-asset snapshot(s); need >= 2 (baseline + current)
    execution_drift: unavailable | value=null | threshold=2.0 | n=0 — no fills / execution grades on or before as_of
    error_drift: insufficient_history | value=null | threshold=0.5 | n=0 — 0 residual observation(s) (< 20 required); 1 decision record(s), no realised outcome series
  XAUUSD: status drift | alert=alert | affected=06.02_market_regime, 06.09_calibration | history_points=0
    distribution_shift: breach | value=0.976631 | threshold=0.25 | n=750 — max PSI 0.976631 on log_tick_volume >= 0.25
    ... (calibration/regime/relationship/error insufficient_history, execution unavailable)
alerts: 2 (EURUSD=watch(notify), XAUUSD=alert(review_retraining))
wrote: drift/2026-12-30.json (written) | alerts 2 (written) | history +2 (skipped 0)

$ python _tools/run_drift_detection.py --date 2026-12-30   # second run
wrote: drift/2026-12-30.json (duplicate skipped) | alerts 2 (duplicate skipped) | history +0 (skipped 2)

$ python -m unittest tests.test_drift_detection
Ran 71 tests — OK
```

## Status

`implemented` — 3 schemas registered (`apex.drift.report/v1`, `apex.drift.alert/v1`,
`apex.drift.history/v1`), 6 detectors + escalation, code + run tool + 71 tests + real
2026-12-30 run: EURUSD `watch` (PSI 0.2836), XAUUSD `drift` (PSI 0.9766), 2 advisory
alerts, 2 history entries; calibration / regime / relationship / error `insufficient_history`,
execution `unavailable`. Order: 8/10.
