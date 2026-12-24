---
title: 05 — Positioning, Flows, Calendar aur Narrative
layer: 05
status: in_progress
updated: 2026-12-20
---

# 05 — Positioning, Flows, Calendar aur Narrative

## Is layer ka kaam

Layers 02-04 market ka structure, economy aur pricing batati hain. Yeh layer woh poochhti
hai jo in teeno mein nahi aata: **log kya hold kar rahe hain, aur kis ke paas abusive
position hai.** Positioning, flows, calendar patterns aur narrative — chaar alag cheezein,
magar ek hi sawal ke chaar hisse.

Is layer ka sab se bara khatra **inference ko observation samajhna** hai. COT report
mangalwar ki position shukrawar ko dikhati hai; fund flows licensed data hain jo hamare
paas nahi; corporate hedging sirf aggregate trade data se anuman hai. Is liye is layer ka
har output apni **uncertainty, lag aur coverage** ke saath aata hai — aur jahan evidence
nahi, wahan `unavailable`.

## Is group ki layers

| # | Folder | Kaam | Status |
|---|---|---|---|
| 01 | `01_public_positioning/` | COT se net positioning, percentile aur crowding | `implemented` |
| 02 | `02_institutional_flow/` | Institutional demand ke imperfect proxies | `implemented` |
| 03 | `03_corporate_hedging/` | Importer/exporter hedging needs aur timing | `implemented` |
| 04 | `04_fixing_window/` | Fix windows ka spread/vol profile | `implemented` |
| 05 | `05_month_end_rebalance/` | Month/quarter-end rebalancing pressure | `implemented` |
| 06 | `06_seasonality/` | Weekday/month/quarter patterns, tested properly | `implemented` |
| 07 | `07_narrative_topics/` | Themes, novelty aur narrative shift | `implemented` |
| 08 | `08_geopolitical_risk/` | Event se affected currency map | `scaffolded` (blocked) |
| 09 | `09_contagion_spillover/` | Shock transfer aur spillover graph | `implemented` |
| 10 | `10_crowding/` | Crowding score aur surprise vulnerability | `implemented` |

## Data reality — kya maujood hai, kya nahi

| Cheez | Halat |
|---|---|
| CFTC COT (EUR FX, gold) | **Maujood**, approved source, weekly; capture chhoti hai (17-26 hafte) |
| ETF / fund flow reports | **Nahi** — licensed data hai, koi source approved nahi |
| Public filings / portfolio holdings | **Nahi** — koi connector nahi |
| Intraday bars (M1) | **Bohat thin** — 200-300 bars, sirf ek session |
| Daily bars (EURUSD, gold) | **Maujood** — 1500 bars, 2022 se |
| Consolidated events (Layer 01) | **Maujood** — sample + ek din ka capture |
| Official geopolitical notices | **Nahi** — koi connector nahi |
| Options skew | **Nahi** — `04_options_surface` blocked hai |

## Implementation order

`01` → `07` → `08` → `02` → `04` — sab implemented (7 of 10); `02`, `04`, `03`, `08` ke sources nahi

Wajah: `01` ka data approved hai. `06` aur `09` ke liye 1500 daily bars kaafi hain. `05`
ko returns aur calendar chahiye, dono maujood. `10` ko `01` chahiye. `07` Layer 01 ke
events par khara hai, jo abhi sample-level hain. `02`, `04`, `03`, `08` ke sources nahi.

## Writes (poore layer ki taraf se)

| Output | Path |
|---|---|
| Positioning state | `01_public_positioning/positioning/<contract>/<date>.json` |
| Flow proxy | `02_institutional_flow/flows/<date>.json` |
| Hedging hypothesis | `03_corporate_hedging/hedging/<currency>/<date>.json` |
| Fixing window profile | `04_fixing_window/fixing/<pair>/<date>.json` |
| Rebalancing pressure | `05_month_end_rebalance/rebalance/<date>.json` |
| Seasonality report | `06_seasonality/seasonal/<instrument>/<date>.json` |
| Narrative state | `07_narrative_topics/narrative/<date>.json` |
| Risk map | `08_geopolitical_risk/riskmap/<date>.json` |
| Spillover map | `09_contagion_spillover/spillover/<date>.json` |
| Crowding state | `10_crowding/crowding/<pair>/<date>.json` |

Har record `_shared/records.py` ke envelope se guzarta hai —
[record-envelope](../_shared/contracts/record-envelope.md).

## Is layer ke failure modes

| Kya | Rok |
|---|---|
| Delayed positioning ko real-time samajhna | Tuesday report date, Friday release — lag code mein |
| Proxy ko actual flow kehna | `proxy: true` + alternatives |
| Data-mined pattern ko edge samajhna | Multiple-testing correction + walk-forward |
| Crowded trade ko reversal signal samajhna | Vulnerability aur timing alag |
| Headlines ko information samajhna | Dedupe + novelty + source tier |

## Status

`in_progress` — **9 of 10 implemented**: `01`, `02`, `03`, `04`, `05`, `06`, `07`, `09`, `10`.

Sirf `08_geopolitical_risk` baqi hai, aur uska blocker uske CONTEXT.md mein likha hai:
official geopolitical notices ka koi connector nahi, aur Layer 01 ke events sample-level
hain — us par "event se affected currency map" banana anuman hota, naap nahi.
