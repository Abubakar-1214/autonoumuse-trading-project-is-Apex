---
title: 10.02 — Access Control, Roles aur Identity
component: access_control
layer: 10
status: implemented
updated: 2026-12-30
---

# 10.02 — Access Control, Roles aur Identity

## Kaam

Har **human, agent, service aur model** ki identity aur uska role tay karna: reader,
researcher, paper_trader, operator, governance — aur `live_trader` sirf alag, human-granted
scope par. Least privilege: research access ≠ paper trading ≠ live trading. Scoped grant
records, access log aur unauthorized-action blocks. Fail-closed: actor ya role na ho to
action **deny**.

Jawab jo yeh deta hai: "yeh kaun hai, kis scope tak kaam kar sakta hai, kis ne yeh
permission di, aur kab tak valid hai?" Aaj ka seedha jawab: **`default_deny`** — role
catalogue maujood hai, 0 grants assigned, 0 live grants.

## Research basis

| Baat | Kahan se |
|---|---|
| Permission and Identity Intelligence: har human, agent, service, model ko sirf required permissions; read / research / paper trade / live trade roles alag; inputs identities, roles, account scopes, approval policies; outputs signed scoped permissions + access logs; failure: research agent ko live order permission mil jana; control: least privilege + separate credentials/accounts; measure: permission audit findings + unauthorized-action blocks | `../../../notion_research/layer10.md` §6 |
| Autonomy-Level and Human-Oversight: observe → analyse → recommend → paper → live; explicit state machine; privilege increase sirf human authorization par | `../../../notion_research/layer10.md` §8 |
| AgentOS roles/scopes — research vs paper vs live alag | `../../../docs/agno-layer-research.md` §Layer 10 |
| Least privilege; `10_ops_control_plane` ka RBAC; har connector action audit trail mein | `../../_shared/policies/security.md` §Access |
| HITL actor rule — `confirmed_by` human actor zaroori, `NON_HUMAN_ACTORS` reject | `../../08_risk_execution/04_order_routing/CONTEXT.md` |
| Mode arm sirf human; default `paper`, `live_allowed: false` | `../../08_risk_execution/09_mode_gate/CONTEXT.md` |
| Human approval hard gate (`approved_by` human) | `../../09_learning_eval/06_retraining_queue/CONTEXT.md` |
| Audit ledger actors (`service:*`) | `../../08_risk_execution/10_audit/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Access control mein |
|---|---|---|
| Audit ledger actors (08.10) | **Maujood** — 5 events, 3 distinct service actors: `service:decision_gate`, `service:mode_gate`, `service:position_reconciliation`; 0 human actors | 3 actors observed (`kind: service`) |
| Human identities / directory | **Nahi** — koi user/role record disk par nahi | 0 human actors, 0 grants |
| Role assignments / grant records | **Nahi** — `access/` folder hi nahi | 0 grants, `live_grants: 0` |
| Mode state (08.09) | **Maujood** — `mode: paper`, `live_allowed: false`, `armed: false`, `armed_by: null` | live scope granted nahi; default paper |
| HITL confirmations (08.04) | **Nahi** — 0 orders, 0 confirmations | 0 human confirmations |
| Approvals (09.06) | **Nahi** — 0 approval records | 0 human approvals |
| Agent decision briefs | **Maujood** — 2 briefs (EURUSD / XAUUSD 2026-12-20), dry-run | agent actor refs (read-only role) |
| Access log | **Nahi** (pehla run banata hai) | 3 observed service actors ka baseline |

Aaj ka verified jawab (2026-12-30 run): role catalogue (6 roles, template — policy se:
reader, researcher, paper_trader, operator, governance, live_trader human-only) +
`actors_observed: 4` (3 service + 1 agent `agent:abstention_reviewer`, unassigned role) +
`grants: []` + `live_grants: 0` + `status: default_deny` + 7 observed decisions, saare
deny (`no_grant`). Koi human actor, koi grant, koi live permission nahi.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Security policy (roles) | `../../_shared/policies/security.md` | role rules |
| Audit ledger actors | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | observed actors |
| Mode state (08.09) | `../../08_risk_execution/09_mode_gate/state/mode.json` | live scope gate |
| HITL confirmations (08.04) | `../../08_risk_execution/04_order_routing/confirmations/<order_id>.json` | human actor evidence |
| Human approvals (09.06) | `../../09_learning_eval/06_retraining_queue/approvals/<candidate_id>.json` | human actor evidence |
| Agent decision briefs | `../../agents/records/decision_brief/<pair>/<date>.json` | agent actors |
| Role / grant feed | `--roles <json>`, `--grants <json>` | haan — naye role ya grant |
| Existing grants / log | `access/grants/<grant_id>.json`, `access/log/<date>.jsonl` | idempotent resume |

## Does

- **Role catalogue** (`apex.access.role/v1`): `role_id`, `name` (`reader` /
  `researcher` / `paper_trader` / `operator` / `governance` / `live_trader`), `scopes[]`
  (e.g. `data:read`, `research:write`, `paper:order`, `ops:control`, `governance:sign`,
  `live:order`), `max_mode`, `human_only`, `description`. `live_trader` ka `human_only:
  true`; LLM/agent ko kabhi `live_trader` ya `governance` role nahi.
- **Actor record** (`apex.access.actor/v1`): `actor_id`, `kind` (`human` / `service` /
  `agent` / `llm`), `roles[]`, `scopes[]`, `status`, `first_seen`, `last_seen`,
  `source_refs[]`; observed actors audit ledger se derive hote hain (aaj 3 service
  actors, koi role assigned nahi).
- **Grant record** (`apex.access.grant/v1`): `grant_id` (deterministic digest — actor +
  role + scope), `actor_id`, `role`, `scopes[]`, `granted_by`, `granted_at`,
  `expires_at`, `status` (`active` / `expired` / `revoked`), `reason`. `granted_by`
  must be a human actor (`NON_HUMAN_ACTORS` reject); `live:order` scope sirf human
  actor de sakta hai, expiry lazmi; `granted_at <= as_of`.
- **Access log** (`apex.access.log/v1`, jsonl): `ts`, `actor`, `action`, `scope`,
  `decision` (`allow` / `deny`), `reason`, `ref`. Access log sirf append hota hai.
- **Report** (`apex.access.report/v1`): `as_of`, `status` (`default_deny` / `available`
  / `unavailable`), `role_catalogue[]`, `actors_observed`, `grants[]`, `live_grants`,
  `denied[]`, `checks[]` (`unknown_actor`, `expired_grant`, `non_human_live_grant`,
  `role_scope_mismatch`) — har check `pass` / `fail` / `unavailable`, `spec`, `limits`.
- **Permission check** — pure Python `is_allowed(actor, action, scope, mode)`:
  unknown actor → deny; grant expired ya revoked → deny; mode `live` ke liye `live:order`
  scope + human grant chahiye; warna deny with named reason. Fail-closed default.
- **No self-escalation:** actor apna role ya scope nahi badal sakta; privilege increase
  sirf human-granted grant record se, audit trail ke saath.
- **Dedupe / immutability:** grants create-only; existing grant different content →
  conflict, exit 1.

## Spec — record schemas (proposed, `_shared/records.py` mein register nahi)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.access.role/v1` | `role_id`, `name`, `scopes`, `max_mode`, `human_only`, `description`, `schema` | `access/roles.json` (role catalogue) |
| `apex.access.actor/v1` | `actor_id`, `kind`, `roles`, `scopes`, `status`, `first_seen`, `last_seen`, `source_refs`, `schema` | `access/actors/<actor_id>.json` |
| `apex.access.grant/v1` | `grant_id`, `actor_id`, `role`, `scopes`, `granted_by`, `granted_at`, `expires_at`, `status`, `reason`, `schema` | `access/grants/<grant_id>.json` |
| `apex.access.log/v1` | `entry_id`, `ts`, `actor`, `action`, `scope`, `decision`, `reason`, `ref`, `schema` | `access/log/<date>.jsonl` |
| `apex.access.report/v1` | `as_of`, `status`, `role_catalogue`, `actors_observed`, `actors`, `grants`, `live_grants`, `denied`, `checks`, `spec`, `limits`, `schema` (`allowed`, `mode_gate` extra) | `access/report/<date>.json` |

Nullable: `expires_at`, `reason` (grant), `source_refs` empty allowed, `denied` empty.
`entry_id` = `acc-<sha256(canonical {ts, actor, action, scope, decision, reason, ref})[:16]>`
(log dedupe); actor file name = actor_id with `:`/unsafe chars replaced by `_` (Windows-safe).
`granted_by`, `revoked_by` must be human ids — `service:` prefix bhi non-human hai.

**Writes:** `access/roles.json`, `access/actors/<actor_id>.json`, `access/grants/<grant_id>.json`,
`access/log/<date>.jsonl`, `access/report/<date>.json`.

## Logic design (step-by-step)

1. **Load role catalogue** — security policy + `--roles` feed → fixed roles (template
   seeded, feed override/extension). Invalid role (unknown scope) → exit 2.
2. **Observe actors** — audit ledger actors + confirmations + approvals + agent briefs
   se distinct actors; kind infer (`human:` prefix / explicit `kind`, `service:`,
   `agent:`, `llm:`), role assignments grants se attach.
3. **Load grants** — existing + `--grants` feed: validate `granted_by` human,
   `granted_at <= as_of`, `expires_at > granted_at`, scope role ke scope set mein ho;
   invalid → exit 2 (kuch likha nahi); duplicate same → skip; different content →
   conflict exit 1.
4. **Access decisions** — har actor ke observed action (audit event type) par
   `is_allowed` check; deny hone par `access/log` line + report `denied[]`. Human
   approval / live grant checks same helper se.
5. **Write** — actor files (kind immutable, first_seen/last_seen monotonic), grant files
   (create-only), access log day append (dedupe by `entry_id`), report day file. Report
   status: koi actor nahi → `unavailable`; koi active grant nahi → `default_deny`; warna
   `available`. Grantor/revoker bhi actor list mein observed hote hain.
6. **Exit codes** — 0 ok; 1 conflict/unreadable source; 2 unusable input. Kuch likha nahi
   exit 1/2 par.

**Look-ahead kyun nahi:** grants `granted_at <= as_of`; expiry `expires_at <= as_of` →
expired; audit events `ts <= as_of`; koi wall clock decision mein nahi.

## Check

```
python _tools/run_access_control.py --date 2026-12-30     # default_deny
python -m unittest tests.test_access_control             # implementation ke baad
python -I _tools/links.py
python -I _tools/paths.py
```

- 2026-12-30: 4 actors observed (3 service + 1 agent), 7 decisions / 7 deny, 0 grants, `live_grants: 0`, `default_deny`
- Unknown actor / expired grant / LLM grant → deny
- `live:order` scope bina human grant ke kisi ko nahi
- Same input dobara → duplicate skip
- links aur paths checks clean

## Failure modes

| Kya | Rok |
|---|---|
| Research agent ko live order permission | `live:order` scope sirf human-granted, expiry ke saath; role × scope matrix |
| LLM ya agent grant bana le | `granted_by` human actor zaroori; `NON_HUMAN_ACTORS` reject |
| Expired ya revoked grant se action ho jaye | Har decision par `expires_at > as_of` + status active check |
| Unknown actor default allow ho jaye | `is_allowed` default deny; unknown actor → deny + log |
| Actor apna scope badha le | Self-grant refuse; privilege increase sirf human grant record se |
| Grant record overwrite ya edit ho | Create-only immutable; conflict → exit 1 |
| Access log missing | Har observed action ka allow/deny line; report `denied[]` |
| Mode paper ho magar live grant valid ho | Mode gate (`08.09`) khud `live_allowed: false` rakhta hai; access control live grant ko paper mode mein effective nahi manta |

## Status

`implemented` — 5 schemas registered (`apex.access.role/v1`, `apex.access.actor/v1`,
`apex.access.grant/v1`, `apex.access.log/v1`, `apex.access.report/v1`), code
(`access_control.py`) + run tool (`_tools/run_access_control.py`) + 45 tests + real
records (`access/roles.json` 6 roles, `access/actors/` 4 actors, 0 grants,
`access/log/2026-12-30.jsonl` 7 deny lines, `access/report/2026-12-30.json` status
`default_deny`). Order: 3/10.
