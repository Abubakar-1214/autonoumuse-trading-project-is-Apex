---
title: 03.04 — Macro Surprise Intelligence
component: macro_surprise
layer: 03
status: scaffolded
updated: 2026-12-18
---

# 03.04 — Macro Surprise Intelligence

## Kaam

Asli release ko us waqt ke consensus, prior aur revision ke muqable evaluate karna — aur surprise ko currency ke liye seedha positive/negative na samajhna.

## Reads

| Input | Path |
|---|---|
| Actuals | `../../00_acquisition/04_raw_landing/objects/` |
| Consensus | abhi koi approved source nahi |

## Does

- Surprise vector: actual vs consensus, actual vs prior, revision ka size
- Policy relevance: kya yeh indicator reaction function mein hai
- Composition: headline vs core, aur kis hisse ne surprise banaya

## Writes

| Output | Path |
|---|---|
| Surprise | `surprise/<date>.jsonl` |

## Check

- Surprise accuracy
- Conditional response calibration

## Failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator assessment, confidence lazmi |
| Revised data ko real-time samajhna | Point-in-time vintage; `provider_event_time` aur `received_at` alag |

## Status

`scaffolded`


> **Note.** Blocked: consensus source approved nahi hai. Iske bagair `surprise` sirf `actual vs prior` hai, jo consensus nahi.
