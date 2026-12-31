---
title: 10.09 — Security Monitoring (Cyber)
component: security_monitoring
layer: 10
status: implemented
updated: 2026-12-31
---

# 10.09 — Security Monitoring (Cyber)

## Kaam

Cyber aur security monitoring — audit ledger, access log, secrets report, registry aur
change records par **checks aur alerts**: audit chain tamper/gap, out-of-scope actor
action, non-human actor ka privileged kaam, secret leak, credential rotation overdue,
unexpected broker/account activity, recon mismatch. Har alert ke saath evidence ref aur
remediation task (owner + status). Alert fatigue se bachne ke liye severity + dedupe.

Jawab jo yeh deta hai: "kya kisi ne scope se bahar kaam kiya, chain toota, ya credential
leak hua?" Aaj ka seedha jawab: **`no_alerts`** — audit chain verify pass, access log
7 default-deny lines (0 grants, 0 violations), secrets leak scan 0 findings (145 files),
rotation state `unavailable`, recon `no_book`, account flat, 0 alerts, 0 tasks.

Yeh component **observe-and-alert only** hai: koi order/kill switch/mode nahi badalta.
Critical alert 10.05 incident aur 10.10 board ke liye ek ref hai, action nahi.

## Research basis

| Baat | Kahan se |
|---|---|
| Cybersecurity and Secret-Protection Intelligence: API keys, credentials, servers, data stores, model endpoints, network access protect karo; inputs identity logs, secrets inventory, vulnerability scans, infrastructure config; outputs access policy, threat alerts, remediation tasks; failure: leaked broker API key ya compromised model tool; control: secret vault, rotation, network isolation, least privilege; measure: critical vulnerability age + unauthorized access incidents | `../../../notion_research/layer10.md` §5 |
| Explainability and Decision-Audit Intelligence: decision-time snapshot immutable; audit reconstruction completeness; tamper na ho | `../../../notion_research/layer10.md` §3 |
| Audit ledger hash chain — `verify_ledger` tamper ya gap par fail; order path fail-closed | `../../08_risk_execution/10_audit/CONTEXT.md` |
| Security policy — scrubber, egress allowlist, least privilege | `../../_shared/policies/security.md` |
| Access log + grant rules (10.02) | `../02_access_control/CONTEXT.md` |
| Secrets report + rotation (10.03) | `../03_secrets_governance/CONTEXT.md` |
| Registry changes (10.01) aur change records (10.08) | `../01_model_registry/CONTEXT.md`, `../08_change_management/CONTEXT.md` |
| Broker / account snapshot — unexpected activity | `../../08_risk_execution/07_position_reconciliation/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-31 run)

| Cheez | Halat | Security monitoring mein |
|---|---|---|
| Audit ledger (08.10) | **Maujood** — `../../08_risk_execution/10_audit/audit/2026-12.jsonl`: 5 events, seq 1..5, hash-chained; verify pass, head `b5b400e53c63` | `audit_chain: pass` |
| Access log (10.02) | **Maujood** — `../02_access_control/access/log/2026-12-30.jsonl`: 7 deny lines, sab `no_grant`, 4 actor (max 2 per actor), 0 allow, 0 grants | `out_of_scope_actor: pass` |
| Access report (10.02) | **Maujood** — `../02_access_control/access/report/2026-12-30.json`: `default_deny`, 0 grants, 4 observed actors | known-actor set |
| Secret leak scan (10.03) | **Maujood** — `../03_secrets_governance/secrets/report/2026-12-30.json`: leak_scan 0 findings across 145 scanned files | `secret_leak: pass` |
| Credential rotation | **Nahi** — 0 refs carry `last_rotated` + `rotation_days`, 0 rotation records; rotation check `unavailable` | `credential_overdue: unavailable` |
| Registry (10.01) | **Maujood** — `../01_model_registry/registry/index.json`: `registry_empty`, 0 entries, 0 allowlisted | `unapproved_change: pass` (0 allowlisted) |
| Change records (10.08) | **Nahi** — changes folder hi nahi (`no_change_records`) | detail mein noted, alert nahi |
| Recon (08.07) | **Maujood** — `../../08_risk_execution/07_position_reconciliation/recon/2026-12-29.json`: `no_book`, 0 mismatches, internal open trades 0 | `recon_mismatch: pass` |
| Account snapshot | **Maujood** — `../../08_risk_execution/07_position_reconciliation/recon/account/2026-12-29.json`: 5,826,362.00 USD, 0 positions, 0 orders | `unexpected_broker_activity: pass` |
| Vulnerability / dependency scan | **Nahi** — koi scan artifact nahi, koi `--finding` feed nahi | `vulnerability_scan: unavailable` |
| Security incidents / alerts | **Nahi** — 0 alerts, 0 tasks | 0 alerts |

Aaj ka jawab: `status: no_alerts`, `checks`: `audit_chain: pass`,
`out_of_scope_actor: pass`, `non_human_privileged: pass`, `secret_leak: pass`,
`credential_overdue: unavailable`, `recon_mismatch: pass`,
`unexpected_broker_activity: pass`, `unapproved_change: pass`,
`vulnerability_scan: unavailable`; `open_alerts: 0`, `tasks: []`, `alerts.total: 0`.
Do checks `unavailable` hain — status `no_alerts` ka matlab "jo checks chal sake ve pass
hue", yeh nahi ke har source verified hai.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | chain verify + actor events |
| Access log (10.02) | `../02_access_control/access/log/2026-12-30.jsonl` | out-of-scope / privileged source |
| Access report (10.02) | `../02_access_control/access/report/2026-12-30.json` | known-actor set, grants |
| Secrets report (10.03) | `../03_secrets_governance/secrets/report/2026-12-30.json` | leak scan + rotation |
| Registry index (10.01) | `../01_model_registry/registry/index.json` | allowlist / approval |
| Change records (10.08) | `../08_change_management/changes/` (folder abhi nahi) | unapproved change |
| Recon / account (08.07) | `../../08_risk_execution/07_position_reconciliation/recon/2026-12-29.json`, `../../08_risk_execution/07_position_reconciliation/recon/account/2026-12-29.json` | broker state |
| Finding feed | `--finding <json|jsonl>` — `{kind, severity, title?, summary?, evidence_refs[], source_ref?, detected_at?, discovered_at?, details?}` | haan — manual security finding / vulnerability |
| Existing alerts / tasks | `security/alerts/<date>.jsonl`, `security/tasks/<task_id>.json` | idempotent resume + recurrence |

## Spec — record schemas (registered in `../../_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.security.alert/v1` | `alert_id`, `kind`, `severity`, `detected_at`, `title`, `summary`, `evidence_refs`, `status`, `remediation`, `source_ref`, `details`, `schema` | `security/alerts/<date>.jsonl` (append-only) |
| `apex.security.task/v1` | `task_id`, `alert_id`, `kind`, `severity`, `title`, `owner`, `due`, `created_at`, `status`, `closed_by`, `schema` | `security/tasks/<task_id>.json` (create-only) |
| `apex.security.report/v1` | `as_of`, `status`, `checks`, `alerts`, `open_alerts`, `tasks`, `reason`, `failing_checks`, `unavailable_checks`, `spec`, `limits`, `schema` | `security/report/<date>.json` |

Nullable (`NULLABLE_BY_SCHEMA`): alert → `summary`, `recurrence_of`; task → `closed_by`,
`due`; report → `reason`.

**Values:** `kind` ∈ `audit_chain_break`, `out_of_scope_actor`, `non_human_privileged`,
`secret_leak`, `credential_overdue`, `unexpected_broker_activity`, `recon_mismatch`,
`unapproved_change`, `vulnerability`; `severity` ∈ `critical` / `high` / `medium` /
`low`; alert `status` ∈ `open` / `triaged` / `closed`; task `status` ∈ `open` /
`in_progress` / `done`; report `status` ∈ `no_alerts` / `alerts_open` / `unavailable`.

**Identities:** `alert_id` = `sec-<sha256(canonical {kind, source_ref, evidence_refs})[:16]>`;
recurrence = `sec-<sha256(canonical {…, recurrence_of})[:16]>`; `task_id` =
`task-<sha256(alert_id)[:16]>`. `detected_at` = as-of day end (`<date>T23:59:59Z`), ya
feed ka `detected_at` (jo as_of se aage nahi ho sakta).

**Remediation:** har alert ka task — `owner` kind se (`security`, `access_control`,
`governance`, `secrets_owner`, `operations`, `change_manager`) aur `due` =
detected_at + SLA (critical 1 din, high 3, medium 7, low 30).

**Checks (fixed order):**

| # | Check | Rule (fail → alert) |
|---|---|---|
| 1 | `audit_chain` | `verify_ledger` (08.10) — hash mismatch / seq gap / unreadable file (file month ≤ as_of) → critical `audit_chain_break`; missing ledger → `unavailable` |
| 2 | `out_of_scope_actor` | access log deny: reason ≠ `no_grant` → high; actor access report ke known actors mein nahi → medium; ek actor par ≥ 5 denies → medium. Sab `no_grant` + known actors → pass |
| 3 | `non_human_privileged` | access log `allow` on `governance:sign` / `live:order` by non-human actor → critical; audit `mode_change` to live mode by non-human → critical; human-only audit type (`approval`, `signoff`, `governance_signoff`, `grant_issued`, `promotion_approved`) by non-human → critical |
| 4 | `secret_leak` | 10.03 `leak_scan.findings` non-empty → critical `secret_leak` (finding_id / rule / path / line hi, value nahi) |
| 5 | `credential_overdue` | `rotation_due` non-empty ya reference status `overdue` → high `credential_overdue`; rotation metadata nahi → `unavailable` |
| 6 | `recon_mismatch` | 08.07 `status=mismatch` ya `mismatch_count > 0` → high `recon_mismatch`; `clean` / `no_book` pass; `unavailable` → `unavailable` |
| 7 | `unexpected_broker_activity` | broker positions > 0 aur internal open trades 0 → high; broker orders > 0 aur internal open orders khali → high; equity 10%+ badla aur 0 recorded fills → medium; snapshot `unavailable` → `unavailable` |
| 8 | `unapproved_change` | 10.08 `status=applied/rolled_back` bina human-approved approval → high; 10.01 allowlisted entry ka approver non-human → high; dono sources nahi → `unavailable` |
| 9 | `vulnerability_scan` | `--finding` feed ka `kind=vulnerability` → alert (severity feed se, `details.age_days`); feed nahi → `unavailable` |

Dedupe: same `alert_id` pehle se maujood → skip (`duplicates`). Ek closed alert dobara
fire ho to naya alert `recurrence_of` ke saath. `open`/`triaged` alert dobara aa to skip.
Critical task ka close sirf human actor (`close_task` non-human ko refuse karta hai).

**Writes:** `security/alerts/<date>.jsonl`, `security/tasks/<task_id>.json`,
`security/report/<date>.json` — code `security_monitoring.py`, entry point
`../../_tools/run_security_monitoring.py`.

## Logic design (step-by-step)

1. **Load as-of** — audit ledger (verify read-only), access log + report, secrets
   report, registry index + entries, change records, recon + account snapshots; sirf
   dated ≤ as_of. Unreadable file skip hota hai (`unavailable`), run nahi girta.
2. **Run checks** — upar ki fixed order; har check `{name, status, reason,
   evidence_ref}` deta hai aur fail par candidate alerts (kind, severity, evidence_refs,
   source_ref, details).
3. **Findings feed** — `--finding` json/jsonl: kind + severity whitelist, evidence_refs
   list, `detected_at`/`discovered_at` as_of se aage ho to exit 2 (kuch likha nahi jata).
   `vulnerability` finding alert + task banata hai.
4. **Dedupe + recurrence** — existing alerts (≤ as_of) se key (kind + source_ref +
   evidence_refs) par match: open/triaged → skip; sab closed → naya id with
   `recurrence_of`; warna base id.
5. **Alerts + tasks** — alert record (`status: open`, `remediation {task_id, owner, due,
   status}`), task record (owner, SLA due); alerts `<date>.jsonl` mein append, tasks
   create-only file.
6. **Report** — counts by severity/kind, `open_alerts`, `tasks[]`; status `alerts_open`
   jab open/triaged alert ho, `unavailable` jab saare checks unavailable hon, warna
   `no_alerts`. Report day file likhta hai (re-run par overwrite).

**Exit codes:** 0 ok; 1 unreadable input / rule violation; 2 unusable feed ya arguments.

**Look-ahead kyun nahi:** har input `date <= as_of`; detected_at as_of day end; koi wall
clock timestamp nahi.

## Check

```
python _tools/run_security_monitoring.py --date 2026-12-30   # no_alerts
python -m unittest tests.test_security_monitoring            # 52 tests
python -I _tools/links.py
python -I _tools/paths.py
```

- 2026-12-30 run: `no_alerts`, 9 checks (7 pass, 2 unavailable: `credential_overdue`,
  `vulnerability_scan`), 0 alerts, 0 tasks
- Audit chain gap/tamper → critical `audit_chain_break` alert + task (`security`)
- Access log deny outside grant → high `out_of_scope_actor`; deny spike → medium
- Secret leak finding → critical `secret_leak` alert (value kabhi alert mein nahi)
- Rotation due → high `credential_overdue`; recon mismatch → high `recon_mismatch`
- Broker positions bina internal trade → high `unexpected_broker_activity`
- `--finding` vulnerability → alert + task; galat kind/severity ya future date → exit 2

## Failure modes

| Kya | Rok |
|---|---|
| Audit chain tamper ya gap chhup jaye | Har run par `verify_ledger`; fail → critical alert + evidence ref |
| Out-of-scope action na dikhe | Access log deny analysis: reason ≠ `no_grant`, unknown actor, deny spike |
| Secret leak detect na ho | Secrets report `leak_scan.findings` ka use; finding id/path/rule only |
| Rotation overdue ignore ho | `rotation_due` / status `overdue` → alert; metadata nahi → `unavailable` |
| Alert fatigue | Severity tiers + deterministic dedupe + expected states alert nahi |
| Missing source ko clean samajhna | `unavailable` check; report `unavailable` jab saare sources gayab |
| Security monitoring khud action le | Observe + alert only; kill switch / mode 08 ke paas |
| Alert ka remediation task na bane | Har alert ke saath task (owner + SLA due); critical close human |
| Alert value mein secret chala jaye | Leak finding se sirf finding_id / rule / path / line |

## Status

`implemented` — code `security_monitoring.py`, run tool `../../_tools/run_security_monitoring.py`,
tests `../../tests/test_security_monitoring.py` (52 tests), teen schemas
`../../_shared/records.py` mein registered. 2026-12-30 run: `no_alerts`, 0 alerts, 0
tasks. Order: 7/10.
