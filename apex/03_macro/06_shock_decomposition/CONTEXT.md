---
title: 03.06 — Monetary Policy versus Information Shock
component: shock_decomposition
layer: 03
status: scaffolded
updated: 2026-12-18
---

# 03.06 — Monetary Policy versus Information Shock

## Kaam

Central bank ka action tightening hai ya economy ke baare mein nayi information — in do ko alag karna, multi-asset evidence ke saath.

## Reads

| Input | Path |
|---|---|
| Policy surprise | `../03_policy_path/` |
| Cross-asset moves | `../../01_integrity/03_time_alignment/timeline/` |

## Does

- Competing explanations, har ek ke saath probability — ek label nahi
- Evidence: yields, equities, credit, FX ka combination jo har explanation ko support ya refute karta hai
- Ek market ke reaction se shock type infer karne se inkaar

## Writes

| Output | Path |
|---|---|
| Shock classification | `shocks/<date>.jsonl` |

## Check

- Event classification calibration

## Failure modes

| Kya | Rok |
|---|---|
| Ek indicator se poora conclusion | Multi-indicator assessment, confidence lazmi |
| Revised data ko real-time samajhna | Point-in-time vintage; `provider_event_time` aur `received_at` alag |

## Status

`scaffolded`
