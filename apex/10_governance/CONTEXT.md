---
title: 10 — Reliability, Security aur Governance
layer: 10
status: scaffolded
updated: 2026-12-30
---

# 10 — Reliability, Security aur Governance

## Is layer ka kaam

Layers 00–09 system ko **chalati** hain aur seekhti hain. Yeh layer poochhti hai:
**"Kaun authorize karta hai, kis permission se, aur kis record par?"** — model/strategy
registry aur lineage, access control aur roles, secrets governance, policy aur
compliance checks, incident aur postmortem log, observability/tracing, backup aur
disaster recovery, change management, security monitoring aur governance board sign-off.

Paanch cheezein is layer mein lazmi hain, warna baqi sab bekar hai:

1. **Default deny, fail-closed.** Registry record na ho to deploy nahi, role na ho to
   permission nahi, compliance sign-off na ho to live nahi, restore verify na ho to
   restart nahi. "Pata nahi" ka matlab "theek hai" nahi. Aaj ka sach: `registry_empty`,
   `default_deny`, `paper_only`, `no_incidents`, `no_backups`, `not_ready_for_live`.
2. **Secrets kabhi value ke saath nahi.** Sirf reference (`vault://…`, `env:NAME`) —
   record, log, trace ya doc mein value kabhi nahi. Scrubber aur leak scan lazmi.
   (`../_shared/policies/security.md` §Secrets, §Logging)
3. **Insaan hi authorize karta hai.** LLM / agent / service kabhi approval, sign-off,
   live permission ya autonomy increase nahi kar sakta. Separation of duties: requester
   ≠ approver. Pehli 100 live trades manual approval. (research:
   `../../docs/agno-layer-research.md` §Layer 10 — roles/scopes, approvals queue;
   `../../notion_research/layer10.md` §6, §8)
4. **Append-only immutable record.** Registry versions, sign-offs, incidents,
   postmortems, change records — correction naya record hai, purana badalta nahi. Audit
   ledger (`../08_risk_execution/10_audit/CONTEXT.md`) append-only hash-chained hai;
   yeh layer usay padhti hai, verify karti hai, badalti nahi.
5. **Layer 10 execute nahi karti — authorize karti hai.** Order, pre-trade risk, kill
   switch aur mode gate Layer 08 ke hain; promotion gate 09.06 ka. Layer 10 unhe
   registry/allowlist, permission, policy, sign-off aur evidence deti hai. Aaj koi
   Layer 10 record kisi live gate ko allow nahi karta — har output fail-closed
   reference hai, koi override nahi.

## Is group ki components

| # | Folder | Kaam | Status |
|---|---|---|---|
| 01 | `01_model_registry/` | Model/strategy registry aur lineage — version, hash, training window, deployment allowlist | `implemented` |
| 02 | `02_access_control/` | Roles, identities, scoped permissions, access log, unauthorized-action block | `implemented` |
| 03 | `03_secrets_governance/` | Secret references (value kabhi nahi), rotation status, leak scan | `implemented` |
| 04 | `04_policy_compliance/` | Obligations register aur policy control checks — pass / fail / unavailable | `implemented` |
| 05 | `05_incident_log/` | Incident records, severity, timeline, postmortem, MTTD / MTTR | `implemented` |
| 06 | `06_observability_tracing/` | Run traces, tool calls, latency aur cost telemetry, health report | `implemented` |
| 07 | `07_backup_dr/` | Backup manifest, restore test, recovery plan, safe-restart authorization | `implemented` |
| 08 | `08_change_management/` | Change records, human approval, rollback plan, post-change verification | `implemented` |
| 09 | `09_security_monitoring/` | Cyber alerts — audit chain, out-of-scope actor, secret leak, rotation due | `implemented` |
| 10 | `10_governance_board/` | Sign-offs, autonomy-level state machine, readiness review, decision reconstruction | `implemented` |

## Data reality — kya maujood hai, kya nahi (2026-12-30)

| Cheez | Halat |
|---|---|
| Audit ledger (08.10) | **Maujood** — `../08_risk_execution/10_audit/audit/2026-12.jsonl`: 5 events (2 `intent_seen`, 1 `mode_change`, 2 `reconciliation`), hash-chained; actors `service:decision_gate`, `service:mode_gate`, `service:position_reconciliation` |
| Mode gate (08.09) | **Maujood** — `../08_risk_execution/09_mode_gate/state/mode.json`: `mode: paper`, `live_allowed: false`, `manual_approval_required: true`, `armed: false` |
| Kill switch (08.08) | **Maujood** — `../08_risk_execution/08_kill_switch/state/kill_switch.json`: `status: clear`, `armed: false`, `sequence: 0` |
| Reconciliation (08.07) | **Maujood** — `../08_risk_execution/07_position_reconciliation/recon/2026-12-29.json` `no_book`; account snapshot `5,826,362.00 USD` |
| Retraining queue (09.06) | **Maujood** — 2 day reports; 1 candidate `rc-79607e0eafff81c8` `blocked` (`champion_unavailable`); 0 promotions; 0 human approvals |
| Strategy library (07.04) | **Khali** — 0 specs, `library_state: empty` |
| Experiment registry (09.01) | **Maujood** — 33 validation experiments + 2 `no_trade` episodes |
| Eval runs (09.02) | **Maujood** — 1 run (`2026-12-29.json`: 12 pass, 3 fail, 7 unavailable) |
| Drift alerts (09.04) | **Maujood** — `2026-12-30.jsonl`: EURUSD `watch`, XAUUSD `alert` |
| Decisions (07.10) | **Maujood** — EURUSD / XAUUSD 2026-12-24: `no_trade`, `intents: []` |
| Policies | **Maujood** — `../_shared/policies/security.md`, `../_shared/policies/data-rights.md` |
| Model versions / trained artifacts | **Nahi** — 0 models, 0 registered versions |
| Model/strategy registry | **Maujood (10.01 implemented)** — `01_model_registry/registry/index.json`: `status: registry_empty`, 0 entries, 0 allowlist, `champions: {}`, coverage `null` (0 trained artifacts, 0 promotions, 0 human approvals; 3 blocked 09.06 candidates recorded as refs only) |
| Human identities / role grants | **Nahi** — 0 human actors audit ledger mein, 0 grant records; `default_deny` (10.02 implemented: 4 observed actors — 3 service + 1 agent — 0 grants) |
| Secret store / inventory | **Nahi** — koi vault/store nahi. 10.03 implemented: 4 config-observed refs (2 vault: `vault://apex/providers/fred`, `vault://apex/providers/tradingview`; 2 env: `env:FRED_API_KEY`, `env:MT5_TERMINAL_PATH`), 0 feed refs, 0 rotation records, `status: unavailable` (`secret_store_unavailable`), leak scan 0 findings (145 files), egress allowlist `unavailable` |
| Compliance obligations / legal review | **Nahi** — 0 obligations, 0 sign-offs; live ke liye compliance `unavailable`. 10.04 implemented: `policy/report/2026-12-30.json` status `paper_only`, `live_ready: false` — `policy_docs_present` pass, `source_approvals_present` pass (4 notes), `recordkeeping_chain_ok` pass (5 events), `mode_is_paper` pass, `broker_terms_complete` fail (margin rate, call level, stop-out, commission missing), `obligations_register` / `compliance_signoff` / `legal_review` unavailable |
| Incidents / postmortems / runbooks | **Nahi** — 0 incidents, 0 postmortems, 0 runbooks (10.05 implemented: `no_incidents`) |
| Backups / restore tests | **Nahi** — 0 backups, 0 restore tests, 0 plans. 10.07 implemented: `dr/restart_auth/2026-12-30.json` status `blocked` 4/8 pass (`audit_chain_ok`, `broker_reconciled`, `kill_switch_readable`, `mode_default_paper`), blocked by `no_backup`, `restore_not_tested`, `recovery_plan_missing`, `human_approval_missing`; `no_backups`, rpo/rto `null`, restore pass rate `null`; state inventory 138 files / 612,862 bytes unbacked |
| Change records | **Nahi** — 0 change requests, 0 approvals, 0 verifications (10.08 implemented: `changes/index.json` status `no_changes`, freeze `unavailable`; compliance `paper_only` + 0 sign-offs, so a `live_affecting` change stays blocked) |
| Traces / latency / cost telemetry | **Partial** — 10.06: 5 trace runs (3 audit-derived + 2 agent briefs), health `partial`; latency aur cost `unavailable` (koi timing/cost record nahi) |
| Governance sign-offs | **Nahi** — 0 sign-offs; autonomy level `paper`; live readiness `not_ready`. 10.10 implemented: `board/reviews/2026-12-30.json` verdict `not_ready_for_live`, 13 checks (4 pass, 5 fail, 4 unavailable), 9 open conditions, 2 reconstructions `partial` (`model_version_not_registered`) |
| Security alerts | **Nahi** — 0 alerts, 0 tasks. 10.09 implemented: `security/report/2026-12-30.json` status `no_alerts`, 9 checks — `audit_chain` pass (5 events, seq 1..5, head `b5b400e53c63`), `out_of_scope_actor` pass (7 deny lines, sab `no_grant`, 4 actors, 0 grants), `non_human_privileged` pass, `secret_leak` pass (0 findings / 145 files), `recon_mismatch` pass (`no_book`), `unexpected_broker_activity` pass (0 pos / 0 orders), `unapproved_change` pass (0 allowlisted, 0 change records), `credential_overdue` + `vulnerability_scan` `unavailable` |

Jahan data nahi hai wahan verdict `unavailable` / `no_*` hai — number invent nahi hota. Aaj
is layer ka expected jawab: **koi registry entry nahi, koi live grant nahi, koi incident
nahi, koi backup nahi — aur live trading ke liye `not_ready`** — aur wahi sach record
hota hai.

## Implementation order

`01` → `06` → `02` → `03` → `04` → `05` → `09` → `08` → `07` → `10`

Wajah: `01` model registry sab se pehle — 09.06 ka promotion gate iska muntazir hai
(`layer10_registry_present`) aur aaj hi `registry_empty` ka jawab 09.06 ke candidates /
promotions aur 07.04 library se ban jata hai; baqi components isi ke version refs use karte
hain. `06` observability/tracing doosra — audit ledger ke 5 events se aaj hi trace ban
sakta hai aur incident/security/board ko evidence deta hai. `02` access control teesra —
actor/role model (audit actors + `NON_HUMAN_ACTORS`) har approval aur sign-off check ki
bunyad hai. `03` secrets governance chautha — policy refs + records par leak scan aaj chal
sakta hai (store `unavailable`). `04` policy compliance paanchwa — policy docs + current
state se checks (`paper_only`). `05` incident log chhata — kill switch / recon / mode
state se feed hota hai, aaj `no_incidents`. `09` security monitoring saatwa — audit chain,
access log aur secrets report par. `08` change management aathwa — registry versions,
promotions aur sign-offs par. `07` backup/DR nauwa — state directories ka manifest aur
restore test (aaj `no_backups`). `10` governance board daswa — sab ka consumer: readiness
review aur sign-off (`not_ready`, autonomy `paper`).

## Reads (poore layer ki taraf se)

| Upstream | Kya | Path |
|---|---|---|
| 08.10 | Audit ledger | `../08_risk_execution/10_audit/audit/2026-12.jsonl` |
| 08.09 | Mode gate state | `../08_risk_execution/09_mode_gate/state/mode.json` |
| 08.08 | Kill switch state | `../08_risk_execution/08_kill_switch/state/kill_switch.json` |
| 08.07 | Reconciliation + account snapshot | `../08_risk_execution/07_position_reconciliation/recon/<date>.json`, `../08_risk_execution/07_position_reconciliation/recon/account/<date>.json` |
| 08.04 | HITL confirmation records | `../08_risk_execution/04_order_routing/confirmations/<order_id>.json` |
| 07.04 | Strategy library + index | `../07_strategy/04_strategy_library/library/index.json` |
| 07.10 | Trade intent decisions | `../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` |
| 09.01 | Experiment registry + episodes | `../09_learning_eval/01_experiment_registry/experiments/<experiment_id>.json`, `../09_learning_eval/01_experiment_registry/episodes/<episode_id>.json` |
| 09.02 | Eval runs | `../09_learning_eval/02_evaluation_harness/evals/<date>.json` |
| 09.04 | Drift alerts | `../09_learning_eval/04_drift_detection/alerts/<date>.jsonl` |
| 09.06 | Retraining queue + candidates + promotions | `../09_learning_eval/06_retraining_queue/queue/<date>.json`, `candidates/<candidate_id>.json`, `promotions/<promotion_id>.json` |
| 09.07 | Track record | `../09_learning_eval/07_track_record/track_record/<date>.json` |
| 09.08 | Cost / mistake ledger | `../09_learning_eval/08_cost_mistake_ledger/ledger/<yyyy-mm>.jsonl` |
| 09.09 | Knowledge claims | `../09_learning_eval/09_knowledge_base/claims/<claim_id>.json` |
| 09.10 | Research question queue | `../09_learning_eval/10_research_question_queue/queue/<date>.json` |
| 01.07 | Broker config | `../01_integrity/07_instrument_intel/instruments/brokers/exness.json` |
| 00.01 | Source approvals | `../00_acquisition/01_source_registry/sources/` |
| 01.10 | Entitlements / spend | `../01_integrity/10_entitlement_cost/` |
| policies | Security + data rights | `../_shared/policies/security.md`, `../_shared/policies/data-rights.md` |
| agents | Decision briefs + design | `../agents/records/decision_brief/<pair>/<date>.json`, `../agents/DESIGN.md` |
| research | Research notes / docs | `../../docs/agno-layer-research.md`, `../../docs/notion-research-map.md`, `../../notion_research/layer10.md` |

## Writes (poore layer ki taraf se)

| Output | Path |
|---|---|
| Registry entries + index | `01_model_registry/registry/entries/<entry_id>.json`, `01_model_registry/registry/index.json` |
| Roles, actors, grants, access log, report | `02_access_control/access/roles.json`, `access/actors/<actor_id>.json`, `access/grants/<grant_id>.json`, `access/log/<date>.jsonl`, `access/report/<date>.json` |
| Secret refs/rotations, inventory + report | `03_secrets_governance/secrets/refs/<secret_id>.json`, `03_secrets_governance/secrets/rotations/<rotation_id>.json`, `03_secrets_governance/secrets/inventory.json`, `03_secrets_governance/secrets/report/<date>.json` |
| Obligations, compliance checks + report | `04_policy_compliance/policy/obligations.json`, `04_policy_compliance/policy/checks/<date>.json`, `04_policy_compliance/policy/report/<date>.json` |
| Incidents, postmortems + index | `05_incident_log/incidents/<incident_id>.json`, `05_incident_log/incidents/<incident_id>.postmortem.json`, `05_incident_log/incidents/index.json` |
| Traces, trace index + health report | `06_observability_tracing/tracing/runs/<run_id>.json`, `06_observability_tracing/tracing/index.json`, `06_observability_tracing/observability/health/<date>.json` |
| Backup manifests, restore tests, DR plan, restart auth | `07_backup_dr/backup/manifests/<backup_id>.json`, `07_backup_dr/backup/restore_tests/<test_id>.json`, `07_backup_dr/dr/plans/<plan_id>.json`, `07_backup_dr/dr/restart_auth/<date>.json` |
| Change records, verifications + index | `08_change_management/changes/<change_id>.json`, `08_change_management/changes/verifications/<change_id>.json`, `08_change_management/changes/index.json` |
| Security alerts, report, remediation tasks | `09_security_monitoring/security/alerts/<date>.jsonl`, `09_security_monitoring/security/report/<date>.json`, `09_security_monitoring/security/tasks/<task_id>.json` |
| Sign-offs, reviews, autonomy transitions, reconstructions | `10_governance_board/board/signoffs/<signoff_id>.json`, `10_governance_board/board/reviews/<date>.json`, `10_governance_board/board/autonomy/<transition_id>.json`, `10_governance_board/board/reconstructions/<decision_id>.json` |

Har record `_shared/records.py` ke envelope se guzrega —
[record-envelope](../_shared/contracts/record-envelope.md).
Schema ids (proposed, implementation par `_shared/records.py` mein register honge):
`apex.registry.entry/v1`, `apex.registry.index/v1`, `apex.access.role/v1`,
`apex.access.actor/v1`, `apex.access.grant/v1`, `apex.access.log/v1`,
`apex.access.report/v1`, `apex.secret.ref/v1`, `apex.secret.report/v1`,
`apex.compliance.obligation/v1`, `apex.compliance.check/v1`,
`apex.compliance.report/v1`, `apex.incident.record/v1`,
`apex.incident.postmortem/v1`, `apex.incident.index/v1`, `apex.trace.run/v1`,
`apex.obs.health/v1`, `apex.backup.manifest/v1`, `apex.backup.restore_test/v1`,
`apex.dr.plan/v1`, `apex.dr.restart_auth/v1`, `apex.change.record/v1`,
`apex.change.verification/v1`, `apex.change.index/v1`, `apex.security.alert/v1`,
`apex.security.report/v1`, `apex.governance.signoff/v1`, `apex.governance.review/v1`,
`apex.governance.autonomy/v1`, `apex.governance.reconstruction/v1`
(har component apne CONTEXT mein poora set rakhta hai).

## Is layer ke failure modes

| Kya | Rok |
|---|---|
| Unknown model version production mein chale | Registry allowlist default-deny; hash + training window + approval ke bagair entry `approved` nahi; 09.06 ka `layer10_registry_present` gate |
| Research agent ko live order permission mil jaye | Role × scope matrix; live grant sirf insaan de aur expiry ho; unknown actor deny (`02`) |
| LLM / agent khud approve ya sign-off kar de | `NON_HUMAN_ACTORS` reject; separation of duties (requester ≠ approver); human actor check (`02`, `08`, `10`) |
| Secret value record / log / trace mein aa jaye | Sirf reference record; scrubber + leak scan; value key feed reject (`03`, `06`, `09`) |
| Audit chain tamper ya gap chhup jaye | `verify_ledger` fail → security alert, restart auth block (`09`, `07`) |
| Policy / licence check ko "theek hai" samajhna | Har check `pass` / `fail` / `unavailable`; compliance sign-off na ho to live block (`04`) |
| Critical fault miss ya alert fatigue | Severity tiers + runbook + escalation; expected states incident nahi (`05`) |
| Incident ka postmortem na ho | `postmortem_required` sev1/sev2 par; action items owner + status ke saath (`05`) |
| Restore ke baad duplicate order ya stale position | Restart sirf audit chain verify + broker reconciliation + paper default ke baad (`07`) |
| Change bina approval ya bina rollback | Change record approval + rollback plan lazmi; freeze window; post-change verification (`08`) |
| Autonomy level silently escalate ho jaye | Explicit state machine; step ek waqt mein; sirf human authorization; audit (`10`) |
| Governance board execution par authority le le | Board sirf authorize karti hai; order/risk/mode Layer 08 ke paas hai; sign-off evidence ref hai, order nahi |
| Registry / governance khud live behaviour badal de | Layer 10 koi gate nahi chalati; records aur verdict sirf reference — owners Layer 07/08/09 hain |

## Check

```
python -I _tools/links.py
python -I _tools/paths.py
python -m unittest discover -s tests
python _tools/run_model_registry.py --date 2026-12-30     # 10.01: registry_empty
python _tools/run_secrets_governance.py --date 2026-12-30 # 10.03: unavailable, 4 observed refs
python _tools/run_policy_compliance.py --date 2026-12-30  # 10.04: paper_only, live_ready false
python _tools/run_backup_dr.py --date 2026-12-30         # 10.07: no_backups, restart blocked 4/8
```

10.01, 10.02, 10.06, 10.03, 10.04 aur 10.07 implemented hain (code + run tool + tests + records);
baqi 4 contracts `scaffolded` hain — unka run command + unit tests implementation ke
saath aayenge.

## Status

`scaffolded` — 10.01 implemented (registry = `registry_empty`, 0 entries, 0 allowlist);
10.02 implemented (4 observed actors, 0 grants, `default_deny`); 10.06 implemented
(5 traces, health `partial`); 10.03 implemented (`unavailable`, 4 config-observed
refs, 0 feed refs, 0 rotation records, leak scan 0 findings); 10.04 implemented
(`paper_only`, `live_ready: false`, 8 checks — 4 pass, 1 fail, 3 unavailable, 0
obligations, 0 sign-offs); 10.07 implemented (`no_backups`, 0 manifests, 0 restore
tests, 0 plans, restart `blocked` 4/8, `blocked_by` 4 codes, 138 state files /
612,862 bytes unbacked); baqi 4 components ke contracts likhe hue hain, unka
code/test/record abhi nahi.
