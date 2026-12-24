---
title: 02 — Market Structure & Participant Behaviour
layer: 02
status: implemented
updated: 2026-12-18
---

# 02 — Market Structure & Participant Behaviour

## Kaam

Layer 01 ne bataya ke data par bharosa karein ya na karein. Layer 02 ka kaam us data se **market ki sakht** samajhna: liquidity kahan se aati hai, orders price ko kaise hilate hain, kaun kyun trade kar raha ho sakta hai.

Notion research ("02 — Market Structure aur Participant Behaviour") ki pehli line hi hadd set karti hai:

> *"Retail feed se tamam global order flow dekhna mumkin nahi."*

Yani yeh layer **jaan-boojh kar adhoori nazar** par kaam karta hai. Har output ek **andaaza** hai jise dawa nahi banana — isliye iske contracts mein `confidence`, `evidence` aur `scope` fields lazmi hain.

## Reads

| Input | Path |
|---|---|
| Trusted context | `../01_integrity/context/<instrument-id>/<yyyy-mm-dd>.json` |
| Aligned timeline | `../01_integrity/03_time_alignment/timeline/<yyyy-mm-dd>.jsonl` |
| Raw market bars / ticks | `../00_acquisition/04_raw_landing/objects/<source-id>/...` |
| Instrument specs | `../01_integrity/07_instrument_intel/instruments/` |
| Session calendar | `../01_integrity/08_trading_calendar/` |
| Event objects | `../01_integrity/09_event_news/events/` |

## Is layer ke 10 components

| # | Component | Kaam | Status |
|---|---|---|---|
| 01 | `01_participant_intel/` | Kaun sa participant kis maqsad se — evidence ke saath | `implemented` |
| 02 | `02_order_flow/` | Aggressive buying/selling pressure ka andaza | `implemented` |
| 03 | `03_liquidity_topology/` | Venues, dealers, RFQ, CLOB ka network map | `implemented` |
| 04 | `04_dealer_inventory/` | Dealer inventory aur balance-sheet dabaav | `implemented` |
| 05 | `05_spread_state/` | Quoted/effective spread, session ke hisaab se | `implemented` |
| 06 | `06_depth_resilience/` | Depth aur impact ke baad recovery | `implemented` |
| 07 | `07_price_discovery/` | Kaun sa venue price pehle discover karta hai | `implemented` |
| 08 | `08_market_impact/` | Order size se expected price movement | `implemented` |
| 09 | `09_adverse_selection/` | Fill ke baad price against jane ka risk | `implemented` |
| 10 | `10_integrity_anomaly/` | Abnormal patterns — **ilzaam ka engine nahi** | `implemented` |

Implementation order: **05 → 10 → 02 → 09 → 08 → 06 → 07 → 04 → 03 → 01**.

Spread pehle kyunki woh har record mein maujood hai aur **bina uske baaki sab jhoot bolta hai** — mid-price par backtest karna aur spread cost ignore karna is layer ka sab se bara failure mode hai. Participant attribution aakhir mein, kyunki woh sab se zyada evidence maangta hai aur sab se aasan ghalat hota hai.

## Writes

| Output | Path |
|---|---|
| Participant hypotheses | `01_participant_intel/hypotheses/<date>.jsonl` |
| Flow estimates | `02_order_flow/flow/<instrument>/<date>.jsonl` |
| Liquidity map | `03_liquidity_topology/map/<date>.json` |
| Inventory pressure | `04_dealer_inventory/pressure/<date>.jsonl` |
| Spread state | `05_spread_state/spread/<instrument>/<date>.jsonl` |
| Depth profile | `06_depth_resilience/depth/<venue>/<date>.json` |
| Lead-lag map | `07_price_discovery/leadlag/<date>.json` |
| Impact curve | `08_market_impact/curves/<instrument>.json` |
| Toxicity score | `09_adverse_selection/scores/<date>.jsonl` |
| Anomaly packets | `10_integrity_anomaly/alerts/<date>.jsonl` |

## Check

- Har estimate ke saath `confidence` aur `evidence` ho — bina evidence koi number nahi
- `observed` aur `inferred` alag alag label hon, kabhi mile na hon
- Spread cost backtest aur live dono mein shamil ho
- Koi output kisi participant ko naam se accuse na kare
- Anomaly alert ke saath ek evidence packet ho jo insaan review kar sake

## Failure modes

| Kya | Rok |
|---|---|
| **Mid-price par backtest, spread ignore** | Executable bid/ask lazmi input; spread distribution realistic |
| Broker tick volume ko global volume samajhna | `scope: broker_only` label; multiple proxies |
| Hidden/internalised liquidity ko visible samajhna | Coverage limitation explicitly record |
| Trade ko bina evidence kisi institution se attribute karna | `inferred` vs `observed`; no identity claims |
| Normal volatility ko toxicity samajhna | Matched benchmarks, context-conditioned |
| Small orders se large-order impact extrapolate karna | Size buckets + conservative bounds |
| Anomaly engine ko ilzaam ka engine bana dena | Neutral labels, human review, conservative pause |

## Layer 01 se farq

Layer 01 poochta hai **"kya yeh number sach hai?"**. Layer 02 poochta hai **"is number ka market mein kya matlab hai?"**.

Yeh farq isliye ahem hai ke Layer 02 ka har output probabilistic hai. Layer 01 ka verdict do mein se ek hota hai — pass ya quarantine. Layer 02 ka output ek shak hota hai jise kal ghalat sabit hona chahiye, aur uske saath confidence likhi hoti hai.

## Status

`implemented` — **10 ke 10 components implemented**, aur har aik asli data par chala hua: `01_participant_intel` (CFTC COT positioning), `02_order_flow` (signed flow, teen proxies), `03_liquidity_topology` (venue coverage map), `04_dealer_inventory` (inferred absorption), `05_spread_state` (spread aur cost), `06_depth_resilience` (tick-level quote recovery), `07_price_discovery` (lead-lag machinery + blockers), `08_market_impact` (sqrt-law impact curve), `09_adverse_selection` (post-fill markout), `10_integrity_anomaly` (abnormal patterns).

Do components ne apna jawab "nahi" diya hai, aur woh bhi natija hai: `07` ke paas doosra intraday venue nahi, aur `06` ke paas order-book depth nahi. Dono apni reporton mein wahi likhte hain, number bana kar nahi.
