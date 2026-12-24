---
title: Event Envelope
type: contract
version: 1
stability: stable
updated: 2026-12-12
---

# Event Envelope

Har connector jo bhi publish kare, is envelope ke andar karta hai. Protocol native rehta hai — sirf **output** ka shape fix hai.

## Required fields

| Field | Type | Matlab |
|---|---|---|
| `event_id` | string | Deterministic: `sha256(source_id + seq/ts + payload_hash)[:32]`. Duplicate detect isi se hota hai. |
| `source_id` | string | `01_source_registry` ka id |
| `connector_id` | string | Kaunsa connector |
| `connector_version` | semver | Kaunsa code |
| `data_domain` | enum | `fx_quotes`, `fx_trades`, `macro`, `centralbank`, `derivatives`, `positioning`, `news`, `broker_orders`, `broker_fills`, `health` |
| `event_type` | string | e.g. `quote_update`, `release_published` |
| `provider_event_time` | ISO-8601 UTC | Provider ne kab bheja. Null ho sakta hai. |
| `received_at` | ISO-8601 UTC | Humne kab receive kiya. **Kabhi null nahi.** |
| `schema_version` | int | `06_schema_registry` ka version |
| `payload_format` | enum | `json`, `csv`, `xml`, `parquet`, `binary`, `fix` |
| `payload` | object/ref | Actual data, ya `04_raw_landing` ka object reference |
| `payload_hash` | string | SHA-256 of raw bytes |
| `licence_class` | enum | `public_domain`, `licensed_internal_use`, `restricted`, `embargoed` |

## Optional fields

| Field | Kab |
|---|---|
| `instrument_id` | Market data ho to lazmi |
| `partition` / `offset` | Streaming se aaya ho |
| `sequence_number` | Provider de raha ho — gap detection ke liye |
| `revision` | Vendor ne historical data revise kiya |
| `extension` | Source-specific extra fields (namespace ke andar) |

## Example

```json
{
  "event_id": "9f2c1a4b7e0d3c58a1b2c3d4e5f60718",
  "source_id": "fred",
  "connector_id": "fred_poller",
  "connector_version": "1.0.0",
  "data_domain": "macro",
  "event_type": "release_published",
  "instrument_id": null,
  "provider_event_time": "2026-12-11T13:30:00.000Z",
  "received_at": "2026-12-11T13:30:04.118Z",
  "schema_version": 1,
  "payload_format": "json",
  "payload_hash": "b1946ac92492d2347c6235b4d2611184",
  "licence_class": "public_domain",
  "payload": { "series_id": "CPIAUCSL", "value": 0.3 }
}
```

## Rules

1. `received_at` kabhi null nahi — agar provider time nahi de raha to bhi.
2. `provider_event_time` aur `received_at` **alag** hain. Inhe merge na karo — latency measurement isi se hoti hai.
3. `event_id` deterministic hona chahiye, warna dedup kaam nahi karega.
4. `payload_hash` raw bytes par, parsed object par nahi.
5. `licence_class` ke baghair event bus par publish nahi hota.
6. `extension` ke andar source-specific fields — core fields ko touch na karo.
