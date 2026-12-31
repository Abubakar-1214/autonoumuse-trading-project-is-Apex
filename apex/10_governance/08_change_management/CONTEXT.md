---
title: 10.08 — Change Management
component: change_management
layer: 10
status: implemented
updated: 2026-12-31
---

# 10.08 — Change Management

## Kaam

Har **change** ka controlled record: kya badla (model / strategy / config / code /
policy / mode), kis ne request kiya, kis ne approve kiya, kab, kis evidence par, rollback
plan kya hai, aur change ke baad verification. Freeze window mein change block. Rules:
change bina human approval nahi; requester ≠ approver; live-affecting change ke liye policy
check + governance sign-off (10.10) lazmi; emergency change ko baad mein retro approval
chahiye (`review_due`).

Jawab jo yeh deta hai: "kaunsi cheez kab, kiske approve par badli, aur wapas kaise
jayenge?" Aaj ka seedha jawab: **`no_changes`** — 0 change requests, 0 approvals, 0
verifications.

## Research basis

| Baat | Kahan se |
|---|---|
| Model Risk and Independent Validation: changes ko independent challenge karo; separation of duties; remediation actions track karo | `../../../notion_research/layer10.md` §2 |
| Model Registry: signed artifacts + deployment allowlist; unknown version production mein na jaye | `../../../notion_research/layer10.md` §1 |
| Governance / compliance: obligations, controls, review alerts; qualified review live deployment se pehle | `../../../notion_research/layer10.md` §7 |
| Continual learning gate — candidate → shadow → human approval → promote; rollback pointer | `../../09_learning_eval/06_retraining_queue/CONTEXT.md` |
| Strategy library — version bump, archive purana version, `spec_digest` | `../../07_strategy/04_strategy_library/CONTEXT.md` |
| Experiment registry — change ka evidence + reproducible record | `../../09_learning_eval/01_experiment_registry/CONTEXT.md` |
| Mode gate — mode change sirf human arm se | `../../08_risk_execution/09_mode_gate/CONTEXT.md` |
| Registry entry — change ka linked version | `../01_model_registry/CONTEXT.md` |
| Access control — human actor / `NON_HUMAN_ACTORS` rule | `../02_access_control/CONTEXT.md` |
| Record envelope — har record apna schema batata hai | `../../_shared/contracts/record-envelope.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Change management mein |
|---|---|---|
| Change requests / approvals | **Nahi** — `changes/` folder pehle run se pehle nahi | 0 changes, `no_changes` |
| Retraining promotions (09.06) | **Nahi** — 0 promotions; 1 candidate `blocked` | 0 model changes |
| Retraining candidate | **Maujood** — `rc-79607e0eafff81c8`, `status: blocked`, `reason: champion_unavailable` | candidate ref, change request nahi |
| Strategy library (07.04) | **Khali** — `library_state: empty`, 0 specs | 0 strategy changes |
| Mode gate (08.09) | **Maujood** — baseline `paper`, `live_allowed: false`; `mode_change` 1 audit event (`from: null → paper`) | baseline — change request nahi |
| Audit ledger (08.10) | **Maujood** — 5 events; 1 `mode_change` | 0 human-approved changes |
| Experiment registry (09.01) | **Maujood** — 34 files, 33 validation experiments <= as_of | evidence refs possible (aaj koi change nahi) |
| Registry index (10.01) | **Maujood** — `status: registry_empty`, 0 entries, 0 allowlist | linked_version koi nahi |
| Compliance report (10.04) | **Maujood** — `2026-12-30.json` `status: paper_only`, `live_ready: false` | live-affecting change approve nahi ho sakta |
| Governance sign-offs (10.10) | **Nahi** — 0 sign-off records | live-affecting gate blocked |
| Freeze windows | **Nahi** — koi freeze config nahi | `freeze: unavailable` |
| Approvals (human) | **Nahi** — 0 approval records | 0 approved |

Aaj ka verified jawab (2026-12-30 run): `status: no_changes`, `changes: []`, `counts: {total:
0, requested: 0, approved: 0, rejected: 0, blocked: 0, applied: 0, rolled_back: 0}`,
`pending_approval: []`, `failed_verification: []`, `freeze: unavailable` — koi change record
invent nahi.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Retraining candidates / promotions (09.06) | `../../09_learning_eval/06_retraining_queue/candidates/<candidate_id>.json`, `../../09_learning_eval/06_retraining_queue/promotions/<promotion_id>.json` | model/strategy change source |
| Strategy library (07.04) | `../../07_strategy/04_strategy_library/library/index.json` | strategy change source |
| Experiment registry (09.01) | `../../09_learning_eval/01_experiment_registry/experiments/<experiment_id>.json` | evidence refs |
| Mode state (08.09) | `../../08_risk_execution/09_mode_gate/state/mode.json` | mode change source |
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | change trail |
| Registry index (10.01) | `../01_model_registry/registry/index.json` | linked version check |
| Compliance report (10.04) | `../04_policy_compliance/policy/report/<date>.json` | policy check for live-affecting change |
| Governance sign-offs (10.10) | `../10_governance_board/board/signoffs/<signoff_id>.json` | live-affecting human sign-off |
| Freeze config | optional `freeze.json` inside the component's `changes/` dir, or `--freeze <json>` | haan — freeze window |
| Change feed | `--change <json>` | haan — naya change request |
| Approval feed | `--approval <json>` | haan — human approval / rejection |
| Verification feed | `--verification <json>` | haan — post-change verification |
| Existing changes | `changes/<change_id>.json`, `changes/verifications/<change_id>.json` | idempotent resume |

## Does

- **Change record** (`apex.change.record/v1`): `change_id` (deterministic digest —
  kind + subject_ref + requested_at → `chg-<sha256[:16]>`), `kind` (`model` / `strategy` /
  `config` / `code` / `policy` / `mode`), `summary`, `subject_ref` (candidate / strategy /
  file / version), `requested_by`, `requested_at`, `risk_level` (`low` / `medium` / `high` /
  `live_affecting`), `evidence_refs[]`, `tests[]`, `rollback_plan` (`{type, ref}` or null),
  `freeze_window` (`{active, reason}`), `approval` (`{approval_id, decision, approved_by,
  approved_at, reason}` or null), `status` (`requested` / `approved` / `rejected` / `blocked`
  / `applied` / `rolled_back`), `linked_version` (registry entry ya null), `applied_at`,
  plus extras `emergency`, `review_due`, `blocked_reasons[]`, `rolled_back_at`.
- **Verification record** (`apex.change.verification/v1`): `change_id`, `verified_at`,
  `checks[]` (`{name, passed, evidence_ref, reason}`), `status` (`pass` / `fail`),
  `verified_by`, `schema` — post-change check alag immutable record. Status derived: `pass`
  only when every check passed.
- **Change index** (`apex.change.index/v1`): `as_of`, `status` (`no_changes` /
  `available`), `counts` (`{total, requested, approved, rejected, blocked, applied,
  rolled_back}`), `changes[]`, `pending_approval[]`, `failed_verification[]`, `freeze`,
  `sources_checked[]`, `spec`, `limits`.
- **Approval rules (fail-closed):** `approved_by` human only (`NON_HUMAN_ACTORS` reject,
  feed error); `approved_by != requested_by` (separation of duties); `requested_at <=
  approved_at <= as_of`; `rollback_plan` missing on `high` / `live_affecting` → `blocked`
  (`rollback_plan_missing`); `freeze.active` → `blocked` (`freeze_window_active`);
  `live_affecting` approved only when the compliance report has `live_ready: true` AND a
  human governance sign-off exists, else `blocked` (`compliance_not_live_ready` /
  `governance_signoff_missing`); emergency change without approval → `review_due: true` and
  stays in `pending_approval[]`.
- **Status derivation:** no approval → `requested` (or `blocked` by rollback/freeze rules);
  reject → `rejected`; approve with every gate clear → `approved`; approved + `applied_at`
  and `linked_version` → `applied`; applied + `rolled_back_at` → `rolled_back`; applied
  evidence without a valid approval → `blocked` (`applied_without_valid_approval`).
- **Approval with the request:** an approval is submitted with the change record (embedded
  `approval` object or a `--approval` item for a change in the same run). Records are
  immutable, so a later approval for an already-persisted change is a conflict — file a new
  change record.
- **No change is applied by this component:** change record sirf authorization/evidence
  hai; actual change (library version bump, registry entry, mode arm) apne owner
  component ke gate se hota hai.
- **Dedupe / immutability:** change and verification records immutable; same content skip,
  different → exit 1 (nothing written).

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.change.record/v1` | `change_id`, `kind`, `summary`, `subject_ref`, `requested_by`, `requested_at`, `risk_level`, `evidence_refs`, `tests`, `rollback_plan`, `freeze_window`, `approval`, `status`, `linked_version`, `applied_at`, `schema` | `changes/<change_id>.json` |
| `apex.change.verification/v1` | `change_id`, `verified_at`, `checks`, `status`, `verified_by`, `schema` | `changes/verifications/<change_id>.json` |
| `apex.change.index/v1` | `as_of`, `status`, `counts`, `changes`, `pending_approval`, `failed_verification`, `freeze`, `spec`, `limits`, `schema` | `changes/index.json` |

Nullable (`NULLABLE_BY_SCHEMA`): `apex.change.record/v1` → `rollback_plan`, `approval`,
`linked_version`, `applied_at`. Extra optional keys on a change record: `emergency`,
`review_due`, `blocked_reasons`, `rolled_back_at`; on the index: `sources_checked`.
`approval_id` = `apv-<sha256(change_id|decision|approved_by|approved_at)[:16]>`.

**Writes:** `changes/<change_id>.json`, `changes/verifications/<change_id>.json`,
`changes/index.json`.

## Logic design (step-by-step)

1. **Load state as-of** — candidates/promotions, strategy library, experiments, mode,
   audit ledger, registry index, compliance report, governance sign-offs, freeze config;
   existing changes/verifications; validate records (schema + id) — unreadable → exit 1.
2. **Normalise change feed** — `--change`: kind/risk_level whitelist, timestamps,
   `requested_by`, rollback_plan shape, applied pair (`applied_at` + `linked_version`
   together), rolled_back requires applied, emergency boolean, deterministic `change_id`;
   future `requested_at` ignored; duplicate identical items deduped, differing → conflict.
3. **Approval** — embedded `approval` or `--approval` item (change_id or derived
   identity) for a change in the same run: human actor, requester ≠ approver, timestamps
   ordered and `<= as_of`; late approval for a persisted change → conflict.
4. **Status derive** — requested → rejected / approved → blocked (rollback missing,
   freeze active, live-affecting compliance/signoff unmet, applied evidence without valid
   approval) → applied (with applied_at + linked_version) → rolled_back (with
   rolled_back_at); emergency without approval → `review_due: true`.
5. **Verification** — `--verification`: change must be applied (or rolled_back);
   `verified_at >= applied_at` and `<= as_of`; non-empty checks; status derived from
   checks; false status contradiction → exit 2; immutable per change.
6. **Write + exit codes** — create-only change/verification records + index; 0 ok;
   1 conflict/unreadable source; 2 unusable feed/date. Nothing written on exit 1/2.

**Look-ahead kyun nahi:** sab timestamps `<= as_of`; future feed items ignored; as-of
slice; koi wall clock decision mein nahi.

## Check

```
python _tools/run_change_management.py --date 2026-12-30   # no_changes
python -m unittest tests.test_change_management            # 82 tests OK
python -I _tools/links.py
python -I _tools/paths.py
```

- 2026-12-30: `no_changes`, 0 changes, freeze `unavailable`
- Self-approval / LLM approval → reject (exit 2, nothing written)
- Freeze window mein change → blocked
- Rollback plan missing (high/live_affecting) → blocked
- live_affecting bina compliance `live_ready` / human sign-off → blocked
- Verification fail → `failed_verification[]`
- links aur paths checks clean

## Code

| File | Kaam |
|---|---|
| `change_management.py` | constants, `change_id_for`, `approval_id_for`, `is_human_actor`, `load_sources`, `normalise_freeze`, `load_freeze`, `normalise_approval_item`, `normalise_verification_feed_item`, `build_change_record`, `build_index`, `write_immutable`, `run_change_management` |
| `../../_tools/run_change_management.py` | CLI: `--date`, `--change`, `--approval`, `--verification`, `--freeze`, `--out-dir`, `--dry-run` |
| `../../tests/test_change_management.py` | 82 tests (schemas, approval rules, freeze, rollback, live gate, apply/rollback, verification, immutability, CLI exit codes, real captures) |
| `changes/index.json` | real day report: `no_changes` (0 changes, 0 verifications, freeze unavailable) |

## Evidence — 2026-12-30 run

```
$ python _tools/run_change_management.py --date 2026-12-30
change management | as_of 2026-12-30 | engine 10.08 | advisory-only
index: status no_changes | total 0 | requested 0 | approved 0 | rejected 0 | blocked 0 | applied 0 | rolled_back 0 | pending_approval 0 | failed_verification 0 | freeze unavailable
sources: retraining_queue available | strategy_library empty | experiment_registry available | mode_gate paper | audit_ledger available | registry_index registry_empty | compliance_report paper_only | governance_signoffs unavailable | freeze_config unavailable | existing_changes empty | existing_verifications empty | change_feed unavailable | approval_feed unavailable | verification_feed unavailable
written changes 0 (duplicates 0) | written verifications 0 (duplicates 0) | index .../changes/index.json

$ python _tools/run_change_management.py --date 2026-12-30      # second run
written changes 0 (duplicates 0) | written verifications 0 (duplicates 0)

$ python -m unittest tests.test_change_management
Ran 82 tests — OK
```

Sources read on 2026-12-30: retraining queue 1 candidate (`rc-79607e0eafff81c8`, `blocked`)
+ 0 promotions; strategy library `empty` (0 specs); experiment registry 34 files (33
experiments); mode gate `paper` (`live_allowed: false`); audit ledger 5 events (1
`mode_change`); registry index `registry_empty`; compliance report `paper_only`
(`live_ready: false`); governance sign-offs unavailable; freeze config unavailable.
Result: 0 changes, 0 approvals, 0 verifications, `no_changes` — koi change invent nahi.

## Failure modes

| Kya | Rok |
|---|---|
| Change bina approval apply ho jaye | Record `requested` rehta hai; owner component gate alag; status approval se derive |
| Same banda request aur approve kare | `approved_by != requested_by` |
| LLM / agent approve kare | `NON_HUMAN_ACTORS` reject (feed error, exit 2) |
| Bina rollback plan ke high/live-affecting change | `rollback_plan_missing` → blocked |
| Live-affecting change bina compliance / sign-off | `compliance_not_live_ready` / `governance_signoff_missing` → blocked |
| Freeze window tod di jaye | `freeze.active` → change blocked (`freeze_window_active`) |
| Emergency change retro-approval na ho | `review_due` flag + `pending_approval[]` |
| Applied evidence bina approval | `applied_without_valid_approval` → blocked |
| Change ke baad verify na ho | verification record + `failed_verification[]` |
| Change management khud library/mode badle | Sirf record + verdict; apply owner component ka gate |
| Record overwrite ya edit ho | Create-only immutable; differing collision → exit 1 |

## Status

`implemented` — 3 schemas registered (`apex.change.record/v1`,
`apex.change.verification/v1`, `apex.change.index/v1`), code (`change_management.py`),
run tool (`_tools/run_change_management.py`), 82 tests OK
(`tests/test_change_management.py`), and real report `changes/index.json` with
`status: no_changes` (0 changes, 0 verifications, freeze `unavailable`). Order: 8/10.
