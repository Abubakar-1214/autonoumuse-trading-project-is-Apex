---
title: 08.01 — Pre-Trade Risk Governor
component: pre_trade_risk
layer: 08
status: implemented
updated: 2026-12-29
---

# 08.01 — Pre-Trade Risk Governor

## Kaam

Har order ko bhejne se pehle **independent, deterministic risk governor** — pure Python
service, zero LLM. Layer 07 ka `07.09` limit verdict intent-stage par hota hai; yahan
order-stage par asli account state ke saath dobara check hota hai: daily loss, drawdown,
exposure, per-trade risk, margin, spread, news freeze, duplicate order, kill switch,
mode, market open, price stop aur lot size. Verdict teen mein se ek: `approved`,
`resized` ya `rejected` — wajah ke saath. Fail-closed: koi bhi zaroori cheez
`unavailable` → reject.

## Research basis

| Baat | Kahan se |
|---|---|
| Layer 08 mein LLM bilkul nahi — risk governor plain Python service hai jo LLM ko bypass karta hai; LLM risk limit badal sakta ho to governor independent nahi | `../../../docs/agno-layer-research.md` Layer 08 ("Yahan LLM ka koi kaam nahi. Hard limits pure code", "independent risk governor") |
| Pre-trade checks: daily loss, exposure, margin, spread, news freeze, duplicate order | `../../../docs/agno-layer-research.md` Layer 08 (`pre_trade_risk` pseudo-code) |
| Pre-trade risk inputs: proposed order, positions, account state, risk limits, market state; outputs approve/reject/resize with reason; atomic, independent, fail-closed | `../../../docs/notion-research-map.md` §2.4; `notion_research/layer08` §1 |
| VaR/CVaR, exposure, per-trade risk, drawdown, daily loss, blackout limits | `../../07_strategy/09_risk_limits/CONTEXT.md` (policy v1, `account` block Layer 08 ke liye) |
| Abstention hard gate — policy `any_breach → no_trade` | `../../06_forecasting/10_abstention/CONTEXT.md` |
| Trade intent hi approval ka base hai; `intents: []` to koi order nahi | `../../07_strategy/10_decision_gate/CONTEXT.md` |
| Market open / event blackout | `../../01_integrity/08_trading_calendar/CONTEXT.md`; `../../01_integrity/09_event_news/CONTEXT.md` |
| Spread observability / cost | `../../07_strategy/06_cost_model/CONTEXT.md`; `../../02_microstructure/05_spread_state/CONTEXT.md` |
| Duplicate order / idempotency, kill switch, mode gate, margin forecast | `../03_order_construction/CONTEXT.md`; `../08_kill_switch/CONTEXT.md`; `../09_mode_gate/CONTEXT.md`; `../02_stress_margin/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-29 run)

| Cheez | Halat | Governor mein |
|---|---|---|
| 07.10 intents | **Maujood**, `2026-12-24` dono instruments `no_trade` + `intents: []` | koi order candidate nahi → status `no_intents`, koi check nahi chala |
| 07.09 limits + policy | **Maujood** (`../../07_strategy/09_risk_limits/limits/2026-12-24.json`), `verdicts: []`, `account.available: false`, policy digest `dfbe2f4c255a2855`: daily loss 2%, drawdown 8%, per-trade risk 1%, gross 20%, per-instrument 10%, per-currency 15%, blackout 30 min | effective limits ka source; policy digest record mein pinned |
| Account equity / balance / peak / day P&L | **Nahi** — live MT5 `account_info()` se, capture nahi | `account.available: false` → `account_state` / `daily_loss` / `drawdown` `unavailable` → reject |
| Positions / open orders | **Nahi** — MT5 live only | exposure + duplicate checks `unavailable` → reject |
| Broker config `exness.json` | **Maujood** — leverage 500, contract sizes (EURUSD 100,000 / XAUUSD 100), volume min/step/max 0.01/0.01/200, base/quote legs, server `Exness-MT5Trial15` | lot size + notional + currency exposure ka base |
| Cost model (07.06) | **Maujood** — EURUSD spread 1.0 bps (estimated), XAUUSD 0.549 bps (observed, 2026-12-18) | spread check ka fallback (live quote na ho to), labelled estimated |
| Kill switch state (08.08) | **Maujood** (`../08_kill_switch/state/kill_switch.json`, `armed: false`, status `clear`) | kill switch check pass; missing → `kill_switch_unavailable` |
| Mode state (08.09) | **Maujood** (`../09_mode_gate/state/mode.json`, `mode: paper`, `live_allowed: false`) | mode check — paper par live send reject (`mode_not_live`); missing → `mode_unavailable` |
| Margin record (08.02) | **Nahi** — 08.02 abhi scaffolded | margin check `unavailable` → `margin_unavailable` |
| Order plan (08.03) | **Nahi** — 08.03 abhi scaffolded | price stop + lots `unavailable` → reject |
| Calendar | FX week session maujood (`trading_calendar.fx_market_open`); holiday file nahi | market open check |
| Events (01.09) | Sparse — ek file `2026-12-10.jsonl` (2 events); koi 2026-12-24 event nahi | blackout check; feed missing → `news_unavailable` |

Aaj (2026-12-24 captures) ka jawab: dono instruments par `no_intents` — koi check nahi
chala, koi order approve nahi hua. Agar kal koi intent aata to account/positions/margin/
order-plan na hone ki wajah se fail-closed reject hota.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Trade intent (07.10) | `../../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` | primary — missing/stale → status `unavailable` (`intent_unavailable`) |
| Order plan (08.03) | `../../08_risk_execution/03_order_construction/orders/<date>/<order_id>.json` | primary — missing → price stop / lots `unavailable` (fail closed) |
| Risk limits + policy (07.09) | `../../07_strategy/09_risk_limits/limits/2026-12-24.json` | **nahi** — missing/stale → `policy_unavailable` |
| Cost model (07.06) | `../../07_strategy/06_cost_model/cost/<instrument>/<date>.json` | haan — spread check ka source |
| Account snapshot | MT5 bridge `account_info()` (live) | **nahi** — na ho to `account_unavailable` |
| Positions / open orders | MT5 bridge `positions_get()` / `orders_get()` (live) | **nahi** — na ho to `positions_unavailable` |
| Broker config (01.07) | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` | **nahi** — na ho to `broker_unavailable` |
| Kill switch state (08.08) | `../08_kill_switch/state/kill_switch.json` | **nahi** — missing → `kill_switch_unavailable` |
| Mode state (08.09) | `../09_mode_gate/state/mode.json` | **nahi** — missing → `mode_unavailable` |
| Margin forecast (08.02) | `../../08_risk_execution/02_stress_margin/margin/<date>.json` | **nahi** — missing → `margin_unavailable` |
| Events (01.09) | `../../01_integrity/09_event_news/events/<date>.jsonl` | haan — feed na ho to `news_unavailable` |
| Calendar code | `../../01_integrity/08_trading_calendar/trading_calendar.py` | week-session check; import fail → `calendar_unavailable` |

Har date source `as_of` par pinned hai; `as_of` se aage ya `max_source_age_days` (7) se
purana source refuse hota hai.

## Does

- **Versioned policy** (`RiskGovernorPolicy` v1 + deterministic `digest`): `max_daily_loss_pct`
  (2.0), `max_drawdown_pct` (8.0), `max_gross_exposure_pct` (20.0), `max_per_instrument_pct`
  (10.0), `max_per_currency_pct` (15.0), `max_risk_per_trade_pct` (1.0),
  `max_margin_utilization_pct` (50.0), `max_lots_per_order` (200.0), `max_spread_bps` (2.5),
  `duplicate_window_minutes` (60), `news_blackout_minutes` (30),
  `require_confirmation_for_live` (true), `intent_max_age_minutes` (60),
  `account_max_age_minutes` (15), `max_source_age_days` (7). 07.09 policy ke overlapping
  caps (`daily_loss_limit_pct`, `max_drawdown_pct`, `max_risk_per_trade_pct`,
  `max_gross_exposure`, `max_per_instrument_pct`, `max_per_currency_pct`,
  `event_blackout_minutes`, `max_source_age_days`) effective limits par override karte hain;
  effective limits ka digest record mein pinned hai.
- **Checks, fixed order** (sab chalte hain, pehla match nahi):
  1. `policy` — 07.09 limits record fresh + policy block; warna `policy_unavailable`
  2. `kill_switch` — armed → `kill_switch_armed`; state missing → `kill_switch_unavailable`
  3. `mode` — mode state `paper` / `micro_live` / `live`; missing → `mode_unavailable`;
     live request `paper` mode mein → `mode_not_live`
  4. `intent_state` — 07.10 `decision == propose` aur intent `intents[]` mein ho; warna
     `no_intent` / `intent_not_propose`
  5. `intent_freshness` — intent `as_of` se age `<= intent_max_age_minutes`
     (`intent_stale`); `expiry.days` guzar jaye to `intent_expired`
  6. `market_open` — `trading_calendar.fx_market_open` week session; band → `market_closed`;
     calendar fail → `calendar_unavailable`
  7. `account_state` — equity/balance/day P&L/drawdown maujood aur fresh
     (`<= account_max_age_minutes`); warna `account_unavailable`
  8. `daily_loss` — `day_pnl_pct <= -max_daily_loss_pct` → `daily_loss_breach`; account
     na ho → `account_unavailable`
  9. `drawdown` — `drawdown_pct >= max_drawdown_pct` → `drawdown_breach`; account na ho →
     `account_unavailable`
  10. `exposure` — order ke baad gross / per-instrument / per-currency exposure (usd
      notional / equity) caps ke andar; positions na hon → `positions_unavailable`;
      notional na mile → `exposure_unavailable`; breach → `exposure_breach`
  11. `risk_per_trade` — `order_notional × stop_distance / equity` `max_risk_per_trade_pct`
      se zyada → `risk_per_trade_breach`
  12. `margin` — margin requirement + `margin_used` → utilization after order
      `<= max_margin_utilization_pct`; record na ho → `margin_unavailable`; breach →
      `margin_breach`
  13. `spread` — live quote spread (bid/ask) ya 07.06 cost model ka spread component
      (fresh); `> max_spread_bps` → `spread_too_wide`; koi source na ho →
      `spread_unavailable`
  14. `news_freeze` — `news_blackout_minutes` window mein high-impact event (instrument ke
      base/quote currencies par) → `news_freeze`; events feed na ho → `news_unavailable`
  15. `duplicate_order` — same `order_id` / `intent_ref`, ya same instrument+side+horizon
      ka open order, ya window ke andar is instrument ka prior approved order →
      `duplicate_order`; open orders na hon → `positions_unavailable`
  16. `price_stop` — order plan ka stop/TP maujood aur side ke saath sahi taraf (long stop
      < entry, short stop > entry; TP ulta) → `price_stop_missing` /
      `price_stop_wrong_side`
  17. `lot_size` — broker `volume_min` / `volume_step` / `volume_max` (aur
      `max_lots_per_order`) ke mutabiq; step par neeche round / cap → `resized` aur
      `approved_lots`; min se neeche → `lot_size_invalid`; broker config na ho →
      `broker_unavailable`
- Verdict: `approved` / `resized` (with `approved_lots`) / `rejected`; `reason_codes[]`
  deterministic priority order (`REASON_PRIORITY` mein); har check row: `name`, `passed`,
  `status` (`pass` / `fail` / `unavailable`), `value`, `threshold`, `detail`, `reason`.
  `passed` sirf `status == pass` par true — `unavailable` kabhi pass nahi.
- `pretrade_records()` ek instrument ke saare proposed intents ke liye alag record deta
  hai; `intents: []` par ek `no_intents` record; 07.10 record missing/stale par ek
  `unavailable` record.
- Governor ka output `04_order_routing` ke liye **precondition** hai: approved/resized
  verdict ke bagair routing send nahi karta.
- Run tool sirf `evaluated` (order) records disk par likhta hai — `pretrade/<date>/<order_id>.json`.
  `no_intents` / `unavailable` status console par aata hai aur record function se return
  hota hai; `pretrade/` folder mein sirf asli order candidates hote hain.

## Spec — record schema `apex.risk.pretrade/v1`

Required keys: `order_id`, `intent_ref`, `instrument`, `as_of`, `available`, `status`,
`verdict`, `reason_codes`, `policy`, `account`, `checks`, `approved_lots`, `spec`, `limits`.
`intent_ref`, `verdict`, `approved_lots` `NULLABLE_BY_SCHEMA` mein hain (no-intent record
par null valid hai). Extra keys: `evaluated_at`, `intent`, `order`, `exposure`, `mode`,
`kill_switch`, `inputs`.

| Key | Kya |
|---|---|
| `order_id`, `intent_ref`, `instrument`, `as_of` | header; `order_id` order plan se ya intent tuple + policy digest se deterministic |
| `available`, `status`, `verdict` | `status` ∈ `evaluated` · `no_intents` · `unavailable`; `verdict` ∈ `approved` · `resized` · `rejected` · `null` |
| `reason_codes[]` | deterministic priority order (`REASON_PRIORITY`) |
| `policy` | `version`, `digest`, `defaults_digest`, `source`, `limits_source` (07.09 as_of/digest), `limits` |
| `account` | `available`, `fresh`, `equity`, `balance`, `day_pnl_pct`, `drawdown_pct`, `as_of`, `reason` |
| `checks[]` | per check row (`name`, `passed`, `status`, `value`, `threshold`, `detail`, `reason`) |
| `approved_lots` | approved / resized lots; reject ya no-intent par null |
| `spec`, `limits` | check order, reason priority, horizons + caveats |

**Reason codes:** `policy_unavailable`, `kill_switch_unavailable`, `kill_switch_armed`,
`mode_unavailable`, `mode_not_live`, `intent_unavailable`, `no_intent`,
`intent_not_propose`, `intent_stale`, `intent_expired`, `market_closed`,
`calendar_unavailable`, `account_unavailable`, `daily_loss_breach`, `drawdown_breach`,
`positions_unavailable`, `exposure_unavailable`, `exposure_breach`,
`risk_per_trade_breach`, `margin_unavailable`, `margin_breach`, `spread_unavailable`,
`spread_too_wide`, `news_unavailable`, `news_freeze`, `duplicate_unavailable`,
`duplicate_order`, `price_stop_missing`, `price_stop_wrong_side`, `broker_unavailable`,
`lot_size_invalid`, `lot_size_adjusted`.

**Writes:** `pretrade/<date>/<order_id>.json` (evaluated orders only).

## Logic design (step-by-step)

1. **Decision source** — 07.10 decision record instrument/date ke liye fresh hai? Record
   missing/stale/future → `unavailable` record (`intent_unavailable`, koi check nahi).
   `decision != propose` ya `intents: []` → `no_intents` record (`no_intent`).
2. **Per intent** — `intent_ref = instrument|horizon|strategy_id|direction|as_of`; matching
   08.03 order plan (intent_ref ya instrument+horizon+direction+strategy_id se) — na mile
   to plan `None`. `order_id` = plan ka `order_id` ya `ord-<sha256(intent_ref|policy_digest)[:16]>`.
3. **Policy** — 07.09 record fresh (≤ `max_source_age_days`, not future) + policy block se
   effective limits (defaults par overrides); digest = sha256 of effective limits.
4. **Evaluation instant** — `at` diya ho to wahi, warna `as_of` din 12:00 UTC. Account
   freshness `at` se, intent freshness `as_of` din ke end (23:59:59 UTC) se — same-day
   intent fresh, next day 60 min baad stale.
5. **Checks 1–17** — sab chalte hain; har row `pass` / `fail` / `unavailable`; koi check
   exception ya missing data → `unavailable` + reason code. Exposure: positions + order
   notional (plan notional → lots×contract×entry → intent pct_equity × equity); gross,
   per-instrument, per-currency (base + quote legs) caps. Risk per trade:
   notional × |entry−stop|/entry (ya intent `stop_bps`) / equity. Margin: required
   (record ya notional × margin_rate / leverage estimate) + `margin_used` over equity.
   Spread: live quote bid/ask spread bps, warna 07.06 cost model spread component.
   News: high-impact types, instrument currencies, `at` ± window (ya day-level jab `at`
   na ho). Duplicate: order_id / intent_ref / open order same instrument-side-horizon /
   prior approved same instrument within window.
6. **Lot size** — broker step par `floor`; `volume_max` aur `max_lots_per_order` se cap;
   `< volume_min` → `lot_size_invalid`; adjust hua → `resized` (`lot_size_adjusted`).
7. **Verdict** — koi bhi fail/unavailable row → `rejected` (`approved_lots: null`);
   warna sirf lot adjustment → `resized`; warna `approved`. Reasons unique + priority sort.
8. **Record** — schema validate karke return; run tool evaluated records
   `pretrade/<date>/<order_id>.json` par likhta hai.

**Look-ahead kyun nahi:** koi forecast ya fitted parameter nahi. Har source apni `as_of`
par fresh-checked; future-dated source refuse; account snapshot `at` se fresh hona
zaroori; intent `as_of` ke baad ka koi record use nahi hota. Checks pure Boolean +
arithmetic hain — deterministic.

## Check

```
python _tools/run_pre_trade_risk.py --date 2026-12-24
python -m unittest tests.test_pre_trade_risk
```

- Har check ka row record mein; `unavailable` kabhi `pass` na bane
- `kill_switch` armed / mode paper / stale account → reject (tests)
- Duplicate intent retry par doosra order reject
- Aaj ke captures par: `no_intents`, koi order approve nahi, koi file nahi

## Code

| File | Kaam |
|---|---|
| `pre_trade_risk.py` | `RiskGovernorPolicy`, `RiskGovernorSpec`, `effective_limits`, `state_snapshot`, `evaluate_intent`, `pretrade_records` |
| `../../_tools/run_pre_trade_risk.py` | captures → `pretrade/<date>/<order_id>.json` |
| `../../tests/test_pre_trade_risk.py` | tests (checks, fail-closed, resize, priority, schema, real captures) |

## Evidence — 2026-12-29 run (2026-12-24 captures)

```
$ python _tools/run_pre_trade_risk.py --date 2026-12-24
EURUSD: status no_intents | verdict None | order_id no_intents-EURUSD-2026-12-24 | reasons ['no_intent'] | approved_lots None | checks 0
    not written: no order to check (nothing approved)
XAUUSD: status no_intents | verdict None | order_id no_intents-XAUUSD-2026-12-24 | reasons ['no_intent'] | approved_lots None | checks 0
    not written: no order to check (nothing approved)
records written: 0

$ python -m unittest tests.test_pre_trade_risk
Ran 69 tests — OK
```

Policy pinned from 07.09: digest `dfbe2f4c255a2855`, limits daily loss 2%, drawdown 8%,
per-trade risk 1%, gross 20%, per-instrument 10%, per-currency 15%, blackout 30 min.
No intent exists today, so no check ran and no order was approved — the expected answer.

## Failure modes

| Kya | Rok |
|---|---|
| LLM limit barha de ya check skip kare | pure Python service; policy digest; LLM ka koi tool nahi |
| Stale account state par order | account freshness check → `unavailable` → reject |
| Daily loss / drawdown ke baad revenge trade | limit breach → reject; trigger 08.08 kill switch ke liye signal |
| Double submit | idempotency key (`order_id`) + duplicate window |
| Wrong stop side / missing stop | `price_stop` check |
| Spread wide (news/rollover) par market order | `max_spread_bps`; source na ho → `spread_unavailable` |
| Check crash ho jaye to "pass" samajh lena | fail-closed: exception → `unavailable` → reject |
| Kill switch / mode record missing | missing = reject, default allow nahi |
| Weekend / holiday par order | `market_open` week session; calendar fail → `calendar_unavailable` |
| Exposure / margin / risk data missing | `unavailable` → reject, number invent nahi |

## Status

`implemented` — governor + record schema `apex.risk.pretrade/v1` + run tool + 69 tests.
Today's real captures: both instruments `no_intents`, 0 orders approved, 0 pretrade files
written. Order: 1/10.
