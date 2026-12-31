---
title: 10.04 — Policy, Compliance aur Control Checks
component: policy_compliance
layer: 10
status: implemented
updated: 2026-12-31
---

# 10.04 — Policy, Compliance aur Control Checks

## Kaam

Obligations register (jurisdiction, broker contract, recordkeeping, reporting, market
conduct, operational obligations) aur **control checks** — system ka current state policy
ke khilaf evaluate karta hai: licence, data-rights, recordkeeping, sign-off, mode.
Har check ka verdict `pass` / `fail` / `unavailable` hai — "pata nahi" ka matlab "theek
hai" nahi. Yeh legal advice nahi deta: generic legal interpretation ko jurisdiction-
specific advice nahi maanta; live deployment se pehle qualified human review lazmi.

Jawab jo yeh deta hai: "kya system is waqt policy/compliance ke hisab se live trading
ke liye ready hai, aur kya missing hai?" Aaj ka seedha jawab: **`paper_only`** — paper
theek hai, live ke liye compliance sign-off aur obligation register `unavailable` hain.

## Research basis

| Baat | Kahan se |
|---|---|
| Governance and Compliance Intelligence: relevant jurisdiction, broker contract, recordkeeping, reporting, market conduct, operational obligations track karo; inputs applicable regulations, broker terms, legal advice, system activity; outputs obligations register, controls, review alerts; failure: generic legal interpretation ko jurisdiction-specific advice samajhna; control: qualified legal/compliance review before live deployment; measure: control coverage + unresolved compliance issues | `../../../notion_research/layer10.md` §7 |
| Integration note: kisi layer ko live trading permission tab tak nahi milegi jab tak data contract, output format, failure handling, evaluation aur governance approval define na ho | `../../../notion_research/layer10.md` — Integration note |
| Licence pehle, connector baad mein; data-rights policy | `../../_shared/policies/data-rights.md` |
| Security policy — access, logging, kill switch | `../../_shared/policies/security.md` |
| Source approvals aur licences | `../../00_acquisition/01_source_registry/CONTEXT.md` |
| Entitlement aur spend ledger | `../../01_integrity/10_entitlement_cost/CONTEXT.md` |
| Mode gate — default paper, live allowed false | `../../08_risk_execution/09_mode_gate/CONTEXT.md` |
| Audit ledger — hash-chained recordkeeping | `../../08_risk_execution/10_audit/CONTEXT.md` |
| Broker config — broker terms ka available hissa | `../../01_integrity/07_instrument_intel/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Checks mein |
|---|---|---|
| Policy docs | **Maujood** — `../../_shared/policies/security.md`, `../../_shared/policies/data-rights.md` (hashed) | `policy_docs_present: pass` |
| Source approvals | **Maujood** — 4 source notes: `cftc-cot.md`, `ecb.md`, `fred.md`, `mt5.md` | `source_approvals_present: pass` (`mt5` licence note included) |
| Entitlements / cost | **Maujood** — `../../01_integrity/10_entitlement_cost/ledger/<yyyy-mm>.jsonl` (1 file, 4 records, 2 allowed / 2 denied) | `sources_checked.entitlement_ledger` (evidence only, not a gate) |
| Mode gate (08.09) | **Maujood** — `mode: paper`, `live_allowed: false`, `manual_approval_required: true` | `mode_is_paper: pass`; `live_allowed: false` |
| Audit ledger (08.10) | **Maujood** — 5 events, hash-chained | `recordkeeping_chain_ok: pass` (aaj ki verify) |
| Broker terms / contract | **Partial** — `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` mein leverage, contract size, swap hain; margin rate, call level, stop-out, commission schedule **nahi** | `broker_terms_complete: fail` |
| Obligations register | **Nahi** — koi jurisdiction / legal obligation record nahi | `obligations_register: unavailable`, `obligations: 0` |
| Compliance sign-off | **Nahi** — koi human sign-off record nahi (10.10) | `compliance_signoff: unavailable` |
| Legal review | **Nahi** | `legal_review: unavailable` |
| Open compliance issues | **0** (koi obligation check hi nahi) | `open_issues: 0` |

Aaj ka expected jawab: `status: paper_only`, `live_ready: false` — checks:
`policy_docs_present: pass`, `source_approvals_present: pass`, `mode_is_paper: pass`,
`recordkeeping_chain_ok: pass`, `broker_terms_complete: fail`,
`obligations_register: unavailable`, `compliance_signoff: unavailable`,
`legal_review: unavailable`. Koi "compliant" ka dawa nahi.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Security policy | `../../_shared/policies/security.md` | policy doc |
| Data-rights policy | `../../_shared/policies/data-rights.md` | policy doc |
| Source approvals | `../../00_acquisition/01_source_registry/sources/` | licence evidence |
| Entitlement ledger | `../../01_integrity/10_entitlement_cost/ledger/<yyyy-mm>.jsonl` | spend / entitlement evidence |
| Mode state (08.09) | `../../08_risk_execution/09_mode_gate/state/mode.json` | mode check |
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | recordkeeping chain |
| Broker config (01.07) | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` | broker terms completeness |
| Obligations feed | `--obligations <json>` | haan — obligations register entries |
| Existing obligations / report | `policy/obligations.json`, `policy/report/<date>.json` | idempotent resume |

## Does

- **Obligation record** (`apex.compliance.obligation/v1`): `obligation_id`, `jurisdiction`,
  `area` (`recordkeeping` / `reporting` / `market_conduct` / `data_licence` /
  `operational` / `broker_contract`), `requirement`, `source_ref`, `owner`, `status`
  (`open` / `met` / `waived`), `review_due`, `schema`. Generic regulation text ko
  obligation nahi banaya jata bina human/compliance source ke — `source_ref` lazmi.
- **Control check record** (`apex.compliance.check/v1`): `check_id`, `name`, `policy_ref`,
  `status` (`pass` / `fail` / `unavailable`), `evidence_ref`, `reason`, `schema`.
  Fixed check set aaj: `policy_docs_present`, `source_approvals_present`,
  `recordkeeping_chain_ok`, `mode_is_paper`, `broker_terms_complete`,
  `obligations_register`, `compliance_signoff`, `legal_review`.
- **Report** (`apex.compliance.report/v1`): `as_of`, `status` (`paper_only` / `fail` /
  `unavailable` / `compliant`), `live_ready` (bool — sirf jab tamam live-relevant checks
  `pass`), `checks[]`, `obligations_count`, `open_issues`, `reason`, `disclaimer`,
  `sources_checked[]`, `spec`, `limits`.
- **`live_ready` rule (fail-closed):** `true` sirf jab `obligations_register == pass`,
  `compliance_signoff == pass` (human, 10.10), `legal_review == pass`,
  `broker_terms_complete == pass`, `recordkeeping_chain_ok == pass`. Ek bhi `fail` ya
  `unavailable` → `live_ready: false`. Aaj `false`.
- **No legal advice:** checks policy compliance ke facts batate hain, legal opinion
  nahi; `disclaimer` field report mein.
- **Immutability / dedupe:** obligations immutable; same `obligation_id` same content →
  skip, different → exit 1.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.compliance.obligation/v1` | `obligation_id`, `jurisdiction`, `area`, `requirement`, `source_ref`, `owner`, `status`, `review_due`, `schema` | `policy/obligations.json` (list) |
| `apex.compliance.check/v1` | `check_id`, `name`, `policy_ref`, `status`, `evidence_ref`, `reason`, `schema` | `policy/checks/<date>.json` (list) |
| `apex.compliance.report/v1` | `as_of`, `status`, `live_ready`, `checks`, `obligations_count`, `open_issues`, `reason`, `disclaimer`, `sources_checked`, `spec`, `limits`, `schema` | `policy/report/<date>.json` |

Nullable (`NULLABLE_BY_SCHEMA`): obligation → `review_due`; check → `evidence_ref`,
`reason`; report → `reason`.

**Writes:** `policy/obligations.json`, `policy/checks/<date>.json`, `policy/report/<date>.json`.

### Spec — checks, obligations, verdict

- **Fixed check order** (each: `check_id` = `chk-<sha256(name)[:16]>`, `policy_ref`,
  `status` ∈ `pass` / `fail` / `unavailable`, `evidence_ref`, `reason`):
  - `policy_docs_present` — `_shared/policies/security.md` + `data-rights.md` exist,
    non-empty, front matter `type: policy`, `updated <= as_of`; `evidence_ref` carries
    `path=sha256:<16>` for each doc. A digest that differs from the latest earlier
    `checks/<date>.json` needs an approved change record in `08_change_management/changes/`
    referencing the path — otherwise `fail` (`policy_doc_changed_without_change`).
  - `source_approvals_present` — every note in `00_acquisition/01_source_registry/sources/`
    declares `licence`, `permitted_use`, `redistribution`; any note missing a field →
    `fail` (data-rights violation); no notes → `unavailable`.
  - `recordkeeping_chain_ok` — `verify_ledger(08_risk_execution/10_audit/audit)` (read-only);
    broken chain → `fail`; no ledger files / 0 events → `unavailable`.
  - `mode_is_paper` — `08_risk_execution/09_mode_gate/state/mode.json` (state `as_of <=
    as_of`): `mode: paper` + `live_allowed: false` → `pass`; `micro_live`/`live` or
    `live_allowed: true` → `fail`; missing/unreadable/future → `unavailable`.
  - `broker_terms_complete` — broker config has `account_currency`, `leverage`,
    `margin_rate`, `margin_call_level`, `stop_out_level`, `commission_schedule` and per
    symbol `contract_size`, `swap_long_points`, `swap_short_points`; missing → `fail`
    with the list of missing fields; missing/unreadable/future `verified_at` → `unavailable`.
  - `obligations_register` — 0 obligations → `unavailable`; any `open` obligation with
    `review_due < as_of` → `fail` (`overdue_obligations`); otherwise `pass`.
  - `compliance_signoff` — reads `10_governance/10_governance_board/board/signoffs/*.json`
    records whose subject/kind/domain mentions `compliance`. A qualifying record needs
    a human signer (`signed_by`/`signer`/`actor`/`approved_by` — `NON_HUMAN_ACTORS`
    rejected), an approving decision (or none), a date `<= as_of` and no expiry
    `<= as_of`. Non-human signer → `fail` (`non_human_signoff`); none / expired /
    undated → `unavailable`; valid → `pass`.
  - `legal_review` — same reader, subject/kind mentions `legal`; same human-signer and
    date rules. Today no sign-off records → `unavailable`.
- **`live_ready` rule (fail-closed):** `live_ready` is `true` only when all
  live-relevant checks pass: `obligations_register`, `compliance_signoff`,
  `legal_review`, `broker_terms_complete`, `recordkeeping_chain_ok`.
- **Report status:** `fail` when a violation check fails (`policy_docs_present`,
  `source_approvals_present`, `recordkeeping_chain_ok`, `obligations_register`,
  `compliance_signoff`, `legal_review`, or `mode_is_paper` while `live_ready` is false);
  else `compliant` when `live_ready`; else `unavailable` when `mode_is_paper` is
  `unavailable`; else `paper_only`. `broker_terms_complete: fail` alone keeps
  `paper_only` (a missing-terms gap, not a violation).
- **Obligation rules:** `area` ∈ `recordkeeping` / `reporting` / `market_conduct` /
  `data_licence` / `operational` / `broker_contract`; `status` ∈ `open` / `met` /
  `waived`; `requirement`, `source_ref`, `jurisdiction`, `owner` non-empty;
  `status: waived` needs a human `owner`; `obligation_id` =
  `obl-<sha256(canonical(jurisdiction|area|requirement|source_ref))[:16]>`.
  `open_issues` = count of `status: open` obligations.
- **Obligations feed** (`--obligations` JSON/JSONL array, object, or `{"obligations": [...]}`):
  every item validated before anything is written; invalid item → exit 2.
  Immutable merge: same id + same content → skip; same id + different content →
  conflict, exit 1, nothing written.
- **Inputs recorded as `sources_checked`:** policies, source notes, entitlement ledger
  (`01_integrity/10_entitlement_cost/ledger/*.jsonl`: files, records, allowed/denied
  counts — evidence only, not a gate), mode state, audit ledger, broker config,
  obligations, sign-offs.
- **Exit codes:** 0 ok; 1 conflict / unreadable existing record — nothing written;
  2 unusable input (`--date`, `--obligations` feed) — nothing written.

## Logic design (step-by-step)

1. **Load component records as-of** — existing obligations register (`policy/obligations.json`),
   latest earlier `policy/checks/<date>.json` (policy digest drift baseline), sign-off records
   (`10_governance/10_governance_board/board/signoffs/*.json`). Corrupt/unreadable component
   record → `PolicyError`, exit 1, nothing written.
2. **Validate + merge obligations** — every `--obligations` feed item built into
   `apex.compliance.obligation/v1` (`source_ref`/requirement/jurisdiction/owner lazmi, area
   whitelist, status whitelist, human-owner waiver, `review_due` a date); invalid item →
   exit 2, nothing written. Same id + same canonical content → skip; same id + different
   content → conflict, exit 1, nothing written. Register sorted by `obligation_id`.
3. **Run checks** — fixed order; every check returns `pass` / `fail` / `unavailable` with
   `evidence_ref` + `reason`; missing evidence is `unavailable`, never `pass`.
   Policy doc digest drift vs the earlier check set needs an approved change record,
   otherwise `fail`.
4. **Verdict** — `live_ready` = all live-relevant checks `pass`; status `fail` (violation),
   `compliant` (`live_ready`), `unavailable` (mode state unavailable), else `paper_only`;
   `reason` names every non-pass live-relevant check; `disclaimer` always present.
5. **Write** — obligations register (merged list), checks day file
   (`policy/checks/<date>.json`, stamped list), report day file
   (`policy/report/<date>.json`, stamped `apex.compliance.report/v1`). All writes happen
   after validation succeeds; a failed run writes nothing.
6. **Exit codes** — 0 ok; 1 conflict/unreadable component record; 2 unusable feed or
   `--date` — kuch likha nahi.

**Look-ahead kyun nahi:** mode state `as_of <= --date`; broker `verified_at <= --date`;
policy doc `updated <= --date`; sign-off date `<= --date`; audit ledger visible events
`ts <= as_of`; prior checks only `< --date`; koi wall clock nahi.

## Code

| File | Kaam |
|---|---|
| `policy_compliance.py` | `ComplianceSpec`, `make_check`, `build_obligation`, `merge_obligations`, `load_obligations`, `check_policy_docs`, `check_source_approvals`, `check_recordkeeping`, `check_mode`, `check_broker_terms`, `check_obligations`, `check_signoff`, `run_checks`, `live_ready_for`, `report_status`, `collect_sources`, `build_report`, `write_obligations`, `write_checks`, `write_report`, `run_compliance` |
| `../../_tools/run_policy_compliance.py` | CLI: `--date`, `--obligations` feed, `--out-dir` |
| `../../tests/test_policy_compliance.py` | 69 tests (schemas, obligation validation/merge, every check pass/fail/unavailable, human sign-off, policy digest drift, verdict/live_ready, writes/dedupe/conflict, CLI exit codes, real captures) |
| `policy/obligations.json` | real register (empty list today) |
| `policy/checks/2026-12-30.json` | real check set (8 checks) |
| `policy/report/2026-12-30.json` | real report (`paper_only`, `live_ready: false`) |

## Evidence — 2026-12-30 run

```
$ python _tools/run_policy_compliance.py --date 2026-12-30
policy compliance | as_of 2026-12-30 | status paper_only | live_ready false | engine 10.04
  policy_docs_present: pass
  source_approvals_present: pass
  recordkeeping_chain_ok: pass
  mode_is_paper: pass
  broker_terms_complete: fail — broker_terms_missing: margin_rate, margin_call_level, stop_out_level, commission_schedule
  obligations_register: unavailable — obligations_register_empty
  compliance_signoff: unavailable — no_compliance_signoff
  legal_review: unavailable — no_legal_review
  obligations: 0 | open_issues: 0 | +0 new
  reason: live_ready false: obligations_register=unavailable, compliance_signoff=unavailable, legal_review=unavailable, broker_terms_complete=fail
  obligations: .../policy/obligations.json
  checks: .../policy/checks/2026-12-30.json
  report: .../policy/report/2026-12-30.json

$ python _tools/run_policy_compliance.py --date 2026-12-30      # second run
  ... same 8 checks, obligations 0 | open_issues 0 | +0 new

$ python -m unittest tests.test_policy_compliance
Ran 69 tests — OK
```

Do baatein is output se seedha nikalti hain.

**Pehli: verdict `paper_only` hai aur `live_ready: false`.** Paanch live-relevant checks
mein se sirf `recordkeeping_chain_ok` pass hai; `broker_terms_complete` fail (broker
config mein margin rate, call level, stop-out level aur commission schedule nahi),
`obligations_register`, `compliance_signoff` aur `legal_review` unavailable hain (0
obligations, 0 sign-offs, 10.10 abhi scaffolded). `sources_checked` mein entitlement
ledger ka evidence hai — 1 file, 4 records, 2 allowed / 2 denied — magar yeh gate nahi.
Koi "compliant" ka dawa nahi; disclaimer report ke saath hai.

**Doosri: 4 pass checks aaj real evidence par tike hain.** Policy docs (dono hash),
4 source notes (sab mein licence / permitted_use / redistribution), audit ledger chain
(5 events, hash verify pass, head `b5b400e53c63`) aur mode state (`paper`,
`live_allowed: false`).

## Check

```
python _tools/run_policy_compliance.py --date 2026-12-30    # paper_only, live_ready false
python -m unittest tests.test_policy_compliance             # 69 tests OK
python -I _tools/links.py
python -I _tools/paths.py
```

- 2026-12-30: `paper_only`, `live_ready: false`, obligations 0, open_issues 0; 4 pass, 1 fail, 3 unavailable
- Missing evidence → `unavailable`, pass nahi
- `live_ready` sirf jab tamam live-relevant checks pass
- Non-human sign-off → `fail`; obligation bina `source_ref` → exit 2; conflict → exit 1
- links aur paths checks clean

## Failure modes

| Kya | Rok |
|---|---|
| Generic legal reading ko jurisdiction advice samajhna | `disclaimer`; `source_ref` lazmi; legal review `unavailable` |
| Missing licence ko allowed maan lena | `unavailable` fail-closed; `live_ready` false |
| Compliance sign-off silently skip ho | Sign-off check sirf 10.10 human record se `pass` |
| Stale check live ke liye reuse ho | Har report as-of date par dobara compute; date report |
| Policy doc badal jaye magar purana hash | Policy doc hash check evidence; mismatch → fail |
| Broker terms incomplete ko "theek hai" samajhna | `broker_terms_complete: fail` aaj; listed missing fields |
| Check khud waiver de de | Waiver sirf human obligation record (`status: waived`, owner) se |

## Status

`implemented` — 3 schemas registered (`apex.compliance.obligation/v1`,
`apex.compliance.check/v1`, `apex.compliance.report/v1`), code (`policy_compliance.py`),
run tool (`_tools/run_policy_compliance.py`), 69 tests, real records
(`policy/obligations.json` empty, `policy/checks/2026-12-30.json` 8 checks,
`policy/report/2026-12-30.json` status `paper_only`, `live_ready: false`). Order: 5/10.
