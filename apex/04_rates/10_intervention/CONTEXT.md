---
title: 04.10 — Central-Bank Intervention and Reserve-Flow Intelligence
component: intervention
layer: 04
status: scaffolded
updated: 2026-12-19
---

# 04.10 — Central-Bank Intervention and Reserve-Flow Intelligence

## Kaam

Intervention, reserve composition aur official flows — sirf official communication se, flow se andaaza na lagana.

## Reads

| Input | Path |
|---|---|
| Official reserve data | `../../00_acquisition/` |
| CB statements | `../../03_macro/05_communication/` |

## Does

- Reserve composition changes (jahan publish hote hain)
- Intervention signals sirf official sources se
- Flow se intervention ka andaaza lagane se inkaar

## Writes

| Output | Path |
|---|---|
| Intervention state | `intervention/<currency>/<date>.json` |

## Check

- Signal precision

## Failure modes

| Kya | Rok |
|---|---|
| Nominal move ko seedha currency-positive samajhna | Real yield / breakeven decomposition |
| Correlation ko permanent samajhna | Rolling windows aur regime segmentation |
| Implied/forward numbers ko forecast samajhna | Context aur risk evidence ke tor par label karna |

## Status

`scaffolded`


> **Note.** IMF COFER data free hai magar quarterly aur lag ke saath; capture abhi nahi hua.

## Blocker — 2026-12-19

Intervention **disclosure** ka masla hai, data ke size ka nahi: koi central bank apni
rozana intervention time par publish nahi karta. Jo milta hai woh baad mein aata hai —
IMF COFER (quarterly, ~3 mahine lag), aur reserve changes jo valuation aur flows ko mila
dete hain. Is liye intervention ko price data se anuman banana naap nahi hota — aur woh
is layer ke usool ke khilaf hai.

Unblock: COFER capture + central bank monthly reserve statements, aur unke saath
valuation-adjusted reserve change ka method (jo pehle likhna hoga).
