---
title: 08 — Risk, Execution aur Trade Lifecycle
layer: 08
status: scaffolded
updated: 2026-12-24
---

# 08 — Risk, Execution aur Trade Lifecycle

## Is layer ka kaam

Layer 07 ne **trade intent** diya: ek proposal, order nahi. Yeh layer usay ek checked,
authorised, bheja hua aur track kiye hue order mein badalti hai — aur us ke baad trade ka
poora safar (order → fill → position → close) record karti hai.

Chaar cheezein is layer mein lazmi hain, warna baqi sab bekar hai:

1. **Pure Python, zero LLM.** Risk governor ek **plain service** hai jo LLM ko bypass karta
   hai. Koi limit, check ya gate code mein hai — prompt mein nahi. LLM is layer mein order
   nahi bana sakta, limit nahi barha sakta, kill switch nahi utha sakta. (research:
   `../../docs/agno-layer-research.md` Layer 08 — "yahan LLM ka koi kaam nahi, hard limits
   pure code")
2. **Fail-closed.** Account state stale/missing, broker config missing, intent stale, ya koi
   bhi check `unavailable` → order reject. "Pata nahi" ka matlab "theek hai" nahi.
3. **Har cheez ka record.** intent → pre-trade → order → confirmation → send → fill →
   lifecycle → reconciliation; har step append-only audit ledger mein.
4. **Paper pehle, live sirf explicit gate par.** Default mode `paper`. Live ke liye
   `09_mode_gate` ka armed record + insaan ki HITL confirmation (`04_order_routing`) + kill
   switch clear. Pehli 100 live trades manual approval (agno research), phir staged
   autonomy.

Layer 08 Layer 07 ka gate bypass nahi karti: intent na ho, ya `decision: no_trade` ho, to
order nahi banta. Aaj (2026-12-24 captures) dono instruments par `no_trade` aur
`intents: []` hain — is liye is layer ka expected aaj ka jawab **koi order nahi** hai.

## Is group ki components

| # | Folder | Kaam | Status |
|---|---|---|---|
| 01 | `01_pre_trade_risk/` | Independent risk governor — order se pehle deterministic checks, approve/resize/reject | `implemented` |
| 02 | `02_stress_margin/` | Margin, leverage, stop-out aur stress loss — margin forecast aur liquidation distance | `implemented` |
| 03 | `03_order_construction/` | Intent se concrete order: broker symbol, lots, entry, stop price, expiry, idempotency key | `implemented` |
| 04 | `04_order_routing/` | HITL confirmation + broker bridge (MT5) — paper simulation ya live send | `implemented` |
| 05 | `05_fill_tracking/` | Broker deals se fills padhna, link karna, slippage naapna | `implemented` |
| 06 | `06_trade_lifecycle/` | Order/trade state machine — create, submit, partial fill, cancel, reject, close | `implemented` |
| 07 | `07_position_reconciliation/` | Internal book vs broker positions — match ya mismatch alert | `implemented` |
| 08 | `08_kill_switch/` | Independent kill switch — manual aur automatic trip, sirf insaan dis-arms | `implemented` |
| 09 | `09_mode_gate/` | Paper / micro-live / live mode gate aur staged promotion | `implemented` |
| 10 | `10_audit/` | Append-only, hash-chained audit ledger — har decision aur event | `implemented` |

## Data reality — kya maujood hai, kya nahi

| Cheez | Halat |
|---|---|
| Trade intent (07.10) | **Maujood** — `07_strategy/10_decision_gate/decision/<instrument>/2026-12-24.json`; dono instruments `no_trade`, `intents: []`; `size.lots_available: false` |
| Risk limits record (07.09) | **Maujood** — `07_strategy/09_risk_limits/limits/2026-12-24.json`; `verdicts: []`, `account.available: false` |
| Cost model (07.06) | **Maujood** dono instruments — round-trip bps + min edge |
| Broker config (01.07) | **Maujood** `01_integrity/07_instrument_intel/instruments/brokers/exness.json` — server `Exness-MT5Trial15`, account currency USD, leverage 500, contract size (EURUSD 100,000 / XAUUSD 100), digits, point, volume min/step/max, observed spread points, swap points; **margin rate, margin call level, stop-out level, commission schedule nahi** |
| MT5 terminal | Device Abubakar, Windows-only; build 6230; broker symbols `m` suffix (`EURUSDm`, `XAUUSDm`); probe (2026-12-13): `trade_allowed: false`, last tick `2026-12-11T21:57:59Z` |
| **Account equity / balance / margin / free margin** | **Nahi** — sirf live MT5 `account_info()` se aata hai, disk par koi capture nahi; 07.09 mein `account.available: false` |
| **Open positions / orders** | **Nahi** — MT5 `positions_get()` / `orders_get()` live; koi capture nahi |
| **Fills / deals / closed trades** | **Nahi** — MT5 `history_deals_get()` live; koi capture nahi |
| Live track record / trade count | **Nahi** — pehla order hi nahi bana; 0 fills, 0 positions |
| Trading calendar | FX week session code maujood; holiday file nahi |
| Events (01.09) | **Sparse** — ek file `2026-12-10.jsonl` (2 events) |
| HITL confirmation mechanism | **Nahi** — koi confirmation UI/record nahi; plan: confirmation record file insaan ke confirmation ke bagair send nahi hone deta |
| Quote / tick snapshot | **Nahi** — live MT5 ticks only; observed spread broker config mein static |

Jahan data nahi hai wahan verdict `unavailable` hai — number invent nahi hota. Account,
positions aur fills ke bagair is layer ka har account-dependent check fail-closed rehta hai.

## Implementation order

`01` → `08` → `09` → `02` → `03` → `10` → `06` → `04` → `05` → `07`

Wajah: `01` risk governor pehle — pure Python, deterministic, aaj hi 07.10/07.09 records par
khara ho jata hai (intents khali → `no_intents`; account state na ho → `unavailable`, fail
closed). `08` kill switch aur `09` mode gate `04` (bhejne wala code) se **pehle** ban jate
hain taake koi bhi order-sending path bina gate ke wajood mein na aaye; default mode paper.
`02` stress/margin broker config (`exness.json`) par khara hai — contract size aur leverage
maujood, margin rate aur stop-out `unavailable`. `03` order construction intent ko concrete
order mein badalti hai (07.10 ka `lots_available: false` aaj; lots broker config + notional
se compute honge). `10` audit `04` se pehle — har check aur attempt likha jaye. `06`
lifecycle state machine pure hai, broker ke bagair test ho jata hai. `04` routing/sending
sirf tab jab uske sab gates maujood hon: HITL confirmation + broker bridge; paper mode pehle,
live default band. `05` fill tracking bheje hue order ke baad. `07` reconciliation sab ka
consumer — aakhir mein.

## Reads (poore layer ki taraf se)

| Upstream | Kya | Path |
|---|---|---|
| 07.10 | Trade intent | `../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` |
| 07.09 | Risk limit verdict + policy | `../07_strategy/09_risk_limits/limits/<date>.json` |
| 07.08 | Portfolio target | `../07_strategy/08_portfolio_construction/portfolio/<date>.json` |
| 07.06 | Cost model | `../07_strategy/06_cost_model/cost/<instrument>/<date>.json` |
| 06.10 | Abstention decision | `../06_forecasting/10_abstention/uncertainty/<pair>/<date>.json` |
| 01.07 | Broker config + instrument registry | `../01_integrity/07_instrument_intel/instruments/brokers/exness.json`, `../01_integrity/07_instrument_intel/instruments/registry.json` |
| 01.08 | Trading calendar | `../01_integrity/08_trading_calendar/CONTEXT.md` |
| 01.09 | Events | `../01_integrity/09_event_news/events/<date>.jsonl` |
| MT5 bridge | Account, positions, orders, deals, ticks | live terminal (read-only calls), koi record nahi |

## Writes (poore layer ki taraf se)

| Output | Path |
|---|---|
| Pre-trade risk verdict | `01_pre_trade_risk/pretrade/<date>/<order_id>.json` |
| Margin snapshot + stress report | `02_stress_margin/margin/<date>.json`, `02_stress_margin/stress/<date>.json` |
| Order plan (draft) | `03_order_construction/orders/<date>/<order_id>.json` |
| Confirmation + routing/send record | `04_order_routing/confirmations/<order_id>.json`, `04_order_routing/routing/<date>/<order_id>.json` |
| Fills | `05_fill_tracking/fills/<date>.jsonl`, `05_fill_tracking/fills/<order_id>.json` |
| Trade lifecycle state | `06_trade_lifecycle/state/<order_id>.json`, `06_trade_lifecycle/trades/<trade_id>.json` |
| Reconciliation | `07_position_reconciliation/recon/<date>.json` |
| Kill switch state | `08_kill_switch/state/kill_switch.json` |
| Mode state | `09_mode_gate/state/mode.json` |
| Audit ledger | `10_audit/audit/<yyyy-mm>.jsonl` |

Har record `_shared/records.py` ke envelope se guzrega — [record-envelope](../_shared/contracts/record-envelope.md).
Schema ids (proposed, implementation par `_shared/records.py` mein register honge):
`apex.risk.pretrade/v1`, `apex.risk.margin/v1`, `apex.order.plan/v1`,
`apex.order.routing/v1`, `apex.fill.report/v1`, `apex.trade.lifecycle/v1`,
`apex.position.recon/v1`, `apex.killswitch.state/v1`, `apex.mode.gate/v1`,
`apex.audit.event/v1`.

## Is layer ke failure modes

| Kya | Rok |
|---|---|
| LLM risk limit badal de ya gate bypass kare | Risk governor plain Python service; koi LLM tool ise call/modify nahi karta; policy file + digest |
| Stale/missing account state par order chala jaye | Fail-closed: `account_unavailable` → reject |
| Limit breach ke baad bhi order | Pre-trade governor + kill switch; 07.09 policy binding |
| Duplicate order (retry/double click) | Idempotency key (`order_id` intent se deterministic) + duplicate window check |
| Bina insaan ki confirmation live order | HITL confirmation record; default paper; live armed + confirmation + kill clear |
| Do orders ek hi intent par | Lifecycle state machine + one active order per intent; pre-trade duplicate check |
| Broker symbol ghalat (EURUSD vs EURUSDm, point≠pip) | Broker config se symbol mapping; order construction broker symbol likhta hai |
| Partial fill / reject chupke se gum | Fill tracking broker deals se; lifecycle state machine; reconciliation |
| Internal book broker se alag | Daily + post-fill reconciliation; mismatch → kill switch trip |
| Stop-out / liquidation miss | Margin component liquidation distance; config missing → `unavailable`, fail closed |
| Audit tamper ya gap | Append-only hash-chained ledger; sequence numbers |
| Kill switch ko LLM/strategy utha de | Dis-arm sirf insaan ke explicit record se; auto-trip sirf trip karta hai |

## Check

```
python -I _tools/links.py
python -I _tools/paths.py
python -m unittest discover -s tests
```

Scaffold check: 10 contracts `scaffolded`, implementation order likhi hui, koi record ya
code abhi nahi. Implementation ke baad har component apna run command + unit tests rakhega.

## Status

`in-progress` — 10/10 implemented: 01 `pre_trade_risk`, 02 `stress_margin`, 03
`order_construction`, 04 `order_routing`, 05 `fill_tracking`, 06 `trade_lifecycle`,
07 `position_reconciliation`, 08 `kill_switch`, 09 `mode_gate`, 10 `audit` (06: state
machine `apex.trade.lifecycle/v1` + trade record `apex.trade.record/v1`, 90 tests, real
run 0 orders/no_orders, 0 states, 0 trades, 0 audit events).
Aaj ka expected output: koi order nahi (07.10 `intents: []`), 08.03 dono instruments par
`no_intents`, 08.04 ke liye 0 approved order plans → koi routing record nahi.
08.07: live MT5 probe par broker flat (0 positions, 0 orders) aur internal book khali →
`no_book`; account snapshot (equity 5,826,362.00 USD, margin_level_pct null) likha jata
hai; probe na ho to `unavailable` (fail-closed).
