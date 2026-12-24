---
title: 10 — Ops Control Plane
component: ops_control_plane
status: scaffolded
updated: 2026-12-12
---

# 10 — Ops Control Plane

## Kaam

Central management: connector lifecycle, secrets, quotas, health, replay, audit. Yeh layer ke baaki 9 components par lagta hai — unke andar nahi, unke upar.

## Reads

| Input | Path |
|---|---|
| Source records | `../01_source_registry/sources/` |
| Connector manifests | `../02_connector_framework/connectors/*/manifest.yaml` |
| Security policy | `../../_shared/policies/security.md` |

## Does

- Connector create / update / pause / resume
- Credential **reference** aur secret rotation
- Subscription management
- Rate limits aur quota budgets
- Retry / timeout configuration
- Health aur lag dashboards
- Connector version deploy / rollback
- Access control + audit trail
- Dead-letter inspection aur replay
- Cost aur licence usage monitoring

**Credentials secrets manager mein hote hain.** Code, logs ya event payloads mein passwords/API keys kabhi nahi.

## Writes

| Output | Path |
|---|---|
| Secrets refs | `secrets.yaml` (refs only, values nahi) |
| Entitlements | `entitlements.yaml` |
| Health snapshots | `health/<source-id>.json` |
| Audit trail | `audit/<yyyy-mm>.jsonl` |
| Dead-letter | `dead_letter/` |

## Check

- `secrets.yaml` mein koi raw key na ho — sirf `vault://` ya env ref
- Har connector action audit trail mein ho
- Entitlement expiry date ho; expired par connector auto-suspend
- Dead-letter replay idempotent ho

## Failure modes

| Kya | Rok |
|---|---|
| Secret leak log mein | Structured logging + scrubber |
| Expired licence par data aata rahe | Entitlement check publish se pehle |
| Koi bhi connector pause kar sake | RBAC + audit |
| Replay duplicate paida kare | Replay idempotency key |

## Status

`scaffolded`.
