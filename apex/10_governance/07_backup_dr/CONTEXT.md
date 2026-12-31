---
title: 10.07 — Backup aur Disaster Recovery
component: backup_dr
layer: 10
status: implemented
updated: 2026-12-31
---

# 10.07 — Backup aur Disaster Recovery

## Kaam

State ka **backup manifest** (kaunsi files, kine bytes, sha256), **restore test** record
(backup se restore hone par digests match hue ya nahi), **recovery plan** (RPO / RTO
targets, restart preconditions) aur **safe-restart authorization** — restore ke baad
duplicate orders ya stale positions se bachne ke liye broker reconciliation pehle, audit
chain verify, default mode `paper`. Fail-closed: backup verify na ho to restart
authorized nahi.

Jawab jo yeh deta hai: "agar aaj state kho jaye to kya backup hai, last restore test
kab hua, aur safe restart ke liye kya shart hai?" Aaj ka seedha jawab: **`no_backups`**
— 0 backups, 0 restore tests, koi recovery plan nahi.

## Research basis

| Baat | Kahan se |
|---|---|
| Business Continuity and Disaster-Recovery Intelligence: vendor outage, infrastructure failure, corrupted state, cyber incident ya disaster ke baad safe recovery; inputs backups, recovery procedures, service health, broker state, incident records; outputs recovery plan, verified restore, safe restart authorization; failure: restore ke baad duplicate orders ya stale positions; control: broker reconciliation before restart + staged recovery; measure: recovery time/objective, restore test pass rate, post-recovery mismatches | `../../../notion_research/layer10.md` §10 |
| RPO = maximum acceptable data loss, measured **back** from the failure (drives backup frequency); RTO = maximum acceptable downtime, measured **forward** from the failure (drives restore strategy). Targets are commitments, not measurements — a backup that completes is not a backup that restores: only a tested restore proves the target holds | Veeam, "RTO vs RPO" (veeam.com/blog/recovery-time-recovery-point-objectives.html); Druva, "RPO vs RTO" (druva.com/blog/understanding-rpo-and-rto), 2026-12-31 |
| A verified recovery means digest comparison after restore (backup job completion ≠ recoverable); recovery testing must validate integrity, and the 3-2-1-1-0 rule counts "zero errors verified through recovery testing" as the 0 | N-able, "Data Backup and Recovery" (n-able.com/blog/data-backup-and-recovery-strategies-and-best-practices), 2026-12-31 |
| Audit ledger hash chain — tamper/gap detect; restore ke baad verify | `../../08_risk_execution/10_audit/CONTEXT.md` |
| Reconciliation — broker vs internal book; restart se pehle broker state | `../../08_risk_execution/07_position_reconciliation/CONTEXT.md` |
| Mode gate — default paper; live sirf explicit human arm | `../../08_risk_execution/09_mode_gate/CONTEXT.md` |
| Kill switch state — restart ke waqt read, trigger check | `../../08_risk_execution/08_kill_switch/CONTEXT.md` |
| Trade lifecycle state — open orders / partial fills ka state | `../../08_risk_execution/06_trade_lifecycle/CONTEXT.md` |
| Immutable records — experiment / registry / audit | `../../09_learning_eval/01_experiment_registry/CONTEXT.md`, `../01_model_registry/CONTEXT.md` |
| Incident log — disaster incident ka record | `../05_incident_log/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Backup/DR mein |
|---|---|---|
| Backups / manifests | **Nahi** — koi backup directory ya manifest nahi | `backups: 0`, `status: no_backups` |
| Restore tests | **Nahi** — 0 restore tests | `last_restore_test: null`, `restore_test_pass_rate: null` |
| Recovery plan / RPO / RTO | **Nahi** — koi plan record nahi | `rpo_target: null`, `rto_target: null` |
| State jo backup deserve karta hai | **Maujood** — live inventory 2026-12-30: **138 files, 612,862 bytes** (audit ledger 5 events, mode state, kill switch state, recon + account, decisions, experiments 33 + 2 episodes, registry, 09 outputs, 10.01–10.06 outputs, agents briefs) | `state_inventory` in restart auth `sources_checked` (aaj 0 backups) |
| Audit chain verify | **Maujood** — 5 events hash-chained, verify pass | restart precondition evidence |
| Reconciliation (08.07) | **Maujood** — `no_book` (0 internal orders, 0 broker positions) | restart precondition: recon `matched` ya `no_book` |
| Open orders / positions | **Nahi** — 0 orders, 0 positions | restart precondition trivially ok, magar backup missing |
| Account snapshot | **Maujood** — `../../08_risk_execution/07_position_reconciliation/recon/account/2026-12-29.json` (5,826,362.00 USD) | broker state evidence |

## Research verdicts (2026-12-31)

1. **RPO/RTO sirf tab likhe jate hain jab owner ne diye hon.** Definition se hi
   pata chalta hai ke yeh commitments hain, measurements nahi. Isliye plan record
   mein targets `null` rehte hain jab tak koi plan unhe define na kare — number
   invent nahi hota.
2. **"Backup ok" ka matlab sirf restore test hai.** Job complete hona recoverable
   hona nahi hai; verification = restore ke baad digest comparison. Isliye
   manifest ka `integrity_ok` disk se digest recompute karke aata hai, aur restart
   ke liye alag `restore_test_pass` precondition chahiye.
3. **Aaj koi backup maujood nahi** (0 manifest files, 0 restore tests, 0 plans).
   Jo maujood hai woh backup *deserving* state hai — 138 files / 612,862 bytes —
   aur woh evidence hai ke backup missing hai, backup maujood hai aisa nahi.
4. **Restart ka khatra duplicate orders aur stale positions hain.** Isliye
   `broker_reconciled` precondition recon status (`clean` / `no_book`), zero
   mismatch, koi open order na ho, aur recon 7 din se purana na ho — sab dekhta hai.
5. **Audit chain restore ke baad verify hoti hai** (`audit_chain_ok`), aur manifest
   apna `chain_head` usi ledger ke head se match karta hai — restore ke baad chain
   tootne ya gap ka pata chalta hai.

Aaj ka jawab: `status: no_backups`, `backups: []`, `last_restore_test: null`,
`restore_test_pass_rate: null`, `plan: null`, `restart status: blocked`,
`passed 4/8`, `blocked_by: [no_backup, restore_not_tested, recovery_plan_missing,
human_approval_missing]` — koi RTO ya "backup ok" ka dawa nahi.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | chain verify + backup source |
| Reconciliation (08.07) | `../../08_risk_execution/07_position_reconciliation/recon/<date>.json` | restart precondition |
| Account snapshot (08.07) | `../../08_risk_execution/07_position_reconciliation/recon/account/<date>.json` | broker state |
| Mode state (08.09) | `../../08_risk_execution/09_mode_gate/state/mode.json` | restart precondition |
| Kill switch state (08.08) | `../../08_risk_execution/08_kill_switch/state/kill_switch.json` | restart precondition |
| Layer state inventory | `../08_risk_execution/`, `../../09_learning_eval/`, `../10_governance/`, `../../07_strategy/04_strategy_library/library/index.json` | backup source list |
| Backup manifest feed | `--backup <json>` | haan — manifest |
| Restore test feed | `--restore <json>` | haan — restore test result |
| Existing manifests | `backup/manifests/<backup_id>.json` | idempotent resume |

## Does

- **Backup manifest** (`apex.backup.manifest/v1`): `backup_id`, `created_at`, `sources[]`
  (`{path, sha256, bytes, rows}`), `total_bytes`, `chain_head` (audit ledger head hash),
  `integrity_ok` (digests recomputed = match), `status`, `schema`.
- **Restore test** (`apex.backup.restore_test/v1`): `test_id`, `backup_id`, `tested_at`,
  `status` (`pass` / `fail`), `matched`, `mismatches[]` (`{path, expected, got}`),
  `performed_by` (human for real restore), `schema`.
- **Recovery plan** (`apex.dr.plan/v1`): `plan_id`, `rpo_target` (minutes), `rto_target`
  (minutes), `restart_preconditions[]` (fixed, 8: `backup_verified` → `restore_test_pass`
  → `recovery_plan_present` → `audit_chain_ok` → `broker_reconciled` →
  `kill_switch_readable` → `mode_default_paper` → `human_restart_approval`),
  `updated_at`, `owner`, `schema`. Targets tab hi jab defined hon — warna `null`.
- **Restart authorization** (`apex.dr.restart_auth/v1`): `as_of`, `status`
  (`authorized` / `blocked` / `unavailable`), `passed`, `checks[]` (fixed order, har
  ek `{name, passed, reason, evidence_ref}`), `authorized_by` (human), `blocked_by[]`
  (reason codes of the failed checks), `schema`. Fail-closed: koi precondition miss →
  `blocked`, restart nahi.
- **Staged restart:** authorization ke baad bhi default `paper`; live ke liye 08.09 ka
  alag human arm + 10.10 sign-off. Safe order: restore → verify chain → reconcile broker
  → paper mode → human review → (phir) live arm.
- **No invented targets:** RPO/RTO `null` jab defined na hon; restore pass rate `null`
  jab 0 tests.
- **Dedupe / immutability:** manifests, restore tests, plans create-only; same record
  dobarah → duplicate no-op; differing record for same id → conflict (exit 1).

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.backup.manifest/v1` | `backup_id`, `created_at`, `sources`, `total_bytes`, `chain_head`, `integrity_ok`, `status`, `missing`, `mismatched`, `spec`, `limits`, `schema` | `backup/manifests/<backup_id>.json` |
| `apex.backup.restore_test/v1` | `test_id`, `backup_id`, `tested_at`, `status`, `matched`, `mismatches`, `performed_by`, `spec`, `schema` | `backup/restore_tests/<test_id>.json` |
| `apex.dr.plan/v1` | `plan_id`, `rpo_target`, `rto_target`, `restart_preconditions`, `updated_at`, `owner`, `spec`, `limits`, `schema` | `dr/plans/<plan_id>.json` |
| `apex.dr.restart_auth/v1` | `as_of`, `status`, `passed`, `checks`, `authorized_by`, `blocked_by`, `spec`, `limits`, `schema` | `dr/restart_auth/<date>.json` |

Nullable (`NULLABLE_BY_SCHEMA`): manifest → `chain_head`; restore test →
`performed_by`; plan → `rpo_target`, `rto_target`; restart auth → `authorized_by`.

Extra keys carried on the records (not required by the schema): `source_count`,
`declared_chain_head`, `chain_head_ok` on a manifest; `source_count`,
`restored_count`, `note` on a restore test; `targets_defined` on a plan;
`passed_count`, `check_count`, `failed_checks`, `approval`, `backup_id`,
`restore_test_id`, `plan_id`, `sources_checked` on a restart authorization.

**Identity (deterministic):**

- `backup_id` = `bk-<sha256(created_at|path:sha256,...)[:16]>` (or supplied, must match
  `[A-Za-z0-9][A-Za-z0-9._-]{1,63}`)
- `test_id` = `rt-<sha256(backup_id|tested_at|performed_by)[:16]>`
- `plan_id` = `plan-<sha256(owner|rpo_target|rto_target|updated_at)[:16]>`

**Feeds:**

| Feed | Shape | Rule |
|---|---|---|
| `--backup` | `{backup_id?, created_at, sources:[{path, sha256, bytes, rows?}], chain_head?}` | path relative inside the workspace, `.json` / `.jsonl` only; sha256 64 hex; bytes non-negative int; no duplicate path; future `created_at` ignored |
| `--restore` | `{backup_id, tested_at, performed_by, restored:[{path, sha256}], note?}` | `backup_id` must exist; `performed_by` human actor; future `tested_at` ignored |
| `--plan` | `{owner, rpo_target?, rto_target?, updated_at?, plan_id?}` | targets positive minutes or null; `updated_at` defaults to as_of; future plan ignored |
| `--approve` | `{approved_by, approved_at, backup_id, note?}` | `approved_by` human actor; `approved_at` not after as_of |

**Writes:** `backup/manifests/<backup_id>.json`, `backup/restore_tests/<test_id>.json`,
`dr/plans/<plan_id>.json`, `dr/restart_auth/<date>.json`.

## Logic design (step-by-step)

1. **As-of** — `date_part(as_of)`; default as-of = latest dated input on disk (recon day,
   audit event day, mode `as_of`) — koi wall clock nahi.
2. **Audit state as-of** — audit ledger events `<= as_of` ka prefix; `prev_hash` chain,
   `hash` recompute (`audit_ledger.event_hash`), `seq` continuity 1..n; head hash =
   aakhri visible event ka hash. Ledger missing/empty/unreadable → `ok: false` with a
   reason (`audit_ledger_missing`, `audit_ledger_unreadable`, `audit_ledger_empty`,
   `audit_chain_broken`).
3. **Existing records** — load manifests, restore tests, plans from disk (the record of
   truth for what already exists).
4. **Backup manifest** — validate `--backup` feed; `created_at > as_of` → ignore; each
   source digest + bytes **recomputed from the file on disk**; missing → `missing[]`,
   changed → `mismatched[]`; `chain_head` = audit head at as_of; a declared chain_head
   that differs → `chain_head_ok: false`; `integrity_ok` = no missing + no mismatched +
   chain ok; `status` = `verified` / `integrity_failed`. Existing `backup_id` →
   duplicate no-op (5).
5. **Restore test** — validate `--restore` feed; backup must exist; compare every
   manifest source path with the restored `sha256` set: missing → `reason: missing`,
   different digest → `digest_mismatch`, extra restored path → `unexpected`; `matched`
   = no mismatches; `status` = `pass` / `fail`. Same `test_id` with different content →
   conflict.
6. **Plan** — validate `--plan` feed; `restart_preconditions` = fixed 8-item list;
   targets null when not supplied; `updated_at` default = `as_of` (midnight UTC).
7. **Approval** — `--approve`: human actor only (llm/agent/service/bot/… rejected,
   exit 2); `approved_at <= as_of`.
8. **Restart authorization** — fixed 8 checks in order:
   `backup_verified` (latest manifest `<= as_of`, integrity ok) → `restore_test_pass`
   (latest test for that backup, pass) → `recovery_plan_present` (latest plan
   `<= as_of`) → `audit_chain_ok` (prefix verifies) → `broker_reconciled` (latest recon
   `<= as_of`, age <= 7 days, status `clean` / `no_book`, `mismatch_count` 0, no
   `internal_open_orders`) → `kill_switch_readable` (state readable, `available: true`,
   status `clear` / `armed`) → `mode_default_paper` (`mode: paper`, `live_allowed:
   false`) → `human_restart_approval` (approval present and for that backup).
   `passed` = all pass; `blocked_by` = reason codes of failed checks; `status` =
   `authorized` / `blocked`, ya `unavailable` jab koi state readable hi na ho;
   `authorized_by` = approver sirf jab authorized ho.
9. **Write + exit codes** — manifests / restore tests / plans create-only
   (`written` / `duplicate` / conflict), restart auth day report overwrite; 0 ok;
   1 conflict/unreadable; 2 unusable feed.

**Look-ahead kyun nahi:** `created_at`, `tested_at`, `updated_at`, `approved_at`
sab `<= as_of`; audit chain ka sirf `<= as_of` prefix verify hota hai; koi wall clock
metric nahi (`default_as_of` bhi disk ke dated inputs se aata hai).

## Check

```
python _tools/run_backup_dr.py --date 2026-12-30     # no_backups, restart blocked 4/8
python -m unittest tests.test_backup_dr              # 84 tests OK
python -I _tools/links.py
python -I _tools/paths.py
```

- 2026-12-30: `no_backups`, `last_restore_test: null`, `restore_test_pass_rate: null`,
  restart `blocked` (4/8 pass), `blocked_by: no_backup, restore_not_tested,
  recovery_plan_missing, human_approval_missing`
- Restore test fail → restart blocked (`restore_test_failed`)
- Audit chain break → restart blocked (`audit_chain_broken`)
- Broker recon mismatch / stale / missing / open orders → restart blocked
- Mode live → restart blocked (`mode_not_paper`)
- Full evidence (manifest + restore pass + plan + human approval, temp apex tree) →
  `authorized`, `authorized_by: human:abubakar`
- Non-human approver / restore performer → feed rejected (exit 2)
- links aur paths checks clean

## Code

| File | Kaam |
|---|---|
| `backup_dr.py` | constants, `backup_id_for`, `restore_test_id_for`, `plan_id_for`, `state_inventory`, `normalise_manifest_candidate`, `verify_manifest`, `normalise_restore_candidate`, `build_restore_test`, `normalise_plan_candidate`, `build_plan`, `normalise_approval`, `audit_state`, `latest_recon`, `build_restart_auth`, `write_immutable`, `check_conflict`, `run_backup_dr` |
| `../../_tools/run_backup_dr.py` | CLI: `--date`, `--backup`, `--restore`, `--plan`, `--approve`, `--out`, `--dry-run` |
| `../../tests/test_backup_dr.py` | 84 tests (schemas, feed validation, digest verification, restore comparison, plan targets, human approval, 8 restart preconditions, immutability, look-ahead, inventory, CLI exit codes, real captures) |
| `dr/restart_auth/2026-12-30.json` | real day report: `blocked`, 4/8 pass, 0 backups |

## Evidence — 2026-12-30 run

```
$ python _tools/run_backup_dr.py --date 2026-12-30
backup dr | as_of 2026-12-30 | engine 10.07 | authorize-only
backups: status no_backups | manifests 0 (verified 0, failed 0) | restore_tests 0 | last_restore_test None | restore_test_pass_rate None
plan: None | rpo_target None | rto_target None
state inventory: 138 files | 612862 bytes
  check backup_verified: fail (no_backup)
  check restore_test_pass: fail (restore_not_tested)
  check recovery_plan_present: fail (recovery_plan_missing)
  check audit_chain_ok: pass
  check broker_reconciled: pass
  check kill_switch_readable: pass
  check mode_default_paper: pass
  check human_restart_approval: fail (human_approval_missing)
restart: status blocked | passed 4/8 | blocked_by no_backup, restore_not_tested, recovery_plan_missing, human_approval_missing | authorized_by None
written manifests 0 (duplicates 0) | restore_tests 0 (duplicates 0) | plans 0 (duplicates 0) | restart_auth .../dr/restart_auth/2026-12-30.json

$ python _tools/run_backup_dr.py --date 2026-12-30      # second run — same output, no duplicate records
$ python -m unittest tests.test_backup_dr
Ran 84 tests — OK
```

Sources read on 2026-12-30: audit ledger 5 events hash-chained (head
`b5b400e53c634f41…`), reconciliation `no_book` (2026-12-29, mismatch 0, 0 open
orders), kill switch `clear`, mode `paper` (`live_allowed: false`), state inventory
138 files / 612,862 bytes. 0 manifests, 0 restore tests, 0 plans → restart blocked
4/8 — koi RTO/RPO ya "backup ok" claim nahi.

## Failure modes

| Kya | Rok |
|---|---|
| Restore ke baad duplicate orders | Restart precondition: broker reconciliation + audit chain verify; staged restart |
| Stale positions wapas aa jayen | Recon `matched` / `no_book` bina restart nahi; open orders count check |
| Backup verify na ho aur restart ho | `backup_verified` + `restore_test_pass` preconditions fail-closed |
| RTO / RPO invent hua | Targets `null` jab defined na hon |
| Backup missing ko "ok" dikhana | Status `no_backups`, no claims |
| Restore bina audit chain verify ke | `audit_chain_ok` precondition + chain head manifest mein |
| Restart ke baad seedha live | Default `paper`; live ke liye alag human arm (08.09) + 10.10 sign-off |
| Purana manifest edit ho | Create-only immutable; conflict → exit 1 |

## Status

`implemented` — 2026-12-31. Code (`backup_dr.py`), CLI (`_tools/run_backup_dr.py`),
84 tests (`tests/test_backup_dr.py`), 4 schemas registered in `_shared/records.py`,
real day record `dr/restart_auth/2026-12-30.json`: `no_backups` (0 manifests, 0
restore tests, 0 plans), restart `blocked` 4/8 pass (`audit_chain_ok`,
`broker_reconciled`, `kill_switch_readable`, `mode_default_paper`), blocked by
`no_backup, restore_not_tested, recovery_plan_missing, human_approval_missing`;
state inventory 138 files / 612,862 bytes unbacked. Order: 9/10.
