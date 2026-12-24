---
title: 06 — Schema Registry
component: schema_registry
status: scaffolded
updated: 2026-12-12
---

# 06 — Schema Registry

## Kaam

Har event/data type ka versioned contract. Consumer ko chupke se incompatible payload na mile.

## Reads

| Input | Path |
|---|---|
| Envelope contract | `../../_shared/contracts/event-envelope.md` |
| Connector manifests | `../02_connector_framework/connectors/*/manifest.yaml` |

## Does

Schema define, version aur validate karta hai. Har schema mein:

- Field names + types
- Required vs optional
- Units aur currency conventions
- Instrument / country identifiers
- Timestamp semantics (event time vs receive time)
- Nullability aur precision
- Source-specific extension fields
- Compatibility rule: `backward` | `forward` | `full` | `none`

Candidate formats: Avro, Protobuf, JSON Schema — final choice benchmark ke baad.

## Writes

| Output | Path |
|---|---|
| Schemas | `schemas/<topic>/v<N>.json` |
| Compatibility record | `compatibility.md` |

## Check

- Har published topic ka schema mojood ho
- Breaking change par major version bump
- Purana consumer naye events par na toote (compatibility rule verify)
- Units lazmi (pips vs price, bps vs percent) — guess nahi

## Failure modes

| Kya | Rok |
|---|---|
| Units silent badal jayen | `units` field required |
| Optional ko required bana dena | Compatibility check fail |
| Schema file code se aage nikal jaye | Schema version connector manifest mein pinned |

## Status

`scaffolded`.
