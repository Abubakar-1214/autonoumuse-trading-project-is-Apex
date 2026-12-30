---
title: 09.07 — Paper / Live Track Record
component: track_record
layer: 09
status: implemented
updated: 2026-12-29
---

# 09.07 — Paper / Live Track Record

## Kaam

Paper aur live trading ka **asli record** — fills, trades, closed trades, realized P&L,
equity, aur per-strategy performance — by mode, by strategy. Paper ka record live se
alag rehta hai (mode kabhi mix nahi hota), aur "live track record hai ya nahi?" ka seedha
jawab deta hai. Minimum sample se kam data par koi performance claim nahi:
`insufficient_sample`, metrics `null`. Yeh 08.09 mode gate aur 06/07 ke consumers ke liye
read-only evidence hai — yeh khud promotion ka faisla nahi karta.

Aaj ka seedha jawab: **`no_track_record`** — 0 fills, 0 trades, 0 closed trades; live 0.

## Research basis

| Baat | Kahan se |
|---|---|
| Memory / performance honestly measure karna; outcome-based record pre-trade snapshot se alag | `../../../notion_research/layer09.md` §1, §9 |
| Performance attribution: P&L ko strategy/currency/factor/regime/timing/cost/risk mein break karna | `../../../notion_research/layer09.md` §9 |
| Fills + execution quality grades (slippage, latency, fees) | `../../08_risk_execution/05_fill_tracking/CONTEXT.md` |
| Trade lifecycle records (`state`, `trades/<trade_id>.json`, P&L, invalidation) | `../../08_risk_execution/06_trade_lifecycle/CONTEXT.md` |
| Account snapshot + reconciliation | `../../08_risk_execution/07_position_reconciliation/CONTEXT.md` |
| Mode state (`paper` / `micro_live` / `live`) | `../../08_risk_execution/09_mode_gate/CONTEXT.md` |
| Audit ledger (append-only event trail) | `../../08_risk_execution/10_audit/CONTEXT.md` |
| Live promotion ko track record chahiye | `../../08_risk_execution/09_mode_gate/CONTEXT.md` |
| Strategy library / decisions | `../../07_strategy/04_strategy_library/CONTEXT.md`; `../../07_strategy/10_decision_gate/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-29)

| Cheez | Halat | Track record mein |
|---|---|---|
| Fills (08.05) | **Nahi** — `fills/` folder absent (0 fills) | `fills: 0` (har mode) |
| Trades (08.06) | **Nahi** — `trades/` folder absent (0 trades) | `trades: 0`, `closed_trades: 0` |
| Lifecycle state (08.06) | **Nahi** — `state/` folder absent | `open_positions: 0` |
| Orders / routing (08.04) | **Nahi** — 0 orders sent | koi fill/trade event nahi |
| Decision gate (07.10) | **Maujood** — EURUSD / XAUUSD 2026-12-24: `no_trade`, `intents: []` | 2 decision records, 0 intent |
| Account snapshot (08.07) | **Maujood** — `../../08_risk_execution/07_position_reconciliation/recon/account/2026-12-29.json` (trial, equity 5,826,362.00 USD, balance 5,826,362.00, positions 0) | 1 equity point; drawdown / peak `null` (≥ 2 points chahiye) |
| Mode (08.09) | **Maujood** — `paper`, `live_allowed: false` | record `mode: paper`; live counters 0 |
| Kill switch (08.08) | **Maujood** — `clear` | koi interruption nahi |
| Audit ledger (08.10) | **Maujood** — `../../08_risk_execution/10_audit/audit/2026-12.jsonl` (2 `intent_seen`, 1 `mode_change`, 2 `reconciliation`; 0 fill / trade events) | audit counts |
| Strategy library (07.04) | **Khali** — 0 specs, `library_state: empty` | `by_strategy: []` |
| Replays (09.03) | **Maujood** — 2 hypothesis replays (hamesha `hypothesis:*`, koi library strategy replay nahi) | comparison `unavailable` |
| Live track record | **Nahi** — 0 live fills, 0 live trades, 0 closed live trades | status `no_track_record`, `live_track_record: false` |
| Cost model (07.06) | **Maujood** | is record mein use nahi (09.08 ka kaam) |

Aaj ka expected jawab: **`no_track_record`** — 0 fills, 0 trades, 0 closed trades, 0
realized P&L; live 0; `live_trades_completed.total: 0`; equity ka ek point
(5,826,362.00 USD) — drawdown/return claim nahi. Numbers invent nahi hote.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Fills (08.05) | `../../08_risk_execution/05_fill_tracking/fills/<date>.jsonl` | primary |
| Trade records (08.06) | `../../08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json` | primary |
| Lifecycle states (08.06) | `../../08_risk_execution/06_trade_lifecycle/state/<order_id>.json` | open positions |
| Account snapshot (08.07) | `../../08_risk_execution/07_position_reconciliation/recon/account/<date>.json` | equity point |
| Mode state (08.09) | `../../08_risk_execution/09_mode_gate/state/mode.json` | mode split |
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | event trail |
| Decision gate (07.10) | `../../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` | decision count |
| Strategy library (07.04) | `../../07_strategy/04_strategy_library/library/index.json` | per-strategy grouping |
| Replay (09.03) | `../03_backtest_replay/replays/<replay_id>.json` | backtest vs live comparison |
| Existing track record | `track_record/<date>.json` | idempotent resume |

## Does

- **Day record** (`apex.trackrecord.day/v1`): `as_of`, `available`, `status`
  (`no_track_record` / `insufficient_sample` / `reporting`), `mode` (08.09 ka current
  mode, as_of se pin), `counts` (`fills`, `trades`, `closed_trades`, `open_trades` — har
  ek `{paper, micro_live, live}` dict — aur `by_mode` breakdown), `realized_pnl` (`null`
  jab koi closed trade nahi; warna per-mode `{gross, net, fees_total, currency,
  closed_trades, available, reason}`), `equity` (`{value, currency, basis, points,
  as_of, peak_equity, drawdown_pct, available, reason}`), `open_positions` (per mode),
  `live_trades_completed` (`{micro_live, live, total}` — 08.09 counter ka read-only
  input), `live_track_record` (bool), `by_strategy[]`, `backtest_comparison`,
  `decisions`, `audit`, `data_quality`, `mode_state`, `reason`, `spec`, `limits`.
- **Strategy record** (`apex.trackrecord.strategy/v1`): `strategy_id`, `mode`, `as_of`,
  `n_trades` (closed trades), `open_trades`, `net_edge_bps` (mean per-trade net P&L over
  entry notional × 10000), `hit_rate` (share of closed trades with net > 0),
  `max_drawdown_bps` (peak-to-trough of the cumulative net-bps curve), `avg_slippage_bps`
  (mean entry-fill slippage from 08.05 fills linked by `fill_id`), `sample_ok`
  (`n_trades >= min_trades`), `status` (`reporting` / `insufficient_sample` /
  `no_history`), `metrics_reason`, `min_trades`, `evidence` (`trade_ids`, `fill_ids`,
  `notional`, `first_closed_at`, `last_closed_at`, `backtest_comparison`).
- **Index** (`apex.trackrecord.index/v1`, `index.json`): `as_of`, `mode`, `counts`
  (days, statuses, strategies), `latest` (latest day summary), `live_track_record`,
  `strategies[]`, `records[]`.
- **Mode separation:** har record ka `mode`; paper / micro_live / live counters alag
  dicts mein; koi combined total nahi; live counters live-only. Invalid/missing mode ko
  kisi mode mein nahi ginate (`data_quality` mein flag).
- **Minimum sample:** `min_trades` (default 30) se kam closed trades → `insufficient_sample`
  aur charon performance metrics `null` (`metrics_reason: "insufficient_sample"`).
- **Live trade counter:** `live_trades_completed` read-only evidence for 08.09.
- **Comparison:** strategy ka `sample_ok` ho aur 09.03 ka same-`strategy_id` completed
  replay `as_of <= track as_of` maujood ho to `delta_bps = live − replay`; warna
  `available: false` + reason.
- **Point-in-time:** fills `deal_time <= as_of`, trades `opened_at <= as_of` aur closed
  sirf jab `closed_at <= as_of` (warna open), snapshots/decisions/audit/replays/state
  sab `as_of` se slice; future records ignore hote hain.
- **No action:** yeh component koi gate, promotion, limit ya library badal nahi sakta;
  sirf record deta hai.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.trackrecord.day/v1` | `as_of`, `available`, `status`, `mode`, `counts`, `realized_pnl`, `equity`, `open_positions`, `by_strategy`, `live_trades_completed`, `live_track_record`, `backtest_comparison`, `decisions`, `audit`, `data_quality`, `mode_state`, `reason`, `spec`, `limits` | `track_record/<date>.json` |
| `apex.trackrecord.strategy/v1` | `strategy_id`, `mode`, `as_of`, `n_trades`, `open_trades`, `net_edge_bps`, `hit_rate`, `max_drawdown_bps`, `avg_slippage_bps`, `sample_ok`, `status`, `metrics_reason`, `min_trades`, `evidence`, `spec`, `limits` | `strategies/<strategy_id>.<mode>.json` |
| `apex.trackrecord.index/v1` | `as_of`, `mode`, `counts`, `latest`, `live_track_record`, `strategies`, `records`, `spec`, `limits` | `index.json` |

`NULLABLE_BY_SCHEMA`: day record ka `mode`, `realized_pnl`; strategy record ke charon
metrics (`net_edge_bps`, `hit_rate`, `max_drawdown_bps`, `avg_slippage_bps`) aur
`metrics_reason`; index ka `mode`, `latest`.

Status enum (day): `no_track_record` (0 fills + 0 trades, `available: false`) |
`insufficient_sample` (activity hai magar koi mode `min_trades` tak closed nahi) |
`reporting` (kam se kam ek mode `min_trades` tak pahuncha).
Strategy status enum: `reporting` | `insufficient_sample` | `no_history`.

**Writes:** `track_record/<date>.json`, `strategies/<strategy_id>.<mode>.json` (jab
trade ho ya library spec ho), `index.json`. Same input → same record; dobara likhne par
duplicate skip. Strategy file ka path mode include karta hai taake paper aur live kabhi
ek file mein mix na hon.

## Logic design (step-by-step)

1. **Slice date** — `as_of` (default: on-disk data ka latest date ≤ today). Har reader
   is date par slice karta hai: `deal_time`, `opened_at`, `closed_at`, account snapshot
   date, mode state `as_of`, audit `ts`, decision date, replay `as_of`, lifecycle state
   `as_of`. Future record ignore, clamp nahi.
2. **Fill load** — `fills/*.jsonl` ki har line parse; `fill_id` aur `deal_time` zaroori
   (invalid line `data_quality.fill_problems` mein, silently drop nahi). `deal_entry`
   (`in`/`out`), `mode`, `slippage_bps` normalise.
3. **Trade load** — `trades/*.json`; `opened_at <= as_of` wale trades. `closed_by_as_of`
   sirf jab `closed_at` ho aur `closed_at <= as_of`; warna trade as_of par open. State
   at `as_of` = terminal state agar closed_by_as_of, warna open state.
4. **Lifecycle states** — `state/*.json` (jinka `trade` maujood aur state open ho, aur
   record ka `as_of <= as_of`) se open positions union by `trade_id`.
5. **Counts** — fills / trades / closed / open, har ek per mode dict; invalid mode
   `data_quality` mein flag, kisi mode mein nahi.
6. **Realized P&L** — closed trades se per mode: `gross = Σ pnl.gross`, `fees_total`,
   `net = Σ pnl.net` (missing ho to `null`, zero nahi), currency; koi closed trade nahi →
   `realized_pnl: null`.
7. **Equity** — `recon/account/*.json` (date ≤ as_of) series; latest equity value;
   `points`; ≥ 2 points par peak + drawdown %, warna dono `null` + reason; koi snapshot
   nahi → `available: false`.
8. **Per-strategy** — closed trades ko `(strategy_id, mode)` par group (`strategy_id`
   null → `unassigned`); closed `closed_at` order par per-trade net bps = `net / (entry
   price × closed lots × contract size) × 10000`; metrics sirf jab `n_trades >=
   min_trades`, warna `null` + `metrics_reason`; entry fills linked by `fill_id` se
   `avg_slippage_bps`; library specs jinka koi trade nahi → `no_history` record.
9. **Live counter** — `live_trades_completed = {micro_live, live, total}` closed live
   trades se; `live_track_record = total > 0`.
10. **Comparison** — `sample_ok` strategy ke liye same `strategy_id` ka completed replay
    (`as_of <= track as_of`, latest) → `delta_bps = live_net_edge_bps − replay_net_edge_bps`;
    warna `available: false` + reason.
11. **Status** — 0 fills + 0 trades → `no_track_record`, `available: false`; warna koi
    mode `min_trades` tak closed nahi → `insufficient_sample`; warna `reporting`.
12. **Write** — day record, strategy records, index (files se derive, no wall clock);
    same content → duplicate skip.

**Look-ahead kyun nahi:** har input apni event/record date par slice hota hai; koi wall
clock nahi; future-dated fill/trade/snapshot/replay ignore hota hai (tests pin karte hain).

## Check

- 0 fills, 0 trades → `no_track_record`, `realized_pnl: null`, `available: false`
- Paper aur live count kabhi mix nahi (alag dicts, alag strategy files)
- `n_trades < 30` → `insufficient_sample`, charon metrics `null`
- 1 equity point → drawdown/peak `null`; ≥ 2 points → computed
- Future-dated fill/trade/replay as_of se pehle ke record ko nahi badalta
- Aaj: `no_track_record`; equity 1 point (5,826,362.00 USD); 0 live trades
- links aur paths checks clean

```
python -m unittest tests.test_track_record
python _tools/run_track_record.py --date 2026-12-29
python -I _tools/links.py
python -I _tools/paths.py
```

## Failure modes

| Kya | Rok |
|---|---|
| Paper ko live track record samjha jaye | `mode` per record; alag per-mode dicts; `live_trades_completed` sirf live modes |
| Chhote sample se "profitable" claim | `n_trades >= min_trades` tab hi metrics; warna `insufficient_sample` + `null` |
| Missing fills ko 0 P&L "profit" samajhna | status `no_track_record`, `realized_pnl: null`; missing pnl → `null` + reason |
| Equity ek point se drawdown claim | `points < 2` → peak/drawdown `null` |
| Look-ahead (baad ka fill/trade/snapshot) | Har reader `as_of` par slice; future records ignore |
| Invalid mode chupke se kisi bucket mein | Kisi mode mein nahi; `data_quality` mein flag |
| Track record khud promotion kar de | Sirf record; promotion 08.09 / insaan ke paas |

## Code

| File | Kaam |
|---|---|
| `track_record.py` | `TrackRecordSpec`, loaders (`load_fills`, `load_trades`, `load_lifecycle_states`, `load_account_snapshots`, `load_mode_state`, `load_audit_counts`, `load_decisions`, `load_replays`, `load_library`), `equity_block`, `realized_pnl_block`, `build_strategy_records`, `compare_backtest`, `build_day_record`, `build_index`, `write_track_record`, `default_as_of` |
| `../../_tools/run_track_record.py` | CLI: `--date`, `--min-trades`, `--out`, `--dry-run` |
| `../../tests/test_track_record.py` | unit + run tool + real-capture tests |

## Evidence — 2026-12-29 run

```
$ python _tools/run_track_record.py --date 2026-12-29
track record | as_of 2026-12-29 | min_trades=30 | mode=paper (from 08.09)
status: no_track_record | available=False
  fills: paper 0 | micro_live 0 | live 0
  trades: paper 0 | micro_live 0 | live 0
  closed: paper 0 | micro_live 0 | live 0
  open positions: paper 0 | micro_live 0 | live 0
  realized_pnl: null (no closed trades)
  equity: value=5826362.0 USD | points=1 | peak=None | drawdown_pct=None | reason=need_at_least_2_equity_points
  live_trades_completed: micro_live 0 | live 0 | total 0 | live_track_record=False
  strategies: 0
  backtest_comparison: unavailable (no_strategy_history)
  decisions: 2 record(s) | intents=0 | by_decision={'no_trade': 2}
  audit: 5 event(s) | fill_events=0 | trade_events=0
  reason: no track record through 2026-12-29: 0 fills and 0 trades across paper / micro_live / live — no number invented
wrote: 2026-12-29.json (written) | strategies 0 | index.json (written)
# dobara chalane par: duplicate skipped (same input -> same record)

$ python -m unittest tests.test_track_record
Ran 50 tests — OK

$ python -I _tools/links.py
checked 593 links across 131 files
all links resolve

$ python -I _tools/paths.py
no missing paths in implemented/approved files
```

Do baatein is output se seedha nikalti hain.

**Pehli: aaj ka sach `no_track_record` hai.** 0 fills, 0 trades, 0 closed trades —
`realized_pnl: null`. Account snapshot ka ek hi point hai (5,826,362.00 USD) — is liye
peak/drawdown `null` (`need_at_least_2_equity_points`); koi return/drawdown claim nahi.
Mode `paper` hai (08.09 se), `live_allowed: false`, `live_trades_completed.total: 0`.

**Doosri: pipeline taiyaar hai, numbers invent nahi karta.** Synthetic fixture par 3
closed paper trades + `min_trades=3` → `reporting`: net edge +6.6667 bps, hit 0.6667,
max drawdown 20.0 bps, avg slippage 5.0 bps (entry fills se); wahi 3 trades default
`min_trades=30` par → `insufficient_sample` aur charon metrics `null`. Paper aur live
alag counts aur alag `strategies/<strategy_id>.<mode>.json` files mein rehte hain;
future-dated fill/trade/snapshot/replay/mode state `as_of` se pehle ke record ko nahi
badalte (50 tests).

## Status

`implemented` — `apex.trackrecord.day/v1` + `apex.trackrecord.strategy/v1` +
`apex.trackrecord.index/v1` registered in `_shared/records.py`, code +
`_tools/run_track_record.py` + 50 tests + real record (`track_record/2026-12-29.json`:
`no_track_record`, 0 fills, 0 trades, 0 live, equity 1 point 5,826,362.00 USD, drawdown
null; `index.json`: 1 day, 0 strategies; `strategies/` empty). Order: 6/10 in the
layer's implementation order (01 → 03 → 02 → 09 → 10 → 07 → …).
