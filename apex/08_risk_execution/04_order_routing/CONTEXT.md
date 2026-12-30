---
title: 08.04 — Order Routing aur Sending (HITL Confirmation)
component: order_routing
layer: 08
status: implemented
updated: 2026-12-29
---

# 08.04 — Order Routing aur Sending (HITL Confirmation)

## Kaam

Layer 08 ka **akela darwaza** jahan se order broker tak ja sakta hai. `01_pre_trade_risk`
approved order + `09_mode_gate` live allowed + `08_kill_switch` clear + **insaan ki HITL
confirmation** ke bagair koi order nahi bhejta. Paper mode mein broker call nahi hota —
simulated fill banti hai. Yahi component MT5 broker bridge (read + send calls) bhi rakhta
hai jo 01/02/05/07 use karte hain. Pure Python, zero LLM, deterministic, fail-closed.

## Research basis

| Baat | Kahan se |
|---|---|
| Order placement HITL ka asli use case: `place_order` `@tool(requires_confirmation=True)` — insaan approve karega tabhi chalega | `../../../docs/agno-layer-research.md` Layer 08 |
| Pehli 100 trades manual approval; staged autonomy paper → micro-live → live | `../../../docs/agno-layer-research.md` Layer 08 |
| Execution strategy: order type, timing, urgency, slicing; max slippage, timeout, safe cancel logic | `notion_research/layer08` §6 |
| Fail-closed; kill switch har haal mein independent | `../../../docs/agno-layer-research.md` Layer 08; `notion_research/layer08` §1 |
| Broker `trade_allowed` terminal par (2026-12-13 probe false; 2026-12-29 probe true) | `../../00_acquisition/01_source_registry/sources/mt5.md`; `../09_mode_gate/state/mode.json` |
| Broker symbols `EURUSDm` / `XAUUSDm`, digits/point/volume limits | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` |
| MT5 bridge Windows-only, terminal chal raha hona chahiye | `../../_tools/mt5_probe.py`; `../../00_acquisition/01_source_registry/sources/mt5.md` |
| `order_send` request fields + `action`/`type`/`type_filling` constants | MQL5 Python Integration docs — `order_send` (mql5.com/en/docs/python_metatrader5/mt5ordersend_py) |
| `order_send` returns `None` when the terminal cannot process the call; reliances must check `retcode` | MQL5 docs; MT5 bridge notes |
| Trade server return codes 10004–10045 (`10008` placed, `10009` done, `10010` done partial, `10012` timeout, `10017` trade disabled, `10019` no money, `10030` invalid fill) | MQL5 enum_trade_return_codes table |

## Research — jo data sach mein maujood hai (2026-12-29 run)

| Cheez | Halat | Routing mein |
|---|---|---|
| MT5 terminal | Device Abubakar, Windows; build 6230; server `Exness-MT5Trial15`; account USD; leverage 500; `MetaTrader5` python package 5.0.6070 installed | bridge sirf isi terminal par; lazy import + initialize check |
| `trade_allowed` | 2026-12-13 probe false; 2026-12-29 probe true (mode state evidence broker) | live mode gate ke `broker_trade_allowed` check se aata hai; bridge `ready()` bhi check karta hai |
| Broker account / positions / deals APIs | Maujood (`account_info`, `positions_get`, `orders_get`, `history_deals_get`) magar **koi capture record nahi** | live bridge read helpers; na ho to `broker_unavailable` — number invent nahi |
| HITL confirmation mechanism | **Nahi** — koi UI/insaan confirmation record ab tak nahi | confirmation record file (`confirmations/<order_id>.json`); bagair send nahi; `--confirm` se insaan likhta hai |
| Approved orders | **Nahi** — 0 order plans on disk; 07.10 dono instruments `no_trade`, `intents: []` | routing records khali; run "no approved order plans" |
| Pre-trade verdicts | **Nahi** — `01_pre_trade_risk/pretrade/` folder disk par nahi; 08.01 aaj `no_intents` deta hai | pretrade missing → blocked fail-closed |
| Mode state | **Maujood** — `mode: paper`, `live_allowed: false` | paper path; broker call nahi |
| Kill switch state | **Maujood** — `status: clear`, `armed: false`, `cancel_open_orders: false` | kill switch check pass |
| Cost model / spread | **Maujood** — observed spread EURUSD 6 points, XAUUSD 200 points | policy max spread 2.5 bps; quote se live spread |
| Quote / tick | live only; koi capture nahi | `--quote` JSON ya bridge `tick()`; na ho to paper fill bhi nahi, live send bhi nahi |
| Order send code | **Nahi** — yeh component pehli baar `order_send` ka bridge banata hai | live path sirf `live_allowed` + confirmation ke baad; default paper |

## Reads

| Input | Path | Optional? |
|---|---|---|
| Order plan (08.03) | `../03_order_construction/orders/<date>/<order_id>.json` | **zaroori** — `status: planned` |
| Pre-trade verdict (08.01) | `../01_pre_trade_risk/pretrade/<date>/<order_id>.json` | **zaroori** — approved/resized, `approved_lots` plan lots ke barabar |
| Mode gate (08.09) | `../09_mode_gate/state/mode.json` | **zaroori** for live; missing → paper |
| Kill switch (08.08) | `../08_kill_switch/state/kill_switch.json` | **zaroori** — clear |
| HITL confirmation record | `confirmations/<order_id>.json` | **zaroori** (paper aur live dono) |
| Prior routing record | `routing/<date>/<order_id>.json` | idempotency — sent/simulated dobara route nahi |
| Broker config | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` | symbol/lots bounds |
| Live quote | `--quote` JSON `{instrument: {bid, ask, time}}` ya bridge `tick()` | **zaroori** — quote na ho to no fill / no send |
| MT5 bridge | `MetaTrader5` package (`terminal_info`, `order_send`, `positions_get`, `orders_get`, `history_deals_get`, `account_info`, `symbol_info_tick`) | live only; paper mein kabhi call nahi |
| Audit ledger (08.10) | `../10_audit/audit` | har attempt ka event; send se pehle write fail → block |

## Does

- **HITL confirmation record** `confirmations/<order_id>.json`
  (`apex.order.confirmation/v1`): `order_id`, `order_digest`, `confirmed_by` (insaan id),
  `confirmed_at`, `expires_at`, `decision` (`approve` / `reject`), `note`, `mode`, `digest`,
  `spec`. `digest` = sha256[:16] over canonical `{order_id, order_digest, confirmed_by,
  confirmed_at, expires_at, decision, note, mode}` — tamper → `confirmation_tampered`.
  Default TTL 15 min; expired → `confirmation_expired`. `confirmed_by` insaan — llm /
  agent / auto / system / bot / strategy ids reject (`confirmation_actor_not_human`).
  Order digest 08.03 plan ka `digest` hai — plan badla to mismatch.
- **Routing checks, fixed order** (sab pass chahiye, koi short-circuit nahi):
  `order_plan` → `plan_freshness` → `pretrade_verdict` → `kill_switch` → `mode_gate` →
  `confirmation` → `broker_config` → `quote` → `slippage` → `spread` → `idempotency` →
  `broker_status` (live) → `broker_bridge` (live). Ek bhi fail → `status: blocked`, koi
  broker call nahi.
- **Paper mode** (default; mode record missing bhi paper): broker call nahi; simulated fill
  = quote ka ask (long) / bid (short), `fill_basis: simulated_quote`, `fill_id: simfill-…`;
  `mode: paper`, `broker_called: false`. Quote na ho to block (`quote_unavailable`).
- **Live mode** (`micro_live` / `live`): 08.09 gate verdict `live_allowed: true` **isi order
  digest** ke liye, arm armed, kill switch clear, `broker_trade_allowed` pass, bridge ready,
  confirmation valid — phir `order_send` request: action `TRADE_ACTION_DEAL`, broker symbol,
  lots, buy/sell type, side price, `sl`/`tp`, deviation points, magic `80404`, comment
  `order_id`, `type_filling` policy. Response (`retcode`, `order`, `deal`, `volume`,
  `price`) record; `10008/10009/10010` → `status: sent` + `fill_ref`; warna `status:
  rejected` + `broker_rejected` (`broker_timeout` 10012, `broker_trade_not_allowed`
  10017/10026/10027). Bridge None/raise/init fail → fail-closed reject/block.
- **Broker bridge** (`broker_bridge.py`): read-only (`terminal_status`, `account`,
  `positions`, `orders`, `deals`, `tick`, `symbol`) + `send_order`, `cancel_order`.
  Lazy `import MetaTrader5`; `initialize()` / `ready()` check; `order_send` `None` ya raise
  → explicit unavailable dict (never guessed success); no retries; login masked.
- **Slippage / spread caps**: `max_slippage_bps` 10 (plan entry vs live side price),
  `max_spread_bps` 2.5 (quote bid/ask), `max_quote_age_seconds` 60.
- **Idempotency**: prior routing record `sent`/`simulated` → `duplicate_routing`; prior
  `blocked`/`rejected` retry ho sakti hai.
- **Audit**: har attempt 08.10 ledger mein `send_attempt` (send se pehle; write fail →
  `audit_unavailable`, send nahi) aur `broker_response` (response ke baad); deterministic
  `event_id`s, actor `service:order_routing`.
- Routing record `routing/<date>/<order_id>.json` (`apex.order.routing/v1`).

## Spec — record schema `apex.order.routing/v1`

Required keys (registered in `_shared/records.py`): `order_id`, `intent_ref`,
`instrument`, `broker_symbol`, `as_of`, `evaluated_at`, `available`, `status`, `mode`,
`blocked_by[]`, `order_digest`, `confirmation`, `checks[]`, `request`, `response`,
`fill_ref`, `spec`, `limits`, `digest` — plus `plan`, `inputs`, `audit`.

Nullable (via `NULLABLE_BY_SCHEMA[ORDER_ROUTING]`, for blocked / plan-missing records):
`intent_ref`, `broker_symbol`, `order_digest`, `confirmation`, `request`, `response`,
`fill_ref`.

**Status values:** `simulated` (paper fill) · `sent` (broker accepted) · `rejected`
(broker reject / bridge failure) · `blocked` (gate fail — koi broker call nahi).

**Writes:** `confirmations/<order_id>.json` (only via `--confirm`), `routing/<date>/<order_id>.json`,
audit events in `../10_audit/audit`.

| Key | Kya |
|---|---|
| `order_id`, `intent_ref`, `instrument`, `broker_symbol`, `order_digest` | 08.03 plan se identity + digest pin |
| `as_of`, `evaluated_at`, `available`, `status`, `mode` | evaluation day, instant, outcome, paper/live |
| `blocked_by[]` | priority-sorted reason codes (blocked/rejected) |
| `confirmation` | validation snapshot: decision, confirmed_by, timestamps, digest, `valid` |
| `checks[]` | 13 gate rows `{name, status, reason, detail, value}` in fixed order |
| `request` | paper simulate summary ya live MQL5 `order_send` request |
| `response` | paper `{simulated: true, broker_called: false}` ya broker `retcode`/`deal`/`order` |
| `fill_ref` | paper simulated fill ya broker deal reference (`fill_id`, price, volume, tickets) |
| `plan`, `inputs`, `audit` | plan snapshot, input availability, audit event ids |

`apex.order.confirmation/v1` required keys: `order_id`, `order_digest`, `confirmed_by`,
`confirmed_at`, `expires_at`, `decision`, `note`, `mode`, `digest`, `spec` (nullable:
`order_id`, `note`, `mode`, `expires_at`).

## Logic design (step-by-step)

1. **Inputs** `plan`, `pre_trade`, `confirmation`, `mode_state`, `kill_switch`, optional
   `quote`, `broker_config`, `prior_route`, `bridge`, `audit_append`, `as_of`, `at`.
   `moment = at` (default 12:00 UTC on `as_of`); no wall clock.
2. **Order plan check** — plan dict non-empty, `status == planned`, `available != false`,
   side ∈ long/short, lots > 0, entry > 0, stop > 0, broker_symbol present → warna
   `plan_missing` / `plan_not_planned` / `plan_invalid`.
3. **Plan freshness** — plan `as_of` ≤ day aur `max_plan_age_days` (1) → warna
   `plan_stale` / `plan_future`.
4. **Pre-trade binding** — 08.01 record present, status evaluated, verdict
   `approved`/`resized`, same `order_id`, `approved_lots == plan.lots` → warna
   `pretrade_missing` / `pretrade_not_approved` / `pretrade_order_mismatch` / `lot_mismatch`.
5. **Kill switch** — state present & available, `armed` false / status clear,
   `cancel_open_orders` false → warna `kill_switch_unavailable` / `kill_switch_armed` /
   `kill_switch_cancel_signal`.
6. **Mode gate** — mode missing/invalid → `paper` (pass); `paper` → pass; live modes →
   `live_allowed is True`, `arm.armed is True`, `request.order_digest == order_digest` →
   warna `mode_gate_live_not_allowed`.
7. **HITL confirmation** — digest recompute match (tamper), decision approve, confirmed_by
   human, order_digest = plan digest, `confirmed_at <= now <= expires_at` (default TTL 15
   min) → warna `confirmation_missing` / `confirmation_tampered` /
   `confirmation_not_approved` / `confirmation_actor_not_human` /
   `confirmation_digest_mismatch` / `confirmation_expired`.
8. **Broker config** — instrument symbol config present, plan `broker_symbol` match,
   lots within `volume_min..volume_max` and on `volume_step` → warna
   `broker_config_unavailable` / `broker_symbol_mismatch` / `lots_out_of_bounds`.
9. **Quote** — bid/ask > 0, ask ≥ bid, timestamp present, age ≤ 60 s, future nahi → warna
   `quote_unavailable` / `quote_invalid` / `quote_stale`. Side price = ask (long) / bid
   (short).
10. **Slippage** — |side price − plan entry| / plan entry × 10000 ≤ 10 bps → warna
    `slippage_exceeded`.
11. **Spread** — (ask − bid) / mid × 10000 ≤ 2.5 bps → warna `spread_too_wide`.
12. **Idempotency** — prior route sent/simulated → `duplicate_routing`; blocked/rejected
    retry allowed.
13. **Broker status (live only)** — mode state check `broker_trade_allowed` passed (ya
    evidence broker trade_allowed true) → warna `broker_trade_not_allowed` / unavailable.
14. **Bridge ready (live only)** — bridge present, `ready()` ok (initialize + terminal
    connected + trade_allowed) → warna `broker_unavailable`.
15. **Blocked path** — koi bhi block → `status: blocked`, priority-sorted `blocked_by`,
    `send_attempt` audit event (status blocked), **koi broker call nahi**, record finalize.
16. **Audit before send** — `send_attempt` append; failure → `blocked` (`audit_unavailable`),
    send nahi.
17. **Paper** — simulated fill at side price, `fill_id` deterministic, `request` simulate
    summary, `response.simulated true`, `broker_response` audit, `status: simulated`.
18. **Live** — `order_send` request build (buy/sell, symbol, volume, price, sl, tp,
    deviation points, magic, comment order_id, type_filling) → `bridge.send_order` →
    retcode map (`10008/10009/10010` sent + fill_ref, warna rejected) → `broker_response`
    audit → record finalize.
19. **Finalize** — `blocked_by` priority sort, `spec`, `limits`, `digest` = sha256 over
    record without digest; `publish_one(..., ORDER_ROUTING, routing/<date>/<order_id>.json)`.

**Look-ahead kyun nahi:** koi fit/forecast nahi — sirf `as_of` tak ka plan, `at` par
evaluated freshness aur explicit quote; future/stale inputs refuse. Deterministic.

## Check

```
python _tools/run_order_routing.py --date 2026-12-24
python _tools/run_order_routing.py --date 2026-12-24 --quote quote.json
python _tools/run_order_routing.py --confirm --order-id <order_id> --confirmed-by abubakar --note "approved"
python -m unittest tests.test_order_routing
```

- Koi bhi gate missing (pre-trade approved, confirmation, kill clear, mode) → `blocked`,
  broker `order_send` call nahi (test mock se pin)
- Confirmation digest plan se match; tamper/expired/non-human reject
- Paper mode mein broker call nahi hota — simulated fill; bridge mock ka call count 0
- Live mode default paper + `live_allowed` false par band; live happy path mock bridge par
  request fields pin + `sent`; broker reject → `rejected`
- Aaj: koi approved order nahi → koi routing record nahi

## Code

| File | Kaam |
|---|---|
| `order_routing.py` | `RoutingPolicy`, `RoutingSpec`, `make_confirmation`, `confirmation_digest`, `check_confirmation`, `plan_digest`, `build_order_request`, `route_order`, `is_human_actor` |
| `broker_bridge.py` | `MT5Bridge` (`ready`, `terminal_status`, `account`, `positions`, `orders`, `deals`, `tick`, `symbol`, `send_order`, `cancel_order`), `retcode_text`, `RETCODE_TEXT`, `BridgeUnavailable` |
| `../../_tools/run_order_routing.py` | plan + pre-trade + confirmation + mode + kill switch + quote → `routing/<date>/<order_id>.json`; `--confirm` → `confirmations/<order_id>.json`; audit via 08.10 |
| `../../tests/test_order_routing.py` | 88 tests (confirmation, blocked gates, paper simulation, live mock bridge, bridge normalisation, schema, real captures) |

## Evidence — 2026-12-29 run (2026-12-24 captures)

```
$ python _tools/run_order_routing.py --date 2026-12-24
no approved order plans for 2026-12-24 — nothing to route
  07.10 EURUSD 2026-12-24: decision no_trade | intents 0 | reason no_validated_strategy
  07.10 XAUUSD 2026-12-24: decision no_trade | intents 0 | reason no_validated_strategy

$ python -m unittest tests.test_order_routing
Ran 88 tests — OK
```

Aaj ka expected output: koi approved order nahi (07.10 `intents: []`, 08.03 orders folder
khali) → 0 routing records, 0 confirmations, 0 audit events. Worked example in tests
(fixture, not a live capture): EURUSD long 0.05 lots, plan entry 1.0851, quote bid 1.0850 /
ask 1.0851 → paper `simulated` at 1.0851 (`simfill-…`); same plan in live mode with
`live_allowed` + confirmation + mock bridge `retcode 10009` → `sent`, `fill_ref` deal
`535084512`, `order_send` symbol `EURUSDm`, sl `1.07425`, tp `1.0950`, deviation 109 points,
magic 80404, comment `order_id`.

## Failure modes

| Kya | Rok |
|---|---|
| Bina insaan confirmation live order | confirmation record digest-pinned + TTL; paper mein bhi zaroori |
| LLM confirmation bana de | `confirmed_by` insaan id; `make_confirmation` non-human reject; LLM ka koi tool nahi |
| Duplicate send (retry) | `order_id` idempotency; prior sent/simulated → `duplicate_routing` |
| Gate bypass / partial gate | routing checks fixed order, all run, fail-closed; audit write mandatory before send |
| Paper fill ko live samajhna | har record `mode` tag; fill_ref `mode`/`fill_basis`; paper mein bridge call count 0 |
| Plan badal kar confirmation reuse | `order_digest` = 08.03 plan digest; mismatch → block |
| Slippage zyada / spread wide / stale quote | policy caps + quote freshness; block |
| Broker disconnect / `order_send` None | bridge fail-closed dict → rejected/blocked `broker_unavailable`; no retry |
| Audit ledger fail | send se pehle `send_attempt` write fail → `audit_unavailable`, send nahi |
| Wrong broker symbol | plan + broker config symbol map match; warna `broker_symbol_mismatch` |
| Lots approved se mukhtalif | pre-trade `approved_lots == plan.lots`; warna `lot_mismatch` |

## Status

`implemented` — `order_routing.py` + `broker_bridge.py` + `_tools/run_order_routing.py` +
`tests/test_order_routing.py` (88 tests) + `apex.order.routing/v1` and
`apex.order.confirmation/v1` in `_shared/records.py`. Today: 0 order plans → nothing
routed; default mode paper; no live send path without gate + human confirmation. Order: 8/10.
