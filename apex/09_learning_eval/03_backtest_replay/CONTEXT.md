---
title: 09.03 — Walk-forward aur Simulation Backtest Replay
component: backtest_replay
layer: 09
status: implemented
updated: 2026-12-29
---

# 09.03 — Walk-forward aur Simulation Backtest Replay

## Kaam

Historical **point-in-time** data par kisi strategy spec ya hypothesis ko dobara chalana —
realistic fills, cost, slippage, latency aur financing ke saath — aur poora event log,
trades aur equity curve nikalna. Wahi walk-forward folds (purged) jo 07.02 use karta hai,
bas ab replay ek strategy spec par chalti hai aur **reproducible** hoti hai (same input +
same code → same record, digest ke saath). Synthetic / simulation scenarios saaf label
hote hain (`simulated: true`), real market dynamics ka darwaaza nahi.

Jawab jo yeh deta hai: "is strategy ko historical data par, us waqt jo pata tha usi par,
cost ke baad kya hota — aur kya main ise dobara reproduce kar sakta hoon?"

## Research basis

| Baat | Kahan se |
|---|---|
| Backtesting / historical replay: as-of data, strategy version, realistic fills, cost, latency, financing; trades, equity curve, full event log; failure: look-ahead, unrealistic fills, missing costs | `../../../notion_research/layer09.md` §7 |
| Simulation / synthetic scenario: hypothetical shocks, price paths, liquidity deterioration; empirical calibration + clearly labelled assumptions | `../../../notion_research/layer09.md` §6 |
| Validation aur anti-overfitting: walk-forward, purged validation, multiple-testing control, sealed holdout, baseline comparison | `../../../notion_research/layer09.md` §8 |
| Purged walk-forward folds + random-walk baseline + net-of-cost trade return | `../../07_strategy/02_research_protocol/CONTEXT.md`; `../../07_strategy/02_research_protocol/research_protocol.py` |
| Cost model: spread, slippage, carry, round-trip bps, min edge | `../../07_strategy/06_cost_model/CONTEXT.md` |
| Rule engine (`signal_at` online — sirf past bars) | `../../06_forecasting/04_trend_momentum/trend_momentum.py` |
| Point-in-time vintages ("us waqt kya pata tha") | `../../01_integrity/05_point_in_time/CONTEXT.md` |
| Spread state + market impact curves | `../../02_microstructure/05_spread_state/CONTEXT.md`; `../../02_microstructure/08_market_impact/CONTEXT.md` |
| Instrument intel (contract size, digits, point) | `../../01_integrity/07_instrument_intel/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-29)

| Cheez | Halat | Replay mein |
|---|---|---|
| Daily bars | **Maujood** — EURUSD 1500 bars (2022-03-02 → 2026-12-18), XAUUSD 1500 bars (2022-02-22 → 2026-12-18) | as-of bar series |
| Strategy specs (07.04) | **Khali** — 0 specs, `library_state: empty` | library replay → `no_strategies` (0 records) |
| Hypotheses (07.01) | **Maujood** — 33 (26 proposed, 2 rejected, 5 blocked, 0 validated) | hypothesis-level replay: 18 executable, 15 unavailable |
| Validation records (07.02) | **Maujood** — 33 (0 validated), dated 2026-12-20 | replay parity check — 18/18 match |
| Cost model (07.06) | **Maujood** — EURUSD / XAUUSD, dated 2026-12-20 | per-side round-trip bps (EURUSD 1w long 5.7408 / short 2.0; XAUUSD 1m long 38.7808 / short 1.1312) |
| Spread state (02.05) | **Maujood** — XAUUSD observed (0.55 bps); EURUSD record nahi → cost model ka estimated 1 bp | cost model mein already shamil, `estimated` + `thin_evidence` flags record par |
| Market impact (02.08) | **Gold only** | cost model ke slippage component mein; replay alag impact model nahi lagata |
| Intraday / tick data | **Nahi** — sirf daily bars | intraday replay possible nahi; fill bar-level (signal bar ka close) |
| Financing / swap | **Maujood** — broker config swap points; EURUSD carry 04.03 | cost model ke `carry_bps` mein, nights = days × 7/5 |
| Point-in-time vintages | **Partial** — `fred.DGS10.json`, `mt5.XAUUSD.json` | audit check: vintage ka `known_at <= as_of`; bars fixture as-of slice par |
| Trading calendar | Code maujood; holiday file nahi | non-trading pivots skip nahi hote (daily bars) |
| Account rules / margin | **Unavailable** — margin rate, stop-out config mein nahi | liquidation/margin-call simulation `unavailable` (limits mein flag) |

Aaj ka jawab: **0 strategy specs → library replay `no_strategies`, 0 replay record**.
Hypothesis-level replay (07.01 + 07.02 binding) chalti hai — 18 daily-bar executable
hypotheses `completed`, har ek ka 07.02 ke validation numbers se parity exact. Numbers
invent nahi hote: jo hypothesis executable nahi (carry_premium, positioning, etc.) uska
jawab `unavailable` + reason hai.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Strategy specs (07.04) | `../../07_strategy/04_strategy_library/library/index.json` + `../../07_strategy/04_strategy_library/library/<strategy_id>.json` | primary |
| Hypothesis registry (07.01) | `../../07_strategy/01_hypothesis_registry/registry/index.json` | hypothesis-level replay |
| Validation protocol (07.02) | `../../07_strategy/02_research_protocol/research_protocol.py` | folds (`walk_forward_folds`), online signal (`signal_directions`) |
| Validation record (07.02) | `../../07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json` | parity check |
| Cost model (07.06) | `../../07_strategy/06_cost_model/cost/<instrument>/<date>.json` | zaroori |
| Daily bars | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` | zaroori |
| Spread state (02.05) | `../../02_microstructure/05_spread_state/CONTEXT.md` | cost model ke andar (direct read nahi) |
| Impact curve (02.08) | `../../02_microstructure/08_market_impact/curves/XAUUSD.json` | cost model ke andar (direct read nahi) |
| Instrument intel (01.07) | `../../01_integrity/07_instrument_intel/instruments/registry.json` | optional (point size abhi replay mein use nahi — cost bps mein aata hai) |
| Point-in-time vintages (01.05) | `../../01_integrity/05_point_in_time/vintages/mt5.<instrument>.json` | audit check |
| Synthetic scenario feed | `--scenario <json>` | haan — `simulated: true` + `assumption` + `bars` |

## Does

- **Replay record** (`apex.backtest.replay/v1`): `replay_id` (16-hex digest of engine +
  strategy + as-of slice hash + cost + config + as_of), `digest` (full sha256),
  `strategy_id` / `hypothesis_id`, `source` (`strategy_library` / `hypothesis` /
  `spec_file`), `instrument`, `horizon`, `horizon_days`, `rule`, `direction`,
  `as_of`, `status`, `reason`, `simulated`, `assumption`, `reproducible`,
  `data_snapshot` (path, file sha256, `slice_sha256`, rows, first/last date),
  `config` (engine, position policy, entry/exit, train_bars, n_folds, drawdown limit,
  folds — har fold ke test/signal windows), `cost_assumption` (record path, date,
  age_days, `sides_bps`, per-side breakdown, `estimated` / `thin_evidence`),
  `fills` (count = 2 × round trips, avg cost bps, by side), `trades_summary`,
  `trades` (poori trade list), `equity_curve` (bar-level bps series + summary),
  `metrics` (`n_trades`, `hit_rate`, `net_edge_bps`, `gross_edge_bps`, `mean_cost_bps`,
  `total_net_bps`, `sharpe_per_trade`, `sharpe_annualised`, `max_drawdown_bps`),
  `baselines` (`random_walk`, `unconditional`, edges), `parity` (07.02 protocol vs
  published validation numbers), `checks` (look-ahead audit), `drawdown_limit_hit`,
  `events_path`, `limits`.
- **Event log** (`apex.backtest.event/v1`, `replays/<replay_id>/events.jsonl`): ek line
  per event — `signal` (taken true/false, reason `in_position`/`missing_cost`),
  `entry`, `cost`, `exit`, `stop`, `drawdown_limit`, `check`; `seq` 1..n deterministic.
- **Index** (`replays/index.json`): total, by_status, library_state, library_specs,
  har replay ka summary line. No timestamp → deterministic.
- **Walk-forward:** `walk_forward_folds()` 07.02 se reuse — purged folds, expanding
  train; signal `i` only `rows[:i+1]`.
- **Simulation:** single position — entry signal bar ke close par, exit `close[i+h]`
  par; agla entry `exit_index + 1` se; position khuli ho to signal skip
  (`taken: false`). Cost = 07.06 cost model ka per-side `round_trip_bps` (spread +
  slippage + commission + carry already usmein). Cost model missing / stale / future
  → `unavailable`, zero cost assumption nahi.
- **Look-ahead audit checks:** (a) `online_signal` — har trade ke entry par
  `signal_at(rows[:i+1], i)` dobara, wahi direction aani chahiye; (b)
  `outcome_in_window` — `exit_index == entry_index + h` aur exit fold ke test window
  ke andar; (c) `cost_point_in_time` — cost record date ≤ as_of; (d)
  `no_future_data` — max bar date ≤ as_of aur vintage ka `known_at` ≤ as_of. Ek bhi
  fail → `checks.ok: false`, record `status: unavailable` (flagged record likha jata hai).
- **Baselines:** `random_walk` (hit 0.5, gross mean 0, net mean = −mean cost) aur
  `unconditional` (fold ke har signal bar par always long, long-side cost ke saath).
- **Synthetic scenarios:** `--scenario` file `{simulated: true, assumption, bars}` →
  `simulated: true` + `assumption` record mein; label ya assumption ke bagair run tool
  exit 2 — synthetic ko real nahi banate.
- **Reproducibility / dedupe:** same input + code → same `replay_id` + same record +
  same events; dobara likhne par duplicate skip (write tool `duplicate: true`).
- **Drawdown limit:** optional `--drawdown-limit-bps`; realized cumulative net bps ka
  peak-to-trough limit hit hone par loop ruk jata hai (`event: drawdown_limit`,
  record `drawdown_limit_hit: true`).

## Spec — record schemas

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.backtest.replay/v1` | `replay_id`, `strategy_id`, `hypothesis_id`, `instrument`, `horizon`, `horizon_days`, `rule`, `direction`, `as_of`, `status`, `reason`, `simulated`, `assumption`, `reproducible`, `data_snapshot`, `config`, `cost_assumption`, `fills`, `trades_summary`, `equity_curve`, `metrics`, `baselines`, `checks`, `events_path`, `limits` | `replays/<replay_id>.json` |
| `apex.backtest.event/v1` | `replay_id`, `seq`, `ts`, `type`, `payload` | `replays/<replay_id>/events.jsonl` |

Status enum: `completed` | `no_strategies` (library khali) | `no_bars` | `insufficient_history`
| `unavailable` (cost missing/stale/future ya look-ahead check fail). `no_bars`,
`insufficient_history` aur `no_strategies` par koi replay record nahi banta (sirf index).

**Writes:** `replays/<replay_id>.json`, `replays/<replay_id>/events.jsonl`,
`replays/index.json`.

## Logic design (step-by-step)

1. **Load strategy** — 07.04 library specs; ya 07.01 hypothesis record 07.02 binding
   (`mechanism.key`, `direction`, `horizon`, `instrument`); ya `--strategy` spec file.
   Rule `momentum_persistence` / `trend_continuation` / `reversal` mein na ho →
   `unavailable` + reason.
2. **Load bars** — fixture bar file → `rows_from_bars(bars, as_of)` (date ≤ as_of).
   Koi row na ho → `no_bars`.
3. **Folds** — `walk_forward_folds(len(rows), h, ValidationSpec)`; folds khali →
   `insufficient_history` (kam se kam `train_bars + h + 1` bars).
4. **Cost** — 07.06 record (latest stem ≤ as_of) → `sides_bps[long/short]`;
   record na ho / horizon na ho / `available: false` / `data_through` > as_of /
   age > 7 din → `unavailable` record.
5. **Signal** — `signal_directions(rows, rule, trend_spec)` — har bar par online
   `signal_at(rows, i)` (sirf `rows[:i+1]`), direction filter (long/short/both).
6. **Simulate** — fold ke `signal_start..signal_end` par: active signal, position free
   ho to entry bar close par, exit `close[i+h]` par, cost side ke bps; gross =
   sign × raw × 10000, net = gross − cost; events `signal`, `entry`, `cost`, `exit`;
   `next_free = exit_index + 1`; drawdown limit hit → `drawdown_limit` event + break.
7. **Equity** — bar-level mark-to-market bps curve (entry se exit tak mark, exit par
   realize); `max_drawdown_bps` curve se.
8. **Metrics + baselines** — net/gross edge bps, hit rate, Sharpe (per trade ×
   √(252/h)), total net, random walk + unconditional baseline, edges.
9. **Parity** — hypothesis replay par 07.02 ka overlapping-signal protocol dobara
   (same folds, same cost) → `n`, `mean_net_pct`, `hit_rate_net`; published validation
   record se compare (`matches` = n barabar aur dono numbers 4/3 dp par barabar).
10. **Audit checks** — chaar look-ahead checks; fail → `unavailable`.
11. **Digest + dedupe** — `replay_id` as-of slice hash par (file hash par nahi — taake
    baad mein aaye bars purana replay na badlein); record + events likho, same record
    dobara → skip.
12. **Report/exit codes** — 0 ok; 1 check fail; 2 input unusable.

**Look-ahead kyun nahi:** signal online hai (`rows[:i+1]`), folds purged (`i+h ≤ fold
test_end`), cost record `as_of` se pehle ka, bars as-of slice. Tests pin karte hain:
future bars badalne se pehle ka replay identical; signal `i` suffix hatane par
nahi badalta; audit checks fake out-of-window trade aur galat direction pakadte hain.

## Check

- Signal `i` future bars nahi dekhta (look-ahead audit test)
- Same input → same `replay_id`, same events (reproducible); dobara run → duplicate skip
- Cost missing / stale → `unavailable`, zero cost se replay nahi
- Synthetic scenario `simulated: true` label ke bagair run nahi hota
- Aaj: 0 strategy specs → library replay `no_strategies`, 0 replay record
- Hypothesis replay: 18 executable hypotheses, har ek 07.02 validation se parity exact

```
python -m unittest tests.test_backtest_replay
python _tools/run_backtest_replay.py
python _tools/run_backtest_replay.py --date 2026-12-20
python _tools/run_backtest_replay.py --hypothesis eurusd_1w_momentum_persistence_two_sided --date 2026-12-20
python _tools/run_backtest_replay.py --hypotheses all --date 2026-12-20 --out <dir>
```

## Failure modes

| Kya | Rok |
|---|---|
| Look-ahead / leakage | Online signal + purged folds + 4 audit checks (fail → unavailable) |
| Unrealistic fills / missing cost | Fill signal bar close par + 07.06 cost model zaroori; missing/stale → unavailable |
| Overfitting test set par | Sealed holdout + fold rules 07.02 se; multiple-testing correction 07.02 mein, replay verdict nahi |
| Synthetic ko real samajhna | `simulated: true` + `assumption` lazmi; alag meta path `scenario:<file>` |
| Replay non-reproducible | As-of slice hash + cost + config digest `replay_id` mein; dedupe |
| Baad ke bars purana replay badal dein | `replay_id` as-of slice hash par, file hash par nahi |
| Margin/liquidation simulate na ho to theek lage | Margin config na ho → limits mein flag; liquidation claim nahi |
| Replay verdict likh de (Layer 09 ki authority) | Record mein koi strategy verdict nahi; 07.02 validation record overwrite nahi hota; parity sirf compare karta hai |

## Code

| File | Kaam |
|---|---|
| `backtest_replay.py` | `ReplaySpec`, `ReplayStrategy`, `strategy_from_record`, `load_bars`, `load_cost`, `replay_identity`, `simulate`, `equity_curve`, `trade_metrics`, `fills_summary`, `trades_summary`, `baselines_block`, `protocol_parity`, `parity_block`, `audit_checks`, `run_replay`, `write_replay`, `replay_library`, `replay_hypothesis`, `replay_hypotheses`, `write_index`, `default_as_of` |
| `_tools/run_backtest_replay.py` | CLI: library / `--hypothesis` / `--hypotheses all` / `--strategy` / `--scenario` / `--drawdown-limit-bps` / `--out` / `--dry-run` |
| `tests/test_backtest_replay.py` | 42 tests (determinism, point-in-time, purged folds, cost paths, audit checks, drawdown limit, synthetic label, library no_strategies, run tool, real captures + parity) |
| `replays/` | real records: index + 2 hypothesis replays (EURUSD 1w momentum, XAUUSD 1m momentum) |

## Evidence — 2026-12-29 run

```
$ python _tools/run_backtest_replay.py
backtest replay | as_of 2026-12-20 | engine 09.03 | drawdown_limit_bps=None
strategy library: 0 spec(s) | library_state=empty
no_strategies: 07.04 strategy library khali hai — 0 specs, koi replay record nahi

$ python _tools/run_backtest_replay.py --hypothesis eurusd_1w_momentum_persistence_two_sided --date 2026-12-20
hypothesis:eurusd_1w_momentum_persistence_two_sided | EURUSD | completed
  replay_id: 3c772133d8234b98 | horizon 1w (5 bars) | rule momentum_persistence | direction both
  data: 1500 rows 2022-03-02 -> 2026-12-18 | sha256 84ff198075cc | simulated=False
  cost: 07_strategy/06_cost_model/cost/EURUSD/2026-12-20.json | long 5.741 bps short 2.000 bps | estimated=True thin=True
  trades: 130 | hit 0.408 | net edge -3.4179 bps | gross 0.6539 bps | cost 4.0718 bps | sharpe(ann) -0.2912 | max dd 1169.0472 bps
  parity 07.02: protocol n=634 mean=-0.0301% | validation n=634 mean=-0.0301% (rejected) | matches=True
  checks: ok=True failed=[]

$ python _tools/run_backtest_replay.py --hypothesis xauusd_1m_momentum_persistence_two_sided --date 2026-12-20
hypothesis:xauusd_1m_momentum_persistence_two_sided | XAUUSD | completed
  replay_id: 2489ef7b5c140920 | horizon 1m (21 bars) | rule momentum_persistence | direction both
  data: 1500 rows 2022-02-22 -> 2026-12-18 | sha256 d85055fa2ec7 | simulated=False
  cost: 07_strategy/06_cost_model/cost/XAUUSD/2026-12-20.json | long 38.781 bps short 1.131 bps | estimated=True thin=True
  trades: 46 | hit 0.609 | net edge 114.901 bps | gross 144.6787 bps | cost 29.7776 bps | sharpe(ann) 0.8942 | max dd 2432.4125 bps
  parity 07.02: protocol n=719 mean=0.9368% | validation n=719 mean=0.9368% (rejected) | matches=True
  checks: ok=True failed=[]

$ python _tools/run_backtest_replay.py --hypotheses all --date 2026-12-20 --out <tmp>
summary: 28 hypotheses replayed | completed 18 | written
  18 executable: parity 07.02 matches=True on all 18; 15 unavailable (unsupported rule / blocked)
```

Do baatein is output se seedha nikalti hain.

**Pehli: library replay ka aaj ka sach `no_strategies` hai.** 07.04 strategy library
khali hai (0 specs) → koi replay record nahi banta, sirf index likha jata hai
(`total: 0`, `library_state: "empty"`). Jis din pehla validated strategy spec library
mein aayega, wahi command replay record, event log aur metrics degi — numbers invent
nahi hote.

**Doosri: hypothesis replay 07.02 ka aina hai.** 18 daily-bar executable hypotheses
mein se har ek ka parity check exact match karta hai (n, mean net %, hit rate — 4/3 dp).
Single-position replay ke trades 07.02 ke overlapping-signal count se kam hain
(EURUSD 1w momentum 130 vs 634; XAUUSD 1m momentum 46 vs 719) kyunke ek waqt mein ek hi
position — yeh tradable simulation hai, statistical test nahi. XAUUSD 1m momentum ka
net edge +114.9 bps/trade (hit 0.609, cost 29.8 bps, max dd 2432 bps) 07.02 ke
`rejected` verdict ko nahi badalta: replay koi verdict nahi likhta.

## Status

`implemented` — `apex.backtest.replay/v1` + `apex.backtest.event/v1` registered, code +
run tool + 42 tests + real records (`replays/index.json` (0 library specs →
`no_strategies`) + 2 hypothesis replay records: `3c772133d8234b98` EURUSD 1w momentum,
`2489ef7b5c140920` XAUUSD 1m momentum, parity 07.02 `matches=True`). Order: 2/10 (layer
implementation order 01 → 03 → 02 → …).
