---
title: 03.03 — Policy-Path Expectations Intelligence
component: policy_path
layer: 03
status: scaffolded
updated: 2026-12-18
---

# 03.03 — Policy-Path Expectations Intelligence

## Kaam

Market ne future policy rates mein kya price kiya hua hai — OIS, futures, surveys aur yields se, risk premium ko alag rakh kar.

## Reads

| Input | Path |
|---|---|
| OIS / futures | `../../00_acquisition/` |
| Sovereign yields | `../../00_acquisition/04_raw_landing/objects/` |

## Does

- Expected path nikalna, aur uska `measure` likhna (OIS / future / survey)
- Repricing: pichhle hafte se kitna badla
- Risk premium aur liquidity ko annotate karna — market pricing unbiased forecast nahi hoti

## Writes

| Output | Path |
|---|---|
| Expected path | `path/<currency>/<date>.json` |

## Check

- Repricing ko baad ke decisions ke against
- Measure-specific bias

## Failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator assessment, confidence lazmi |
| Revised data ko real-time samajhna | Point-in-time vintage; `provider_event_time` aur `received_at` alag |

## Status

`scaffolded`
