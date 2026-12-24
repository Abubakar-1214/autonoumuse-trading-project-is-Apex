---
title: 04.05 — Option-Implied Distribution Intelligence
component: implied_distribution
layer: 04
status: scaffolded
updated: 2026-12-19
---

# 04.05 — Option-Implied Distribution Intelligence

## Kaam

Options se implied distribution — fat tails, skew aur jump risk — nikalna.

## Reads

| Input | Path |
|---|---|
| Implied vol surface | `../04_options_surface/` |

## Does

- Risk-neutral density ka shape (skew, kurtosis)
- Tail risk ki price
- Distribution ko point forecast na samajhna

## Writes

| Output | Path |
|---|---|
| Distribution state | `distribution/<pair>/<date>.json` |

## Check

- Density calibration
- Tail estimates ki stability

## Failure modes

| Kya | Rok |
|---|---|
| Nominal move ko seedha currency-positive samajhna | Real yield / breakeven decomposition |
| Correlation ko permanent samajhna | Rolling windows aur regime segmentation |
| Implied/forward numbers ko forecast samajhna | Context aur risk evidence ke tor par label karna |

## Status

`scaffolded`


> **Note.** 04 par depend karta hai, jo blocked hai.

## Blocker — 2026-12-19

Implied distribution (risk-neutral density) pura `04_options_surface` par khara hai:
strike-wise IV ke bagair Breeden-Litzenberger ka koi matlab nahi. Iske ilawa expiry
interpolation aur arbitrage checks (calendar, butterfly) chahiye hote hain, jo surface
ke bagair nahi ho sakte.
