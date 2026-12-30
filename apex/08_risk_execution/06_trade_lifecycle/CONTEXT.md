---
title: 08.06 — Trade Lifecycle State Machine
component: trade_lifecycle
layer: 08
status: implemented
updated: 2026-12-29
---

# 08.06 — Trade Lifecycle State Machine

## Kaam

Order aur trade ka **canonical state machine**: draft → pre-trade approved → confirmed →
submitted → accepted → partially filled → filled → open (trade) → partially closed /
closing → closed, aur reject / cancel / expire / failed / stopped_out paths. Har transition
ek event se hota hai aur pure function hai (broker ke bagair test ho jata hai). Trade ka
poora record — rationale, entry, stop, fills, exits, P&L — `trades/<trade_id>.json` mein.
Har applied transition ka ek `lifecycle_transition` event 08.10 audit ledger ke liye.

## Research basis

| Baat | Kahan se |
|---|---|
| Trade lifecycle intelligence: order create, submit, partial fill, amend, cancel, reject, reconcile, close states; duplicate orders, lost acknowledgement, stale position state; controls: idempotency, state machine, broker reconciliation | `notion_research/layer08` §8 |
| Position/trade management: open trade ki thesis, stop, target, trailing, invalidation; predeclared invalidation aur hard stop rules | `notion_research/layer08` §9 |
| Intent mein `invalidation.stop_bps`, `invalidation.return_pct`, `expiry.days` | `../../07_strategy/10_decision_gate/CONTEXT.md` |
| Order ID idempotency (`ord-` + sha256 of canonical intent tuple) | `../03_order_construction/CONTEXT.md` |
| Fill events broker deals se; partial fills, `fill_id` unique | `../05_fill_tracking/CONTEXT.md` |
| Contract size EURUSD 100,000 / XAUUSD 100; commission schedule nahi | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` |
| Audit event line shape (`lifecycle_transition`) | `../10_audit/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-29 run)

| Cheez | Halat | Lifecycle mein |
|---|---|---|
| Open orders / trades | **Nahi** — pehla order hi nahi (07.10 dono instruments `no_trade`, `intents: []`) | `state/` aur `trades/` aaj khali (0 files) |
| Order plans (08.03) | **Nahi** — `orders/<date>/` mein 0 files (`no_intents`) | koi `order_planned` event nahi |
| Pre-trade verdicts (08.01) | **Nahi** — `pretrade/<date>/` khali (evaluated order record hi likha jata hai) | 0 `pretrade_verdict` |
| Routing (08.04) / fills (08.05) | **Nahi** — components abhi implement ho rahe hain; koi record nahi | 0 records |
| Broker deals / history | **Nahi** — MT5 `history_deals_get()` live only | transitions broker events (08.05 fills) se |
| Intent stop / expiry | **Maujood** (record shape) — `invalidation.stop_bps` / `return_pct`, `expiry.days` | trade record mein invalidation + expiry; order plan se inherit |
| Account equity / positions | **Nahi** — MT5 `account_info()` live only | equity P&L `%` null; notional `%` diya jata hai |
| Commission schedule | **Nahi** — broker config mein absent | fees commission null (`available: false`) jab tak fill/exit report na kare |
| Swap points | **Maujood** — broker config (`swap_long_points` / `swap_short_points`) | transition P&L mein use nahi (swap fill/exit report par aata hai) |
| 07.10 decisions | **Maujood** — EURUSD aur XAUUSD dono ke `2026-12-24.json`; dono `no_trade`, `intents: []` | koi order nahi → `no_orders` |

Aaj ka expected jawab: **koi lifecycle state nahi** — 0 order plans, 0 transitions,
0 state files, 0 trade files, 0 audit events. Numbers invent nahi hote.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Order plan (08.03) | `../03_order_construction/orders/<date>/<order_id>.json` | `order_planned` (status `planned`) |
| Pre-trade verdict (08.01) | `../01_pre_trade_risk/pretrade/<date>/<order_id>.json` | `pretrade_verdict` (status `evaluated`) |
| Confirmation (08.04) | `../04_order_routing/confirmations/<order_id>.json` | `confirmation` |
| Routing / send record (08.04) | `../04_order_routing/routing/<date>/<order_id>.json` | `routing` |
| Fills (08.05) | `../05_fill_tracking/fills/<date>.jsonl` | `fill` |
| Intent (07.10) | `../../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` | summary only |
| Broker config (01.07) | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` | `contract_size` |
| Current state | `state/<order_id>.json` | resume / idempotent replay |
| Event feed | `--events <jsonl>` | explicit `{type, ts, order_id, ...}` events |

## Does

- **Order FSM states**: `draft`, `approved`, `rejected`, `confirmed`, `submitted`,
  `accepted`, `partially_filled`, `filled`, `cancelled`, `rejected_by_broker`, `expired`,
  `failed`.
- **Trade FSM states**: `open`, `partially_closed`, `closing`, `closed`, `stopped_out`,
  `expired`.
- **Allowed transitions** (fixed table; koi aur transition → `invalid_transition`, state
  waisi hi rehti hai, history mein refusal likha jata hai):
  - `draft → approved | rejected`
  - `approved → confirmed | cancelled`
  - `confirmed → submitted | failed`
  - `submitted → accepted | rejected_by_broker | failed | expired`
  - `accepted → partially_filled | filled | cancelled | expired`
  - `partially_filled → partially_filled | filled | cancelled`
  - `filled → open`
  - `open → partially_closed | closing | closed | stopped_out | expired`
  - `partially_closed → partially_closed | closing | closed | stopped_out`
  - `closing → closing | closed`
  - terminal (no outgoing): `rejected`, `cancelled`, `rejected_by_broker`, `expired`,
    `failed`, `closed`, `stopped_out`
  - (contract ki table se do additions: `partially_closed → stopped_out` — bacha hua
    position bhi stop hit kar sakta hai; aur accumulate/partial exits ke liye
    `partially_filled → partially_filled`, `partially_closed → partially_closed`,
    `closing → closing` self-loops.)
- **Events** (`type` whitelist): `order_planned`, `pretrade_verdict`, `confirmation`,
  `routing`, `broker_response`, `fill`, `cancel`, `expire`, `close_request`, `exit`,
  `stop_hit`. Event envelope: `type`, `ts` (ISO; bare date = 23:59:59Z), `order_id`,
  optional `event_id`, `trade_id`, `mode`, `payload`.
  - `order_planned` (needs `instrument`, `side`, `lots > 0`) → `draft`;
  - `pretrade_verdict` `approved`/`resized` → `approved` (`resized` order lots ko
    `approved_lots` par set karta hai), `rejected` → `rejected`;
  - `confirmation` `approve` → `confirmed`, `reject` → `cancelled`;
  - `routing` `sent`/`simulated` → `submitted`, `blocked`/`rejected`/`failed` → `failed`;
  - `broker_response` `accepted` → `accepted`, `rejected` → `rejected_by_broker`,
    `failed` → `failed`;
  - `fill` sirf `accepted`/`partially_filled` se: `fill_id` se accumulate; cumulative
    lots == order lots → `filled` + `open`; kum → `partially_filled`; zyada → `overfill`
    reject;
  - `exit` (`manual`/`take_profit`/`stop`/`expiry`/`signal`/`close`): partial →
    `partially_closed`, full → `closed`;
  - `stop_hit` (price through stop: long `<= stop`, short `>= stop`) → `stopped_out`;
    price stop ke andar → `stop_not_hit` reject;
  - `expire`: order (`submitted`/`accepted`) → `expired`; trade (`open`) → `expired`;
  - `close_request`: `open`/`partially_closed` → `closing`; `cancel`: `approved` /
    `accepted` / `partially_filled` → `cancelled`.
- **Idempotency**: `event_id` (caller-supplied ya content se deterministic `ev-<digest>`)
  dobara aaye → `duplicate_event`, state unchanged; `fill_id` dobara → `duplicate_fill`;
  `exit_id` dobara → `duplicate_exit`. Replay same stream = no state change.
- **Time**: koi wall clock nahi. `as_of` = last applied event ka `ts`; event `ts` pichhle
  `as_of` se pehle ho → `out_of_order` reject.
- **Trade record** `trades/<trade_id>.json` (schema `apex.trade.record/v1`):
  `trade_id` (`trd-` + sha256(order_id)[:16]), `order_id`, `instrument`, `direction`,
  `strategy_id`, `intent_ref`, `mode`, `entry` (lot-weighted avg price, lots, value,
  fills count), `stop`, `take_profit`, `invalidation`, `expiry`, `fills[]`, `exits[]`,
  `lots`, `remaining_lots`, `closed_lots`, `exit_price`, `exit_reason`, `pnl`, `fees`,
  `state`, `opened_at`, `closed_at`.
- **P&L**: `gross = (exit − entry) × closed_lots × contract_size × sign` (long +1, short
  −1; contract size broker config se — missing → null + `unavailable_reason`);
  `net = gross − fees.total` sirf jab fees available ho; `pct_notional = gross / (entry ×
  lots × contract_size) %`; `pct_equity` **null** + `equity_available: false` (account
  equity capture nahi — number invent nahi hota).
- **Fees**: `commission` / `swap` har fill/exit par report ho to sum; warna null
  (`available: false`, `basis` reason). Broker commission schedule missing hai — 0 nahi
  maana.
- **Trade management rules** pure functions: `stop_hit(direction, stop, price)`,
  `expiry_reached(expiry, as_of)`, `invalidation_reached(direction, entry, invalidation,
  price)`, `management_status(state, price, as_of)` → `{stop_hit, expiry_reached,
  invalidation_reached, action}` — sirf predeclared rules, koi discretionary hold nahi.
- **Audit hook**: `audit_events(transitions)` har applied transition ke liye 08.10 ka
  `lifecycle_transition` event deta hai (`actor: service:trade_lifecycle`, deterministic
  `event_id: life-<digest>`); rejected/duplicate transition ka audit event nahi. Run tool
  audit pehle append karta hai — ledger fail ho to state commit nahi hoti (fail-closed).

## Spec — record schemas

**`apex.trade.lifecycle/v1`** (`state/<order_id>.json` — order/trade state):
Required keys: `order_id`, `trade_id` (nullable), `instrument`, `as_of`, `state`,
`previous_state` (nullable), `events[]` (applied event summaries), `order` (order block:
side, lots, entry, stop, take_profit, invalidation, expiry, mode, fills[], fills totals,
avg fill price, exits[], exit ids), `trade` (nullable summary: trade_id, state,
entry_price, lots, remaining_lots, closed_lots, opened_at, closed_at, exit_price,
exit_reason), `history[]` (every attempt: seq, ts, event_id, type, from, to, status
`applied`/`rejected`/`duplicate`, reason, detail), `spec`, `limits`.

**`apex.trade.record/v1`** (`trades/<trade_id>.json` — trade record):
Required keys: `trade_id`, `order_id`, `instrument`, `direction`, `strategy_id` (nullable),
`intent_ref` (nullable), `mode`, `entry`, `stop` (nullable), `take_profit` (nullable),
`invalidation` (nullable), `expiry` (nullable), `fills[]`, `exits[]`, `lots`,
`remaining_lots`, `closed_lots`, `exit_price` (nullable), `exit_reason` (nullable),
`pnl`, `fees`, `state`, `opened_at`, `closed_at` (nullable), `spec`, `limits`.

Both schemas `_shared/records.py` mein registered hain (`NULLABLE_BY_SCHEMA` mein
state ke `trade_id`/`previous_state`/`trade` aur trade record ke optional fields).

**Writes:** `state/<order_id>.json` (order state), `trades/<trade_id>.json` (trade record),
`../10_audit/audit/<yyyy-mm>.jsonl` (`lifecycle_transition` events via 08.10).

## Logic design (step-by-step)

1. **Normalise event** (`normalise_event`): `type` whitelist, `ts` ISO parse (bare date =
   23:59:59Z), `order_id` required, `mode` ∈ paper/micro_live/live, `trade_id` string|null;
   `event_id` caller-supplied ya content se `ev-<digest>`. Payload dict ho to fields merge
   (top-level wins). Invalid envelope → reject (`unknown_event_type`, `invalid_ts`,
   `missing_order_id`, `invalid_mode`) — state untouched.
2. **Plan gate**: state na ho to sirf `order_planned` naya `draft` banata hai; aur koi
   event → `no_state` reject. Plan needs valid `instrument`, `side` ∈ long/short, `lots > 0`.
3. **Dedupe**: `event_id` state ke `events[]` mein ho → `duplicate` (`duplicate_event`),
   state unchanged. `order_id` mismatch → `order_id_mismatch`.
4. **Time order**: event `ts < as_of` → `out_of_order` reject.
5. **Transition table**: event → target state; `spec.is_legal(current, target)` false →
   `invalid_transition` reject (history mein refusal, state same).
6. **Fill bookkeeping**: `fill_id` unique check; lots/price > 0; cumulative lots order lots
   se zyada → `overfill`; fill append (fill_id, lots, price, ts, commission, swap); avg
   entry = Σ(lots×price) / Σ lots; full → `filled` phir `open` (chain), warna
   `partially_filled`.
7. **Trade open**: `trade_id` deterministic; trade summary entry_price = avg fill, lots =
   order lots, remaining_lots = lots, opened_at = fill ts.
8. **Exit / stop / expiry**: lots/price validate; remaining se zyada → `overfill_exit`;
   exit append; remaining update; full close → `closed` (ya `stopped_out` / `expired`
   reason ke hisaab se), partial → `partially_closed`; `stop_hit` pehle price-through-stop
   check karta hai (`stop_not_hit` reject).
9. **P&L / fees** (`_pnl_block`, `_fees_block`): contract size broker config se; block
   inputs missing → null + reason; `pct_equity` always null (`equity_available: false`).
10. **Trade record** (`trade_record`): state se derive hota hai (single source of truth);
    writes `trades/<trade_id>.json`.
11. **Audit** (`audit_events`): har applied transition (chain flatten kar ke) →
    `lifecycle_transition` event; run tool ledger verify + append karta hai, fail →
    exit 2, koi state file nahi likhi jati.
12. **Run tool**: sources (plans, pretrade, confirmations, routing, fills, feed) →
    events ko `order_id` se group, `(ts, event-type priority, event_id)` se sort, existing
    state load + validate (corrupt → exit 2), apply, audit, write state + trade records.

**Look-ahead kyun nahi:** koi forecast ya wall clock nahi; har transition apne event ke
`ts` par pinned hai, future/out-of-order event refuse hota hai; contract size aur
instrument config static broker config se.

## Code

| File | Kaam |
|---|---|
| `trade_lifecycle.py` | `LifecycleSpec`, `normalise_event`, `apply_event`, `apply_events`, `trade_record`, `audit_events`, `stop_hit`, `expiry_reached`, `invalidation_reached`, `management_status`, `contract_size`, `trade_id_for`, `sort_events`, `flatten_transitions`, source adapters (`event_from_*`) |
| `../../_tools/run_trade_lifecycle.py` | sources → events → state machine → audit → `state/` + `trades/` (exit 0 / 2 fail-closed) |
| `../../tests/test_trade_lifecycle.py` | 90 tests (table, fail-closed rejects, partial fills, weighted avg, P&L long/short/gold, fees, stop/expiry/invalidation, idempotent replay, audit hook, schema, adapters, run tool incl. real capture) |
| `../../_shared/records.py` | `apex.trade.lifecycle/v1`, `apex.trade.record/v1` + `NULLABLE_BY_SCHEMA` |
| `../../_tools/apexpath.py` | `08_risk_execution/06_trade_lifecycle` module dir |

## Check

```
python _tools/run_trade_lifecycle.py --date 2026-12-29
python -m unittest tests.test_trade_lifecycle
python -I _tools/links.py
python -I _tools/paths.py
```

- Invalid transition reject hota hai, state corrupt nahi hota (tests)
- Duplicate fill `event_id` / `fill_id` state nahi badalta
- `filled → open` par trade record entry price lot-weighted avg
- `partially_filled` ke baad `filled` sirf baqi lots par
- `stop_hit` sirf price stop ke through ho tabhi; `overfill` reject
- P&L long/short/XAUUSD aur fees unavailable → net null; `pct_equity` null
- Aaj: 0 orders, 0 states, 0 trades, 0 audit events (07.10 `no_trade`)

## Evidence — 2026-12-29 run

```
$ python _tools/run_trade_lifecycle.py --date 2026-12-29
08.06 trade lifecycle — date 2026-12-29
  EURUSD: decision no_trade | intents 0 | events 0
  XAUUSD: decision no_trade | intents 0 | events 0
  sources: plans 0 | pretrade 0 | confirmations 0 | routing 0 | fills 0 | feed 0
orders seen: 0 | applied 0 | rejected 0 | duplicate 0 | states written 0 | trades written 0 | audit events 0
no orders on disk — every 07.10 decision is no_trade with intents [] (nothing to transition)

$ python -m unittest tests.test_trade_lifecycle
Ran 90 tests — OK

$ python -I _tools/links.py
checked 430 links across 120 files — all links resolve

$ python -I _tools/paths.py
no missing paths in implemented/approved files

$ python -m unittest discover -s tests
2280 tests; only the 3 pre-existing test_pipeline failures (plus test_fill_tracking
failures from the sibling thread mid-implementation) — no test_trade_lifecycle failure
```

End-to-end synthetic check (temp dirs, test `RunToolTests`): plan → pretrade → confirmation
→ routing → broker_response → 2 fills (0.01@1.0850 + 0.01@1.0854 → avg 1.0852) → 2 exits
(0.01@1.0870 + 0.01@1.0858) → `closed`, gross 2.4 USD (EURUSD, 100,000 contract), net null
(commission unavailable), 8 `lifecycle_transition` audit events in a verifying ledger.

## Failure modes

| Kya | Rok |
|---|---|
| Duplicate order / event / fill | deterministic `event_id` + `fill_id`/`exit_id` unique → duplicate, state unchanged |
| Partial fill ko full fill samajhna | `partially_filled` alag state; cumulative lots check; full sirf lots == order lots |
| Transition out of order (fill before accepted) | fixed transition table → `invalid_transition`, state unchanged |
| Bhoola hua event late aaye | event `ts < as_of` → `out_of_order` reject |
| P&L bina equity ke % equity banana | `pct_equity` null, `equity_available: false`; notional % only |
| Fees ko 0 maan lena | commission schedule absent → null + `available: false` |
| Stop hit ka andaza | price-through-stop check; warna `stop_not_hit` reject; price missing → reject |
| Overfill / exit overfill | cumulative lots > order/remaining lots → `overfill` / `overfill_exit` |
| Audit write fail par state commit | run tool audit pehle; `AuditError` → exit 2, kuch nahi likha |
| Corrupt state file | load par schema validate; fail → exit 2 |
| Trade ID badal jaye | `trd-` + sha256(order_id)[:16] deterministic |

## Status

`implemented` — `apex.trade.lifecycle/v1` + `apex.trade.record/v1` registered, code + run
tool + 90 tests + real run (`no_orders`: 0 states, 0 trades, 0 audit events; 07.10
`no_trade`). Order: 7/10.
