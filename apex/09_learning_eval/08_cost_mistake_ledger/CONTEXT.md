---
title: 09.08 — Cost aur Mistake Ledger
component: cost_mistake_ledger
layer: 09
status: implemented
updated: 2026-12-30
---

# 09.08 — Cost aur Mistake Ledger

## Kaam

Do cheezein **append-only** ledger mein: (1) **realized cost vs model** — slippage,
spread, commission, swap, execution quality gap; (2) **ghaltiyan** — rejects, orphan
fills, blocked orders, manual interventions, process/risk/data mistakes, aur loss
drivers. Post-mortem ke saath: kya ghalat hua, kyun, kitna kharcha hua, aur attribution
(P&L strategy / regime / timing / cost / risk contribution mein). Correction naya record
hai; purani line kabhi badalti nahi.

## Research basis

| Baat | Kahan se |
|---|---|
| Performance attribution: P&L ko strategy, currency, factor, regime, timing, execution cost, risk contribution mein break karna; double-count / missing exposure ka control | `../../../notion_research/layer09.md` §9 |
| Backtesting realism: costs, financing, latency; unrealistic fills aur missing costs failure | `../../../notion_research/layer09.md` §7 |
| Execution quality: spread, commission, swap, slippage, rejects, requotes, latency | `../../08_risk_execution/05_fill_tracking/CONTEXT.md` |
| Cost model (spread + slippage + carry, round-trip bps) | `../../07_strategy/06_cost_model/CONTEXT.md` |
| Spread state / observed spread | `../../02_microstructure/05_spread_state/CONTEXT.md` |
| Market impact curve | `../../02_microstructure/08_market_impact/CONTEXT.md` |
| Audit ledger — har event ka append-only hash chain | `../../08_risk_execution/10_audit/CONTEXT.md` |
| Trade records + P&L | `../../08_risk_execution/06_trade_lifecycle/CONTEXT.md` |
| Track record (09.07) | `../07_track_record/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Ledger mein |
|---|---|---|
| Fills (08.05) | **Nahi** — `fills/` folder absent (0 fills) | 0 cost entries → `no_fills` |
| Execution grades (08.05) | **Nahi** — 0 fills par grade nahi | cost variance `unavailable` |
| Trades / closed P&L (08.06) | **Nahi** — 0 trades | attribution `available: false`, P&L `null` |
| Cost model (07.06) | **Maujood** — EURUSD `round_trip_ex_carry_bps` 2.0 (per leg 1.0), XAUUSD 1.1312 (per leg 0.5656), as_of 2026-12-20 | expected per-leg cost baseline; fills na hone se variance `null` |
| Spread state (02.05) | **Maujood** — XAUUSD observed 0.549 bps; EURUSD record nahi | fill par spread record nahi hota — component `null` |
| Impact curve (02.08) | **Gold only** | impact component `null` (fill par record nahi) |
| Commission schedule | **Nahi** — broker config mein nahi | missing fee `null` + `fee_basis.unavailable` (zero nahi) |
| Audit ledger (08.10) | **Maujood** — `../../08_risk_execution/10_audit/audit/2026-12.jsonl`, 5 events (2 `intent_seen`, 1 `mode_change`, 2 `reconciliation`, sab mismatch_count 0) | 0 mistake entries (koi `error` / rejection / armed event nahi) |
| Routing (08.04) / recon (08.07) | **Nahi routing**; recon `no_book` | 0 rejects / blocked, 0 mismatch |
| Instruments (01.07) | **Maujood** — EURUSD contract 100000, XAUUSD 100 | commission/swap → bps conversion ka basis |

Aaj ka jawab: **`no_fills`** — 0 cost entries, 0 mistake entries, attribution
`available: false`, `reconciliation_error_bps: null`. Cost model baseline maujood hai
magar realized variance nahi; koi number invent nahi hota.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Fills + execution quality (08.05) | `../../08_risk_execution/05_fill_tracking/fills/<date>.jsonl` | primary |
| Trade records (08.06) | `../../08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json` | P&L / exit / stop |
| Routing records (08.04) | `../../08_risk_execution/04_order_routing/routing/<date>/<order_id>.json` | rejects / blocked |
| Reconciliation (08.07) | `../../08_risk_execution/07_position_reconciliation/recon/<date>.json` | mismatch |
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl` | failure events |
| Cost model (07.06) | `../../07_strategy/06_cost_model/cost/<instrument>/<date>.json` | expected per-leg cost |
| Regime (06.02) | `../../06_forecasting/02_market_regime/regime/<instrument>/*.json` | attribution by regime (as of open date) |
| Instruments (01.07) | `../../01_integrity/07_instrument_intel/instruments/registry.json` | contract size |
| Realized-cost feed | `--costs <json>` | haan — manual cost rows |
| Mistake feed | `--mistakes <json>` | haan — manual mistake rows |
| Existing ledger | `ledger/<yyyy-mm>.jsonl`, `mistakes/<yyyy-mm>.jsonl` | idempotent resume |

## Does

- **Cost entry** (`apex.cost.ledger/v1`): `entry_id`, `ts`, `order_id`, `trade_id`,
  `instrument`, `mode`, `fill_id`, `components` (`spread_bps`, `slippage_bps`,
  `impact_bps`, `commission`, `swap` — har field ho ya `null`; plus derived
  `commission_bps`, `swap_bps`), `component_basis` (per component `recorded` /
  `provided` / `unavailable`), `model_cost_bps`, `model_source`, `realized_cost_bps`,
  `variance_bps`, `fee_basis` (`known` / `unavailable`), `source`, `reason`,
  `supersedes`.
- **Formulae:**
  - `commission_bps = -commission / notional * 10000`, notional = `lots * price *
    contract_size` (cost positive).
  - `realized_cost_bps = slippage_bps + commission_bps + recorded spread/impact bps`;
    `null` unless both slippage and commission are known (missing is null, zero nahi).
  - `model_cost_bps = 07.06 base.round_trip_ex_carry_bps / legs` (per-leg,
    ex-carry) from the latest model dated **on or before the fill date**.
  - `variance_bps = realized_cost_bps - model_cost_bps` (tabhi jab dono known hon).
  - `swap` financing item hai — sirf components mein; variance ex-carry model se.
- **Mistake entry** (`apex.mistake.log/v1`): `mistake_id`, `ts`, `category` (`data` /
  `model` / `execution` / `process` / `risk` / `human`), `severity` (`low` / `medium` /
  `high`), `ref` (`{kind, id}`), `description`, `evidence`, `loss_bps` (ho to),
  `status` (`open` / `reviewed` / `closed`), `lesson` (post-review mein bharta hai),
  `source`.
- **Mistake scan:** routed `rejected` → `execution`/medium; routed `blocked` →
  `process`/low; orphan fill → `execution`/high; recon mismatch → `process`/high;
  audit `error` → `process`/medium; `confirmation_rejected` → `human`/low;
  `kill_switch_armed` → `risk`/high; `broker_response` rejected → `execution`/medium;
  audit `reconciliation` with mismatch_count > 0 → `process`/high. `simulated`,
  `sent`, `no_book`, `intent_seen`, `mode_change` mistake nahi.
- **Attribution report** (`apex.attribution.report/v1`): `as_of`, `available`,
  `status` (`no_fills` / `no_closed_trades` / `reporting`), `counts`, `total`,
  `by_strategy`, `by_regime`, `by_timing`, `by_cost`, `by_risk`,
  `reconciliation_error_bps`, `ledger`, `mistakes`, `reason`, `spec`, `limits`.
  - Closed trades (state terminal, `closed_at <= as_of`, `pnl.net` known, notional
    known) → `net_bps = net / notional * 10000`.
  - `by_strategy`: `strategy_id` (ya `unassigned`); `by_regime`: 06.02 regime label
    latest dated **on or before the open date** (warna `unassigned`); `by_timing`:
    holding bucket (`same_day` / `1_to_3_days` / `4_to_10_days` / `over_10_days` /
    `unknown`).
  - `by_cost`: closed trades ke linked ledger entries (order_id match):
    `realized_cost_bps`, `model_cost_bps`, recorded fee bps.
  - `by_risk`: stop distance se risk bps aur R-multiple (`net_bps / risk_bps`) buckets;
    stop na ho → `trades_missing_risk`, koi default nahi.
  - `reconciliation_error_bps`: max gap between a bucket-group sum and total net bps
    (double-count / lost trade pakadta hai; sahi hon to 0.0).
- **Append-only:** ledger lines kabhi update/delete nahi; correction naya entry
  (`supersedes`).
- **Dedupe:** `entry_id` / `mistake_id` deterministic; same input dubara → skip.
- **Fail-closed:** fills na hon → `no_fills` report, koi cost entry nahi; missing fee
  `null`, zero assume nahi.
- **No wall clock:** `ts` source record se; look-ahead: future fill / route / recon /
  audit / trade / model / regime ignore.

## Spec — record schemas

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.cost.ledger/v1` | `entry_id`, `ts`, `order_id`, `trade_id`, `instrument`, `mode`, `fill_id`, `components`, `component_basis`, `model_cost_bps`, `model_source`, `realized_cost_bps`, `variance_bps`, `fee_basis`, `source`, `reason`, `supersedes` | `ledger/<yyyy-mm>.jsonl` |
| `apex.mistake.log/v1` | `mistake_id`, `ts`, `category`, `severity`, `ref`, `description`, `evidence`, `loss_bps`, `status`, `lesson`, `source` | `mistakes/<yyyy-mm>.jsonl` |
| `apex.attribution.report/v1` | `as_of`, `available`, `status`, `counts`, `total`, `by_strategy`, `by_regime`, `by_timing`, `by_cost`, `by_risk`, `reconciliation_error_bps`, `ledger`, `mistakes`, `reason`, `spec`, `limits` | `attribution/<date>.json` |

**Writes:** `ledger/<yyyy-mm>.jsonl`, `mistakes/<yyyy-mm>.jsonl`,
`attribution/<date>.json`. Koi fill/mistake na ho → 0 lines, sirf report.

## Logic design (step-by-step)

1. **Load inputs** — fills, trades, routing, recon, audit events, cost models,
   instrument sizes, regime history; har source apni date par `as_of` se slice hota hai.
2. **Cost entry per fill** — components build (missing = `null`), notional se commission
   bps, realized cost (slippage + commission), model cost (latest 07.06 ≤ fill date),
   variance jab dono known hon. Deterministic `entry_id`.
3. **Manual cost feed** — row validate (ts/instrument/mode), same formula, `supersedes`
   pass-through.
4. **Mistake scan** — routing rejects/blocks, orphan fills, recon mismatches, audit
   failure events + manual mistake feed (category/severity whitelist).
5. **Dedupe** — existing ledger/mistake files se ids; same input skip.
6. **Append** — naye entries month file (`ts[:7]`) mein append, `stamp` + `validate`.
7. **Attribution** — closed trades ko strategy/regime/timing buckets, linked cost,
   stop risk; total net bps se bucket sums reconcile → `reconciliation_error_bps`.
8. **Report/exit codes** — report `attribution/<date>.json` (same content → duplicate
   skip); 0 ok; 2 input unusable (bad date / unreadable feed).

**Look-ahead kyun nahi:** sab records as-of; attribution closed trades par hi; cost
model fill date se pehle ka; regime open date se pehle ka.

## Check

- Missing fee `null`, zero nahi
- Same fill dubara → duplicate entry nahi
- Ledger append-only (correction naya record)
- 0 fills → `no_fills`, 0 entries
- Attribution total ↔ P&L reconcile (error bps)
- links aur paths checks clean (links.py, paths.py)

```
python -m unittest tests.test_cost_mistake_ledger
python _tools/run_cost_mistake_ledger.py --date 2026-12-29
python -I _tools/links.py
python -I _tools/paths.py
```

## Failure modes

| Kya | Rok |
|---|---|
| Cost chhup jaye / zero samjha jaye | missing field `null` + `fee_basis.unavailable`; variance tabhi jab known |
| Double counting attribution mein | reconciliation_error_bps + documented method |
| Purani ledger line badal jaye | append-only; correction naya record |
| Paper cost live samjha jaye | `mode` per entry |
| Galat mistake category / lesson gum | category whitelist + status + lesson field |
| Baad ka model fill par lag jaye | model cost latest ≤ fill date; warna `null` |

## Code

| File | Kaam |
|---|---|
| `cost_mistake_ledger.py` | `LedgerSpec`, loaders (`load_fills`, `load_trades`, `load_routing`, `load_recon`, `load_audit_events`, `load_cost_models`, `load_instrument_sizes`, `load_regime_history`, `load_existing_lines`, `load_feed`), `build_cost_entry`, `build_manual_cost_entry`, `make_mistake`, `scan_*_mistakes`, `build_manual_mistake`, `build_attribution`, `build_ledger`, `write_ledger`, `default_as_of` |
| `../../_tools/run_cost_mistake_ledger.py` | CLI: `--date`, `--out`, `--costs`, `--mistakes`, `--dry-run` |
| `../../tests/test_cost_mistake_ledger.py` | 34 tests (cost entries, missing fee, dedupe, correction, mistake scans, attribution, look-ahead, run tool, real capture) |

## Evidence — 2026-12-29 run

```
$ python _tools/run_cost_mistake_ledger.py --date 2026-12-29
cost & mistake ledger | as_of 2026-12-29
status: no_fills | available=False
cost entries: 0 (new 0, duplicated 0) | by_mode={}
  realized_mean_bps=None | model_mean_bps=None | variance_mean_bps=None (n=0) | fee_basis_unavailable=0
mistakes: 0 (new 0, duplicated 0) | by_category={} | by_severity={} | open=0
attribution: trades=0 | net_bps=None | gross_bps=None | net_currency=None | reconciliation_error_bps=None
  by_strategy: unavailable (no_attributed_trades)
  by_regime: available=False buckets=[] | reason=no_attributed_trades
  by_cost: available=False | entries=0 | realized_cost_bps=None | model_cost_bps=None | fee_bps_recorded=None
  by_risk: available=False | trades_with_risk=0 | r_multiple_mean=None | reason=no_closed_trades
  reason: no fills and no closed trades through 2026-12-29 — nothing to attribute
wrote: cost 0 entries | mistakes 0 | attribution 2026-12-29.json (written)
# dobara chalane par: attribution 2026-12-29.json (duplicate skipped)

$ python -m unittest tests.test_cost_mistake_ledger
Ran 34 tests — OK

$ python -I _tools/links.py
checked 598 links across 131 files — all links resolve

$ python -I _tools/paths.py
no missing paths in implemented/approved files
```

Do baatein is output se seedha nikalti hain.

**Pehli: aaj ka sach `no_fills` hai.** 0 fills, 0 trades — 0 cost entries, 0 mistake
entries; attribution `available: false`, `reconciliation_error_bps: null`. Audit ke 5
events normal hain (`intent_seen`, `mode_change`, `reconciliation` no_book/unavailable,
mismatch_count 0) — is liye koi mistake entry nahi. Cost model baseline (EURUSD per leg
1.0 bps, XAUUSD 0.5656 bps) maujood hai magar realized variance nahi.

**Doosri: pipeline taiyaar hai aur numbers invent nahi karta.** Synthetic fixture par
`commission -1.0` wala EURUSD fill (1.0 lot @ 1.10) → commission bps 0.0909, realized
5.0909 bps, model 1.0 bps, variance 4.0909 bps; commission missing → realized `null`,
`fee_basis: unavailable`; fill se pehle ka model → `model_cost_bps: null` (no
look-ahead). Do closed trades (net +90 / −55 USD) → by_strategy +9.0 / −5.5 bps,
total 3.5 bps, `reconciliation_error_bps: 0.0`, R-multiple 1.8 (`gt_1R`). Correction
`supersedes` ke saath naya line jodta hai, purani line chhoti nahi (34 tests).

## Status

`implemented` — `apex.cost.ledger/v1`, `apex.mistake.log/v1`,
`apex.attribution.report/v1` registered in `_shared/records.py`; code +
`_tools/run_cost_mistake_ledger.py` + 34 tests + real report
(`attribution/2026-12-29.json`: `no_fills`, 0 cost entries, 0 mistakes, attribution
unavailable, reconciliation error null; `ledger/` + `mistakes/` empty). Order: 7/10 in
the layer's implementation order (01 → 03 → 02 → 09 → 10 → 07 → 08 → …).
