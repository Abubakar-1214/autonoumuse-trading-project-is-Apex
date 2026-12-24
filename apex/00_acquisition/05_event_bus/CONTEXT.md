---
title: 05 — Event Bus
component: event_bus
status: scaffolded
updated: 2026-12-12
---

# 05 — Event Bus

## Kaam

Connectors ko consumers se alag karna. Ek ingest hua event, kai authorized consumers alag alag receive kar saken.

## Reads

| Input | Path |
|---|---|
| Envelope contract | `../../_shared/contracts/event-envelope.md` |
| Schema contract | `../06_schema_registry/schemas/` |

## Does

Events ko domain/type ke hisaab se topics par publish karta hai. Candidate tech: Kafka ya equivalent (final choice benchmark ke baad).

Illustrative topics:

```
fx.quotes.raw          fx.trades.raw         macro.releases.raw
centralbank.documents.raw                    derivatives.options.raw
positioning.cot.raw    news.events.raw       broker.orders.raw
broker.executions.raw  connector.health
```

**Yeh naam illustrative hain** — final topic registry `topics.yaml` mein aayega.

## Writes

| Output | Path |
|---|---|
| Topic registry | `topics.yaml` |
| Partition policy | `partitions.md` |
| Retention config | `retention.yaml` |

## Check

- Har topic ka owner aur schema version registered ho
- Ordering guarantee per key (instrument ya source) documented ho
- Retention licence ke saath match kare
- Replay ke liye offset seek possible ho

## Failure modes

| Kya | Rok |
|---|---|
| Consumer slow — bus bhar gaya | Backpressure + bounded buffer, drop nahi |
| Topic per-symbol — infinite topics | Partition by instrument, topic 10-15 hi rahen |
| Exactly-once ka jhoota dawa | At-least-once; idempotency consumer par |

## Status

`scaffolded`.
