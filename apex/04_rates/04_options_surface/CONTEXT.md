---
title: 04.04 — Currency Options Surface Intelligence
component: options_surface
layer: 04
status: scaffolded
updated: 2026-12-19
---

# 04.04 — Currency Options Surface Intelligence

## Kaam

Option-implied volatility surface, risk reversals aur butterflies se market ki positioning aur sentiment.

## Reads

| Input | Path |
|---|---|
| Implied vol surface | abhi koi source nahi |

## Does

- ATM vol, 25-delta risk reversal, butterfly
- Term structure aur uska steepening
- Skew ko direction forecast na samajhna — woh hedging demand hai

## Writes

| Output | Path |
|---|---|
| Surface state | `surface/<pair>/<date>.json` |

## Check

- Surface fit error
- Skew ki predictive value

## Failure modes

| Kya | Rok |
|---|---|
| Nominal move ko seedha currency-positive samajhna | Real yield / breakeven decomposition |
| Correlation ko permanent samajhna | Rolling windows aur regime segmentation |
| Implied/forward numbers ko forecast samajhna | Context aur risk evidence ke tor par label karna |

## Status

`scaffolded`


> **Note.** Blocked: options chain ka koi source nahi (paid data).

## Blocker — 2026-12-19 par dobara check kiya

Skew aur butterfly strike-wise implied vol maangte hain — 25-delta RR/BF ka andaaza lagana
bhi possible nahi jab chain hi na ho. Broker ne sirf spot aur swap diya, options nahi.
Free option: CME ka daily FX options settlement data public hai, magar uski licence terms
verify nahi hui aur koi connector nahi likha gaya — is liye capture nahi kiya.

Unblock: CME FX options settlement (ya broker chain) ka connector + licence verification.
