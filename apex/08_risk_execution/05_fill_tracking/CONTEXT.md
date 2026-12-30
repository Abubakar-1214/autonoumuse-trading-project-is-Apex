---
title: 08.05 — Fill Tracking
component: fill_tracking
layer: 08
status: implemented
updated: 2026-12-29
---

# 08.05 — Fill Tracking

## Kaam

Broker se **fills/deals** padhna aur unhe order se link karna: kitna fill hua, kis price par,
kab, kitna slippage, commission/swap — aur paper mode ke simulated fills alag rakhna.
Fill record lifecycle state machine (08.06) aur reconciliation (08.07) ko feed karta hai.
Pure Python, zero LLM, fail-closed.

Jawab jo yeh component deta hai: "bheja hua order kitna fill hua, kis price par, intended
price se kitna hata, aur agar pata nahi to woh `unknown` hai — 'no fill' nahi."

## Research basis

| Baat | Kahan se |
|---|---|
| Execution quality: spread, commission, swap, slippage, impact, rejects, requotes, latency; independent fill reconciliation + full fee accounting; implementation shortfall | `notion_research/layer08` §7 |
| Trade lifecycle: broker API events, fills, account updates → canonical order/position state | `notion_research/layer08` §8 |
| Swap points / spread observed broker config se | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` |
| Cost model (round-trip bps, slippage bps) se slippage compare | `../../07_strategy/06_cost_model/CONTEXT.md` |
| MT5 deals API (`history_deals_get`) aur deal fields (`ticket`, `order`, `time`, `type` 0/1, `entry` 0..3, `volume`, `price`, `commission`, `swap`, `fee`, `symbol`, `comment`, `magic`, `position_id`) | `../../_tools/mt5_probe.py`; `../../00_acquisition/01_source_registry/sources/mt5.md` |
| 08.04 routing record: `status` `sent`/`simulated`/`rejected`/`blocked`, `request` (`volume`, `price`, `side`/`type`, `symbol`, `magic`, `comment`), `fill_ref` (`fill_id`, `price`, `volume`, `fill_basis`, `retcode`) | `../04_order_routing/CONTEXT.md`; `../04_order_routing/order_routing.py` |

## Research — jo data sach mein maujood hai (2026-12-29 run)

| Cheez | Halat | Fill tracking mein |
|---|---|---|
| Deals / fills | **Nahi** — MT5 `history_deals_get()` live only, disk par koi capture nahi | `deals: None` → `unavailable`; expected order ho to status `deals_unavailable` |
| Routing records (08.04) | **Nahi** — `04_order_routing/routing/<date>/` folder absent (0 orders sent) | expected order list khali → koi `pending`/`unknown` row nahi |
| Existing fill log | **Nahi** — `fills/` folder absent (0 fills) | `fills/<date>.jsonl` khali; idempotent resume ke liye loader maujood |
| 07.10 decision | **Maujood** — dono instruments `no_trade`, `intents: []` | koi order expected nahi → aaj ka jawab `no_fills`, 0 records |
| Broker config | **Maujood** — `exness.json`: `EURUSD→EURUSDm`, `XAUUSD→XAUUSDm`, `volume_step 0.01`, digits 5/3 | symbol map + partial-fill tolerance |
| Cost model (07.06) | **Maujood** dono instruments — `base.slippage_bps` (EURUSD 1.0 estimated) | execution quality ka benchmark |
| Commission schedule | **Nahi** — broker config mein commission field nahi | fill ka missing commission `null` + `fee_basis.unavailable` (zero nahi) |
| Paper fill | simulated (08.04 se, `fill_basis: simulated_quote`, `simulated: true`) | same pipeline, `mode: paper`, alag count |
| Account / positions | **Nahi** | yeh component ko un ki zaroorat nahi |

Aaj (2026-12-24 captures): 0 expected orders, 0 fills, deals source unavailable →
`status: no_fills`, `available: false`, reason `no_orders_and_no_deals_source`,
**0 records likhe jate hain**. Pehla fill paper mode se aayega.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Routing records (08.04) | `../04_order_routing/routing/<date>/*.json` | expected orders (primary link) |
| Existing fills | `fills/<date>.jsonl` (idempotent resume) | resume |
| Broker config | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` | symbol map, volume_step |
| Cost model (07.06) | `../../07_strategy/06_cost_model/cost/<instrument>/<date>.json` | slippage benchmark |
| Deals capture | `--deals <json>` — MT5 `history_deals_get` shape (list or `{deals: [...]}`) | **haan** — na ho to source unavailable |
| Paper fills | `--fills <json>` — simulated fill records (list or `{fills: [...]}`) | **haan** |
| Extra orders | `--orders <json>` — routing shape ya `{order_id, instrument, side, lots, requested_price, sent_at, mode}` | **haan** |

## Does

- **Fill record** per deal (schema `apex.fill.record/v1`): `fill_id` (`fill_id`, ya
  `deal-<ticket>`, ya deterministic `fill-<digest>` for paper), `order_id`, `mode`,
  `instrument`, `broker_symbol`, `side`, `lots`, `price`, `commission`, `swap`, `fee`,
  `fee_basis`, `deal_time`, `retcode`, `status`, `slippage_bps` (requested vs fill),
  `fill_basis` (`broker_deal` / `simulated_quote`), `deal_entry`, `latency_ms`,
  `linked` / `link_basis` / `orphan` / `orphan_reason`, `flags[]`.
- **Symbol map**: broker symbol (`EURUSDm`) → canonical `EURUSD` via broker config;
  missing symbol → instrument `null` + `instrument_unknown` flag (record kept).
- **Link**: explicit `order_id` → deal comment (exact or unique `ord-…` token) → magic
  (only jab exactly one known order ka wohi magic ho). Unmatched deal record hota hai aur
  `orphan_fill` flag ke saath rehta hai — silently drop nahi hota. Comment ka unknown
  `ord-…` token `order_id` ban jata hai, `orphan: true`.
- **Partial fills**: entry deals (`entry == in` / deal type 0=in) cumulate karte hain;
  `filled_lots`, `remaining_lots`, `overfill_lots`, volume-weighted `avg_fill_price`.
  Order `filled` tab jab `filled_lots >= order_lots − 0.5 × volume_step`; `partial` jab
  kam; `overfilled` jab `> order_lots + tolerance` (flag `overfill`); order lots unknown →
  kabhi `filled` nahi (flag `order_lots_unavailable`).
- **Slippage**: entry deal ke liye requested price (order ke `request.price` / plan
  `entry.price` / fill ka `requested_price`) vs fill price. Buy: `(fill − requested)/requested × 10000`;
  sell: `(requested − fill)/requested × 10000`; **positive = cost**. Requested price na ho
  → `slippage_bps: null` + reason `requested_price_unavailable` (0 invent nahi). Exit deal
  → null + `not_entry_deal`.
- **Fees**: jo field deal mein maujood ho woh number (0.0 bhi provided); jo missing ho woh
  `null` + `fee_basis.<field>: unavailable` + flag `fee_unavailable` — zero assume nahi.
- **Latency**: `deal_time − sent_at` (routing record ka `sent_at`/`evaluated_at`); missing
  → null + `sent_at_unavailable`; send se 60 s se zyada pehle → null + `deal_before_send`.
- **Idempotency**: `fill_id` unique; same deal dobara (input mein ya existing log mein) →
  skip, `duplicates_skipped` count; no double count.
- **Statuses** (day report): `no_fills`, `filled`, `partial`, `deals_unavailable`.
  - Deals source `None` + expected orders → `deals_unavailable`, har order `unknown`
    (`unknown: true`, flag `deals_unavailable`) — reconciliation query kare.
  - Deals source `None` + koi expected order nahi → `no_fills` (`available: false`).
  - Deals available, fills nahi → `no_fills`.
  - Fills hain aur koi order pending/partial/unknown/overfilled/orphan → `partial`.
  - Sab known orders `filled` aur koi unlinked fill nahi → `filled`.
- **Order aggregation** (`fills/<order_id>.json`, `scope: order`): order lots vs filled,
  remaining, fill count, avg fill price, weighted slippage, status, flags.
- **Execution quality** (`grades/<date>.json`, `apex.fill.quality/v1`): slippage
  `n/mean/median/p95/worst/best`; per-instrument breakdown; realised mean vs 07.06
  `base.slippage_bps` (`excess_bps`, ya `cost_model_unavailable`); rejects count
  (malformed deal reject + routing `rejected`; `blocked` alag); latency stats; fees —
  total sirf jab complete ho, warna null.
- **Rejected inputs**: malformed deal (no time / volume ≤ 0 / price ≤ 0 / unknown basis /
  no id) fill nahi banta; `rejected[]` + `summary.fills_rejected` mein reason ke saath
  report hota hai.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Kahan likha jata hai |
|---|---|---|
| `apex.fill.record/v1` | `fill_id`, `order_id`, `mode`, `instrument`, `broker_symbol`, `side`, `lots`, `price`, `commission`, `swap`, `fee_basis`, `deal_time`, `retcode`, `status`, `slippage_bps`, `fill_basis` | `fills/<date>.jsonl` (ek JSON line per fill) |
| `apex.fill.report/v1` | `as_of`, `available`, `status`, `fills`, `by_order`, `summary`, `reason`, `spec`, `limits` | `fills/<date>.json` (day report, `scope: day`), `fills/<order_id>.json` (order aggregate, `scope: order`) |
| `apex.fill.quality/v1` | `as_of`, `available`, `status`, `slippage`, `cost_vs_model`, `rejects`, `per_instrument`, `reason`, `spec`, `limits` | `grades/<date>.json` |

`NULLABLE_BY_SCHEMA[FILL_RECORD]`: `order_id`, `instrument`, `broker_symbol`, `side`,
`commission`, `swap`, `retcode`, `slippage_bps` — unlinked deal ya missing field par record
phir bhi valid rehta hai (null ka matlab `unavailable`, zero nahi).

**Writes:** `fills/<date>.jsonl` (append-only), `fills/<order_id>.json`,
`fills/<date>.json`, `grades/<date>.json` — sirf tab jab fills ya expected orders hon;
`no_fills` / `deals_unavailable` par kuch nahi likha jata.

**Status values:** `no_fills` · `filled` · `partial` · `deals_unavailable`.
**Order statuses:** `filled` · `partial` · `pending` · `unknown` · `overfilled`.

## Logic design (step-by-step)

1. **Orders load** — routing records + optional `--orders`; `normalize_order` nikalta hai
   `order_id`, instrument/broker symbol, side (`long`/`short`; MT5 `type` 0/1 bhi),
   lots (`lots` / `request.volume`), `requested_price` (`request.price`, plan
   `entry.price`, ya explicit), `sent_at` (`sent_at` / `submitted_at` / `evaluated_at`),
   `mode`, `magic`, `status`. `blocked` / `rejected` routes expected-fill list se bahar
   (rejects count mein). Duplicate order_id skip.
2. **Fill parse** (`build_fill`) — har deal / paper fill: basis (`broker_deal` vs
   `simulated_quote`), `deal_time` (ISO / epoch sec / ms), `lots` (`volume` / `lots`),
   `price`, symbol → canonical instrument, side, `deal_entry` (`entry` 0..3, ya
   `simulated_quote` default `in`), explicit `requested_price`. Invalid → reject row.
3. **Link** — explicit `order_id` → comment match → unique magic. Nahi mila to
   `order_id: null` + `unlinked_fill`; comment ka unknown `ord-…` → `orphan_fill`.
4. **Context apply** — order se missing fields (instrument/symbol/side/mode/requested
   price/sent time); mismatches flag (`instrument_mismatch`, `mode_mismatch`); fees
   presence se `fee_basis`; flags for missing side/entry/instrument.
5. **Slippage** — entry deal + requested price + side → bps (positive = cost); warna null
   + reason.
6. **Latency** — `deal_time − sent_at`; clock skew se pehle → `deal_before_send`.
7. **Dedupe** — existing fills (`fills/<date>.jsonl`) + new fills; `fill_id` unique; new
   ids track; sort `(deal_time, fill_id)`.
8. **Aggregate** — per order: entry deals cumulate; `avg_fill_price` lot-weighted;
   tolerance = `0.5 × volume_step`; status `filled` / `partial` / `overfilled` /
   `pending` / `unknown`; deals unavailable + expected order → `unknown`.
9. **Day status** — `deals_unavailable` (expected orders, no source) > `no_fills` (koi
   fill nahi) > `partial` (kuch pending/partial/unknown/orphan/unlinked) > `filled`.
10. **Quality** — slippage stats, per-instrument, cost-model comparison, rejects, latency.
11. **Write** (run tool) — naye fills validate+stamp karke `fills/<date>.jsonl` mein
    append; order aggregates, day report, grade `publish_one` se. Koi activity nahi → 0
    written.

**Look-ahead kyun nahi:** koi fit/forecast/wall clock nahi. Fill ka time deal se aata hai;
freshness/clock checks sirf reject/flag karte hain. Same input → same records.

## Check

```
python _tools/run_fill_tracking.py --date 2026-12-24
python _tools/run_fill_tracking.py --date 2026-12-24 --deals deals.json --orders orders.json
python -m unittest tests.test_fill_tracking
```

- Same deal do baar → ek hi fill (`fill_id` unique, duplicates skipped)
- Partial fills cumulative lots exact; tolerance se pehle `filled` nahi
- Slippage sign sahi (buy higher = positive cost, sell lower = positive)
- Commission/swap missing → `null` + `unavailable`, zero nahi
- Requested price missing → `slippage_bps: null` + reason
- Expected order + deals source unavailable → `deals_unavailable`, order `unknown`
- Deals hi nahi aur koi order nahi → `no_fills`, 0 records
- Aaj: `no_fills`, `available: false`, 0 records written

## Code

| File | Kaam |
|---|---|
| `fill_tracking.py` | `FillTrackingPolicy`, `FillTrackingSpec`, `normalize_order`, `link_order`, `slippage_bps`, `build_fill`, `aggregate_orders`, `build_report`, `order_report`, `execution_quality`, `load_fill_log`, symbol/volume helpers |
| `../../_tools/run_fill_tracking.py` | routing records + optional `--deals` / `--fills` / `--orders` captures → fills jsonl / order aggregates / day report / grades |
| `../../tests/test_fill_tracking.py` | 57 tests (slippage sign, MT5 deal parse, fees null, linking/orphan, idempotency, partial fills, tolerance/overfill, deals unavailable, quality grade, schema, run tool, real captures) |

## Evidence — 2026-12-29 run (2026-12-24 captures)

```
$ python _tools/run_fill_tracking.py --date 2026-12-24
2026-12-24: status no_fills | available False | fills 0 | orders 0 | reason no_orders_and_no_deals_source
  deals source: unavailable (no capture; MT5 history_deals_get is live only)
records written: 0

$ python -m unittest tests.test_fill_tracking
Ran 57 tests — OK
```

Worked example (test fixture, not a live capture): EURUSD long 0.05 lots, requested
1.08510, sent 11:59:59Z; two entry deals 0.02 @ 1.08520 and 0.02 @ 1.08525 (12:00:00Z
and 12:00:02Z), commission −0.10 each → `partial`, filled 0.04 / remaining 0.01,
avg fill price 1.085225, weighted slippage 1.152 bps (best 0.9216, worst 1.3824),
latency 1000/3000 ms; execution quality compares mean 1.152 bps vs model 1.0 bps →
excess +0.152 bps. The same records feed `08.06` (`event_from_fill`) and `08.07`
(`fills/<date>.jsonl` count). No deals capture exists on disk today, so a real sent
order without a deals source would come back `deals_unavailable` (`unknown`), not
"filled" or "no fills".

## Failure modes

| Kya | Rok |
|---|---|
| Fill double-count | `fill_id` unique; existing log + input dedupe |
| Fill ka order se link na ho | explicit id / comment / unique magic; warna `orphan_fill` / `unlinked_fill` flag, record drop nahi |
| Broker history missing ko "no fill" samajhna | expected orders + no deals source → `deals_unavailable`, order `unknown`; `no_fills` sirf tab jab kuch expected hi na ho |
| Slippage chhupana | requested price vs fill price record mein; missing → null + reason |
| Slippage sign ulta | buy higher / sell lower = positive cost; tests pin both sides |
| Fees incomplete | missing commission/swap `null` + `fee_basis.unavailable`; zero assume nahi |
| Partial fill ko full fill samajhna | cumulative entry lots vs order lots, tolerance `0.5 × volume_step`; unknown order lots kabhi filled nahi |
| Overfill chupke se guzar jaye | `overfilled` status + `overfill` flag + `overfill_lots` |
| Paper fill live fill mein mix | `mode` + `fill_basis` tags; mode per record; mismatch flagged |
| Late / missing send time se latency invent | sent time na ho to `latency_ms: null` + reason; clock skew flag |
| Broker symbol (`EURUSDm`) canonical na ho | broker config symbol map; unknown symbol flagged |
| Malformed deal silently drop | `rejected[]` + count, reason ke saath |

## Status

`implemented` — `apex.fill.record/v1`, `apex.fill.report/v1`, `apex.fill.quality/v1`
registered; code + run tool + 57 tests. Aaj ke real captures: 0 routing records, 0 deals,
0 fills → `no_fills`, 0 records written (expected). Order: 9/10.
