---
title: 08.03 — Order Construction
component: order_construction
layer: 08
status: implemented
updated: 2026-12-29
---

# 08.03 — Order Construction

## Kaam

Layer 07 ke trade intent (proposal) ko ek **concrete, broker-ready order plan** mein badalna:
broker symbol (`EURUSDm` / `XAUUSDm`), side, lots, entry type (market / limit), entry
price, stop-loss aur take-profit **price levels** (intent mein sirf `stop_bps` /
`invalidation_return_pct` hai), expiry, aur deterministic `order_id` (idempotency key).
Yeh **plan** hai — bhejta nahi. Pure Python, zero LLM, fail-closed.

## Research basis

| Baat | Kahan se |
|---|---|
| Portfolio target → Pre-Trade Risk → Execution Strategy → Order Lifecycle | `notion_research/layer08` §6 (connection), §8 (lifecycle) |
| Broker symbol suffix `m`, point≠pip, contract size instrument-specific | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json`; `../../00_acquisition/01_source_registry/sources/mt5.md` |
| Intent mein entry `next_bar_close`, stop `stop_bps`, expiry days; price stop Layer 08 ka kaam | `../../07_strategy/10_decision_gate/CONTEXT.md` (`invalidation.basis`, `entry.type`) |
| Size: `notional`, `risk_pct`, `lots`, `lots_available` | `../../07_strategy/07_position_sizing/CONTEXT.md`; `../../07_strategy/10_decision_gate/CONTEXT.md` (`size`) |
| Volume min/step/max broker config se | `exness.json` (`volume_min 0.01`, `volume_step 0.01`, `volume_max 200`) |
| Duplicate orders rokna — idempotency | `notion_research/layer08` §8 ("duplicate orders"; control: idempotency) |
| Cost-aware execution plan (TWAP vs immediate, limit vs market) | `../../../docs/agno-layer-research.md` Layer 08 ("Execution agent ka kaam sirf order plan karna... actual place_order approve hone ke baad") |

## Research — jo data sach mein maujood hai (2026-12-29 run)

| Cheez | Halat | Construction mein |
|---|---|---|
| 07.10 intents | **Maujood**, `2026-12-24` dono instruments `no_trade` + `intents: []` | koi order plan nahi banta → status `no_intents` |
| Intent `size` | `notional`, `risk_pct`, `notional_pct`, `lots` (aaj null), `lots_available: false` | lots broker config + notional/contract size se compute; risk_pct cross-check `unavailable` (equity nahi) |
| Intent `invalidation` | `stop_bps` (EURUSD 1w 95.95 bps, XAUUSD 1w 504.72 bps — no_trade horizons ka evidence) + `return_pct` | stop price = entry ± stop_bps, broker digits par round |
| Intent `entry` | `type: next_bar_close` (note: "Layer 08 selects venue/price") | market order; limit sirf tab jab intent limit price de |
| Intent `expiry` | `days` (5 / 21 / 63) — "trading-day calendar is Layer 08" | `trading_calendar.add_business_days`, weekend skip; holidays load nahi → flagged |
| Broker config | **Maujood** — EURUSD: 5 digits, point 0.00001, contract 100,000, vol 0.01/0.01/200; XAUUSD: 3 digits, contract 100, same vol limits | broker symbol + stop rounding + lot limits |
| Cost model (07.06) | **Maujood** dono instruments (2026-12-20) | record mein context; order type default market |
| Trading calendar | **Maujood** — `add_business_days`; holiday file load nahi | expiry weekdays se; `holidays_loaded: false` |
| Live quote / tick | **Nahi** — MT5 live only, koi capture nahi | optional `--quote` se; na ho to `price_unavailable` — price invent nahi |
| Account equity | **Nahi** | `risk.risk_pct` null + `risk_pct_available: false` (number invent nahi) |

Aaj ka expected output: intents khali → `status: no_intents`, koi order plan nahi likha jata.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Trade intent (07.10) | `../../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` | primary — `intents[]` |
| Broker config | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` | primary |
| Instrument registry | `../../01_integrity/07_instrument_intel/instruments/registry.json` | reference only (broker config wins) |
| Cost model (07.06) | `../../07_strategy/06_cost_model/cost/<instrument>/<date>.json` | context only |
| Trading calendar | `../../01_integrity/08_trading_calendar/trading_calendar.py` (`add_business_days`) | expiry days |
| Live quote | MT5 `symbol_info_tick()` capture via `--quote` (`{instrument: {bid, ask, time}}`) | haan — na ho → `price_unavailable` |

## Does

- Intent block se: `instrument`, `horizon`, `direction` (`long`/`short`), `strategy_id`,
  `size.notional`, `size.lots`, `invalidation.stop_bps`, `expiry.days`, `entry.type`
- **Order ID** (idempotency key): `"ord-" + sha256(canonical JSON of (instrument, horizon,
  direction, strategy_id, as_of, intent_digest))[:16]`. Same intent → same id (retry is not
  a second order); quote change does not change the id.
- **Broker symbol** broker config se (`EURUSD` → `EURUSDm`); missing symbol/config → fail-closed.
- **Lots**: explicit positive `size.lots` wins; warna `notional ÷ (contract_size × entry)`;
  `volume_step` par neeche floor; `volume_min` se kam → `lot_below_min` (kabhi upar round
  nahi); `volume_max` se zyada → cap + reason `lot_above_max` (status `planned`).
- **Entry price**: long ask, short bid (quote ke dono sides zaroori, ask ≥ bid, stale/future
  quote refuse). Limit intent limit price deta hai tab hi.
- **Stop price**: long `entry × (1 − stop_bps/10000)`, short `entry × (1 + stop_bps/10000)`,
  broker `digits` par half-up round; rounding ke baad protective side check fail ho →
  `stop_unavailable` (`stop_rounding_collapse`).
- **Take-profit**: optional `take_profit_bps` agar intent de; warna null.
- **Notional**: `lots × contract_size × entry`.
- **Risk block**: stop distance, risk per lot, risk amount; `risk_pct` cross-check `unavailable`
  (account equity capture nahi).
- **Expiry**: `as_of + expiry.days` business days (weekend skip); holidays loaded nahi →
  `holidays_loaded: false` flag.
- **Order type**: `next_bar_close` → `market` (policy default); `limit` sirf price ke saath.
- Output record mein har field + `broker_symbol` + `digest`; pre-check `checks[]` rows.

## Spec — record schema `apex.order.plan/v1`

Required keys: `order_id`, `intent_ref`, `instrument`, `broker_symbol`, `as_of`,
`available`, `status`, `side`, `order_type`, `lots`, `notional`, `entry`, `stop`,
`take_profit`, `expiry`, `risk`, `reason_codes`, `digest`, `spec`, `limits`.

**Nullable** (via `_shared/records.py` `NULLABLE_BY_SCHEMA[ORDER_PLAN]`, for rejected /
`no_intents` / `unavailable` records): `intent_ref`, `broker_symbol`, `side`, `order_type`,
`lots`, `notional`, `entry`, `stop`, `take_profit`, `expiry`, `risk`.

**Writes:** `orders/<date>/<order_id>.json` — sirf `status: planned` records likhe jate hain.

**Status values:** `planned` · `no_intents` · `price_unavailable` · `lot_below_min` ·
`lot_invalid` · `stop_unavailable` · `expiry_missing` · `intent_invalid` ·
`broker_config_unavailable` · `unavailable` (07.10 record missing / stale / future).

| Key | Kya |
|---|---|
| `order_id`, `intent_ref`, `instrument`, `as_of` | identity + link (`intent_ref` = `instrument\|horizon\|strategy_id\|direction\|date`) |
| `available`, `status`, `reason_codes` | decision record available + plan outcome + priority-sorted codes |
| `side`, `order_type`, `broker_symbol` | `long`/`short`, `market`/`limit`, broker symbol |
| `lots`, `notional` | broker-step valid lots + quote-currency notional |
| `entry`, `stop`, `take_profit` | dicts: `entry{type, price, bid, ask, quote_time, source}`, `stop{price, bps, digits}`, `take_profit{price}` or null |
| `expiry` | `{date, days, rule, calendar_source, holidays_loaded}` |
| `risk` | `{stop_distance_price, stop_bps_requested, stop_bps_effective, risk_per_lot, risk_amount, currency, risk_pct, risk_pct_available, risk_pct_reason}` |
| `checks[]` | pre-check rows (`intent`, `order_type`, `broker`, `quote`, `stop`, `lots`, `expiry`) |
| `intent`, `broker`, `inputs` | canonical intent snapshot, broker spec used, input availability |
| `digest`, `spec`, `limits` | tamper digest + policy/spec + caveats |

Rejected / blocked statuses (not written): everything except `planned`.

## Logic design (step-by-step)

1. **Decision freshness**: 07.10 record `as_of` `<= date` aur `max_source_age_days` (7)
   ke andar; missing/`available: false` → `unavailable` (`intent_unavailable`), stale →
   `unavailable` (`intent_stale`), future → `unavailable` (`intent_future`).
2. **No intent** — `decision != propose` ya `intents: []` → ek `no_intents` record
   (`order_id: no_intents-<instrument>-<date>`, reason `no_intent`), koi file nahi.
3. **Har intent par** (sab checks chalti hain, pehla failure short-circuit nahi karta):
   - intent shape: instrument match, direction `long`/`short`, size block
   - order type: `next_bar_close` → `market`; `limit` sirf positive price ke saath; warna
     `order_type_invalid`
   - broker spec: symbol map, `broker_symbol`, `digits`, `contract_size`, `volume_min/step/max`
     valid; warna `broker_config_unavailable` / `broker_symbol_missing` / `broker_spec_invalid`
   - quote: bid/ask > 0, ask ≥ bid, timestamp fresh (≤ 60 s) aur future nahi; long → ask,
     short → bid; warna `price_unavailable` (`quote_unavailable`/`quote_invalid`/`quote_stale`)
   - lots: explicit `size.lots` else notional ÷ (contract × entry); floor to step; min reject;
     max cap; warnings `step_rounded` / `lot_above_max`
   - stop: `entry × (1 ∓ stop_bps/10000)` digits par half-up round; protective side check
   - take-profit: optional `take_profit_bps`
   - notional + risk block (stop distance, risk/lot, risk amount; risk_pct `unavailable`)
   - expiry: `as_of + days` business days; days missing → `expiry_missing`
   - reasons unique + priority sort; koi blocking reason nahi → `planned`
4. **Identity**: `intent_ref` (08.01 ke saath consistent) + deterministic `order_id`;
   `digest` = sha256 of record (digest field chhod kar).
5. **Write**: `planned` records `orders/<date>/<order_id>.json` (schema validate karke);
   baqi print only.

**Look-ahead kyun nahi:** koi fit/forecast nahi. Sirf `as_of` tak ka 07.10 record aur
`--at` par fresh quote; future/stale inputs refuse. Pure arithmetic + lookup — deterministic.

## Check

```
python _tools/run_order_construction.py --date 2026-12-24
python -m unittest tests.test_order_construction
```

- Same intent → same `order_id`; retry doosra order nahi
- Lots broker step/max/min ke andar; min se neeche kabhi upar round nahi
- Stop price side ke saath sahi taraf; broker digits par rounded
- Broker symbol (`EURUSDm`) plan mein, canonical `EURUSD` intent mein
- Aaj: `no_intents`, koi order plan nahi

## Code

| File | Kaam |
|---|---|
| `order_construction.py` | `OrderConstructionPolicy`, `OrderConstructionSpec`, `broker_spec`, `quote_price`, `compute_lots`, `compute_stop`, `compute_take_profit`, `expiry_date_for`, `order_id_for`, `construct_order`, `order_plans` |
| `../../_tools/run_order_construction.py` | captures + optional quote → `orders/<date>/<order_id>.json` |
| `../../tests/test_order_construction.py` | 52 tests (broker, quote, lots, stop, expiry, identity, schema, real captures) |

## Evidence — 2026-12-29 run (2026-12-24 captures)

```
$ python _tools/run_order_construction.py --date 2026-12-24
EURUSD: status no_intents | order_id no_intents-EURUSD-2026-12-24 | side None | broker_symbol None | lots None | reasons ['no_intent'] | checks 0
    not written: no planned order
XAUUSD: status no_intents | order_id no_intents-XAUUSD-2026-12-24 | side None | broker_symbol None | lots None | reasons ['no_intent'] | checks 0
    not written: no planned order
records written: 0

$ python -m unittest tests.test_order_construction
Ran 52 tests — OK
```

Worked example (test fixture, not a live capture): EURUSD long, notional 5800, quote
bid 1.0850 / ask 1.0851, stop_bps 100, expiry 5 days → `planned | EURUSDm | lots 0.05 |
entry 1.0851 | stop 1.07425 | notional 5425.5 | expiry 2026-12-31`. The same plan feeds
`01_pre_trade_risk._price_stop_check` (`pass`, 95.94 bps) and `_lot_size` (`pass`, 0.05).
No quote on disk today, so a real proposed intent would come back `price_unavailable`.

## Failure modes

| Kya | Rok |
|---|---|
| Canonical symbol broker par bhej dena (`EURUSD` vs `EURUSDm`) | broker config se symbol map; missing symbol → fail-closed |
| Point ko pip samajhna | broker config digits/point; stop bps se price, digits par round |
| Lot size broker limits se bahar | volume min/step/max validate + floor + cap; min reject (kappa round nahi) |
| Same intent par do order | deterministic `order_id` idempotency key |
| Price stop missing (sirf bps) | stop price yahan banta hai; na ban sake to `stop_unavailable` |
| Stop rounding se entry par aa jaye | protective side re-check → `stop_rounding_collapse` |
| Expiry calendar ghalat | `add_business_days` weekend skip; holidays load na hon to flag |
| Intent stale/future | `as_of` freshness check → `unavailable` |
| Quote na ho / stale ho | `price_unavailable`; price invent nahi |
| Equity na ho to risk_pct guess karna | `risk_pct: null`, `risk_pct_available: false` |

## Status

`implemented` — plan builder + record schema `apex.order.plan/v1` + run tool + 52 tests.
Today's real captures: both instruments `no_intents`, 0 order plans written — the expected
answer. Order: 3/10; wave 2 (with 08.02 stress_margin, 08.10 audit).
