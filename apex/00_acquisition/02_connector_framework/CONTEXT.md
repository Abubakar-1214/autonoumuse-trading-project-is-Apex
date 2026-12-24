---
title: 02 — Connector Framework
component: connector_framework
status: scaffolded
updated: 2026-12-12
---

# 02 — Connector Framework

## Kaam

Har source ke liye ek adapter, jo ek hi lifecycle follow kare. Naya source add karne par poora ingestion platform dobara nahi likhna padta.

## Reads

| Input | Path |
|---|---|
| Lifecycle contract | `../../_shared/contracts/connector-lifecycle.md` |
| Envelope contract | `../../_shared/contracts/event-envelope.md` |
| Approved source | `../01_source_registry/sources/<source-id>.md` |

## Does

Connector lifecycle chalata hai:

```
configure → authenticate → discover/subscribe → fetch/receive
   → parse/decode → attach metadata → publish → checkpoint/ack
   → reconnect/recover → report health
```

Protocol native rehta hai (WebSocket, FIX, REST, SFTP, SDMX, RSS, webhook). Sirf **output** common envelope mein aata hai. Sab connectors ko ek hi transport mein zabardasti nahi dalna.

## Writes

| Output | Path |
|---|---|
| Connector implementation | `connectors/<name>/connector.py` |
| Connector manifest | `connectors/<name>/manifest.yaml` |
| Test fixtures | `connectors/<name>/fixtures/` |

## Manifest ka shape

```yaml
connector_id: fred_poller
source_id: fred
connector_version: 1.0.0
protocol: rest
schedule: "*/15 * * * *"      # optional; streaming connectors ke liye null
emits: [macro.releases.raw]
schema_version: 1
owner: unassigned
```

## Check

- Connector `connector-lifecycle.md` ke har stage ko handle karta hai, ya explicitly likhta hai ke woh N/A hai
- Emitted events `event-envelope.md` validate karte hain
- Sample payload ke saath test pass hota hai
- Rate limit connector ke andar enforce hota hai, caller par nahi

## Failure modes

| Kya | Rok |
|---|---|
| Connector crash par data silently gayab | Dead-letter queue; `10_ops_control_plane` mein record |
| Duplicate events | `event_id` deterministic ho (source + seq + ts ka hash) |
| Protocol leak — sab kuch REST mein force | Native adapter; envelope sirf output par |
| Credentials connector ke andar hardcoded | Sirf secret reference |

## Code

| File | Kaam |
|---|---|
| `envelope.py` | `Event`, `build_event`, `make_event_id`, `sha256_hex` — pure, koi I/O nahi |
| `rate_limit.py` | `TokenBucket`, `from_source_record("120/min")` — clock aur sleeper injectable |
| `base.py` | `Connector` ABC + `run_once` (lifecycle order yahin enforce hai), `FileStateStore` |

## Status

`implemented` — envelope, rate limit aur base lifecycle likhe hue hain; 17 tests pass (`python -m unittest discover -s tests`, `apex/` se).
