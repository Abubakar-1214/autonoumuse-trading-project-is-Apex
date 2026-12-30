---
title: 09.05 — Model / Strategy Decay Monitor
component: decay_monitor
layer: 09
status: implemented
updated: 2026-12-30
---

# 09.05 — Model / Strategy Decay Monitor

## Kaam

Kisi library strategy ka **rolling net edge** waqt ke saath dekhna: kya uska
out-of-sample edge, hit rate, calibration error ya drawdown gir raha hai? Har
window (short / mid / long observations) ka net edge random-walk baseline se aur
pichhle window se compare hota hai, aur verdict banta hai: `stable`, `decaying`,
`insufficient_history`, `no_history`, ya `unavailable`. Day report ka apna status
hai — aaj **`no_strategies`** kyunki 07.04 library khali hai. Yeh sirf monitor
karta hai — retire, replace ya live behaviour nahi badalta. `decaying` par record
mein `06_retraining_queue` ke liye ek advisory pointer hota hai; koi queue file
nahi likhi jati.

## Research basis

| Baat | Kahan se |
|---|---|
| Continual learning / controlled adaptation: candidate vs champion improvement aur regression rate; unreviewed deployment nahi | `../../../notion_research/layer09.md` §4 |
| Anti-overfitting / validation: out-of-sample degradation, sealed holdout, temporal holdout | `../../../notion_research/layer09.md` §8 |
| Walk-forward validation verdicts (`validated` / `rejected` / `thin` / `unavailable`), `metrics.mean_net_pct`, `baselines.random_walk` | `../../07_strategy/02_research_protocol/CONTEXT.md` |
| Strategy library (active / suspended / retired) + index | `../../07_strategy/04_strategy_library/CONTEXT.md` |
| Calibration / skill vs random walk (`calibration_error`, Brier skill) | `../../06_forecasting/09_calibration/CONTEXT.md` |
| Fills + execution quality grades | `../../08_risk_execution/05_fill_tracking/CONTEXT.md` |
| Trade records + P&L | `../../08_risk_execution/06_trade_lifecycle/CONTEXT.md` |
| Track record (09.07) | `../07_track_record/CONTEXT.md` |
| Drift alerts (09.04) | `../04_drift_detection/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Decay mein |
|---|---|---|
| Strategy library (07.04) | **Khali** — 0 specs, `library_state: empty`, index `as_of` 2026-12-24 | monitor karne ke liye 0 strategies → **`no_strategies`** |
| Validation history (07.02) | **Ek snapshot** — 33 records over 1 date (`2026-12-20`), 33 hypotheses; 18 usable (rejected/thin), 15 unavailable | per-hypothesis series 1 point → `insufficient_history` (ya `no_history`) |
| Calibration (06.09) | **Ek snapshot** — 2 records (EURUSD, XAUUSD) over 1 date (`2026-12-20`) | calibration series 1 point → `insufficient_history` |
| Fills (08.05) / trades (08.06) | **Nahi** — 0 files, 0 closed trades | live basis khali |
| Track record (09.07) | **Nahi** — `2026-12-29` record `no_track_record` | live comparison n/a |
| Mode state (08.09) | **Maujood** — `paper`, `live_allowed: false`, as_of 2026-12-29 | live reads paper-only |
| Drift alerts (09.04) | **Nahi** — 0 alert files | decay signal nahi |
| Account snapshot (08.07) | **Maujood** — 1 equity point | equity history ka is component mein use nahi |

Aaj ka expected jawab: **`no_strategies`** — 0 strategies aur koi rolling series
nahi. Numbers invent nahi hote; ek snapshot se trend nahi nikalta.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Strategy library (07.04) | `../../07_strategy/04_strategy_library/library/index.json` + `library/<strategy_id>.json` | primary |
| Validation records (07.02) | `../../07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json` | history series |
| Calibration (06.09) | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` | calibration history |
| Trades (08.06) | `../../08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json` | live outcome |
| Fills (08.05) | `../../08_risk_execution/05_fill_tracking/fills/<date>.jsonl` | fact only |
| Track record (09.07) | `../07_track_record/track_record/<date>.json` | fact only |
| Drift alerts (09.04) | `../04_drift_detection/alerts/<date>.jsonl` | fact only |
| Mode state (08.09) | `../../08_risk_execution/09_mode_gate/state/mode.json` | mode split |
| Existing monitor | `monitors/<strategy_id>.json` | idempotent resume + history |

Har source `as_of` par slice hota hai — library spec ka `created_as_of` (state
`state_history` se), validation/calibration file ka date, trade ka `closed_at`,
mode state ka `as_of`, track record ka date. Future records ignore, clamp nahi.

## Does

- **Day report** (`apex.decay.report/v1`, `decay/<date>.json`): `as_of`, `available`,
  `status` (`no_strategies` / `decaying` / `stable` / `insufficient_history` /
  `no_history` / `unavailable`), `counts` (strategies, monitored, retired_skipped,
  handoff_items + per-status), `monitors[]` summary (strategy_id, instrument, state,
  status, basis, series_points, short net edge/delta, handoff), `signals[]` (only
  decaying monitors: `signal_id`, `as_of`, `strategy_id`, `instrument`, `horizon`,
  `triggered_by`, `net_edge_bps`, `baseline_net_edge_bps`, `delta_vs_baseline_bps`,
  `reason` — empty list when nothing decays), `sources` (library,
  validation_history, calibration_history, trades, fills, track_record, drift_alerts,
  mode facts), `handoff` (`target: 06_retraining_queue`, advisory items), `reason`,
  `spec`, `limits`.
- **Strategy monitor** (`apex.decay.monitor/v1`, `monitors/<strategy_id>.json`):
  `monitor_id`, `as_of`, `strategy_id`, `strategy_version`, `instrument`, `horizon`,
  `state`, `mode`, `basis` (`primary`: `live_trades` / `validation` / `calibration` /
  `none`, `series_points`, `period`, candidate counts), `status`, `windows`
  (short 20 / mid 60 / long 120), `metrics` per window (`net_edge_bps`, `hit_rate`,
  `calibration_error`, `max_drawdown_bps`, `baseline_net_edge_bps`,
  `delta_vs_baseline_bps`, `below_baseline`, `calibration_exceeded`, reason),
  `baseline` (random walk), `delta_vs_baseline` per window, `delta_vs_previous`
  (short window vs the one before), `decay_rule` (consecutive streaks, triggered_by),
  `series` (basis, points, period, rows), `evidence`, `handoff`, `history` (one row
  per as_of), `last_status`, `updated_as_of`, `reason`, `spec`, `limits`.
- **Basis choice:** live closed trades (08.06, current mode only) > validation
  history (hypotheses of the strategy; composite averages per date) > calibration
  history (instrument + horizon). Jo series sab se zyada observations rakhti hai
  woh jeet ti hai; tie par yahi priority. Jo source nahi — woh candidate count 0.
- **Validation observation:** `mean_net_pct × 100` = `net_edge_bps`,
  `hit_rate_net` = hit rate, that record's own `baselines.random_walk.mean_net_pct × 100`
  = baseline net edge; same-date 06.09 `calibration.calibration_error` (instrument ×
  horizon) attach hota hai agar maujood ho.
- **Live trade observation:** per-trade net bps = `pnl.net / (entry.price ×
  closed_lots × contract_size) × 10000`; hit = 1 agar net > 0; baseline 0 bps;
  missing pnl / notional wale trades exclude + `skipped.no_measure` count.
- **Decay rule:** `decaying` sirf jab `min_observations` (default 40 = do short
  windows) poore hon **aur** do consecutive short windows baseline se neeche hon
  (`delta_vs_baseline_bps < 0`) **ya** do consecutive short windows ka
  `calibration_error` threshold (default 0.05) se upar ho. Ek bura window decay
  nahi. `decaying` par `handoff = {target: 06_retraining_queue, kind:
  candidate_request, advisory: true, ...}` — sirf pointer, koi file retire/badalti
  nahi.
- **Minimum history:** observations < `max(min_observations, 2 × short)` →
  `insufficient_history` (metrics sirf utne windows ke liye jitna fit ho, baqi
  `null` + reason); koi observation nahi → `no_history`; metric null → `unavailable`.
- **Mode split:** live trades sirf 08.09 ke as_of mode se; mode state as_of ke baad
  ya missing ho to live basis read nahi hota (`mode: null`) — paper/live mix nahi.
- **No gate authority:** report read-only hai; strategy state / limit / library
  khud nahi badalti.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.decay.report/v1` | `as_of`, `available`, `status`, `counts`, `monitors`, `signals`, `sources`, `handoff`, `reason`, `spec`, `limits` | `decay/<date>.json` |
| `apex.decay.monitor/v1` | `monitor_id`, `as_of`, `strategy_id`, `strategy_version`, `instrument`, `horizon`, `state`, `mode`, `basis`, `status`, `windows`, `metrics`, `baseline`, `delta_vs_baseline`, `delta_vs_previous`, `decay_rule`, `series`, `evidence`, `handoff`, `history`, `last_status`, `updated_as_of`, `reason`, `spec`, `limits` | `monitors/<strategy_id>.json` |

`NULLABLE_BY_SCHEMA`: monitor ka `mode`, `handoff`, `strategy_version`.

Status enum (day): `no_strategies` | `decaying` | `stable` | `insufficient_history`
| `no_history` | `unavailable`.
Status enum (monitor): `stable` | `decaying` | `insufficient_history` | `no_history`
| `unavailable`.

**Writes:** `decay/<date>.json`, `monitors/<strategy_id>.json` (sirf jab strategy
exist kare). Same input → same record; dobara likhne par duplicate skip; monitor
`history` pichhle as_of rows rakhta hai (naya as_of append hota hai).

## Logic design (step-by-step)

1. **Slice date** — `as_of` (default: on-disk data ka latest date ≤ today). Har
   reader is date par slice karta hai.
2. **Load library** — `library/*.json` (skip index), `created_as_of <= as_of`;
   `state` ka as_of version `state_history` ke last entry (≤ as_of) se; `retired`
   strategies skip count mein.
3. **Load sources** — validation history (hypothesis → dated observations),
   calibration history (pair × horizon → calibration_error), trades (closed_at ≤
   as_of, current mode only), fills / drift alerts / track record / mode — facts.
4. **Series per strategy** — live trades observations; validation observations
   (hypothesis dates, composite → per-date mean, calibration error attach);
   calibration observations (instrument × horizon). Usable = koi metric non-null.
5. **Choose basis** — sab se zyada observations; tie par live > validation >
   calibration; koi nahi → `none`.
6. **Window metrics** — har window (20/60/120 last obs) ka mean net edge, hit
   rate, calibration error, peak-to-trough drawdown, baseline net edge, delta vs
   baseline; window poora na ho to `available: false`, metrics `null` + reason.
7. **Consecutive windows** — last short window aur us se pehle wala short window:
   dono baseline se neeche? dono calibration threshold se upar? streaks count.
8. **Status** — no obs → `no_history`; no usable metric → `unavailable`;
   `len < max(min_observations, 2 × short)` → `insufficient_history`; streak ≥ 2 →
   `decaying`; warna `stable`.
9. **Handoff** — `decaying` par advisory pointer `06_retraining_queue` ke liye
   record mein; day report `handoff.items` mein woh pointers; koi file nahi.
10. **Write** — day report, monitors (history merge), duplicate skip; day status:
    no monitors → `no_strategies`, warna decaying > stable > insufficient_history >
    no_history > unavailable.

**Look-ahead kyun nahi:** har loader apni date (`created_as_of`, file date,
`closed_at`, mode `as_of`, track record date) par slice karta hai; koi wall clock
nahi; future records ignore (tests pin karte hain).

## Check

- 0 strategies → day status `no_strategies`, 0 monitors, 0 claims
- strategy bina history → `no_history`; ek snapshot → `insufficient_history`
- `decaying` do consecutive short windows maangta hai; ek bura window `stable`
- `decaying` → `handoff.target == 06_retraining_queue`, advisory, koi file nahi;
  day report `signals[]` mein wahi decaying signal (`signal_id`, `triggered_by`,
  short edge vs baseline); no decay → `signals: []` (10.10 queue isi se question banata hai)
- future strategy/validation/calibration/trade ignore; mode split (paper vs live)
- write duplicate skip; monitor history across dates
- Aaj: `no_strategies`; sources: library 0 (empty), validation 33 over 1 date
  (2026-12-20), calibration 2 over 1 date, trades 0, fills 0, track record
  `no_track_record`, drift alerts 0

```
python -m unittest tests.test_decay_monitor
python _tools/run_decay_monitor.py --date 2026-12-29
python -I _tools/links.py
python -I _tools/paths.py
```

## Failure modes

| Kya | Rok |
|---|---|
| Ek bura window decay samjha jaye | 2 consecutive short windows + min observations |
| Missing history par claim | `no_history` / `insufficient_history`; metrics `null` |
| Chhote sample par trend | `min_observations` (default 40) se kam → `insufficient_history` |
| Monitor khud strategy retire kar de | sirf report; `decaying` par advisory pointer; action owner ke paas |
| Look-ahead series | `as_of` slice har source par; future ignore |
| Paper aur live trade mix | live trades sirf 08.09 ke as_of mode se |
| Missing pnl ko zero edge samajhna | trade exclude + `no_measure` count; missing metric `null` |
| Na-strategy day par monitor invent karna | library khali → `no_strategies`, 0 monitors |

## Code

| File | Kaam |
|---|---|
| `decay_monitor.py` | `DecaySpec`, loaders (`load_library`, `load_validation_history`, `load_calibration_history`, `load_mode`, `load_closed_trades`, fill/drift/track-record facts), series builders, `_window_stats`, `_metrics_by_window`, `_decay_check`, `build_monitor`, `build_decay`, `write_decay`, `default_as_of` |
| `../../_tools/run_decay_monitor.py` | CLI: `--date`, `--min-observations`, `--calibration-threshold`, `--out`, `--dry-run` |
| `../../tests/test_decay_monitor.py` | unit + run tool + real-capture tests (36 tests) |

## Evidence — 2026-12-29 run

```
$ python _tools/run_decay_monitor.py --date 2026-12-29
decay monitor | as_of 2026-12-29 | windows short=20 mid=60 long=120 | min_observations=40 | calibration_threshold=0.05
status: no_strategies | available=False
  strategies: 0 (monitored 0 | retired skipped 0 | stable 0 | decaying 0 | insufficient_history 0 | no_history 0 | unavailable 0)
  sources: library 0 spec(s) (empty) | validation 33 record(s) over 1 date(s) [2026-12-20] | calibration 2 record(s) over 1 date(s) [2026-12-20] | trades 0 | fills 0 | track_record no_track_record | drift alerts 0
  handoff: 0 item(s) -> 06_retraining_queue (advisory=True) | no decaying strategy monitor — no retraining handoff
  reason: no strategies in 07.04 library as of 2026-12-29: 0 specs (library_state=empty) — nothing to monitor; no decay claim
wrote: 2026-12-29.json (written) | monitors 0
# dobara chalane par: duplicate skipped

$ python -m unittest tests.test_decay_monitor
Ran 36 tests — OK
```

## Status

`implemented` — 36 tests pass; real run `no_strategies` (library 0 specs, 0
monitors, 0 handoff items), sources 33 validation records over 1 date, 2
calibration records over 1 date, 0 trades, 0 fills, track record
`no_track_record`; record `decay/2026-12-29.json` written; links aur paths clean.
