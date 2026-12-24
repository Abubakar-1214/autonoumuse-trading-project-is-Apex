---
title: 01 — Source Registry
component: source_registry
status: scaffolded
updated: 2026-12-12
---

# 01 — Source Registry

## Kaam

Har provider, institution, broker, venue aur internal service ka central catalogue. Yeh **gate** hai: jo source yahan approved nahi, uska connector banta hi nahi.

## Reads

| Input | Path |
|---|---|
| Data request | Layer owner se (issue / request file) |
| Rights policy | `../../_shared/policies/data-rights.md` |

## Does

Har source ka record rakhta hai — provider type, coverage, endpoint docs, access method, auth, licence, rate limits, update frequency, SLA, owner, status.

Request aane par: licence check → coverage check → cost/quota check → approve ya reject.

## Writes

| Output | Path |
|---|---|
| Source records | `sources/<source-id>.md` (ek file per source) |
| Approval decision | `decisions/<source-id>.md` |

## Source record ka shape

```yaml
source_id: fred
provider_type: government          # broker | venue | central_bank | government | vendor | news | internal
domains: [macro, rates]
instruments: [USD, EUR]
access_method: rest                # rest | websocket | fix | sftp | file | rss | sdmx | webhook | db
auth: api_key_ref                  # secrets manager ka reference, key khud nahi
licence: public_domain
permitted_use: internal_research
redistribution: prohibited
rate_limit: 120/min
update_frequency: daily
timezone: America/Chicago
sla: best_effort
connector_owner: unassigned
connector_version: null
status: approved                   # proposed | approved | suspended | retired
```

## Check

- Har record mein `licence`, `permitted_use`, `redistribution` bhara ho
- `auth` sirf secret reference ho, actual key kabhi nahi
- `status: approved` ke baghair `02_connector_framework` mein koi connector nahi
- Duplicate `source_id` na ho

## Failure modes

| Kya ghalat ho sakta hai | Rok |
|---|---|
| Licence ke baghair source add ho jaye | `status` default `proposed`; approve karne ke liye licence field lazmi |
| Rate limit unknown ho | Unknown = `null` = connector nahi banega |
| Ek source ke do record ban jayen | Filename = `source_id`, duplicate par check fail |

## Status

`scaffolded` — folder bana, records nahi.
