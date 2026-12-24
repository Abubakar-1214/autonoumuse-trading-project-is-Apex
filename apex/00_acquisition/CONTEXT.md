---
title: Layer 00 — Data Acquisition & Connectivity (DAC)
layer: "00"
status: in-progress
updated: 2026-12-12
---

# Layer 00 — Data Acquisition & Connectivity (DAC)

## Kaam

Approved sources se data lana, raw form mein land karna, aur event bus par publish karna. Bas.

## Kya nahi karti

- Data ka matlab nahi batati (Layer 01+)
- Quality judgement nahi karti (Layer 01)
- Kisi bhi layer ko direct internet/credentials nahi deti

## Reads

| Input | Path |
|---|---|
| Contracts | `../_shared/contracts/event-envelope.md`, `connector-lifecycle.md` |
| Policies | `../_shared/policies/data-rights.md`, `security.md` |
| Source approval | `01_source_registry/sources/` |

## Does

Source ko connect karna, uska native format parhna, common envelope mein wrap karna, immutable landing zone mein rakhna, bus par publish karna.

## Writes

| Output | Path |
|---|---|
| Raw payloads | `04_raw_landing/objects/` |
| Bus events | `05_event_bus/topics/` |
| Connector health | `10_ops_control_plane/health/` |

## Check

- Har publish hua event `event-envelope.md` ke saare required fields rakhta hai
- Har payload `04_raw_landing/` mein as-received milta hai
- Koi credential code/log/payload mein nahi
- `python -I ../../_tools/links.py` pass

## Is layer ke 10 components

| # | Component | Kaam ek line mein |
|---|---|---|
| 01 | [Source Registry](01_source_registry/CONTEXT.md) | Kaunsa source allowed hai, kis licence aur limits par |
| 02 | [Connector Framework](02_connector_framework/CONTEXT.md) | Common lifecycle + event envelope; naya connector isi par banta hai |
| 03 | [API & Polling](03_api_polling/CONTEXT.md) | REST/SDMX se scheduled fetch, rate-limit aware |
| 04 | [Raw Landing](04_raw_landing/CONTEXT.md) | As-received payload, immutable, versioned |
| 05 | [Event Bus](05_event_bus/CONTEXT.md) | Producer ko consumer se alag karna |
| 06 | [Schema Registry](06_schema_registry/CONTEXT.md) | Har event type ka versioned contract |
| 07 | [Streaming Ingestion](07_streaming_ingestion/CONTEXT.md) | WebSocket/FIX persistent feeds, gaps aur reconnect |
| 08 | [Batch & Backfill](08_batch_backfill/CONTEXT.md) | Historical files, bulk import, reprocessing |
| 09 | [Webhook Gateway](09_webhook_gateway/CONTEXT.md) | Push sources, signature verify, replay protection |
| 10 | [Ops Control Plane](10_ops_control_plane/CONTEXT.md) | Secrets, quotas, health, replay, audit |

## Dependencies

Koi upstream layer nahi — yeh pehli layer hai.

Downstream: Layer 01 (integrity), aur uske baad sab.

## Status

`status: in-progress` — structure bana hua hai, connectors implement nahi hue.
