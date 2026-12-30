---
title: 08.07 — Position Reconciliation
component: position_reconciliation
layer: 08
status: implemented
updated: 2026-12-29
---

# 08.07 — Position Reconciliation

## Kaam

APEX ke internal expected book (08.06 trade records / 08.05 fills) ko broker ke asli
positions aur open orders se **match** karna: per canonical instrument direction, lots,
entry. Match → `clean`; difference → `mismatches[]` + alert + kill switch trip
(`reconciliation_mismatch`). Isi component se Layer 07 / 08 ko **account snapshot**
(equity, balance, margin, free margin, leverage, positions count) milta hai — woh data jo
aaj `unavailable` likha hua hai. Pure Python, zero LLM, fail-closed.

## Research basis

| Baat | Kahan se |
|---|---|
| Trade lifecycle: broker API events, account updates, internal state → canonical state + reconciliation alerts; stale position state; controls: broker reconciliation | `notion_research/layer08` §8 |
| Daily reconciliation, broker-specific schedules; settlement mismatch | `notion_research/layer08` §10 |
| Counterparty/broker operational risk monitoring | `notion_research/layer08` §5 |
| Account equity / peak / day P&L Layer 08 ke paas; 07.09 `account.available: false` | `../../07_strategy/09_risk_limits/CONTEXT.md` (`account`) |
| `07.07` sizing `equity.available: false`, `lots.available: false`; `07.08` `turnover.available: false` | `../../07_strategy/07_position_sizing/CONTEXT.md`; `../../07_strategy/08_portfolio_construction/CONTEXT.md` |
| MT5 `positions_get`, `orders_get`, `account_info` | `../../_tools/mt5_probe.py` |
| Kill switch trigger `reconciliation_mismatch` (status `mismatch` / `mismatch_count > 0`) | `../08_kill_switch/kill_switch.py` (`recon_context`) |
| Audit ledger event type `reconciliation` | `../10_audit/audit_ledger.py` (`EVENT_TYPES`) |

## Research — jo data sach mein maujood hai (2026-12-29)

| Cheez | Halat | Reconciliation mein |
|---|---|---|
| Broker positions | **Live probe possible** — device Abubakar MT5 connected (`connected: true`, `trade_allowed: true`, server `Exness-MT5Trial15`), `positions_get()` → **0 positions**; disk par koi capture nahi | `--probe-mt5` live snapshot leta hai; na ho to `broker_unavailable` (fail-closed) |
| Broker open orders | Live `orders_get()` → **0 orders** | broker orders[] |
| Broker account | Live `account_info()` → balance/equity **5,826,362.00 USD**, margin 0, free margin 5,826,362.00, leverage 500, currency USD, margin_level 0.0 (MT5 flat account par 0 deta hai — **definition: margin_used 0 par margin level undefined**, isliye `margin_level_pct: null` likha jata hai, 0% nahi) | `recon/account/<date>.json` |
| `day_pnl_pct` / `drawdown_pct` / `peak_equity` | **Nahi** — `account_info()` prior-close balance ya equity peak nahi deta | `null` + basis; number invent nahi |
| Internal trades / fills | **Nahi** — 08.05/08.06 abhi ban rahe hain, `trades/` aur `fills/` khali (0 fills) | internal book khali |
| Broker config | **Maujood** — `EURUSD` → `EURUSDm`, `XAUUSD` → `XAUUSDm`; `volume_step 0.01`, digits 5 / 3 | broker symbol → canonical mapping, lots tolerance |
| Mode gate | **Maujood** — `paper` | record mein `mode`; paper positions broker se compare nahi hoti |
| Aaj ka expected result | broker flat (0 positions, 0 orders), internal book khali → **`no_book`**; probe na ho to `unavailable` | real account snapshot likha jata hai |

## Reads

| Input | Path | Optional? |
|---|---|---|
| Lifecycle trades (08.06) | `../06_trade_lifecycle/trades/*.json` | internal book (open states) |
| Fill tracking (08.05) | `../05_fill_tracking/fills/*.jsonl` | cross-check count; fills hain magar koi trade record nahi → `internal_incomplete` |
| Routing records (08.04) | `../04_order_routing/routing/<date>/*.json` | live sent orders (broker open order match) |
| Broker config | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` | symbol map, volume step |
| Mode gate | `../09_mode_gate/state/mode.json` | mode (default `paper`) |
| MT5 bridge | `--probe-mt5` → `account_info()`, `positions_get()`, `orders_get()` | live only — na ho `broker_unavailable` |
| Broker snapshot file | `--broker-snapshot <json>` | capture: `{as_of, connected, account, positions, orders}` |

## Does

- **Internal book** — 08.06 `trades/*.json` ke open trades (`state` ∈ `open`,
  `partially_closed`, `closing`) se per (instrument, direction) aggregate: lots sum, entry
  weighted average, trade_ids, broker tickets. Paper aur live alag (`mode` record se, warna
  mode gate default). Closed trades ignore. Koi bhi open trade record jo parse nahi hota
  (unknown state, missing lots/direction/entry/instrument) → `internal_unreadable` →
  status `unavailable` (fail-closed, "khali" nahi samjha jata).
- **Fills cross-check** — fills records gine jate hain; agar fills mojood hain magar koi
  lifecycle trade record nahi → `internal_incomplete` → `unavailable`.
- **Broker snapshot** — `as_of` fresh (≤ 60 min), `connected` false → unavailable,
  `positions` list missing → `broker_unavailable` (flat nahi). Har position: symbol →
  canonical mapping (`EURUSDm` → `EURUSD`), direction (`type` 0/1 ya `side`/`direction`),
  lots (`volume`/`lots`), entry (`price_open`/`entry`/`price`), ticket. Unmapped symbol →
  `unmapped_broker_symbol` mismatch (guess nahi).
- **Match** per (instrument, direction): lots diff ≤ `0.5 × volume_step`; entry diff ≤
  `entry_tolerance_bps` (default 5 bps); internal broker ticket (agar record mein hai)
  broker tickets se overlap kare; warna mismatch.
- **Mismatch kinds**: `unknown_at_broker`, `missing_at_broker`, `lots_mismatch`,
  `entry_mismatch`, `ticket_mismatch`, `unmapped_broker_symbol`, `unknown_order_at_broker`.
- **Orders** — broker open orders jo internal live `sent` routing orders se match nahi →
  `unknown_order_at_broker` mismatch.
- **Account snapshot** — broker `account` se: `equity`, `balance`, `margin_used`,
  `free_margin`, `floating_pnl`, `leverage`, `currency`, `connected`, `positions_count`,
  `orders_count`; `margin_level_pct` sirf jab `margin_used > 0` (reported ya
  equity/margin×100), warna `null` + basis; `day_pnl_pct` / `drawdown_pct` /
  `peak_equity` sirf capture mein ho, warna `null` + reason.
- **Status**: `clean` · `mismatch` · `no_book` · `unavailable`.
- **Alert + kill switch** — mismatch par record mein `alert: {raised, trigger:
  reconciliation_mismatch, severity: critical, count}`; run tool 08.08 kill switch ko usi
  record se update karta hai (trigger `reconciliation_mismatch`, pehla trigger jeetta hai)
  aur `10_audit` ledger mein `reconciliation` (+ `kill_switch_armed`) events likhta hai.
- **No look-ahead** — broker snapshot `as_of` future/stale refuse; koi fitted parameter
  nahi; pure deterministic arithmetic.

## Spec — record schema `apex.position.recon/v1`

Required keys: `as_of`, `available`, `status`, `mode`, `account`, `internal`, `broker`,
`matches[]`, `mismatches[]`, `tolerances`, `reason`, `spec`, `limits`.

Account snapshot schema `apex.account.snapshot/v1`: `as_of`, `available`, `source`,
`connected`, `currency`, `leverage`, `balance`, `equity`, `margin_used`, `free_margin`,
`margin_level_pct`, `margin_level_basis`, `floating_pnl`, `day_pnl_pct`, `drawdown_pct`,
`peak_equity`, `positions_count`, `orders_count`, `reason`, `spec`, `limits`.

**Writes:** `recon/<date>.json` (recon record), `recon/account/<date>.json` (account
snapshot, jab broker snapshot available ho).

**Status values:** `clean` · `mismatch` · `no_book` · `unavailable`.

## Logic design (step-by-step)

1. **Symbol maps** — broker config se canonical ↔ broker symbol; missing config → koi bhi
   broker symbol unmapped.
2. **Tolerances** — per instrument `lots_tolerance = volume_step × 0.5`; entry
   `entry_tolerance_bps = 5.0`; broker snapshot max age 60 min.
3. **Internal book** — trades folder padho (JSON fail → unreadable), har record:
   state closed → skip; state open → instrument/direction/lots>0/entry>0/mode valid
   zaroori, warna `unreadable`; aggregate (instrument, direction) → lots, weighted entry;
   paper/live alag. Fills mojood magar trades khali → `internal_incomplete`.
4. **Broker book** — snapshot validate (available, as_of fresh, connected≠false, positions
   list); positions normalize + canonical map (unmapped alag); aggregate (instrument,
   direction). Orders list optional; match ke liye rakho.
5. **Account snapshot** — whitelisted fields only (login/credentials kabhi nahi); margin
   level definition; missing numeric fields → `available: false` + reason.
6. **Compare** — per (instrument, direction): dono side compare (lots tolerance, entry
   bps, ticket overlap) → match row; ek taraf missing → `missing_at_broker` /
   `unknown_at_broker`; unmapped broker symbol → mismatch; unmatched broker open orders →
   `unknown_order_at_broker`.
7. **Status** — broker/internal unavailable → `unavailable` (`available: false`);
   warna sab books khali → `no_book`; mismatches → `mismatch`; warna `clean`.
8. **Alert + digest** — mismatches > 0 → alert raised; canonical digest; schema validate.
9. **Kill switch + audit** (run tool) — mismatch par kill switch record update +
   `kill_switch_armed`; har run par `10_audit` `reconciliation` event.

## Check

```
python _tools/run_position_reconciliation.py --date 2026-12-29                # no probe -> unavailable
python _tools/run_position_reconciliation.py --date 2026-12-29 --probe-mt5    # live broker -> no_book + account snapshot
python -m unittest tests.test_position_reconciliation
```

- Dono book khali → `no_book` (clean nahi); match → `clean`
- Mismatch → `mismatches[]` + alert + kill switch trip + audit
- Broker unreachable → `unavailable` (guess nahi — "no positions" nahi)
- Paper mode: broker positions empty, internal paper book alag (live compare nahi)
- Account equity sirf live snapshot se; `margin_level` margin_used 0 par `null`

## Failure modes

| Kya | Rok |
|---|---|
| Internal stale state, broker alag | recon mismatch → alert + kill switch |
| Broker unreachable ko "flat" samajhna | `unavailable` status; fail-closed |
| Symbol suffix mismatch (`EURUSDm` vs `EURUSD`) | broker config mapping; unmapped → mismatch |
| Partial close / scaled position diff | lots tolerance (`volume_step × 0.5`) |
| Mismatch par trade chalu rehna | kill switch trip + audited |
| Account equity invent karna | live snapshot se; na mile to `account.available: false` |
| Flat account par margin level 0% ko real level samajhna | `margin_used == 0` → `margin_level_pct: null` + basis |
| Internal record parse na ho aur "no position" maan lena | `internal_unreadable` → `unavailable` |
| Fills hain magar trade records nahi | `internal_incomplete` → `unavailable` |

## Code

| File | Kaam |
|---|---|
| `position_reconciliation.py` | `ReconSpec`, `symbol_maps`, `internal_book`, `broker_book`, `account_snapshot`, `compare_books`, `reconcile` |
| `../../_tools/run_position_reconciliation.py` | snapshot load / MT5 probe → recon + account files, kill switch trip, audit |
| `../../tests/test_position_reconciliation.py` | tests (matching, mismatch, fail-closed, account caveats, schema, real captures) |

## Evidence — 2026-12-29 run (live MT5 probe, device Abubakar)

```
$ python _tools/run_position_reconciliation.py --date 2026-12-29
2026-12-29: status unavailable | available False | mode paper | mismatches 0 | matches 0
  reason: broker unavailable: no broker snapshot (live MT5 capture not provided)
  account: available False | no broker snapshot (live MT5 capture not provided)

$ python _tools/run_position_reconciliation.py --date 2026-12-29 --probe-mt5
2026-12-29: status no_book | available True | mode paper | mismatches 0 | matches 0
  reason: internal book empty and broker flat (0 positions, 0 open orders) — nothing to reconcile
  internal: available True | trades 0 | fills 0 | live positions 0 | paper positions 0
  broker: available True | source mt5.live | positions 0 | orders 0
  account: equity 5826362.0 USD | balance 5826362.0 | margin_used 0.0 | free_margin 5826362.0 |
           margin_level_pct None (undefined when margin_used is 0 (no open exposure)) |
           leverage 500.0 | day_pnl_pct None | drawdown_pct None
  written .../recon/2026-12-29.json, .../recon/account/2026-12-29.json
  audit reconciliation seq 5 actor service:position_reconciliation

$ python -m unittest tests.test_position_reconciliation
Ran 72 tests — OK
```

Broker flat (0 positions, 0 orders), internal book empty → `no_book`, not `clean`.
`margin_level_pct` null because MT5 reports margin_level 0.0 on a flat account (undefined,
not a real 0% level). `day_pnl_pct` / `drawdown_pct` null — `account_info()` does not carry
them. Without the live probe the verdict is `unavailable` (fail-closed, never flat).

## Status

`implemented` — recon + account snapshot schemas `apex.position.recon/v1` /
`apex.account.snapshot/v1`, run tool, 72 tests. Real capture: `no_book`, account snapshot
equity 5,826,362.00 USD, 0 positions, 0 orders. Order: 7/10.
