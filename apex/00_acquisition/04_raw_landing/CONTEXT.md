---
title: 04 — Raw Data Landing Zone
component: raw_landing
status: scaffolded
updated: 2026-12-12
---

# 04 — Raw Data Landing Zone

## Kaam

Original provider payload ko **as-received** form mein preserve karna. Koi cleaning, koi overwrite nahi. Yeh audit aur reprocessing ka base hai.

## Reads

| Input | Path |
|---|---|
| Connector output | `../02_connector_framework/connectors/*/` |
| Retention policy | `../../_shared/policies/data-rights.md` |

## Does

Payload ko object store mein immutable rakhta hai, saath mein metadata:

| Field | Matlab |
|---|---|
| `source_id` | Kis source se |
| `connector_id` + `connector_version` | Kaunsa code laaya |
| `received_at` | Humne kab receive kiya (UTC) |
| `provider_event_time` | Provider ne kab bheja (agar diya ho) |
| `schema_version` | Payload format version |
| `checksum` | SHA-256 |
| `licence_class` | Retention/redistribution class |
| `partition` + `offset` | Stream position (agar applicable) |

**Correction = naya object.** Purana overwrite nahi hota. Vendor revision aaye to naya version.

## Writes

| Output | Path |
|---|---|
| Objects | `objects/<source-id>/<yyyy>/<mm>/<dd>/<event-id>.<ext>` |
| Object index | `index/<yyyy-mm-dd>.jsonl` — ek line per landed object, `source_id` andar |

## Check

- Har object ka checksum verify hota hai
- Koi object do baar overwrite nahi hua (write-once)
- Retention class ke hisaab se expiry set hai
- Corrupt/incomplete object quarantine mein jata hai, index mein nahi

## Failure modes

| Kya | Rok |
|---|---|
| Partial write se corrupt file | Temp file + atomic rename |
| Galti se overwrite | Object key mein `event_id` (unique) |
| Licence ke khilaf store ho raha hai | `licence_class` write se pehle check |

## Code

| File | Kaam |
|---|---|
| `landing.py` | `RawLanding.write` — atomic write, write-once, checksum verify, index append |

Object ka din `provider_event_time` se aata hai (agar date mile), warna `received_at` se. Isse replay par object wahi path par girta hai aur duplicate nahi banta.

## Status

`implemented` — asli run se prove hua: ek object disk par, index mein ek line, dobara wahi run = `new_objects: 0`.
