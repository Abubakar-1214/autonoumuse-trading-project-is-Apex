---
title: 07 — Streaming Ingestion
component: streaming_ingestion
status: scaffolded
updated: 2026-12-12
---

# 07 — Streaming Ingestion

## Kaam

Continuous feeds ke liye persistent connections: live FX quotes/ticks, depth, futures market data, broker account/order/execution events.

## Reads

| Input | Path |
|---|---|
| Source record | `../01_source_registry/sources/<source-id>.md` |
| Entitlements | `../10_ops_control_plane/entitlements.yaml` |

## Does

- Subscribe / unsubscribe management
- Heartbeat aur connection health
- Sequence numbers + gap detection (jahan provider de)
- Reconnect: bounded exponential backoff with jitter
- Snapshot + incremental recovery (jahan available ho)
- Duplicate detection / idempotent processing
- Backpressure aur overload handling
- Per-source latency aur lag metrics
- Raw message preservation (replay ke liye)

**Streaming ka matlab yeh nahi** ke har source har waqt data bhejta hai — kuch session-based, kuch market hours, kuch sirf events par.

## Writes

| Output | Path |
|---|---|
| Session state | `state/<source-id>.json` |
| Gap log | `logs/<source-id>-gaps.jsonl` |
| Lag metrics | `../10_ops_control_plane/health/<source-id>.json` |

## Check

- Reconnect ke baad gap fill hua ho ya explicitly declared ho
- Heartbeat miss par alert
- Buffer kabhi unbounded na ho
- Disconnect duration log mein ho

## Failure modes

| Kya | Rok |
|---|---|
| Silent gap — data missing magar system khush | Sequence check mandatory jahan provider support kare |
| Thundering herd reconnect | Jitter zaroori |
| Stale connection zinda lag raha ho | Heartbeat timeout |
| Entitlement expire par bhi stream chale | Entitlement expiry check subscribe se pehle |

## Status

`scaffolded`.
