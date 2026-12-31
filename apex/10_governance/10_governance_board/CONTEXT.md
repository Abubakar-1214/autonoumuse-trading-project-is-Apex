---
title: 10.10 — Governance Board, Sign-off aur Autonomy Level
component: governance_board
layer: 10
status: implemented
updated: 2026-12-31
---

# 10.10 — Governance Board, Sign-off aur Autonomy Level

## Kaam

Governance ka aakhri darwaza: **sign-offs** (promotion, go-live, periodic review,
incident closure, policy exception), **autonomy-level state machine** (observe →
analyse → recommend → paper → micro-live → live — har step sirf explicit human
authorization se) aur **readiness review** (live ke liye taiyari — sab Layer 10 aur
Layer 08/09 evidence ka verdict). Saath hi **decision reconstruction**: decision ke waqt
ka evidence (pre-trade snapshot, registry version, audit chain slice) se "kyun" dobara
banta hai ya gap batata hai. Insaan hi sign karta hai — LLM/agent/service nahi; requester
≠ approver.

Jawab jo yeh deta hai: "kya system live jaane ke liye ready hai, kis ne sign kiya, kis
autonomy level par hai, aur ek decision kyun liya gaya tha?" Aaj ka seedha jawab:
**`not_ready_for_live`** — autonomy `paper`, 0 sign-offs, aur live ke liye kai open
conditions hain.

## Research basis

| Baat | Kahan se |
|---|---|
| Autonomy-Level and Human-Oversight Intelligence: observe, analyse, recommend, paper trade ya live trade — kis level tak; escalation aur approval rules; inputs permissions, model health, account state, risk tier, governance policies; outputs current autonomy mode + approval requirements; failure: autonomy level silently escalate; control: explicit state machine + human authorization for privilege increases; measure: unauthorized autonomy transitions + approval audit | `../../../notion_research/layer10.md` §8 |
| Explainability and Decision-Audit Intelligence: har decision ke waqt available evidence, model versions, probabilities, alternatives, approvals, action logs preserve karo; failure: explanation baad mein generate ho; control: immutable decision-time snapshot; measure: audit reconstruction completeness + time-to-explain | `../../../notion_research/layer10.md` §3 |
| Integration note: live trading permission tab tak nahi jab tak data contract, output format, failure handling, evaluation aur governance approval define na ho | `../../../notion_research/layer10.md` — Integration note |
| Model Risk / independent validation — separation of duties, independent challenge | `../../../notion_research/layer10.md` §2 |
| Mode gate — paper / micro-live / live; manual approval; human arm; staged promotion | `../../08_risk_execution/09_mode_gate/CONTEXT.md` |
| Kill switch — human disarm; independent safety | `../../08_risk_execution/08_kill_switch/CONTEXT.md` |
| Retraining promotion — human approval hard gate, rollback pointer | `../../09_learning_eval/06_retraining_queue/CONTEXT.md` |
| Audit ledger — immutable hash-chained trail | `../../08_risk_execution/10_audit/CONTEXT.md` |
| Pre-trade snapshot / episode memory — decision-time evidence | `../../09_learning_eval/01_experiment_registry/CONTEXT.md` |
| HITL actor rule (`NON_HUMAN_ACTORS`, `is_human_actor`) | `../../08_risk_execution/04_order_routing/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Board mein |
|---|---|---|
| Mode state (08.09) | **Maujood** — `mode: paper`, `live_allowed: false`, `manual_approval_required: true`, `armed: false` | autonomy level `paper` |
| Kill switch (08.08) | **Maujood** — `clear`, `armed: false`, `sequence: 0` | safety check pass |
| Registry (10.01) | **Nahi** — `registry_empty`, 0 allowlisted versions | `model_registry: fail` (`registry_empty`) |
| Access grants (10.02) | **Nahi** — `default_deny`, 0 live grants | `live_access_grant: fail` |
| Secrets (10.03) | **Nahi** — `unavailable` (store nahi) | `secrets_governance: unavailable` |
| Compliance (10.04) | **Nahi (paper_only)** — `live_ready: false`, obligations 0 | `compliance_signoff: unavailable` |
| Incidents (10.05) | **Nahi** — `no_incidents`, 0 open | `open_incidents: pass` (0) |
| Tracing (10.06) | **Partial** — 3 derived traces, latency/cost `unavailable` | `observability: partial` |
| Backup/DR (10.07) | **Nahi** — `no_backups`, restart blocked | `backup_dr: fail` |
| Change management (10.08) | **Nahi** — `no_changes` | `change_control: unavailable` |
| Security monitoring (10.09) | **Nahi (no_alerts)** — audit chain pass, 0 alerts | `security: pass` |
| Sign-offs | **Nahi** — 0 sign-offs, koi periodic review nahi | 0 sign-offs |
| Retraining promotions (09.06) | **Nahi** — 0 promotions; 1 candidate blocked | 0 promotion sign-offs |
| Audit ledger (08.10) | **Maujood** — 5 events, hash-chained | reconstruction source |
| Decision episodes (09.01) | **Maujood** — 2 `no_trade` episodes (pre-snapshot only, outcome null) | reconstruction: 2 possible |
| Strategy library (07.04) | **Khali** — 0 specs | `strategy_library: empty` |

Aaj ka actual jawab (2026-12-31 run, 2026-12-30 as-of): `verdict: not_ready_for_live`,
`autonomy_level: paper`, `signoffs: 0`; checks: `mode_paper_default` pass,
`kill_switch_clear` pass, `open_incidents` pass, `security` pass (10.09 ka `no_alerts`
report maujood), `model_registry` fail (`model_registry_empty`), `strategy_library` fail
(`strategy_library_empty`), `live_access_grant` fail (`live_access_grant_missing`),
`compliance_signoff` fail (`compliance_not_live_ready`), `secrets_governance` unavailable
(`secrets_governance_unavailable`), `backup_dr` fail (`restart_blocked` — 10.07 ka
restart auth), `change_control` unavailable (`change_control_unavailable` —
`no_changes`), `observability` unavailable (`observability_partial`), `human_signoff`
unavailable (`human_signoff_missing`) → 4 pass, 5 fail, 4 unavailable, 9 open
conditions. Reconstruction: 2 `no_trade` decisions audit + decision record se banta hai
(completeness partial — koi model version registered nahi tha).

## Reads

| Input | Path | Optional? |
|---|---|---|
| Registry index (10.01) | `../01_model_registry/registry/` | readiness check |
| Access report (10.02) | `../02_access_control/access/report/<date>.json` | live grant check |
| Secrets report (10.03) | `../03_secrets_governance/secrets/report/<date>.json` | secrets check |
| Compliance report (10.04) | `../04_policy_compliance/policy/report/<date>.json` | compliance check |
| Incident index (10.05) | `../05_incident_log/incidents/` | open incidents check |
| Trace index / health (10.06) | `../06_observability_tracing/tracing/`, `../06_observability_tracing/observability/health/<date>.json` | observability check |
| Backup / DR auth (10.07) | `../07_backup_dr/dr/restart_auth/<date>.json`, `../07_backup_dr/backup/manifests/<backup_id>.json` | backup check |
| Change index (10.08) | `../08_change_management/changes/` | change control check |
| Security report (10.09) | `../09_security_monitoring/security/report/<date>.json` | security check |
| Mode state (08.09) | `../../08_risk_execution/09_mode_gate/state/mode.json` | autonomy / mode check |
| Kill switch state (08.08) | `../../08_risk_execution/08_kill_switch/state/kill_switch.json` | safety check |
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | reconstruction evidence |
| Decision records (07.10) | `../../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` | reconstruction evidence |
| Decision episodes (09.01) | `../../09_learning_eval/01_experiment_registry/episodes/<episode_id>.json` | pre-snapshot evidence |
| Strategy library (07.04) | `../../07_strategy/04_strategy_library/library/index.json` | strategy readiness |
| Promotions (09.06) | `../../09_learning_eval/06_retraining_queue/promotions/<promotion_id>.json` | promotion sign-off subject |
| Sign-off / review feed | `--signoff <json>`, `--review <json>`, `--autonomy <json>` | haan — human board decisions |
| Existing board records | `board/signoffs/<signoff_id>.json`, `board/reviews/<date>.json` | idempotent resume |

## Does

- **Readiness review** (`apex.governance.review/v1`): `as_of`, `autonomy_level`,
  `verdict` (`not_ready_for_live` / `ready_for_paper` / `ready_for_live`), `checks[]`
  (fixed order: `mode_paper_default`, `kill_switch_clear`, `open_incidents`, `security`,
  `model_registry`, `strategy_library`, `live_access_grant`, `compliance_signoff`,
  `secrets_governance`, `backup_dr`, `change_control`, `observability`, `human_signoff`)
  — har check `{name, status: pass|fail|unavailable, ref, reason}`, `open_conditions[]`,
  `evidence_digest`, `spec`, `limits`, `schema`.
- **Sign-off** (`apex.governance.signoff/v1`): `signoff_id` (deterministic digest —
  kind + subject_ref + signed_at), `kind` (`promotion` / `go_live` / `periodic_review` /
  `incident_closure` / `policy_exception`), `subject_ref`, `requested_by`,
  `requested_at`, `signed_by`, `signed_at`, `decision` (`approve` / `reject` /
  `abstain`), `conditions[]`, `evidence_refs[]`, `status`, `expires_at`, `schema`.
  Rules: `signed_by` human actor only (`NON_HUMAN_ACTORS` reject); `signed_by !=
  requested_by`; `signed_at <= as_of`; `expires_at` optional; reject/approve dono record
  immutable.
- **Autonomy transition** (`apex.governance.autonomy/v1`): `transition_id`, `from`, `to`,
  `authorized_by` (human), `authorized_at`, `checks[]`, `status` (`allowed` /
  `blocked`), `reason`, `schema`. State machine: step ek waqt mein, sirf aage
  (`observe` → `analyse` → `recommend` → `paper` → `micro_live` → `live`); backward
  hamesha allowed (de-escalation). `paper → micro_live` ya `micro_live → live` ke liye
  readiness checks + human sign-off; escalation bina authorization → `blocked` +
  audit event ke liye ref.
- **Reconstruction** (`apex.governance.reconstruction/v1`): `decision_id` /
  `trade_id`, `reconstructed_at`, `completeness` (`complete` / `partial`), `parts[]`
  (decision record, pre-trade snapshot, registry version at as_of, audit chain slice,
  approvals, mode at the time), `gaps[]` (e.g. `model_version_not_registered`),
  `schema`.
- **No execution authority:** board sirf verdict/sign-off/authorization deta hai; mode
  arm 08.09 karta hai, order 08.04, kill switch 08.08. Board ka sign-off fail-closed
  evidence hai, action nahi.
- **Dedupe / immutability:** sign-offs, transitions, reconstructions create-only; same
  content skip; conflict → exit 1. Reviews day files.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.governance.signoff/v1` | `signoff_id`, `kind`, `subject_ref`, `requested_by`, `requested_at`, `signed_by`, `signed_at`, `decision`, `conditions`, `evidence_refs`, `status`, `expires_at`, `schema` | `board/signoffs/<signoff_id>.json` |
| `apex.governance.review/v1` | `as_of`, `autonomy_level`, `verdict`, `checks`, `open_conditions`, `evidence_digest`, `spec`, `limits`, `schema` | `board/reviews/<date>.json` |
| `apex.governance.autonomy/v1` | `transition_id`, `from`, `to`, `authorized_by`, `authorized_at`, `checks`, `status`, `reason`, `schema` | `board/autonomy/<transition_id>.json` |
| `apex.governance.reconstruction/v1` | `decision_id`, `reconstructed_at`, `completeness`, `parts`, `gaps`, `schema` | `board/reconstructions/<decision_id>.json` |

Nullable: `expires_at`, `reason`, `trade_id` (`NULLABLE_BY_SCHEMA` mein registered);
`conditions`, `evidence_refs`, `gaps` khali list ho sakte hain. Sign-off status values:
`active` / `expired` / `rejected` / `abstained` (as_of par recompute hota hai). Checks ka
fixed order aur har reason code `spec` mein hai.

**Writes:** `board/reviews/<date>.json`, `board/signoffs/<signoff_id>.json`,
`board/autonomy/<transition_id>.json`, `board/reconstructions/<decision_id>.json`.

## Logic design (step-by-step)

1. **Load state as-of** — tamam Layer 10 outputs (registry, access, secrets, compliance,
   incident, traces, backup/DR, change, security), Layer 08 state (mode, kill switch,
   audit ledger), Layer 09 (episodes, promotions), layer 07 (library, decisions).
   Unreadable → exit 1.
2. **Readiness review** — fixed checks order (`mode_paper_default`,
   `kill_switch_clear`, `open_incidents`, `security`, `model_registry`,
   `strategy_library`, `live_access_grant`, `compliance_signoff`, `secrets_governance`,
   `backup_dr`, `change_control`, `observability`, `human_signoff`), har check evidence ref
   ke saath `pass`/`fail`/`unavailable` (+ `reason` + `detail`). `verdict` rule: tamam
   13 checks `pass` → `ready_for_live`; paper checks (`mode_paper_default`,
   `kill_switch_clear`, `open_incidents`, `security`) pass aur koi live check `fail` nahi
   (sirf `unavailable`) → `ready_for_paper`; warna `not_ready_for_live`.
   `open_conditions` = har non-pass check ka `reason`.
3. **Sign-off** — `--signoff` feed validate: human `signed_by`, requester ≠ signer, not
   future, kind whitelist, evidence refs maujood; invalid → exit 2 kuch likha nahi.
4. **Autonomy** — `--autonomy` feed: allowed next step only; step size 1; `to` aur
   `from` state se match; live-escalation ke liye readiness evidence + human sign-off;
   warna `blocked`.
5. **Reconstruction** — decision/trade id se parts collect; missing part → `partial` +
   `gaps[]`; aaj 2 `no_trade` decisions ke liye.
6. **Write + exit codes** — create-only board records + review day file; 0 ok; 1
   conflict/unreadable; 2 unusable feed.

**Look-ahead kyun nahi:** har source apni as_of par; `signed_at <= as_of`;
`expires_at <= as_of` → expired sign-off count nahi; koi wall clock verdict mein nahi.

## Check

```
python _tools/run_governance_board.py --date 2026-12-30      # not_ready_for_live
python -m unittest tests.test_governance_board               # implementation ke baad
python -I _tools/links.py
python -I _tools/paths.py
```

- 2026-12-30 real run: verdict `not_ready_for_live`, autonomy `paper` (source
  `mode_state`, observed_mode `paper`, next `micro_live`), 0 sign-offs, 0 transitions,
  evidence_digest `99c45414dc21c56a`; 4 pass / 5 fail / 4 unavailable; open conditions
  (9): `model_registry_empty`, `strategy_library_empty`, `live_access_grant_missing`,
  `compliance_not_live_ready`, `secrets_governance_unavailable`, `restart_blocked`,
  `change_control_unavailable`, `observability_partial`, `human_signoff_missing`; 2
  reconstructions `partial` (`model_version_not_registered`)
- LLM/agent sign-off → exit 2; self sign-off → exit 2
- Autonomy skip (paper → live) → `blocked` (`step_size_must_be_one`)
- Escalation into micro_live/live → `ready_for_live` + active human `go_live` sign-off
  chahiye; de-escalation hamesha allowed
- Reconstruction of 2 `no_trade` decisions → `partial` (`model_version_not_registered`)
- `python -m unittest tests.test_governance_board` → 50 tests OK
- links aur paths checks: koi naya missing path nahi (pehle se maujood
  `agents/AGNO_FEATURES.md` ke 4 missing paths ke ilawa)

## Failure modes

| Kya | Rok |
|---|---|
| Autonomy level silently escalate | Explicit state machine; step 1; human authorization; blocked + audit ref |
| LLM ya agent sign-off kar de | `NON_HUMAN_ACTORS` reject; `signed_by` human actor |
| Same banda request aur sign kare | `signed_by != requested_by` |
| Expired sign-off par live chale | `expires_at` check; sign-off as-of par valid |
| Bina evidence sign-off | `evidence_refs[]` lazmi; readiness checks ref ke saath |
| Board rubber stamp ban jaye | `open_conditions` + checks; verdict sirf sab pass par |
| Explanation baad mein gadhi jaye | Reconstruction immutable decision-time snapshot se; gaps named |
| Board khud order ya mode badle | Board sirf authorize karti hai; 08.09 mode arm, 08.04 order |
| Readiness "live" dikhe jab paper-level hi ho | `verdict` rule `not_ready_for_live`; open conditions list |
| Sign-off record overwrite ho | Create-only immutable; conflict → exit 1 |

## Status

`implemented` — code (`governance_board.py`), run tool (`_tools/run_governance_board.py`),
tests (`tests/test_governance_board.py`, 50 tests), schemas (`apex.governance.signoff/v1`,
`apex.governance.review/v1`, `apex.governance.autonomy/v1`,
`apex.governance.reconstruction/v1` registered in `_shared/records.py`) aur records
(`board/reviews/2026-12-30.json`, 2 reconstructions) maujood. 2026-12-30 ka jawab:
`not_ready_for_live`, autonomy `paper`, 0 sign-offs. Order: 10/10.
