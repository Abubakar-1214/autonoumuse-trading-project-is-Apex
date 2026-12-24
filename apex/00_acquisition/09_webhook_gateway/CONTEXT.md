---
title: 09 — Webhook Gateway
component: webhook_gateway
status: scaffolded
updated: 2026-12-12
---

# 09 — Webhook Gateway

## Kaam

Push-based notifications receive karna (news alerts, release notifications). Incoming webhook ko authenticate, verify, deduplicate aur bus par publish karna.

## Reads

| Input | Path |
|---|---|
| Source record | `../01_source_registry/sources/<source-id>.md` |
| Signing secret ref | `../10_ops_control_plane/secrets.yaml` |

## Does

- Signature verification (HMAC ya provider ka scheme)
- Replay protection (timestamp window + nonce cache)
- Request size limit
- Deduplication
- Fast 2xx return, phir async publish
- Malformed payload → dead-letter, drop nahi

## Writes

| Output | Path |
|---|---|
| Raw payload | `../04_raw_landing/objects/<source-id>/` |
| Reject log | `logs/rejected.jsonl` |

## Check

- Signature fail par 401 aur log
- Replay window ke bahar timestamp reject
- Same `event_id` do baar aa to sirf ek publish
- Webhook handler 2 second ke andar 2xx de

## Failure modes

| Kya | Rok |
|---|---|
| Bina signature ke accept | Verify mandatory, skip ka option nahi |
| Replay attack | Timestamp window + nonce cache |
| Bada payload se memory blow | Size limit pehle, parse baad mein |
| Slow handler — provider retry storm | Async publish, turant ack |

## Status

`scaffolded`.
